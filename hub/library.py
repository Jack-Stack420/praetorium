"""The models already on this PC: Ollama's, and the GGUF files in the Hugging Face and llama.cpp
caches and the usual model folders, which profiles use them and which are in use now.
`python -m hub.library` prints the list.

It also makes the pre-filled profile for "Add profile"; saving it is the window's job.

Read only. Ollama is only asked for its lists (/api/tags, and /api/ps for what is loaded); its files
are not read, it is not started, and nothing is ever loaded or downloaded. The caches are looked at
by file name and size; a running llama-server by its command line (never shown). No Tk.
"""
import os
import re
import shutil
from dataclasses import dataclass, field

from . import ollama
from .profiles import ROOT, Profile, llama_command
from .runner import IDLE, READY, STOPPING, find_llama_servers, fresh_env
from .system import LINUX

OLLAMA, HF, LLAMA_CPP, FOLDER = "Ollama", "Hugging Face cache", "llama.cpp cache", "Folder"
OLLAMA_OFF = "Ollama isn't running, so its models are not listed. They appear by themselves once it runs."
DERIVED = re.compile(r"hub-[0-9a-f]{8}(:latest)?")  # the Hub's own copies (ollama.derived_name)
# llama-server's arguments that name a model file ("path"), a Hugging Face repo, or a file in one
MODEL_ARGS = {**dict.fromkeys(("-m", "--model", "--mmproj", "-mm", "-md", "--model-draft", "--lora"), "path"),
              **dict.fromkeys(("-hf", "-hfr", "--hf-repo", "-hfd", "-hfrd", "--hf-repo-draft"), "repo"),
              **dict.fromkeys(("-hff", "--hf-file"), "file")}
SPLIT = re.compile(r"-(\d{5})-of-(\d{5})(?=\.gguf$)", re.I)  # one part of a model cut into several files
QUANT = re.compile(r"[-._]((?:I?Q\d+(?:_[A-Z0-9]+)*)|BF16|FP?16|FP?32)$", re.I)


@dataclass
class Model:
    name: str                 # Ollama: its model name; a file: "org/repo:QUANT", else the file's name
    source: str               # OLLAMA, HF, LLAMA_CPP or FOLDER
    size: int = 0             # bytes on disk, add-ons included
    folder: str = ""
    repo: str = ""            # "org/repo" of a Hugging Face file
    quant: str = ""
    files: list = field(default_factory=list)   # [(path, bytes)] of the model itself
    addons: list = field(default_factory=list)  # [(path, bytes)] of its vision add-on (mmproj)
    digest: str = ""          # Ollama's

    @property
    def key(self):
        return f"{self.source}|{self.files[0][0] if self.files else self.name}"


@dataclass
class Library:
    models: list
    ollama_problem: str = ""  # why Ollama's models are missing, or ""
    loaded: list = field(default_factory=list)   # names Ollama has loaded now
    servers: list = field(default_factory=list)  # command lines of the running llama-servers
    hf_cache: str = ""  # the folder llama-server's -hf reads, or "" if that can't be told
    engines: dict | None = None  # {"llama": is llama-server here, "ollama": is Ollama}, or None if not looked at

    @property
    def total(self):
        """Bytes of all the models; two Ollama names for the same model count once."""
        seen, total = set(), 0
        for m in self.models:
            if m.digest and m.digest in seen:
                continue
            seen.add(m.digest)
            total += m.size
        return total


def size_text(size):
    """1 GB = 1024 MB, as Explorer and the rest of the Hub count."""
    return f"{size / 1024 ** 3:.1f} GB" if size >= 1024 ** 3 / 10 else f"{size / 1024 ** 2:.0f} MB"


# ---- where to look
def home_dir(env, home=None):
    return home or env.get("USERPROFILE") or os.path.expanduser("~")


def cache_dirs(env, home=None):
    """[(folder, source)] that exist: the ones the environment names, then the usual ones. All of them
    are looked in, as a model downloaded before a variable was set is still on the PC."""
    home = home_dir(env, home)
    found = []
    for name, sub, source in (("LLAMA_CACHE", "", LLAMA_CPP), ("HF_HUB_CACHE", "", HF),
                              ("HUGGINGFACE_HUB_CACHE", "", HF), ("HF_HOME", "hub", HF),
                              ("XDG_CACHE_HOME", os.path.join("huggingface", "hub"), HF)):
        if env.get(name):
            found.append((os.path.join(env[name], sub) if sub else env[name], source))
    found.append((os.path.join(home, ".cache", "huggingface", "hub"), HF))
    local = env.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
    found.append((os.path.join(local, "llama.cpp"), LLAMA_CPP))
    found.append((os.path.join(home, ".cache", "llama.cpp"), LLAMA_CPP))
    out, seen = [], set()
    for path, source in found:
        real = os.path.normcase(os.path.realpath(path))
        if real not in seen and os.path.isdir(path):
            seen.add(real)
            out.append((os.path.abspath(path), source))
    return out


