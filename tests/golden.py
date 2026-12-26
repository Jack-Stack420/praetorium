"""Golden output: what the window shows, copies, opens and logs, built from fake services and data.

    python tests\\golden.py OUT.txt                  write the current code's output
    python tests\\golden.py OUT.txt --against OLD    also compare; exit code 1 if anything differs

Take OUT before a change and compare after it. Nothing real is read or touched: hub\\ is copied to a
temporary folder and run from there, every monitor gets a fake source, and starting a program,
reaching the network, Explorer, Notepad and the clipboard are all blocked or recorded. No model is
loaded, no hardware is written to and the sensor task is never run or ended. The Classic window
opens off screen while it runs. The Library tab gets fake model folders and a fake Ollama list.
Compare outputs made on the same PC (Tk sizes depend on it).
"""
import argparse
import copy
import datetime as dt
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import time
import tkinter as tk
import urllib.request

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = dt.datetime(2026, 3, 15, 12, 0, 0).timestamp()
GB = 1024 ** 3

parser = argparse.ArgumentParser()
parser.add_argument("out")
parser.add_argument("--against")
args = parser.parse_args()

WORK = tempfile.mkdtemp(prefix="hub-golden-")
shutil.copytree(os.path.join(PROJECT, "hub"), os.path.join(WORK, "hub"), ignore=shutil.ignore_patterns("__pycache__"))
sys.path.insert(0, WORK)
sys.dont_write_bytecode = True
LOGS = os.path.join(WORK, "logs")


def blocked(*a, **k):
    raise RuntimeError("golden.py: starting programs and network use are blocked")


subprocess.Popen = subprocess.run = os.startfile = urllib.request.urlopen = blocked
time.time = lambda: NOW  # Tk's timers and thread waits use other clocks

from hub import (app as app_module, core as core_module, dialogs, gpu as gpu_module,  # noqa: E402
                 library, opening, sensors as sensors_module, tuning)
from hub.agents import AgentMonitor  # noqa: E402
from hub.gpu import GpuMonitor  # noqa: E402
from hub.hardware import HardwareMonitor  # noqa: E402
from hub.machine import Machine  # noqa: E402
from hub.profiles import ProfileStore  # noqa: E402
from hub.runner import IDLE, READY  # noqa: E402
from hub.sampler import Monitor  # noqa: E402
from hub.traffic import TrafficMonitor  # noqa: E402
from hub.system import LINUX  # noqa: E402
from hub.views import tips as tips_module  # noqa: E402

if LINUX:
    from hub import xscreens
    xscreens._run = lambda *command: ""  # the desktop isn't asked for its size

CALLS = []  # what would have left the Hub, in order


def note(*what):
    CALLS.append(list(what))


def taken():
    out = list(CALLS)
    CALLS.clear()
    return out


opening.folder = lambda path: note("open folder", path)
opening.file = lambda path: note("open file", path)
tk.Misc.clipboard_clear = lambda self, **k: None
tk.Misc.clipboard_append = lambda self, text, **k: note("clipboard", text)
for name in ("showwarning", "showerror", "showinfo"):
    setattr(dialogs, name, lambda title, text, parent=None, n=name: note(n, title, text))
dialogs.askyesnocancel = lambda title, text, parent=None: note("ask", title, text)

TIPS = []  # (widget, provider) of the window being built
_add_tip = tips_module.Tips.add


def add_tip(self, widget, provider):
    TIPS.append((widget, provider))
    _add_tip(self, widget, provider)


tips_module.Tips.add = add_tip


_destroy = app_module.HubApp.destroy


def destroy(self):
    for timer in self.tk.splitlist(self.tk.call("after", "info")):
        self.tk.call("after", "cancel", timer)  # or Tk complains about each one once the window is gone
    _destroy(self)


app_module.HubApp.destroy = destroy


# ---- fake services
def flush(*logs):
    for log in logs:
        if log.file:
            log.file.flush()


