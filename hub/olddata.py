"""Brings the data folder of an earlier Praetorium.exe to where it is kept now (where.HOME). No Tk: what is asked
and shown is in bringover.py, and only the packaged program comes here at all.

Up to 0.9.0 the data was in data\\ beside Praetorium.exe. At a start, before anything else is loaded:

  * HOME has no data, data\\ beside the program has: it is brought over.
  * HOME has no data and neither has the program's folder: an earlier Praetorium is looked for where one can be
    known for sure (candidates()), and bringing its data over is offered, once.
  * HOME has data, and there is a data\\ beside the program that was never asked about, or was used since:
    using that one instead is offered. HOME is then renamed, never deleted or mixed. So putting an old data folder
    beside Praetorium.exe is the way to bring over any other.

bring() copies to HOME-moving, reads every copy back and compares it, looks that the old folder didn't change
meanwhile, and only then renames the copy to HOME. The old folder is only read. Interrupted at any point,
nothing counts as brought over and the next start does it again (or only the renaming, if that was all
that was left).
"""
import ctypes
import datetime as dt
import hashlib
import json
import os
import shutil
import stat
import time
import zlib

from .where import RECORD

# where.RECORD, in HOME: {"from", "last_used", "complete", "seen": {data folder: last used}}
PIECE = 1 << 20
SPARE = 200 << 20  # bytes to leave free on the drive
EXE = "Praetorium.exe"


class Problem(Exception):
    """Why the data couldn't be brought over, as a text for the user."""


class Running(Problem):
    """The Praetorium the data belongs to is open."""


def _long(path):
    """The form Windows takes for paths over 260 characters too (a browser profile has deep ones)."""
    path = os.path.abspath(path)
    return path if path.startswith("\\\\") else "\\\\?\\" + path


def _key(folder):
    return os.path.normcase(os.path.realpath(folder))


# ---- what there is
def is_data(folder):
    """True for a folder Praetorium has kept its files in."""
    if any(os.path.isfile(os.path.join(folder, n)) for n in ("hub-settings.json", "profiles.json")):
        return True
    try:
        return any(n.startswith("hub-") for n in os.listdir(os.path.join(folder, "logs")))
    except OSError:
        return False


def last_used(folder):
    """When a file of its top or its logs was last written, 0 if there is none."""
    newest = 0.0
    for place in (folder, os.path.join(folder, "logs")):
        try:
            with os.scandir(place) as found:
                newest = max([newest, *(e.stat().st_mtime for e in found if e.is_file() and e.name != RECORD)])
        except OSError:
            pass
    return newest


def read_record(home):
    try:
        with open(os.path.join(home, RECORD), encoding="utf-8") as f:
            found = json.load(f)
        return found if isinstance(found, dict) and isinstance(found.setdefault("seen", {}), dict) else {"seen": {}}
    except (OSError, ValueError):
        return {"seen": {}}


def _write_record(home, record):
    path = os.path.join(home, RECORD)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(record, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)


def remember(home, source):
    """Don't ask about `source` again unless it is used again. Makes HOME."""
    os.makedirs(home, exist_ok=True)
    record = read_record(home)
    record["seen"][_key(source)] = last_used(source)
    _write_record(home, record)


def _shortcut_targets():
    """What the Praetorium icons on the desktop and in the Startup folder start."""
    from . import shortcut
    found = []
    for folder in (shortcut.desktop_dir, shortcut.startup_dir):
        try:
            path = os.path.join(folder(), shortcut.NAME)
            if os.path.exists(path):
                found.append(shortcut._load(path).GetPath(shortcut.shell.SLGP_RAWPATH)[0])
        except Exception:  # pywin32 has errors of its own; then only the other places are looked at
            pass
    return found


def candidates(root, local_appdata, targets=_shortcut_targets):
    """The data folders of other Praetorium.exe on this PC, the last used first. Only where one is sure to be
    found: what the desktop and Startup icons start, the folders next to this program's own, and
    %LOCALAPPDATA%\\Programs\\Praetorium. The drives are not searched."""
    folders = [os.path.dirname(t) for t in targets() if os.path.basename(t).lower() == EXE.lower()]
    parent = os.path.dirname(os.path.abspath(root))
    try:
        with os.scandir(parent) as found:
            folders += [e.path for e in found if e.is_dir()]
    except OSError:
        pass
    if local_appdata:
        folders.append(os.path.join(local_appdata, "Programs", "Praetorium"))
    seen, good = {_key(root)}, []
    for folder in folders:
        data = os.path.join(folder, "data")
        if _key(folder) not in seen and os.path.isfile(os.path.join(folder, EXE)) and is_data(data):
            good.append(data)
        seen.add(_key(folder))
    return sorted(good, key=last_used, reverse=True)


def decide(home, root, find):
    """(what to do, data folder): "bring" it, "offer" to (HOME has no data), "swap" for HOME's data if the user
    says so, or (None, None). `find()` gives the candidates; it is called only if they matter."""
    beside, has = os.path.join(root, "data"), is_data(home)
    seen = read_record(home)["seen"]
    if _key(beside) != _key(home) and is_data(beside):
        if not has:
            return "bring", beside
        if last_used(beside) > seen.get(_key(beside), -1) + 2:
            return "swap", beside
    elif not has and not seen:
        found = find()
        if found:
            return "offer", found[0]
    return None, None


