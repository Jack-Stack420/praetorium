"""Follows the coding agents' logs on its own thread; writes logs\\hub-agent-runs.csv.

Metadata only (see agentlog.py). Only runs that end while the Hub is open, or that it saw in
progress, go in the CSV and can alert; the table also shows earlier ones found in the logs.

Each poll puts ("refusal", info), ("run_end", run) and ("limits", Codex's plan percentages) in
`events`; agent_alerts.py turns them, and the runs in progress, into `alerts` for the window.
"""
import collections
import csv
import datetime as dt
import os
import queue
import threading
import time

from . import settings as hub_settings
from .agent_alerts import AgentAlerts
from .agentlog import TOKENS
from .claude_logs import ClaudeLogs
from .codex_logs import CodexLogs
from .sampler import LOG_DIR

INTERVAL = 2.0
RECENT_RUNS = 100
SHOW_CLOSED = 24 * 3600  # closed sessions stay in the table this long
CSV_NAME = "hub-agent-runs.csv"
CSV_COLUMNS = ["ended", "agent", "session", "project", "model", "started", "duration_s", "input_tokens",
               "cache_write_tokens", "cache_read_tokens", "output_tokens", "result"]


def total(usage, since, until=float("inf")):
    """Token sums of the usage entries in [since, until)."""
    sums = dict.fromkeys(TOKENS, 0)
    for entry in usage:
        if since <= entry[0] < until:
            for key, n in zip(TOKENS, entry[2:]):
                sums[key] += n
    return sums


def midnight(now):
    return dt.datetime.combine(dt.date.fromtimestamp(now), dt.time()).timestamp()


def _when(t):
    return dt.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")


def run_key(run):
    return run["agent"], run["session"], run["start"]


class AgentMonitor:
    def __init__(self, settings=None, claude=None, codex=None, log_dir=LOG_DIR, interval=INTERVAL, since=None):
        self.settings = settings or dict(hub_settings.DEFAULTS)
        self.claude = claude or ClaudeLogs()
        self.codex = codex or CodexLogs()
        self.readers = [self.claude, self.codex]
        self._limits_time = 0.0
        self.log_dir, self.interval = log_dir, interval
        self.since = time.time() if since is None else since
        self.events = collections.deque(maxlen=200)
        self.rules = AgentAlerts(self.settings)
        self.alerts = queue.Queue()  # (title, text, short text), read by the window
        self.runs = []  # finished, any order
        self.lock = threading.Lock()
        self.log_path, self.log_error, self.error = "", None, None
        self._data = {"ready": False, "sessions": [], "runs": [], "claude": None, "codex": None}
        self._new_settings = None  # from apply_settings(), taken up by the next poll()
        self._written = {}  # run_key of the runs already written to the CSV (in order; no values)
        self._quit = threading.Event()
        self._thread = None

    def apply_settings(self, settings):
        """From any thread; the polling thread takes them up at the start of its next poll."""
        with self.lock:
            self._new_settings = dict(settings)

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)  # the first scan takes a while
        self._thread.start()

    def stop(self):
        self._quit.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _run(self):
        while not self._quit.is_set():
            self.poll(time.time())
            self._quit.wait(self.interval)

    def poll(self, now):
        with self.lock:
            new, self._new_settings = self._new_settings, None
        if new is not None:
            self.settings = new
            self.rules.configure(new)
        errors = []
        for reader in self.readers:
            try:
                reader.update(now, self._quit.is_set)
            except Exception as e:  # keep going; show the problem on the tab (never its message)
                errors.append(f"{reader.name}: {type(e).__name__}")
            if self._quit.is_set():
                return
            reader.watch()
            runs, refusals = reader.take()
            # refusals first: the run one of them ended doesn't alert a second time
            self.events.extend(("refusal", r) for r in refusals if r["time"] >= self.since)
            for run in sorted(runs, key=lambda r: r["end"]):
                self.runs.append(run)
                key = run_key(run)
                if (run["end"] >= self.since or run["watched"]) and key not in self._written:
                    self._written[key] = None
                    self._csv(run)
                    self.events.append(("run_end", run))
        limits = self.codex.limits
        if limits and limits["time"] >= self.since and limits["time"] > self._limits_time:
            self._limits_time = limits["time"]
            self.events.append(("limits", limits))
        self.runs = sorted(self.runs, key=lambda r: r["end"])[-RECENT_RUNS:]
        self.error = "; ".join(errors) or None
        self._publish(now)
        self._alert(now)

    def _alert(self, now):
        found = []
        while self.events:
            kind, item = self.events.popleft()
            if kind == "refusal":
                found += self.rules.refusal(item)
            elif kind == "run_end":
                found += self.rules.run_ended(item)
            else:
                found += self.rules.limits(item, now)
        summary = self._data["claude"]
        found += self.rules.long_runs(self._data["sessions"], now)
        found += self.rules.budget(summary["window"], summary["window_tokens"], now)
        for alert in found:
            self.alerts.put(alert)

    def _publish(self, now):
        today = midnight(now)
        sessions = []
        for reader in self.readers:
            per_session = collections.defaultdict(int)
            for entry in reader.usage:
                if entry[0] >= today:
                    per_session[entry[1]] += sum(entry[2:])
            for sid, s in reader.sessions.items():
                run = s["run"]
                if s["state"] == "closed" and now - s["last"] > SHOW_CLOSED:
                    continue
                sessions.append({"agent": reader.name, "session": sid, "project": s["project"],
                                 "model": s["model"], "state": s["state"], "last": s["last"],
                                 "run_start": run["start"] if run else None,
                                 "watched": bool(run and run.get("watched")),
                                 "today": per_session.get(sid, 0)})
        sessions.sort(key=lambda s: (s["state"] == "closed", s["state"] == "idle", -s["last"]))
        claude = self.claude
        window = claude.window(now)
        summary = {"window": window,
                   "window_tokens": total(claude.usage, *window) if window else dict.fromkeys(TOKENS, 0),
                   "today_tokens": total(claude.usage, today),
                   "refusal": dict(claude.refusal) if claude.refusal else None,
                   "budget": self.settings.get("claude_token_budget", 0)}
        codex = self.codex
        plan = {"limits": codex.limits, "today_tokens": total(codex.usage, today),
                "refusal": dict(codex.refusal) if codex.refusal else None}
        with self.lock:
            self._data = {"ready": True, "sessions": sessions, "runs": self.runs[::-1], "claude": summary,
                          "codex": plan}

    def _csv(self, run):
        try:
            os.makedirs(self.log_dir, exist_ok=True)
            path = os.path.join(self.log_dir, CSV_NAME)
            new = not os.path.exists(path) or not os.path.getsize(path)
            with open(path, "a", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                if new:
                    writer.writerow(CSV_COLUMNS)
                writer.writerow([_when(run["end"]), run["agent"], run["session"], run["project"] or "",
                                 run["model"] or "", _when(run["start"]), run["duration"],
                                 *(run[k] for k in TOKENS), run["result"]])
            self.log_path, self.log_error = path, None
        except OSError as e:  # e.g. open in Excel
            self.log_error = f"Can't write the agent run log ({type(e).__name__})."

    def data(self):
        with self.lock:
            return {**self._data, "log_path": self.log_path, "log_error": self.log_error or self.error}
