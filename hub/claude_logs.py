"""Claude Code's logs, read only (see agentlog.py for the privacy rule).

~\\.claude\\projects\\<project>\\<session>.jsonl   one record per line; each model reply's token usage
(and in <session>\\subagents\\*.jsonl)
~\\.claude\\sessions\\<pid>.json                    the sessions that are open: status busy / idle

Session titles are never read (the title records are skipped whole, and so is the `name` field of
the session files). The .key files next to the session files are never opened.

A reply is written as several records with the same message id, so tokens are counted once per id.
There is no plan percentage in these logs; a refusal is logged with its reset time.
"""
import glob
import json
import os

import psutil

from .agentlog import SESSION_ID, AgentLog, ident, number, timestamp
from .system import LINUX, read

HOME = os.path.join(os.path.expanduser("~"), ".claude")
IDLE_GRACE = 15.0  # an unfinished run of a session that went idle is closed after this
GONE_GRACE = 300.0  # ... and of a session with no session file after this much silence
INTERRUPT = "[Request interrupted by user"  # the record Claude Code writes when you press Stop / Esc
WINDOW = 5 * 3600


def _interrupted(record, content):
    if "interruptedMessageId" in record:
        return True
    texts = [content] if isinstance(content, str) else \
        [c.get("text") for c in content or [] if isinstance(c, dict) and c.get("type") == "text"]
    return any(isinstance(t, str) and t.startswith(INTERRUPT) for t in texts)


def process_alive(pid, proc_start):
    """Is the process that wrote a session file still there (and not a newer one with its pid)?"""
    if LINUX and str(proc_start or "").isdigit():  # the start time /proc has, in clock ticks since the computer started
        stat = read(f"/proc/{int(pid)}/stat").rpartition(")")[2].split()
        return len(stat) > 19 and stat[19] == str(proc_start)
    try:
        created = psutil.Process(pid).create_time()
    except (psutil.Error, ValueError, TypeError):
        return False
    try:
        started = int(proc_start) / 1e7 - 11644473600  # Windows file time
    except (ValueError, TypeError):
        return True
    return abs(created - started) < 5


