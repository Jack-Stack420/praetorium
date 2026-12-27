"""What the hover cards say, from live readings and settings. No Tk.

Each function returns (title, text, example or None).
"""
import datetime as dt

from .agentlog import TOKENS
from .gpu import HARDWARE, GpuAlert, reason_names
from .system import LINUX, say
from .tuning import OVERFLOW_MB


def fmt(mb):
    if mb is None:
        return "-"
    if mb < 1024:
        return f"{round(mb)} MB"
    return f"{mb / 1024:.1f} GB" if mb >= 10240 else f"{mb / 1024:.2f} GB"


def ram_limit(mb):
    """The label of a chart's RAM line. The total is what the system can use, a little under the sticks' size
    (the firmware keeps some); the installed size is on the Memory and Specs pages."""
    return f"{fmt(mb)} usable" if mb else ""


def _clock(t):
    return dt.datetime.fromtimestamp(t).strftime("%H:%M")


# ---- header
def status(text, line):
    """`text` is the core's full status line; `line` what the chip says (with the time it has been up)."""
    return ("What is running", f"{text}\n\nThe model Praetorium started, or found running. A green square means "
                               "it is ready to chat.", line if line != text else None)


def start():
    return ("Start a profile", "Pick a model found on this PC. Only one model runs at a time, so starting one stops "
                               "the other first.", None)


def stop(running):
    return ("Stop", "Stops the running model and closes its chat window.",
            f"Running: {running.name}" if running else "Nothing is running.")


def chat(running):
    if running and running.kind == "ollama":
        text = f"Opens a {say('PowerShell', 'terminal')} window running `ollama run` for this model."
    elif running:
        text = f"Opens the chat page on http://127.0.0.1:{running.port} in its own Chrome window."
    else:
        text = "Opens a chat with the running model: a Chrome window for llama.cpp, " + say("PowerShell for Ollama.", "a terminal for Ollama.")
    return "Open chat", text, None


def logs(folder):
    return ("Logs folder", f"Opens {folder}: the memory, GPU, request and agent-run CSVs and the server logs.",
            None)


def settings():
    return "Settings", "The numbers behind the alerts. Saved changes apply right away.", None


# ---- Models
def copy_command():
    return ("Copy command", "Copies the selected profile's command, so you can run it yourself in a terminal.",
            None)


def server_log():
    return ("Open server log", "Opens the selected profile's latest llama-server log, or Ollama's server.log, "
            + say("in Notepad.", "in the text editor. When Ollama runs as a service it writes to the system journal instead; "
                                 "journalctl -u ollama  shows that."), None)


def vram(point, total, builtin=False):
    example = f"{fmt(point['gd'])} of {fmt(total)} used, {fmt(max(0, total - point['gd']))} free." if point else None
    if builtin:
        return ("GPU memory", "This graphics chip is part of the processor and has no memory of its own. This is the part of "
                              "the system RAM set aside for it at start (its size is a firmware setting), used by all "
                              "programs. It can borrow more: see Shared GPU.", example)
    return ("GPU VRAM", "Memory on the graphics card, used by all programs. A model must fit here to run at "
                        "full speed.", example)


def shared(point, excess, builtin=False):
    if builtin:
        return ("Shared GPU memory", "More system RAM the graphics chip has borrowed, beside the part set aside for it. Both are "
                                     "the same memory sticks, so using it is normal and no slower.",
                f"All programs: {fmt(point['gs'])}. Model runners: {fmt(point['ms'])}." if point else None)
    text = (f"System RAM that {say('Windows', 'Linux')} lets the GPU use. Weights a model pins there on purpose (--load-mode none) "
            f"are not overflow. Praetorium warns when the model has more than {fmt(OVERFLOW_MB)} beyond that.")
    example = None
    if point:
        pinned = max(0, point["ms"] - excess)
        example = (f"All programs: {fmt(point['gs'])}. Model runners: {fmt(point['ms'])}, of which "
                   f"{fmt(pinned)} pinned on purpose and {fmt(excess)} beyond that"
                   + (" → it has spilled out of VRAM." if excess > OVERFLOW_MB else " → nothing has spilled."))
    return "Shared GPU memory", text, example


