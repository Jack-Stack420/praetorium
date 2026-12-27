"""Memory sampling for the Hub: GPU VRAM / shared memory / RAM, per-process numbers and events.

  * Ollama's own llama-server process is labelled "Ollama runner".
  * Ollama's tray app ("ollama app") is not a model runner.
  * ollama CLI processes (ollama run / ollama stop / ...) never create started/stopped events.
  * The CSV is logs\\hub-memory-DATE.csv. Its context_tokens column has the tokens in use by the running
    model, else nothing. While no model is running it gets fewer rows (dailycsv.py); `model_running` says so.
"""
import collections
import datetime as dt
import os
import shutil
import subprocess
import threading
import time

from .dailycsv import DailyCsv
from .profiles import LOG_DIR
from .runner import is_ollama_runner
from .system import LINUX, say

MB = 1024 * 1024
# Process names treated as "model runners" (matched against the name without .exe)
LLM_NAMES = ["ollama", "llama-server", "llama-cli", "llama-run", "llamafile", "lm studio",
             "lmstudio", "lms", "koboldcpp", "jan", "text-generation", "vllm", "localai"]
NOT_RUNNERS = ["ollama app"]  # Ollama's tray app: it never holds a model
# these run only with a model; the others (LM Studio, say) count as running one from this much memory up
MODEL_PROCESSES = ["llama-server", "ollama runner", "llama-cli", "llama-run", "llamafile"]
MODEL_VRAM_MB, MODEL_RAM_MB = 300, 1024
SHOW_ANY_VRAM_MB = 256  # also list any other process using at least this much VRAM


def stem(name):
    return name[:-4] if name.lower().endswith(".exe") else name


def is_llm(name):
    s = stem(name).lower()
    return s not in NOT_RUNNERS and any(s == n or s.startswith(n) for n in LLM_NAMES)


def holds_model(r):
    """True if the process of a sample's row has a model loaded, or is loading one."""
    return r["llm"] and (r["name"].lower() in MODEL_PROCESSES or r["vram"] > MODEL_VRAM_MB
                         or r["ram"] > MODEL_RAM_MB)


def gb(mb):
    return f"{mb / 1024:.1f} GB"


