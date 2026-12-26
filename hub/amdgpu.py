"""AMD graphics on Linux, read-only and without admin rights: the files the kernel's amdgpu driver shows in /sys.

AmdGpu has the methods of gpu.Nvml, so GpuMonitor and the Graphics page work with either. Files are only ever opened for
reading: the same folder has files that set clocks, power limits and fans, and nothing here may write to them.

The graphics part of a processor (`builtin`) has no memory of its own: the firmware sets a part of the system RAM aside
for it ("VRAM" to the driver), and it borrows more as it needs it ("GTT"). Its power reading is the whole chip's.
"""
import glob
import os
import re
import time

from .gpu import GpuError
from .system import number, read

NAMES = ("temp", "power", "limit", "gfx", "mem", "fan", "util", "reasons", "slow_temp")
FILES = {"power": ("hwmon:power1_average", "hwmon:power1_input"), "limit": ("hwmon:power1_cap",),
         "gfx": ("hwmon:freq1_input", "pp_dpm_sclk"), "mem": ("hwmon:freq2_input", "pp_dpm_mclk"), "fan": ("hwmon:pwm1",),
         "util": ("gpu_busy_percent",), "slow_temp": ("hwmon:temp1_crit", "hwmon:temp2_crit")}  # a reading with none of its files is one this chip never gives
GONE = "The amdgpu driver stopped answering."
ASLEEP = "The graphics card is asleep to save power. Its readings come back when something uses it."


def readable(folder):
    """The amdgpu driver runs this chip (the older radeon driver shows no memory or load)."""
    return number(f"{folder}/mem_info_vram_total") is not None


def _clocks(text):
    """([MHz of every step], MHz of the step in use or None) from a pp_dpm_* file."""
    steps = re.findall(r"^\s*\w+:\s*(\d+)\s*mhz\s*(\*?)", text, re.I | re.M)
    return [int(n) for n, _ in steps], next((int(n) for n, star in steps if star), None)


class AmdGpu:
    gives_reasons = False  # why it runs slower is only in a binary table that differs from chip to chip
    driver = "amdgpu"

    def __init__(self, folder, name="", absent=None):
        if not readable(folder):
            raise GpuError(GONE)
        self.folder, self.name = folder, name or "AMD graphics"
        self.hwmon = next(iter(sorted(glob.glob(f"{glob.escape(folder)}/hwmon/hwmon*"))), "")
        self.total = number(f"{folder}/mem_info_vram_total")
        self.shared_total = number(f"{folder}/mem_info_gtt_total")
        # only a processor's graphics part has this voltage (the kernel's own rule for showing it)
        self.builtin = "vddnb" in [read(p) for p in glob.glob(f"{glob.escape(self.hwmon)}/in*_label")]
        self.clients = Clients(os.path.basename(folder))  # its PCI address
        self.silent = GONE  # why read() gave nothing at all
        if absent is None:
            absent = ("reasons",) + tuple(k for k, files in FILES.items() if not any(map(self._there, files)))
            if self.builtin and "mem" not in absent:  # the clock of the system RAM, which it tells only now and then
                absent += ("mem",)
        self.absent = absent

    def asleep(self):
        """A second card in a laptop is switched off while nothing uses it; reading its sensors might wake it."""
        return read(f"{self.folder}/power/runtime_status") == "suspended"

    def _there(self, name):
        return os.path.exists(name.replace("hwmon:", self.hwmon + "/") if ":" in name else f"{self.folder}/{name}")

    def _sensor(self, name, scale):
        return number(f"{self.hwmon}/{name}", scale) if self.hwmon else None

    def _temp(self, end):
        """The chip's edge temperature, which is what NVIDIA's core temperature compares with."""
        labels = {read(p): p.removesuffix("_label") for p in glob.glob(f"{glob.escape(self.hwmon)}/temp*_label")}
        path = labels.get("edge") or labels.get("junction") or f"{self.hwmon}/temp1"
        value = number(f"{path}_{end}", 1000)
        return round(value) if value and value > 0 else None

    def read(self):
        """One sample, as gpu.Nvml.read(); a value the driver doesn't give is None."""
        if self.asleep():
            self.silent = ASLEEP
            return {**dict.fromkeys(NAMES), "name": self.name}
        self.silent = GONE
        power = self._sensor("power1_average", 1e6)
        gfx, mem = self._sensor("freq1_input", 1e6), self._sensor("freq2_input", 1e6)
        fan, top = self._sensor("pwm1", 1), self._sensor("pwm1_max", 1)
        return {"temp": self._temp("input"),
                "power": power if power is not None else self._sensor("power1_input", 1e6),
                "limit": self._sensor("power1_cap", 1e6) or None,
                "gfx": round(gfx) if gfx is not None else _clocks(read(f"{self.folder}/pp_dpm_sclk"))[1],
                "mem": round(mem) if mem is not None else _clocks(read(f"{self.folder}/pp_dpm_mclk"))[1],
                "fan": round(100 * fan / (top or 255)) if fan is not None else None,
                "util": number(f"{self.folder}/gpu_busy_percent"),
                "reasons": None, "slow_temp": self._temp("crit"), "name": self.name}

    def _link(self, which):
        """(generation, lanes), or None."""
        speed = re.match(r"([\d.]+) GT/s", read(f"{self.folder}/{which}_link_speed"))
        width = number(f"{self.folder}/{which}_link_width")
        gen = {2.5: 1, 5: 2, 8: 3, 16: 4, 32: 5, 64: 6}.get(float(speed[1])) if speed else None
        return (gen, width) if gen and width else None

    def details(self):
        """What doesn't change, as gpu.Nvml.details()."""
        return {"name": self.name, "vram": self.total, "builtin": self.builtin, "shared": self.shared_total,
                "driver": f"{self.driver} (Linux {os.uname().release})",
                "max_gfx": max(_clocks(read(f"{self.folder}/pp_dpm_sclk"))[0], default=None),
                "max_mem": max(_clocks(read(f"{self.folder}/pp_dpm_mclk"))[0], default=None),
                "default_limit": self._sensor("power1_cap_default", 1e6) or None,
                "pcie_max": None if self.builtin else self._link("max"),  # it sits inside the processor
                "fans": int(self._sensor("fan1_input", 1) is not None)}

    def link(self):
        return None if self.builtin else self._link("current")

    def fans(self, count):
        fan, top = self._sensor("pwm1", 1), self._sensor("pwm1_max", 1)
        return [(None if fan is None else round(100 * fan / (top or 255)), self._sensor("fan1_input", 1))] if count else []

    def memory(self):
        """(bytes of its own memory in use, bytes of system RAM it uses). Doesn't wake a sleeping card."""
        if self.asleep():
            return 0, 0
        return number(f"{self.folder}/mem_info_vram_used") or 0, number(f"{self.folder}/mem_info_gtt_used") or 0

    def processes(self, pids):
        """{pid: (bytes of its own memory, bytes of system RAM)} of the programs using it; `pids` is every process.
        The kernel shows this only for the user's own programs, and for all of them that compute with ROCm."""
        return self.clients.read(pids)

    def close(self):
        pass


