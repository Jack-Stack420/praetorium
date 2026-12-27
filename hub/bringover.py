"""At the start of Praetorium.exe: which folder its data is in, and bringing an older one over (olddata.py). What is
asked and shown. hub.py calls settle() before any module that takes its paths from where.DATA is loaded."""
import atexit
import datetime as dt
import os
import queue
import shutil
import tempfile
import threading

from . import olddata, where

TITLE = "Praetorium"
PRINTING = ("--cleanup", "--history", "--library", "--graphics")  # they show something and end: nothing is moved for them


def date(t):
    d = dt.datetime.fromtimestamp(t)
    return f"{d.day} {d:%B %Y, %H:%M}"


def offer_text(source, home):
    return (f"Settings and logs of an earlier Praetorium were found:\n{source}\n(last used {date(olddata.last_used(source))})"
            f"\n\nBring them over? They are copied to\n{home}\nwhere every version finds them from now on. The old folder "
            "stays as it is, and so does the desktop icon: the gear button > Desktop shortcut makes it open this version."
            "\n\nNo: start with nothing. You won't be asked again.")


def swap_text(source, home):
    return (f"There is a data folder beside Praetorium.exe (last used {date(olddata.last_used(source))}), and Praetorium has "
            f"data already (last used {date(olddata.last_used(home))}).\n\nUse the folder beside Praetorium.exe instead? It "
            "is copied; the two aren't mixed, and today's data is only renamed, so nothing is lost.\n\n"
            "If you keep today's, you won't be asked again.")


def running_text(source):
    return (f"Your settings and logs are about to be copied to their new place, but the Praetorium they belong to is still "
            f"open:\n{os.path.dirname(source)}\n\nQuit it first: right-click its icon beside the clock > Quit. Then press Yes."
            "\n\nYes: try again. No: close this Praetorium; nothing was changed.")


def not_swapped_text(why):
    return (f"The folder beside Praetorium.exe couldn't be brought over. {why}\n\nPraetorium goes on with the data it has, and "
            "asks again at the next start.")


def failed_text(source, why):
    return (f"Your settings and logs couldn't be copied to their new place yet. {why}\n\nNothing is lost: Praetorium uses them "
            f"where they are for now\n({source})\nand tries again at the next start. If its chat window is open, close it first.")


class Screen:
    """The questions and the progress window, in the look of the rest. Made only if there is something to show."""

    def __init__(self):
        import tkinter as tk
        from . import dialogs, theme
        from .icon import ICON
        self.dialogs, self.root = dialogs, tk.Tk()
        self.root.withdraw()
        self.root.title(TITLE)
        theme.apply(self.root)
        try:
            self.root.iconbitmap(default=ICON)
        except tk.TclError:
            pass

    def ask(self, text):
        return self.dialogs.askyesno(TITLE, text, self.root)

    def ask_swap(self, text):
        return self.dialogs.askswap(TITLE, text, self.root)

    def tell(self, text):
        self.dialogs.showwarning(TITLE, text, self.root)

    def work(self, job):
        """job(progress) on a thread, with a progress window. Returns its result or raises what it raised."""
        import tkinter as tk
        from tkinter import ttk
        from . import theme
        from .winstyle import dark_title_bar
        window = tk.Toplevel(self.root, bg=theme.PAGE)
        window.withdraw()  # until it is in its place
        window.title(TITLE)
        window.resizable(False, False)
        window.protocol("WM_DELETE_WINDOW", lambda: None)  # it takes seconds; ending it half way is safe but pointless
        tk.Label(window, text="Copying your settings and logs to their new place…", bg=theme.PAGE, fg=theme.INK,
                 font=theme.FONT).pack(padx=24, pady=(18, 8), anchor="w")
        bar = ttk.Progressbar(window, length=380, maximum=1000)
        bar.pack(padx=24, pady=(0, 20))
        dark_title_bar(window)
        window.update_idletasks()
        window.geometry(f"+{(window.winfo_screenwidth() - window.winfo_reqwidth()) // 2}"
                        f"+{(window.winfo_screenheight() - window.winfo_reqheight()) // 2}")
        window.deiconify()
        window.lift()
        ended, state = queue.Queue(), [0.0]

        def run():
            try:
                ended.put((job(lambda done, total: state.__setitem__(0, done / max(1, total))), None))
            except Exception as e:
                ended.put((None, e))

        def look():
            bar["value"] = 1000 * state[0]
            if ended.empty():
                window.after(100, look)
            else:
                window.destroy()

        threading.Thread(target=run, daemon=True).start()
        look()
        self.root.wait_window(window)
        result, problem = ended.get()
        if problem:
            raise problem
        return result

    def close(self):
        self.root.destroy()


def fetch(source, home, screen, swap=False):
    """Bring `source` over. Returns the folder to use now, or None to quit. If it can't be, that is `source`
    itself, or HOME with the data it has (`swap`)."""
    while True:
        try:
            screen.work(lambda progress: olddata.bring(source, home, progress))
            return home
        except olddata.Running:
            if not screen.ask(running_text(source)):
                return None
        except Exception as e:
            why = str(e) if isinstance(e, olddata.Problem) else f"({type(e).__name__})"
            screen.tell(not_swapped_text(why) if swap else failed_text(source, why))
            return home if swap else source


def choose(home, root, find, make_screen=Screen):
    """The folder to use, after bringing over what is to be brought; None to quit without starting."""
    try:
        olddata.finish(home)
    except OSError:
        pass  # it is copied again
    what, source = olddata.decide(home, root, find)
    if what is None:
        return home
    screen = make_screen()
    try:
        if what == "offer" and not screen.ask(offer_text(source, home)):
            olddata.remember(home, source)
            return home
        if what == "swap" and not screen.ask_swap(swap_text(source, home)):
            olddata.remember(home, source)
            return home
        return fetch(source, home, screen, what == "swap")
    finally:
        screen.close()


def settle(argv):
    """Set where.DATA for this start. False: don't start."""
    if not where.FROZEN and not where.LINUX:
        return True
    home = where.HOME
    if "--selftest" in argv:  # it must work, and change nothing, whatever data there is
        folder = tempfile.mkdtemp(prefix="praetorium-selftest-")
        atexit.register(shutil.rmtree, folder, ignore_errors=True)
        where.use(folder)
        return True
    if where.LINUX:  # there was no Praetorium for Linux that kept its data elsewhere
        where.use(home)
        return True
    beside = os.path.join(where.ROOT, "data")
    if any(word in argv for word in PRINTING):
        where.use(beside if not olddata.is_data(home) and olddata.is_data(beside) else home)
        return True
    import win32api
    import win32event
    import winerror
    from . import instance
    if instance.running():  # it is shown instead
        where.use(home)
        return True
    mutex = win32event.CreateMutex(None, False, instance.MUTEX_NAME + "-moving")
    try:
        if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
            return False  # another start is at it, with its window on screen
        folder = choose(home, where.ROOT, lambda: olddata.candidates(where.ROOT, os.environ.get("LOCALAPPDATA")))
        if folder:
            where.use(folder)
        return bool(folder)
    finally:
        win32api.CloseHandle(mutex)
