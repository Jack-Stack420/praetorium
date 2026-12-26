"""CAM replacement step 3: GPU detail, drive health and the Specs page. Fake NVML, fake sensors.json
data and fake sources only: nothing real is read and no hardware is written to.

    python tests\\test_specs.py
"""
import ctypes
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hub import cards, drivehealth, gpu, hwtext, sensors, specs, tabtext  # noqa: E402
from hub.hardware import HardwareMonitor  # noqa: E402
from hub.system import LINUX, say  # noqa: E402

WINDOWS_ONLY = unittest.skipIf(LINUX, "read by the Windows sensor program or its counters")

NOW = 1_800_000_000.0
GB = 1024 ** 3


# ---- sensors.json as the reader writes it (its real format; the numbers are made up)
def reader_file(ssd=None, hdd=None, ssd_sensors=None):
    def part(ident, name, sensors_, health):
        out = {"type": "Storage", "name": name, "id": ident, "parent": "", "read": NOW - 4,
               "sensors": [{"type": t, "name": n, "value": v} for t, n, v in sensors_]}
        if health is not None:
            out["health"] = health
        return out

    ssd_health = {"status": "Good", "ssd": True, "nvme": False,
                  "raw": {"5": 0, "196": 0, "241": 1280000, "242": 3840000}} if ssd is None else ssd
    hdd_health = {"status": "Unknown", "ssd": False, "nvme": False,
                  "raw": {"5": 0, "197": 0, "198": 0, "241": 19531250000, "242": 29296875000}} if hdd is None else hdd
    return {"v": 1, "time": NOW, "state": "running", "errors": [], "hardware": [
        part("/hdd/1", "DEMO-HDD-2000", [("Temperature", "Temperature", 33), ("Factor", "Power On Count", 1100),
                                         ("Factor", "Power On Hours", 7000)], hdd_health),
        part("/ssd/0", "Demo SATA SSD ", ssd_sensors or [
            ("Temperature", "Temperature", 41), ("Level", "Life", 88), ("Data", "Data Read", 120000),
            ("Data", "Data Written", 40000), ("Factor", "Power On Count", 900),
            ("Factor", "Power On Hours", 6000)], ssd_health)]}


class Parse(unittest.TestCase):
    def test_drive_values_and_health(self):
        drives = sensors.parse(reader_file())["drives"]
        ssd, hdd = drives[0], drives[1]
        self.assertEqual((ssd["name"], ssd["life"], ssd["hours"], ssd["cycles"], ssd["written"], ssd["read"]),
                         ("Demo SATA SSD", 88, 6000, 900, 40000 * GB, 120000 * GB))  # the library's GiB
        self.assertEqual(ssd["health"], {"status": "Good", "ssd": True, "nvme": False,
                                         "raw": {5: 0, 196: 0, 241: 1280000, 242: 3840000}})
        # a hard disk's written and read come from its sector counts
        self.assertEqual(hdd["written"], 19531250000 * 512)
        self.assertEqual(hdd["read"], 29296875000 * 512)
        self.assertIsNone(hdd["life"])
        self.assertEqual(hdd["health"]["raw"][197], 0)

    def test_old_reader_without_health(self):
        data = reader_file()
        for part in data["hardware"]:
            part.pop("health")
        drives = sensors.parse(data)["drives"]
        self.assertIsNone(drives[1]["health"])
        self.assertIsNone(drives[1]["written"])
        self.assertEqual(drives[0]["temp"], 41)

    def test_odd_values_are_left_out(self):
        data = reader_file(ssd={"status": None, "ssd": True, "raw": {"5": "x", "abc": 3, "197": 1}})
        health = sensors.parse(data)["drives"][0]["health"]
        self.assertEqual(health["raw"], {197: 1})
        self.assertEqual(health["status"], "")

    def test_no_serial_anywhere(self):
        text = json.dumps(sensors.parse(reader_file()), default=str).lower()
        self.assertNotIn("serial", text)


# ---- the rule
def drive(status="Good", ssd=True, raw=None, life=None):
    return {"health": {"status": status, "ssd": ssd, "nvme": False, "raw": raw or {}}, "life": life}


