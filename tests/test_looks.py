"""The looks: colour options and layouts (hub\\looks.py), who starts with which, and changing them in the window.

    python tests\\test_looks.py

The window is golden.py's: fake services and readings, hub\\ copied to a temporary folder, nothing real is read or
started. It opens off screen, on made-up screens.
"""
import ast
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.argv[1:], ARGS = [os.path.join(tempfile.gettempdir(), "not-written.txt")], sys.argv[1:]  # golden.py wants an output
import golden  # noqa: E402
sys.argv[1:] = ARGS

from hub import dialogs, looks, settings, theme, winstyle  # noqa: E402
from hub.app import SETTINGS, HubApp  # noqa: E402
from hub.system import LINUX  # noqa: E402

BIG = (-9000, 0, -5000, 3000)  # room for every layout
FULL_HD = (-9000, 0, -7080, 1032)  # 1920 x 1080 with a taskbar
LAPTOP = (-9000, 0, -7634, 728)  # 1366 x 768
STATUS = ("GOOD", "WARNING", "SERIOUS", "CRITICAL")
TABS = ("LIBRARY", "HARDWARE", "GPU", "TRAFFIC", "AGENTS", "HISTORY")
SURFACES = ("PAGE", "HEADER", "SURFACE", "SURFACE_2", "TIP")
LINES = ("VIOLET", "LILAC", "PINK", "SKY", "TEAL", "AMBER", "SAND", "LIME", "CORAL", "CHALK", "SPEED")


def tearDownModule():
    shutil.rmtree(golden.WORK, ignore_errors=True)


def oklab(color):
    r, g, b = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4
               for v in (int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))]
    long, medium, short = ((x * r + y * g + z * b) ** (1 / 3) for x, y, z in (
        (.4122214708, .5363325363, .0514459929), (.2119034982, .6806995451, .1073969566), (.0883024619, .2817188376, .6299787005)))
    return (.2104542553 * long + .7936177850 * medium - .0040720468 * short,
            1.9779984951 * long - 2.4285922050 * medium + .4505937099 * short,
            .0259040371 * long + .7827717662 * medium - .8086757660 * short)


def apart(a, b):
    return 100 * sum((x - y) ** 2 for x, y in zip(oklab(a), oklab(b))) ** .5


class Values(unittest.TestCase):
    def tearDown(self):
        theme.use(looks.DEFAULT_COLOR, looks.DEFAULT_LAYOUT)

    def test_twenty_options_of_39_values(self):
        self.assertEqual((len(looks.COLORS), len(looks.LAYOUTS), len(looks.NAMES)), (20, 5, 39))
        self.assertEqual(len(set(looks.NAMES)), 39)
        for name, values in looks.COLORS.items():
            with self.subTest(name):
                self.assertEqual(set(values), set(looks.NAMES))
                for value in values.values():
                    self.assertRegex(value, r"^#[0-9a-f]{6}$")
        with open(os.path.join(PROJECT, "hub", "looks.py"), encoding="utf-8") as f:  # a dict hides a name given twice
            names = re.findall(r'^    "(\w+)": _c\(', f.read(), re.M)
        self.assertEqual(names, list(looks.COLORS))
        self.assertLess(looks.LIGHT, set(looks.COLORS))
        self.assertIn(looks.NEW_COLOR, looks.COLORS)
        self.assertIn(looks.NEW_LAYOUT, looks.LAYOUTS)
        self.assertEqual(looks.COLORS["Imperial"]["MODELS"], "#8000ff")

    def test_contrast(self):
        for name, c in looks.COLORS.items():
            theme.use(name)
            with self.subTest(name):
                for surface in SURFACES:
                    self.assertGreaterEqual(theme.contrast(c["INK"], c[surface]), 7, surface)
                    for text in ("INK_2", "INK_3"):
                        self.assertGreaterEqual(theme.contrast(c[text], c[surface]), 4.5, (text, surface))
                for status in STATUS:
                    for surface in ("SURFACE", "SURFACE_2"):
                        least = 4.3 if (name, status) == ("Classic", "CRITICAL") else 4.5  # Classic stays as it was
                        self.assertGreaterEqual(theme.contrast(c[status], c[surface]), least, (status, surface))
                for line in LINES:
                    self.assertGreaterEqual(theme.contrast(c[line], c["HEADER"]), 3, line)
                for fill in ("MODELS", *TABS):
                    self.assertGreaterEqual(theme.contrast(theme.on(c[fill]), c[fill]), 4.2, fill)

    def test_a_status_colour_is_never_taken_for_a_tab(self):
        for name, c in looks.COLORS.items():
            for status in STATUS:
                with self.subTest(name, status=status):
                    self.assertGreaterEqual(apart(c[status], c["MODELS"]), 10)
                    for tab in TABS:
                        if (name, status, tab) != ("Classic", "SERIOUS", "GPU"):  # as it was
                            self.assertGreaterEqual(apart(c[status], c[tab]), 8.6, tab)

    def test_light_and_dark(self):
        for name, c in looks.COLORS.items():
            self.assertEqual(theme.contrast("#ffffff", c["PAGE"]) < theme.contrast("#000000", c["PAGE"]), name in looks.LIGHT, name)

    def test_mini_panel(self):
        from hub import minitext
        classic = looks.mini("Classic")
        self.assertEqual(classic["INK"], minitext.INK)
        self.assertEqual(classic["HOT"], minitext.HOT)
        for name in looks.COLORS:
            self.assertEqual(set(looks.mini(name)), set(classic))

    def test_layouts(self):
        for name, layout in looks.LAYOUTS.items():
            self.assertTrue(all(least <= size for least, size in zip(layout.least, layout.size)), name)


