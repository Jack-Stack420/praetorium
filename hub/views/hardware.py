"""Hardware tab: sub-tabs Overview, Processor, Memory, Graphics, Drives, Network, Motherboard and
(Classic only) Specs, and the Sensors switch beside them.

Graphics is the GPU pane (views/gpu.py, fed by app.gpu); the others read app.hardware
(hub/hardware.py). Only the sub-tab that shows draws: the rest are unmapped and check
winfo_viewable. Each sub-tab is in a hw_*.py file here, what they share in hw_base.py.
Wording is in hwtext.py, the hover cards' in cards.py.
"""
import tkinter as tk
from tkinter import ttk

from .. import cards, dialogs, hwtext, sensorsetup, theme
from ..pane import Pane
from .gpu import GpuPane
from .hw_board import MotherboardTab
from .hw_io import DrivesTab, NetworkTab
from .hw_overview import OverviewTab
from .hw_specs import SpecsTab
from .hw_system import MemoryTab, ProcessorTab
from .widgets import Flow, button


SUBS = list(zip(hwtext.SUBS, (OverviewTab, ProcessorTab, MemoryTab, GpuPane, DrivesTab, NetworkTab,
                              MotherboardTab))) + [(SpecsTab.title, SpecsTab)]


def subs(machine):
    """The sub-tabs for this computer: no Graphics where nothing can be read."""
    return [(name, cls) for name, cls in SUBS if cls is not GpuPane or machine.graphics.live]


class HardwarePane(Pane):
    card = False

    def __init__(self, parent, app):
        super().__init__(parent, app)
        body = self.body
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        bar = tk.Frame(body, bg=theme.PAGE)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self.sensors = app.core.sensors if getattr(app.core.sensors, "switchable", True) else None  # Linux: always on
        self.btn_sensors = self.sensor_state = self.btn_setup = None
        self._setup = None  # the running setup window, a Popen
        if self.sensors:
            self.btn_sensors = button(bar, hwtext.switch_button(False), self.toggle_sensors)
            self.btn_sensors.pack(side="right", anchor="n")
            self.sensor_state = tk.Label(bar, text="", bg=theme.PAGE, fg=theme.INK_2, font=theme.FONT_SMALL)
            self.sensor_state.pack(side="right", anchor="n", padx=(0, 8), pady=(3, 0))
            for widget in (self.btn_sensors, self.sensor_state):
                app.tips.add(widget, lambda e: cards.sensor_switch(*self.sensors.status()))
        names = Flow(bar)
        names.pack(side="left", fill="x", expand=True, anchor="n")
        self.buttons, self.subs, self._dots = {}, {}, {}
        for name, cls in subs(app.core.machine):
            dot = self._dots[name] = tk.PhotoImage(master=self, width=11, height=7)
            dot.put(self.color(name), to=(0, 0, 7, 7))
            b = ttk.Button(names, text=name, style="Sub.TButton", takefocus=False, compound="left", image=dot,
                           command=lambda n=name: self.show_sub(n))
            names.add(b)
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

        if state == "missing" and not self.btn_setup:
            self.btn_setup = button(self.sensor_state.master, "Set up…", self.set_up)
            self.btn_setup.pack(side="right", padx=(0, 5), before=self.sensor_state)
        elif state != "missing" and self.btn_setup:
            self.btn_setup.destroy()
            self.btn_setup = None

    def set_up(self):
        """Ask, then open the setup in its own window; _setup_ended() switches the sensors on after it."""
        if self._setup or not dialogs.askyesno(sensorsetup.TITLE, sensorsetup.QUESTION, parent=self.winfo_toplevel()):
            return
        try:
            self._setup = sensorsetup.start()
        except OSError as e:
            self.app.popup(sensorsetup.TITLE, str(e))
            return
        self.btn_setup.state(["disabled"])

    def _setup_ended(self):
        if self._setup is None or self._setup.poll() is None:
            return
        done, self._setup = self._setup.returncode == 0, None
        if self.btn_setup:  # gone if the switch was turned off meanwhile
            self.btn_setup.state(["!disabled"])
        if done:
            self.app.core.set_sensors(True)

    def _sensor_tick(self):
        self._setup_ended()
        if self.winfo_viewable() or not self.sensor_state.cget("text"):
            self._sensor_label()
        self.after(500, self._sensor_tick)

    @staticmethod
    def color(name):
        return theme.TAB_COLORS["GPU"] if name == "Graphics" else theme.TAB_COLORS["Hardware"]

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

    def kept(self):
        return self.sub, self._setup, {name: sub.kept() for name, sub in self.subs.items() if hasattr(sub, "kept")}

    def resume(self, kept):
        sub, self._setup, windows = kept
        for name, window in windows.items():
            self.subs[name].resume(window)
        self.show_sub(sub)

    @property
    def scanning(self):
        """The sub-tab shown is still reading something on a thread (golden.py waits for it)."""
        return getattr(self.subs.get(self.sub), "scanning", False)
