"""What this computer is: a laptop or a desktop, and which graphics it has. Looked up at every start, in this one
place; every layout reads `core.machine` and builds only the parts there are readings for. No Tk, read only.

graphics.state is
    LIVE         Praetorium can read it: the Graphics page, the GPU tiles and the memory split are there
    UNSUPPORTED  there is a graphics chip, but nothing here can read it: those parts are left out, and the Specs page
                 says why (graphics.why)
    NONE         no graphics chip: those parts are left out

What can be read: NVIDIA (gpu.Nvml, Windows and Linux) and AMD (amdgpu.AmdGpu on Linux, amdwin.AmdGpu on Windows). A reader
for more is a class with the methods of gpu.Nvml, handed out here as graphics.reader.

With more than one graphics chip one is shown, the others are named on the Specs page: a card of its own before the
processor's graphics; of an NVIDIA and an AMD card the one with more memory, NVIDIA if they are equal.
"""
import ctypes
import glob
import os
import re
from dataclasses import dataclass, field

from .system import LINUX, number, read

LIVE, UNSUPPORTED, NONE = "live", "unsupported", "none"
MAKERS = {"10de": "NVIDIA", "1002": "AMD", "8086": "Intel"}
LAPTOPS = {8, 9, 10, 11, 14, 30, 31, 32}  # SMBIOS chassis types: portable ... tablet, convertible, detachable


@dataclass
class Graphics:
    state: str = LIVE
    name: str = ""
    maker: str = ""
    builtin: bool = False  # part of the processor: its memory is a part of the system RAM
    why: str = ""  # UNSUPPORTED: what the Specs page says
    absent: tuple = ()  # readings this chip never gives, as named in gpu.Nvml.read()
    others: list = field(default_factory=list)  # names of further graphics chips
    reader: object = None  # makes the object GpuMonitor reads from; None: gpu.Nvml
    memory_mb: tuple = (0, 0)  # its own memory, and the system RAM it may use; (0, 0) for NVIDIA on Windows (nvidia-smi says)
    counters: object = None  # Windows: gives how its memory counters' names begin; None: there is only this one
    tells_shared: bool = True  # how much system RAM it uses can be read

    @property
    def live(self):
        return self.state == LIVE

    @property
    def memory_name(self):
        """VRAM is a card's own memory; a processor's graphics part only has a share of the system RAM."""
        return "GPU memory" if self.builtin else "GPU VRAM"

    @property
    def short_memory_name(self):
        return "GPU mem" if self.builtin else "VRAM"


@dataclass
class Machine:
    laptop: bool = False
    graphics: Graphics = field(default_factory=Graphics)

    @property
    def fans_rest(self):
        """Its fans stop by themselves when it is cool, so a stopped fan is no fault."""
        return LINUX and self.laptop


def detect():
    """This computer. Whatever goes wrong: a desktop whose GPU page says what is the matter, as before there was this."""
    try:
        return Machine(*((_linux_laptop(), linux_graphics()) if LINUX else (_windows_laptop(), windows_graphics())))
    except Exception:
        return Machine()


def unsupported(cards):
    """The Graphics for chips ([(maker, name)]) that nothing here can read."""
    maker, name = cards[0]
    if maker == "NVIDIA":
        why = "NVIDIA's own driver isn't installed or doesn't answer, so there are no live readings."
    elif maker == "AMD" and not LINUX:
        why = "AMD's own driver isn't installed or doesn't answer, so there are no live readings."
    elif maker in ("AMD", "Intel"):
        why = f"Live readings of this {maker} graphics chip aren't supported " + ("here yet." if LINUX else "on Windows yet.")
    else:
        why = "Live readings of this graphics chip aren't supported."
    return Graphics(UNSUPPORTED, name, maker, why=why, others=[n for _, n in cards[1:]])


# ---- Windows
def _windows_laptop():
    try:
        return ctypes.WinDLL("powrprof").PowerDeterminePlatformRoleEx(2) in (2, 8)  # mobile, slate
    except (OSError, AttributeError):
        return False


