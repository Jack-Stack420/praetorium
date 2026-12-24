"""Main window: the header (tabs and quick actions) over one tab at a time, or the Settings page.

To add a feature later, write a Pane subclass (see pane.py) and register it in a tab of
HubApp.TABS - the window layout does not need to change. Shared services are made by HubCore
(core.py); the app exposes them (app.store, app.runner, ...) and every pane receives the app.
A pane may define on_runner_event() to react when a model starts or stops, on_show() to catch up
when its tab is opened (panes on other tabs should not redraw; see winfo_viewable), and on_tick(),
called once a second.
"""
import os
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from . import cards, detect, dialogs, opening, theme, where
from .core import QUIT_TITLE, HubCore, HubUI
from .hardware import HardwareMonitor
from .icon import ICON, ensure_icons
from .runner import IDLE, READY
from .sampler import LOG_DIR
from .views.agents import AgentsPane
from .views.hardware import HardwarePane
from .views.history import HistoryPane
from .views.library import LibraryPane
from .views.monitor import MonitorPane
from .views.profiles import ProfilesPane
from .views.settings import SettingsPane
from .views.tips import Tips
from .views.traffic import TrafficPane
from .views.widgets import ellipsize
from .winstyle import dark_title_bar, set_app_id

SETTINGS = "Settings"  # the page behind the gear button; it has no tab
CHIP_WIDTH = 240  # pixels for the status text, less where the header has no room for that
CHIP_DOTS = {"ready": theme.GOOD, "busy": theme.WARNING, "off": "#6b7280"}
FOLDER_ICON, SETTINGS_ICON = "\ue838", "\ue713"  # Segoe MDL2 Assets


