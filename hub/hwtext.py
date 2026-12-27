"""What the Hardware tab says: number formats, tiles, names and the copied readings. No Tk.

`d` is HardwareMonitor.data(), `p` its latest reading. Memory and drive space are in MB (1 GB =
1024 MB, as everywhere in the Hub), rates in bytes per second.
"""
from .cards import fmt
from .readout import logging_to
from .system import LINUX, say

DASH = "-"
NO_FOLDER = say("no drive letter", "not mounted")

# names and headings of the Hardware sub-tabs (Specs is added in views\hardware.py)
SUBS = ("Overview", "Processor", "Memory", "Graphics", "Drives", "Network", "Motherboard")
TILE_LABELS = {
    "cpu": "Use", "mhz": "Speed", "processes": "Processes", "threads": "Threads", "handles": say("Handles", "Open files"),
    "uptime": "Up time", "cputemp": "CPU temp", "watts": "CPU power",
    "used": "In use", "avail": "Available", "cached": "Cached", "commit": "Committed", "pagefile": say("Page file", "Swap"),
    "pinned": "Model pinned", "ramtemp": "RAM temp",
    "space": "Used", "read": "Read", "write": "Write", "busy": "Busy", "drivetemp": "Temp",
    "down": "Receive", "up": "Send", "total_down": "Received", "total_up": "Sent", "link": "Link"}
READ_ONLY = "read-only"
NO_READINGS = "No readings yet."
NOT_LOGGING = "not logging yet"
SENSORS_TITLE = "Sensors"
COPY_BUTTON = "Copy readings"
CSV_BUTTON, SENSORS_CSV_BUTTON = "Open hardware CSV", "Open sensors CSV"
RAM_NAME, NETWORK_NAME, GPU_NAME = "System RAM", "receive and send", "GPU"
BOARD_GROUPS = ("Temperatures", "Fans", "Voltages")
SPEED_CHART, BOARD_CHART = "Speed per second", "Board temperatures"


def note(*parts):
    """The muted line beside a sub-tab's title."""
    return " · ".join(x for x in (*parts, READ_ONLY) if x)


def log_foot(d, key="log_path"):
    path = d[key]
    return d["log_error"] or d["error"] or (logging_to(path) if path else NOT_LOGGING)


def threads_heading(cores):
    return "Use per thread (%)" + (" · P = performance core (two threads each), E = efficiency core"
                                   if any(k == "E" for k, _ in cores) else "")


def switch_button(on):
    return "Sensors: on" if on else "Sensors: off"


def switch_warns(state, detail):
    """Whether what stands next to the switch is a warning."""
    return state in ("missing", "error") or (state == "on" and bool(detail))


def board_message(s):
    """Why the Motherboard sub-tab has nothing to list."""
    state, detail = (s["state"], s["detail"]) if s else ("off", "")
    return {"off": "Sensors are off. Turn them on with the switch above.",
            "starting": "Starting the sensor reader…",
            "on": say("The reader found no motherboard sensors. ", "Linux shows no motherboard sensors here. ") + detail,
            "missing": detail, "error": detail}.get(state, detail)


def over_line(tiles):
    """The Overview's copied text, from [(title, headline, second line)]."""
    return " | ".join(f"{title}: {big} · {sub}" for title, big, sub in tiles)


def rate_parts(value):
    """("12.3", "MB/s") for bytes per second."""
    if value is None:
        return DASH, ""
    if value < 1024:
        return f"{value:.0f}", "B/s"
    for unit in ("KB/s", "MB/s", "GB/s"):
        value /= 1024
        if value < 999.5 or unit == "GB/s":
            return (f"{value:.1f}" if value < 99.95 else f"{value:.0f}"), unit


def rate(value):
    return " ".join(rate_parts(value)).strip()


def size(mb):
    """Like cards.fmt, but whole GB once it is a big number (drive space)."""
    if mb is None:
        return DASH
    if mb >= 1024 * 1024:
        return f"{mb / 1024 / 1024:.2f} TB"
    if mb >= 100 * 1024:
        return f"{mb / 1024:.0f} GB"
    return fmt(mb)


def pct(value):
    return DASH if value is None else f"{value:.0f}%"


def ghz(mhz):
    return DASH if mhz is None else f"{mhz / 1000:.2f} GHz"


def count(value):
    return DASH if value is None else f"{value:,}"


def uptime(seconds):
    if seconds is None:
        return DASH
    minutes = int(max(0, seconds)) // 60
    days, hours, minutes = minutes // 1440, minutes % 1440 // 60, minutes % 60
    if days:
        return f"{days} d {hours} h"
    return f"{hours} h {minutes:02d} m" if hours else f"{minutes} min"


