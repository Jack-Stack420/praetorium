"""Traffic tab: four running totals over one row per request. Reads app.traffic (hub/traffic.py)."""
import tkinter as tk
from tkinter import ttk

from .. import cards, theme, usage
from ..pane import Pane
from ..tabtext import (NO_TOTALS, SHOWN, TRAFFIC_HEADINGS, request_cells as cells, requests_foot, tsv,
                       watching_line)
from .widgets import button, card, copy_button, fill, tiles_row, tree, wraps

LAYOUT = [("time", 70, "w", False), ("program", 170, "w", True), ("model", 210, "w", True),
          ("prompt", 125, "e", False), ("reply", 60, "e", False), ("read", 80, "e", False),
          ("write", 80, "e", False), ("secs", 65, "e", False), ("status", 85, "w", False)]
# the prompt column's heading has a hover card
COLUMNS = [(cid, heading + (" ⓘ" if cid == "prompt" else ""), width, anchor, stretch)
           for (cid, width, anchor, stretch), heading in zip(LAYOUT, TRAFFIC_HEADINGS, strict=True)]


class TrafficPane(Pane):
    card = False

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.version = None
        self.rows = []
        self.totals = dict(NO_TOTALS)
        self.llama_log, self.csv = None, ""
        accent = theme.TAB_COLORS["Traffic"]
        frame, self.tiles = tiles_row(self.body, [
            ("requests", "Requests this session", accent, False), ("programs", "Programs seen", accent, False),
            ("write_tps", "Last write speed", theme.SPEED, False), ("cancelled", "Cancelled", theme.WARNING, False)],
            bg=theme.PAGE)
        frame.pack(fill="x")

        outer, inside = card(self.body)
        outer.pack(fill="both", expand=True, pady=(12, 0))
        head = tk.Frame(inside, bg=theme.SURFACE)
        head.pack(fill="x", pady=(0, 8))
        tk.Label(head, text="Requests", bg=theme.SURFACE, fg=theme.INK,
                 font=theme.FONT_TITLE).pack(side="left")
        about = tk.Label(head, text="newest first" if theme.layout.stack else
                         "to llama-server and Ollama while Praetorium is open, newest first", bg=theme.SURFACE,
                         fg=theme.INK_2, font=theme.FONT_SMALL, anchor="w")
        self.btn_log = button(head, "Open server log", self.open_log)
        self.btn_log.pack(side="right")
        self.btn_csv = button(head, "Open requests CSV", self.open_csv)
        self.btn_csv.pack(side="right", padx=(0, 5))
        self.btn_copy = copy_button(head, "Copy table", self.table_text)
        self.btn_copy.pack(side="right", padx=(0, 5))
        about.pack(side="left", fill="x", expand=True, padx=(10, 0), pady=(4, 0))  # last: it gives way to the buttons

        self.foot = ttk.Label(inside, text="", style="CardMuted.TLabel")
        self.foot.pack(side="bottom", anchor="w", pady=(6, 0))
        self.watching = ttk.Label(inside, text="", style="CardMuted.TLabel")
        self.watching.pack(side="bottom", fill="x", pady=(6, 0))
        wraps(self.watching, 200, 8)
        frame, self.table = tree(inside, COLUMNS)  # the style comes from theme.apply
        frame.pack(fill="both", expand=True)
        self.table.tag_configure("running", foreground=accent)
        self.table.tag_configure("bad", foreground=theme.WARNING)

        for key, tile in self.tiles.items():
            app.tips.add(tile, lambda e, k=key: cards.traffic_tile(k, self.totals))
        app.tips.add(self.table, self._column_card)
        self.after(500, self._tick)

    def _column_card(self, event):
        """The card for the "Prompt (cached)" heading."""
        if self.table.identify_region(event.x, event.y) != "heading":
            return None
        if self.table.column(self.table.identify_column(event.x), "id") != "prompt":
            return None
        return cards.prompt_column(next((r for r in self.rows if r["cached"] is not None), None))

    def table_text(self):
        if not self.rows:
            return ""
        return tsv(TRAFFIC_HEADINGS, [cells(r) for r in self.rows[:SHOWN]])

    def open_csv(self):
        self.app.open_file(self.app.core.csv_path("requests", self.csv))

    def open_log(self):
        """The running llama-server's log, else Ollama's."""
        self.app.open_file(self.llama_log or usage.OLLAMA_LOG)

    def _tick(self):
        if self.winfo_viewable():
            self.refresh()
        self.after(500, self._tick)

    def on_show(self):
        self.version = None
        self.refresh()

    def refresh(self):
        d = self.app.traffic.data()
        if d["version"] != self.version:
            self.version = d["version"]
            self.rows = d["rows"]
            fill(self.table, [(cells(r), ("running",) if r["status"] == "running"
                               else () if r["status"] == "ok" else ("bad",)) for r in d["rows"][:SHOWN]])
        t = self.totals = d.get("totals", NO_TOTALS)
        self.tiles["requests"].set(f"{t['requests']:,}")
        self.tiles["programs"].set(f"{len(t['programs']):,}")
        speed = t["write_tps"]
        self.tiles["write_tps"].set("-" if speed is None else f"{speed:.1f}", unit="tok/s")
        self.tiles["cancelled"].set(f"{t['cancelled']:,}")
        log = self.llama_log = d["llama_log"]
        self.csv = d["log_path"]
        self.watching.configure(text=watching_line(log))
        self.foot.configure(text=requests_foot(d))
