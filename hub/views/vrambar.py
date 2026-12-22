"""One stacked bar of what VRAM is used for, with a legend that wraps, and the context line."""
import tkinter as tk
from tkinter import font as tkfont

from .. import theme

FONT = ("Segoe UI", 8)
BAR_H, GAP, ROW_H, SWATCH = 14, 2, 15, 8


class VramBar(tk.Canvas):
    def __init__(self, parent):
        super().__init__(parent, bg=theme.SURFACE, highlightthickness=0, width=10, height=BAR_H + ROW_H + 4)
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
                self.create_rectangle(x, 0, max(x + 1, x + w - GAP), BAR_H, fill=color, outline="",
                                      tags=f"part{i}")
            x += w
        x, y = 0, BAR_H + 5
        for i, (_label, _mb, color, text) in enumerate(self.parts):
            w = SWATCH + 4 + self.font.measure(text)
            if x and x + w > width:
                x, y = 0, y + ROW_H
            self.create_rectangle(x, y + 3, x + SWATCH, y + 3 + SWATCH, fill=color, outline="",
                                  tags=f"part{i}")
            self.create_text(x + SWATCH + 4, y, text=text, anchor="nw", fill=theme.INK_3, font=FONT,
                             tags=f"part{i}")
            x += w + 12
        height = y + ROW_H
        if int(self.cget("height")) != height:
            self.configure(height=height)
