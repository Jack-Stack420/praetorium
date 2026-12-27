"""What the mini panel says, and in which colour, from readings the Hub already takes. No Tk, no win32.

lines(core) gives rows of (label, [(text, colour), ...]); the panel draws the label grey on the left
and the pieces right-aligned. The colours are the chosen option's (looks.mini): the CPU's and the GPU's own, red at a
part's warning limit, grey "--" with no reading; VRAM amber while a model spills into shared memory.
"""
from . import looks, readout
from .runner import READY, STARTING, STOPPING
from .tuning import OVERFLOW_MB

CLASSIC = looks.mini("Classic")
INK, LABEL, HOT, AMBER, GOOD, NONE, CPU, GPU = (CLASSIC[k] for k in ("INK", "LABEL", "HOT", "AMBER", "GOOD", "NONE", "CPU", "GPU"))


def temp(value, limit, colour, c):
    if value is None:
        return "--", c["NONE"]
    return f"{value:.0f} °C", c["HOT"] if limit and value >= limit else colour


def load(value, colour, c):
    if value is None:
        return "--", c["NONE"]
    return f"{value:.0f} %", colour


def size_pair(used_mb, total_mb, colour, c):
    if used_mb is None or not total_mb:
        return "--", c["NONE"]
    return f"{used_mb / 1024:.1f} / {total_mb / 1024:.1f} GB", colour


def build(cpu_temp, cpu_load, gpu_temp, gpu_load, ram, vram, overflow, model, settings, c=CLASSIC,
          with_gpu=True, memory_name="VRAM", absent=()):
    """ram, vram: (used MB, total MB) or None. model: (text, "ready" | "busy" | "off"). c: looks.mini()'s colours."""
    rows = [("CPU", [temp(cpu_temp, settings.get("cpu_alert_temp_c"), c["CPU"], c), load(cpu_load, c["CPU"], c)]),
            ("GPU", [*([] if "temp" in absent else [temp(gpu_temp, settings.get("gpu_alert_temp_c"), c["GPU"], c)]),
                     *([] if "util" in absent else [load(gpu_load, c["GPU"], c)])]),
            ("RAM", [size_pair(*(ram or (None, None)), c["INK"], c)]),
            (memory_name, [size_pair(*(vram or (None, None)), c["AMBER"] if overflow else c["INK"], c)])]
    if not with_gpu:
        rows = [row for row in rows if row[0] not in ("GPU", memory_name)]
    text, kind = model
    rows.append(("", [(text, c["GOOD"] if kind == "ready" else c["AMBER"] if kind == "busy" else c["LABEL"])]))
    return rows


def model_line(core):
    p, state = core.runner.profile, core.runner.state
    if p and state == READY:
        return f"{p.name} · running", "ready"
    if p and state in (STARTING, STOPPING):
        return f"{'Loading' if state == STARTING else 'Stopping'} {p.name}…", "busy"
    return "No model", "off"


def lines(core):
    """The panel's rows from the core's services: only the newest readings, nothing new is read."""
    temps = core.tray_temps()
    h = getattr(core.hardware, "latest", None) or {}
    g = getattr(core.gpu, "latest", None) or {}
    m = core.monitor
    with m.lock:
        point = m.points[-1] if m.points else None
        procs = list(m.procs)
    ram = (h.get("ram_used"), h.get("ram_total")) if h.get("ram_used") is not None else None
    vram = (point["gd"], m.vram_total or 8192) if point else None
    graphics = core.machine.graphics  # built in: all of its memory is shared, so none has spilled
    overflow = bool(point) and not graphics.builtin and readout.shared_excess(core.runner, point, procs) > OVERFLOW_MB
    return build(temps["cpu"][0], h.get("cpu"), temps.get("gpu", (None,))[0], g.get("util"), ram, vram, overflow,
                 model_line(core), core.settings, looks.mini(core.settings.get("color", "Classic")),
                 graphics.live, graphics.short_memory_name, graphics.absent)
