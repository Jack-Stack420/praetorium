"""CAM replacement step 1: tray temperatures, notification clicks, start in the tray, log clean-up.

    python tests\\test_everyday.py

Fake services and readings only: no model, no sensor task, no real logs. The clean-up works in
a temporary folder; the shortcut test writes into temporary folders, not the desktop or Startup.
"""
import datetime as dt
import json
import os
import queue
import shutil
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hub import cleanup, history, settings, trayicons  # noqa: E402
from hub.core import PLACES, HubCore, HubUI  # noqa: E402
from hub.machine import Machine  # noqa: E402
from hub.profiles import ProfileStore  # noqa: E402
from hub.runner import IDLE  # noqa: E402
from hub.system import LINUX  # noqa: E402

WINDOWS_ONLY = unittest.skipIf(LINUX, "Windows' own icons and shortcuts")

TODAY = dt.date(2026, 12, 13)


# ---- fakes
class Service:
    def __init__(self, **kw):
        self.alerts = queue.Queue()
        self.events = queue.Queue()
        self.listeners = []
        self.latest = None
        self.__dict__.update(kw)

    def start(self):
        pass

    def stop(self):
        pass

    def apply_settings(self, s):
        pass


class Runner(Service):
    def __init__(self):
        super().__init__(profile=None, state=IDLE, proc=None)


class Switch:
    def __init__(self, state="on"):
        self.state = state

    def status(self):
        return self.state, ""

    def begin(self, on):
        pass

    def close(self):
        pass


class Tray:
    def __init__(self):
        self.actions = queue.Queue()
        self.alive = True
        self.notes, self.temps = [], []

    def start(self):
        return True

    def stop(self):
        pass

    def set_state(self, state):
        pass

    def notify(self, title, text, warning=False, place=None):
        self.notes.append((title, text, place))

    def set_temps(self, temps):
        self.temps.append(temps)


class UI(HubUI):
    def __init__(self, hidden=True):
        self.hidden, self.shown, self.places, self.popups = hidden, 0, [], []

    def is_hidden(self):
        return self.hidden

    def show_window(self):
        self.shown += 1

    def show_place(self, place):
        self.places.append(place)

    def popup(self, title, text):
        self.popups.append(title)


def make_core(test, ui=None, gpu_temp=None, cpu=None, switch="on", extra=None):
    folder = tempfile.mkdtemp(prefix="hub-everyday-")
    test.addCleanup(shutil.rmtree, folder, True)
    path = os.path.join(folder, "hub-settings.json")
    if extra:
        settings.save(extra, path)
    reading = {"cpu": cpu} if cpu is not None else None
    hardware = Service(sensors=Switch(switch), latest={"sensors": {"reading": reading}})
    core = HubCore(ui or UI(), store=ProfileStore(os.path.join(folder, "profiles.json")), runner=Runner(),
                   monitor=Service(), tray=Tray(), gpu=Service(latest={"temp": gpu_temp} if gpu_temp else None),
                   traffic=Service(), agents=Service(), hardware=hardware, settings_path=path)
    core.machine = Machine()  # a PC with a card, whatever this one is
    core.cleaner.stop()
    test.addCleanup(core.close)
    core.start_tray()
    return core


