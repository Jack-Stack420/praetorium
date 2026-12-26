"""The live numbers over every tab, in a layout that has them. Reads what the monitors already have."""
import tkinter as tk

from .. import cards, theme
from ..cards import fmt
from .hw_base import tile_text
from .widgets import tiles_row


def _of(used, total):
    """(line under the number, share of the meter); the total isn't known for every card."""
    if not total:
        return "", 0
    return f"of {fmt(total)} · {fmt(max(0, total - used))} free", used / total


class Gauges(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=theme.HEADER, padx=16, pady=10)
        self.app = app
        frame, self.tiles = tiles_row(self, [
            ("vram", "GPU VRAM", theme.VIOLET, True), ("ram", "System RAM", theme.SKY, True),
            ("gpu", "Graphics", theme.TAB_COLORS["GPU"], True), ("cpu", "Processor", theme.TAB_COLORS["Hardware"], True),
            ("speed", "Last write speed", theme.SPEED, False)], bg=theme.HEADER)
        frame.pack(fill="x")
        self.memory = None  # the last Monitor.data()
        self._tips()
        self.refresh()

    def _tips(self):
        """The hover cards these numbers have on their own pages."""
        app = self.app

        def point():
            m = self.memory
            return m["points"][-1] if m and m["points"] else None

        for key, provider in (
                ("vram", lambda e: cards.vram(point(), self.memory["vram_total"])),
                ("ram", lambda e: cards.ram(point(), self.memory["ram_total"])),
                ("gpu", lambda e: cards.gpu_tile("util", app.gpu.latest, app.gpu.alert)),
                ("cpu", lambda e: cards.hardware("cpu", tile_text(self.tiles["cpu"]))),
                ("speed", lambda e: cards.traffic_tile("write_tps", app.traffic.data()["totals"]))):
            app.tips.add(self.tiles[key], provider)

    def refresh(self):
        app, tiles = self.app, self.tiles
        m = self.memory = app.monitor.data()
        h, g = app.hardware.latest or {}, app.gpu.latest or {}
        if m["points"]:
            p = m["points"][-1]
            tiles["vram"].set(fmt(p["gd"]), *_of(p["gd"], m["vram_total"]))
            tiles["ram"].set(fmt(p["ru"]), *_of(p["ru"], m["ram_total"]))
        for key, load, temp, watts in (("gpu", g.get("util"), g.get("temp"), g.get("power")),
                                       ("cpu", h.get("cpu"), h.get("cpu_temp"), h.get("cpu_watts"))):
            known = [text for value, text in ((temp, f"{temp or 0:.0f} °C"), (watts, f"{watts or 0:.0f} W")) if value is not None]
            tiles[key].set("-" if load is None else f"{load:.0f}%", " · ".join(known) or "no temperature", (load or 0) / 100)
        totals = app.traffic.data()["totals"]
        speed, count = totals["write_tps"], totals["requests"]
        tiles["speed"].set("-" if speed is None else f"{speed:.1f}", f"{count:,} request{'' if count == 1 else 's'} this session",
                           unit="" if speed is None else "tok/s")
