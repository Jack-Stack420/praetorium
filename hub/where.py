"""Where Praetorium runs from and where it keeps its files. Started with Python, everything is in the project
folder, as always. As the packaged Praetorium.exe (tools\\build-exe.py):

    CODE  _internal\\          the packed program and its icons
    ROOT  the folder of Praetorium.exe, with tools\\ in it
    DATA  data\\ beside Praetorium.exe: settings, profiles, logs, the chat window's browser profile.
          If that folder can't be written to (under C:\\Program Files, say): %LOCALAPPDATA%\\Praetorium
"""
import os
import sys
import tempfile

FROZEN = bool(getattr(sys, "frozen", False))
CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def writable(folder):
    """True if files can be made in `folder` (made if missing). Trying is the only sure way on Windows."""
    try:
        os.makedirs(folder, exist_ok=True)
        with tempfile.TemporaryFile(dir=folder):
            return True
    except OSError:
        return False


def data_folder(root, local_appdata, can_write=writable):
    """The packaged program's data folder."""
    beside = os.path.join(root, "data")
    if can_write(beside) or not local_appdata:
        return beside
    return os.path.join(local_appdata, "Praetorium")


if FROZEN:
    ROOT = os.path.dirname(os.path.abspath(sys.executable))
    DATA = data_folder(ROOT, os.environ.get("LOCALAPPDATA"))
    os.makedirs(DATA, exist_ok=True)
else:
    ROOT = DATA = CODE


def let_go_of_dlls():
    """PyInstaller's starter makes Windows look for DLLs in _internal first, and programs started from here
    would inherit that: llama-server could load our runtime files instead of its own. Undo it."""
    if FROZEN:
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
