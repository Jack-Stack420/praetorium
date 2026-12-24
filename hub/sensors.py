"""Temperatures, fans, power and voltages from the sensor reader, and its on/off switch (no Tk).

The reader (tools\\sensor-reader.ps1, installed by tools\\setup-sensors.ps1; the "Set up…" button, sensorsetup.py, runs it) runs elevated from the
scheduled task TASK and writes sensors.json once a second. The Hub only runs or ends that task by
its fixed name, without a shell, and reads the file. Nothing here changes any hardware setting.

States: "off", "starting", "on" (detail: what the reader couldn't read), "missing" (not set up),
"error" (detail: why). A reading older than STALE seconds is never shown.

Only model and chip names are taken from the file: memory sticks and drives are known by their
slot and drive number, so nothing like a serial number can get through.
"""
import json
import os
import queue
import re
import subprocess
import threading
import time

TASK = "Praetorium-Sensors"
FILE = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Praetorium", "sensors.json")
READER = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Praetorium-Sensors",
                      "sensor-reader.ps1")
SCHTASKS = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "schtasks.exe")
STALE = 5.0  # seconds
START_WAIT = 15.0  # for the first reading after switching on
NO_READINGS = "No readings from the sensor reader. Switch off and on to try again."
SETUP_HINT = "Not set up yet: press \"Set up…\" beside the Sensors switch. Everything else works without it."


class Tasks:
    """The scheduled task. run() and end() return None, or what went wrong."""

    def _call(self, verb):
        try:
            done = subprocess.run([SCHTASKS, verb, "/tn", TASK], capture_output=True, text=True, errors="replace",
                                  timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError) as e:
            return f"schtasks {verb}: {type(e).__name__}"
        if done.returncode:
            return (done.stderr or done.stdout).strip() or f"schtasks {verb} failed ({done.returncode})"
        return None

    def installed(self):
        return os.path.isfile(READER) and self._call("/query") is None

    def run(self):
        return self._call("/run")

    def end(self):
        return self._call("/end")


class SensorSwitch:
    """set() and status() are for any thread; poll() is called by the thread that samples.
    The task is run and ended on a worker thread, in the order asked."""

    def __init__(self, path=FILE, tasks=None, clock=time.time):
        self.path, self.tasks, self.clock = path, tasks or Tasks(), clock
        self.lock = threading.Lock()
        self.on = False
        self._since = 0.0
        self._asked = 0  # goes up at every change, so a late answer to an earlier one is dropped
        self._status = ("off", "")
        self._failed = None  # (state, detail) from running the task
        self._data = None  # the last file that could be read
        self._jobs = queue.Queue()
        self._worker = threading.Thread(target=self._work, daemon=True)
        self._worker.start()

    # ---- the switch
    def begin(self, on):
        """As the Hub starts. Off: end a reader a crashed Hub may have left running."""
        if on:
            self.set(True)
        else:
            self._jobs.put((False, self._asked))

    def set(self, on):
        with self.lock:
            self.on = bool(on)
            self._asked += 1
            self._since = self.clock()
            self._failed = self._data = None
            self._status = ("starting" if on else "off", "")
            self._jobs.put((self.on, self._asked))

    def status(self):
        with self.lock:
            return self._status

    def session(self):
        """A number that changes every time the switch is set, so a quick off and on is noticed."""
        with self.lock:
            return self._asked

    def close(self):
        """As the Hub quits: end the reader if it is on, and wait for that."""
        with self.lock:
            if self.on:
                self._jobs.put((False, self._asked))
            self._jobs.put(None)
        self._worker.join(timeout=15)

    def _work(self):
        while True:
            job = self._jobs.get()
            if job is None:
                return
            on, asked = job
            try:
                if not self.tasks.installed():
                    failed = ("missing", SETUP_HINT) if on else None
                else:
                    problem = self.tasks.run() if on else self.tasks.end()
                    failed = ("error", problem) if on and problem else None
            except Exception as e:  # the switch must keep working
                failed = ("error", f"{type(e).__name__}: {e}") if on else None
            with self.lock:
                if failed and asked == self._asked:
                    self._failed = self._status = failed

    # ---- the readings
    def poll(self, now=None):
        """The reading to show (see parse), or None; brings status() up to date."""
        now = self.clock() if now is None else now
        with self.lock:
            on, since, failed, asked = self.on, self._since, self._failed, self._asked
        if not on or failed:
            return None
        try:
            with open(self.path, encoding="utf-8-sig") as f:
                data = json.load(f)
            data["time"] + 0
            self._data = data
        except (OSError, ValueError, KeyError, TypeError):
            data = self._data  # being replaced this instant, or gone: its time tells how old it is
        reading, status = None, None
        if data and abs(now - data["time"]) <= STALE and data["time"] >= since - STALE:
            if data.get("state") == "running":
                try:
                    reading = parse(data)
                    status = ("on", "; ".join(str(e) for e in data.get("errors") or []))
                except (KeyError, TypeError, ValueError, AttributeError):
                    status = ("error", "sensors.json isn't in the expected form; run the setup script again.")
            elif data.get("state") == "error":
                status = ("error", "; ".join(str(e) for e in data.get("errors") or []) or "the reader failed")
        if status is None:
            if now - since < START_WAIT:
                status = ("starting", "")
            else:
                status = ("error", NO_READINGS)
        with self.lock:
            if asked != self._asked:  # switched meanwhile
                return None
            self._status = status
        return reading


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


