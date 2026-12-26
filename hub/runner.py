"""Starts and stops llama-server for a profile (one at a time) and watches its health.

All work happens on background threads. The window reads `runner.events` (a queue)
every few hundred ms, so the UI never blocks. Events:
    ("state", state, text)          state changed: idle / starting / ready / stopping
    ("ready", profile)              /health answered OK
    ("error", title, text)          something the user should see
    ("tuning", profile_id, entry)   a run ended: peak memory to save with the profile
    ("overflow", name, spilled_mb)   the running model spilled out of VRAM (once per run)
    ("cpu", name, percent)           Ollama put part of the model on the CPU (once per run)
"""
import copy
import datetime as dt
import os
import queue
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.request

import psutil

from . import chat, ollama, usage
from .profiles import LOG_DIR, llama_command
from .system import LINUX, say
from .tuning import PeakTracker, log_speeds, speeds

IDLE, STARTING, READY, STOPPING = "idle", "starting", "ready", "stopping"


# where llama.cpp and Ollama are often put, but which a program started from the desktop doesn't have in its PATH
LINUX_BIN = ("~/.local/bin", "/usr/local/bin", "/home/linuxbrew/.linuxbrew/bin", "~/llama.cpp/build/bin")


def fresh_env():
    """Environment with PATH re-read from the registry (Linux: with the usual folders added), so a llama-server installed
    after this Hub (or its terminal) started is still found."""
    env = os.environ.copy()
    if LINUX:
        have = [d for d in env.get("PATH", "").split(os.pathsep) if d]
        env["PATH"] = os.pathsep.join(have + [d for d in map(os.path.expanduser, LINUX_BIN) if d not in have])
        return env
    parts = []
    try:
        import winreg
        for hive, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                          (winreg.HKEY_CURRENT_USER, "Environment")):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    parts.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
            except OSError:
                pass
    except ImportError:
        pass
    parts.append(env.get("PATH", ""))
    seen, merged = set(), []
    for d in ";".join(parts).split(";"):
        if d and d.lower() not in seen:
            seen.add(d.lower())
            merged.append(d)
    env["PATH"] = ";".join(merged)
    return env


def default_command(profile, env):
    """llama-server command for a profile, with the executable resolved on the fresh PATH."""
    cmd = llama_command(profile)
    exe = shutil.which("llama-server", path=env["PATH"])
    if not exe:
        raise FileNotFoundError("llama.cpp is not installed on this PC (its llama-server was not found).\n"
                                + say("Open PowerShell, run  winget install llama.cpp  and press Start again.",
                                      "Get it from github.com/ggml-org/llama.cpp, put llama-server in ~/.local/bin and "
                                      "press Start again."))
    cmd[0] = exe
    if not {"-lv", "--verbosity", "--log-verbosity", "-v", "--verbose", "--log-verbose"} & set(cmd):
        cmd += ["-lv", "4"]  # logs the buffer sizes the overflow check needs
    return cmd


def log_prefix(profile):
    slug = re.sub(r"[^A-Za-z0-9]+", "-", profile.name).strip("-").lower() or "server"
    return f"server-{slug}-"


def find_log(profile, pid):
    """The log of a llama-server an earlier Hub session started: the file named for this profile and
    the moment the process was created. None if it was started some other way."""
    try:
        born = psutil.Process(pid).create_time()
        names = os.listdir(LOG_DIR)
    except (psutil.Error, OSError):
        return None
    prefix = log_prefix(profile)
    for name in names:
        m = re.fullmatch(re.escape(prefix) + r"(\d{8}-\d{6})\.log", name)
        if m and abs(dt.datetime.strptime(m[1], "%Y%m%d-%H%M%S").timestamp() - born) < 5:
            return os.path.join(LOG_DIR, name)
    return None


