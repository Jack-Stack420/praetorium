"""Rich hover cards: shown after the pointer rests half a second, gone when it leaves."""
import tkinter as tk

from .. import theme

DELAY = 500  # ms
WRAP = 310


class Tips:
    def __init__(self, root):
        self.root = root
        self.accent = theme.ACCENT
        self.window = None
        self.card = None  # what the open window shows
        self._pending = None
        self._key = None  # (widget, card title) waiting or showing

    def add(self, widget, provider):
        """provider(event) gives (title, text, example or None), or None for no card there. The card
        covers `widget` and everything inside it, so add it once the children exist."""
        for part in [widget, *_inside(widget)]:
            part.bind("<Enter>", lambda e, w=widget: self._over(w, provider, e), add="+")
            part.bind("<Motion>", lambda e, w=widget: self._over(w, provider, e), add="+")
            part.bind("<Leave>", lambda e, w=widget: self._left(w), add="+")
            part.bind("<ButtonPress>", lambda e: self.hide(), add="+")

    def _over(self, widget, provider, event):
        card = provider(event)
        key = (str(widget), card[0]) if card else None
        if key == self._key:
            return
        self.hide()
        if card:
            self._key = key
            self._pending = self.root.after(DELAY, self._show, widget, provider, event)

    def _left(self, widget):
        x, y = self.root.winfo_pointerxy()
        under = self.root.winfo_containing(x, y)
        if under is not None and (str(under) + ".").startswith(str(widget) + "."):
            return  # only moved between the widget's own parts
        self.hide()

    def _show(self, widget, provider, event):
        self._pending = None
        if not widget.winfo_exists() or not widget.winfo_viewable():
            return
        card = provider(event)  # again, for readings that changed while waiting
        if card:
            self.show(card, *self.root.winfo_pointerxy())

    def show(self, card, x, y):
        title, text, example = card
        self.card = card
        window = self.window = tk.Toplevel(self.root, bg=self.accent)
        window.withdraw()
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        body = tk.Frame(window, bg=theme.TIP, padx=14, pady=10)
        body.pack(padx=1, pady=1, fill="both")
        tk.Label(body, text=title, bg=theme.TIP, fg=theme.INK, font=theme.FONT_BOLD, wraplength=WRAP,
                 justify="left", anchor="w").pack(fill="x")
        tk.Label(body, text=text, bg=theme.TIP, fg=theme.INK, font=theme.FONT_SMALL, wraplength=WRAP,
                 justify="left", anchor="w").pack(fill="x", pady=(4, 0))
        if example:
            tk.Label(body, text=example, bg=theme.SURFACE_2, fg=theme.INK_3, font=theme.FONT_SMALL,
                     wraplength=WRAP - 16, justify="left", anchor="w", padx=8, pady=6).pack(fill="x", pady=(8, 0))
        window.update_idletasks()
        w, h = window.winfo_reqwidth(), window.winfo_reqheight()
        screen_w, screen_h = window.winfo_screenwidth(), window.winfo_screenheight()
        left = min(x + 12, screen_w - w - 8)
        top = y + 18 if y + 18 + h < screen_h - 48 else y - h - 12  # above, near the taskbar
        window.geometry(f"+{max(0, left)}+{max(0, top)}")
        window.deiconify()

    def hide(self):
        self._key = self.card = None
        if self._pending:
            self.root.after_cancel(self._pending)
            self._pending = None
        if self.window:
            self.window.destroy()
            self.window = None


def _inside(widget):
    for child in widget.winfo_children():
        if not isinstance(child, tk.Toplevel):
            yield child
            yield from _inside(child)
