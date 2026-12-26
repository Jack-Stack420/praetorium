"""Requests to the running models, one row each, read from the servers' own logs.

llama.cpp: the Hub's -lv 4 log of the current run. Its line stamps are time since the server started
(minutes.seconds.ms.us), so they are anchored to the server's start.
Ollama: server.log, one file for every model, renamed to server-1.log etc. when Ollama restarts.
Its runner writes the same slot lines (no stamps); a [GIN] line per request gives status and duration.
Only new bytes are read on each poll.

Only numbers are taken from the lines: no prompt or reply text is read, kept or logged.
Nothing in llama-server or Ollama is changed.
"""
import collections
import csv
import datetime as dt
import glob
import os
import re
import threading
import time

import psutil

from . import ollama, usage
from .callers import SLACK, CallerTracker
from .sampler import LOG_DIR
from .tuning import CACHED, GENERATED, PROGRESS, STAMP, TASK, TIMING, stamp_seconds

INTERVAL = 0.25  # seconds between polls
KEEP_ROWS = 500
GIN_WAIT = 5.0  # a finished Ollama task without its [GIN] line is shown anyway after this
CSV_COLUMNS = ["time", "server", "model", "program", "prompt_tokens", "cached_tokens", "read_tokens",
               "reply_tokens", "read_tps", "write_tps", "duration_s", "status"]

STARTED = re.compile(r"\| processing task\b")
PROMPT = re.compile(r"\bnew prompt, .*task\.n_tokens = (\d+)")
RELEASE = re.compile(r"\bstop processing: n_tokens = (\d+), truncated = (\d)")
CANCEL = re.compile(r"\bcancel task, id_task = (\d+)")
GIN = re.compile(r'^\[GIN\] (\d{4}/\d\d/\d\d - \d\d:\d\d:\d\d) \|\s*(\d{3}) \|\s*([^|]+?) \|[^|]*\|\s*(\w+)\s+"([^"]*)"')
DURATION = re.compile(r"([\d.]+)(ms|µs|us|ns|h|m|s)")
UNITS = {"h": 3600, "m": 60, "s": 1, "ms": 1e-3, "µs": 1e-6, "us": 1e-6, "ns": 1e-9}
LOAD = 'msg="starting llama-server"'
BLOB = re.compile(r"sha256-[0-9a-f]{64}")
MODEL_PATHS = {"/api/generate", "/api/chat", "/api/embed", "/api/embeddings", "/v1/chat/completions",
               "/v1/completions", "/v1/responses", "/v1/messages", "/v1/embeddings"}


def new_row(**values):
    row = dict.fromkeys(["server", "model", "model_id", "program", "start", "end", "prompt", "cached",
                         "read", "reply", "read_tps", "write_tps", "duration", "status"])
    row.update(values)
    return row