def ram(point, total):
    example = f"{fmt(point['ru'])} of {fmt(total)} used." if point and total else None
    return "System RAM", "All programs' memory, including any model weights kept in RAM.", example


def runners(point, active):
    example = None
    if point:
        example = (f"{fmt(point['mv'])} on the GPU, {fmt(point['mr'])} in RAM. "
                   + ("Active: " + ", ".join(active) if active else "No model loaded."))
    return ("Model runners", "Memory used by the model server processes themselves (llama-server, or Ollama's "
                             "runner).", example)


SEGMENTS = {
    "Weights": "The model's own numbers, loaded onto the GPU.",
    "Context": "The memory for the conversation the model can remember. Reserved in full at load.",
    "Working": "Scratch space the model uses while it computes.",
    "Vision": "The image add-on and its working space.",
    "Other": "The model runner's VRAM that its log doesn't account for.",
    "Model (Ollama)": "The Ollama model's VRAM. Its log gives no split.",
    "Model runners": "The model runners' VRAM. Their split isn't known.",
    "Other apps": "VRAM used by Windows, the browser and everything else that isn't the model.",
    "Free": "VRAM nobody is using.",
}


if LINUX:
    SEGMENTS["Other apps"] = "GPU memory used by the desktop, the browser and everything else that isn't the model."


def segment(label, mb, legend):
    return label, SEGMENTS.get(label, ""), f"Now: {legend}" + ("" if "GB" in legend else " GB")


def context(line):
    return ("Context in use", "How much of the context is filled by the current chat. The whole context is "
                              "reserved when the model loads, so filling it takes no more VRAM.",
            line or "No model is running.")


# ---- GPU
def gpu_alert_text(alert):
    if not alert.gives_reasons:
        return f"Alerts at {alert.temp:g} °C for {alert.seconds:g} s." if alert.temp else "Temperature alert off."
    hardware = f"a hardware slowdown held {GpuAlert.HOLD:g} s"
    if not alert.temp:
        return f"Temperature alert off; {hardware} alerts."
    return f"Alerts at {alert.temp:g} °C for {alert.seconds:g} s, or {hardware}."


def gpu_tile(key, latest, alert, builtin=False):
    p = latest or {}
    value = p.get(key)
    if key == "temp":
        slow = p.get("slow_temp")
        example = None if value is None else f"Now {value} °C" + (f"; the card slows itself at {slow} °C." if slow else ".")
        return "Temperature", f"The GPU core temperature. {gpu_alert_text(alert)}", example
    if key == "power":
        limit = p.get("limit")
        example = None if value is None else f"Now {value:.1f} W" + (f" of a {limit:.0f} W limit." if limit else ".")
        if builtin:
            return "Power", "What the whole processor draws now, its graphics part included. It isn't measured apart.", example
        return "Power", "What the card draws now. Reaching its power limit under load is normal.", example
    if key == "gfx":
        return ("Core clock", "How fast the GPU cores run. It drops when idle.",
                None if value is None else f"Now {value} MHz.")
    if key == "mem":
        return "Memory clock", ("How fast the system RAM runs, which it shares." if builtin else "How fast the VRAM runs."), None if value is None else f"Now {value} MHz."
    if key == "fan":
        return ("Fan", "Fan speed. 0% at idle is normal: the fans stop when the card is cool.",
                None if value is None else f"Now {value}%.")
    return ("Utilisation", "How much of the time the GPU is busy.",
            None if value is None else f"Now {value}%.")


def throttle(bits):
    names = "-" if bits is None else ", ".join(reason_names(bits)) or "none"
    protect = "protecting itself" if bits is not None and bits & HARDWARE else "behaving normally"
    return ("Throttle reason", "Why the GPU is below its top clock. Idle, power limit and software thermal "
                               "slowdown are normal GPU Boost behaviour. Only hardware slowdown, hardware "
                               "thermal and power brake mean the card is protecting itself; those alert after "
                               f"{GpuAlert.HOLD:g} s.",
            f"Now: {names} → the card is {protect}." if bits is not None else None)


