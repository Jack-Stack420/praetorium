"""Notification-area (tray) icon, using pywin32.

It runs on its own thread with its own message loop, because Windows callbacks must not call
into Tk directly. The window talks to it with set_state() and notify(), and reads what the
user clicked from `actions`:
    ("toggle",) ("open",) ("open", place) ("start", profile_id) ("stop",) ("chat",) ("quit",)
    ("mini",) ("mini_through",)
("open", place) comes from a click on a notification: `place` is what notify() was given.

set_temps() adds two more icons, the CPU and GPU temperatures (trayicons.py); None removes them.
"""
import queue
import threading

import win32api
import win32con
import win32gui

from . import trayicons
from .icon import ICON, ICON_RUNNING
from .instance import TRAY_CLASS, WM_SHOW_HUB

WM_TRAY = win32con.WM_APP + 1
WM_BALLOON_CLICK = 0x0405  # NIN_BALLOONUSERCLICK
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 1, 2, 4, 0x10
NIIF_INFO, NIIF_WARNING = 1, 2
TEMP_IDS = {"cpu": 1, "gpu": 2}  # the main icon is 0


class Tray:
    def __init__(self):
        self.actions = queue.Queue()
        self.hwnd = None
        self.alive = False  # False: there is no icon, so the window must never hide
        self._state = {"status": "Nothing running", "running": False, "profiles": [],
                       "can_stop": False, "can_chat": False}
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._double = False
        self._place = None  # where a click on the last notification leads
        self._temps = {}  # part -> (text, hot, tip) shown, or wanted before the icon is up
        self._temp_icons = {}  # part -> HICON
        self._thread = threading.Thread(target=self._run, daemon=True)

    @property
    def used(self):
        """True once start() has been called: a new Tray is needed for another icon."""
        return self._thread.ident is not None

    # ---- called from the window's thread
    def start(self):
        self._thread.start()
        self._ready.wait(5)
        return self.alive

    def stop(self):
        if self.hwnd:
            try:
                win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            except win32gui.error:
                pass
        self._thread.join(timeout=3)

    def set_state(self, state):
        """state: status, running, profiles [(id, name, can_start, is_running)], can_stop, can_chat,
        and mini (None, or the mini panel's shown, through and hotkey)."""
        with self._lock:
            old, self._state = self._state, dict(state)
        if self.alive and (old["running"], old["status"]) != (state["running"], state["status"]):
            self._icon(NIM_MODIFY)

    def notify(self, title, text, warning=False, place=None):
        """A Windows notification. A click on it opens the window, at `place` if given."""
        if not self.alive:
            return
        self._place = place
        data = (self.hwnd, 0, NIF_INFO, WM_TRAY, 0, "", text[:255], 10000, title[:63],
                NIIF_WARNING if warning else NIIF_INFO)
        try:
            win32gui.Shell_NotifyIcon(NIM_MODIFY, data)
        except win32gui.error:
            pass

    def set_temps(self, temps):
        """temps: {"cpu": (value or None, hot, tip), "gpu": ...}, or None for no temperature icons.
        An icon is only redrawn when its number or colour changes."""
        with self._lock:
            if temps is None:
                gone = list(self._temps)
                self._temps = {}
                changed = {}
            else:
                gone = []
                changed = {}
                for part, (value, hot, tip) in temps.items():
                    shown = (trayicons.text_for(value), bool(hot), f"Praetorium · {tip}"[:127])
                    if self._temps.get(part) != shown:
                        changed[part] = (shown, part not in self._temps)
                        self._temps[part] = shown
        if not self.alive:
            return  # _run adds them once the icon is up
        for part in gone:
            self._temp_remove(part)
        for part, (shown, new) in changed.items():
            self._temp_icon(part, shown, NIM_ADD if new or part not in self._temp_icons else NIM_MODIFY)

    def _temp_icon(self, part, shown, action):
        text, hot, tip = shown
        try:
            size = win32api.GetSystemMetrics(win32con.SM_CXSMICON)
            handle = trayicons.make_icon(size, text, part, hot)
        except OSError:
            handle = 0
        if not handle:
            return
        data = (self.hwnd, TEMP_IDS[part], NIF_MESSAGE | NIF_ICON | NIF_TIP, WM_TRAY, handle, tip)
        try:
            win32gui.Shell_NotifyIcon(action, data)
        except win32gui.error:
            if action == NIM_MODIFY:  # Explorer lost it: add it again
                try:
                    win32gui.Shell_NotifyIcon(NIM_ADD, data)
                except win32gui.error:
                    pass
        with self._lock:
            old, self._temp_icons[part] = self._temp_icons.get(part), handle
        trayicons.destroy_icon(old)

    def _temp_remove(self, part):
        try:
            win32gui.Shell_NotifyIcon(NIM_DELETE, (self.hwnd, TEMP_IDS[part]))
        except win32gui.error:
            pass
        with self._lock:
            handle = self._temp_icons.pop(part, None)
        trayicons.destroy_icon(handle)

    def _temps_again(self):
        """Add the temperature icons (again): at start, or after Explorer restarted."""
        with self._lock:
            shown = dict(self._temps)
        for part, value in shown.items():
            self._temp_icon(part, value, NIM_ADD)

    # ---- tray thread
    def _run(self):
        try:
            taskbar_created = win32gui.RegisterWindowMessage("TaskbarCreated")  # Explorer restarted
            wc = win32gui.WNDCLASS()
            wc.hInstance = win32api.GetModuleHandle(None)
            wc.lpszClassName = TRAY_CLASS
            wc.lpfnWndProc = {
                WM_TRAY: self._on_tray,
                WM_SHOW_HUB: lambda *a: self.actions.put(("open",)) or 0,
                taskbar_created: lambda *a: (self._icon(NIM_ADD), self._temps_again()) and 0,
                win32con.WM_CLOSE: self._on_close,
                win32con.WM_DESTROY: lambda *a: win32gui.PostQuitMessage(0) or 0,
            }
            atom = win32gui.RegisterClass(wc)
            self.hwnd = win32gui.CreateWindow(atom, TRAY_CLASS, 0, 0, 0, 0, 0, 0, 0, wc.hInstance, None)
            size = win32api.GetSystemMetrics(win32con.SM_CXSMICON)
            self._icons = {running: win32gui.LoadImage(0, path, win32con.IMAGE_ICON, size, size,
                                                       win32con.LR_LOADFROMFILE)
                           for running, path in ((False, ICON), (True, ICON_RUNNING))}
            self.alive = self._icon(NIM_ADD)
            if self.alive:
                self._temps_again()
        except Exception:
            self.alive = False
        self._ready.set()
        if self.hwnd:
            win32gui.PumpMessages()
            win32gui.UnregisterClass(TRAY_CLASS, win32api.GetModuleHandle(None))

    def _icon(self, action):
        with self._lock:
            running, status = self._state["running"], self._state["status"]
        data = (self.hwnd, 0, NIF_MESSAGE | NIF_ICON | NIF_TIP, WM_TRAY, self._icons[running],
                f"Praetorium · {status}"[:127])
        try:
            win32gui.Shell_NotifyIcon(action, data)
            return True
        except win32gui.error:
            return False

    def _on_close(self, hwnd, msg, wparam, lparam):
        try:
            win32gui.Shell_NotifyIcon(NIM_DELETE, (hwnd, 0))
        except win32gui.error:
            pass
        for part in list(self._temp_icons):
            self._temp_remove(part)
        self.alive = False
        win32gui.DestroyWindow(hwnd)
        return 0

    def _on_tray(self, hwnd, msg, wparam, lparam):
        if lparam == win32con.WM_LBUTTONUP:
            if self._double:  # the second release of a double-click must not toggle back
                self._double = False
            else:
                self.actions.put(("toggle",))
        elif lparam == win32con.WM_LBUTTONDBLCLK:
            self._double = True
        elif lparam == win32con.WM_RBUTTONUP:
            self._menu()
        elif lparam == WM_BALLOON_CLICK:
            self.actions.put(("open", self._place) if self._place else ("open",))
        return 0

    def build_menu(self):
        """The right-click menu and what each of its item ids does."""
        with self._lock:
            s = dict(self._state)
        commands = {}

        def add(menu, label, action=None, enabled=True, checked=False):
            flags = win32con.MF_STRING
            if not enabled:
                flags |= win32con.MF_GRAYED
            if checked:
                flags |= win32con.MF_CHECKED
            item = len(commands) + 100
            commands[item] = action
            win32gui.AppendMenu(menu, flags, item, label.replace("&", "&&"))
            return item

        menu = win32gui.CreatePopupMenu()
        default = add(menu, "Open Praetorium", ("open",))
        add(menu, s["status"], enabled=False)
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
        sub = win32gui.CreatePopupMenu()
        for pid, name, can_start, is_running in s["profiles"]:
            add(sub, name, ("start", pid), enabled=can_start, checked=is_running)
        win32gui.AppendMenu(menu, win32con.MF_POPUP | (0 if s["profiles"] else win32con.MF_GRAYED), sub, "Start")
        add(menu, "Stop", ("stop",), enabled=s["can_stop"])
        add(menu, "Open chat", ("chat",), enabled=s["can_chat"])
        mini = s.get("mini")
        if mini is not None:
            win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
            add(menu, "Mini panel" + ("\tCtrl+Alt+M" if mini.get("hotkey") else ""), ("mini",), checked=mini["shown"])
            add(menu, "Mini panel click-through", ("mini_through",), enabled=mini["shown"], checked=mini["through"])
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
        add(menu, "Quit", ("quit",))
        win32gui.SetMenuDefaultItem(menu, default, 0)
        return menu, commands

    def _menu(self):
        menu, commands = self.build_menu()
        try:
            x, y = win32gui.GetCursorPos()
            try:
                win32gui.SetForegroundWindow(self.hwnd)  # so the menu closes when clicking elsewhere
            except win32gui.error:
                pass
            item = win32gui.TrackPopupMenu(menu, win32con.TPM_RETURNCMD | win32con.TPM_NONOTIFY
                                           | win32con.TPM_RIGHTBUTTON, x, y, 0, self.hwnd, None)
            win32gui.PostMessage(self.hwnd, win32con.WM_NULL, 0, 0)
            if item and commands.get(item):
                self.actions.put(commands[item])
        finally:
            win32gui.DestroyMenu(menu)  # also destroys the Start submenu
