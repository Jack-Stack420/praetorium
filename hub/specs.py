"""PC specs for the Hardware tab's Specs page (no Tk; read only).

read() asks WMI once (call it off the sampling thread, with COM started: winperf.WindowsSource.specs);
displays() when the page opens (WindowsSource.displays). lines() makes the page and the Copy text from
those and from what the Hub already reads (RAM sticks, core kinds, the GPU's details).

Never read or shown: serial numbers, MAC or IP addresses, the Windows user or PC name. Every WMI query
names its fields, so none of those is even fetched.
"""
import ctypes

from .hwtext import battery, decimal_amount
from .system import say
from .tabtext import gpu_memory

BUS = {1: "SCSI", 3: "ATA", 6: "Fibre Channel", 7: "USB", 8: "RAID", 9: "iSCSI", 10: "SAS", 11: "SATA",
       12: "SD", 13: "MMC", 17: "NVMe"}
MEDIA = {3: "HDD", 4: "SSD"}
DASH = "-"


def read():
    """{"cpu": {"name", "cores", "threads", "base_mhz"}, "board": {"maker", "model"}, "bios": {"maker",
    "version", "date"}, "os": {"name", "release", "version", "build"}, "drives": [{"number", "model",
    "size", "kind", "bus"}]}. A part that can't be read is missing."""
    import win32com.client

    found = {}
    cimv2 = win32com.client.GetObject(r"winmgmts:root\cimv2")

    def rows(query, wmi=None):
        return list((wmi or cimv2).ExecQuery(query))

    def attempt(key, read_it):
        try:
            found[key] = read_it()
        except Exception:  # this one stays unknown
            pass

    def text(value):
        return str(value or "").strip()

    def cpu():
        c = rows("SELECT Name, NumberOfCores, NumberOfLogicalProcessors, MaxClockSpeed FROM Win32_Processor")[0]
        return {"name": text(c.Name), "cores": c.NumberOfCores, "threads": c.NumberOfLogicalProcessors,
                "base_mhz": c.MaxClockSpeed}

    def board():
        b = rows("SELECT Manufacturer, Product FROM Win32_BaseBoard")[0]
        return {"maker": text(b.Manufacturer), "model": text(b.Product)}

    def bios():
        b = rows("SELECT Manufacturer, SMBIOSBIOSVersion, ReleaseDate FROM Win32_BIOS")[0]
        date = text(b.ReleaseDate)[:8]
        return {"maker": text(b.Manufacturer), "version": text(b.SMBIOSBIOSVersion),
                "date": f"{date[:4]}-{date[4:6]}-{date[6:8]}" if date.isdigit() else ""}

    def system():
        o = rows("SELECT Caption, Version, BuildNumber FROM Win32_OperatingSystem")[0]
        out = {"name": text(o.Caption), "version": text(o.Version), "build": text(o.BuildNumber), "release": ""}
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
                out["release"] = text(winreg.QueryValueEx(k, "DisplayVersion")[0])
                out["build"] += f".{winreg.QueryValueEx(k, 'UBR')[0]}"
        except OSError:
            pass
        return out

    def drives():
        out = {int(d.Index): {"number": int(d.Index), "model": text(d.Model), "size": int(d.Size or 0),
                              "kind": "", "bus": ""}
               for d in rows("SELECT Index, Model, Size FROM Win32_DiskDrive")}
        try:
            storage = win32com.client.GetObject(r"winmgmts:root\Microsoft\Windows\Storage")
            for d in rows("SELECT DeviceId, MediaType, BusType FROM MSFT_PhysicalDisk", storage):
                drive = out.get(int(d.DeviceId))
                if drive:
                    drive["kind"], drive["bus"] = MEDIA.get(d.MediaType, ""), BUS.get(d.BusType, "")
        except Exception:  # then SSD / HDD and the bus are left out
            pass
        return [out[n] for n in sorted(out)]

    attempt("cpu", cpu)
    attempt("board", board)
    attempt("bios", bios)
    attempt("os", system)
    attempt("drives", drives)
    return found


# ---- displays
class _MonitorInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", ctypes.c_long * 4), ("rcWork", ctypes.c_long * 4),
                ("dwFlags", ctypes.c_ulong), ("szDevice", ctypes.c_wchar * 32)]