def slowdown(bits):
    """Classic's plain-words line under the GPU tiles."""
    names = None if bits is None else ", ".join(reason_names(bits)) or "none"
    return ("Why slower", "Why the GPU runs below its top clock, in plain words. Idle, the power limit and "
                          "stepping down as it warms are GPU Boost working normally. Only hardware slowdown, too "
                          "hot and power brake mean the card is protecting itself; those warn after "
                          f"{GpuAlert.HOLD:g} s.", f"NVIDIA's names now: {names}." if names else None)


def gpu_detail(key, maker="NVIDIA", builtin=False):
    """The Graphics page's detail lines."""
    if key == "card" and builtin:
        return ("Graphics chip", "The driver, and its memory. It is part of the processor and has no memory of its own: some "
                                 "system RAM is set aside for it, and it borrows more when it needs it.", None)
    if key == "card" and maker == "AMD" and not LINUX:
        return "Card", "The AMD driver version, and the card's memory.", None
    return {"fans": ("Fans", "Each fan's speed as a share of its top speed, and in turns a minute. 0 at idle is "
                             "normal: the fans stop while the card is cool. Read only; Praetorium never sets them."),
            "clocks": ("Clocks", "The core and memory clocks now, against the most the card allows. Below the "
                                 "most is normal when it isn't busy."),
            "power": ("Power", "What the card draws now, the limit it holds to, and the limit it came with. A lower "
                               "limit than the default was set on purpose (for example for training)."),
            "card": ("Card", f"The {maker} driver version, the PCIe link now and the most it can use (it drops to a "
                             "slower link when idle to save power), and the card's memory.")}[key] + (None,)


# ---- Traffic
def traffic_tile(key, totals):
    if key == "requests":
        return ("Requests this session", "Requests to llama-server and Ollama that ended since Praetorium "
                                         "opened.", f"{totals['requests']:,} so far.")
    if key == "programs":
        return ("Programs seen", "Programs that were connected during those requests.",
                ", ".join(totals["programs"]) or "None yet.")
    if key == "write_tps":
        speed = totals["write_tps"]
        return ("Last write speed", "Tokens per second the model wrote in the newest request that reports it.",
                "No reading yet." if speed is None else f"{speed:.1f} tok/s.")
    return ("Cancelled", "Requests the calling program broke off before the reply finished.",
            f"{totals['cancelled']:,} so far.")


def prompt_column(row):
    example = None
    if row and row.get("prompt") is not None and row.get("cached") is not None:
        example = (f"Newest: {row['prompt']:,} ({row['cached']:,}) → only "
                   f"{max(0, row['prompt'] - row['cached']):,} new tokens were read.")
    return ("Prompt (cached)", "Tokens the model had to take in. The number in brackets was already in its "
                               "memory, so it didn't have to read it again.", example)


# ---- Agents
def tokens_today(agent, sums):
    return (f"{agent} tokens today", "Counted from this PC's logs since midnight.",
            f"Input {sums['input']:,} · cache write {sums['cache_write']:,} · cache read "
            f"{sums['cache_read']:,} · output {sums['output']:,}")


def window(claude):
    w = claude["window"]
    example = "No window is open: no use in the last 5 hours."
    if w:
        example = (f"This one: {_clock(w[0])} to about {_clock(w[1])}, "
                   f"{sum(claude['window_tokens'].values()):,} tokens.")
    return ("5-hour window (estimate)", "Claude Code's limits reset in 5-hour windows. Its logs don't say when "
                                        "yours started, so Praetorium guesses from the first reply after the last "
                                        "window ended. A logged limit refusal replaces the guess. claude.ai "
                                        "chats can't be seen.", example)


def budget(claude):
    limit = claude["budget"]
    if not limit:
        example = "Off (0). Set it on the Settings page."
    else:
        used = sum(claude["window_tokens"][k] for k in TOKENS if k != "cache_read")
        example = f"{used:,} of {int(limit):,} used in this window."
    return ("Token budget", "An alert once per 5-hour window when Claude Code passes this many tokens. Counts "
                            "input, cache writes and output, not cache reads.", example)