class ClaudeLogs(AgentLog):
    name = "Claude Code"

    def __init__(self, home=HOME, alive=process_alive):
        super().__init__()
        self.home, self.alive = home, alive
        self.live = {}  # session id -> {state, since, project}
        self._seen = set()  # message ids already counted
        self._live_files = {}  # file name -> its last good reading (it may be caught half written)

    def files(self):
        root = os.path.join(glob.escape(self.home), "projects", "*")
        found = glob.glob(os.path.join(root, "*.jsonl")) + glob.glob(os.path.join(root, "*", "subagents", "*.jsonl"))
        return [(p, p) for p in found]

    def line(self, context, line, since):
        if b'"assistant"' not in line and b'"user"' not in line:
            return  # titles, snapshots, request copies, ...: not even parsed
        record = json.loads(line)
        kind = record.get("type")
        if kind not in ("assistant", "user"):
            return
        at = timestamp(record.get("timestamp"))
        sid = record.get("sessionId")
        if at is None or at < since or not isinstance(sid, str) or not SESSION_ID.fullmatch(sid):
            return
        s = self.session(sid)
        side = bool(record.get("isSidechain"))  # a subagent: its tokens count, it makes no runs
        if s["project"] is None and not side and isinstance(record.get("cwd"), str):
            s["project"] = record["cwd"]
        s["last"] = max(s["last"], at)
        message = record.get("message") or {}
        if kind == "assistant":
            self._assistant(s, record, message, at, side)
        elif not side:
            self._user(s, record, message.get("content"), at)

    def _assistant(self, s, record, message, at, side):
        if record.get("isApiErrorMessage"):
            error = ident(record.get("error")) or "error"
            quota = record.get("quotaLimits") if isinstance(record.get("quotaLimits"), dict) else {}
            if error == "rate_limit" or quota.get("status") == "rejected":
                self.refused(at, error, ident(quota.get("rateLimitType")), number(quota.get("resetsAt")) or None)
            if not side:
                self.finish(s, at, f"error: {error}")
            return
        stop = message.get("stop_reason")
        if not side:
            model = ident(message.get("model"))
            if model and model != "<synthetic>":
                s["model"] = model
            if stop in (None, "tool_use", "pause_turn"):
                self.begin(s, at)  # normally open already; not if the log was joined half way
        mid, usage = message.get("id"), message.get("usage")
        if isinstance(usage, dict) and isinstance(mid, str) and mid not in self._seen:
            self._seen.add(mid)
            tokens = tuple(number(usage.get(k)) for k in
                           ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
                            "output_tokens"))
            if any(tokens):
                self.count(s, at, tokens)
        if not side and stop not in (None, "tool_use", "pause_turn"):
            self.finish(s, at, "cut at max tokens" if stop == "max_tokens" else "ok")

    def _user(self, s, record, content, at):
        if _interrupted(record, content):
            self.finish(s, at, "stopped by you")
            return
        if record.get("isMeta") or record.get("isCompactSummary") or record.get("isVisibleInTranscriptOnly"):
            return
        if isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
            return
        self.begin(s, at)

    # ---- the open sessions
    def read_live(self, now):
        live, seen = {}, set()
        for path in glob.glob(os.path.join(glob.escape(self.home), "sessions", "*.json")):
            seen.add(path)
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                entry = {"pid": int(data["pid"]), "procStart": data.get("procStart"),
                         "session": data["sessionId"], "state": ident(data.get("status")) or "open",
                         "since": number(data.get("statusUpdatedAt")) / 1000,
                         "project": data.get("cwd") if isinstance(data.get("cwd"), str) else None}
                self._live_files[path] = entry
            except (OSError, ValueError, KeyError, TypeError):
                entry = self._live_files.get(path)
            if entry and SESSION_ID.fullmatch(str(entry["session"])) and self.alive(entry["pid"], entry["procStart"]):
                live[entry["session"]] = entry
        for path in set(self._live_files) - seen:
            del self._live_files[path]
        self.live = live

    def in_progress(self, s):
        entry = self.live.get(s["session"])
        return bool(entry) and entry["state"] != "idle"

    def settle(self, now):
        """Set each session's state and close runs that will never get a last record."""
        for sid, entry in self.live.items():
            s = self.session(sid)
            s["project"] = s["project"] or entry["project"]
            s["last"] = max(s["last"], entry["since"])
        for sid, s in self.sessions.items():
            entry = self.live.get(sid)
            s["state"] = entry["state"] if entry else "closed"
            run = s["run"]
            if not run:
                continue
            if entry:
                over = entry["state"] == "idle" and now - max(entry["since"], s["last"]) >= IDLE_GRACE
            else:
                over = now - s["last"] >= GONE_GRACE
            if over:
                if run["replies"]:
                    self.finish(s, s["last"], "ended early" if entry else "cut off")
                else:  # e.g. a local command: nothing was asked of the model
                    s["run"] = None

    def update(self, now, stop=lambda: False):
        # session files first: a session that finished while the logs were being read is then
        # still seen as busy, not idle with an unfinished run
        self.read_live(now)
        self.scan(now, stop)
        self.settle(now)
        self.prune(now)

    # ---- the 5-hour window
    def window(self, now):
        """(start, end) of the current 5-hour window, or None if none is open.

        An estimate from these logs: a window opens with the first reply after the last one ended. The
        reset time of a logged refusal overrides it. Use in claude.ai chats also counts against the
        real limit and can't be seen here.
        """
        reset = self.refusal["resets_at"] if self.refusal and self.refusal["limit"] == "five_hour" else None
        end = start = None
        times = sorted(u[0] for u in self.usage if u[0] <= now)
        if reset and reset > now:
            return reset - WINDOW, reset
        for at in times:
            if reset and reset - WINDOW <= at < reset:
                start, end = reset - WINDOW, reset
            elif end is None or at >= end:
                start, end = at, at + WINDOW
        return (start, end) if end is not None and now < end else None
