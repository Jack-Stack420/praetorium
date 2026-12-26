"""Temperatures, fans and voltages on Linux, from /sys/class/hwmon: read-only, no admin rights, nothing to set up.

Sensors has the methods of sensors.SensorSwitch, but it is always on: there is no reader to start. reading() gives what
sensors.parse() gives. The chips' numbers (hwmon0, hwmon1, ...) change from start to start, so they are known by name.
Only files whose names say they are readings are opened, and only for reading.
"""
import glob
import os
import re
import threading

from . import udisks
from .linux import drives
from .system import by_number, number, read

CPUS = ("coretemp", "k10temp", "zenpower", "cpu_thermal")
STICKS = ("spd5118", "jc42")
# not the board's: the graphics chip has its own page, the others are network cards, chargers and copies of a chip's
ELSEWHERE = re.compile(r"amdgpu|radeon|nouveau|i915|xe|acpitz|.*_phy\d+|iwlwifi.*|ath\d+k.*|r8169.*|BAT\d*|AC\d*|ADP\d*|"
                       r"hidpp.*|ucsi_.*|nvme|drivetemp|" + "|".join(CPUS + STICKS))
# a board chip's copy of the processor's or graphics chip's temperature: those have limits of their own
COPIES = re.compile(r"(CPU|GPU|PECI|TSI|Tctl|Tdie)", re.I)
DRIVES_EVERY = 10.0  # seconds
HEALTH_EVERY = 600.0  # the drives' service asks them as often
NO_HEALTH = {"health": None, **dict.fromkeys(("life", "hours", "cycles", "written", "read"))}
LEAST, MOST = 0, 125  # °C outside this: nothing is connected there


