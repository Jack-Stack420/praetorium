"""What Windows says about the hardware, read-only and without admin: PDH counters, psutil, two
kernel32 / psapi calls, one ntdll process listing and, once, WMI. Nothing is installed and nothing
is changed. Only program (exe) names are read: never command lines, window titles, serial numbers.

WindowsSource is what hardware.HardwareMonitor reads from; tests give it a fake one.
All sizes are bytes, all rates bytes per second.
"""
import ctypes
import re
import socket
from ctypes import wintypes

import psutil
import win32pdh

PDH_DOUBLE_NOCAP = win32pdh.PDH_FMT_DOUBLE | 0x8000  # "% Processor Performance" goes above 100
CPU_PERF = r"\Processor Information(_Total)\% Processor Performance"
CPU_BASE = r"\Processor Information(_Total)\Processor Frequency"  # the base clock, in MHz
SINGLE = {  # name -> counter
    "perf": CPU_PERF,
    "base": CPU_BASE,
    "modified": r"\Memory\Modified Page List Bytes",
    "standby_normal": r"\Memory\Standby Cache Normal Priority Bytes",
    "standby_reserve": r"\Memory\Standby Cache Reserve Bytes",
    "standby_core": r"\Memory\Standby Cache Core Bytes",
    "pagefile_pct": r"\Paging File(_Total)\% Usage",
}
CACHED = ("modified", "standby_normal", "standby_reserve", "standby_core")  # Task Manager's "Cached"
DISKS = {
    "idle": r"\PhysicalDisk(*)\% Idle Time",
    "read": r"\PhysicalDisk(*)\Disk Read Bytes/sec",
    "write": r"\PhysicalDisk(*)\Disk Write Bytes/sec",
}
DISK_NAME = re.compile(r"^(\d+)((?: [A-Z]:)*)$")  # "0 C:", "1 D: E:"; "_Total" is skipped
MEMORY_TYPES = {20: "DDR", 21: "DDR2", 24: "DDR3", 26: "DDR4", 34: "DDR5", 35: "LPDDR5"}
MEDIA_TYPES = {3: "HDD", 4: "SSD"}
VIRTUAL = ("vethernet", "vmware", "virtualbox", "loopback", "local area connection*", "bluetooth", "vpn",
           "tailscale", "wireguard", "openvpn", "hyper-v")


class _PerformanceInfo(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD)] + [(name, ctypes.c_size_t) for name in (
        "CommitTotal", "CommitLimit", "CommitPeak", "PhysicalTotal", "PhysicalAvailable", "SystemCache",
        "KernelTotal", "KernelPaged", "KernelNonpaged", "PageSize")] + [
        ("HandleCount", wintypes.DWORD), ("ProcessCount", wintypes.DWORD), ("ThreadCount", wintypes.DWORD)]


class _UnicodeString(ctypes.Structure):
    _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]


class _ProcessInfo(ctypes.Structure):
    """The start of SYSTEM_PROCESS_INFORMATION (64-bit); the rest of each entry isn't needed."""
    _fields_ = [("NextEntryOffset", wintypes.ULONG), ("NumberOfThreads", wintypes.ULONG),
                ("WorkingSetPrivateSize", ctypes.c_longlong), ("HardFaultCount", wintypes.ULONG),
                ("NumberOfThreadsHighWatermark", wintypes.ULONG), ("CycleTime", ctypes.c_ulonglong),
                ("CreateTime", ctypes.c_longlong), ("UserTime", ctypes.c_longlong),
                ("KernelTime", ctypes.c_longlong), ("ImageName", _UnicodeString),
                ("BasePriority", wintypes.LONG), ("UniqueProcessId", ctypes.c_void_p),
                ("InheritedFromUniqueProcessId", ctypes.c_void_p), ("HandleCount", wintypes.ULONG),
                ("SessionId", wintypes.ULONG), ("UniqueProcessKey", ctypes.c_void_p),
                ("PeakVirtualSize", ctypes.c_size_t), ("VirtualSize", ctypes.c_size_t),
                ("PageFaultCount", wintypes.ULONG), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t)]


