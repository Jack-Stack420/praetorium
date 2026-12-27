"""Every layout and page on computers of different kinds: with an NVIDIA card, without graphics, a laptop whose graphics
can't be read, and graphics built into the processor. Fakes only (golden.py's).

    python tests\\test_machine.py
"""
import re
import unittest

import test_looks
from test_looks import SETTINGS, golden, looks, theme

from hub import specs, tabtext  # noqa: E402
from hub.machine import NONE, UNSUPPORTED, Graphics, Machine, unsupported, windows_graphics  # noqa: E402
from hub.views import history as history_view  # noqa: E402

NO_GPU = Machine(False, Graphics(NONE))
INTEL_LAPTOP = Machine(True, unsupported([("Intel", "Intel Demo Graphics")]))
BUILTIN = Machine(True, Graphics(name="AMD Demo Graphics", maker="AMD", builtin=True, absent=("reasons", "limit", "fan", "mem"),
                                 memory_mb=(2048, 12288)))
AMD_CARD = Machine(False, Graphics(name="AMD Demo RX", maker="AMD", absent=("reasons", "limit"), memory_mb=(16384, 16000)))
AMD_LITTLE = Machine(False, Graphics(name="AMD Demo HD", maker="AMD", absent=("reasons", "limit", "temp", "power", "fan", "slow_temp"),
                                     memory_mb=(2048, 16000)))
tearDownModule = test_looks.tearDownModule
GPU_WORDS = re.compile(r"\bGPU\b|VRAM|Graphics|NVIDIA", re.I)


def words(widget):
    """Everything a page says: texts, column names, and what is drawn."""
    for child in widget.winfo_children():
        if isinstance(child, golden.tk.Toplevel) or not child.winfo_viewable():
            continue
        kind = child.winfo_class()
        if "text" in child.keys():
            yield str(child.cget("text"))
        if kind == "Treeview":
            shown = child.cget("displaycolumns")
            columns = child.cget("columns") if "#all" in map(str, shown) else shown
            yield from (child.heading(c, "text") for c in columns)
        if isinstance(child, golden.tk.Canvas):
            yield from (child.itemcget(i, "text") for i in child.find_all() if child.type(i) == "text")
        yield from words(child)


class Pages(test_looks.Window):
    def on(self, machine):
        real = golden.core_options
        self.addCleanup(setattr, golden, "core_options", real)
        golden.core_options = lambda made, folder: real(made, folder) | {"machine": machine}
        return self.open(color="Imperial", layout="Classic")

    def pages(self, app, check):
        """Every page in every layout, at the smallest size: nothing may stick out."""
        for layout in looks.LAYOUTS:
            app.set_look(layout=layout)
            app.geometry("{}x{}".format(*theme.layout.least))
            subs = app.tabs["Hardware"][1][0].subs
            for tab, sub in [(name, None) for name in app.tabs if name != "Hardware"] + [("Hardware", name) for name in subs]:
                with self.subTest(layout, tab=tab, sub=sub):
                    golden.show(app, tab, sub)
                    self.assertEqual(list(self.outside(app, app)), [])
                    self.assertEqual(self.errors, [])
                    check(tab, sub, list(words(app)))

    def without(self, machine):
        app = self.on(machine)

        def check(tab, sub, said):
            self.assertNotIn("Graphics", app.tabs["Hardware"][1][0].subs)
            # Specs says why; a profile may ask for a GPU; days from before, with a card, still show it
            if sub != "Specs" and tab not in ("Models", "Library", "History"):
                self.assertEqual([w for w in said if GPU_WORDS.search(w)], [])

        self.pages(app, check)
        return app

    def test_no_graphics(self):
        self.without(NO_GPU)

    def test_a_laptop_with_graphics_nothing_can_read(self):
        app = self.without(INTEL_LAPTOP)
        golden.show(app, "Hardware", "Specs")
        said = "\n".join(words(app))
        self.assertIn("Intel Demo Graphics", said)
        self.assertIn("aren't supported", said)

    def test_built_into_the_processor(self):
        app = self.on(BUILTIN)

        def check(tab, sub, said):
            if tab == "Models":
                self.assertIn("GPU memory", said)
                self.assertNotIn("GPU VRAM", said)

        self.pages(app, check)

    def test_an_amd_card(self):
        app = self.on(AMD_CARD)

        def check(tab, sub, said):
            if tab == "Models":
                self.assertIn("GPU VRAM", said)
            if sub == "Graphics":
                self.assertFalse([w for w in said if "NVIDIA" in w or "Why slower" in w])

        self.pages(app, check)
        golden.show(app, "Hardware", "Graphics")
        self.assertEqual(len(app.tabs["Hardware"][1][0].subs["Graphics"].charts), 4)

    def test_a_card_that_tells_little_has_no_empty_places(self):
        app = self.on(AMD_LITTLE)
        self.pages(app, lambda tab, sub, said: None)
        golden.show(app, "Hardware", "Graphics")
        pane = app.tabs["Hardware"][1][0].subs["Graphics"]
        self.assertEqual((list(pane.tiles), list(pane.charts)), (["gfx", "mem", "util"], ["Clocks (MHz)", "Load"]))
        self.assertEqual(list(app.core.tray_temps()), ["cpu"])
        golden.show(app, SETTINGS)
        self.assertNotIn("gpu_alert_temp_c", app.tabs[SETTINGS][1][0].vars)

    def test_models_page_without_graphics(self):
        app = self.on(NO_GPU)
        for layout in looks.LAYOUTS:
            app.set_look(layout=layout)
            golden.show(app, "Models")
            pane = app.tabs["Models"][1][1]
            self.assertEqual(list(pane.tiles), ["ram", "model"])
            self.assertFalse(pane.vram_bar.winfo_ismapped() or pane.c_gpu.winfo_ismapped())
            self.assertEqual([str(c) for c in pane.procs.cget("displaycolumns")], ["name", "pid", "ram"])

    def test_settings_keep_what_is_not_shown(self):
        app = self.on(NO_GPU)
        golden.show(app, SETTINGS)
        pane = app.tabs[SETTINGS][1][0]
        self.assertNotIn("gpu_alert_temp_c", pane.vars)
        before = app.core.settings["gpu_alert_temp_c"]
        pane.save()
        self.assertEqual(app.core.settings["gpu_alert_temp_c"], before)


