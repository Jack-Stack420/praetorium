"""The looks: colour options and layouts, as plain data (no Tk here, so the mini panel can read it too).

A colour option only sets values. A layout only says where the header's parts and the tabs' panes go.
Neither has code of its own: every screen is built once, in views/, and reads `theme` and `theme.layout`.
The checks a colour's values must pass (contrast, status colours apart) are in tests/test_looks.py.
"""
from dataclasses import dataclass

NAMES = ("PAGE HEADER SURFACE SURFACE_2 BORDER BUTTON BUTTON_BORDER HOVER TIP INK INK_2 INK_3 DISABLED SELECT NEUTRAL "
         "GOOD WARNING SERIOUS CRITICAL "
         "MODELS LIBRARY HARDWARE GPU TRAFFIC AGENTS HISTORY "
         "VIOLET LILAC PINK SKY TEAL AMBER SAND LIME CORAL CHALK SPEED OFF FREE").split()


def _c(text):
    return dict(zip(NAMES, ("#" + v for v in text.split()), strict=True))


# one line each: surfaces and text, status, tabs, chart lines
COLORS = {
    "Classic": _c("0d0f14 11141b 161a22 1b2029 262c3a 1d2230 2d3445 262c3a 232838 eef1f6 9aa3b5 b9c0cf 5b6478 2f2752 3a4152 "
                  "22c55e facc15 fb923c ef4444 "
                  "8b5cf6 f472b6 60a5fa ff7a1a 22d3ee a3e635 4f46e5 "
                  "8b5cf6 c4b5fd f472b6 38bdf8 2dd4bf fbbf24 fde68a a3e635 fb7185 e5e7eb a78bfa 6b7280 2a3140"),
    "Imperial": _c("0b0713 110b1d 171026 1f1633 32254f 251a3e 402f66 32254f 291e45 f4f0fc ae9fca cdc2e4 6b5d89 3b1078 4a3a6b "
                   "2fd37a ffd43b ff9340 ff4d4d "
                   "8000ff c77dff a366ff ff6ec7 b48cff d3b3ff 5a1fc2 "
                   "a366ff e2d0ff ff6ec7 62c6ff 4fd8c4 ffc24b ffe3a3 b9e356 ff8a9b efe9fa b48cff 75688f 30234c"),
    "Aegean": _c("050f17 091722 0d1f2d 12293a 1f4057 163146 2b5470 1f4057 17354a ecf7fc 93b2c4 bcd3e0 50707f 0c4a66 2f5268 "
                 "3ddc84 ffd84d ff9c4a ff5757 "
                 "25b8dc 86b8ff 4c9bff f7a6d0 4fe3cf a9dcff 2a66cf "
                 "2cc4ea bdeeff ff9db1 6c93ff 4fe3cf ffc861 ffe6ad b7e36a ff8f84 e6f2f8 7fd6ee 64808f 1b3a4e"),
    "Garnet": _c("12060c 1a0a12 220e19 2b1321 4a2237 351728 602b47 4a2237 3a1a2c fdf0f6 cba0b5 e0c2d0 8a5f74 611039 623048 "
                 "35d07f ffd640 ff9a3d ff4a3d "
                 "e0408f ffa6cb ff7fb4 c8a4ff dd9bff ffc6dc a82a6c "
                 "ff62a8 ffd0e4 d58bff 7cc4ff 5fd6c6 ffc65c ffe4ab bfe070 ff9a8f faeaf1 ff9cc8 8d6a7a 3f1c2e"),
    "Legion": _c("26050a 38080f 420b14 4e101a 5c2b31 4d1921 6f4346 5c2b31 532027 fff3e6 b79b96 d9c5bc 8e6868 734a2f 754a4d "
                 "4be08a ffef52 ff9a2e ff7f7a "
                 "c4b25a f3e3b8 e6cf8a ffc2c8 ead9ae f5ead8 a8872e "
                 "d0be60 fff0cf ff9fb6 8fd0ff 6fe0cf ffc861 f3dcae cfe07a ffa596 fbeee0 e6cf8a 977372 562b2f"),
    "Subura": _c("0c0626 140a3a 1c1050 261868 3b2f68 291d5a 50467a 3b2f68 302460 f6f0ff a39bbc cac3dc 736a96 721771 574c7f "
                 "39f59a fff14a ff9a3d ff5c5c "
                 "dc0595 ff7ad1 22d3ee ff4fc0 5ce1ff c9a6ff a3127a "
                 "22d3ee f3c8ff ff5cc8 7aa2ff 3df0d0 ffc247 ffe39a c0f04a ff8f86 efeaff 22d3ee 7e759f 362c58"),
    "Laurel": _c("06140d 0b2016 112b1e 183728 30483b 1e372a 465d50 30483b 253e31 eefaee 9aab9f c2d1c4 697e71 405b30 4d6356 "
                 "3dffa0 ffe04a ffa04d ff6b61 "
                 "a3c255 efe6cc a9d6b8 f0b8c6 cfe3bf f4f0dc 6f8c34 "
                 "b0cf5c f3f3d6 f7b0c4 8ec9ff 63d9d0 f2c14e eadfae 9fd86a ff9d8c eef5ea a9d6b8 74887c 2d4136"),
    "Vulcan": _c("15110f 1f1916 2a221e 362c27 473f3b 372e2a 5c544f 473f3b 3d3530 fbf1ea aca29c d1c8c1 7e7570 6b4733 625a55 "
                 "45d483 ffe94a ffae1f fe6376 "
                 "c47a50 e6b79a dd9a78 f0a0a8 e8c3a6 f5dfce 94512f "
                 "dd8f64 ffe0cc ff9db0 86c5e8 7fd0c0 f5c05a e8d3b0 b9cf7a ff9484 f3e8e0 e0a080 887f7a 403936"),
    "Aureus": _c("060503 100d07 18140b 221d11 383429 262218 4f4b3f 383429 2d291f fff8e4 a7a192 d1cab9 746f62 63521d 565246 "
                 "3ddc84 fffc70 ff842a ff4562 "
                 "d4af37 f0dc9a c79a2e e9c46a f2d98c e6d5a8 8f7020 "
                 "e0b93e fff3c4 f0a0a8 8fc3e8 7ed3c2 f5a83c d8c690 b8cc66 f58e7c f5eedc cfa640 807b6d 343028"),
    "Obsidian": _c("000000 090909 0f0f10 171718 2b2b2d 1c1c1e 3a3a3d 2b2b2d 232325 ffffff a9a9ae cfcfd3 66666b 3a3a3e 48484c "
                   "30d158 ffd60a ff9f0a ff453a "
                   "f2f2f3 d6d6d9 e2e2e5 e2e2e5 f2f2f3 d6d6d9 bdbdc2 "
                   "ffffff 7f7f87 e08bb0 b2b5c0 96c9c0 d3bd8a e3d8bb b0c493 cd9f96 e8e8ea f2f2f3 5c5c61 29292b"),
    "Cipher": _c("000501 020d05 05140a 0a1f11 223427 112117 374a3c 223427 18281d d5f5dc 86a08c abc8b2 586e5e 094c24 3d5143 "
                 "66ff99 fff04a ffa33d ff5a5a "
                 "0f9a48 7fcfa0 25b566 5fc7b8 2fc08a a5d8b2 0a6e34 "
                 "1fbf5f c9ffd8 e58fd0 6cc8ff 4fd8d0 d9c04a c5e0a0 a4e04a f08f80 dff5e4 3fcf88 637968 223025"),
    "Blueprint": _c("0e3468 113c78 143f80 184890 355a92 224b88 4c6d9e 355a92 184890 ffffff acbcd5 d0d9e6 8a9fc0 365d97 5373a2 "
                    "5cf09a ffee55 ffb03a ffa49e "
                    "cfe4ff ffffff a8d1ff f3c6ff 9fe8f5 dbe8ff 65a1ee "
                    "ffffff 8fb0ff ffa8d8 62e0ff 8ff0dc ffd27a ffeec0 cdf08a ffb0a5 eaf2ff cfe4ff 7e95b9 35598c"),
    "Gladius": _c("2a2e33 32373d 394047 424951 555b61 454b52 696e73 555b61 424951 ffffff b7b9bc d7d9da 9ca0a3 4f5e6b 6e7479 "
                  "52e08a ffe94d ffae45 ff9f9a "
                  "8fb4d0 d2dbe3 a9cbe2 d9c2e8 b4dede e3e6e9 7a99b2 "
                  "b4e2ff f0f4f7 f0b3cf 88a6ff 86dccb f4c665 e8dcb8 bfdc86 ffa699 eef1f4 a9cbe2 92969a 51555a"),
    "Marble": _c("e6e8ee f6f7fa ffffff f0f2f6 d3d8e2 edeff4 bcc4d2 dfe3eb ffffff 141824 535d71 3a4356 8b94a6 e4d8ff 5f6980 "
                 "12793a 6f5a00 c04500 a00828 "
                 "6d28d9 b8175c 1d55d8 a21caf 0b7285 46536b 4338ca "
                 "6d28d9 9d6cf0 d02c7c 0b76c9 087568 b57500 8a6a1f 5a8a10 cf3f4f 2f3850 7c3aed 7d879b d9dee7"),
    "Papyrus": _c("d9c49a f0e3c4 fdf6e6 f6ecd6 e0d8c8 f0e9d9 cbc2b2 e0d8c8 ffffff 2b1d0e 5a4e3f 4c3f30 a99f90 a4b3c2 6e6253 "
                  "14703a 7a5a00 b64602 a0061f "
                  "1f4e8c 7a2f6a 2f5fa8 7b3a96 1c6070 54484a 3b3f8c "
                  "1f4e8c 896ed2 b0326e 1f86a8 1c7068 a86800 86682a 54770f b8463a 4a3a28 3a55a0 9f9485 d2c5a9"),
    "Rosa": _c("f3a6c6 fcd9e7 fff4f8 fde6ee e3d3da f3e6eb d0bcc5 e3d3da ffffff 3a0a22 613f4f 552d41 b096a2 de96be 795566 "
               "0f7040 725800 b14602 a00018 "
               "b0136e 7a2aa0 a8327a 6a32b8 2b5fa0 6b3550 8a1560 "
               "b0136e bb5ba3 7a2fb8 1f74b8 0c7070 a86400 8a6420 4f7a10 c0404a 4a2038 a8327a a68b98 dfbac9"),
    "Alps": _c("a9d3ec d9eefa f5fbfe e8f4fb d4dde3 e7eef2 bcc7cf d4dde3 ffffff 06233a 435766 30485b 95a5b0 8fbed7 526879 "
               "007a40 7a5a00 b84802 a50030 "
               "0369a1 5b3fa8 0b6bb0 7b3fa0 0b6a7a 3f5870 1e4a8a "
               "0369a1 9171d7 b53080 1290b2 0a7468 a56a00 7d6420 4f7c14 c0453f 243c50 2563b8 899aa6 b9d0dd"),
    "Olive": _c("b4bf84 dde3bd f7f8ea ecf0d8 d9dbcb eaebdd c3c6b4 d9dbcb ffffff 20260a 454932 42472e a1a490 b4b89c 656952 "
                "007868 7a5600 b94401 a3002c "
                "323c06 7a3b73 2c5a74 7a4498 3f4f9a 4a4d42 2c3406 "
                "3c4806 7f74bd a83a70 2f74a8 137068 a26400 80661f 4a7d1c b5493a 353c1c 5a6018 969a85 c1c7a2"),
    "Terracotta": _c("df9a76 f3ccb8 fdf0e7 f8e2d5 dfd0c7 f0e2d9 cabab1 dfd0c7 ffffff 280d05 4f3931 4a3129 a8958d 97b1b9 6c564d "
                     "12703e 785600 ad4201 a00028 "
                     "0b5a7a 6f2a80 14608a 6c3a96 2f4f9a 57444a 08405a "
                     "0b5a7a 8161c7 b0306a 1e7daf 1c6b5a 9a5c00 7f5a20 50700f b03a30 4a2a1c 2c6a80 9d8a81 d5af9d"),
    "Capri": _c("72cec6 bdeae4 f0fbf9 def4f0 cfdedc e2eeed b7c9c7 cfdedc ffffff 042a2a 375252 214241 92a7a6 93acc6 506d6c "
                "0c7830 785800 b94801 a80034 "
                "12407f 8a2a78 0b5f8a 7a3a90 3a56a8 40524e 0c2c5c "
                "12407f 8c6ccd b0307a 1a85bd 0d6a5c 9a5c00 86641e 4c7410 b8433a 1f4a48 2f5a9a 869d9c a1cdc8"),
}
DEFAULT_COLOR = "Classic"
LIGHT = {"Marble", "Papyrus", "Rosa", "Alps", "Olive", "Terracotta", "Capri"}
# Classic's tints are kept as they were; the others are mixed from the status colour and the card
CLASSIC_TINTS = {"GOOD": ("#12251a", "#1f6b3a"), "WARNING": ("#2a2410", "#6b5a12"), "SERIOUS": ("#2d1d10", "#7c4a1b"),
                 "CRITICAL": ("#2d1416", "#7a2a2d")}


