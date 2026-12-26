"""Linux: the mini panel, with the methods of minipanel.MiniPanel (Windows). Rows from minitext.py.

A Tk window without a frame that no window manager looks after ("override redirect"), as menus and tooltips are. On Wayland
it goes through XWayland, where GNOME keeps such windows over all others and on every workspace and never gives them the
focus. A real Wayland window could ask for neither. Drag it anywhere; right-click for opacity, click-through and Close.

Everything here runs on the window's thread, as Tk wants. What the user did arrives in `actions`, as on Windows.
"""
import ctypes
import queue
import tkinter as tk
from tkinter import font as tkfont

from . import looks, theme
from .views.widgets import ellipsize
from .xscreens import work_areas

BASE_W, ROW_H, PAD, FONT_PX, VALUE_COL = 172, 20, 9, 13, 58  # as in minipanel.py, at 96 dpi
OPACITIES = (100, 85, 70, 50)
ON_TOP_EVERY = 3000  # ms
SCREENS_EVERY = 10  # of those: looks whether its screen is still there
SHAPE_INPUT = 2


def rgb(colour):
    return "#%02x%02x%02x" % tuple(colour)


def click_through(window, on):
    """Let clicks fall through an X window, or no more: the part of it that takes them is made empty (XFixes).
    True if that worked."""
    try:
        x11, fixes = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXfixes.so.3")
    except OSError:
        return False
    x11.XOpenDisplay.restype = ctypes.c_void_p
    fixes.XFixesCreateRegion.restype = ctypes.c_ulong
    fixes.XFixesCreateRegion.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
    fixes.XFixesSetWindowShapeRegion.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                                 ctypes.c_ulong]
    fixes.XFixesDestroyRegion.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    x11.XSync.argtypes, x11.XCloseDisplay.argtypes = [ctypes.c_void_p, ctypes.c_int], [ctypes.c_void_p]
    window.update_idletasks()
    window.winfo_pointerxy()  # waits for an answer, so the X server knows the window by now
    display = x11.XOpenDisplay(None)
    if not display:
        return False
    region = fixes.XFixesCreateRegion(display, None, 0) if on else 0
    for number in {int(window.frame(), 16), window.winfo_id()}:  # what Tk puts around it, and itself
        fixes.XFixesSetWindowShapeRegion(display, number, SHAPE_INPUT, 0, 0, region)
    if region:
        fixes.XFixesDestroyRegion(display, region)
    x11.XSync(display, 0)
    x11.XCloseDisplay(display)
    return True


