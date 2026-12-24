"""The "Set up…" button beside the Sensors switch: asks, then opens tools\\get-sensors.ps1 in a window of its own (no Tk).

That script installs what is missing from its makers and asks Windows for admin rights itself. Praetorium never
runs as administrator, and nothing is installed without the button and the Yes.
"""
import os
import subprocess

from .where import ROOT

SCRIPT = os.path.join(ROOT, "tools", "get-sensors.ps1")
POWERSHELL = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0",
                          "powershell.exe")
TITLE = "Set up temperatures and fans"
QUESTION = ("Windows needs a driver before temperatures, fans and drive health can be read. Set it up now?\n\n"
            "This installs two free programs from their makers if they are missing (LibreHardwareMonitor and the "
            "PawnIO driver), and Praetorium's small sensor reader. The reader only reads: it never changes fans, "
            "clocks or power.\n\n"
            "A window shows each step, and Windows asks for permission once or twice.")


def command():
    return [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", SCRIPT]


def start():
    """The running setup (a Popen whose exit code is 0 once the reader is installed). OSError if it can't start."""
    if not os.path.isfile(SCRIPT):
        raise FileNotFoundError(f"{SCRIPT} is missing. Extract the whole Praetorium zip again.")
    return subprocess.Popen(command(), creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
