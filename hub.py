#!/usr/bin/env python3
"""Praetorium entry point.  Run:  python hub.py
--selftest   open and auto-close
--shortcut   put a "Praetorium" shortcut on the desktop (and replace the one in Startup)
--tray       start in the notification area, with no window (the Startup shortcut uses it)
--mini       Linux: the open Praetorium shows or hides its mini panel (the desktop's shortcut uses it)
--forget     Linux, the installed one: no start at login and no key any more (the package's removal uses it)

The packaged Praetorium.exe (tools\\build-exe.py) takes the same words, and as it has no `python -m`:
--cleanup [--delete], --history DATE | --last 7, --library   what hub.cleanup, hub.history and hub.library print
--graphics   what AMD's driver and Windows say about the graphics chips (hub.amdwin), for a report about wrong readings
Add  | Out-Host  in PowerShell to see what it prints. Its --selftest also checks that the package is complete.
"""
import sys


def main(argv):
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    from hub.system import LINUX
    if LINUX and "--mini" in argv:  # quick: it is a key press
        from hub import single
        return single.ask_for_mini()
    if LINUX and "--forget" in argv:
        from hub import installed
        return installed.forget()
    from hub import bringover
    if not bringover.settle(argv):  # before anything else is loaded: it sets where the data is
        return 0
    words = [a for a in argv if a not in ("--cleanup", "--history", "--library")]
    if "--shortcut" in argv:
        from hub import shortcut
        print("Created", shortcut.create())
    elif "--cleanup" in argv:
        from hub import cleanup
        return cleanup.main(words)
    elif "--history" in argv:
        from hub import history
        return history.main(words)
    elif "--library" in argv:
        from hub import library
        print(library.listing(library.scan()))
    elif "--graphics" in argv and not LINUX:
        from hub import amdwin
        print(amdwin.report())
    else:
        from hub.app import run
        return run(selftest="--selftest" in argv, hidden="--tray" in argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
