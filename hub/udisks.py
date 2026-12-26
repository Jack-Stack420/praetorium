"""Linux: what the drives say about their own health, from UDisks2, the system's drive service. No admin rights, read-only.

The service asks the drives itself every ten minutes (a sleeping hard disk is left asleep) and keeps the answer; only that
kept answer is read here. Praetorium never makes it ask, starts no self-test and keeps no serial number. Needs python3-gi.
"""
NAME, TOP = "org.freedesktop.UDisks2", "/org/freedesktop/UDisks2"
ATA, NVME, BLOCK = f"{NAME}.Drive.Ata", f"{NAME}.NVMe.Controller", f"{NAME}.Block"
CALL_MS = 5000
COUNTERS = (5, 196, 197, 198)  # those drivehealth.judge() and the Drives page know
# of an NVMe drive's critical warnings. "temperature" has a warning of its own (heat.py)
NVME_BAD, NVME_CAUTION = {"degraded", "readonly"}, {"spare", "volatile_mem", "pmr_readonly"}


def ask(path, interface, method, *values):
    """One question to the service. Raises GLib.Error."""
    from gi.repository import Gio, GLib
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    bus.set_exit_on_close(False)  # or this program would end with that connection
    return bus.call_sync(NAME, path, interface, method, *(values or [None]), None, Gio.DBusCallFlags.NONE, CALL_MS, None).unpack()[0]


def _options():
    from gi.repository import GLib
    return GLib.Variant("(a{sv})", ({},))


def ata(drive, attributes):
    """The values of a SATA drive, as sensors.parse() gives them, from its properties and its SMART attributes."""
    raw, cycles = {}, None
    for number, _, _, _, _, _, count, _, _ in attributes:
        if number in COUNTERS and count >= 0:
            raw[number] = count
        elif number == 12 and count >= 0:
            cycles = count
    secs = drive.get("SmartPowerOnSeconds") or 0
    # how worn an SSD is and what it has written each maker counts in its own way: left out rather than guessed
    return {"life": None, "hours": secs // 3600 if secs else None, "cycles": cycles, "written": None, "read": None,
            "health": {"status": "Bad" if drive.get("SmartFailing") else "Good", "ssd": False, "nvme": False, "raw": raw}}


def nvme(drive, log):
    warnings = set(drive.get("SmartCriticalWarning") or ())
    status = "Bad" if warnings & NVME_BAD else "Caution" if warnings & NVME_CAUTION else "Good"
    used = log.get("percent_used")
    raw = {198: log["media_errors"]} if log.get("media_errors") is not None else {}
    return {"life": None if used is None else max(0, 100 - used), "hours": drive.get("SmartPowerOnHours") or None,
            "cycles": log.get("power_cycles"), "written": log.get("total_data_written"), "read": log.get("total_data_read"),
            "health": {"status": status, "ssd": True, "nvme": True, "raw": raw}}


def read(ask=ask, options=_options):
    """{drive name ("sda", "nvme0n1"): its values} for the drives that say something. Raises if there is no such service."""
    things = ask(TOP, "org.freedesktop.DBus.ObjectManager", "GetManagedObjects")
    out = {}
    for path, parts in things.items():
        block = parts.get(BLOCK)
        if not block or f"{NAME}.Partition" in parts:
            continue
        drive = things.get(block.get("Drive"), {})
        name = bytes(block.get("Device", b"")).rstrip(b"\0").decode("utf-8", "replace").removeprefix("/dev/")
        try:
            if drive.get(ATA, {}).get("SmartUpdated"):  # 0: never asked, or it can't say
                out[name] = ata(drive[ATA], ask(block["Drive"], ATA, "SmartGetAttributes", options()))
            elif drive.get(NVME, {}).get("SmartUpdated"):
                out[name] = nvme(drive[NVME], ask(block["Drive"], NVME, "SmartGetAttributes", options()))
        except Exception:  # this one doesn't answer: the others may
            continue
    return out
