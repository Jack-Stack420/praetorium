"""What Linux says about the hardware, read-only and without admin rights: /proc, /sys, psutil and udev's record of the
memory sticks. Nothing is installed, changed or written. Only program names are read, never what they were started with;
no serial numbers.

LinuxSource has the methods of winperf.WindowsSource, LinuxSampler those of sampler.WindowsSampler. A drive's "letters"
are the folders it is mounted at. All sizes are bytes, all rates bytes per second.
"""
import glob
import os
import re
import socket
import subprocess
import time

import psutil

from .parts import kinds_from_cores
from .sampler import MB, SHOW_ANY_VRAM_MB, Sampler, is_llm
from .system import by_number, number, read

SECTOR = 512  # /proc/diskstats and /sys/block count in these, whatever the drive's own are
TICKS, PAGE = os.sysconf("SC_CLK_TCK"), os.sysconf("SC_PAGE_SIZE")
NOT_DRIVES = re.compile(r"(loop|ram|zram|sr|fd|dm-|md)\d+|nvme\d+c\d+n\d+|mmcblk\d+(boot\d+|rpmb)")
UNSET = re.compile(r"to be filled|default string|system (product|manufacturer|version)|not (specified|applicable)|o\.e\.m|"
                   r"^(none|unknown|invalid)$", re.I)  # what makers leave in the firmware


def process_list(proc="/proc"):
    """[(pid, name, start time in clock ticks, CPU seconds, private bytes, bytes in RAM)] for every process. The kernel
    cuts a name off after 15 letters."""
    out = []
    for pid in os.listdir(proc):
        if not pid.isdigit():
            continue
        stat = read(f"{proc}/{pid}/stat")
        name, end = stat.find("("), stat.rfind(")")
        fields = stat[end + 2:].split()
        if end < 0 or len(fields) < 22:  # it has ended
            continue
        pages = read(f"{proc}/{pid}/statm").split()
        rss, shared = (int(pages[1]), int(pages[2])) if len(pages) > 2 else (0, 0)
        out.append((int(pid), stat[name + 1:end], int(fields[19]), (int(fields[11]) + int(fields[12])) / TICKS,
                    (rss - shared) * PAGE, rss * PAGE))
    return out


def drives(sys_dir="/sys"):
    """The names of the physical drives, e.g. ["nvme0n1", "sda"]."""
    return [name for name in sorted(os.listdir(f"{sys_dir}/block"), key=by_number)
            if not NOT_DRIVES.fullmatch(name) and os.path.exists(f"{sys_dir}/block/{name}/device")
            and number(f"{sys_dir}/block/{name}/size")]


def drives_under(device, sys_dir="/sys"):
    """The physical drives a block device is on: a partition's, or those under an encrypted or joined volume."""
    folder = os.path.realpath(f"{sys_dir}/class/block/{device}")
    below = os.listdir(f"{folder}/slaves") if os.path.isdir(f"{folder}/slaves") else []
    if below:
        return {d for b in below for d in drives_under(b, sys_dir)}
    return {os.path.basename(os.path.dirname(folder)) if os.path.exists(f"{folder}/partition") else device}


