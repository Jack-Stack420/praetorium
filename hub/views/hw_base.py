"""What the Hardware sub-tabs share: colours, chart steps and makers, tiles, the SubTab base (title,
chart controls, footer) and the top-programs table.
"""
import tkinter as tk
from tkinter import ttk

from .. import cards, hwtext, theme
from .chart import Chart
from .widgets import ChartControls, fill, tree

PERCENT_STEPS = [5, 10, 20, 25, 50, 100]
MHZ_STEPS = [500, 1000, 2000, 2500, 5000]
RATE_STEPS = [n * unit for unit in (1024, 1024 ** 2) for n in (1, 2, 5, 10, 20, 50, 100, 200, 500)] + [1024 ** 3]
RATE_FLOOR = 100 * 1024
DEGREE_STEPS = [5, 10, 20, 25, 50]
RPM_STEPS = [250, 500, 1000, 2000, 5000]


def lines():
    """Colours for charts with many lines."""
    return [theme.TAB_COLORS["Hardware"], theme.TEAL, theme.PINK, theme.AMBER, theme.LIME, theme.LILAC, theme.CORAL, theme.CHALK]


def degree_chart(parent, title, series):
    return Chart(parent, title, series, value_format=hwtext.degrees, axis_format=lambda v: f"{v:g}°",
                 steps=DEGREE_STEPS, floor=50)


def percent_chart(parent, title, series):
    return Chart(parent, title, series, value_format=hwtext.pct, axis_format=hwtext.pct, steps=PERCENT_STEPS,
                 floor=100)


def rate_chart(parent, title, series):
    return Chart(parent, title, series, value_format=lambda v: hwtext.rate(v) or "-", axis_format=_rate_axis,
                 steps=RATE_STEPS, floor=RATE_FLOOR)


def _rate_axis(v):
    """Short enough for the chart's narrow axis (the title says it is per second)."""
    for unit, scale in (("G", 1024 ** 3), ("M", 1024 ** 2), ("K", 1024)):
        if v >= scale:
            return f"{v / scale:g} {unit}B"
    return "0"


def set_tiles(tiles, values):
    for key, v in values.items():
        if key not in tiles:  # not on this computer
            continue
        tiles[key].set(v["num"], v["sub"], v["fraction"], unit=v["unit"])


def tile_specs(*specs):
    """[(key, label, colour, meter)] for tiles_row, with the labels from hwtext."""
    return [(key, hwtext.TILE_LABELS[key], color, meter) for key, color, meter in specs]


def tile_text(tile):
    """What a tile says now, for its hover card."""
    big = " ".join(x for x in (tile.big.cget("text"), tile.unit.cget("text")) if x)
    return "" if big in ("", "-") else big


class SubTab(ChartControls, ttk.Frame):
    """A card with a title, the chart controls (ChartControls) and a footer. Subclasses fill
    self.body with grid, call make_bar() where the controls go, and define show(d) and draw()."""

    title = ""
    csv_kind, csv_label, log_key = "hardware", hwtext.CSV_BUTTON, "log_path"

    def __init__(self, parent, app):
        super().__init__(parent, style="Pane.TFrame", padding=14)
        self.app = app
        self.snapshot = None  # the last HardwareMonitor.data() with points
        head = ttk.Frame(self, style="Card.TFrame")
        head.pack(fill="x", pady=(0, 8))
        ttk.Label(head, text=self.title, style="Card.TLabel", font=theme.FONT_TITLE).pack(side="left")
        self.note = ttk.Label(head, text=hwtext.READ_ONLY, style="CardMuted.TLabel")
        self.note.pack(side="left", padx=(10, 0), pady=(4, 0))
        self.foot = ttk.Label(self, text="", style="CardMuted.TLabel")
        self.foot.pack(side="bottom", anchor="w", pady=(4, 0))
        self.body = tk.Frame(self, bg=theme.SURFACE)
        self.body.pack(fill="both", expand=True)
        self.body.columnconfigure(0, weight=1)
        self.after(500, self._tick)

    def make_bar(self, row, pady=(6, 4)):
        self.chart_bar(row, hwtext.COPY_BUTTON, self.readings_text, self.csv_label, pady)

    def open_csv(self):
        path = self.snapshot[self.log_key] if self.snapshot else ""
        self.app.open_file(self.app.core.csv_path(self.csv_kind, path))

    def latest(self):
        return (self.snapshot or {}).get("latest") or {}

    def readings_text(self):
        d = self.snapshot
        return self.line(d, d["latest"]) if d and d["latest"] else ""

    def line(self, d, p):
        return ""

    # ---- drawing
    def _draw_charts(self):
        if self.snapshot:
            self.draw()

    def refresh(self):
        d = self.app.hardware.data()
        self.foot.configure(text=hwtext.log_foot(d, self.log_key))
        if not d["latest"]:
            return
        self.snapshot = d
        self.show(d)
        self.draw()

    def show(self, d):
        """The tiles and tables."""

    def draw(self):
        """The charts, from self.snapshot and self.window."""

    def chart_args(self):
        d = self.snapshot
        return d["points"], self.window, d["points"][-1]["t"]

    def tile_tips(self, tiles, extra=None):
        for key, tile in tiles.items():
            self.app.tips.add(tile, lambda e, k=key, t=tile: cards.hardware(
                k, tile_text(t), extra(k) if extra else None))


class ProgramTable(tk.Frame):
    def __init__(self, parent, app, what, value_heading, value_format):
        super().__init__(parent, bg=theme.SURFACE)
        self.value_format = value_format
        self.head = tk.Label(self, text=f"Top programs by {what} ⓘ", bg=theme.SURFACE, fg=theme.INK,
                             font=theme.FONT_BOLD, anchor="w")
        self.head.pack(fill="x", pady=(0, 4))
        frame, self.table = tree(self, [("name", "Program", 96, "w", True), ("value", value_heading, 62, "e", False)])
        frame.pack(fill="both", expand=True)
        self.rows = []
        app.tips.add(self.head, lambda e: cards.top_programs(what))

    def show(self, rows):
        self.rows = [(name if n == 1 else f"{name} ({n})", self.value_format(value))
                     for name, value, n in rows or []]
        fill(self.table, [(row, ()) for row in self.rows])

    def text(self):
        return ", ".join(f"{name} {value}" for name, value in self.rows)