class SlotParser:
    """llama-server's slot lines -> requests. `at` is a line's time (from its stamp, or when it was
    read); None if neither is known."""

    def __init__(self):
        self.active = {}  # task id -> row

    def feed(self, line, at=None):
        """The finished row this line completes, or None."""
        if m := CANCEL.search(line):  # "srv stop: cancel task, id_task = N" has no "| task |" part
            if m[1] in self.active:
                self.active[m[1]]["cancelled"] = True
            return None
        task = TASK.search(line)
        if not task:
            return None
        task = task[1]
        if STARTED.search(line):
            self.active[task] = new_row(start=at, status="running")
            return None
        row = self.active.get(task)
        if row is None:  # e.g. "task -1", or the log was joined half way through a request
            return None
        if m := PROMPT.search(line):
            row["prompt"] = int(m[1])
        elif m := CACHED.search(line):
            if row["cached"] is None:  # later ones count what has been read since
                row["cached"] = int(m[1])
        elif m := TIMING.search(line):
            count, ms = int(m[4]), float(m[3])
            row["busy"] = row.get("busy", 0.0) + ms / 1000
            speed = round(count * 1000 / ms, 1) if ms else None
            if m[2] == "eval":
                row["reply"], row["write_tps"], row["timed"] = count, speed, True
            else:
                row["read"], row["read_tps"] = count, speed
        elif m := GENERATED.search(line):
            row["reply"], row["write_tps"] = int(m[1]), round(float(m[2]), 1)
        elif m := PROGRESS.search(line):
            count, secs = int(m[1]), float(m[2])
            row["read"], row["read_tps"] = count, round(count / secs, 1) if secs else None
        elif m := RELEASE.search(line):
            del self.active[task]
            total, truncated = int(m[1]), m[2] != "0"
            if row.pop("cancelled", False):
                row["status"] = "cancelled"
            elif not row.get("timed"):
                row["status"] = "ended early"
            else:
                row["status"] = "truncated" if truncated else "ok"
            if not row.pop("timed", False) and row["prompt"] is not None:
                row["reply"] = max(row["reply"] or 0, total - row["prompt"])
            return self._close(row, at)
        return None

    def flush(self, at=None):
        """Requests that will never get their last line (the server went away)."""
        rows = []
        for row in self.active.values():
            row.pop("cancelled", None)
            row.pop("timed", None)
            row["status"] = "cut off"
            rows.append(self._close(row, at))
        self.active = {}
        return rows

    @staticmethod
    def _close(row, at):
        row["end"] = at
        if at is not None and row["start"] is not None:
            row["duration"] = round(max(0.0, at - row["start"]), 2)
        return row


class LlamaLogParser:
    def __init__(self, anchor, model="", model_id=""):
        self.anchor, self.model, self.model_id = anchor, model, model_id
        self.slots = SlotParser()
        self.last = anchor

    def _label(self, row):
        row.pop("busy", None)  # only Ollama's [GIN] lines are checked against it
        row.update(server="llama.cpp", model=self.model, model_id=self.model_id)
        return row

    def feed(self, line):
        stamp = STAMP.match(line)
        if stamp:
            self.last = self.anchor + stamp_seconds(stamp)
        row = self.slots.feed(line, self.last if stamp else None)
        return [self._label(row)] if row else []

    def flush(self):
        return [self._label(r) for r in self.slots.flush(self.last)]

    def running(self):
        return [self._label(dict(r)) for r in self.slots.active.values()]


def gin_seconds(text):
    return sum(float(n) * UNITS[u] for n, u in DURATION.findall(text))


class OllamaLogParser:
    """`now` is when a line was read (live), or None (replay: the [GIN] line's own time is used).
    The model is the one of the latest load in the log, so it can be wrong if two are loaded."""

    def __init__(self):
        self.slots = SlotParser()
        self.blob = None
        self.done = []  # (row, when released): finished, waiting for their [GIN] line

    def feed(self, line, now=None):
        if LOAD in line:
            rows = self.flush()
            found = BLOB.search(line)
            self.blob = found[0] if found else None
            return rows
        if line.startswith("[GIN]"):
            return self._gin(line, now)
        before = set(self.slots.active)
        row = self.slots.feed(line, now)
        for task in set(self.slots.active) - before:
            self.slots.active[task].update(server="Ollama", model_id=self.blob)
        if row:
            gin = row.pop("gin", None)
            if gin and not self._stale(gin, now) and self._fits(row, gin[1], None):
                return [self._finish(row, *gin)]
            self.done.append((row, now))
        return []

    def _gin(self, line, now):
        m = GIN.match(line)
        if not m or m[4] != "POST" or m[5] not in MODEL_PATHS:
            return []
        status, duration = int(m[2]), gin_seconds(m[3])
        end = now or dt.datetime.strptime(m[1], "%Y/%m/%d - %H:%M:%S").timestamp()
        for i, (row, released) in enumerate(self.done):
            if self._fits(row, duration, released):
                del self.done[i]
                return [self._finish(row, status, duration, end)]
        for row in self.slots.active.values():  # e.g. the client gave up before the runner stopped
            if ("gin" not in row or self._stale(row["gin"], now)) and self._fits(row, duration, now):
                row["gin"] = (status, duration, end)
                return []
        # no tokens: a load / unload ping (skipped), an embedding, or a request that failed
        failed = status >= 400 and status != 499
        if failed or (status == 200 and "embed" in m[5]):
            row = new_row(server="Ollama", model_id=self.blob, status="ok")
            return [self._finish(row, status, duration, end)]
        return []

    # Other calls (the empty request `ollama run` opens with) get a [GIN] line while a request is running.
    @staticmethod
    def _fits(row, duration, until):
        """Can a call that took `duration` be this request, which ran until then? Never one that was shorter:
        than the reading and writing the runner timed (exact, but only known at its end), or than it was seen
        running (give or take a poll)."""
        if duration < 0.99 * row.get("busy", 0.0) - 0.01:  # [GIN] rounds
            return False
        return row["start"] is None or until is None or duration >= until - row["start"] - SLACK

    @staticmethod
    def _stale(gin, now):
        """A call that went well ends when the runner is done, so one that ended earlier was another call.
        (One the client gave up on, 499, can end well before the runner stops.)"""
        status, _, end = gin
        return status == 200 and now is not None and now - end > SLACK

    @staticmethod
    def _finish(row, status, duration, end):
        if status == 499:
            row["status"] = "cancelled"
        elif status >= 400:
            row["status"] = f"error {status}"
        row.update(end=end, duration=round(duration, 2), start=end - duration)
        return row

    def expire(self, now):
        late = [r for r, t in self.done if now - (t or now) >= GIN_WAIT]
        self.done = [(r, t) for r, t in self.done if now - (t or now) < GIN_WAIT]
        return late

    def flush(self):
        rows = [r for r, _ in self.done]
        self.done = []
        for row in self.slots.flush():
            row.pop("gin", None)
            rows.append(row)
        return rows

    def running(self):
        return [dict(r) for r in self.slots.active.values()]