def codex_limit(name, reading, settings):
    levels = [settings[k] for k in ("codex_limit_warn_pct", "codex_limit_high_pct") if settings[k]]
    alerts = " and ".join(f"{v:g}%" for v in levels)
    text = (f"The real plan percentage Codex logged. " + (f"Praetorium alerts at {alerts}." if alerts
                                                          else "The alerts for it are off."))
    example = "None logged in the last 7 days." if reading is None else f"{reading['used']:.0f}% used."
    return f"Codex {name} limit", text, example


# ---- Settings
def _off(value, text):
    return "Off (0)." if not value else text


HEAT_CARDS = {
    "cpu_alert_temp_c": ("Processor warning", "The package or the hottest core, whichever reads higher."),
    "ram_alert_temp_c": ("RAM warning", "Each memory stick on its own."),
    "ssd_alert_temp_c": ("SSD warning", "Each solid-state drive (also a drive of unknown kind)."),
    "hdd_alert_temp_c": ("Hard disk warning", "Each hard disk, while its temperature is no more than 30 s old."),
    "board_alert_temp_c": ("Motherboard warning", "Each of the motherboard's temperature sensors."),
}


def setting(key, s):
    """The card for one of the Settings numbers, with the saved values in its example."""
    v = s[key]
    temp, seconds, rearm = s["gpu_alert_temp_c"], s["gpu_alert_seconds"], s["gpu_alert_rearm_c"]
    if key == "gpu_alert_temp_c":
        return ("Alert at or above", "The core temperature that counts as hot. 0 turns the temperature rule off; "
                                     "a hardware slowdown still alerts.",
                _off(v, f"Saved: {temp:g} °C for {seconds:g} s in a row."))
    if key == "gpu_alert_seconds":
        return ("For this long in a row", "How long it must stay that hot before the alert. Must be above 0.",
                f"Saved: {seconds:g} s.")
    if key == "gpu_alert_rearm_c":
        return ("Re-arm below", "After a GPU alert Praetorium stays quiet until the core cools below this and no "
                                "hardware slowdown is showing. Must be above 0.",
                f"Saved: alert at {temp:g} °C, then nothing more until under {rearm:g} °C." if temp
                else f"Saved: after an alert, nothing more until under {rearm:g} °C.")
    if key in HEAT_CARDS:
        title, what = HEAT_CARDS[key]
        return (title, f"{what}{say(' Needs the Sensors switch.', '')} 0 = off.",
                _off(v, f"Saved: {v:g} °C for {s['heat_alert_seconds']:g} s in a row."))
    if key == "heat_alert_seconds":
        return ("Heat held for", "How long a temperature must stay at or above its limit before the warning. It "
                                 "warns once, then again only after falling 5 °C below the limit. Must be above 0.",
                f"Saved: {v:g} s.")
    if key == "fan_stop_alert_seconds":
        return ("Fan stopped for", "Warns when a fan that has been spinning reads 0 RPM this long. A fan reading 0 "
                                   "since the sensor reader started is ignored." + say(" Needs the Sensors switch.", "") + " 0 = off.",
                _off(v, f"Saved: {v:g} s."))
    if key == "claude_long_run_minutes":
        return ("Claude Code long run", "An alert when a run has been going this long, counted from the prompt, "
                                        "permission waits included. 0 = off.",
                _off(v, f"Saved: after {v:g} min."))
    if key == "claude_token_budget":
        return ("Token budget per 5-hour window", "An alert once per window when Claude Code passes this many "
                                                  "tokens (input, cache writes, output). 0 = off.",
                _off(v, f"Saved: {int(v):,} tokens."))
    if key == "codex_long_run_minutes":
        return ("Codex long run", "An alert when a Codex run has been going this long. 0 = off.",
                _off(v, f"Saved: after {v:g} min."))
    if key == "codex_limit_warn_pct":
        return ("Codex limit warning", "Warn when Codex logs its 5-hour or weekly limit at this percentage. "
                                       "0 = off.", _off(v, f"Saved: at {v:g}%."))
    return ("Codex second warning", "A second warning at this higher percentage. 0 = off.",
            _off(v, f"Saved: at {v:g}%."))


