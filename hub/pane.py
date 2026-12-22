"""Base class for the parts of a tab."""
from tkinter import ttk

from . import theme


class Pane(ttk.Frame):
    """A card with an optional title. Subclass it and put widgets in self.body.

    `app` is the HubApp, so a pane can reach shared services (app.store, ...). With `card` False
    the pane has no frame of its own, for a tab that is made of several cards.
    """

    title = ""
    subtitle = ""
    card = True

    def __init__(self, parent, app):
        super().__init__(parent, style="Pane.TFrame" if self.card else "TFrame",
                         padding=14 if self.card else 0)
        self.app = app
        self.head = None
        if self.title:
            self.head = ttk.Frame(self, style="Card.TFrame")
            self.head.pack(fill="x", pady=(0, 10))
            ttk.Label(self.head, text=self.title, style="Card.TLabel",
                      font=theme.FONT_TITLE).pack(side="left")
            self.note = ttk.Label(self.head, text=self.subtitle, style="CardMuted.TLabel")
            self.note.pack(side="left", padx=(10, 0), pady=(4, 0))
        self.body = ttk.Frame(self, style="Card.TFrame" if self.card else "TFrame")
        self.body.pack(fill="both", expand=True)
