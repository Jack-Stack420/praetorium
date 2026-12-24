"""Only one Hub per data folder (from the source: per project folder): a second launch brings the first one forward and exits."""
import ctypes
import threading
import time
import zlib

import win32api
import win32con
import win32event
import win32gui
import win32process
import winerror

from .where import HOME

_KEY = f"{zlib.crc32(HOME.lower().encode()):08x}"
MUTEX_NAME = f"Praetorium-{_KEY}"
TRAY_CLASS = f"PraetoriumTray-{_KEY}"  # the running Hub's hidden tray window
WM_SHOW_HUB = win32con.WM_APP + 2
RETRY_SECS = 3.0  # how often a Hub running without the mutex tries to take it
_late = None  # the mutex, if it was only got after claim() gave up


def acquire():
    """A handle to keep while running, or None if a Hub is already running."""
    handle = win32event.CreateMutex(None, False, MUTEX_NAME)
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        win32api.CloseHandle(handle)
        return None
    return handle


def running():
    """True if a Hub is running."""
    handle = acquire()
    if handle is None:
        return True
    win32api.CloseHandle(handle)
    return False


def claim(wait=10.0):
    """(handle, True) to run as the Hub, or (None, False) if a running Hub was shown instead.

    A Hub that is starting or closing may hold the mutex without a tray window yet, so this keeps
    trying both. If neither works within `wait` seconds, run anyway, without the mutex (a hung Hub
    must not stop a new one), and keep trying for it in the background, so that a later launch
    can't open a second Hub.
    """
    end = time.time() + wait
    while True:
        handle = acquire()
        if handle is not None:
            return handle, True
        if show_running_hub(wait=0):
            return None, False
        if time.time() > end:
            threading.Thread(target=_keep_trying, daemon=True).start()
            return None, True
        time.sleep(0.1)


def _keep_trying():
    """Take the mutex once its holder lets go, and keep it until the process ends."""
    global _late
    while _late is None:
        time.sleep(RETRY_SECS)
        _late = acquire()


def show_running_hub(wait=5.0):
    """Ask the running Hub to show its window. False if it could not be reached."""
    end = time.time() + wait
    while True:
        try:
            hwnd = win32gui.FindWindow(TRAY_CLASS, None)
        except win32gui.error:
            hwnd = 0
        pid = win32process.GetWindowThreadProcessId(hwnd)[1] if hwnd else None
        if pid:
            ctypes.windll.user32.AllowSetForegroundWindow(pid)  # we have the focus; hand it over
            win32gui.PostMessage(hwnd, WM_SHOW_HUB, 0, 0)
            return True
        if time.time() > end:  # it may still be starting up
            return False
        time.sleep(0.2)