def model_folders(env, home=None):
    """[(folder, how many levels below it to look)] that exist: where .gguf files are usually kept
    outside the caches."""
    home = home_dir(env, home)
    places = [(os.path.join(home, ".lmstudio", "models"), 3), (os.path.join(home, ".cache", "lm-studio", "models"), 3),
              (os.path.join(home, "models"), 3), (os.path.join(home, "Downloads"), 1)]
    return [(path, depth) for path, depth in places if os.path.isdir(path)]


OLLAMA_SERVICE = "/usr/share/ollama/.ollama/models"  # Linux: where its service keeps them


def ollama_dir(env, home=None):
    if env.get("OLLAMA_MODELS"):
        return env["OLLAMA_MODELS"]
    own = os.path.join(home_dir(env, home), ".ollama", "models")
    return OLLAMA_SERVICE if LINUX and not os.path.isdir(own) and os.path.isdir(OLLAMA_SERVICE) else own


# ---- GGUF files
def _ggufs(folder, seen):
    """[(path, bytes)] of the .gguf files under `folder`, each real file once (a cache may hold links
    to its blobs). Links to folders are not followed; a link to nothing is left out."""
    out = []
    for base, dirs, names in os.walk(folder):
        dirs.sort()
        for name in sorted(names):
            if not name.lower().endswith(".gguf"):
                continue
            path = os.path.join(base, name)
            real = os.path.normcase(os.path.realpath(path))
            if real in seen:
                continue
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            seen.add(real)
            out.append((path, size))
    return out


def _is_addon(path):
    return "mmproj" in os.path.basename(path).lower()


def _stem(path):
    """The file name without .gguf and without its part number."""
    return os.path.splitext(SPLIT.sub("", os.path.basename(path)))[0]


def _grouped(files, source, repo=""):
    """Models from one repo's (or one flat folder's) files: the parts of a split model together,
    the add-on in its model's row."""
    groups = {}  # name without the part number -> [(path, bytes)]
    for path, size in files:
        if not _is_addon(path):
            groups.setdefault(_stem(path).lower(), []).append((path, size))
    models = []
    for parts in groups.values():
        stem = _stem(parts[0][0])
        quant = QUANT.search(stem)
        models.append(Model(stem + ".gguf", source, repo=repo, quant=quant[1] if quant else "",
                            files=parts, folder=os.path.dirname(parts[0][0])))
    if repo:
        quants = [m.quant.lower() for m in models]
        for m in models:  # "repo:quant" as a profile writes it, if that names only one file
            if m.quant and quants.count(m.quant.lower()) == 1:
                m.name = f"{repo}:{m.quant}"
            else:
                m.name = f"{repo}/{m.name}"
    models.sort(key=lambda m: m.name.lower())
    for path, size in (f for f in files if _is_addon(f[0])):
        owner = models[0] if models else None
        if not repo:  # a flat folder holds many repos' files: the add-on's name says whose it is
            plain = re.sub(r"mmproj[-_]?", "", _stem(path), flags=re.I).lower()
            plain = QUANT.sub("", plain)
            owner = next((m for m in models if plain and QUANT.sub("", _stem(m.files[0][0]).lower()) == plain),
                         None)
        if owner:
            owner.addons.append((path, size))
        else:  # no model to belong to: a row of its own, as it still takes the space
            name = os.path.basename(path)
            models.append(Model(f"{repo}/{name}" if repo else name, source, repo=repo, files=[(path, size)],
                                folder=os.path.dirname(path)))
    for m in models:
        m.size = sum(size for _, size in m.files + m.addons)
    return models


