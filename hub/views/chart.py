"""A small line chart on a Tk canvas: grid, limit line, legend, gaps, and hover read-out."""
import datetime as dt
import tkinter as tk

from .. import theme
from ..cards import fmt

STEPS = [128, 256, 512, 1024, 2048, 4096, 8192, 16384, 32768, 65536]
FONT = ("Segoe UI", 8)


def axis_mb(v):
    return "0" if v == 0 else f"{v / 1024:g} GB" if v >= 1024 else f"{v:g} MB"


def hms(t):
    return dt.datetime.fromtimestamp(t).strftime("%H:%M:%S")


class Chart(tk.Frame):
    def __init__(self, parent, title, series, value_format=fmt, axis_format=axis_mb, steps=STEPS, floor=1024):
        """series: (point key, label, colour, fill the area?). A point's value may be None or missing (a gap).
        The defaults are for memory in MB; floor is the least the y axis covers without a limit."""
        super().__init__(parent, bg=theme.SURFACE)
        self.series = series
        self.value_format, self.axis_format, self.steps, self.floor = value_format, axis_format, steps, floor
        tk.Label(self, text=title, bg=theme.SURFACE, fg=theme.INK, font=theme.FONT_BOLD).pack(anchor="w")
        legend = tk.Frame(self, bg=theme.SURFACE)
        legend.pack(fill="x")
        self.values = []
        for i, (_, label, color, _area) in enumerate(series):
            row = tk.Frame(legend, bg=theme.SURFACE)
            row.grid(row=i // 2, column=i % 2, sticky="w", padx=(0, 8))  # two per line saves height
            tk.Frame(row, bg=color, width=12, height=3).pack(side="left", padx=(0, 6))
            tk.Label(row, text=label, bg=theme.SURFACE, fg=theme.INK_2, font=FONT).pack(side="left")
            value = tk.Label(row, text="-", bg=theme.SURFACE, fg=theme.INK, font=("Segoe UI", 8, "bold"))
            value.pack(side="left", padx=4)
            self.values.append(value)
        self.canvas = tk.Canvas(self, bg=theme.HEADER, highlightthickness=0, width=10, height=60)
        self.canvas.pack(fill="both", expand=True)
        self.args = None
        self.hover_x = None
        self.canvas.bind("<Motion>", self._motion)
        self.canvas.bind("<Leave>", self._leave)
        self.canvas.bind("<Configure>", lambda e: self.redraw())

    def _motion(self, e):
        self.hover_x = e.x
        self.redraw()

    def _leave(self, _e):
        self.hover_x = None
        self.redraw()

    def update_data(self, points, window, now, cap, cap_label, interval=1.0):
        self.args = (points, window, now, cap, cap_label, interval)
        last = points[-1] if points else {}
        for (key, *_), label in zip(self.series, self.values):
            label.configure(text=self.value_format(last.get(key)))
        self.redraw()

    def redraw(self):
        c = self.canvas
        c.delete("all")
        W, H = c.winfo_width(), c.winfo_height()
        left, right, top, bottom = (round(n * theme.scale(c)) for n in (44, 6, 14, 18))
        if not self.args or W < 80 or H < 50:
            return
        points, window, now, cap, cap_label, interval = self.args
        t0 = now - window
        d = [p for p in points if p["t"] >= t0]
        stride = max(1, -(-len(d) // max(1, W - left - right)))
        if stride > 1:
            d = d[::stride] + ([d[-1]] if (len(d) - 1) % stride else [])
        # a little headroom above the limit line; gridlines fall on round values below it
        values = [p[k] for k, *_ in self.series for p in d if p.get(k) is not None]
        ymax = max([cap or self.floor] + values) * 1.12
        max_lines = max(2, min(5, (H - top - bottom) // 22))
        step = next((s for s in self.steps if ymax / s <= max_lines), self.steps[-1])

        def X(t):
            return left + (t - t0) / window * (W - left - right)

        def Y(v):
            return top + (1 - v / ymax) * (H - top - bottom)

        v = 0
        while v <= ymax:
            c.create_line(left, Y(v), W - right, Y(v), fill=theme.NEUTRAL if v == 0 else theme.BORDER)
            c.create_text(left - 5, Y(v), text=self.axis_format(v), anchor="e", fill=theme.INK_2, font=FONT)
            v += step
        ticks = 2 if W < 420 else 4
        for i in range(ticks + 1):
            t = t0 + window * i / ticks
            anchor = "sw" if i == 0 else "se" if i == ticks else "s"
            c.create_text(X(t), H - 2, text=hms(t), anchor=anchor, fill=theme.INK_2, font=FONT)

        runs = []  # split where samples are missing, so gaps are not drawn as lines
        for p in d:
            if not runs or p["t"] - runs[-1][-1]["t"] > interval * 5 * stride:
                runs.append([])
            runs[-1].append(p)
        for key, _label, color, area in self.series:
            for run in runs:
                xy = [n for p in run if p.get(key) is not None for n in (X(p["t"]), Y(p[key]))]
                if len(xy) < 4:
                    continue
                if area:
                    c.create_polygon([xy[0], Y(0), *xy, xy[-2], Y(0)], fill=theme.blend(color, theme.HEADER, .16),
                                     outline="")
                c.create_line(xy, fill=color, width=2)
        if cap:
            c.create_line(left, Y(cap), W - right, Y(cap), fill=theme.INK_2, dash=(4, 4))
            c.create_text(W - right, Y(cap) - 2, text=cap_label, anchor="se", fill=theme.INK_2, font=FONT)
        if self.hover_x is not None and d and left <= self.hover_x <= W - right:
            self._tooltip(d, t0 + (self.hover_x - left) / (W - left - right) * window, X, Y, W, top, H - bottom)

    def _tooltip(self, d, t, X, Y, W, top, base):
        c = self.canvas
        hp = min(d, key=lambda p: abs(p["t"] - t))
        x = X(hp["t"])
        c.create_line(x, top, x, base, fill=theme.INK_2)
        for key, _label, color, _area in self.series:
            if hp.get(key) is None:
                continue
            c.create_oval(x - 4, Y(hp[key]) - 4, x + 4, Y(hp[key]) + 4, fill=color, outline=theme.HEADER, width=2)
        lines = [(hms(hp["t"]), theme.INK_2)] + [(f"{label}: {self.value_format(hp.get(key))}", color)
                                                for key, label, color, _ in self.series]
        items = [c.create_text(0, top + 4 + i * top, text=s, anchor="nw", fill=col, font=FONT)
                 for i, (s, col) in enumerate(lines)]
        x0, y0, x1, y1 = c.bbox(*items)
        width = x1 - x0
        tx = x + 12 if x + 12 + width + 8 < W else max(6, x - 12 - width)
        for item in items:
            c.move(item, tx - x0, 0)
        box = c.create_rectangle(tx - 6, y0 - 4, tx + width + 6, y1 + 4, fill=theme.TIP, outline=theme.BUTTON_BORDER)
        c.tag_lower(box, items[0])
