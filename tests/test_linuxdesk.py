"""What belongs to the Linux desktop: tray icon, notifications, trash, start at login, mini panel and its key, drive health,
Ollama's journal. Linux only.

    python3 tests/test_linuxdesk.py

It starts a D-Bus of its own with a stand-in top bar and notification service, keeps GNOME's settings in memory, and has its
own home folder: nothing reaches the real desktop, its settings or its trash. The mini panel's window is real, on DISPLAY.
"""
import configparser
import ctypes
import os
import queue
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import types
import unittest
from unittest import mock

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT)

from hub.system import LINUX  # noqa: E402

if not LINUX:
    print("Not run on Windows: the Linux desktop.")
    sys.exit()

HOME = tempfile.mkdtemp(prefix="hub-linuxdesk-")
# before GLib is loaded, which looks at them once
os.environ.update(HOME=HOME, XDG_DATA_HOME=f"{HOME}/data", XDG_CONFIG_HOME=f"{HOME}/config", GSETTINGS_BACKEND="memory",
                  GIO_USE_VFS="local", XDG_CURRENT_DESKTOP="KDE")
os.environ.pop("DBUS_SESSION_BUS_ADDRESS", None)

from gi.repository import Gio, GLib  # noqa: E402

from hub import autostart, gnomekeys, hwmon, installed, hwtext, journal, linuxmini, linuxtray, minitext, single, theme, trash, udisks  # noqa: E402
from hub.drivehealth import DriveHealth  # noqa: E402
from hub.traffic import TrafficMonitor  # noqa: E402

BUS = Gio.TestDBus.new(Gio.TestDBusFlags.NONE)


def setUpModule():
    display = os.environ.get("DISPLAY")
    BUS.up()
    if display:  # it takes that away
        os.environ["DISPLAY"] = display


def tearDownModule():
    BUS.stop()
    shutil.rmtree(HOME, ignore_errors=True)


def wait_for(check, secs=5.0):
    end = time.time() + secs
    while time.time() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


WATCHER_XML = f"""<node><interface name="{linuxtray.WATCHER}">
<method name="RegisterStatusNotifierItem"><arg name="service" type="s" direction="in"/></method></interface></node>"""
NOTES_XML = f"""<node><interface name="{linuxtray.NOTES}">
<method name="GetCapabilities"><arg name="c" type="as" direction="out"/></method>
<method name="Notify"><arg type="s" direction="in"/><arg type="u" direction="in"/><arg type="s" direction="in"/>
<arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="as" direction="in"/><arg type="a{{sv}}" direction="in"/>
<arg type="i" direction="in"/><arg type="u" direction="out"/></method></interface></node>"""


class Desktop:
    """The top bar's side (StatusNotifierWatcher) and the notification service, on a thread and a connection of their own."""

    def __init__(self, bar=True, notes=True, can=("body", "actions", "body-markup")):
        self.can = list(can)
        self.items, self.notes, self.signals = [], [], []  # (sender, path); Notify's values; (path, name)
        self.context = GLib.MainContext()
        self.loop = GLib.MainLoop.new(self.context, False)
        self.names = {}
        up = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(bar, notes, up), daemon=True)
        self.thread.start()
        up.wait(5)

    def _run(self, bar, notes, up):
        self.context.push_thread_default()
        flags = Gio.DBusConnectionFlags
        self.bus = Gio.DBusConnection.new_for_address_sync(
            BUS.get_bus_address(), flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None)
        for xml, path in ((WATCHER_XML, linuxtray.WATCHER_PATH), (NOTES_XML, linuxtray.NOTES_PATH)):
            self.bus.register_object(path, Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0], self._call, None, None)
        self.bus.signal_subscribe(None, linuxtray.ITEM, None, None, None, Gio.DBusSignalFlags.NONE,
                                  lambda bus, sender, path, interface, name, values: self.signals.append((path, name)))
        self.bus.signal_subscribe(None, linuxtray.MENU, None, None, None, Gio.DBusSignalFlags.NONE,
                                  lambda bus, sender, path, interface, name, values: self.signals.append((path, name)))
        if notes:
            self.own(linuxtray.NOTES)
        if bar:
            self.own(linuxtray.WATCHER)
        up.set()
        self.loop.run()
        self.bus.close_sync(None)
        self.context.pop_thread_default()

    def _call(self, bus, sender, path, interface, name, values, call):
        if name == "RegisterStatusNotifierItem":
            self.items.append((sender, values.unpack()[0]))
            call.return_value(None)
        elif name == "GetCapabilities":
            call.return_value(GLib.Variant("(as)", (self.can,)))
        else:
            self.notes.append(values.unpack())
            call.return_value(GLib.Variant("(u)", (len(self.notes),)))

    def _bus_call(self, method, values):
        return self.bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", method, values, None,
                                  Gio.DBusCallFlags.NONE, 3000, None)

    def own(self, name):
        self._bus_call("RequestName", GLib.Variant("(su)", (name, 4)))

    def disown(self, name):
        self._bus_call("ReleaseName", GLib.Variant("(s)", (name,)))

    def ask(self, item, interface, method, values=None):
        """As the desktop asks the icon at (sender, path)."""
        return self.bus.call_sync(item[0], item[1], interface, method, values, None, Gio.DBusCallFlags.NONE, 3000, None).unpack()

    def value(self, item, name, interface=linuxtray.ITEM):
        return self.ask(item, "org.freedesktop.DBus.Properties", "Get", GLib.Variant("(ss)", (interface, name)))[0]

    def menu(self, item):
        """{label: (number, properties, [labels inside])} of the whole menu."""
        out = {}

        def walk(node):
            number, values, inside = node
            names = [walk(n) for n in inside]
            label = values.get("label", "-")
            out[label] = number, values, names
            return label

        walk(self.ask((item[0], self.value(item, "Menu")), linuxtray.MENU, "GetLayout", GLib.Variant("(iias)", (0, -1, [])))[1])
        return out

    def click(self, item, number, what="clicked"):
        self.ask((item[0], linuxtray.MENU_PATH), linuxtray.MENU, "Event",
                 GLib.Variant("(isvu)", (number, what, GLib.Variant("i", 0), 0)))

    def tell(self, name, *values):
        self.bus.emit_signal(None, linuxtray.NOTES_PATH, linuxtray.NOTES, name, GLib.Variant("(us)" if name == "ActionInvoked" else "(uu)", values))

    def close(self):
        source = GLib.idle_source_new()
        source.set_callback(lambda *_: self.loop.quit())
        source.attach(self.context)
        self.thread.join(5)