def folder_models(places, seen):
    """The models in plain folders; `places` is what model_folders() returns. Hidden folders and linked
    ones are skipped."""
    models = []
    for top, depth in places:
        for base, dirs, names in os.walk(top):
            level = 0 if base == top else os.path.relpath(base, top).count(os.sep) + 1
            dirs[:] = sorted(d for d in dirs if not d.startswith((".", "__"))) if level < depth else []
            files = []
            for name in sorted(names):
                path = os.path.join(base, name)
                real = os.path.normcase(os.path.realpath(path)) if name.lower().endswith(".gguf") else None
                if real is None or real in seen:
                    continue
                try:
                    files.append((path, os.path.getsize(path)))
                except OSError:  # gone meanwhile, or a link to nothing
                    continue
                seen.add(real)
            models += _grouped(files, FOLDER)
    return models


def cached_models(dirs, seen=None):
    """The models in the caches. `dirs` is what cache_dirs() returns; `seen` gets the files' real paths."""
    models, seen = [], set() if seen is None else seen
    for folder, source in dirs:
        try:
            entries = sorted(os.listdir(folder))
        except OSError:
            continue
        flat = []
        for entry in entries:
            path = os.path.join(folder, entry)
            if entry.startswith("models--") and os.path.isdir(path):  # the Hugging Face layout
                repo = entry[len("models--"):].replace("--", "/")
                # snapshots has the names; blobs only the contents they may link to
                models += _grouped(_ggufs(os.path.join(path, "snapshots"), seen), HF, repo)
            elif os.path.isfile(path) and entry.lower().endswith(".gguf"):
                real = os.path.normcase(os.path.realpath(path))
                if real not in seen:
                    seen.add(real)
                    flat.append((path, os.path.getsize(path)))
        models += _grouped(flat, source)
    return models


# ---- Ollama
def ollama_tags():
    """Ollama's list of installed models. Raises OSError if it isn't running."""
    return ollama._get("/api/tags", timeout=5).get("models", [])


def ollama_models(folder, tags=ollama_tags):
    """(models, problem). The Hub's own derived copies and Ollama's cloud models (nothing on disk)
    are left out."""
    try:
        listed = tags()
    except ConnectionRefusedError:
        return [], OLLAMA_OFF
    except Exception as e:
        return [], f"Ollama didn't give its list ({type(e).__name__}). Praetorium asks again by itself."
    models = []
    for entry in listed:
        name = entry.get("name") or entry.get("model") or ""
        if not name or DERIVED.fullmatch(name) or entry.get("remote_host") or entry.get("remote_model"):
            continue
        models.append(Model(name, OLLAMA, size=entry.get("size") or 0, folder=folder,
                            digest=entry.get("digest") or ""))
    models.sort(key=lambda m: m.name.lower())
    return models, ""


def ollama_loaded():
    """The names Ollama has loaded now (loads nothing)."""
    return [m.get("name") or m.get("model") or "" for m in ollama._get("/api/ps").get("models", [])]


def llama_servers():
    return [cmd for _, _, cmd in find_llama_servers()]


# ---- who uses what
def references(args):
    """[(kind, value)] of what a llama-server command line names; kind is as in MODEL_ARGS."""
    out = []
    for i, arg in enumerate(args):
        flag, eq, value = arg.partition("=")
        if flag in MODEL_ARGS:
            if not eq:
                value = args[i + 1] if i + 1 < len(args) else ""
            value = value.strip().strip("\"'")
            if value:
                out.append((MODEL_ARGS[flag], value))
    return out


def _same(path):
    return os.path.normcase(os.path.realpath(path))


def named_by(args, models):
    """{row key: sure} for the cached files a llama-server command line means. `sure` is False when
    it doesn't say which of several files it takes: each of them may be the one."""
    found = {}
    files = [m for m in models if m.source != OLLAMA]
    refs = references(args)
    wanted = [os.path.basename(v).lower() for kind, v in refs if kind == "file"]

    def mark(rows, sure):
        for m in rows:
            found[m.key] = sure or found.get(m.key, False)

    for kind, value in refs:
        if kind == "path":
            # a relative path is the Hub's own folder's; another program's can't be known
            full = _same(os.path.join(ROOT, value))
            hit = [m for m in files if any(_same(p) == full for p, _ in m.files + m.addons)]
            if hit or os.path.isabs(value):
                mark(hit, True)
            else:
                name = os.path.basename(value).lower()
                mark([m for m in files if any(os.path.basename(p).lower() == name
                                              for p, _ in m.files + m.addons)], False)
        elif kind == "repo":
            repo, _, tag = value.partition(":")
            repo, tag = repo.lower(), tag.lower()
            flat = repo.replace("/", "_") + "_"  # how the old llama.cpp cache names its files
            rows = [m for m in files if m.repo.lower() == repo
                    or (not m.repo and m.name.lower().startswith(flat))]
            if wanted:
                exact = [m for m in rows if any(os.path.basename(p).lower() in wanted for p, _ in m.files)]
            elif tag:
                exact = [m for m in rows if m.quant.lower() == tag
                         or any(os.path.basename(p).lower() == tag for p, _ in m.files)]
            else:
                exact = rows if len(rows) == 1 else []
            mark(exact or rows, bool(exact))
    return found