DRIVE_SENSORS = {"Life": "life", "Power On Hours": "hours", "Power On Count": "cycles",
                 "Data Written": "written", "Data Read": "read"}
SECTOR = 512  # attributes 241 / 242 of a hard disk count sectors of this size
GIB = 1024 ** 3


def _drive_values(sensors, health):
    """{"life": %, "hours", "cycles", "written" / "read": bytes, "health"}, None where the drive gives none.
    The library's "Data Written" / "Data Read" are GiB (it counts 32 MiB units and divides by 32, though it
    labels them GB); a hard disk's come from its sector counts."""
    out = dict.fromkeys(DRIVE_SENSORS.values())
    for what, name, value in sensors:
        if name in DRIVE_SENSORS and value is not None and value >= 0:
            out[DRIVE_SENSORS[name]] = value * GIB if what == "Data" else value
    if health and not health["ssd"]:
        for key, attribute in (("written", 241), ("read", 242)):
            if out[key] is None and health["raw"].get(attribute) is not None:
                out[key] = health["raw"][attribute] * SECTOR
    out["health"] = health
    return out


def _health(health):
    """{"status", "ssd", "nvme", "raw": {attribute number: raw value}} or None (reader before
    2026-12-13, or a drive the library has no SMART data for)."""
    if not isinstance(health, dict):
        return None
    raw = {}
    for k, v in (health.get("raw") or {}).items():
        if str(k).isdigit() and _number(v) is not None:
            raw[int(k)] = v
    return {"status": str(health.get("status") or "")[:20], "ssd": bool(health.get("ssd")),
            "nvme": bool(health.get("nvme")), "raw": raw}


def parse(data):
    """{"cpu": {"package", "hottest", "power", "cores_power" (°C and W), "cores": [("P1", °C)]},
    "board": model, "chip": name, "temps" / "fans" / "volts": [(name, value)] from the board's chip,
    "dimms": [(slot number, °C)], "drives": {drive number: {"temp": °C, "age": seconds or None, "name",
    "life", "hours", "cycles", "written", "read" (bytes) and "health" (see _health)}}}.
    A value that wasn't read is None; a part that wasn't found is empty."""
    out = {"cpu": {"package": None, "hottest": None, "power": None, "cores_power": None, "cores": []},
           "board": "", "chip": "", "temps": [], "fans": [], "volts": [], "dimms": [], "drives": {}}
    cpu = out["cpu"]
    for part in data["hardware"]:
        kind, ident = part["type"], part["id"]
        sensors = [(s["type"], str(s["name"])[:40], _number(s["value"])) for s in part["sensors"]]
        if kind == "Cpu":
            for what, name, value in sensors:
                core = re.fullmatch(r"(?:(P|E)-)?Core #(\d+)", name)
                if what == "Temperature" and name == "CPU Package":
                    cpu["package"] = value
                elif what == "Temperature" and name == "Core Max":
                    cpu["hottest"] = value
                elif what == "Temperature" and core:
                    cpu["cores"].append((f"{core.group(1) or 'C'}{core.group(2)}", value))
                elif what == "Power" and name == "CPU Package":
                    cpu["power"] = value
                elif what == "Power" and name == "CPU Cores":
                    cpu["cores_power"] = value
        elif kind == "Motherboard":
            out["board"] = str(part["name"])[:60]
        elif kind == "SuperIO":
            out["chip"] = str(part["name"])[:40]
            for what, key in (("Temperature", "temps"), ("Fan", "fans"), ("Voltage", "volts")):
                out[key] += [(name, value) for w, name, value in sensors if w == what]
        elif ident.startswith("/memory/dimm/"):
            temp = next((v for w, name, v in sensors if w == "Temperature" and name.startswith("DIMM #")), None)
            out["dimms"].append((int(ident.rsplit("/", 1)[1]), temp))
        elif kind == "Storage":
            number = int(ident.rsplit("/", 1)[1])
            temp = next((v for w, name, v in sensors
                         if w == "Temperature" and name in ("Temperature", "Composite Temperature")), None)
            read = _number(part.get("read"))
            out["drives"][number] = {"temp": temp if temp and temp > 0 else None,  # 0 means unknown
                                     "age": None if read is None else max(0.0, data["time"] - read),
                                     "name": str(part.get("name") or "").strip()[:60],
                                     **_drive_values(sensors, _health(part.get("health")))}
    return out
