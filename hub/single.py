"""Linux: only one Praetorium per data folder. A second launch asks the first to show its window, and ends.
(Windows: instance.py.)"""
import fcntl
import os
import signal
import sys
import time

from .where import HOME, ROOT

FILE = "praetorium.lock"
SHOW, MINI = signal.SIGUSR1, signal.SIGUSR2  # show the window; show or hide the mini panel


def claim(folder=HOME):
    """(the lock, True) to run, or (None, False) if a running one was asked to show itself. Keep the lock: the system
    lets go of it when the program ends, however it ends."""
    os.makedirs(folder, exist_ok=True)
    lock = open(os.path.join(folder, FILE), "a+", encoding="ascii")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        _tell(lock, SHOW)
        lock.close()
        return None, False
    except OSError:  # a folder that knows no locks: better two than none
        return lock, True
    for number in (SHOW, MINI):
        signal.signal(number, signal.SIG_IGN)  # until there is a window; the signal would end the program
    lock.truncate(0)
    lock.write(str(os.getpid()))
    lock.flush()
    return lock, True


def _tell(lock, number):
    """Send the running one a signal. It holds the lock, so the number in the file is its own."""
    lock.seek(0)
    pid = lock.read().strip()
    if not pid.isdigit():
        return False
    try:
        os.kill(int(pid), number)
    except OSError:
        return False
    return True


def ask_for_mini(folder=HOME):
    """`hub.py --mini`, what the desktop's shortcut runs: the open Praetorium shows or hides its mini panel. With none open
    nothing happens. Returns the exit code."""
    try:
        with open(os.path.join(folder, FILE), encoding="ascii") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return 0 if _tell(lock, MINI) else 1
    except OSError:
        pass
    print("Praetorium isn't open.", file=sys.stderr)
    return 1


def _held(folder):
    """The number of the Praetorium that holds the lock, or None."""
    try:
        with open(os.path.join(folder, FILE), encoding="ascii") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                pid = lock.read().strip()
                return int(pid) if pid.isdigit() else None
    except OSError:
        pass
    return None


def other_copy(folder=HOME):
    """(process number, its hub.py) if the open Praetorium was started from another folder than this one, else None."""
    pid = _held(folder)
    try:
        with open(f"/proc/{pid}/cmdline", encoding="utf-8", errors="surrogateescape") as f:
            script = next((a for a in f.read().split("\0") if os.path.basename(a) == "hub.py"), None)
        path = script and os.path.realpath(os.path.join(os.readlink(f"/proc/{pid}/cwd"), script))
    except OSError:
        return None
    return (pid, path) if path and path != os.path.realpath(os.path.join(ROOT, "hub.py")) else None


def end(pid, folder=HOME, secs=15):
    """Ask the open Praetorium `pid` to end, and wait for it. A model it runs keeps running. True once it has ended."""
    if _held(folder) == pid:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return False
    until = time.monotonic() + secs
    while _held(folder) == pid and time.monotonic() < until:
        time.sleep(0.05)
    return _held(folder) != pid


def listen(show, mini=lambda: None, end=None):
    """Call show() when another launch asks for the window, mini() when the shortcut was pressed, end() when it is asked to end
    (signing out, uninstalling, another copy taking its place). Only from the main thread."""
    signal.signal(SHOW, lambda *_: show())
    signal.signal(MINI, lambda *_: mini())
    if end:
        signal.signal(signal.SIGTERM, lambda *_: end())
