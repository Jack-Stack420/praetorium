"""Tests of the model detection at launch:   python tests\\test_detect.py

hub\\ is copied to a temporary folder and run from there. The model folders are temporary, Ollama's lists
are made up, and starting a program is blocked: nothing real is read, loaded or downloaded.
"""
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import time
import tkinter as tk
import types
import unittest
from unittest import mock

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = tempfile.mkdtemp(prefix="hub-detect-")
WORK = os.path.join(TOP, "Praetorium")
shutil.copytree(os.path.join(PROJECT, "hub"), os.path.join(WORK, "hub"), ignore=shutil.ignore_patterns("__pycache__"))
sys.path.insert(0, WORK)
sys.dont_write_bytecode = True

from hub import chat, core as core_module, detect, library, ollama, removal, runner, theme  # noqa: E402
from hub.core import HubCore, HubUI  # noqa: E402
from hub.profiles import Profile, ProfileStore, llama_command  # noqa: E402
from hub.views import profiles as profiles_view  # noqa: E402

ollama.PORT = 1  # the real one is never reached
REAL_SCAN, REAL_LOOK = library.scan, library.quick_look
GEMMA = "org/gemma-GGUF:Q4_K_M"


def blocked(*a, **k):
    raise AssertionError("a test tried to start a program")


subprocess.Popen = subprocess.run = blocked


def tearDownModule():
    shutil.rmtree(TOP, ignore_errors=True)


class Service:
    """Any of the Hub's monitors, doing nothing."""

    def __init__(self, **kw):
        self.alerts, self.events, self.listeners, self.latest = queue.Queue(), queue.Queue(), [], None
        self.__dict__.update(kw)

    def start(self, *a):
        pass

    stop = apply_settings = start


class FakeRunner(Service):
    def __init__(self):
        super().__init__(profile=None, state=runner.IDLE, proc=None)
        self.started, self.adopted = [], []

    def start(self, p):
        self.started.append(p.model)

    def adopt_async(self, profiles):
        self.adopted.append([p.name for p in profiles])


class UI(HubUI):
    def __init__(self):
        self.changes, self.popups = 0, []

    def models_changed(self):
        self.changes += 1

    def popup(self, title, text):
        self.popups.append((title, text))


class OnThisPC(unittest.TestCase):
    """A made-up PC: self.home has the model folders, self.tags is Ollama's list (None: not running)."""

    def setUp(self):
        self.home = tempfile.mkdtemp(dir=TOP)
        self.tags, self.looks = [], 0
        self.path = os.path.join(self.home, "profiles.json")
        for name, value in (("scan", self.scan), ("quick_look", self.quick_look)):
            patch = mock.patch.object(library, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def ask(self):
        if self.tags is None:
            raise ConnectionRefusedError("fake")
        return [{"name": n, "size": 5, "digest": n} for n in self.tags]

    def scan(self, **look):
        if look:  # removal.py brings its own folders
            return REAL_SCAN(**look)
        self.looks += 1
        return REAL_SCAN({"USERPROFILE": self.home}, self.home, self.ask, lambda: [], lambda: [])

    def quick_look(self, files=True):
        return REAL_LOOK(files, {"USERPROFILE": self.home}, self.home, self.ask)

    def put(self, *parts):
        path = os.path.join(self.home, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"x" * 10)
        return path

    def gemma(self):
        repo = os.path.join(".cache", "huggingface", "hub", "models--org--gemma-GGUF")
        path = self.put(repo, "snapshots", "abc", "gemma-Q4_K_M.gguf")
        os.makedirs(os.path.join(self.home, repo, "refs"), exist_ok=True)
        with open(os.path.join(self.home, repo, "refs", "main"), "w", encoding="ascii") as f:
            f.write("abc")
        return path

    def save(self, *profiles):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "profiles": [vars(p) for p in profiles]}, f)

    def launch(self):
        """What opening Praetorium does: no button is pressed."""
        ui = UI()
        core = HubCore(ui, store=ProfileStore(self.path), runner=FakeRunner(), monitor=Service(), gpu=Service(),
                       traffic=Service(), agents=Service(), hardware=Service(),
                       settings_path=os.path.join(self.home, "hub-settings.json"))
        core.cleaner.stop()
        self.addCleanup(core.close)
        self.assertEqual(core.store.profiles, [])  # nothing is claimed before the look
        core.look_for_models()
        self.pump(core, lambda: core.found is not None)
        return core

    def pump(self, core, done):
        end = time.monotonic() + 20
        while not done():
            self.assertLess(time.monotonic(), end, "took too long")
            core.pump_models()
            time.sleep(0.005)

    def names(self, core):
        return [p.name for p in core.store.profiles]


