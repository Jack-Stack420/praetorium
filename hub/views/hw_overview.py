"""The Hardware tab's Overview sub-tab: a tile with a mini chart for each piece of hardware."""
import tkinter as tk

from .. import cards, hwtext, theme
from .hw_base import RATE_FLOOR, SubTab
from .widgets import wraps


class Spark(tk.Canvas):
    """A mini chart without axes: one line per (key, colour), from 0 to `top` (None: the highest)."""

    def __init__(self, parent):
        super().__init__(parent, height=40, width=10, bg=theme.HEADER, highlightthickness=0)
        self.args = None
        self.bind("<Configure>", lambda e: self.redraw())

    def set(self, points, window, series, top):
        self.args = (points, window, series, top)
        self.redraw()

    def redraw(self):
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if not self.args or width < 20 or height < 10 or not self.args[0]:
            return
        points, window, series, top = self.args
        start = points[-1]["t"] - window
        d = [p for p in points if p["t"] >= start]
        stride = max(1, -(-len(d) // width))
        d = d[::-stride][::-1]  # the newest is always kept
        if top is None:
            top = max([RATE_FLOOR] + [p[k] for k, _ in series for p in d if p.get(k) is not None]) * 1.1
        for key, color in series:
            runs, last = [[]], None
            for p in d:
                if last is not None and p["t"] - last > 5 * stride:
                    runs.append([])  # a hole in the readings
                last = p["t"]
                if p.get(key) is not None:
                    runs[-1] += [(p["t"] - start) / window * width,
                                 height - 2 - min(1, p[key] / top) * (height - 4)]
            for xy in runs:
                if len(xy) >= 4:
                    self.create_line(xy, fill=color, width=1.5)


class OverTile(tk.Frame):
    """One piece of hardware on the Overview: two lines of numbers and a mini chart."""

    def __init__(self, parent, title, color, command):
        super().__init__(parent, bg=theme.SURFACE_2, cursor="hand2")
        tk.Frame(self, bg=color, height=3).pack(fill="x")
        inside = tk.Frame(self, bg=theme.SURFACE_2, padx=12, pady=8)
        inside.pack(fill="both", expand=True)
        self.label = title  # as copied
        self.title = tk.Label(inside, text=title.upper(), bg=theme.SURFACE_2, fg=theme.INK_2, font=theme.FONT_LABEL,
                              anchor="w")
        self.title.pack(fill="x")
        self.name = tk.Label(inside, text="", bg=theme.SURFACE_2, fg=theme.INK_2, font=theme.FONT_TINY, anchor="w")
        self.name.pack(fill="x")
        self.big = tk.Label(inside, text="-", bg=theme.SURFACE_2, fg=theme.INK, font=theme.FONT_BIG, anchor="w")
        self.big.pack(fill="x")
        self.sub = tk.Label(inside, text="", bg=theme.SURFACE_2, fg=theme.INK_3, font=theme.FONT_SMALL,
                            anchor="w", justify="left")
        self.sub.pack(fill="x")
        wraps(self.sub)
        self.spark = Spark(inside)
        self.spark.pack(fill="both", expand=True, pady=(6, 0))
        self.color = color
        for widget in (self, inside, self.title, self.name, self.big, self.sub, self.spark,
                       *self.winfo_children()):
            widget.bind("<Button-1>", lambda e: command(), add="+")

    def set_title(self, title):
        self.label = title
        self.title.configure(text=title.upper())

    def set(self, name, lines, points, window, series, top):
        self.name.configure(text=name)
        self.big.configure(text=lines[0])
        self.sub.configure(text=lines[1])
        self.spark.set(points, window, series, top)


class OverviewTab(SubTab):
    title = "Overview"

    def __init__(self, parent, app, open_tab):
        super().__init__(parent, app)
        self.open_tab = open_tab
        self.graphics = app.core.machine.graphics
        self.make_bar(0, pady=(0, 8))
        self.area = tk.Frame(self.body, bg=theme.SURFACE)
        self.area.grid(row=1, column=0, sticky="nsew")
        self.body.rowconfigure(1, weight=1)
        self.tiles = {}  # "cpu" | "ram" | "gpu" | drive number | "net" -> OverTile
        self.shown = None  # the drive numbers built
        self.gpu_latest, self.vram = None, (None, None)

    def _build(self, numbers):
        self.app.tips.hide()
        for child in self.area.winfo_children():
            child.destroy()
        wanted = [("cpu", "Processor", theme.TAB_COLORS["Hardware"], "Processor"), ("ram", "Memory", theme.TAB_COLORS["Hardware"], "Memory"),
                  *([("gpu", "Graphics", theme.TAB_COLORS["GPU"], "Graphics")] if self.graphics.live else [])]
        wanted += [(n, f"Disk {n}", theme.TAB_COLORS["Hardware"], "Drives") for n in numbers]
        wanted.append(("net", "Network", theme.TAB_COLORS["Hardware"], "Network"))
        self.tiles, across = {}, 2 if len(wanted) == 4 else theme.layout.across  # four: no lone one below
        for i in range(theme.layout.across):
            self.area.columnconfigure(i, weight=1 if i < across else 0, uniform="over" if i < across else "")
        rows = -(-len(wanted) // across)
        for row in range(6):
            self.area.rowconfigure(row, weight=1 if row < rows else 0, uniform="rows" if row < rows else "")
        for i, (key, title, color, sub) in enumerate(wanted):
            tile = self.tiles[key] = OverTile(self.area, title, color, lambda s=sub: self.open_tab(s))
            tile.grid(row=i // across, column=i % across, sticky="nsew", padx=(0 if i % across == 0 else 10, 0),
                      pady=(0 if i < across else 10, 0))
            self.app.tips.add(tile, lambda e, t=title: cards.overview(t))
        self.shown = numbers

    def line(self, d, p):
        return hwtext.over_line((t.label, t.big.cget("text"), t.sub.cget("text")) for t in self.tiles.values())

    def show(self, d):
        numbers = list(d["latest"]["disks"])
        if self.shown is None or (numbers and numbers != self.shown):
            self._build(numbers)

    def draw(self):
        d = self.snapshot
        p, window = d["latest"], self.window
        points = d["points"]
        t = self.tiles
        t["cpu"].set(hwtext.cpu_name(d), hwtext.over_processor(p), points, window, [("cpu", theme.TAB_COLORS["Hardware"])], 100)
        t["ram"].set(hwtext.RAM_NAME, hwtext.over_memory(p), points, window, [("ram_used", theme.TAB_COLORS["Hardware"])],
                     p.get("ram_total"))
        self.note.configure(text=hwtext.note(hwtext.battery(p)))
        if "gpu" in t:
            gpu = self.app.gpu.data()
            memory = self.app.monitor.data()
            used = memory["points"][-1]["gd"] if memory["points"] else None
            g = gpu["latest"]
            t["gpu"].set((g or {}).get("name") or hwtext.GPU_NAME,
                         hwtext.over_graphics(g, used, memory["vram_total"], self.graphics.short_memory_name, self.graphics.absent),
                         gpu["points"], window, [("util", theme.TAB_COLORS["GPU"])], 100)
        for number in self.shown:
            letters = p["disks"].get(number, [])
            t[number].set_title(hwtext.disk_title(number, letters))
            t[number].set(hwtext.disk_model(number, d["fixed"]), hwtext.over_disk(p, number), points, window,
                          [(f"d{number}_busy", theme.AMBER)], 100)
        t["net"].set(hwtext.NETWORK_NAME, hwtext.over_network(p), points, window,
                     [("net_down", theme.TAB_COLORS["Hardware"]), ("net_up", theme.PINK)], None)