def tile(num, unit="", sub="", fraction=0):
    return {"num": num, "unit": unit, "sub": sub, "fraction": max(0, min(1, fraction or 0))}


def _share(part, whole):
    return part / whole if part is not None and whole else 0


# ---- a laptop's battery
def battery(p):
    """"battery 80 % · 3 h 10 m left"; "" on a desktop."""
    if p.get("battery") is None:
        return ""
    left = p.get("battery_left")
    state = "plugged in" if p.get("plugged") else f"{uptime(left)} left" if left else "on battery"
    return f"battery {p['battery']:.0f} % · {state}"


# ---- processor
def cpu_name(d):
    name = d["fixed"].get("cpu_name") or ""
    for noise in ("13th Gen ", "12th Gen ", "14th Gen ", "(R)", "(TM)", " CPU"):
        name = name.replace(noise, "")
    return name.strip()


def core_summary(cores):
    """"6 P-cores + 8 E-cores · 20 threads" from [(kind, core number)] per thread."""
    if not cores:
        return ""
    kinds = {}
    for kind, number in cores:
        kinds.setdefault(kind, set()).add(number)
    if "P" in kinds:
        text = f"{len(kinds['P'])} P-cores + {len(kinds.get('E', ()))} E-cores"
    else:
        text = f"{len(kinds.get('', ()))} cores"
    return f"{text} · {len(cores)} threads"


# ---- sensors (sensors.py): `s` is latest["sensors"], or None
def degrees(value):
    return DASH if value is None else f"{value:.0f} °C"


def reading(s):
    return (s or {}).get("reading")


def _why_not(s):
    """The line under a sensor tile that has no number."""
    state = (s or {}).get("state", "off")
    return {"off": "sensors off", "starting": "starting…", "missing": "not set up",
            "error": "sensor error"}.get(state, "not reported")


def switch_text(state, detail):
    """What stands next to the switch."""
    if state == "error":
        # longer than this squeezes the sub-tab buttons at the smallest window; the hover card has it all
        short = detail if len(detail) <= 36 else detail[:35].rstrip() + "…"
        return f"Error: {short}"
    if state == "on":
        return "On, part failed (point here)" if detail else "On"
    return {"off": "Off", "starting": "Starting…",
            "missing": "Not set up"}.get(state, state)


def temp_tile(value, s, sub="", full=100.0):
    if value is None:
        return tile(DASH, "", _why_not(s))
    return tile(f"{value:.0f}", "°C", sub, value / full)


def cpu_temp_tiles(s):
    cpu = (reading(s) or {}).get("cpu") or {}
    hot, watts, cores = cpu.get("hottest"), cpu.get("power"), cpu.get("cores_power")
    core = "" if hot is None and LINUX else f"hottest core {degrees(hot)}"
    return {"cputemp": temp_tile(cpu.get("package"), s, core),
            "watts": tile(DASH, "", _why_not(s)) if watts is None else
            tile(f"{watts:.0f}", "W", "" if cores is None else f"cores {cores:.0f} W")}


def core_temps_line(s):
    cores = ((reading(s) or {}).get("cpu") or {}).get("cores")
    if not cores:
        return ""
    return "Core temperatures (°C): " + "  ".join(
        f"{name} {DASH if value is None else f'{value:.0f}'}" for name, value in cores)


def sticks_text(s):
    dimms = (reading(s) or {}).get("dimms") or []
    return " · ".join(f"stick {n} {degrees(v)}" for n, v in dimms)


def ram_temp_tile(s):
    values = [v for _, v in (reading(s) or {}).get("dimms") or [] if v is not None]
    return temp_tile(max(values) if values else None, s, sticks_text(s), 85.0)


def ago(seconds):
    return f"{seconds:.0f} s" if seconds < 90 else uptime(seconds)


def drive_temp(s, number):
    """(°C or None, how old when the drive has been left alone since)."""
    d = ((reading(s) or {}).get("drives") or {}).get(number) or {}
    age = d.get("age")
    return d.get("temp"), f"read {ago(age)} ago" if age is not None and age > 30 else ""


def drive_temp_tile(s, number):
    value, old = drive_temp(s, number)
    return temp_tile(value, s, old, 70.0)


def rpm(value):
    return DASH if value is None else f"{value:,.0f} RPM"


def volts(value):
    return DASH if value is None else f"{value:.3f} V"


