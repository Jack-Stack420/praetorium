"""Warnings from the sensor reader's readings: heat, a stopped fan, and the readings stopping (no Tk).

HardwareMonitor calls HeatAlert.update once a sample with what the Sensors switch shows; nothing
here reads any hardware. update() returns alerts as (title, text, short text for a tray
notification). Messages name a part by its slot, drive number or sensor number only.

Heat: a part at or above its limit for heat_alert_seconds in a row warns once, and again only after
it has been more than DROP below the limit. A limit of 0 turns that kind off.
Fan: one that has been spinning and reads 0 RPM for fan_stop_alert_seconds warns once, again after
it has spun. One reading 0 since the reader started is ignored.
Reader: with the switch on, an error, or LOST seconds without a reading after there were some, warns
once; again after readings return or the switch is set again.
"""
import re

from .sensors import NO_READINGS

DROP = 5.0  # °C below the limit before a part can warn again
LOST = 15.0  # seconds without a fresh reading
MAX_GAP = 5.0  # a longer hole in the samples (sleep) breaks "in a row"
OLD_DRIVE = 30.0  # an older drive temperature is shown with its age, and doesn't count here
SLACK = 0.05  # the sample times can fall a little short of a whole second
KINDS = {"cpu": "cpu_alert_temp_c", "ram": "ram_alert_temp_c", "ssd": "ssd_alert_temp_c",
         "hdd": "hdd_alert_temp_c", "board": "board_alert_temp_c"}


def parts(reading, kinds, letters):
    """[(key, kind, name, °C)] for every temperature that can warn. `kinds` is {drive number:
    "SSD" / "HDD" / ""}, None while not known (then no drive is looked at); `letters` {drive
    number: ["C:"]}."""
    found = []
    cpu = reading["cpu"]
    heat = [v for v in (cpu["package"], cpu["hottest"]) if v is not None]
    if heat:
        found.append(("cpu", "cpu", "Processor", max(heat)))
    found += [(f"ram{slot}", "ram", f"RAM stick {slot}", v) for slot, v in reading["dimms"] if v is not None]
    for number, drive in sorted(reading["drives"].items()):
        if kinds is None or drive["temp"] is None or (drive["age"] or 0) > OLD_DRIVE:
            continue
        kind = kinds.get(number)
        what = {"HDD": "Hard disk", "SSD": "SSD"}.get(kind, "Drive")
        where = f" ({' '.join(letters[number])})" if letters.get(number) else ""
        found.append((f"disk{number}", "hdd" if kind == "HDD" else "ssd", f"{what} {number}{where}", drive["temp"]))
    for i, (label, value) in enumerate(reading["temps"]):
        if value is not None:
            numbered = re.search(r"#(\d+)", label)
            name = f"Motherboard sensor {numbered.group(1)}" if numbered else f"Motherboard {label}"
            found.append((f"board{i}", "board", name, value))
    return found


class HeatAlert:
    def __init__(self, settings):
        self.hot = {}  # part key -> (kind, since when it has been at or above its limit)
        self.fired = {}  # part key -> kind, for parts that have warned
        self.session = None  # of the switch (SensorSwitch.session)
        self.last = None  # time of the last sample
        self._new_reader()
        self.limits, self.seconds, self.fan_seconds = self._numbers(settings)

    @staticmethod
    def _numbers(s):
        return ({kind: s[key] for kind, key in KINDS.items()}, s["heat_alert_seconds"],
                s["fan_stop_alert_seconds"])

    def _new_reader(self):
        self.spun = set()  # fan names seen turning
        self.stopped = {}  # fan name -> since when it has read 0
        self.fan_fired = set()
        self.good = None  # time of the last sample with a reading
        self.lost_fired = False

    def configure(self, settings):
        """A changed number starts the warnings it belongs to over."""
        limits, seconds, fan_seconds = self._numbers(settings)
        changed = {k for k in KINDS if seconds != self.seconds or limits[k] != self.limits[k]}
        self.fired = {key: kind for key, kind in self.fired.items() if kind not in changed}
        self.hot = {key: held for key, held in self.hot.items() if held[0] not in changed}
        if fan_seconds != self.fan_seconds:
            self.stopped, self.fan_fired = {}, set()
        self.limits, self.seconds, self.fan_seconds = limits, seconds, fan_seconds

    # ---- one sample
    def update(self, t, session, state, detail, reading, kinds, letters):
        """`state` and `detail` are the switch's status(), `reading` what poll() gave."""
        if self.session is not None and session != self.session:  # switched: a new reader
            self._new_reader()
            self.hot = {}
        self.session = session
        if self.last is not None and t - self.last > MAX_GAP:
            self.hot, self.stopped = {}, {}
            if self.good is not None:
                self.good = t  # the Hub wasn't looking: give the reader its time again
        self.last = t
        if state == "off":
            return []
        if reading is None:
            self.hot, self.stopped = {}, {}
            return self._lost(t, state, detail)
        self.good, self.lost_fired = t, False
        return self._heat(t, parts(reading, kinds, letters)) + self._fans(t, reading["fans"])

    def _lost(self, t, state, detail):
        # "No readings" is only the age of the file, which after readings gets LOST seconds first
        failed = state == "error" and (self.good is None or detail != NO_READINGS)
        quiet = self.good is not None and t - self.good >= LOST - SLACK
        if self.lost_fired or not (failed or quiet):
            return []
        self.lost_fired = True
        short = "Temperature readings stopped. Heat warnings are off until they return."
        more = "\n\nSwitch Sensors off and on (Hardware tab) to try again."
        return [("Sensor readings stopped", short + more, short)]

    def _heat(self, t, found):
        now, hot = [], {}
        for key, kind, name, value in found:
            limit = self.limits[kind]
            if not limit:
                self.fired.pop(key, None)
            elif value >= limit:
                since = self.hot.get(key, (kind, t))[1]
                hot[key] = (kind, since)
                if key not in self.fired and t - since >= self.seconds - SLACK:
                    self.fired[key] = kind
                    now.append(f"{name} at {value:.0f} °C (limit {limit:g} °C)")
            elif value < limit - DROP:
                self.fired.pop(key, None)
        self.hot = hot  # a part below its limit, or without a value, starts its time over
        if not now:
            return []
        short = f"Hot for {self.seconds:g} s: " + "; ".join(now) + "."
        return [("High temperature", short + "\n\nCheck the fans and airflow, or stop what is heating it.", short)]

    def _fans(self, t, fans):
        now, stopped = [], {}
        for name, value in fans:
            if value is None:
                continue
            if value > 0:
                self.spun.add(name)
                self.fan_fired.discard(name)
            elif name in self.spun and self.fan_seconds:
                since = stopped[name] = self.stopped.get(name, t)
                if name not in self.fan_fired and t - since >= self.fan_seconds - SLACK:
                    self.fan_fired.add(name)
                    now.append(name.replace("#", ""))
        self.stopped = stopped
        if not now:
            return []
        short = f"{', '.join(now)} stopped: 0 RPM for {self.fan_seconds:g} s after spinning."
        return [("Fan stopped", short + "\n\nCheck the fan and its cable.", short)]
