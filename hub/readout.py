"""What the memory readings mean: the banner, the tiles, the VRAM split, the context line, the
stats line and a profile card's summary. No Tk.

Numbers are in MB.
"""
import os

from .cards import fmt
from .system import LINUX, say
from .tuning import OVERFLOW_MB

# (key, label, colour) of the running model's parts. Fixed order; categorical colours checked for
# a dark surface.
PARTS = [("weights", "Weights", "VIOLET"), ("context", "Context", "SKY"), ("working", "Working", "PINK"),
         ("vision", "Vision", "LIME"), ("other", "Other", "AMBER")]
MODEL = "LILAC"  # a model whose split isn't known
OTHER_APPS, FREE = "OFF", "FREE"  # names in theme: this file has no Tk
KIND_NAMES = {"llama": "llama.cpp", "ollama": "Ollama"}
NO_TUNING = "No tuning results yet"


def logging_to(path):
    """What stands under a pane about the CSV at `path`."""
    if LINUX:
        return f"logging to logs/{os.path.basename(path)}"
    return f"logging to logs\\{path.rsplit(chr(92), 1)[-1]}"


def shared_excess(runner, point, procs):
    """The model runners' shared memory that is not a host buffer they pinned on purpose."""
    peaks = getattr(runner, "peaks", None)
    return peaks.shared_excess([r for r in procs if r["llm"]]) if peaks else point["ms"]


def pinned_ram(runner, memory):
    """(weights the model runners keep pinned in RAM, their RAM) in MB, from Monitor.data()."""
    if not memory["points"]:
        return None, None
    point = memory["points"][-1]
    excess = shared_excess(runner, point, memory["procs"])
    return max(0, point["ms"] - excess), point["mr"]


def status(p, vram_total, ram_total, excess, graphics=None):
    """("serious" | "warning" | "good", headline, detail) for the banner. Like the web monitor,
    except that overflow means the model runners' shared memory, not counting pinned host buffers
    (`excess`), is above OVERFLOW_MB. `graphics` is machine.Graphics (None: a card): one inside the processor only
    has system RAM, so there is nothing to spill out of."""
    own_memory = graphics is None or graphics.live and not graphics.builtin
    if own_memory and excess > OVERFLOW_MB:
        return ("serious", "VRAM is full and spilling into shared memory.",
                "Generation will be slow. Offload fewer layers to the GPU or use a smaller context.")
    if own_memory and p["gd"] > 0.92 * vram_total:
        return "warning", "VRAM nearly full", f"({fmt(p['gd'])} of {fmt(vram_total)})."
    if ram_total and p["ru"] > 0.92 * ram_total:
        return ("warning", "System RAM nearly full",
                f"({fmt(p['ru'])} of {fmt(ram_total)}). {say('Windows may start using the page file', 'Linux may start using the swap file')}.")
    if not own_memory and (p["mv"] + p["ms"] > 0 or p["mr"] > 1024):
        on_gpu = f"{fmt(p['mv'] + p['ms'])} GPU memory and " if graphics.live else ""
        return "good", "Memory OK.", f"Model runners are using {on_gpu}{fmt(p['mr'])} RAM."
    if p["mv"] > 0 or p["mr"] > 1024:
        why = ("mostly model weights held in system RAM, not overflow" if p["ms"] - excess > OVERFLOW_MB
               else "which is normal for Vulkan while VRAM has room")
        extra = f" (plus {fmt(p['ms'])} shared GPU memory, {why})." if p["ms"] > 256 else "."
        return "good", "Memory OK.", f"Model runners are using {fmt(p['mv'])} VRAM and {fmt(p['mr'])} RAM{extra}"
    return "good", "Memory OK.", "No model loaded right now."


def active_names(procs):
    return sorted({r["name"] for r in procs if r["llm"] and (r["vram"] > 0 or r["ram"] > 200)})


