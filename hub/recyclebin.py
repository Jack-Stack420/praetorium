"""Moving files and folders to the Windows Recycle Bin, and never deleting them for good.

Windows' own file operation deletes for good, without a word, what it can't put in the bin. So two
guards: problem() refuses beforehand (no bin on the drive, turned off, too big, a path too long, a
file in use), and move() stops any item that Windows says it is not going to recycle.
"""
import ctypes
import os
from ctypes import wintypes

from . import library

LONGEST = 259  # characters in a path the bin can take
FIXED = 3  # GetDriveTypeW: a drive that is built in (removable and network ones have no bin to count on)
BITBUCKET = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume"
POLICIES = r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer"
# IFileOperation: no windows of its own, undoable, to the Recycle Bin, give up at the first failure
FOF_NO_UI, FOF_ALLOWUNDO, FOFX_RECYCLEONDELETE, FOFX_EARLYFAILURE = 0x0614, 0x0040, 0x00080000, 0x00100000
RECYCLE = FOF_NO_UI | FOF_ALLOWUNDO | FOFX_RECYCLEONDELETE | FOFX_EARLYFAILURE
TSF_RECYCLE = 0x80  # PreDeleteItem: this item is going to the bin


# ---- what Windows says about the drive and its bin
def volume(path):
    """(the drive's root, its type, its {guid})."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    root, name = ctypes.create_unicode_buffer(1024), ctypes.create_unicode_buffer(100)
    if not kernel32.GetVolumePathNameW(path, root, len(root)):
        raise ctypes.WinError(ctypes.get_last_error())
    kind = kernel32.GetDriveTypeW(root.value)
    guid = ""
    if kernel32.GetVolumeNameForVolumeMountPointW(root.value, name, len(name)) and "{" in name.value:
        guid = name.value[name.value.index("{"):name.value.index("}") + 1]
    return root.value, kind, guid


def _value(hive, key, name):
    import winreg
    try:
        with winreg.OpenKey(getattr(winreg, hive), key) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def bin_settings(guid):
    """(bytes the drive's bin holds, whether it deletes at once), or None if Windows hasn't said."""
    key = BITBUCKET + "\\" + guid
    capacity = _value("HKEY_CURRENT_USER", key, "MaxCapacity")  # in MB
    if not guid or capacity is None:
        return None
    return capacity * 1024 ** 2, bool(_value("HKEY_CURRENT_USER", key, "NukeOnDelete"))


def turned_off():
    """Whether a policy stops the bin being used."""
    return any(_value(hive, POLICIES, "NoRecycleFiles") for hive in ("HKEY_CURRENT_USER", "HKEY_LOCAL_MACHINE"))


def bin_bytes(root):
    """What is in that drive's bin now, or None."""
    class Info(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("size", ctypes.c_int64), ("items", ctypes.c_int64)]

    info = Info(ctypes.sizeof(Info))
    return info.size if ctypes.windll.shell32.SHQueryRecycleBinW(root, ctypes.byref(info)) == 0 else None


def in_use(path):
    """Whether a program has the file open (it could then be moved only in part, or not at all)."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    # read and delete access, shared with nobody; a link is opened itself, not what it points to
    handle = kernel32.CreateFileW(path, 0x80010000, 0, None, 3, 0x00200000, None)
    if handle == wintypes.HANDLE(-1).value:
        return True
    kernel32.CloseHandle(handle)
    return False


def _files(item):
    if os.path.isdir(item) and not os.path.islink(item):
        for base, dirs, names in os.walk(item):
            yield from (os.path.join(base, n) for n in dirs + names)
    yield item


def problem(items):
    """Why these can't all go to the Recycle Bin, or "". Asked before anything is moved."""
    try:
        import win32com.shell.shell  # noqa: F401
    except ImportError:
        return "pywin32 isn't installed, so Praetorium can't use the Recycle Bin."
    if turned_off():
        return "Windows is set not to use the Recycle Bin."
    sizes = {}  # drive root -> (guid, bytes)
    for item in items:
        for path in _files(item):
            if len(path) > LONGEST:
                return f"A file's path is too long for the Recycle Bin:\n{path}"
            root, kind, guid = volume(path)
            if kind != FIXED:
                return f"{root} has no Recycle Bin Praetorium can count on (it is not a built-in drive)."
            size = 0
            if os.path.isfile(path) and not os.path.islink(path):
                size = os.path.getsize(path)
                if in_use(path):
                    return f"A program has this file open:\n{path}"
            sizes[root] = guid, sizes.get(root, ("", 0))[1] + size
    for root, (guid, size) in sizes.items():
        known, held = bin_settings(guid), bin_bytes(root)
        if known is None or held is None:
            return (f"Windows doesn't say how big the Recycle Bin on {root} is. Open the Recycle Bin's Properties, "
                    "press OK, then try again.")
        capacity, nuke = known
        if nuke:
            return f"The Recycle Bin on {root} is set to delete files at once."
        if size + held > capacity:
            # when full, Windows makes room by deleting older things for good
            return (f"Too big for the Recycle Bin on {root}: {library.size_text(size)} to move, "
                    f"{library.size_text(held)} already in it, and it holds {library.size_text(capacity)}.")
    return ""


def move(paths, flags=RECYCLE):
    """Move each path to the Recycle Bin. Raises if Windows fails or won't recycle one; it is then not
    deleted. (`flags` is only for the test of that.)"""
    import pythoncom
    from win32com.server.exception import COMException
    from win32com.server.policy import DesignatedWrapPolicy
    from win32com.shell import shell

    class Sink(DesignatedWrapPolicy):
        _com_interfaces_ = [shell.IID_IFileOperationProgressSink]
        _public_methods_ = ["StartOperations", "FinishOperations", "PreRenameItem", "PostRenameItem",
                            "PreMoveItem", "PostMoveItem", "PreCopyItem", "PostCopyItem", "PreDeleteItem",
                            "PostDeleteItem", "PreNewItem", "PostNewItem", "UpdateProgress", "ResetTimer",
                            "PauseTimer", "ResumeTimer"]

        def __init__(self):
            self._wrap_(self)
            self.stopped = False

        def PreDeleteItem(self, item_flags, item):
            if not item_flags & TSF_RECYCLE:  # Windows is about to delete it for good
                self.stopped = True
                raise COMException(scode=-2147467259)  # E_FAIL: don't

        def _nothing(self, *args):
            pass

        StartOperations = FinishOperations = PreRenameItem = PostRenameItem = PreMoveItem = _nothing
        PostMoveItem = PreCopyItem = PostCopyItem = PostDeleteItem = PreNewItem = PostNewItem = _nothing
        UpdateProgress = ResetTimer = PauseTimer = ResumeTimer = _nothing

    pythoncom.CoInitialize()
    try:
        operation = pythoncom.CoCreateInstance(shell.CLSID_FileOperation, None, pythoncom.CLSCTX_ALL,
                                               shell.IID_IFileOperation)
        operation.SetOperationFlags(flags)
        sink = Sink()
        wrapped = pythoncom.WrapObject(sink, shell.IID_IFileOperationProgressSink)
        for path in paths:
            operation.DeleteItem(shell.SHCreateItemFromParsingName(path, None, shell.IID_IShellItem), wrapped)
        try:
            operation.PerformOperations()
        except pythoncom.com_error as e:
            raise OSError("Windows would have deleted it for good, so it was left." if sink.stopped else
                          f"Windows couldn't move it to the Recycle Bin ({e.hresult & 0xffffffff:#010x}).") from None
        if sink.stopped or operation.GetAnyOperationsAborted():
            raise OSError("Windows would not move everything to the Recycle Bin.")
    finally:
        operation = wrapped = None  # let go before COM is closed for this thread
        pythoncom.CoUninitialize()
