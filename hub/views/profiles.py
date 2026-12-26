"""Profiles pane: a card per profile, New / Edit / Delete / Copy command / Open server log, and the
selected profile's details. Start, Stop and Open chat are in the window's header."""
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from .. import cards, detect, dialogs, ollama, theme
from ..core import delete_question
from ..pane import Pane
from ..profiles import KINDS, Profile, llama_command
from ..readout import KIND_NAMES, card_line
from ..runner import READY
from ..system import LINUX, say
from .profile_dialog import edit_profile
from .widgets import button, copy_button, ellipsize

CARDS_HIGH = 268  # pixels of card list before it scrolls (four cards)


def flag_groups(cmd):
    """["llama-server", "-c", "16384", ...] -> ["llama-server", "-c 16384", ...]"""
    groups = []
    for arg in cmd:
        starts_flag = arg.startswith("-") and not arg[1:2].isdigit()  # -1 is a value
        if starts_flag or not groups:
            groups.append(arg)
        else:
            groups[-1] += " " + arg
    return groups


def wrap_groups(groups, width, measure):
    """Pack groups into lines no wider than `width`; a group is never split between lines."""
    lines = []
    for g in groups:
        if lines and measure(lines[-1] + " " + g) <= width:
            lines[-1] += " " + g
        else:
            lines.append(g)
    return lines


class ProfileCard(tk.Frame):
    def __init__(self, parent, pane, p):
        super().__init__(parent, highlightthickness=1, padx=12, pady=7, cursor="hand2")
        self.pid, self.pane = p.id, pane
        top = tk.Frame(self)
        top.pack(fill="x")
        self.dot = tk.Frame(top, width=9, height=9, bg=theme.GOOD)  # shown while it runs
        self.tag = tk.Label(top, text=KIND_NAMES.get(p.kind, p.kind), font=theme.FONT_LABEL, padx=7)
        self.tag.pack(side="right")
        self.name = tk.Label(top, font=theme.FONT_BOLD, fg=theme.INK, anchor="w")
        self.name.pack(side="left", fill="x", expand=True)
        self.full_name = p.name
        self.line = tk.Label(self, text=card_line(p, pane.app.core.machine.graphics), font=theme.FONT_SMALL, anchor="w")
        self.line.pack(fill="x")
        self.top = top
        self.name.bind("<Configure>", lambda e: self._fit())
        for w in (self, top, self.tag, self.name, self.line, self.dot):
            w.bind("<Button-1>", lambda e: pane.select(self.pid, focus=True))
            w.bind("<Double-Button-1>", lambda e: pane.edit())
        self.paint(False, False)

    def _fit(self):
        font = tkfont.Font(font=theme.FONT_BOLD)
        self.name.configure(text=ellipsize(font, self.full_name, max(40, self.name.winfo_width() - 4)))

    def paint(self, selected, running):
        background = theme.SELECT if selected else theme.SURFACE_2
        edge = theme.TAB_COLORS["Models"] if selected else theme.BORDER
        self.configure(bg=background, highlightbackground=edge, highlightcolor=edge)
        for w in (self.top, self.name, self.line):
            w.configure(bg=background)
        self.line.configure(fg=theme.INK_3 if selected else theme.INK_2)
        tag = theme.TAB_COLORS["Models"] if selected else theme.NEUTRAL
        self.tag.configure(bg=tag, fg=theme.on(tag))
        if running and not self.dot.winfo_manager():
            self.dot.pack(side="left", padx=(0, 7), before=self.name)
        elif not running:
            self.dot.pack_forget()


