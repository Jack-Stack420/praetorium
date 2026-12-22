"""One file a day for a log that gets a row a second: logs\\hub-NAME-DATE.csv, with the header on a
new file. Used for the memory, GPU, hardware and sensor logs. Nothing is caught here: an OSError (the
file open in Excel, say) goes to the log's owner, and the next row tries again.
"""
import csv
import datetime as dt
import os


class DailyCsv:
    """`flush_every`: rows between flushes. `upgrade(path)` is for the memory log, whose header has
    gained a column: it is called before a file that is already there is appended to, and that log
    also names its file before it is open, gives no header to a file already there (even an empty
    one), and keeps the old day until the new day's file is open."""

    def __init__(self, log_dir, name, columns, flush_every=5, upgrade=None):
        self.log_dir, self.name, self.columns = log_dir, name, columns
        self.flush_every, self.upgrade = flush_every, upgrade
        self.path = ""  # of the day's file, once there is one
        self.rows = 0  # written since the start
        self.day, self.file, self._writer = None, None, None

    def write(self, t, row):
        """Add row() to the file of `t`'s day."""
        day = dt.date.fromtimestamp(t).isoformat()
        if day != self.day:
            self._open(day)
        self._writer.writerow(row())
        self.rows += 1
        if self.rows % self.flush_every == 0:
            self.file.flush()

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

    def close(self):
        """As the owner's thread ends."""
        if self.file:
            self.file.close()
