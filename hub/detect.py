"""Which profiles the Hub shows: one for every model found on this PC (library.scan), and none for a
model that isn't there. Nothing is written down about which models exist: profiles.json only holds the
settings, notes and tuning results of models that were edited or run, and they count only while their
model is on the PC. No Tk; reads only."""
import hashlib
import os

from . import library, ollama
from .profiles import ROOT, llama_command
from .system import say

GET_LLAMA = say("open PowerShell and run\nwinget install llama.cpp\n",
                "get it from\ngithub.com/ggml-org/llama.cpp\nand put llama-server in ~/.local/bin, ")

NONE_TITLE = "No models found"
NONE_TEXT = ("Praetorium looked for models in Ollama, the Hugging Face and llama.cpp caches and the usual model "
             "folders. Put a model there and it is listed here within half a minute.")
NEEDS_TEXT = ("Praetorium is working. To run AI models it needs one of two free programs, and neither is on this PC yet:\n\n"
              "1. Ollama (the easier one): install it from ollama.com and get a model in it.\n\n"
              f"2. llama.cpp: {GET_LLAMA}then put a .gguf model file in your "
              "Downloads folder.\n\n"
              "Then open Praetorium again and your models are listed here. It never downloads a model by itself. Everything "
              "that doesn't need a model works without them.")
NO_LLAMA = ("To start this model, llama.cpp is needed, and it isn't on this PC yet. "
            f"{GET_LLAMA[0].upper()}{GET_LLAMA[1:]}then open Praetorium again.")
LOOKING = "Looking for models…"
MISSING_TITLE = "Model not on this PC"


def nothing_text(found):
    """What the Models tab says when there is nothing to list."""
    if found.engines and not any(found.engines.values()):
        return NEEDS_TEXT
    return NONE_TEXT + ("\n\n" + found.ollama_problem if found.ollama_problem else "")


def engine_missing(p, found):
    """What to install before this profile can start, or ""."""
    return NO_LLAMA if p.kind == "llama" and found and found.engines and not found.engines["llama"] else ""


def _main_args(p):
    """The llama-server arguments that name the profile's own model (not its add-ons or draft)."""
    try:
        refs = library.references(llama_command(p))
    except ValueError:  # extra arguments with a quote that is never closed
        refs = library.references(["-m" if p.model.lower().endswith(".gguf") else "-hf", p.model])
    flags = {"path": "-m", "repo": "-hf"}
    args = [flags[refs[0][0]], refs[0][1]] if refs and refs[0][0] in flags else []
    for kind, value in refs:
        if kind == "file":
            args += ["--hf-file", value]
    return args


def _found(p, found):
    """(is its model here, the rows that surely are it)."""
    if p.kind == "ollama":
        name = ollama.norm(p.model)
        rows = [m for m in found.models if m.source == library.OLLAMA and ollama.norm(m.name) == name]
        return bool(rows), rows
    args = _main_args(p)
    if not args:
        return False, []
    sure = library.named_by(args, found.models)
    rows = [m for m in found.models if sure.get(m.key) and library.can_add(m)]
    if args[0] == "-m":  # a file anywhere on the PC, also outside the folders that are looked in
        return os.path.isfile(os.path.join(ROOT, args[1])), rows
    if rows:
        return all(os.path.isfile(path) for m in rows for path, _ in m.files), rows
    # a repo without a quant, with several here: llama-server picks one of them
    return bool(sure) and ":" not in args[1] and "--hf-file" not in args, []


def problem(p, found):
    """Why the profile can't be started, as its model isn't here; or None."""
    if found is None:
        return "Praetorium is still looking for models. Try again in a moment."
    if _found(p, found)[0]:
        return None
    if p.kind == "ollama" and found.ollama_problem:
        return f"Ollama isn't answering, so Praetorium can't tell whether it has {p.model}. Start Ollama first."
    return f"{p.model or 'This model'} is not on this PC. Praetorium never downloads models."


def _identity(m, taken):
    """The same short id for the same model at every launch."""
    name = m.name if m.repo or m.source == library.OLLAMA else os.path.normcase(m.files[0][0])
    n = 0
    while True:
        pid = hashlib.sha256(f"{m.source}|{name}|{n}".encode()).hexdigest()[:8]
        if pid not in taken:
            return pid
        n += 1


def shown(saved, found):
    """The profiles to list: the saved ones whose model is here, then one with default settings for
    every other model."""
    out, covered = [], set()
    for p in saved:
        here, rows = _found(p, found)
        if here:
            out.append(p)
            covered.update(m.key for m in rows)
    taken = {p.id for p in saved}
    for m in found.models:
        if m.key in covered:
            continue
        p = library.new_profile(m, found, [o.name for o in out])
        if p:  # not for an add-on without a model
            p.id = _identity(m, taken)
            taken.add(p.id)
            out.append(p)
    return out
