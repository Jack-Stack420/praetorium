"""The Hardware tab's Drives and Network sub-tabs."""
import tkinter as tk

from .. import cards, hwtext, theme
from .hw_base import SubTab, percent_chart, rate_chart, set_tiles, tile_specs
from .widgets import tiles_row

HEALTH_COLORS = {"ok": "GOOD", "warning": "WARNING", "bad": "CRITICAL"}


class DrivesTab(SubTab):
    title = "Drives"

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.make_bar(0, pady=(0, 8))
        self.area = tk.Frame(self.body, bg=theme.SURFACE)
        self.area.grid(row=1, column=0, sticky="nsew")
        self.body.rowconfigure(1, weight=1)
        self.drives = {}  # number -> its widgets
        self.shown = None  # the drive numbers built

    def _build(self, numbers):
        self.app.tips.hide()
        for child in self.area.winfo_children():
            child.destroy()
        self.drives = {}
        across = 1 if theme.layout.stack else 2 if len(numbers) < 5 else 3
        for i in range(across):
            self.area.columnconfigure(i, weight=1 if i < len(numbers) else 0,
                                      uniform="drives" if i < len(numbers) else "")
        for row in range(6):
            self.area.rowconfigure(row, weight=1 if row * across < len(numbers) else 0)
        for i, number in enumerate(numbers):
            self.drives[number] = self._drive(number, i // across, i % across)
        self.shown = numbers

    def _drive(self, number, row, column):
        box = tk.Frame(self.area, bg=theme.SURFACE)
        box.grid(row=row, column=column, sticky="nsew", padx=(0 if column == 0 else 14, 0),
                 pady=(0 if row == 0 else 10, 0))
        title = tk.Label(box, text="", bg=theme.SURFACE, fg=theme.INK, font=theme.FONT_BOLD, anchor="w")
        title.pack(fill="x")
        model = tk.Label(box, text="", bg=theme.SURFACE, fg=theme.INK_2, font=theme.FONT_SMALL, anchor="w")
        model.pack(fill="x", pady=(0, 2))
        health = []
        for i in range(3):
            label = tk.Label(box, text="", bg=theme.SURFACE, fg=theme.INK if i == 0 else theme.INK_2,
                             font=theme.FONT_SMALL, anchor="w", justify="left")
            label.pack(fill="x")
            self.app.tips.add(label, lambda e: cards.drive_health())
            health.append(label)
        tk.Frame(box, bg=theme.SURFACE, height=4).pack(fill="x")
        frame, tiles = tiles_row(box, tile_specs(("space", theme.TAB_COLORS["Hardware"], True), ("read", theme.TEAL, False),
                                                 ("write", theme.PINK, False), ("busy", theme.AMBER, True),
                                                 ("drivetemp", theme.PINK, True)))
        frame.pack(fill="x")
        beside = theme.layout.stack  # drives under each other: no height for one chart under the other
        charts = tk.Frame(box, bg=theme.SURFACE) if beside else box
        if beside:
            charts.pack(fill="both", expand=True)
        speed = rate_chart(charts, hwtext.SPEED_CHART, [(f"d{number}_read", "Read", theme.TEAL, True),
                                                     (f"d{number}_write", "Write", theme.PINK, False)])
        speed.pack(side="left" if beside else "top", fill="both", expand=True, pady=(8, 0))
        busy = percent_chart(charts, "Busy", [(f"d{number}_busy", "Active time", theme.AMBER, True)])
        busy.pack(side="left" if beside else "top", fill="both", expand=True, padx=(10 if beside else 0, 0),
                  pady=(8 if beside else 6, 0))
        self.tile_tips(tiles)
        for widget in (title, model):
            self.app.tips.add(widget, lambda e, n=number: cards.volumes(hwtext.volume_lines(self.latest(), n)))
        return {"title": title, "model": model, "health": health, "tiles": tiles, "speed": speed, "busy": busy}

    def line(self, d, p):
        return hwtext.drives_line(d, p)

    def show(self, d):
        p = d["latest"]
        numbers = list(p["disks"])
        if not numbers:  # a missed reading: keep what is there
            return
        if numbers != self.shown:
            self._build(numbers)
        for number, w in self.drives.items():
            w["title"].configure(text=hwtext.disk_title(number, p["disks"][number]) + " ⓘ")
            w["model"].configure(text=hwtext.disk_model(number, d["fixed"]))
            set_tiles(w["tiles"], hwtext.disk_tiles(p, number))
            level, lines = hwtext.disk_health(d, p, number)
            for i, label in enumerate(w["health"]):
                text = lines[i] if i < len(lines) else ""
                label.configure(text=text + (" ⓘ" if i == 0 else ""))
                if i == 0:
                    label.configure(fg=getattr(theme, HEALTH_COLORS.get(level, "INK")))

    def draw(self):
        points, window, now = self.chart_args()
        for w in self.drives.values():
            w["speed"].update_data(points, window, now, None, "")
            w["busy"].update_data(points, window, now, 100, "")


class NetworkTab(SubTab):
    title = "Network"

    def __init__(self, parent, app):
        super().__init__(parent, app)
        body = self.body
        frame, self.tiles = tiles_row(body, tile_specs(
            ("down", theme.TAB_COLORS["Hardware"], False), ("up", theme.PINK, False), ("total_down", theme.TAB_COLORS["Hardware"], False), ("total_up", theme.PINK, False),
            ("link", theme.TEAL, False)))
        frame.grid(row=0, column=0, sticky="ew")
        self.adapter = tk.Label(body, text="", bg=theme.SURFACE, fg=theme.INK, font=theme.FONT_SMALL, anchor="w")
        self.adapter.grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.make_bar(2)
        self.chart = rate_chart(body, hwtext.SPEED_CHART, [("net_down", "Receive", theme.TAB_COLORS["Hardware"], True),
                                                           ("net_up", "Send", theme.PINK, False)])
        self.chart.grid(row=3, column=0, sticky="nsew")
        body.rowconfigure(3, weight=1)

        def address():
            p = self.latest()
            return cards.adapter(p.get("adapter"), p.get("link", {}).get("ip"))

        app.tips.add(self.adapter, lambda e: address())
        self.tile_tips(self.tiles, lambda key: address()[2] if key == "link" else None)

    def line(self, d, p):
        return hwtext.network_line(d, p)

    def show(self, d):
        p = d["latest"]
        set_tiles(self.tiles, hwtext.network_tiles(p))
        self.adapter.configure(text=hwtext.adapter_line(d, p) + " ⓘ")

    def draw(self):
        points, window, now = self.chart_args()
        self.chart.update_data(points, window, now, None, "")
