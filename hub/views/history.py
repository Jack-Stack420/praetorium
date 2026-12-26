"""History tab (Classic only): one day, or the totals of the last 7 or 30 days with a line per day, added
up from the logs by hub/history.py on a thread of its own.
Nothing is read until the tab is opened (or Refresh is pressed), or, with the Hub left open, a few minutes
after midnight; nothing at startup. No model is loaded here."""
import datetime as dt
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from .. import history, theme
from ..pane import Pane
from ..system import LINUX
from .widgets import button, card, fill, tree

NONE = "not recorded"
ADDING = "Adding up…"
EMPTY_DAY = "Nothing was recorded for this day."
# (id, heading, width, anchor, stretch)
MODELS = [("model", "Model", 300, "w", True), ("server", "Server", 80, "w", False),
          ("loaded", "Loaded", 100, "e", False), ("answering", "Answering", 100, "e", False),
          ("speed", "Write speed", 170, "e", False)]
AGENTS = [("agent", "Agent", 200, "w", True), ("runs", "Runs", 60, "e", False),
          ("input", "Input tokens", 110, "e", False), ("cw", "Cache write", 110, "e", False),
          ("cr", "Cache read", 120, "e", False), ("output", "Output tokens", 110, "e", False)]
BUSY = [("what", "Use", 150, "w", True), ("avg", "Average", 70, "e", False), ("max", "Highest", 70, "e", False)]
HOT = [("what", "Temperature", 120, "w", True), ("max", "Highest", 65, "e", False)]
PROGRAMS = [("program", "Program", 180, "w", True), ("requests", "Requests", 70, "e", False)]
AFTER_MIDNIGHT = 300  # seconds past midnight before the day that ended is added up
SPANS = ((1, "One day"), (7, "Last 7 days"), (30, "Last 30 days"))
CLICK = "Click a day to open it."
# the range views' tables, narrower so they fit side by side
TOTAL_MODELS = [("model", "Model", 190, "w", True), ("server", "Server", 70, "w", False),
                ("loaded", "Loaded", 85, "e", False), ("answering", "Answering", 80, "e", False),
                ("speed", "Write speed", 150, "e", False)]
TOTAL_PROGRAMS = [("program", "Program", 140, "w", True), ("requests", "Requests", 65, "e", False)]
DRIVE_COLUMNS = [f"d{i}" for i in range(history.DISKS)]
# the range views' hardware table: a column for each part
PARTS = [("what", "", 90, "w", False), ("cpu", "CPU", 140, "e", True), ("ram", "RAM", 90, "e", True),
         ("gpu", "GPU", 90, "e", True), ("vram", "VRAM", 90, "e", True)] \
    + [(c, f"Drive {i}", 85, "e", True) for i, c in enumerate(DRIVE_COLUMNS)] \
    + [("board", "Motherboard", 90, "e", True)]
# the same table turned on its side, for a narrow layout: a line for each part
PARTS_DOWN = [("what", "Part", 130, "w", True), ("avg", "Average use", 130, "e", True), ("max", "Highest use", 130, "e", True),
              ("hot", "Hottest", 170, "e", True)]
DAYS = [(f"c{i}", name, {0: 130, 1: 120}.get(i, 100), "w" if i == 0 else "e", i == 0)
        for i, name in enumerate(history.DAY_COLUMNS)]

DAYS_NARROW = [(cid, name, {0: 90, 4: 85, 5: 75}.get(i, width), *rest) for i, (cid, name, width, *rest) in enumerate(DAYS)]


# ---- wording (no widgets)
def day_name(day, today):
    text = f"{day:%a} {day.day} {day:%b %Y}"
    return f"Today so far ({text})" if day == today else text