class FakeRunner:
    def __init__(self):
        self.events = queue.Queue()
        self.profile, self.state, self.proc = None, IDLE, None
        self.peaks = tuning.PeakTracker()

    def start(self, p):
        note("start", p.id)

    def stop(self):
        note("stop")

    def shutdown(self):
        note("shutdown")


class FakeMonitor(Monitor):
    def start(self):
        pass

    def stop(self):
        flush(self.csv)


class FakeNvml:
    n = 0

    def read(self):
        FakeNvml.n += 1
        k = FakeNvml.n % 20
        return {"temp": 50 + k, "power": 100.25 + k, "limit": 220.0, "gfx": 1800 + k, "mem": 7000, "fan": 30 + k,
                "util": 40 + k, "reasons": 0x4, "slow_temp": 93, "name": "Fake RTX"}

    def details(self):
        return {"name": "Fake RTX", "vram": 8 * GB, "driver": "999.99", "max_gfx": 1950, "max_mem": 7500,
                "default_limit": 250.0, "pcie_max": (4, 16), "fans": 2}

    def link(self):
        return (1, 16)

    def fans(self, count):
        return [(30, 1200), (31, None)][:count]

    def close(self):
        pass


class FakeGpu(GpuMonitor):
    def start(self):
        pass

    def stop(self):
        flush(self.csv)


class FakeSource:
    n = 0

    def cores(self):
        return [("P", 0), ("P", 0), ("P", 1), ("P", 1), ("E", 2), ("E", 3)]

    def fixed(self):
        stick = {"size": 16 * GB, "type": "DDR5", "speed": 5600, "maker": "Maker", "part": "PART1"}
        return {"cpu_name": "14th Gen Intel(R) Core(TM) i7 CPU", "modules": [stick, dict(stick)], "slots": 4,
                "disks": {0: {"model": "Fast SSD", "kind": "SSD", "size": 1e12},
                          1: {"model": "Big Disk", "kind": "HDD", "size": 4e12}},
                "adapters": {"Ethernet": "Fake adapter"}}

    def counters(self):
        FakeSource.n += 1
        k = FakeSource.n % 10
        return {"base": 3500, "perf": 110 + k, "cached": 8 * GB, "pagefile_pct": 12.0,
                "disks": {0: {"letters": ["C:", "D:"], "read": 1e6 + k * 1e4, "write": 2e5, "busy": 7.5},
                          1: {"letters": ["E:"], "read": 0.0, "write": 500.0, "busy": 0.0}}}

    def per_thread(self):
        return [10.0, 20.0, 30.0, 40.0, 5.0, 95.0]

    def performance(self):
        return {"processes": 250, "threads": 3200, "handles": 123456, "total": 32 * GB, "available": 12 * GB,
                "commit": 24 * GB, "commit_limit": 40 * GB}

    def net_counters(self):
        return {"Ethernet": (10 ** 9 + FakeSource.n * 500000, 10 ** 8 + FakeSource.n * 20000)}

    def volumes(self):
        return {"C:": 0, "D:": 0, "E:": 1}

    def rebuild(self):
        pass

    def space(self, volumes):
        return {"C:": (900 * GB, 300 * GB), "D:": (50 * GB, 10 * GB), "E:": (3700 * GB, 1200 * GB)}

    def adapters(self):
        return {"Ethernet": {"up": True, "speed": 1000, "ip": "192.0.2.10"}}

    def pagefile_total(self):
        return 8 * GB

    def boot_time(self):
        return NOW - 90000

    def drive_health(self):
        return {0: 0, 1: 0}

    def specs(self):
        return {"cpu": {"name": "14th Gen Intel(R) Core(TM) i7 CPU", "cores": 4, "threads": 6, "base_mhz": 3500},
                "board": {"maker": "Board Maker", "model": "FAKE BOARD"},
                "bios": {"maker": "BIOS Maker", "version": "F1", "date": "2026-01-02"},
                "os": {"name": "Microsoft Windows 11 Pro", "release": "24H2", "version": "10.0.26100",
                       "build": "26100.1"},
                "drives": [{"number": 0, "model": "Fast SSD", "size": 1e12, "kind": "SSD", "bus": "NVMe"},
                           {"number": 1, "model": "Big Disk", "size": 4e12, "kind": "HDD", "bus": "SATA"}]}

    def displays(self):
        return [{"name": "Fake Screen", "width": 2560, "height": 1440, "hz": 144, "scale": 125, "main": True}]

    def processes(self):
        return [(11, "alpha.exe", 1.0, 10.0 + FakeSource.n, 500 * 1024 ** 2, 0),
                (12, "beta.EXE", 1.0, 5.0, 900 * 1024 ** 2, 0), (13, "alpha.exe", 2.0, 3.0, 100 * 1024 ** 2, 0)]


