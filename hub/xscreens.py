"""Linux: how big text should be and where a window has room, asked once from the desktop (X11, or Wayland's XWayland).
Whatever isn't answered counts as a plain 96 dpi screen of unknown size. Nothing is changed."""
import functools
import re

from .linux import _run, screens

TITLE_BAR = 38  # what GNOME's is high, at 96 dpi


@functools.lru_cache(maxsize=1)
def scale():
    """1 at 96 dpi, 2 with the desktop's scaling at 200 %."""
    found = re.search(r"^Xft\.dpi:\s*([\d.]+)", _run("xrdb", "-query"), re.M)
    return min(4.0, max(1.0, float(found[1]) / 96)) if found else 1.0


def work_areas(near=None):
    """(left, top, right, bottom) of every screen without the desktop's bars. The first is the one with the point
    `near`, else the main one."""
    places = [((s["x"], s["y"], s["x"] + s["width"], s["y"] + s["height"]), s["main"])
              for s in screens(_run("xrandr", "--current"))]
    found = re.search(r"=\s*(\d+), (\d+), (\d+), (\d+)", _run("xprop", "-root", "_NET_WORKAREA"))
    if found:  # one box around all the screens
        x, y, wide, high = map(int, found.groups())
        places = [((max(a[0], x), max(a[1], y), min(a[2], x + wide), min(a[3], y + high)), main) for a, main in places]

    def away(place):
        area, main = place
        here = near and area[0] <= near[0] < area[2] and area[1] <= near[1] < area[3]
        return not here, not main

    return [area for area, _ in sorted((p for p in places if p[0][2] > p[0][0] and p[0][3] > p[0][1]), key=away)]


def frame():
    return 0, round(TITLE_BAR * scale())
