"""Automatic tuning results: peak VRAM / RAM / shared memory of the running profile's own
model-runner processes (never whole-system numbers).

The Runner says when a run begins, becomes ready and ends; the Monitor feeds in every sample.
Both happen on background threads, so everything here is locked.
"""
import datetime as dt
import re
import threading
import time

import psutil

# Overflow = runner shared memory, minus the host buffers llama-server says it pinned, above this.
# (~0.2-0.9 GB is left over normally on Vulkan. With --load-mode none the CPU-side weights are a 13 GB host buffer.)
OVERFLOW_MB = 1024
# Ollama only: warn when at least this percent of the loaded model is on the CPU (from /api/ps).
CPU_WARN_PCT = 5
# needs -lv 4, e.g. "load_tensors:  Vulkan_Host model buffer size = 13418.64 MiB"
HOST_BUFFER = re.compile(r"\b\w+_Host\s+\w+ buffer size\s*=\s*([\d.]+) MiB")
OLLAMA_RUNNER = "Ollama runner"  # the label hub.sampler gives Ollama's model process
# llama-server's end-of-request lines: "... print_timing: ... | prompt eval time = 3729.48 ms / 217 tokens (...)"
TIMING = re.compile(r"print_timing:.*\| task (\d+) \|\s+(prompt eval|eval) time =\s*([\d.]+) ms /\s*(\d+) tokens")
# A request cut off by Stop never gets those, so it is measured from what was logged on the way.
# Each line starts with the time since launch as minutes.seconds.ms.us.
STAMP = re.compile(r"(\d+)\.(\d\d)\.(\d{3})\.(\d{3}) ")
TASK = re.compile(r"\| task (\d+) \|")
NEW_PROMPT = re.compile(r"\bnew prompt, .*task\.n_tokens = \d+")
CACHED = re.compile(r"\bcached n_tokens = (\d+), memory_seq_rm")  # tokens in the cache so far
PROGRESS = re.compile(r"prompt processing, n_tokens =\s*(\d+),.* t =\s*([\d.]+) s")  # newly read so far
GENERATED = re.compile(r"\bn_gen =\s*(\d+), tg =\s*([\d.]+) t/s")  # written so far


def log_speeds(path):
    """Average reading / writing tok/s over every request in a llama-server log (all tokens /
    all time), and how many prompt tokens the reading figure covers (cached ones aren't read
    again, so aren't counted). Requests cut off part-way count as far as the log got.
    Empty if there is no log or the run had no prompts."""
    totals = {"prompt eval": [0, 0.0], "eval": [0, 0.0]}  # tokens, ms
    # task -> (tokens, ms) so far, dropped once the end-of-request line arrives
    partial = {"prompt eval": {}, "eval": {}}
    prompts = {}  # task -> [start time in s, tokens already cached (None until logged)]
    if path:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    task = TASK.search(line)
                    if not task:
                        continue
                    task = task[1]
                    if m := TIMING.search(line):
                        totals[m[2]][0] += int(m[4])
                        totals[m[2]][1] += float(m[3])
                        partial[m[2]].pop(task, None)
                    elif m := GENERATED.search(line):
                        if float(m[2]):
                            partial["eval"][task] = (int(m[1]), int(m[1]) * 1000 / float(m[2]))
                    elif m := PROGRESS.search(line):
                        _furthest(partial["prompt eval"], task, int(m[1]), float(m[2]) * 1000)
                    elif (stamp := STAMP.match(line)) is None:
                        continue
                    elif NEW_PROMPT.search(line):
                        prompts[task] = [stamp_seconds(stamp), None]
                    elif (m := CACHED.search(line)) and task in prompts:
                        # short prompts finish before llama-server logs any progress line
                        start, cached = prompts[task]
                        if cached is None:
                            prompts[task][1] = int(m[1])
                        else:
                            _furthest(partial["prompt eval"], task, int(m[1]) - cached,
                                      (stamp_seconds(stamp) - start) * 1000)
        except OSError:
            pass
    for key, tasks in partial.items():
        for n, ms in tasks.values():
            totals[key][0] += n
            totals[key][1] += ms
    (read, read_ms), (written, write_ms) = totals["prompt eval"], totals["eval"]
    return speeds(read, read_ms / 1000, written, write_ms / 1000)


def speeds(read, read_s, written, write_s):
    """A tuning entry's speeds from the tokens read and written and the seconds each took."""
    out = {}
    if written and write_s:
        out["write_tps"] = round(written / write_s, 1)
    if read and read_s:
        out["read_tps"], out["read_tokens"] = round(read / read_s, 1), read
    return out


def stamp_seconds(stamp):
    """A STAMP match as seconds since llama-server started."""
    minutes, seconds, ms, us = map(int, stamp.groups())
    return minutes * 60 + seconds + ms / 1e3 + us / 1e6


def _furthest(tasks, task, n, ms):
    """Keep whichever measurement of a request covers the most tokens."""
    if n > tasks.get(task, (0, 0))[0]:
        tasks[task] = (n, ms)