def detect_gpu():
    """(name, total VRAM in MB) from nvidia-smi, or (None, None)."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None, None
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        name, total = [x.strip() for x in out.strip().splitlines()[0].split(",")]
        return name, int(float(total))
    except Exception:
        return None, None


CSV_COLUMNS = ["time", "gpu_vram_used_mb", "gpu_shared_mb", "system_ram_used_mb",
               "model_vram_mb", "model_shared_mb", "model_ram_mb", "model_processes", "context_tokens"]


def _add_column(path, columns):
    """Give a CSV started by an older Hub the new header (its old rows just end one field early)."""
    try:
        with open(path, encoding="utf-8", newline="") as f:
            header, rest = f.readline(), f.read()
        if header.strip().split(",") == columns[:-1]:
            with open(path + ".tmp", "w", encoding="utf-8", newline="") as f:
                f.write(",".join(columns) + "\r\n" + rest)
            os.replace(path + ".tmp", path)
    except OSError:  # e.g. open in Excel: keep logging, the extra field just has no heading
        pass


class Sampler:
    """What the samplers of both systems share."""

    def __init__(self, ps):
        self.ps = ps
        self.kinds = {}  # pid -> (name, label, is_cli); looked up once per process

    def classify(self, pid, name):
        """(label to show, True if it is a short-lived ollama CLI command)."""
        known = self.kinds.get(pid)
        if known and known[0] == name:
            return known[1], known[2]
        label, cli = stem(name), False
        try:
            low = label.lower()
            if low == "llama-server" and is_ollama_runner(self.ps.Process(pid)):
                label = "Ollama runner"
            elif low == "ollama":  # the service is `ollama serve`; anything else is a command
                args = [a.lower() for a in self.ps.Process(pid).cmdline()[1:]]
                if args[:1] == ["runner"]:
                    label = "Ollama runner"
                elif "serve" not in args:
                    cli, label = True, "ollama CLI"
        except self.ps.Error:  # already gone, or can't be inspected
            cli = label.lower() == "ollama"
        self.kinds[pid] = (name, label, cli)
        return label, cli


class WindowsSampler(Sampler):
    """Reads Windows' own GPU memory counters (same source as Task Manager), the process list and psutil."""

    COUNTERS = {
        "proc_ded": r"\GPU Process Memory(*)\Dedicated Usage",
        "proc_sh": r"\GPU Process Memory(*)\Shared Usage",
        "ad_ded": r"\GPU Adapter Memory(*)\Dedicated Usage",
        "ad_sh": r"\GPU Adapter Memory(*)\Shared Usage",
    }

    def __init__(self, counters=None):
        """`counters`: machine.Graphics.counters, for a PC with more than one graphics chip."""
        import psutil
        import win32pdh
        from .winperf import process_list
        super().__init__(psutil)
        self.pdh, self.process_list = win32pdh, process_list
        self.fmt = getattr(win32pdh, "PDH_FMT_LARGE", 0x400)
        self.query, self.handles, self.built_at, self.llm_pids = None, {}, 0.0, set()
        self.counters, self.mine = counters, None

    def _build(self):
        pdh = self.pdh
        if self.query is not None:
            try:
                pdh.CloseQuery(self.query)
            except Exception:
                pass
        self.query = pdh.OpenQuery()
        add = getattr(pdh, "AddEnglishCounter", pdh.AddCounter)
        self.handles = {}
        for key, path in self.COUNTERS.items():
            try:
                self.handles[key] = add(self.query, path)
            except Exception:
                self.handles[key] = None
        self.built_at = time.time()
        self.mine = self.counters() if self.counters else None  # a driver update gives the card new names

    def _of_card(self, key):
        """Bytes in use on the card shown (the only one, without `counters`). What each program uses is counted on all."""
        values = self._array(key)
        if self.mine:
            own = [v for name, v in values.items() if name.lower().startswith(self.mine)]
            if own:
                return sum(own)
            self.built_at = 0.0  # look it up again with the next sample
        return max(values.values(), default=0)

    def _array(self, key):
        h = self.handles.get(key)
        if h is None:
            return {}
        try:
            return self.pdh.GetFormattedCounterArray(h, self.fmt)
        except Exception:
            return {}

    @staticmethod
    def _pid(instance):  # "pid_1234_luid_0x..._phys_0" -> 1234
        try:
            return int(instance.split("_")[1])
        except (IndexError, ValueError):
            return None

    def sample(self):
        ps = self.ps
        # one system call for all of them: psutil.process_iter took a quarter second of CPU a sample
        procs = {pid: (name, rss) for pid, name, _, _, _, rss in self.process_list()}
        self.kinds = {pid: v for pid, v in self.kinds.items() if pid in procs}

        llm_pids = {pid for pid, (n, _) in procs.items() if is_llm(n)}
        # Re-create the counter query when model processes appear/disappear (new instances)
        if self.query is None or llm_pids != self.llm_pids or time.time() - self.built_at > 30:
            self._build()
            self.llm_pids = llm_pids
        try:
            self.pdh.CollectQueryData(self.query)
        except Exception:
            self.query = None
            raise

        ded, sh = collections.Counter(), collections.Counter()
        for counter, total in (("proc_ded", ded), ("proc_sh", sh)):
            for inst, val in self._array(counter).items():
                pid = self._pid(inst)
                if pid is not None:
                    total[pid] += val
        ad_ded, ad_sh = self._of_card("ad_ded"), self._of_card("ad_sh")

        vm = ps.virtual_memory()
        rows = []
        for pid, (name, rss) in procs.items():
            llm = pid in llm_pids
            if llm or ded[pid] >= SHOW_ANY_VRAM_MB * MB:
                label, cli = self.classify(pid, name) if llm else (stem(name), False)
                rows.append({"pid": pid, "name": label, "cli": cli, "llm": llm,
                             "vram": ded[pid] // MB, "shared": sh[pid] // MB, "ram": rss // MB})
        return {"gpu_ded": ad_ded // MB, "gpu_sh": ad_sh // MB,
                "ram_used": (vm.total - vm.available) // MB, "ram_total": vm.total // MB, "procs": rows}


class Monitor:
    """Samples on a background thread, keeps an hour of history, logs events and a CSV."""

    def __init__(self, sampler=None, interval=1.0, history_secs=3600, log_dir=LOG_DIR, graphics=None):
        """`graphics`: machine.Graphics; None is a graphics card, as before there was a choice."""
        self.sampler, self.interval, self.graphics = sampler, interval, graphics
        self._unknown = 8192 if graphics is None or graphics.live else 0  # MB of VRAM, until it is known
        self.listeners = []  # called with every sample's process rows (e.g. tuning peaks)
        self.context_source = None  # returns the tokens in use, or None
        self.points = collections.deque(maxlen=int(history_secs / interval) + 10)
        self.events = collections.deque(maxlen=200)
        self.procs, self.ram_total, self.error = [], 0, None
        self.gpu_name, self.vram_total = "GPU", 0
        self.lock = threading.Lock()
        self.tracked = {}  # pid -> {name, rep_v, rep_r, recent}
        self.first = True
        self.model_running = None  # True or False as of the last sample; None: not known
        self.csv = DailyCsv(log_dir, "memory", CSV_COLUMNS, upgrade=lambda path: _add_column(path, CSV_COLUMNS),
                            highs={"gpu_vram_used_mb": 50})
        self._quit = threading.Event()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self.run, daemon=True)
        self._thread.start()

    def stop(self):
        self._quit.set()
        if self._thread:
            self._thread.join(timeout=3)

    # ---- csv
    def _csv(self, ts, p):
        def row():
            tokens = self.context_source() if self.context_source else None
            return [dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"), p["gd"], p["gs"], p["ru"], p["mv"],
                    p["ms"], p["mr"], p["names"], "" if tokens is None else tokens]

        self.csv.write(ts, row)

    # ---- events
    def _event(self, ts, kind, text):
        self.events.append({"t": ts, "kind": kind, "text": text})

    def _track(self, ts, rows):
        seen = set()
        for r in rows:
            if not r["llm"] or r.get("cli"):
                continue
            pid = r["pid"]
            seen.add(pid)
            tr = self.tracked.get(pid)
            if tr is None:
                self.tracked[pid] = {"name": r["name"], "rep_v": r["vram"], "rep_r": r["ram"], "recent": []}
                if self.first:
                    if r["vram"] > 300 or r["ram"] > 1024:
                        self._event(ts, "info", f"{r['name']} already running: {gb(r['vram'])} VRAM, {gb(r['ram'])} RAM")
                else:
                    self._event(ts, "start", f"{r['name']} started")
                continue
            tr["recent"] = (tr["recent"] + [(r["vram"], r["ram"])])[-3:]
            if len(tr["recent"]) < 3:
                continue
            vs = [v for v, _ in tr["recent"]]
            rs = [x for _, x in tr["recent"]]
            stable = max(vs) - min(vs) < 96 and max(rs) - min(rs) < 256
            dv, dr = r["vram"] - tr["rep_v"], r["ram"] - tr["rep_r"]
            if stable and (abs(dv) > 300 or abs(dr) > 1024):
                up = (dv + dr) > 0
                label = "model loaded" if up else "memory released"
                self._event(ts, "load" if up else "unload",
                            f"{r['name']}: VRAM {gb(tr['rep_v'])} → {gb(r['vram'])}, "
                            f"RAM {gb(tr['rep_r'])} → {gb(r['ram'])} ({label})")
                tr["rep_v"], tr["rep_r"] = r["vram"], r["ram"]
        for pid in list(self.tracked):
            if pid not in seen:
                tr = self.tracked.pop(pid)
                big = tr["rep_v"] > 300 or tr["rep_r"] > 1024
                freed = f" - freed {gb(tr['rep_v'])} VRAM, {gb(tr['rep_r'])} RAM" if big else ""
                self._event(ts, "stop", f"{tr['name']} stopped{freed}")
        self.first = False

    # ---- loop
    def record(self, ts, s):
        """Add one sample (the dict a sampler returns)."""
        llm = [r for r in s["procs"] if r["llm"]]
        self.model_running = any(holds_model(r) for r in llm)
        p = {"t": ts, "gd": s["gpu_ded"], "gs": s["gpu_sh"], "ru": s["ram_used"],
             "mv": sum(r["vram"] for r in llm), "ms": sum(r["shared"] for r in llm),
             "mr": sum(r["ram"] for r in llm)}
        with self.lock:
            self.points.append(p)
            self.procs, self.ram_total, self.error = s["procs"], s["ram_total"], None
            self._track(ts, s["procs"])
        for listener in self.listeners:
            listener(s["procs"])
        names = ";".join(sorted({r["name"] for r in llm if r["vram"] or r["ram"] > 100}))
        self._csv(ts, dict(p, names=names))

    def run(self):
        try:
            if LINUX and self.graphics:
                from .linux import LinuxSampler
                self.sampler = self.sampler or LinuxSampler(self.graphics)
                name, total = self.graphics.name, self.graphics.memory_mb[0]
            else:
                self.sampler = self.sampler or WindowsSampler(self.graphics and self.graphics.counters)
                if self.graphics and self.graphics.memory_mb[0]:  # AMD
                    name, total = self.graphics.name, self.graphics.memory_mb[0]
                else:
                    name, total = detect_gpu()
            self.gpu_name, self.vram_total = name or "GPU", total or self._unknown
        except ImportError as e:
            self.error = f"Missing package ({e.name}). " + say("Run:  pip install psutil pywin32",
                                                               "Run:  sudo apt install python3-psutil")
            return
        while not self._quit.is_set():
            t0 = time.time()
            try:
                self.record(round(t0, 1), self.sampler.sample())
            except Exception as e:  # keep running; show the problem in the pane
                self.model_running = None
                self.error = f"{type(e).__name__}: {e}"
            self._quit.wait(max(0.05, self.interval - (time.time() - t0)))
        self.csv.close()

    def data(self):
        with self.lock:
            return {"points": list(self.points), "procs": list(self.procs), "events": list(self.events)[-60:],
                    "ram_total": self.ram_total, "vram_total": self.vram_total or self._unknown, "gpu": self.gpu_name,
                    "error": self.error, "log_path": self.csv.path}
