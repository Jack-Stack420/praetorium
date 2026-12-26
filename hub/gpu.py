"""GPU health, read-only: NVML (nvml.dll or libnvidia-ml.so.1, installed with the NVIDIA driver) through ctypes. AMD's
reader is in amdgpu.py; machine.py picks one.

Only nvmlInit / nvmlShutdown, nvmlSystemGetDriverVersion and nvmlDevice*Get* calls are made. Nothing
here may ever call an nvmlDeviceSet* function or anything else that changes clocks, power limits or fans.

GpuMonitor samples once a second on its own thread, keeps an hour of history, writes
logs\\hub-gpu-DATE.csv and queues an alert for a hot or slowing-down GPU. A missing nvml.dll or a
failing call only shows up on the GPU tab; the rest of the Hub carries on.
"""
import collections
import ctypes
import datetime as dt
import os
import queue
import threading
import time

from .dailycsv import DailyCsv
from .sampler import LOG_DIR
from .settings import DEFAULTS
from .system import LINUX

DLL = "libnvidia-ml.so.1" if LINUX else os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvml.dll")
RETRY_SECS = 10  # after NVML stops answering altogether (e.g. during a driver update)
# the bits of nvmlDeviceGetCurrentClocksThrottleReasons
REASONS = [(0x1, "idle"), (0x2, "application clock setting"), (0x4, "power limit"),
           (0x8, "hardware slowdown"), (0x10, "sync boost"), (0x20, "software thermal slowdown"),
           (0x40, "hardware thermal slowdown"), (0x80, "power brake slowdown"),
           (0x100, "display clock setting")]
# the reasons that mean trouble: hardware slowdown, hardware thermal slowdown, power brake. The others,
# software thermal slowdown included, are GPU Boost stepping the clocks as it normally does.
HARDWARE = 0x8 | 0x40 | 0x80
SOFT_THERMAL = 0x20
CSV_COLUMNS = ["time", "temp_c", "power_w", "gfx_clock_mhz", "mem_clock_mhz", "fan_pct", "util_pct",
               "throttle_reasons"]
# what the tab calls each reading
LABELS = {"temp": "temperature", "power": "power", "limit": "power limit", "gfx": "core clock",
          "mem": "memory clock", "fan": "fan", "util": "utilisation", "reasons": "throttle reasons",
          "slow_temp": "slowdown temperature", "name": "name"}


def reason_names(bits):
    if bits is None:
        return []
    return [name for bit, name in REASONS if bits & bit]


class GpuError(Exception):
    """The graphics chip can't be read at all."""


class NvmlError(GpuError):
    """NVML can't be used at all (no nvml.dll, no driver, no GPU)."""


