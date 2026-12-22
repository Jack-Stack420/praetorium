"""The Hardware tab's Processor and Memory sub-tabs."""
import tkinter as tk

from .. import cards, hwtext, readout, theme
from .chart import Chart, fmt
from .hw_base import (AMBER, BLUE, MHZ_STEPS, PINK, TEAL, ProgramTable, SubTab, degree_chart, percent_chart,
                      set_tiles, tile_specs)
from .widgets import tiles_row


class ThreadBars(tk.Canvas):
    """One bar per logical processor, P-cores and E-cores in their own colours."""

    COLORS = {"P": BLUE, "E": TEAL, "": BLUE}

    def __init__(self, parent):
        super().__init__(parent, height=78, width=10, bg=theme.HEADER, highlightthickness=0)
        self.values, self.cores = [], []
        self.bind("<Configure>", lambda e: self.redraw())

    def set(self, values, cores):
        self.values, self.cores = values, cores
        self.redraw()

    def kind(self, i):
        return self.cores[i] if i < len(self.cores) else ("", i)

    def part_at(self, x):
        """(thread, kind, core, percent) under x, or None."""
        n, width = len(self.values), self.winfo_width()
        if not n or not 0 <= x < width:
            return None
        i = min(n - 1, int(x * n / width))
        return (i, *self.kind(i), self.values[i])

    def redraw(self):
        self.delete("all")
        n, width, height = len(self.values), self.winfo_width(), self.winfo_height()
        if not n or width < 50 or height < 40:
            return
        top, bottom, step = 15, height - 15, width / n
        for i, value in enumerate(self.values):
            kind = self.kind(i)[0]
            x0, x1 = i * step + 3, (i + 1) * step - 3
            self.create_rectangle(x0, top, x1, bottom, fill=theme.SURFACE_2, outline="")
            color = self.COLORS[kind]
            self.create_rectangle(x0, bottom - (bottom - top) * min(100, value) / 100, x1, bottom, fill=color,
                                  outline="")
            self.create_text((x0 + x1) / 2, top - 7, text=f"{value:.0f}", fill=theme.INK, font=("Segoe UI", 8))
            self.create_text((x0 + x1) / 2, height - 7, text=f"{kind}{i}", fill=color, font=("Segoe UI", 8, "bold"))


class ProcessorTab(SubTab):
    title = "Processor"

    def __init__(self, parent, app):
        super().__init__(parent, app)
        body = self.body
        frame, self.tiles = tiles_row(body, tile_specs(
            ("cpu", BLUE, True), ("mhz", BLUE, False), ("processes", TEAL, False), ("threads", TEAL, False),
            ("handles", TEAL, False), ("uptime", AMBER, False), ("cputemp", PINK, True), ("watts", PINK, False)))
        frame.grid(row=0, column=0, sticky="ew")
        self.cores_line = tk.Label(body, text="Use per thread (%)", bg=theme.SURFACE, fg=theme.INK_2,
                                   font=theme.FONT_SMALL, anchor="w")
        self.cores_line.grid(row=1, column=0, sticky="ew", pady=(8, 2))
        self.bars = ThreadBars(body)
        self.bars.grid(row=2, column=0, sticky="ew")
        self.core_temps = tk.Label(body, text="", bg=theme.SURFACE, fg=theme.INK_2, font=theme.FONT_SMALL,
                                   anchor="w", justify="left")
        self.core_temps.grid(row=3, column=0, sticky="ew")
        self.core_temps.bind("<Configure>",
                             lambda e: self.core_temps.configure(wraplength=max(200, e.width - 4)))
        self.core_temps.grid_remove()
        self.make_bar(4)
        lower = self.lower = tk.Frame(body, bg=theme.SURFACE)
        lower.grid(row=5, column=0, sticky="nsew")
        body.rowconfigure(5, weight=1)
        lower.rowconfigure(0, weight=1)
        self.c_use = percent_chart(lower, "Total use", [("cpu", "All threads", BLUE, True)])
        self.c_speed = Chart(lower, "Clock speed", [("mhz", "Speed", AMBER, False)], value_format=hwtext.ghz,
                             axis_format=lambda v: f"{v / 1000:g} GHz" if v else "0", steps=MHZ_STEPS, floor=1000)
        self.c_temp = degree_chart(lower, "CPU temp", [("cpu_temp", "Package", PINK, True),
                                                       ("cpu_hot", "Hottest", AMBER, False)])
        self.programs = ProgramTable(lower, app, "CPU", "CPU", lambda v: f"{v:.1f}%")
        for i, widget in enumerate((self.c_use, self.c_speed, self.c_temp, self.programs)):
            widget.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
        self.with_temps = None
        self._columns(False)
        self.tile_tips(self.tiles)

        def bar_card(event):
            part = self.bars.part_at(event.x)
            return cards.thread(*part) if part else None

        app.tips.add(self.bars, bar_card)

    def _columns(self, temps):
        """The temperature chart and the core temperatures take room only while there are readings."""
        if temps == self.with_temps:
            return
        self.with_temps = temps
        for i, weight in enumerate((3, 3, 3 if temps else 0, 2)):
            self.lower.columnconfigure(i, weight=weight, uniform="lower" if weight else "")
        for widget in (self.c_temp, self.core_temps):
            widget.grid() if temps else widget.grid_remove()

    def line(self, d, p):
        top = self.programs.text()
        return hwtext.processor_line(d, p) + (f" · top by CPU: {top}" if top else "")

    def show(self, d):
        p = d["latest"]
        self.note.configure(text=hwtext.note(hwtext.cpu_name(d), hwtext.core_summary(d["cores"])))
        set_tiles(self.tiles, hwtext.processor_tiles(p, d["boot"]))
        self.cores_line.configure(text=hwtext.threads_heading(d["cores"]))
        self.bars.set(p["per_thread"], d["cores"])
        self.programs.show(d["top_cpu"])
        self.core_temps.configure(text=hwtext.core_temps_line(p.get("sensors")))
        self._columns(bool(hwtext.reading(p.get("sensors"))))

    def draw(self):
        points, window, now = self.chart_args()
        base = points[-1].get("base_mhz")
        self.c_use.update_data(points, window, now, 100, "")
        self.c_speed.update_data(points, window, now, base, f"{hwtext.ghz(base)} base" if base else "")
        if self.with_temps:
            self.c_temp.update_data(points, window, now, None, "")


