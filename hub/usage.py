"""What the running model's memory is used for, and how much of its context is filled.

llama.cpp: the buffer sizes come from the -lv 4 server log; tokens in use from llama-server's
/slots (on by default; /metrics needs --metrics), or from the log if /slots doesn't answer.
Ollama: its runner is a llama-server too, and its output is in Ollama's server.log: buffer sizes and
tokens in use come from the latest load of the running model there; the context length and the
share on the CPU from /api/ps. Nothing in Ollama is changed.
"""
import json
import os
import re
import threading
import urllib.request

from . import ollama
from .system import LINUX
from .tuning import sum_host_buffers

INTERVAL = 5.0  # seconds between polls
# Linux: as a service it logs to the system journal, which isn't read (yet); this is where `ollama serve` is often sent to
OLLAMA_LOG = os.path.expanduser("~/.ollama/logs/server.log") if LINUX else os.path.expandvars(r"%LOCALAPPDATA%\Ollama\server.log")
OLLAMA_START = 'msg="starting llama-server"'  # one per model load, with the --model file
LOAD_LINES = ("buffer size", "llama_context:", "n_slots", "load_hparams:", "mtmd_backends:")
# e.g. "load_tensors:      Vulkan0 model buffer size =  3161.70 MiB" (or CUDA0, ROCm0, ...).
# CPU and *_Host buffers are not VRAM.
BUFFER = re.compile(r"(\w+):\s+(?!CPU|Host\b|\w+_Host\b)(\w+)\s+(model|KV|compute) buffer size\s*=\s*([\d.]+) MiB")
MMPROJ_SIZE = re.compile(r"load_hparams:\s+model size:\s*([\d.]+) MiB")  # the image-input add-on
MMPROJ_BACKEND = re.compile(r"mtmd_backends: using (\w+) backend")
NEW_CONTEXT = "llama_context: constructing llama_context"
N_CTX = re.compile(r"llama_context: n_ctx\s+=\s*(\d+)")
SLOT_CTX = re.compile(r"\bn_slots = \d+, n_ctx_slot = (\d+)")
LOG_TOKENS = re.compile(r"(?:stop processing: n_tokens|task\.n_tokens) = (\d+)")


def log_buffers(path):
    """parse_buffers() of a llama-server log file. None if there is no log."""
    if not path:
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return parse_buffers(f)
    except OSError:
        return None


def parse_buffers(lines):
    """VRAM llama-server said it allocated, in MB: weights, context (all KV caches), working (compute
    buffers) and vision (image input: mmproj weights + its compute buffer). Also ctx (context size in
    tokens) and slot_ctx (the most one conversation can use). None if the lines don't say."""
    context = working = vision_work = mmproj = 0.0
    weights = {}  # graphics card (Vulkan0, ROCm1, ...) -> MB: a model may be split over several
    ctx = slot_ctx = None
    mmproj_on_gpu = False
    for line in lines:
        if m := BUFFER.search(line):
            source, device, kind, size = m[1], m[2], m[3], float(m[4])
            if source.startswith(("mtmd", "clip")):
                vision_work += size
            elif kind == "model":
                weights[device] = size
            elif kind == "KV":
                context += size
            else:
                working += size
        elif NEW_CONTEXT in line:  # only the last context built counts
            context = working = 0.0
        elif m := N_CTX.search(line):
            ctx = int(m[1])
        elif m := SLOT_CTX.search(line):
            slot_ctx = int(m[1])
        elif m := MMPROJ_SIZE.search(line):
            mmproj = float(m[1])
        elif m := MMPROJ_BACKEND.search(line):
            mmproj_on_gpu = m[1] != "CPU"
    if not weights:
        return None
    return {"weights": sum(weights.values()), "context": context, "working": working,
            "vision": (mmproj if mmproj_on_gpu else 0) + vision_work,
            "ctx": ctx, "slot_ctx": slot_ctx or ctx}