class Sensors:
    switchable = False
    on = True

    def __init__(self, sys_dir="/sys", health=udisks.read):
        self.sys, self.health = sys_dir, health
        self._health, self._health_due = {}, 0.0  # drive name -> what it says of itself
        self._drives = {}  # drive number -> (when it was read, °C, what its counters said)
        self._numbers = {}

    # ---- as the switch of sensors.SensorSwitch
    def begin(self, on):
        pass

    set = begin

    def status(self):
        return "on", ""

    def session(self):
        return 1

    def close(self):
        pass

    def poll(self, now):
        if now >= self._health_due:
            self._health_due = now + HEALTH_EVERY
            threading.Thread(target=self._read_health, daemon=True).start()
        return self.reading(now)

    def _read_health(self):
        try:
            self._health = self.health()
        except Exception:  # no such service: the drives say nothing
            self._health = {}

    # ---- the readings
    def _chips(self):
        """[(name, folder)], the same chips in the same order each time."""
        found = [(read(f"{folder}/name"), folder) for folder in glob.glob(f"{self.sys}/class/hwmon/hwmon*")]
        # acpi_fan last: it repeats the fans of the board's own chip
        return sorted(found, key=lambda c: (c[0] == "acpi_fan", c[0], by_number(os.path.realpath(f"{c[1]}/device"))))

    @staticmethod
    def _inputs(folder, kind, scale=1):
        """[(label or "", number in the chip, value or None)]"""
        out = []
        for path in sorted(glob.glob(f"{folder}/{kind}*_input"), key=by_number):
            out.append((read(path.replace("_input", "_label")), int(re.search(r"(\d+)_input$", path)[1]), number(path, scale)))
        return out

    def _temps(self, folder):
        return [(label, n, round(v, 1)) for label, n, v in self._inputs(folder, "temp", 1000) if v is not None and LEAST < v < MOST]

    def reading(self, now):
        out = {"cpu": {"package": None, "hottest": None, "power": None, "cores_power": None, "cores": []},
               "board": read(f"{self.sys}/class/dmi/id/board_name"), "chip": "", "temps": [], "fans": [], "volts": [],
               "dimms": [], "drives": {}}
        chips, names = self._chips(), []
        for name, folder in chips:
            if name in CPUS:
                self._cpu(out["cpu"], self._temps(folder))
            elif name in STICKS:
                out["dimms"].append((len(out["dimms"]) + 1, next((v for _, _, v in self._temps(folder)), None)))
            elif name and not ELSEWHERE.fullmatch(name):
                self._board(out, name, folder, names)
        out["chip"] = ", ".join(names)
        self._read_drives(out["drives"], chips, now)
        return out

    @staticmethod
    def _cpu(cpu, temps):
        found = {label or f"temp{n}": v for label, n, v in temps}
        # Tctl may stand some degrees above the real one on older Ryzens; those also have Tdie
        package = next((found[k] for k in ("Package id 0", "Tdie", "Tctl") if k in found), None)
        parts = [(re.sub(r"Core (\d+)", r"C\1", re.sub(r"Tccd(\d+)", r"CCD\1", k)), v) for k, v in found.items()
                 if re.match(r"(Core |Tccd)\d+", k)]
        if cpu["package"] is None or package is not None and package > cpu["package"]:  # two processors: the warmer
            cpu["package"] = package if package is not None else max(found.values(), default=None)
        cpu["cores"] += parts
        cpu["hottest"] = max((v for _, v in cpu["cores"]), default=None)

    def _board(self, out, name, folder, names):
        found = ([(label or f"{name} {n}", v) for label, n, v in self._temps(folder) if not COPIES.match(label)],
                 [(label or f"Fan {n}", v) for label, n, v in self._inputs(folder, "fan")],
                 [(label or f"{name} {n}", v) for label, n, v in self._inputs(folder, "in", 1000)])
        if name == "acpi_fan" and out["fans"]:  # another chip's fans once more
            found = (found[0], [], found[2])
        for key, rows in zip(("temps", "fans", "volts"), found):
            taken = {n for n, _ in out[key]}
            out[key] += [(n if n not in taken else f"{name} {n}", v) for n, v in rows if v is not None]
        if any(found) and name not in names:
            names.append(name)

    def _read_drives(self, out, chips, now):
        """Every 10 s. A hard disk that did nothing since is left alone, so that it can go to sleep."""
        for name in drives(self.sys):  # numbered as in linux.LinuxSource
            self._numbers.setdefault(name, len(self._numbers))
        for name, folder in chips:
            if name not in ("nvme", "drivetemp"):
                continue
            disk = self._disk(folder)
            if disk not in self._numbers:
                continue
            n, block = self._numbers[disk], f"{self.sys}/block/{disk}"
            when, value, counters = self._drives.get(n, (None, None, None))
            stat = read(f"{block}/stat").split()[:11]
            if when is None or now - when >= DRIVES_EVERY and (stat != counters or not number(f"{block}/queue/rotational")):
                temps = self._temps(folder)
                value = next((v for label, _, v in temps if label == "Composite"), temps[0][2] if temps else None)
                when, counters = now, stat
                self._drives[n] = when, value, counters
            out[n] = {"temp": value, "age": max(0.0, now - when), "name": read(f"{block}/device/model"),
                      **self._health.get(disk, NO_HEALTH)}
        for disk, values in self._health.items():  # one whose temperature can't be read may still say how it is
            n = self._numbers.get(disk)
            if n is not None and n not in out:
                out[n] = {"temp": None, "age": None, "name": read(f"{self.sys}/block/{disk}/device/model"), **values}

    def _disk(self, folder):
        """The drive a chip belongs to: nvme0's is nvme0n1; a SATA drive's is in its device's block folder."""
        device = os.path.realpath(f"{folder}/device")
        names = [os.path.basename(p) for p in glob.glob(f"{glob.escape(device)}/block/*")
                 + glob.glob(f"{glob.escape(device)}/{os.path.basename(device)}n[0-9]*")
                 + glob.glob(f"{glob.escape(device)}/{os.path.basename(device)}c*n[0-9]*")]
        names = [re.sub(r"^(nvme\d+)c\d+(n\d+)$", r"\1\2", n) for n in names]
        return next(iter(sorted(names)), None)