class ProfilesPane(Pane):
    title = "Profiles"

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.store = app.store
        self.ids = []
        self.cards = {}  # profile id -> ProfileCard
        self.selected_id = None
        self.count = ttk.Label(self.head, text="", style="CardMuted.TLabel")
        self.count.pack(side="right")

        holder = tk.Frame(self.body, bg=theme.SURFACE)
        holder.pack(fill="x")
        self.list = tk.Canvas(holder, bg=theme.SURFACE, highlightthickness=0, width=10, height=60,
                              takefocus=True, yscrollincrement=20)
        self.list_bar = ttk.Scrollbar(holder, orient="vertical", command=self.list.yview)
        self.list.configure(yscrollcommand=self.list_bar.set)
        self.list.pack(side="left", fill="x", expand=True)
        self.inner = tk.Frame(self.list, bg=theme.SURFACE)
        window = self.list.create_window(0, 0, window=self.inner, anchor="nw")
        self.list.bind("<Configure>", lambda e: self.list.itemconfigure(window, width=e.width))
        self.inner.bind("<Configure>", lambda e: self._size_list())
        self.list.bind("<Up>", lambda e: self._step(-1))
        self.list.bind("<Down>", lambda e: self._step(1))
        self.list.bind("<Return>", lambda e: self.edit())

        first = tk.Frame(self.body, bg=theme.SURFACE)
        first.pack(fill="x", pady=(10, 0))
        button(first, "New", self.new, small=False).pack(side="left")
        self.btn_edit = button(first, "Edit", self.edit, small=False)
        self.btn_edit.pack(side="left", padx=6)
        self.btn_del = button(first, "Delete", self.delete, small=False)
        self.btn_del.pack(side="left")
        if theme.layout.stack:  # wide enough for one line of buttons
            first.pack_configure(pady=(10, 8))
            second = tk.Frame(first, bg=theme.SURFACE)
            second.pack(side="left", padx=(6, 0))
        else:
            second = tk.Frame(self.body, bg=theme.SURFACE)
            second.pack(fill="x", pady=(6, 8))
        self.btn_copy = copy_button(second, "Copy command", self.command_text, small=False)
        self.btn_copy.pack(side="left")
        self.btn_log = button(second, "Open server log", self.open_log, small=False)
        self.btn_log.pack(side="left", padx=6)
        app.tips.add(self.btn_copy, lambda e: cards.copy_command())
        app.tips.add(self.btn_log, lambda e: cards.server_log())

        details = ttk.Frame(self.body, style="Card.TFrame")
        details.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(details, orient="vertical")
        scroll.pack(side="right", fill="y")
        self.details = tk.Text(details, wrap="word", bg=theme.SURFACE, fg=theme.INK, relief="flat",
                               font=theme.FONT_SMALL, highlightthickness=0, padx=2, pady=2,
                               state="disabled", cursor="arrow", height=6, width=20)
        self.details.configure(yscrollcommand=scroll.set)
        scroll.configure(command=self.details.yview)
        self.details.pack(side="left", fill="both", expand=True)
        self.details.tag_configure("h", font=theme.FONT_BOLD, spacing1=8)
        self.details.tag_configure("m", foreground=theme.INK_2)
        self.details.tag_configure("warn", foreground=theme.WARNING)
        # "char": a value too long for one line (a model name) continues right after its flag
        self.details.tag_configure("code", font=(theme.MONO, 9), foreground=theme.INK_3, wrap="char")
        self.code_font = tkfont.Font(family=theme.MONO, size=9)
        self.details_width = 0
        self.details.bind("<Configure>", self._resized)

        self.refresh()

    # ---- the cards
    def selected(self):
        return self.store.get(self.selected_id) if self.selected_id else None

    def refresh(self, select_id=None):
        keep = select_id or self.selected_id
        for child in self.inner.winfo_children():
            child.destroy()
        self.cards = {}
        self.ids = [p.id for p in self.store.profiles]
        for i, p in enumerate(self.store.profiles):
            card = self.cards[p.id] = ProfileCard(self.inner, self, p)
            card.pack(fill="x", pady=(0 if i == 0 else 6, 0))
            for w in (card, card.top, card.tag, card.name, card.line, card.dot):
                w.bind("<MouseWheel>", self._wheel)
                if LINUX:  # there the wheel is two more buttons
                    w.bind("<Button-4>", lambda e: self._scroll(-3))
                    w.bind("<Button-5>", lambda e: self._scroll(3))
        if not self.ids:
            text = detect.NONE_TITLE if self.store.found else detect.LOOKING
            tk.Label(self.inner, text=text, bg=theme.SURFACE_2, fg=theme.INK, font=theme.FONT_BOLD, pady=16).pack(fill="x")
        self.count.configure(text=f"{len(self.ids)} profile{'' if len(self.ids) == 1 else 's'}")
        self.selected_id = keep if keep in self.ids else (self.ids[0] if self.ids else None)
        self._paint()
        self._show()

    def select(self, pid, focus=False):
        if focus:
            self.list.focus_set()
        if pid != self.selected_id:
            self.selected_id = pid
            self._paint()
            self._show()

    def kept(self):
        return self.selected_id

    def resume(self, selected):
        if selected in self.ids:
            self.select(selected)

    def _step(self, by):
        if self.selected_id in self.ids:
            i = min(len(self.ids) - 1, max(0, self.ids.index(self.selected_id) + by))
            self.select(self.ids[i])
            card, height = self.cards[self.ids[i]], max(1, self.inner.winfo_height())
            top, bottom = card.winfo_y() / height, (card.winfo_y() + card.winfo_height()) / height
            first, last = self.list.yview()
            if top < first:
                self.list.yview_moveto(top)
            elif bottom > last:
                self.list.yview_moveto(bottom - (last - first))

    def _wheel(self, event):
        self._scroll(-3 if event.delta > 0 else 3)

    def _scroll(self, by):
        if self.inner.winfo_height() > self.list.winfo_height():
            self.list.yview_scroll(by, "units")

    def _size_list(self):
        needed = self.inner.winfo_reqheight()
        most = round(CARDS_HIGH * theme.scale(self))
        self.list.configure(height=min(needed, most), scrollregion=(0, 0, 0, needed))
        if needed > most:
            self.list_bar.pack(side="right", fill="y")
        else:
            self.list_bar.pack_forget()
            self.list.yview_moveto(0)

    def _paint(self):
        r = self.app.runner
        for pid, card in self.cards.items():
            card.paint(pid == self.selected_id,
                       r.state == READY and r.profile is not None and r.profile.id == pid)

    # ---- details
    def on_runner_event(self):
        self._paint()
        self.update_controls()

    def _resized(self, event):
        if event.width != self.details_width:  # re-wrap the command for the new width
            self.details_width = event.width
            self._show()

    def on_models(self):
        self.refresh()

    def on_tuning(self):
        self.refresh()

    def update_controls(self):
        on = self.selected() is not None
        for b in (self.btn_edit, self.btn_copy, self.btn_log):
            b.state(["!disabled"] if on else ["disabled"])
        self.btn_del.state(["!disabled"] if on and self.store.is_saved(self.selected_id) else ["disabled"])

    def command_text(self):
        p = self.selected()
        return self.app.core.command_text(p) if p else ""

    def open_log(self):
        p = self.selected()
        if p:
            self.app.open_file(self.app.core.server_log(p))

    def _show(self):
        p = self.selected()
        self.update_controls()
        t = self.details
        t.configure(state="normal")
        t.delete("1.0", "end")
        if p:
            t.insert("end", p.name + "\n", "h")
            t.insert("end", KINDS[p.kind] + "\n", "m")
            needs = detect.engine_missing(p, self.store.found)
            if needs:
                t.insert("end", needs + "\n", "warn")
            if not self.store.is_saved(p.id):
                t.insert("end", "Found on this PC, with default settings. Edit changes them.\n", "m")
            if p.kind == "llama":
                t.insert("end", "Command\n", "h")
                width = max(100, t.winfo_width() - 10)
                lines = wrap_groups(flag_groups(llama_command(p)), width, self.code_font.measure)
                t.insert("end", "\n".join(lines) + "\n", "code")
                t.insert("end", f"Chat: http://127.0.0.1:{p.port}\n", "m")
            else:
                t.insert("end", "Model\n", "h")
                t.insert("end", p.model + "\n", "code")
                opts = [f"{k}={v}" for k, v in (("num_ctx", p.num_ctx), ("num_gpu", p.num_gpu)) if v is not None]
                if opts:
                    t.insert("end", ", ".join(opts) + "\n", "m")
                if p.system_prompt:
                    t.insert("end", f"System prompt: {p.system_prompt}\n", "m")
                if ollama.needs_derived(p):
                    t.insert("end", f"Runs as {ollama.derived_name(p)} (derived model kept by Praetorium)\n", "m")
                t.insert("end", f"Stays loaded for {p.keep_alive} (keep_alive)\n", "m")
                t.insert("end", f"Open chat starts a {say('PowerShell', 'terminal')} window running `ollama run`.\n", "m")
            if p.notes:
                t.insert("end", "Notes\n", "h")
                t.insert("end", p.notes + "\n")
            t.insert("end", "Tuning results\n", "h")
            if p.tuning:
                for r in p.tuning[-5:][::-1]:
                    graphics, ram = self.app.core.machine.graphics, f"RAM {r.get('ram_mb', 0) / 1024:.1f} GB"
                    t.insert("end", f"{r.get('date', '?')}: " + (
                        f"{graphics.short_memory_name} {r.get('vram_mb', 0) / 1024:.1f} GB, {ram}, "
                        f"shared {r.get('shared_mb', 0) / 1024:.1f} GB\n" if graphics.live else f"{ram}\n"))
                    speeds = [f"{label} {r[key]:.1f} tok/s" for label, key in
                              (("writing", "write_tps"), ("reading", "read_tps")) if key in r]
                    if "read_tps" in r and "read_tokens" in r:  # short prompts read slower
                        speeds[-1] += f" over {r['read_tokens']:,} prompt tokens"
                    if speeds:
                        t.insert("end", "  " + ", ".join(speeds) + "\n")
                    if r.get("note"):
                        t.insert("end", "  " + r["note"] + "\n", "m")
            else:
                t.insert("end", "None yet. Peaks are recorded automatically each time the profile runs.\n", "m")
        elif self.store.found:
            t.insert("end", detect.nothing_text(self.store.found), "m")
        t.configure(state="disabled")

    # ---- actions
    def new(self, start=None):
        """The New profile window, empty or pre-filled with `start` (from the Library tab). Returns the
        saved profile, or None if cancelled."""
        result = edit_profile(self, start or Profile(), "New profile", self.app.core.model_problem)
        if result:
            self._save_profile(result)
        return result

    def edit(self):
        p = self.selected()
        if not p:
            return
        result = edit_profile(self, p, "Edit profile", self.app.core.model_problem)
        if result:
            self._save_profile(result)

    def _save_profile(self, result):
        self.app.core.save_profile(result)
        self.refresh(result.id)

    def delete(self):
        p = self.selected()
        if not p or not self.store.is_saved(p.id):
            return
        problem = self.app.core.delete_problem(p.id)
        if problem:
            dialogs.showinfo(*problem, parent=self.winfo_toplevel())
            return
        if dialogs.askyesno("Delete profile", delete_question(p), parent=self.winfo_toplevel()):
            self.app.core.delete_profile(p.id)
            self.refresh()