def sensor_reading():
    def part(kind, ident, sensors, name="", **more):
        return dict(type=kind, id=ident, name=name, sensors=[{"type": t, "name": n, "value": v}
                                                             for t, n, v in sensors], **more)

    return sensors_module.parse({"time": NOW, "hardware": [
        part("Cpu", "/intelcpu/0", [("Temperature", "CPU Package", 55), ("Temperature", "Core Max", 61),
                                    ("Temperature", "P-Core #1", 55), ("Temperature", "E-Core #2", 48),
                                    ("Power", "CPU Package", 65), ("Power", "CPU Cores", 50)]),
        part("Motherboard", "/motherboard", [], "Fake Board"),
        part("SuperIO", "/lpc/0", [("Temperature", "Temperature #1", 40), ("Fan", "Fan #1", 900),
                                   ("Voltage", "Voltage #1", 1.2)], "Fake chip"),
        part("Memory", "/memory/dimm/1", [("Temperature", "DIMM #1", 42)]),
        part("Storage", "/nvme/0", [("Temperature", "Composite Temperature", 45), ("Level", "Life", 97),
                                    ("Factor", "Power On Hours", 1234), ("Factor", "Power On Count", 56),
                                    ("Data", "Data Written", 7890), ("Data", "Data Read", 12345)], read=NOW - 5,
             health={"status": "Good", "ssd": True, "nvme": True, "raw": {}}),
        part("Storage", "/hdd/1", [("Temperature", "Temperature", 33), ("Factor", "Power On Hours", 20000)],
             read=NOW - 300, health={"status": "Unknown", "ssd": False, "nvme": False,
                                     "raw": {"5": 0, "197": 0, "198": 0, "241": 2 * 10 ** 10, "242": 3 * 10 ** 10}})]})


class FakeSensors:
    def __init__(self):
        self.on = False

    def begin(self, on):
        self.on = bool(on)

    set = begin

    def status(self):
        return ("on", "") if self.on else ("off", "")

    def session(self):
        return 1

    def poll(self, now=None):
        return sensor_reading() if self.on else None

    def close(self):
        pass


class FakeHardware(HardwareMonitor):
    def start(self):
        pass

    def stop(self):
        flush(self.csv, self.sensor_csv)


class FakeCallers:
    error = None

    def sample(self, now, ports):
        pass

    def callers(self, port, start, end):
        return "chrome + python" if port == 9931 else "ollama"


class FakeTraffic(TrafficMonitor):
    def start(self):
        pass

    def stop(self):
        pass


TOKENS = {"input": 1000, "cache_write": 200, "cache_read": 30000, "output": 450}


class FakeLogs:
    def __init__(self, name, filled):
        self.name, self.filled = name, filled
        self.sessions, self.usage, self.refusal, self.limits = {}, [], None, None

    def update(self, now, stop):
        pass

    def watch(self):
        pass

    def take(self):
        if not self.filled:
            return [], []
        self.filled = False
        sid = f"{self.name.split()[0].lower()}-0123456789"
        run = {"agent": self.name, "session": sid, "project": "C:\\proj", "model": "model-x", "start": NOW - 400,
               "end": NOW - 100, "duration": 300, "result": "ok", "watched": False, **TOKENS}
        self.sessions = {sid: {"project": "C:\\proj", "model": "model-x", "state": "busy", "last": NOW - 5,
                               "run": {"start": NOW - 90}}}
        self.usage = [(NOW - 600, sid, *TOKENS.values())]
        if self.name == "Codex":
            self.limits = {"time": NOW - 60, "plan": "plus",
                           "windows": [{"minutes": 300, "used": 42.0, "resets_at": NOW + 3600},
                                       {"minutes": 10080, "used": 12.0, "resets_at": NOW - 60}]}
            self.refusal = {"time": NOW - 7200, "limit": "primary", "error": "limit", "resets_at": None}
        else:
            self.refusal = {"time": NOW - 90000, "limit": "five_hour", "error": "rate_limit",
                            "resets_at": NOW - 80000}
        return [run], []

    def window(self, now):
        return (NOW - 3600, NOW + 14400) if self.usage else None