def displays():
    """[{"name", "width", "height", "hz", "scale" (%), "main"}], the main screen first. Names from
    WmiMonitorID (its UserFriendlyName only). Call on a thread of its own: it makes that thread DPI
    aware to read each screen's scaling."""
    import win32api

    user32 = ctypes.windll.user32
    try:
        user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2, this thread only
    except (AttributeError, OSError):
        pass
    names = _monitor_names()
    out = []
    for handle, _, _ in win32api.EnumDisplayMonitors():
        info = _MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        if not user32.GetMonitorInfoW(ctypes.c_void_p(int(handle)), ctypes.byref(info)):
            continue
        device = info.szDevice
        try:
            mode = win32api.EnumDisplaySettings(device, -1)  # ENUM_CURRENT_SETTINGS
            width, height, hz = mode.PelsWidth, mode.PelsHeight, mode.DisplayFrequency
        except Exception:
            width = height = hz = None
        dpi_x, dpi_y = ctypes.c_uint(), ctypes.c_uint()
        try:
            ok = ctypes.windll.shcore.GetDpiForMonitor(ctypes.c_void_p(int(handle)), 0, ctypes.byref(dpi_x),
                                                       ctypes.byref(dpi_y)) == 0
        except (AttributeError, OSError):
            ok = False
        name = ""
        try:
            interface = win32api.EnumDisplayDevices(device, 0, 1).DeviceID  # EDD_GET_DEVICE_INTERFACE_NAME
            name = names.get(_instance_key(interface), "")
        except Exception:
            pass
        out.append({"name": name, "width": width, "height": height, "hz": hz,
                    "scale": round(dpi_x.value * 100 / 96) if ok and dpi_x.value else None,
                    "main": bool(info.dwFlags & 1)})
    out.sort(key=lambda d: not d["main"])
    return out


def _instance_key(text):
    r"""The middle of a monitor's id, as both forms have it: "\\?\DISPLAY#VSC1234#5&1a&0&UID4352#{...}"
    and WMI's "DISPLAY\VSC1234\5&1a&0&UID4352_0" give "vsc1234\5&1a&0&uid4352"."""
    text = text.replace("#", "\\").lower()
    parts = [p for p in text.split("\\") if p and p not in ("?", ".")]
    if len(parts) >= 3 and parts[0] == "display":
        return f"{parts[1]}\\{parts[2].rsplit('_', 1)[0] if parts[2].count('_') else parts[2]}"
    return text


def _monitor_names():
    """{instance key: name} from WmiMonitorID's UserFriendlyName."""
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return {}
    pythoncom.CoInitialize()
    try:
        wmi = win32com.client.GetObject(r"winmgmts:root\wmi")
        out = {}
        for m in wmi.ExecQuery("SELECT InstanceName, UserFriendlyName FROM WmiMonitorID"):
            name = "".join(chr(c) for c in (m.UserFriendlyName or ()) if c).strip()
            if name:
                out[_instance_key(str(m.InstanceName))] = name
        return out
    except Exception:
        return {}
    finally:
        import gc
        gc.collect()
        pythoncom.CoUninitialize()


# ---- the page and Copy
def _size(n):
    """A drive's size, in the same decimal unit as the Drives page's written / read."""
    return decimal_amount(n) if n else DASH


def _ghz(mhz):
    return f"{mhz / 1000:.2f} GHz".replace("0 GHz", " GHz") if mhz else DASH


def cpu_lines(spec, cores, base_mhz=None):
    """`cores` is HardwareMonitor's [(kind, core)] per thread."""
    c = spec.get("cpu") or {}
    name = c.get("name") or DASH
    kinds = {}
    for kind, core in cores or []:
        kinds.setdefault(kind, set()).add(core)
    p, e = len(kinds.get("P", ())), len(kinds.get("E", ()))
    threads = len(cores) if cores else c.get("threads")
    counts = []
    if p or e:
        counts.append(f"{p} P-cores + {e} E-cores" if p and e else f"{p or e} cores")
    elif c.get("cores"):
        counts.append(f"{c['cores']} cores")
    if threads:
        counts.append(f"{threads} threads")
    base = c.get("base_mhz") or base_mhz
    if base:
        counts.append(f"base clock {_ghz(base)}")
    return [name, ", ".join(counts) or DASH]


def gpu_lines(detail, graphics=None):
    """`graphics` is machine.Graphics: one that can't be read is named here, with the reason."""
    if graphics and not graphics.live:
        return [graphics.name or "Unknown graphics chip", graphics.why, *_others(graphics)] if graphics.name or graphics.why \
            else ["No graphics chip found."]
    return _gpu(detail) + _others(graphics)