class Launch(OnThisPC):
    def test_no_models(self):
        core = self.launch()
        self.assertEqual((core.store.profiles, core.tray_state()["profiles"], core.ui.popups), ([], [], []))
        self.assertFalse(os.path.exists(self.path))  # and no profile is made up and saved
        core.start("6765b594")
        self.assertEqual((core.runner.started, core.ui.popups), ([], []))

    def test_no_models_with_ollama_off(self):
        self.tags = None
        core = self.launch()
        self.assertEqual((core.store.profiles, core.store.found.ollama_problem, core.ui.popups),
                         ([], library.OLLAMA_OFF, []))

    def test_a_failed_look_is_no_crash(self):
        with mock.patch.object(library, "scan", side_effect=RuntimeError("fake")):
            core = self.launch()
        self.assertEqual(core.store.profiles, [])
        self.assertIn("Could not look", core.store.found.ollama_problem)

    def test_models_present(self):
        self.gemma()
        self.put("models", "deep", "own-Q8_0.gguf")
        self.put("Downloads", "got-Q4_0.gguf")
        self.put("Downloads", "a", "b", "too-deep-Q4_0.gguf")
        self.tags = ["llama3:latest", "hub-01234567:latest"]
        core = self.launch()
        self.assertEqual(self.names(core), ["llama3 (Ollama)", "gemma Q4_K_M", "own-Q8_0", "got-Q4_0"])
        self.assertEqual(core.runner.adopted, [self.names(core)])
        self.assertFalse(os.path.exists(self.path))  # looking writes nothing
        ids = [p.id for p in core.store.profiles]
        self.assertEqual(len(set(ids)), 4)
        self.assertEqual([p.id for p in self.launch().store.profiles], ids)  # the same at the next launch
        for pid in ids:
            core.start(pid)
        self.assertEqual(len(core.runner.started), 4)

    def test_a_models_folder_skips_hidden_folders(self):
        folder = os.path.join(self.home, "models")
        self.addCleanup(shutil.rmtree, folder, True)
        for name in ("mine-Q4_K_M.gguf", os.path.join(".venv", "hidden.gguf")):
            os.makedirs(os.path.dirname(os.path.join(folder, name)), exist_ok=True)
            open(os.path.join(folder, name), "w").close()
        self.assertEqual(self.names(self.launch()), ["mine-Q4_K_M"])

    def test_a_model_removed_between_launches(self):
        path = self.gemma()
        self.tags = ["llama3:latest"]
        core = self.launch()
        tuned = core.store.profiles[1]
        core.save_tuning(tuned.id, {"date": "d", "vram_mb": 1})  # a run leaves something worth keeping
        core.close()
        os.remove(path)
        self.tags = []
        with open(self.path, encoding="utf-8") as f:
            kept = f.read()
        core = self.launch()
        self.assertEqual((core.store.profiles, core.ui.popups), ([], []))
        core.start(tuned.id)  # e.g. a tray menu left open
        self.assertEqual((core.runner.started, core.ui.popups[0][0]), ([], detect.MISSING_TITLE))
        core.close()
        self.gemma()  # back again: with what was saved
        core = self.launch()
        self.assertEqual([(p.id, len(p.tuning)) for p in core.store.profiles], [(tuned.id, 1)])
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(f.read(), kept)

    def test_old_profiles_of_models_that_are_gone(self):
        self.save(Profile(name="Gemma", model=GEMMA), Profile(name="Other quant", model="org/gemma-GGUF:Q8_0"),
                  Profile(name="File", model=os.path.join(self.home, "gone.gguf")),
                  Profile(name="Own", kind="ollama", model="own:8b", num_ctx=16384))
        self.assertEqual(self.launch().store.profiles, [])
        self.gemma()
        self.put("gone.gguf")  # a saved path counts wherever it is
        self.assertEqual(self.names(self.launch()), ["Gemma", "File"])

    def test_ollama_started_later(self):
        self.tags = None
        with mock.patch.object(core_module, "LOOK_EVERY", 0.0):
            core = self.launch()
            self.pump(core, lambda: core._looking)
            self.pump(core, lambda: not core._looking)
            self.assertEqual(self.looks, 1)  # only a quick question while it is off
            self.tags = ["llama3:latest"]
            self.pump(core, lambda: core.store.profiles)
        self.assertEqual(self.names(core), ["llama3 (Ollama)"])
        self.assertEqual(core.runner.adopted, [[], ["llama3 (Ollama)"]])
        self.tags = None  # closed again: its models are still on the PC
        core.models_found(library.scan())
        self.assertEqual(self.names(core), ["llama3 (Ollama)"])

    def one_look(self, core):
        """The next look the open window makes by itself, start to finish."""
        core._look_due = 0.0
        self.pump(core, lambda: core._looking)
        self.pump(core, lambda: not core._looking)

    def test_models_added_and_removed_while_the_window_is_open(self):
        with mock.patch.object(core_module, "SETTLE", 0.0):
            core = self.launch()
            self.one_look(core)
            self.assertEqual((self.looks, core.ui.changes), (1, 1))  # nothing new: no full look, no redraw
            path = self.put("Downloads", "new-Q4_0.gguf")
            self.one_look(core)
            self.assertEqual(self.names(core), ["new-Q4_0"])
            self.tags = ["llama3:latest"]
            self.one_look(core)
            self.assertEqual(self.names(core), ["llama3 (Ollama)", "new-Q4_0"])
            os.remove(path)
            self.one_look(core)
            self.assertEqual(self.names(core), ["llama3 (Ollama)"])
            looks, self.tags = self.looks, None  # Ollama closed: its models are still on the PC
            self.one_look(core)
            self.assertEqual((self.names(core), self.looks), (["llama3 (Ollama)"], looks))

    def test_a_file_still_being_copied_waits(self):
        core = self.launch()
        path = self.put("Downloads", "new-Q4_0.gguf")

        def grow(seconds):
            with open(path, "ab") as f:
                f.write(b"x")

        with mock.patch.object(core_module.time, "sleep", grow):
            core._look_due = 0.0
            core.pump_models()
            while core._looks.empty():
                pass
            core.pump_models()
        self.assertEqual((self.names(core), self.looks), ([], 1))
        with mock.patch.object(core_module, "SETTLE", 0.0):
            self.one_look(core)
        self.assertEqual(self.names(core), ["new-Q4_0"])

    def test_no_looks_at_the_drives_while_hidden(self):
        core = self.launch()
        with mock.patch.object(core.ui, "is_hidden", return_value=True):
            core._look_due = 0.0
            core.pump_models()
            self.assertFalse(core._looking)

    def test_a_look_asked_for_during_another_is_not_lost(self):
        core = self.launch()
        core.look_for_models()
        core.look_for_models()
        self.pump(core, lambda: self.looks == 3 and not core._looking)

    def test_deleted_settings_leave_the_model_with_defaults(self):
        self.tags = ["llama3:latest"]
        core = self.launch()
        p = core.store.profiles[0]
        self.assertFalse(core.delete_profile(p.id))  # nothing saved yet
        core.save_profile(Profile(id=p.id, name="Mine", kind="ollama", model="llama3"))
        self.assertEqual(self.names(core), ["Mine"])
        self.assertTrue(core.delete_profile(p.id))
        self.assertEqual(self.names(core), ["llama3 (Ollama)"])

    def test_id_is_not_used_twice_when_a_profile_moves_to_another_model(self):
        self.tags = ["a:1b", "b:1b"]
        core = self.launch()
        first = core.store.profiles[0]
        core.save_profile(Profile(id=first.id, name="Moved", kind="ollama", model="b:1b"))
        self.assertEqual(self.names(core), ["Moved", "a 1b (Ollama)"])
        self.assertEqual(len({p.id for p in core.store.profiles}), 2)


