"""CAM replacement step 2: the mini panel. Fake readings only; the panel windows here are real but
briefly shown off to the side, and the hotkey tests use Ctrl+Alt+Shift+F24 (no keyboard has it).

    python tests\\test_mini.py
"""
import os
import queue
import shutil
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hub.system import LINUX  # noqa: E402

if not LINUX:  # its window and hotkey there: test_linuxdesk.py
    import win32con  # noqa: E402
    import win32gui  # noqa: E402

    from hub import minipanel  # noqa: E402

from hub import minitext, settings  # noqa: E402
from hub.core import MINI_HOTKEY_TITLE  # noqa: E402
from hub.machine import LIVE, NONE, Graphics, Machine  # noqa: E402
from hub.runner import READY  # noqa: E402
from test_everyday import UI, make_core  # noqa: E402

LIMITS = {"cpu_alert_temp_c": 90, "gpu_alert_temp_c": 85}
RARE_KEY = None if LINUX else (minipanel.MOD_CONTROL | minipanel.MOD_ALT | 0x4, win32con.VK_F24)
WINDOWS_ONLY = unittest.skipIf(LINUX, "Windows' own panel window and hotkey")


def wait_for(check, secs=3.0):
    end = time.time() + secs
    while time.time() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


# ---- what it says
class Text(unittest.TestCase):
    def test_normal(self):
        rows = minitext.build(47.4, 12.3, 52, 30, (14500, 32600), (5200, 8192), False, ("Gemma · running", "ready"),
                              LIMITS)
        self.assertEqual(rows[0], ("CPU", [("47 °C", minitext.CPU), ("12 %", minitext.CPU)]))
        self.assertEqual(rows[1], ("GPU", [("52 °C", minitext.GPU), ("30 %", minitext.GPU)]))
        self.assertEqual(rows[2], ("RAM", [("14.2 / 31.8 GB", minitext.INK)]))
        self.assertEqual(rows[3], ("VRAM", [("5.1 / 8.0 GB", minitext.INK)]))
        self.assertEqual(rows[4], ("", [("Gemma · running", minitext.GOOD)]))

    def test_hot_at_the_limit_and_overflow_amber(self):
        rows = minitext.build(90, 99, 85, 99, (1, 2), (8000, 8192), True, ("Loading X…", "busy"), LIMITS)
        self.assertEqual(rows[0][1][0], ("90 °C", minitext.HOT))
        self.assertEqual(rows[1][1][0], ("85 °C", minitext.HOT))
        self.assertEqual(rows[3][1][0][1], minitext.AMBER)
        self.assertEqual(rows[4][1][0][1], minitext.AMBER)
        below = minitext.build(89, 0, 84, 0, None, None, False, ("No model", "off"), LIMITS)
        self.assertEqual((below[0][1][0][1], below[1][1][0][1]), (minitext.CPU, minitext.GPU))

    def test_limit_zero_is_never_hot(self):
        rows = minitext.build(120, 0, 120, 0, None, None, False, ("No model", "off"),
                              {"cpu_alert_temp_c": 0, "gpu_alert_temp_c": 0})
        self.assertEqual((rows[0][1][0][1], rows[1][1][0][1]), (minitext.CPU, minitext.GPU))

    def test_no_readings(self):
        rows = minitext.build(None, None, None, None, None, None, False, ("No model", "off"), LIMITS)
        for label, pieces in rows[:4]:
            for text, colour in pieces:
                self.assertEqual((text, colour), ("--", minitext.NONE), label)
        self.assertEqual(rows[4][1][0][1], minitext.LABEL)


class Monitor:
    def __init__(self, point=None, procs=(), vram_total=8192):
        self.lock = threading.Lock()
        self.points = [point] if point else []
        self.procs = list(procs)
        self.vram_total = vram_total
        self.listeners = []

    def start(self):
        pass

    def stop(self):
        pass


class FromCore(unittest.TestCase):
    def test_lines_use_the_latest_readings(self):
        core = make_core(self, gpu_temp=55, cpu={"package": 60.0, "hottest": 64.0})
        core.gpu.latest["util"] = 40
        core.hardware.latest.update(cpu=21.0, ram_used=16384, ram_total=32768)
        core.monitor = Monitor({"gd": 4096, "gs": 0, "ru": 0, "mv": 0, "ms": 2048, "mr": 0})
        rows = minitext.lines(core)
        self.assertEqual([r[1][0][0] for r in rows], ["64 °C", "55 °C", "16.0 / 32.0 GB", "4.0 / 8.0 GB", "No model"])
        self.assertEqual(rows[3][1][0][1], minitext.AMBER)  # 2 GB shared, no runner peaks to subtract: overflow
        core.monitor.points[-1]["ms"] = 512
        self.assertEqual(minitext.lines(core)[3][1][0][1], minitext.INK)

    def test_graphics_in_the_processor_never_overflow(self):
        core = make_core(self, gpu_temp=55)
        core.machine = Machine(graphics=Graphics(LIVE, "AMD Demo Graphics", builtin=True))
        core.monitor = Monitor({"gd": 512, "gs": 0, "ru": 0, "mv": 0, "ms": 4096, "mr": 0})
        label, pieces = minitext.lines(core)[3]
        self.assertNotEqual(label, "VRAM")
        self.assertEqual(pieces[0][1], minitext.INK)

    def test_no_graphics_no_rows(self):
        core = make_core(self)
        core.machine = Machine(graphics=Graphics(NONE))
        core.monitor = Monitor()
        self.assertEqual([label for label, _ in minitext.lines(core)], ["CPU", "RAM", ""])

    def test_model_line(self):
        core = make_core(self)
        core.monitor = Monitor()

        class P:
            name = "Gemma"
        core.runner.profile, core.runner.state = P(), READY
        self.assertEqual(minitext.lines(core)[4][1][0], ("Gemma · running", minitext.GOOD))