class MemoryTab(SubTab):
    title = "Memory"

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.pinned, self.model_ram = None, None
        body = self.body
        frame, self.tiles = tiles_row(body, tile_specs(
            ("used", BLUE, True), ("avail", TEAL, True), ("cached", AMBER, True), ("commit", PINK, True),
            ("pagefile", PINK, True), ("pinned", theme.TAB_COLORS["Models"], True), ("ramtemp", PINK, True)))
        frame.grid(row=0, column=0, sticky="ew")
        self.kit = tk.Label(body, text="", bg=theme.SURFACE, fg=theme.INK, font=theme.FONT_SMALL, anchor="w",
                            justify="left")
        self.kit.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self.kit.bind("<Configure>", lambda e: self.kit.configure(wraplength=max(200, e.width - 4)))
        self.make_bar(2)
        lower = tk.Frame(body, bg=theme.SURFACE)
        lower.grid(row=3, column=0, sticky="nsew")
        body.rowconfigure(3, weight=1)
        lower.rowconfigure(0, weight=1)
        self.chart = Chart(lower, "System RAM", [("ram_used", "In use", BLUE, True),
                                                 ("ram_cached", "Cached", AMBER, False),
                                                 ("commit", "Committed", PINK, False)])
        self.programs = ProgramTable(lower, app, "RAM", "RAM", lambda v: fmt(v / 1024 ** 2))
        for i, (widget, weight) in enumerate(((self.chart, 3), (self.programs, 1))):
            widget.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
            lower.columnconfigure(i, weight=weight, uniform="lower")
        self.tile_tips(self.tiles)

    def line(self, d, p):
        top = self.programs.text()
        return (f"{hwtext.memory_line(p, self.pinned, self.model_ram)} · {hwtext.kit_line(d['fixed'])}"
                + (f" · top by RAM: {top}" if top else ""))

    def show(self, d):
        self.pinned, self.model_ram = readout.pinned_ram(self.app.runner, self.app.monitor.data())
        set_tiles(self.tiles, hwtext.memory_tiles(d["latest"], self.pinned, self.model_ram))
        self.kit.configure(text=hwtext.kit_line(d["fixed"]))
        self.programs.show(d["top_ram"])

    def draw(self):
        points, window, now = self.chart_args()
        total = points[-1].get("ram_total")
        self.chart.update_data(points, window, now, total, f"{fmt(total)} installed" if total else "")
