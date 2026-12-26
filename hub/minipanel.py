"""The mini panel: a small always-on-top window with the newest readings (rows from minitext.py).

A plain Windows window on its own thread, made per-monitor DPI aware there, so it is sharp and
sized for the display's scaling (125 %, 150 %, ...) while the rest of the Hub stays as it is. It
never takes the focus from a game. Drag it anywhere; right-click for opacity, click-through and
Close. It holds the global hotkey (Ctrl+Alt+M) too. Nothing here reads hardware: the Hub hands it
rows with set_rows(), about once a second while it shows.

Threads: the panel's thread owns the window and every field it draws from. Other threads only post
messages to it (show, set_opacity, set_through, stop) or hand it a copy of the rows or the colours under
`_lock` (set_rows, set_colors); it never calls Tk or the Hub's services. What the user did on it arrives in `actions` (a
queue), read by the Hub's pump:
    ("toggle",) hotkey   ("hide",) Close   ("opacity", percent)   ("through", bool)
    ("moved", x, y) after a drag   ("hotkey_failed", why)
"""
import ctypes
import queue
import threading
from ctypes import wintypes

import win32api
import win32con
import win32gui

from . import looks
from .instance import _KEY

CLASS = f"PraetoriumMini-{_KEY}"
BASE_W, ROW_H, PAD = 172, 20, 9  # at 100 % (96 dpi)
FONT_PX = 13
VALUE_COL = 58  # the right edge of a row's first value, from the panel's right edge
TOPMOST_EVERY = 3000  # ms: other always-on-top windows can push it behind
OPACITIES = (100, 85, 70, 50)
MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
HOTKEY = (MOD_CONTROL | MOD_ALT, ord("M"))
HOTKEY_TEXT = "Ctrl+Alt+M"
WM_SHOW, WM_OPACITY, WM_THROUGH, WM_RESIZE, WM_RESCALE = (win32con.WM_APP + n for n in (11, 12, 13, 14, 15))
WM_DPICHANGED, WM_NCHITTEST, WM_MOUSEACTIVATE = 0x02E0, 0x0084, 0x0021
HTCAPTION, MA_NOACTIVATE = 2, 3
WS_EX_NOACTIVATE, WS_EX_LAYERED, WS_EX_TRANSPARENT = 0x08000000, 0x00080000, 0x00000020
EX_STYLE = win32con.WS_EX_TOPMOST | win32con.WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE
SWP = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE | win32con.SWP_NOOWNERZORDER
PER_MONITOR_V2 = ctypes.c_void_p(-4)

user32 = ctypes.windll.user32
user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.GetDpiForWindow.argtypes = [wintypes.HWND]
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, ctypes.c_uint, ctypes.c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
_class_lock = threading.Lock()
_class_atom = None


def rgb(colour):
    return win32api.RGB(*colour)


def height(rows):
    return 2 * PAD + ROW_H * max(1, len(rows))


def on_a_screen(x, y, w, h):
    """True if the panel's top-left corner and some of it are on a monitor."""
    if x is None or y is None:
        return False
    for px, py in ((x + 8, y + 8), (x + w - 8, y + 8)):
        if win32api.MonitorFromPoint((px, py), win32con.MONITOR_DEFAULTTONULL):
            return True
    return False


def dpi_at(x, y):
    """The display scaling where (x, y) is, as dots per inch (96 = 100 %)."""
    try:
        monitor = win32api.MonitorFromPoint((x, y), win32con.MONITOR_DEFAULTTONEAREST)
        dx, dy = ctypes.c_uint(), ctypes.c_uint()
        if ctypes.windll.shcore.GetDpiForMonitor(ctypes.c_void_p(int(monitor)), 0, ctypes.byref(dx),
                                                 ctypes.byref(dy)) == 0:
            return dx.value or 96
    except (OSError, win32api.error, ValueError):
        pass
    return 96


def default_spot(w):
    """Top right of the main screen's work area (above the taskbar), a little in from the edges."""
    info = win32api.GetMonitorInfo(win32api.MonitorFromPoint((0, 0), win32con.MONITOR_DEFAULTTOPRIMARY))
    left, top, right, _ = info["Work"]
    scale = dpi_at(left, top) / 96
    return right - w - round(16 * scale), top + round(16 * scale)


