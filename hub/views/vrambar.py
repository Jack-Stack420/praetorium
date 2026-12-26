"""One stacked bar of what VRAM is used for, with a legend that wraps, and the context line."""
import tkinter as tk
from tkinter import font as tkfont

from .. import theme

FONT = ("Segoe UI", 8)
BAR_H, GAP, ROW_H, SWATCH = 14, 2, 15, 8


class VramBar(tk.Canvas):
    def __init__(self, parent):
        self.bar_h, self.row_h = (round(n * theme.scale(parent)) for n in (BAR_H, ROW_H))
        super().__init__(parent, bg=theme.SURFACE, highlightthickness=0, width=10, height=self.bar_h + self.row_h + 4)
        self.font = tkfont.Font(font=FONT)
        self.parts, self.total = [], 1
        self.bind("<Configure>", lambda e: self.redraw())

    def set(self, parts, total):
        if (parts, total) != (self.parts, self.total):
            self.parts, self.total = parts, total
            self.redraw()

    def part_at(self, x, y):
        """(label, MB, colour, legend text) of the segment or legend entry there, or None."""
        for item in reversed(self.find_overlapping(x, y, x, y)):
            for tag in self.gettags(item):
                if tag.startswith("part") and int(tag[4:]) < len(self.parts):
                    return self.parts[int(tag[4:])]
        return None

    def redraw(self):
        self.delete("all")
        width = self.winfo_width()
        if width < 50 or not self.parts:
            return
        # the model's parts can add up to a little more than the card has; keep the bar inside it
        scale = width / max(self.total, sum(mb for _, mb, _, _ in self.parts))
        x = 0.0
        for i, (_label, mb, color, _text) in enumerate(self.parts):
            w = mb * scale
            if w >= 1:
                self.create_rectangle(x, 0, max(x + 1, x + w - GAP), self.bar_h, fill=getattr(theme, color), outline="",
                                      tags=f"part{i}")
            x += w
        x, y = 0, self.bar_h + 5
        for i, (_label, _mb, color, text) in enumerate(self.parts):
            w = SWATCH + 4 + self.font.measure(text)
            if x and x + w > width:
                x, y = 0, y + self.row_h
            at = y + (self.row_h - SWATCH) // 2
            self.create_rectangle(x, at, x + SWATCH, at + SWATCH, fill=getattr(theme, color), outline="",
                                  tags=f"part{i}")
            self.create_text(x + SWATCH + 4, y, text=text, anchor="nw", fill=theme.INK_3, font=FONT,
                             tags=f"part{i}")
            x += w + 12
        height = y + self.row_h
        if int(self.cget("height")) != height:
            self.configure(height=height)
