"""What the GPU, Traffic, Agents and Settings pages say: banners, table cells, copied text and the
settings checks. No Tk (as readout.py for Models).
"""
import datetime as dt
import os

from . import cards, settings
from .agentlog import TOKENS
from .claude_logs import HOME as CLAUDE_HOME
from .codex_logs import HOME as CODEX_HOME
from .gpu import HARDWARE, LABELS as GPU_LABELS, reason_names
from .readout import logging_to
from .system import say


# ---- GPU
def can_not_alert(absent):
    """A chip that tells neither its temperature nor why it is slow has nothing to warn about."""
    return "temp" in absent and "reasons" in absent


def gpu_status(d, alert, absent=()):
    """("critical" | "waiting" | "serious" | "warning" | "good", headline, detail) for the banner.
    `d` is GpuMonitor.data(), `alert` its GpuAlert (a temperature of 0 means that rule is off),
    `absent` the readings this chip never gives."""
    p, hot = d["latest"], alert.temp
    if d["error"]:
        return "critical", "GPU readings unavailable.", d["error"] + " The rest of Praetorium is not affected."
    if p is None:
        return "waiting", "Waiting for data…", ""
    slow = (p["reasons"] or 0) & HARDWARE
    if slow:
        return "serious", "The GPU is slowing itself down", f"({', '.join(reason_names(slow))})."
    if hot and p["temp"] is not None and p["temp"] >= hot:
        return "warning", "GPU is hot", f"({p['temp']} °C; the alert is set at {hot:g} °C)."
    missing = [GPU_LABELS[k] for k, v in p.items() if v is None and k in GPU_LABELS and k not in absent]
    if missing:
        return "warning", "Some readings failed.", "Not reported: " + ", ".join(missing) + "."
    return "good", "GPU OK.", "" if can_not_alert(absent) else cards.gpu_alert_text(alert)


def gpu_foot(d):
    """`d` is GpuMonitor.data()."""
    return d["log_error"] or (logging_to(d["log_path"]) if d["log_path"] else "not logging yet")


# what each throttle reason bit means, in plain words (Classic's Graphics page)
PLAIN_REASONS = {0x1: "idle, nothing is asking for speed", 0x2: "held by an application clock setting",
                 0x4: "held at its power limit", 0x8: "hardware slowdown, protecting itself",
                 0x10: "kept in step with another GPU", 0x20: "stepping its clocks down as it warms (normal)",
                 0x40: "too hot, protecting itself", 0x80: "power brake, asked to slow by the power supply",
                 0x100: "held by the display clock"}


def slowdown_line(bits):
    """The throttle reason in plain words."""
    if bits is None:
        return "Why slower: -"
    said = [text for bit, text in PLAIN_REASONS.items() if bits & bit]
    return "Why slower: " + ("; ".join(said) if said else "it isn't, it runs as fast as it is asked")


def _mhz(value):
    return f"{value:,.0f}"


def gpu_memory(d):
    """"8 GB VRAM"; for one inside the processor whose memory it really is. `d` is its details()."""
    own = f"{d['vram'] / 1024 ** 3:.0f} GB" if d["vram"] >= 1024 ** 3 else f"{d['vram'] / 1024 ** 2:.0f} MB"
    if not d.get("builtin"):
        return f"{own} VRAM"
    more = f", up to {d['shared'] / 1024 ** 3:.0f} GB more when needed" if d.get("shared") else ""
    return f"no memory of its own: {own} of system RAM set aside for it{more}"


def gpu_detail_lines(detail, p):
    """[(key, text)] of the Graphics page's detail lines; a line the card gives nothing for is left out.
    `detail` is GpuMonitor.data()["detail"], `p` the latest reading."""
    d, p = detail or {}, p or {}
    out = []
    fans = []
    for i, (share, rpm) in enumerate(d.get("fan_speeds") or [], 1):
        said = [x for x in ("" if share is None else f"{share} %", "" if rpm is None else f"{rpm:,} RPM") if x]
        if said:
            fans.append(f"fan {i} " + " · ".join(said))
    if fans:
        out.append(("fans", "Fans: " + ", ".join(fans)))
    clocks = []
    for key, top, name in (("gfx", "max_gfx", "core"), ("mem", "max_mem", "memory")):
        if d.get(top) and p.get(key) is not None:
            clocks.append(f"{name} {_mhz(p[key])} of {_mhz(d[top])} MHz max")
    if clocks:
        out.append(("clocks", "Clocks: " + ", ".join(clocks)))
    power, limit, default = p.get("power"), p.get("limit"), d.get("default_limit")
    if default and power is not None:
        out.append(("power", f"Power: {power:.0f} W" + (f" of {limit:.0f} W limit" if limit else "")
                    + f" (default limit {default:.0f} W)"))
    card = []
    if d.get("driver"):
        card.append(f"Driver {d['driver']}")
    link, top = d.get("link"), d.get("pcie_max")
    if link or top:
        pcie = "PCIe " + ", ".join(x for x in (f"{link[0]}.0 x{link[1]} now" if link else "",
                                               f"{top[0]}.0 x{top[1]} max" if top else "") if x)
        card.append(pcie)
    if d.get("vram"):
        card.append(gpu_memory(d))
    if card:
        out.append(("card", " · ".join(card)))
    return out