def host_buffers_mb(path):
    """GPU-visible host memory llama-server allocated, from its log (0 if the log doesn't say)."""
    if not path:
        return 0
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return sum_host_buffers(f)
    except OSError:
        return 0


def sum_host_buffers(lines):
    """The *_Host buffers in these llama-server log lines, in MB."""
    return round(sum(float(m[1]) for m in map(HOST_BUFFER.search, lines) if m))


class PeakTracker:
    own_memory = True  # False without a graphics card that has memory of its own to run out of

    def __init__(self, on_overflow=None):
        self.on_overflow = on_overflow  # called once per run with (profile name, shared MB)
        self._lock = threading.Lock()
        self._run = None
        # runner pid -> its host buffers in MB (None while loading). Kept after the run ends,
        # because the process is still there for a moment while it is being stopped.
        self._host = {}

    def begin(self, profile, pid=None, ignore=(), log=None):
        """Start tracking. llama.cpp: `pid` is its llama-server. Ollama: every runner process
        except those in `ignore` (the ones that were there before this run)."""
        with self._lock:
            self._run = {"name": profile.name, "kind": profile.kind, "pid": pid, "ignore": set(ignore),
                         "ready": False, "adopted": False, "warned": False, "t0": time.time(),
                         "seen": False, "vram": 0, "ram": 0, "shared": 0, "log": log, "host": 0,
                         "pids": set(),  # Ollama: the runner processes seen in this run
                         "cpu": 0}  # percent on the CPU, once it has been warned about
            if profile.kind == "llama":
                self._host[pid] = None

    def log_path(self):
        """The current run's server log (also known for a server found already running)."""
        with self._lock:
            return self._run["log"] if self._run else None

    def ready(self, adopted=False, host=0):
        """`host`: an Ollama runner's host buffers in MB (llama.cpp's are read from the run's log)."""
        with self._lock:
            run = self._run
            if run:
                run["ready"], run["adopted"] = True, adopted
                # every buffer has been allocated and logged by now
                if run["kind"] == "llama":
                    run["host"] = host_buffers_mb(run["log"])
                    self._host.update(dict.fromkeys(_family(run["pid"]), 0))
                    self._host[run["pid"]] = run["host"]
                else:
                    run["host"] = host
                    self._host.update(dict.fromkeys(run["pids"], host))

    def cpu_share(self, percent):
        """Ollama: how much of the ready model is on the CPU. True if that is worth a warning now
        (at most once per run)."""
        with self._lock:
            run = self._run
            if not run or not run["ready"] or run["cpu"] or percent < CPU_WARN_PCT:
                return False
            run["cpu"] = percent
            return True

    def shared_excess(self, rows):
        """Shared memory (MB) of these model processes that is not a known host buffer. A runner
        that is still loading is left out: what it will pin is not known yet."""
        with self._lock:
            total = 0
            for r in rows:
                host = self._host.get(r["pid"], 0)
                if host is not None:
                    total += max(0, r["shared"] - host)
            return total

    def add(self, rows):
        """One sample: the sampler's per-process rows."""
        warn = None
        with self._lock:
            run = self._run
            if not run:
                return
            if run["kind"] == "ollama":
                mine = [r for r in rows if r["name"] == OLLAMA_RUNNER and r["pid"] not in run["ignore"]]
            else:
                pids = _family(run["pid"])
                mine = [r for r in rows if r["pid"] in pids]
            if not mine:
                return
            run["seen"] = True
            for key in ("vram", "ram", "shared"):
                run[key] = max(run[key], sum(r[key] for r in mine))
            if run["kind"] == "ollama":
                run["pids"].update(r["pid"] for r in mine)
                self._host.update(dict.fromkeys(run["pids"], run["host"] if run["ready"] else None))
            excess = run["shared"] - run["host"]
            if self.own_memory and run["ready"] and excess > OVERFLOW_MB and not run["warned"]:
                run["warned"] = True
                warn = (run["name"], excess)
        if warn and self.on_overflow:
            self.on_overflow(*warn)

    def finish(self, note=""):
        """End the run. Returns a tuning entry, or None if it never became ready or was never sampled."""
        with self._lock:
            run, self._run = self._run, None
        if not run or not run["ready"] or not run["seen"]:
            return None
        mins = (time.time() - run["t0"]) / 60
        notes = [f"ran {mins:.0f} min" if mins >= 1 else "ran under 1 min"]
        if run["adopted"]:
            notes = [f"tracked {notes[0][4:]} (found already running)"]
        if self.own_memory and run["shared"] - run["host"] > OVERFLOW_MB:
            notes.append("VRAM overflowed")
        if run["cpu"]:
            notes.append(f"{run['cpu']:.0f}% on CPU")
        if note:
            notes.append(note)
        return {"date": f"{dt.datetime.now():%Y-%m-%d %H:%M}", "vram_mb": run["vram"],
                "ram_mb": run["ram"], "shared_mb": run["shared"], "note": ", ".join(notes)}


def _family(pid):
    """The llama-server process and anything it spawned."""
    try:
        return {pid} | {c.pid for c in psutil.Process(pid).children(recursive=True)}
    except psutil.Error:
        return {pid}
