"""AMD graphics on Windows, read-only and without admin rights: ADL (atiadlxx.dll, installed with AMD's driver) through
ctypes, and what Windows itself says (wingpu.py) for whatever ADL doesn't give. Nothing else needs to be installed.

AmdGpu has the methods of gpu.Nvml that Windows needs, as amdgpu.AmdGpu has on Linux, so GpuMonitor and the Graphics page
work with either. The memory in use, also of each program, comes from Windows' own counters (sampler.WindowsSampler).

ADL has calls that set clocks, power limits and fans. Only the ones in Adl.CALLS are ever made, and none of those can.
How a card is asked depends on its age: PMLog (from Radeon RX 5000 on, and today's processors), Overdrive N (RX 400 to Vega),
Overdrive 5 (older ones). New, and not yet tried on a real AMD card.
"""
import ctypes
import os
import queue
import re
import threading

from . import wingpu
from .gpu import GpuError

DLL = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "atiadlxx.dll")
WAIT = 5.0  # seconds AMD's driver may take at the start before Praetorium goes on without it
NAMES = ("temp", "power", "limit", "gfx", "mem", "fan", "util", "reasons", "slow_temp")
GONE = "The card gives no readings now. It may be asleep to save power, or its driver is being updated."
GRAPHICS_IN_PROCESSOR = re.compile(r"Radeon(?!.*\bPro\b).*\bGraphics$|Radeon(?:\s*\(TM\))?\s+\d{3}M$", re.I)
# places in PMLog's list of sensors (ADL_PMLOG_SENSORS)
GFX_CLOCK, MEM_CLOCK, EDGE, FAN_RPM, FAN_SHARE, BUSY, CHIP_POWER, HOTSPOT, GFX_TEMP, BOARD_POWER = 1, 2, 8, 14, 15, 19, 23, 27, 28, 73
SENSORS = 256
INTEGRATED, DISCRETE = 0x2 | 0x20, 0x1  # ADL_ASIC_INTEGRATED and _FUSION; ADL_ASIC_DISCRETE


def _ints(*names):
    return [(name, ctypes.c_int) for name in names]


class _AdapterInfo(ctypes.Structure):
    _fields_ = [*_ints("size", "index"), ("udid", ctypes.c_char * 256), *_ints("bus", "device", "function", "vendor"),
                ("name", ctypes.c_char * 256), ("display", ctypes.c_char * 256), *_ints("present", "exists"),
                ("path", ctypes.c_char * 256), ("path_ext", ctypes.c_char * 256), ("pnp", ctypes.c_char * 256), *_ints("os_index")]


class _Sensor(ctypes.Structure):
    _fields_ = _ints("supported", "value")


class _PmLog(ctypes.Structure):
    _fields_ = [("size", ctypes.c_int), ("sensors", _Sensor * SENSORS)]


class _StatusN(ctypes.Structure):  # clocks in 10 kHz
    _fields_ = _ints("core", "memory", "dcef", "gfx", "uvd", "vce", "busy", "core_level", "memory_level", "dcef_level", "gfx_level",
                     "uvd_level", "vce_level", "bus_speed", "bus_lanes", "bus_lanes_most", "vddc", "vddci")


class _Activity5(ctypes.Structure):  # clocks in 10 kHz
    _fields_ = _ints("size", "core", "memory", "vddc", "busy", "level", "bus_speed", "bus_lanes", "bus_lanes_most", "reserved")


class _Temperature5(ctypes.Structure):  # thousandths of a degree
    _fields_ = _ints("size", "value")


class _Fan5(ctypes.Structure):
    _fields_ = _ints("size", "kind", "value", "flags")


class _Versions(ctypes.Structure):
    _fields_ = [(name, ctypes.c_char * 256) for name in ("driver", "catalyst", "adrenalin", "link")]


@ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_int)
def _room(size):  # ADL asks for memory through this
    malloc = ctypes.cdll.msvcrt.malloc
    malloc.restype, malloc.argtypes = ctypes.c_void_p, [ctypes.c_size_t]
    return malloc(size)


def _degrees(value):
    """A card without a sensor may say 0, or thousands of degrees."""
    return round(value) if 0 < value < 150 else None