class NoDownloads(OnThisPC):
    def test_llama_server_is_always_offline(self):
        for model in (GEMMA, r"C:\models\a.gguf"):
            self.assertIn("--offline", llama_command(Profile(model=model)))
        with mock.patch.object(runner.shutil, "which", return_value="llama-server.exe"):
            self.assertIn("--offline", runner.default_command(Profile(model=GEMMA), {"PATH": ""}))

    def test_a_model_that_is_not_here_is_refused(self):
        core = self.launch()
        for p in (Profile(model=GEMMA), Profile(kind="ollama", model="llama3")):
            self.assertIn("never downloads", core.model_problem(p))
        self.gemma()  # added since the look: found without a Refresh
        self.assertIsNone(core.model_problem(Profile(model=GEMMA)))
        self.tags = None
        fresh = self.launch()
        self.assertIn("Start Ollama", fresh.model_problem(Profile(kind="ollama", model="llama3")))

    def test_file_deleted_while_open(self):
        path = self.gemma()
        core = self.launch()
        pid = core.store.profiles[0].id
        os.remove(path)
        core.start(pid)
        self.assertEqual((core.runner.started, core.ui.popups[0][0]), ([], detect.MISSING_TITLE))
        self.pump(core, lambda: not core.store.profiles)

    def test_chat_never_pulls(self):
        p = Profile(kind="ollama", model="llama3")
        with mock.patch.object(ollama, "exe", return_value="ollama.exe"):
            with mock.patch.object(ollama, "installed_models", return_value=set()):
                self.assertIn("never downloads", chat.open_ollama_chat(p))  # Popen is blocked: not reached
            self.assertIn("didn't answer", chat.open_ollama_chat(p))

    def test_library_delete_leaves_plain_folders_alone(self):
        path = self.put("models", "own-Q8_0.gguf")
        m = library.scan().models[0]
        with self.assertRaisesRegex(removal.Refused, "Explorer|file manager"):
            removal.plan(m.key, [], env={"USERPROFILE": self.home}, home=self.home, tags=self.ask,
                         loaded=lambda: [], servers=lambda: [])
        self.assertTrue(os.path.exists(path))


