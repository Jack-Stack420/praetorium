"""Codex's logs, read only (see agentlog.py for the privacy rule).

~\\.codex\\sessions\\<year>\\<month>\\<day>\\rollout-*.jsonl, older ones compressed to .jsonl.zst.
Only the session_meta, turn_context and event_msg lines are parsed (messages are in other lines, and
item_completed events are skipped too). Nothing else in ~\\.codex is opened, auth.json least of all.

task_started / task_complete / turn_aborted mark a run; token_count carries the session's token
totals and the plan's 5-hour and weekly percentages, as they were at that moment.
Codex's own helper sessions (e.g. its automatic review) count towards the session that started them.
"""
import glob
import json
import os
import re

import psutil
from compression import zstd

from .agentlog import SESSION_ID, AgentLog, ident, number, timestamp

HOME = os.path.join(os.path.expanduser("~"), ".codex")
# The desktop app's own programs. Its helpers further down (sandbox service, browser extension host)
# run with Codex closed, so they don't count.
APP_EXE = re.compile(r"\\WindowsApps\\OpenAI\.Codex_[^\\]*\\app\\[^\\]+\.exe$", re.IGNORECASE)
GONE_GRACE = 60.0  # an unfinished run is closed this long after the last line if Codex isn't running
QUIET = 30 * 60  # shown as "quiet" when nothing was written for this long
ABANDONED = 6 * 3600  # ... and closed after this long
KINDS = (b'"event_msg"', b'"session_meta"', b'"turn_context"')


def is_codex(name, exe):
    return (name or "").lower() == "codex.exe" or bool(APP_EXE.search(exe or ""))


def codex_running():
    """Is Codex running? (Which session it is working on can't be told.)"""
    return any(is_codex(p.info["name"], p.info["exe"]) for p in psutil.process_iter(["name", "exe"]))


class CodexLogs(AgentLog):
    name = "Codex"

    def __init__(self, home=HOME, running=codex_running):
        super().__init__()
        self.home, self.running = home, running
        self._app = False  # was Codex running at the last look?
        self.limits = None  # the newest plan percentages: {time, plan, windows: [{minutes, used, resets_at}]}
        self._reached = None  # the limit that was last reported as reached

    def files(self):
        root = os.path.join(glob.escape(self.home), "sessions", "*", "*", "*", "rollout-*.jsonl")
        found = {path: path for path in glob.glob(root)}
        for path in glob.glob(root + ".zst"):
            found.setdefault(path[:-4], path)  # same key as before it was compressed
        return [(path, key) for key, path in found.items()]

    def read_file(self, path, pos):
        if not path.endswith(".zst"):
            yield from super().read_file(path, pos)
            return
        with zstd.open(path, "rb") as f:  # offsets are in the uncompressed data
            f.seek(pos)
            for line in f:
                if not line.endswith(b"\n"):
                    return
                yield line

    def line(self, context, line, since):
        head = line[:300]
        if not any(kind in head for kind in KINDS) or b'"item_completed"' in head:
            return
        record = json.loads(line)
        kind, data = record.get("type"), record.get("payload")
        if not isinstance(data, dict):
            return
        if kind == "session_meta":
            if "session" not in context:  # a second one is history copied from another session
                source = data.get("source")
                helper = isinstance(source, dict) and "subagent" in source
                sid = (helper and data.get("parent_thread_id")) or data.get("id")
                if isinstance(sid, str) and SESSION_ID.fullmatch(sid):
                    cwd = data.get("cwd")
                    context.update(session=sid, helper=helper, project=cwd if isinstance(cwd, str) else None)
            return
        sid = context.get("session")
        if sid is None:
            return
        if kind == "turn_context":
            context["model"] = ident(data.get("model"))
            return
        at = timestamp(record.get("timestamp"))
        event = data.get("type")
        if kind != "event_msg" or at is None:
            return
        if event == "token_count":  # followed even when old: the next count is the difference from it
            self._tokens(context, data, at, since)
            return
        if at < since or event not in ("task_started", "task_complete", "turn_aborted", "error"):
            return
        s = self._session(context, at)
        if context["helper"]:
            return
        if event == "task_started":
            if s["run"]:  # the one before never ended
                self.finish(s, context.get("last", at), "cut off")
            self.begin(s, at)
        elif event == "error":
            code = data.get("codex_error_info")
            code = ident(code if isinstance(code, str) else next(iter(code), None) if code else None) or "error"
            if "limit" in code.lower():
                self.refused(at, code)
            if s["run"]:
                s["run"]["error"] = code
        elif event == "task_complete":
            error = s["run"].get("error") if s["run"] else None
            self.finish(s, at, f"error: {error}" if error else "ok")
        else:
            reason = ident(data.get("reason"))
            self.finish(s, at, "stopped by you" if reason == "interrupted" else f"stopped: {reason or 'unknown'}")
        context["last"] = at

    def _session(self, context, at):
        s = self.session(context["session"])
        s["project"] = s["project"] or context["project"]
        if not context["helper"]:
            s["model"] = context.get("model") or s["model"]
        s["last"] = max(s["last"], at)
        return s

    def _tokens(self, context, data, at, since):
        info = data.get("info")
        if isinstance(info, dict):
            total = number((info.get("total_token_usage") or {}).get("total_tokens"))
            new = total != context.get("total")  # the same count is written again with new percentages
            context["total"] = total
            last = info.get("last_token_usage") or {}
            if new and at >= since:
                cached = number(last.get("cached_input_tokens"))
                tokens = (max(0, number(last.get("input_tokens")) - cached), 0, cached,
                          number(last.get("output_tokens")))
                if any(tokens):
                    self.count(self._session(context, at), at, tokens)
                    context["last"] = at
        limits = data.get("rate_limits")
        if at < since or not isinstance(limits, dict):
            return
        windows = []
        for key in ("primary", "secondary"):
            w = limits.get(key)
            if isinstance(w, dict) and isinstance(w.get("used_percent"), (int, float)):
                windows.append({"minutes": number(w.get("window_minutes")), "used": float(w["used_percent"]),
                                "resets_at": number(w.get("resets_at")) or None})
        if windows and (self.limits is None or at >= self.limits["time"]):
            self.limits = {"time": at, "plan": ident(limits.get("plan_type")), "windows": windows}
            reached = ident(limits.get("rate_limit_reached_type"))
            if reached and reached != self._reached:
                resets = max((w["resets_at"] or 0 for w in windows if w["used"] >= 100), default=0)
                self.refused(at, "limit reached", reached, resets or None)
            self._reached = reached

    def in_progress(self, s):
        return s["state"] == "running" and self._app

    def settle(self, now):
        running = None
        self._app = False
        for s in self.sessions.values():
            run, quiet = s["run"], now - s["last"]
            if run:
                if running is None:  # listing the processes only when it matters
                    running = self._app = self.running()
                if (not running and quiet >= GONE_GRACE) or quiet >= ABANDONED:
                    self.finish(s, s["last"], "cut off")
                    run = None
            if run:
                s["state"] = "quiet" if quiet >= QUIET else "running"
            else:
                s["state"] = "idle" if quiet < 86400 else "closed"

    def update(self, now, stop=lambda: False):
        self.scan(now, stop)
        self.settle(now)
        self.prune(now)