class Rule(unittest.TestCase):
    def judge(self, *a, **k):
        return drivehealth.judge(*a, **k)[0]

    def test_ok(self):
        self.assertEqual(self.judge(drive(raw={5: 0, 197: 0, 198: 0}, life=95), 0, 0), "ok")

    def test_bad(self):
        self.assertEqual(self.judge(drive(), 2), "bad")  # Windows: unhealthy
        self.assertEqual(self.judge(drive("Bad"), 0), "bad")  # its own check
        self.assertEqual(self.judge(None, 2), "bad")  # Windows alone is enough

    def test_warning(self):
        self.assertEqual(self.judge(drive(raw={197: 1}), 0), "warning")
        self.assertEqual(self.judge(drive(raw={198: 2}), 0), "warning")
        self.assertEqual(self.judge(drive(raw={5: 3}), 0, 2), "warning")  # rose from 2
        self.assertEqual(self.judge(drive(raw={5: 3}), 0, 3), "ok")  # not risen: an old count is no warning
        self.assertEqual(self.judge(drive(life=9), 0), "warning")
        self.assertEqual(self.judge(drive(life=10), 0), "ok")
        self.assertEqual(self.judge(drive("Caution"), 0), "warning")

    def test_bad_wins_and_says_all(self):
        level, reasons = drivehealth.judge(drive("Bad", raw={197: 4}), 0)
        self.assertEqual(level, "bad")
        self.assertEqual(len(reasons), 2)

    def test_hard_disk_unknown_is_ignored(self):
        self.assertEqual(self.judge(drive("Unknown", ssd=False, raw={5: 0, 197: 0, 198: 0}), 0, 0), "ok")
        # a hard disk's life is no rule (it has none)
        self.assertEqual(self.judge(drive("Unknown", ssd=False, life=1), 0), "ok")

    def test_windows_warning_alone_is_ok(self):
        self.assertEqual(self.judge(None, 1), "ok")

    def test_nothing_known(self):
        self.assertEqual(drivehealth.judge(None, None), (None, []))
        self.assertEqual(drivehealth.judge(None, 5), (None, []))  # Windows: unknown