class FakeAgents(AgentMonitor):
    def start(self):
        pass

    def stop(self):
        pass


# ---- fake model folders and Ollama list for the Library tab
MODELS_HOME = os.path.join(WORK, "models-home")
MODELS_CASE = ["full"]  # "errors": Ollama is off; "no models": nothing on the PC
_scan, _look = library.scan, library.quick_look


def fake_models():
    repo = os.path.join(MODELS_HOME, ".cache", "huggingface", "hub",
                        "models--example--gemma-4-26B-A4B-it-GGUF", "snapshots", "abc")
    os.makedirs(repo, exist_ok=True)
    for name, size in (("gemma-Q4_K_M.gguf", 3000), ("gemma-mmproj-BF16.gguf", 200)):
        with open(os.path.join(repo, name), "wb") as f:
            f.write(b"x" * size)


def fake_tags():
    if MODELS_CASE[0] == "errors":
        raise ConnectionRefusedError("fake")
    return [{"name": name, "size": 5 * GB, "digest": name}
            for name in ("example/deepseek-r1:8b", "spare-model:latest", "hub-0123abcd:latest")]


def fake_scan():
    if MODELS_CASE[0] == "no models":
        home = os.path.join(WORK, "empty-home")
        return _scan({"USERPROFILE": home}, home, lambda: [], loaded=lambda: [], servers=lambda: [])
    return _scan({"USERPROFILE": MODELS_HOME}, MODELS_HOME, fake_tags,
                 loaded=lambda: ["hub-deepsk01:latest"], servers=lambda: [])


def fake_look(files=True):
    if MODELS_CASE[0] == "no models":
        home = os.path.join(WORK, "empty-home")
        return _look(files, {"USERPROFILE": home}, home, lambda: [])
    return _look(files, {"USERPROFILE": MODELS_HOME}, MODELS_HOME, fake_tags)


library.scan = fake_scan
library.quick_look = fake_look  # the core compares it with the last scan every so often

# what profiles.json holds: made up, like the models above
SAVED = [
    {"name": "Gemma 4 26B (tuned)", "kind": "llama", "id": "gemma001",
     "model": "example/gemma-4-26B-A4B-it-GGUF:Q4_K_M",
     "ngl": 99, "n_cpu_moe": 27, "ctx": 16384, "port": 9931,
     "notes": ("Thinking model: the answer is in `content`, thinking in `reasoning_content`. "
               "A low max_tokens can leave `content` empty.\n"
               "--n-cpu-moe 25 overflowed VRAM by ~1 GB and prompt reading fell to ~10 tok/s.\n"
               "Add --no-mmproj (tick the box) to save ~1 GB VRAM if image input isn't needed.\n"
               "RAM is ~6 GB after loading but ~12 GB after the first prompt (CPU experts are paged in "
               "from the mmap'd file; system total ~20 GB)."),
     "tuning": [{"date": "manual (from handoff)", "vram_mb": 6144, "ram_mb": 6144, "shared_mb": 614,
                 "note": "~20 tok/s writing, ~60 tok/s reading prompts"}]},
    {"name": "DeepSeek R1 8B (Ollama)", "kind": "ollama", "id": "deepsk01",
     "model": "example/deepseek-r1:8b", "open_chat": False,
     "system_prompt": "Always think and reply in English."}]