def port_in_use(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def health_ok(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
            return r.status == 200
    except Exception:  # 503 while loading, refused while starting up
        return False


def kill_tree(proc, grace=8):
    try:
        parent = psutil.Process(proc.pid)
        procs = parent.children(recursive=True) + [parent]
    except psutil.NoSuchProcess:
        return
    for p in procs:
        try:
            p.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(procs, timeout=grace)
    for p in alive:
        try:
            p.kill()
        except psutil.NoSuchProcess:
            pass


class AdoptedProc:
    """Stands in for a Popen of a llama-server that an earlier Hub session started."""
    def __init__(self, pid):
        self.pid = pid
        self._p = psutil.Process(pid)

    def poll(self):
        try:
            return None if self._p.is_running() and self._p.status() != psutil.STATUS_ZOMBIE else 0
        except psutil.Error:
            return 0


def llama_port(cmdline):
    m = re.search(r"(?:^|\s)--port[= ](\d+)", " ".join(cmdline))
    return int(m.group(1)) if m else 8080  # llama-server's default


def is_ollama_runner(p):
    """Ollama runs models in its own process that is also called llama-server. Recognise it by its
    executable path (still works if its parent has died) or by an `ollama` ancestor.
    Raises psutil.Error if the process can't be inspected."""
    try:
        path = p.exe()
    except psutil.AccessDenied:  # Linux: Ollama runs as a user of its own, and tells only how it was started
        path = (p.cmdline() or [""])[0]
    parts = os.path.normpath(path).lower().split(os.sep)
    if "ollama" in parts[:-1]:
        return True
    return any(a.name().lower().startswith("ollama") for a in p.parents())


def find_llama_servers():
    """Running llama.cpp llama-server processes (never Ollama's), as (pid, port, cmdline)."""
    out = []
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if os.path.splitext((p.info["name"] or "").lower())[0] == "llama-server" and not is_ollama_runner(p):
                cmd = p.info["cmdline"] or []
                out.append((p.info["pid"], llama_port(cmd), cmd))
        except psutil.Error:
            pass
    return out


def ollama_runner_pids():
    """Ollama model processes that exist right now."""
    out = set()
    for p in psutil.process_iter(["name"]):
        try:
            if os.path.splitext((p.info["name"] or "").lower())[0] == "llama-server" and is_ollama_runner(p):
                out.add(p.pid)
        except psutil.Error:
            pass
    return out


def tail(path, n=15):
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:]).strip()
    except OSError:
        return ""