class Adl:
    """AMD's library for one session of asking. Everything it can't tell is None."""

    CALLS = frozenset(("ADL2_Adapter_NumberOfAdapters_Get", "ADL2_Adapter_AdapterInfo_Get", "ADL2_Adapter_ASICFamilyType_Get",
                       "ADL2_Graphics_VersionsX2_Get", "ADL2_New_QueryPMLogData_Get", "ADL2_OverdriveN_PerformanceStatus_Get",
                       "ADL2_OverdriveN_Temperature_Get", "ADL2_Overdrive6_CurrentPower_Get", "ADL2_Overdrive5_CurrentActivity_Get",
                       "ADL2_Overdrive5_Temperature_Get", "ADL2_Overdrive5_FanSpeed_Get"))

    def __init__(self, path=DLL, library=None):
        self.context = ctypes.c_void_p()
        try:
            self.lib = library or ctypes.WinDLL(path)  # the full path, never a stray atiadlxx.dll
            code = self.lib.ADL2_Main_Control_Create(_room, 1, ctypes.byref(self.context))
        except (AttributeError, OSError):  # not installed, too old, or it crashed
            raise GpuError("AMD's driver library (atiadlxx.dll) is missing or too old.") from None
        if code not in (0, 1):
            raise GpuError(f"AMD's driver library didn't start (error {code}).")

    def _call(self, function, *args):
        """True if the call succeeded (1: with a warning)."""
        if function not in self.CALLS:
            raise ValueError(function)
        try:
            return getattr(self.lib, function)(self.context, *args) in (0, 1)
        except (AttributeError, OSError):  # not in this driver's library, or it crashed
            return False

    def find(self, place):
        """The number ADL gives the card at this place on the PCI bus, or None."""
        count = ctypes.c_int()
        if not self._call("ADL2_Adapter_NumberOfAdapters_Get", ctypes.byref(count)) or not 0 < count.value < 1000:
            return None
        rows = (_AdapterInfo * count.value)()
        for row in rows:
            row.size, row.index, row.bus = ctypes.sizeof(_AdapterInfo), -1, -1
        if not self._call("ADL2_Adapter_AdapterInfo_Get", rows, ctypes.sizeof(rows)):
            return None
        return next((r.index for r in rows if (r.bus, r.device, r.function) == place and r.index >= 0), None)

    def builtin(self, index):
        """True: part of the processor, False: a card of its own, None: it doesn't say."""
        kinds, known = ctypes.c_int(), ctypes.c_int()
        if not self._call("ADL2_Adapter_ASICFamilyType_Get", index, ctypes.byref(kinds), ctypes.byref(known)):
            return None
        kind = kinds.value & known.value
        return True if kind & INTEGRATED else False if kind & DISCRETE else None

    def version(self):
        """AMD's name for the driver ("26.1.1"), or None."""
        found = _Versions()
        if not self._call("ADL2_Graphics_VersionsX2_Get", ctypes.byref(found)):
            return None
        return (found.adrenalin or found.catalyst or found.driver).decode("ascii", "replace").strip() or None

    def sensors(self, index):
        """{place in PMLog's list: value} of the sensors this card has."""
        log = _PmLog(ctypes.sizeof(_PmLog))
        if not self._call("ADL2_New_QueryPMLogData_Get", index, ctypes.byref(log)):
            return {}
        return {i: s.value for i, s in enumerate(log.sensors) if s.supported}

    def read(self, index):
        """{"temp", "power", "gfx", "mem", "fan", "rpm", "util"}, with only what the card gives."""
        found = self._new(self.sensors(index))
        if "temp" not in found and "gfx" not in found:  # an older card
            found = self._old(index) | found
        return found

    @staticmethod
    def _new(log):
        temps = [t for t in (_degrees(log.get(k, 0)) for k in (EDGE, GFX_TEMP, HOTSPOT)) if t]
        found = {"temp": temps[0] if temps else None,
                 # the whole card where it is measured (RX 7000 on), else the chip
                 "power": log.get(BOARD_POWER) or log.get(CHIP_POWER) or None,
                 "gfx": log.get(GFX_CLOCK), "mem": log.get(MEM_CLOCK), "fan": log.get(FAN_SHARE), "rpm": log.get(FAN_RPM),
                 "util": log.get(BUSY)}
        return _sound(found)

    def _old(self, index):
        found = {}
        five, heat = _Activity5(ctypes.sizeof(_Activity5)), _Temperature5(ctypes.sizeof(_Temperature5))
        if self._call("ADL2_Overdrive5_CurrentActivity_Get", index, ctypes.byref(five)):
            found |= {"gfx": round(five.core / 100) or None, "mem": round(five.memory / 100) or None, "util": five.busy}
        if self._call("ADL2_Overdrive5_Temperature_Get", index, 0, ctypes.byref(heat)):
            found["temp"] = _degrees(heat.value / 1000)
        for name, kind in (("fan", 1), ("rpm", 2)):
            fan = _Fan5(ctypes.sizeof(_Fan5), kind)
            if self._call("ADL2_Overdrive5_FanSpeed_Get", index, 0, ctypes.byref(fan)):
                found[name] = fan.value
        power = ctypes.c_int()
        if self._call("ADL2_Overdrive6_CurrentPower_Get", index, 0, ctypes.byref(power)):  # in 256ths of a watt
            found["power"] = power.value / 256 or None
        now, edge = _StatusN(), ctypes.c_int()
        if self._call("ADL2_OverdriveN_PerformanceStatus_Get", index, ctypes.byref(now)):
            newer = {"gfx": round(now.core / 100), "mem": round(now.memory / 100), "util": now.busy}
            found |= {k: v for k, v in newer.items() if v or k == "util"}
        if self._call("ADL2_OverdriveN_Temperature_Get", index, 1, ctypes.byref(edge)) and _degrees(edge.value / 1000):
            found["temp"] = _degrees(edge.value / 1000)
        return _sound(found)

    def close(self):
        try:
            self.lib.ADL2_Main_Control_Destroy(self.context)
        except (AttributeError, OSError):
            pass


