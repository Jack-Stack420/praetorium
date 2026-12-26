"""Deleting a model from the Library tab: the only code in the Hub that removes one. No Tk.

A delete is refused while a profile uses the model or it is running or loaded, and whenever that
can't be told. delete() asks, then checks everything again just before it removes anything.

An Ollama model is only ever deleted through Ollama (/api/delete); its folder is only read, to work
out the space and what shares it. A cached file (Hugging Face, llama.cpp) only goes to the Recycle Bin
(recyclebin.py; Linux: the trash, trash.py), and only from inside its cache folder.
"""
import json
import os
import re
from dataclasses import dataclass

import psutil

from . import library, ollama
from .profiles import llama_command
from .runner import IDLE, is_ollama_runner
from .system import LINUX, say

if LINUX:
    from . import trash as recyclebin
else:
    from . import recyclebin

BIN = say("Recycle Bin", "trash")
TITLE, REFUSED, FAILED = "Delete model", "Can't delete", "Delete failed"
# manifest layers that are a model's weights (the rest are templates, licences and settings)
WEIGHTS = ("application/vnd.ollama.image.model", "application/vnd.ollama.image.projector",
           "application/vnd.ollama.image.adapter")
HOSTS = ("registry.ollama.ai", "ollama.com")  # names in these are written without the host
DIGEST = re.compile(r"sha256[:-]([0-9a-f]{64})")


# with these, llama-server takes models its command line doesn't name
OPEN_ENDED = ("--models-dir", "--models-preset")


class Refused(Exception):
    """Why the model stays, in words for the user."""


@dataclass
class Plan:
    name: str
    question: str   # what the confirm dialog says
    targets: tuple  # what goes: compared between the two checks
    freed: int      # bytes
    run: object     # does it; returns what to tell the user


# ---- checks every kind of model gets
def _model(found, key):
    m = next((m for m in found.models if m.key == key), None)
    if m is None:
        raise Refused(found.ollama_problem or "That model is no longer there. Press Refresh.")
    return m


def _profiles_readable(profiles):
    """A profile whose command can't be read might name any file."""
    for p in profiles:
        if p.kind == "llama":
            try:
                llama_command(p)
            except ValueError:
                raise Refused(f"The profile \"{p.name}\" has extra arguments Praetorium can't read (a quote that is "
                              "never closed), so it can't tell which files it uses. Fix it first.") from None


def _used(m, found, profiles, running, state):
    """The reasons that come from the Hub's own profiles and model."""
    reasons = []
    users = library.used_by(found.models, profiles).get(m.key)
    if users:
        reasons.append(f"It is used by the profile{'s' if len(users) > 1 else ''}: {', '.join(users)}.")
    if running is not None and state != IDLE and m.key in library.profile_rows(running, found.models):
        reasons.append(f"It is running ({running.name}).")
    return reasons


def _refuse(m, reasons):
    if reasons:
        raise Refused(f"\"{m.name}\" stays.\n\n" + "\n".join(reasons))


# ---- Ollama's folder, read only
def _manifest_name(parts):
    """The model name of a manifest at <host>/<namespace>/<model>/<tag>."""
    host, namespace, model, tag = parts
    if host in HOSTS:
        host = ""
        if namespace == "library":
            namespace = ""
    return ollama.norm("/".join(x for x in (host, namespace, model) if x) + ":" + tag)


def manifests(folder):
    """{model name: (all its blob files, its weights' blob files)} from both manifest folders."""
    out = {}
    for sub in ("manifests", "manifests-v2"):
        root = os.path.join(folder, sub)
        for base, _, names in os.walk(root):
            for filename in names:
                path = os.path.join(base, filename)
                parts = os.path.relpath(path, root).split(os.sep)
                try:
                    if len(parts) != 4:
                        raise ValueError("not where a manifest goes")
                    with open(path, encoding="utf-8") as f:
                        data = json.load(f)
                    blobs, weights = out.setdefault(_manifest_name(parts), (set(), set()))
                    for layer in [data.get("config") or {}, *data["layers"]]:
                        digest = DIGEST.fullmatch(layer.get("digest") or "")
                        if not digest:
                            continue
                        blob = os.path.normcase(os.path.join(folder, "blobs", "sha256-" + digest[1]))
                        blobs.add(blob)
                        if layer.get("mediaType") in WEIGHTS:
                            weights.add(blob)
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    raise Refused(f"Praetorium can't read {path}, so it can't tell what shares this model's "
                                  "files.") from None
    return out