class Follower:
    """New complete lines of a growing log. Follows a rename: what was still unread in the old file
    (found among `siblings` by its file id) comes first. The file is never held open."""

    def __init__(self, path, siblings=None):
        self.path, self.siblings = path, siblings
        self.pos, self.id = 0, None

    def read(self):
        """(lines of the old file, lines of the current one, True if it was replaced)."""
        try:
            info = os.stat(self.path)
        except OSError:
            return [], [], False
        old, replaced = [], False
        if self.id is not None and (info.st_ino != self.id or info.st_size < self.pos):
            replaced = True
            for other in glob.glob(self.siblings) if self.siblings else []:
                try:
                    if os.stat(other).st_ino == self.id:
                        old = self._lines(other)[0]
                        break
                except OSError:
                    pass
            self.pos = 0
        self.id = info.st_ino
        if info.st_size == self.pos:
            return old, [], replaced
        new, read = self._lines(self.path)
        self.pos += read
        return old, new, replaced

    def _lines(self, path):
        """(complete lines after self.pos, bytes they take)."""
        try:
            with open(path, "rb") as f:
                f.seek(self.pos)
                data = f.read()
        except OSError:
            return [], 0
        data = data[:data.rfind(b"\n") + 1]  # a half-written line waits for the next time
        return data.decode("utf-8", "replace").split("\n")[:-1], len(data)


def server_start(pid, log):
    """When the llama-server behind `log` started: its process, else the time in the log's name."""
    if pid:
        try:
            return psutil.Process(pid).create_time()
        except psutil.Error:
            pass
    m = re.search(r"(\d{8}-\d{6})\.log$", log)
    if m:  # whole seconds, cut off
        return dt.datetime.strptime(m[1], "%Y%m%d-%H%M%S").timestamp() + 0.5
    try:
        return os.path.getctime(log)
    except OSError:
        return time.time()


def loaded_name(blob):
    """The name of the loaded Ollama model whose weights file is `blob`, or None."""
    for name in ollama.loaded_models() or []:
        if name and ollama.model_file(name) == blob:
            return name
    return None