def profile_rows(profile, models):
    """{row key: sure} for the models a profile uses."""
    if profile.kind == "ollama":
        name = ollama.norm(profile.model)
        return {m.key: True for m in models if m.source == OLLAMA and ollama.norm(m.name) == name}
    try:
        args = llama_command(profile)
    except ValueError:  # extra arguments with a quote that is never closed
        args = ["llama-server", "-m" if profile.model.lower().endswith(".gguf") else "-hf", profile.model]
    return named_by(args, models)


def used_by(models, profiles):
    """{row key: [profile names]}; "maybe Name" when the profile doesn't say which file it takes."""
    out = {}
    for p in profiles:
        for key, sure in profile_rows(p, models).items():
            out.setdefault(key, []).append(p.name if sure else f"maybe {p.name}")
    return out


def in_use(found, profiles, running=None, state=IDLE):
    """{row key: "Running" | "Loading" | "Stopping" | "Loaded"}. `running` and `state` are the Hub's
    own model; the rest is what the scan saw (started by anything)."""
    out = {}
    models = found.models
    if running is not None and state != IDLE:
        word = "Running" if state == READY else "Stopping" if state == STOPPING else "Loading"
        out.update(dict.fromkeys(profile_rows(running, models), word))
    for args in found.servers:
        for key in named_by(args, models):
            out.setdefault(key, "Running")
    derived = {ollama.norm(ollama.derived_name(p)): p.model for p in profiles if p.kind == "ollama"}
    for name in found.loaded:
        if name:
            name = ollama.norm(derived.get(ollama.norm(name), name))
            for m in models:
                if m.source == OLLAMA and ollama.norm(m.name) == name:
                    out.setdefault(m.key, "Loaded")
    return out


# ---- a new profile
def active_cache(env, home=None):
    """The Hugging Face cache llama-server's -hf reads, or "" if that can't be told."""
    if env.get("LLAMA_CACHE"):
        return ""
    for name, sub in (("HF_HUB_CACHE", ""), ("HUGGINGFACE_HUB_CACHE", ""), ("HF_HOME", "hub"),
                      ("XDG_CACHE_HOME", os.path.join("huggingface", "hub"))):
        if env.get(name):
            return os.path.join(env[name], sub) if sub else env[name]
    return os.path.join(home_dir(env, home), ".cache", "huggingface", "hub")


def _main_snapshot(repo_folder):
    """The folder of the version the cache calls current (refs/main), or ""."""
    try:
        with open(os.path.join(repo_folder, "refs", "main"), encoding="ascii") as f:
            commit = f.read().strip()
    except (OSError, UnicodeDecodeError):
        return ""
    return os.path.join(repo_folder, "snapshots", commit) if commit else ""


def _inside(path, folder):
    return os.path.normcase(os.path.abspath(path)).startswith(os.path.normcase(os.path.abspath(folder)) + os.sep)


def model_value(m, hf_cache):
    """What a profile's Model field gets for a cached file: "repo:quant" if -hf then finds these very
    files without downloading them, else the first file's full path."""
    current = []
    if m.source == HF and hf_cache:
        repo_folder = os.path.join(hf_cache, "models--" + m.repo.replace("/", "--"))
        main = _main_snapshot(repo_folder)
        current = [p for p, _ in m.files if main and _inside(p, main)]
        if m.name == f"{m.repo}:{m.quant}" and len(current) == len(m.files):
            return m.name
    return current[0] if current else m.files[0][0]


def can_add(m):
    """A profile can be made from it: not for an add-on that has no model."""
    return m.source == OLLAMA or not all(_is_addon(p) for p, _ in m.files)