class Settings(unittest.TestCase):
    def test_keys(self):
        for good in (None, 0, -1920, 3840):
            self.assertTrue(settings.valid("mini_x", good), good)
        for bad in (1.5, True, "10", 10 ** 6):
            self.assertFalse(settings.valid("mini_y", bad), bad)
        self.assertTrue(settings.valid("mini_opacity", 30))
        for bad in (29, 101, 85.0):
            self.assertFalse(settings.valid("mini_opacity", bad), bad)
        self.assertEqual(settings.DEFAULTS["mini_opacity"], 85)
        self.assertFalse(settings.DEFAULTS["mini_panel"])


# ---- the core with a fake panel
class FakePanel:
    def __init__(self):
        self.actions = queue.Queue()
        self.through, self.hotkey_ok = False, True
        self.shown, self.rows, self.stopped = [], [], False

    def start(self):
        return True

    def show(self, on):
        self.shown.append(on)

    def set_rows(self, rows):
        self.rows.append(rows)

    def set_through(self, on):
        self.through = on

    def stop(self):
        self.stopped = True


class Core(unittest.TestCase):
    def core(self, **extra):
        core = make_core(self, extra=extra or None)
        core.monitor = Monitor()
        panel = FakePanel()
        core.start_mini(panel)
        return core, panel

    def test_remembered_on(self):
        core, panel = self.core(mini_panel=True)
        self.assertEqual(panel.shown, [True])
        self.assertEqual(len(panel.rows), 1)

    def test_off_draws_nothing(self):
        core, panel = self.core()
        core.pump_mini()
        self.assertEqual((panel.shown, panel.rows), ([], []))

    def test_tray_and_hotkey_toggle_and_save(self):
        core, panel = self.core()
        core.handle_tray(("mini",))
        self.assertTrue(settings.load(core.settings_path)["mini_panel"])
        core.pump_mini()
        self.assertEqual(len(panel.rows), 2)  # shown, then one pump
        panel.actions.put(("toggle",))
        core.pump_mini()
        self.assertEqual(panel.shown, [True, False])
        self.assertFalse(settings.load(core.settings_path)["mini_panel"])

    def test_panel_actions_saved(self):
        core, panel = self.core()
        for action in (("opacity", 50), ("through", True), ("moved", -1500, 40), ("hide",)):
            panel.actions.put(action)
        core.pump_mini()
        s = settings.load(core.settings_path)
        self.assertEqual((s["mini_opacity"], s["mini_click_through"], s["mini_x"], s["mini_y"], s["mini_panel"]),
                         (50, True, -1500, 40, False))

    def test_click_through_from_the_tray(self):
        core, panel = self.core(mini_panel=True)
        core.handle_tray(("mini_through",))
        self.assertTrue(panel.through)
        core.handle_tray(("mini_through",))
        self.assertFalse(panel.through)
        self.assertFalse(settings.load(core.settings_path)["mini_click_through"])

    def test_tray_menu_state(self):
        core, panel = self.core(mini_panel=True)
        self.assertEqual(core.tray_state()["mini"], {"shown": True, "through": False, "hotkey": True})
        bare = make_core(self)
        self.assertIsNone(bare.tray_state()["mini"])  # no panel: no menu items (self-test)

    @WINDOWS_ONLY
    def test_hotkey_problem_told_once(self):
        core, panel = self.core()
        panel.actions.put(("hotkey_failed", "another program already uses it"))
        panel.actions.put(("hotkey_failed", "again"))
        core.pump_mini()
        notes = [n for n in core.tray.notes if n[0] == MINI_HOTKEY_TITLE]
        self.assertEqual(len(notes), 1)
        self.assertIn("Ctrl+Alt+M", notes[0][1])

    def test_window_hidden_panel_stays_quit_closes(self):
        ui = UI(hidden=False)
        core = make_core(self, ui, extra={"mini_panel": True})
        core.monitor = Monitor()
        panel = FakePanel()
        core.start_mini(panel)
        core.handle_tray(("toggle",))  # the main window hides: nothing for the panel
        self.assertEqual(panel.shown, [True])
        core.close()
        self.assertTrue(panel.stopped)