def readings_line(p, absent=()):
    """The current readings as one line of text."""
    def n(key, unit):
        return "-" if p[key] is None else f"{p[key]:.0f} {unit}"

    power = "-" if p["power"] is None else f"{p['power']:.1f}"
    limit = "-" if p["limit"] is None else f"{p['limit']:.0f}"
    reasons = "-" if p["reasons"] is None else ", ".join(reason_names(p["reasons"])) or "none"
    if absent:  # only what this chip has
        found = (("temp", n("temp", "°C")), ("power", f"{power} W" if "limit" in absent else f"{power}/{limit} W"),
                 ("gfx", "core " + n("gfx", "MHz")), ("mem", "memory " + n("mem", "MHz")), ("fan", "fan " + n("fan", "%")),
                 ("util", "utilisation " + n("util", "%")), ("reasons", "throttle: " + reasons))
        return " · ".join(text for key, text in found if key not in absent)
    return (f"{n('temp', '°C')} · {power}/{limit} W · core {n('gfx', 'MHz')} · memory {n('mem', 'MHz')} · "
            f"fan {n('fan', '%')} · utilisation {n('util', '%')} · throttle: {reasons}")


def gpu_tiles(p, builtin=False):
    """The six tiles from a reading: {key: {"num", "unit", "sub", "fraction"}}."""
    temp, slow, power, limit = p.get("temp"), p.get("slow_temp"), p.get("power"), p.get("limit")
    fan, util = p.get("fan"), p.get("util")

    def tile(value, unit, sub, fraction=0):
        return {"num": "-" if value is None else f"{value:.0f}", "unit": unit, "sub": sub,
                "fraction": max(0, min(1, fraction))}

    return {
        "temp": tile(temp, "°C", f"slows down at {slow} °C" if slow else "",
                     temp / (slow or 100) if temp is not None else 0),
        "power": tile(power, "W", f"of {limit:.0f} W limit" if limit else "the whole processor" if builtin else "",
                      power / limit if power is not None and limit else 0),
        "gfx": tile(p.get("gfx"), "MHz", "graphics"),
        "mem": tile(p.get("mem"), "MHz", "memory"),
        "fan": tile(fan, "%", "stops when cool", (fan or 0) / 100),
        "util": tile(util, "%", "of the time busy", (util or 0) / 100),
    }


# ---- Traffic
SHOWN = 200  # newest rows in the table (the CSV has them all)
TRAFFIC_HEADINGS = ["Started", "Program", "Model", "Prompt (cached)", "Reply", "Read tok/s", "Write tok/s",
                    "Seconds", "Status"]
NO_TOTALS = {"requests": 0, "programs": [], "write_tps": None, "cancelled": 0}


def _text(value, form="{:,}"):
    return "-" if value is None else form.format(value)


def request_cells(row):
    prompt = _text(row["prompt"])
    if row["cached"] is not None:
        prompt += f" ({row['cached']:,})"
    when = "-" if row["start"] is None else dt.datetime.fromtimestamp(row["start"]).strftime("%H:%M:%S")
    return (when, row["program"] or "-", row["model"] or "-", prompt, _text(row["reply"]),
            _text(row["read_tps"], "{:.1f}"), _text(row["write_tps"], "{:.1f}"),
            _text(row["duration"], "{:.1f}"), row["status"])


def programs(row):
    """The programs of a request: "a + b" means both were connected."""
    return row["program"].split(" + ") if row["program"] else []


def watching_line(llama_log):
    return (say("Watching Ollama's server.log", "Watching Ollama's log (the system journal, or ~/.ollama/logs/server.log)")
            + (f" and llama-server's log {os.path.basename(llama_log)}" if llama_log else
               ". No llama-server log (only a server started by Praetorium has one).")
            + "  Two programs joined by + were both connected.")


