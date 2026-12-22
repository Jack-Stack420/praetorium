"""The two temperature icons in the notification area: a number drawn on a small square.

Drawn here pixel by pixel (no fonts, nothing to install): digits from a 3x5 grid, scaled to the
icon size Windows asks for. CPU numbers are blue, GPU numbers orange, both on dark; at or above the
part's warning limit the square turns red. "--" when there is no reading.
"""
import ctypes

from .icon import _dib

DIGITS = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "001", "001", "001"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
    "-": ("000", "000", "111", "000", "000"),
}
COLORS = {"cpu": (0x60, 0xa5, 0xfa), "gpu": (0xff, 0x7a, 0x1a)}  # the Hardware and Graphics tab colours
BACK = (0x19, 0x19, 0x19)
HOT_BACK = (0xdc, 0x26, 0x26)
HOT_INK = (0xff, 0xff, 0xff)
NONE_INK = (0x9c, 0xa3, 0xaf)


def text_for(value):
    """Two characters: the whole degrees (99 at most; the hover text has the real number), or "--"."""
    if value is None:
        return "--"
    return f"{min(99, max(0, round(value))):02d}"


def pixels(size, text, part, hot=False):
    """Rows (top first) of (r, g, b, a) for one icon."""
    ink = HOT_INK if hot else NONE_INK if text == "--" else COLORS[part]
    back = HOT_BACK if hot else BACK
    scale = max(1, size // 7)  # two 3-wide digits and a gap of one: 7 cells
    width, height = 7 * scale, 5 * scale
    left, top = (size - width) // 2, (size - height) // 2
    rows = [[back + (255,) for _ in range(size)] for _ in range(size)]
    for i, ch in enumerate(text[:2]):
        glyph = DIGITS.get(ch, DIGITS["-"])
        x0 = left + i * 4 * scale
        for gy, line in enumerate(glyph):
            for gx, on in enumerate(line):
                if on != "1":
                    continue
                for y in range(top + gy * scale, top + (gy + 1) * scale):
                    for x in range(x0 + gx * scale, x0 + (gx + 1) * scale):
                        if 0 <= x < size and 0 <= y < size:
                            rows[y][x] = ink + (255,)
    return rows


def make_icon(size, text, part, hot=False):
    """A Windows icon handle (HICON); free it with DestroyIcon. 0 if Windows refused."""
    data = _dib(pixels(size, text, part, hot))
    user32 = ctypes.windll.user32
    user32.CreateIconFromResourceEx.restype = ctypes.c_void_p
    user32.CreateIconFromResourceEx.argtypes = [ctypes.c_char_p, ctypes.c_uint, ctypes.c_int, ctypes.c_uint,
                                                ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    return user32.CreateIconFromResourceEx(data, len(data), True, 0x00030000, size, size, 0) or 0


def destroy_icon(handle):
    if handle:
        ctypes.windll.user32.DestroyIcon(ctypes.c_void_p(handle))
