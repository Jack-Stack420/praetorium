#!/usr/bin/env python3
"""Praetorium entry point.  Run:  python hub.py
--selftest   open and auto-close
--shortcut   put a "Praetorium" shortcut on the desktop (and replace the one in Startup)
--tray       start in the notification area, with no window (the Startup shortcut uses it)
"""
import sys

from hub.app import run

if __name__ == "__main__":
    if "--shortcut" in sys.argv:
        from hub import shortcut
        print("Created", shortcut.create())
    else:
        run(selftest="--selftest" in sys.argv, hidden="--tray" in sys.argv)
