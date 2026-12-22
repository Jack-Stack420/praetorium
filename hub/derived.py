"""Keeps the Hub's derived Ollama models in step with the profiles (see ollama.run_model).

Creating and deleting them can take a while, so it happens one job at a time on a thread of its
own. What goes wrong is queued on `errors` for the window to show.
"""
import copy
import queue
import threading

from . import ollama

TITLE = "Ollama model not updated"


class DerivedJobs:
    def __init__(self):
        self.errors = queue.Queue()  # (title, text)
        self._jobs = queue.Queue()
        threading.Thread(target=self._work, daemon=True).start()

    def saved(self, profile, old):
        """`profile` was saved; `old` is what it was before, or None if it is new."""
        if profile.kind == "ollama":
            self._jobs.put((ollama.sync_derived, copy.deepcopy(profile)))
        elif old is not None and old.kind == "ollama" and ollama.needs_derived(old):
            self._jobs.put((ollama.remove_derived, old))

    def deleted(self, profile):
        if profile.kind == "ollama" and ollama.needs_derived(profile):
            self._jobs.put((ollama.remove_derived, profile))

    def _work(self):
        while True:
            action, profile = self._jobs.get()
            try:
                action(profile)
            except Exception as e:
                self.errors.put((TITLE, f"{profile.name}: Praetorium's derived model could not be updated.\n"
                                        f"{str(e) or type(e).__name__}\n\n"
                                        "The profile is saved; Start tries again."))