class LinuxSource:
    def __init__(self, sys_dir="/sys", proc="/proc", mounts=psutil.disk_partitions, clock=time.monotonic):
        self.sys, self.proc, self.mounts, self.clock = sys_dir, proc, mounts, clock
        self._numbers = {}  # drive name -> its number, the same for as long as Praetorium is open
        self._mounted = {}  # drive number -> its folders
        self._before = None  # (time, {drive name: (read, written, busy ms)})
        self._base = self._base_mhz()
        self._know_drives()
        psutil.cpu_percent(percpu=True)  # the first reading counts from here
        self.counters()

    def _know_drives(self):
        there = drives(self.sys)
        for name in there:
            self._numbers.setdefault(name, len(self._numbers))
        return {self._numbers[name]: name for name in there}

    def rebuild(self):
        """After a volume came or went: nothing to do, the drives are looked up each time."""

    def _base_mhz(self):
        """The clock the processor is sold with, if its maker says (Intel, AMD)."""
        cpu = f"{self.sys}/devices/system/cpu/cpu0"
        return number(f"{cpu}/cpufreq/base_frequency", 1000) or number(f"{cpu}/acpi_cppc/nominal_freq")

    # ---- once a second
    def counters(self):
        now, stats = self.clock(), {}
        for line in read(f"{self.proc}/diskstats").splitlines():
            f = line.split()
            if len(f) > 12:
                stats[f[2]] = (int(f[5]) * SECTOR, int(f[9]) * SECTOR, int(f[12]))
        before, self._before = self._before, (now, stats)
        found = {}
        for n, name in sorted(self._know_drives().items()):
            rates = (None, None, None)
            if before and name in before[1] and name in stats and now > before[0]:
                rates = [max(0, a - b) / (now - before[0]) for a, b in zip(stats[name], before[1][name])]
            found[n] = {"letters": self._mounted.get(n, []), "read": rates[0], "write": rates[1],
                        "busy": min(100.0, rates[2] / 10) if rates[2] is not None else 0.0}
        memory, swap, clock = psutil.virtual_memory(), psutil.swap_memory(), psutil.cpu_freq()
        return {"base": self._base, "mhz": clock.current if clock else None, "cached": memory.cached + memory.buffers,
                "pagefile_pct": swap.percent if swap.total else None, "disks": found}

    def per_thread(self):
        return psutil.cpu_percent(percpu=True)

    def performance(self):
        memory = {k: int(v.split()[0]) * 1024 for k, v in
                  (line.split(":", 1) for line in read(f"{self.proc}/meminfo").splitlines() if ":" in line) if v.split()}
        return {"total": memory["MemTotal"], "available": memory["MemAvailable"], "commit": memory.get("Committed_AS"),
                "commit_limit": memory.get("CommitLimit"),
                "processes": sum(name.isdigit() for name in os.listdir(self.proc)),
                "threads": int(read(f"{self.proc}/loadavg").split()[3].split("/")[1]),
                "handles": int(read(f"{self.proc}/sys/fs/file-nr").split()[0])}

    def net_counters(self):
        return {n: (c.bytes_recv, c.bytes_sent) for n, c in psutil.net_io_counters(pernic=True).items()}

    def battery(self):
        """(percent, True if plugged in, seconds left or None), or None without one."""
        b = psutil.sensors_battery()
        return b and (b.percent, b.power_plugged, b.secsleft if b.secsleft and b.secsleft > 0 else None)

    # ---- now and then
    def processes(self):
        return process_list(self.proc)

    def pagefile_total(self):
        return psutil.swap_memory().total

    def volumes(self):
        """The folders the drives are mounted at, without the small ones the computer starts from."""
        devices = {}  # a device can be mounted at many places (snap, containers): the shortest is the one people know
        for m in self.mounts():
            if m.device.startswith("/dev/") and not m.mountpoint.startswith(("/boot", "/snap/", "/var/snap/")):
                devices.setdefault(os.path.basename(os.path.realpath(m.device)), []).append(m.mountpoint)
        numbers, mounted = self._know_drives(), {}
        for device, places in devices.items():
            place = min(places, key=lambda p: (len(p), p))
            for n, name in numbers.items():
                if name in drives_under(device, self.sys):
                    mounted.setdefault(n, []).append(place)
        self._mounted = {n: sorted(places) for n, places in mounted.items()}
        return sorted({p for places in mounted.values() for p in places})

    def space(self, places):
        """{folder: (total, free)}, both without what the system keeps back for itself, as `df` counts."""
        found = {}
        for place in places:
            try:
                usage = psutil.disk_usage(place)
            except OSError:
                continue
            found[place] = (usage.used + usage.free, usage.free)
        return found

    def adapters(self):
        addresses = psutil.net_if_addrs()
        return {name: {"up": s.isup, "speed": s.speed,
                       "ip": next((a.address for a in addresses.get(name, []) if a.family == socket.AF_INET), None)}
                for name, s in psutil.net_if_stats().items()}

    def boot_time(self):
        return psutil.boot_time()

    # ---- once
    def cores(self):
        small = _cpu_list(read(f"{self.sys}/devices/cpu_atom/cpus"))  # Intel's efficiency cores
        cores = {}
        for folder in glob.glob(f"{self.sys}/devices/system/cpu/cpu[0-9]*"):
            thread = int(folder.rsplit("cpu", 1)[1])
            core = tuple(number(f"{folder}/topology/{k}") for k in ("physical_package_id", "core_id"))
            if None not in core:
                cores.setdefault(core, []).append(thread)
        return kinds_from_cores([(0 if threads[0] in small else 1, sorted(threads)) for threads in cores.values()])

    def _cpu_name(self):
        found = re.search(r"^model name\s*:\s*(.+)$", read(f"{self.proc}/cpuinfo"), re.M)
        return found[1].strip() if found else ""

    def _drive(self, name):
        folder = f"{self.sys}/block/{name}"
        where = os.path.realpath(folder)
        spins = number(f"{folder}/queue/rotational")
        bus = "NVMe" if name.startswith("nvme") else "USB" if "/usb" in where else "SATA" if "/ata" in where else ""
        return {"model": read(f"{folder}/device/model") or read(f"{folder}/device/name"),
                "size": (number(f"{folder}/size") or 0) * SECTOR, "bus": bus,
                "kind": "" if spins is None or bus == "USB" else "HDD" if spins else "SSD"}  # USB sticks say HDD

    def fixed(self):
        sticks, slots = memory_sticks(_udev(f"{self.sys}/class/dmi/id"))
        adapters = {}
        for folder in glob.glob(f"{self.sys}/class/net/*/device"):  # a real one, not a virtual one
            adapter = os.path.dirname(folder)
            adapters[os.path.basename(adapter)] = "Wi-Fi" if os.path.isdir(f"{adapter}/wireless") \
                or os.path.exists(f"{adapter}/phy80211") else "Ethernet"
        return {"cpu_name": self._cpu_name(), "modules": sticks, "slots": slots, "adapters": adapters,
                "disks": {n: self._drive(name) for n, name in self._know_drives().items()}}

    def specs(self):
        def dmi(key):
            text = read(f"{self.sys}/class/dmi/id/{key}")
            return "" if UNSET.search(text) else text

        maker = dmi("sys_vendor")
        # Lenovo keeps the name people know in the version, and a type number in the name
        model = dmi("product_version") if maker.upper() == "LENOVO" else dmi("product_name")
        date = re.fullmatch(r"(\d\d)/(\d\d)/(\d{4})", dmi("bios_date"))
        system = dict(re.findall(r'^(\w+)="?(.*?)"?$', read("/etc/os-release"), re.M))
        return {"cpu": {"name": self._cpu_name(), "cores": psutil.cpu_count(logical=False),
                        "threads": psutil.cpu_count(), "base_mhz": self._base},
                "board": {"maker": dmi("board_vendor"), "model": dmi("board_name"),
                          "computer": " ".join(x for x in (maker, model) if x) if model else ""},
                "bios": {"maker": dmi("bios_vendor"), "version": dmi("bios_version"),
                         "date": f"{date[3]}-{date[1]}-{date[2]}" if date else ""},
                "os": {"name": system.get("PRETTY_NAME", "Linux"), "kernel": os.uname().release},
                "drives": [{"number": n, **self._drive(name)} for n, name in sorted(self._know_drives().items())]}

    def displays(self):
        return screens(_run("xrandr", "--current"))