@dataclass(frozen=True)
class Layout:
    nav: str = "top"  # where the tabs and the Start/Stop buttons are: "top", "side", "bottom", "two rows" or
    # "beside": over the tab only, next to the model list, which has Start/Stop and stays on every tab
    gauges: bool = False  # the live numbers over every tab
    stack: bool = False  # a tab's panes under each other, not side by side
    order: int = 1  # -1: the panes the other way round
    tiles: int = 9  # number tiles in a row before the next row
    across: int = 3  # tiles beside each other on the Overview, cards on Settings
    size: tuple = (1100, 700)  # the window at first, and the least it can be
    least: tuple = (1040, 680)


LAYOUTS = {
    "Classic": Layout(),
    "Sidebar": Layout(nav="side", size=(1330, 700), least=(1270, 680)),
    "Cockpit": Layout(nav="bottom", gauges=True, order=-1, size=(1140, 860), least=(1040, 780)),
    "Workbench": Layout(nav="beside", size=(1440, 780), least=(1360, 680)),
    "Tower": Layout(nav="two rows", stack=True, order=-1, tiles=4, across=2, size=(820, 1160), least=(800, 1080)),
}
DEFAULT_LAYOUT = "Classic"

# what somebody new sees; if that layout's least window doesn't fit the screen, DEFAULT_LAYOUT with the same colours
NEW_LAYOUT, NEW_COLOR = "Cockpit", "Imperial"

