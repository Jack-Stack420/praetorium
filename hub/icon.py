"""Praetorium's icon (a P in a laurel wreath), drawn here so nothing needs installing.

assets\\praetorium.ico is the normal icon; assets\\praetorium-running.ico adds a green dot for the tray.
Delete the files to have them redrawn.
"""
import math
import os
import struct
import zlib

from .system import LINUX
from .where import CODE

ASSETS = os.path.join(CODE, "assets")  # packed into _internal in the .exe
ICON = os.path.join(ASSETS, "praetorium.ico")
ICON_RUNNING = os.path.join(ASSETS, "praetorium-running.ico")
SIZES = (16, 20, 24, 32, 40, 48, 64, 256)
SAMPLES = 4  # per pixel and axis, for smooth edges
DARK = (0x19, 0x19, 0x19)
GOLD = (0xe8, 0xb4, 0x4a)
LEAF = (0x7f, 0xb8, 0x4a)
LEAF_2 = (0x57, 0x8f, 0x37)


def _arc(cx, cy, rx, ry, start, end, steps=24):
    """Points on an ellipse, degrees clockwise from 3 o'clock."""
    angles = [math.radians(start + (end - start) * i / steps) for i in range(steps + 1)]
    return [(cx + rx * math.cos(a), cy + ry * math.sin(a)) for a in angles]


def _wreath():
    """Six pairs of leaves up each side."""
    shapes = []
    for side in (1, -1):
        for i, deg in enumerate((112, 138, 164, 190, 216, 242)):
            a = math.radians(deg)
            cx, cy = 32 + 23 * math.cos(a), 32 + 23 * math.sin(a)
            size = 11 - i * 0.8
            for tilt, colour in ((38, LEAF), (-38, LEAF_2)):
                t = a + math.pi / 2 + math.radians(tilt)  # along the branch, fanned out
                dx, dy = math.cos(t), math.sin(t)
                points = [(cx, cy), (cx + dx * size / 2 - dy * 2.7, cy + dy * size / 2 + dx * 2.7),
                          (cx + dx * size, cy + dy * size),
                          (cx + dx * size / 2 + dy * 2.7, cy + dy * size / 2 - dx * 2.7)]
                if side < 0:
                    points = [(64 - x, y) for x, y in points]
                shapes.append(("poly", points, colour))
    return shapes


def _shapes(running):
    """Painted in order on a 64x64 grid: (kind, geometry, colour)."""
    shapes = [("rect", (0, 0, 64, 64, 14), (0x55, 0x55, 0x55)),
              ("rect", (2, 2, 60, 60, 12), DARK),
              *_wreath(),
              ("poly", [(23, 17), (34, 17), *_arc(34, 28, 12, 11, 270, 450), (30, 39), (30, 48), (23, 48)], GOLD),
              ("poly", [(30, 23), (34, 23), *_arc(34, 28, 5, 5, 270, 450), (30, 33)], DARK)]
    if running:
        shapes += [("circle", (48, 48, 16), DARK), ("circle", (48, 48, 12.5), (0x1f, 0xd1, 0x3a))]
    return shapes


def _inside(kind, g, x, y):
    if kind == "circle":
        return (x - g[0]) ** 2 + (y - g[1]) ** 2 <= g[2] ** 2
    if kind == "poly":  # a ray to the right crosses the edge an odd number of times
        inside = False
        for (ax, ay), (bx, by) in zip(g, g[1:] + g[:1]):
            if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
                inside = not inside
        return inside
    left, top, w, h, r = g
    if not (left <= x <= left + w and top <= y <= top + h):
        return False
    dx = max(left + r - x, 0, x - (left + w - r))
    dy = max(top + r - y, 0, y - (top + h - r))
    return dx * dx + dy * dy <= r * r


def _pixels(size, running):
    """Rows (top first) of (r, g, b, a)."""
    shapes = _shapes(running)[::-1]  # topmost first
    step = 64 / size / SAMPLES
    rows = []
    for py in range(size):
        row = []
        for px in range(size):
            r = g = b = hit = 0
            for sy in range(SAMPLES):
                y = (py * SAMPLES + sy + 0.5) * step
                for sx in range(SAMPLES):
                    x = (px * SAMPLES + sx + 0.5) * step
                    for kind, geom, colour in shapes:
                        if _inside(kind, geom, x, y):
                            r, g, b, hit = r + colour[0], g + colour[1], b + colour[2], hit + 1
                            break
            row.append((r // hit, g // hit, b // hit, 255 * hit // SAMPLES ** 2) if hit else (0, 0, 0, 0))
        rows.append(row)
    return rows


def _png(rows):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    size = len(rows)
    raw = b"".join(b"\x00" + bytes(v for px in row for v in px) for row in rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _dib(rows):
    """The classic bitmap form of an icon image; Tk and older loaders want it for small sizes."""
    size = len(rows)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    colour = b"".join(bytes(v for r, g, b, a in row for v in (b, g, r, a)) for row in reversed(rows))
    mask = bytes((size + 31) // 32 * 4 * size)  # unused: the alpha channel does the work
    return header + colour + mask


def _write(path, running):
    images = [(s, _png(_pixels(s, running)) if s >= 256 else _dib(_pixels(s, running))) for s in SIZES]
    offset = 6 + 16 * len(images)
    directory, data = [struct.pack("<HHH", 0, 1, len(images))], []
    for size, blob in images:
        directory.append(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(blob), offset))
        data.append(blob)
        offset += len(blob)
    with open(path, "wb") as f:
        f.write(b"".join(directory + data))


def set_icon(root):
    """The icon of this window and every later one."""
    if LINUX:  # Tk on Linux takes pictures, not .ico files
        import tkinter as tk
        root.praetorium_icons = [tk.PhotoImage(master=root, data=_png(_pixels(s, False))) for s in (64, 32)]
        root.iconphoto(True, *root.praetorium_icons)  # kept on the window, or Tk drops them
        return
    ensure_icons()
    root.iconbitmap(default=ICON)


def ensure_icons():
    os.makedirs(ASSETS, exist_ok=True)
    for path, running in ((ICON, False), (ICON_RUNNING, True)):
        if not os.path.exists(path):
            _write(path, running)
