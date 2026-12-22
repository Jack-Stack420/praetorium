"""The Hardware tab's Motherboard sub-tab: temperatures, fans and voltages from the sensor reader."""
import tkinter as tk

from .. import cards, hwtext, theme
from .chart import Chart
from .hw_base import LINES, RPM_STEPS, SubTab, degree_chart
from .widgets import fill, tree


class MotherboardTab(SubTab):
    title = "Motherboard"
    csv_kind, csv_label, log_key = "sensors", hwtext.SENSORS_CSV_BUTTON, "sensor_log_path"

    def __init__(self, parent, app):
        super().__init__(parent, app)
        body = self.body
        self.make_bar(0, pady=(0, 8))
        self.message = tk.Label(body, text=hwtext.NO_READINGS, bg=theme.SURFACE, fg=theme.INK_2, font=theme.FONT,
                                anchor="w", justify="left")
        self.message.grid(row=1, column=0, sticky="ew")
        self.message.bind("<Configure>", lambda e: self.message.configure(wraplength=max(200, e.width - 4)))
        tables = self.tables_row = tk.Frame(body, bg=theme.SURFACE)
        tables.grid(row=2, column=0, sticky="nsew")
        tables.rowconfigure(0, weight=1)
        self.tables = []  # temperatures, fans, voltages
        for i, (what, heading) in enumerate(zip(hwtext.BOARD_GROUPS, ("Temp", "Speed", "Volts"))):
            box = tk.Frame(tables, bg=theme.SURFACE)
            box.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
            tables.columnconfigure(i, weight=1, uniform="board")
            head = tk.Label(box, text=f"{what} ⓘ", bg=theme.SURFACE, fg=theme.INK, font=theme.FONT_BOLD,
                            anchor="w")
            head.pack(fill="x", pady=(0, 4))
            frame, table = tree(box, [("name", "Sensor", 120, "w", True), ("value", heading, 80, "e", False)])
            table.configure(height=9)  # the board's nine voltages without scrolling
            frame.pack(fill="both", expand=True)
            self.tables.append(table)
            app.tips.add(head, lambda e, w=what: cards.board(w))
        self.charts_row = tk.Frame(body, bg=theme.SURFACE)
        self.charts_row.grid(row=3, column=0, sticky="nsew", pady=(10, 0))
        self.charts_row.rowconfigure(0, weight=1)
        body.rowconfigure(3, weight=1)
        self.charts, self.names = [], None
        self._show_readings(False)

    def _show_readings(self, on):
        for widget in (self.tables_row, self.charts_row):
            widget.grid() if on else widget.grid_remove()
        self.message.grid_remove() if on else self.message.grid()

    def _build_charts(self, names):
        for chart in self.charts:
            chart.destroy()
        temps, fans = names
        series = [(f"bt{i}", n.replace("Temperature", "Temp"), LINES[i % len(LINES)], False)
                  for i, n in enumerate(temps)]
        speeds = [(f"fan{i}", n, LINES[i % len(LINES)], False) for i, n in enumerate(fans)]
        self.charts = [degree_chart(self.charts_row, hwtext.BOARD_CHART, series),
                       Chart(self.charts_row, "Fan speeds (RPM)", speeds, value_format=lambda v: "-" if v is None
                             else f"{v:,.0f}", axis_format=lambda v: f"{v:g}", steps=RPM_STEPS, floor=1000)]
        for i, chart in enumerate(self.charts):
            chart.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
            self.charts_row.columnconfigure(i, weight=1, uniform="boardcharts")
        self.names = names

    def line(self, d, p):
        return hwtext.board_line(p.get("sensors"))

    def show(self, d):
        s = d["latest"].get("sensors")
        r = hwtext.reading(s)
        self.note.configure(text=hwtext.note(r and r["board"], r and r["chip"]))
        found = bool(r and (r["temps"] or r["fans"] or r["volts"]))
        self._show_readings(found)
        if not found:
            self.message.configure(text=hwtext.board_message(s))
            return
        for table, rows in zip(self.tables, hwtext.board_rows(s)):
            fill(table, [(row, ()) for row in rows])
        names = ([n for n, _ in r["temps"]], [n for n, _ in r["fans"]])
        if names != self.names:
            self._build_charts(names)

    def draw(self):
        if self.charts and hwtext.reading(self.latest().get("sensors")):
            points, window, now = self.chart_args()
            for chart in self.charts:
                chart.update_data(points, window, now, None, "")
