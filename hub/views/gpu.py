"""GPU tab: banner, six tiles, why it runs slower, the detail lines and four charts. Reads app.gpu
(hub/gpu.py)."""
import tkinter as tk
from tkinter import ttk

from .. import cards, theme
from ..pane import Pane
from ..tabtext import gpu_detail_lines, gpu_foot, gpu_status, gpu_tiles, readings_line, slowdown_line
from .chart import Chart
from .widgets import Banner, ChartControls, tiles_row

STEPS = [5, 10, 20, 25, 50, 100, 250, 500, 1000, 2000, 2500, 5000]
LEVELS = {"critical": "CRITICAL", "waiting": "INK_2", "serious": "SERIOUS", "warning": "WARNING", "good": "GOOD"}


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
        self.graphics = graphics = app.core.machine.graphics
        absent = self.absent = graphics.absent  # what this chip never tells has no place here
        body = self.body
        body.columnconfigure(0, weight=1)
        body.rowconfigure(4, weight=1)

        self.banner = Banner(body)
        self.banner.grid(row=0, column=0, sticky="ew")

        frame, self.tiles = tiles_row(body, [t for t in [
            ("temp", "Temperature", theme.TAB_COLORS["GPU"], True), ("power", "Power", theme.TAB_COLORS["GPU"], True),
            ("gfx", "Core clock", theme.AMBER, False), ("mem", "Memory clock", theme.AMBER, False),
            ("fan", "Fan", theme.INK_2, True), ("util", "Utilisation", theme.PINK, True)] if t[0] not in absent])
        frame.grid(row=1, column=0, sticky="ew", pady=(8, 0))

        line = tk.Frame(body, bg=theme.SURFACE)
        line.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.throttle = tk.Frame(line, bg=theme.SURFACE)
        self.throttle.grid(row=0, column=0, sticky="w")
        self.reason = tk.Label(self.throttle, text="", bg=theme.SURFACE, fg=theme.INK, font=theme.FONT_SMALL)
        self.reason.pack(side="left")
        tk.Label(self.throttle, text="ⓘ", bg=theme.SURFACE, fg=theme.TAB_COLORS["GPU"], font=theme.FONT).pack(side="left", padx=6)
        if "reasons" in absent:
            self.throttle.grid_remove()
        self.details = {}  # key -> label; a line the card gives nothing for is hidden
        for row, key in enumerate(("fans", "clocks", "power", "card"), 1):
            label = self.details[key] = tk.Label(line, text="", bg=theme.SURFACE, fg=theme.INK_2,
                                                 font=theme.FONT_SMALL, anchor="w")
            app.tips.add(label, lambda e, k=key: cards.gpu_detail(k, graphics.maker or "NVIDIA", graphics.builtin))
            label.grid(row=row, column=0, sticky="w")
            label.grid_remove()

        self.chart_bar(3, "Copy readings", self.readings_text, "Open GPU CSV")

        charts = tk.Frame(body, bg=theme.SURFACE)
        charts.grid(row=4, column=0, sticky="nsew")
        self.charts = {}  # title -> chart; without one that would stay empty
        for title, series, unit, axis_unit in (
                ("Temperature", [("temp", "Core", theme.TAB_COLORS["GPU"], True)], " °C", None),
                ("Power", [("power", "Whole processor" if graphics.builtin else "Board power", theme.AMBER, True)], " W", None),
                # the axis is narrow: "7000 MHz" would not fit, so the unit is in the title
                ("Clocks (MHz)", [("gfx", "Core", theme.AMBER, False), ("mem", "Memory", theme.SAND, False)], " MHz", ""),
                ("Load", [("util", "Utilisation", theme.PINK, True), ("fan", "Fan", theme.INK_2, False)], "%", None)):
            series = [s for s in series if s[0] not in absent]
            if series:
                self.charts[title] = _chart(charts, title, series, unit, axis_unit)
        for i, chart in enumerate(self.charts.values()):
            chart.grid(row=i // 2, column=i % 2, sticky="nsew", padx=(0 if i % 2 == 0 else 10, 0),
                       pady=(0 if i < 2 else 8, 0))
        for i in (0, 1):
            charts.columnconfigure(i, weight=1, uniform="charts")
            charts.rowconfigure(i, weight=1, uniform="rows")

        self.foot = ttk.Label(body, text="", style="CardMuted.TLabel")
        self.foot.grid(row=5, column=0, sticky="w", pady=(4, 0))
        for key, tile in self.tiles.items():
            app.tips.add(tile, lambda e, k=key: cards.gpu_tile(k, self.latest, app.gpu.alert, graphics.builtin))
        app.tips.add(self.throttle, lambda e: cards.slowdown((self.latest or {}).get("reasons")))
        self.after(500, self._tick)

    def readings_text(self):
        return readings_line(self.latest, self.absent) if self.latest else ""

    def open_csv(self):
        self.app.open_file(self.app.core.csv_path("gpu", self.csv))

    # ---- drawing
    def refresh(self):
        d = self.app.gpu.data()
        level, head, detail = gpu_status(d, self.app.gpu.alert, self.absent)
        self.banner.set(getattr(theme, LEVELS[level]), head, detail)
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
        made = gpu_tiles(p, self.graphics.builtin)
        for key, tile in self.tiles.items():
            tile.set(made[key]["num"], made[key]["sub"], made[key]["fraction"], unit=made[key]["unit"])

    def _draw_charts(self):
        d = self.snapshot
        if not d:
            return
        now, interval = d["points"][-1]["t"], self.app.gpu.interval
        hot = self.app.gpu.alert.temp
        limit = d["points"][-1]["limit"]
        caps = {"Temperature": (hot or None, f"{hot:g} °C alert" if hot else ""),
                "Power": (limit, f"{limit:.0f} W limit" if limit else ""), "Load": (100, "")}
        for title, chart in self.charts.items():
            cap, label = caps.get(title, (None, ""))
            chart.update_data(d["points"], self.window, now, cap, label, interval)