def day_width(font):
    """A label's width, in the characters Tk counts (zeros), that fits every day_name() in `font`. Measured, so
    it holds at any text size, and the same for every day, so the buttons beside the label stay put."""
    first = dt.date(2028, 1, 1)  # a year has every weekday with every month and a day of two digits
    names = (day_name(day, day) for day in (first + dt.timedelta(days=i) for i in range(366)))
    return -(-max(map(font.measure, names)) // font.measure("0"))


def model_rows(summary):
    rows = []
    for m in summary["models"] or []:
        speed = NONE if m["write_tps"] is None else f"{m['write_tps']:g} tok/s" \
            + (" (run record)" if m["from_run_record"] else "")
        rows.append((m["name"], m["server"], history.duration(m["loaded_s"]), history.duration(m["answering_s"]),
                     speed))
    return rows


def agent_rows(summary):
    rows = [(name, f"{a['runs']:,}", *(f"{a[k]:,}" for k in ("input", "cache_write", "cache_read", "output")))
            for name, a in (summary["agents"] or {}).items()]
    return sorted(rows + [(name, "none", "", "", "", "") for name in history.idle_agents(summary)])


def agent_note(summary):
    found = (summary["agents"] or {}).values()
    parts = []
    if found:
        parts.append(f"{sum(a['from_hub_list'] for a in found)} runs from Praetorium's list, "
                     f"{sum(a['from_agent_logs'] for a in found)} from the agents' own logs")
    parts += [f"Couldn't read: {name}" for name in (summary.get("agent_notes") or {}).get("unread") or []]
    return " · ".join(parts)


def _stat(stat, unit, scale=1.0):
    if not stat:
        return NONE, NONE
    return tuple(f"{stat[k] / scale:.1f} {unit}" for k in ("avg", "max"))


def shows_gpu(summary, live):
    """Whether the graphics chip has a place here: this computer's can be read, or that day's could."""
    hw = summary["hardware"]
    return bool(live or hw["gpu_pct"] or hw["temps"].get("gpu_c") is not None or (hw["vram_used_mb"] or {}).get("max"))


def busy_rows(summary, live=True, memory="VRAM"):
    hw = summary["hardware"]
    total = f" (of {hw['ram_total_mb'] / 1024:.1f} GB)" if hw["ram_total_mb"] else ""
    rows = [("CPU busy", *_stat(hw["cpu_pct"], "%")),
            ("RAM used" + total, *_stat(hw["ram_used_mb"], "GB", 1024))]
    if shows_gpu(summary, live):
        rows += [("GPU busy", *_stat(hw["gpu_pct"], "%")), (f"{memory} used", *_stat(hw["vram_used_mb"], "GB", 1024))]
    drives = history.drives(hw)
    rows += [(f"Drive {i} busy", *_stat(hw["disk_busy_pct"].get(i), "%")) for i in drives]
    return rows if drives else rows + [("Drives busy", NONE, NONE)]


def temp_rows(summary, live=True):
    return [(label, NONE if value is None else f"{value:g} °C")
            for label, value in history.temperatures(summary["hardware"])
            if (label != "GPU" or shows_gpu(summary, live)) and not (LINUX and value is None)]


def hardware_title(summary):
    open_s = summary and summary["hub_open_s"]
    return "Hardware" + (f" · over the {history.duration(open_s)} Praetorium was open" if open_s else "")


def traffic_line(summary):
    t = summary["traffic"]
    if not t:
        return NONE
    return f"{t['requests']} request{'' if t['requests'] == 1 else 's'} · {t['cancelled']} cancelled · " \
           f"{t['failed']} failed"


def program_rows(summary):
    return [(name, str(count)) for name, count in ((summary["traffic"] or {}).get("programs") or {}).items()]


def part_columns(summary, live=True):
    """The columns of PARTS to show: only drives with readings; one "not recorded" column if none."""
    drives = history.drives(summary["hardware"]) or ["0"]
    return ["what", "cpu", "ram"] + (["gpu", "vram"] if shows_gpu(summary, live) else []) + [f"d{i}" for i in drives] + ["board"]


def part_rows(summary):
    """Average use, highest use and hottest, as the values of all the PARTS columns."""
    hw = summary["hardware"]
    temps = hw["temps"]

    def degrees(key):
        return NONE if temps.get(key) is None else f"{temps[key]:g} °C"

    use = [_stat(hw["cpu_pct"], "%"), _stat(hw["ram_used_mb"], "GB", 1024), _stat(hw["gpu_pct"], "%"),
           _stat(hw["vram_used_mb"], "GB", 1024)] \
        + [_stat(hw["disk_busy_pct"].get(str(i)), "%") for i in range(history.DISKS)]
    cpu = degrees("cpu_package_c")
    if temps.get("cpu_hottest_core_c") is not None:
        cpu += f" (core {temps['cpu_hottest_core_c']:g})"
    hot = [cpu, degrees("ram_stick_c"), degrees("gpu_c"), ""] \
        + [degrees(f"disk{i}_c") for i in range(history.DISKS)] + [degrees("board_c")]
    return [("Average use", *(u[0] for u in use), ""), ("Highest use", *(u[1] for u in use), ""),
            ("Hottest", *hot)]


def parts_down(summary, live=True):
    """part_rows() of the parts part_columns() names, turned on its side."""
    ids, wanted, found = [c[0] for c in PARTS], part_columns(summary, live)[1:], part_rows(summary)
    return [(heading, *(row[ids.index(cid)] for row in found)) for cid, heading, *_ in PARTS if cid in wanted]


def range_name(dates):
    first, last = dates[-1], dates[0]
    return f"{first.day} {first:%b} – {last.day} {last:%b %Y}"


def open_title(total, count):
    if total["hub_open_s"] is None:
        return "Hardware · Praetorium was not open"
    return f"Hardware · over the {history.duration(total['hub_open_s'])} Praetorium was open " \
           f"({total['hub_days']} of {count} days)"


def added_up(summary):
    built = summary.get("built")
    if not built:
        return ""
    at = dt.datetime.fromtimestamp(built)
    return f"Added up {at.day} {at:%b} at {at:%H:%M}."


# ---- the tab
class HistoryPane(Pane):
    title = "History"
    subtitle = ""

    def __init__(self, parent, app, worker=None):
        super().__init__(parent, app)
        self.worker = worker or history.Worker()
        self.graphics = app.core.machine.graphics
        self.days = {}  # date text -> summary
        self.day = None  # the date shown; None: today, whichever that is
        self.span = 1  # days shown: one of SPANS
        self.adding = False
        self.error = ""
        self._timer = None
        self._built_for = self.today()  # so nothing is added up at startup

        self.btn_refresh = button(self.head, "Refresh", self.refresh)
        self.btn_refresh.pack(side="right")
        self.btn_next = button(self.head, "›", lambda: self.step(1))
        self.btn_next.pack(side="right", padx=(0, 10))
        self.when = ttk.Label(self.head, style="Card.TLabel", font=theme.FONT_BOLD, anchor="center",
                              width=day_width(tkfont.Font(self, font=theme.FONT_BOLD)))
        self.when.pack(side="right", padx=4)
        self.btn_prev = button(self.head, "‹", lambda: self.step(-1))
        self.btn_prev.pack(side="right")

        self.span_buttons = {}
        for span, text in SPANS:
            b = self.span_buttons[span] = button(self.head, text, lambda s=span: self.set_span(s))
            b.pack(side="left", padx=(14 if span == 1 else 0, 2))

        self.foot = tk.Label(self.body, bg=theme.SURFACE, fg=theme.INK_2, font=theme.FONT_SMALL, anchor="w")
        self.foot.pack(side="bottom", fill="x", pady=(4, 0))
        grid = self.one_day = ttk.Frame(self.body, style="Card.TFrame")
        grid.pack(fill="both", expand=True)
        grid.columnconfigure(0, weight=3, uniform="history")
        grid.columnconfigure(1, weight=2, uniform="history")
        down = theme.layout.stack  # narrow and tall: every table gets the whole width
        for row, weight in enumerate((3, 2, 5) + ((2,) if down else ())):
            grid.rowconfigure(row, weight=weight)

        def section(title, row, column=0, span=2):
            return self._section(grid, title, row, column, span)

        table = self._table
        inside, _ = section("Models", 0)
        self.models = table(inside, MODELS, 3)
        inside, _ = section("Agents", 1)
        self.note = ttk.Label(inside, style="CardMuted.TLabel")
        self.note.pack(side="bottom", anchor="w")
        self.agents = table(inside, AGENTS, 2)
        inside, self.hardware_label = section("Hardware", 2, 0, 2 if down else 1)
        self.busy = table(inside, BUSY, 6, side="left")
        self.hot = table(inside, HOT, 7, side="left", padx=(8, 0))
        inside, _ = section("Traffic", 3) if down else section("Traffic", 2, 1, 1)
        self.traffic = ttk.Label(inside, style="CardMuted.TLabel")
        self.traffic.pack(anchor="w")
        self.programs = table(inside, PROGRAMS, 3)
        self._build_range()
        self._draw()

    def _section(self, grid, title, row, column=0, span=2):
        frame, inside = card(grid, padx=8, pady=4, top=theme.TAB_COLORS["History"])
        frame.grid(row=row, column=column, columnspan=span, sticky="nsew",
                   padx=(8 if column else 0, 0), pady=(8 if row else 0, 0))
        label = ttk.Label(inside, text=title, style="Card.TLabel", font=theme.FONT_SMALL_BOLD)
        label.pack(anchor="w", pady=(0, 2))
        return inside, label

    @staticmethod
    def _table(inside, columns, rows, select=False, **pack):
        holder, made = tree(inside, columns, select=select)
        made.configure(height=rows)
        holder.pack(**dict({"fill": "both", "expand": True}, **pack))
        return made

    def _build_range(self):
        """The 7 and 30 day views: totals at the top, then a line per day, which takes what height is left."""
        grid = self.range = ttk.Frame(self.body, style="Card.TFrame")
        grid.columnconfigure(0, weight=7, uniform="range")
        grid.columnconfigure(1, weight=3, uniform="range")
        down = theme.layout.stack
        grid.rowconfigure(4 if down else 3, weight=1)
        inside, _ = self._section(grid, "Models", 0, 0, 2 if down else 1)
        self.total_models = self._table(inside, TOTAL_MODELS, 3)
        inside, self.total_traffic = self._section(grid, "Traffic", *((1, 0, 2) if down else (0, 1, 1)))
        self.total_programs = self._table(inside, TOTAL_PROGRAMS, 3)
        inside, self.total_agents_label = self._section(grid, "Agents", 1 + down)
        self.total_agents = self._table(inside, AGENTS, 2)
        inside, self.total_hardware_label = self._section(grid, "Hardware", 2 + down)
        self.parts = self._table(inside, PARTS_DOWN, 8) if down else self._table(inside, PARTS, 3)
        frame, inside = card(grid, padx=8, pady=4, top=theme.TAB_COLORS["History"])
        frame.grid(row=3 + down, column=0, columnspan=2, sticky="nsew", pady=(8, 0))
        self.day_table = self._table(inside, DAYS_NARROW if down else DAYS, 3, select=True)
        self.day_table.configure(cursor="hand2")
        self.day_table.bind("<ButtonRelease-1>", self._click)

    # ---- which day
    def today(self):
        return dt.date.fromtimestamp(self.worker.clock())

    def shown(self):
        return self.day or self.today()

    def earliest(self):
        return min([dt.date.fromisoformat(d) for d in self.days] + [self.today()])

    def step(self, by):
        day = min(max(self.shown() + dt.timedelta(days=by), self.earliest()), self.today())
        self.day = None if day == self.today() else day
        self._draw()

    def set_span(self, span):
        self.span = span
        (self.range if span == 1 else self.one_day).pack_forget()
        (self.one_day if span == 1 else self.range).pack(fill="both", expand=True)
        self._draw()

    def kept(self):
        """The worker goes along: it may be adding up right now, and only one may write the finished days."""
        return self.worker, self.days, self.day, self.span, self.adding, self.error, self._built_for

    def resume(self, kept):
        self.worker, self.days, self.day, span, self.adding, self.error, self._built_for = kept
        if self.adding and self._timer is None:
            self._timer = self.after(100, self._poll)
        self.set_span(span)

    def _click(self, event):
        if self.day_table.identify_region(event.x, event.y) == "cell":
            self.open_day(self.day_table.identify_row(event.y))

    def open_day(self, date):
        day = dt.date.fromisoformat(date)
        self.day = None if day == self.today() else day
        self.day_table.selection_set(())
        self.set_span(1)

    # ---- adding up
    def on_show(self):
        self.refresh()
        self._draw()

    def refresh(self):
        self._start(True)
        self._draw()

    def _start(self, today_too):
        self.error = ""
        self.adding = True
        self.worker.ask(today_too)
        if self._timer is None:
            self._timer = self.after(100, self._poll)

    def on_tick(self):
        """Once a second, whichever tab shows: the midnight build. (Looked at by the date rather than
        set as one long timer, which a PC that slept would throw off.)"""
        day = dt.date.fromtimestamp(self.worker.clock() - AFTER_MIDNIGHT)
        if day > self._built_for:
            self._built_for = day
            showing = bool(self.winfo_viewable())
            self._start(showing)  # today only if someone is looking
            if showing:
                self._draw()

    def _poll(self):
        self._timer = None
        changed = self.take()
        if changed and self.winfo_viewable():  # a hidden tab catches up in on_show
            self._draw()
        if self.adding:
            self._timer = self.after(100, self._poll)

    def take(self):
        """What the worker has sent. True if there was anything."""
        changed = False
        while not self.worker.events.empty():
            event = self.worker.events.get()
            changed = True
            if event[0] == "stored":
                self.days.update(event[1])
            elif event[0] == "day":
                self.days[event[1]] = event[2]
            elif event[0] == "error":
                self.error = f"Couldn't add up ({event[1]}). Press Refresh to try again."
            else:
                self.adding = self.worker.busy
        return changed

    # ---- drawing
    def _draw(self):
        for span, b in self.span_buttons.items():
            b.configure(style="SegOn.TButton" if span == self.span else "Seg.TButton")
        self.btn_refresh.state(["disabled"] if self.adding else ["!disabled"])
        if self.span == 1:
            self._draw_day()
        else:
            self._draw_range()

    def _say(self, quiet):
        """The line under the tables: an error, that it is adding up, or `quiet`."""
        text = self.error or (ADDING if self.adding else quiet)
        self.foot.configure(text=text, fg=theme.WARNING if self.error else theme.INK_2)

    def _fill(self, table, found, empty_is_fine=False):
        if not found and not empty_is_fine:
            found = [(ADDING if self.adding else NONE, *[""] * (len(table.cget("columns")) - 1))]
        fill(table, [(r, ()) for r in found])

    def _draw_range(self):
        dates, live = history.last_days(self.today(), self.span), self.graphics.live
        have = [self.days[d.isoformat()] for d in reversed(dates) if d.isoformat() in self.days]
        total = history.combine(have) if have else None
        self.when.configure(text=range_name(dates))
        self.btn_prev.state(["disabled"])
        self.btn_next.state(["disabled"])
        self._fill(self.total_models, model_rows(total) if total else [])
        self._fill(self.total_agents, agent_rows(total) if total else [])
        self._fill(self.total_programs, program_rows(total) if total else [], bool(total))
        note = agent_note(total) if total else ""
        self.total_agents_label.configure(text="Agents" + (f" · {note}" if note else ""))
        self.total_traffic.configure(text="Traffic" + (f" · {traffic_line(total)}" if total else ""))
        self.total_hardware_label.configure(text=open_title(total, self.span) if total else "Hardware")
        if theme.layout.stack:
            self._fill(self.parts, parts_down(total, live) if total else [])
        else:
            self.parts.configure(displaycolumns=part_columns(total, live) if total else "#all")
            self.parts.fit()
            self._fill(self.parts, part_rows(total) if total else [])
        waiting = ADDING if self.adding else NONE
        if not live:
            keep = any(s["hardware"]["temps"].get("gpu_c") is not None for s in have)
            self.day_table.configure(displaycolumns=[c[0] for c in DAYS if keep or c[1] != "Hottest GPU"])
            self.day_table.fit()
        fill(self.day_table, [(history.day_line(d, self.days.get(d.isoformat()), waiting), ()) for d in dates],
             keys=[d.isoformat() for d in dates])
        missing = len(dates) - len(have)
        self._say(CLICK + (f" {missing} days have no figures and are not in the totals." if missing else ""))

    def _draw_day(self):
        day, today = self.shown(), self.today()
        summary = self.days.get(day.isoformat())
        self.when.configure(text=day_name(day, today))
        self.btn_prev.state(["!disabled"] if day > self.earliest() else ["disabled"])
        self.btn_next.state(["!disabled"] if day < today else ["disabled"])
        self.note.configure(text=agent_note(summary) if summary else "")
        self.hardware_label.configure(text=hardware_title(summary))
        self.traffic.configure(text=traffic_line(summary) if summary else "")
        live = self.graphics.live

        def busy(s):
            return busy_rows(s, live, "GPU memory" if self.graphics.builtin else "VRAM")

        def hot(s):
            return temp_rows(s, live)

        for table, rows in ((self.models, model_rows), (self.agents, agent_rows), (self.busy, busy), (self.hot, hot),
                            (self.programs, program_rows)):
            self._fill(table, rows(summary) if summary else [], bool(summary) and table is self.programs)
        self._say(added_up(summary) if summary else EMPTY_DAY)
