"""Create/edit dialog for one launch profile."""
import copy
import tkinter as tk
from tkinter import ttk

from .. import dialogs, profile_form as form, theme
from ..profiles import KINDS
from ..winstyle import dark_title_bar


class ProfileDialog(tk.Toplevel):
    def __init__(self, parent, profile, title, check=None):
        super().__init__(parent)
        self.withdraw()  # shown once built, so the title bar is dark from the start
        self.profile = copy.deepcopy(profile)
        self.result = None
        self.check = check  # check(profile) says why it can't be saved, or None
        self.title(title)
        self.configure(bg=theme.PAGE)
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)

        p = self.profile
        start = form.values(p)
        self.v = {k: tk.StringVar(value=start[k]) for k in form.TEXT_FIELDS}
        self.v_kind = tk.StringVar(value=KINDS[p.kind])
        self.v_nommproj = tk.BooleanVar(value=p.no_mmproj)
        self.v_chat = tk.BooleanVar(value=p.open_chat)

        f = ttk.Frame(self, padding=18)
        f.pack(fill="both", expand=True)
        f.columnconfigure(1, weight=1)
        self.rows = {}
        r = 0

        def add(key, label, widget):
            nonlocal r
            lbl = ttk.Label(f, text=label)
            lbl.grid(row=r, column=0, sticky="w", pady=4, padx=(0, 12))
            widget.grid(row=r, column=1, sticky="ew", pady=4)
            self.rows[key] = (lbl, widget)
            r += 1

        add("name", form.LABELS["name"], ttk.Entry(f, textvariable=self.v["name"], width=46))
        kind_box = ttk.Combobox(f, textvariable=self.v_kind, values=list(KINDS.values()), state="readonly")
        kind_box.bind("<<ComboboxSelected>>", lambda e: self._sync_kind())
        add("kind", form.LABELS["kind"], kind_box)
        add("model", "Model", ttk.Entry(f, textvariable=self.v["model"]))
        for k in form.LLAMA_ROWS[:-1] + form.OLLAMA_ROWS:
            add(k, form.LABELS[k], ttk.Entry(f, textvariable=self.v[k]))
        add("no_mmproj", "", ttk.Checkbutton(f, text=form.NO_MMPROJ_TEXT,
                                             variable=self.v_nommproj))
        add("open_chat", "", ttk.Checkbutton(f, variable=self.v_chat))  # label set in _sync_kind
        def text_box(height, value, parent=f):
            box = tk.Text(parent, width=46, height=height, wrap="word", bg=theme.SURFACE_2, fg=theme.INK,
                          insertbackground=theme.INK, relief="flat", font=theme.FONT,
                          highlightthickness=1, highlightbackground=theme.BORDER, padx=6, pady=4)
            box.insert("1.0", value)
            return box

        self.system = text_box(3, p.system_prompt)
        add("system_prompt", "System prompt", self.system)
        notes = ttk.Frame(f)
        self.notes = text_box(6, p.notes, notes)
        bar = ttk.Scrollbar(notes, orient="vertical", command=self.notes.yview)
        self.notes.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.notes.pack(side="left", fill="both", expand=True)
        add("notes", "Notes", notes)

        btns = ttk.Frame(f)
        btns.grid(row=r, column=0, columnspan=2, sticky="e", pady=(14, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(btns, text="Save", style="Accent.TButton", command=self._save).pack(side="right", padx=(0, 8))

        self._sync_kind()
        self.bind("<Escape>", lambda e: self.destroy())
        self.update_idletasks()
        top = parent.winfo_toplevel()  # centre over the main window
        x = top.winfo_x() + (top.winfo_width() - self.winfo_reqwidth()) // 2
        y = top.winfo_y() + (top.winfo_height() - self.winfo_reqheight()) // 2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        dark_title_bar(self)
        self.deiconify()
        self.wait_visibility()
        self.grab_set()
        self.rows["name"][1].focus_set()

    def _kind(self):
        return next(k for k, label in KINDS.items() if label == self.v_kind.get())

    def _sync_kind(self):
        kind = self._kind()
        for k in form.LLAMA_ROWS:
            for w in self.rows[k]:
                (w.grid if kind == "llama" else w.grid_remove)()
        for k in form.OLLAMA_ONLY:
            for w in self.rows[k]:
                (w.grid if kind == "ollama" else w.grid_remove)()
        self.rows["open_chat"][1].configure(text=form.open_chat_text(kind))
        self.rows["model"][0].configure(text=form.model_label(kind))

    def _values(self):
        out = {k: var.get() for k, var in self.v.items()}
        out.update(kind=self._kind(), no_mmproj=self.v_nommproj.get(), open_chat=self.v_chat.get(),
                   system_prompt=self.system.get("1.0", "end"), notes=self.notes.get("1.0", "end"))
        return out

    def _save(self):
        try:
            form.apply(self.profile, self._values())
        except ValueError as e:
            dialogs.showerror(form.CHECK_TITLE, str(e), parent=self)
            return
        problem = self.check and self.check(self.profile)
        if problem:
            dialogs.showerror(form.CHECK_TITLE, problem, parent=self)
            return
        self.result = self.profile
        self.destroy()


def edit_profile(parent, profile, title, check=None):
    """Show the dialog; return the edited Profile, or None if cancelled."""
    dlg = ProfileDialog(parent, profile, title, check)
    dlg.wait_window()
    return dlg.result
