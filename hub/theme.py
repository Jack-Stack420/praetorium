"""The Classic look: dark, square corners, one colour per tab."""
from tkinter import ttk

PAGE = "#0d0f14"
HEADER = "#11141b"
SURFACE = "#161a22"  # cards
SURFACE_2 = "#1b2029"  # tiles and fields inside a card
BORDER = "#262c3a"
BUTTON = "#1d2230"
BUTTON_BORDER = "#2d3445"
HOVER = "#262c3a"
TIP = "#232838"  # hover cards
INK = "#eef1f6"
INK_2 = "#9aa3b5"  # muted
INK_3 = "#b9c0cf"
DISABLED = "#5b6478"
SELECT = "#2f2752"  # selected rows, cards and text
NEUTRAL = "#3a4152"
GOOD = "#22c55e"
WARNING = "#facc15"
SERIOUS = "#fb923c"
CRITICAL = "#ef4444"

# "GPU" is the Hardware tab's Graphics sub-tab
TAB_COLORS = {"Models": "#8b5cf6", "Library": "#f472b6", "Hardware": "#60a5fa", "GPU": "#ff7a1a", "Traffic": "#22d3ee",
              "Agents": "#a3e635", "History": "#4f46e5"}
ACCENT = TAB_COLORS["Models"]
# a banner's or status chip's background and edge, by the colour of its dot
TINTS = {GOOD: ("#12251a", "#1f6b3a"), WARNING: ("#2a2410", "#6b5a12"), SERIOUS: ("#2d1d10", "#7c4a1b"),
         CRITICAL: ("#2d1416", "#7a2a2d")}

FONT = ("Segoe UI", 10)
FONT_BOLD = ("Segoe UI", 10, "bold")
FONT_TITLE = ("Segoe UI", 13, "bold")
FONT_SMALL = ("Segoe UI", 9)
FONT_SMALL_BOLD = ("Segoe UI", 9, "bold")
FONT_LABEL = ("Segoe UI", 8, "bold")
FONT_BIG = ("Segoe UI", 15, "bold")
FONT_ICON = ("Segoe MDL2 Assets", 11)


def blend(color, other, a):
    """`color` at strength `a` over `other` (Tk has no transparency)."""
    c, b = [int(color[i:i + 2], 16) for i in (1, 3, 5)], [int(other[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x * a + y * (1 - a)):02x}" for x, y in zip(c, b))


def on(color):
    """The text colour on a button filled with `color`."""
    return "#ffffff" if color in (ACCENT, TAB_COLORS["History"]) else PAGE


def _flat(style, name, background, edge, **kw):
    style.configure(name, background=background, bordercolor=edge, lightcolor=background, darkcolor=background,
                    **kw)


def set_accent(root, color):
    """Colour the filled buttons for the tab that is showing."""
    s = ttk.Style(root)
    for name in ("Accent.TButton", "SegOn.TButton", "TabOn.TButton", "SubOn.TButton"):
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
                font=FONT_SMALL, rowheight=22, borderwidth=0)
    s.map("Hub.Treeview", background=[("selected", SELECT)], foreground=[("selected", INK)])
    s.configure("Hub.Treeview.Heading", background=SURFACE, foreground=INK_2, font=FONT_LABEL,
                relief="flat", bordercolor=BORDER, lightcolor=SURFACE, darkcolor=SURFACE)
    s.map("Hub.Treeview.Heading", background=[("active", SURFACE)])
    s.configure("Hub.TNotebook", background=SURFACE, borderwidth=0)
    s.configure("Hub.TNotebook.Tab", background=SURFACE, foreground=INK_2, padding=(12, 3), font=FONT_SMALL)
    s.map("Hub.TNotebook.Tab", background=[("selected", SURFACE_2)], foreground=[("selected", INK)])
    return s