class ModelsTab(OnThisPC):
    """The real pane, without and with models."""

    def setUp(self):
        super().setUp()
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        theme.apply(self.root)

    def pane(self, core):
        app = types.SimpleNamespace(store=core.store, runner=core.runner, core=core,
                                    tips=types.SimpleNamespace(add=lambda *a: None, hide=lambda: None))
        return profiles_view.ProfilesPane(self.root, app)

    def text(self, pane):
        labels = [w.cget("text") for w in pane.inner.winfo_children() if isinstance(w, tk.Label)]
        return labels, pane.details.get("1.0", "end")

    def test_says_no_models_then_lists_them(self):
        self.tags = None
        core = self.launch()
        pane = self.pane(core)
        labels, details = self.text(pane)
        self.assertEqual(labels, ["No models found"])
        self.assertIn("Ollama isn't running", details)
        for b in (pane.btn_edit, pane.btn_del, pane.btn_copy, pane.btn_log):
            self.assertIn("disabled", b.state())
        pane.edit(), pane.delete(), pane.open_log(), pane._step(1)  # nothing selected: nothing happens
        self.tags = ["llama3:latest"]
        core.models_found(library.scan())
        pane.on_models()
        labels, details = self.text(pane)
        self.assertEqual((labels, len(pane.cards)), ([], 1))
        self.assertIn("Found on this PC", details)
        self.assertIn("disabled", pane.btn_del.state())
        self.assertNotIn("disabled", pane.btn_edit.state())

    def test_before_the_first_look(self):
        core = types.SimpleNamespace(store=ProfileStore(self.path), runner=FakeRunner())
        self.assertEqual(self.text(self.pane(core))[0], [detect.LOOKING])


if __name__ == "__main__":
    unittest.main()
