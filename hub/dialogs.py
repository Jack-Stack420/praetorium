"""Dark message boxes. Same names as tkinter.messagebox, which can't be themed on Windows."""
import tkinter as tk
from tkinter import ttk

from . import theme
from .winstyle import dark_title_bar

ICONS = {"info": ("ℹ", theme.ACCENT), "warning": ("⚠", theme.WARNING), "error": ("✖", theme.CRITICAL),
         "question": ("?", theme.ACCENT)}
LONG_CHARS, LONG_LINES = 600, 10  # beyond this (e.g. a server log tail) the text gets a scroll box


class MessageDialog(tk.Toplevel):
    def __init__(self, parent, title, text, icon, buttons, cancel):
        """buttons: (label, value) pairs, first is the default. cancel: value for Esc / the X."""
        super().__init__(parent)
        self.withdraw()  # stay hidden until built, styled and placed
        self.result = cancel
        self.title(title)
        self.configure(bg=theme.PAGE)
        self.resizable(False, False)
        top = parent.winfo_toplevel()
        visible = top.state() not in ("iconic", "withdrawn")
        if visible:  # a transient of a minimised window would be hidden with it
            self.transient(top)

        body = ttk.Frame(self, padding=(18, 16, 18, 14))
        body.pack(fill="both", expand=True)
        glyph, color = ICONS[icon]
        tk.Label(body, text=glyph, fg=color, bg=theme.PAGE, font=("Segoe UI Symbol", 20)).grid(
            row=0, column=0, sticky="n", padx=(0, 14))
        if len(text) > LONG_CHARS or text.count("\n") >= LONG_LINES:
            frame = ttk.Frame(body)
            box = tk.Text(frame, width=80, height=18, wrap="word", bg=theme.SURFACE_2, fg=theme.INK,
                          font=theme.FONT_SMALL, relief="flat", highlightthickness=0, padx=8, pady=6)
            bar = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
            box.configure(yscrollcommand=bar.set)
            box.insert("1.0", text)
            box.see("end")  # the end of a log is what matters
            box.configure(state="disabled")
            bar.pack(side="right", fill="y")
            box.pack(side="left", fill="both", expand=True)
            frame.grid(row=0, column=1, sticky="nsew")
        else:
            ttk.Label(body, text=text, wraplength=380, justify="left").grid(row=0, column=1, sticky="w")

        bar = ttk.Frame(self, padding=(18, 0, 18, 14))
        bar.pack(fill="x")
        made = []
        for label, value in reversed(buttons):
            b = ttk.Button(bar, text=label, command=lambda v=value: self._done(v),
                           style="Accent.TButton" if value == buttons[0][1] else "TButton")
            b.pack(side="right", padx=(8, 0))
            made.append(b)

        self.protocol("WM_DELETE_WINDOW", lambda: self._done(cancel))
        self.bind("<Escape>", lambda e: self._done(cancel))
        default = made[-1]  # the first of `buttons`
        # Enter presses the focused button, or the default one if the focus is elsewhere
        self.bind("<Return>", lambda e: (e.widget if e.widget in made else default).invoke())
        dark_title_bar(self)
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        if visible:
            x = top.winfo_rootx() + (top.winfo_width() - w) // 2
            y = top.winfo_rooty() + (top.winfo_height() - h) // 2
        else:
            x, y = (self.winfo_screenwidth() - w) // 2, (self.winfo_screenheight() - h) // 2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.deiconify()
        self.lift()
        if not visible:
            self.focus_force()
        made[-1].focus_set()  # the default (first) button
        self.bell()

    def _done(self, value):
        self.result = value
        self.destroy()


_open = []  # dialogs currently on screen, newest last


def current():
    """The message box that is on screen, if any."""
    return _open[-1] if _open else None


def _show(title, text, parent, icon, buttons, cancel):
    previous = parent.grab_current()  # e.g. the profile dialog, which must stay modal afterwards
    dlg = MessageDialog(parent, title, text, icon, buttons, cancel)
    _open.append(dlg)
    try:
        dlg.wait_visibility()
        dlg.grab_set()
        dlg.wait_window()
    except tk.TclError:
        pass  # closed (or the app was closed) before it could grab
    finally:
        _open.remove(dlg)
    try:
        if previous is not None and previous.winfo_exists():
            previous.grab_set()
    except tk.TclError:
        pass
    return dlg.result


def showinfo(title, text, parent):
    _show(title, text, parent, "info", [("OK", True)], True)


def showwarning(title, text, parent):
    _show(title, text, parent, "warning", [("OK", True)], True)


def showerror(title, text, parent):
    _show(title, text, parent, "error", [("OK", True)], True)


def askyesno(title, text, parent):
    return _show(title, text, parent, "question", [("Yes", True), ("No", False)], False)


def askdelete(title, text, parent):
    """True only for the Delete button: Cancel is the default, and what Enter and Esc press."""
    return _show(title, text, parent, "warning", [("Cancel", False), ("Delete", True)], False)


def askallow(title, text, parent):
    """True only for the Allow button: Cancel is the default, and what Enter and Esc press."""
    return _show(title, text, parent, "question", [("Cancel", False), ("Allow", True)], False)


def askstart(title, text, parent):
    """True only for the Start button: Cancel is the default, and what Enter and Esc press."""
    return _show(title, text, parent, "warning", [("Cancel", False), ("Start", True)], False)


def askswap(title, text, parent):
    """True only for "Use the old folder": Keep is the default, and what Enter and Esc press."""
    return _show(title, text, parent, "question", [("Keep today's", False), ("Use the old folder", True)], False)


def askcopy(title, text, parent):
    """A refusal with a command: True for "Copy command". Close is the default."""
    return _show(title, text, parent, "warning", [("Close", False), ("Copy command", True)], False)


def askyesnocancel(title, text, parent):
    """True, False, or None for Cancel."""
    return _show(title, text, parent, "question", [("Yes", True), ("No", False), ("Cancel", None)], None)