def _sound(found):
    """`found` without what is missing or can't be."""
    most = {"power": 2000, "gfx": 10000, "mem": 30000, "fan": 100, "rpm": 20000, "util": 100}
    found = {k: min(v, 100) if k in ("fan", "util") and v is not None and v <= 200 else v for k, v in found.items()}
    return {k: v for k, v in found.items() if v is not None and 0 <= v <= most.get(k, 1000)}


class AmdGpu:
    """The card at `place` on the PCI bus."""

    gives_reasons = False  # why it runs slower: AMD gives no such list
    silent = GONE  # why read() gave nothing at all
    use_adl = True  # False once AMD's library didn't come back (see patient())

    def __init__(self, place, name="", absent=(), builtin=None, adl=Adl, windows=wingpu.Readings):
        self.windows = windows(place)
        card = self.windows.card
        if card is None:
            raise GpuError(GONE)
        self.place, self.name = place, name or card.name or "AMD graphics"
        self.total, self.shared_total = card.memory, card.shared
        self.absent = absent  # what this card never gives: always None
        try:
            self.adl = adl() if self.use_adl else None
        except GpuError:  # Windows' own readings are left
            self.adl = None
        self.index = self.adl.find(place) if self.adl else None
        if builtin is None and self.index is not None:
            builtin = self.adl.builtin(self.index)
        if builtin is None:
            builtin = bool(GRAPHICS_IN_PROCESSOR.search(self.name))
        self.builtin = builtin
        self.now = {}  # the last readings, with "rpm" and "max_gfx" / "max_mem"

    def _take(self):
        given = self.adl.read(self.index) if self.index is not None else {}
        now = {k: v for k, v in self.windows.read().items() if v is not None}
        if given:  # one source for a pair of numbers: they may not count alike
            for key, most in (("gfx", "max_gfx"), ("mem", "max_mem")):
                if key in given:
                    now.pop(most, None)
        now |= given
        if "util" not in now:
            busy = self.windows.load()
            if busy is not None:
                now["util"] = busy
        self.now = now
        return now

    def read(self):
        """One sample, as gpu.Nvml.read(); a value the card doesn't give is None."""
        now = self._take()
        if not now.keys() & {"temp", "power", "gfx", "mem", "fan"}:  # Windows still tells how busy it is: not worth a page
            return {**dict.fromkeys(NAMES), "name": self.name}
        found = {k: now.get(k) for k in NAMES} | {"slow_temp": self.windows.slow_temp}
        return {k: None if k in self.absent else v for k, v in found.items()} | {"name": self.name}

    def find_absent(self):
        """Sets `absent`, what this card never gives, from a first look. False if nothing here can read it at all."""
        now = self.read()
        given = [k for k in ("temp", "power", "gfx", "mem", "fan") if now[k] is not None]
        if not given and self.index is None:  # Windows' stand-in driver, or one from before Windows 10
            return False
        always = ("reasons", "limit")
        if not given:  # asleep now: what it will give isn't known
            self.absent = always
            return True
        gone = [k for k in ("temp", "power", "gfx", "mem", "fan", "util", "slow_temp") if now[k] is None]
        if self.builtin and not now["fan"] and not self.now.get("rpm") and "fan" not in gone:
            gone.append("fan")  # it has none of its own
        self.absent = (*always, *gone)
        return True

    def details(self):
        """What doesn't change, as gpu.Nvml.details()."""
        if not self.now:
            self._take()
        return {"name": self.name, "vram": self.total or None, "builtin": self.builtin, "shared": self.shared_total or None,
                "driver": self.adl.version() if self.adl else None, "max_gfx": self.now.get("max_gfx"),
                "max_mem": self.now.get("max_mem"), "default_limit": None, "pcie_max": None, "fans": int("fan" not in self.absent)}

    def link(self):
        return None

    def fans(self, count):
        return [(self.now.get("fan"), self.now.get("rpm"))] if count else []

    def close(self):
        if self.adl:
            self.adl.close()
        self.windows.close()