def board_rows(s):
    """(temperatures, fans, voltages), each [(name, text)]."""
    r = reading(s) or {}
    return ([(n, degrees(v)) for n, v in r.get("temps") or []],
            [(n, rpm(v)) for n, v in r.get("fans") or []],
            [(n, volts(v)) for n, v in r.get("volts") or []])


def board_line(s):
    parts = [f"{title}: " + ", ".join(f"{n} {v}" for n, v in rows)
             for title, rows in zip(("Temperatures", "Fans", "Voltages"), board_rows(s)) if rows]
    return " | ".join(parts)


def processor_tiles(p, boot):
    base = p.get("base_mhz")
    up = None if boot is None or not p else p["t"] - boot
    return {**cpu_temp_tiles(p.get("sensors")),
            "cpu": tile(DASH if p.get("cpu") is None else f"{p['cpu']:.0f}", "%", "of all threads",
                        _share(p.get("cpu"), 100)),
            "mhz": tile(DASH if p.get("mhz") is None else f"{p['mhz'] / 1000:.2f}", "GHz",
                        f"base {ghz(base)}" if base else ""),
            "processes": tile(count(p.get("processes"))),
            "threads": tile(count(p.get("threads"))),
            "handles": tile(count(p.get("handles"))),
            "uptime": tile(uptime(up), "", say("since Windows started", "since the last start"))}


def processor_line(d, p):
    up = None if d["boot"] is None else p["t"] - d["boot"]
    per = " ".join(f"{(d['cores'][i][0] if i < len(d['cores']) else '')}{i}:{v:.0f}%"
                   for i, v in enumerate(p.get("per_thread", [])))
    cpu = (reading(p.get("sensors")) or {}).get("cpu") or {}
    watts = cpu.get("power")
    heat = (f" · package {degrees(cpu['package'])}, hottest core {degrees(cpu['hottest'])}, "
            f"{DASH if watts is None else f'{watts:.0f} W'}" if cpu else "")
    cores = core_temps_line(p.get("sensors"))
    return (f"CPU {pct(p.get('cpu'))} · {ghz(p.get('mhz'))}{heat} · {count(p.get('processes'))} processes · "
            f"{count(p.get('threads'))} threads · {count(p.get('handles'))} {say('handles', 'open files')} · up {uptime(up)}"
            + (f" · per thread {per}" if per else "") + (f" · {cores}" if cores else ""))


# ---- memory
def kit_line(fixed):
    modules = fixed.get("modules")
    if not modules:
        return "RAM kit: not read yet."
    total = sum(m["size"] for m in modules) / 1024 ** 3
    kind = next((m["type"] for m in modules if m["type"]), "")
    speeds = sorted({m["speed"] for m in modules if m["speed"]})
    parts = [f"RAM kit: {total:g} GB" + (f" {kind}" if kind else "")]
    if speeds:
        parts.append("/".join(str(s) for s in speeds) + " MT/s")
    slots = fixed.get("slots")
    parts.append(f"{len(modules)} of {slots} slots used" if slots else f"{len(modules)} modules")
    kinds = sorted({(round(m["size"] / 1024 ** 3), m["maker"], m["part"]) for m in modules})
    for gb, maker, part in kinds:
        many = sum((round(m["size"] / 1024 ** 3), m["maker"], m["part"]) == (gb, maker, part) for m in modules)
        parts.append(" ".join(x for x in (f"{many} × {gb} GB", maker, part) if x))
    return " · ".join(parts)


def memory_tiles(p, pinned, model_ram):
    total, used = p.get("ram_total"), p.get("ram_used")
    commit, limit = p.get("commit"), p.get("commit_limit")
    page, page_total = p.get("pagefile"), p.get("pagefile_total")
    return {"ramtemp": ram_temp_tile(p.get("sensors")),
            "used": tile(fmt(used), "", f"of {fmt(total)}", _share(used, total)),
            "avail": tile(fmt(p.get("ram_avail")), "", "free for programs", _share(p.get("ram_avail"), total)),
            "cached": tile(fmt(p.get("ram_cached")), "", "files kept in RAM", _share(p.get("ram_cached"), total)),
            "commit": tile(fmt(commit), "", f"of {fmt(limit)} limit", _share(commit, limit)),
            "pagefile": tile(fmt(page), "", f"of {fmt(page_total)}" if page_total else "", _share(page, page_total)),
            "pinned": tile(fmt(pinned), "", "no model in RAM" if model_ram is not None and model_ram < 100
                           else f"model runners: {fmt(model_ram)} RAM", _share(pinned, total))}


