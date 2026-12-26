"""Linux: the icon in the top bar with its menu, and notifications, over D-Bus. Has the methods of tray.Tray (Windows).

The icon is a StatusNotifierItem and its menu a com.canonical.dbusmenu: what KDE and most desktops show by themselves, and
GNOME through its AppIndicator extension (part of Ubuntu's desktop). Notifications go to org.freedesktop.Notifications,
which every desktop has, and work without the icon too. Needs python3-gi, which GNOME itself brings.

It runs on a thread with an event loop and a D-Bus connection of its own, which never calls Tk: what was clicked arrives in
`actions`, as in tray.py. `alive` is False while there is no place for the icon (the extension is off, or the screen is
locked); then the window's X must not hide it. The icon comes back by itself.
"""
import os
import queue
import threading

from gi.repository import Gio, GLib

from . import trayicons
from .icon import _pixels

WATCHER, WATCHER_PATH = "org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher"
NOTES, NOTES_PATH = "org.freedesktop.Notifications", "/org/freedesktop/Notifications"
ITEM, MENU, MENU_PATH = "org.kde.StatusNotifierItem", "com.canonical.dbusmenu", "/MenuBar"
PATHS = {"main": "/StatusNotifierItem", "cpu": "/StatusNotifierItem/cpu", "gpu": "/StatusNotifierItem/gpu"}
SIZES, TEMP_SIZES = (24, 48), (16, 24, 32, 48)
CALL_MS = 3000

ITEM_XML = f"""<node><interface name="{ITEM}">
<property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
<property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
<property name="WindowId" type="i" access="read"/><property name="IconName" type="s" access="read"/>
<property name="IconPixmap" type="a(iiay)" access="read"/><property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
<property name="ItemIsMenu" type="b" access="read"/><property name="Menu" type="o" access="read"/>
<method name="Activate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
<method name="SecondaryActivate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
<method name="ContextMenu"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
<method name="Scroll"><arg name="delta" type="i" direction="in"/><arg name="orientation" type="s" direction="in"/></method>
<signal name="NewIcon"/><signal name="NewToolTip"/><signal name="NewTitle"/>
<signal name="NewStatus"><arg name="status" type="s"/></signal>
</interface></node>"""
MENU_XML = f"""<node><interface name="{MENU}">
<property name="Version" type="u" access="read"/><property name="TextDirection" type="s" access="read"/>
<property name="Status" type="s" access="read"/><property name="IconThemePath" type="as" access="read"/>
<method name="GetLayout"><arg name="parentId" type="i" direction="in"/><arg name="recursionDepth" type="i" direction="in"/>
<arg name="propertyNames" type="as" direction="in"/><arg name="revision" type="u" direction="out"/>
<arg name="layout" type="(ia{{sv}}av)" direction="out"/></method>
<method name="GetGroupProperties"><arg name="ids" type="ai" direction="in"/><arg name="propertyNames" type="as" direction="in"/>
<arg name="properties" type="a(ia{{sv}})" direction="out"/></method>
<method name="GetProperty"><arg name="id" type="i" direction="in"/><arg name="name" type="s" direction="in"/>
<arg name="value" type="v" direction="out"/></method>
<method name="Event"><arg name="id" type="i" direction="in"/><arg name="eventId" type="s" direction="in"/>
<arg name="data" type="v" direction="in"/><arg name="timestamp" type="u" direction="in"/></method>
<method name="EventGroup"><arg name="events" type="a(isvu)" direction="in"/><arg name="idErrors" type="ai" direction="out"/></method>
<method name="AboutToShow"><arg name="id" type="i" direction="in"/><arg name="needUpdate" type="b" direction="out"/></method>
<method name="AboutToShowGroup"><arg name="ids" type="ai" direction="in"/><arg name="updatesNeeded" type="ai" direction="out"/>
<arg name="idErrors" type="ai" direction="out"/></method>
<signal name="LayoutUpdated"><arg name="revision" type="u"/><arg name="parent" type="i"/></signal>
</interface></node>"""