class Source(unittest.TestCase):
    """Every screen is built once: no colour of its own in one, and nothing copied from the theme before it is built."""

    def files(self):
        for folder, _, names in os.walk(os.path.join(PROJECT, "hub")):
            for name in names:
                if name.endswith(".py"):
                    path = os.path.join(folder, name)
                    with open(path, encoding="utf-8") as f:
                        yield os.path.relpath(path, PROJECT), f.read()

    def test_no_stray_colours(self):
        for path, text in self.files():
            if os.path.basename(path) not in ("looks.py", "theme.py"):
                self.assertEqual(re.findall(r"""["']#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})["']""", text), [], path)

    def test_no_early_copies(self):
        """theme.X outside a function, or as a default argument, would keep the first look's value. Fonts don't change."""
        def early(node, inside=False):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                for part in [*node.args.defaults, *filter(None, node.args.kw_defaults)]:
                    yield from early(part)
                for part in node.body if isinstance(node.body, list) else [node.body]:
                    yield from early(part, True)
                return
            if not inside and isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "theme" \
                    and not node.attr.startswith("FONT"):
                yield node.lineno, node.attr
            for child in ast.iter_child_nodes(node):
                yield from early(child, inside)

        for path, text in self.files():
            self.assertEqual(list(early(ast.parse(text))), [], path)
            self.assertNotRegex(text, r"from \.+theme import", path)

    def test_no_names_of_looks_in_the_screens(self):
        """A screen asks what a layout is like (theme.layout.stack), not which one it is."""
        for path, text in self.files():
            if "views" in path:
                self.assertNotRegex(text, r"layout_name\s*[!=]=|COLOR\s*[!=]=", path)


