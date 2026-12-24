"""One file a day for a log of readings: logs\\hub-NAME-DATE.csv, with the header on a new file. Used for the
memory, GPU, hardware and sensor logs, whose owners offer a row a second. All of them are written while a model
is running (`detailed`, set by core.py); otherwise one every SPARSE seconds, and at once:

  * the first row after a model started or stopped, and the first of a day;
  * a new high of the day in one of the `highs` columns, so History's highest values stay exact.

The row before such a one is written too, so the time between two rows is never counted for a reading that only
began at its end: History weighs each row by that time (history.stands_for). Charts and alerts don't use the logs.
Nothing is caught here but at the end: an OSError (the file open in Excel, say) goes to the log's owner, and the
next row tries again.
"""
import csv
import datetime as dt
import os

SPARSE = 10.0  # seconds between rows while no model is running
NEAR = 2.5  # rows closer than this follow each other


def highest(text):
    """The highest number in a field: "41.5", or "name:value;name:value". None without one."""
    best = None
    for item in str(text).split(";"):
        try:
            value = float(item.rpartition(":")[2])
        except ValueError:
            continue
        if value == value and (best is None or value > best):
            best = value
    return best


class DailyCsv:
    """`flush_every`: rows between flushes. `highs`: {column: by how much a new high must beat the last
    one written to be written at once}. `upgrade(path)` is for the memory log, whose header has
    gained a column: it is called before a file that is already there is appended to, and that log
    also names its file before it is open, gives no header to a file already there (even an empty
    one), and keeps the old day until the new day's file is open."""

    def __init__(self, log_dir, name, columns, flush_every=5, upgrade=None, highs=None):
        self.log_dir, self.name, self.columns = log_dir, name, columns
        self.flush_every, self.upgrade = flush_every, upgrade
        self.detailed = lambda: True  # asked at each row: is every one wanted?
        self.path = ""  # of the day's file, once there is one
        self.rows = 0  # written since the start
        self.day, self.file, self._writer = None, None, None
        self._highs = [(columns.index(c), step) for c, step in (highs or {}).items()]
        self._best = {}  # position of the column -> the day's highest value written
        self._last = self._was_detailed = None  # the time of the last row written, and detailed() then
        self._held = None  # (time, values) of the newest row left out

    def write(self, t, row):
        """Take row() for the time `t`: into the file of its day, or not (see above)."""
        day, detailed, values = dt.date.fromtimestamp(t).isoformat(), bool(self.detailed()), row()
        at_once = detailed or detailed != self._was_detailed or day != self.day or self._is_high(values)
        if not at_once and 0 <= t - self._last < SPARSE - 0.5:  # (the times are rounded)
            self._held = t, values
            return
        held, self._held = self._held, None
        if held and self.file and (at_once or t - held[0] > NEAR):  # the PC slept, say: how long it ran until then
            self._add(*held)
        if day != self.day:
            self._open(day)
        self._add(t, values)
        self._was_detailed = detailed
        if not detailed or self.rows % self.flush_every == 0:
            self.file.flush()

    def _is_high(self, values):
        for i, step in self._highs:
            value = highest(values[i])
            if value is not None and (i not in self._best or value > self._best[i] + step):
                return True
        return False

    def _add(self, t, values):
        self._writer.writerow(values)
        self.rows += 1
        self._last = t
        for i, _ in self._highs:
            value = highest(values[i])
            if value is not None:
                self._best[i] = max(value, self._best.get(i, value))

    def _open(self, day):
        if self.file:
            self.file.close()
            if not self.upgrade:
                self.file = self.day = None
        os.makedirs(self.log_dir, exist_ok=True)
        path = os.path.join(self.log_dir, f"hub-{self.name}-{day}.csv")
        new = not os.path.exists(path)
        if self.upgrade:
            self.path = path
            if not new:
                self.upgrade(path)
        else:
            new = new or not os.path.getsize(path)
        self.file = open(path, "a", newline="", encoding="utf-8")
        self._writer = csv.writer(self.file)
        if new:
            self._writer.writerow(self.columns)
        self.day, self.path = day, path
        self._best = {}

    def close(self):
        """As the owner's thread ends: with the newest reading, so the log reaches to the end."""
        if self.file:
            try:
                if self._held and not self.file.closed:
                    self._add(*self._held)
                    self._held = None
            finally:
                self.file.close()
