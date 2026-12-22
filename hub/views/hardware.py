"""Hardware tab: sub-tabs Overview, Processor, Memory, Graphics, Drives, Network, Motherboard and
(Classic only) Specs, and the Sensors switch beside them.

Graphics is the GPU pane (views/gpu.py, fed by app.gpu); the others read app.hardware
(hub/hardware.py). Only the sub-tab that shows draws: the rest are unmapped and check
winfo_viewable. Each sub-tab is in a hw_*.py file here, what they share in hw_base.py.
Wording is in hwtext.py, the hover cards' in cards.py.
"""
import tkinter as tk
from tkinter import ttk

from .. import cards, hwtext, theme
from ..pane import Pane
from .gpu import GpuPane
from .hw_base import BLUE, GRAPHICS
from .hw_board import MotherboardTab
from .hw_io import DrivesTab, NetworkTab
from .hw_overview import OverviewTab
from .hw_specs import SpecsTab
from .hw_system import MemoryTab, ProcessorTab
from .widgets import button


SUBS = list(zip(hwtext.SUBS, (OverviewTab, ProcessorTab, MemoryTab, GpuPane, DrivesTab, NetworkTab,
                              MotherboardTab))) + [(SpecsTab.title, SpecsTab)]


class HardwarePane(Pane):
    card = False

    def __init__(self, parent, app):
        super().__init__(parent, app)
        body = self.body
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        bar = tk.Frame(body, bg=theme.PAGE)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self.sensors = app.core.sensors
        self.btn_sensors = self.sensor_state = None
        if self.sensors:
            self.btn_sensors = button(bar, hwtext.switch_button(False), self.toggle_sensors)
            self.btn_sensors.pack(side="right")
            self.sensor_state = tk.Label(bar, text="", bg=theme.PAGE, fg=theme.INK_2, font=theme.FONT_SMALL)
            self.sensor_state.pack(side="right", padx=(0, 8))
            for widget in (self.btn_sensors, self.sensor_state):
                app.tips.add(widget, lambda e: cards.sensor_switch(*self.sensors.status()))
        self.buttons, self.subs, self._dots = {}, {}, {}
        for name, cls in SUBS:
            dot = self._dots[name] = tk.PhotoImage(master=self, width=11, height=7)
            dot.put(self.color(name), to=(0, 0, 7, 7))
            b = ttk.Button(bar, text=name, style="Sub.TButton", takefocus=False, compound="left", image=dot,
                           command=lambda n=name: self.show_sub(n))
            b.pack(side="left", padx=(0, 4))
            self.buttons[name] = b
            self.subs[name] = cls(body, app, self.show_sub) if cls is OverviewTab else cls(body, app)
        self.sub = None
        self.show_sub(SUBS[0][0])
        if self.sensors:
            self._sensor_tick()

    def toggle_sensors(self):
        problem = self.app.core.set_sensors(not self.sensors.on)
        self._sensor_label()
        if problem:
            self.app.popup(hwtext.SENSORS_TITLE, problem)

    def _sensor_label(self):
        on = self.sensors.on
        self.btn_sensors.configure(text=hwtext.switch_button(on),
                                   style="SegOn.TButton" if on else "Seg.TButton")
        state, detail = self.sensors.status()
        color = theme.WARNING if hwtext.switch_warns(state, detail) else theme.INK_2
        self.sensor_state.configure(text=hwtext.switch_text(state, detail), fg=color)

    def _sensor_tick(self):
        if self.winfo_viewable() or not self.sensor_state.cget("text"):
            self._sensor_label()
        self.after(500, self._sensor_tick)

    @staticmethod
    def color(name):
        return GRAPHICS if name == "Graphics" else BLUE

    def accent(self):
        return self.color(self.sub)

    def show_sub(self, name):
        if name == self.sub:
            return
        self.app.tips.hide()
        if self.sub:
            self.subs[self.sub].grid_remove()  # unmapped, so it stops drawing
        self.sub = name
        self.subs[name].grid(row=1, column=0, sticky="nsew")
        for key, b in self.buttons.items():
            on = key == name
            b.configure(style="SubOn.TButton" if on else "Sub.TButton", image="" if on else self._dots[key])
        if self.winfo_viewable():
            self.app.paint(self.accent())
            self.update_idletasks()  # map it before it looks at its size
            self.subs[name].on_show()

    def on_show(self):
        self.subs[self.sub].on_show()

    @property
    def scanning(self):
        """The sub-tab shown is still reading something on a thread (golden.py waits for it)."""
        return getattr(self.subs.get(self.sub), "scanning", False)
