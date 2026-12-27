"""AMD graphics on Windows, simulated: a stand-in atiadlxx.dll and stand-in Windows answers, filled in through the same
structures as the real ones. No AMD card was here to try it on. Windows only.

    python tests\\test_amdwin.py
"""
import csv
import ctypes
import os
import re
import shutil
import sys
import tempfile
import time
import unittest

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT)

from hub.system import LINUX  # noqa: E402

if LINUX:
    print("Not run on Linux: AMD's driver for Windows.")
    sys.exit()

from hub import amdwin, cards, machine, specs, tabtext, usage, wingpu  # noqa: E402
from hub.gpu import GpuError, GpuMonitor  # noqa: E402
from hub.machine import LIVE, UNSUPPORTED  # noqa: E402
from hub.sampler import Monitor, WindowsSampler  # noqa: E402

MB, GB = 1024 ** 2, 1024 ** 3
NOW = 1_800_000_000.0


class Chip:
    """One pretended graphics chip: what Windows says of it, and what AMD's library does."""

    def __init__(self, name, bus, vendor=wingpu.AMD, memory=16 * GB, luid=0x1000, kind=0x1, pmlog=None, old=None, windows=None,
                 software=False):
        self.name, self.place, self.vendor, self.memory, self.luid = name, (bus, 0, 0), vendor, memory, luid + bus
        self.kind, self.pmlog, self.old, self.windows, self.software = kind, pmlog, old or {}, windows or {}, software
        self.busy = 0


class Gdi:
    """gdi32.dll's D3DKMT calls."""

    def __init__(self, *chips):
        self.chips, self.open = chips, 0

    def D3DKMTEnumAdapters2(self, ask):
        ask = ask._obj
        if ask.list:
            for i, chip in enumerate(self.chips):
                ask.list[i].handle, ask.list[i].luid.low = i + 1, chip.luid
            self.open += len(self.chips)
        ask.count = len(self.chips)
        return 0

    def D3DKMTCloseAdapter(self, handle):
        self.open -= 1
        return 0

    def D3DKMTQueryAdapterInfo(self, ask):
        ask, kinds = ask._obj, {3: wingpu._Segments, 6: wingpu._Address, 8: wingpu._Names, 15: ctypes.c_uint32, 31: wingpu._Ids,
                                61: wingpu._Node, 62: wingpu._Perf, 63: wingpu._PerfCaps}
        chip, data = self.chips[ask.handle - 1], kinds[ask.kind].from_address(ask.data)
        assert ask.size == ctypes.sizeof(data)
        if ask.kind == 3:
            data.own, data.shared = chip.memory, 12 * GB
        elif ask.kind == 6:
            data.bus = chip.place[0]
        elif ask.kind == 8:
            data.adapter = chip.name
        elif ask.kind == 15:
            data.value = 0x4 if chip.software else 0x3
        elif ask.kind == 31:
            data.vendor = chip.vendor
        else:
            if ask.kind not in chip.windows:
                return -1073741637  # not supported
            for key, value in chip.windows[ask.kind].items():
                setattr(data, key, value)
        return 0

    def D3DKMTQueryStatistics(self, ask):
        ask = ask._obj
        chip = next((c for c in self.chips if c.luid == ask.luid.low), None)
        if chip is None:
            return -1
        if ask.kind == 0:
            ask.result[0] = 3 << 32 | 2  # 2 segments, 3 engines
        else:
            ask.result[0] = chip.busy if ask.which == 1 else 0
        return 0