def patient(work, wait=WAIT):
    """`work()`, but if AMD's library doesn't come back in time, once more without it. None if that fails too."""
    for _ in range(2):
        done = queue.Queue()

        def run(done=done):
            try:
                done.put(work())
            except Exception:  # whatever the driver does, Praetorium starts
                done.put(None)

        threading.Thread(target=run, daemon=True).start()
        try:
            return done.get(timeout=wait)
        except queue.Empty:
            AmdGpu.use_adl = False
    return None


def report():
    """Everything AMD's driver and Windows say about the graphics chips here, for a report about wrong readings: no names of
    programs, no serial numbers. `Praetorium.exe --graphics | Out-Host`, or `python -m hub.amdwin`."""
    from . import machine
    cards = wingpu.cards()
    lines = [f"Graphics chips Windows runs: {len(cards)}", f"atiadlxx.dll: {'there' if os.path.exists(DLL) else 'not there'}"]
    for card in cards:
        lines += ["", f"{card.name} (maker {card.vendor:04x}): {card.memory / 1024 ** 3:.2f} GB of its own, "
                      f"{card.shared / 1024 ** 3:.2f} GB shared"]
        gpu = None
        try:
            own = wingpu.Readings(card.place)
            lines.append(f"  Windows: {own.read()}, load {own.load()} %, slows down at {own.slow_temp}, top RPM {own.top_rpm}")
            own.close()
            if card.vendor == wingpu.AMD:
                gpu = AmdGpu(card.place, card.name)
                lines.append(f"  AMD's library: {'driver ' + str(gpu.adl.version()) if gpu.adl else 'no answer'}, card number {gpu.index}")
                if gpu.index is not None:
                    lines += [f"  its sensors: {gpu.adl.sensors(gpu.index)}", f"  read as: {gpu.adl.read(gpu.index)}"]
                usable = gpu.find_absent()
                lines.append(f"  Praetorium shows: {gpu.read()}, in the processor: {gpu.builtin}, usable: {usable}, "
                             f"left out: {', '.join(gpu.absent)}")
        except GpuError as e:
            lines.append(f"  {e}")
        finally:
            if gpu:
                gpu.close()
    shown = machine.detect().graphics
    lines += ["", f"Shown: {shown.maker} {shown.name} ({shown.state}). {shown.why}".rstrip(),
              *(f"Also here, not read: {name}" for name in shown.others)]
    return "\n".join(lines)


if __name__ == "__main__":
    print(report())