STATE = {"status": "Nothing running", "running": False, "can_stop": False, "can_chat": False, "mini": None,
         "profiles": [("a", "Demo_Q4_K_M", True, False), ("b", "Other", False, True)]}


class OnBus(unittest.TestCase):
    def desktop(self, **kw):
        found = Desktop(**kw)
        self.addCleanup(found.close)
        return found

    def tray(self, **kw):
        tray = linuxtray.Tray(**kw)
        self.addCleanup(tray.stop)
        return tray

    def action(self, tray):
        return tray.actions.get(timeout=5)


class Icon(OnBus):
    def test_it_is_there_with_its_menu(self):
        desk, tray = self.desktop(), self.tray()
        self.assertTrue(tray.start() and tray.alive)
        item, = desk.items
        self.assertEqual((desk.value(item, "Id"), desk.value(item, "Status"), desk.value(item, "ItemIsMenu")), ("praetorium", "Active", False))
        for wide, high, data in desk.value(item, "IconPixmap"):
            self.assertEqual(len(data), wide * high * 4)
            self.assertTrue(any(data))
        tray.set_state(STATE)
        menu = desk.menu(item)
        self.assertEqual(menu["Start"][2], ["Demo__Q4__K__M", "Other"])
        self.assertFalse(menu["Other"][1]["enabled"])
        self.assertEqual((menu["Other"][1]["toggle-state"], menu["Demo__Q4__K__M"][1]["toggle-state"]), (1, 0))
        self.assertNotIn("Mini panel", menu)

    def test_clicks(self):
        desk, tray = self.desktop(), self.tray()
        tray.start()
        tray.set_state({**STATE, "mini": {"shown": True, "through": False, "hotkey": "Ctrl+Alt+M"}})
        item, = desk.items
        menu = desk.menu(item)
        for label, action in (("Open Praetorium", ("open",)), ("Demo__Q4__K__M", ("start", "a")), ("Mini panel (Ctrl+Alt+M)", ("mini",)),
                              ("Mini panel click-through", ("mini_through",)), ("Quit", ("quit",))):
            desk.click(item, menu[label][0])
            self.assertEqual(self.action(tray), action)
        for label in ("Other", "Stop", "Nothing running"):  # greyed out
            desk.click(item, menu[label][0])
        desk.click(item, menu["Quit"][0], "hovered")
        desk.ask(item, linuxtray.ITEM, "Activate", GLib.Variant("(ii)", (0, 0)))
        self.assertEqual(self.action(tray), ("toggle",))
        self.assertTrue(tray.actions.empty())

    def test_changes_are_told_once(self):
        desk, tray = self.desktop(), self.tray()
        tray.start()
        tray.set_state(STATE)
        self.assertTrue(wait_for(lambda: (linuxtray.MENU_PATH, "LayoutUpdated") in desk.signals))
        desk.signals.clear()
        tray.set_state(dict(STATE))
        tray.set_state({**STATE, "status": "Demo · running", "running": True})
        self.assertTrue(wait_for(lambda: len(desk.signals) >= 3))
        self.assertEqual(sorted(name for _, name in desk.signals), ["LayoutUpdated", "NewIcon", "NewToolTip"])
        self.assertIn("Demo · running", desk.value(desk.items[0], "Title"))

    def test_numbers_stay_with_their_entries(self):
        """A menu that is open while it changes: a click must not hit another entry."""
        desk, tray = self.desktop(), self.tray()
        tray.start()
        tray.set_state(STATE)
        before = desk.menu(desk.items[0])
        tray.set_state({**STATE, "profiles": [("c", "New", True, False), *STATE["profiles"]]})
        after = desk.menu(desk.items[0])
        for label in ("Other", "Demo__Q4__K__M", "Quit", "Stop"):
            self.assertEqual(before[label][0], after[label][0], label)

    def test_temperatures(self):
        desk, tray = self.desktop(), self.tray()
        tray.start()
        tray.set_temps({"cpu": (61, False, "CPU 61 °C"), "gpu": (None, False, "GPU --")})
        self.assertTrue(wait_for(lambda: len(desk.items) == 3))
        cpu = next(i for i in desk.items if i[1].endswith("/cpu"))
        cool = desk.value(cpu, "IconPixmap")
        self.assertIn("61", desk.value(cpu, "Title"))
        tray.set_temps({"cpu": (95, True, "CPU 95 °C")})
        self.assertNotEqual(desk.value(cpu, "IconPixmap"), cool)
        gpu = next(i for i in desk.items if i[1].endswith("/gpu"))
        self.assertEqual((desk.value(cpu, "Status"), desk.value(gpu, "Status")), ("Active", "Passive"))
        tray.set_temps(None)
        self.assertEqual(desk.value(cpu, "Status"), "Passive")

    def test_the_bar_goes_and_comes_back(self):
        """GNOME switches its extensions off while the screen is locked."""
        desk, tray = self.desktop(), self.tray()
        tray.start()
        desk.disown(linuxtray.WATCHER)
        self.assertTrue(wait_for(lambda: not tray.alive))
        desk.own(linuxtray.WATCHER)
        self.assertTrue(wait_for(lambda: tray.alive))
        self.assertEqual(len(desk.items), 2)
        self.assertEqual(desk.value(desk.items[-1], "Id"), "praetorium")

    def test_no_bar(self):
        self.desktop(bar=False)
        tray = self.tray()
        self.assertTrue(tray.start())  # notifications work
        self.assertFalse(tray.alive)  # the X must quit, not hide

    def test_at_login_it_waits_for_the_bar(self):
        desk = self.desktop(bar=False)
        tray = self.tray(patience=10)
        threading.Timer(0.8, desk.own, (linuxtray.WATCHER,)).start()
        began = time.monotonic()
        self.assertTrue(tray.start() and tray.alive)
        self.assertLess(time.monotonic() - began, 5)

    def test_no_bus_at_all(self):
        tray = self.tray()
        with mock.patch.object(linuxtray.Gio, "dbus_address_get_for_bus_sync", side_effect=GLib.Error("none")):
            self.assertFalse(tray.start())

    def test_stop_takes_it_away_at_once(self):
        desk, tray = self.desktop(), self.tray()
        tray.start()
        began = time.monotonic()
        tray.stop()
        self.assertLess(time.monotonic() - began, 1)
        self.assertFalse(tray._thread.is_alive())
        with self.assertRaises(GLib.Error):
            desk.value(desk.items[0], "Id")

    def test_underscores(self):
        self.assertEqual(linuxtray.label_text("Q4_K_M", False), "Q4__K__M")
        self.assertEqual(linuxtray.label_text("Q4_K_M", True), "_\u200bQ4_K_M")
        self.assertEqual(linuxtray.label_text("Quit", True), "Quit")


