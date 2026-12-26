"""The "Open ..." buttons. Each returns "" or what to tell the user.

Files open in Notepad (Linux: the desktop's text editor), never in whatever .csv belongs to: Excel locks a file it has open, and the
Hub could then not write its own log.
"""
import os
import shutil
import subprocess

from .system import LINUX

EDITORS = ("gnome-text-editor", "gedit", "kate", "mousepad", "xed", "xdg-open")  # Linux: the first there is


def folder(path):
    if not os.path.isdir(path):
        return f"There is no folder {path} yet."
    try:
        if LINUX:
            subprocess.Popen(["xdg-open", path], start_new_session=True)
        else:
            os.startfile(path)
    except OSError as e:
        return f"Could not open {path} ({type(e).__name__})."
    return ""


def file(path):
    if not path or not os.path.isfile(path):
        return f"There is no file {path} yet." if path else "There is no log file for this yet."
    try:
        program = next(filter(shutil.which, EDITORS), EDITORS[-1]) if LINUX else "notepad.exe"
        subprocess.Popen([program, os.path.abspath(path)], start_new_session=True)
    except OSError as e:
        return f"Could not open {path} ({type(e).__name__})."
    return ""
