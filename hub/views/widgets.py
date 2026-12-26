"""Square building blocks shared by the tabs: cards, banners, tiles, tables, copy buttons and the
controls above a pane's charts."""
import math
import tkinter as tk
from tkinter import ttk

from .. import theme

WINDOWS = [("1 min", 60), ("5 min", 300), ("15 min", 900), ("1 hour", 3600)]  # the charts' ranges


def card(parent, padx=14, pady=12, top=None):
    """A framed card; `top` is the colour of a stripe along its top edge. Returns (frame, inside)."""
    frame = tk.Frame(parent, bg=theme.SURFACE, highlightthickness=1, highlightbackground=theme.BORDER,
                     highlightcolor=theme.BORDER)
    if top:
        tk.Frame(frame, bg=top, height=3).pack(fill="x")
    inside = tk.Frame(frame, bg=theme.SURFACE, padx=padx, pady=pady)
    inside.pack(fill="both", expand=True)
    return frame, inside


def ellipsize(font, text, width):
    """`text` cut to at most `width` pixels in `font` (a tkinter.font.Font)."""
    if font.measure(text) <= width:
        return text
    while text and font.measure(text + "…") > width:
        text = text[:-1]
    return text.rstrip() + "…"


def wraps(label, least=100, less=4):
    """`label` (which fills its place) wraps at the width it gets. It asks for no width of its own: text asking for its
    full width and then wrapping makes the columns beside it swap a pixel for ever, at the wrong window size."""
    label.configure(width=1)
    label.bind("<Configure>", lambda e: label.configure(wraplength=max(least, e.width - less)))


class Banner(tk.Frame):
    """One status line with a square dot, tinted by how serious it is."""

    def __init__(self, parent):
        super().__init__(parent, highlightthickness=1)
        self.dot = tk.Frame(self, width=9, height=9)
        self.dot.pack(side="left", padx=(12, 8), pady=12, anchor="n")
        self.label = tk.Label(self, font=theme.FONT_SMALL, anchor="w", justify="left", fg=theme.INK)
        self.label.pack(side="left", fill="x", expand=True, padx=(0, 8), pady=6)
        wraps(self.label, less=8)
        self.set(theme.INK_2, "Waiting for data…")

    def set(self, color, head, detail=""):
        background, edge = theme.TINTS.get(color, (theme.SURFACE_2, theme.BUTTON_BORDER))
        self.configure(bg=background, highlightbackground=edge, highlightcolor=edge)
        self.dot.configure(bg=color)
        self.label.configure(bg=background, text=f"{head} {detail}".strip())
        self.text = self.label.cget("text")


class Tile(tk.Frame):
    """A number with a coloured top edge, an optional meter and a line under it."""

    def __init__(self, parent, label, color, meter=True):
        super().__init__(parent, bg=theme.SURFACE_2)
        tk.Frame(self, bg=color, height=3).pack(fill="x")
        inside = tk.Frame(self, bg=theme.SURFACE_2, padx=9, pady=6)
        inside.pack(fill="both", expand=True)
        self.label = tk.Label(inside, text=label.upper(), bg=theme.SURFACE_2, fg=theme.INK_2,
                              font=theme.FONT_LABEL, anchor="w")
        self.label.pack(fill="x")
        row = tk.Frame(inside, bg=theme.SURFACE_2)
        row.pack(fill="x")
        self.big = tk.Label(row, text="-", bg=theme.SURFACE_2, fg=theme.INK, font=theme.FONT_BIG,
                            padx=0)
        self.big.pack(side="left")
        self.unit = tk.Label(row, text="", bg=theme.SURFACE_2, fg=theme.INK_2, font=theme.FONT_SMALL, padx=0)
        self.unit.pack(side="left", padx=(4, 0), pady=(5, 0))
        self.color, self.fraction = color, 0
        self.meter = None
        if meter:
            self.meter = tk.Canvas(inside, height=5, width=10, bg=theme.BORDER, highlightthickness=0)
            self.meter.pack(fill="x", pady=(2, 3))
            self.meter.bind("<Configure>", lambda e: self._draw_meter())
        self.sub = tk.Label(inside, text="", bg=theme.SURFACE_2, fg=theme.INK_2, font=("Segoe UI", 8),
                            anchor="w", justify="left")
        self.sub.pack(fill="x")
        wraps(self.sub, 60)

    def set(self, big, sub="", fraction=0, unit=""):
        self.big.configure(text=big)
        self.unit.configure(text=unit)
        self.sub.configure(text=sub)
        self.fraction = max(0, min(1, fraction))
        if self.meter:
            self._draw_meter()

    def _draw_meter(self):
        self.meter.delete("all")
        self.meter.create_rectangle(0, 0, self.meter.winfo_width() * self.fraction, 6, fill=self.color,
                                    outline="")