class AdlLibrary:
    """atiadlxx.dll. `missing`: calls an older one doesn't have."""

    def __init__(self, *chips, missing=(), start=0):
        self.chips, self.missing, self.start, self.calls, self.running = chips, set(missing), start, [], 0

    def __getattr__(self, name):
        if name.startswith("__") or name in self.__dict__.get("missing", ()):
            raise AttributeError(name)
        return lambda *args: self._answer(name, args)

    def _answer(self, name, args):
        self.calls.append(name)
        if name == "ADL2_Main_Control_Create":
            self.running += self.start == 0
            return self.start
        if name == "ADL2_Main_Control_Destroy":
            self.running -= 1
            return 0
        if name == "ADL2_Adapter_NumberOfAdapters_Get":
            args[1]._obj.value = 2 * len(self.chips)  # one for each socket of the card
            return 0
        if name == "ADL2_Adapter_AdapterInfo_Get":
            assert args[2] == ctypes.sizeof(args[1])
            for i, row in enumerate(args[1]):
                row.index, (row.bus, row.device, row.function) = i, self.chips[i // 2].place
            return 0
        if name == "ADL2_Graphics_VersionsX2_Get":
            args[1]._obj.adrenalin = b"99.1.1"
            return 1  # fine, with a warning
        chip = self.chips[args[1] // 2]
        if name == "ADL2_Adapter_ASICFamilyType_Get":
            args[2]._obj.value, args[3]._obj.value = chip.kind, 0xFF
            return 0
        if name == "ADL2_New_QueryPMLogData_Get":
            if chip.pmlog is None:
                return -8  # not supported
            log = args[2]._obj
            assert log.size == ctypes.sizeof(log) == 2052
            for place, value in chip.pmlog.items():
                log.sensors[place].supported, log.sensors[place].value = 1, value
            return 0
        if name not in chip.old:
            return -8
        value = chip.old[name]
        if name == "ADL2_Overdrive5_FanSpeed_Get":
            args[3]._obj.value = value[args[3]._obj.kind]
        elif isinstance(value, dict):
            for key, v in value.items():
                setattr(args[-1]._obj, key, v)
        else:
            args[-1]._obj.value = value
        return 0


RX7000 = {1: 2400, 2: 2250, 8: 61, 14: 1450, 15: 44, 19: 97, 23: 210, 27: 78, 73: 255}
RX6000 = {1: 2100, 2: 1990, 8: 55, 14: 0, 15: 0, 19: 3, 23: 34, 27: 58}
INSIDE = {1: 800, 2: 2400, 8: 47, 14: 0, 15: 0, 19: 12, 23: 9}
RX500 = {"ADL2_OverdriveN_PerformanceStatus_Get": {"core": 126000, "memory": 200000, "busy": 88},
         "ADL2_OverdriveN_Temperature_Get": 67000, "ADL2_Overdrive6_CurrentPower_Get": 120 * 256 + 128,
         "ADL2_Overdrive5_FanSpeed_Get": {1: 41, 2: 1700}}
HD = {"ADL2_Overdrive5_CurrentActivity_Get": {"core": 95000, "memory": 125000, "busy": 40},
      "ADL2_Overdrive5_Temperature_Get": {"value": 58500}, "ADL2_Overdrive5_FanSpeed_Get": {1: 35, 2: 1200}}
WINDOWS = {61: {"hertz": 1500 * 10 ** 6, "most": 2500 * 10 ** 6},
           62: {"memory_hertz": 2000 * 10 ** 6, "memory_most": 2250 * 10 ** 6, "rpm": 900, "temperature": 485},
           63: {"rpm": 3000, "temperature_slow": 950}}


class Pretend(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, amdwin.AmdGpu, "use_adl", True)

    def pc(self, *chips, library=None, **kw):
        """A PC with these chips; windows_graphics() of it."""
        self.gdi = Gdi(*chips)
        self.lib = library or AdlLibrary(*[c for c in chips if c.vendor == wingpu.AMD])

        def reader(place, name="", absent=(), builtin=None):
            return amdwin.AmdGpu(place, name, absent, builtin, adl=lambda: amdwin.Adl(library=self.lib),
                                 windows=lambda where: wingpu.Readings(where, self.gdi, wait=lambda s: None))

        makers = {wingpu.AMD: "AMD", wingpu.NVIDIA: "NVIDIA", wingpu.INTEL: "Intel"}
        listed = [(makers.get(c.vendor, ""), c.name) for c in chips]
        return machine.windows_graphics(lambda: listed, running=lambda: wingpu.cards(self.gdi), amd_reader=reader,
                                        **{"nvml": "none", **kw})

    def read(self, *chips, **kw):
        found = self.pc(*chips, **kw)
        self.assertEqual((found.state, found.maker), (LIVE, "AMD"), found.why)
        gpu = found.reader()
        now = gpu.read()
        self.assertEqual({k for k in amdwin.NAMES if now[k] is None}, set(found.absent))
        return found, now, gpu

    def values(self, now):
        return tuple(now[k] for k in ("temp", "power", "gfx", "mem", "fan", "util"))


class Cards(Pretend):
    def test_a_new_card(self):
        found, now, gpu = self.read(Chip("AMD Demo RX 7", 3, pmlog=RX7000))
        self.assertEqual(self.values(now), (61, 255, 2400, 2250, 44, 97))  # the whole card's power
        self.assertEqual((found.builtin, found.memory_mb, found.memory_name), (False, (16384, 12288), "GPU VRAM"))
        self.assertEqual((gpu.fans(1), gpu.details()["driver"], gpu.link()), ([(44, 1450)], "99.1.1", None))
        self.assertEqual(found.absent, ("reasons", "limit", "slow_temp"))

    def test_a_fan_that_stands_still_is_a_reading(self):
        found, now, gpu = self.read(Chip("AMD Demo RX 6", 3, pmlog=RX6000))
        self.assertEqual(self.values(now), (55, 34, 2100, 1990, 0, 3))

    def test_older_cards(self):
        found, now, gpu = self.read(Chip("AMD Demo RX 5", 3, old=RX500))
        self.assertEqual(self.values(now), (67, 120.5, 1260, 2000, 41, 88))
        self.assertEqual(gpu.fans(1), [(41, 1700)])
        found, now, gpu = self.read(Chip("AMD Demo HD", 3, old=HD))
        self.assertEqual(self.values(now), (58, None, 950, 1250, 35, 40))
        self.assertIn("power", found.absent)

    def test_what_a_card_does_not_give_is_left_out(self):
        found, now, gpu = self.read(Chip("AMD Demo", 3, pmlog={1: 700, 8: 40}))
        self.assertEqual(self.values(now), (40, None, 700, None, None, 0))  # Windows knows how busy it is
        self.assertEqual(set(found.absent), {"reasons", "limit", "power", "mem", "fan", "slow_temp"})
        self.assertEqual(tabtext.readings_line(now, found.absent), "40 °C · core 700 MHz · utilisation 0 %")
        alert = GpuMonitor._alert_numbers({"gpu_alert_temp_c": 85, "gpu_alert_seconds": 60, "gpu_alert_rearm_c": 80})
        from hub.gpu import GpuAlert
        self.assertEqual(tabtext.gpu_status({"latest": now, "error": None}, GpuAlert(*alert), found.absent)[0], "good")

    def test_impossible_numbers_are_no_readings(self):
        old = RX500 | {"ADL2_OverdriveN_Temperature_Get": 54000000}
        found, now, gpu = self.read(Chip("AMD Demo RX 5", 3, old=old))
        self.assertIsNone(now["temp"])
        found, now, gpu = self.read(Chip("AMD Demo", 3, pmlog=RX7000 | {8: 0, 28: 0, 73: 0, 1: -1}))
        self.assertEqual((now["temp"], now["power"], now["gfx"]), (78, 210, None))

    def test_windows_alone(self):
        """No library of AMD's: Windows gives some of it."""
        chip = Chip("AMD Demo RX 7", 3, pmlog=RX7000, windows=WINDOWS)
        for library in (AdlLibrary(chip, start=-1), AdlLibrary(chip, missing=["ADL2_Main_Control_Create"]),
                        AdlLibrary(chip, missing=["ADL2_Adapter_AdapterInfo_Get"])):
            found, now, gpu = self.read(chip, library=library)
            self.assertEqual(self.values(now), (48, None, 1500, 2000, 30, 0))
            self.assertEqual((now["slow_temp"], gpu.details()["max_gfx"], gpu.fans(1)), (95, 2500, [(30, 900)]))

    def test_both_fill_each_other_in(self):
        found, now, gpu = self.read(Chip("AMD Demo", 3, pmlog={1: 700, 8: 40}, windows=WINDOWS))
        self.assertEqual(self.values(now), (40, None, 700, 2000, 30, 0))
        self.assertEqual([gpu.details()[k] for k in ("max_gfx", "max_mem")], [None, 2250])  # never two sources in one line

    def test_how_busy_windows_finds_it(self):
        chip, at = Chip("AMD Demo", 3), [0.0]
        r = wingpu.Readings(chip.place, Gdi(chip), clock=lambda: at[0], wait=lambda s: at.__setitem__(0, at[0] + s))
        self.assertEqual(r.load(), 0)
        at[0], chip.busy = at[0] + 1, 7_500_000  # 0.75 of a second, on one engine
        self.assertEqual(r.load(), 75)
        chip.luid += 1  # the driver was updated
        self.assertIsNone(r.load())


class InTheProcessor(Pretend):
    def test_it(self):
        found, now, gpu = self.read(Chip("AMD Radeon(TM) Graphics", 5, memory=512 * MB, kind=0x20, pmlog=INSIDE))
        self.assertEqual((found.builtin, found.memory_name, found.memory_mb), (True, "GPU memory", (512, 12288)))
        self.assertEqual(self.values(now), (47, 9, 800, 2400, None, 12))
        self.assertIn("fan", found.absent)  # it has none of its own
        self.assertEqual(tabtext.gpu_memory(gpu.details()),
                         "no memory of its own: 512 MB of system RAM set aside for it, up to 12 GB more when needed")

    def test_by_its_name_when_the_driver_does_not_say(self):
        for name, inside in (("AMD Radeon(TM) Graphics", True), ("AMD Radeon 780M Graphics", True), ("AMD Radeon(TM) 890M", True),
                             ("AMD Radeon(TM) Vega 8 Graphics", True), ("AMD Radeon RX 7900 XTX", False), ("AMD Radeon RX 6700M", False),
                             ("Radeon RX 580 Series", False), ("Radeon (TM) Pro WX 5100 Graphics", False), ("Radeon RX Vega", False)):
            chip = Chip(name, 5, pmlog=INSIDE)
            found = self.pc(chip, library=AdlLibrary(chip, missing=["ADL2_Adapter_ASICFamilyType_Get"]))
            self.assertEqual(found.builtin, inside, name)


class Fake8GB:
    """An NVIDIA card's reader."""

    def details(self):
        return {"vram": 8 * GB}

    def close(self):
        pass


class NoNvidia:
    def __init__(self):
        raise GpuError("no driver")


class Several(Pretend):
    CARD = Chip("AMD Demo RX", 3, pmlog=RX7000)
    SMALL = Chip("AMD Demo small", 9, memory=4 * GB, pmlog=RX6000)
    INSIDE = Chip("AMD Radeon(TM) Graphics", 12, memory=20 * GB, kind=0x20, pmlog=INSIDE)
    NVIDIA = Chip("NVIDIA Demo", 1, wingpu.NVIDIA, 8 * GB)
    PRETEND = Chip("Microsoft Basic Render Driver", 0, 0x1414, software=True)

    def test_two_amd(self):
        found, now, gpu = self.read(self.INSIDE, self.SMALL, self.CARD, self.PRETEND)
        self.assertEqual((found.name, found.others), ("AMD Demo RX", ["AMD Radeon(TM) Graphics", "AMD Demo small"]))
        self.assertEqual(now["temp"], 61)  # its own readings, not the first one's
        found, now, gpu = self.read(self.INSIDE, self.SMALL)
        self.assertEqual((found.name, now["temp"]), ("AMD Demo small", 55))

    def test_nvidia_beside_the_processors_graphics(self):
        found = self.pc(self.INSIDE, self.NVIDIA, nvml=__file__, nvidia_reader=Fake8GB)
        self.assertEqual((found.maker, found.reader, found.absent, found.memory_mb), ("NVIDIA", None, (), (0, 0)))  # as alone
        self.assertEqual(found.others, ["AMD Radeon(TM) Graphics"])
        self.assertIn("Also here, not read: AMD Radeon(TM) Graphics", specs.gpu_lines({"name": "NVIDIA Demo"}, found))

    def test_of_two_cards_the_one_with_more_memory(self):
        self.assertEqual(self.pc(self.CARD, self.NVIDIA, nvml=__file__, nvidia_reader=Fake8GB).name, "AMD Demo RX")
        self.assertEqual(self.pc(self.SMALL, self.NVIDIA, nvml=__file__, nvidia_reader=Fake8GB).maker, "NVIDIA")

    def test_nvidia_that_does_not_answer(self):
        found = self.pc(self.INSIDE, self.NVIDIA, nvml=__file__, nvidia_reader=NoNvidia)
        self.assertEqual((found.maker, found.others), ("AMD", ["NVIDIA Demo"]))
        self.assertEqual(self.pc(self.INSIDE, self.NVIDIA).maker, "AMD")  # no nvml.dll

    def test_nvml_left_over_from_an_earlier_card(self):
        found = self.pc(self.CARD, nvml=__file__, nvidia_reader=lambda: self.fail("not asked"))
        self.assertEqual((found.maker, found.live), ("AMD", True))

    def test_every_handle_is_given_back(self):
        found = self.pc(self.INSIDE, self.CARD, self.PRETEND)
        self.assertEqual((self.gdi.open, self.lib.running), (0, 0))
        gpu = found.reader()
        self.assertEqual((self.gdi.open, self.lib.running), (1, 1))
        gpu.close()
        self.assertEqual((self.gdi.open, self.lib.running), (0, 0))


class Drivers(Pretend):
    def test_none_or_a_very_old_one(self):
        chip = Chip("Microsoft Basic Display Adapter", 3)
        found = self.pc(chip, library=AdlLibrary(start=-1))
        self.assertEqual((found.state, found.maker), (UNSUPPORTED, "AMD"))
        self.assertIn("AMD's own driver isn't installed", found.why)
        beside = self.pc(chip, Several.NVIDIA, library=AdlLibrary(start=-1), nvml=__file__, nvidia_reader=Fake8GB)
        self.assertEqual((beside.maker, beside.live), ("NVIDIA", True))

    def test_one_that_crashes(self):
        class Crash(AdlLibrary):
            def _answer(self, name, args):
                if name == "ADL2_New_QueryPMLogData_Get":
                    raise OSError("access violation")
                return super()._answer(name, args)

        chip = Chip("AMD Demo", 3, pmlog=RX7000, windows=WINDOWS)
        found, now, gpu = self.read(chip, library=Crash(chip))
        self.assertEqual(now["temp"], 48)

    def test_one_that_never_comes_back(self):
        def work():
            if amdwin.AmdGpu.use_adl:
                time.sleep(3)
            return "without it"

        began = time.monotonic()
        self.assertEqual(amdwin.patient(work, 0.2), "without it")
        self.assertLess(time.monotonic() - began, 1.5)
        self.assertFalse(amdwin.AmdGpu.use_adl)

    def test_no_such_library_here(self):
        with self.assertRaises(GpuError):
            amdwin.Adl(path=os.path.join(PROJECT, "not-there.dll"))

    def test_asleep_at_the_start(self):
        chip = Chip("AMD Demo", 3, pmlog={})
        found = self.pc(chip)
        self.assertEqual((found.live, found.absent), (True, ("reasons", "limit")))
        gpu = found.reader()
        self.assertEqual(self.values(gpu.read()), (None,) * 6)
        chip.pmlog = RX7000
        self.assertEqual(gpu.read()["temp"], 61)

    def test_only_calls_that_read(self):
        chips = [Chip("AMD Demo", 3, pmlog=RX7000), Chip("AMD Demo old", 4, old=RX500 | HD)]
        found = self.pc(*chips)
        for chip in chips:
            gpu = amdwin.AmdGpu(chip.place, adl=lambda: amdwin.Adl(library=self.lib), windows=lambda p: wingpu.Readings(p, self.gdi))
            gpu.read(), gpu.details(), gpu.fans(1), gpu.link(), gpu.close()
        self.assertTrue(found.live)
        control = {"ADL2_Main_Control_Create", "ADL2_Main_Control_Destroy"}
        self.assertEqual(set(self.lib.calls) - control, amdwin.Adl.CALLS)  # every one was tried here
        self.assertTrue(all(c.endswith("_Get") for c in amdwin.Adl.CALLS))
        with self.assertRaises(ValueError):
            amdwin.Adl(library=self.lib)._call("ADL2_Overdrive5_FanSpeed_Set", 0)
        for name in ("amdwin", "wingpu"):
            with open(os.path.join(PROJECT, "hub", f"{name}.py"), encoding="utf-8") as f:
                self.assertEqual(re.findall(r"\b(?:ADL\w*_(?:Set|Start|Reset|Restore)\w*|D3DKMT(?!Enum|Query|Close)[A-Z][a-z]\w*)", f.read()), [])


class Memory(Pretend):
    def sampler(self, counters, arrays):
        s = WindowsSampler(counters)
        s._array = lambda key: arrays[key]
        s.process_list = lambda: [(42, "llama-server.exe", 0, 0.0, 0, 900 * MB), (43, "ollama.exe", 0, 0.0, 0, 50 * MB)]
        s.classify = lambda pid, name: (name.removesuffix(".exe"), False)
        return s

    def test_each_model_and_the_card_shown(self):
        found = self.pc(Several.INSIDE, Several.CARD)
        card, inside = (wingpu.counter_of(c.place, lambda: wingpu.cards(self.gdi)) for c in (Several.CARD, Several.INSIDE))
        self.assertEqual(card, "luid_0x00000000_0x00001003_")
        arrays = {"proc_ded": {f"pid_42_{card.upper()}phys_0": 6000 * MB}, "proc_sh": {f"pid_42_{card}phys_0": 200 * MB},
                  "ad_ded": {f"{card.upper()}phys_0".replace("LUID", "luid"): 7000 * MB, f"{inside}phys_0": 9000 * MB},
                  "ad_sh": {f"{card}phys_0": 300 * MB, f"{inside}phys_0": 4000 * MB}}
        now = self.sampler(lambda: card, arrays).sample()
        self.assertEqual((now["gpu_ded"], now["gpu_sh"]), (7000, 300))  # not the other chip's
        row = next(r for r in now["procs"] if r["pid"] == 42)
        self.assertEqual((row["vram"], row["shared"], row["llm"]), (6000, 200, True))
        self.assertEqual(self.sampler(None, arrays).sample()["gpu_ded"], 9000)  # the only card: as before
        self.assertTrue(callable(found.counters))

    def test_the_card_has_a_new_number_after_a_driver_update(self):
        names = ["luid_0x00000000_0x00000001_"]
        s = self.sampler(lambda: names[0], {"proc_ded": {}, "proc_sh": {}, "ad_sh": {},
                                            "ad_ded": {"luid_0x00000000_0x00000002_phys_0": 5 * MB, "luid_0x00000000_0x00000003_phys_0": MB}})
        s.sample()
        names[0] = "luid_0x00000000_0x00000003_"
        self.assertEqual(s.sample()["gpu_ded"], 1)

    def test_its_name_and_size_come_from_windows(self):
        folder = tempfile.mkdtemp(prefix="hub-test-")
        self.addCleanup(shutil.rmtree, folder, True)
        found = self.pc(Several.CARD)
        monitor = Monitor(sampler=self.sampler(None, dict.fromkeys(("proc_ded", "proc_sh", "ad_ded", "ad_sh"), {})), interval=0.05,
                          log_dir=folder, graphics=found)
        monitor.start()
        self.addCleanup(monitor.stop)
        end = time.monotonic() + 10
        while not monitor.points and time.monotonic() < end:
            time.sleep(0.02)
        self.assertEqual((monitor.gpu_name, monitor.vram_total), ("AMD Demo RX", 16384))


class Whole(Pretend):
    def test_monitor_page_and_log(self):
        folder = tempfile.mkdtemp(prefix="hub-test-")
        self.addCleanup(shutil.rmtree, folder, True)
        chip = Chip("AMD Demo", 3, pmlog={1: 700, 8: 91, 19: 5})
        found = self.pc(chip)
        m = GpuMonitor(reader=found.reader, log_dir=folder, settings={"gpu_alert_temp_c": 85, "gpu_alert_seconds": 2, "gpu_alert_rearm_c": 80})
        for i in range(4):
            m.step(NOW + i)
        d = m.data()
        self.assertEqual((d["error"], m.alerts.get_nowait()[0]), (None, "GPU temperature"))
        self.assertEqual(tabtext.gpu_detail_lines(d["detail"], d["latest"]), [("card", "Driver 99.1.1 · 16 GB VRAM")])
        self.assertNotIn("PCIe", cards.gpu_detail("card", "AMD")[1])
        chip.pmlog = {}  # it falls asleep, and wakes up
        m.step(NOW + 5)
        self.assertEqual(m.data()["error"], amdwin.GONE)
        chip.pmlog = {1: 700, 8: 50, 19: 5}
        m.step(NOW + 16)
        self.assertEqual((m.data()["error"], m.data()["latest"]["temp"]), (None, 50))
        m._close()
        m.csv.close()
        with open(d["log_path"], encoding="utf-8", newline="") as f:
            row = next(csv.DictReader(f))
        self.assertEqual([row[k] for k in ("temp_c", "power_w", "mem_clock_mhz", "fan_pct", "util_pct")], ["91", "", "", "", "5"])

    def test_llama_cpp_on_amd_cards(self):
        """Its log names the cards by what it runs them with."""
        for device in ("Vulkan", "ROCm", "CUDA"):
            lines = [f"load_tensors:      {device}0 model buffer size =  3000.00 MiB", f"load_tensors:  {device}1 model buffer size =  2000.00 MiB",
                     f"load_tensors:  {device}_Host model buffer size =   900.00 MiB", "load_tensors:   CPU_Mapped model buffer size =   100.00 MiB",
                     f"llama_kv_cache:    {device}0 KV buffer size =   300.00 MiB", f"llama_kv_cache:    {device}1 KV buffer size =   200.00 MiB"]
            split = usage.parse_buffers(lines)
            self.assertEqual((split["weights"], split["context"]), (5000, 500), device)
            self.assertEqual(usage.parse_buffers(lines[:1] * 2)["weights"], 3000)  # loaded twice, the first time to measure


class ThisPc(unittest.TestCase):
    """The real Windows calls, whatever the maker: only what must hold for any card."""

    def test_what_windows_says(self):
        found = wingpu.cards()
        if not found:
            self.skipTest("no graphics chip here")
        r = wingpu.Readings(found[0].place)
        now, load = r.read(), r.load()
        r.close()
        self.assertTrue(found[0].name and found[0].vendor)
        self.assertTrue(load is None or 0 <= load <= 100)
        self.assertTrue(now["temp"] is None or 0 < now["temp"] < 130)
        self.assertEqual(wingpu.counter_of(found[0].place), found[0].counter)


if __name__ == "__main__":
    unittest.main()