# ---- fake logs
def llama_lines():
    def line(second, text):
        return f"{second // 60}.{second % 60:02d}.058.123 {text}\n"

    def task(second, n, text):
        return line(second, f"I slot x: id  0 | task {n} | {text}")

    return "".join([
        line(1, "I load_tensors:  Vulkan_Host model buffer size = 13418.64 MiB"),
        task(10, 1, "processing task, is_child = 0"),
        task(10, 1, "new prompt, n_ctx_slot = 4096, n_keep = 0, task.n_tokens = 217"),
        task(10, 1, "cached n_tokens = 17, memory_seq_rm [17, end)"),
        line(14, "I slot print_timing: id  0 | task 1 | prompt eval time = 3729.48 ms / 200 tokens (x)"),
        line(24, "I slot print_timing: id  0 | task 1 |        eval time = 10000.00 ms / 230 tokens (x)"),
        task(24, 1, "stop processing: n_tokens = 447, truncated = 0"),
        task(70, 2, "processing task, is_child = 0"),
        task(70, 2, "new prompt, n_ctx_slot = 4096, n_keep = 0, task.n_tokens = 900"),
        task(70, 2, "cached n_tokens = 100, memory_seq_rm [100, end)"),
        task(73, 2, "cached n_tokens = 700, memory_seq_rm [700, end)"),
        line(75, "I srv  stop: cancel task, id_task = 2"),
        task(76, 2, "stop processing: n_tokens = 700, truncated = 0"),
        task(90, 3, "processing task, is_child = 0"),
        task(90, 3, "new prompt, n_ctx_slot = 4096, n_keep = 0, task.n_tokens = 50"),
        task(92, 3, "prompt processing, n_tokens = 40, progress = 0.80, t = 0.50 s / 80 tokens per second"),
        task(95, 3, "n_decoded = 60, n_gen = 60, tg = 21.50 t/s"),
    ])


OLLAMA_LINES = "".join([
    'time=x level=INFO msg="starting llama-server" model=sha256-' + "a" * 64 + "\n",
    "slot x: id  0 | task 7 | processing task, is_child = 0\n",
    "slot x: id  0 | task 7 | new prompt, n_ctx_slot = 4096, n_keep = 0, task.n_tokens = 30\n",
    "slot print_timing: id  0 | task 7 | prompt eval time = 100.00 ms / 30 tokens (x)\n",
    "slot print_timing: id  0 | task 7 |        eval time = 2000.00 ms / 50 tokens (x)\n",
    "slot x: id  0 | task 7 | stop processing: n_tokens = 80, truncated = 0\n",
    '[GIN] 2026/03/15 - 11:59:00 | 200 |  2.5s | 127.0.0.1 | POST     "/api/chat"\n'])


