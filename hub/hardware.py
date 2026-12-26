"""Processor, memory, drive and network readings (read-only; see winperf.py for Windows, linux.py for Linux).

HardwareMonitor samples once a second on its own thread, keeps an hour of history and writes
logs\\hub-hardware-DATE.csv. The top-program lists, drive space and adapter state are read less
often, and the names that don't change (RAM kit, drive models) once, on a thread of their own.
Graphics readings stay in gpu.py. A part that fails is reported and the others carry on.
While the sensor switch is on (sensors.py) each sample also takes the temperatures, fans and power,
and logs them to logs\\hub-sensors-DATE.csv. Those same readings feed the heat, fan and
reader-stopped warnings (heat.py), queued in `alerts`, and with Windows' own health of each drive (read
every 10 minutes) the drive health levels and warnings (drivehealth.py). The PC specs (specs.py) are read
once with the names; the screens only when asked (read_displays).

Memory sizes in a point are MB, drive and network rates bytes per second, temperatures °C.
"""
import collections
import datetime as dt
import queue
import threading
import time

from .dailycsv import DailyCsv
from .drivehealth import DriveHealth
from .heat import HeatAlert
from .sampler import LOG_DIR, stem
from .settings import DEFAULTS
from .system import LINUX, say

MB = 1024 * 1024
TOP_SECS = 5.0  # top programs
FIRST_TOP_SECS = 2.0  # the second listing comes sooner: CPU use needs two
SLOW_SECS = 10.0  # drive space, adapter state, page file size
HEALTH_SECS = 600.0  # Windows' health of each drive
TOP_COUNT = 8
LOGGED_DISKS = 4  # the CSV has columns for physical drives 0-3

CSV_COLUMNS = (["time", "cpu_pct", "cpu_mhz", "thread_pct", "processes", "threads", "handles", "ram_used_mb",
                "ram_available_mb", "ram_cached_mb", "commit_mb", "commit_limit_mb", "pagefile_used_mb",
                "net_recv_bytes_s", "net_sent_bytes_s"]
               + [f"disk{i}_{what}" for i in range(LOGGED_DISKS)
                  for what in ("read_bytes_s", "write_bytes_s", "busy_pct", "free_mb")])


SENSOR_CSV_COLUMNS = (["time", "cpu_package_c", "cpu_hottest_core_c", "cpu_package_w", "cpu_cores_w",
                       "cpu_core_c", "ram_stick_c"] + [f"disk{i}_c" for i in range(LOGGED_DISKS)]
                      + ["board_c", "fan_rpm", "board_v"])


def sensor_values(reading):
    """The numbers of a sensor reading that the charts need, as keys of a point."""
    cpu = reading["cpu"]
    p = {"cpu_temp": cpu["package"], "cpu_hot": cpu["hottest"], "cpu_watts": cpu["power"]}
    sticks = [v for _, v in reading["dimms"] if v is not None]
    p["ram_temp"] = max(sticks) if sticks else None
    for number, drive in reading["drives"].items():
        p[f"d{number}_temp"] = drive["temp"]
    for i, (_, value) in enumerate(reading["temps"]):
        p[f"bt{i}"] = value
    for i, (_, value) in enumerate(reading["fans"]):
        p[f"fan{i}"] = value
    return p


def top_programs(rows, before, seconds, cpus):
    """(by CPU, by RAM, {pid: (start, CPU seconds)}) from a process listing. Processes of one
    program are added up: [(name, percent of the whole CPU or private bytes, processes)].
    `before` is the dict an earlier call returned, `seconds` the time since; by CPU is None
    without them."""
    cpu, ram, count, now = collections.Counter(), collections.Counter(), collections.Counter(), {}
    for pid, exe, started, used, private, *_ in rows:
        if not pid:  # the idle process: its CPU time is the time nothing ran
            continue
        name = stem(exe)
        now[pid] = (started, used)
        count[name] += 1
        ram[name] += private
        old = before.get(pid) if before else None
        if old and old[0] == started:  # the same process, not a new one with its number
            cpu[name] += max(0.0, used - old[1])
    by_ram = [(n, v, count[n]) for n, v in ram.most_common(TOP_COUNT)]
    if not before or seconds <= 0:
        return None, by_ram, now
    by_cpu = [(n, min(100.0, v * 100 / seconds / cpus), count[n]) for n, v in cpu.most_common(TOP_COUNT)]
    return by_cpu, by_ram, now


