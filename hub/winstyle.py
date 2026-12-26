"""Window styling that Tk can't do itself (Windows), and where a window has room."""
import ctypes
import sys
from ctypes import wintypes

from . import theme
from .system import LINUX

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_CAPTION_COLOR, DWMWA_TEXT_COLOR, DWMWA_COLOR_DEFAULT = 35, 36, 0xFFFFFFFF  # Windows 11
APP_ID = "Praetorium"  # the taskbar groups windows and shortcuts by this


def set_app_id():
    """Without this the taskbar files the Hub under Python, with Python's icon. Call before any window."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except (OSError, AttributeError):
            pass


def dark_title_bar(window):
    """Ask Windows to draw this Tk window's title bar in the colours in use: dark or light, and on Windows 11 the
    header's own. Call before the window is shown, and again for one that stays when the colours change."""
    if sys.platform != "win32":
        return
    plain = theme.COLOR == "Classic"  # as Windows draws a dark one
    try:
        window.update_idletasks()  # the native frame must exist
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        for attribute, value in ((DWMWA_USE_IMMERSIVE_DARK_MODE, int(not theme.IS_LIGHT)),
                                 (DWMWA_CAPTION_COLOR, DWMWA_COLOR_DEFAULT if plain else _colorref(theme.HEADER)),
                                 (DWMWA_TEXT_COLOR, DWMWA_COLOR_DEFAULT if plain else _colorref(theme.INK))):
            data = ctypes.c_uint(value)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), attribute, ctypes.byref(data),
                                                       ctypes.sizeof(data))  # what an older Windows doesn't know, it refuses
    except (OSError, AttributeError):
        pass  # older Windows: keep the normal title bar


def _colorref(color):
    r, g, b = bytes.fromhex(color[1:])
    return r | g << 8 | b << 16


def work_areas(window=None):
    """(left, top, right, bottom) of every screen without its taskbar, in this process's pixels (so already smaller with
    Windows' scaling, as the Tk window is stretched). The first is the one `window` is on, else the main screen."""
    if LINUX:
        from . import xscreens
        return xscreens.work_areas(window and (window.winfo_rootx() + window.winfo_width() // 2,
                                               window.winfo_rooty() + window.winfo_height() // 2))
    if sys.platform != "win32":
        return []
    user32, found = ctypes.windll.user32, []

    class Info(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]

    kind = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.LPARAM)

    @kind
    def each(handle, _dc, _rect, _param):
        info = Info(size=ctypes.sizeof(Info))
        if user32.GetMonitorInfoW(ctypes.c_void_p(handle), ctypes.byref(info)):
            r = info.work
            found.append((handle, info.flags & 1, (r.left, r.top, r.right, r.bottom)))
        return True

    try:
        user32.EnumDisplayMonitors(None, None, each, 0)
        here = None
        if window is not None:
            near = user32.MonitorFromWindow
            near.restype = ctypes.c_void_p
            here = near(ctypes.c_void_p(user32.GetParent(window.winfo_id())), 2)  # the nearest
    except (OSError, AttributeError):
        return []
    found.sort(key=lambda m: (m[0] != here, not m[1]))
    return [area for _, _, area in found]


def text_scale():
    """How much bigger than at 96 dpi text is drawn. 1 on Windows, which stretches the window itself."""
    if LINUX:
        from . import xscreens
        return xscreens.scale()
    return 1.0


def fit_text(root):
    """Text in the size the desktop asks for. Windows stretches the window itself; Tk on Linux only knows a point's 96 dpi."""
    if LINUX:
        root.tk.call("tk", "scaling", 96 / 72 * text_scale())


def maximised(window, on=None):
    """Is the window maximised? With `on` True or False it is made so, or not."""
    if on is not None:
        if LINUX:
            window.attributes("-zoomed", on)
        else:
            window.state("zoomed" if on else "normal")
        return on
    return bool(window.attributes("-zoomed")) if LINUX else window.state() == "zoomed"


def frame():
    """(width, height) a window's visible border and title bar add. Not the grip around it that Windows leaves invisible."""
    if LINUX:
        from . import xscreens
        return xscreens.frame()
    if sys.platform != "win32":
        return 0, 0
    metric = ctypes.windll.user32.GetSystemMetrics
    return 2, metric(4) + metric(33) + metric(92)  # the title bar, and the sizing edge that is over it


def room(area):
    """(width, height) for a window's inside on a screen with this work area."""
    wide, high = frame()
    return area[2] - area[0] - wide, area[3] - area[1] - high