# ---- one Hub's worth of fakes
def services(case, folder):
    """`case`: "empty" (nothing read yet), "full", or "errors" (full, with every log failing)."""
    os.makedirs(folder, exist_ok=True)
    for module_default in (LOGS, folder):
        os.makedirs(module_default, exist_ok=True)
    FakeNvml.n = FakeSource.n = 0
    with open(os.path.join(folder, "profiles.json"), "w", encoding="utf-8") as f:
        json.dump({"version": 1, "profiles": SAVED}, f)
    store = ProfileStore(f.name)
    runner = FakeRunner()
    monitor = FakeMonitor(log_dir=folder)
    gpu = FakeGpu(reader=FakeNvml, log_dir=folder)
    hardware = FakeHardware(source=FakeSource(), log_dir=folder, sensors=FakeSensors())
    llama_log = os.path.join(folder, f"server-gemma-{dt.datetime.fromtimestamp(NOW - 600):%Y%m%d-%H%M%S}.log")
    ollama_log = os.path.join(folder, "server.log")
    open(ollama_log, "w").close()
    run = {}
    traffic = FakeTraffic(lambda: run or None, lambda name: (name, name), ollama_log=ollama_log,
                          resolve=lambda blob: "fake-model:8b", log_dir=folder, since=NOW - 3600,
                          callers=FakeCallers())
    agents = FakeAgents(claude=FakeLogs("Claude Code", case in ("full", "errors")),
                        codex=FakeLogs("Codex", case in ("full", "errors")),
                        log_dir=folder, since=NOW - 3600)
    made = dict(store=store, runner=runner, monitor=monitor, gpu=gpu, hardware=hardware, traffic=traffic,
                agents=agents)

    def fill():
        if case in ("empty", "no models"):
            return
        monitor.gpu_name, monitor.vram_total = "Fake RTX", 8192
        runner.profile, runner.state = store.get("gemma001"), READY
        with open(llama_log, "w", encoding="utf-8") as f:
            f.write(llama_lines())
        runner.peaks.begin(runner.profile, pid=999999, log=llama_log)
        run.update(log=llama_log, pid=None, port=9931, model="Gemma", model_id="repo/gemma:Q4")
        for i in range(90, -1, -1):
            sample(made, NOW - i, i)
        hardware.load_fixed()
        hardware._read_health()  # here, not on the thread step() would start: the same every run
        hardware._health_due = float("inf")
        hardware.sensors.on = True
        for i in range(60, -1, -1):
            hardware.step(NOW - i)
        traffic.poll(NOW - 2)
        with open(ollama_log, "a", encoding="utf-8") as f:
            f.write(OLLAMA_LINES)
        traffic.poll(NOW - 1)
        agents.poll(NOW)
        if case == "errors":
            monitor.error = "RuntimeError: fake"
            gpu.log_error = "Can't write the GPU log (PermissionError)."
            hardware.log_error = "Can't write the hardware log (PermissionError)."
            traffic.log_error = "Can't write the request log (PermissionError)."
            agents.log_error = "Can't write the agent run log (PermissionError)."

    made["fill"] = fill
    return made


def sample(made, t, i):
    procs = [{"pid": 999999, "name": "llama-server", "cli": False, "llm": True, "vram": 6000 + i, "shared": 13500,
              "ram": 2000},
             {"pid": 42, "name": "browser", "cli": False, "llm": False, "vram": 300, "shared": 10, "ram": 500}]
    made["monitor"].record(t, {"gpu_ded": 6800 + i, "gpu_sh": 13600, "ram_used": 20000 + i, "ram_total": 32768,
                               "procs": procs})
    made["gpu"].step(t)


def core_options(made, folder):
    return {k: v for k, v in made.items() if k != "fill"} | {
        "tray": None, "machine": Machine(), "settings_path": os.path.join(folder, "hub-settings.json")}


def fix_usage(core, case):
    split = {"weights": 4000, "context": 900, "working": 300, "vision": 0, "ctx": 131072, "slot_ctx": 131072}
    data = None if case in ("empty", "no models") else {"kind": "llama", "split": split, "used": 1234, "limit": 131072}
    core.usage.snapshot = lambda: data


# ---- Classic: the widget tree
OPTIONS = ("text", "style", "bg", "background", "fg", "foreground", "highlightbackground", "wraplength", "font",
           "height", "width", "padding", "padx", "pady", "anchor", "justify", "cursor", "takefocus", "compound",
           "show", "selectmode", "state")