def _cpu_list(text):
    """{0, 1, 2, 5} from "0-2,5"."""
    out = set()
    for part in filter(None, text.split(",")):
        first, _, last = part.partition("-")
        out.update(range(int(first), int(last or first) + 1))
    return out


def _run(*command):
    """What a program of the system prints, or ""."""
    try:
        return subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _udev(folder):
    return dict(line.split("=", 1) for line in _run("udevadm", "info", "-q", "property", "-p", folder).splitlines()
                if "=" in line)


def memory_sticks(found):
    """([stick], slots or None) from udev's record of what the firmware says. Its serial numbers are left alone."""
    out = []
    for i in range(64):
        def value(key):
            text = found.get(f"MEMORY_DEVICE_{i}_{key}", "").strip()
            return "" if UNSET.search(text) else text

        if value("SIZE").isdigit() and int(value("SIZE")):
            speed = value("CONFIGURED_SPEED_MTS") or value("SPEED_MTS")
            slot = " ".join(x for x in (value("BANK_LOCATOR"), value("LOCATOR")) if x)
            out.append({"size": int(value("SIZE")), "speed": int(speed) if speed.isdigit() else None, "type": value("TYPE"),
                        "maker": value("MANUFACTURER"), "part": value("PART_NUMBER"), "slot": slot})
    slots = found.get("MEMORY_ARRAY_NUM_DEVICES", "")
    return out, int(slots) if slots.isdigit() else None


