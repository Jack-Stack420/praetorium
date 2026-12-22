"""GPU tab: banner, six tiles, why it runs slower, the detail lines and four charts. Reads app.gpu
(hub/gpu.py)."""
import tkinter as tk
from tkinter import ttk

from .. import cards, theme
from ..pane import Pane
from ..tabtext import gpu_detail_lines, gpu_foot, gpu_status, gpu_tiles, readings_line, slowdown_line
from .chart import Chart
from .widgets import Banner, ChartControls, tiles_row

HEAT, POWER, CLOCK, CLOCK_2, LOAD, FAN = theme.TAB_COLORS["GPU"], "#fbbf24", "#fbbf24", "#fde68a", "#f472b6", "#9aa3b5"
STEPS = [5, 10, 20, 25, 50, 100, 250, 500, 1000, 2000, 2500, 5000]
LEVELS = {"critical": theme.CRITICAL, "waiting": theme.INK_2, "serious": theme.SERIOUS,
          "warning": theme.WARNING, "good": theme.GOOD}


def _number(unit):
    return lambda v: "-" if v is None else f"{v:.0f}{unit}"


def _chart(parent, title, series, unit, axis_unit=None):
    return Chart(parent, title, series, value_format=_number(unit),
                 axis_format=_number(unit if axis_unit is None else axis_unit), steps=STEPS, floor=10)


class GpuPane(ChartControls, Pane):
    title = "GPU health"
    subtitle = "read-only"

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.snapshot = None
        self.latest = None
        self.csv = ""
        body = self.body
        body.columnconfigure(0, weight=1)
        body.rowconfigure(4, weight=1)

        self.banner = Banner(body)
        self.banner.grid(row=0, column=0, sticky="ew")

        frame, self.tiles = tiles_row(body, [
            ("temp", "Temperature", HEAT, True), ("power", "Power", HEAT, True),
            ("gfx", "Core clock", CLOCK, False), ("mem", "Memory clock", CLOCK, False),
            ("fan", "Fan", FAN, True), ("util", "Utilisation", LOAD, True)])
        frame.grid(row=1, column=0, sticky="ew", pady=(8, 0))

        line = tk.Frame(body, bg=theme.SURFACE)
        line.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.throttle = tk.Frame(line, bg=theme.SURFACE)
        self.throttle.grid(row=0, column=0, sticky="w")
        self.reason = tk.Label(self.throttle, text="", bg=theme.SURFACE, fg=theme.INK, font=theme.FONT_SMALL)
        self.reason.pack(side="left")
        tk.Label(self.throttle, text="ⓘ", bg=theme.SURFACE, fg=HEAT, font=theme.FONT).pack(side="left", padx=6)
        self.details = {}  # key -> label; a line the card gives nothing for is hidden
        for row, key in enumerate(("fans", "clocks", "power", "card"), 1):
            label = self.details[key] = tk.Label(line, text="", bg=theme.SURFACE, fg=theme.INK_2,
                                                 font=theme.FONT_SMALL, anchor="w")
            app.tips.add(label, lambda e, k=key: cards.gpu_detail(k))
            label.grid(row=row, column=0, sticky="w")
            label.grid_remove()

        self.chart_bar(3, "Copy readings", self.readings_text, "Open GPU CSV")

        charts = tk.Frame(body, bg=theme.SURFACE)
        charts.grid(row=4, column=0, sticky="nsew")
        self.charts = [
            _chart(charts, "Temperature", [("temp", "Core", HEAT, True)], " °C"),
            _chart(charts, "Power", [("power", "Board power", POWER, True)], " W"),
            # the axis is narrow: "7000 MHz" would not fit, so the unit is in the title
            _chart(charts, "Clocks (MHz)", [("gfx", "Core", CLOCK, False), ("mem", "Memory", CLOCK_2, False)],
                   " MHz", axis_unit=""),
            _chart(charts, "Load", [("util", "Utilisation", LOAD, True), ("fan", "Fan", FAN, False)], "%"),
        ]
        for i, chart in enumerate(self.charts):
            chart.grid(row=i // 2, column=i % 2, sticky="nsew", padx=(0 if i % 2 == 0 else 10, 0),
                       pady=(0 if i < 2 else 8, 0))
        for i in (0, 1):
            charts.columnconfigure(i, weight=1, uniform="charts")
            charts.rowconfigure(i, weight=1, uniform="rows")

        self.foot = ttk.Label(body, text="", style="CardMuted.TLabel")
        self.foot.grid(row=5, column=0, sticky="w", pady=(4, 0))
        for key, tile in self.tiles.items():
            app.tips.add(tile, lambda e, k=key: cards.gpu_tile(k, self.latest, app.gpu.alert))
        app.tips.add(self.throttle, lambda e: cards.slowdown((self.latest or {}).get("reasons")))
        self.after(500, self._tick)

    def readings_text(self):
        return readings_line(self.latest) if self.latest else ""

    def open_csv(self):
        self.app.open_file(self.app.core.csv_path("gpu", self.csv))

    # ---- drawing
    def refresh(self):
        d = self.app.gpu.data()
        level, head, detail = gpu_status(d, self.app.gpu.alert)
        self.banner.set(LEVELS[level], head, detail)
        self._tiles(d["latest"] or {})
        p = self.latest = d["latest"]
        self.csv = d["log_path"]
        self.reason.configure(text=slowdown_line(None if p is None else p["reasons"]))
        lines = dict(gpu_detail_lines(d["detail"], p))
        for key, label in self.details.items():
            if key in lines:
                label.configure(text=lines[key] + " ⓘ")
                label.grid()
            else:
                label.grid_remove()
        name = p["name"] if p and p["name"] else "GPU"
        self.note.configure(text=f"{name} · read-only")
        self.foot.configure(text=gpu_foot(d))
        if d["points"]:
            self.snapshot = d
            self._draw_charts()

    def _tiles(self, p):
        for key, tile in gpu_tiles(p).items():
            self.tiles[key].set(tile["num"], tile["sub"], tile["fraction"], unit=tile["unit"])

    def _draw_charts(self):
        d = self.snapshot
        if not d:
            return
        now, interval = d["points"][-1]["t"], self.app.gpu.interval
        hot = self.app.gpu.alert.temp
        limit = d["points"][-1]["limit"]
        caps = [(hot or None, f"{hot:g} °C alert" if hot else ""), (limit, f"{limit:.0f} W limit" if limit else ""),
                (None, ""), (100, "")]
        for chart, (cap, label) in zip(self.charts, caps):
            chart.update_data(d["points"], self.window, now, cap, label, interval)