# ---- the icons
class Icons(unittest.TestCase):
    def test_text(self):
        self.assertEqual(trayicons.text_for(None), "--")
        self.assertEqual(trayicons.text_for(54.6), "55")
        self.assertEqual(trayicons.text_for(7), "07")
        self.assertEqual(trayicons.text_for(104), "99")

    def test_every_size_draws_both_digits_inside(self):
        for size in (16, 20, 24, 32, 40):
            rows = trayicons.pixels(size, "88", "cpu")
            self.assertEqual((len(rows), len(rows[0])), (size, size))
            ink = [(x, y) for y, row in enumerate(rows) for x, px in enumerate(row) if px[:3] == trayicons.COLORS["cpu"]]
            xs = sorted({x for x, _ in ink})
            self.assertGreater(len(xs), 4, size)
            self.assertTrue(min(xs) >= 0 and max(xs) < size)
            left, right = [x for x in xs if x < size // 2], [x for x in xs if x >= size // 2]
            self.assertTrue(left and right, f"two digits at {size}")

    def test_colours(self):
        hot = trayicons.pixels(16, "90", "gpu", hot=True)
        self.assertEqual(hot[0][0][:3], trayicons.HOT_BACK)
        self.assertIn(trayicons.HOT_INK + (255,), [px for row in hot for px in row])
        cool = trayicons.pixels(16, "50", "gpu")
        self.assertEqual(cool[0][0][:3], trayicons.BACK)
        self.assertIn(trayicons.COLORS["gpu"] + (255,), [px for row in cool for px in row])
        none = trayicons.pixels(16, "--", "cpu")
        self.assertIn(trayicons.NONE_INK + (255,), [px for row in none for px in row])

    @WINDOWS_ONLY
    def test_windows_makes_an_icon(self):
        handle = trayicons.make_icon(16, "42", "cpu")
        self.assertTrue(handle)
        trayicons.destroy_icon(handle)


# ---- the core
class Temps(unittest.TestCase):
    def test_readings_and_hot(self):
        core = make_core(self, gpu_temp=61, cpu={"package": 70.0, "hottest": 92.0})
        t = core.tray_temps()
        self.assertEqual(t["cpu"], (92.0, True, "Processor 92 °C"))  # hottest core, at or above 90
        self.assertEqual(t["gpu"], (61, False, "Graphics card 61 °C"))

    def test_no_readings(self):
        core = make_core(self, switch="off")
        t = core.tray_temps()
        self.assertEqual(t["cpu"], (None, False, "Processor temperature: turn Sensors on (Hardware tab)"))
        self.assertEqual(t["gpu"], (None, False, "Graphics card temperature: not read"))
        core = make_core(self, switch="starting")
        self.assertEqual(core.tray_temps()["cpu"][2], "Processor temperature: no reading yet")

    def test_limit_zero_never_hot(self):
        core = make_core(self, gpu_temp=99, extra={"gpu_alert_temp_c": 0})
        self.assertFalse(core.tray_temps()["gpu"][1])

    def test_pump_sends_them_every_two_seconds(self):
        core = make_core(self, gpu_temp=50)
        core.pump_tray()
        core.pump_tray()
        self.assertEqual(len(core.tray.temps), 1)
        self.assertEqual(core.tray.temps[0]["gpu"][0], 50)
        core._temps_due = 0
        core.pump_tray()
        self.assertEqual(len(core.tray.temps), 2)

    def test_setting_off_removes_them(self):
        core = make_core(self, gpu_temp=50, extra={"tray_temps": False})
        core.pump_tray()
        self.assertEqual(core.tray.temps, [None])


class Notifications(unittest.TestCase):
    def test_hidden_alert_carries_its_place_and_a_click_opens_it(self):
        ui = UI(hidden=True)
        core = make_core(self, ui)
        core.gpu.alerts.put(("GPU temperature", "long", "short"))
        core.pump_gpu_alerts()
        self.assertEqual(core.tray.notes, [("GPU temperature", "short", PLACES["gpu"])])
        core.handle_tray(("open", PLACES["gpu"]))
        self.assertEqual((ui.shown, ui.places), (1, [("Hardware", "Graphics")]))

    def test_each_source_has_a_place(self):
        ui = UI(hidden=True)
        core = make_core(self, ui)
        core.agents.alerts.put(("Codex run failed", "long", "short"))
        core.pump_agent_alerts()
        core.hardware.alerts.put(("Processor hot", "long", "short"))
        core.pump_heat_alerts()
        core._handle(("cpu", "Qwen", 12))
        self.assertEqual([n[2] for n in core.tray.notes], [("Agents", None), ("Hardware", None), ("Models", None)])

    def test_plain_open_and_visible_window_unchanged(self):
        ui = UI(hidden=False)
        core = make_core(self, ui)
        core.handle_tray(("open",))
        self.assertEqual((ui.shown, ui.places), (1, []))
        core.gpu.alerts.put(("GPU temperature", "long", "short"))
        core.pump_gpu_alerts()
        self.assertEqual((ui.popups, core.tray.notes), (["GPU temperature"], []))  # 2b: the popup stays


class Settings(unittest.TestCase):
    def test_new_keys(self):
        self.assertTrue(settings.valid("log_keep_days", 14))
        for bad in (0, 1, 2.5, True, -3):
            self.assertFalse(settings.valid("log_keep_days", bad), bad)
        self.assertTrue(settings.valid("tray_temps", False))
        self.assertFalse(settings.valid("log_cleanup_ok", "yes"))
        self.assertEqual((settings.DEFAULTS["log_keep_days"], settings.DEFAULTS["log_cleanup_ok"]), (14, False))


# ---- log clean-up
class LogFolder(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="hub-cleanup-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def touch(self, name, size=10):
        with open(os.path.join(self.dir, name), "wb") as f:
            f.write(b"x" * size)

    def store(self, *dates, late=True):
        days = {}
        for date in dates:
            end = history.day_bounds(dt.date.fromisoformat(date))[1]
            days[date] = {"hardware": {}, "built": int(end + (60 if late else -60))}
        with open(os.path.join(self.dir, history.STORE), "w", encoding="utf-8") as f:
            json.dump({"version": history.VERSION, "days": days}, f)


class Cleanup(LogFolder):
    def test_plan(self):
        for name in ("hub-memory-2026-11-20.csv", "hub-sensors-2026-11-20.csv", "server-gemma-20261120-101010.log",
                     "hub-gpu-2026-11-21.csv",  # not stored in History: kept
                     "hub-gpu-2026-11-22.csv",  # stored before the day ended: kept
                     "hub-gpu-2026-11-30.csv",  # stored, 13 days before today: stays (not even listed)
                     "hub-gpu-2026-11-29.csv",  # 14 days before: goes
                     "hub-gpu-2026-12-13.csv", "hub-gpu-2026-12-12.csv",  # today, yesterday
                     "hub-agent-runs.csv", "hub-history.json", "disk-sleep-2026-11-20.csv",
                     "notes-2026-11-20.csv", "hub-memory-2026-11-20.csv.bak", "server-x.log"):
            self.touch(name)
        os.mkdir(os.path.join(self.dir, "hub-hardware-2026-11-20.csv"))  # a folder with a log's name
        self.store("2026-11-20", "2026-11-29", "2026-11-30", "2026-12-12")
        with open(os.path.join(self.dir, history.STORE), encoding="utf-8") as f:
            data = json.load(f)
        data["days"]["2026-11-22"] = {"hardware": {}, "built": int(history.day_bounds(dt.date(2026, 11, 22))[1] - 60)}
        with open(os.path.join(self.dir, history.STORE), "w", encoding="utf-8") as f:
            json.dump(data, f)
        delete, kept = cleanup.plan(self.dir, 14, TODAY)
        self.assertEqual([n for n, _, _ in delete], ["hub-memory-2026-11-20.csv", "hub-sensors-2026-11-20.csv",
                                                     "server-gemma-20261120-101010.log", "hub-gpu-2026-11-29.csv"])
        self.assertEqual([n for n, _, _ in kept], ["hub-gpu-2026-11-21.csv", "hub-gpu-2026-11-22.csv"])

    def test_drive_health_memory_is_never_touched(self):
        from hub import drivehealth
        self.touch(drivehealth.FILE)
        self.store("2026-11-01")
        delete, kept = cleanup.plan(self.dir, 14, TODAY)
        self.assertEqual((delete, kept), ([], []))
        self.assertIsNone(cleanup.file_day(drivehealth.FILE))
        self.assertIsNone(cleanup.file_day(drivehealth.FILE.upper()))
        count, _, problems = cleanup.delete(self.dir, [drivehealth.FILE])
        self.assertEqual((count, len(problems)), (0, 1))
        self.assertTrue(os.path.exists(os.path.join(self.dir, drivehealth.FILE)))

    def test_never_today_or_yesterday(self):
        for name in ("hub-gpu-2026-12-13.csv", "hub-gpu-2026-12-12.csv", "hub-gpu-2026-12-11.csv"):
            self.touch(name)
        self.store("2026-12-11", "2026-12-12", "2026-12-13")
        delete, _ = cleanup.plan(self.dir, 0, TODAY)  # keep_days below 2 counts as 2
        self.assertEqual([n for n, _, _ in delete], ["hub-gpu-2026-12-11.csv"])

    def test_delete_checks_again(self):
        self.touch("hub-gpu-2026-11-01.csv", 100)
        self.touch("hub-agent-runs.csv")
        count, freed, problems = cleanup.delete(self.dir, ["hub-gpu-2026-11-01.csv", "hub-agent-runs.csv",
                                                           "..\\hub-gpu-2026-11-02.csv", "hub-gpu-2026-11-03.csv"])
        self.assertEqual((count, freed), (1, 100))
        self.assertEqual(len(problems), 2)
        self.assertTrue(os.path.exists(os.path.join(self.dir, "hub-agent-runs.csv")))

    def test_nothing_until_confirmed(self):
        self.touch("hub-gpu-2026-11-01.csv")
        self.store("2026-11-01")
        values = dict(settings.DEFAULTS)
        self.assertIsNone(cleanup.run_once(self.dir, values, TODAY))
        self.assertTrue(os.path.exists(os.path.join(self.dir, "hub-gpu-2026-11-01.csv")))
        values["log_cleanup_ok"] = True
        self.assertEqual(cleanup.run_once(self.dir, values, TODAY), (1, 10, []))

    def test_cleaner_thread_once_a_day(self):
        self.touch("hub-gpu-2026-11-01.csv")
        self.store("2026-11-01")
        old = cleanup.FIRST_AFTER
        cleanup.FIRST_AFTER = 0.05
        self.addCleanup(setattr, cleanup, "FIRST_AFTER", old)
        c = cleanup.Cleaner(self.dir, lambda: dict(settings.DEFAULTS, log_cleanup_ok=True),
                            clock=lambda: time.mktime(TODAY.timetuple()) + 3600)
        c.start()
        end = time.time() + 5
        while c.last is None and time.time() < end:
            time.sleep(0.02)
        c.stop()
        self.assertEqual(c.last, ("2026-12-13", (1, 10, [])))


# ---- the Settings page's "Clean up old logs…" button: the same clean-up, asked about in a window
class CleanupButton(LogFolder):
    def press(self, answer, allowed=False, save=None):
        """What was asked, and what the page said, after pressing the button and giving this answer."""
        from hub import dialogs
        from hub.views.settings import SettingsPane
        self.saved, self.asked, self.said = [], [], []
        core = Service(cleaner=Service(log_dir=self.dir), save_settings=save or self.saved.append,
                       settings=dict(settings.DEFAULTS, log_cleanup_ok=allowed))
        pane = types.SimpleNamespace(app=types.SimpleNamespace(core=core), winfo_toplevel=lambda: None,
                                     _say=lambda text, color=None: self.said.append(text))

        def ask(kind):
            return lambda title, text, parent: self.asked.append((kind, text)) or answer

        with mock.patch.multiple(dialogs, askdelete=ask("delete"), askallow=ask("allow"), showinfo=ask("info")):
            SettingsPane.clean_logs(pane)

    def here(self, name):
        return os.path.exists(os.path.join(self.dir, name))

    def old_logs(self):
        self.touch("hub-gpu-2020-11-01.csv", 2_000_000)
        self.touch("server-x-20201103-101010.log", 500_000)
        self.touch("hub-gpu-2020-11-04.csv", 1_000_000)  # History doesn't have this day
        self.touch("hub-history-notes.txt")
        self.store("2020-11-01", "2020-11-03")

    def test_cancel_changes_nothing(self):
        self.old_logs()
        self.press(False)
        kind, text = self.asked[0]
        self.assertEqual((len(self.asked), kind, self.saved, self.said), (1, "delete", [], []))
        for part in ("Delete 2 files", "from Nov 1, 2020 to Nov 3, 2020", "frees 2.5 MB", "for good", "1 file (1.0 MB)",
                     "From then on"):
            self.assertIn(part, text)
        self.assertTrue(self.here("hub-gpu-2020-11-01.csv") and self.here("server-x-20201103-101010.log"))

    def test_delete_does_it_and_allows_it_from_then_on(self):
        self.old_logs()
        self.press(True)
        self.assertEqual(self.saved, [{"log_cleanup_ok": True}])
        self.assertEqual(self.said, ["Deleted 2 files, 2.5 MB freed. Praetorium cleans up old logs by itself from now on."])
        self.assertFalse(self.here("hub-gpu-2020-11-01.csv") or self.here("server-x-20201103-101010.log"))
        self.assertTrue(self.here("hub-gpu-2020-11-04.csv") and self.here("hub-history-notes.txt"))

    def test_nothing_to_delete(self):
        self.press(False)
        self.assertEqual((self.asked[0][0], self.saved), ("allow", []))
        self.press(True)
        self.assertEqual((self.asked[0][0], self.saved), ("allow", [{"log_cleanup_ok": True}]))
        self.press(True, allowed=True)  # only told, nothing to ask
        self.assertEqual((self.asked[0][0], self.saved, self.said), ("info", [], []))

    def test_a_file_in_use_and_a_choice_that_cannot_be_saved(self):
        self.old_logs()
        with mock.patch.object(cleanup.os, "remove", side_effect=PermissionError):
            self.press(True)
        self.assertIn("Deleted 0 files, 0.0 MB freed. 2 files couldn't be deleted", self.said[0])
        self.press(True, save=mock.Mock(side_effect=OSError))
        self.assertIn("couldn't be saved", self.said[0])

    def test_the_question_fits_a_plain_message_box(self):
        from hub import dialogs
        rows = [("hub-sensors-2026-11-01.csv", 10**12, "")] * 12345 + [("hub-sensors-2026-12-01.csv", 1, "")]
        for allowed in (False, True):
            for go in (rows, []):
                text = cleanup.question(go, rows, 14, allowed)[1]
                self.assertLessEqual(len(text), dialogs.LONG_CHARS)  # longer ones open at their end
                self.assertLess(text.count("\n"), dialogs.LONG_LINES)


# ---- start in the tray: the shortcuts
class Shortcut(unittest.TestCase):
    @WINDOWS_ONLY
    def test_startup_gets_tray_and_desktop_not(self):
        import pythoncom
        from win32com.shell import shell
        from hub import shortcut
        desk, start = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, desk, True)
        self.addCleanup(shutil.rmtree, start, True)
        open(os.path.join(start, shortcut.NAME), "w").close()  # Startup has one: it is replaced

        def args(path):
            link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                              shell.IID_IShellLink)
            link.QueryInterface(pythoncom.IID_IPersistFile).Load(path)
            return link.GetArguments()

        shortcut.create(desk, start)
        self.assertFalse(args(os.path.join(desk, shortcut.NAME)).endswith("--tray"))
        self.assertTrue(args(os.path.join(start, shortcut.NAME)).endswith('hub.py" --tray'))
        empty = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, empty, True)
        shortcut.create(desk, empty)  # no shortcut in Startup: none is made there
        self.assertEqual(os.listdir(empty), [])


if __name__ == "__main__":
    unittest.main(verbosity=1)