# the mini panel's own names for its colours. Classic keeps the ones it always had, like its tints
_MINI = {"BACK": "SURFACE", "EDGE": "BORDER", "INK": "INK", "LABEL": "INK_2", "NONE": "INK_2", "HOT": "CRITICAL",
         "AMBER": "WARNING", "GOOD": "GOOD", "CPU": "HARDWARE", "GPU": "GPU"}
CLASSIC_MINI = {"BACK": "#141518", "EDGE": "#373a41", "INK": "#e5e7eb", "LABEL": "#9ca3af", "NONE": "#9ca3af", "HOT": "#f87171",
                "AMBER": "#f59e0b", "GOOD": "#4ade80", "CPU": "#60a5fa", "GPU": "#ff7a1a"}


def mini(color):
    """{name: (r, g, b)} for the mini panel in a colour option."""
    values = CLASSIC_MINI if color == "Classic" else {name: COLORS[color][key] for name, key in _MINI.items()}
    return {name: tuple(bytes.fromhex(v[1:])) for name, v in values.items()}


def fits(layout, room, scale=1.0):
    """True if the layout's least window fits in `room`, a (width, height) in pixels."""
    return all(round(need * scale) <= have for need, have in zip(LAYOUTS[layout].least, room))


def for_new_people(rooms, scale=1.0):
    """The settings somebody new starts with. `rooms`: a (width, height) for each screen."""
    layout = NEW_LAYOUT if any(fits(NEW_LAYOUT, room, scale) for room in rooms) else DEFAULT_LAYOUT
    return {"layout": layout, "color": NEW_COLOR}
