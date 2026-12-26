"""Linux: Ollama's log when it runs as a service: the system journal, followed with journalctl (read-only). It may be read
by members of the group adm, which the first user of an Ubuntu computer is.

Follower has read() of traffic.Follower. Lines are only handed on: nothing of them is kept or written here.
"""
import collections
import glob
import re
import shutil
import subprocess
import threading
import time

UNIT = "ollama.service"
FOLDERS = ("/etc/systemd/system", "/run/systemd/system", "/usr/local/lib/systemd/system", "/usr/lib/systemd/system")
COMMAND = ("journalctl", "-u", UNIT, "-o", "cat", "--no-pager", "-q")
HISTORY = 3000  # lines read at the start, to learn which model was loaded last
LOOK_EVERY = 15.0  # seconds between looks for the service, or for a reader that ended
RESTARTED = re.compile(r"(Started|Stopped) " + re.escape(UNIT))  # systemd's own lines in between
NO_RIGHT = ("Ollama logs to the system journal, which this account may not read, so its requests are missing here. "
            "Members of the group adm may.")


def service_there():
    return any(glob.glob(f"{folder}/{UNIT}") for folder in FOLDERS) and shutil.which(COMMAND[0]) is not None


class Follower:
    def __init__(self, there=service_there, command=COMMAND, clock=time.monotonic):
        self.there, self.command, self.clock = there, command, clock
        self.problem = None  # why nothing can be read, for the tab
        self.lines = collections.deque()
        self._process = None
        self._due = 0.0
        self._first = True

    def read(self):
        """(lines from before the service was last restarted, those since, True if it was restarted)."""
        if (self._process is None or self._process.poll() is not None) and self.clock() >= self._due:
            self._due = self.clock() + LOOK_EVERY
            if self.there():
                self._follow()
        lines = []
        while self.lines:
            lines.append(self.lines.popleft())
        cut = max((i for i, line in enumerate(lines) if RESTARTED.match(line)), default=None)
        return ([], lines, False) if cut is None else (lines[:cut], lines[cut + 1:], True)

    def _follow(self):
        """The latest lines at once, then the new ones as they come, on a thread."""
        start = str(HISTORY) if self._first else "0"
        if self._first:
            try:
                done = subprocess.run([*self.command, "-n", start], capture_output=True, text=True, errors="replace", timeout=20)
            except (OSError, subprocess.SubprocessError):
                return
            self._first = False
            self.lines.extend(done.stdout.splitlines())
            # -q keeps quiet about a missing right, so it is asked for by name
            self.problem = None if done.stdout else self._may_not()
        try:
            self._process = subprocess.Popen([*self.command, "-n", "0", "-f"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL, text=True, errors="replace")
        except OSError:
            return
        threading.Thread(target=self._take, args=(self._process,), daemon=True).start()

    def _may_not(self):
        try:
            said = subprocess.run([c for c in self.command if c != "-q"] + ["-n", "1"], capture_output=True, text=True,
                                  errors="replace", timeout=20).stderr
        except (OSError, subprocess.SubprocessError):
            return None
        return NO_RIGHT if "not seeing messages" in said or "ermission" in said else None

    def _take(self, process):
        with process.stdout:
            for line in process.stdout:
                self.problem = None
                self.lines.append(line.rstrip("\n"))
        process.wait()

    def stop(self):
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()