def _sizes(blobs):
    return {b: os.path.getsize(b) for b in blobs if os.path.isfile(b)}


def _llama_uses_blob(blobs, profiles, servers):
    """The reasons from llama.cpp reading one of Ollama's files directly."""
    def named(args):
        return any(kind == "path" and os.path.normcase(os.path.abspath(value)) in blobs
                   for kind, value in library.references(args))

    reasons = [f"The profile \"{p.name}\" reads one of its files." for p in profiles
               if p.kind == "llama" and named(llama_command(p))]
    if any(args and named(args) for args in servers):
        reasons.append("A running llama-server reads one of its files.")
    return reasons


def _plan_ollama(m, found, profiles, running, state, loaded, servers):
    held = manifests(m.folder)
    name = ollama.norm(m.name)
    if name not in held or library.DERIVED.fullmatch(m.name):
        raise Refused(f"Praetorium can't find this model's files in {m.folder}, so it can't tell what deleting it "
                      "would free or what else uses them.")
    blobs, weights = held[name]
    reasons = _used(m, found, profiles, running, state)
    reasons += _llama_uses_blob(blobs, profiles, servers)
    try:
        now = [ollama.norm(n) for n in loaded() if n]
    except Exception:
        raise Refused("Ollama didn't say what it has loaded. Try again.") from None
    for other in now:
        if other != name and other not in held:
            raise Refused(f"Ollama has {other} loaded and Praetorium can't tell whether it uses these files.")
        if other == name or held[other][1] & weights:
            reasons.append(f"Ollama has it loaded now (as {other}).")
    _refuse(m, reasons)

    others = {n: b for n, (b, _) in held.items() if n != name}
    sizes = _sizes(blobs - set().union(*others.values()))
    freed = sum(sizes.values())
    shared = _sizes(weights - set(sizes))
    question = (f"Delete \"{m.name}\" from Ollama?\n\nFrees {library.size_text(freed)}. This is permanent: Ollama "
                f"deletes it for good, not to the {BIN}.")
    if shared:
        holders = sorted(n for n, b in others.items() if b & set(shared))
        copies = [f"Praetorium's own copy {n}" if library.DERIVED.fullmatch(n) else n for n in holders]
        question += (f"\n\nIts weights ({library.size_text(sum(shared.values()))}) stay, as {', '.join(copies)} "
                     "still uses them. That space is not freed.")

    def run():
        ollama.delete(m.name)
        gone = sum(size for blob, size in sizes.items() if not os.path.exists(blob))
        text = f"Deleted \"{m.name}\". Freed {library.size_text(gone)}."
        if gone < freed:
            text += (f"\n\nOllama kept {library.size_text(freed - gone)} of its files on disk. Praetorium does not "
                     "remove Ollama's files itself.")
        return text

    return Plan(m.name, question, (m.name, m.digest, tuple(sorted(sizes))), freed, run)


# ---- cached files
def running_servers():
    """The command lines of the running llama-servers (never Ollama's); None for one that can't be read."""
    out = []
    for process in psutil.process_iter(["name"]):
        if os.path.splitext((process.info["name"] or "").lower())[0] != "llama-server":
            continue
        try:
            if not is_ollama_runner(process):
                out.append(process.cmdline() or None)
        except psutil.NoSuchProcess:
            continue
        except (psutil.Error, OSError):
            out.append(None)
    return out


def _open_ended(args):
    return any(a.partition("=")[0] in OPEN_ENDED for a in args)


