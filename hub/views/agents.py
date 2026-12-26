"""Agents tab: a card each for Claude Code and Codex, the sessions and the latest runs.
Reads app.agents (hub/agents.py)."""
import os
import time
import tkinter as tk

from .. import cards, theme
from ..agents import CSV_NAME
from ..pane import Pane
from ..sampler import LOG_DIR
from ..tabtext import (ACTIVE, LOG_FOLDERS, RUN_HEADINGS, agents_foot, budget_used, claude_refusal, clock,
                       codex_line, codex_reading_sub, codex_readings, run_cells, session_cells,
                       sessions_pill, tsv)
from .widgets import button, card, copy_button, fill, tiles_row, tree

SESSION_COLUMNS = [("agent", "Agent", 90, "w", False), ("project", "Project folder", 200, "w", True), ("id", "Session", 70, "w", False),
                   ("state", "State", 70, "w", False), ("model", "Model", 150, "w", True),
                   ("run", "Current run", 85, "e", False), ("today", "Tokens today", 100, "e", False),
                   ("last", "Last activity", 90, "e", False)]
RUN_LAYOUT = [("ended", 90, "w", False), ("agent", 90, "w", False), ("project", 180, "w", True),
              ("id", 70, "w", False), ("model", 140, "w", True), ("took", 65, "e", False), ("output", 80, "e", False),
              ("tokens", 100, "e", False), ("result", 150, "w", False)]
RUN_COLUMNS = [(cid, heading, width, anchor, stretch)
               for (cid, width, anchor, stretch), heading in zip(RUN_LAYOUT, RUN_HEADINGS, strict=True)]


def _label(parent, text="", font=theme.FONT_SMALL, fg=None, **kw):
    return tk.Label(parent, text=text, bg=theme.SURFACE, fg=fg or theme.INK_2, font=font, anchor="w", **kw)