class HubApp(tk.Tk, HubUI):
    # (tab name, [(pane class, grid column weight), left to right]). The first tab opens.
    TABS = [("Models", [(ProfilesPane, 1), (MonitorPane, 2)]),
            ("Library", [(LibraryPane, 1)]),
            ("Hardware", [(HardwarePane, 1)]),
            ("Traffic", [(TrafficPane, 1)]),
            ("Agents", [(AgentsPane, 1)]),
            ("History", [(HistoryPane, 1)])]

    def __init__(self, store=None, runner=None, monitor=None, tray=None, gpu=None, traffic=None,
                 agents=None, mini=False, **core_options):
        set_app_id()
        super().__init__()
        self.title("Praetorium")
        self.geometry("1100x700")
        self.minsize(1040, 680)
        theme.apply(self)
        dark_title_bar(self)
        try:
            ensure_icons()
            self.iconbitmap(default=ICON)  # this window and every dialog
        except (OSError, tk.TclError):
            pass  # keep Tk's icon rather than fail to open
        self.core = HubCore(self, store=store, runner=runner, monitor=monitor, tray=tray, gpu=gpu,
                            traffic=traffic, agents=agents, **core_options)
        # the panes reach the services through the app
        for name in ("store", "runner", "monitor", "usage", "gpu", "traffic", "agents", "hardware"):
            setattr(self, name, getattr(self.core, name))
        self.tips = Tips(self)
        self._menu = None  # the Start button's
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.core.start_tray()
        if mini:
            self.core.start_mini()  # its own window: the X here doesn't close it, Quit does
        for first, interval, pump in self.core.pumps():
            self.after(first, self._pump, interval, pump)
        self.core.look_for_models()  # at every launch; a server left running is picked up after it
        self.after(1000, self._tick)

    @property
    def tray(self):
        return self.core.tray

    def _pump(self, interval, pump):
        self.after(interval, self._pump, interval, pump)  # first, so an open dialog doesn't stop it
        pump()

    def destroy(self):
        self.tips.hide()
        self.core.close()
        super().destroy()

    # ---- layout
    def _build(self):
        header = tk.Frame(self, bg=theme.HEADER, padx=16, pady=10)
        header.pack(fill="x")
        self.accent_line = tk.Frame(self, height=3, bg=theme.ACCENT)
        self.accent_line.pack(fill="x")
        tabs = self.tab_bar = tk.Frame(header, bg=theme.HEADER)
        tabs.pack(side="left")
        actions = self.actions = tk.Frame(header, bg=theme.HEADER)
        actions.pack(side="right")
        self._build_actions(actions)
        header.bind("<Configure>", lambda e: self._header())

        main = ttk.Frame(self, padding=(16, 14, 16, 16))
        main.pack(fill="both", expand=True)
        main.rowconfigure(0, weight=1)
        main.columnconfigure(0, weight=1)
        self.panes = []  # of every tab
        self.tabs = {}  # name -> (frame, its panes)
        self.tab_buttons = {}
        self._dots = {}  # the little squares on the tab buttons (kept, or Tk drops the images)
        self.tab = None
        self.last_tab = self.TABS[0][0]
        for name, panes in self.TABS + [(SETTINGS, [(SettingsPane, 1)])]:
            frame = ttk.Frame(main)
            frame.rowconfigure(0, weight=1)
            made = []
            for col, (cls, weight) in enumerate(panes):
                pane = cls(frame, self)
                pane.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 12, 0))
                frame.columnconfigure(col, weight=weight, uniform="panes")
                made.append(pane)
            self.panes.extend(made)
            self.tabs[name] = (frame, made)
            if name == SETTINGS:
                continue
            dot = self._dots[name] = tk.PhotoImage(master=self, width=12, height=8)
            dot.put(theme.TAB_COLORS.get(name, theme.ACCENT), to=(0, 0, 8, 8))
            button = ttk.Button(tabs, text=name, style="Tab.TButton", takefocus=False, compound="left",
                                image=dot, command=lambda n=name: self.show_tab(n))
            button.pack(side="left", padx=(0, 4))
            self.tab_buttons[name] = button
        self.show_tab(self.TABS[0][0])
        self.show_status(self.core.status_text)

    def _build_actions(self, parent):
        chip = self.chip = tk.Frame(parent, highlightthickness=1, padx=10, pady=5)
        self.chip_dot = tk.Frame(chip, width=9, height=9)
        self.chip_dot.pack(side="left", padx=(0, 8))
        self.status = tk.Label(chip, font=theme.FONT_SMALL, fg=theme.INK)
        self.status.pack(side="left")
        self.chip_font = tkfont.Font(font=theme.FONT_SMALL)
        chip.pack(side="left", padx=(0, 10))

        def add(text, command, style="TButton"):
            b = ttk.Button(parent, text=text, style=style, command=command, takefocus=False)
            b.pack(side="left", padx=(0, 5))
            return b

        self.btn_start = add("Start ▾", self.start_menu, "Accent.TButton")
        self.btn_stop = add("Stop", self.core.stop)
        self.btn_chat = add("Open chat", self.open_chat)
        self.btn_logs = add(FOLDER_ICON, self.open_logs, "Icon.TButton")
        self.btn_settings = add(SETTINGS_ICON, self.toggle_settings, "Icon.TButton")

        r = self.runner
        for widget, provider in (
                (chip, lambda e: cards.status(self.core.status_text, self.core.chip()[0])),
                (self.btn_start, lambda e: cards.start()),
                (self.btn_stop, lambda e: cards.stop(r.profile)),
                (self.btn_chat, lambda e: cards.chat(r.profile if r.state == READY else None)),
                (self.btn_logs, lambda e: cards.logs(LOG_DIR)),
                (self.btn_settings, lambda e: cards.settings())):
            self.tips.add(widget, provider)

    def show_tab(self, name):
        if name == self.tab:
            return
        self.tips.hide()
        if self.tab:
            self.tabs[self.tab][0].grid_remove()  # unmapped, so its panes stop redrawing
            if self.tab != SETTINGS:
                self.last_tab = self.tab
        self.tab = name
        frame, panes = self.tabs[name]
        frame.grid(row=0, column=0, sticky="nsew")
        # a pane with sub-tabs says which colour what it shows has
        color = next((p.accent() for p in panes if hasattr(p, "accent")),
                     theme.TAB_COLORS.get(name, theme.ACCENT))
        self.paint(color, theme.NEUTRAL if name == SETTINGS else color)
        for key, button in self.tab_buttons.items():
            on = key == name
            button.configure(style="TabOn.TButton" if on else "Tab.TButton",
                             image="" if on else self._dots[key])
        self.update_idletasks()  # map the tab before its panes look whether they are visible
        for pane in panes:
            if hasattr(pane, "on_show"):
                pane.on_show()

    def paint(self, color, line=None):
        """Colour the filled buttons, the hover cards and the line under the header."""
        theme.set_accent(self, color)
        self.tips.accent = color
        self.accent_line.configure(bg=line or color)

    def toggle_settings(self):
        self.show_tab(self.last_tab if self.tab == SETTINGS else SETTINGS)

    # ---- the header
    def _tick(self):
        self.after(1000, self._tick)
        if self.winfo_viewable():
            self._header()
        for pane in self.panes:  # hidden or not
            if hasattr(pane, "on_tick"):
                pane.on_tick()

    def _header(self):
        text, kind = self.core.chip()
        background, edge = theme.TINTS[theme.GOOD] if kind == "ready" else (theme.SURFACE, theme.BUTTON_BORDER)
        self.chip.configure(bg=background, highlightbackground=edge, highlightcolor=edge)
        self.chip_dot.configure(bg=CHIP_DOTS[kind])
        width = self._chip_room()
        # a long name is cut, never the "running 12 min" after it
        name, sep, up = text.rpartition(" · running")
        if sep:
            tail = sep + up
            text = ellipsize(self.chip_font, name, width - self.chip_font.measure(tail)) + tail
        self.status.configure(bg=background, text=ellipsize(self.chip_font, text, width))
        state = self.runner.state
        self.btn_stop.state(["!disabled"] if state != IDLE else ["disabled"])
        self.btn_chat.state(["!disabled"] if state == READY else ["disabled"])

    def _chip_room(self):
        """Pixels for the status text: what the tabs and the buttons leave of the window's width."""
        if self.winfo_width() <= 1 or self.chip.winfo_reqwidth() <= 1:  # not laid out yet
            return CHIP_WIDTH
        buttons = self.actions.winfo_reqwidth() - self.chip.winfo_reqwidth()  # their gaps and the chip's too
        around = self.chip.winfo_reqwidth() - self.status.winfo_reqwidth()  # the dot and the chip's edges
        room = self.winfo_width() - 32 - self.tab_bar.winfo_reqwidth() - buttons - around - 8
        return max(0, min(CHIP_WIDTH, room))

    def build_start_menu(self):
        menu = tk.Menu(self, tearoff=False, bg=theme.BUTTON, fg=theme.INK, activebackground=theme.SELECT,
                       activeforeground=theme.INK, disabledforeground=theme.DISABLED, font=theme.FONT)
        for pid, name, can_start, running in self.core.tray_state()["profiles"]:
            menu.add_command(label=("● " if running else "    ") + name,
                             state="normal" if can_start else "disabled",
                             command=lambda i=pid: self.core.start(i))
        if menu.index("end") is None:
            menu.add_command(label=detect.NONE_TITLE if self.store.found else detect.LOOKING, state="disabled")
        return menu

    def start_menu(self):
        self.tips.hide()
        if self._menu:  # the last one; not destroyed sooner, as its click may still be on the way
            self._menu.destroy()
        menu = self._menu = self.build_start_menu()
        b = self.btn_start
        try:
            menu.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height() + 2)
        finally:
            menu.grab_release()

    # ---- what the core asks of the window (HubUI)
    def show_status(self, text):
        self._header()
        for pane in self.panes:
            if hasattr(pane, "on_runner_event"):
                pane.on_runner_event()

    def models_changed(self):
        for pane in self.panes:
            if hasattr(pane, "on_models"):
                pane.on_models()

    def refresh_tuning(self):
        for pane in self.panes:
            if hasattr(pane, "on_tuning"):
                pane.on_tuning()

    def popup(self, title, text):
        self.tips.hide()
        dialogs.showwarning(title, text, parent=self)

    def error(self, title, text):
        self.tips.hide()
        dialogs.showerror(title, text, parent=self)

    # ---- used by the header and the panes
    def open_chat(self):
        self.core.open_chat()

    def open_logs(self):
        os.makedirs(LOG_DIR, exist_ok=True)
        self.open_folder(LOG_DIR)

    def open_folder(self, path):
        self._report(opening.folder(path))

    def open_file(self, path):
        self._report(opening.file(path))

    def _report(self, problem):
        if problem:
            dialogs.showinfo("Nothing to open", problem, parent=self)

    # ---- window and tray
    def is_hidden(self):
        return self.state() in ("withdrawn", "iconic")

    def show_window(self):
        if self.is_hidden():
            self.deiconify()
            self.core.look_for_models()  # opened again from the tray
        self.lift()
        self.focus_force()
        box = dialogs.current() or self.grab_current()  # keep an open dialog on top
        if box is not None:
            box.winfo_toplevel().lift()
        self._header()

    def show_place(self, place):
        """Open the tab an alert is about, unless a dialog is waiting for an answer."""
        if dialogs.current() or self.grab_current():
            return
        tab, sub = place
        if tab in self.tabs:
            self.show_tab(tab)
            if sub:
                for pane in self.tabs[tab][1]:
                    if sub in getattr(pane, "subs", {}):
                        pane.show_sub(sub)

    def _bring_dialog_forward(self):
        """True if a dialog is waiting for an answer (it is shown instead of doing anything else)."""
        box = dialogs.current() or self.grab_current()
        if box is None:
            return False
        self.show_window()
        self.bell()
        return True

    def hide_to_tray(self):
        if self._bring_dialog_forward():
            return
        self.tips.hide()
        self.withdraw()
        self.core.tray_hint()

    def _on_close(self):
        """The window's X: hide to the tray; without a tray icon, quit."""
        if self.tray and self.tray.alive:
            self.hide_to_tray()
        else:
            self.quit_app()

    def quit_app(self):
        if self._bring_dialog_forward():
            return
        question = self.core.quit_question()
        if question:
            ans = dialogs.askyesnocancel(QUIT_TITLE, question, parent=self)
            if ans is None:
                return
            if ans:
                self.core.stop_for_quit()
        self.destroy()