# ---- the real window
@WINDOWS_ONLY
class Window(unittest.TestCase):
    def panel(self, **kw):
        kw.setdefault("hotkey", None)
        p = minipanel.MiniPanel(**kw)
        self.assertTrue(p.start())
        self.addCleanup(p.stop)
        p.set_rows(minitext.build(47, 12, 52, 30, (1, 2), (3, 4), False, ("No model", "off"), LIMITS))
        return p

    def test_shown_on_top_without_the_focus(self):
        before = win32gui.GetForegroundWindow()
        p = self.panel()
        p.show(True)
        self.assertTrue(wait_for(lambda: win32gui.IsWindowVisible(p.hwnd) and p.paints))
        ex = win32gui.GetWindowLong(p.hwnd, win32con.GWL_EXSTYLE)
        for flag in (win32con.WS_EX_TOPMOST, win32con.WS_EX_TOOLWINDOW, minipanel.WS_EX_LAYERED,
                     minipanel.WS_EX_NOACTIVATE):
            self.assertTrue(ex & flag, hex(flag))
        self.assertEqual(win32gui.GetForegroundWindow(), before)
        left, top, right, bottom = win32gui.GetWindowRect(p.hwnd)
        self.assertEqual((right - left, bottom - top), (round(172 * p.scale), round(118 * p.scale)))
        p.show(False)
        self.assertTrue(wait_for(lambda: not win32gui.IsWindowVisible(p.hwnd)))

    def test_opacity_and_click_through(self):
        p = self.panel(opacity=70)
        self.assertEqual(win32gui.GetLayeredWindowAttributes(p.hwnd)[1], 70 * 255 // 100)
        p.set_opacity(50)
        self.assertTrue(wait_for(lambda: win32gui.GetLayeredWindowAttributes(p.hwnd)[1] == 127))
        p.set_through(True)
        self.assertTrue(wait_for(lambda: win32gui.GetWindowLong(p.hwnd, win32con.GWL_EXSTYLE)
                                 & minipanel.WS_EX_TRANSPARENT))
        p.set_through(False)
        self.assertTrue(wait_for(lambda: not win32gui.GetWindowLong(p.hwnd, win32con.GWL_EXSTYLE)
                                 & minipanel.WS_EX_TRANSPARENT))

    def test_position_kept_or_brought_back(self):
        x, y = minipanel.default_spot(172)
        p = self.panel(x=x - 300, y=y + 40)
        self.assertEqual(win32gui.GetWindowRect(p.hwnd)[:2], (x - 300, y + 40))
        lost = self.panel(x=-60000, y=-60000)  # a screen that is no longer there
        self.assertEqual(win32gui.GetWindowRect(lost.hwnd)[:2], minipanel.default_spot(round(172 * lost.scale)))

    def test_scaling_150(self):
        p = self.panel()
        # what WM_DPICHANGED does (Windows won't pass that one from another thread)
        win32gui.SendMessage(p.hwnd, minipanel.WM_RESCALE, 144 | (144 << 16), 0)
        left, top, right, bottom = win32gui.GetWindowRect(p.hwnd)
        self.assertEqual((right - left, bottom - top), (258, 177))
        self.assertEqual(p.scale, 1.5)

    def test_drag_end_and_hotkey_reported(self):
        p = self.panel()
        win32gui.SendMessage(p.hwnd, win32con.WM_EXITSIZEMOVE, 0, 0)
        left, top = win32gui.GetWindowRect(p.hwnd)[:2]
        self.assertEqual(p.actions.get(timeout=1), ("moved", left, top))
        win32gui.SendMessage(p.hwnd, win32con.WM_HOTKEY, 1, 0)
        self.assertEqual(p.actions.get(timeout=1), ("toggle",))

    def test_stop_ends_the_thread_and_frees_the_hotkey(self):
        p = self.panel(hotkey=RARE_KEY)
        p.show(True)
        hwnd = p.hwnd
        p.stop()
        self.assertFalse(p._thread.is_alive())
        self.assertFalse(win32gui.IsWindow(hwnd))
        again = self.panel(hotkey=RARE_KEY)  # the hotkey was let go
        self.assertTrue(again.hotkey_ok)

    def test_quit_through_the_core(self):
        core = make_core(self, extra={"mini_panel": True, "mini_hotkey": False})
        core.monitor = Monitor()
        core.start_mini()  # the real panel
        panel = core.mini
        self.assertTrue(wait_for(lambda: win32gui.IsWindowVisible(panel.hwnd)))
        core.close()
        self.assertFalse(panel._thread.is_alive())
        self.assertIsNone(core.mini)

    def test_rows_are_copied(self):
        p = self.panel()
        rows = [("CPU", [["47 °C", minitext.CPU]])]
        p.set_rows(rows)
        rows[0][1][0][0] = "changed"
        with p._lock:
            self.assertEqual(p._rows, [("CPU", [("47 °C", minitext.CPU)])])

    def test_hotkey_taken(self):
        first = self.panel(hotkey=RARE_KEY)
        self.assertTrue(first.hotkey_ok)
        second = self.panel(hotkey=RARE_KEY)
        self.assertFalse(second.hotkey_ok)
        action = second.actions.get(timeout=1)
        self.assertEqual(action, ("hotkey_failed", "another program already uses it"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
