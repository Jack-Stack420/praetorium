"""Which system this is, for the few places where Windows and Linux differ. No Tk; imports nothing of ours."""
import re
import sys

LINUX = sys.platform.startswith("linux")
NAME = "Linux" if LINUX else "Windows"


def say(windows, linux):
    """The wording for the system Praetorium runs on."""
    return linux if LINUX else windows


def read(path, default=""):
    """A small text file of /sys or /proc, stripped; `default` if it can't be read. Never writes."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except (OSError, ValueError):
        return default


def number(path, scale=1):
    """The whole number in a file of /sys or /proc divided by `scale`, or None."""
    try:
        value = int(read(path))
    except ValueError:
        return None
    return value / scale if scale != 1 else value


def by_number(name):
    """Sort key that puts temp2 before temp10."""
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", name)]