def screens(text):
    """[{"name", "width", "height", "hz", "scale", "main", "x", "y"}], the main one first, from what xrandr prints."""
    out = []
    for line in text.splitlines():
        head = re.match(r"(\S+) connected (primary )?(\d+)x(\d+)\+(\d+)\+(\d+)", line)
        rate = re.match(r"\s+\d+x\d+\s.*?([\d.]+)\*", line)
        if head:
            out.append({"name": head[1], "width": int(head[3]), "height": int(head[4]), "hz": None, "scale": None,
                        "main": bool(head[2]), "x": int(head[5]), "y": int(head[6])})
        elif rate and out and out[-1]["hz"] is None:
            out[-1]["hz"] = round(float(rate[1]))
    return sorted(out, key=lambda s: not s["main"])


class LinuxSampler(Sampler):
    """The memory of the graphics chip (from machine.Graphics.reader; none without one) and of the programs."""

    def __init__(self, graphics, processes=process_list):
        super().__init__(psutil)
        self.graphics, self.processes = graphics, processes
        self.device = None
        self._retry = 0.0

    def _memory(self, pids):
        """(its own memory in use, system RAM it uses, {pid: (own, system)}), in bytes."""
        from .gpu import GpuError
        if self.device is None and self.graphics.live and self.graphics.reader and time.monotonic() >= self._retry:
            try:
                self.device = self.graphics.reader()
            except GpuError:  # the Graphics page says why
                self._retry = time.monotonic() + 10
        if self.device is None:
            return 0, 0, {}
        return (*self.device.memory(), self.device.processes(pids))

    def sample(self):
        procs = {pid: (name, rss) for pid, name, _, _, _, rss in self.processes()}
        self.kinds = {pid: v for pid, v in self.kinds.items() if pid in procs}
        used, shared, by_pid = self._memory(procs)
        memory, rows = psutil.virtual_memory(), []
        for pid, (name, rss) in procs.items():
            llm, (own, borrowed) = is_llm(name), by_pid.get(pid, (0, 0))
            if llm or own + borrowed >= SHOW_ANY_VRAM_MB * MB:
                label, cli = self.classify(pid, name) if llm else (name, False)
                rows.append({"pid": pid, "name": label, "cli": cli, "llm": llm, "vram": own // MB,
                             "shared": borrowed // MB, "ram": rss // MB})
        return {"gpu_ded": used // MB, "gpu_sh": shared // MB, "ram_used": (memory.total - memory.available) // MB,
                "ram_total": memory.total // MB, "procs": rows}
