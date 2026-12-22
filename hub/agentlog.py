"""What the agent log readers share: incremental reading, sessions, runs and token counts.

PRIVACY: the logs hold prompt and reply text. Only times, token counts, model names, project folders
and error / limit codes are ever taken from them; nothing else from a line is kept after it has been
looked at. Anything that is meant to be a code or a name goes through ident().

A "run" is one stretch of work: from a prompt until the agent finishes, fails or is stopped.
One that took no time and used no tokens is dropped: Codex Desktop writes such start / finish pairs when
it copies earlier conversations into new session files.
"""
import datetime as dt
import os
import re

from compression import zstd

SCAN_DAYS = 7  # files not changed for this long are not read; older entries are ignored
IDENT = re.compile(r"[A-Za-z0-9_.:\[\]<>-]{1,60}")
SESSION_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
TOKENS = ("input", "cache_write", "cache_read", "output")


def ident(value):
    """`value` if it looks like a code or a model name, else None (never free text)."""
    return value if isinstance(value, str) and IDENT.fullmatch(value) else None


def number(value):
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def timestamp(value):
    """Seconds since 1970 from an ISO time like 2026-11-26T14:49:51.112Z, or None."""
    if not isinstance(value, str):
        return None
    try:
        return dt.datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None


class AgentLog:
    """Base class. A subclass says which files there are and what a line means."""

    name = ""
    scan_days = SCAN_DAYS  # how far back to read; the History page's own readers look further

    def __init__(self):
        self.sessions = {}  # session id -> dict
        self.usage = []  # (time, session id, input, cache write, cache read, output)
        self.finished = []  # runs that ended since the last take()
        self.refusal = None  # the latest limit refusal: {time, error, limit, resets_at}
        self.refusals = []  # ones not handed out yet
        self._offsets = {}  # file key -> (bytes read, size seen)
        self._context = {}  # file key -> what the reader remembers about the file
        self._ended = set()  # (session id, start) of runs already reported

    # ---- for subclasses
    def files(self):
        """[(path, key)]; the key stays the same if the file is renamed (e.g. compressed)."""
        return []

    def line(self, context, line, since):
        raise NotImplementedError

    def in_progress(self, s):
        """Is the session's unfinished run really going on now (not just left open in a log)?"""
        return False

    def watch(self):
        """Mark the runs seen in progress: how they end matters, even with no further line."""
        for s in self.sessions.values():
            if s["run"] and self.in_progress(s):
                s["run"]["watched"] = True

    def read_file(self, path, pos):
        """Complete lines from byte `pos` on."""
        with open(path, "rb") as f:
            f.seek(pos)
            for line in f:
                if not line.endswith(b"\n"):  # still being written: next time
                    return
                yield line

    # ---- sessions and runs
    def session(self, sid):
        s = self.sessions.get(sid)
        if s is None:
            s = self.sessions[sid] = {"agent": self.name, "session": sid, "project": None, "model": None,
                                      "last": 0.0, "run": None, "state": None}
        return s

    def begin(self, s, at):
        if s["run"] is None:
            s["run"] = {"start": at, "replies": 0, **dict.fromkeys(TOKENS, 0)}

    def count(self, s, at, tokens):
        """tokens: (input, cache write, cache read, output) of one model reply."""
        self.usage.append((at, s["session"], *tokens))
        run = s["run"]
        if run:
            run["replies"] += 1
            for key, n in zip(TOKENS, tokens):
                run[key] += n

    def finish(self, s, at, result):
        run, s["run"] = s["run"], None
        if run is None or (s["session"], run["start"]) in self._ended:
            return
        self._ended.add((s["session"], run["start"]))
        end = max(at, run["start"])
        duration = round(end - run["start"], 1)
        if not duration and not any(run[k] for k in TOKENS):  # nothing happened: not listed, logged or alerted
            return
        self.finished.append({"agent": self.name, "session": s["session"], "project": s["project"],
                              "model": s["model"], "start": run["start"], "end": end,
                              "duration": duration,
                              **{k: run[k] for k in TOKENS}, "result": result,
                              "watched": run.get("watched", False)})

    def refused(self, at, error, limit=None, resets_at=None):
        info = {"agent": self.name, "time": at, "error": error, "limit": limit, "resets_at": resets_at}
        if self.refusal is None or at >= self.refusal["time"]:
            if self.refusal and abs(at - self.refusal["time"]) < 1:
                return
            self.refusal = info
            self.refusals.append(info)

    # ---- reading
    def scan(self, now, stop=lambda: False):
        """Read what is new in every recent file."""
        since = now - self.scan_days * 86400
        for path, key in self.files():
            if stop():
                return
            try:
                info = os.stat(path)
                if info.st_mtime < since:
                    continue
                pos, size = self._offsets.get(key, (0, -1))
                if info.st_size == size:
                    continue
                if info.st_size < size and not path.endswith(".zst"):  # rewritten: start again
                    pos = 0
                    self._context.pop(key, None)
                context = self._context.setdefault(key, {})
                try:
                    for line in self.read_file(path, pos):
                        pos += len(line)
                        try:
                            self.line(context, line, since)
                        except (ValueError, TypeError, KeyError, AttributeError):
                            pass  # a damaged or unfamiliar line
                        if stop():
                            break
                    self._offsets[key] = (pos, info.st_size)
                except (EOFError, zstd.ZstdError):  # half compressed: go on from here next time
                    self._offsets[key] = (pos, -1)
            except OSError:
                continue  # e.g. removed or locked just now: next time

    def prune(self, now):
        since = now - self.scan_days * 86400
        if self.usage and self.usage[0][0] < since - 3600:
            self.usage = [u for u in self.usage if u[0] >= since]
        for sid in [k for k, s in self.sessions.items() if s["last"] < since and not s["run"]]:
            del self.sessions[sid]

    def take(self):
        """(runs ended, new refusals) since the last call."""
        runs, self.finished = self.finished, []
        refusals, self.refusals = self.refusals, []
        return runs, refusals