# ---- Hardware
HARDWARE_CARDS = {
    "cpu": ("Processor use", "How busy all the processor's threads are together, averaged over the last second. "
                             "Task Manager's figure can read a little higher."),
    "mhz": ("Clock speed", "The processor's speed right now: its base clock × Windows' \"% Processor "
                           "Performance\", as Task Manager works it out. Above base means turbo."),
    "processes": ("Processes", "Programs and background services running; one program can have many."),
    "threads": ("Threads", "Lines of work those processes have. Most are waiting, which costs nothing."),
    "handles": ("Handles", "Things Windows holds open for processes (files, events and so on). A number that "
                           "only ever grows points to a leaking program."),
    "uptime": ("Up time", "How long since Windows started. With Fast startup on, shutting down may not reset it."),
    "used": ("In use", "RAM that programs and Windows are using now."),
    "avail": ("Available", "RAM a program could get at once: free, plus cache Windows would give up."),
    "cached": ("Cached", "Files and programs Windows keeps in spare RAM so they open faster. It is given up "
                         "as soon as something needs the room."),
    "commit": ("Committed", "Memory programs have been promised, in RAM or the page file. Near the limit, "
                            "programs fail to get memory even with some RAM free."),
    "pagefile": ("Page file", "The part of the page file on disk that is in use."),
    "pinned": ("Model pinned RAM", "Model weights the running model server keeps pinned in RAM for the GPU "
                                   "(llama.cpp with --load-mode none), from the Models tab's monitor."),
    "space": ("Space used", "Used space on this drive's volumes."),
    "read": ("Read speed", "Data read from this drive in the last second."),
    "write": ("Write speed", "Data written to this drive in the last second."),
    "busy": ("Busy", "How much of the time the drive had work to do (Task Manager's \"Active time\"). A hard "
                     "disk can be 100% busy at a low speed."),
    "down": ("Receive", "Data arriving on this adapter, in bytes per second."),
    "up": ("Send", "Data leaving this adapter, in bytes per second."),
    "total_down": ("Received", "Everything received since this Praetorium window opened."),
    "total_up": ("Sent", "Everything sent since this Praetorium window opened."),
    "link": ("Link speed", "The speed the two ends of the connection agreed on, in bits per second "
                           "(8 bits = 1 byte)."),
    "cputemp": ("CPU temperature", "The processor package's temperature, and its hottest core. Needs the "
                                   "Sensors switch."),
    "watts": ("CPU power", "Power the processor package draws now, as it reports itself. Needs the Sensors "
                           "switch."),
    "ramtemp": ("RAM temperature", "The warmer of the memory sticks. Sticks are numbered by their slot. Needs "
                                   "the Sensors switch."),
    "drivetemp": ("Drive temperature", "As the drive reports it, read every 10 s. A hard disk is only asked "
                                       "after it has been used, so it can go to sleep; the old value then shows "
                                       "its age. Needs the Sensors switch."),
}


if LINUX:
    HARDWARE_CARDS = {key: (title, text.replace(" Needs the Sensors switch.", "")) for key, (title, text) in
                      HARDWARE_CARDS.items()}
    HARDWARE_CARDS.update({
        "cpu": ("Processor use", "How busy all the processor's threads are together, averaged over the last second."),
        "mhz": ("Clock speed", "The processor's speed right now, averaged over its cores. Above base means boost."),
        "handles": ("Open files", "Files, connections and so on that programs hold open. A number that only ever grows "
                                  "points to a leaking program."),
        "uptime": ("Up time", "How long since this computer was started."),
        "used": ("In use", "RAM that programs and Linux are using now."),
        "avail": ("Available", "RAM a program could get at once: free, plus cache Linux would give up."),
        "cached": ("Cached", "Files Linux keeps in spare RAM so they open faster. It is given up as soon as something needs "
                             "the room."),
        "commit": ("Committed", "Memory programs have been promised. Linux promises more than there is, as most of it is "
                                "never used, so passing the limit shown is normal."),
        "pagefile": ("Swap", "The part of the swap space on disk that is in use."),
        "busy": ("Busy", "How much of the time the drive had work to do. A hard disk can be 100% busy at a low speed."),
        "drivetemp": ("Drive temperature", "As the drive reports it, read every 10 s. A hard disk is only asked after it has "
                                           "been used, so it can go to sleep; the old value then shows its age."),
    })


