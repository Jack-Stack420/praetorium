"""One day added up from the logs, for the History page. No Tk.

    python -m hub.history 2026-11-28      prints that day; writes nothing
    python -m hub.history --build         stores the finished days in logs\\hub-history.json
    python -m hub.history --last 7        stores them too, and prints that many days up to today

Every log is only read, a piece at a time, and closed between pieces. A bad or half-written line is
skipped. No model is loaded and nothing goes over the network.

add_up() gives plain numbers, names and None ("not recorded"), ready to be stored as JSON.
build() keeps one such summary per finished day (today is never stored); Worker does it on a
background thread for the History tab.
"""
import csv
import datetime as dt
import glob
import json
import os
import queue
import re
import sys
import threading
import time
from types import SimpleNamespace

from .agentlog import TOKENS
from .agents import CSV_NAME
from .claude_logs import ClaudeLogs
from .codex_logs import CodexLogs
from .ollama import norm
from .profiles import DEFAULT_PATH, LOG_DIR
from .runner import log_prefix
from .tuning import STAMP, stamp_seconds

CHUNK = 1 << 20  # bytes read at a time
GAP = 5.0  # seconds a row stands for after a longer pause (Praetorium was closed, the PC slept)
IDLE_GAP = 12.0  # the longest time between two rows that isn't one: without a model the logs get fewer (dailycsv.py)
DISKS = 4  # the hardware and sensor logs have columns for drives 0-3
TEMPS = [("gpu_c", "GPU"), ("cpu_package_c", "CPU package"), ("cpu_hottest_core_c", "CPU hottest core"),
         ("ram_stick_c", "RAM stick")] + [(f"disk{i}_c", f"Drive {i}") for i in range(DISKS)] \
    + [("board_c", "Motherboard")]

# the memory log's names that mean a model is loaded (others, e.g. "ollama app", don't)
RUNNERS = {"llama-server": "llama", "Ollama runner": "ollama"}
SERVERS = {"llama": "llama.cpp", "ollama": "Ollama"}
SLACK = 30.0  # the times two logs give for the same run can differ by this much
SERVER_LOG = re.compile(r"(server-.+-)(\d{8}-\d{6})\.log")
MODEL_FLAG = re.compile(r"\s(?:-hf|--hf-repo|-m|--model)\s+(.+?)(?=\s+--?[A-Za-z]|\s*$)")
LEVEL = re.compile(r"[A-Z] ")  # what follows a real llama-server time stamp
RAN = re.compile(r"(?:ran|tracked) (?:(\d+) min|under 1 min)")
NOT_RECORDED = "name not recorded"
LOOK_BACK = 31  # days of the agents' own logs read, at most
STORE = "hub-history.json"
VERSION = 3  # of a stored day: raise it to have the days added up again
DAYS = 30  # the longest view, today included: its finished days are stored even if the Hub was off
LATE = 86400  # a day added up sooner than this after it ended is added up once more
RAW = ("memory", "gpu", "hardware", "sensors", "requests")  # the Hub's own daily CSVs
RAW_NAME = re.compile(r"hub-(%s)-(\d{4}-\d\d-\d\d)\.csv" % "|".join(RAW))
PAUSE = 0.005  # seconds the background thread gives way for, between pieces


# ---- reading
def day_bounds(day):
    """(first second, first second of the next day) of a datetime.date, local time."""
    start = dt.datetime.combine(day, dt.time())
    return start.timestamp(), (start + dt.timedelta(days=1)).timestamp()


def lines(path, pause=None):
    """The complete lines of a file that may still be growing; none if it can't be read. The file is
    open only while a piece is read; pause() is called between pieces."""
    pos, rest = 0, b""
    while True:
        try:
            with open(path, "rb") as f:
                f.seek(pos)
                data = f.read(CHUNK)
        except OSError:
            return
        if not data:
            return  # what is left in `rest` is a line still being written
        pos += len(data)
        parts = (rest + data).split(b"\n")
        rest = parts.pop()
        for part in parts:
            yield part.decode("utf-8", "replace").rstrip("\r")
        if pause:
            pause()


def rows(path, pause=None):
    """The rows of a CSV as dicts by its header. A short row (an older log) lacks the last keys."""
    header = None
    for line in lines(path, pause):
        try:
            values = next(csv.reader([line]))
        except (csv.Error, StopIteration):
            continue
        if header is None:
            header = values
            if header:
                header[0] = header[0].lstrip(chr(0xFEFF))
        elif len(values) <= len(header):
            yield dict(zip(header, values))


def seconds(text):
    """Seconds since 1970 of a log's local "YYYY-MM-DD HH:MM:SS", or None."""
    try:
        return dt.datetime.fromisoformat(text).timestamp()
    except (TypeError, ValueError):
        return None


