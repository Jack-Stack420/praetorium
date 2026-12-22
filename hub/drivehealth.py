"""Drive health: the rule, and one warning when a drive gets worse (no Tk; reads no hardware).

The values come from the sensor reader (the library's stored SMART data, see sensors.parse) and from
Windows' own health of each physical disk (MSFT_PhysicalDisk.HealthStatus, winperf.drive_health).

    Bad      Windows says Unhealthy, or the drive's own check says Bad.
    Warning  pending (197) or uncorrectable (198) above 0, the reallocated count (5) higher than when
             Praetorium first saw the drive, SSD life below 10 %, or the drive's own check says Caution.
    OK       everything else. The library's "Unknown" (it doesn't judge hard disks) is left out.

DriveHealth.update() returns the levels to show and the alerts to queue: one when a drive moves up to
Warning or Bad, none while it stays there; a drive that comes back to OK can warn again. The level
warned at and the first reallocated count are kept in `hub-drive-health.json` (in the logs folder), so a
restart doesn't warn again. A drive is known by its number and model, never its serial.
"""
import json
import os

LEVELS = ("ok", "warning", "bad")
NAMES = {"ok": "OK", "warning": "Warning", "bad": "Bad"}
LOW_LIFE = 10  # % of an SSD's life left
WINDOWS = {0: "Healthy", 1: "Warning", 2: "Unhealthy", 5: "Unknown"}  # MSFT_PhysicalDisk.HealthStatus
FILE = "hub-drive-health.json"


def windows_name(status):
    return WINDOWS.get(status, "") if status is not None else ""


def judge(drive, windows, first_realloc=None):
    """(level, [reasons]) for one drive. `drive` is the drive's entry of sensors.parse (or None
    without a reading), `windows` its HealthStatus or None, `first_realloc` the reallocated count
    first seen. Level None: nothing is known."""
    bad, warn = [], []
    if windows == 2:
        bad.append("Windows reports the drive as unhealthy")
    health = (drive or {}).get("health")
    if health:
        status, raw = health["status"], health["raw"]
        if status == "Bad":
            bad.append("the drive's own check failed")
        elif status == "Caution":
            warn.append("the drive's own check says caution")
        for attribute, what in ((197, "pending sectors"), (198, "uncorrectable sectors")):
            if (raw.get(attribute) or 0) > 0:
                warn.append(f"{what}: {raw[attribute]:,.0f}")
        realloc = raw.get(5)
        if realloc is not None and first_realloc is not None and realloc > first_realloc:
            warn.append(f"reallocated sectors rose from {first_realloc:,.0f} to {realloc:,.0f}")
        life = drive.get("life")
        if health["ssd"] and life is not None and life < LOW_LIFE:
            warn.append(f"SSD life {life:.0f} % left")
    if bad:
        return "bad", bad + warn
    if warn:
        return "warning", warn
    if health or windows in (0, 1):
        return "ok", []
    return None, []


class DriveHealth:
    def __init__(self, folder):
        self.path = os.path.join(folder, FILE) if folder else None
        self.kept = self._load()  # key -> {"realloc": first count or None, "level": level warned at}

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            return {k: v for k, v in data.items() if isinstance(v, dict)}
        except (OSError, ValueError, TypeError):
            return {}

    def _save(self):
        if not self.path:
            return
        try:
            temp = self.path + ".tmp"
            with open(temp, "w", encoding="utf-8") as f:
                json.dump(self.kept, f, indent=1, sort_keys=True)
            os.replace(temp, self.path)
        except OSError:  # warned again after a restart, at worst
            pass

    @staticmethod
    def key(number, model):
        return f"{number}:{(model or '').strip()}"

    def update(self, drives, windows, models, letters):
        """`drives` is sensors.parse's drives ({} with the Sensors switch off), `windows` {drive
        number: HealthStatus}, `models` {number: model name}, `letters` {number: ["C:"]}.
        Returns ({number: (level, reasons)}, [alerts])."""
        shown, alerts, changed = {}, [], False
        for number in sorted(set(drives) | set(windows)):
            drive = drives.get(number)
            key = self.key(number, models.get(number) or (drive or {}).get("name"))
            kept = self.kept.get(key, {})
            realloc = ((drive or {}).get("health") or {}).get("raw", {}).get(5)
            if realloc is not None and kept.get("realloc") is None:
                kept = dict(kept, realloc=realloc)
                changed = True
            level, reasons = judge(drive, windows.get(number), kept.get("realloc"))
            if level is None:
                continue
            shown[number] = (level, reasons)
            before = kept.get("level", "ok")
            if level == "ok" and not (drive or {}).get("health"):
                pass  # Windows alone says healthy: the drive's own values may still be bad
            elif level != before:
                if LEVELS.index(level) > LEVELS.index(before):
                    alerts.append(self._alert(number, letters.get(number), level, reasons))
                kept = dict(kept, level=level)
                changed = True
            self.kept[key] = kept
        if changed:
            self._save()
        return shown, alerts

    @staticmethod
    def _alert(number, letters, level, reasons):
        where = f" ({' '.join(letters)})" if letters else ""
        said = "; ".join(reasons)
        short = f"Disk {number}{where}: {NAMES[level]}. {said[:1].upper()}{said[1:]}."
        more = ("\n\nBack up what is on it. The Hardware tab's Drives page shows its values."
                if level == "bad" else "\n\nKeep a backup, and watch it on the Hardware tab's Drives page.")
        return ("Drive health", short + more, short)
