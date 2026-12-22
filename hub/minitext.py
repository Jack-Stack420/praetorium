"""What the mini panel says, and in which colour, from readings the Hub already takes. No Tk, no win32.

lines(core) gives rows of (label, [(text, colour), ...]); the panel draws the label grey on the left
and the pieces right-aligned. Colours match the tray icons: CPU blue, GPU orange, red at a part's
warning limit, grey "--" with no reading; VRAM amber while a model spills into shared memory.
"""
from . import readout
from .runner import READY, STARTING, STOPPING
from .trayicons import COLORS, NONE_INK
from .tuning import OVERFLOW_MB

INK = (0xe5, 0xe7, 0xeb)
LABEL = (0x9c, 0xa3, 0xaf)
HOT = (0xf8, 0x71, 0x71)
AMBER = (0xf5, 0x9e, 0x0b)
GOOD = (0x4a, 0xde, 0x80)
NONE = NONE_INK
CPU, GPU = COLORS["cpu"], COLORS["gpu"]


def temp(value, limit, colour):
    if value is None:
        return "--", NONE
    return f"{value:.0f} °C", HOT if limit and value >= limit else colour


def load(value, colour):
    if value is None:
        return "--", NONE
    return f"{value:.0f} %", colour


def size_pair(used_mb, total_mb, colour):
    if used_mb is None or not total_mb:
        return "--", NONE
    return f"{used_mb / 1024:.1f} / {total_mb / 1024:.1f} GB", colour


def build(cpu_temp, cpu_load, gpu_temp, gpu_load, ram, vram, overflow, model, settings):
    """ram, vram: (used MB, total MB) or None. model: (text, "ready" | "busy" | "off")."""
    rows = [("CPU", [temp(cpu_temp, settings.get("cpu_alert_temp_c"), CPU), load(cpu_load, CPU)]),
            ("GPU", [temp(gpu_temp, settings.get("gpu_alert_temp_c"), GPU), load(gpu_load, GPU)]),
            ("RAM", [size_pair(*(ram or (None, None)), INK)]),
            ("VRAM", [size_pair(*(vram or (None, None)), AMBER if overflow else INK)])]
    text, kind = model
    rows.append(("", [(text, GOOD if kind == "ready" else AMBER if kind == "busy" else LABEL)]))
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
    overflow = bool(point) and readout.shared_excess(core.runner, point, procs) > OVERFLOW_MB
    return build(temps["cpu"][0], h.get("cpu"), temps["gpu"][0], g.get("util"), ram, vram, overflow,
                 model_line(core), core.settings)