class AgentsPane(Pane):
    card = False

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.data = None
        self.session_ids = {}  # table row -> full session id
        self.run_rows = []
        body = self.body
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=2)
        body.rowconfigure(2, weight=3)

        top = tk.Frame(body, bg=theme.PAGE)
        top.grid(row=0, column=0, sticky="ew")
        for i in range(1 if theme.layout.stack else 2):
            top.columnconfigure(i, weight=1, uniform="agents")

        claude = self._agent_card(top, 0, "Claude Code", theme.TAB_COLORS["Agents"], [
            ("tokens", "Tokens today", theme.TAB_COLORS["Agents"], False), ("window", "5-hour window (est.)", theme.TAB_COLORS["Agents"], True),
            ("budget", "Token budget", theme.TAB_COLORS["Agents"], True)])
        self.claude_pill, self.claude_tiles, self.claude_line = claude
        codex = self._agent_card(top, 1, "Codex", theme.TEAL, [
            ("5-hour", "5-hour limit", theme.TEAL, True), ("weekly", "Weekly limit", theme.TEAL, True)])
        self.codex_pill, self.codex_tiles, self.codex_line = codex

        inside, head = self._table_card(body, 1, "Sessions", "")
        self.btn_id = copy_button(head, "Copy session id", self.session_id)
        self.btn_id.pack(side="right")
        frame, self.sessions = tree(inside, SESSION_COLUMNS, select=True)
        frame.pack(fill="both", expand=True)

        inside, head = self._table_card(body, 2, "Latest runs",
                                        "from a prompt until it finishes, fails or is stopped · last 7 days")
        self.btn_csv = button(head, "Open runs CSV", self.open_csv)
        self.btn_csv.pack(side="right")
        self.btn_copy = copy_button(head, "Copy table", self.runs_text)
        self.btn_copy.pack(side="right", padx=(0, 5))
        frame, self.runs = tree(inside, RUN_COLUMNS)
        frame.pack(fill="both", expand=True)
        self.sessions.tag_configure("active", foreground=theme.TAB_COLORS["Agents"])
        self.sessions.tag_configure("closed", foreground=theme.INK_2)
        self.runs.tag_configure("bad", foreground=theme.WARNING)

        self.foot = tk.Label(body, text="", bg=theme.PAGE, fg=theme.INK_2, font=theme.FONT_SMALL, anchor="w")
        self.foot.grid(row=3, column=0, sticky="ew", pady=(4, 0))
        self._tips()
        self.after(500, self._tick)

    def _agent_card(self, parent, column, name, color, tiles):
        outer, inside = card(parent, pady=8, top=color)
        if theme.layout.stack:
            outer.grid(row=column, column=0, sticky="nsew", pady=(0 if column == 0 else 10, 0))
        else:
            outer.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 12, 0))
        head = tk.Frame(inside, bg=theme.SURFACE)
        head.pack(fill="x", pady=(0, 6))
        _label(head, name, theme.FONT_TITLE, theme.INK).pack(side="left")
        pill = _label(head, "reading the logs…")
        pill.pack(side="left", padx=(10, 0), pady=(4, 0))
        button(head, "Open logs folder", lambda: self.app.open_folder(LOG_FOLDERS[name])).pack(side="right")
        frame, made = tiles_row(inside, tiles)
        frame.pack(fill="x")
        line = _label(inside)
        line.pack(fill="x", pady=(6, 0))
        return pill, made, line

    def _table_card(self, parent, row, title, note):
        outer, inside = card(parent, pady=8)
        outer.grid(row=row, column=0, sticky="nsew", pady=(10, 0))
        head = tk.Frame(inside, bg=theme.SURFACE)
        head.pack(fill="x", pady=(0, 6))
        _label(head, title, theme.FONT_BOLD, theme.INK).pack(side="left")
        _label(head, note).pack(side="left", padx=(10, 0))
        return inside, head

    def _tips(self):
        tips = self.app.tips

        def of(agent):
            return self.data[agent] if self.data and self.data["ready"] else None

        def claude(key):
            c = of("claude")
            if not c:
                return None
            if key == "tokens":
                return cards.tokens_today("Claude Code", c["today_tokens"])
            return cards.window(c) if key == "window" else cards.budget(c)

        for key, tile in self.claude_tiles.items():
            tips.add(tile, lambda e, k=key: claude(k))
        for key, tile in self.codex_tiles.items():
            tips.add(tile, lambda e, k=key: cards.codex_limit(
                k, codex_readings(of("codex"))[k], self.app.core.settings) if of("codex") else None)

    # ---- buttons
    def session_id(self):
        selected = self.sessions.selection()
        return self.session_ids.get(selected[0], "") if selected else ""

    def runs_text(self):
        now = time.time()
        return tsv(RUN_HEADINGS, [run_cells(r, now) for r in self.run_rows]) if self.run_rows else ""

    def open_csv(self):
        self.app.open_file(os.path.join(LOG_DIR, CSV_NAME))

    # ---- drawing
    def _tick(self):
        if self.winfo_viewable():
            self.refresh()
        self.after(1000, self._tick)

    def on_show(self):
        self.refresh()

    def refresh(self):
        d = self.data = self.app.agents.data()
        now = time.time()
        if d["ready"]:
            self._claude(d, now)
            self._codex(d, now)
            keys = [f"{s['agent']}/{s['session']}" for s in d["sessions"]]
            self.session_ids = {key: s["session"] for key, s in zip(keys, d["sessions"])}
            fill(self.sessions, [(session_cells(s, now), ("active",) if s["state"] in ACTIVE
                                  else ("closed",) if s["state"] == "closed" else ()) for s in d["sessions"]],
                 keys)
            self.run_rows = d["runs"]
            fill(self.runs, [(run_cells(r, now), () if r["result"] == "ok" else ("bad",)) for r in d["runs"]])
        self.foot.configure(text=agents_foot(d))

    def _claude(self, d, now):
        c = d["claude"]
        self.claude_pill.configure(text=sessions_pill(d["sessions"], "Claude Code"))
        self.claude_tiles["tokens"].set(f"{sum(c['today_tokens'].values()):,}", "since midnight")
        window = c["window"]
        if window:
            self.claude_tiles["window"].set(
                f"ends ~{clock(window[1], now)}", f"{sum(c['window_tokens'].values()):,} tokens",
                (now - window[0]) / (window[1] - window[0]))
        else:
            self.claude_tiles["window"].set("none open", "no use in the last window")
        budget = c["budget"]
        used = budget_used(c)
        if budget:
            self.claude_tiles["budget"].set(f"{used * 100 / budget:.0f}%", f"{used:,} of {int(budget):,}",
                                            used / budget)
        else:
            self.claude_tiles["budget"].set("off", "set it in Settings")
        self.claude_line.configure(text=claude_refusal(c, now))

    def _codex(self, d, now):
        c = d["codex"]
        self.codex_pill.configure(text=sessions_pill(d["sessions"], "Codex") if c["limits"]
                                  else "none logged in the last 7 days")
        for name, w in codex_readings(c).items():
            tile = self.codex_tiles[name]
            if w is None:
                tile.set("-", "no reading in 7 days")
                continue
            sub = codex_reading_sub(c, w, now)
            tile.set(f"{w['used']:.0f}%", sub, w["used"] / 100)
        self.codex_line.configure(text=codex_line(c, now))