class Runner:
    def __init__(self, build_command=default_command):
        self.build_command = build_command
        self.events = queue.Queue()
        self.peaks = PeakTracker(on_overflow=lambda name, mb: self.events.put(("overflow", name, mb)))
        self.ollama_tally = None  # TrafficMonitor.tally, set by the core: Ollama's log is read there
        self._tally = None    # what it said as this Ollama run began
        self.state = IDLE
        self.profile = None   # the profile that is starting / running (a copy), llama.cpp or Ollama
        self.proc = None      # llama-server process (None for Ollama profiles)
        self.log_path = None
        self._conn = None     # in-flight Ollama load request, so Stop can abort it
        self._op = threading.Lock()      # serialises start/stop operations
        self._lock = threading.Lock()    # protects state, proc and _gen
        self._gen = 0                    # bumped on every stop; lets watchers notice they are stale

    # ---- public (non-blocking)
    def start(self, profile):
        threading.Thread(target=self._start, args=(copy.deepcopy(profile),), daemon=True).start()

    def stop(self):
        threading.Thread(target=self._stop, daemon=True).start()

    def adopt_async(self, profiles):
        threading.Thread(target=self.adopt, args=(copy.deepcopy(profiles),), daemon=True).start()

    def shutdown(self):
        """Blocking stop, for when the window closes."""
        self._stop()

    def usage_target(self):
        """What hub.usage should look at: the ready model, or None."""
        p, state = self.profile, self.state
        if p is None or state != READY:
            return None
        if p.kind == "ollama":
            return ("ollama", ollama.run_model(p))
        return ("llama", p.port, self.peaks.log_path())

    # ---- internals
    def _set(self, state, text=""):
        self.state = state
        self.events.put(("state", state, text))

    def _end_run(self, p, note=""):
        """Close peak tracking and hand the result to the window to save."""
        entry = self.peaks.finish(note)
        if entry:
            if p.kind == "llama":  # no log (so no speeds) for a server found already running
                entry.update(log_speeds(self.log_path))
            elif self._tally:
                now = self.ollama_tally(p.model, running=True)
                entry.update(speeds(*(b - a for a, b in zip(self._tally, now))))
            self.events.put(("tuning", p.id, entry))

    def _begin_tally(self, p):
        self._tally = self.ollama_tally(p.model) if self.ollama_tally else None

    def _start(self, p):
        with self._op:
            if self.profile is not None:  # one model at a time (llama.cpp or Ollama): stop what runs first
                self._stop_locked()
            if p.kind == "ollama":
                self._begin_ollama(p)
                return
            try:
                env = fresh_env()
                if port_in_use(p.port):
                    raise RuntimeError(f"Port {p.port} is already in use.\n"
                                       "Another server (or an older llama-server) is using it. "
                                       "Stop it, or give this profile a different port.")
                cmd = self.build_command(p, env)
                os.makedirs(LOG_DIR, exist_ok=True)
                self.log_path = os.path.join(LOG_DIR, f"{log_prefix(p)}{dt.datetime.now():%Y%m%d-%H%M%S}.log")
                log = open(self.log_path, "w", encoding="utf-8")
                log.write("> " + " ".join(cmd) + "\n\n")
                log.flush()
                try:
                    proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                            stderr=subprocess.STDOUT, start_new_session=True,  # not ended with a terminal
                                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                finally:
                    log.close()  # the child keeps its own handle
            except Exception as e:
                self._set(IDLE, "")
                self.events.put(("error", f"Could not start {p.name}", str(e)))
                return
            with self._lock:
                self.proc, self.profile = proc, p
                gen = self._gen
                self.peaks.begin(p, proc.pid, log=self.log_path)
            self._set(STARTING, f"Starting {p.name}…")
        threading.Thread(target=self._watch, args=(gen, proc, p), daemon=True).start()

    def _begin_ollama(self, p):
        if not ollama.exe(fresh_env()):
            self._fail(f"Could not start {p.name}", "Ollama is not installed on this PC. Get it from ollama.com, then press Start again.")
            return
        if not ollama.is_up():
            self._fail(f"Could not start {p.name}",
                       "The Ollama service is not running. " + say("Start the Ollama app (tray icon), then try again.",
                                                                  "Start it with  sudo systemctl start ollama  "
                                                                  "(or  ollama serve), then try again."))
            return
        before = ollama_runner_pids()  # not ours: leave them out of the peaks
        with self._lock:
            self.proc, self.profile = None, p
            gen = self._gen
            self.peaks.begin(p, ignore=before)
            self._begin_tally(p)
        self._set(STARTING, f"Loading {p.name}…")
        threading.Thread(target=self._watch_ollama, args=(gen, p), daemon=True).start()

    def _fail(self, title, text):
        self._set(IDLE, "")
        self.events.put(("error", title, text))

    def _stop(self):
        with self._op:
            self._stop_locked()

    def _stop_locked(self):
        with self._lock:
            proc, p, conn = self.proc, self.profile, self._conn
            self._gen += 1  # any watcher for this process is now stale
            self.proc = None
            if p is not None:
                self._end_run(p)
        if p is None:
            return
        self._set(STOPPING, f"Stopping {p.name}…")
        if p.kind == "ollama" and conn is not None:
            ollama.abort(conn)  # cancels a load that is still in progress
        try:
            chat.close_chat(p)  # Stop, switching and quit with "Yes" all come through here
        except Exception:  # a window that won't close must not stop the model from stopping
            pass
        if p.kind == "ollama":
            model = ollama.run_model(p)
            err = ollama.stop(model, fresh_env())  # only `ollama stop`; the service and tray app stay up
            if err and ollama.is_loaded(model):
                self.events.put(("error", f"Could not unload {p.name}", err))
        elif proc is not None:
            kill_tree(proc)
        self.profile = None
        self._set(IDLE, "")

    def _watch(self, gen, proc, p, quiet=False):
        """Poll the process and /health until it is ready, then until it exits."""
        ready = False
        while True:
            time.sleep(1)
            with self._lock:
                if gen != self._gen:
                    return  # stopped or replaced by the user
            rc = proc.poll()
            if rc is not None:
                with self._lock:
                    if gen != self._gen:
                        return
                    self._gen += 1
                    self.proc, self.profile = None, None
                    self._end_run(p, "stopped unexpectedly")
                self._set(IDLE, "")
                how = "stopped unexpectedly" if ready else "failed to start"
                last = tail(self.log_path)
                self.events.put(("error", f"{p.name} {how} (exit code {rc})",
                                 (last + "\n\n" if last else "") + (f"Full log: {self.log_path}" if self.log_path else "")))
                return
            if not ready and health_ok(p.port):
                with self._lock:
                    if gen != self._gen:
                        return
                    self.peaks.ready(adopted=quiet)
                ready = True
                self._set(READY, f"{p.name} is running")
                if not quiet:
                    self.events.put(("ready", p))

    def _watch_ollama(self, gen, p, preloaded=False):
        """Load the model, then watch /api/ps. If Ollama unloads it anyway, show the profile as stopped."""
        if not preloaded:
            try:
                ollama.sync_derived(p)  # make sure the derived model matches the profile
                with self._lock:
                    if gen != self._gen:
                        return
                ollama.load(p, hold=lambda c: setattr(self, "_conn", c))
            except Exception as e:
                with self._lock:
                    self._conn = None
                    if gen != self._gen:
                        return  # the user pressed Stop; the aborted request ends up here
                    self._gen += 1
                    self.profile = None
                    self.peaks.finish()  # never ready: nothing worth saving
                self._fail(f"Could not load {p.name}", str(e))
                return
            with self._lock:
                self._conn = None
                stale = gen != self._gen
            if stale:  # Stop was pressed just as the load finished: unload again
                ollama.stop(ollama.run_model(p), fresh_env())
                return
        host = usage.ollama_host_mb(ollama.run_model(p))  # reads a log, so outside the lock
        with self._lock:
            if gen != self._gen:
                return
            self.peaks.ready(adopted=preloaded, host=host)
        self._set(READY, f"{p.name} is loaded in Ollama")
        if not preloaded:
            self.events.put(("ready", p))
        missing, cpu_checked = 0, False
        while True:
            time.sleep(2)
            with self._lock:
                if gen != self._gen:
                    return
            loaded = ollama.loaded_models()
            if loaded is not None and ollama.norm(ollama.run_model(p)) in {ollama.norm(n) for n in loaded if n}:
                missing = 0
                cpu_checked = cpu_checked or self._check_cpu(gen, p)
                continue
            missing += 1
            if missing < 2:  # tolerate one odd answer
                continue
            with self._lock:
                if gen != self._gen:
                    return
                self._gen += 1
                self.profile = None
                why = "Ollama is not running" if loaded is None else "Ollama unloaded it"
                self._end_run(p, why)
            self._set(IDLE, f"{p.name} stopped ({why})")
            return

    def _check_cpu(self, gen, p):
        """Warn if part of the ready model is on the CPU. False if /api/ps didn't answer (ask again)."""
        entry = ollama.running(ollama.run_model(p))
        if not entry:
            return False
        percent = ollama.cpu_percent(entry)
        with self._lock:
            if gen == self._gen and self.peaks.cpu_share(percent):
                self.events.put(("cpu", p.name, percent))
        return True

    # ---- servers left running by an earlier Hub session
    def adopt(self, profiles):
        """Find a llama-server (or a loaded Ollama model) that matches a saved profile and take it over,
        so Stop works. Only processes that really are llama-server are ever adopted."""
        with self._op:
            if self.profile is not None:
                return
            for pid, port, cmd in find_llama_servers():
                matches = [p for p in profiles if p.kind == "llama" and p.port == port]
                if not matches:
                    continue
                line = " ".join(cmd).lower()
                p = next((m for m in matches if m.model.lower() in line), matches[0])
                try:
                    proc = AdoptedProc(pid)
                except psutil.Error:
                    continue
                with self._lock:
                    self.proc, self.profile, self.log_path = proc, p, None
                    gen = self._gen
                    self.peaks.begin(p, pid, log=find_log(p, pid))
                self._set(STARTING, f"Found {p.name} already running…")
                threading.Thread(target=self._watch, args=(gen, proc, p, True), daemon=True).start()
                return
            self._adopt_ollama(profiles)

    def _adopt_ollama(self, profiles):
        """Take over a model loaded in Ollama that a profile matches. True if there was one."""
        loaded = ollama.loaded_models() or []
        names = {ollama.norm(n) for n in loaded if n}
        for p in profiles:
            if p.kind == "ollama" and ollama.norm(ollama.run_model(p)) in names:
                with self._lock:
                    self.proc, self.profile = None, p
                    gen = self._gen
                    self.peaks.begin(p)
                    self._begin_tally(p)
                self._set(STARTING, f"Found {p.name} already loaded…")
                threading.Thread(target=self._watch_ollama, args=(gen, p, True), daemon=True).start()
                return True
        return False
