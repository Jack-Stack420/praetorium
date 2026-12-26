"""Linux: what the installed Praetorium (the .deb, tools/build-deb.py) does that one started from the source doesn't. At its
start it takes over what an earlier copy left switched on, so that login and the key never lead to a copy that is gone, and it
offers to close another copy that is open. Nothing that is off is switched on."""
import os

from . import single
from .where import INSTALLED

TITLE = "Praetorium"


def take_over():
    """Start at login and the mini panel's key, if they are there, start this Praetorium from now on."""
    if INSTALLED:
        from . import autostart, gnomekeys
        for work in (autostart.take_over, lambda: gnomekeys.Keys().take_over()):
            try:
                work()
            except (OSError, UnicodeDecodeError):
                pass  # Settings shows it as off


def forget():
    """`praetorium --forget`, run for each signed-in user as the package is removed: takes away the login file and the key if
    they start this Praetorium. Settings and history stay."""
    if INSTALLED:
        from . import autostart, gnomekeys
        autostart.set_startup(False)
        keys = gnomekeys.Keys()
        if keys.on():
            keys.set(False)
    return 0


def question(path):
    home = os.path.expanduser("~")
    folder = os.path.dirname(path)
    if folder.startswith(home + os.sep):
        folder = "~" + folder[len(home):]
    return (f"Another copy of Praetorium is open, from\n{folder}\n\nClose it and open the installed one? A model that is running "
            "keeps running.")


def _ask(text):
    import tkinter as tk
    from . import dialogs, theme, winstyle
    from .icon import set_icon
    root = tk.Tk(className="Praetorium")
    try:
        root.withdraw()
        winstyle.fit_text(root)
        root.title(TITLE)
        theme.apply(root)
        set_icon(root)
        return dialogs.askyesno(TITLE, text, root)
    finally:
        root.destroy()


def make_room(ask=_ask):
    """If another copy is open, ask whether this one takes its place. After a no, that one is shown, as at any second start."""
    other = single.other_copy() if INSTALLED else None
    if other and ask(question(other[1])):
        single.end(other[0])
