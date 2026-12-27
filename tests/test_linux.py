"""The Linux readers: which computer this is, AMD and NVIDIA graphics, temperatures and fans, drives, one window.
Made-up /sys and /proc folders only: nothing real is read, started or written to. Linux only.

    python3 tests/test_linux.py
"""
import os
import shutil
import json
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT)

from hub.system import LINUX  # noqa: E402

if not LINUX:
    print("Not run on Windows: the Linux readers.")
    sys.exit()

DATA = tempfile.mkdtemp(prefix="hub-linux-data-")
os.environ["XDG_DATA_HOME"] = DATA  # never the real settings and logs

from hub import amdgpu, hwtext, machine, ollama, runner, tabtext, where  # noqa: E402
from hub.gpu import GpuError  # noqa: E402
from hub.hwmon import Sensors  # noqa: E402
from hub.linux import LinuxSampler, drives, process_list, screens  # noqa: E402
from hub.machine import LIVE, NONE, UNSUPPORTED  # noqa: E402
from hub.profiles import Profile  # noqa: E402

def tearDownModule():
    shutil.rmtree(DATA, ignore_errors=True)


MB, GB = 1024 ** 2, 1024 ** 3
DESKTOP, NOTEBOOK = 3, 10
SCLK = "0: 500Mhz\n1: 1200Mhz *\n2: 2500Mhz\n"


class FakeNvml:
    """An NVIDIA card in a laptop: it tells no fan."""
    name = "NVIDIA Demo 4070"

    def read(self):
        return {"temp": 50, "power": 60.0, "fan": None, "limit": None, "slow_temp": 95}

    def details(self):
        return {"vram": 8 * GB}

    def close(self):
        pass


class NoNvml:
    def __init__(self):
        raise GpuError("no driver")


