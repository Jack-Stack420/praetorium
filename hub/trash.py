"""Linux: moving files and folders to the desktop's trash, and never deleting them for good. Has problem() and move() of
recyclebin.py (Windows).

GLib does it by the freedesktop.org rules, as the Files app does: a file moves within its own drive, to
~/.local/share/Trash or the drive's own .Trash folder, and Restore puts it back. Where there can be no trash it refuses;
it has no way to delete instead. Needs python3-gi, which GNOME itself brings.
"""
import os

NO_GI = "The package python3-gi isn't installed, so Praetorium can't use the trash."


def _gio():
    from gi.repository import Gio, GLib
    return Gio, GLib


def problem(items):
    """Why these can't all go to the trash, or "". Asked before anything is moved."""
    try:
        Gio, GLib = _gio()
    except ImportError:
        return NO_GI
    for item in items:
        try:
            info = Gio.File.new_for_path(item).query_info("access::can-trash", Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, None)
        except GLib.Error as e:
            return f"{e.message}\n{item}"
        if not info.get_attribute_boolean("access::can-trash"):
            return f"There is no trash for the drive it is on, or you may not move it:\n{item}"
    return ""


def move(paths):
    """Move each path to the trash; a link goes itself, not what it points to. Raises at the first that can't go, which
    then is where it was."""
    Gio, GLib = _gio()
    for path in paths:
        try:
            Gio.File.new_for_path(path).trash(None)
        except GLib.Error as e:
            raise OSError(f"It couldn't be moved to the trash: {e.message}") from None
        if os.path.lexists(path):
            raise OSError("The system said it moved it to the trash, but it is still there.")