def tiles_row(parent, specs, bg=None):
    """specs: (key, label, colour, meter?). Returns (frame, {key: Tile}) with equal widths."""
    frame = tk.Frame(parent, bg=bg or theme.SURFACE)
    made, across = {}, theme.layout.tiles
    if len(specs) == across + 1:  # squeezed in, not alone on a second row
        across += 1
    for i, (key, label, color, meter) in enumerate(specs):
        tile = made[key] = Tile(frame, label, color, meter)
        row, column = divmod(i, across)
        tile.grid(row=row, column=column, sticky="nsew", padx=(8 if column else 0, 0), pady=(8 if row else 0, 0))
        frame.columnconfigure(column, weight=1, uniform="tiles")
    return frame, made


def tree(parent, columns, select=False):
    """A dark table with a scrollbar. columns: (id, heading, width, anchor, stretch)."""
    grown = theme.scale(parent)
    columns = [(cid, heading, round(width * grown), *rest) for cid, heading, width, *rest in columns]
    frame = tk.Frame(parent, bg=theme.SURFACE)
    table = ttk.Treeview(frame, columns=[c[0] for c in columns], show="headings", height=3,
                         style="Hub.Treeview", selectmode="browse" if select else "none")
    for cid, heading, width, anchor, stretch in columns:
        table.heading(cid, text=heading, anchor=anchor)
        table.column(cid, width=width, minwidth=round(40 * grown), anchor=anchor, stretch=stretch)

    narrowed = False

    def fit(event=None):
        """Tk doesn't narrow columns that are too wide at first: here the stretching ones give way, then all. Call it
        after a change of displaycolumns."""
        nonlocal narrowed
        room = event.width if event else table.winfo_width()
        if room <= 1:  # not laid out yet
            return
        shown = [str(c) for c in table.cget("displaycolumns")]
        widths = {c[0]: c[2] for c in columns if shown[0] == "#all" or c[0] in shown}
        over = sum(widths.values()) - room
        if event and over <= 0 and not narrowed:
            return  # Tk stretches them. With other columns than before it keeps the old widths: some would be out of sight
        narrowed = over > 0
        soft = [c[0] for c in columns if c[4] and c[0] in widths]
        if over <= 0:  # there is room again
            for c in soft:
                widths[c] += -over // len(soft)
        for group, least in ((soft, round(106 * grown)), ([c for c in widths if c not in soft], 0), (list(widths), 0)):
            if over > 0:
                spare = {c: max(0, widths[c] - (least or round(widths[c] * .72))) for c in group}
                cut = min(1, over / max(1, sum(spare.values())))
                for c in group:
                    widths[c] -= math.ceil(spare[c] * cut)
                over = sum(widths.values()) - room
        for c, width in widths.items():
            table.column(c, width=width)

    table.fit = fit
    table.bind("<Configure>", fit, add="+")
    bar = ttk.Scrollbar(frame, orient="vertical", command=table.yview)
    table.configure(yscrollcommand=bar.set)
    bar.pack(side="right", fill="y")
    table.pack(side="left", fill="both", expand=True)
    return frame, table


def fill(table, rows, keys=None):
    """Replace the table's rows, keeping the scroll position. With `keys` (one per row, unique) the
    selected row stays selected."""
    if [table.item(i, "values") for i in table.get_children()] == [tuple(str(v) for v in r[0]) for r in rows]:
        return
    top = table.yview()[0]
    selected = table.selection()
    table.delete(*table.get_children())
    for i, (values, tags) in enumerate(rows):
        table.insert("", "end", iid=keys[i] if keys else None, values=values, tags=tags)
    table.yview_moveto(top)
    keep = [k for k in selected if keys and k in keys]
    if keep:
        table.selection_set(keep)