def dump(widget):
    out = {"class": widget.winfo_class(), "manager": widget.winfo_manager()}
    keys = set(widget.keys())
    out["options"] = {k: str(widget.cget(k)) for k in OPTIONS if k in keys}
    manager = out["manager"]
    if manager in ("pack", "grid"):
        info = widget.pack_info() if manager == "pack" else widget.grid_info()
        out["layout"] = {k: str(v) for k, v in info.items() if k not in ("in", "before", "after")}
        out["at"] = [widget.winfo_x(), widget.winfo_y(), widget.winfo_width(), widget.winfo_height()]
    if isinstance(widget, tk.Canvas):
        items = []
        for item in widget.find_all():
            d = {"type": widget.type(item), "xy": [round(v) for v in widget.coords(item)]}
            for k in ("text", "fill", "outline"):
                if k in widget.itemconfigure(item):
                    d[k] = widget.itemcget(item, k)
            items.append(d)
        out["items"] = items
    if out["class"] == "Treeview":
        columns = widget.cget("columns")
        out["columns"] = [[c, widget.heading(c, "text"), widget.column(c, "width")] for c in columns]
        out["rows"] = [[str(v) for v in widget.item(i, "values")] + [str(widget.item(i, "tags"))]
                       for i in widget.get_children()]
    if hasattr(widget, "state") and out["class"].startswith("T") and out["class"] != "Toplevel":
        # without what only says where the mouse pointer happens to be
        out["ttk_state"] = [str(s) for s in widget.state() if str(s) not in ("hover", "active")]
    if out["class"] == "TNotebook":
        out["tabs"] = [widget.tab(t, "text") for t in widget.tabs()]
    out["children"] = [dump(c) for c in widget.winfo_children() if not isinstance(c, tk.Toplevel)]
    return out


class Event:
    def __init__(self, x, y):
        self.x, self.y = x, y