class MiniPanel:
    def __init__(self, root, x=None, y=None, opacity=85, through=False, color="Classic", hotkey="", areas=work_areas):
        self.root, self.areas = root, areas
        self.actions = queue.Queue()
        self.x, self.y = x, y
        self.opacity, self.through = int(opacity), bool(through)
        self.hotkey_ok = hotkey  # the keys GNOME has for it (gnomekeys.py), or ""; the tray's menu shows them
        self.visible = False
        self.scale = max(1, theme.scale(root))
        self.window = self.canvas = None
        self._colors = looks.mini(color)
        self._rows = []
        self._from = None  # where in the panel it is being dragged
        self._menu = None
        self._timer = None
        self._ticks = 0

    def px(self, n):
        return round(n * self.scale)

    def start(self):
        """True once the window exists (hidden)."""
        try:
            w = self.window = tk.Toplevel(self.root)
            w.withdraw()
            w.overrideredirect(True)
            w.title("Praetorium mini panel")
            w.attributes("-topmost", True, "-alpha", self._alpha())
            self.font = tkfont.Font(root=self.root, family=theme.FAMILY, size=-self.px(FONT_PX), weight="bold")
            self.canvas = tk.Canvas(w, highlightthickness=0, borderwidth=0)
            self.canvas.pack(fill="both", expand=True)
        except tk.TclError:
            return False
        for event, does in (("<ButtonPress-1>", self._press), ("<B1-Motion>", self._drag), ("<ButtonRelease-1>", self._drop),
                            ("<ButtonRelease-3>", self._popup)):
            self.canvas.bind(event, does)
        if self.through:
            self.set_through(True)
        return True

    def stop(self):
        if self.window is not None:
            if self._timer:
                self.window.after_cancel(self._timer)
            try:
                self.window.destroy()
            except tk.TclError:  # gone with the main window
                pass
            self.window = None

    # ---- what the Hub asks
    def show(self, on):
        self.visible = bool(on)
        if self._timer:
            self.window.after_cancel(self._timer)
            self._timer = None
        if on:
            self._place()
            self._draw()
            self.window.deiconify()
            self._stay()
        else:
            self.window.withdraw()

    def set_rows(self, rows):
        rows = [(label, [tuple(piece) for piece in pieces]) for label, pieces in rows]
        if rows != self._rows:
            grown = len(rows) != len(self._rows)
            self._rows = rows
            if self.visible:
                if grown:
                    self._place()
                self._draw()

    def set_colors(self, color):
        self._colors = looks.mini(color)
        self._draw()

    def set_opacity(self, percent):
        self.opacity = int(percent)
        self.window.attributes("-alpha", self._alpha())

    def set_through(self, on):
        self.through = click_through(self.window, on) and bool(on)

    def _alpha(self):
        return max(30, min(100, self.opacity)) / 100

    # ---- where it is
    def size(self):
        return self.px(BASE_W), self.px(2 * PAD + ROW_H * max(1, len(self._rows)))

    def _on_a_screen(self, x, y, wide):
        return any(a[0] <= px < a[2] and a[1] - self.px(40) <= y + 8 < a[3]  # over the top bar is fine
                   for a in self.areas() for px in (x + 8, x + wide - 8))

    def _place(self):
        """Where it was left, if that is still on a screen, else top right on the main one."""
        wide, high = self.size()
        if self.x is None or self.y is None or not self._on_a_screen(self.x, self.y, wide):
            area = next(iter(self.areas()), (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()))
            self.x, self.y = area[2] - wide - self.px(16), area[1] + self.px(16)
        self.window.geometry(f"{wide}x{high}+{self.x}+{self.y}")

    def _stay(self):
        """Over the others again, should another window of its kind have come over it; back if its screen went away."""
        self._timer = self.window.after(ON_TOP_EVERY, self._stay)
        if self._from is not None or self._menu is not None and self._menu.winfo_ismapped():
            return
        self._ticks += 1
        if self._ticks % SCREENS_EVERY == 0 and not self._on_a_screen(self.x, self.y, self.size()[0]):
            self._place()
        self.window.lift()

    # ---- the mouse
    def _press(self, e):
        self._from = e.x_root - self.window.winfo_x(), e.y_root - self.window.winfo_y()

    def _drag(self, e):
        if self._from is not None:
            self.window.geometry(f"+{e.x_root - self._from[0]}+{e.y_root - self._from[1]}")

    def _drop(self, e):
        if self._from is None:
            return
        x, y = e.x_root - self._from[0], e.y_root - self._from[1]
        self._from = None
        if (x, y) != (self.x, self.y):
            self.x, self.y = x, y
            self.actions.put(("moved", x, y))

    def build_menu(self):
        c = {k: rgb(v) for k, v in self._colors.items()}
        look = dict(tearoff=False, bg=c["BACK"], fg=c["INK"], activebackground=c["EDGE"], activeforeground=c["INK"],
                    selectcolor=c["INK"], font=theme.FONT)
        menu = tk.Menu(self.window, **look)
        sub = tk.Menu(menu, **look)
        for percent in OPACITIES:
            sub.add_command(label=("● " if percent == self.opacity else "    ") + f"{percent} %",
                            command=lambda p=percent: self._choose_opacity(p))
        menu.add_cascade(label="Opacity", menu=sub)
        menu.add_command(label="Click-through (turn off from the tray menu)", command=self._choose_through)
        menu.add_separator()
        menu.add_command(label="Close", command=self._choose_close)
        return menu

    def _popup(self, e):
        if self._menu is not None:
            self._menu.destroy()
        self._menu = self.build_menu()
        try:
            self._menu.tk_popup(e.x_root, e.y_root)
        finally:
            self._menu.grab_release()

    def _choose_opacity(self, percent):
        self.set_opacity(percent)
        self.actions.put(("opacity", percent))

    def _choose_through(self):
        self.set_through(True)
        self.actions.put(("through", self.through))

    def _choose_close(self):
        self.show(False)
        self.actions.put(("hide",))

    # ---- drawing
    def _draw(self):
        c, wide, high = self.canvas, *self.size()
        if c is None:
            return
        c.delete("all")
        c.configure(bg=rgb(self._colors["BACK"]))
        line = max(1, round(self.scale))
        c.create_rectangle(line // 2, line // 2, wide - (line + 1) // 2, high - (line + 1) // 2, width=line,
                           outline=rgb(self._colors["EDGE"]))
        left, right = self.px(PAD), wide - self.px(PAD)
        for i, (label, pieces) in enumerate(self._rows):
            y = self.px(PAD) + self.px(ROW_H) * i + self.px(ROW_H) // 2
            if not label:  # the model line: the whole width, cut with an ellipsis
                text, colour = pieces[0]
                c.create_text(left, y, anchor="w", font=self.font, fill=rgb(colour), text=ellipsize(self.font, text, right - left))
                continue
            c.create_text(left, y, anchor="w", font=self.font, fill=rgb(self._colors["LABEL"]), text=label)
            edges = [right] if len(pieces) == 1 else [right - self.px(VALUE_COL), right]
            for (text, colour), edge in zip(pieces, edges):
                c.create_text(edge, y, anchor="e", font=self.font, fill=rgb(colour), text=text)