class Notifications(OnBus):
    def test_a_click_leads_to_its_place(self):
        desk, tray = self.desktop(), self.tray()
        tray.start()
        tray.notify("GPU heat", "85 °C <b> & more", warning=True, place=("Hardware", "Graphics"))
        tray.notify("Praetorium is still running", "Its icon is in the bar.")
        self.assertTrue(wait_for(lambda: len(desk.notes) == 2))
        program, _, _, title, text, actions, hints, _ = desk.notes[0]
        self.assertEqual((program, title, text), ("Praetorium", "GPU heat", "85 °C &lt;b&gt; &amp; more"))
        self.assertEqual(actions[0], "default")
        wide, high, row, alpha, bits, channels, data = hints["image-data"]
        self.assertEqual((len(data), row, alpha, bits, channels), (high * row, wide * 4, True, 8, 4))
        wait_for(lambda: len(tray._places) == 2)
        desk.tell("ActionInvoked", 99, "default")  # another program's
        desk.tell("ActionInvoked", 1, "default")
        desk.tell("NotificationClosed", 1, 2)
        desk.tell("ActionInvoked", 2, "default")
        self.assertEqual(self.action(tray), ("open", ("Hardware", "Graphics")))
        self.assertEqual(self.action(tray), ("open",))
        self.assertTrue(wait_for(lambda: list(tray._places) == [2]))

    def test_plain_service(self):
        desk, tray = self.desktop(can=("body",)), self.tray()
        tray.start()
        tray.notify("Title", "a < b")
        self.assertTrue(wait_for(lambda: desk.notes))
        self.assertEqual((desk.notes[0][4], desk.notes[0][5]), ("a < b", []))

    def test_nobody_shows_them(self):
        desk, tray = self.desktop(notes=False), self.tray()
        tray.start()
        tray.notify("Title", "text")
        tray.set_state(STATE)
        self.assertIn("Quit", desk.menu(desk.items[0]))  # it goes on


class Trash(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=HOME)
        self.bin = f"{HOME}/data/Trash/files"

    def test_files_folders_and_links(self):
        file, folder, link = (os.path.join(self.dir, n) for n in ("desk-demo.gguf", "desk-folder", "desk-link"))
        os.mkdir(folder)
        for path in (file, os.path.join(folder, "inside")):
            with open(path, "w") as f:
                f.write("fake")
        target = os.path.join(self.dir, "target")
        open(target, "w").close()
        os.symlink(target, link)
        self.assertEqual(trash.problem([file, folder, link]), "")
        trash.move([link, file, folder])
        self.assertEqual(os.listdir(self.dir), ["target"])
        self.assertTrue(os.path.isfile(f"{self.bin}/desk-demo.gguf") and os.path.isfile(f"{self.bin}/desk-folder/inside"))
        self.assertTrue(os.path.islink(f"{self.bin}/desk-link"))
        with open(f"{HOME}/data/Trash/info/desk-demo.gguf.trashinfo") as f:
            self.assertIn(f"Path={file}", f.read())  # Restore knows where to

    def test_what_cannot_go_stays(self):
        self.assertIn("nothing-here", trash.problem([os.path.join(self.dir, "nothing-here")]))
        locked = os.path.join(self.dir, "locked")
        os.mkdir(locked)
        file = os.path.join(locked, "f")
        open(file, "w").close()
        os.chmod(locked, 0o500)
        self.addCleanup(os.chmod, locked, 0o700)
        if os.geteuid():  # root may do anything
            self.assertIn("no trash", trash.problem([file]))
            with self.assertRaises(OSError):
                trash.move([file])
            self.assertTrue(os.path.exists(file))

    def test_without_gi(self):
        with mock.patch.object(trash, "_gio", side_effect=ImportError):
            self.assertIn("python3-gi", trash.problem([self.dir]))