def button(parent, text, command, small=True):
    return ttk.Button(parent, text=text, command=command, takefocus=False,
                      style="Seg.TButton" if small else "TButton")


def copy_button(parent, text, provider, small=True):
    """Copies provider()'s text; says "Copied" for a moment, or "Nothing yet" if there is none."""
    b = button(parent, text, None, small)

    def copy():
        value = provider()
        if value:
            b.clipboard_clear()
            b.clipboard_append(value)
        b.configure(text="Copied" if value else "Nothing yet")
        b.after(1200, lambda: b.winfo_exists() and b.configure(text=text))

    b.configure(command=copy)
    return b


class ChartControls:
    """For a pane with charts: the time range, Pause, Copy and Open CSV, and a refresh once a second.

    The pane calls chart_bar() where the controls go in self.body, starts _tick() with after(), and
    has refresh(), open_csv() and _draw_charts() (from the readings it kept; it may have none yet).
    """

    window = 300  # seconds the charts show
    paused = False

    def chart_bar(self, row, copy_text, copy, csv_text, pady=(6, 4)):
        bar = tk.Frame(self.body, bg=theme.SURFACE)
        bar.grid(row=row, column=0, sticky="ew", pady=pady)
        self.win_buttons = {}
        for label, secs in WINDOWS:
            b = button(bar, label, lambda s=secs: self.set_window(s))
            b.pack(side="left", padx=(0, 2))
            self.win_buttons[secs] = b
        self.btn_pause = button(bar, "Pause", self.toggle_pause)
        self.btn_pause.pack(side="left", padx=(6, 0))
        self.btn_csv = button(bar, csv_text, self.open_csv)
        self.btn_csv.pack(side="right")
        self.btn_copy = copy_button(bar, copy_text, copy)
        self.btn_copy.pack(side="right", padx=(0, 5))
        self._mark_window()

    def _mark_window(self):
        for s, b in self.win_buttons.items():
            b.configure(style="SegOn.TButton" if s == self.window else "Seg.TButton")

    def set_window(self, secs):
        self.window = secs
        self._mark_window()
        self._draw_charts()

    def toggle_pause(self):
        self.paused = not self.paused
        self.btn_pause.configure(text="Resume" if self.paused else "Pause",
                                 style="SegOn.TButton" if self.paused else "Seg.TButton")
        if not self.paused:
            self.refresh()

    def kept(self):
        return self.window

    def resume(self, window):
        self.set_window(window)

    def _tick(self):
        # sampling and alerts carry on while paused or out of sight; only the display freezes
        if not self.paused and self.winfo_viewable():
            self.refresh()
        self.after(1000, self._tick)

    def on_show(self):
        if not self.paused:
            self.refresh()


class Flow(tk.Frame):
    """Buttons beside each other that go on to a second row when the width is too small for one."""

    def __init__(self, parent, gap=4, bg=None):
        super().__init__(parent, bg=bg or theme.PAGE, height=1)
        self.gap, self.items, self.rows = gap, [], 1
        self.bind("<Configure>", lambda e: self.arrange(e.width))

    def add(self, widget):
        self.items.append(widget)
        widget.bind("<Configure>", lambda e: self.arrange(self.winfo_width()), add="+")  # its text or square changed
        self.after_idle(lambda: self.winfo_exists() and self.arrange(self.winfo_width()))
        return widget

    def arrange(self, width):
        if width <= 1 and self.winfo_ismapped() == 0:
            return
        x = y = high = 0
        self.rows = 1
        for w in self.items:
            wide, tall = w.winfo_reqwidth(), w.winfo_reqheight()
            if x and x + wide > width:
                x, y, self.rows = 0, y + high + self.gap, self.rows + 1
            w.place(x=x, y=y)
            x, high = x + wide + self.gap, max(high, tall)
        if int(self.cget("height")) != y + high:
            self.configure(height=y + high)