class _Utilization(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _Memory(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


class _FanSpeedInfo(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint), ("fan", ctypes.c_uint), ("speed", ctypes.c_uint)]


class _ProcessInfo(ctypes.Structure):
    _fields_ = [("pid", ctypes.c_uint), ("used", ctypes.c_ulonglong), ("instance", ctypes.c_uint), ("compute", ctypes.c_uint)]


FAN_INFO_V1 = ctypes.sizeof(_FanSpeedInfo) | (1 << 24)  # NVML_STRUCT_VERSION(FanSpeedInfo, 1)
LINK_SECS = 10.0  # the PCIe link now (it drops to a slower one when idle)


class Nvml:
    """Reads the first GPU."""

    gives_reasons = True  # why it runs slower
    silent = "NVML stopped answering."  # what to say when read() gives nothing at all

    def __init__(self, path=DLL, library=None):
        try:
            # Windows: the full path, never a stray nvml.dll
            self.lib = library or (ctypes.CDLL if LINUX else ctypes.WinDLL)(path)
        except OSError:
            what = path if LINUX else f"nvml.dll was not found ({path})"
            raise NvmlError(f"{what}{' was not found' if LINUX else ''}. It comes with the NVIDIA driver.") from None
        self.device = ctypes.c_void_p()
        self._start("nvmlInit_v2")
        try:
            self._start("nvmlDeviceGetHandleByIndex_v2", 0, ctypes.byref(self.device))
        except NvmlError:
            self.close()
            raise
        name = ctypes.create_string_buffer(96)
        self.name = name.value.decode("utf-8", "replace") if self._call(
            "nvmlDeviceGetName", name, len(name)) else None
        self.slow_temp = self._number("nvmlDeviceGetTemperatureThreshold", 1)  # 1 = slowdown

    def _start(self, function, *args):
        try:
            code = getattr(self.lib, function)(*args)
        except (AttributeError, OSError) as e:
            raise NvmlError(f"NVML call {function} failed ({type(e).__name__}).") from None
        if code != 0:
            raise NvmlError(f"NVML call {function} failed (error {code}).")

    def _call(self, function, *args):
        """True if the device call succeeded."""
        try:
            return getattr(self.lib, function)(self.device, *args) == 0
        except (AttributeError, OSError):  # not in this driver's nvml.dll, or it crashed
            return False

    def _number(self, function, *args, kind=ctypes.c_uint):
        value = kind()
        return value.value if self._call(function, *args, ctypes.byref(value)) else None

    def read(self):
        """One sample; a value NVML wouldn't give is None."""
        util = _Utilization()
        power = self._number("nvmlDeviceGetPowerUsage")  # milliwatts
        limit = self._number("nvmlDeviceGetEnforcedPowerLimit")
        return {"temp": self._number("nvmlDeviceGetTemperature", 0),
                "power": None if power is None else power / 1000,
                "limit": None if limit is None else limit / 1000,
                "gfx": self._number("nvmlDeviceGetClockInfo", 0),
                "mem": self._number("nvmlDeviceGetClockInfo", 2),
                "fan": self._number("nvmlDeviceGetFanSpeed"),
                "util": util.gpu if self._call("nvmlDeviceGetUtilizationRates", ctypes.byref(util)) else None,
                "reasons": self._number("nvmlDeviceGetCurrentClocksThrottleReasons", kind=ctypes.c_ulonglong),
                "slow_temp": self.slow_temp, "name": self.name}

    def details(self):
        """What doesn't change, read once: {"name", "vram" (bytes), "driver", "max_gfx", "max_mem" (MHz),
        "default_limit" (W), "pcie_max": (generation, lanes), "fans": how many}. A value the card
        won't give is None."""
        memory = _Memory()
        driver = ctypes.create_string_buffer(96)
        try:
            ok = self.lib.nvmlSystemGetDriverVersion(driver, len(driver)) == 0
        except (AttributeError, OSError):
            ok = False
        limit = self._number("nvmlDeviceGetPowerManagementDefaultLimit")
        gen, width = self._number("nvmlDeviceGetMaxPcieLinkGeneration"), self._number("nvmlDeviceGetMaxPcieLinkWidth")
        return {"name": self.name,
                "vram": memory.total if self._call("nvmlDeviceGetMemoryInfo", ctypes.byref(memory)) else None,
                "driver": driver.value.decode("ascii", "replace") if ok else None,
                "max_gfx": self._number("nvmlDeviceGetMaxClockInfo", 0),
                "max_mem": self._number("nvmlDeviceGetMaxClockInfo", 2),
                "default_limit": None if limit is None else limit / 1000,
                "pcie_max": (gen, width) if gen and width else None,
                "fans": self._number("nvmlDeviceGetNumFans")}

    def link(self):
        """(generation, lanes) of the PCIe link now, or None."""
        gen, width = self._number("nvmlDeviceGetCurrPcieLinkGeneration"), self._number("nvmlDeviceGetCurrPcieLinkWidth")
        return (gen, width) if gen and width else None

    def fans(self, count):
        """[(%, RPM)] for each fan; a value the card won't give is None."""
        out = []
        for fan in range(count or 0):
            info = _FanSpeedInfo(version=FAN_INFO_V1, fan=fan)
            rpm = info.speed if self._call("nvmlDeviceGetFanSpeedRPM", ctypes.byref(info)) else None
            out.append((self._number("nvmlDeviceGetFanSpeed_v2", fan), rpm))
        return out

    def memory(self):
        """(bytes of its memory in use, bytes of system RAM it uses: not told). For Linux; Windows has counters."""
        memory = _Memory()
        return (memory.used if self._call("nvmlDeviceGetMemoryInfo", ctypes.byref(memory)) else 0), 0

    def processes(self, pids):
        """{pid: (bytes of its memory, 0)} of the programs using it. For Linux."""
        out = {}
        for kind in ("Compute", "Graphics"):
            count, rows = ctypes.c_uint(256), (_ProcessInfo * 256)()
            for version in ("_v3", "_v2"):
                if self._call(f"nvmlDeviceGet{kind}RunningProcesses{version}", ctypes.byref(count), rows):
                    for row in rows[:count.value]:
                        if row.used < 1 << 60:  # all ones: not told
                            out[row.pid] = (max(row.used, out.get(row.pid, (0, 0))[0]), 0)
                    break
        return out

    def close(self):
        try:
            self.lib.nvmlShutdown()
        except (AttributeError, OSError):
            pass


class GpuAlert:
    """One alert per occurrence: the core at or above `temp` for `seconds` in a row, or one of the
    HARDWARE reasons held for HOLD seconds in a row. Armed again once it is below `rearm` with no
    hardware reason. A `temp` of 0 turns the temperature rule off, not the hardware one."""

    HOLD = 3.0
    MAX_GAP = 5.0  # a longer hole in the samples (sleep, no readings) breaks "in a row"

    def __init__(self, temp, seconds, rearm):
        self.temp, self.seconds, self.rearm = temp, seconds, rearm
        self.hot_since = self.last = None
        self.gives_reasons = True  # a card that never says why it is slower (Nvml.gives_reasons)
        self.held = {}  # hardware reason bit -> since when it has been showing
        self.fired = False

    def configure(self, temp, seconds, rearm):
        """New numbers start the alert over: the time held and the one-per-occurrence latch."""
        if (temp, seconds, rearm) != (self.temp, self.seconds, self.rearm):
            self.temp, self.seconds, self.rearm = temp, seconds, rearm
            self.hot_since, self.fired = None, False

    def update(self, t, temp, reasons):
        """None, or (title, text, short text) for one sample."""
        if self.last is not None and t - self.last > self.MAX_GAP:
            self.hot_since, self.held = None, {}
        self.last = t
        slow = (reasons or 0) & HARDWARE
        self.held = {bit: self.held.get(bit, t) for bit, _ in REASONS if slow & bit}
        # (the sample times are rounded to 0.1 s)
        lasting = sum(bit for bit, since in self.held.items() if t - since >= self.HOLD - 0.05)
        if not self.temp or temp is None or temp < self.temp:
            self.hot_since = None
        elif self.hot_since is None:
            self.hot_since = t
        if self.fired:
            if temp is not None and temp < self.rearm and not slow \
                    and (reasons is not None or not self.gives_reasons):
                self.fired = False
            return None
        if lasting:
            what = ", ".join(reason_names(lasting))
            at = "" if temp is None else f" at {temp} °C"
            title, short = "GPU slowing down", f"The GPU is slowing itself down{at} ({what})."
        elif self.hot_since is not None and t - self.hot_since >= self.seconds:
            title = "GPU temperature"
            short = (f"The GPU has been at {self.temp:g} °C or more for {self.seconds:g} s "
                     f"(now {temp} °C).")
        else:
            return None
        self.fired = True
        return title, short + "\n\nCheck the fans and airflow, or stop what is using the GPU.", short


class GpuMonitor:
    """Samples on a background thread. `reader()` returns an Nvml-like object (read, close)."""

    def __init__(self, reader=Nvml, interval=1.0, history_secs=3600, log_dir=LOG_DIR, settings=None):
        self.reader, self.interval = reader, interval
        self.alert = GpuAlert(*self._alert_numbers(settings or DEFAULTS))
        self._new_numbers = None  # from apply_settings(), taken up by the next step()
        self.alerts = queue.Queue()  # (title, text, short text), read by the window
        self.points = collections.deque(maxlen=int(history_secs / interval) + 10)
        self.latest, self.error, self.log_error = None, None, None
        self.lock = threading.Lock()
        self.device = None
        self.detail = {}  # Nvml.details(), plus "link" and "fan_speeds" (see data())
        self._link_due = 0.0
        self.csv = DailyCsv(log_dir, "gpu", CSV_COLUMNS, highs={"temp_c": 0, "util_pct": 0})
        self._retry_at = 0.0
        self._quit = threading.Event()
        self._thread = None

    @staticmethod
    def _alert_numbers(s):
        return s["gpu_alert_temp_c"], s["gpu_alert_seconds"], s["gpu_alert_rearm_c"]

    def apply_settings(self, settings):
        """From any thread; the sampling thread takes them up before its next sample."""
        with self.lock:
            self._new_numbers = self._alert_numbers(settings)

    def start(self):
        self._thread = threading.Thread(target=self.run, daemon=True)
        self._thread.start()

    def stop(self):
        self._quit.set()
        if self._thread:
            self._thread.join(timeout=3)

    def run(self):
        while not self._quit.is_set():
            t0 = time.time()
            try:
                self.step(round(t0, 1))
            except Exception as e:  # keep running; show the problem on the tab
                self._fail(f"{type(e).__name__}: {e}", t0)
            self._quit.wait(max(0.05, self.interval - (time.time() - t0)))
        self._close()
        self.csv.close()

    def _fail(self, text, t):
        with self.lock:
            self.latest, self.error = None, text
        self._close()
        self._retry_at = t + RETRY_SECS

    def _close(self):
        if self.device is not None:
            self.device.close()
            self.device = None

    def step(self, t):
        """Take one sample (or try to reach NVML again)."""
        with self.lock:
            numbers, self._new_numbers = self._new_numbers, None
        if numbers:
            self.alert.configure(*numbers)
        if self.device is None:
            if t < self._retry_at:
                return
            try:
                self.device = self.reader()
            except GpuError as e:
                self._fail(str(e), t)
                return
            self.alert.gives_reasons = getattr(self.device, "gives_reasons", True)
            self._link_due = 0.0
            self._detail(lambda: dict(self.device.details(), link=None, fan_speeds=[]))
        s = self.device.read()
        readings = ("temp", "power", "gfx", "mem", "fan", "util", "reasons")
        if all(s[k] is None for k in readings):
            self._fail(getattr(self.device, "silent", Nvml.silent), t)
            return
        point = dict(s, t=t)
        if self.detail:
            if t >= self._link_due:
                self._link_due = t + LINK_SECS
                self._detail(lambda: dict(self.detail, link=self.device.link()))
            self._detail(lambda: dict(self.detail, fan_speeds=self.device.fans(self.detail.get("fans"))))
        with self.lock:
            self.points.append(point)
            self.latest, self.error = point, None
        found = self.alert.update(t, s["temp"], s["reasons"])
        if found:
            self.alerts.put(found)
        self._csv(point)

    def _detail(self, read):
        """Take up the details `read` gives; a reader without them (an older fake) leaves them empty."""
        try:
            detail = read()
        except AttributeError:
            detail = {}
        with self.lock:
            self.detail = detail

    def _csv(self, p):
        def row():
            values = [p[k] for k in ("temp", "power", "gfx", "mem", "fan", "util")]
            if values[1] is not None:
                values[1] = round(values[1], 1)
            return ([dt.datetime.fromtimestamp(p["t"]).strftime("%Y-%m-%d %H:%M:%S")]
                    + ["" if v is None else v for v in values] + [";".join(reason_names(p["reasons"]))])

        try:
            self.csv.write(p["t"], row)
            self.log_error = None
        except OSError as e:  # e.g. the file is open in Excel: the readings carry on
            self.log_error = f"Can't write the GPU log ({type(e).__name__})."

    def data(self):
        with self.lock:
            return {"points": list(self.points), "latest": self.latest, "error": self.error,
                    "log_error": self.log_error, "log_path": self.csv.path,
                    "detail": dict(self.detail) if self.latest else {}}