def menu_items(s):
    """The menu for a state of set_state(), as [(key, label, action or None, {"off", "ticked", "items"})]; None is a line.
    The same entries as tray.Tray.build_menu()."""
    out = [("open", "Open Praetorium", ("open",), {}), ("status", s["status"], None, {"off": True}), None,
           ("models", "Start", None, {"off": not s["profiles"], "items": [
               (f"model {pid}", name, ("start", pid), {"off": not can_start, "ticked": is_running})
               for pid, name, can_start, is_running in s["profiles"]]}),
           ("stop", "Stop", ("stop",), {"off": not s["can_stop"]}),
           ("chat", "Open chat", ("chat",), {"off": not s["can_chat"]})]
    mini = s.get("mini")
    if mini is not None:
        out += [None, ("mini", "Mini panel" + (f" ({mini['hotkey']})" if mini.get("hotkey") else ""), ("mini",),
                       {"ticked": mini["shown"]}),
                ("through", "Mini panel click-through", ("mini_through",), {"off": not mini["shown"], "ticked": mini["through"]})]
    return out + [None, ("quit", "Quit", ("quit",), {})]


def label_text(text, gnome):
    """In a menu's label an underscore marks a key. Doubled it is a plain one, but GNOME's extension takes out only the
    first of a label ("Q4_K__M"): there it gets one that nobody sees to take out."""
    if "_" not in text:
        return text
    return "_\u200b" + text if gnome else text.replace("_", "__")


def pixmap(rows):
    """(width, height, bytes) for D-Bus: alpha, red, green, blue."""
    return len(rows[0]), len(rows), bytes(v for row in rows for r, g, b, a in row for v in (a, r, g, b))