def _servers_in_the_way(m, found, profiles, servers):
    for p in profiles:
        if p.kind == "llama" and _open_ended(llama_command(p)):
            raise Refused(f"The profile \"{p.name}\" lets llama-server pick models from a folder or list, so "
                          "Praetorium can't tell whether it uses this one.")
    reasons = []
    for args in servers:
        if args is None:
            raise Refused("A llama-server is running that Praetorium can't look into, so it can't tell which model "
                          "it uses. Stop it first.")
        if m.key in library.named_by(args, found.models):
            reasons.append("A running llama-server has it open.")
        elif not library.references(args) or _open_ended(args):
            raise Refused("A llama-server is running that doesn't say which model it uses. Stop it first.")
    return reasons


def _real(path):
    """`path` with the folders above it resolved; a link itself stays a link."""
    return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))


def _key(path):
    return os.path.normcase(_real(path))


def _walk(folder):
    """Every file and file link under `folder`. Refuses a linked folder: what is behind it is elsewhere."""
    for base, dirs, names in os.walk(folder):
        for d in dirs:
            path = os.path.join(base, d)
            if os.path.islink(path) or os.path.isjunction(path):
                raise Refused(f"There is a linked folder in the way:\n{path}\nPraetorium doesn't delete through links.")
        yield from (os.path.join(base, n) for n in names)


def _must_be_inside(path, root):
    """Neither the thing itself nor what it points to may be outside the model folder."""
    top = os.path.realpath(root)
    if not (library._inside(_real(path), top) and library._inside(os.path.realpath(path), top)):
        raise Refused(f"This is not inside the model folder {root}:\n{path}\n-> {os.path.realpath(path)}\n"
                      "Praetorium touches nothing outside it.")


def _cache_of(path, dirs):
    inside = [folder for folder, _ in dirs if library._inside(path, folder)]
    if not inside:
        raise Refused(f"Praetorium can't tell which model folder holds {path}.")
    return max(inside, key=len)


def _plain(path):
    return library.QUANT.sub("", library._stem(path).lower())


def _plan_files(m, found, profiles, running, state, servers, dirs):
    reasons = _used(m, found, profiles, running, state)
    reasons += _servers_in_the_way(m, found, profiles, servers)
    _refuse(m, reasons)

    first = m.files[0][0]
    root = _cache_of(first, dirs)
    repo_folder = os.path.join(root, "models--" + m.repo.replace("/", "--")) if m.repo else ""
    if m.repo and not all(library._inside(p, repo_folder) for p, _ in m.files + m.addons):
        raise Refused(f"This model's files are not all in {repo_folder}.")

    def sibling(o):  # another model that stays, and may need the add-on
        if o.key == m.key or o.source == library.OLLAMA or not library.can_add(o):
            return False
        path = o.files[0][0]
        if m.repo:
            return library._inside(path, repo_folder)
        return os.path.dirname(path) == os.path.dirname(first) and _plain(path) == _plain(first)

    keep_addons = bool(m.addons) and any(map(sibling, found.models))
    targets = [p for p, _ in m.files + ([] if keep_addons else m.addons)]
    for path in targets:
        _must_be_inside(path, root)
    reals = {os.path.normcase(os.path.realpath(p)) for p in targets}

    # every name these contents go by, and the contents themselves (a cache may link to blobs\)
    items = {_key(p): _real(p) for p in targets}
    for folder, _ in dirs:
        for base, _, names in os.walk(folder):
            for name in names:
                path = os.path.join(base, name)
                if os.path.normcase(os.path.realpath(path)) not in reals or _key(path) in items:
                    continue
                if not (repo_folder and library._inside(_real(path), os.path.realpath(repo_folder))):
                    raise Refused(f"These files are also linked from outside this model:\n{path}")
                items[_key(path)] = _real(path)
    for path in items.values():
        _must_be_inside(path, root)
    sizes = {real: os.path.getsize(real) for real in reals}
    freed = sum(sizes.values())

    move = sorted(items.values(), key=lambda p: (not os.path.islink(p), p.lower()))  # links first
    if repo_folder:
        _must_be_inside(repo_folder, root)
        name = os.path.basename(repo_folder)
        locks = os.path.join(root, ".locks", name)
        refs = os.path.normcase(os.path.realpath(os.path.join(repo_folder, "refs")))
        left = [p for p in _walk(repo_folder)
                if _key(p) not in items and not library._inside(_real(p), refs)]
        if not left:  # nothing else of this repo: its whole folder goes
            move = [_real(repo_folder)]
            if os.path.isdir(locks):
                _must_be_inside(locks, root)
                list(_walk(locks))
                move.append(_real(locks))
        else:
            blobs = os.path.normcase(os.path.realpath(os.path.join(repo_folder, "blobs")))
            for path in list(move):
                lock = os.path.join(locks, os.path.basename(path) + ".lock")
                if os.path.normcase(os.path.dirname(path)) == blobs and os.path.isfile(lock):
                    _must_be_inside(lock, root)
                    move.append(_real(lock))

    problem = recyclebin.problem(move)
    if problem:
        raise Refused(f"\"{m.name}\" can't go to the {BIN}, so it stays. Praetorium never deletes it for good."
                      f"\n\n{problem}")

    files = "\n".join(sorted({"  " + os.path.basename(p) for p in targets}))
    question = (f"Delete \"{m.name}\"?\n\nMoves {library.size_text(freed)} to the {BIN}:\n{files}\n\n"
                f"The space is freed only once you empty the {BIN}.")
    if keep_addons:
        question += "\n\nIts image add-on stays: other files of this model use it."

    def run():
        failure = ""
        try:
            recyclebin.move(move)
        except Exception as e:
            failure = str(e) or type(e).__name__
        left = [p for p in targets if os.path.lexists(p)]
        if left:
            moved = [os.path.basename(p) for p in targets if p not in left]
            raise OSError(f"{failure or say('Windows', 'The system') + ' did not move everything.'}\n\nStill in place: "
                          f"{', '.join(os.path.basename(p) for p in left)}"
                          + (f"\nIn the {BIN} (Restore puts them back): {', '.join(moved)}" if moved else ""))
        return (f"Moved \"{m.name}\" to the {BIN}. Empty it to free "
                f"{library.size_text(freed)}.")

    return Plan(m.name, question, (tuple(move), tuple(sorted(sizes.items()))), freed, run)


