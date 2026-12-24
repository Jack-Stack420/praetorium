"""The Settings page behind the gear button: the numbers behind the alerts.

Save writes only the fields that were changed (core.save_settings) and they apply at once.
"""
import tkinter as tk
from tkinter import ttk

from .. import cards, cleanup, dialogs, settings, tabtext, theme, where
from ..pane import Pane
from ..tabtext import GROUPS, KEYS, NOTES, WIDE, WIDE_COLUMNS, number_text, parse_all
from .widgets import button, card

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

        groups = tk.Frame(body, bg=theme.PAGE)
        groups.pack(fill="x", pady=(12, 0))
        narrow = [g for g in GROUPS if g[0] not in WIDE]
        for column, (heading, color, fields) in enumerate(narrow):
            outer, inside = card(groups, top=color)
            outer.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 12, 0))
            groups.columnconfigure(column, weight=1, uniform="groups")
            self._heading(inside, heading, color)
            for key, label, unit in fields:
                self._field(inside, key, label, unit, color)
            self._note(inside, heading)
        for row, (heading, color, fields) in enumerate((g for g in GROUPS if g[0] in WIDE), 1):
            outer, inside = card(groups, top=color)
            outer.grid(row=row, column=0, columnspan=len(narrow), sticky="nsew", pady=(12, 0))
            self._heading(inside, heading, color)
            table = tk.Frame(inside, bg=theme.SURFACE)
            table.pack(fill="x")
            for column in range(WIDE_COLUMNS):
                table.columnconfigure(column, weight=1, uniform="fields")
            for i, (key, label, unit) in enumerate(fields):
                cell = tk.Frame(table, bg=theme.SURFACE)
                cell.grid(row=i // WIDE_COLUMNS, column=i % WIDE_COLUMNS, sticky="ew",
                          padx=(0 if i % WIDE_COLUMNS == 0 else 24, 0))
                self._field(cell, key, label, unit, color, pady=2)  # tighter: 1040x680
            self._note(inside, heading)

        bar = tk.Frame(body, bg=theme.PAGE)
        bar.pack(fill="x", pady=(14, 0))
        self.btn_save = ttk.Button(bar, text="Save", style="Accent.TButton", command=self.save)
        self.btn_save.pack(side="left")
        button(bar, "Cancel", self.back, small=False).pack(side="left", padx=(8, 0))
        self.btn_defaults = button(bar, "Restore defaults", self.restore_defaults, small=False)
        self.btn_defaults.pack(side="left", padx=(8, 0))
        button(bar, "Open settings file", self.open_file, small=False).pack(side="left", padx=(8, 0))
        self.btn_logs = button(bar, "Clean up old logs…", self.clean_logs, small=False)
        self.btn_logs.pack(side="left", padx=(8, 0))
        self.btn_startup = None
        if where.FROZEN:  # nobody types --shortcut to a downloaded program
            button(bar, "Desktop shortcut", self.desktop_shortcut, small=False).pack(side="left", padx=(8, 0))
            self.btn_startup = button(bar, "", self.toggle_startup, small=False)
            self.btn_startup.pack(side="left", padx=(8, 0))
        self.message = tk.Label(body, text="", bg=theme.PAGE, fg=theme.INK_2, font=theme.FONT_SMALL,
                                anchor="w", justify="left")
        self.message.pack(fill="x", pady=(10, 0))

    @staticmethod
    def _heading(parent, heading, color):
        tk.Label(parent, text=heading, bg=theme.SURFACE, fg=color, font=theme.FONT_BOLD,
                 anchor="w").pack(fill="x", pady=(0, 4))

    @staticmethod
    def _note(parent, heading):
        note = tk.Label(parent, text=NOTES[heading], bg=theme.SURFACE, fg=theme.INK_2, font=theme.FONT_SMALL,
                        anchor="w", justify="left")
        note.pack(fill="x", pady=(8, 0))
        note.bind("<Configure>", lambda e: note.configure(wraplength=max(100, e.width - 4)))

    def _field(self, parent, key, label, unit, color, pady=5):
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

    # ---- the packaged program's shortcuts
    def _startup_label(self):
        if self.btn_startup:
            from .. import shortcut
            self.startup = shortcut.startup_on()
            self.btn_startup.configure(text=f"Start with Windows: {'on' if self.startup else 'off'}")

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
        from .. import shortcut
        on = not self.startup
        self._shortcut(lambda: shortcut.set_startup(on), "Praetorium starts in the tray when you sign in to Windows." if on
                       else "Praetorium no longer starts with Windows.")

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
        for key in KEYS:
            self.vars[key].set(number_text(values[key]))
            self.entries[key].configure(style="TEntry")

    def _say(self, text, color=theme.INK_2):
        self.message.configure(text=text, fg=color)

    def restore_defaults(self):
        self._fill(settings.DEFAULTS)
        self._say(tabtext.DEFAULTS_FILLED)

    def save(self):
        values, bad, problems = parse_all({key: self.vars[key].get() for key in KEYS})
        for key in KEYS:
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