class MiniPanel:
    def __init__(self, x=None, y=None, opacity=85, through=False, hotkey=HOTKEY, color="Classic"):
        self.actions = queue.Queue()
        self.hwnd = 0
        self.x, self.y = x, y
        self.opacity, self.through = int(opacity), bool(through)
        self.hotkey = hotkey  # (modifiers, key) or None
        self.hotkey_ok = False
        self.visible = False
        self.scale = 1.0
        self.paints = 0  # for tests: how often it was drawn
        self._colors = looks.mini(color)  # of the panel itself; the rows bring their own
        self._rows = []
        self._size_rows = []  # the rows the window was last sized for
        self._font = None
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    # ---- from other threads
    def start(self):
        """True once the window exists (hidden)."""
        self._thread.start()
        self._ready.wait(5)
        return bool(self.hwnd)

    def show(self, on):
        self._post(WM_SHOW, int(bool(on)))

    def set_rows(self, rows):
        rows = [(label, [tuple(piece) for piece in pieces]) for label, pieces in rows]  # its own copy
        with self._lock:
            changed = rows != self._rows
            resize = len(rows) != len(self._size_rows)
            self._rows = rows
        if changed and self.hwnd:
            if resize:
                self._post(WM_RESIZE, 0)  # on its own thread
            try:
                win32gui.InvalidateRect(self.hwnd, None, False)
            except win32gui.error:
                pass

    def set_colors(self, color):
        """The panel's own colours in another colour option."""
        with self._lock:
            self._colors = looks.mini(color)
        if self.hwnd:
            try:
                win32gui.InvalidateRect(self.hwnd, None, False)
            except win32gui.error:
                pass

    def set_opacity(self, percent):
        self._post(WM_OPACITY, int(percent))

    def set_through(self, on):
        self._post(WM_THROUGH, int(bool(on)))

    def stop(self):
        if self.hwnd:
            self._post(win32con.WM_CLOSE, 0)
        if self._thread.ident:
            self._thread.join(timeout=3)

    def _post(self, msg, wparam):
        if self.hwnd:
            try:
                win32gui.PostMessage(self.hwnd, msg, wparam, 0)
            except win32gui.error:
                pass

    # ---- the panel's thread
    def _run(self):
        global _class_atom
        try:
            user32.SetThreadDpiAwarenessContext(PER_MONITOR_V2)  # windows made on this thread only
            hinst = win32api.GetModuleHandle(None)
            with _class_lock:
                if _class_atom is None:
                    wc = win32gui.WNDCLASS()
                    wc.hInstance = hinst
                    wc.lpszClassName = CLASS
                    wc.hCursor = win32gui.LoadCursor(0, win32con.IDC_ARROW)
                    wc.lpfnWndProc = _dispatch
                    _class_atom = win32gui.RegisterClass(wc)
            ex = EX_STYLE | (WS_EX_TRANSPARENT if self.through else 0)
            hwnd = win32gui.CreateWindowEx(ex, _class_atom, "Praetorium mini panel", win32con.WS_POPUP,
                                           0, 0, 1, 1, 0, 0, hinst, None)
            _panels[hwnd] = self
            self.hwnd = hwnd
            win32gui.SetLayeredWindowAttributes(hwnd, 0, self._alpha(), 0x2)  # LWA_ALPHA
            self._place()
            user32.SetTimer(hwnd, 1, TOPMOST_EVERY, None)
            if self.hotkey:
                mods, key = self.hotkey
                self.hotkey_ok = bool(user32.RegisterHotKey(hwnd, 1, mods | MOD_NOREPEAT, key))
                if not self.hotkey_ok:
                    err = ctypes.GetLastError()
                    why = "another program already uses it" if err == 1409 else f"Windows refused it (error {err})"
                    self.actions.put(("hotkey_failed", why))
        except Exception:
            self.hwnd = 0
        self._ready.set()
        if self.hwnd:
            win32gui.PumpMessages()

    def _alpha(self):
        return max(30, min(100, self.opacity)) * 255 // 100

    def _size(self):
        with self._lock:
            self._size_rows = list(self._rows)
        return round(BASE_W * self.scale), round(height(self._size_rows) * self.scale)

    def _place(self):
        """Where it was left, if that is still on a screen, else top right; sized for that screen."""
        x, y = self.x, self.y
        if x is not None and y is not None:
            self.scale = dpi_at(x + 8, y + 8) / 96
        w, h = self._size()
        if not on_a_screen(x, y, w, h):
            self.scale = dpi_at(0, 0) / 96
            w, h = self._size()
            x, y = default_spot(w)
        self.x, self.y = x, y
        self._new_font()
        win32gui.SetWindowPos(self.hwnd, win32con.HWND_TOPMOST, x, y, w, h, win32con.SWP_NOACTIVATE)

    def _new_font(self):
        lf = win32gui.LOGFONT()
        lf.lfHeight = -round(FONT_PX * self.scale)
        lf.lfWeight = 600
        lf.lfQuality = 5  # ClearType
        lf.lfFaceName = "Segoe UI"
        old, self._font = self._font, win32gui.CreateFontIndirect(lf)
        if old:
            win32gui.DeleteObject(old)

    def _proc(self, hwnd, msg, wparam, lparam):
        if msg == win32con.WM_PAINT:
            self._paint(hwnd)
            return 0
        if msg == WM_NCHITTEST:
            return HTCAPTION  # drag from anywhere
        if msg == WM_MOUSEACTIVATE:
            return MA_NOACTIVATE
        if msg in (win32con.WM_NCLBUTTONDBLCLK, win32con.WM_NCRBUTTONDOWN):
            return 0
        if msg in (win32con.WM_NCRBUTTONUP, win32con.WM_CONTEXTMENU):
            self._menu(hwnd)
            return 0
        if msg == win32con.WM_EXITSIZEMOVE:
            left, top, _, _ = win32gui.GetWindowRect(hwnd)
            self.x, self.y = left, top
            self.actions.put(("moved", left, top))
            return 0
        if msg == win32con.WM_TIMER:
            if self.visible:
                win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, SWP)
            return 0
        if msg == win32con.WM_HOTKEY:
            self.actions.put(("toggle",))
            return 0
        if msg in (WM_DPICHANGED, WM_RESCALE):  # moved to a screen with other scaling (WM_RESCALE: tests)
            self.scale = (wparam & 0xFFFF) / 96
            self._new_font()
            w, h = self._size()
            left, top, _, _ = win32gui.GetWindowRect(hwnd)
            win32gui.SetWindowPos(hwnd, 0, left, top, w, h, win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
            win32gui.InvalidateRect(hwnd, None, False)
            return 0
        if msg == win32con.WM_DISPLAYCHANGE:
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            if not on_a_screen(left, top, right - left, bottom - top):
                self.x = self.y = None
                self._place()
            return 0
        if msg == WM_RESIZE:  # the number of rows changed
            w, h = self._size()
            win32gui.SetWindowPos(hwnd, 0, 0, 0, w, h, win32con.SWP_NOMOVE | win32con.SWP_NOZORDER
                                  | win32con.SWP_NOACTIVATE)
            return 0
        if msg == WM_SHOW:
            self.visible = bool(wparam)
            if self.visible:
                self._place()
                win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
                win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, SWP)
            else:
                win32gui.ShowWindow(hwnd, win32con.SW_HIDE)
            return 0
        if msg == WM_OPACITY:
            self.opacity = int(wparam)
            win32gui.SetLayeredWindowAttributes(hwnd, 0, self._alpha(), 0x2)
            return 0
        if msg == WM_THROUGH:
            self.through = bool(wparam)
            ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            ex = ex | WS_EX_TRANSPARENT if self.through else ex & ~WS_EX_TRANSPARENT
            win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, ex)
            return 0
        if msg == win32con.WM_CLOSE:
            if self.hotkey_ok:
                user32.UnregisterHotKey(hwnd, 1)
            win32gui.DestroyWindow(hwnd)
            return 0
        if msg == win32con.WM_DESTROY:
            _panels.pop(hwnd, None)
            if self._font:
                win32gui.DeleteObject(self._font)
                self._font = None
            win32gui.PostQuitMessage(0)
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    def _menu(self, hwnd):
        menu = win32gui.CreatePopupMenu()
        sub = win32gui.CreatePopupMenu()
        for i, pct in enumerate(OPACITIES):
            flags = win32con.MF_STRING | (win32con.MF_CHECKED if pct == self.opacity else 0)
            win32gui.AppendMenu(sub, flags, 100 + i, f"{pct} %")
        win32gui.AppendMenu(menu, win32con.MF_POPUP, sub, "Opacity")
        win32gui.AppendMenu(menu, win32con.MF_STRING | (win32con.MF_CHECKED if self.through else 0), 200,
                            "Click-through (turn off from the tray menu)")
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
        win32gui.AppendMenu(menu, win32con.MF_STRING, 300, "Close")
        try:
            x, y = win32gui.GetCursorPos()
            try:
                win32gui.SetForegroundWindow(hwnd)  # so the menu closes when clicking elsewhere
            except win32gui.error:
                pass
            item = win32gui.TrackPopupMenu(menu, win32con.TPM_RETURNCMD | win32con.TPM_NONOTIFY
                                           | win32con.TPM_RIGHTBUTTON, x, y, 0, hwnd, None)
            win32gui.PostMessage(hwnd, win32con.WM_NULL, 0, 0)
        finally:
            win32gui.DestroyMenu(menu)
        if 100 <= item < 100 + len(OPACITIES):
            self._proc(hwnd, WM_OPACITY, OPACITIES[item - 100], 0)
            self.actions.put(("opacity", self.opacity))
        elif item == 200:
            self._proc(hwnd, WM_THROUGH, int(not self.through), 0)
            self.actions.put(("through", self.through))
        elif item == 300:
            self._proc(hwnd, WM_SHOW, 0, 0)
            self.actions.put(("hide",))

    def _paint(self, hwnd):
        hdc, ps = win32gui.BeginPaint(hwnd)
        try:
            left, top, right, bottom = win32gui.GetClientRect(hwnd)
            w, h = right - left, bottom - top
            mem = win32gui.CreateCompatibleDC(hdc)
            bitmap = win32gui.CreateCompatibleBitmap(hdc, w, h)
            old_bitmap = win32gui.SelectObject(mem, bitmap)
            with self._lock:
                rows, colors = list(self._rows), self._colors
            edge = win32gui.CreateSolidBrush(rgb(colors["EDGE"]))
            back = win32gui.CreateSolidBrush(rgb(colors["BACK"]))
            win32gui.FillRect(mem, (0, 0, w, h), edge)
            border = max(1, round(self.scale))
            win32gui.FillRect(mem, (border, border, w - border, h - border), back)
            old_font = win32gui.SelectObject(mem, self._font)
            win32gui.SetBkMode(mem, win32con.TRANSPARENT)
            s = self.scale
            pad, row_h = round(PAD * s), round(ROW_H * s)
            right_edge = w - pad
            single = win32con.DT_SINGLELINE | win32con.DT_VCENTER | win32con.DT_NOPREFIX
            for i, (label, pieces) in enumerate(rows):
                y0 = pad + i * row_h
                if not label:  # the model line: the whole width, cut with an ellipsis
                    text, colour = pieces[0]
                    win32gui.SetTextColor(mem, rgb(colour))
                    win32gui.DrawText(mem, text, -1, (pad, y0, right_edge, y0 + row_h),
                                      single | win32con.DT_LEFT | win32con.DT_END_ELLIPSIS)
                    continue
                win32gui.SetTextColor(mem, rgb(colors["LABEL"]))
                win32gui.DrawText(mem, label, -1, (pad, y0, right_edge, y0 + row_h), single | win32con.DT_LEFT)
                edges = [right_edge] if len(pieces) == 1 else [right_edge - round(VALUE_COL * s), right_edge]
                for (text, colour), edge_x in zip(pieces, edges):
                    win32gui.SetTextColor(mem, rgb(colour))
                    win32gui.DrawText(mem, text, -1, (pad, y0, edge_x, y0 + row_h), single | win32con.DT_RIGHT)
            win32gui.BitBlt(hdc, 0, 0, w, h, mem, 0, 0, win32con.SRCCOPY)
            win32gui.SelectObject(mem, old_font)
            win32gui.SelectObject(mem, old_bitmap)
            for obj in (bitmap, edge, back):
                win32gui.DeleteObject(obj)
            win32gui.DeleteDC(mem)
            self.paints += 1
        finally:
            win32gui.EndPaint(hwnd, ps)


_panels = {}  # hwnd -> MiniPanel


def _dispatch(hwnd, msg, wparam, lparam):
    panel = _panels.get(hwnd)
    if panel is None:
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)
    try:
        return panel._proc(hwnd, msg, wparam, lparam)
    except Exception:
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)
