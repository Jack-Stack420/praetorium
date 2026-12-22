"""Memory monitor pane: warning banner, four tiles, a bar of what VRAM is used for, two charts,
and Processes / Events tabs.

Reads app.monitor (hub/sampler.py), which samples once a second the whole time the Hub is open.
"""
import tkinter as tk
from tkinter import ttk

from .. import cards, readout, theme
from ..pane import Pane
from .chart import Chart, fmt, hms
from .vrambar import VramBar
from .widgets import Banner, ChartControls, fill, tiles_row, tree

VRAM, SHARED, RAM, MODEL = "#8b5cf6", "#f472b6", "#38bdf8", "#c4b5fd"
LEVELS = {"serious": theme.SERIOUS, "warning": theme.WARNING, "good": theme.GOOD}
EVENT_ICONS = {"load": ("▲", VRAM), "unload": ("▼", theme.INK_2), "start": ("+", theme.GOOD),
               "stop": ("×", theme.INK_2), "info": ("i", theme.INK_2)}


class MonitorPane(ChartControls, Pane):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.snapshot = None
        self.excess = 0
        body = self.body
        body.columnconfigure(0, weight=1)
        body.rowconfigure(4, weight=3, minsize=140)  # charts get most of the spare height
        body.rowconfigure(5, weight=1)

        self.banner = Banner(body)
        self.banner.grid(row=0, column=0, sticky="ew")

        frame, self.tiles = tiles_row(body, [("vram", "GPU VRAM", VRAM, True), ("shared", "Shared GPU", SHARED, True),
                                             ("ram", "System RAM", RAM, True),
                                             ("model", "Model runners", MODEL, False)])
        frame.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self.t_vram, self.t_shared, self.t_ram, self.t_model = self.tiles.values()  # keys as in readout

        usage = tk.Frame(body, bg=theme.SURFACE)
        usage.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.vram_bar = VramBar(usage)
        self.vram_bar.pack(fill="x")
        self.context = tk.Label(usage, text="", bg=theme.SURFACE, fg=theme.INK, font=theme.FONT_SMALL,
                                anchor="w")  # packed only while a model is loaded

        self.chart_bar(3, "Copy stats", self.stats_text, "Open memory CSV", pady=(8, 4))

        charts = tk.Frame(body, bg=theme.SURFACE)
        charts.grid(row=4, column=0, sticky="nsew")
        charts.rowconfigure(0, weight=1)
        self.c_gpu = Chart(charts, "GPU memory", [("gd", "VRAM (all apps)", VRAM, True),
                                                  ("mv", "Model runners", MODEL, False),
                                                  ("gs", "Shared GPU", SHARED, False)])
        self.c_ram = Chart(charts, "System RAM", [("ru", "RAM (all apps)", RAM, True),
                                                  ("mr", "Model runners", MODEL, False)])
        for i, chart in enumerate((self.c_gpu, self.c_ram)):
            chart.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
            charts.columnconfigure(i, weight=1, uniform="charts")

        tabs = ttk.Notebook(body, style="Hub.TNotebook", height=80)
        tabs.grid(row=5, column=0, sticky="nsew", pady=(8, 0))
        frame, self.procs = tree(tabs, [("name", "Process", 150, "w", True), ("pid", "PID", 60, "e", False),
                                        ("vram", "VRAM", 75, "e", False), ("shared", "Shared", 75, "e", False),
                                        ("ram", "RAM", 75, "e", False)])
        tabs.add(frame, text="Processes")
        frame, self.events = tree(tabs, [("time", "Time", 70, "w", False), ("icon", "", 24, "w", False),
                                         ("text", "Event", 400, "w", True)])
        tabs.add(frame, text="Events")
        self.procs.tag_configure("other", foreground=theme.INK_2)
        for kind, (_, color) in EVENT_ICONS.items():
            self.events.tag_configure(kind, foreground=color if kind in ("load", "start") else theme.INK)

        self.foot = ttk.Label(body, text="", style="CardMuted.TLabel")
        self.foot.grid(row=6, column=0, sticky="w", pady=(4, 0))
        self._tips()
        self.after(500, self._tick)

    def _tips(self):
        tips = self.app.tips

        def latest():
            d = self.snapshot
            return (d["points"][-1], d["vram_total"], d["ram_total"], d["procs"]) if d else (None, 0, 0, [])

        tips.add(self.t_vram, lambda e: cards.vram(*latest()[:2]))
        tips.add(self.t_shared, lambda e: cards.shared(latest()[0], self.excess))
        tips.add(self.t_ram, lambda e: cards.ram(latest()[0], latest()[2]))
        tips.add(self.t_model, lambda e: cards.runners(latest()[0], readout.active_names(latest()[3])))
        tips.add(self.context, lambda e: cards.context(self.context.cget("text")))

        def segment(event):
            part = self.vram_bar.part_at(event.x, event.y)
            return cards.segment(part[0], part[1], part[3]) if part else None

        tips.add(self.vram_bar, segment)

    def stats_text(self):
        return readout.stats_line(self.snapshot, self.context.cget("text")) if self.snapshot else ""

    def open_csv(self):
        path = self.snapshot["log_path"] if self.snapshot else ""
        self.app.open_file(self.app.core.csv_path("memory", path))

    # ---- drawing
    def refresh(self):
        d = self.app.monitor.data()
        if d["error"]:
            self.foot.configure(text="Sampling error: " + d["error"])
        if not d["points"]:
            return
        self.snapshot = d
        p, V, R = d["points"][-1], d["vram_total"], d["ram_total"]
        excess = readout.shared_excess(self.app.runner, p, d["procs"])
        self.excess = excess
        level, head, detail = readout.status(p, V, R, excess)
        self.banner.set(LEVELS[level], head, detail)
        made = readout.tiles(p, V, R, excess, d["procs"])
        for key, tile in self.tiles.items():
            tile.set(*made[key])
        usage = self.app.usage.snapshot()
        self.vram_bar.set(readout.segments(p, d["procs"], usage, V), V)
        line = readout.context_line(usage)
        self.context.configure(text=line)
        if line:
            self.context.pack(fill="x", pady=(2, 0))
        else:
            self.context.pack_forget()
        self._draw_charts()

        rows = sorted(d["procs"], key=lambda r: (not r["llm"], -(r["vram"] + r["ram"])))
        fill(self.procs, [((r["name"] + ("" if r["llm"] else "  (other)"), r["pid"], fmt(r["vram"]),
                            fmt(r["shared"]), fmt(r["ram"])), () if r["llm"] else ("other",)) for r in rows])
        fill(self.events, [((hms(e["t"]), EVENT_ICONS[e["kind"]][0], e["text"]), (e["kind"],))
                            for e in reversed(d["events"])])
        if not d["error"]:
            self.foot.configure(text=f"{d['gpu']} · {readout.logging_to(d['log_path'])}")

    def _draw_charts(self):
        d = self.snapshot
        if not d:
            return
        now, interval = d["points"][-1]["t"], self.app.monitor.interval
        V, R = d["vram_total"], d["ram_total"]
        self.c_gpu.update_data(d["points"], self.window, now, V, f"{fmt(V)} VRAM limit", interval)
        self.c_ram.update_data(d["points"], self.window, now, R, f"{fmt(R)} installed", interval)
