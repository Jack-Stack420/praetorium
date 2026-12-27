"""The packaged Praetorium.exe's own checks, part of its --selftest: that what is loaded only when it is needed was
packed too (the installed one on Linux: that it and what it needs from Ubuntu is there), that its files are there, and that
settings, profiles and shortcuts work. Writes only in a temporary folder; no model, no program and no sensor task is
started. Add new lazily loaded modules to MODULES."""
import importlib
import os
import subprocess
import tempfile

from .system import LINUX
from .where import CODE, DATA, FROZEN, ROOT, writable

MODULES = ("hub.amdwin", "hub.wingpu", "hub.minipanel", "hub.recyclebin", "hub.removal", "hub.cleanup", "hub.history", "hub.shortcut", "hub.specs",
           "hub.sensorsetup", "hub.olddata", "hub.bringover", "hub.instance", "hub.tray", "hub.winperf", "hub.zst", "compression.zstd", "psutil", "pythoncom", "win32pdh", "win32com.client",
           "win32com.server.exception", "win32com.server.policy", "win32com.shell.shell", "win32com.propsys.propsys")
LINUX_MODULES = ("hub.amdgpu", "hub.autostart", "hub.cleanup", "hub.gnomekeys", "hub.history", "hub.hwmon", "hub.installed", "hub.journal",
                 "hub.linux", "hub.linuxmini", "hub.linuxtray", "hub.removal", "hub.single", "hub.specs", "hub.trash", "hub.udisks",
                 "hub.zst", "gi.repository.Gio", "psutil", "zstandard")
BESIDE = ("tools\\get-sensors.ps1", "tools\\setup-sensors.ps1", "tools\\sensor-reader.ps1", "LICENSE",
          "THIRD-PARTY-NOTICES.md", "licenses\\Python.txt", "README.md", "READ ME FIRST.txt")


def _modules():
    for name in LINUX_MODULES if LINUX else MODULES:
        importlib.import_module(name)


def _files():
    missing = [p for p in BESIDE if not os.path.isfile(os.path.join(ROOT, p))]
    missing += [p for p in ("praetorium.ico", "praetorium-running.ico")
                if not os.path.isfile(os.path.join(CODE, "assets", p))]
    assert not missing, "missing " + ", ".join(missing)
    assert writable(DATA), "its data folder can't be written to"


def _wmi():
    from .winperf import WindowsSource
    assert isinstance(WindowsSource().fixed(), dict)


def _saved():
    """Settings and profiles come back as they were saved."""
    from . import settings
    from .profiles import Profile, ProfileStore
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "s.json")
        settings.save({"gpu_alert_temp_c": 77}, path)
        assert settings.load(path)["gpu_alert_temp_c"] == 77
        store = ProfileStore(os.path.join(tmp, "p.json"))
        store.upsert(Profile(name="Check"))
        assert ProfileStore(store.path).saved[0].name == "Check"


def _old_data():
    """An older data folder can be brought to its new place."""
    from . import olddata
    with tempfile.TemporaryDirectory() as tmp:
        old, home = os.path.join(tmp, "old", "data"), os.path.join(tmp, "Praetorium")
        os.makedirs(os.path.join(old, "logs"))
        with open(os.path.join(old, "logs", "hub-gpu-2026-01-02.csv"), "wb") as f:
            f.write(b"time\r\n")
        assert olddata.decide(home, os.path.dirname(old), list) == ("bring", old)
        olddata.bring(old, home)
        assert olddata.is_data(home) and olddata.is_data(old)


def _shortcuts():
    from . import shortcut
    with tempfile.TemporaryDirectory() as desk, tempfile.TemporaryDirectory() as start:
        path = shortcut.create(desk, start)
        assert shortcut.starts_this(path), "wrong target"
        shortcut.set_startup(True, start)
        assert shortcut.startup_on(start)
        shortcut.set_startup(False, start)
        assert not os.listdir(start)


def _children():
    """Programs started from here look for their DLLs in their own folders, not in _internal."""
    import ctypes
    buffer = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetDllDirectoryW(1024, buffer)
    assert not buffer.value, "programs started from it would load DLLs from _internal"
    subprocess.run([os.path.join(os.environ["SystemRoot"], "System32", "cmd.exe"), "/c", "exit 0"], check=True,
                   timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)


def problems():
    """What is wrong, as a list of texts."""
    checks = [_modules, _saved] if LINUX else [_modules, _saved, _old_data, _shortcuts, _wmi]
    if FROZEN:
        checks += [_files, _children]
    wrong = []
    for check in checks:
        try:
            check()
        except Exception as e:
            wrong.append(f"{check.__name__.strip('_')}: {type(e).__name__}: {e}")
    return wrong