def memory_line(p, pinned, model_ram):
    return (f"RAM {fmt(p.get('ram_used'))} of {fmt(p.get('ram_total'))} · available {fmt(p.get('ram_avail'))} · "
            f"cached {fmt(p.get('ram_cached'))} · committed {fmt(p.get('commit'))} of {fmt(p.get('commit_limit'))} · "
            f"{say('page file', 'swap')} {fmt(p.get('pagefile'))} of {fmt(p.get('pagefile_total'))} · model pinned {fmt(pinned)}, "
            f"model runners {fmt(model_ram)} RAM"
            + (f" · {sticks_text(p.get('sensors'))}" if sticks_text(p.get("sensors")) else ""))


# ---- drives
def disk_title(number, letters):
    return f"Disk {number} ({' '.join(letters)})" if letters else f"Disk {number}"


def volume_lines(p, number):
    """The free space of each of a drive's letters, for its hover card."""
    lines = []
    for letter in p.get("disks", {}).get(number, []):
        total, free = p["space"].get(letter, (None, None))
        if total is not None:
            lines.append(f"{letter} {size(free / 1024 ** 2)} free of {size(total / 1024 ** 2)}")
    return lines


def disk_model(number, fixed):
    disk = (fixed.get("disks") or {}).get(number)
    if not disk:
        return ""
    parts = [disk["model"], disk["kind"]]
    if disk["size"]:
        parts.append(f"{disk['size'] / 1e9:.0f} GB drive")
    return " · ".join(x for x in parts if x)


def disk_tiles(p, number):
    total, free = p.get(f"d{number}_total"), p.get(f"d{number}_free")
    used = None if total is None else total - free
    busy = p.get(f"d{number}_busy")
    read, write = rate_parts(p.get(f"d{number}_read")), rate_parts(p.get(f"d{number}_write"))
    return {"drivetemp": drive_temp_tile(p.get("sensors"), number),
            "space": tile(size(used), "", f"{size(free)} free" if total else NO_FOLDER,
                          _share(used, total)),
            "read": tile(*read),
            "write": tile(*write),
            "busy": tile(DASH if busy is None else f"{busy:.0f}", "%", "of the time active", _share(busy, 100))}


HEALTH_NAMES = {"ok": "OK", "warning": "Warning", "bad": "Bad"}


def decimal_amount(n):
    """Bytes as drive makers count them: TB (10^12) with one decimal from 1,000 GB up, else whole GB (10^9)."""
    if n is None:
        return DASH
    return f"{n / 1e12:,.1f} TB" if n >= 999.5e9 else f"{n / 1e9:,.0f} GB"  # "1,000 GB" reads as 1.0 TB


def disk_health(d, p, number):
    """(level or None, [lines]) for a drive's health block: the level and Windows' word, the drive's
    own values, its problem counters. Only what the drive reports. `d` is HardwareMonitor.data()."""
    from .drivehealth import windows_name
    level, reasons = (p.get("drive_health") or {}).get(number, (None, []))
    windows = windows_name((d.get("windows_health") or {}).get(number))
    drive = ((reading(p.get("sensors")) or {}).get("drives") or {}).get(number) or {}
    health = drive.get("health")
    head = f"Health: {HEALTH_NAMES[level]}" if level else "Health: -"
    if reasons:
        head += f" ({'; '.join(reasons)})"
    said = []
    if windows:
        said.append(f"Windows: {windows}")
    if health and health["status"] and health["status"] != "Unknown":
        said.append(f"own check: {health['status']}")
    lines = [head + (" · " + ", ".join(said) if said else "")]
    if not health:
        state = (p.get("sensors") or {}).get("state", "off")
        lines.append("The drive tells the system nothing about its health." if LINUX else "Switch Sensors on for the drive's own values." if state == "off"
                     else "The drive's own values aren't read yet." if not reading(p.get("sensors"))
                     else "The drive gives no health values.")
        return level, lines
    values = []
    if drive.get("life") is not None and health["ssd"]:
        values.append(f"life {drive['life']:.0f} % left")
    if drive.get("hours") is not None:
        values.append(f"{drive['hours']:,.0f} h powered on")
    if drive.get("cycles") is not None:
        values.append(f"{drive['cycles']:,.0f} power-ons")
    for key, what in (("written", "written"), ("read", "read")):
        if drive.get(key) is not None:
            values.append(f"{decimal_amount(drive[key])} {what}")
    if values:
        lines.append(values[0][:1].upper() + " · ".join(values)[1:])
    counters = [f"{what} {health['raw'][n]:,.0f}" for n, what in
                ((5, "reallocated"), (196, "reallocation events"), (197, "pending"), (198, "uncorrectable"))
                if n in health["raw"]]
    if counters:
        lines.append("Problem counters: " + ", ".join(counters))
    return level, lines