class _DisplayDevice(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("name", ctypes.c_wchar * 32), ("text", ctypes.c_wchar * 128),
                ("flags", ctypes.c_ulong), ("id", ctypes.c_wchar * 128), ("key", ctypes.c_wchar * 128)]


def _windows_cards():
    """[(maker, name)] of the graphics chips Windows lists, each once."""
    found, i = [], 0
    device = _DisplayDevice()
    device.cb = ctypes.sizeof(device)
    while ctypes.windll.user32.EnumDisplayDevicesW(None, i, ctypes.byref(device), 0):
        i += 1
        vendor = re.match(r"PCI\\VEN_([0-9A-F]{4})", device.id, re.I)  # not the pretend ones of remote desktops
        card = vendor and (MAKERS.get(vendor[1].lower(), ""), device.text.strip())
        if card and card not in found:
            found.append(card)
    return found


def windows_amd(cards, reader=None):
    """The Graphics of the AMD chip to show, of `cards` ([wingpu.Card]); None if none of them can be read."""
    from . import amdwin, wingpu
    from .gpu import GpuError
    make, found = reader or amdwin.AmdGpu, []
    try:
        for card in cards:
            if card.vendor == wingpu.AMD:
                try:
                    found.append(make(card.place, card.name))
                except GpuError:
                    pass
        usable = [gpu for gpu in found if gpu.find_absent()]
        if not usable:
            return None
        best = min(usable, key=lambda gpu: (gpu.builtin, -gpu.total))
        place, name, absent, builtin = best.place, best.name, best.absent, best.builtin
        return Graphics(LIVE, name, "AMD", builtin, absent=absent, others=[c.name for c in cards if c.place != place],
                        reader=lambda: make(place, name, absent, builtin), counters=lambda: wingpu.counter_of(place),
                        memory_mb=(best.total // 1024 ** 2, best.shared_total // 1024 ** 2))
    finally:
        for gpu in found:
            gpu.close()


def _windows_nvidia(amd, cards, nvml):
    """NVIDIA's Graphics in a PC that has AMD graphics too; None if its card doesn't answer (nvml.dll can be left over from
    an earlier card) or the AMD card has more memory. `amd` may be None: there is one, but it can't be read."""
    from . import gpu, wingpu
    mine = [card for card in cards if card.vendor == wingpu.NVIDIA]
    if not mine:
        return None
    try:
        device = (nvml or gpu.Nvml)()
    except gpu.GpuError:
        return None if amd else Graphics(maker="NVIDIA")
    try:
        memory = (device.details()["vram"] or 0) // 1024 ** 2
    finally:
        device.close()
    if amd and not amd.builtin and amd.memory_mb[0] > max(memory, mine[0].memory // 1024 ** 2):
        return None
    return Graphics(maker="NVIDIA", others=[card.name for card in cards if card is not mine[0]],
                    counters=(lambda: wingpu.counter_of(mine[0].place)) if len(mine) == 1 else None)


def windows_graphics(cards=_windows_cards, nvml=None, running=None, amd_reader=None, nvidia_reader=None):
    """Without AMD graphics an NVIDIA driver (its nvml.dll) is all that counts: everything is then as it always was."""
    from . import amdwin, wingpu
    from .gpu import DLL
    there = os.path.exists(nvml or DLL)
    chips = (running or wingpu.cards)()
    if any(card.vendor == wingpu.AMD for card in chips):
        amd = amdwin.patient(lambda: windows_amd(chips, amd_reader))
        found = _windows_nvidia(amd, chips, nvidia_reader) if there else None
        if found or amd:
            return found or amd
        there = there and any(card.vendor == wingpu.NVIDIA for card in chips)
    if there:
        return Graphics(maker="NVIDIA")
    found = cards()
    if any(maker == "NVIDIA" for maker, _ in found):  # its driver is missing: the Graphics page says so
        return Graphics(maker="NVIDIA")
    return unsupported(found) if found else Graphics(NONE)


# ---- Linux
def _linux_laptop(sys_dir="/sys"):
    kind = number(f"{sys_dir}/class/dmi/id/chassis_type")
    if kind is not None and kind > 2:  # 1 and 2: "other" and "unknown"
        return kind in LAPTOPS
    return any(read(p) == "Battery" and read(os.path.join(os.path.dirname(p), "scope")) != "Device"  # not a mouse's
               for p in glob.glob(f"{sys_dir}/class/power_supply/*/type"))


def pci_cards(sys_dir="/sys"):
    """[(maker, name, folder in /sys)] of the graphics chips."""
    found = []
    for folder in sorted(glob.glob(f"{sys_dir}/bus/pci/devices/*")):
        if read(f"{folder}/class").startswith("0x03"):
            vendor, device = (read(f"{folder}/{k}").removeprefix("0x").lower() for k in ("vendor", "device"))
            maker = MAKERS.get(vendor, "")
            found.append((maker, pci_name(vendor, device, read(f"{folder}/revision").removeprefix("0x"), maker), folder))
    return found


def _processor_graphics(proc="/proc"):
    """What the processor's own name says of its graphics part ("... w/ Radeon 780M"): newer than any list."""
    found = re.search(r"^model name\s*:.*\bw(?:ith|/) (Radeon.*?)(?: Graphics)?\s*$", read(f"{proc}/cpuinfo"), re.M | re.I)
    return f"AMD {found[1]}" if found else ""


def pci_name(vendor, device, revision="", maker="", amd="/usr/share/libdrm/amdgpu.ids", ids="/usr/share/misc/pci.ids"):
    """What the chip is called, from the lists every Linux desktop has."""
    if maker == "AMD":
        for line in read(amd).splitlines():
            parts = [p.strip() for p in line.split(",", 2)]
            if len(parts) == 3 and parts[0].lower() == device and parts[1].lower() == revision.lower():
                return parts[2]
    inside = False
    for line in read(ids).splitlines():
        if line[:1] not in ("\t", "#", ""):
            inside = line.lower().startswith(vendor + " ")
        elif inside and line.startswith("\t" + device + " "):
            name = line.strip().split(None, 1)[1]
            plain = re.search(r"\[(.+)\]", name)  # "Phoenix1 [Radeon 780M]"
            name = plain[1] if plain else name
            return name if maker.lower() in name.lower() else f"{maker} {name}"
    return f"{maker} graphics" if maker else "Graphics chip"


def linux_graphics(sys_dir="/sys", nvml=None, proc="/proc"):
    """NVIDIA first (a card of its own) unless an AMD card has more memory, then AMD's own cards, then the graphics part of
    an AMD processor."""
    from . import amdgpu, gpu
    cards = pci_cards(sys_dir)
    amd = [amdgpu.AmdGpu(folder, name) for maker, name, folder in cards if maker == "AMD" and amdgpu.readable(folder)]
    amd_memory = max(((d.total or 0) // 1024 ** 2 for d in amd if not d.builtin), default=0)

    def others(folder):
        return [name for _, name, path in cards if path != folder]

    for maker, name, folder in cards:
        if maker == "NVIDIA":
            try:
                device = (nvml or gpu.Nvml)()
            except gpu.GpuError:
                continue
            found = Graphics(LIVE, device.name or name, maker, others=others(folder), reader=nvml or gpu.Nvml,
                             tells_shared=False)
            try:
                found.memory_mb = ((device.details()["vram"] or 0) // 1024 ** 2, 0)
                now = device.read()
                # as on most laptops; or the page would call them failed for ever
                found.absent = tuple(k for k in ("fan", "power", "limit", "slow_temp") if now[k] is None)
            finally:
                device.close()
            if amd_memory <= found.memory_mb[0] or not found.memory_mb[0]:
                return found
    if amd:
        device = min(amd, key=lambda d: (d.builtin, -(d.total or 0)))
        if device.builtin and device.name == "AMD graphics":
            device.name = _processor_graphics(proc) or device.name
        return Graphics(LIVE, device.name, "AMD", device.builtin, absent=device.absent, others=others(device.folder),
                        reader=lambda: amdgpu.AmdGpu(device.folder, device.name, device.absent),
                        memory_mb=((device.total or 0) // 1024 ** 2, (device.shared_total or 0) // 1024 ** 2))
    return unsupported([c[:2] for c in cards]) if cards else Graphics(NONE)