def sensor_switch(state, detail):
    text = ("Reads CPU, motherboard, memory and drive temperatures, fan speeds, power and voltages through a "
            "small reader that runs as administrator. It only reads: it never changes a fan or any setting. "
            "Quitting Praetorium ends it.")
    return "Sensors", text, detail or None


BOARD = {"Temperatures": "Temperature sensors on the motherboard's chip. The board doesn't say where each one "
                         "sits, so they are only numbered.",
         "Fans": "Speed of each fan header, numbered as the chip numbers them. 0 RPM: nothing plugged in, or the "
                 "fan is stopped.",
         "Voltages": "Voltages the board's chip measures. Numbered ones aren't labelled by the board, and may "
                     "need scaling to mean anything."}


if LINUX:
    BOARD = {"Temperatures": "Temperature sensors of the motherboard, or the laptop's own controller. Few say where they sit, "
                             "so most are only numbered.",
             "Fans": "Speed of each fan. 0 RPM: it is stopped, as a cool laptop's is, or nothing is plugged in.",
             "Voltages": BOARD["Voltages"]}


def board(what):
    return what, BOARD[what], None


def hardware(key, now=None, extra=None):
    """The card of a Hardware tab tile; `now` is what the tile says."""
    title, text = HARDWARE_CARDS[key]
    parts = [f"Now: {now}" if now else None, extra]
    return title, text, "\n".join(p for p in parts if p) or None


def thread(index, kind, core, value):
    names = {"P": "Performance core", "E": "Efficiency core"}
    return (f"Thread {index}", f"{names.get(kind, 'Core')} {core + 1}. P-cores are the fast ones and run two "
                               "threads each; E-cores are smaller and run one.",
            None if value is None else f"Now {value:.0f}% busy.")


def volumes(lines):
    return "Volumes", say("Space on each drive letter of this drive.", "Space on each folder this drive is mounted at."), "\n".join(lines) or None


def drive_health():
    if LINUX:
        return ("Drive health", "Bad: the drive's own check failed. Warning: pending or uncorrectable sectors above 0, more "
                                "reallocated sectors than when Praetorium first saw the drive, SSD life below 10 %, or the "
                                "drive's own check says caution. OK: everything else. One notification when a drive gets worse.",
                "Values are what the drive last told the system's drive service (UDisks), read only (no serial numbers), looked "
                "at every 10 minutes. Written and read are decimal, as drive makers count: 1 GB = 10^9 bytes, 1 TB = 10^12 "
                "bytes. USB drives often say nothing.")
    return ("Drive health", "Bad: Windows says the drive is unhealthy, or the drive's own check failed. "
                            "Warning: pending or uncorrectable sectors above 0, more reallocated sectors than "
                            "when Praetorium first saw the drive, SSD life below 10 %, or the drive's own check "
                            "says caution. OK: everything else. A hard disk doesn't judge itself (\"Unknown\"), "
                            "so its counters decide. One Windows notification when a drive gets worse.",
            "Values are what the drive last reported to the Sensors task, read only (no serial numbers). "
            "Written and read are decimal, as drive makers count: 1 GB = 10^9 bytes, 1 TB = 10^12 bytes. "
            "Windows' word is read every 10 minutes.")


def adapter(name, ip):
    return ("Network adapter", f"The connected adapter being shown. Virtual adapters ({say('VMware, WSL', 'bridges, VPNs')}) are left out.",
            f"{name or 'None'} · local IP address {ip or 'none'}")


def top_programs(what):
    text = ("Share of the whole processor each program used over the last few seconds." if what == "CPU" else
            "Private RAM each program holds" + say(" (Task Manager's \"Memory\").", "."))
    return (f"Top programs by {what}", text + " A program's processes are added up (the number in brackets). "
                                             "Only program names are read.", None)


def overview(piece):
    return piece, "A mini chart of the time range picked above. Click the tile to open its sub-tab.", None