def run(selftest=False, hidden=False):
    """hidden: start in the tray, with no window (the Startup shortcut's --tray). Without a tray
    icon the window opens all the same. Returns the self-test's exit code."""
    where.let_go_of_dlls()  # before anything is started from here
    tray = mutex = None
    if not selftest:  # the self-test must work while a Hub is already open
        try:
            from . import instance
            from .tray import Tray
        except ImportError:
            pass  # no pywin32: no tray, and the X quits as before
        else:
            mutex, go = instance.claim()  # held until the process ends
            if not go:
                return
            tray = Tray()
    # the self-test must not run or end the sensor reader: a Hub that is open may be using it
    app = HubApp(tray=tray, mini=not selftest, **({"hardware": HardwareMonitor()} if selftest else {}))
    wrong = []
    if selftest:  # open, draw once, close - used to check the window builds
        app.report_callback_exception = lambda kind, e, trace: wrong.append(f"window: {kind.__name__}: {e}")
        if where.FROZEN:  # every page, not just the first
            for i, name in enumerate(list(app.tabs)):
                app.after(300 + 250 * i, app.show_tab, name)
        app.after(800 + (250 * len(app.tabs) if where.FROZEN else 0), app.destroy)
    elif hidden and app.tray and app.tray.alive:
        app.withdraw()  # before the first draw, so it doesn't flash
    app.mainloop()
    if selftest:
        if where.FROZEN:
            from . import packaged
            wrong += packaged.problems()
        for line in wrong:
            print(line)
        print("SELFTEST", "FAIL" if wrong else "PASS")
        return 1 if wrong else 0
