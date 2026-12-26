"""The Settings page behind the gear button: the look (layout and colours) and the numbers behind the alerts.

A click in the Look card changes the window at once and is saved. Save writes only the number fields that were changed
(core.save_settings) and they apply at once.
"""
import tkinter as tk
from tkinter import ttk

from .. import cards, cleanup, dialogs, looks, settings, tabtext, theme, where
from ..pane import Pane
from ..system import LINUX, say
from ..tabtext import KEYS, WIDE, group_note, groups as groups_for, number_text, parse_all
from .widgets import Flow, button, card, wraps

class SettingsPane(Pane):
    card = False

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.vars, self.entries = {}, {}
        body = self.body
        top = tk.Frame(body, bg=theme.PAGE)
        top.pack(fill="x")
        button(top, "← Back", self.back, small=False).pack(side="left")
        tk.Label(top, text="Settings", bg=theme.PAGE, fg=theme.INK, font=theme.FONT_TITLE).pack(
            side="left", padx=(14, 0))
        tk.Label(top, text="Alert numbers, saved in hub-settings.json.", bg=theme.PAGE, fg=theme.INK_2,
                 font=theme.FONT_SMALL).pack(side="left", padx=(10, 0), pady=(3, 0))

        self._look(body)
        across = theme.layout.across

        def shade(name):
            return theme.TAB_COLORS.get(name) or getattr(theme, name)

        groups = tk.Frame(body, bg=theme.PAGE)
        groups.pack(fill="x", pady=(8, 0))
        wanted = groups_for(app.core.machine)
        narrow = [g for g in wanted if g[0] not in WIDE]
        for column, (heading, color, fields) in enumerate(narrow):
            color = shade(color)
            outer, inside = card(groups, pady=9, top=color)
            outer.grid(row=column // across, column=column % across, sticky="nsew",
                       padx=(0 if column % across == 0 else 12, 0), pady=(8 if column >= across else 0, 0))
            groups.columnconfigure(column % across, weight=1, uniform="groups")
            self._heading(inside, heading, color)
            for key, label, unit in fields:
                self._field(inside, key, label, unit, color, pady=3)
            self._note(inside, heading).pack(fill="x", pady=(5, 0))
        for row, (heading, color, fields) in enumerate((g for g in wanted if g[0] in WIDE), 1):
            color = shade(color)
            outer, inside = card(groups, pady=9, top=color)
            outer.grid(row=row + 1, column=0, columnspan=across, sticky="nsew", pady=(8, 0))
            self._heading(inside, heading, color)
            table = tk.Frame(inside, bg=theme.SURFACE)
            table.pack(fill="x")
            for column in range(across):
                table.columnconfigure(column, weight=1, uniform="fields")
            for i, (key, label, unit) in enumerate(fields):
                cell = tk.Frame(table, bg=theme.SURFACE)
                cell.grid(row=i // across, column=i % across, sticky="ew",
                          padx=(0 if i % across == 0 else 24, 0))
                self._field(cell, key, label, unit, color, pady=2)  # tighter: 1040x680
            free = across - len(fields) % across
            if len(fields) % across and free > 1:  # beside the last field, or it costs a line of its own
                self._note(table, heading).grid(row=len(fields) // across, column=across - free, columnspan=free,
                                                sticky="ew", padx=(24, 0))
            else:
                self._note(inside, heading).pack(fill="x", pady=(8, 0))

        bar = Flow(body, gap=8)
        bar.pack(fill="x", pady=(9, 0))
        self.btn_save = ttk.Button(bar, text="Save", style="Accent.TButton", command=self.save)
        bar.add(self.btn_save)
        bar.add(button(bar, "Cancel", self.back, small=False))
        self.btn_defaults = button(bar, "Restore defaults", self.restore_defaults, small=False)
        bar.add(self.btn_defaults)
        bar.add(button(bar, "Open settings file", self.open_file, small=False))
        self.btn_logs = button(bar, "Clean up old logs…", self.clean_logs, small=False)
        bar.add(self.btn_logs)
        self.btn_startup = self.btn_keys = None
        if LINUX:
            from .. import gnomekeys
            self.btn_startup = button(bar, "", self.toggle_startup, small=False)
            bar.add(self.btn_startup)
            self.shortcut_keys = gnomekeys.Keys()
            if self.shortcut_keys.here:
                self.btn_keys = button(bar, "", self.toggle_keys, small=False)
                bar.add(self.btn_keys)
        elif where.FROZEN:  # nobody types --shortcut to a downloaded program
            bar.add(button(bar, "Desktop shortcut", self.desktop_shortcut, small=False))
            self.btn_startup = button(bar, "", self.toggle_startup, small=False)
            bar.add(self.btn_startup)
        self.message = tk.Label(body, text="", bg=theme.PAGE, fg=theme.INK_2, font=theme.FONT_SMALL,
                                anchor="w", justify="left")
        self.message.pack(fill="x", pady=(6, 0))

    def _look(self, body):
        """Layout and colours: a click changes the window at once and is saved (HubApp.set_look). What it says is beside
        the layouts, where it costs no line of its own."""
        outer, inside = card(body, pady=6, top=theme.ACCENT)
        outer.pack(fill="x", pady=(9, 0))
        inside.columnconfigure(1, weight=1)
        self.swatches = []  # kept, or Tk drops the images
        for row, (title, names, now, key) in enumerate((("Layout", looks.LAYOUTS, theme.layout_name, "layout"),
                                                        ("Colors", looks.COLORS, theme.COLOR, "color"))):
            tk.Label(inside, text=title, bg=theme.SURFACE, fg=theme.INK, font=theme.FONT_BOLD, anchor="w", width=8).grid(
                row=row, column=0, sticky="nw", pady=(3, 0))
            line = Flow(inside, bg=theme.SURFACE) if key == "color" else tk.Frame(inside, bg=theme.SURFACE)
            line.grid(row=row, column=1, sticky="ew", pady=2)
            for name in names:
                b = button(line, name, lambda k=key, n=name: self.look(**{k: n}))
                if key == "color":
                    image = tk.PhotoImage(master=self, width=21, height=10)
                    c = looks.COLORS[name]
                    image.put(c["DISABLED"], to=(0, 0, 19, 10))
                    for i, part in enumerate(("PAGE", "MODELS", "SKY")):
                        image.put(c[part], to=(1 + 6 * i, 1, 6 + 6 * i, 9))
                    self.swatches.append(image)
                    b.configure(image=image, compound="left")
                if name == now:
                    b.configure(style="SegOn.TButton")
                line.add(b) if key == "color" else b.pack(side="left", padx=(0, 4), anchor="n")
            if key == "layout":
                beside = line
        self.look_text = tk.Label(beside, bg=theme.SURFACE, font=theme.FONT_SMALL, anchor="w", justify="left")
        self.look_text.pack(side="left", fill="x", expand=True, padx=(8, 0))
        wraps(self.look_text)
        self.look_says(self.app.look_note)

    def look_says(self, text, fine=False):
        self.look_text.configure(text=text, fg=theme.GOOD if fine else theme.WARNING)

    def look(self, **choice):
        self.app.after_idle(self._look_now, choice)  # not from the button's own click: the button goes away

    def _look_now(self, choice):
        problem = self.app.set_look(**choice)
        if problem and self.winfo_exists():
            self.look_says(problem)

    def kept(self):
        """What is typed and not saved yet."""
        return {key: var.get() for key, var in self.vars.items()}

    def resume(self, typed):
        for key, text in typed.items():
            self.vars[key].set(text)

    @staticmethod
    def _heading(parent, heading, color):
        tk.Label(parent, text=heading, bg=theme.SURFACE, fg=color, font=theme.FONT_BOLD,
                 anchor="w").pack(fill="x", pady=(0, 4))

    def _note(self, parent, heading):
        note = tk.Label(parent, text=group_note(heading, self.app.core.machine), bg=theme.SURFACE, fg=theme.INK_2, font=theme.FONT_SMALL,
                        anchor="w", justify="left")
        wraps(note)
        return note

    def _field(self, parent, key, label, unit, color, pady):
        row = tk.Frame(parent, bg=theme.SURFACE, pady=pady)
        row.pack(fill="x")
        name = tk.Frame(row, bg=theme.SURFACE)
        name.pack(side="left")
        tk.Label(name, text=label, bg=theme.SURFACE, fg=theme.INK, font=theme.FONT_SMALL).pack(side="left")
        tk.Label(name, text="ⓘ", bg=theme.SURFACE, fg=color, font=theme.FONT_SMALL).pack(side="left", padx=(4, 0))
        tk.Label(row, text=unit, bg=theme.SURFACE, fg=theme.INK_2, font=theme.FONT_SMALL, width=7,
                 anchor="w").pack(side="right")
        var = self.vars[key] = tk.StringVar()
        entry = self.entries[key] = ttk.Entry(row, textvariable=var, width=9, justify="right",
                                              font=theme.FONT_SMALL_BOLD)
        entry.pack(side="right", padx=(4, 6))
        entry.bind("<Return>", lambda e: self.save())
        entry.bind("<Escape>", lambda e: self.back())
        self.app.tips.add(name, lambda e: cards.setting(key, self.app.core.settings))

    def on_show(self):
        """The values in use; anything typed and not saved is dropped."""
        self._fill(self.app.core.settings)
        self._say(tabtext.SAVED_APPLY)
        self._startup_label()

    # ---- the packaged program's shortcuts; on Linux always
    def _startup_label(self):
        if self.btn_startup:
            self.startup = self._starter().startup_on()
            self.btn_startup.configure(text=f"Start {say('with Windows', 'at login')}: {'on' if self.startup else 'off'}")
        if self.btn_keys:
            self.keys_on = self.shortcut_keys.on()
            self.btn_keys.configure(text=f"Mini panel key {self.shortcut_keys.text() if self.keys_on else 'Ctrl+Alt+M'}: "
                                         f"{'on' if self.keys_on else 'off'}")

    @staticmethod
    def _starter():
        if LINUX:
            from .. import autostart
            return autostart
        from .. import shortcut
        return shortcut

    def _shortcut(self, work, done):
        try:
            work()
        except Exception as e:  # pywin32 has errors of its own
            self._say(f"That didn't work ({type(e).__name__}).", theme.CRITICAL)
        else:
            self._say(done, theme.GOOD)
        self._startup_label()

    def desktop_shortcut(self):
        from .. import shortcut
        self._shortcut(shortcut.create, "Praetorium is on your desktop now.")

    def toggle_startup(self):
        starter, on = self._starter(), not self.startup
        self._shortcut(lambda: starter.set_startup(on), f"Praetorium starts in the tray when you sign in{say(' to Windows', '')}." if on
                       else f"Praetorium no longer starts {say('with Windows', 'at login')}.")

    def toggle_keys(self):
        """Linux: GNOME's shortcut for the mini panel. The button says that it changes the desktop's settings."""
        on = not self.keys_on
        try:
            self.shortcut_keys.set(on)
        except OSError as e:
            self._say(f"{e} Nothing was changed.", theme.CRITICAL)
        else:
            self._say("Added to GNOME's own shortcuts (Settings > Keyboard > Custom Shortcuts): it shows and hides the mini panel."
                      if on else "Removed from GNOME's shortcuts.", theme.GOOD)
        self._startup_label()
        if self.app.core.mini:
            self.app.core.mini.hotkey_ok = self.shortcut_keys.text() if self.keys_on else ""

    def clean_logs(self):
        """Says what would go and asks once; nothing is deleted or allowed without that yes."""
        core, window = self.app.core, self.winfo_toplevel()
        folder, values = core.cleaner.log_dir, core.settings
        to_delete, kept = cleanup.plan(folder, values["log_keep_days"])
        kind, text = cleanup.question(to_delete, kept, values["log_keep_days"], values["log_cleanup_ok"])
        if kind == "nothing":
            dialogs.showinfo(cleanup.TITLE, text, parent=window)
        elif (dialogs.askdelete if kind == "delete" else dialogs.askallow)(cleanup.TITLE, text, parent=window):
            fine, said = cleanup.clean(folder, to_delete, lambda: core.save_settings({"log_cleanup_ok": True}))
            self._say(said, theme.GOOD if fine else theme.CRITICAL)

    def _fill(self, values):
        for key in self.vars:
            self.vars[key].set(number_text(values[key]))
            self.entries[key].configure(style="TEntry")

    def _say(self, text, color=None):
        self.message.configure(text=text, fg=color or theme.INK_2)

    def restore_defaults(self):
        self._fill(settings.DEFAULTS)
        self._say(tabtext.DEFAULTS_FILLED)

    def save(self):
        values, bad, problems = parse_all({key: self.vars[key].get() if key in self.vars else str(self.app.core.settings[key])
                                           for key in KEYS})
        for key in self.entries:
            self.entries[key].configure(style="Bad.TEntry" if key in bad else "TEntry")
        if problems:
            self._say(tabtext.nothing_saved(problems), theme.CRITICAL)
            return
        changes = {k: v for k, v in values.items() if v != self.app.core.settings[k]}
        if not changes:
            self._say(tabtext.NOTHING_CHANGED)
            return
        try:
            self.app.core.save_settings(changes)
        except (OSError, ValueError) as e:
            self._say(tabtext.not_saved(e), theme.CRITICAL)
            return
        self._fill(self.app.core.settings)
        self._say(tabtext.saved_line(changes), theme.GOOD)

    def back(self):
        self.app.show_tab(self.app.last_tab)

    def open_file(self):
        self.app.open_file(self.app.core.settings_path)