def classic_tips(root):
    """Every hover card of the widgets showing now."""
    out = []
    for widget, provider in TIPS:
        if not widget.winfo_exists() or not widget.winfo_viewable():
            continue
        w = max(1, widget.winfo_width())
        cards = []
        for x in (5, w // 4, w // 2, w - 5):
            card = provider(Event(x, 8))
            if card and list(card) not in cards:
                cards.append(list(card))
        out.append([widget.winfo_class(), widget.winfo_rootx() - root.winfo_rootx(),
                    widget.winfo_rooty() - root.winfo_rooty(), cards])
    return out


def settle(root):
    for _ in range(3):
        root.update()


def show(root, tab, sub=None):
    root.show_tab(tab)
    if sub:
        root.tabs[tab][1][0].show_sub(sub)
    settle(root)
    for pane in root.tabs[tab][1]:
        if hasattr(pane, "on_show"):
            pane.on_show()
    settle(root)
    while any(getattr(pane, "scanning", False) for pane in root.tabs[tab][1]):  # a scan on its thread
        time.sleep(0.01)
        root.update()
    timers_now(root)
    settle(root)


def timers_now(root):
    """The header chip and the Hardware tab's Sensors button are refreshed by their own timers (1 s and
    0.5 s), so a snapshot could catch them before or after a change: a difference between two runs of
    the same code. Refresh both now, from the state they show, so every run snapshots the same."""
    root._header()
    hardware = root.tabs["Hardware"][1][0]
    if getattr(hardware, "sensors", None):
        hardware._sensor_label()


def chart_panes(root):
    """[(name, tab, sub-tab, the object with the time range, Pause, Copy and CSV buttons)]"""
    hardware = root.tabs["Hardware"][1][0]
    return [("Models", "Models", None, root.tabs["Models"][1][1])] + [
        (f"Hardware {name}", "Hardware", name, pane) for name, pane in hardware.subs.items()
        if hasattr(pane, "win_buttons")]  # Specs has no charts


def click_all(root, made):
    """Press every chart bar button and record what each press changed."""
    out = {}
    extra = 0
    for name, tab, sub, pane in chart_panes(root):
        show(root, tab, sub)
        log = out[name] = []

        def state(what):
            settle(root)
            log.append({"after": what, "window": pane.window, "paused": pane.paused,
                        "buttons": [[b.cget("text"), str(b.cget("style"))] for b in
                                    [*pane.win_buttons.values(), pane.btn_pause, pane.btn_copy, pane.btn_csv]],
                        "calls": taken(), "view": dump(pane)})

        for secs, button in pane.win_buttons.items():
            button.invoke()
            state(f"range {secs}")
        pane.btn_pause.invoke()
        state("pause")
        extra += 1
        if made["monitor"].points:  # a newer reading: a paused pane must not show it
            sample(made, NOW + extra, 400 + extra)
        pane.on_show()
        state("new reading while paused")
        pane.win_buttons[60].invoke()
        state("range while paused")
        pane.btn_pause.invoke()
        state("resume")
        pane.btn_copy.invoke()
        state("copy")
        pane.btn_csv.invoke()
        state("open csv")
        pane.win_buttons[300].invoke()
    return out


def classic(case):
    folder = os.path.join(WORK, f"classic-{case}")
    made = services(case, folder)
    TIPS.clear()
    MODELS_CASE[0] = case
    fake_models()
    root = app_module.HubApp(**core_options(made, folder))
    fix_usage(root.core, case)
    while root.core.found is None:  # the look at launch, on its thread
        time.sleep(0.01)
        root.update()
    made["fill"]()
    root.geometry("1040x680+-3000+0")
    settle(root)
    out = {"tabs": {}, "tips": {}}
    views = [("Models", None), ("Library", None), ("Traffic", None), ("Agents", None), ("Settings", None)]
    views += [("Hardware", name) for name in root.tabs["Hardware"][1][0].subs]
    for tab, sub in views:
        show(root, tab, sub)
        key = f"{tab} {sub}" if sub else tab
        out["tabs"][key] = dump(root)
        out["tips"][key] = classic_tips(root)
    for tab in ("Traffic", "Agents"):
        show(root, tab)
        pane = root.tabs[tab][1][0]
        for button in (pane.btn_copy, pane.btn_csv):
            button.invoke()
        out[f"{tab} buttons"] = taken()
    menu = root.build_start_menu()
    out["start menu"] = [[menu.entrycget(i, "label"), menu.entrycget(i, "state")] for i in range(menu.index("end") + 1)]
    menu.destroy()
    out["clicks"] = click_all(root, made)
    root.destroy()
    out["left over"] = taken()
    return out


# ---- the CSVs and the server log
def csvs():
    out = {}
    for folder in ("classic-full",):
        path = os.path.join(WORK, folder)
        for name in sorted(os.listdir(path)):
            if name.endswith(".csv"):
                with open(os.path.join(path, name), encoding="utf-8", newline="") as f:
                    out[f"{folder}/{name}"] = f.read().split("\r\n")
    return out


def logs():
    made = services("full", os.path.join(WORK, "logs-only"))
    made["fill"]()
    rows = made["traffic"].data()["rows"]
    path = made["runner"].peaks.log_path()
    return {"requests": rows, "speeds": tuning.log_speeds(path), "host buffers": tuning.host_buffers_mb(path)}


def normalise(text):
    for path, name in ((WORK, "<WORK>"), (os.path.expanduser("~"), "<HOME>")):
        for form in (json.dumps(path)[1:-1], path.replace("\\", "/"), path):
            text = text.replace(form, name)
    return text.replace(dt.date.today().isoformat(), "<TODAY>")


def differences(old, new, where=""):
    """Where two outputs differ, as lines to print. (A text diff of them takes many minutes.)"""
    if old == new:
        return
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(old.keys() | new.keys()):
            yield from differences(old.get(key), new.get(key), f"{where} / {key}")
    elif isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        for i, (a, b) in enumerate(zip(old, new)):
            yield from differences(a, b, f"{where} / {i}")
    else:
        yield f"{where}\n  before: {str(old)[:200]}\n  after:  {str(new)[:200]}"


def main():
    result = {}
    for case in ("empty", "full", "errors", "no models"):
        result[f"classic {case}"] = classic(case)
    result["csv"] = csvs()
    result["server log"] = logs()
    text = normalise(json.dumps(result, indent=1, sort_keys=True, ensure_ascii=False,
                                default=lambda v: sorted(v) if isinstance(v, set) else repr(v)))
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(text + "\n")
    print(f"{len(result)} sections, {text.count(chr(10)) + 1} lines written to {args.out}")
    if args.against:
        with open(args.against, encoding="utf-8") as f:
            old = f.read()
        if old != text + "\n":
            found = list(differences(json.loads(old), json.loads(text)))
            print("\n".join(found[:30]))
            print(f"DIFFERENT ({len(found)} places)")
            return 1
        print("IDENTICAL")
    return 0


if __name__ == "__main__":
    sys.exit(main())