class Computer(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.mkdtemp(prefix="hub-linux-")
        self.addCleanup(shutil.rmtree, self.top)
        self.sys, self.proc = f"{self.top}/sys", f"{self.top}/proc"
        os.makedirs(f"{self.sys}/block")
        os.makedirs(self.proc)

    def put(self, folder, **files):
        os.makedirs(folder, exist_ok=True)
        for name, value in files.items():
            os.makedirs(os.path.dirname(f"{folder}/{name}"), exist_ok=True)
            with open(f"{folder}/{name}", "w", encoding="utf-8") as f:
                f.write(f"{value}\n")
        return folder

    def case(self, kind):
        self.put(f"{self.sys}/class/dmi/id", chassis_type=kind)

    def card(self, vendor, slot="0000:01:00.0", **files):
        return self.put(f"{self.sys}/bus/pci/devices/{slot}", **{"class": "0x030000", "vendor": vendor, "device": "0xffff",
                                                                "revision": "0x00", **files})

    def amd(self, builtin, slot="0000:04:00.0", **files):
        folder = self.card("0x1002", slot, mem_info_vram_total=(2 if builtin else 16) * GB, mem_info_vram_used=GB,
                           mem_info_gtt_total=12 * GB, mem_info_gtt_used=300 * MB, gpu_busy_percent=37, pp_dpm_sclk=SCLK,
                           pp_dpm_mclk="0: 400Mhz\n1: 900Mhz *\n", **files)
        chip = {"name": "amdgpu", "temp1_label": "edge", "temp1_input": 51000, "power1_input": 9000000}
        chip |= {"in1_label": "vddnb"} if builtin else {"pwm1": 102, "pwm1_max": 255, "fan1_input": 1300,
                                                         "power1_cap": 200000000, "temp1_crit": 100000}
        self.put(f"{folder}/hwmon/hwmon3", **chip)
        return folder

    def graphics(self, nvml=NoNvml):
        return machine.linux_graphics(self.sys, nvml, self.proc)


class Detect(Computer):
    def test_laptop_or_desktop(self):
        for kind, laptop in ((DESKTOP, False), (NOTEBOOK, True), (31, True), (13, False)):
            self.case(kind)
            self.assertEqual(machine._linux_laptop(self.sys), laptop, kind)

    def test_a_case_that_says_nothing_goes_by_the_battery(self):
        self.case(2)
        self.assertFalse(machine._linux_laptop(self.sys))
        self.put(f"{self.sys}/class/power_supply/hidpp_battery_0", type="Battery", scope="Device")
        self.assertFalse(machine._linux_laptop(self.sys))  # a mouse's
        self.put(f"{self.sys}/class/power_supply/BAT0", type="Battery")
        self.assertTrue(machine._linux_laptop(self.sys))

    def test_no_graphics(self):
        self.put(f"{self.sys}/bus/pci/devices/0000:02:00.0", **{"class": "0x020000", "vendor": "0x8086"})  # a network card
        self.assertEqual(self.graphics().state, NONE)

    def test_nvidia(self):
        self.card("0x10de")
        self.amd(True)
        found = self.graphics(FakeNvml)
        self.assertEqual((found.state, found.name, found.maker, found.builtin), (LIVE, FakeNvml.name, "NVIDIA", False))
        self.assertEqual((found.absent, len(found.others), found.tells_shared), (("fan", "limit"), 1, False))

    def test_an_amd_card_with_more_memory_goes_first(self):
        self.card("0x10de")
        self.amd(False)  # 16 GB, the NVIDIA one has 8
        found = self.graphics(FakeNvml)
        self.assertEqual((found.maker, found.memory_mb[0], len(found.others)), ("AMD", 16384, 1))

    def test_nvidia_without_its_driver_says_so(self):
        self.card("0x10de")
        found = self.graphics()
        self.assertEqual((found.state, found.maker), (UNSUPPORTED, "NVIDIA"))
        self.assertIn("driver isn't installed", found.why)

    def test_nvidia_without_its_driver_beside_amd(self):
        self.card("0x10de")
        self.amd(True)
        self.assertEqual((self.graphics().state, self.graphics().maker), (LIVE, "AMD"))

    def test_intel(self):
        self.card("0x8086")
        found = self.graphics()
        self.assertEqual((found.state, found.maker), (UNSUPPORTED, "Intel"))
        self.assertIn("Intel", found.why)

    def test_amd_with_the_old_driver(self):
        self.card("0x1002")  # none of amdgpu's files
        self.assertEqual(self.graphics().state, UNSUPPORTED)

    def test_the_processors_name_tells_its_graphics(self):
        self.put(self.proc, cpuinfo="model name\t: AMD Demo 7 w/ Radeon 999M")
        self.amd(True)
        found = self.graphics()
        self.assertTrue(found.name)
        self.assertEqual(machine._processor_graphics(self.proc), "AMD Radeon 999M")

    def test_a_card_goes_before_the_processors_graphics(self):
        self.amd(True, "0000:01:00.0")
        self.amd(False, "0000:09:00.0")
        found = self.graphics()
        self.assertEqual((found.builtin, found.memory_mb, found.memory_name), (False, (16384, 12288), "GPU VRAM"))
        self.assertEqual(len(found.others), 1)


class Amd(Computer):
    def test_builtin(self):
        gpu = amdgpu.AmdGpu(self.amd(True), "AMD Demo")
        self.assertTrue(gpu.builtin)
        now = gpu.read()
        self.assertEqual([now[k] for k in ("temp", "power", "gfx", "mem", "util", "fan", "limit")],
                         [51, 9.0, 1200, 900, 37, None, None])
        self.assertEqual(gpu.absent, ("reasons", "limit", "fan", "slow_temp", "mem"))
        alert = types.SimpleNamespace(temp=85, secs=60, rearm=80)
        with mock.patch.object(tabtext.cards, "gpu_alert_text", lambda a: ""):
            self.assertEqual(tabtext.gpu_status({"latest": now, "error": None}, alert, gpu.absent)[:2], ("good", "GPU OK."))
        self.assertEqual(gpu.memory(), (GB, 300 * MB))
        found = self.graphics()
        self.assertEqual((found.builtin, found.memory_name, found.short_memory_name), (True, "GPU memory", "GPU mem"))
        text = tabtext.gpu_memory(gpu.details())
        self.assertIn("no memory of its own", text)
        self.assertIn("system RAM", text)
        self.assertNotIn("VRAM", text)

    def test_card(self):
        gpu = amdgpu.AmdGpu(self.amd(False, current_link_speed="16.0 GT/s PCIe", current_link_width=16), "AMD Demo")
        now = gpu.read()
        self.assertEqual((gpu.builtin, now["fan"], now["limit"], now["slow_temp"]), (False, 40, 200.0, 100))
        self.assertEqual((gpu.fans(1), gpu.link(), gpu.absent), ([(40, 1300)], (4, 16), ("reasons",)))
        self.assertEqual(tabtext.gpu_memory(gpu.details()), "16 GB VRAM")

    def test_a_sleeping_card_is_not_woken(self):
        gpu = amdgpu.AmdGpu(self.amd(False, **{"power/runtime_status": "suspended"}))
        self.assertEqual((gpu.memory(), gpu.read()["temp"], gpu.silent), ((0, 0), None, amdgpu.ASLEEP))

    def test_nothing_is_ever_written(self):
        folder = self.amd(False)
        before = {}
        for where, _, names in os.walk(folder):
            for name in names:
                os.chmod(f"{where}/{name}", 0o444)
                before[f"{where}/{name}"] = os.stat(f"{where}/{name}").st_mtime_ns
        gpu = amdgpu.AmdGpu(folder)
        gpu.read(), gpu.details(), gpu.link(), gpu.fans(1), gpu.memory(), gpu.close()
        self.assertEqual({p: os.stat(p).st_mtime_ns for p in before}, before)
        for name in ("amdgpu", "hwmon", "linux", "machine", "system"):
            with open(f"{PROJECT}/hub/{name}.py", encoding="utf-8") as f:
                self.assertNotRegex(f.read(), r"""open\([^)]*["'](?:w|a|r\+)|\.write\(|os\.write""", name)

    def test_memory_of_each_program(self):
        folder = f"{self.proc}/42"
        os.makedirs(f"{folder}/fd")
        text = "drm-pdev:\t0000:04:00.0\ndrm-client-id:\t7\ndrm-resident-vram:\t2048 KiB\ndrm-resident-gtt:\t1024 KiB"
        for fd in ("5", "6"):  # the same client twice
            os.symlink("/dev/dri/renderD128", f"{folder}/fd/{fd}")
            self.put(f"{folder}/fdinfo", **{fd: text})
        clients = amdgpu.Clients("0000:04:00.0", self.proc, f"{self.top}/none")
        self.assertEqual(clients.read([42, 43]), {42: (2 * MB, MB)})
        self.assertEqual(clients.read([43]), {})

    def test_the_sampler(self):
        self.amd(True)
        found = self.graphics()
        rows = lambda: [(42, "llama-server", 1, 0.0, 0.0, 900 * MB)]  # noqa: E731
        sampler = LinuxSampler(found, rows)
        sampler.classify = lambda pid, name: (name, False)
        now = sampler.sample()
        self.assertEqual((now["gpu_ded"], now["gpu_sh"], now["procs"][0]["ram"]), (1024, 300, 900))
        none = LinuxSampler(machine.Graphics(NONE), rows)
        none.classify = sampler.classify
        self.assertEqual(none.sample()["gpu_ded"], 0)


class Readings(Computer):
    def chip(self, n, name, **files):
        return self.put(f"{self.sys}/class/hwmon/hwmon{n}", name=name, **files)

    def test_temperatures_and_fans(self):
        self.chip(0, "coretemp", temp1_label="Package id 0", temp1_input=48000, temp2_label="Core 0", temp2_input=47000,
                  temp3_label="Core 1", temp3_input=50000)
        self.chip(1, "nct6798", temp1_label="SYSTIN", temp1_input=33000, temp2_label="CPUTIN", temp2_input=40000,
                  temp3_label="AUXTIN", temp3_input=-60000, fan1_input=900, in0_input=1020)
        self.chip(2, "spd5118", temp1_input=36250)
        self.chip(3, "amdgpu", temp1_input=60000)
        got = Sensors(self.sys).reading(100.0)
        self.assertEqual((got["cpu"]["package"], got["cpu"]["hottest"]), (48, 50))
        self.assertEqual(got["temps"], [("SYSTIN", 33)])  # no copy of the processor's, nothing unconnected
        self.assertEqual((got["fans"], got["volts"], got["dimms"]), ([("Fan 1", 900)], [("nct6798 0", 1.02)], [(1, 36.2)]))

    def test_ryzen(self):
        self.chip(0, "k10temp", temp1_label="Tctl", temp1_input=61000)
        got = Sensors(self.sys).reading(1.0)["cpu"]
        self.assertEqual((got["package"], got["hottest"]), (61, None))

    def test_no_sensors_at_all(self):
        got = Sensors(self.sys).reading(1.0)
        self.assertEqual((got["temps"], got["fans"], got["cpu"]["package"]), ([], [], None))

    def test_battery_text(self):
        self.assertEqual(hwtext.battery({}), "")
        self.assertEqual(hwtext.battery({"battery": 80, "plugged": True}), "battery 80 % · plugged in")
        self.assertIn("left", hwtext.battery({"battery": 80, "plugged": False, "battery_left": 7200}))

    def test_programs_and_odd_text(self):
        self.assertIsInstance(process_list(self.proc), list)
        self.assertEqual((drives(self.sys), list(screens("nonsense"))), ([], []))


LLAMA = """#!%s
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
    def log_message(self, *a): pass
assert "--offline" in sys.argv
HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), Health).serve_forever()
""" % sys.executable
OLLAMA = """#!%s
import sys, urllib.request
assert sys.argv[1] == "stop" and len(sys.argv) == 3
urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:PORT/fake-stop", b""))
""" % sys.executable


class Models(Computer):
    """Found, started and stopped, with programs that only pretend. No model is loaded."""

    def setUp(self):
        super().setUp()
        self.bin = f"{self.top}/home/.local/bin"
        os.makedirs(self.bin)
        # only ~/.local/bin has them, as when started from the desktop
        for patch in (mock.patch.dict(os.environ, HOME=f"{self.top}/home", PATH="/usr/bin:/bin"),
                      mock.patch.object(runner, "LOG_DIR", f"{self.top}/logs"),
                      mock.patch.object(runner.chat, "close_chat"),
                      mock.patch.object(runner, "LINUX_BIN", ("~/.local/bin",))):
            patch.start()
            self.addCleanup(patch.stop)

    def program(self, name, text):
        with open(f"{self.bin}/{name}", "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(f.name, 0o755)
        return f.name

    @staticmethod
    def free_port():
        with ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as s:
            return s.server_address[1]

    def until(self, check, secs=15):
        end = time.time() + secs
        while not check():
            self.assertLess(time.time(), end, "it took too long")
            time.sleep(0.05)

    def llama(self):
        return Profile(name="Demo", model=f"{self.top}/demo model.gguf", port=self.free_port(), open_chat=False)

    def test_llama_start_and_stop(self):
        self.program("llama-server", LLAMA)
        r, p = runner.Runner(), self.llama()
        r.start(p)
        self.addCleanup(r.shutdown)
        self.until(lambda: r.state == runner.READY)
        self.assertEqual([(pid, port) for pid, port, _ in runner.find_llama_servers() if port == p.port], [(r.proc.pid, p.port)])
        r.shutdown()
        self.assertEqual(r.state, runner.IDLE)
        self.assertFalse(runner.port_in_use(p.port))

    def test_one_from_an_earlier_session_is_taken_over(self):
        path, p = self.program("llama-server", LLAMA), self.llama()
        old = subprocess.Popen([path, *runner.llama_command(p)[1:]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(old.wait)
        self.addCleanup(old.kill)
        self.until(lambda: runner.health_ok(p.port))
        r = runner.Runner()
        r.adopt([p])
        self.until(lambda: r.state == runner.READY)
        r.shutdown()
        self.assertIsNotNone(old.wait(10))

    def test_llama_missing(self):
        r = runner.Runner()
        r._start(self.llama())
        text = [e for e in list(r.events.queue) if e[0] == "error"][0][2]
        self.assertIn("not installed", text)
        self.assertNotIn("PowerShell", text)

    def test_ollama_start_and_stop(self):
        loaded = []

        class Service(BaseHTTPRequestHandler):
            def answer(self, data):
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.answer({"models": [{"name": n, "size": 10, "size_vram": 10} for n in loaded]})

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/api/generate":
                    loaded[:] = [json.loads(body)["model"]]
                elif self.path == "/fake-stop":
                    loaded.clear()
                self.answer({})

            def log_message(self, *a):
                pass

        service = ThreadingHTTPServer(("127.0.0.1", 0), Service)
        threading.Thread(target=service.serve_forever, daemon=True).start()
        self.addCleanup(service.server_close)
        self.addCleanup(service.shutdown)
        port = service.server_address[1]
        self.program("ollama", OLLAMA.replace("PORT", str(port)))
        with mock.patch.object(ollama, "PORT", port):
            r = runner.Runner()
            r.start(Profile(name="Demo", kind="ollama", model="demo:1b", open_chat=False))
            self.until(lambda: r.state == runner.READY)
            self.assertEqual(loaded, ["demo:1b"])
            r.shutdown()
            self.assertEqual((loaded, r.state), ([], runner.IDLE))

    def test_ollama_missing_or_not_running(self):
        for there, said in ((False, "not installed"), (True, "systemctl start ollama")):
            if there:
                self.program("ollama", OLLAMA)
            with mock.patch.object(ollama, "PORT", self.free_port()):
                r = runner.Runner()
                r._start(Profile(name="Demo", kind="ollama", model="demo:1b"))
                self.assertIn(said, [e for e in list(r.events.queue) if e[0] == "error"][0][2])


class Rules(Computer):
    def test_files_are_in_the_usual_folder(self):
        self.assertEqual((where.HOME, where.DATA), (f"{DATA}/praetorium",) * 2)

    def test_one_window(self):
        """A second launch asks the first to show itself, and ends."""
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); sys.dont_write_bytecode = True\n"
                "from hub import single\nlock, mine = single.claim(sys.argv[2])\n"
                "if mine: single.listen(lambda: print('shown', flush=True))\n"
                "print(mine, flush=True)\n"
                "for _ in range(100 if mine else 0): time.sleep(.05)")
        run = [sys.executable, "-c", code, PROJECT, self.top]
        env = {**os.environ, "XDG_DATA_HOME": self.top}
        first = subprocess.Popen(run, stdout=subprocess.PIPE, text=True, env=env)
        try:
            self.assertEqual(first.stdout.readline(), "True\n")
            self.assertEqual(subprocess.run(run, capture_output=True, text=True, env=env, timeout=20).stdout, "False\n")
            self.assertEqual(first.stdout.readline(), "shown\n")
        finally:
            first.kill()
            first.communicate()
        after = subprocess.run([*run[:2], code.replace("100 if mine", "0 if mine"), *run[3:]], capture_output=True, text=True,
                               env=env, timeout=20)
        self.assertEqual(after.stdout, "True\n")  # nothing is left behind by one that was killed


if __name__ == "__main__":
    unittest.main()