def new_profile(m, found, taken=()):
    """The New profile window's starting values for a model, or None. The name is not one of `taken`.
    Nothing is saved here."""
    if not can_add(m):
        return None
    if m.source == OLLAMA:
        short = m.name.rsplit("/", 1)[-1].removesuffix(":latest").replace(":", " ")
        profile = Profile(kind="ollama", model=m.name)
        base, end = short, " (Ollama)"
    else:
        value = model_value(m, found.hf_cache)
        profile = Profile(kind="llama", model=value)
        # with -hf llama-server fetches a repo's vision add-on: none here means that would be a download
        profile.no_mmproj = value == m.name and not any(o.addons for o in found.models
                                                        if o.repo == m.repo and o.source == m.source)
        if m.repo:
            base = re.sub(r"[-_.]gguf$", "", m.repo.rsplit("/", 1)[-1], flags=re.I)
            base += f" {m.quant}" if m.quant else ""
        else:
            base = _stem(m.files[0][0])
        end = ""
    used = {name.lower() for name in taken}
    profile.name, n = base + end, 1
    while profile.name.lower() in used:
        n += 1
        profile.name = f"{base} {n}{end}"
    return profile


# ---- all of it
def scan(env=None, home=None, tags=ollama_tags, loaded=ollama_loaded, servers=llama_servers):
    """Everything on the PC. Tests pass their own folders (env, home), Ollama lists (tags, loaded)
    and running servers."""
    real = env is None
    env = fresh_env_with_user() if real else env
    hf_cache = active_cache(env, home)
    if real and hf_cache != active_cache(os.environ, home):
        hf_cache = ""  # changed since the Hub started: the llama-server it starts still gets the old one
    listed, problem = ollama_models(ollama_dir(env, home), tags)
    now = []
    if not problem:
        try:
            now = loaded()
        except Exception:  # it stopped between the two questions
            pass
    seen = set()
    files = cached_models(cache_dirs(env, home), seen)
    files += folder_models(model_folders(env, home), seen)
    engines = {"llama": bool(shutil.which("llama-server", path=env.get("PATH", ""))),
               "ollama": not problem or bool(ollama.exe(env))} if real else None
    return Library(listed + files, problem, now, servers(), hf_cache, engines)


def _marks(models):
    return {(m.key, m.size, m.digest) for m in models}


def quick_look(files=True, env=None, home=None, tags=None):
    """(Ollama's models or None if it doesn't answer, the model files or None if not asked for), only to be
    compared: file names and sizes and one question to Ollama, some 10 ms."""
    env = fresh_env_with_user() if env is None else env
    listed, problem = ollama_models("", tags or ollama_tags)
    seen, on_disk = set(), None
    if files:
        on_disk = _marks(cached_models(cache_dirs(env, home), seen) + folder_models(model_folders(env, home), seen))
    return None if problem else _marks(listed), on_disk


def changes(found, look):
    """(Ollama's list differs, the files differ) between a scan and a quick_look(). An Ollama that no
    longer answers is no change: its models are still on the PC."""
    listed, on_disk = look
    ollama_now = listed is not None and (bool(found.ollama_problem)
                                         or listed != _marks(m for m in found.models if m.source == OLLAMA))
    return ollama_now, on_disk is not None and on_disk != _marks(m for m in found.models if m.source != OLLAMA)


def fresh_env_with_user():
    """The environment, with the cache variables as Windows has them now (set after the Hub started
    counts too)."""
    env = fresh_env()
    try:
        import winreg
        for hive, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                          (winreg.HKEY_CURRENT_USER, "Environment")):
            try:
                with winreg.OpenKey(hive, sub) as key:
                    for name in ("OLLAMA_MODELS", "LLAMA_CACHE", "HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE",
                                 "HF_HOME", "XDG_CACHE_HOME"):
                        try:
                            env[name] = os.path.expandvars(winreg.QueryValueEx(key, name)[0])
                        except OSError:
                            pass
            except OSError:
                pass
    except ImportError:
        pass
    return env


def listing(library):
    """What `python -m hub.library` prints."""
    lines = []
    for m in library.models:
        lines.append(f"{size_text(m.size):>9}  {m.source:<18}  {m.name}")
        if m.addons:
            lines += [f"{'':31}{os.path.basename(p)}  {size_text(s)}" for p, s in m.files + m.addons]
    lines.append(f"{size_text(library.total):>9}  in {len(library.models)} models")
    if library.ollama_problem:
        lines.append(library.ollama_problem)
    return "\n".join(lines)


if __name__ == "__main__":
    print(listing(scan()))