class Beginning(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=golden.WORK)

    def test_somebody_new(self):
        rooms = [winstyle.room(FULL_HD)]
        self.assertEqual(looks.for_new_people(rooms), {"layout": "Cockpit", "color": "Imperial"})
        self.assertEqual(looks.for_new_people([winstyle.room(LAPTOP)]), {"layout": "Classic", "color": "Imperial"})
        self.assertEqual(looks.for_new_people([winstyle.room(LAPTOP)] + rooms)["layout"], "Cockpit")  # a second screen

    def test_who_is_new(self):
        self.assertTrue(settings.new_person(self.dir))
        self.assertTrue(settings.new_person(os.path.join(self.dir, "not there yet")))
        with open(os.path.join(self.dir, "somebody else's.txt"), "w"):
            pass
        self.assertTrue(settings.new_person(self.dir))
        for name in ("logs", "chat-profile", "profiles.json", "hub-settings.json"):
            folder = tempfile.mkdtemp(dir=self.dir)
            os.mkdir(os.path.join(folder, name))
            self.assertFalse(settings.new_person(folder), name)

    def test_anyone_before_stays_classic(self):
        path = os.path.join(self.dir, "hub-settings.json")
        classic = ("Classic", "Classic")
        self.assertEqual(self.look(path), classic)  # never saved a setting
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"gpu_alert_temp_c": 80}, f)
        self.assertEqual(self.look(path), classic)
        self.assertEqual(settings.load(path)["gpu_alert_temp_c"], 80)

    def test_a_name_that_does_not_exist(self):
        path = os.path.join(self.dir, "hub-settings.json")
        for bad in ("Neon", "", 5, None, ["Tower"], {"a": 1}):
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"layout": bad, "color": bad, "gpu_alert_temp_c": 80}, f)
            self.assertEqual(self.look(path), ("Classic", "Classic"), bad)
            self.assertEqual(settings.load(path)["gpu_alert_temp_c"], 80)

    @staticmethod
    def look(path):
        found = settings.load(path)
        return found["layout"], found["color"]


