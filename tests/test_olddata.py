"""Tests of bringing an older data folder to its new place:   python tests\\test_olddata.py

Made-up data in temporary folders; nothing outside them is read or written. No window, no model, no program is started.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zlib
from unittest import mock

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT)
sys.dont_write_bytecode = True

from hub import bringover, olddata, where  # noqa: E402
from hub.system import LINUX  # noqa: E402

WINDOWS_ONLY = unittest.skipIf(LINUX, "the data folders of the Windows download")


class FakeScreen:
    """Answers what it is asked from a list."""

    def __init__(self, *answers):
        self.answers, self.asked, self.told = list(answers), [], []

    def ask(self, text):
        self.asked.append(text)
        answer = self.answers.pop(0)
        return answer() if callable(answer) else answer

    ask_swap = ask

    def tell(self, text):
        self.told.append(text)

    def work(self, job):
        return job(lambda done, total: None)

    def close(self):
        pass


class Data(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.mkdtemp(prefix="hub-olddata-")
        self.addCleanup(shutil.rmtree, self.top, ignore_errors=True)
        self.local = os.path.join(self.top, "Local")
        self.home = os.path.join(self.local, "Praetorium")
        self.app = os.path.join(self.local, "Programs", "Praetorium")  # an installed copy
        os.makedirs(self.app)

    def put(self, path, data, when=None):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        if when:
            os.utime(path, (when, when))

    def program(self, folder, when=1_700_000_000, name="A", logs=3):
        """A Praetorium.exe with a data folder; returns that."""
        self.put(os.path.join(folder, "Praetorium.exe"), b"MZ")
        data = os.path.join(folder, "data")
        self.put(os.path.join(data, "hub-settings.json"), json.dumps({"name": name}).encode(), when)
        self.put(os.path.join(data, "profiles.json"), b"{}", when)
        for i in range(logs):
            self.put(os.path.join(data, "logs", f"hub-gpu-2026-01-{i + 1:02}.csv"), os.urandom(5000), when - i)
        self.put(os.path.join(data, "logs", "hub-history.json"), b'{"days": {}}', when)
        self.put(os.path.join(data, "chat-profile", "Default", "x" * 120, "y" * 120, "leveldb.bin"), b"chats", when)
        os.makedirs(os.path.join(data, "chat-profile", "Empty"))
        return data

    @staticmethod
    def tree(folder):
        """{relative path: (bytes, time)} without the record."""
        found = {}
        top = olddata._long(folder)
        for place, folders, names in os.walk(top):
            rel = os.path.relpath(place, top)
            found.update({os.path.join(rel, n): None for n in folders})
            for name in names:
                path = os.path.join(place, name)
                if name != where.RECORD:
                    with open(path, "rb") as f:
                        found[os.path.join(rel, name)] = f.read(), os.stat(path).st_mtime_ns
        return found

    def start(self, root=None, screen=None, targets=()):
        """One start of the program in `root`; returns (the data folder used, the screen)."""
        screen = screen or FakeScreen()
        used = bringover.choose(self.home, root or self.app,
                                lambda: olddata.candidates(root or self.app, self.local, lambda: targets), lambda: screen)
        return used, screen

    def leftovers(self):
        return sorted(n for n in os.listdir(self.local) if n not in ("Praetorium", "Programs"))


@WINDOWS_ONLY
class Bringing(Data):
    def test_updated_in_place_everything_comes_over_without_a_question(self):
        old = self.program(self.app)
        before = self.tree(old)
        used, screen = self.start()
        self.assertEqual((used, screen.asked, screen.told, self.leftovers()), (self.home, [], [], []))
        self.assertEqual(self.tree(self.home), before)  # contents and times; deep paths and empty folders too
        self.assertEqual(self.tree(old), before)  # the old folder is untouched
        self.put(os.path.join(self.home, "hub-settings.json"), b"newer")
        self.assertEqual(self.start()[0], self.home)  # and never again
        with open(os.path.join(self.home, "hub-settings.json"), "rb") as f:
            self.assertEqual(f.read(), b"newer")

    def test_interrupted_while_copying(self):
        old = self.program(self.app)
        before, copy, calls = self.tree(old), olddata._copy, []

        def cut_off(*args):
            calls.append(1)
            if len(calls) == 4:
                raise KeyboardInterrupt  # as a power cut: nothing is tidied up
            copy(*args)

        with mock.patch.object(olddata, "_copy", cut_off), self.assertRaises(KeyboardInterrupt):
            self.start()
        self.assertFalse(os.path.exists(self.home))
        self.assertEqual(self.leftovers(), ["Praetorium-moving"])
        self.assertEqual(self.start()[0], self.home)
        self.assertEqual((self.tree(self.home), self.tree(old), self.leftovers()), (before, before, []))

    def test_interrupted_before_the_renaming(self):
        old = self.program(self.app)
        before = self.tree(old)
        for used_again in (False, True):
            with mock.patch.object(olddata, "_put", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                self.start()
            if used_again:  # the finished copy is out of date now
                self.put(os.path.join(old, "logs", "hub-gpu-2026-02-01.csv"), b"new day")
                before = self.tree(old)
            with mock.patch.object(olddata, "_copy", wraps=olddata._copy) as copy:
                self.assertEqual(self.start()[0], self.home)
            self.assertEqual(copy.called, used_again)
            self.assertEqual((self.tree(self.home), self.leftovers()), (before, []))
            shutil.rmtree(olddata._long(self.home))

    def test_a_bad_copy_or_a_locked_file_leaves_the_old_folder_in_use(self):
        old = self.program(self.app)
        real = olddata._hash
        bad = mock.patch.object(olddata, "_hash", lambda path, step=None: b"x" if "gpu" in path else real(path, step))
        locked = mock.patch.object(olddata, "_copy", side_effect=PermissionError(13, "Permission denied", "C:\\a\\Cookies"))
        full = mock.patch.object(olddata, "SPARE", 1 << 60)
        changed = mock.patch.object(olddata, "_listing", side_effect=[olddata._listing(old), ([], {})])
        for fault, said in ((bad, "isn't the same"), (locked, "Cookies"), (full, "free space")):
            with fault:
                used, screen = self.start()
            self.assertEqual((used, self.leftovers(), os.path.exists(self.home)), (old, [], False))
            self.assertIn(said, screen.told[0])
        with changed, self.assertRaises(olddata.Running):
            olddata.bring(old, self.home)
        self.assertEqual(self.start()[0], self.home)  # the next start brings it over

    def test_a_praetorium_that_is_still_open(self):
        old = self.program(self.app)
        import win32event
        name = f"Praetorium-{zlib.crc32(self.app.lower().encode()):08x}"  # as 0.9.0 names it
        held = win32event.CreateMutex(None, False, name)
        used, screen = self.start(screen=FakeScreen(True, False))  # try again, then give up
        self.assertEqual((used, len(screen.asked), os.path.exists(self.home)), (None, 2, False))
        used, screen = self.start(screen=FakeScreen(lambda: held.Close() or True))
        self.assertEqual((used, len(screen.asked)), (self.home, 1))
        self.assertEqual(self.tree(self.home), self.tree(old))

    def test_a_link_in_the_folder_is_refused(self):
        old, elsewhere = self.program(self.app), os.path.join(self.top, "elsewhere")
        os.makedirs(elsewhere)
        subprocess.run(["cmd", "/c", "mklink", "/J", os.path.join(old, "more"), elsewhere], check=True, capture_output=True)
        used, screen = self.start()
        self.assertEqual(used, old)
        self.assertIn("link", screen.told[0])


@WINDOWS_ONLY
class Elsewhere(Data):
    def test_extracted_into_a_new_folder(self):
        old = self.program(os.path.join(self.top, "Downloads", "Praetorium-0.9.0-windows"))
        new = os.path.join(self.top, "Downloads", "Praetorium-0.9.1-windows")
        os.makedirs(new)
        used, screen = self.start(new, FakeScreen(True))
        self.assertIn(old, screen.asked[0])
        self.assertEqual((used, self.tree(self.home)), (self.home, self.tree(old)))
        self.assertEqual(self.start(new)[1].asked, [])

    def test_no_is_remembered(self):
        self.program(self.app)
        new = os.path.join(self.top, "new")
        self.assertEqual(self.start(new, FakeScreen(False))[0], self.home)
        self.assertEqual(self.start(new)[1].asked, [])
        self.assertFalse(olddata.is_data(self.home))

    def test_where_it_is_looked_for(self):
        installed = self.program(self.app, when=1_700_000_000)
        icon = self.program(os.path.join(self.top, "Apps", "P"), when=1_700_005_000)
        beside = self.program(os.path.join(self.top, "D", "old"), when=1_700_001_000)
        self.put(os.path.join(self.top, "D", "other", "data", "profiles.json"), b"{}")  # another program's
        self.put(os.path.join(self.top, "D", "fresh", "Praetorium.exe"), b"MZ")  # never started
        found = olddata.candidates(os.path.join(self.top, "D", "new"), self.local, lambda: [
            os.path.join(self.top, "Apps", "P", "Praetorium.exe"), r"C:\Python\pythonw.exe", ""])
        self.assertEqual(found, [icon, beside, installed])  # the last used first

    def test_nothing_anywhere(self):
        self.assertEqual(self.start(os.path.join(self.top, "new"))[0], self.home)
        self.assertFalse(os.path.exists(self.home))


@WINDOWS_ONLY
class Swapping(Data):
    def setUp(self):
        super().setUp()
        self.put(os.path.join(self.home, "hub-settings.json"), b"today")
        self.old = self.program(self.app)

    def test_yes_keeps_todays_data_under_another_name(self):
        used, screen = self.start(screen=FakeScreen(True))
        self.assertEqual((used, len(screen.asked)), (self.home, 1))
        self.assertEqual(self.tree(self.home), self.tree(self.old))
        [kept] = self.leftovers()
        self.assertTrue(kept.startswith("Praetorium (kept "))
        with open(os.path.join(self.local, kept, "hub-settings.json"), "rb") as f:
            self.assertEqual(f.read(), b"today")
        self.assertEqual(self.start()[1].asked, [])

    def test_no_changes_nothing_and_asks_again_only_after_new_use(self):
        before = self.tree(self.home)
        self.assertEqual(self.start(screen=FakeScreen(False))[0], self.home)
        self.assertEqual(self.start()[1].asked, [])
        self.assertEqual((self.tree(self.home), self.leftovers()), (before, []))
        self.put(os.path.join(self.old, "logs", "hub-gpu-2026-02-01.csv"), b"a day later")
        self.assertEqual(len(self.start(screen=FakeScreen(False))[1].asked), 1)

    def test_if_the_last_renaming_fails_todays_data_is_back(self):
        rename, before = olddata._rename, self.tree(self.home)

        def fail(a, b):
            if a.endswith("-moving"):
                raise PermissionError(13, "Permission denied", a)
            rename(a, b)

        with mock.patch.object(olddata, "_rename", fail):
            used, screen = self.start(screen=FakeScreen(True))
        self.assertEqual((used, len(screen.told)), (self.home, 1))
        self.assertEqual((self.tree(self.home), self.leftovers()), (before, []))


class Places(Data):
    @WINDOWS_ONLY
    def test_from_the_source_nothing_is_asked_or_moved(self):
        self.assertFalse(where.FROZEN)
        with mock.patch.object(bringover, "choose") as choose:
            self.assertTrue(bringover.settle([]))
        choose.assert_not_called()
        self.assertEqual(where.DATA, PROJECT)

    def settle(self, *argv):
        with mock.patch.multiple(where, FROZEN=True, ROOT=self.app, HOME=self.home, DATA=self.home):
            return bringover.settle(argv), where.DATA

    @WINDOWS_ONLY
    def test_selftest_and_printing_move_nothing(self):
        old = self.program(self.app)
        go, folder = self.settle("--selftest")
        self.assertTrue(go and folder not in (old, self.home) and os.path.isdir(folder))
        self.assertEqual(self.settle("--history", "2026-01-01"), (True, old))
        self.assertFalse(os.path.exists(self.home))
        self.put(os.path.join(self.home, "profiles.json"), b"{}")
        self.assertEqual(self.settle("--cleanup"), (True, self.home))

    @WINDOWS_ONLY
    def test_one_praetorium_per_data_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = ("import sys; sys.path.insert(0, sys.argv[1]); sys.dont_write_bytecode = True\n"
                    "from hub import where\nwhere.HOME = sys.argv[2]\nfrom hub import instance\n"
                    "a = instance.running(); handle = instance.acquire(); print(a, instance.running(), instance.MUTEX_NAME)")
            done = subprocess.run([sys.executable, "-c", code, PROJECT, tmp], capture_output=True, text=True)
            self.assertEqual(done.stdout.split(), ["False", "True", f"Praetorium-{zlib.crc32(tmp.lower().encode()):08x}"])

    def test_texts_fit_the_dialog(self):
        from hub.dialogs import LONG_CHARS, LONG_LINES
        path = "C:\\Users\\somebody\\Downloads\\Praetorium-0.9.0-windows\\data"
        for text in (bringover.offer_text(path, path), bringover.swap_text(path, path), bringover.running_text(path),
                     bringover.failed_text(path, "Permission denied (Cookies)."), bringover.not_swapped_text("Why.")):
            self.assertLessEqual(len(text), LONG_CHARS)  # longer ones get a scroll box that shows their end
            self.assertLess(text.count("\n"), LONG_LINES)


if __name__ == "__main__":
    unittest.main()
