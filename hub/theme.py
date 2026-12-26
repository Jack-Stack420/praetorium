"""Colours, fonts and square ttk styling, one colour per tab. The values come from looks.py:
use() sets them, so read `theme.X` when a widget is made and never keep a copy of one in a module or a default argument."""
from tkinter import ttk

from . import looks
from .system import say

layout = looks.LAYOUTS[looks.DEFAULT_LAYOUT]
layout_name = looks.DEFAULT_LAYOUT


def use(color=None, layout=None):
    """Take up a colour option and a layout, by name; the window is built (or built again) after it."""
    if layout:
        globals().update(layout=looks.LAYOUTS[layout], layout_name=layout)
    if not color:
        return
    values = looks.COLORS[color]
    tabs = {"Models": "MODELS", "Library": "LIBRARY", "Hardware": "HARDWARE", "GPU": "GPU", "Traffic": "TRAFFIC",
            "Agents": "AGENTS", "History": "HISTORY"}  # "GPU" is the Hardware tab's Graphics sub-tab
    light = color in looks.LIGHT
    status = ("GOOD", "WARNING", "SERIOUS", "CRITICAL")
    tints = looks.CLASSIC_TINTS if color == "Classic" else {
        k: (blend(values[k], values["SURFACE"], .12), blend(values[k], values["SURFACE"], .5)) for k in status}
    globals().update({k: v for k, v in values.items() if k not in tabs.values()},
                     COLOR=color, IS_LIGHT=light, DARK_INK="#0d0f14" if light else values["PAGE"],
                     TAB_COLORS={name: values[key] for name, key in tabs.items()}, ACCENT=values["MODELS"],
                     TINTS={values[k]: tints[k] for k in status})


FAMILY = say("Segoe UI", "Ubuntu")  # families Linux doesn't have are replaced by its own choice
MONO = say("Consolas", "DejaVu Sans Mono")
SYMBOLS = say("Segoe UI Symbol", "DejaVu Sans")
FONT = (FAMILY, 10)
FONT_BOLD = (FAMILY, 10, "bold")
FONT_TITLE = (FAMILY, 13, "bold")
FONT_SMALL = (FAMILY, 9)
FONT_SMALL_BOLD = (FAMILY, 9, "bold")
FONT_LABEL = (FAMILY, 8, "bold")
FONT_BIG = (FAMILY, 15, "bold")
FONT_TINY = (FAMILY, 8)
FONT_TINY_BOLD = (FAMILY, 8, "bold")
FONT_ICON = say(("Segoe MDL2 Assets", 11), ("Noto Sans Symbols2", 12))
FOLDER_ICON, SETTINGS_ICON = say(("\ue838", "\ue713"), ("\U0001f5c0", "\u2699"))


def scale(window):
    """1 where a point has its usual 96 pixels an inch; row heights and window sizes grow with the text."""
    return window.winfo_fpixels("1i") / 96