def requests_foot(d):
    """`d` is TrafficMonitor.data()."""
    return d["log_error"] or (logging_to(d["log_path"]) if d["log_path"] else "No requests yet.")


def tsv(headings, rows):
    """A table as text that pastes into a spreadsheet."""
    return "\n".join("\t".join(str(v).replace("\t", " ") for v in row) for row in [headings, *rows])


# ---- Agents
ACTIVE = ("busy", "running")
WINDOW_NAMES = {300: "5-hour", 10080: "weekly"}
LIMIT_NAMES = {"primary": "5-hour limit", "secondary": "weekly limit"}
LOG_FOLDERS = {"Claude Code": os.path.join(CLAUDE_HOME, "projects"), "Codex": os.path.join(CODEX_HOME, "sessions")}
RUN_HEADINGS = ["Ended", "Agent", "Project folder", "Session", "Model", "Took", "Output", "All tokens", "Result"]
PRIVACY = "Only times, token counts, models, folders and error codes are kept; never prompts, replies or titles. "


def span(seconds):
    seconds = max(0, int(seconds))
    if seconds < 3600:
        return f"{seconds // 60}:{seconds % 60:02d}"
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} m"


def clock(t, now):
    """The time, with the date if it isn't today."""
    when = dt.datetime.fromtimestamp(t)
    same = when.date() == dt.date.fromtimestamp(now)
    return when.strftime("%H:%M" if same else "%d %b %H:%M")


def claude_refusal(c, now):
    r = c["refusal"]
    if not r:
        return "No limit refusal in the last 7 days."
    text = f"Last limit refusal: {clock(r['time'], now)}"
    text += f" ({r['limit'].replace('_', '-')} limit)" if r["limit"] else f" ({r['error']})"
    if r["resets_at"]:
        text += f", resets {clock(r['resets_at'], now)}"
    return text


def codex_line(c, now):
    """Codex's tokens today, its plan and its last refusal."""
    text = f"Today: {sum(c['today_tokens'].values()):,} tokens"
    limits = c["limits"]
    if limits and limits["plan"]:
        text += f" · plan {limits['plan']}"
    r = c["refusal"]
    if r:
        name = LIMIT_NAMES.get(r["limit"], r["limit"] or r["error"])
        text += f" · last limit refusal {clock(r['time'], now)} ({name})"
    return text


def codex_readings(c):
    """{"5-hour": reading or None, "weekly": ...} from the newest logged plan percentages."""
    found = dict.fromkeys(WINDOW_NAMES.values())
    for w in (c["limits"] or {}).get("windows", []):
        name = WINDOW_NAMES.get(w["minutes"])
        if name:
            found[name] = w
    return found


def codex_reading_sub(c, w, now):
    """The line under a Codex limit's percentage."""
    sub = f"as of {clock(c['limits']['time'], now)}"
    if w["resets_at"]:
        sub += (f" · resets {clock(w['resets_at'], now)}" if w["resets_at"] > now
                else f" · reset {clock(w['resets_at'], now)}")
    return sub


def budget_used(c):
    """Tokens of the current 5-hour window that count against the budget."""
    return sum(c["window_tokens"][k] for k in TOKENS if k != "cache_read")


def sessions_pill(sessions, agent):
    mine = [s for s in sessions if s["agent"] == agent and s["state"] != "closed"]
    if not mine:
        return "no open session"
    busy = sum(s["state"] in ACTIVE for s in mine)
    return f"{len(mine)} open · " + (f"{busy} busy" if busy else "idle")


def session_cells(s, now):
    running = s["run_start"] is not None and s["state"] != "closed"
    return (s["agent"], s["project"] or "-", s["session"][:8], s["state"], s["model"] or "-",
            span(now - s["run_start"]) if running else "-", f"{s['today']:,}",
            clock(s["last"], now) if s["last"] else "-")


def run_cells(r, now):
    return (clock(r["end"], now), r["agent"], r["project"] or "-", r["session"][:8], r["model"] or "-",
            span(r["duration"]), f"{r['output']:,}", f"{sum(r[k] for k in TOKENS):,}", r["result"])


def agents_foot(d):
    """`d` is AgentMonitor.data()."""
    path = d["log_path"]
    return d["log_error"] or (PRIVACY + (f"Logging to logs{say(chr(92), '/')}{os.path.basename(path)}" if path
                                         else "No run has ended since Praetorium opened."))