class OllamaLog:
    """Follows Ollama's server.log for one model file: the buffer lines of its latest load, and the
    token count of its latest request. Only what is new in the file is read each time."""

    def __init__(self, blob, path=OLLAMA_LOG):
        self.blob, self.path = blob.lower(), path
        self._reset()

    def _reset(self):
        self.pos = 0
        self.lines = []  # of the latest load of this model
        self.used = None
        self.newest = False  # no other model has been loaded since, so request lines are this one's

    def read(self):
        """(split or None, tokens in use or None)."""
        try:
            if os.path.getsize(self.path) < self.pos:  # a new log: Ollama restarted
                self._reset()
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                new = f.read()
        except OSError:
            return None, None
        new = new[:new.rfind(b"\n") + 1]  # a half-written line waits for the next time
        self.pos += len(new)
        for line in new.decode("utf-8", "replace").splitlines():
            if OLLAMA_START in line:
                self.newest = self.blob in line.lower()
                if self.newest:
                    self.lines = []
                self.used = None
            elif self.newest:
                if any(key in line for key in LOAD_LINES):
                    self.lines.append(line)
                if m := LOG_TOKENS.search(line):
                    self.used = int(m[1])
        return parse_buffers(self.lines), self.used


def ollama_host_mb(model):
    """Host buffers (MB) of a loaded Ollama model, from its latest load in server.log; 0 if the log
    doesn't say. They show as shared GPU memory but are not overflow (see tuning)."""
    blob = ollama.model_file(model)
    if not blob:
        return 0
    log = OllamaLog(blob)
    log.read()
    return sum_host_buffers(log.lines)


def slot_tokens(slots):
    """(tokens in use, context size) from a /slots reply: the conversation worked on last."""
    if not slots:
        return None, None
    latest = max(slots, key=lambda s: (bool(s.get("is_processing")), s.get("id_task", -1)))
    return latest.get("n_prompt_tokens", 0), latest.get("n_ctx")  # prompt + reply so far


def log_tokens(path, tail=256 * 1024):
    """The last token count in the log: the whole conversation after a reply, the prompt during one."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - tail))
            found = LOG_TOKENS.findall(f.read().decode("utf-8", "replace"))
    except (OSError, TypeError):
        return None
    return int(found[-1]) if found else None


def fetch_slots(port):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/slots", timeout=4) as r:
        return json.load(r)


class UsagePoller:
    """Polls on its own thread, so a busy server never holds up sampling or the window.

    target() says what is running and ready: None, ("llama", port, log path) or ("ollama", model).
    """

    def __init__(self, target, interval=INTERVAL):
        self.target, self.interval = target, interval
        self._data = (None, None)  # (target it belongs to, data)
        self._buffers = (None, None)  # (log path, parsed buffers)
        self._ollama = (None, None)  # (model, OllamaLog)
        self._quit = threading.Event()

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self._quit.set()

    def snapshot(self):
        """{"kind", "split" (may be None), "used" (may be None), "limit"}, plus for Ollama "cpu"
        (percent of the model not on the GPU). None when nothing is ready."""
        target, data = self._data
        return data if target is not None and target == self.target() else None

    def context_tokens(self):
        data = self.snapshot()
        return data.get("used") if data else None

    def _run(self):
        seen, age = None, 0.0
        while not self._quit.is_set():
            target = self.target()
            # look every second so a newly ready model shows at once; poll it every `interval`
            if target != seen or age >= self.interval:
                seen, age = target, 0.0
                try:
                    self.poll(target)
                except Exception:  # a server that is going away must not end the thread
                    pass
            self._quit.wait(1.0)
            age += 1.0

    def poll(self, target):
        data = None
        if not target or target[0] != "ollama":
            self._ollama = (None, None)  # look the next Ollama model up afresh
        if target and target[0] == "ollama":
            data = self._poll_ollama(target[1])
        elif target:
            _, port, log = target
            if log != self._buffers[0] or self._buffers[1] is None:
                self._buffers = (log, log_buffers(log))
            split = self._buffers[1]
            try:
                used, limit = slot_tokens(fetch_slots(port))
            except Exception:  # --no-slots, or too busy to answer in time
                used, limit = log_tokens(log), None
            data = {"kind": "llama", "split": split, "used": used,
                    "limit": limit or (split["slot_ctx"] if split else None)}
        self._data = (target if data else None, data)

    def _poll_ollama(self, model):
        running = ollama.running(model)
        if not running or not running.get("context_length"):
            self._ollama = (None, None)
            return None
        if self._ollama[0] != model:
            blob = ollama.model_file(model)
            self._ollama = (model, OllamaLog(blob)) if blob else (None, None)
        split, used = self._ollama[1].read() if self._ollama[1] else (None, None)
        return {"kind": "ollama", "split": split, "used": used,
                "limit": running["context_length"], "cpu": ollama.cpu_percent(running)}