class TrafficMonitor:
    """Follows both logs on its own thread, keeps the latest requests and writes
    logs\\hub-requests-DATE.csv. Only requests that end while the Hub is open are recorded.

    llama_run() says which llama-server is running: None, or a dict with log, pid, port, model,
    model_id. label(ollama name) gives (name to show, model id for the CSV).
    callers (hub/callers.py) is sampled on every poll to say which program made each request.
    """

    def __init__(self, llama_run=lambda: None, label=lambda name: (name, name), ollama_log=usage.OLLAMA_LOG,
                 resolve=loaded_name, log_dir=LOG_DIR, interval=INTERVAL, since=None, callers=None, journal=None):
        self.llama_run, self.label, self.resolve = llama_run, label, resolve
        self.callers = callers or CallerTracker()
        self._ports = {"Ollama": ollama.PORT, "llama.cpp": None}
        self.log_dir, self.interval = log_dir, interval
        self.since = time.time() if since is None else since
        self.rows = collections.deque(maxlen=KEEP_ROWS)  # finished, oldest first
        self.version = 0  # goes up whenever what the tab shows has changed
        self.running = []
        # of every request that has ended since the Hub opened (`rows` only keeps the newest)
        self._requests, self._cancelled, self._programs, self._write_tps = 0, 0, set(), None
        self._tallies = {}  # Ollama model -> [tokens read, seconds, tokens written, seconds]
        self.llama_log = None
        self.log_path, self.log_error = "", None
        self.lock = threading.Lock()
        self._llama = None  # (Follower, LlamaLogParser)
        siblings = os.path.join(os.path.dirname(ollama_log), "server*.log")
        self._ollama = (Follower(ollama_log, siblings), OllamaLogParser())
        self._journal = journal  # Linux: a journal.Follower, read besides the file
        self._ollama_read = False  # the first read only learns where things stand
        self._names = {}  # blob -> (name to show, model id)
        self._quit = threading.Event()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._quit.set()
        if self._thread:
            self._thread.join(timeout=3)
        if self._journal:
            self._journal.stop()

    def _run(self):
        while not self._quit.is_set():
            try:
                self.poll(time.time())
            except Exception as e:  # keep going; show the problem on the tab
                self.log_error = f"Traffic: {type(e).__name__}: {e}"
            self._quit.wait(self.interval)

    # ---- one poll
    def poll(self, now):
        run = self.llama_run()
        if run:  # kept after the run ends, for the requests it cut off
            self._ports["llama.cpp"] = run.get("port")
        # first the connections: a caller may be gone by the time its last log line is read
        self.callers.sample(now, {p for p in self._ports.values() if p})
        finished = self._poll_llama(run)
        finished += self._poll_ollama(now)
        running = self._llama[1].running() if self._llama else []
        for row in self._ollama[1].running():
            self._name(row)
            running.append(row)
        for row in finished:
            row.pop("busy", None)
            if row["server"] == "Ollama":
                self._name(row)
            row["program"] = self._caller(row, row["end"])
        for row in running:
            row["program"] = self._caller(row, now)
        with self.lock:
            for row in finished:
                self.rows.append(row)
                self._add_to_totals(row)
            if finished or running != self.running:
                self.version += 1
            self.running = running
        for row in finished:
            self._csv(row, now)

    def _add_to_totals(self, row):
        self._requests += 1
        self._cancelled += row["status"] == "cancelled"
        if row["program"]:  # "a + b": both were connected
            self._programs.update(row["program"].split(" + "))
        if row["write_tps"] is not None:
            self._write_tps = row["write_tps"]
        if row["server"] == "Ollama" and row["model_id"]:
            self._tally(self._tallies.setdefault(ollama.norm(row["model_id"]), [0, 0.0, 0, 0.0]), row)

    @staticmethod
    def _tally(tally, row):
        for i, tokens, tps in ((0, row["read"], row["read_tps"]), (2, row["reply"], row["write_tps"])):
            if tokens and tps:
                tally[i] += tokens
                tally[i + 1] += tokens / tps

    def tally(self, model, running=False):
        """[tokens read, seconds, tokens written, seconds] of an Ollama model's requests since the Hub opened;
        with `running`, also of those not finished yet, as far as they got."""
        name = ollama.norm(model)
        with self.lock:
            tally = list(self._tallies.get(name, (0, 0.0, 0, 0.0)))
            for row in self.running if running else ():
                if row["server"] == "Ollama" and row["model_id"] and ollama.norm(row["model_id"]) == name:
                    self._tally(tally, row)
        return tally

    def _caller(self, row, end):
        return self.callers.callers(self._ports[row["server"]], row["start"], end)

    def _poll_llama(self, run):
        log = run["log"] if run else None
        finished = []
        if log != self.llama_log:
            if self._llama:  # the run ended: take what is left, then close what never finished
                finished += self._read_llama() + self._llama[1].flush()
                self._llama = None
            self.llama_log = log
            if log:
                parser = LlamaLogParser(server_start(run.get("pid"), log), run["model"], run["model_id"])
                self._llama = (Follower(log), parser)
            self.version += 1
        if self._llama:
            finished += self._read_llama()
        # a server found already running has older requests in its log
        return [r for r in finished if r["end"] is None or r["end"] >= self.since]

    def _read_llama(self):
        follower, parser = self._llama
        return [row for line in follower.read()[1] for row in parser.feed(line)]

    def _poll_ollama(self, now):
        follower, parser = self._ollama
        old, new, replaced = follower.read()
        if self._journal and not (new or replaced):  # Ollama writes to one of the two
            old, new, replaced = self._journal.read()
        first, self._ollama_read = not self._ollama_read, True
        live = None if first else now
        rows = [r for line in old for r in parser.feed(line, live)]
        if replaced:  # Ollama restarted
            rows += parser.flush()
        rows += [r for line in new for r in parser.feed(line, live)]
        if first:  # requests from before the Hub opened are not recorded
            parser.done = []
            return []
        rows += parser.expire(now)
        for row in rows:
            if row["end"] is None:
                row["end"] = now
        return rows

    def _name(self, row):
        """Fill in the model's name from its weights file (the log has nothing better)."""
        blob = row["model_id"]
        if not blob or not blob.startswith("sha256-"):
            row["model"] = row["model"] or "unknown model"
            return
        if blob not in self._names:
            name = self.resolve(blob)
            if not name:  # no longer loaded: say which file it was, and ask again next time
                row["model"] = f"unknown ({blob[:15]}…)"
                return
            self._names[blob] = self.label(name)
        row["model"], row["model_id"] = self._names[blob]

    def _csv(self, row, now):
        try:
            day = dt.date.fromtimestamp(now).isoformat()
            os.makedirs(self.log_dir, exist_ok=True)
            path = os.path.join(self.log_dir, f"hub-requests-{day}.csv")
            new = not os.path.exists(path) or not os.path.getsize(path)
            with open(path, "a", newline="", encoding="utf-8") as f:  # a few rows a minute at most
                writer = csv.writer(f)
                if new:
                    writer.writerow(CSV_COLUMNS)
                when = row["start"] if row["start"] is not None else row["end"]
                values = [row["server"], row["model_id"] or row["model"], row["program"], row["prompt"],
                          row["cached"], row["read"], row["reply"], row["read_tps"], row["write_tps"],
                          row["duration"], row["status"]]
                writer.writerow([dt.datetime.fromtimestamp(when).strftime("%Y-%m-%d %H:%M:%S") if when else ""]
                                + ["" if v is None else v for v in values])
            self.log_path, self.log_error = path, None
        except OSError as e:  # e.g. open in Excel: the table carries on
            self.log_error = f"Can't write the request log ({type(e).__name__})."

    def data(self):
        """rows: newest first, the ones still running at the top."""
        with self.lock:
            running = [dict(r) for r in self.running]
            totals = {"requests": self._requests, "programs": sorted(self._programs),
                      "write_tps": self._write_tps, "cancelled": self._cancelled}
            return {"rows": running[::-1] + [dict(r) for r in reversed(self.rows)], "version": self.version,
                    "totals": totals,
                    "llama_log": self.llama_log, "log_path": self.log_path,
                    "log_error": self.log_error or self.callers.error or (self._journal and self._journal.problem)}
