"""Desktop shortcut with Praetorium's icon:  python hub.py --shortcut

It carries the same app id as the running window, so pinning it to the taskbar works. A shortcut
from before the rename is removed; one in the Startup folder (start at login) is replaced by one that
starts Praetorium in the tray (--tray).
"""
import os
import sys

import pythoncom
from win32com.propsys import propsys, pscon
from win32com.shell import shell, shellcon

from .icon import ICON, ensure_icons
from .profiles import ROOT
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


def _link(extra=""):
    """The shortcut, not yet saved: pythonw hub.py, and `extra` after it."""
    ensure_icons()
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pythonw):
        raise FileNotFoundError(f"pythonw.exe was not found next to {sys.executable}")
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                      shell.IID_IShellLink)
    link.SetPath(pythonw)
    link.SetArguments(f'"{os.path.join(ROOT, "hub.py")}"' + (f" {extra}" if extra else ""))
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