def process_list():
    """[(pid, exe name, start time as Windows counts it, CPU seconds, private working set, working set)]
    for every process, from one system call (psutil needs a quarter second of CPU for the same on 300).
    Names and the working set are what psutil gives as name() and memory_info().rss."""
    query = ctypes.WinDLL("ntdll").NtQuerySystemInformation
    query.restype = ctypes.c_long
    size = wintypes.ULONG(1 << 19)
    for _ in range(6):
        buffer = ctypes.create_string_buffer(size.value)
        needed = wintypes.ULONG()
        status = query(5, buffer, size, ctypes.byref(needed))  # 5 = SystemProcessInformation
        if status == 0:
            break
        if status & 0xFFFFFFFF != 0xC0000004:  # not "buffer too small"
            raise OSError(f"NtQuerySystemInformation failed (0x{status & 0xFFFFFFFF:08x})")
        size = wintypes.ULONG(needed.value + (1 << 16))
    else:
        raise OSError("NtQuerySystemInformation kept asking for more room")
    out, offset = [], 0
    while True:
        p = _ProcessInfo.from_buffer(buffer, offset)
        pid = p.UniqueProcessId or 0
        name = p.ImageName
        text = ctypes.wstring_at(name.Buffer, name.Length // 2) if name.Buffer else "?"
        if not pid:  # it has no image name
            text = "System Idle Process"
        out.append((pid, text, p.CreateTime, (p.UserTime + p.KernelTime) / 1e7, p.WorkingSetPrivateSize,
                    p.WorkingSetSize))
        if not p.NextEntryOffset:
            return out
        offset += p.NextEntryOffset


def thread_kinds():
    """For each logical processor ("P" | "E" | "", core number from 0), in Windows' order; "" when
    all cores are the same kind. [] if Windows won't say."""
    get = ctypes.windll.kernel32.GetLogicalProcessorInformationEx
    length = wintypes.DWORD(0)
    get(0, None, ctypes.byref(length))  # 0 = RelationProcessorCore
    buffer = ctypes.create_string_buffer(length.value)
    if not length.value or not get(0, buffer, ctypes.byref(length)):
        return []
    data, offset, cores = buffer.raw, 0, []
    while offset < length.value:
        size = int.from_bytes(data[offset + 4:offset + 8], "little")
        efficiency = data[offset + 9]
        mask = int.from_bytes(data[offset + 32:offset + 40], "little")
        group = int.from_bytes(data[offset + 40:offset + 42], "little")
        cores.append((efficiency, [group * 64 + bit for bit in range(64) if mask >> bit & 1]))
        offset += size
    return kinds_from_cores(cores)


def kinds_from_cores(cores):
    """cores: (efficiency class, [logical processors]). The higher class is the performance cores."""
    top = max((c for c, _ in cores), default=0)
    hybrid = len({c for c, _ in cores}) > 1
    found, counts = {}, {}
    for efficiency, threads in sorted(cores, key=lambda c: c[1][:1]):
        kind = ("P" if efficiency == top else "E") if hybrid else ""
        number = counts.get(kind, 0)
        counts[kind] = number + 1
        for thread in threads:
            found[thread] = (kind, number)
    return [found.get(i, ("", 0)) for i in range(len(found))]


def pick_adapter(stats, physical):
    """The adapter to show: stats {name: (up, speed)}, physical {connection name: description} from
    WMI (empty until it has answered). A connected wired one first."""
    def real(name):
        if physical:
            return name in physical
        return not any(word in name.lower() for word in VIRTUAL)

    names = [n for n in stats if real(n)]
    names.sort(key=lambda n: (not stats[n][0], "ethernet" not in n.lower(), n))
    return names[0] if names else None


class WindowsSource:
    def __init__(self):
        self.query = None
        self.handles = {}
        self._build()
        psutil.cpu_percent(percpu=True)  # the first reading counts from here

    def _build(self):
        if self.query is not None:
            try:
                win32pdh.CloseQuery(self.query)
            except Exception:
                pass
        self.query = win32pdh.OpenQuery()
        self.handles = {}
        for name, path in list(SINGLE.items()) + list(DISKS.items()):
            try:
                self.handles[name] = win32pdh.AddEnglishCounter(self.query, path)
            except Exception:
                self.handles[name] = None
        try:
            win32pdh.CollectQueryData(self.query)  # rates need an earlier sample to compare with
        except Exception:
            pass

    def rebuild(self):
        """After a drive came or went: wildcard counters only see the drives there when added."""
        self._build()

    def _value(self, name):
        try:
            return win32pdh.GetFormattedCounterValue(self.handles[name], PDH_DOUBLE_NOCAP)[1]
        except Exception:  # no such counter, or no second sample yet
            return None

    def _array(self, name):
        try:
            return win32pdh.GetFormattedCounterArray(self.handles[name], win32pdh.PDH_FMT_DOUBLE)
        except Exception:
            return {}

    # ---- once a second
    def counters(self):
        """The PDH side: {"perf", "base", "cached", "pagefile_pct", "disks"}; None where unknown."""
        win32pdh.CollectQueryData(self.query)
        cached = [self._value(n) for n in CACHED]
        idle, read, write = self._array("idle"), self._array("read"), self._array("write")
        disks = {}
        for instance, value in idle.items():
            found = DISK_NAME.match(instance)
            if found:
                disks[int(found.group(1))] = {
                    "letters": found.group(2).split(), "busy": max(0.0, min(100.0, 100 - value)),
                    "read": read.get(instance), "write": write.get(instance)}
        return {"perf": self._value("perf"), "base": self._value("base"),
                "cached": None if None in cached else sum(cached),
                "pagefile_pct": self._value("pagefile_pct"), "disks": disks}

    def per_thread(self):
        return psutil.cpu_percent(percpu=True)

    def performance(self):
        """Counts and memory from GetPerformanceInfo."""
        info = _PerformanceInfo()
        info.cb = ctypes.sizeof(info)
        if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(info), info.cb):
            raise OSError("GetPerformanceInfo failed")
        page = info.PageSize
        return {"total": info.PhysicalTotal * page, "available": info.PhysicalAvailable * page,
                "commit": info.CommitTotal * page, "commit_limit": info.CommitLimit * page,
                "processes": info.ProcessCount, "threads": info.ThreadCount, "handles": info.HandleCount}

    def net_counters(self):
        """{adapter: (bytes received, bytes sent)} since Windows started."""
        return {n: (c.bytes_recv, c.bytes_sent) for n, c in psutil.net_io_counters(pernic=True).items()}

    # ---- now and then
    processes = staticmethod(process_list)

    def pagefile_total(self):
        return psutil.swap_memory().total

    def volumes(self):
        """The drive letters with a file system, e.g. ["C:", "D:"]."""
        return sorted(p.device[:2] for p in psutil.disk_partitions() if p.fstype)

    def space(self, letters):
        """{letter: (total, free)}; a drive that won't say is left out."""
        found = {}
        for letter in letters:
            try:
                usage = psutil.disk_usage(letter + "\\")
            except OSError:
                continue
            found[letter] = (usage.total, usage.free)
        return found

    def adapters(self):
        """{adapter: {"up", "speed" (Mbit/s), "ip" (IPv4 or None)}}"""
        addresses = psutil.net_if_addrs()
        return {name: {"up": s.isup, "speed": s.speed,
                       "ip": next((a.address for a in addresses.get(name, []) if a.family == socket.AF_INET), None)}
                for name, s in psutil.net_if_stats().items()}

    def boot_time(self):
        return psutil.boot_time()

    # ---- once
    def cores(self):
        return thread_kinds()

    def fixed(self):
        """Names that don't change, from WMI (a second or two: call it off the sampling thread).
        Whatever can't be read is simply missing."""
        import gc

        import pythoncom

        pythoncom.CoInitialize()
        try:
            return _wmi_names()
        finally:
            gc.collect()  # every WMI object must be let go before COM is closed
            pythoncom.CoUninitialize()


    def drive_health(self):
        """{drive number: MSFT_PhysicalDisk.HealthStatus} (0 healthy, 1 warning, 2 unhealthy, 5 unknown).
        Needs no admin. Call it off the sampling thread."""
        def read():
            import win32com.client
            storage = win32com.client.GetObject(r"winmgmts:root\Microsoft\Windows\Storage")
            return {int(d.DeviceId): int(d.HealthStatus)
                    for d in storage.ExecQuery("SELECT DeviceId, HealthStatus FROM MSFT_PhysicalDisk")
                    if d.HealthStatus is not None}
        return _with_com(read)

    def specs(self):
        """specs.read(): the PC's parts, once (a second or two)."""
        from .specs import read
        return _with_com(read)

    def displays(self):
        """specs.displays(): call it on a thread of its own."""
        from .specs import displays
        return displays()


