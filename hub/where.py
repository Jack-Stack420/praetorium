"""Where Praetorium runs from and where it keeps its files. Started with Python, everything is in the project
folder, as always. As the packaged Praetorium.exe (tools\\build-exe.py):

    CODE  _internal\\          the packed program and its icons
    ROOT  the folder of Praetorium.exe, with tools\\ in it
    HOME  %LOCALAPPDATA%\\Praetorium, the same for every version: settings, profiles, logs, the chat window's
          browser profile. (HOME\\data if other things are in HOME, such as the program itself; data\\ beside
          Praetorium.exe if %LOCALAPPDATA% can't be written to.)
    DATA  the folder really used: HOME, but for a session whose older data couldn't be brought there yet

Up to 0.9.0 it was data\\ beside Praetorium.exe. hub.py lets olddata.py bring that over before it loads anything
else, as other modules take their paths from DATA when they are loaded.
"""
import os
import sys
import tempfile

FROZEN = bool(getattr(sys, "frozen", False))
CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORD = "brought-over.json"  # olddata.py's own file in HOME
OURS = {"hub-settings.json", "profiles.json", "logs", RECORD}  # any of these: it is a data folder


def writable(folder):
    """True if files can be made in `folder` (made if missing). Trying is the only sure way on Windows."""
    try:
        os.makedirs(folder, exist_ok=True)
        with tempfile.TemporaryFile(dir=folder):
            return True
    except OSError:
        return False


def home_folder(root, local_appdata, can_write=writable):
    """The packaged program's data folder. It isn't made here: olddata.py must see whether it is there."""
    if not local_appdata or not can_write(local_appdata):
        return os.path.join(root, "data")
    home = os.path.join(local_appdata, "Praetorium")
    names = {n.lower() for n in os.listdir(home)} if os.path.isdir(home) else set()
    return home if not names or names & OURS else os.path.join(home, "data")


if FROZEN:
    ROOT = os.path.dirname(os.path.abspath(sys.executable))
    HOME = DATA = home_folder(ROOT, os.environ.get("LOCALAPPDATA"))
else:
    ROOT = HOME = DATA = CODE


def use(folder):
    """Keep the files in `folder` (made if missing). Only before the modules that take paths from DATA are loaded."""
    global DATA
    os.makedirs(folder, exist_ok=True)
    DATA = folder


def let_go_of_dlls():
    """PyInstaller's starter makes Windows look for DLLs in _internal first, and programs started from here
    would inherit that: llama-server could load our runtime files instead of its own. Undo it."""
    if FROZEN:
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
