"""Linux: Ctrl+Alt+M for the mini panel. On Wayland a program can't listen for keys while another one has the focus, and the
way to ask the desktop for one (the GlobalShortcuts portal) came with GNOME 48. So this makes one of GNOME's own custom
shortcuts, as in Settings > Keyboard, which runs  hub.py --mini  (installed:
praetorium --mini ); that tells the open Praetorium. It works on X11 too.

It is a change to the user's desktop settings, so it is only made and removed with the button on the Settings page. Only
Praetorium's own entry is ever written; the list of the others is kept as it is. Needs python3-gi.
"""
import shlex

from .autostart import program

KEYS, KEYS_TEXT = "<Control><Alt>m", "Ctrl+Alt+M"
MEDIA = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM = MEDIA + ".custom-keybinding"
LIST = "custom-keybindings"
PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/praetorium/"
OTHERS = (MEDIA, "org.gnome.desktop.wm.keybindings", "org.gnome.shell.keybindings", "org.gnome.mutter.keybindings",
          "org.gnome.mutter.wayland.keybindings")


class Keys:
    """`gio` is gi.repository.Gio; tests bring their own."""

    def __init__(self, gio=None):
        if gio is None:
            try:
                from gi.repository import Gio as gio
            except ImportError:
                gio = None
        self.gio = gio
        self.media = self._open(MEDIA)
        self.here = self.media is not None and self._schema(CUSTOM) is not None  # else this desktop has no such shortcuts

    def _schema(self, name):
        source = self.gio and self.gio.SettingsSchemaSource.get_default()
        return source and source.lookup(name, True)

    def _open(self, name):
        return self.gio.Settings.new(name) if self._schema(name) else None

    def _entry(self, path=PATH):
        return self.gio.Settings.new_with_path(CUSTOM, path)

    def on(self):
        """True if the shortcut is there and starts this very Praetorium."""
        if not self.here or PATH not in self.media.get_strv(LIST):
            return False
        entry = self._entry()
        return bool(entry.get_string("binding")) and entry.get_string("command") == shlex.join(program("--mini"))

    def take_over(self):
        """A shortcut that starts another copy starts this one from now on, with the keys it has. True if changed."""
        if not self.here or PATH not in self.media.get_strv(LIST) or self.on() or not self._entry().get_string("command"):
            return False
        done = self._entry().set_string("command", shlex.join(program("--mini")))
        self.gio.Settings.sync()
        return done

    def text(self):
        """The keys as people write them; the user may have picked others in GNOME's Settings."""
        keys = self._entry().get_string("binding") if self.here else ""
        if not keys or keys == KEYS:
            return KEYS_TEXT
        *held, last = keys.replace("<", "").replace("Primary", "Ctrl").replace("Control", "Ctrl").split(">")
        return "+".join([*held, last.upper() if len(last) == 1 else last])

    def taken(self):
        """What already has Ctrl+Alt+M, or ""."""
        def same(keys):
            return sorted(keys.lower().replace("primary", "control").replace("ctrl", "control").replace("<", " ").replace(">", " ").split()) \
                == ["alt", "control", "m"]

        for path in self.media.get_strv(LIST):
            if path != PATH and same(self._entry(path).get_string("binding")):
                return self._entry(path).get_string("name") or "another shortcut"
        for name in OTHERS:
            settings = self._open(name)
            for key in self._schema(name).list_keys() if settings else ():
                value = settings.get_value(key).unpack()
                if any(isinstance(v, str) and same(v) for v in ([value] if isinstance(value, str) else value if isinstance(value, list) else ())):
                    return key.replace("-", " ")
        return ""

    def set(self, on):
        """Make or remove the shortcut. Raises OSError with the reason if it can't be."""
        if not self.here:
            raise OSError("This desktop has no custom shortcuts Praetorium knows.")
        entry, paths = self._entry(), self.media.get_strv(LIST)
        if on:
            user = self.taken()
            if user:
                raise OSError(f"{KEYS_TEXT} is already used here ({user}).")
            fine = [entry.set_string(k, v) for k, v in (("name", "Praetorium mini panel"), ("binding", KEYS),
                                                        ("command", shlex.join(program("--mini"))))]
            if PATH not in paths:
                fine.append(self.media.set_strv(LIST, [*paths, PATH]))
        else:
            fine = [self.media.set_strv(LIST, [p for p in paths if p != PATH])] if PATH in paths else [True]
            for key in ("name", "binding", "command"):
                entry.reset(key)
        self.gio.Settings.sync()
        if not all(fine):
            raise OSError("GNOME refused the change.")