# ---- Settings
# (heading, colour, [(setting, label, unit)])
GROUPS = [
    ("GPU alert", "GPU", [("gpu_alert_temp_c", "Alert at or above", "°C"),
                              ("gpu_alert_seconds", "For this long in a row", "seconds"),
                              ("gpu_alert_rearm_c", "Re-arm below", "°C")]),
    ("Claude Code", "Agents", [("claude_long_run_minutes", "Long run alert after", "minutes"),
                                ("claude_token_budget", "Budget per window", "tokens")]),
    ("Codex", "TEAL", [("codex_long_run_minutes", "Long run alert after", "minutes"),
                          ("codex_limit_warn_pct", "Warn when a limit is at", "%"),
                          ("codex_limit_high_pct", "Warn again at", "%")]),
    ("Heat and fan warnings", "Hardware", [("cpu_alert_temp_c", "Processor at or above", "°C"),
                                          ("ram_alert_temp_c", "RAM stick at or above", "°C"),
                                          ("ssd_alert_temp_c", "SSD at or above", "°C"),
                                          ("hdd_alert_temp_c", "Hard disk at or above", "°C"),
                                          ("board_alert_temp_c", "Motherboard at or above", "°C"),
                                          ("heat_alert_seconds", "Heat held for", "seconds"),
                                          ("fan_stop_alert_seconds", "Fan stopped for", "seconds")]),
]
WIDE = ("Heat and fan warnings",)  # groups on a row of their own, their fields in columns
WIDE_COLUMNS = 3
KEYS = [key for _, _, fields in GROUPS for key, _, _ in fields]
LABELS = {key: label for _, _, fields in GROUPS for key, label, _ in fields}
NOTES = {"GPU alert": "A temperature of 0 turns the temperature rule off; a hardware slowdown still alerts.",
         "Claude Code": "The budget counts input, cache writes and output, not cache reads. 0 = off.",
         "Codex": "0 turns that alert off.",
         "Heat and fan warnings": say("Needs the Sensors switch. ", "") + "0 turns that warning off. A part warns again only "
                                  "after cooling 5 °C below its limit."}


def groups(machine):
    """GROUPS without what this computer (machine.Machine) can't warn about."""
    out = []
    for heading, color, fields in GROUPS:
        if heading == "GPU alert" and (not machine.graphics.live or can_not_alert(machine.graphics.absent)):
            continue
        out.append((heading, color, [f for f in fields if f[0] != "fan_stop_alert_seconds" or not machine.fans_rest]))
    return out


def group_note(heading, machine):
    if heading == "GPU alert" and "reasons" in machine.graphics.absent:
        return "A temperature of 0 turns the alert off."
    return NOTES[heading]


SAVED_APPLY = "Saved numbers apply right away, no restart needed."
DEFAULTS_FILLED = "The defaults are filled in. Click Save to use them."
NOTHING_CHANGED = "Nothing had changed."


def number_text(value):
    return str(int(value)) if value == int(value) else f"{value:g}"


def parse(key, text):
    """The number typed in a field; ValueError with a message if it can't be used."""
    try:
        value = float(text.strip().replace(",", ""))
        value = int(value) if value == int(value) else value
    except (ValueError, OverflowError):
        raise ValueError(f"{LABELS[key]}: type a number.") from None
    if not settings.valid(key, value):
        least = "above 0" if key in settings.POSITIVE else "0 or more"
        raise ValueError(f"{LABELS[key]}: it must be {least}.")
    return value


def parse_all(texts):
    """({key: number}, [keys that can't be used], [why]) for the typed settings."""
    values, bad, problems = {}, [], []
    for key in KEYS:
        try:
            values[key] = parse(key, texts[key])
        except ValueError as e:
            bad.append(key)
            problems.append(str(e))
    return values, bad, problems


def nothing_saved(problems):
    return "Nothing saved. " + " ".join(problems)


def saved_line(changes):
    """`changes`: the numbers written."""
    def mid_sentence(label):  # "SSD ..." and "RAM ..." keep their capitals
        return label[0].lower() + label[1:] if label[1:2].islower() else label

    names = ", ".join(f"{mid_sentence(LABELS[k])} = {number_text(v)}" for k, v in changes.items())
    return f"Saved and in use now: {names}."


def not_saved(error):
    return f"Not saved: {type(error).__name__}. Is hub-settings.json open or read-only?"