def tiles(p, vram_total, ram_total, excess, procs, graphics=None):
    """The tiles (without a readable GPU only the last two are shown): {"vram" | "shared" | "ram" | "model": (big number, line under it, meter 0-1)}."""
    active = active_names(procs)
    if graphics and graphics.builtin:
        shared = "borrowed from system RAM when needed", p["gs"] / graphics.memory_mb[1] if graphics.memory_mb[1] else 0
    else:
        shared = ("includes pinned model weights" if p["ms"] - excess > OVERFLOW_MB
                  else "VRAM overflow; should stay low"), p["gs"] / vram_total if vram_total else 0
    names = "Active: " + ", ".join(active) if active else "No model loaded"
    if graphics and not graphics.live:
        model = fmt(p["mr"]), names, 0
    else:
        model = fmt(p["mv"]), f"on GPU · {fmt(p['mr'])} in RAM\n{names}", 0
    return {
        "vram": (fmt(p["gd"]), f"of {fmt(vram_total)} · {fmt(max(0, vram_total - p['gd']))} free",
                 p["gd"] / vram_total if vram_total else 0),
        "shared": (fmt(p["gs"]), *shared),
        "ram": (fmt(p["ru"]), f"of {fmt(ram_total)} · {fmt(max(0, ram_total - p['ru']))} free",
                p["ru"] / ram_total if ram_total else 0),
        "model": model,
    }


def stats_line(d, usage_line, graphics=None):
    """The current memory numbers (Monitor.data()) as one line of text."""
    p, V, R = d["points"][-1], d["vram_total"], d["ram_total"]
    if graphics and not graphics.live:
        line = f"RAM {fmt(p['ru'])} of {fmt(R)} · model runners {fmt(p['mr'])} RAM"
        return f"{line} · {usage_line}" if usage_line else line
    name = graphics.memory_name if graphics and graphics.builtin else "VRAM"
    line = (f"{name} {fmt(p['gd'])} of {fmt(V)} · shared {fmt(p['gs'])} · RAM {fmt(p['ru'])} of {fmt(R)} · "
            f"model runners {fmt(p['mv'])} {name}, {fmt(p['mr'])} RAM")
    return f"{line} · {usage_line}" if usage_line else line


def _gb(mb):
    return f"{mb / 1024:.2f}"


def segments(point, procs, usage, vram_total):
    """[(label, MB, colour, legend text)] for the VRAM split. Anything on the GPU that isn't the
    running model is "Other apps"; "Other" is the model runner's VRAM the log doesn't account for."""
    kind = usage["kind"] if usage else None
    split = usage.get("split") if usage else None
    used = point["gd"]
    out = []

    def add(label, mb, color, extra=""):
        out.append((label, mb, color, f"{label} {_gb(mb)}{extra}"))

    if split:
        name = "Ollama runner" if kind == "ollama" else "llama-server"  # hub.sampler's labels
        runner = sum(r["vram"] for r in procs if r["llm"] and r["name"] == name)
        known = 0
        for key, label, color in PARTS[:-1]:
            mb = split[key]
            known += mb
            if key == "context" and split["ctx"]:
                add(label, mb, color, f" GB ({split['ctx']:,} tok)")
            elif mb or key != "vision":
                add(label, mb, color)
        add("Other", max(0, runner - known), PARTS[-1][2])
        model = max(runner, known)
    else:
        model = point["mv"]
        if model >= 100 or kind:
            add("Model (Ollama)" if kind == "ollama" else "Model runners", model, MODEL)
        else:
            model = 0
    add("Other apps", max(0, used - model), OTHER_APPS)
    add("Free", max(0, vram_total - used), FREE)
    return out


def context_line(usage):
    if not usage or not usage.get("limit"):
        return ""
    limit = usage["limit"]
    used = usage.get("used")
    if used is None:
        unknown = "not reported by Ollama" if usage["kind"] == "ollama" else "unknown"
        line = f"Context in use: {unknown} / {limit:,} tokens"
    else:
        line = f"Context in use: {used:,} / {limit:,} tokens ({used * 100 / limit:.0f}%)"
    cpu = usage.get("cpu")
    if cpu:
        line += " · " + (f"{cpu:.0f}% on CPU" if cpu >= 0.5 else "under 1% on CPU")
    return line


def card_line(p, graphics=None):
    """What a profile's last tuning entry has, in one line."""
    if not p.tuning:
        return NO_TUNING
    last = p.tuning[-1]
    parts = []
    if graphics and not graphics.live:
        if last.get("ram_mb"):
            parts.append(f"{last['ram_mb'] / 1024:.1f} GB RAM")
    elif "vram_mb" in last:
        parts.append(f"{last['vram_mb'] / 1024:.1f} GB {graphics.short_memory_name if graphics else 'VRAM'}")
    if "write_tps" in last:
        parts.append(f"{last['write_tps']:.1f} tok/s")
    return " · ".join(parts) or NO_TUNING
