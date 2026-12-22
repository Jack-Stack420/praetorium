"""Library tab: every model on this PC, with its size, the profiles using it and whether it is in use.
Reads hub/library.py on a thread of its own, only while the tab shows: when it is opened, when a model
starts or stops, and on Refresh. "Add profile" opens the Models tab's New profile window pre-filled;
only its Save writes anything. Delete is checked, asked and done by hub/removal.py. No model is loaded
here."""
import os
import threading
import tkinter as tk
from tkinter import ttk

from .. import dialogs, library, removal, theme
from ..pane import Pane
from .profiles import ProfilesPane
from .widgets import button, fill, tree

COLUMNS = [("name", "Model", 430, "w", True), ("source", "Where", 100, "w", False),
           ("size", "Size", 70, "e", False), ("used", "Used by", 200, "w", False), ("now", "Now", 75, "w", False)]
WHERE = {library.OLLAMA: "Ollama", library.HF: "Hugging Face", library.LLAMA_CPP: "llama.cpp",
         library.FOLDER: "Folder"}
NOT_USED = "not used"
NONE_SELECTED = "Select a model to see its files."


def cells(m, used=(), now=""):
    return (m.name + ("  + image add-on" if m.addons else ""), WHERE[m.source], library.size_text(m.size),
            ", ".join(used) or NOT_USED, now)


def detail(m, used=()):
    """The selected model's files, folder and profiles."""
    users = f"Used by: {', '.join(used) or NOT_USED}"
    if m.source == library.OLLAMA:
        return f"{m.name}\n{users}\nKept by Ollama in {m.folder}"
    files = ", ".join(f"{os.path.basename(p)} ({library.size_text(s)})" for p, s in m.files + m.addons)
    return f"{files}\n{users}\n{m.folder}"


def foot(found):
    if not found.models:
        return "No models found."
    count = len(found.models)
    return f"{count} model{'' if count == 1 else 's'}, {library.size_text(found.total)} on disk"


class LibraryPane(Pane):
    title = "Model library"
    subtitle = "on this PC"

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.found = None  # the last library.scan()
        self.scanning = False  # a scan is running
        self._again = False  # another was asked for meanwhile
        self.models = {}  # row id -> Model
        self.used = {}  # row id -> the profiles' names

        self.btn_folder = button(self.head, "Open folder", self.open_folder)
        self.btn_folder.pack(side="right")
        self.btn_delete = button(self.head, "Delete", self.delete)
        self.btn_delete.pack(side="right", padx=(0, 5))
        self.btn_refresh = button(self.head, "Refresh", self.refresh)
        self.btn_refresh.pack(side="right", padx=(0, 5))
        self.btn_add = button(self.head, "Add profile", self.add_profile)
        self.btn_add.pack(side="right", padx=(0, 5))

        self.problem = tk.Label(self.body, text="", bg=theme.SURFACE, fg=theme.WARNING, font=theme.FONT_SMALL,
                                anchor="w", justify="left")
        self.foot = ttk.Label(self.body, text="", style="CardMuted.TLabel")
        self.foot.pack(side="bottom", anchor="w", pady=(6, 0))
        self.info = ttk.Label(self.body, text=NONE_SELECTED, style="CardMuted.TLabel", justify="left")
        self.info.pack(side="bottom", fill="x", pady=(8, 0))
        self.info.bind("<Configure>", lambda e: self.info.configure(wraplength=max(200, e.width - 8)))
        self.holder, self.table = tree(self.body, COLUMNS, select=True)
        self.holder.pack(fill="both", expand=True)
        self.table.tag_configure("running", foreground=theme.GOOD)
        self.table.bind("<<TreeviewSelect>>", lambda e: self._show_selected())
        self._show_selected()

    def selected(self):
        chosen = self.table.selection()
        return self.models.get(chosen[0]) if chosen else None

    def on_show(self):
        self.refresh()

    def on_runner_event(self):
        if self.winfo_viewable():
            self._fill()  # the Hub's own model at once
            self.refresh()  # and what Ollama and Windows now say

    def refresh(self):
        if self.scanning:
            self._again = True
            return
        self.scanning = True
        self.btn_refresh.state(["disabled"])
        if self.found is None:
            self.foot.configure(text="Looking…")
        result = []
        worker = threading.Thread(target=self._scan, args=(result,), daemon=True)
        worker.start()
        self.after(50, self._wait, worker, result)

    @staticmethod
    def _scan(result):  # on the worker thread: no Tk here
        try:
            result.append(library.scan())
        except Exception as e:
            result.append(e)

    def _wait(self, worker, result):
        if worker.is_alive():
            self.after(50, self._wait, worker, result)
            return
        self.scanning = False
        self.btn_refresh.state(["!disabled"])
        self._show(result[0])
        if self._again:
            self._again = False
            self.refresh()

    def _show(self, found):
        if isinstance(found, Exception):
            self._say(f"Could not look for models ({type(found).__name__}).")
            self.foot.configure(text="")
            return
        self.found = found
        self._say(found.ollama_problem)
        self.models = {m.key: m for m in found.models}
        self._fill()
        self.foot.configure(text=foot(found))
        if self.app.core.found is not found:
            self.app.core.models_found(found)  # the Models tab lists the same models

    def on_models(self):
        if self.winfo_viewable() and self.app.core.found is not self.found:
            self._show(self.app.core.found)

    def _fill(self):
        if self.found is None:
            return
        profiles, runner = self.app.store.saved, self.app.runner
        self.used = library.used_by(self.found.models, profiles)
        now = library.in_use(self.found, profiles, runner.profile, runner.state)
        rows = [(cells(m, self.used.get(k, ()), now.get(k, "")), ("running",) if k in now else ())
                for k, m in self.models.items()]
        fill(self.table, rows, keys=list(self.models))
        self._show_selected()

    def _say(self, problem):
        self.problem.configure(text=problem)
        if problem:
            self.problem.pack(side="top", fill="x", pady=(0, 8), before=self.holder)
        else:
            self.problem.pack_forget()

    def _show_selected(self):
        m = self.selected()
        self.info.configure(text=detail(m, self.used.get(m.key, ())) if m else NONE_SELECTED)
        self.btn_folder.state(["!disabled"] if m else ["disabled"])
        self.btn_add.state(["!disabled"] if m and library.can_add(m) else ["disabled"])
        self.btn_delete.state(["!disabled"] if m else ["disabled"])

    def delete(self):
        m = self.selected()
        if not m:
            return
        app, top = self.app, self.winfo_toplevel()
        app.tips.hide()
        done = removal.delete(m.key, lambda: (app.store.saved, app.runner.profile, app.runner.state),
                              lambda question: dialogs.askdelete(removal.TITLE, question, parent=top))
        if done:
            title, text = done
            show = {removal.TITLE: dialogs.showinfo, removal.REFUSED: dialogs.showinfo}.get(title, dialogs.showerror)
            show(title, text, parent=top)
            self.refresh()

    def add_profile(self):
        m = self.selected()
        profile = m and library.new_profile(m, self.found, [p.name for p in self.app.store.saved])
        if profile:
            models_tab = next(p for p in self.app.panes if isinstance(p, ProfilesPane))
            if models_tab.new(profile):
                self._fill()  # "Used by" now names it

    def open_folder(self):
        m = self.selected()
        if m:
            self.app.open_folder(m.folder)
