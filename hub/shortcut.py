"""Desktop shortcut with Praetorium's icon:  python hub.py --shortcut

It carries the same app id as the running window, so pinning it to the taskbar works. A shortcut
from before the rename is removed; one in the Startup folder (start at login) is replaced by one that
starts Praetorium in the tray (--tray). They start Praetorium.exe if this is the packaged one, else pythonw hub.py.
Its Settings page has a button for each (create, startup_on, set_startup), as nobody types commands there.
"""
import os
import sys

import pythoncom
from win32com.propsys import propsys, pscon
from win32com.shell import shell, shellcon

from .icon import ICON, ensure_icons
from .where import FROZEN, ROOT
from .winstyle import APP_ID

NAME, OLD_NAME = "Praetorium.lnk", "Local AI Hub.lnk"


def desktop_dir():
    return shell.SHGetFolderPath(0, shellcon.CSIDL_DESKTOPDIRECTORY, None, 0)  # follows OneDrive redirection


def startup_dir():
    return shell.SHGetFolderPath(0, shellcon.CSIDL_STARTUP, None, 0)


def create(folder=None, startup=None):
    """The new shortcut's path. Without a folder: the desktop, and the Startup folder if it has one."""
    if folder is None:
        folder, startup = desktop_dir(), startup or startup_dir()
    path = _replace(_link(), folder)
    if startup and any(os.path.exists(os.path.join(startup, n)) for n in (OLD_NAME, NAME)):
        _replace(_link(TRAY), startup)
    return path


TRAY = "--tray"


def _program():
    """(the program a shortcut starts, its arguments)."""
    if FROZEN:
        return os.path.abspath(sys.executable), ""
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pythonw):
        raise FileNotFoundError(f"pythonw.exe was not found next to {sys.executable}")
    return pythonw, f'"{os.path.join(ROOT, "hub.py")}"'


def _load(path):
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    link.QueryInterface(pythoncom.IID_IPersistFile).Load(path)
    return link


def startup_on(startup=None):
    """True if Windows starts this very Praetorium at sign-in."""
    path = os.path.join(startup or startup_dir(), NAME)
    return os.path.exists(path) and starts_this(path)


def starts_this(path):
    """True if the shortcut file starts this Praetorium (the files compared: one may have a short 8.3 path)."""
    try:
        link = _load(path)
        program, arguments = _program()
        return (os.path.samefile(link.GetPath(shell.SLGP_RAWPATH)[0], program)
                and link.GetArguments().lower().startswith(arguments.lower()))
    except (pythoncom.com_error, OSError):
        return False


def set_startup(on, startup=None):
    """Start in the tray at sign-in, or no more. Another Praetorium's shortcut is replaced, never just removed."""
    startup = startup or startup_dir()
    if on:
        _replace(_link(TRAY), startup)
    elif startup_on(startup):
        os.remove(os.path.join(startup, NAME))


def _link(extra=""):
    """The shortcut, not yet saved: what starts Praetorium, and `extra` after it."""
    ensure_icons()
    program, arguments = _program()
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                      shell.IID_IShellLink)
    link.SetPath(program)
    link.SetArguments(" ".join(a for a in (arguments, extra) if a))
    link.SetWorkingDirectory(ROOT)
    link.SetIconLocation(ICON, 0)
    link.SetDescription("Praetorium")
    store = link.QueryInterface(propsys.IID_IPropertyStore)
    store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID, pythoncom.VT_LPWSTR))
    store.Commit()
    return link.QueryInterface(pythoncom.IID_IPersistFile)


def _replace(saved, folder):
    """Save the new shortcut, then remove the old one."""
    path, old = os.path.join(folder, NAME), os.path.join(folder, OLD_NAME)
    saved.Save(path, 0)
    if os.path.exists(old):
        os.remove(old)
    return path