class Login(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.join(tempfile.mkdtemp(dir=HOME), "autostart")
        self.path = os.path.join(self.dir, autostart.NAME)

    def test_on_and_off(self):
        self.assertFalse(autostart.startup_on(self.dir))
        autostart.set_startup(True, self.dir)
        self.assertTrue(autostart.startup_on(self.dir))
        self.assertEqual(os.listdir(self.dir), [autostart.NAME])
        autostart.set_startup(False, self.dir)
        self.assertFalse(os.path.exists(self.path))

    def test_the_desktop_reads_the_command_right(self):
        for root in ("/opt/Praetorium", '/opt/a b "c" $d `e` 100% \\f'):
            with mock.patch.object(autostart, "ROOT", root):
                autostart.set_startup(True, self.dir)
                self.assertTrue(autostart.startup_on(self.dir))
                file = GLib.KeyFile()
                file.load_from_file(self.path, GLib.KeyFileFlags.NONE)
                line = file.get_string("Desktop Entry", "Exec").replace("%%", "%")
                self.assertEqual(GLib.shell_parse_argv(line)[1], [os.path.abspath(sys.executable), f"{root}/hub.py", "--tray"])

    def test_switched_off_elsewhere_or_another_ones(self):
        autostart.set_startup(True, self.dir)
        with open(self.path) as f:
            text = f.read()
        for changed in (text.replace("enabled=true", "enabled=false"), text + "Hidden=true\n", text.replace("hub.py", "other.py")):
            with open(self.path, "w") as f:
                f.write(changed)
            self.assertFalse(autostart.startup_on(self.dir))
            autostart.set_startup(False, self.dir)
            self.assertTrue(os.path.exists(self.path))  # not ours to remove

    def test_a_valid_file(self):
        autostart.set_startup(True, self.dir)
        parsed = configparser.ConfigParser(interpolation=None)
        parsed.read(self.path)
        self.assertEqual(parsed["Desktop Entry"]["type"], "Application")


def as_installed(root="/usr"):
    """Praetorium as the .deb puts it there."""
    launcher = f"{root}/bin/praetorium"
    patches = [mock.patch.multiple(autostart, INSTALLED=True, LAUNCHER=launcher), mock.patch.object(installed, "INSTALLED", True)]

    class Both:
        def __enter__(self):
            for p in patches:
                p.start()
            return launcher

        def __exit__(self, *_):
            for p in patches:
                p.stop()
    return Both()


class Moving(unittest.TestCase):
    """From a copy started from the source to the installed one, and its removal."""

    def setUp(self):
        self.dir = os.path.join(tempfile.mkdtemp(dir=HOME), "autostart")
        self.path = os.path.join(self.dir, autostart.NAME)
        self.data = {(gnomekeys.MEDIA, None): {gnomekeys.LIST: []}}
        self.keys = gnomekeys.Keys(FakeGio(self.data))

    def text(self):
        with open(self.path) as f:
            return f.read()

    def test_the_login_file_follows(self):
        autostart.set_startup(True, self.dir)
        with as_installed() as launcher:
            self.assertFalse(autostart.startup_on(self.dir))
            self.assertTrue(autostart.take_over(self.dir))
            self.assertTrue(autostart.startup_on(self.dir))
            taken = self.text()
            self.assertNotIn("hub.py", taken)
            self.assertIn(f'TryExec={launcher}\nExec="{launcher}" "--tray"\n', taken)
            self.assertFalse(autostart.take_over(self.dir))  # nothing left to do
            autostart.set_startup(True, self.dir)
            self.assertEqual(self.text(), taken)
        self.assertTrue(autostart.take_over(self.dir))  # and back: no TryExec of a program that may be gone
        self.assertNotIn("TryExec", self.text())

    def test_what_is_off_stays_off(self):
        with as_installed():
            self.assertFalse(autostart.take_over(self.dir) or self.keys.take_over())
            self.assertFalse(os.path.exists(self.path))
            self.assertEqual(self.data, {(gnomekeys.MEDIA, None): {gnomekeys.LIST: []}})
        autostart.set_startup(True, self.dir)
        text = self.text().replace("enabled=true", "enabled=false")
        with open(self.path, "w") as f:
            f.write(text)
        with as_installed():
            self.assertTrue(autostart.take_over(self.dir))
            self.assertFalse(autostart.startup_on(self.dir))
            self.assertIn("enabled=false", self.text())

    def test_the_key_follows_with_the_keys_picked(self):
        self.keys.set(True)
        self.data[gnomekeys.CUSTOM, gnomekeys.PATH]["binding"] = "<Super>p"
        with as_installed() as launcher:
            self.assertFalse(self.keys.on())
            self.assertTrue(self.keys.take_over())
            self.assertTrue(self.keys.on())
            self.assertFalse(self.keys.take_over())
            self.assertEqual(self.data[gnomekeys.CUSTOM, gnomekeys.PATH],
                             {"name": "Praetorium mini panel", "binding": "<Super>p", "command": f"{launcher} --mini"})

    def test_from_the_source_nothing_is_taken_or_asked(self):
        with mock.patch.object(autostart, "take_over") as take, mock.patch.object(single, "other_copy") as other:
            installed.take_over()
            installed.make_room(self.fail)
        self.assertFalse(take.called or other.called)

    def test_removal(self):
        with as_installed(), mock.patch.object(autostart, "folder", lambda: self.dir), \
                mock.patch.object(gnomekeys, "Keys", lambda: self.keys):
            autostart.set_startup(True, self.dir)
            self.keys.set(True)
            self.assertEqual(installed.forget(), 0)
            self.assertFalse(os.path.exists(self.path))
            self.assertEqual(self.data[gnomekeys.MEDIA, None][gnomekeys.LIST], [])

    def test_another_copy_makes_room(self):
        folder, elsewhere = tempfile.mkdtemp(dir=HOME), tempfile.mkdtemp(dir=HOME)
        script = os.path.join(elsewhere, "hub.py")
        with open(script, "w") as f:  # started as people do:  python3 hub.py
            f.write("import sys, time\nsys.path.insert(0, sys.argv[1]); sys.dont_write_bytecode = True\nsys.modules.pop('hub', None)\n"
                    "from hub import single\nlock, mine = single.claim(sys.argv[2])\nprint('up', flush=True)\ntime.sleep(20)")
        self.assertIsNone(single.other_copy(folder))
        one = subprocess.Popen([sys.executable, "hub.py", PROJECT, folder], cwd=elsewhere, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(one.stdout.readline(), "up\n")
            self.assertEqual(single.other_copy(folder), (one.pid, script))
            asked = []
            with as_installed(), mock.patch.object(single, "other_copy", lambda: (one.pid, script)), \
                    mock.patch.object(single, "end", lambda pid: asked.append(pid)):
                installed.make_room(lambda text: asked.append(text) or False)
                self.assertEqual(len(asked), 1)  # a no: it stays
                self.assertIn("~", asked[0])
                installed.make_room(lambda text: True)
                self.assertEqual(asked[1:], [one.pid])
            self.assertTrue(single.end(one.pid, folder))
            one.wait(5)
            self.assertIsNone(single.other_copy(folder))
        finally:
            one.kill()
            one.communicate()


class FakeGio:
    """GNOME's settings, made up. `data`: {(schema, path): {key: value}}"""

    def __init__(self, data, there=True):
        fake = self
        self.data, self.there, self.refuses = data, there, False

        class Settings:
            def __init__(self, name, path=None):
                self.values = fake.data.setdefault((name, path), {})

            new = classmethod(lambda cls, name: cls(name))
            new_with_path = classmethod(lambda cls, name, path: cls(name, path))
            sync = staticmethod(lambda: None)

            def get_strv(self, key):
                return list(self.values.get(key, []))

            def get_string(self, key):
                return self.values.get(key, "")

            def set_string(self, key, value):
                if not fake.refuses:
                    self.values[key] = value
                return not fake.refuses

            set_strv = set_string

            def reset(self, key):
                self.values.pop(key, None)

            def get_value(self, key):
                return types.SimpleNamespace(unpack=lambda: self.values[key])

        self.Settings = Settings
        self.SettingsSchemaSource = types.SimpleNamespace(get_default=lambda: types.SimpleNamespace(lookup=self.lookup))

    def lookup(self, name, deep):
        return types.SimpleNamespace(list_keys=lambda: list(self.data.get((name, None), {}))) if self.there else None


class Key(unittest.TestCase):
    OTHER = "/some/other/"

    def setUp(self):
        self.data = {(gnomekeys.MEDIA, None): {gnomekeys.LIST: [self.OTHER]},
                     (gnomekeys.CUSTOM, self.OTHER): {"name": "Mine", "binding": "<Super>x", "command": "true"}}
        self.gio = FakeGio(self.data)
        self.keys = gnomekeys.Keys(self.gio)

    def test_on_and_off_leave_the_others(self):
        self.assertFalse(self.keys.on())
        self.keys.set(True)
        self.assertTrue(self.keys.on())
        self.assertEqual(self.data[gnomekeys.MEDIA, None][gnomekeys.LIST], [self.OTHER, gnomekeys.PATH])
        self.assertEqual(shlex.split(self.data[gnomekeys.CUSTOM, gnomekeys.PATH]["command"]), autostart.program("--mini"))
        self.keys.set(False)
        self.assertFalse(self.keys.on())
        self.assertEqual(self.data[gnomekeys.MEDIA, None][gnomekeys.LIST], [self.OTHER])
        self.assertEqual(self.data[gnomekeys.CUSTOM, self.OTHER]["binding"], "<Super>x")

    def test_keys_already_used(self):
        self.data[gnomekeys.CUSTOM, self.OTHER]["binding"] = "<Primary><Alt>M"
        with self.assertRaisesRegex(OSError, "Mine"):
            self.keys.set(True)
        self.data[gnomekeys.CUSTOM, self.OTHER]["binding"] = ""
        self.data["org.gnome.shell.keybindings", None] = {"toggle-message-tray": ["<Alt><Control>m"]}
        with self.assertRaisesRegex(OSError, "toggle message tray"):
            self.keys.set(True)
        self.assertEqual(self.data[gnomekeys.MEDIA, None][gnomekeys.LIST], [self.OTHER])

    def test_other_keys_picked_in_gnome(self):
        self.keys.set(True)
        self.assertEqual(self.keys.text(), "Ctrl+Alt+M")
        self.data[gnomekeys.CUSTOM, gnomekeys.PATH]["binding"] = "<Shift><Super>p"
        self.assertTrue(self.keys.on())
        self.assertEqual(self.keys.text(), "Shift+Super+P")

    def test_refused_or_not_gnome(self):
        self.gio.refuses = True
        with self.assertRaises(OSError):
            self.keys.set(True)
        other = gnomekeys.Keys(FakeGio({}, there=False))
        self.assertFalse(other.here or other.on())
        with self.assertRaises(OSError):
            other.set(True)

    def test_the_press_reaches_the_open_one(self):
        folder = tempfile.mkdtemp(dir=HOME)
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); sys.dont_write_bytecode = True\n"
                "from hub import single\nlock, mine = single.claim(sys.argv[2])\n"
                "single.listen(lambda: print('window', flush=True), lambda: print('mini', flush=True))\n"
                "print('up', flush=True)\nfor _ in range(200): time.sleep(.05)")
        with mock.patch("sys.stderr"):
            self.assertEqual(single.ask_for_mini(folder), 1)  # none open
        one = subprocess.Popen([sys.executable, "-c", code, PROJECT, folder], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(one.stdout.readline(), "up\n")
            self.assertEqual(single.ask_for_mini(folder), 0)
            self.assertEqual(one.stdout.readline(), "mini\n")
        finally:
            one.kill()
            one.communicate()
        with mock.patch("sys.stderr"):
            self.assertEqual(single.ask_for_mini(folder), 1)  # its file is still there, but nobody holds it


def takes_clicks(window):
    """How many rectangles of the window take clicks (XShape's input shape)."""
    x11, ext = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXext.so.6")
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    ext.XShapeGetRectangles.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.POINTER(ctypes.c_int),
                                        ctypes.POINTER(ctypes.c_int)]
    ext.XShapeGetRectangles.restype = ctypes.c_void_p
    display, count, order = x11.XOpenDisplay(None), ctypes.c_int(-1), ctypes.c_int()
    ext.XShapeGetRectangles(display, int(window.frame(), 16), 2, ctypes.byref(count), ctypes.byref(order))
    x11.XCloseDisplay(display)
    return count.value