class Window(unittest.TestCase):
    def open(self, areas=(BIG,), folder=None, **saved):
        folder = folder or tempfile.mkdtemp(dir=golden.WORK)
        self.path = os.path.join(folder, "hub-settings.json")
        if saved:
            settings.save(saved, self.path)
        golden.MODELS_CASE[0] = "full"
        golden.fake_models()
        self.made = golden.services("full", folder)
        patch = mock.patch.object(HubApp, "work_areas", staticmethod(lambda window=None: list(areas)))
        patch.start()
        self.addCleanup(patch.stop)
        app = HubApp(**golden.core_options(self.made, folder))
        self.errors = []
        app.report_callback_exception = lambda kind, e, trace: self.errors.append(f"{kind.__name__}: {e}")
        golden.fix_usage(app.core, "full")
        while app.core.found is None:
            app.update()
        self.made["fill"]()
        golden.settle(app)
        self.addCleanup(self.close, app)
        return app

    def close(self, app):
        try:
            app.destroy()
        except golden.tk.TclError:
            pass  # closed by the test
        for part, name in (("monitor", "csv"), ("gpu", "csv"), ("hardware", "csv"), ("hardware", "sensor_csv")):
            log = getattr(self.made[part], name)  # golden's fakes leave them open, and then their folder can't be deleted
            if log.file:
                log.file.close()
                log.file = None
        theme.use(looks.DEFAULT_COLOR, looks.DEFAULT_LAYOUT)
        self.assertEqual(self.errors, [])

    def saved(self):
        found = settings.load(self.path)
        return found["layout"], found["color"]

    def outside(self, app, widget, hidden=()):
        """Buttons and entries that don't fit in the window."""
        for child in widget.winfo_children():
            if isinstance(child, golden.tk.Toplevel) or not child.winfo_viewable():
                continue
            if child.winfo_class() in ("TButton", "TEntry"):
                right = child.winfo_rootx() - app.winfo_rootx() + child.winfo_width()
                below = child.winfo_rooty() - app.winfo_rooty() + child.winfo_height()
                if right > app.winfo_width() or below > app.winfo_height() or child.winfo_width() + 1 < child.winfo_reqwidth() \
                        or child.winfo_height() + 1 < child.winfo_reqheight():
                    yield str(child.cget("text") if child.winfo_class() == "TButton" else "entry")
            yield from self.outside(app, child)

    def test_every_layout_opens_every_page(self):
        app = self.open(color="Imperial", layout="Classic")
        for layout in looks.LAYOUTS:
            app.set_look(layout=layout)
            self.assertEqual(theme.layout_name, layout)
            app.geometry("{}x{}".format(*theme.layout.least))
            subs = app.tabs["Hardware"][1][0].subs
            for tab, sub in [(name, None) for name in app.tabs] + [("Hardware", name) for name in subs]:
                with self.subTest(layout, tab=tab, sub=sub):
                    golden.show(app, tab, sub)
                    self.assertEqual(list(self.outside(app, app)), [])
                    self.assertEqual(self.errors, [])

    def test_every_colour(self):
        app = self.open()
        golden.show(app, SETTINGS)
        for color in looks.COLORS:
            self.assertIsNone(app.set_look(color=color))
            golden.settle(app)
            self.assertEqual(theme.COLOR, color)
            self.assertEqual(str(app.cget("bg")), looks.COLORS[color]["PAGE"])
            self.assertEqual(self.saved(), ("Classic", color))

    def test_a_switch_keeps_what_was_going_on(self):
        app = self.open()
        hardware = app.tabs["Hardware"][1][0]
        golden.show(app, "Hardware", "Drives")
        hardware.subs["Drives"].set_window(900)
        app.tabs["Models"][1][0].select("deepsk01")
        golden.show(app, SETTINGS)
        pane = app.tabs[SETTINGS][1][0]
        pane.vars["gpu_alert_temp_c"].set("77")
        services = [getattr(app, n) for n in ("store", "runner", "monitor", "usage", "gpu", "traffic", "agents", "hardware")]
        state, profile = app.runner.state, app.runner.profile
        golden.taken()
        app.set_look("Capri", "Sidebar")
        golden.settle(app)
        self.assertEqual((app.tab, app.last_tab), (SETTINGS, "Hardware"))
        self.assertEqual(app.tabs[SETTINGS][1][0].vars["gpu_alert_temp_c"].get(), "77")
        hardware = app.tabs["Hardware"][1][0]
        self.assertEqual(hardware.subs["Drives"].window, 900)
        self.assertEqual(app.tabs["Models"][1][0].selected_id, "deepsk01")
        app.toggle_settings()
        golden.settle(app)
        self.assertEqual(app.tab, "Hardware")
        self.assertTrue(hardware.subs["Drives"].winfo_viewable())
        for before, name in zip(services, ("store", "runner", "monitor", "usage", "gpu", "traffic", "agents", "hardware")):
            self.assertIs(getattr(app, name), before)
        self.assertEqual((app.runner.state, app.runner.profile), (state, profile))
        self.assertEqual([c for c in golden.taken() if "stop" in str(c) or "start" in str(c)], [])
        self.assertEqual(self.saved(), ("Sidebar", "Capri"))
        self.assertEqual(settings.load(self.path)["gpu_alert_temp_c"], settings.DEFAULTS["gpu_alert_temp_c"])  # typed, not saved

    def test_nothing_is_left_behind(self):
        app = self.open()
        golden.show(app, "Hardware", "Graphics")
        app.set_look(layout="Tower")
        golden.settle(app)
        timers, tips = len(app.tk.call("after", "info")), len(app.winfo_children())
        for layout in ("Cockpit", "Workbench", "Sidebar", "Classic", "Tower"):
            app.set_look(layout=layout)
            golden.settle(app)
        self.assertLessEqual(len(app.tk.call("after", "info")), timers + 2)
        self.assertEqual(len(app.winfo_children()), tips)

    def test_the_choice_is_remembered(self):
        folder = tempfile.mkdtemp(dir=golden.WORK)
        app = self.open(folder=folder)
        app.set_look("Garnet", "Workbench")
        self.close(app)
        app = self.open(folder=folder)
        self.assertEqual((theme.layout_name, theme.COLOR), ("Workbench", "Garnet"))
        self.assertEqual(app.look.nav, "beside")

    def test_a_layout_that_does_not_fit(self):
        app = self.open(areas=[FULL_HD], layout="Cockpit", color="Imperial")
        golden.show(app, SETTINGS)
        said = app.set_look(layout="Tower")
        self.assertIn("800 x 1080", said)
        self.assertIn("Nothing was changed", said)
        self.assertEqual((theme.layout_name, self.saved()), ("Cockpit", ("Cockpit", "Imperial")))
        pane = app.tabs[SETTINGS][1][0]
        pane.look(layout="Tower")  # as a click does it
        golden.settle(app)
        self.assertEqual(app.tabs[SETTINGS][1][0].look_text.cget("text"), said)

    def test_a_saved_layout_that_no_longer_fits(self):
        app = self.open(areas=[LAPTOP], layout="Cockpit", color="Imperial")
        self.assertEqual((theme.layout_name, theme.COLOR), ("Classic", "Imperial"))
        self.assertIn("Cockpit", app.look_note)
        self.assertEqual(self.saved()[0], "Cockpit")  # back on a big screen it is Cockpit again
        app.set_look(color="Capri")
        self.assertEqual(self.saved(), ("Cockpit", "Capri"))
        app.set_look(layout="Classic")  # the choice made by hand
        self.assertEqual((self.saved()[0], app.look_note), ("Classic", ""))

    def test_not_while_a_dialog_is_open(self):
        app = self.open()
        with mock.patch.object(dialogs, "current", lambda: app):
            self.assertIn("open question", app.set_look(layout="Tower"))
        self.assertEqual((theme.layout_name, self.saved()), ("Classic", ("Classic", "Classic")))

    def test_window_size(self):
        app = self.open()
        app.maxsize(4000, 4000)  # else Tk keeps it within this PC's real desktop, and Tower is higher than 1080
        app.geometry("1200x900")
        golden.settle(app)
        app.set_look(color="Imperial")
        golden.settle(app)
        self.assertEqual((app.winfo_width(), app.winfo_height()), (1200, 900))  # the user's own
        app.set_look(layout="Tower")
        golden.settle(app)
        self.assertEqual(app.minsize(), looks.LAYOUTS["Tower"].least)
        self.assertEqual((app.winfo_width(), app.winfo_height()), looks.LAYOUTS["Tower"].size)

    def test_it_stays_on_the_screen(self):
        # a window manager on Linux may keep windows off places that aren't there
        area = (0, 0, 1920, 1032) if LINUX else FULL_HD
        app = self.open(areas=[area])
        app.geometry(f"+{area[0] + 1500}+600")
        golden.settle(app)
        app.set_look(layout="Workbench")
        golden.settle(app)
        self.assertLessEqual(app.winfo_x() + app.winfo_width(), area[2] + (2 if LINUX else 0))  # its border there
        self.assertLessEqual(app.winfo_y() + app.winfo_height(), area[3])
        self.assertGreaterEqual(app.winfo_x(), area[0])

    def test_a_choice_that_cannot_be_saved(self):
        app = self.open()
        golden.show(app, SETTINGS)
        with mock.patch.object(app.core, "save_settings", side_effect=PermissionError()):
            self.assertIsNone(app.set_look(color="Rosa"))
        self.assertEqual(theme.COLOR, "Rosa")
        self.assertIn("couldn't be saved", app.tabs[SETTINGS][1][0].look_text.cget("text"))

    def test_the_model_list_beside_every_tab(self):
        app = self.open(layout="Workbench")
        profiles = app.tabs["Models"][1][0]
        for tab in ("Library", "Hardware", "History", SETTINGS):
            golden.show(app, tab)
            self.assertTrue(profiles.winfo_viewable(), tab)
        app.show_place(("Hardware", "Graphics"))
        self.assertEqual(app.tab, "Hardware")

    def test_the_mini_panel_follows(self):
        app = self.open()
        app.core.mini = mock.Mock()
        app.set_look(color="Imperial")
        app.core.mini.set_colors.assert_called_once_with("Imperial")
        app.set_look(layout="Tower")
        app.core.mini.set_colors.assert_called_once()
        app.core.mini = None

    def test_wrapping_text_settles(self):
        """Text asking for its full width and then wrapping made the panes swap a pixel for ever (update() never came back)."""
        app = self.open()
        for width in range(1040, 1061):
            app.geometry(f"{width}x700")
            app.update()
        tile = app.tabs["Models"][1][1].tiles["shared"]
        self.assertEqual(int(tile.sub.cget("width")), 1)


if __name__ == "__main__":
    unittest.main()
