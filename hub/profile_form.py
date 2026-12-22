"""The fields of a profile as a form, and the checks on them (no Tk; used by the profile dialog).

Form values are text, except the two tick boxes. "kind" is "llama" or "ollama".
"""
from . import ollama
from .profiles import KINDS, llama_command

CHECK_TITLE = "Check this field"
LLAMA_ROWS = ["ngl", "n_cpu_moe", "ctx", "port", "extra_args", "no_mmproj"]
OLLAMA_ROWS = ["num_ctx", "num_gpu", "keep_alive"]
OLLAMA_ONLY = OLLAMA_ROWS + ["system_prompt"]  # hidden for llama.cpp
TEXT_FIELDS = ["name", "model", *LLAMA_ROWS[:-1], *OLLAMA_ROWS]  # one-line text boxes
LONG_FIELDS = ["system_prompt", "notes"]
FLAGS = ["no_mmproj", "open_chat"]
LABELS = {
    "name": "Name", "kind": "Type", "model": "Model",
    "ngl": "GPU layers (-ngl)", "n_cpu_moe": "MoE layers on CPU (--n-cpu-moe)",
    "ctx": "Context size (-c)", "port": "Port", "extra_args": "Extra arguments",
    "num_ctx": "Context size (num_ctx)", "num_gpu": "GPU layers (num_gpu)",
    "keep_alive": "Keep loaded for (e.g. 24h, 90m, -1 = forever)",
    "no_mmproj": "", "open_chat": "", "system_prompt": "System prompt", "notes": "Notes",
}
NO_MMPROJ_TEXT = "Skip vision add-on (--no-mmproj), saves ~1 GB VRAM"


def model_label(kind):
    return "Model (HF repo:quant, or .gguf path)" if kind == "llama" else "Model name"


def open_chat_text(kind):
    return ("Open the chat page when the server is ready" if kind == "llama"
            else "Open a terminal chat when the model is loaded")


def values(p):
    """The form's values for a profile."""
    out = {k: "" if getattr(p, k) is None else str(getattr(p, k)) for k in TEXT_FIELDS + LONG_FIELDS}
    out["kind"] = p.kind
    out.update({k: bool(getattr(p, k)) for k in FLAGS})
    return out


def _int(text, label, required=False, lo=0, hi=10**9):
    text = text.strip()
    if not text:
        if required:
            raise ValueError(f"{label} is required.")
        return None
    try:
        v = int(text)
    except ValueError:
        raise ValueError(f"{label} must be a whole number.") from None
    if not lo <= v <= hi:
        raise ValueError(f"{label} must be between {lo} and {hi}.")
    return v


def apply(p, v):
    """Check the form values `v` and put them into the profile `p` (pass a copy: a failed check can
    leave it half changed). The other kind's fields stay as they were. ValueError says what is wrong."""
    name = v["name"].strip()
    if not name:
        raise ValueError("Name is required.")
    model = v["model"].strip()
    if not model:
        raise ValueError("Model is required.")
    if v["kind"] not in KINDS:
        raise ValueError("Type must be one of the listed ones.")
    p.kind = v["kind"]
    if p.kind == "llama":
        p.ngl = _int(v["ngl"], "GPU layers", lo=0, hi=999)
        p.n_cpu_moe = _int(v["n_cpu_moe"], "MoE layers on CPU", lo=0, hi=999)
        p.ctx = _int(v["ctx"], "Context size", lo=1)
        p.port = _int(v["port"], "Port", required=True, lo=1, hi=65535)
        p.extra_args = v["extra_args"].strip()
        try:
            llama_command(p)  # splits the extra arguments as a start would
        except ValueError:  # a quote that is never closed
            raise ValueError("Extra arguments has a quote that is never closed.") from None
        p.no_mmproj = v["no_mmproj"]
    else:
        p.num_ctx = _int(v["num_ctx"], "Context size", lo=1)
        p.num_gpu = _int(v["num_gpu"], "GPU layers", lo=0, hi=999)
        ka = v["keep_alive"].strip() or "24h"
        if not ollama.KEEP_ALIVE_RE.match(ka):
            raise ValueError("Keep loaded for must be like 24h, 90m, 1h30m, a number of seconds, or -1.")
        p.keep_alive = ka
        p.system_prompt = v["system_prompt"].strip()
    p.name, p.model = name, model
    p.open_chat = v["open_chat"]
    p.notes = v["notes"].strip()
    return p
