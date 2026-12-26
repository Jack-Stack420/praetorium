"""Deletes old raw logs, so logs\\ doesn't grow forever (about 45 MB a day). No Tk.

    python -m hub.cleanup            lists what would be deleted, and what is kept and why (deletes nothing)
    python -m hub.cleanup --delete   deletes that list, and from then on Praetorium does it by itself

The Settings page's "Clean up old logs…" button does the same: question() is what it asks, clean() what its Delete does.

Only files directly in logs\\ whose names are the Hub's daily CSVs (hub-memory/gpu/hardware/sensors/
requests-DATE.csv) or llama-server run logs (server-<profile>-DATE-TIME.log), dated more than
`log_keep_days` days ago (14 keeps today and the 13 days before it). Never today's or yesterday's, never a link or folder, never anything else
(hub-history.json, hub-agent-runs.csv, disk-sleep CSVs stay). A day's files go only once History
has stored that day, added up after it ended; the History page keeps showing it from there.

Deleting is for good (not the Recycle Bin): the user's choice. Praetorium does it at most once a day,
on a background thread, and only once `log_cleanup_ok` is true in hub-settings.json, which only
`--delete` and the button set.
"""
import datetime as dt
import os
import re
import stat
import sys
import threading
import time

from . import history, settings
from .drivehealth import FILE as DRIVE_HEALTH
from .profiles import LOG_DIR
from .system import say

CSV_NAME = history.RAW_NAME  # hub-<kind>-YYYY-MM-DD.csv
SERVER_NAME = re.compile(r"server-.+-(\d{8})-\d{6}\.log")
FIRST_AFTER = 120.0  # seconds after the Hub starts
EVERY = 6 * 3600.0  # then looked at this often (it acts once a day at most)


# kept for good, whatever a later name rule says: History's days and the drive health memory
NEVER = {history.STORE.lower(), DRIVE_HEALTH.lower()}


def file_day(name):
    """The date a log file belongs to, or None if the name isn't one cleanup may touch."""
    if name.lower() in NEVER:
        return None
    m = CSV_NAME.fullmatch(name)
    text = m[2] if m else None
    if text is None:
        m = SERVER_NAME.fullmatch(name)
        if m:
            text = f"{m[1][:4]}-{m[1][4:6]}-{m[1][6:]}"
    if text is None:
        return None
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        return None


def stored_days(log_dir):
    """The days History holds, added up after they ended (so nothing more can be added to them)."""
    done = set()
    for date, summary in history.load(log_dir).items():
        try:
            day = dt.date.fromisoformat(date)
        except ValueError:
            continue
        if isinstance(summary, dict) and (summary.get("built") or 0) >= history.day_bounds(day)[1]:
            done.add(day)
    return done