# ---- the two steps
def plan(key, profiles, running=None, state=IDLE, **look):
    """What deleting the library row `key` would do, from a fresh look at the PC. Raises Refused.
    `look` is for library.scan(); tests pass their own folders and servers."""
    env = look.get("env")
    if env is None:
        env = look["env"] = library.fresh_env_with_user()
    loaded = look.get("loaded", library.ollama_loaded)
    servers = look.get("servers", running_servers)()
    found = library.scan(**{**look, "servers": lambda: [args for args in servers if args]})
    _profiles_readable(profiles)
    m = _model(found, key)
    if m.source == library.OLLAMA:
        return _plan_ollama(m, found, profiles, running, state, loaded, servers)
    if m.source == library.FOLDER:
        raise Refused(f"\"{m.name}\" is in an ordinary folder, not a model cache. Praetorium deletes nothing there: "
                      f"use Open folder and delete it in {say('Explorer', 'the file manager')}.\n\n{m.folder}")
    dirs = library.cache_dirs(env, look.get("home"))
    return _plan_files(m, found, profiles, running, state, servers, dirs)


def delete(key, now, ask, **look):
    """The whole of the Delete button: check, ask(question) for a yes, check again, delete.
    `now()` is (profiles, running profile, state) as they are at that moment.
    Returns (title, text) to show, or None if the user said no."""
    try:
        first = plan(key, *now(), **dict(look))
        if not ask(first.question):
            return None
        again = plan(key, *now(), **dict(look))
        if (again.targets, again.freed) != (first.targets, first.freed):
            raise Refused("The model's files changed while you were deciding. Nothing was deleted; try again.")
    except Refused as e:
        return REFUSED, str(e)
    except Exception as e:  # nothing has been removed yet
        return REFUSED, f"Praetorium couldn't check the model ({type(e).__name__}). Nothing was deleted."
    try:
        return TITLE, again.run()
    except Exception as e:
        return FAILED, f"{e or type(e).__name__}\n\nPress Refresh to see what is still there."
