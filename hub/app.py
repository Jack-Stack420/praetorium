"""Main window: the header (tabs and quick actions) with one tab at a time, or the Settings page. Where the header and the
panes go is the layout's to say (theme.layout, from looks.py); every part is made once, here or in views/.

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

from . import cards, detect, dialogs, looks, opening, settings, theme, where, winstyle
from .core import QUIT_TITLE, HubCore, HubUI
from .hardware import HardwareMonitor
from .icon import set_icon
from .runner import IDLE, READY
from .sampler import LOG_DIR
from .system import LINUX
from .views.agents import AgentsPane
from .views.gauges import Gauges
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
SIDE_CHIP = 142  # the same with the tabs down the side
ASIDE = 304  # pixels for the model list where it stays beside every tab
LOGIN_WAIT = 20  # Linux: seconds a start at login waits for the desktop to have a place for the tray icon
CHIP_DOTS = {"ready": "GOOD", "busy": "WARNING", "off": "OFF"}


class HubApp(tk.Tk, HubUI):
    # (tab name, [(pane class, grid column weight), left to right]). The first tab opens.
    TABS = [("Models", [(ProfilesPane, 1), (MonitorPane, 2)]),
            ("Library", [(LibraryPane, 1)]),
            ("Hardware", [(HardwarePane, 1)]),
            ("Traffic", [(TrafficPane, 1)]),
            ("Agents", [(AgentsPane, 1)]),
            ("History", [(HistoryPane, 1)])]

    def __init__(self, store=None, runner=None, monitor=None, tray=None, gpu=None, traffic=None,
                 agents=None, mini=False, hidden=False, **core_options):
        set_app_id()
        super().__init__(**({"className": "Praetorium"} if LINUX else {}))  # the desktop groups windows by it
        if hidden:  # Linux would show it as soon as it has a size; run() says whether it stays hidden
            self.withdraw()
        winstyle.fit_text(self)
        self.title("Praetorium")
        self.scale = max(1, theme.scale(self))  # of text: 1, as Windows stretches this window itself
        self.look_note = ""  # for the Look card: why the saved layout isn't the one shown
        self._first_look(settings.load(core_options.get("settings_path", settings.PATH)))
        theme.apply(self)
        dark_title_bar(self)
        try:
            set_icon(self)  # and every dialog's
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
            self.core.start_mini(self._linux_mini() if LINUX else None)  # its own window: the X here doesn't close it, Quit does
        for first, interval, pump in self.core.pumps():
            self.after(first, self._pump, interval, pump)
        self.core.look_for_models()  # at every launch; a server left running is picked up after it
        self.after(1000, self._tick)

    def _linux_mini(self):
        from . import gnomekeys, linuxmini
        s, keys = self.core.settings, gnomekeys.Keys()
        return linuxmini.MiniPanel(self, s["mini_x"], s["mini_y"], s["mini_opacity"], s["mini_click_through"], s["color"],
                                   keys.text() if keys.on() else "")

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

    # ---- the look
    work_areas = staticmethod(winstyle.work_areas)

    def _first_look(self, saved):
        """Take up the saved look, on the first screen its layout fits on. On none: Classic, until there is one."""
        areas = self.work_areas()
        area = next((a for a in areas if looks.fits(saved["layout"], winstyle.room(a), self.scale)), None)
        layout = saved["layout"]
        if areas and area is None and layout != looks.DEFAULT_LAYOUT:
            self.look_note = f"{self._too_small(layout, areas[0])} So this is {looks.DEFAULT_LAYOUT}, until it fits."
            layout = looks.DEFAULT_LAYOUT
        theme.use(saved["color"], layout)
        area = area or (areas[0] if areas else None)
        wide, high = self._set_size(area)
        if area and (area != areas[0] or high > .75 * winstyle.room(area)[1]):  # else Windows finds it a place
            room = winstyle.room(area)
            self.geometry(f"+{area[0] + max(0, room[0] - wide) // 2}+{area[1] + max(0, room[1] - high) // 2}")

    def _too_small(self, layout, area):
        need, room = (tuple(round(n * self.scale) for n in looks.LAYOUTS[layout].least)), winstyle.room(area)
        return f"{layout} needs a window of {need[0]} x {need[1]}, and this screen has room for {room[0]} x {room[1]}."

    def _set_size(self, area):
        """The layout's own window size, or what the screen has room for; never under its least. Returns it."""
        least, size = ([round(n * self.scale) for n in pair] for pair in (theme.layout.least, theme.layout.size))
        if area:
            size = [max(few, min(want, room)) for few, want, room in zip(least, size, winstyle.room(area))]
        self.minsize(*least)
        self.geometry("{}x{}".format(*size))
        return size

    def set_look(self, color=None, layout=None):
        """Another colour option or layout: the same window, built again, and the choice is saved. The services carry on:
        a running model, the readings and the logs don't notice. Returns why nothing was changed, or None."""
        color, layout = (None if color == theme.COLOR else color), (None if layout == theme.layout_name else layout)
        if not color and not layout and not self.look_note:
            return None
        if dialogs.current() or self.grab_current():
            return "Answer the open question first."
        area = None
        if layout:
            areas = self.work_areas(self)
            if areas and layout != looks.DEFAULT_LAYOUT and not looks.fits(layout, winstyle.room(areas[0]), self.scale):
                other = any(looks.fits(layout, winstyle.room(a), self.scale) for a in areas[1:])
                return self._too_small(layout, areas[0]) + (
                    " It fits on your other screen: move the window there first." if other else "") + " Nothing was changed."
            area = areas[0] if areas else None
        changes = {key: name for key, name in (("color", color), ("layout", layout)) if name}
        if layout or not color:  # chosen by hand: also the Classic that only stood in for another layout
            self.look_note = ""
            changes["layout"] = layout or theme.layout_name
        theme.use(color, layout)
        self._rebuild()
        if layout:
            self._refit(area)
        problem = self.core.set_look(changes)
        said = " and ".join(name for name in (layout, color) if name) or theme.layout_name
        self._look_says(problem or f"{said}: saved.", not problem)
        return None

    def _rebuild(self):
        """Every widget made again, showing the same page. What the panes remember is in their kept()."""
        tab, last = self.tab, self.last_tab
        kept = {type(p): p.kept() for p in self.panes if hasattr(p, "kept")}
        self.tips.hide()
        old = [w for w in self.winfo_children() if not isinstance(w, tk.Toplevel)]
        self._stop_timers(old)
        for widget in old:
            widget.destroy()
        self._menu = None  # it was one of them
        theme.apply(self)
        dark_title_bar(self)
        self._build()
        self.show_tab(tab)
        self.last_tab = last
        for pane in self.panes:
            if type(pane) in kept:
                pane.resume(kept[type(pane)])

    def _stop_timers(self, widgets):
        """Cancel what these widgets and those in them still wait for with after(): destroy() leaves it to fail."""
        gone, todo = set(), list(widgets)
        while todo:
            widget = todo.pop()
            gone.update(widget._tclCommands or ())
            todo += widget.winfo_children()
        for timer in self.tk.splitlist(self.tk.call("after", "info")):
            script = self.tk.splitlist(self.tk.call("after", "info", timer))[0]
            if str(script).split(" ")[0] in gone:
                self.tk.call("after", "cancel", timer)  # not after_cancel(): the widget drops its own command

    def _refit(self, area):
        """The new layout's window size, kept whole on the screen it is on."""
        full = winstyle.maximised(self)
        if full:
            winstyle.maximised(self, False)
        x, y = self.winfo_x(), self.winfo_y()
        wide, high = self._set_size(area)
        if area:
            edge = winstyle.frame()
            x = max(area[0], min(x, area[2] - wide - edge[0]))
            y = max(area[1], min(y, area[3] - high - edge[1]))
            self.geometry(f"+{x}+{y}")
        if full:
            self.update_idletasks()
            winstyle.maximised(self, True)

    def _look_says(self, text, fine):
        for pane in self.panes:
            if isinstance(pane, SettingsPane):
                pane.look_says(text, fine)

    # ---- layout
    def _build(self):
        """The header's parts and the panes, placed as theme.layout says. The parts are the same in every layout."""
        look = self.look = theme.layout
        side, rows, beside = (look.nav == kind for kind in ("side", "two rows", "beside"))
        root, aside = self, None
        if beside:  # the first tab's first pane, on the left of every tab, with the Start buttons over it
            aside = tk.Frame(root, bg=theme.HEADER, padx=12, pady=12, width=self._aside_width())
            aside.pack(side="left", fill="y")
            aside.pack_propagate(False)
            tk.Frame(root, width=1, bg=theme.BORDER).pack(side="left", fill="y")
            root = tk.Frame(self, bg=theme.PAGE)
            root.pack(side="left", fill="both", expand=True)
        edge = {"side": "left", "bottom": "bottom"}.get(look.nav, "top")
        header = self.header = tk.Frame(root, bg=theme.HEADER, padx=10 if side else 16, pady=14 if side else 10)
        self.accent_line = tk.Frame(root, bg=theme.ACCENT, **{"width" if side else "height": 3})
        self.gauges = Gauges(root, self) if look.gauges else None
        if self.gauges:
            self.gauges.pack(side="top", fill="x")
        for part in (header, self.accent_line):
            part.pack(side=edge, fill="y" if side else "x")
        tabs = self.tab_bar = tk.Frame(header, bg=theme.HEADER)
        actions = self.actions = tk.Frame(aside or header, bg=theme.HEADER)
        tabs.pack(side="top" if side or rows else "left", fill="x" if side or rows else "none")
        wide = side or rows or beside
        actions.pack(side="bottom" if side else "top" if wide else "right", fill="x" if wide else "none",
                     pady=(10 if rows else 0, 10 if beside else 0))
        self._build_actions(actions)
        header.bind("<Configure>", lambda e: self._header())

        main = ttk.Frame(root, padding=(16, 14, 16, 16))
        main.pack(side="top", fill="both", expand=True)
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
            made = []
            if aside and name == self.TABS[0][0]:
                pane = panes[0][0](aside, self)
                pane.pack(side="top", fill="both", expand=True)
                made.append(pane)
                panes = panes[1:]
            for i, (cls, weight) in enumerate(panes):
                pane = cls(frame, self)
                at = i if look.order > 0 else len(panes) - 1 - i
                if look.stack:
                    pane.grid(row=at, column=0, sticky="nsew", pady=(0 if at == 0 else 12, 0))
                    frame.rowconfigure(at, weight=weight)
                    frame.columnconfigure(0, weight=1)
                else:
                    pane.grid(row=0, column=at, sticky="nsew", padx=(0 if at == 0 else 12, 0))
                    frame.columnconfigure(at, weight=weight, uniform="panes")
                    frame.rowconfigure(0, weight=1)
                made.append(pane)
            self.panes.extend(made)
            self.tabs[name] = (frame, made)
            if name == SETTINGS:
                continue
            dot = self._dots[name] = tk.PhotoImage(master=self, width=12, height=8)
            dot.put(theme.TAB_COLORS.get(name, theme.ACCENT), to=(0, 0, 8, 8))
            button = ttk.Button(tabs, text=name, style="Side.TButton" if side else "Tab.TButton", takefocus=False,
                                compound="left", image=dot, command=lambda n=name: self.show_tab(n))
            button.pack(side="top" if side else "left", fill="x" if side else "none",
                        padx=(0, 0 if side else 4), pady=(0, 4 if side else 0))
            self.tab_buttons[name] = button
        self.show_tab(self.TABS[0][0])
        self.show_status(self.core.status_text)

    def _aside_width(self):
        return round(ASIDE * self.scale)

    def _build_actions(self, parent):
        chip = self.chip = tk.Frame(parent, highlightthickness=1, padx=10, pady=5)
        self.chip_dot = tk.Frame(chip, width=9, height=9)
        self.chip_dot.pack(side="left", padx=(0, 8))
        self.status = tk.Label(chip, font=theme.FONT_SMALL, fg=theme.INK)
        self.status.pack(side="left")
        self.chip_font = tkfont.Font(font=theme.FONT_SMALL)
        side, rows, beside = (self.look.nav == kind for kind in ("side", "two rows", "beside"))
        column = side or beside  # the chip on a line of its own
        chip.pack(side="top" if column else "left", fill="x" if column or rows else "none", expand=rows,
                  padx=(0, 0 if column else 10), pady=(0, 6 if column else 0))
        icons = tk.Frame(parent if side else self.header, bg=theme.HEADER) if column else parent

        def add(text, command, style="TButton", where=parent):
            b = ttk.Button(where, text=text, style=style, command=command, takefocus=False)
            first = not [w for w in where.winfo_children() if w is not b and isinstance(w, ttk.Button)]
            if side and where is parent:
                b.pack(side="top", fill="x", pady=(0, 5))
            elif column:  # shares its line with the others
                b.pack(side="left", fill="x", expand=side or where is parent, padx=(0 if first else 5, 0))
            else:
                b.pack(side="left", padx=(0, 5))
            return b

        self.btn_start = add("Start ▾", self.start_menu, "Accent.TButton")
        self.btn_stop = add("Stop", self.core.stop)
        self.btn_chat = add("Open chat", self.open_chat)
        if column:
            icons.pack(side="top" if side else "right", fill="x" if side else "none")
        self.btn_logs = add(theme.FOLDER_ICON, self.open_logs, "Icon.TButton", icons)
        self.btn_settings = add(theme.SETTINGS_ICON, self.toggle_settings, "Icon.TButton", icons)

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
            kind = "Side" if self.look.nav == "side" else "Tab"
            button.configure(style=f"{kind}{'On' if on else ''}.TButton", image="" if on else self._dots[key])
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
            if self.gauges:
                self.gauges.refresh()
        for pane in self.panes:  # hidden or not
            if hasattr(pane, "on_tick"):
                pane.on_tick()

    def _header(self):
        text, kind = self.core.chip()
        background, edge = theme.TINTS[theme.GOOD] if kind == "ready" else (theme.SURFACE, theme.BUTTON_BORDER)
        self.chip.configure(bg=background, highlightbackground=edge, highlightcolor=edge)
        self.chip_dot.configure(bg=getattr(theme, CHIP_DOTS[kind]))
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
        if self.look.nav in ("side", "beside"):
            return round(SIDE_CHIP * self.scale) if self.look.nav == "side" else self._aside_width() - 60
        if self.look.nav == "two rows":
            others = self.actions.winfo_reqwidth() - self.chip.winfo_reqwidth()
            return max(CHIP_WIDTH, self.winfo_width() - 32 - others - 50)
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
        if LINUX:
            from . import installed, single
            installed.take_over()
            if not hidden:
                installed.make_room()
            mutex, go = single.claim()
            if not go:
                print("Praetorium is already open.")
                return 0
            try:
                from .linuxtray import Tray
                tray = Tray(patience=LOGIN_WAIT if hidden else 0)
            except (ImportError, ValueError):
                pass  # no python3-gi: no tray and no notifications, and the X quits
        try:
            if LINUX:
                raise ImportError
            from . import instance
            from .tray import Tray
        except ImportError:
            pass  # no pywin32: no tray, and the X quits as before
        else:
            mutex, go = instance.claim()  # held until the process ends
            if not go:
                return
            tray = Tray()
    if settings.new_person():  # asked before anything is written there
        try:
            settings.save(looks.for_new_people([winstyle.room(a) for a in winstyle.work_areas()], winstyle.text_scale()))
        except OSError:
            pass  # it starts in Classic
    # the self-test must not run or end the sensor reader: a Hub that is open may be using it
    app = HubApp(tray=tray, mini=not selftest, hidden=LINUX and hidden, **({"hardware": HardwareMonitor()} if selftest else {}))
    run.window = app  # kept until Python has ended: Tcl ends the program if another thread tidies it up
    if LINUX and mutex:
        single.listen(lambda: app.after_idle(app.show_window), lambda: app.after_idle(app.core.handle_tray, ("mini",)),
                      lambda: app.after_idle(app.destroy))
    wrong, packed = [], where.FROZEN or where.INSTALLED
    if selftest:  # open, draw once, close - used to check the window builds
        app.report_callback_exception = lambda kind, e, trace: wrong.append(f"window: {kind.__name__}: {e}")
        if packed:  # every page, not just the first
            for i, name in enumerate(list(app.tabs)):
                app.after(300 + 250 * i, app.show_tab, name)
            for i, name in enumerate(looks.LAYOUTS, len(app.tabs)):  # kept in the self-test's own folder
                app.after(300 + 250 * i, app.set_look, looks.NEW_COLOR, name)
        app.after(800 + (250 * (len(app.tabs) + len(looks.LAYOUTS)) if packed else 0), app.destroy)
    elif hidden and app.tray and app.tray.alive:
        app.withdraw()  # before the first draw, so it doesn't flash
    elif hidden and LINUX:  # no place for an icon
        app.deiconify()
    app.mainloop()
    if selftest:
        if packed:
            from . import packaged
            wrong += packaged.problems()
        for line in wrong:
            print(line)
        print("SELFTEST", "FAIL" if wrong else "PASS")
        return 1 if wrong else 0