def _with_com(read):
    import gc

    import pythoncom

    pythoncom.CoInitialize()
    try:
        return read()
    finally:
        gc.collect()  # every WMI object must be let go before COM is closed
        pythoncom.CoUninitialize()


def _wmi_names():
    import win32com.client

    found = {}
    cimv2 = win32com.client.GetObject(r"winmgmts:root\cimv2")

    def rows(query, wmi=None):
        return list((wmi or cimv2).ExecQuery(query))

    def attempt(key, read):
        try:
            found[key] = read()
        except Exception:  # this one stays unknown
            pass

    attempt("cpu_name", lambda: rows("SELECT Name FROM Win32_Processor")[0].Name.strip())
    attempt("modules", lambda: [
        {"size": int(m.Capacity), "speed": m.ConfiguredClockSpeed or m.Speed,
         "type": MEMORY_TYPES.get(m.SMBIOSMemoryType, ""), "maker": (m.Manufacturer or "").strip(),
         "part": (m.PartNumber or "").strip(), "slot": (m.DeviceLocator or "").strip()}
        for m in rows("SELECT Capacity, ConfiguredClockSpeed, Speed, SMBIOSMemoryType, Manufacturer, "
                      "PartNumber, DeviceLocator FROM Win32_PhysicalMemory")])
    attempt("slots", lambda: sum(a.MemoryDevices for a in rows(
        "SELECT MemoryDevices FROM Win32_PhysicalMemoryArray")))
    attempt("disks", lambda: {
        int(d.Index): {"model": (d.Model or "").strip(), "size": int(d.Size or 0), "kind": ""}
        for d in rows("SELECT Index, Model, Size FROM Win32_DiskDrive")})

    def add_media():
        storage = win32com.client.GetObject(r"winmgmts:root\Microsoft\Windows\Storage")
        for d in rows("SELECT DeviceId, MediaType FROM MSFT_PhysicalDisk", storage):
            disk = found.get("disks", {}).get(int(d.DeviceId))
            if disk:
                disk["kind"] = MEDIA_TYPES.get(d.MediaType, "")

    try:
        add_media()
    except Exception:  # then the tab leaves out SSD / HDD
        pass
    attempt("adapters", lambda: {
        a.NetConnectionID: (a.Name or "").strip() for a in rows(
            "SELECT NetConnectionID, Name FROM Win32_NetworkAdapter WHERE PhysicalAdapter=TRUE")
        if a.NetConnectionID and not any(w in (a.Name or "").lower() for w in VIRTUAL)})
    return found
