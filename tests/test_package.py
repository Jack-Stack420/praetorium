"""Tests of what the packaged Praetorium.exe needs:   python tests\\test_package.py

Where its files go, its shortcuts, the sensor setup button, what it says without llama.cpp and Ollama, and the checks in
tools\\build-exe.py. hub\\ is copied to a temporary folder; no program is started, nothing is installed, no model is loaded.
The .exe itself is tested by tools\\build-exe.py, which runs its --selftest from a new folder.
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
import zipfile
from unittest import mock

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = tempfile.mkdtemp(prefix="hub-package-")
shutil.copytree(os.path.join(PROJECT, "hub"), os.path.join(TOP, "hub"), ignore=shutil.ignore_patterns("__pycache__"))
sys.path.insert(0, TOP)
sys.dont_write_bytecode = True

from hub.system import LINUX  # noqa: E402

if LINUX:
    print("Not run on Linux: the Windows download: shortcuts, sensor setup, Praetorium.exe.")
    sys.exit()

from hub import detect, hwtext, sensorsetup, shortcut, where  # noqa: E402
from hub.library import Library  # noqa: E402
from hub.profiles import Profile  # noqa: E402
from hub.views.hardware import HardwarePane  # noqa: E402

spec = importlib.util.spec_from_file_location("build_exe", os.path.join(PROJECT, "tools", "build-exe.py"))
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


def tearDownModule():
    shutil.rmtree(TOP, ignore_errors=True)


class Folder(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(dir=TOP)

    def put(self, name, data=b"x"):
        path = os.path.join(self.folder, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path


class Places(Folder):
    def test_from_source_everything_stays_in_the_project_folder(self):
        self.assertFalse(where.FROZEN)
        self.assertEqual({where.ROOT, where.DATA, where.CODE}, {TOP})

    def test_as_an_exe_data_is_in_one_place_for_every_version(self):
        local = os.path.join(self.folder, "Local")
        home = os.path.join(local, "Praetorium")
        self.assertEqual(where.home_folder(r"C:\Apps\P", local), home)
        self.assertFalse(os.path.exists(home))  # only looked at
        self.put("Local/Praetorium/hub-settings.json")
        self.put("Local/Praetorium/Praetorium.exe")  # extracted into it later: the data stays where it is
        self.assertEqual(where.home_folder(home, local), home)

    def test_a_program_already_in_that_place(self):
        self.put("Local/Praetorium/Praetorium.exe")
        home = os.path.join(self.folder, "Local", "Praetorium")
        self.assertEqual(where.home_folder(r"C:\Apps\P", os.path.dirname(home)), os.path.join(home, "data"))

    def test_without_a_place_that_can_be_written_to(self):
        for local, can_write in ((None, lambda f: True), (r"C:\L", lambda f: False)):
            self.assertEqual(where.home_folder(self.folder, local, can_write), os.path.join(self.folder, "data"))
        self.assertFalse(where.writable(os.path.join(self.put("a-file"), "data")))

    def test_the_frozen_places(self):
        exe, local = self.put("app/Praetorium.exe"), os.path.join(self.folder, "Local")
        spec = importlib.util.spec_from_file_location("hub.frozen_where", where.__file__)
        frozen = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(sys, "executable", exe), \
                mock.patch.dict(os.environ, LOCALAPPDATA=local):
            spec.loader.exec_module(frozen)
        home = os.path.join(local, "Praetorium")
        self.assertEqual((frozen.ROOT, frozen.HOME, frozen.DATA), (os.path.dirname(exe), home, home))
        self.assertFalse(os.path.exists(home))  # olddata.py has to see that there is none
        frozen.use(os.path.join(self.folder, "else"))
        self.assertEqual((frozen.HOME, frozen.DATA), (home, os.path.join(self.folder, "else")))
        self.assertTrue(os.path.isdir(frozen.DATA))


class Shortcuts(Folder):
    def test_the_exe_is_what_the_shortcuts_start(self):
        exe, start = self.put("Praetorium.exe"), tempfile.mkdtemp(dir=TOP)
        with mock.patch.object(shortcut, "FROZEN", True), mock.patch.object(sys, "executable", exe):
            shortcut.set_startup(True, start)
            path = os.path.join(start, shortcut.NAME)
            self.assertTrue(os.path.samefile(shortcut._load(path).GetPath(4)[0], exe))
            self.assertEqual(shortcut._load(path).GetArguments(), "--tray")
            self.assertTrue(shortcut.startup_on(start))
            shortcut.set_startup(False, start)
        self.assertEqual(os.listdir(start), [])

    def test_another_praetoriums_startup_shortcut_is_not_removed(self):
        exe, start = self.put("Praetorium.exe"), tempfile.mkdtemp(dir=TOP)
        shortcut.set_startup(True, start)  # made by the one run with Python
        with mock.patch.object(shortcut, "FROZEN", True), mock.patch.object(sys, "executable", exe):
            self.assertFalse(shortcut.startup_on(start))
            shortcut.set_startup(False, start)
        self.assertEqual(os.listdir(start), [shortcut.NAME])


class Engines(unittest.TestCase):
    def test_neither_installed(self):
        text = detect.nothing_text(Library([], "Ollama isn't answering.", engines={"llama": False, "ollama": False}))
        for word in ("ollama.com", "winget install llama.cpp", "never downloads"):
            self.assertIn(word, text)
        self.assertNotIn("isn't answering", text)

    def test_one_of_them_or_not_looked_at(self):
        for engines in ({"llama": True, "ollama": False}, {"llama": False, "ollama": True}, None):
            self.assertTrue(detect.nothing_text(Library([], "Why.", engines=engines)).startswith(detect.NONE_TEXT))

    def test_a_model_without_llama_cpp(self):
        found = Library([], engines={"llama": False, "ollama": True})
        self.assertIn("winget install llama.cpp", detect.engine_missing(Profile(), found))
        self.assertEqual(detect.engine_missing(Profile(kind="ollama"), found), "")
        self.assertEqual(detect.engine_missing(Profile(), Library([])), "")


class SensorSetup(unittest.TestCase):
    def pane(self, code):
        core = types.SimpleNamespace(set_sensors=mock.Mock())
        return types.SimpleNamespace(_setup=mock.Mock(returncode=code, poll=lambda: code), btn_setup=mock.Mock(),
                                     app=types.SimpleNamespace(core=core)), core

    def test_the_sensors_go_on_only_after_a_setup_that_worked(self):
        for code, calls in ((0, 1), (1, 0), (None, 0)):  # None: still running
            pane, core = self.pane(code)
            HardwarePane._setup_ended(pane)
            self.assertEqual(core.set_sensors.call_count, calls)

    def test_nothing_starts_without_a_yes(self):
        pane = types.SimpleNamespace(_setup=None, winfo_toplevel=lambda: None)
        with mock.patch("hub.dialogs.askyesno", return_value=False), mock.patch.object(sensorsetup, "start") as start:
            HardwarePane.set_up(pane)
        start.assert_not_called()

    def test_wording(self):
        self.assertLess(len(sensorsetup.QUESTION), 600)  # or the dialog shows its end first
        self.assertEqual(hwtext.switch_text("missing", "x"), "Not set up")

    def test_the_scripts_check_themselves_and_only_read(self):
        shell = sensorsetup.POWERSHELL
        for name in ("get-sensors.ps1", "setup-sensors.ps1", "sensor-reader.ps1"):
            path = os.path.join(PROJECT, "tools", name)
            with open(path, "rb") as f:
                f.read().decode("ascii")  # Windows PowerShell reads others in the PC's own code page
            code = ("$e = $null; [void][Management.Automation.Language.Parser]::ParseFile($env:PS_FILE, [ref]$null, [ref]$e); "
                    "$e.Count")
            done = subprocess.run([shell, "-NoProfile", "-Command", code], env={**os.environ, "PS_FILE": path},
                                  capture_output=True, text=True)
            self.assertEqual(done.stdout.strip(), "0", name)
        done = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                               os.path.join(PROJECT, "tools", "get-sensors.ps1"), "-Check"], capture_output=True, text=True)
        self.assertEqual((done.returncode, len(done.stdout.splitlines())), (0, 3), done.stderr)


class Build(Folder):
    def test_private_words_are_found_in_every_form(self):
        pattern = build.private_pattern({"jo doe", "C:\\Users\\jo doe"})
        for data in (b"by Jo Doe.", "x\\Jo Doe\\y".encode("utf-16-le"), b"c:\\users\\JO DOE\\a"):
            self.assertTrue(pattern.search(data))
        self.assertFalse(pattern.search(b"banjo doer"))

    def test_what_does_not_belong(self):
        for name in ("data/hub-settings.json", "profiles.json", "logs/a.csv", "HANDOFF.md", "x/a.log", "_internal/hub/a.py"):
            self.assertTrue(build.UNWANTED.search(name), name)
        for name in ("Praetorium.exe", "README.md", "tools/get-sensors.ps1", "_internal/_tcl_data/init.tcl", "licenses/Python.txt"):
            self.assertFalse(build.UNWANTED.search(name), name)

    def test_zip_times_are_utc_and_files_are_at_the_top(self):
        self.put("Praetorium.exe")
        self.put("_internal/a.dll")
        path = os.path.join(TOP, "t.zip")
        build.write_zip(self.folder, path, build.zip_time(1_700_000_001))  # 2023-11-14 22:13:21 UTC
        with zipfile.ZipFile(path) as z:
            self.assertEqual({e.date_time for e in z.infolist()}, {(2023, 11, 14, 22, 13, 20)})
            self.assertEqual(sorted(z.namelist()), ["Praetorium.exe", "_internal/a.dll"])


if __name__ == "__main__":
    unittest.main()