class Panel(unittest.TestCase):
    AREA = (0, 0, 1600, 900)
    ROWS = [("CPU", [("61 °C", (96, 165, 250)), ("12 %", (96, 165, 250))]), ("RAM", [("14.2 / 31.8 GB", (229, 231, 235))]),
            ("", [("A model with a very long name indeed · running", (52, 211, 153))])]

    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.root.geometry("300x200+20+20")
        self.root.update()

    def panel(self, *args, **kw):
        panel = linuxmini.MiniPanel(self.root, *args, areas=lambda: [self.AREA], **kw)
        self.addCleanup(panel.stop)
        self.assertTrue(panel.start())
        panel.set_rows(self.ROWS)
        return panel

    def settle(self):
        for _ in range(10):
            self.root.update()
            time.sleep(0.02)

    def actions(self, panel):
        out = []
        while not panel.actions.empty():
            out.append(panel.actions.get())
        return out

    def test_shown_top_right_without_the_focus(self):
        self.root.focus_force()
        self.settle()
        panel = self.panel()
        self.assertFalse(panel.window.winfo_viewable())
        panel.show(True)
        self.settle()
        w = panel.window
        self.assertTrue(w.winfo_viewable() and w.overrideredirect() and w.attributes("-topmost"))
        self.assertEqual((w.winfo_width(), w.winfo_height()), panel.size())
        self.assertEqual((w.winfo_x(), w.winfo_y()), (1600 - panel.size()[0] - panel.px(16), panel.px(16)))
        self.assertIsNot(self.root.focus_get(), w)
        panel.show(False)
        self.settle()
        self.assertFalse(w.winfo_viewable())

    def test_text_stays_inside(self):
        for scale in (1, 1.5, 2):
            with mock.patch.object(theme, "scale", return_value=scale):
                panel = self.panel()
            panel.show(True)
            self.settle()
            c = panel.canvas
            texts = [i for i in c.find_all() if c.type(i) == "text"]
            self.assertEqual(len(texts), 6)
            for i in texts:
                left, top, right, bottom = c.bbox(i)
                self.assertTrue(left >= 0 and top >= 0 and right <= panel.size()[0] and bottom <= panel.size()[1], (scale, c.itemcget(i, "text")))
            self.assertTrue(c.itemcget(texts[-1], "text").endswith("…"))

    def test_position_kept_or_brought_back(self):
        kept = self.panel(300, 200)
        kept.show(True)
        self.assertEqual((kept.x, kept.y), (300, 200))
        away = self.panel(5000, 200)
        away.show(True)
        self.assertLess(away.x, 1600)

    def test_drag(self):
        panel = self.panel(300, 200)
        panel.show(True)
        self.settle()
        c = panel.canvas
        c.event_generate("<ButtonPress-1>", x=10, y=10, rootx=310, rooty=210)
        c.event_generate("<B1-Motion>", x=60, y=40, rootx=360, rooty=240)
        c.event_generate("<ButtonRelease-1>", x=60, y=40, rootx=360, rooty=240)
        self.settle()
        self.assertEqual(self.actions(panel), [("moved", 350, 230)])
        self.assertEqual((panel.window.winfo_x(), panel.window.winfo_y()), (350, 230))
        c.event_generate("<ButtonPress-1>", x=10, y=10, rootx=360, rooty=240)
        c.event_generate("<ButtonRelease-1>", x=10, y=10, rootx=360, rooty=240)
        self.assertEqual(self.actions(panel), [])  # a click is no move

    def test_click_through(self):
        panel = self.panel()
        panel.show(True)
        self.settle()
        self.assertEqual(takes_clicks(panel.window), 1)
        panel.set_through(True)
        self.assertTrue(panel.through)
        self.assertEqual(takes_clicks(panel.window), 0)
        panel.show(False)
        panel.show(True)
        self.settle()
        self.assertEqual(takes_clicks(panel.window), 0)
        panel.set_through(False)
        self.assertEqual(takes_clicks(panel.window), 1)
        self.assertEqual(takes_clicks(self.panel(through=True).window), 0)  # remembered from last time

    def test_menu(self):
        panel = self.panel(opacity=70)
        panel.show(True)
        menu = panel.build_menu()
        labels = [menu.entrycget(i, "label") for i in range(menu.index("end") + 1) if menu.type(i) != "separator"]
        self.assertEqual([l.split(" (")[0] for l in labels], ["Opacity", "Click-through", "Close"])
        sub = menu.nametowidget(menu.entrycget(0, "menu"))
        self.assertEqual([sub.entrycget(i, "label").strip() for i in range(4)], ["100 %", "85 %", "● 70 %", "50 %"])
        sub.invoke(3)
        menu.invoke(1)
        menu.invoke("end")
        self.assertEqual(self.actions(panel), [("opacity", 50), ("through", True), ("hide",)])
        self.assertAlmostEqual(float(panel.window.attributes("-alpha")), 0.5, 1)
        self.assertFalse(panel.visible)

    def test_rows_change_its_height_and_a_new_look_its_colours(self):
        panel = self.panel()
        panel.show(True)
        self.settle()
        before = panel.window.winfo_height()
        panel.set_rows(self.ROWS[:2])
        self.settle()
        self.assertLess(panel.window.winfo_height(), before)
        panel.set_colors("Imperial")
        self.assertEqual(panel.canvas.cget("bg"), linuxmini.rgb(panel._colors["BACK"]))

    def test_stop_twice(self):
        panel = self.panel()
        panel.show(True)
        panel.stop()
        panel.stop()