def _others(graphics):
    return [f"Also here, not read: {name}" for name in (graphics.others if graphics else ())]


def _gpu(detail):
    d = detail or {}
    if not d.get("name"):
        return [DASH]
    second = []
    if d.get("vram"):
        second.append(gpu_memory(d))
    if d.get("driver"):
        second.append(f"driver {d['driver']}")
    if d.get("pcie_max"):
        second.append(f"PCIe {pcie(*d['pcie_max'])} (most the card can use)")
    return [d["name"]] + ([", ".join(second)] if second else [])


def pcie(gen, width):
    return f"{gen}.0 x{width}"


def ram_lines(fixed):
    sticks = (fixed or {}).get("modules") or []
    if not sticks:
        return [DASH]
    total = sum(s["size"] for s in sticks)
    kinds = sorted({s["type"] for s in sticks if s["type"]})
    speeds = sorted({s["speed"] for s in sticks if s["speed"]})
    top = [f"{total / 1024 ** 3:.0f} GB"] + kinds + [f"{s:,} MT/s" for s in speeds]
    slots = fixed.get("slots")
    top.append(f"{len(sticks)} of {slots} slots used" if slots else f"{len(sticks)} sticks")
    lines = [", ".join(top)]
    for s in sticks:
        what = " ".join(x for x in (s.get("maker"), s.get("part")) if x)
        where = s.get("slot") or ""
        lines.append(f"{where + ': ' if where else ''}{s['size'] / 1024 ** 3:.0f} GB{' ' + what if what else ''}")
    return lines


def board_lines(spec):
    b, bios = spec.get("board") or {}, spec.get("bios") or {}
    model = " ".join(x for x in (b.get("maker"), b.get("model")) if x) or DASH
    if b.get("computer"):  # Linux tells the whole computer's name too
        model = f"{b['computer']} (board {b['model']})" if b.get("model") else b["computer"]
    version = bios.get("version")
    firmware = (f"BIOS {version}" + (f" ({bios['date']})" if bios.get("date") else "")) if version else "BIOS -"
    return [model, firmware]


def drive_lines(spec):
    drives = spec.get("drives")
    if not drives:
        return [DASH]
    return [f"Disk {d['number']}: {d['model'] or DASH}, {_size(d['size'])}"
            + "".join(f", {x}" for x in (d["kind"], d["bus"]) if x) for d in drives]


def os_lines(spec):
    o = spec.get("os") or {}
    if not o.get("name"):
        return [DASH]
    version = ", ".join(x for x in (f"version {o['release']}" if o.get("release") else "",
                                     f"build {o['build']}" if o.get("build") else "",
                                     f"kernel {o['kernel']}" if o.get("kernel") else "") if x)
    return [o["name"].replace("Microsoft ", "")] + ([version] if version else [])


def display_lines(screens):
    if screens is None:
        return ["reading…"]
    if not screens:
        return [DASH]
    out = []
    for i, s in enumerate(screens, 1):
        bits = []
        if s["width"] and s["height"]:
            bits.append(f"{s['width']} x {s['height']}")
        if s["hz"]:
            bits.append(f"{s['hz']} Hz")
        if s["scale"]:
            bits.append(f"{s['scale']} % scaling")
        if s["main"]:
            bits.append("main screen")
        out.append(f"{s['name'] or f'Screen {i}'}: " + (", ".join(bits) or DASH))
    return out


def sections(spec, fixed, cores, gpu_detail, screens, machine=None, latest=None):
    """[(heading, [lines])] for the page and the Copy text."""
    spec = spec or {}
    computer = []
    if machine and machine.laptop:
        charge = battery(latest or {})
        computer = [("Computer", ["Laptop" + (f", {charge}" if charge else "")])]
    return [("Processor", cpu_lines(spec, cores)), ("Graphics", gpu_lines(gpu_detail, machine and machine.graphics)),
            ("Memory", ram_lines(fixed)), ("Motherboard", board_lines(spec)), ("Drives", drive_lines(spec)),
            (say("Windows", "System"), os_lines(spec)), ("Displays", display_lines(screens))] + computer


def text(parts):
    """The plain text Copy puts on the clipboard."""
    return "\n".join(f"{head}: " + "\n  ".join(lines) for head, lines in parts)
