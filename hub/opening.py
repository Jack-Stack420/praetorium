"""The "Open ..." buttons. Each returns "" or what to tell the user.

Files open in Notepad, never in whatever .csv belongs to: Excel locks a file it has open, and the
Hub could then not write its own log.
"""
import os
import subprocess


def folder(path):
    if not os.path.isdir(path):
        return f"There is no folder {path} yet."
    try:
        os.startfile(path)
    except OSError as e:
        return f"Could not open {path} ({type(e).__name__})."
    return ""


def file(path):
    if not path or not os.path.isfile(path):
        return f"There is no file {path} yet." if path else "There is no log file for this yet."
    try:
        subprocess.Popen(["notepad.exe", os.path.abspath(path)])
    except OSError as e:
        return f"Could not open {path} ({type(e).__name__})."
    return ""