U = udisks.NAME


class Drives(unittest.TestCase):
    """Drive health from a made-up drive service."""

    def things(self, **changes):
        def block(device, drive, **more):
            return {udisks.BLOCK: {"Device": list(device.encode() + b"\0"), "Drive": drive}, **more}
        return {"/d/ata": {udisks.ATA: {"SmartUpdated": 5, "SmartFailing": False, "SmartPowerOnSeconds": 7200, **changes.get("ata", {})}},
                "/d/nvme": {udisks.NVME: {"SmartUpdated": 5, "SmartCriticalWarning": [], "SmartPowerOnHours": 90, **changes.get("nvme", {})}},
                "/d/usb": {f"{U}.Drive": {}},
                "/b/sda": block("/dev/sda", "/d/ata"), "/b/sda1": block("/dev/sda1", "/d/ata", **{f"{U}.Partition": {}}),
                "/b/nvme": block("/dev/nvme0n1", "/d/nvme"), "/b/sdb": block("/dev/sdb", "/d/usb"), "/b/loop0": block("/dev/loop0", "/")}

    def read(self, **changes):
        self.asked = []
        rows = [(5, "a", 0, 0, 0, 0, 3, 0, {}), (12, "b", 0, 0, 0, 0, 40, 0, {}), (197, "c", 0, 0, 0, 0, 0, 0, {}), (9, "d", 0, 0, 0, 0, 1, 0, {})]
        log = {"percent_used": 4, "media_errors": 0, "power_cycles": 11, "total_data_written": 10 ** 12, "total_data_read": 2 * 10 ** 12}

        def ask(path, interface, method, *values):
            self.asked.append(method)
            if method == "GetManagedObjects":
                return self.things(**changes)
            if changes.get("silent") == path:
                raise OSError("no answer")
            return rows if interface == udisks.ATA else log
        return udisks.read(ask, lambda: None)

    def test_values(self):
        got = self.read()
        self.assertEqual(sorted(got), ["nvme0n1", "sda"])
        self.assertEqual((got["sda"]["hours"], got["sda"]["cycles"], got["sda"]["health"]["raw"]), (2, 40, {5: 3, 197: 0}))
        self.assertEqual((got["nvme0n1"]["life"], got["nvme0n1"]["written"], got["nvme0n1"]["health"]["status"]), (96, 10 ** 12, "Good"))
        self.assertEqual(set(self.asked), {"GetManagedObjects", "SmartGetAttributes"})  # never SmartUpdate or a self-test

    def test_bad_and_silent_ones(self):
        got = self.read(ata={"SmartFailing": True}, nvme={"SmartCriticalWarning": ["spare"]})
        self.assertEqual((got["sda"]["health"]["status"], got["nvme0n1"]["health"]["status"]), ("Bad", "Caution"))
        self.assertEqual(self.read(nvme={"SmartCriticalWarning": ["readonly"]})["nvme0n1"]["health"]["status"], "Bad")
        self.assertEqual(self.read(nvme={"SmartCriticalWarning": ["temperature"]})["nvme0n1"]["health"]["status"], "Good")
        self.assertEqual(list(self.read(silent="/d/ata")), ["nvme0n1"])
        self.assertEqual(list(self.read(ata={"SmartUpdated": 0})), ["nvme0n1"])

    def test_shown_and_warned_once(self):
        folder = tempfile.mkdtemp(dir=HOME)
        for disk in ("sda", "nvme0n1"):
            os.makedirs(f"{folder}/block/{disk}/device")
            with open(f"{folder}/block/{disk}/device/model", "w") as f:
                f.write("Demo drive")
            with open(f"{folder}/block/{disk}/size", "w") as f:
                f.write("1000000")
        values = self.read(ata={"SmartFailing": True})
        sensors = hwmon.Sensors(folder, health=lambda: values)
        sensors.poll(1.0)
        self.assertTrue(wait_for(lambda: sensors._health))
        drives = sensors.poll(2.0)["drives"]
        self.assertEqual(len(drives), 2)
        health = DriveHealth(tempfile.mkdtemp(dir=HOME))
        levels, alerts = health.update(drives, {}, {}, {})
        bad, = [n for n, (level, _) in levels.items() if level == "bad"]
        self.assertEqual(len(alerts), 1)
        self.assertEqual(health.update(drives, {}, {}, {})[1], [])
        level, lines = hwtext.disk_health({}, {"sensors": {"state": "on", "reading": {"drives": drives}}, "drive_health": levels}, bad)
        self.assertEqual(level, "bad")
        self.assertIn("own check: Bad", lines[0])
        self.assertNotIn("Windows", " ".join(lines))

    def test_no_such_service(self):
        folder = tempfile.mkdtemp(dir=HOME)
        os.mkdir(f"{folder}/block")
        sensors = hwmon.Sensors(folder, health=mock.Mock(side_effect=OSError))
        self.assertEqual(sensors.poll(1.0)["drives"], {})