class Warnings(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="hub-test-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def health(self):
        return drivehealth.DriveHealth(self.folder)

    def update(self, h, drives, windows=None):
        return h.update(drives, windows or {0: 0}, {0: "Fast SSD"}, {0: ["C:"]})

    def test_once_per_change(self):
        h = self.health()
        self.assertEqual(self.update(h, {0: drive()})[1], [])
        levels, alerts = self.update(h, {0: drive(raw={197: 1})})
        self.assertEqual(levels[0][0], "warning")
        self.assertEqual(len(alerts), 1)
        title, text, short = alerts[0]
        self.assertEqual(title, "Drive health")
        self.assertTrue(short.startswith("Disk 0 (C:): Warning. Pending sectors: 1"), short)
        self.assertEqual(self.update(h, {0: drive(raw={197: 2})})[1], [])  # still Warning: no repeat
        bad = self.update(h, {0: drive(raw={197: 2})}, {0: 2})[1]  # worse: once more
        self.assertEqual(len(bad), 1)
        self.assertIn("Bad", bad[0][2])
        self.assertIn("Windows reports", bad[0][2])
        self.assertEqual(self.update(h, {0: drive(raw={197: 2})})[1], [])  # better: no alert
        self.assertEqual(self.update(h, {0: drive()})[1], [])  # OK
        self.assertEqual(len(self.update(h, {0: drive(raw={198: 1})})[1]), 1)  # can warn again

    def test_not_again_after_a_restart(self):
        self.assertEqual(len(self.update(self.health(), {0: drive(raw={197: 1})})[1]), 1)
        self.assertEqual(self.update(self.health(), {0: drive(raw={197: 1})})[1], [])

    def test_reallocated_rising_across_restarts(self):
        self.update(self.health(), {0: drive(raw={5: 8})})  # first seen at 8: no warning
        self.assertEqual(self.update(self.health(), {0: drive(raw={5: 8})})[0][0][0], "ok")
        levels, alerts = self.update(self.health(), {0: drive(raw={5: 9})})
        self.assertEqual(levels[0][0], "warning")
        self.assertIn("from 8 to 9", alerts[0][2])

    def test_sensors_off_keeps_the_level(self):
        h = self.health()
        self.update(h, {0: drive(raw={197: 1})})
        levels, alerts = self.update(h, {})  # no reading: Windows alone says healthy
        self.assertEqual(levels[0][0], "ok")
        self.assertEqual(self.update(h, {0: drive(raw={197: 1})})[1], [])  # not a new change

    def test_unwritable_folder(self):
        h = drivehealth.DriveHealth(os.path.join(self.folder, "missing"))
        self.assertEqual(len(self.update(h, {0: drive("Bad")})[1]), 1)

    def test_file_names_no_serial(self):
        self.update(self.health(), {0: drive(raw={5: 1})})
        with open(os.path.join(self.folder, drivehealth.FILE), encoding="utf-8") as f:
            self.assertEqual(list(json.load(f)), ["0:Fast SSD"])


# ---- the Drives page's words
@WINDOWS_ONLY
class DriveText(unittest.TestCase):
    def test_lines(self):
        reading = sensors.parse(reader_file())
        p = {"sensors": {"state": "on", "reading": reading}, "drive_health": {0: ("ok", []), 1: ("ok", [])}}
        d = {"windows_health": {0: 0, 1: 0}}
        level, lines = hwtext.disk_health(d, p, 0)
        self.assertEqual(level, "ok")
        self.assertEqual(lines, ["Health: OK · Windows: Healthy, own check: Good",
                                 "Life 88 % left · 6,000 h powered on · 900 power-ons · 42.9 TB written · "
                                 "128.8 TB read",
                                 "Problem counters: reallocated 0, reallocation events 0"])
        level, lines = hwtext.disk_health(d, p, 1)
        self.assertEqual(lines[0], "Health: OK · Windows: Healthy")  # no "own check: Unknown"
        self.assertTrue(lines[1].startswith("7,000 h powered on · 1,100 power-ons · 10.0 TB written · 15.0 TB read"), lines[1])
        self.assertEqual(lines[2], "Problem counters: reallocated 0, pending 0, uncorrectable 0")

    def test_warning_and_sensors_off(self):
        p = {"sensors": {"state": "off", "reading": None}, "drive_health": {0: ("bad", ["Windows reports x"])}}
        level, lines = hwtext.disk_health({"windows_health": {0: 2}}, p, 0)
        self.assertEqual(level, "bad")
        self.assertEqual(lines, ["Health: Bad (Windows reports x) · Windows: Unhealthy",
                                 "Switch Sensors on for the drive's own values."])
        self.assertEqual(hwtext.disk_health({}, {}, 3)[1][0], "Health: -")

    def test_decimal_amounts(self):
        a = hwtext.decimal_amount
        self.assertEqual([a(None), a(0), a(999.4e9), a(999.6e9), a(1e12), a(12.34e12), a(1234.5e12)],
                         ["-", "0 GB", "999 GB", "1.0 TB", "1.0 TB", "12.3 TB", "1,234.5 TB"])

    def test_card(self):
        title, text, more = cards.drive_health()
        self.assertIn("10 %", text)
        self.assertIn("1 TB = 10^12 bytes", more)


class Monitor(unittest.TestCase):
    """HardwareMonitor feeds the rule and queues its warning."""

    class Switch:
        def __init__(self, data):
            self.data = data

        def session(self):
            return 1

        def status(self):
            return "on", ""

        def poll(self, now=None):
            return sensors.parse(self.data)

    class Source:
        def counters(self):
            return {"disks": {0: {"letters": ["C:"], "read": 0, "write": 0, "busy": 0}}}

        def per_thread(self):
            return [1.0]

        def performance(self):
            return {}

        def net_counters(self):
            return {}

        def volumes(self):
            return {}

        def space(self, volumes):
            return {}

        def adapters(self):
            return {}

        def pagefile_total(self):
            return 0

        def boot_time(self):
            return 0

        def processes(self):
            return []

        def cores(self):
            return []

        def fixed(self):
            return {"disks": {0: {"model": "Demo SATA SSD", "kind": "SSD", "size": 5e11},
                              1: {"model": "DEMO-HDD-2000", "kind": "HDD", "size": 2e12}}}

        def drive_health(self):
            return {0: 0, 1: 0}

        def specs(self):
            return {"os": {"name": "Microsoft Windows 11 Pro", "release": "", "version": "", "build": "1"}}

        def displays(self):
            return [{"name": "", "width": 1920, "height": 1080, "hz": 60, "scale": None, "main": True}]

    def test_alert_and_levels(self):
        folder = tempfile.mkdtemp(prefix="hub-test-")
        self.addCleanup(shutil.rmtree, folder, True)
        data = reader_file(hdd={"status": "Unknown", "ssd": False, "raw": {"5": 0, "197": 3, "198": 0}})
        m = HardwareMonitor(source=self.Source(), log_dir=folder, sensors=self.Switch(data))
        m.step(NOW)  # before the names are read: no judgement yet
        self.assertEqual(m.data(False)["latest"]["drive_health"], {})
        m.load_fixed()
        m._read_health()
        m.step(NOW + 1)
        m.step(NOW + 2)
        latest = m.data(False)["latest"]
        self.assertEqual(latest["drive_health"][0][0], "ok")
        self.assertEqual(latest["drive_health"][1][0], "warning")
        found = [m.alerts.get_nowait() for _ in range(m.alerts.qsize())]
        self.assertEqual([a[0] for a in found], ["Drive health"])
        self.assertIn("Disk 1: Warning. Pending sectors: 3", found[0][2])
        self.assertEqual(m.data(False)["specs"]["os"]["build"], "1")
        m.read_displays()
        self.assertEqual(m.data(False)["screens"][0]["width"], 1920)
        m.csv.close()
        m.sensor_csv.close()


# ---- GPU detail: a fake nvml.dll
class FakeLib:
    """What nvml.dll answers, through the same ctypes arguments. `missing` names calls it lacks."""

    def __init__(self, missing=()):
        self.missing = set(missing)
        self.calls = []

    def __getattr__(self, name):
        if name.startswith("__") or name in self.__dict__.get("missing", ()):
            raise AttributeError(name)
        return lambda *args: self._answer(name, args)

    def _answer(self, name, args):
        self.calls.append(name)

        def put(value, at=-1):
            args[at]._obj.value = value

        if name in ("nvmlInit_v2", "nvmlShutdown", "nvmlDeviceGetHandleByIndex_v2"):
            return 0
        if name == "nvmlDeviceGetName":
            args[1].value = b"Fake RTX"
        elif name == "nvmlSystemGetDriverVersion":
            args[0].value = b"600.10"
        elif name == "nvmlDeviceGetMemoryInfo":
            args[1]._obj.total = 8 * GB
        elif name == "nvmlDeviceGetMaxClockInfo":
            put(1950 if args[1] == 0 else 7500)
        elif name == "nvmlDeviceGetPowerManagementDefaultLimit":
            put(250000)
        elif name in ("nvmlDeviceGetMaxPcieLinkGeneration", "nvmlDeviceGetCurrPcieLinkGeneration"):
            put(4 if "Max" in name else 1)
        elif name in ("nvmlDeviceGetMaxPcieLinkWidth", "nvmlDeviceGetCurrPcieLinkWidth"):
            put(16)
        elif name == "nvmlDeviceGetNumFans":
            put(2)
        elif name == "nvmlDeviceGetFanSpeed_v2":
            put(40 + args[1])
        elif name == "nvmlDeviceGetFanSpeedRPM":
            info = args[1]._obj
            assert info.version == gpu.FAN_INFO_V1
            info.speed = 1500 + info.fan
        elif name == "nvmlDeviceGetTemperatureThreshold":
            put(93)
        elif name == "nvmlDeviceGetTemperature":
            put(50)
        elif name == "nvmlDeviceGetPowerUsage":
            put(100000)
        else:
            return 3  # NOT_SUPPORTED
        return 0


class GpuDetail(unittest.TestCase):
    def test_details_link_fans(self):
        lib = FakeLib()
        n = gpu.Nvml(library=lib)
        d = n.details()
        self.assertEqual(d, {"name": "Fake RTX", "vram": 8 * GB, "driver": "600.10", "max_gfx": 1950,
                             "max_mem": 7500, "default_limit": 250.0, "pcie_max": (4, 16), "fans": 2})
        self.assertEqual(n.link(), (1, 16))
        self.assertEqual(n.fans(2), [(40, 1500), (41, 1501)])
        self.assertFalse([c for c in lib.calls if "Set" in c])

    def test_unsupported_calls_are_none(self):
        lib = FakeLib(missing={"nvmlDeviceGetFanSpeedRPM", "nvmlDeviceGetPowerManagementDefaultLimit",
                               "nvmlSystemGetDriverVersion", "nvmlDeviceGetMaxPcieLinkWidth"})
        n = gpu.Nvml(library=lib)
        d = n.details()
        self.assertIsNone(d["driver"])
        self.assertIsNone(d["default_limit"])
        self.assertIsNone(d["pcie_max"])
        self.assertEqual(n.fans(1), [(40, None)])

    def test_lines(self):
        detail = {"vram": 8 * GB, "driver": "600.10", "max_gfx": 1950, "max_mem": 7500, "default_limit": 250.0,
                  "pcie_max": (4, 16), "link": (1, 16), "fan_speeds": [(40, 1500), (None, None)]}
        p = {"gfx": 1800, "mem": 7000, "power": 120.4, "limit": 200.0}
        self.assertEqual(tabtext.gpu_detail_lines(detail, p), [
            ("fans", "Fans: fan 1 40 % · 1,500 RPM"),
            ("clocks", "Clocks: core 1,800 of 1,950 MHz max, memory 7,000 of 7,500 MHz max"),
            ("power", "Power: 120 W of 200 W limit (default limit 250 W)"),
            ("card", "Driver 600.10 · PCIe 1.0 x16 now, 4.0 x16 max · 8 GB VRAM")])

    def test_lines_hidden_when_unsupported(self):
        self.assertEqual(tabtext.gpu_detail_lines({}, {"gfx": 1, "mem": 1, "power": 1}), [])
        self.assertEqual(tabtext.gpu_detail_lines({"fan_speeds": [(None, None)]}, {}), [])
        only = tabtext.gpu_detail_lines({"max_gfx": 1950}, {"gfx": 210, "mem": 7000})
        self.assertEqual(only, [("clocks", "Clocks: core 210 of 1,950 MHz max")])

    def test_slowdown_words(self):
        self.assertEqual(tabtext.slowdown_line(None), "Why slower: -")
        self.assertEqual(tabtext.slowdown_line(0), "Why slower: it isn't, it runs as fast as it is asked")
        self.assertEqual(tabtext.slowdown_line(0x4 | 0x40),
                         "Why slower: held at its power limit; too hot, protecting itself")
        self.assertIn("NVIDIA's names now: power limit.", cards.slowdown(0x4)[2])

    def test_monitor(self):
        lib = FakeLib()
        folder = tempfile.mkdtemp(prefix="hub-test-")
        self.addCleanup(shutil.rmtree, folder, True)
        m = gpu.GpuMonitor(reader=lambda: gpu.Nvml(library=lib), log_dir=folder)
        self.assertEqual(m.data()["detail"], {})
        m.step(NOW)
        m.step(NOW + 1)
        d = m.data()["detail"]
        self.assertEqual((d["link"], d["fan_speeds"], d["driver"]), ((1, 16), [(40, 1500), (41, 1501)], "600.10"))
        links = lib.calls.count("nvmlDeviceGetCurrPcieLinkGeneration")
        m.step(NOW + 5)
        self.assertEqual(lib.calls.count("nvmlDeviceGetCurrPcieLinkGeneration"), links)  # every 10 s
        m.step(NOW + 10)
        self.assertEqual(lib.calls.count("nvmlDeviceGetCurrPcieLinkGeneration"), links + 1)
        self.assertEqual(set(m.data()["latest"]) - {"t"}, set(gpu.LABELS))  # the reading (CSV) unchanged
        m.csv.close()

    def test_old_reader_without_details(self):
        class Old:
            def read(self):
                return {"temp": 50, "power": 1.0, "limit": 2.0, "gfx": 1, "mem": 1, "fan": 1, "util": 1,
                        "reasons": 0, "slow_temp": 90, "name": "Old"}

            def close(self):
                pass

        folder = tempfile.mkdtemp(prefix="hub-test-")
        self.addCleanup(shutil.rmtree, folder, True)
        m = gpu.GpuMonitor(reader=Old, log_dir=folder)
        m.step(NOW)
        m.step(NOW + 1)
        self.assertEqual(m.data()["detail"], {})
        self.assertIsNone(m.data()["error"])
        m.csv.close()


# ---- Specs
# A made-up PC: every name and number here is invented.
SPEC = {"cpu": {"name": "Demo 12-Core Processor", "cores": 12, "threads": 16, "base_mhz": 3000},
        "board": {"maker": "Demo Boards Inc.", "model": "DB-700 PRO"},
        "bios": {"maker": "AMI", "version": "F1", "date": "2024-01-15"},
        "os": {"name": "Microsoft Windows 11 Pro", "release": "24H2", "version": "10.0.26100",
               "build": "26100.1000"},
        "drives": [{"number": 0, "model": "Demo SATA SSD", "size": 512110190592, "kind": "SSD", "bus": "SATA"},
                   {"number": 1, "model": "DEMO-HDD-2000", "size": 2000398934016, "kind": "HDD", "bus": "SATA"}]}
FIXED = {"modules": [{"size": 8 * GB, "type": "DDR4", "speed": 3200, "maker": "DemoRAM", "part": "DR-3200",
                      "slot": "DIMM 1"}] * 2, "slots": 4}
CORES = [("P", c) for c in range(4) for _ in range(2)] + [("E", c) for c in range(4, 12)]
SCREENS = [{"name": "Demo Monitor A", "width": 2560, "height": 1440, "hz": 144, "scale": 100, "main": True},
           {"name": "Demo Monitor B", "width": 1920, "height": 1080, "hz": 60, "scale": 125, "main": False}]
GPU_DETAIL = {"name": "Demo Graphics 8GB", "vram": 8 * GB, "driver": "600.10", "pcie_max": (4, 16)}


class RamTotal(unittest.TestCase):
    @WINDOWS_ONLY
    def test_both_readers_give_windows_total(self):
        import psutil
        from hub.winperf import WindowsSource

        class Status(ctypes.Structure):  # MEMORYSTATUSEX
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (f"size{i}", ctypes.c_ulonglong) for i in range(7)]
        status = Status()
        status.length = ctypes.sizeof(status)
        self.assertTrue(ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)))
        self.assertEqual(WindowsSource.performance(None)["total"], status.size0)  # the Hardware tab
        self.assertEqual(psutil.virtual_memory().total, status.size0)  # the Models tab

    def test_chart_label(self):
        self.assertEqual(cards.ram_limit(15.75 * 1024), "15.8 GB usable")
        self.assertEqual(cards.ram_limit(0), "")
        self.assertEqual(cards.ram_limit(None), "")