def drives_line(d, p):
    parts = []
    for number, letters in p.get("disks", {}).items():
        total, free = p.get(f"d{number}_total"), p.get(f"d{number}_free")
        model = disk_model(number, d["fixed"])
        space = f"{size(total - free)} used, {size(free)} free" if total is not None else NO_FOLDER
        value, old = drive_temp(p.get("sensors"), number)
        heat = "" if value is None else f", {degrees(value)}" + (f" ({old})" if old else "")
        parts.append(f"{disk_title(number, letters)}{' ' + model if model else ''}: {space}, read "
                     f"{rate(p.get(f'd{number}_read'))}, write {rate(p.get(f'd{number}_write'))}, busy "
                     f"{pct(p.get(f'd{number}_busy'))}{heat}")
    return " | ".join(parts)


# ---- network
def link(mbps):
    if not mbps:
        return DASH
    return f"{mbps / 1000:g} Gbps" if mbps >= 1000 else f"{mbps} Mbps"


def adapter_line(d, p):
    name = p.get("adapter")
    if not name:
        return "No network adapter found."
    hardware = (d["fixed"].get("adapters") or {}).get(name, "")
    state = "connected" if p.get("link", {}).get("up") else "not connected"
    return " · ".join(x for x in (name, hardware, state) if x)


def network_tiles(p):
    down, up = p.get("totals", (None, None))
    speed = p.get("link", {}).get("speed")

    def total(value):
        return tile(DASH if value is None else size(value / 1024 ** 2), "", "since Praetorium opened")

    return {"down": tile(*rate_parts(p.get("net_down")), sub="receiving"),
            "up": tile(*rate_parts(p.get("net_up")), sub="sending"),
            "total_down": total(down), "total_up": total(up),
            "link": tile(link(speed), "", "not told for Wi-Fi" if LINUX and not speed and p.get("link", {}).get("up") else "link speed")}


def network_line(d, p):
    down, up = p.get("totals", (0, 0))
    return (f"{adapter_line(d, p)} · link {link(p.get('link', {}).get('speed'))} · receive "
            f"{rate(p.get('net_down'))} · send {rate(p.get('net_up'))} · since Praetorium opened: received "
            f"{size(down / 1024 ** 2)}, sent {size(up / 1024 ** 2)}")


# ---- overview: (headline, second line) per piece
def over_processor(p):
    cpu = (reading(p.get("sensors")) or {}).get("cpu") or {}
    heat = "" if cpu.get("package") is None else f" · {degrees(cpu['package'])}"
    watts = "" if cpu.get("power") is None else f" · {cpu['power']:.0f} W"
    return f"{pct(p.get('cpu'))} · {ghz(p.get('mhz'))}{heat}", f"{count(p.get('processes'))} processes{watts}"


def over_memory(p):
    sticks = [v for _, v in (reading(p.get("sensors")) or {}).get("dimms") or [] if v is not None]
    heat = f" · {degrees(max(sticks))}" if sticks else ""
    return (f"{fmt(p.get('ram_used'))} of {fmt(p.get('ram_total'))}",
            f"{fmt(p.get('ram_avail'))} available{heat}")


def over_graphics(g, vram_used, vram_total, name="VRAM", absent=()):
    g = g or {}
    temp = DASH if g.get("temp") is None else f"{g['temp']} °C"
    power = DASH if g.get("power") is None else f"{g['power']:.0f} W"
    vram = f"{name} {fmt(vram_used)} of {fmt(vram_total)}" if vram_used is not None else f"{name} -"
    said = (("util", pct(g.get("util"))), ("temp", temp), ("power", power))
    return " · ".join(text for key, text in said if key not in absent), vram


def over_disk(p, number):
    total, free = p.get(f"d{number}_total"), p.get(f"d{number}_free")
    space = f"{size(free)} free of {size(total)}" if total is not None else NO_FOLDER
    value, old = drive_temp(p.get("sensors"), number)
    heat = "" if value is None else f" · {degrees(value)}" + (" (idle)" if old else "")
    return (f"busy {pct(p.get(f'd{number}_busy'))}{heat}",
            f"read {rate(p.get(f'd{number}_read'))} · write {rate(p.get(f'd{number}_write'))} · {space}")


def over_network(p):
    speed = p.get("link", {}).get("speed")
    return (f"↓ {rate(p.get('net_down'))}  ↑ {rate(p.get('net_up'))}",
            f"{p.get('adapter') or 'no adapter'} · {link(speed)}" if speed or not LINUX else p.get("adapter") or "no adapter")