def blend(color, other, a):
    """`color` at strength `a` over `other` (Tk has no transparency)."""
    c, b = [int(color[i:i + 2], 16) for i in (1, 3, 5)], [int(other[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x * a + y * (1 - a)):02x}" for x, y in zip(c, b))


def on(color):
    """The text colour on a button filled with `color`."""
    return "#ffffff" if contrast("#ffffff", color) >= 4 else DARK_INK


def contrast(a, b):
    def lum(c):
        parts = [int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4 for v in parts]
        return .2126 * r + .7152 * g + .0722 * b
    x, y = sorted((lum(a), lum(b)), reverse=True)
    return (x + .05) / (y + .05)


def _flat(style, name, background, edge, **kw):
    style.configure(name, background=background, bordercolor=edge, lightcolor=background, darkcolor=background,
                    **kw)


def set_accent(root, color):
    """Colour the filled buttons for the tab that is showing."""
    s = ttk.Style(root)
    for name in ("Accent.TButton", "SegOn.TButton", "TabOn.TButton", "SubOn.TButton", "SideOn.TButton"):
        _flat(s, name, color, color, foreground=on(color))
        light = blend("#ffffff", color, .15)
        s.map(name, background=[("disabled", SURFACE), ("active", light)], lightcolor=[("active", light)],
              darkcolor=[("active", light)], bordercolor=[("disabled", BUTTON_BORDER)])


def apply(root):
    """Style the root window and all ttk widgets."""
    root.configure(bg=PAGE)
    s = ttk.Style(root)
    s.theme_use("clam")  # 'clam' honours custom colours; the native theme does not
    s.configure(".", background=PAGE, foreground=INK, fieldbackground=SURFACE_2,
                bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                troughcolor=SURFACE, font=FONT, selectbackground=SELECT, selectforeground=INK)
    s.configure("TFrame", background=PAGE)
    s.configure("Card.TFrame", background=SURFACE)
    s.configure("Pane.TFrame", background=SURFACE, relief="solid", borderwidth=1)
    s.configure("TLabel", background=PAGE, foreground=INK)
    s.configure("Card.TLabel", background=SURFACE)
    s.configure("Title.TLabel", font=FONT_TITLE)
    s.configure("Muted.TLabel", foreground=INK_2, font=FONT_SMALL)
    s.configure("CardMuted.TLabel", background=SURFACE, foreground=INK_2, font=FONT_SMALL)

    _flat(s, "TButton", BUTTON, BUTTON_BORDER, foreground=INK, padding=(10, 5), borderwidth=1,
          font=FONT_SMALL_BOLD, width=0, focuscolor=INK_2)
    s.map("TButton", background=[("disabled", SURFACE), ("active", HOVER)], lightcolor=[("active", HOVER)],
          darkcolor=[("active", HOVER)], foreground=[("disabled", DISABLED)])
    s.configure("Seg.TButton", padding=(8, 2), font=FONT_SMALL)  # small buttons in a card's rows
    s.configure("SegOn.TButton", padding=(8, 2), font=FONT_SMALL)
    s.configure("Tab.TButton", padding=(10, 6))
    s.configure("TabOn.TButton", padding=(10, 6))
    s.configure("Sub.TButton", padding=(10, 2), font=FONT_SMALL)  # the Hardware tab's sub-tabs
    s.configure("SubOn.TButton", padding=(10, 2), font=FONT_SMALL)
    s.configure("Start.Accent.TButton", padding=(10, 6))
    s.configure("Side.TButton", padding=(12, 8), anchor="w")  # the Sidebar layout's tabs
    s.configure("SideOn.TButton", padding=(12, 8), anchor="w")
    s.configure("Icon.TButton", font=FONT_ICON, padding=(8, 5))
    set_accent(root, ACCENT)

    s.configure("TEntry", insertcolor=INK, padding=4)
    s.configure("Bad.TEntry", insertcolor=INK, padding=4, bordercolor=CRITICAL, lightcolor=CRITICAL)
    s.configure("TCombobox", arrowcolor=INK, padding=4, selectbackground=SURFACE_2, selectforeground=INK)
    s.map("TCombobox", fieldbackground=[("readonly", SURFACE_2)], foreground=[("readonly", INK)])
    s.configure("TCheckbutton", background=PAGE, foreground=INK, indicatorbackground=SURFACE_2,
                indicatorforeground=ACCENT)
    s.map("TCheckbutton", background=[("active", PAGE)], indicatorbackground=[("pressed", SURFACE_2)])
    root.option_add("*TCombobox*Listbox.background", SURFACE_2)  # dropdown list of comboboxes
    root.option_add("*TCombobox*Listbox.foreground", INK)
    root.option_add("*TCombobox*Listbox.selectBackground", SELECT)
    root.option_add("*Text.selectBackground", SELECT)
    s.configure("Vertical.TScrollbar", background=BUTTON, arrowcolor=INK_2, bordercolor=BORDER,
                lightcolor=BUTTON, darkcolor=BUTTON)
    s.map("Vertical.TScrollbar", background=[("active", HOVER), ("disabled", SURFACE)],
          arrowcolor=[("disabled", DISABLED)])
    s.configure("TSeparator", background=BORDER)

    s.configure("Hub.Treeview", background=SURFACE_2, fieldbackground=SURFACE_2, foreground=INK,
                font=FONT_SMALL, rowheight=round(22 * scale(root)), borderwidth=0)
    s.map("Hub.Treeview", background=[("selected", SELECT)], foreground=[("selected", INK)])
    s.configure("Hub.Treeview.Heading", background=SURFACE, foreground=INK_2, font=FONT_LABEL,
                relief="flat", bordercolor=BORDER, lightcolor=SURFACE, darkcolor=SURFACE)
    s.map("Hub.Treeview.Heading", background=[("active", SURFACE)])
    s.configure("Hub.TNotebook", background=SURFACE, borderwidth=0)
    s.configure("Hub.TNotebook.Tab", background=SURFACE, foreground=INK_2, padding=(12, 3), font=FONT_SMALL)
    s.map("Hub.TNotebook.Tab", background=[("selected", SURFACE_2)], foreground=[("selected", INK)])
    return s


use(looks.DEFAULT_COLOR)