class HardwareMonitor:
    """`source` is a winperf.WindowsSource or a fake with the same methods. `sensors` is a
    sensors.SensorSwitch, or None to leave the sensor reader alone."""

    def __init__(self, source=None, interval=1.0, history_secs=3600, log_dir=LOG_DIR, sensors=None,
                 settings=None, machine=None):
        self.machine = machine  # machine.Machine; None: a desktop
        self.source, self.interval = source, interval
        self.sensors = sensors
        self.alert = HeatAlert(settings or DEFAULTS)
        self.drive_health = DriveHealth(log_dir)
        self.windows_health = {}  # drive number -> MSFT_PhysicalDisk.HealthStatus
        self._health_due = 0.0
        self.specs = {}  # specs.read()
        self.screens = None  # specs.displays(), once asked
        self.alerts = queue.Queue()  # (title, text, short text), read by the window
        self._new_settings = None  # from apply_settings(), taken up by the next step()
        self._fixed_read = False
        self.points = collections.deque(maxlen=int(history_secs / interval) + 10)
        self.lock = threading.Lock()
        self.latest, self.error, self.log_error = None, None, None
        self.fixed = {}  # names that don't change
        self.cores = []  # parts.kinds_from_cores()
        self.top_cpu, self.top_ram = None, None
        self.space, self.adapters = {}, {}
        self.boot = None
        self.totals = [0, 0]  # received, sent since the Hub started
        self._net = None  # (time, adapter, received, sent)
        self._processes = None  # (time, {pid: (start, CPU seconds)})
        self._top_due = self._slow_due = 0.0
        self._volumes = None
        self._pagefile = 0
        disks = range(LOGGED_DISKS)
        self.csv = DailyCsv(log_dir, "hardware", CSV_COLUMNS, highs={
            "cpu_pct": 0, "ram_used_mb": 50, **{f"disk{i}_busy_pct": 0 for i in disks}})
        self.sensor_csv = DailyCsv(log_dir, "sensors", SENSOR_CSV_COLUMNS, flush_every=1, highs=dict.fromkeys(
            ["cpu_package_c", "cpu_hottest_core_c", "ram_stick_c", "board_c", *(f"disk{i}_c" for i in disks)], 0))
        self._quit = threading.Event()
        self._thread = None

    def apply_settings(self, settings):
        """From any thread; the sampling thread takes them up before its next warning check."""
        with self.lock:
            self._new_settings = dict(settings)

    def _apply_new(self):
        with self.lock:
            settings, self._new_settings = self._new_settings, None
        if settings:
            self.alert.configure(settings)

    def start(self):
        self._thread = threading.Thread(target=self.run, daemon=True)
        self._thread.start()

    def stop(self):
        self._quit.set()
        if self._thread:
            self._thread.join(timeout=3)

    def run(self):
        try:
            if self.source is None:
                if LINUX:
                    from .linux import LinuxSource
                    self.source = LinuxSource()
                else:
                    from .winperf import WindowsSource
                    self.source = WindowsSource()
        except Exception as e:  # e.g. pywin32 missing
            self.error = f"{type(e).__name__}: {e}"
            return
        threading.Thread(target=self.load_fixed, daemon=True).start()
        self._quit.wait(0.5)  # the rates need a moment after the first sample
        while not self._quit.is_set():
            t0 = time.time()
            try:
                self.step(t0)
            except Exception as e:  # keep running; show the problem on the tab
                with self.lock:
                    self.error = f"{type(e).__name__}: {e}"
            self._quit.wait(max(0.05, self.interval - (time.time() - t0)))
        self.csv.close()
        self.sensor_csv.close()

    def load_fixed(self):
        try:
            cores = self.source.cores()
        except Exception:
            cores = []
        with self.lock:
            self.cores = cores
        try:
            fixed = self.source.fixed()
        except Exception:
            fixed = {}
        with self.lock:
            self.fixed = fixed
            self._fixed_read = True
        read = getattr(self.source, "specs", None)  # a fake source may have none
        try:
            found = read() if read else {}
        except Exception:
            found = {}
        with self.lock:
            self.specs = found

    def _read_health(self):
        try:
            found = self.source.drive_health()
        except Exception:  # Windows' word stays out until the next try
            return
        with self.lock:
            self.windows_health = dict(found)

    def read_displays(self):
        """Read the screens (on the caller's thread: call it off the window's thread); data()["screens"]
        has them after."""
        read = getattr(self.source, "displays", None)
        try:
            found = read() if read else []
        except Exception:
            found = []
        with self.lock:
            self.screens = found

    # ---- one sample
    def step(self, t):
        problems = []

        def attempt(what, read, default=None):
            try:
                return read()
            except Exception as e:
                problems.append(f"{what} ({type(e).__name__})")
                return default

        source = self.source
        if t >= self._slow_due:
            self._slow_due = t + SLOW_SECS
            self._slow(attempt)
        counters = attempt(say("Windows counters", "drives and clock speed"), source.counters, {}) or {}
        threads = attempt("processor use", source.per_thread, []) or []
        perf = attempt("memory", source.performance, {}) or {}
        net = attempt("network", source.net_counters, {}) or {}
        if t >= self._top_due:
            self._top(t, len(threads) or 1, attempt)
        if t >= self._health_due and hasattr(source, "drive_health"):
            self._health_due = t + HEALTH_SECS
            threading.Thread(target=self._read_health, daemon=True).start()

        p = {"t": round(t, 1)}
        p["cpu"] = sum(threads) / len(threads) if threads else None
        base, speed = counters.get("base"), counters.get("perf")
        p["mhz"] = counters.get("mhz") or (base * speed / 100 if base and speed else None)  # as Task Manager works it out
        p["base_mhz"] = base or None
        for key in ("processes", "threads", "handles"):
            p[key] = perf.get(key)

        def mb(value):
            return None if value is None else value / MB

        total, available = perf.get("total"), perf.get("available")
        p["ram_total"], p["ram_avail"] = mb(total), mb(available)
        p["ram_used"] = None if total is None else mb(total - available)
        p["ram_cached"] = mb(counters.get("cached"))
        p["commit"], p["commit_limit"] = mb(perf.get("commit")), mb(perf.get("commit_limit"))
        used = counters.get("pagefile_pct")
        p["pagefile_total"] = mb(self._pagefile)
        p["pagefile"] = None if used is None else mb(self._pagefile * used / 100)

        disks = counters.get("disks") or {}
        for number, d in disks.items():
            sizes = [self.space[x] for x in d["letters"] if x in self.space]
            p[f"d{number}_read"], p[f"d{number}_write"] = d["read"], d["write"]
            p[f"d{number}_busy"] = d["busy"]
            p[f"d{number}_total"] = mb(sum(s[0] for s in sizes)) if sizes else None
            p[f"d{number}_free"] = mb(sum(s[1] for s in sizes)) if sizes else None

        name = self._network(p, t, net)
        if self.machine and self.machine.laptop and hasattr(source, "battery"):
            p["battery"], p["plugged"], p["battery_left"] = attempt("battery", source.battery) or (None, None, None)

        sensors = None
        if self.sensors:
            session = self.sensors.session()
            reading = attempt("sensors", lambda: self.sensors.poll(t))
            if reading:
                p.update(sensor_values(reading))
            state, detail = self.sensors.status()
            sensors = {"state": state, "detail": detail, "reading": reading}
            if session == self.sensors.session():  # not switched while it was being read
                attempt("heat warnings", lambda: self._warnings(t, session, state, detail, reading, disks))
        levels = attempt("drive health", lambda: self._drive_health(sensors, disks), {})

        with self.lock:
            self.points.append(p)
            self.latest = dict(p, per_thread=list(threads), adapter=name,
                               link=dict(self.adapters.get(name) or {}), totals=tuple(self.totals),
                               disks={n: list(d["letters"]) for n, d in sorted(disks.items())},
                               space=dict(self.space), sensors=sensors, drive_health=levels)
            self.error = "Not read: " + ", ".join(problems) + "." if problems else None
        self._csv(p, threads, disks)
        if sensors and sensors["reading"]:
            self._sensor_csv(p["t"], sensors["reading"])

    def _warnings(self, t, session, state, detail, reading, disks):
        self._apply_new()
        if reading and self.machine and self.machine.fans_rest:
            reading = dict(reading, fans=[])  # one that stops is no fault there
        with self.lock:
            # None while the drive kinds aren't read yet: which limit a drive has isn't known
            kinds = {n: d.get("kind") for n, d in (self.fixed.get("disks") or {}).items()} \
                if self._fixed_read else None
        letters = {n: d["letters"] for n, d in disks.items()}
        for found in self.alert.update(t, session, state, detail, reading, kinds, letters):
            self.alerts.put(found)

    def _drive_health(self, sensors, disks):
        """{drive number: (level, reasons)}; queues a warning for a drive that got worse."""
        reading = (sensors or {}).get("reading")
        with self.lock:
            if not self._fixed_read:  # a drive is known by its model: wait for the names
                return {}
            windows = dict(self.windows_health)
            models = {n: d.get("model") for n, d in (self.fixed.get("disks") or {}).items()}
        letters = {n: d["letters"] for n, d in disks.items()}
        levels, alerts = self.drive_health.update(reading["drives"] if reading else {}, windows, models, letters)
        for found in alerts:
            self.alerts.put(found)
        return levels

    def _slow(self, attempt):
        source = self.source
        volumes = attempt("drive letters", source.volumes)
        if volumes is not None:
            if self._volumes is not None and volumes != self._volumes:
                attempt("drives", source.rebuild)
            self._volumes = volumes
            space = attempt("drive space", lambda: source.space(volumes))
            if space is not None:
                self.space = space
        adapters = attempt("adapters", source.adapters)
        if adapters is not None:
            self.adapters = adapters
        self._pagefile = attempt("page file", source.pagefile_total, self._pagefile)
        if self.boot is None:
            self.boot = attempt("up time", source.boot_time)

    def _top(self, t, cpus, attempt):
        rows = attempt("programs", self.source.processes)
        if rows is None:
            self._top_due = t + TOP_SECS
            return
        before_t, before = self._processes or (t, None)
        by_cpu, by_ram, now = top_programs(rows, before, t - before_t, cpus)
        self._processes = (t, now)
        self._top_due = t + (TOP_SECS if before else FIRST_TOP_SECS)
        with self.lock:
            if by_cpu is not None:
                self.top_cpu = by_cpu
            self.top_ram = by_ram

    def _network(self, p, t, net):
        """Fill in p's rates for the adapter shown, and add to the totals. Returns its name."""
        from .parts import pick_adapter
        stats = {n: (a["up"], a["speed"]) for n, a in self.adapters.items()}
        with self.lock:
            physical = self.fixed.get("adapters") or {}
        name = pick_adapter(stats, physical)
        p["net_down"] = p["net_up"] = None
        now = net.get(name)
        if now is None:
            self._net = None
            return name
        if self._net and self._net[1] == name and t > self._net[0]:
            seconds = t - self._net[0]
            # a counter that went down was reset (the adapter reconnected): count nothing for it
            down, up = max(0, now[0] - self._net[2]), max(0, now[1] - self._net[3])
            self.totals[0] += down
            self.totals[1] += up
            p["net_down"], p["net_up"] = down / seconds, up / seconds
        self._net = (t, name, now[0], now[1])
        return name

    def _csv(self, p, threads, disks):
        def n(value, places=0):
            if value is None:
                return ""
            return round(value, places) if places else round(value)

        def row():
            out = [dt.datetime.fromtimestamp(p["t"]).strftime("%Y-%m-%d %H:%M:%S"), n(p["cpu"], 1), n(p["mhz"]),
                   ";".join(f"{v:.0f}" for v in threads), n(p["processes"]), n(p["threads"]), n(p["handles"])]
            out += [n(p[k]) for k in ("ram_used", "ram_avail", "ram_cached", "commit", "commit_limit",
                                      "pagefile", "net_down", "net_up")]
            for i in range(LOGGED_DISKS):
                if i in disks:
                    out += [n(p[f"d{i}_read"]), n(p[f"d{i}_write"]), n(p[f"d{i}_busy"], 1), n(p[f"d{i}_free"])]
                else:
                    out += ["", "", "", ""]
            return out

        try:
            self.csv.write(p["t"], row)
            self.log_error = None
        except OSError as e:  # e.g. the file is open in Excel: the readings carry on
            self.log_error = f"Can't write the hardware log ({type(e).__name__})."

    def _sensor_csv(self, t, reading):
        def n(value):
            return "" if value is None else round(value, 3)

        def pairs(items):
            return ";".join(f"{name}:{n(value)}" for name, value in items)

        def row():
            cpu, drives = reading["cpu"], reading["drives"]
            return ([dt.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S"), n(cpu["package"]), n(cpu["hottest"]),
                     n(cpu["power"]), n(cpu["cores_power"]), pairs(cpu["cores"]), pairs(reading["dimms"])]
                    + [n(drives.get(i, {}).get("temp")) for i in range(LOGGED_DISKS)]
                    + [pairs(reading["temps"]), pairs(reading["fans"]), pairs(reading["volts"])])

        try:
            self.sensor_csv.write(t, row)
        except OSError as e:  # the readings carry on
            self.log_error = f"Can't write the sensors log ({type(e).__name__})."

    def data(self, history=True):
        """Everything a tab shows; `history` False leaves the hour of points out."""
        with self.lock:
            return {"points": list(self.points) if history else [], "latest": self.latest,
                    "top_cpu": self.top_cpu, "top_ram": self.top_ram, "fixed": self.fixed, "cores": self.cores,
                    "specs": self.specs, "screens": self.screens, "windows_health": dict(self.windows_health),
                    "boot": self.boot, "error": self.error, "log_error": self.log_error,
                    "log_path": self.csv.path, "sensor_log_path": self.sensor_csv.path}