class Clients:
    """The memory each program has on the graphics chip, from the "fdinfo" of the files it has open there. Looking
    through every open file is slow, so that is done every LOOK seconds and for new programs; the files found are read
    each time. Only numbers are read there, never which files a program has open."""

    LOOK = 15.0

    def __init__(self, address, proc="/proc", kfd="/sys/class/kfd/kfd/proc", clock=time.monotonic):
        self.address, self.proc, self.kfd, self.clock = address, proc, kfd, clock
        self.files = {}  # pid -> its fdinfo files of this chip
        self._due = 0.0

    def read(self, pids):
        now, pids = self.clock(), set(pids)
        if now >= self._due:
            self._due, self.files = now + self.LOOK, {}
        for pid in pids - self.files.keys():
            self.files[pid] = self._look(pid)
        out = {}
        for pid in [p for p in self.files if p not in pids]:
            del self.files[pid]
        for pid, files in self.files.items():
            clients = {}  # a file handed on or opened twice is the same client: counted once
            for path in files:
                text = read(path)
                if self.address in text:
                    clients[_field(text, "client-id")] = (_bytes(text, "vram"), _bytes(text, "gtt"))
            if clients:
                out[pid] = tuple(map(sum, zip(*clients.values())))
        for path in glob.glob(f"{self.kfd}/[0-9]*/vram_*"):
            pid = int(path.split("/")[-2])
            if pid in pids:
                vram, shared = out.get(pid, (0, 0))
                out[pid] = max(vram, number(path) or 0), shared
        return out

    def _look(self, pid):
        folder, found = f"{self.proc}/{pid}/fd", []
        try:
            for fd in os.listdir(folder):
                if os.readlink(f"{folder}/{fd}").startswith("/dev/dri/"):
                    path = f"{self.proc}/{pid}/fdinfo/{fd}"
                    if self.address in read(path):
                        found.append(path)
        except OSError:  # another user's program, or it has just ended
            pass
        return found


def _field(text, name):
    found = re.search(rf"^drm-{name}:\s*(\S+)", text, re.M)
    return found[1] if found else ""


def _bytes(text, kind):
    found = re.search(rf"^drm-(?:resident|memory)-{kind}:\s*(\d+)\s*(KiB|MiB)?", text, re.M)
    return int(found[1]) * {"KiB": 1024, "MiB": 1024 ** 2}.get(found[2], 1) if found else 0
