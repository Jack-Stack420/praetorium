"""Launch profiles: data model and JSON storage (profiles.json, see where.py; not in git). Which models
exist is never stored: see detect.py."""
import json
import os
import shlex
import tempfile
import uuid
from dataclasses import asdict, dataclass, field, fields

from .system import LINUX
from .where import DATA, ROOT  # noqa: F401  (ROOT is taken from here by others)

DEFAULT_PATH = os.path.join(DATA, "profiles.json")
LOG_DIR = os.path.join(DATA, "logs")

KINDS = {"llama": "llama.cpp (llama-server)", "ollama": "Ollama"}


@dataclass
class Profile:
    name: str = "New profile"
    kind: str = "llama"          # "llama" or "ollama"
    id: str = ""
    model: str = ""              # llama: HF "repo:quant" or .gguf path; ollama: model name
    # llama-server options
    ngl: int | None = 99         # -ngl
    n_cpu_moe: int | None = None  # --n-cpu-moe
    ctx: int | None = 16384      # -c
    no_mmproj: bool = False      # --no-mmproj
    port: int = 9931
    extra_args: str = ""
    # Ollama options
    num_ctx: int | None = None
    num_gpu: int | None = None
    keep_alive: str = "24h"      # how long Ollama keeps the model loaded (default is only 5 min)
    system_prompt: str = ""      # built into the Hub's derived model (see ollama.run_model)
    # common
    open_chat: bool = True
    notes: str = ""
    tuning: list = field(default_factory=list)  # measured results, newest last

    def __post_init__(self):
        if not self.id:
            self.id = uuid.uuid4().hex[:8]

    @classmethod
    def from_dict(cls, d):
        known = {f.name for f in fields(cls)}  # ignore keys from other/future versions
        return cls(**{k: v for k, v in d.items() if k in known})


def llama_command(p):
    """The llama-server command line for a profile, as a list of arguments. --offline: llama-server only
    uses files already on the PC; without it -hf downloads a model that is missing."""
    model_is_file = p.model.lower().endswith(".gguf") or os.path.exists(p.model)
    cmd = ["llama-server", "-m" if model_is_file else "-hf", p.model, "--offline"]
    if p.ngl is not None:
        cmd += ["-ngl", str(p.ngl)]
    if p.n_cpu_moe is not None:
        cmd += ["--n-cpu-moe", str(p.n_cpu_moe)]
    if p.ctx is not None:
        cmd += ["-c", str(p.ctx)]
    if p.no_mmproj:
        cmd.append("--no-mmproj")
    cmd += ["--port", str(p.port)]
    if p.extra_args.strip():
        cmd += shlex.split(p.extra_args, posix=LINUX)  # Windows: backslashes are part of paths
    return cmd


class ProfileStore:
    """`saved`: what profiles.json holds. `profiles`: the list to show, made from the models found on the
    PC (detect.shown); empty until detected() is called. A saved profile whose model is gone keeps its
    settings in the file but is not in the list."""

    def __init__(self, path=None):
        self.path = path or DEFAULT_PATH
        self.saved = []
        self.profiles = []
        self.found = None  # the library.Library the list was made from
        if os.path.exists(self.path):
            self.load()

    def load(self):
        with open(self.path, encoding="utf-8") as f:
            data = json.load(f)
        self.saved = [Profile.from_dict(d) for d in data.get("profiles", [])]

    def detected(self, found):
        """These are the models on the PC now. Writes nothing."""
        self.found = found
        self._arrange()

    def _arrange(self):
        from . import detect  # it needs this module
        self.profiles = detect.shown(self.saved, self.found) if self.found else []

    def save(self):
        """Write atomically so a crash mid-save can't leave a half-written file."""
        data = {"version": 1, "profiles": [asdict(p) for p in self.saved]}
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:  # LF, as committed
            json.dump(data, f, indent=2)
        os.replace(tmp, self.path)

    def get(self, pid):
        return next((p for p in self.profiles + self.saved if p.id == pid), None)

    def is_saved(self, pid):
        return any(p.id == pid for p in self.saved)

    def upsert(self, profile):
        for i, p in enumerate(self.saved):
            if p.id == profile.id:
                self.saved[i] = profile
                break
        else:
            self.saved.append(profile)
        self.save()
        self._arrange()

    def delete(self, pid):
        self.saved = [p for p in self.saved if p.id != pid]
        self.save()
        self._arrange()