class Tray:
    def __init__(self, patience=0.0):
        """patience: how many seconds start() waits for a place for the icon (at login the desktop may still be busy)."""
        self.actions = queue.Queue()
        self.alive = False
        self.patience = patience
        self._state = {"status": "Nothing running", "running": False, "profiles": [], "can_stop": False, "can_chat": False}
        self._temps = {}  # part -> (text, hot, tip)
        self._places = {}  # notification id -> where a click on it leads
        self._ids, self._keys = {}, {}  # menu key -> its number, the same for as long as Praetorium runs; and back
        self._revision = 1
        self._gnome = "gnome" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
        self._icons = {}  # running or not -> pixmaps
        self._items = {}  # part -> registration of its object
        self._lock = threading.RLock()
        self._connected = False
        self._ready = threading.Event()  # connected, or never will be
        self._placed = threading.Event()  # there is a place for the icon
        self._context = GLib.MainContext()
        self._loop = GLib.MainLoop.new(self._context, False)
        self._bus = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    @property
    def used(self):
        return self._thread.ident is not None

    # ---- called from the window's thread
    def start(self):
        """True if notifications (and the icon, whenever there is a place for it) can be shown."""
        if not self.used:
            self._thread.start()
            self._ready.wait(5)
            if self._connected:
                self._placed.wait(max(0.5, self.patience))
        return self._connected

    def stop(self):
        self.alive = False
        self._later(self._loop.quit)  # from inside the loop, so also one that is only just starting ends; the connection
        # is closed after it, which takes the icon away
        if self.used:
            self._thread.join(timeout=3)

    def set_state(self, state):
        with self._lock:
            old, self._state = self._state, dict(state)
            if old == self._state:
                return
            self._revision += 1
            revision = self._revision
        self._emit(MENU_PATH, MENU, "LayoutUpdated", GLib.Variant("(ui)", (revision, 0)))
        if old["running"] != state["running"]:
            self._emit(PATHS["main"], ITEM, "NewIcon")
        if old["status"] != state["status"]:
            self._emit(PATHS["main"], ITEM, "NewToolTip")

    def notify(self, title, text, warning=False, place=None):
        """A desktop notification. A click on it opens the window, at `place` if given."""
        self._later(lambda: self._notify(title, text, place))

    def set_temps(self, temps):
        """As tray.Tray.set_temps: {"cpu": (value or None, hot, tip), ...} or None for no temperature icons."""
        wanted = {part: (trayicons.text_for(value), bool(hot), tip) for part, (value, hot, tip) in (temps or {}).items()}
        with self._lock:
            old, self._temps = self._temps, wanted
        if set(old) != set(wanted):
            self._later(self._place_items)
        for part in set(old) & set(wanted):
            if old[part][:2] != wanted[part][:2]:
                self._emit(PATHS[part], ITEM, "NewIcon")
            if old[part][2] != wanted[part][2]:
                self._emit(PATHS[part], ITEM, "NewToolTip")

    # ---- the thread
    def _later(self, work):
        """Do it on the tray's thread."""
        source = GLib.idle_source_new()
        source.set_callback(lambda *_: work() and False)
        source.attach(self._context)

    def _emit(self, path, interface, name, values=None):
        if self._bus is not None:
            try:
                self._bus.emit_signal(None, path, interface, name, values)
            except GLib.Error:
                pass

    def _run(self):
        self._context.push_thread_default()
        try:
            flags = Gio.DBusConnectionFlags
            self._bus = Gio.DBusConnection.new_for_address_sync(
                Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION),
                flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None)
            self._bus.register_object(MENU_PATH, Gio.DBusNodeInfo.new_for_xml(MENU_XML).interfaces[0],
                                      self._menu_call, self._menu_property, None)
            self._bus.signal_subscribe(NOTES, NOTES, None, NOTES_PATH, None, Gio.DBusSignalFlags.NONE, self._on_note)
            Gio.bus_watch_name_on_connection(self._bus, WATCHER, Gio.BusNameWatcherFlags.NONE,
                                             lambda *_: self._appeared(), lambda *_: self._vanished())
            self._connected = True
        except GLib.Error:  # no desktop to talk to
            self._bus = None
        self._ready.set()
        if self._connected:
            self._loop.run()
            try:
                self._bus.close_sync(None)
            except GLib.Error:
                pass
        self._context.pop_thread_default()

    def _appeared(self):
        self._forget_items()  # those of the one that went away
        self._place_items(new=True)

    def _vanished(self):
        self.alive = False

    def _forget_items(self):
        for number in self._items.values():
            self._bus.unregister_object(number)
        self._items = {}

    def _place_items(self, new=False):
        """Make and announce the icons that should be there and aren't."""
        if not (new or self.alive):
            return
        with self._lock:
            wanted = ["main", *self._temps]
        for part in self._items:  # one not wanted stays known to the desktop, but isn't shown
            self._emit(PATHS[part], ITEM, "NewStatus", GLib.Variant("(s)", ("Active" if part in wanted else "Passive",)))
        for part in wanted:
            if part in self._items:
                continue
            self._items[part] = self._bus.register_object(
                PATHS[part], Gio.DBusNodeInfo.new_for_xml(ITEM_XML).interfaces[0],
                lambda bus, sender, path, interface, name, values, call: self._item_call(name, call),
                lambda bus, sender, path, interface, name, p=part: self._item_property(p, name), None)
            try:
                self._bus.call_sync(WATCHER, WATCHER_PATH, WATCHER, "RegisterStatusNotifierItem",
                                    GLib.Variant("(s)", (PATHS[part],)), None, Gio.DBusCallFlags.NO_AUTO_START, CALL_MS, None)
            except GLib.Error:
                self._bus.unregister_object(self._items.pop(part))
                continue
            if part == "main":
                self.alive = True
                self._placed.set()

    # ---- the icons
    def _pixmaps(self, part):
        with self._lock:
            running, temp = self._state["running"], self._temps.get(part)
        if part != "main":
            text, hot, _ = temp or ("--", False, "")
            return [pixmap(trayicons.pixels(size, text, part, hot)) for size in TEMP_SIZES]
        if running not in self._icons:
            self._icons[running] = [pixmap(_pixels(size, running)) for size in SIZES]
        return self._icons[running]

    def _item_property(self, part, name):
        with self._lock:
            tip = self._state["status"] if part == "main" else self._temps.get(part, ("", False, ""))[2]
            shown = part == "main" or part in self._temps
        title = f"Praetorium · {tip}"
        if name == "IconPixmap":
            return GLib.Variant("a(iiay)", self._pixmaps(part))
        if name == "ToolTip":
            return GLib.Variant("(sa(iiay)ss)", ("", [], title, ""))
        if name in ("ItemIsMenu", "WindowId"):
            return GLib.Variant("b", False) if name == "ItemIsMenu" else GLib.Variant("i", 0)
        if name == "Menu":
            return GLib.Variant("o", MENU_PATH)
        return GLib.Variant("s", {"Category": "ApplicationStatus" if part == "main" else "Hardware", "Title": title,
                                  "Id": "praetorium" if part == "main" else f"praetorium-{part}",
                                  "Status": "Active" if shown else "Passive"}.get(name, ""))

    def _item_call(self, name, call):
        if name in ("Activate", "SecondaryActivate"):
            self.actions.put(("toggle",))
        call.return_value(None)

    # ---- the menu
    def _id(self, key):
        if key not in self._ids:
            self._ids[key] = len(self._ids) + 1
            self._keys[self._ids[key]] = key
        return self._ids[key]

    def _nodes(self):
        """{number: (properties, [numbers in it], action)} of the menu as it is now; 0 is the menu itself."""
        with self._lock:
            state = dict(self._state)
            nodes = {}

            def add(items, parent):
                inside = []
                for i, item in enumerate(items):
                    if item is None:
                        number = self._id(f"line {i} {len(items)}")
                        nodes[number] = {"type": GLib.Variant("s", "separator")}, [], None
                    else:
                        key, label, action, more = item
                        number = self._id(key)
                        values = {"label": GLib.Variant("s", label_text(label, self._gnome)),
                                  "enabled": GLib.Variant("b", not more.get("off"))}
                        if "ticked" in more:
                            values["toggle-type"] = GLib.Variant("s", "checkmark")
                            values["toggle-state"] = GLib.Variant("i", int(more["ticked"]))
                        if "items" in more:
                            values["children-display"] = GLib.Variant("s", "submenu")
                        nodes[number] = values, [], None if more.get("off") else action
                        if "items" in more:
                            add(more["items"], number)
                    inside.append(number)
                nodes[parent] = nodes.get(parent, ({"children-display": GLib.Variant("s", "submenu")}, [], None))
                nodes[parent][1].extend(inside)

            add(menu_items(state), 0)
            return nodes, self._revision

    def _layout(self, nodes, number, depth):
        values, inside, _ = nodes.get(number, ({}, [], None))
        return number, values, [GLib.Variant("(ia{sv}av)", self._layout(nodes, n, depth - 1)) for n in inside] if depth else []

    def _menu_property(self, bus, sender, path, interface, name):
        return {"Version": GLib.Variant("u", 3), "TextDirection": GLib.Variant("s", "ltr"),
                "Status": GLib.Variant("s", "normal"), "IconThemePath": GLib.Variant("as", [])}[name]

    def _menu_call(self, bus, sender, path, interface, name, values, call):
        nodes, revision = self._nodes()
        values = values.unpack()
        if name == "GetLayout":
            answer = GLib.Variant("(u(ia{sv}av))", (revision, self._layout(nodes, values[0], values[1])))
        elif name == "GetGroupProperties":
            answer = GLib.Variant("(a(ia{sv}))", ([(n, nodes[n][0]) for n in values[0] or nodes if n in nodes],))
        elif name == "GetProperty":
            found = nodes.get(values[0], ({},))[0].get(values[1])
            if found is None:
                call.return_dbus_error("org.freedesktop.DBus.Error.InvalidArgs", "There is no such thing in the menu.")
                return
            answer = GLib.Variant("(v)", (found,))
        elif name == "Event":
            self._event(nodes, *values[:2])
            answer = None
        elif name == "EventGroup":
            for event in values[0]:
                self._event(nodes, *event[:2])
            answer = GLib.Variant("(ai)", ([],))
        else:
            answer = GLib.Variant("(b)", (False,)) if name == "AboutToShow" else GLib.Variant("(aiai)", ([], []))
        call.return_value(answer)

    def _event(self, nodes, number, what):
        action = nodes.get(number, ({}, [], None))[2]
        if what == "clicked" and action:
            self.actions.put(action)

    # ---- notifications
    def _notify(self, title, text, place):
        def ask(name, values):
            return self._bus.call_sync(NOTES, NOTES_PATH, NOTES, name, values, None, Gio.DBusCallFlags.NONE, CALL_MS, None).unpack()

        try:
            can = ask("GetCapabilities", None)[0]
            if "body-markup" in can:
                text = GLib.markup_escape_text(text)
            size = SIZES[-1]
            if "note" not in self._icons:
                self._icons["note"] = bytes(v for row in _pixels(size, False) for px in row for v in px)
            hints = {"image-data": GLib.Variant("(iiibiiay)", (size, size, size * 4, True, 8, 4, self._icons["note"]))}
            number = ask("Notify", GLib.Variant("(susssasa{sv}i)", (
                "Praetorium", 0, "", title, text, ["default", "Open Praetorium"] if "actions" in can else [], hints, -1)))[0]
        except GLib.Error:  # nobody shows notifications here
            return
        self._places[number] = place

    def _on_note(self, bus, sender, path, interface, name, values):
        number = values.unpack()[0]
        if number not in self._places:  # another program's
            return
        if name == "ActionInvoked":
            place = self._places[number]
            self.actions.put(("open", place) if place else ("open",))
        elif name == "NotificationClosed":
            del self._places[number]
