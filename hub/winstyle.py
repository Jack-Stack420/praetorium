"""Windows-only window styling that Tk can't do itself."""
import ctypes
import sys

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
APP_ID = "Praetorium"  # the taskbar groups windows and shortcuts by this


def set_app_id():
    """Without this the taskbar files the Hub under Python, with Python's icon. Call before any window."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except (OSError, AttributeError):
            pass


def dark_title_bar(window):
    """Ask Windows to draw this Tk window's title bar dark. Call before the window is shown."""
    if sys.platform != "win32":
        return
    try:
        window.update_idletasks()  # the native frame must exist
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        on = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), DWMWA_USE_IMMERSIVE_DARK_MODE,
                                                   ctypes.byref(on), ctypes.sizeof(on))
    except (OSError, AttributeError):
        pass  # older Windows: keep the normal title bar