class Specs(unittest.TestCase):
    def test_text(self):
        text = specs.text(specs.sections(SPEC, FIXED, CORES, GPU_DETAIL, SCREENS))
        self.assertEqual(text.splitlines(), [
            "Processor: Demo 12-Core Processor",
            "  4 P-cores + 8 E-cores, 16 threads, base clock 3.0 GHz",
            "Graphics: Demo Graphics 8GB",
            "  8 GB VRAM, driver 600.10, PCIe 4.0 x16 (most the card can use)",
            "Memory: 16 GB, DDR4, 3,200 MT/s, 2 of 4 slots used",
            "  DIMM 1: 8 GB DemoRAM DR-3200",
            "  DIMM 1: 8 GB DemoRAM DR-3200",
            "Motherboard: Demo Boards Inc. DB-700 PRO",
            "  BIOS F1 (2024-01-15)",
            "Drives: Disk 0: Demo SATA SSD, 512 GB, SSD, SATA",
            "  Disk 1: DEMO-HDD-2000, 2.0 TB, HDD, SATA",
            f"{say('Windows', 'System')}: Windows 11 Pro",
            "  version 24H2, build 26100.1000",
            "Displays: Demo Monitor A: 2560 x 1440, 144 Hz, 100 % scaling, main screen",
            "  Demo Monitor B: 1920 x 1080, 60 Hz, 125 % scaling"])

    def test_nothing_read(self):
        parts = dict(specs.sections({}, {}, [], {}, None))
        self.assertEqual(parts["Processor"], ["-", "-"])
        self.assertEqual(parts["Displays"], ["reading…"])
        self.assertEqual(dict(specs.sections({}, {}, [], {}, []))["Displays"], ["-"])
        self.assertEqual(specs.display_lines([{"name": "", "width": None, "height": None, "hz": None,
                                               "scale": None, "main": False}]), ["Screen 1: -"])

    def test_monitor_ids_match(self):
        a = specs._instance_key(r"\\?\DISPLAY#ABC1234#5&1f00&0&UID1000#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}")
        b = specs._instance_key(r"DISPLAY\ABC1234\5&1f00&0&UID1000_0")
        self.assertEqual(a, b)
        self.assertEqual(a, "abc1234\\5&1f00&0&uid1000")

    def test_queries_never_ask_for_private_fields(self):
        with open(specs.__file__, encoding="utf-8") as f:
            source = f.read()
        queries = [line for line in source.splitlines() if "SELECT" in line]
        self.assertTrue(queries)
        for word in ("SerialNumber", "SerialNumberID", "MACAddress", "IPAddress", "CSName", "UserName",
                     "RegisteredUser", "SELECT *"):
            self.assertFalse([q for q in queries if word in q], word)


if __name__ == "__main__":
    unittest.main(verbosity=1)
