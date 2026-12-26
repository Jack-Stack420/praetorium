"""The Hardware tab's Specs sub-tab (Classic): the PC's parts as plain text, with Copy.

The parts are read once at start (HardwareMonitor.load_fixed, specs.read), the screens each time the
page opens (on a thread of their own). Wording is in specs.py; nothing here reads hardware.
"""
import threading
import tkinter as tk
from tkinter import ttk

from .. import specs, theme
from .widgets import copy_button, wraps

LEFT = ("Processor", "Graphics", "Memory", "Motherboard")


class SpecsTab(ttk.Frame):
    title = "Specs"

    def __init__(self, parent, app):
        super().__init__(parent, style="Pane.TFrame", padding=14)
        self.app = app
        head = ttk.Frame(self, style="Card.TFrame")
        head.pack(fill="x", pady=(0, 8))
        ttk.Label(head, text=self.title, style="Card.TLabel", font=theme.FONT_TITLE).pack(side="left")
        ttk.Label(head, text="read once · no serial numbers or addresses", style="CardMuted.TLabel").pack(
            side="left", padx=(10, 0), pady=(4, 0))
        self.btn_copy = copy_button(head, "Copy specs", self.text)
        self.btn_copy.pack(side="right")
        body = tk.Frame(self, bg=theme.SURFACE)
        body.pack(fill="both", expand=True)
        columns = [tk.Frame(body, bg=theme.SURFACE) for _ in range(2)]
        for i, column in enumerate(columns):
            column.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 20, 0))
            body.columnconfigure(i, weight=1, uniform="specs")
        self.sections = {}  # heading -> its text label
        for heading, _ in specs.sections({}, {}, [], {}, None, app.core.machine):
            column = columns[0 if heading in LEFT else 1]
            tk.Label(column, text=heading, bg=theme.SURFACE, fg=theme.INK, font=theme.FONT_BOLD,
                     anchor="w").pack(fill="x")
            label = tk.Label(column, text="", bg=theme.SURFACE, fg=theme.INK_2, font=theme.FONT_SMALL, anchor="w",
                             justify="left")
            label.pack(fill="x", pady=(0, 10))
            wraps(label, 200)
            self.sections[heading] = label
        self.scanning = False  # the screens are being read (golden.py waits for it)
        self._read = threading.Event()

    def parts(self):
        d = self.app.hardware.data(history=False)
        return specs.sections(d["specs"], d["fixed"], d["cores"], self.app.gpu.data()["detail"], d["screens"],
                              self.app.core.machine, d["latest"])

    def text(self):
        return specs.text(self.parts())

    def show(self):
        for heading, lines in self.parts():
            self.sections[heading].configure(text="\n".join(lines))

    def on_show(self):
        self.show()
        if not self.scanning:
            self.scanning = True
            self._read.clear()
            threading.Thread(target=self._read_screens, daemon=True).start()
            self.after(50, self._wait)

    def _read_screens(self):  # its own thread: no Tk here
        try:
            self.app.hardware.read_displays()
        finally:
            self._read.set()

    def _wait(self):
        if not self._read.is_set():
            self.after(50, self._wait)
            return
        self.scanning = False
        self.show()