def in_use(source):
    """True if a Praetorium up to 0.9.0 that keeps its data in `source` is open: it holds a mutex named for its folder."""
    folder = os.path.dirname(os.path.abspath(source))
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenMutexW(0x00100000, False, f"Praetorium-{zlib.crc32(folder.lower().encode()):08x}")  # SYNCHRONIZE
    if handle:
        kernel.CloseHandle(handle)
    return bool(handle)


# ---- copying
def _listing(folder):
    """([folders], {file: (size, time written)}) under `folder`, by relative path. Refuses links in it: what is
    behind them is elsewhere."""
    folders, files, top = [], {}, _long(folder)

    def walk(rel):
        with os.scandir(os.path.join(top, rel) if rel else top) as found:
            for e in sorted(found, key=lambda e: e.name):
                info, path = e.stat(follow_symlinks=False), os.path.join(rel, e.name)
                if getattr(info, "st_reparse_tag", 0) in (stat.IO_REPARSE_TAG_SYMLINK, stat.IO_REPARSE_TAG_MOUNT_POINT):
                    raise Problem(f"\"{path}\" in it is a link to another place.")
                if e.is_dir(follow_symlinks=False):
                    folders.append(path)
                    walk(path)
                else:
                    info = os.stat(e.path)  # what a folder's listing says can be behind for a file just written
                    files[path] = info.st_size, info.st_mtime_ns
    walk("")
    return folders, files


def _hash(path, step=None):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while piece := f.read(PIECE):
            digest.update(piece)
            if step:
                step(len(piece))
    return digest.digest()


def _copy(a, b, written, step):
    """Copy a file, on the drive when this returns, and compare what can be read back."""
    digest = hashlib.sha256()
    with open(a, "rb") as f, open(b, "wb") as g:
        while piece := f.read(PIECE):
            g.write(piece)
            digest.update(piece)
            step(len(piece))
        g.flush()
        os.fsync(g.fileno())
    os.utime(b, ns=(written, written))  # History goes by the times of the server logs
    if _hash(b, step) != digest.digest():
        raise Problem(f"The copy of \"{os.path.basename(a)}\" isn't the same as the file.")


def _work_folder(home):
    """A new, empty folder beside HOME for the copy. What an interrupted start left there (only copies) goes."""
    for i in range(1, 100):
        path = f"{home}-moving" + (f"-{i}" if i > 1 else "")
        if os.path.isfile(os.path.join(path, RECORD)):
            shutil.rmtree(_long(path), ignore_errors=True)
        try:
            os.makedirs(path)
            return path
        except FileExistsError:  # not ours, or it can't be removed
            continue
    raise Problem("There is no free name for the copy.")


def _rename(a, b):
    """A virus scanner may hold a new file for a moment."""
    for last in (False,) * 10 + (True,):
        try:
            return os.rename(a, b)
        except PermissionError:
            if last:
                raise
            time.sleep(0.3)


def _put(work, home):
    """The finished copy becomes HOME. Data already there is renamed first; returns its new path, or None."""
    kept = None
    if os.path.isdir(home):
        try:
            os.rmdir(home)  # works only if it is empty
        except OSError:
            kept = f"{home} (kept {dt.datetime.now():%Y-%m-%d %H%M%S})"
            _rename(home, kept)
    try:
        _rename(work, home)
    except OSError:
        if kept:
            _rename(kept, home)
        raise
    return kept


def finish(home):
    """If a start was interrupted when only the renaming was left, do that. HOME is as it was otherwise."""
    work = f"{home}-moving"
    record = read_record(work)
    source = record.get("from")
    if (not record.get("complete") or os.path.exists(home) or not isinstance(source, str)
            or last_used(source) > record.get("last_used", 0)):  # used again since: copy it anew
        return False
    _put(work, home)
    return True


def bring(source, home, progress=lambda done, total: None):
    """Copy the data folder `source` to HOME (see the top). Returns the new path of the data HOME had, or None.
    Raises Problem (or Running); then HOME and `source` are as they were."""
    if in_use(source):
        raise Running("It belongs to a Praetorium that is still open.")
    work = None
    try:
        used = last_used(source)
        folders, files = _listing(source)
        total = sum(size for size, _ in files.values())
        if shutil.disk_usage(os.path.dirname(home)).free < total + SPARE:
            raise Problem(f"It needs {(total + SPARE) / 2 ** 20:,.0f} MB of free space on the drive.")
        work = _work_folder(home)
        record = {"from": os.path.abspath(source), "last_used": used, "complete": False,
                  "seen": {**read_record(home)["seen"], _key(source): used}}
        _write_record(work, record)
        for path in folders:
            os.makedirs(_long(os.path.join(work, path)), exist_ok=True)
        done = 0

        def step(count):
            nonlocal done
            done += count
            progress(done, 2 * total)  # written, and read back

        for path, (_, written) in files.items():
            if path != RECORD:
                _copy(_long(os.path.join(source, path)), _long(os.path.join(work, path)), written, step)
        if in_use(source) or _listing(source) != (folders, files):
            raise Running("It was changed while it was being copied.")
        _write_record(work, {**record, "complete": True})
        return _put(work, home)
    except (OSError, Problem) as e:
        if work:
            shutil.rmtree(_long(work), ignore_errors=True)
        if isinstance(e, Problem):
            raise
        name = os.path.basename(e.filename) if isinstance(e.filename, str) else ""
        raise Problem(f"{e.strerror or type(e).__name__}{f' ({name})' if name else ''}.") from e