for name in [n for n in dir(test_looks.Window) if n.startswith("test_")]:  # those run in test_looks.py
    setattr(Pages, name, None)


class Windows(unittest.TestCase):
    """What Windows lists, made up."""

    def test_nvidia_is_as_before(self):
        found = windows_graphics(lambda: self.fail("not asked"), nvml=__file__, running=list)
        self.assertEqual(found, Graphics(maker="NVIDIA"))
        self.assertEqual((found.live, found.absent, found.memory_name, found.reader), (True, (), "GPU VRAM", None))

    def test_the_others(self):
        self.assertEqual(windows_graphics(lambda: [], nvml="none", running=list).state, NONE)
        amd = windows_graphics(lambda: [("AMD", "AMD Demo"), ("Intel", "Intel Demo")], nvml="none", running=list)
        self.assertEqual((amd.state, amd.name, amd.others), (UNSUPPORTED, "AMD Demo", ["Intel Demo"]))
        self.assertTrue(windows_graphics(lambda: [("NVIDIA", "Demo")], nvml="none", running=list).live)  # the page says what is wrong


class Texts(unittest.TestCase):
    def test_specs(self):
        def graphics(machine):
            return dict(specs.sections({}, {}, [], {}, None, machine))["Graphics"]
        self.assertEqual(graphics(NO_GPU), ["No graphics chip found."])
        self.assertEqual(graphics(INTEL_LAPTOP)[0], "Intel Demo Graphics")
        self.assertNotIn("Computer", dict(specs.sections({}, {}, [], {}, None, Machine())))  # a desktop as before
        self.assertIn("Computer", dict(specs.sections({}, {}, [], {}, None, INTEL_LAPTOP)))

    def test_history_shows_a_gpu_only_where_there_is_or_was_one(self):
        hardware = {"gpu_pct": None, "temps": {}, "vram_used_mb": None}
        self.assertFalse(history_view.shows_gpu({"hardware": hardware}, False))
        self.assertTrue(history_view.shows_gpu({"hardware": hardware}, True))
        self.assertTrue(history_view.shows_gpu({"hardware": hardware | {"temps": {"gpu_c": 60}}}, False))

    def test_settings_groups(self):
        names = [g[0] for g in tabtext.groups(NO_GPU)]
        self.assertNotIn("GPU alert", names)
        self.assertEqual(tabtext.groups(Machine()), tabtext.GROUPS)


if __name__ == "__main__":
    unittest.main()