def number(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if value == value and abs(value) != float("inf") else None


def day_rows(log_dir, name, day, pause=None):
    """(time, row) of hub-NAME-DATE.csv, the rows of that day only."""
    start, end = day_bounds(day)
    for row in rows(os.path.join(log_dir, f"hub-{name}-{day.isoformat()}.csv"), pause):
        t = seconds(row.get("time"))
        if t is not None and start <= t < end:
            yield t, row


def stands_for(before, t, longest=IDLE_GAP, pause=GAP):
    """The seconds a row of the time `t` stands for: those since the one before it (None: the day's first),
    or `pause` if they are more than `longest`."""
    if before is None:
        return 1.0
    gap = max(0.0, t - before)
    return gap if gap <= longest else pause


def weighed(found):
    """(weight in an average, row) of (time, row): a reading after a pause counts as one second."""
    before = None
    for t, row in found:
        yield stands_for(before, t, pause=1.0), row
        before = t


class Stat:
    """Average and highest of the numbers it is given, and the seconds they stand for (`n`: in logs with
    a row a second that is the number of rows, so days stored before 0.9.1 go together with newer ones)."""

    def __init__(self):
        self.n, self.sum, self.max = 0.0, 0.0, None

    def add(self, value, seconds):
        if value is None:
            return
        seconds = seconds or 0.001  # two rows of the same second
        self.n += seconds
        self.sum += value * seconds
        if self.max is None or value > self.max:
            self.max = value

    def result(self):
        if not self.n:
            return None
        return {"avg": round(self.sum / self.n, 2), "max": round(self.max, 2), "n": max(1, round(self.n))}


# ---- hardware
def _hottest(text):
    """The highest number in "name:value;name:value" (RAM sticks, motherboard), or None."""
    found = [number(item.rpartition(":")[2]) for item in (text or "").split(";") if item]
    return max((v for v in found if v is not None), default=None)


def memory_samples(log_dir, day, pause=None):
    """[(time, seconds it stands for, set of model process names, VRAM MB)] of the memory log."""
    found, before = [], None
    for t, row in day_rows(log_dir, "memory", day, pause):
        names = frozenset((row.get("model_processes") or "").split(";")) - {""}
        # with a model loaded there is a row a second
        weight = stands_for(before, t, GAP if any(n in RUNNERS for n in names) else IDLE_GAP)
        before = t
        found.append((t, weight, names, number(row.get("gpu_vram_used_mb"))))
    return found


def hardware(log_dir, day, samples, pause=None):
    cpu, ram, gpu, vram = Stat(), Stat(), Stat(), Stat()
    disks = [Stat() for _ in range(DISKS)]
    temps = {key: None for key, _ in TEMPS}
    ram_total = None

    def hot(key, value):
        if value is not None and (temps[key] is None or value > temps[key]):
            temps[key] = value

    for weight, used in weighed((t, used) for t, _, _, used in samples):
        vram.add(used, weight)
    for weight, row in weighed(day_rows(log_dir, "hardware", day, pause)):
        cpu.add(number(row.get("cpu_pct")), weight)
        used, free = number(row.get("ram_used_mb")), number(row.get("ram_available_mb"))
        ram.add(used, weight)
        if used is not None and free is not None:
            ram_total = max(ram_total or 0, used + free)
        for i, stat in enumerate(disks):
            stat.add(number(row.get(f"disk{i}_busy_pct")), weight)
    for weight, row in weighed(day_rows(log_dir, "gpu", day, pause)):
        gpu.add(number(row.get("util_pct")), weight)
        hot("gpu_c", number(row.get("temp_c")))
    for _, row in day_rows(log_dir, "sensors", day, pause):
        for key in ["cpu_package_c", "cpu_hottest_core_c"] + [f"disk{i}_c" for i in range(DISKS)]:
            hot(key, number(row.get(key)))
        for key in ("ram_stick_c", "board_c"):
            hot(key, _hottest(row.get(key)))
    return {"cpu_pct": cpu.result(), "ram_used_mb": ram.result(),
            "ram_total_mb": None if ram_total is None else round(ram_total),
            "gpu_pct": gpu.result(), "vram_used_mb": vram.result(),
            "disk_busy_pct": {str(i): s.result() for i, s in enumerate(disks) if s.n},
            "temps": temps}


# ---- traffic
def request_rows(log_dir, day, pause=None):
    """(start, row) of the request logs that can touch `day`: a row is filed under the day it was
    written (when the request ended), so one crossing midnight is in the next day's file."""
    for offset in (-1, 0, 1):
        name = f"hub-requests-{(day + dt.timedelta(days=offset)).isoformat()}.csv"
        for row in rows(os.path.join(log_dir, name), pause):
            t = seconds(row.get("time"))
            if t is not None:
                yield t, row


def traffic(requests, day):
    """None if the logs hold no request of that day."""
    start, end = day_bounds(day)
    total = cancelled = failed = 0
    programs = {}
    for t, row in requests:
        if not start <= t < end:
            continue
        total += 1
        status = row.get("status") or ""
        cancelled += status == "cancelled"
        failed += status not in ("ok", "truncated", "cancelled")
        for name in (row.get("program") or "unknown").split(" + "):
            programs[name] = programs.get(name, 0) + 1
    if not total:
        return None
    return {"requests": total, "cancelled": cancelled, "failed": failed,
            "programs": dict(sorted(programs.items(), key=lambda p: (-p[1], p[0])))}


# ---- models
def read_profiles(path=DEFAULT_PATH):
    """The saved profiles as dicts. Only reads: ProfileStore would write a missing file."""
    try:
        with open(path, encoding="utf-8") as f:
            found = json.load(f)["profiles"]
        return [p for p in found if isinstance(p, dict) and isinstance(p.get("name"), str)
                and p.get("kind") in SERVERS and isinstance(p.get("model"), str)]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def server_logs(log_dir, day, pause=None):
    """(start, end, model, file name prefix) of the llama-server logs that can touch `day`. Only the
    command on the first line and the time stamps are taken: nothing else in them is kept."""
    start, end = day_bounds(day)
    found = []
    for path in glob.glob(os.path.join(glob.escape(log_dir), "server-*.log")):
        m = SERVER_LOG.fullmatch(os.path.basename(path))
        try:
            if not m or os.path.getmtime(path) < start - SLACK:
                continue
            began = dt.datetime.strptime(m[2], "%Y%m%d-%H%M%S").timestamp()
        except (OSError, ValueError):
            continue
        if began >= end:
            continue
        model, last, first = None, 0.0, True
        for line in lines(path, pause):
            if first:
                first = False
                flag = MODEL_FLAG.search(line) if line.startswith("> ") else None
                model = flag[1].strip("\"'") if flag else None
                continue
            stamp = STAMP.match(line)
            if stamp and LEVEL.match(line, stamp.end()):
                last = max(last, stamp_seconds(stamp))
        found.append((began, began + last, model, m[1]))
    return found


def tuning_windows(profiles):
    """(from, to, model) of the Ollama runs the profiles' tuning lines know about."""
    found = []
    for p in profiles:
        if p["kind"] != "ollama":
            continue
        for entry in p.get("tuning") or []:
            try:
                ran = RAN.match(entry["note"])
                ended = dt.datetime.strptime(entry["date"], "%Y-%m-%d %H:%M").timestamp()
            except (KeyError, TypeError, ValueError):
                continue
            if ran:  # the date is cut to the minute and the length rounded
                length = (int(ran[1] or 1) + 0.5) * 60
                found.append((ended - length - SLACK, ended + 60 + SLACK, p["model"]))
    return found


def _model_id(row):
    """The request row's model, or None where Ollama's couldn't be named."""
    model = row.get("model") or ""
    return None if not model or model.startswith("unknown") else model


def _key(kind, model):
    return kind, norm(model) if kind == "ollama" and model else model


def _stretches(samples, kind):
    """The samples with this kind of model loaded as lists of (time, seconds), split where it was gone."""
    stretch = []
    for t, weight, names, _ in samples:
        if not any(RUNNERS.get(n) == kind for n in names):
            continue
        if stretch and t - stretch[-1][0] > GAP:
            yield stretch
            stretch = []
        stretch.append((t, weight))
    if stretch:
        yield stretch


def models(day, samples, requests, profiles, logs):
    """Per model: seconds loaded, seconds answering, write speed. None if there is nothing."""
    start, end = day_bounds(day)
    found = {}

    def entry(kind, model, prefix=None):
        key = _key(kind, model)
        if key not in found:
            same = [p for p in profiles if model and _key(p["kind"], p["model"]) == key]
            # profiles that share a model: the one the server log is named for
            named = next((p for p in same if prefix == log_prefix(SimpleNamespace(name=p["name"]))),
                         same[0] if same else None)
            found[key] = {"server": SERVERS[kind], "model": model,
                          "name": named["name"] if named else model or NOT_RECORDED,
                          "loaded_s": None, "answering_s": None, "write_tps": None,
                          "from_run_record": False, "write_tokens": None, "write_s": None,
                          "_tokens": 0, "_secs": 0.0}
        return found[key]

    kinds = {v: k for k, v in SERVERS.items()}
    asked = [(t, number(row.get("duration_s")), kinds.get(row.get("server")), _model_id(row), row)
             for t, row in requests]
    windows = tuning_windows(profiles)

    # loaded: each sample is named by a server log, a tuning line or a request of the same stretch
    for kind in SERVERS:
        for stretch in _stretches(samples, kind):
            first, last = stretch[0][0] - SLACK, stretch[-1][0] + SLACK
            near = [(t, t + (d or 0), model) for t, d, k, model, _ in asked
                    if k == kind and model and t <= last and t + (d or 0) >= first]
            for t, weight in stretch:
                model = prefix = None
                if kind == "llama":
                    # An idle server can stop writing, so a log that was being written when the stretch
                    # began names the rest of it, until a newer server's log starts.
                    covering = [x for x in logs if x[0] - GAP <= t and x[1] + 2 * SLACK >= stretch[0][0]]
                    if covering:
                        _, _, model, prefix = max(covering, key=lambda x: x[0])
                else:
                    covering = [w for w in windows if w[0] <= t <= w[1]]
                    if covering:
                        model = min(covering, key=lambda w: w[1] - t)[2]
                if not model and near:
                    model = min(near, key=lambda r: max(r[0] - t, t - r[1], 0))[2]
                e = entry(kind, model, prefix)
                e["loaded_s"] = (e["loaded_s"] or 0) + weight

    # answering: split at midnight; speed from the requests that started on the day
    for t, took, kind, model, row in asked:
        inside = max(0.0, min(t + (took or 0), end) - max(t, start))
        started = start <= t < end
        if not kind or not (inside or started):
            continue
        e = entry(kind, model)
        if took is not None:
            e["answering_s"] = (e["answering_s"] or 0) + inside
        tokens, speed = number(row.get("reply_tokens")), number(row.get("write_tps"))
        if started and tokens and speed and speed > 0:
            e["_tokens"] += tokens
            e["_secs"] += tokens / speed

    for key, e in found.items():
        tokens, secs = e.pop("_tokens"), e.pop("_secs")
        if secs:  # kept so several days can be put together
            e["write_tps"], e["write_tokens"], e["write_s"] = round(tokens / secs, 1), tokens, round(secs, 3)
        else:  # no request rows: what the runs themselves recorded that day
            recorded = [number(str(t.get("write_tps"))) for p in profiles
                        if key[1] and _key(p["kind"], p["model"]) == key for t in p.get("tuning") or []
                        if str(t.get("date", "")).startswith(day.isoformat())]
            recorded = [v for v in recorded if v]
            if recorded:
                e["write_tps"], e["from_run_record"] = round(sum(recorded) / len(recorded), 1), True
        for field in ("loaded_s", "answering_s"):
            if e[field] is not None:
                e[field] = round(e[field])
    return sorted(found.values(), key=lambda e: (-(e["loaded_s"] or 0), e["name"])) or None


# ---- agents
def agent_readers():
    """Fresh readers of the agents' own logs: the Agents tab's classes, but History's own instances."""
    return [ClaudeLogs(), CodexLogs()]


def log_runs(oldest, now, readers, pause=None):
    """(runs the agents' own logs show since the date `oldest`, names of the agents whose logs couldn't
    be read, {agent with logs of its own: when the oldest of them began}). Looks back at most LOOK_BACK days. Only metadata is taken (see agentlog.py)."""
    # a day more than asked for: a run joined half way would seem to start later than it did
    back = min(LOOK_BACK, (now - day_bounds(oldest)[0]) / 86400 + 1)
    runs, failed, began, count = [], [], {}, 0

    def stop():  # asked after every line: never stops, only gives way
        nonlocal count
        count += 1
        if pause and not count % 2000:
            pause()
        return False

    for reader in readers:
        reader.scan_days = max(0.0, back)
        try:
            reader.update(now, stop)
            runs += reader.take()[0]
            first = _first_log(reader)
            if first is not None:
                began[reader.name] = first
        except Exception as e:  # never its message: it could quote a line
            failed.append(f"{reader.name} ({type(e).__name__})")
    return runs, failed, began


def _first_log(reader):
    """When the oldest of the agent's log files was started, or None if it has none. Only file times."""
    found = []
    for path, _ in reader.files():
        try:
            info = os.stat(path)
        except OSError:
            continue
        found.append(min(info.st_mtime, getattr(info, "st_birthtime", info.st_mtime)))
    return min(found, default=None)


def _csv_run(row):
    """A row of hub-agent-runs.csv, or None if it isn't one."""
    ended, took = seconds(row.get("ended")), number(row.get("duration_s"))
    tokens = {k: number(row.get(f"{k}_tokens")) for k in TOKENS}
    if ended is None or took is None or None in tokens.values() or not row.get("agent"):
        return None
    return {"key": (row["agent"], row.get("session"), row.get("started")), "agent": row["agent"], "end": ended,
            "duration": took, **{k: int(v) for k, v in tokens.items()}}


def _empty(run):
    return not run["duration"] and not any(run[k] for k in TOKENS)


def agents(log_dir, day, from_logs, pause=None):
    """({agent: runs and tokens} or None, notes). A run belongs to the day it ended. The Hub's list
    comes first; `from_logs` (log_runs()) fills what it lacks. Empty runs are skipped."""
    start, end = day_bounds(day)
    listed, empty, repeats = {}, 0, 0
    for row in rows(os.path.join(log_dir, CSV_NAME), pause):
        run = _csv_run(row)
        if run is None:
            continue
        today = start <= run["end"] < end
        if _empty(run):
            empty += today
            continue
        before = listed.get(run["key"])
        if before:
            repeats += today
            if [before[k] for k in (*TOKENS, "duration")] >= [run[k] for k in (*TOKENS, "duration")]:
                continue
        listed[run["key"]] = run
    found = [(run, "from_hub_list") for run in listed.values()]
    taken = set(listed)
    for run in from_logs:
        key = run["agent"], run["session"], dt.datetime.fromtimestamp(run["start"]).strftime("%Y-%m-%d %H:%M:%S")
        if key not in taken and not _empty(run):
            taken.add(key)
            found.append((run, "from_agent_logs"))
    totals = {}
    for run, source in found:
        if not start <= run["end"] < end:
            continue
        t = totals.setdefault(run["agent"], dict.fromkeys(("runs", "from_hub_list", "from_agent_logs", *TOKENS), 0))
        t["runs"] += 1
        t[source] += 1
        for k in TOKENS:
            t[k] += run[k]
    return dict(sorted(totals.items())) or None, {"empty_rows_skipped": empty, "repeats_merged": repeats}


# ---- one day
def add_up(day, log_dir=LOG_DIR, pause=None, profiles_path=DEFAULT_PATH, readers=None, now=None,
           from_logs=None):
    """Everything about a datetime.date. from_logs: what log_runs() gave, to read those logs only once
    for several days."""
    from_logs, unread, began = from_logs or log_runs(day, time.time() if now is None else now,
                                              agent_readers() if readers is None else readers, pause)
    by_agent, notes = agents(log_dir, day, from_logs, pause)
    samples = memory_samples(log_dir, day, pause)
    requests = list(request_rows(log_dir, day, pause))
    return {"date": day.isoformat(),
            "hub_open_s": round(sum(s[1] for s in samples)) if samples else None,
            "models": models(day, samples, requests, read_profiles(profiles_path),
                             server_logs(log_dir, day, pause)),
            "agents": by_agent, "agent_notes": dict(notes, unread=unread),
            # whose logs reach back to this day: with no runs, that is "none" and not "not recorded"
            "agent_logs": sorted(name for name, first in began.items() if first < day_bounds(day)[1]),
            "hardware": hardware(log_dir, day, samples, pause),
            "traffic": traffic(requests, day)}


# ---- the summary file
def load(log_dir=LOG_DIR):
    """{date: summary} of the stored days; empty if the file is missing or can't be understood."""
    try:
        with open(os.path.join(log_dir, STORE), encoding="utf-8") as f:
            days = json.load(f)["days"]
        found = {}
        for date, entry in days.items():
            dt.date.fromisoformat(date)
            if isinstance(entry, dict) and isinstance(entry.get("hardware"), dict):
                found[date] = entry
        return found
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def save(log_dir, days):
    """The whole file, by way of a temporary one."""
    path = os.path.join(log_dir, STORE)
    temp = f"{path}.{os.getpid()}.tmp"
    os.makedirs(log_dir, exist_ok=True)
    with open(temp, "w", encoding="utf-8") as f:
        json.dump({"version": VERSION, "days": dict(sorted(days.items()))}, f, separators=(",", ":"))
    os.replace(temp, path)


def raw_logs(log_dir):
    """{date: the kinds of daily CSV there are for it}."""
    found = {}
    for name in sorted(os.listdir(log_dir) if os.path.isdir(log_dir) else []):
        m = RAW_NAME.fullmatch(name)
        if m:
            found.setdefault(m[2], []).append(m[1])
    return found


def _oldest_covered(today):
    """The first day whose agent logs are still read whole."""
    return today - dt.timedelta(days=DAYS - 1)


def due_days(stored, logs, now):
    """The finished days to add up, newest first: those with a log or among the last DAYS that are not
    stored, and stored ones that are out of date. A stored day whose logs are gone is left as it is."""
    today = dt.date.fromtimestamp(now)
    wanted = {today - dt.timedelta(days=i) for i in range(1, DAYS)}
    for date in [*logs, *stored]:
        try:
            wanted.add(dt.date.fromisoformat(date))
        except ValueError:
            pass
    due = []
    for day in sorted((d for d in wanted if d < today), reverse=True):
        date = day.isoformat()
        old = stored.get(date)
        if old is None:
            due.append(day)
            continue
        had = set(old.get("logs") or [])
        if not had <= set(logs.get(date, [])) or (not had and day < _oldest_covered(today)):
            continue  # it could only be added up with less than it holds
        end = day_bounds(day)[1]
        late = (old.get("built") or 0) < end + LATE <= now
        if old.get("v") != VERSION or late or (old.get("agent_notes") or {}).get("unread"):
            due.append(day)
    return due


def build(log_dir=LOG_DIR, pause=None, profiles_path=DEFAULT_PATH, readers=None, now=None, today_too=False,
          on_day=None):
    """Add up the days that are due and store them. The agents' logs are read once for all of them,
    and not at all if nothing is due. today_too: also add up today, first; it is never stored.
    on_day(date, summary) is called as each is ready. Returns (stored days, dates stored)."""
    now = time.time() if now is None else now
    today = dt.date.fromtimestamp(now)
    stored, logs = load(log_dir), raw_logs(log_dir)
    todo = ([today] if today_too else []) + due_days(stored, logs, now)
    added = []
    if not todo:
        return stored, added
    from_logs = log_runs(min(todo), now, agent_readers() if readers is None else readers, pause)
    for day in todo:
        date = day.isoformat()
        summary = add_up(day, log_dir, pause, profiles_path, now=now, from_logs=from_logs)
        summary.update(v=VERSION, built=int(now), logs=logs.get(date, []))
        if day < today:
            old = stored.get(date)
            if old and day < _oldest_covered(today):  # the agents' logs no longer reach back to it
                summary.update(agents=old.get("agents"), agent_notes=old.get("agent_notes"),
                               agent_logs=old.get("agent_logs") or [])
            stored[date] = summary
            added.append(date)
            save(log_dir, stored)  # after each, so closing the Hub half way loses little
        if on_day:
            on_day(date, summary)
        if pause:
            pause()
    return stored, added


class Worker:
    """build() on one background thread, started by ask() only. The front end reads `events`:
    ("stored", {date: summary}), ("day", date, summary), ("error", what), ("done",)."""

    def __init__(self, log_dir=LOG_DIR, profiles_path=DEFAULT_PATH, readers=None, clock=time.time):
        self.log_dir, self.profiles_path = log_dir, profiles_path
        self.readers = readers  # a function giving fresh readers; None: agent_readers
        self.clock = clock
        self.events = queue.Queue()
        self._lock = threading.Lock()
        self._running = False
        self._again = None  # asked while busy: run once more, with this today_too

    @property
    def busy(self):
        with self._lock:
            return self._running

    def ask(self, today_too=True):
        with self._lock:
            if self._running:
                self._again = bool(self._again) or today_too
                return
            self._running = True
        threading.Thread(target=self._run, args=(today_too,), daemon=True, name="history").start()

    def _run(self, today_too):
        while True:
            try:
                self.events.put(("stored", load(self.log_dir)))
                build(self.log_dir, lambda: time.sleep(PAUSE), self.profiles_path,
                      self.readers() if self.readers else None, self.clock(), today_too,
                      lambda date, summary: self.events.put(("day", date, summary)))
            except Exception as e:  # never its message: it could quote a line
                self.events.put(("error", type(e).__name__))
            with self._lock:
                if self._again is None:
                    self._running = False
                    self.events.put(("done",))
                    return
                today_too, self._again = self._again, None


# ---- several days
def _total(values):
    """Their sum, or None if none of them is recorded."""
    found = [v for v in values if v is not None]
    return sum(found) if found else None


def _highest(values):
    return max((v for v in values if v is not None), default=None)


def _stats(stats):
    """Averages weighted by the seconds they stand for, the highest of the highs."""
    found = [s for s in stats if s]
    if not found:
        return None
    n = sum(s["n"] for s in found)
    return {"avg": round(sum(s["avg"] * s["n"] for s in found) / n, 2), "max": max(s["max"] for s in found), "n": n}


def _combine_models(summaries):
    groups = {}
    for summary in summaries:
        for m in summary["models"] or []:
            groups.setdefault(_key("ollama" if m["server"] == SERVERS["ollama"] else "llama", m["model"]),
                              []).append(m)
    found = []
    for group in groups.values():
        newest = group[-1]
        tokens, secs = _total(m.get("write_tokens") for m in group), _total(m.get("write_s") for m in group)
        speed, recorded = (round(tokens / secs, 1), False) if secs else (None, False)
        if speed is None:  # no request rows on any day: what the runs recorded
            speeds = [m["write_tps"] for m in group if m["write_tps"] is not None]
            if speeds:
                speed, recorded = round(sum(speeds) / len(speeds), 1), True
        found.append({"server": newest["server"], "model": newest["model"], "name": newest["name"],
                      "loaded_s": _total(m["loaded_s"] for m in group),
                      "answering_s": _total(m["answering_s"] for m in group),
                      "write_tps": speed, "from_run_record": recorded})
    return sorted(found, key=lambda e: (-(e["loaded_s"] or 0), e["name"])) or None


def combine(summaries):
    """Several days' summaries (oldest first) as one of the same shape. What no day recorded stays None."""
    hw = [s["hardware"] for s in summaries]
    by_agent = {}
    for summary in summaries:
        for name, a in (summary["agents"] or {}).items():
            into = by_agent.setdefault(name, dict.fromkeys(a, 0))
            for k, v in a.items():
                into[k] = into.get(k, 0) + v
    traffics = [s["traffic"] for s in summaries if s["traffic"]]
    traffic_total = None
    if traffics:
        programs = {}
        for t in traffics:
            for name, count in t["programs"].items():
                programs[name] = programs.get(name, 0) + count
        traffic_total = {k: sum(t[k] for t in traffics) for k in ("requests", "cancelled", "failed")}
        traffic_total["programs"] = dict(sorted(programs.items(), key=lambda p: (-p[1], p[0])))
    notes = [s.get("agent_notes") or {} for s in summaries]
    disks = sorted({i for h in hw for i in h["disk_busy_pct"]})
    return {"hub_open_s": _total(s["hub_open_s"] for s in summaries),
            "hub_days": sum(s["hub_open_s"] is not None for s in summaries),
            "models": _combine_models(summaries),
            "agents": dict(sorted(by_agent.items())) or None,
            "agent_logs": sorted({name for s in summaries for name in s.get("agent_logs") or []}),
            "agent_notes": {"empty_rows_skipped": sum(n.get("empty_rows_skipped", 0) for n in notes),
                            "repeats_merged": sum(n.get("repeats_merged", 0) for n in notes),
                            "unread": sorted({u for n in notes for u in n.get("unread") or []})},
            "hardware": {**{k: _stats(h[k] for h in hw) for k in ("cpu_pct", "ram_used_mb", "gpu_pct",
                                                                   "vram_used_mb")},
                         "ram_total_mb": _highest(h["ram_total_mb"] for h in hw),
                         "disk_busy_pct": {i: _stats(h["disk_busy_pct"].get(i) for h in hw) for i in disks},
                         "temps": {key: _highest(h["temps"].get(key) for h in hw) for key, _ in TEMPS}},
            "traffic": traffic_total}


def last_days(today, count):
    """The dates of the view of `count` days, newest (today) first."""
    return [today - dt.timedelta(days=i) for i in range(count)]


DAY_COLUMNS = ("Day", "Praetorium open", "Models loaded", "Answering", "Agent runs", "Requests", "Hottest GPU",
               "Hottest CPU")


def day_line(day, summary, missing="not recorded"):
    """One day as the texts of DAY_COLUMNS. A day the Hub was off says so; nothing is ever shown as 0
    for lack of a record. `missing`: what to say where the day has no summary at all."""
    name = f"{day:%a} {day.day} {day:%b}"
    if not summary:
        return (name, missing) + ("",) * (len(DAY_COLUMNS) - 2)
    none = "not recorded"
    off = summary["hub_open_s"] is None and not summary.get("logs")
    found = summary["models"] or []
    loaded, answering = (_total(m[k] for m in found) for k in ("loaded_s", "answering_s"))
    runs = _total(a["runs"] for a in (summary["agents"] or {}).values())
    no_runs = "none" if summary.get("agent_logs") else none
    temps = summary["hardware"]["temps"]
    return (name, "Praetorium off" if off else duration(summary["hub_open_s"]), duration(loaded), duration(answering),
            no_runs if runs is None else f"{runs:,}",
            f"{summary['traffic']['requests']:,}" if summary["traffic"] else none,
            *(none if temps.get(k) is None else f"{temps[k]:g} °C" for k in ("gpu_c", "cpu_package_c")))


def describe_range(days, today, count):
    """The last `count` days as text: the totals, then a line per day. days: {date text: summary}."""
    dates = last_days(today, count)
    total = combine([days[d.isoformat()] for d in reversed(dates) if d.isoformat() in days])
    total["date"] = f"the last {count} days, {dates[-1].isoformat()} to {today.isoformat()}"
    rows = [DAY_COLUMNS] + [day_line(d, days.get(d.isoformat())) for d in dates]
    widths = [max(len(r[i]) for r in rows if i < len(r)) for i in range(len(DAY_COLUMNS))]
    lines_ = ["  ".join(text.ljust(w) for text, w in zip(r, widths)).rstrip() for r in rows]
    return "\n".join([describe(total), f"Days with Praetorium open: {total['hub_days']} of {count}", "", *lines_])


# ---- what a summary shows
def idle_agents(summary):
    """The agents that have logs of their own but no runs."""
    return [name for name in summary.get("agent_logs") or [] if name not in (summary["agents"] or {})]


def drives(hw):
    """The numbers of the drives with any reading that day (the logs have columns for four)."""
    return [str(i) for i in range(DISKS) if str(i) in hw["disk_busy_pct"] or hw["temps"].get(f"disk{i}_c") is not None]


def temperatures(hw):
    """[(label, highest or None)]: the drives only if they have readings."""
    seen = {f"disk{i}_c" for i in drives(hw)}
    return [(label, hw["temps"].get(key)) for key, label in TEMPS if not key.startswith("disk") or key in seen]


# ---- printing
def duration(s):
    if s is None:
        return "not recorded"
    s = int(round(s))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s"
    return f"{s // 3600} h {s % 3600 // 60:02d} min"


def _busy(stat, unit="%", scale=1.0):
    if not stat:
        return "not recorded"
    return f"average {stat['avg'] / scale:.1f} {unit}, highest {stat['max'] / scale:.1f} {unit}"


def describe(result):
    """The day as text."""
    out = [f"History of {result['date']}   (Praetorium open: {duration(result['hub_open_s'])})", "", "Models"]
    for m in result["models"] or []:
        speed = "not recorded" if m["write_tps"] is None else f"{m['write_tps']:g} tok/s" \
            + (" (from run record)" if m["from_run_record"] else "")
        out += [f"  {m['name']}  [{m['server']}]",
                f"    loaded {duration(m['loaded_s'])}; answering {duration(m['answering_s'])}; write speed {speed}"]
    if not result["models"]:
        out.append("  not recorded")
    out += ["", "Agents"]
    for name, a in (result["agents"] or {}).items():
        out += [f"  {name}: {a['runs']} runs ({a['from_hub_list']} from Praetorium's list, "
                f"{a['from_agent_logs']} from its own logs)",
                f"    tokens: input {a['input']:,}, cache write {a['cache_write']:,}, "
                f"cache read {a['cache_read']:,}, output {a['output']:,}"]
    out += [f"  {name}: none" for name in idle_agents(result)]
    if not result["agents"] and not idle_agents(result):
        out.append("  not recorded")
    notes = result["agent_notes"]
    out.append(f"  In Praetorium's list: {notes['empty_rows_skipped']} empty rows skipped, "
               f"{notes['repeats_merged']} repeats merged")
    for name in notes["unread"]:
        out.append(f"  Couldn't read: {name}")
    hw = result["hardware"]
    out += ["", "Hardware",
            f"  CPU busy      {_busy(hw['cpu_pct'])}",
            f"  RAM used      {_busy(hw['ram_used_mb'], 'GB', 1024)}"
            + (f" (of {hw['ram_total_mb'] / 1024:.1f} GB)" if hw["ram_total_mb"] else ""),
            f"  GPU busy      {_busy(hw['gpu_pct'])}",
            f"  VRAM used     {_busy(hw['vram_used_mb'], 'GB', 1024)}"]
    for number_, stat in hw["disk_busy_pct"].items():
        out.append(f"  Drive {number_} busy  {_busy(stat)}")
    if not hw["disk_busy_pct"]:
        out.append("  Drives busy   not recorded")
    out.append("  Hottest")
    for label, value in temperatures(hw):
        out.append(f"    {label:<18}{'not recorded' if value is None else f'{value:g} C'}")
    t = result["traffic"]
    out += ["", "Traffic"]
    if not t:
        out.append("  not recorded")
    else:
        out.append(f"  {t['requests']} requests, {t['cancelled']} cancelled, {t['failed']} failed")
        out += [f"    {name}: {count}" for name, count in t["programs"].items()]
    return "\n".join(out)


def run_build(log_dir=LOG_DIR):
    began = time.time()
    added = build(log_dir)[1]
    path = os.path.join(log_dir, STORE)
    size = os.path.getsize(path) if os.path.exists(path) else 0
    print(f"{len(added)} days added up in {time.time() - began:.1f} s; {path}: {size:,} bytes")
    return 0


def run_last(count, log_dir=LOG_DIR):
    seen = {}
    stored, _ = build(log_dir, today_too=True, on_day=seen.__setitem__)
    print(describe_range({**stored, **seen}, dt.date.today(), count))
    return 0


def main(argv):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    if argv == ["--build"]:
        return run_build()
    if argv[:1] == ["--last"] and argv[1:] in (["7"], ["30"]):
        return run_last(int(argv[1]))
    try:
        day = dt.date.fromisoformat(argv[0])
    except (IndexError, ValueError):
        print("Use:  python -m hub.history YYYY-MM-DD,  --build,  --last 7  or  --last 30")
        return 2
    print(describe(add_up(day)))
    return 0


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.exit(main(sys.argv[1:]))