def plan(log_dir=LOG_DIR, keep_days=14, today=None):
    """(to delete, kept) as lists of (name, size in bytes, why kept or ""), oldest first. Only looks."""
    today = today or dt.date.today()
    cutoff = today - dt.timedelta(days=max(2, keep_days) - 1)  # 14: today and the 13 days before it stay
    stored = stored_days(log_dir)
    delete, kept = [], []
    try:
        names = sorted(os.listdir(log_dir))
    except OSError:
        return [], []
    for name in names:
        day = file_day(name)
        if day is None or day >= cutoff:
            continue
        path = os.path.join(log_dir, name)
        try:
            info = os.lstat(path)
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode) or (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            continue  # a folder or a link: never followed, never deleted
        if day not in stored:
            kept.append((name, info.st_size, "History hasn't stored this day yet (open the History tab)"))
        else:
            delete.append((name, info.st_size, ""))
    order = lambda row: (file_day(row[0]), row[0])  # noqa: E731
    return sorted(delete, key=order), sorted(kept, key=order)


def delete(log_dir, names):
    """Delete these files from log_dir (checked again first). (deleted count, bytes freed, problems)."""
    root = os.path.realpath(log_dir)
    count = freed = 0
    problems = []
    for name in names:
        if os.path.basename(name) != name or file_day(name) is None:
            problems.append(f"{name}: not a log name")
            continue
        path = os.path.join(root, name)
        try:
            info = os.lstat(path)
            if not stat.S_ISREG(info.st_mode) or os.path.dirname(os.path.realpath(path)) != root:
                problems.append(f"{name}: not a plain file in the logs folder")
                continue
            os.remove(path)
        except FileNotFoundError:
            continue
        except OSError as e:  # e.g. open in another program
            problems.append(f"{name}: {type(e).__name__}")
            continue
        count += 1
        freed += info.st_size
    return count, freed, problems


def run_once(log_dir=LOG_DIR, values=None, today=None):
    """What Praetorium does by itself: nothing unless the first clean-up was confirmed."""
    values = values or settings.load()
    if not values.get("log_cleanup_ok"):
        return None
    to_delete, _ = plan(log_dir, values["log_keep_days"], today)
    return delete(log_dir, [name for name, _, _ in to_delete])


class Cleaner:
    """run_once() on a background thread: FIRST_AFTER seconds after start(), then once a day."""

    def __init__(self, log_dir=LOG_DIR, settings_source=None, clock=time.time):
        self.log_dir, self.clock = log_dir, clock
        self.settings_source = settings_source or settings.load
        self.last = None  # (date, result) of the last run
        self._done_for = None
        self._quit = threading.Event()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._quit.set()

    def _run(self):
        wait = FIRST_AFTER
        while not self._quit.wait(wait):
            wait = EVERY
            today = dt.date.fromtimestamp(self.clock())
            if self._done_for == today:
                continue
            try:
                result = run_once(self.log_dir, self.settings_source(), today)
            except Exception as e:  # never stops the Hub
                result = (0, 0, [f"{type(e).__name__}: {e}"])
            self._done_for = today
            self.last = (today.isoformat(), result)


def _mb(size):
    return f"{size / 1e6:,.1f} MB"


TITLE = "Clean up old logs"


def _files(count):
    return "1 file" if count == 1 else f"{count:,} files"


def _day(name):
    day = file_day(name)
    return f"{day:%b} {day.day}, {day.year}"


def question(to_delete, kept, keep_days, allowed):
    """What the Settings button says: ("delete" | "allow" | "nothing", text). "delete" and "allow" are questions."""
    keep = f"The last {max(2, keep_days)} days stay"
    later = ("Praetorium already does this by itself, at most once a day." if allowed else
             "From then on Praetorium does this by itself, at most once a day.")
    left = (f"\n\n{_files(len(kept))} ({_mb(sum(s for _, s, _ in kept))}) of older logs stay too, because History hasn't "
            "added up their days yet. Opening the History tab does that.") if kept else ""
    if to_delete:
        first, last = _day(to_delete[0][0]), _day(to_delete[-1][0])
        when = f"from {first}" if first == last else f"from {first} to {last}"
        return "delete", (f"Delete {_files(len(to_delete))} of old logs, {when}? This frees "
                          f"{_mb(sum(s for _, s, _ in to_delete))}.\n\nThey are deleted for good, not moved to the {say('Recycle Bin', 'trash')}. "
                          f"{keep}, and the History tab keeps its summary of every deleted day.{left}\n\n{later}")
    if allowed:
        return "nothing", f"There are no old logs to delete now. {keep}. {later}{left}"
    return "allow", (f"There are no old logs to delete now. {keep}.{left}\n\nLet Praetorium delete older logs by itself from now "
                     "on, at most once a day? They are deleted for good, and the History tab keeps its summary of each day.")


def clean(log_dir, to_delete, allow):
    """The button's Delete: exactly the files that were asked about, then allow() so it goes on by itself.
    (True if all went well, what to say)."""
    count, freed, problems = delete(log_dir, [name for name, _, _ in to_delete])
    said = [f"Deleted {_files(count)}, {_mb(freed)} freed."] if to_delete else []
    if problems:
        said.append(f"{_files(len(problems))} couldn't be deleted (in use?).")
    try:
        allow()
    except (OSError, ValueError) as e:
        return False, " ".join(said + [f"The choice couldn't be saved ({type(e).__name__}), so it won't happen by itself."])
    return not problems, " ".join(said + ["Praetorium cleans up old logs by itself from now on."])


def main(argv):
    values = settings.load()
    keep = values["log_keep_days"]
    to_delete, kept = plan(LOG_DIR, keep)
    print(f"Logs folder: {LOG_DIR}")
    print(f"Keeping the last {keep} days of raw logs (log_keep_days in hub-settings.json).\n")
    width = max([len(n) for n, _, _ in to_delete + kept] + [20]) + 2
    if to_delete:
        print(f"Would delete {len(to_delete)} files, {_mb(sum(s for _, s, _ in to_delete))}:")
        for name, size, _ in to_delete:
            print(f"  {name:{width}s} {_mb(size):>10s}")
    else:
        print("Nothing to delete.")
    if kept:
        print(f"\nOld enough, but kept ({len(kept)} files):")
        for name, size, why in kept:
            print(f"  {name:{width}s} {_mb(size):>10s}  {why}")
    if "--delete" not in argv:
        print("\nNothing was deleted. Run with --delete to delete the list above for good"
              " and let Praetorium do it by itself from then on.")
        return 0
    count, freed, problems = delete(LOG_DIR, [name for name, _, _ in to_delete])
    print(f"\nDeleted {count} files, {_mb(freed)} freed.")
    for p in problems:
        print("  not deleted:", p)
    if not values.get("log_cleanup_ok"):
        settings.save({"log_cleanup_ok": True})
        print("Praetorium will now do this by itself, at most once a day (seen after its next start).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
