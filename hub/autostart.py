"""Linux: start in the tray at sign-in, with a file in ~/.config/autostart. Has startup_on() and set_startup() of
shortcut.py (Windows). Off unless switched on in Settings."""
import os
import re
import sys

from .where import FROZEN, INSTALLED, LAUNCHER, ROOT

NAME = "praetorium.desktop"


def folder():
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "autostart")


def program(*words):
    """What starts this very Praetorium, with these words after it."""
    if INSTALLED:
        return [LAUNCHER, *words]
    return [os.path.abspath(sys.executable), *([] if FROZEN else [os.path.join(ROOT, "hub.py")]), *words]


def _exec(command):
    """The command as a desktop file writes it."""
    def quoted(word):
        word = re.sub(r'([\\"`$])', r"\\\1", word)
        return f'"{word}"'.replace("\\", "\\\\").replace("%", "%%")  # the file's own escapes are on top of the quotes'
    return " ".join(map(quoted, command))


def _values(path):
    try:
        with open(path, encoding="utf-8") as f:
            return dict(line.rstrip("\n").split("=", 1) for line in f if "=" in line)
    except (OSError, UnicodeDecodeError):
        return {}


def startup_on(startup=None):
    """True if the desktop starts this very Praetorium at sign-in (its own tools can switch a file off, too)."""
    found = _values(os.path.join(startup or folder(), NAME))
    return (found.get("Exec") == _exec(program("--tray")) and found.get("Hidden", "").lower() != "true"
            and found.get("X-GNOME-Autostart-enabled", "").lower() != "false")


def _write(path, text):
    with open(path + ".new", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + ".new", path)


def _start_lines():
    """TryExec: the desktop skips the file, without a word, once the program is uninstalled."""
    return (f"TryExec={LAUNCHER}\n" if INSTALLED else "") + f"Exec={_exec(program('--tray'))}\n"


def take_over(startup=None):
    """A file that starts another copy starts this one from now on; whether it is switched on stays as it is. True if changed."""
    path = os.path.join(startup or folder(), NAME)
    if _values(path).get("Exec") in (None, _exec(program("--tray"))):
        return False
    with open(path, encoding="utf-8") as f:
        lines = [line if line.endswith("\n") else line + "\n" for line in f if not line.startswith("TryExec=")]
    _write(path, "".join(_start_lines() if line.startswith("Exec=") else line for line in lines))
    return True


def set_startup(on, startup=None):
    """Start in the tray at sign-in, or no more. Another Praetorium's file is replaced, never just removed."""
    startup = startup or folder()
    path = os.path.join(startup, NAME)
    if on:
        os.makedirs(startup, exist_ok=True)
        text = ("[Desktop Entry]\nType=Application\nName=Praetorium\nComment=Local AI models and this computer's hardware\n"
                f"{_start_lines()}Terminal=false\nX-GNOME-Autostart-enabled=true\n")
        _write(path, text)
    elif startup_on(startup):
        os.remove(path)