class Journal(unittest.TestCase):
    """Ollama's lines from a stand-in journalctl."""

    def follower(self, script, **kw):
        path = os.path.join(tempfile.mkdtemp(dir=HOME), "journalctl")
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + script)
        os.chmod(path, 0o700)
        found = journal.Follower(there=lambda: True, command=(path, "-q"), **kw)
        self.addCleanup(found.stop)
        return found

    def test_old_and_new_lines(self):
        new = os.path.join(tempfile.mkdtemp(dir=HOME), "new")
        open(new, "w").close()
        found = self.follower('case "$*" in *-f*) exec tail -n 0 -f ' + new + " ;; esac\n"
                              "echo old; echo 'Stopped ollama.service - x'; echo 'Started ollama.service - x'; echo one\n")
        self.assertEqual(found.read(), (["old", "Stopped ollama.service - x"], ["one"], True))
        time.sleep(0.5)  # tail is there
        with open(new, "a") as f:
            f.write("two\nthree\n")
        lines = []
        self.assertTrue(wait_for(lambda: lines.extend(found.read()[1]) or len(lines) == 2))
        self.assertEqual(lines, ["two", "three"])
        process = found._process
        found.stop()
        self.assertIsNotNone(process.wait(5))

    def test_no_right_to_read_it(self):
        found = self.follower('case "$*" in *-f*) exec sleep 20 ;; *-q*) exit 0 ;; esac\n'
                              "echo 'Hint: You are currently not seeing messages from other users and the system.' >&2\n")
        self.assertEqual(found.read(), ([], [], False))
        self.assertIn("adm", found.problem)

    def test_no_service(self):
        found = journal.Follower(there=lambda: False, command=("/nonexistent",))
        self.assertEqual(found.read(), ([], [], False))
        self.assertIsNone(found.problem)

    def test_a_reader_that_ended_is_started_again(self):
        now = [0.0]
        found = self.follower("exit 0\n", clock=lambda: now[0])
        found.read()
        first = found._process
        first.wait(5)
        found.read()
        self.assertIs(found._process, first)
        now[0] = 16.0
        found.read()
        self.assertIsNot(found._process, first)

    def test_requests_reach_the_traffic_tab(self):
        import test_traffic as made
        folder = tempfile.mkdtemp(dir=HOME)
        lines = []
        source = types.SimpleNamespace(read=lambda: ([], [lines.pop(0) for _ in list(lines)], False), problem=None, stop=lambda: None)
        traffic = TrafficMonitor(ollama_log=os.path.join(folder, "server.log"), resolve=lambda blob: "small:1b", log_dir=folder,
                                 since=made.T, callers=made.Callers(), journal=source)
        traffic.poll(made.T)
        lines += [made.LOAD, made.START.format(1), made.PROMPT.format(1)]
        traffic.poll(made.T + 1)
        lines += [*(line.format(1) for line in made.QUICK), made.gin("700ms")]
        traffic.poll(made.T + 2)
        done = [r for r in traffic.data()["rows"]]
        self.assertEqual(len(done), 1)
        self.assertIn("small", done[0]["model"])
        source.problem = journal.NO_RIGHT
        self.assertEqual(traffic.data()["log_error"], journal.NO_RIGHT)


if __name__ == "__main__":
    unittest.main()
