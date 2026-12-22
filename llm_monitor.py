#!/usr/bin/env python3
"""
LLM Memory Monitor - live VRAM + system RAM monitor for local models (Windows + NVIDIA).

Shows, over time:
  * GPU VRAM used (dedicated) vs. your card's total
  * Shared GPU memory (VRAM overflow that Windows puts in system RAM - slow)
  * System RAM used vs. installed
  * Per-process numbers for model runners (Ollama, llama-server, LM Studio, koboldcpp...)
  * An event log of models loading / unloading
Every sample is also written to a CSV file in the "logs" folder next to this script.

Requirements:  pip install psutil pywin32
Run:           python llm_monitor.py
Options:       --interval 1  --port 8765  --open app|browser|none  --watch "name1,name2"
"""
import argparse
import collections
import csv
import datetime as dt
import json
import math
import os
import random
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

MB = 1024 * 1024
HERE = os.path.dirname(os.path.abspath(__file__))

# Process names treated as "model runners" (matched against the name without .exe)
LLM_NAMES = ["ollama", "llama-server", "llama-cli", "llama-run", "llamafile", "lm studio",
             "lmstudio", "lms", "koboldcpp", "jan", "text-generation", "vllm", "localai"]
SHOW_ANY_VRAM_MB = 256  # also list any other process using at least this much VRAM


def is_llm(name, extra):
    stem = name.lower()
    if stem.endswith(".exe"):
        stem = stem[:-4]
    return any(stem == n or stem.startswith(n) for n in LLM_NAMES + extra)


# --------------------------------------------------------------------------- samplers
class WindowsSampler:
    """Reads Windows' own GPU memory counters (same source as Task Manager) + psutil."""

    COUNTERS = {
        "proc_ded": r"\GPU Process Memory(*)\Dedicated Usage",
        "proc_sh": r"\GPU Process Memory(*)\Shared Usage",
        "ad_ded": r"\GPU Adapter Memory(*)\Dedicated Usage",
        "ad_sh": r"\GPU Adapter Memory(*)\Shared Usage",
    }

    def __init__(self, extra_names):
        import psutil
        import win32pdh
        self.ps, self.pdh, self.extra = psutil, win32pdh, extra_names
        self.fmt = getattr(win32pdh, "PDH_FMT_LARGE", 0x400)
        self.query, self.handles, self.built_at, self.llm_pids = None, {}, 0.0, set()

    def _build(self):
        pdh = self.pdh
        if self.query is not None:
            try:
                pdh.CloseQuery(self.query)
            except Exception:
                pass
        self.query = pdh.OpenQuery()
        add = getattr(pdh, "AddEnglishCounter", pdh.AddCounter)
        self.handles = {}
        for key, path in self.COUNTERS.items():
            try:
                self.handles[key] = add(self.query, path)
            except Exception:
                self.handles[key] = None
        self.built_at = time.time()

    def _array(self, key):
        h = self.handles.get(key)
        if h is None:
            return {}
        try:
            return self.pdh.GetFormattedCounterArray(h, self.fmt)
        except Exception:
            return {}

    @staticmethod
    def _pid(instance):  # "pid_1234_luid_0x..._phys_0" -> 1234
        try:
            return int(instance.split("_")[1])
        except (IndexError, ValueError):
            return None

    def sample(self):
        ps = self.ps
        procs = {}
        for p in ps.process_iter(["pid", "name", "memory_info"]):
            mi = p.info.get("memory_info")
            procs[p.info["pid"]] = (p.info.get("name") or "?", mi.rss if mi else 0)

        llm_pids = {pid for pid, (n, _) in procs.items() if is_llm(n, self.extra)}
        # Re-create the counter query when model processes appear/disappear (new instances)
        if self.query is None or llm_pids != self.llm_pids or time.time() - self.built_at > 30:
            self._build()
            self.llm_pids = llm_pids
        try:
            self.pdh.CollectQueryData(self.query)
        except Exception:
            self.query = None
            raise

        ded, sh = collections.Counter(), collections.Counter()
        for inst, val in self._array("proc_ded").items():
            pid = self._pid(inst)
            if pid is not None:
                ded[pid] += val
        for inst, val in self._array("proc_sh").items():
            pid = self._pid(inst)
            if pid is not None:
                sh[pid] += val
        ad_ded = max(self._array("ad_ded").values(), default=0)
        ad_sh = max(self._array("ad_sh").values(), default=0)

        vm = ps.virtual_memory()
        rows = []
        for pid, (name, rss) in procs.items():
            llm = pid in llm_pids
            if llm or ded[pid] >= SHOW_ANY_VRAM_MB * MB:
                rows.append({"pid": pid, "name": name[:-4] if name.lower().endswith(".exe") else name,
                             "vram": ded[pid] // MB, "shared": sh[pid] // MB, "ram": rss // MB, "llm": llm})
        return {"gpu_ded": ad_ded // MB, "gpu_sh": ad_sh // MB,
                "ram_used": (vm.total - vm.available) // MB, "ram_total": vm.total // MB, "procs": rows}


class DemoSampler:
    """Fake data for trying the dashboard on a machine without the Windows counters."""

    def __init__(self, *_):
        self.t0 = time.time()

    def sample(self):
        t = time.time() - self.t0
        phase = t % 120
        loaded = 6 < phase < 100
        ramp = min(1.0, (phase - 6) / 4) if loaded else 0
        n = lambda s: random.uniform(-s, s)
        srv_v = max(0.0, 7239 * ramp + (n(15) if loaded else 0))
        srv_r = 15317 * ramp + 60
        srv_sh = 420 * ramp if phase > 60 and loaded else 0
        rows = [
            {"pid": 18244, "name": "ollama", "vram": 0, "shared": 0, "ram": 47, "llm": True},
            {"pid": 18310, "name": "ollama app", "vram": 0, "shared": 0, "ram": 41, "llm": True},
            {"pid": 9120, "name": "chrome", "vram": 412, "shared": 30, "ram": 1650, "llm": False},
        ]
        if loaded:
            rows.insert(0, {"pid": 22410, "name": "llama-server", "vram": int(srv_v),
                            "shared": int(srv_sh), "ram": int(srv_r), "llm": True})
        return {"gpu_ded": int(780 + srv_v + n(20)), "gpu_sh": int(310 + srv_sh),
                "ram_used": int(9400 + srv_r + 300 * math.sin(t / 20)), "ram_total": 32562, "procs": rows}


# --------------------------------------------------------------------------- monitor
class Monitor:
    def __init__(self, sampler, interval, history_secs):
        self.sampler, self.interval = sampler, interval
        self.points = collections.deque(maxlen=int(history_secs / interval) + 10)
        self.events = collections.deque(maxlen=200)
        self.procs, self.ram_total, self.error = [], 0, None
        self.lock = threading.Lock()
        self.tracked = {}  # pid -> {name, rep_v, rep_r, recent}
        self.first = True
        os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
        self.csv_day, self.csv_file, self.csv_writer, self.csv_rows = None, None, None, 0
        self.log_path = ""

    # ---- csv
    def _csv(self, ts, p):
        day = dt.date.fromtimestamp(ts).isoformat()
        if day != self.csv_day:
            if self.csv_file:
                self.csv_file.close()
            self.log_path = os.path.join(HERE, "logs", f"llm-memory-{day}.csv")
            new = not os.path.exists(self.log_path)
            self.csv_file = open(self.log_path, "a", newline="", encoding="utf-8")
            self.csv_writer = csv.writer(self.csv_file)
            if new:
                self.csv_writer.writerow(["time", "gpu_vram_used_mb", "gpu_shared_mb", "system_ram_used_mb",
                                          "model_vram_mb", "model_shared_mb", "model_ram_mb", "model_processes"])
            self.csv_day = day
        self.csv_writer.writerow([dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"),
                                  p["gd"], p["gs"], p["ru"], p["mv"], p["ms"], p["mr"], p["names"]])
        self.csv_rows += 1
        if self.csv_rows % 5 == 0:
            self.csv_file.flush()

    # ---- events
    def _event(self, ts, kind, text):
        self.events.append({"t": ts, "kind": kind, "text": text})

    def _track(self, ts, rows):
        gb = lambda mb: f"{mb / 1024:.1f} GB"
        seen = set()
        for r in rows:
            if not r["llm"]:
                continue
            pid = r["pid"]
            seen.add(pid)
            tr = self.tracked.get(pid)
            if tr is None:
                self.tracked[pid] = {"name": r["name"], "rep_v": r["vram"], "rep_r": r["ram"], "recent": []}
                if self.first:
                    if r["vram"] > 300 or r["ram"] > 1024:
                        self._event(ts, "info", f"{r['name']} already running: {gb(r['vram'])} VRAM, {gb(r['ram'])} RAM")
                else:
                    self._event(ts, "start", f"{r['name']} started")
                continue
            tr["recent"] = (tr["recent"] + [(r["vram"], r["ram"])])[-3:]
            if len(tr["recent"]) < 3:
                continue
            vs = [v for v, _ in tr["recent"]]
            rs = [x for _, x in tr["recent"]]
            stable = max(vs) - min(vs) < 96 and max(rs) - min(rs) < 256
            dv, dr = r["vram"] - tr["rep_v"], r["ram"] - tr["rep_r"]
            if stable and (abs(dv) > 300 or abs(dr) > 1024):
                up = (dv + dr) > 0
                kind = "load" if up else "unload"
                label = "model loaded" if up else "memory released"
                self._event(ts, kind, f"{r['name']}: VRAM {gb(tr['rep_v'])} → {gb(r['vram'])}, "
                                      f"RAM {gb(tr['rep_r'])} → {gb(r['ram'])} ({label})")
                tr["rep_v"], tr["rep_r"] = r["vram"], r["ram"]
        for pid in list(self.tracked):
            if pid not in seen:
                tr = self.tracked.pop(pid)
                freed = f" - freed {gb(tr['rep_v'])} VRAM, {gb(tr['rep_r'])} RAM" if tr["rep_v"] > 300 or tr["rep_r"] > 1024 else ""
                self._event(ts, "stop", f"{tr['name']} stopped{freed}")
        self.first = False

    # ---- loop
    def run(self):
        while True:
            t0 = time.time()
            try:
                s = self.sampler.sample()
            except Exception as e:  # keep running; show the problem in the UI
                with self.lock:
                    self.error = f"{type(e).__name__}: {e}"
            else:
                ts = round(t0, 1)
                llm = [r for r in s["procs"] if r["llm"]]
                p = {"t": ts, "gd": s["gpu_ded"], "gs": s["gpu_sh"], "ru": s["ram_used"],
                     "mv": sum(r["vram"] for r in llm), "ms": sum(r["shared"] for r in llm),
                     "mr": sum(r["ram"] for r in llm)}
                with self.lock:
                    self.error = None
                    self.points.append(p)
                    self.procs = s["procs"]
                    self.ram_total = s["ram_total"]
                    self._track(ts, s["procs"])
                    names = ";".join(sorted({r["name"] for r in llm if r["vram"] or r["ram"] > 100}))
                    self._csv(ts, dict(p, names=names))
            time.sleep(max(0.05, self.interval - (time.time() - t0)))

    def data(self, since):
        with self.lock:
            pts = [p for p in self.points if p["t"] > since]
            return {"points": pts, "procs": self.procs, "events": list(self.events)[-60:],
                    "ram_total": self.ram_total, "error": self.error, "log_path": self.log_path}


# --------------------------------------------------------------------------- web server
def make_handler(monitor, meta):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body, ctype):
            data = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            u = urlparse(self.path)
            if u.path == "/":
                self._send(PAGE, "text/html; charset=utf-8")
            elif u.path == "/api/data":
                try:
                    since = float(parse_qs(u.query).get("since", ["0"])[0])
                except ValueError:
                    since = 0.0
                d = monitor.data(since)
                d["meta"] = meta
                self._send(json.dumps(d), "application/json")
            else:
                self.send_error(404)

    return Handler


def detect_gpu():
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None, None
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        name, total = [x.strip() for x in out.strip().splitlines()[0].split(",")]
        return name, int(float(total))
    except Exception:
        return None, None


def open_ui(url, mode):
    if mode == "none":
        return
    if mode == "app" and sys.platform == "win32":
        env = os.path.expandvars
        for path in [env(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
                     env(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
                     env(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
                     env(r"%LocalAppData%\Google\Chrome\Application\chrome.exe")]:
            if os.path.exists(path):
                subprocess.Popen([path, f"--app={url}", "--window-size=1320,920"])
                return
    webbrowser.open(url)


def main():
    ap = argparse.ArgumentParser(description="Live VRAM + RAM monitor for local LLMs")
    ap.add_argument("--interval", type=float, default=1.0, help="seconds between samples (default 1)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", choices=["app", "browser", "none"], default="app",
                    help="app = its own window (Edge/Chrome app mode), browser = normal tab")
    ap.add_argument("--watch", default="", help='extra process names to treat as model runners, e.g. "python,myrunner"')
    ap.add_argument("--vram-gb", type=float, default=None, help="override total VRAM if it isn't detected")
    ap.add_argument("--history-min", type=int, default=60, help="minutes of history kept in the app (default 60)")
    ap.add_argument("--demo", action="store_true", help="fake data, for trying the dashboard")
    a = ap.parse_args()

    url = f"http://127.0.0.1:{a.port}/"
    with socket.socket() as s:  # already running? just open the window
        if s.connect_ex(("127.0.0.1", a.port)) == 0:
            print(f"Monitor is already running - opening {url}")
            open_ui(url, a.open)
            return

    extra = [x.strip().lower() for x in a.watch.split(",") if x.strip()]
    if a.demo:
        sampler, gpu_name, vram_total = DemoSampler(), "Demo GPU (demo data)", 8192
    else:
        try:
            sampler = WindowsSampler(extra)
        except ImportError as e:
            sys.exit(f"Missing package ({e.name}). Run:  pip install psutil pywin32\n"
                     "(This monitor needs Windows. Use --demo to preview it anywhere.)")
        gpu_name, vram_total = detect_gpu()
    if a.vram_gb:
        vram_total = int(a.vram_gb * 1024)
    meta = {"gpu": gpu_name or "GPU", "vram_total": vram_total or 8192, "interval": a.interval,
            "demo": a.demo, "vram_detected": bool(vram_total)}

    mon = Monitor(sampler, a.interval, a.history_min * 60)
    threading.Thread(target=mon.run, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(mon, meta))
    print(f"LLM Memory Monitor running at {url}")
    print(f"GPU: {meta['gpu']}  |  VRAM: {meta['vram_total'] / 1024:.1f} GB  |  logs: {os.path.join(HERE, 'logs')}")
    print("Close this window (or press Ctrl+C) to stop the monitor.")
    threading.Timer(0.8, open_ui, args=(url, a.open)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


# --------------------------------------------------------------------------- page
PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>LLM Memory Monitor</title>
<style>
:root{
  color-scheme:dark;
  --page:#0b0b0b; --surface:#191919; --surface-2:#222; --border:rgba(255,255,255,.10);
  --ink:#efefef; --ink-2:#9c9c9c; --grid:#303030; --axis:#474747;
  --vram:#338ced; --shared:#e76624; --ram:#00a888; --model:#9887ef;
  --good:#0aac23; --warning:#fbb315; --serious:#f18a59; --critical:#dc3c3d;
}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);font:14px/1.4 "Segoe UI",system-ui,sans-serif}
.num{font-variant-numeric:tabular-nums}
main{max-width:1400px;margin:0 auto;padding:18px 22px 28px}
header{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:14px}
h1{font-size:18px;font-weight:600;margin:0}
.sub{color:var(--ink-2);font-size:12.5px}
.live{display:inline-flex;align-items:center;gap:6px;color:var(--ink-2);font-size:12.5px}
.dot{width:8px;height:8px;border-radius:50%;background:var(--good)}
.dot.off{background:var(--critical)}
.spacer{flex:1}
.seg{display:inline-flex;background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:2px}
.seg button,.btn{background:none;border:0;color:var(--ink-2);font:inherit;font-size:12.5px;padding:5px 11px;border-radius:6px;cursor:pointer}
.seg button.on{background:var(--surface-2);color:var(--ink)}
.btn{border:1px solid var(--border);background:var(--surface)}
.btn:hover,.seg button:hover{color:var(--ink)}
.banner{display:flex;align-items:center;gap:10px;padding:10px 14px;border-radius:10px;background:var(--surface);
  border:1px solid var(--border);margin-bottom:14px}
.banner .ico{width:22px;height:22px;border-radius:50%;display:grid;place-items:center;font-weight:700;font-size:13px;color:#0b0b0b;flex:none}
.banner b{font-weight:600}
.tiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:14px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:14px 16px}
.tile .lbl{color:var(--ink-2);font-size:12.5px;display:flex;align-items:center;gap:7px}
.sw{width:10px;height:10px;border-radius:3px;flex:none}
.tile .big{font-size:28px;font-weight:600;margin:4px 0 2px;letter-spacing:-.5px}
.tile .big small{font-size:14px;color:var(--ink-2);font-weight:400;letter-spacing:0}
.meter{height:6px;border-radius:4px;background:var(--surface-2);overflow:hidden;margin:8px 0 6px}
.meter i{display:block;height:100%;border-radius:4px}
.split{display:flex;gap:16px;margin:6px 0 2px}
.split div{font-size:22px;font-weight:600}
.split span{display:block;font-size:12px;color:var(--ink-2);font-weight:400}
.charts{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:14px}
.chart h2,.panel h2{font-size:14px;font-weight:600;margin:0 0 2px}
.legend{display:flex;flex-wrap:wrap;gap:14px;margin:8px 0 4px;font-size:12.5px;color:var(--ink-2)}
.legend span{display:inline-flex;align-items:center;gap:6px}
.legend .ln{width:14px;height:3px;border-radius:2px}
.legend .dash{width:14px;border-top:2px dashed var(--ink-2)}
.legend b{color:var(--ink);font-weight:600}
.plot{position:relative;height:240px}
.plot svg{display:block;width:100%;height:100%;overflow:visible}
.tip{position:absolute;pointer-events:none;background:#2a2a2a;border:1px solid var(--border);border-radius:8px;
  padding:8px 10px;font-size:12.5px;white-space:nowrap;display:none;z-index:5;box-shadow:0 6px 20px rgba(0,0,0,.4)}
.tip .t{color:var(--ink-2);margin-bottom:4px}
.tip div.r{display:flex;align-items:center;gap:7px}
.tip div.r b{margin-left:auto;padding-left:14px;font-weight:600}
.bottom{display:grid;grid-template-columns:1.4fr 1fr;gap:12px}
table{width:100%;border-collapse:collapse;margin-top:8px;font-size:13px}
th{color:var(--ink-2);font-weight:400;text-align:right;padding:6px 8px;border-bottom:1px solid var(--grid);font-size:12px}
th:first-child,td:first-child{text-align:left}
td{padding:7px 8px;text-align:right;border-bottom:1px solid #222}
.tag{font-size:11px;color:var(--ink-2);border:1px solid var(--border);border-radius:5px;padding:0 5px;margin-left:6px}
.empty{color:var(--ink-2);padding:14px 2px}
.events{list-style:none;margin:8px 0 0;padding:0;max-height:300px;overflow:auto}
.events li{display:flex;gap:10px;padding:6px 0;border-bottom:1px solid #222;font-size:13px}
.events time{color:var(--ink-2);flex:none}
.ev-ico{width:16px;text-align:center;flex:none;font-weight:700}
footer{color:var(--ink-2);font-size:12px;margin-top:14px;word-break:break-all}
.err{color:var(--serious)}
@media (max-width:1000px){.tiles{grid-template-columns:repeat(2,1fr)}.charts,.bottom{grid-template-columns:1fr}}
</style></head>
<body><main>
<header>
  <div><h1>LLM Memory Monitor</h1><div class="sub" id="gpuName">-</div></div>
  <span class="live"><span class="dot" id="dot"></span><span id="liveTxt">connecting…</span></span>
  <div class="spacer"></div>
  <div class="seg" id="win">
    <button data-s="60">1 min</button><button data-s="300" class="on">5 min</button>
    <button data-s="900">15 min</button><button data-s="3600">1 hour</button>
  </div>
  <button class="btn" id="pause">Pause</button>
</header>

<div class="banner" id="banner"><span class="ico" id="bIco">·</span><span id="bTxt">Waiting for data…</span></div>

<section class="tiles">
  <div class="card tile"><div class="lbl"><span class="sw" style="background:var(--vram)"></span>GPU VRAM used</div>
    <div class="big num" id="tV">-</div><div class="meter"><i id="mV" style="background:var(--vram)"></i></div>
    <div class="sub num" id="sV">-</div></div>
  <div class="card tile"><div class="lbl"><span class="sw" style="background:var(--shared)"></span>Shared GPU memory</div>
    <div class="big num" id="tS">-</div><div class="meter"><i id="mS" style="background:var(--shared)"></i></div>
    <div class="sub">VRAM overflow kept in system RAM. Should stay low; a rising number means slow generation.</div></div>
  <div class="card tile"><div class="lbl"><span class="sw" style="background:var(--ram)"></span>System RAM used</div>
    <div class="big num" id="tR">-</div><div class="meter"><i id="mR" style="background:var(--ram)"></i></div>
    <div class="sub num" id="sR">-</div></div>
  <div class="card tile"><div class="lbl"><span class="sw" style="background:var(--model)"></span>Model runners (Ollama, llama-server…)</div>
    <div class="split num"><div id="tMV">-<span>on GPU</span></div><div id="tMR">-<span>in RAM</span></div></div>
    <div class="sub" id="sM">-</div></div>
</section>

<section class="charts">
  <div class="card chart"><h2>GPU memory over time</h2>
    <div class="legend" id="lgG"></div><div class="plot" id="pG"></div></div>
  <div class="card chart"><h2>System RAM over time</h2>
    <div class="legend" id="lgR"></div><div class="plot" id="pR"></div></div>
</section>

<section class="bottom">
  <div class="card panel"><h2>Processes</h2><div class="sub">Model runners, plus anything else using 256 MB+ of VRAM</div>
    <div id="procs"></div></div>
  <div class="card panel"><h2>Events</h2><div class="sub">Model loads, unloads, starts and stops</div>
    <ul class="events" id="events"></ul></div>
</section>
<footer id="foot"></footer>
</main>
<div class="tip" id="tip"></div>
<script>
const COL={vram:'#338ced',shared:'#e76624',ram:'#00a888',model:'#9887ef'};
let meta=null,pts=[],procs=[],events=[],ramTotal=0,last=0,win=300,paused=false,err=null,logPath='',hover={};
const $=id=>document.getElementById(id);
const gb=mb=>mb==null?'-':(mb<1024?Math.round(mb)+' MB':(mb/1024).toFixed(mb>=10240?1:2)+' GB');
const hms=t=>new Date(t*1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'});
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

document.querySelectorAll('#win button').forEach(b=>b.onclick=()=>{
  document.querySelectorAll('#win button').forEach(x=>x.classList.remove('on'));b.classList.add('on');win=+b.dataset.s;render();});
$('pause').onclick=()=>{paused=!paused;$('pause').textContent=paused?'Resume':'Pause';if(!paused)render();};

async function poll(){
  try{
    const r=await fetch('/api/data?since='+last,{cache:'no-store'});const d=await r.json();
    meta=d.meta;procs=d.procs;events=d.events;ramTotal=d.ram_total;err=d.error;logPath=d.log_path;
    if(d.points.length){pts.push(...d.points);last=d.points[d.points.length-1].t;}
    const cut=last-3700;let i=0;while(i<pts.length&&pts[i].t<cut)i++;if(i)pts.splice(0,i);
    $('dot').classList.remove('off');$('liveTxt').textContent=paused?'paused':'live · every '+meta.interval+'s';
    if(!paused)render();
  }catch(e){$('dot').classList.add('off');$('liveTxt').textContent='monitor not running';}
  setTimeout(poll,(meta&&meta.interval?meta.interval:1)*1000);
}

function status(p){
  const V=meta.vram_total;
  if((p.ms>512&&p.gd>0.9*V)||(p.gd>0.95*V&&p.gs>1536))
    return ['serious','!','<b>VRAM is full and spilling into shared memory.</b> Generation will be slow. Offload fewer layers to the GPU or use a smaller context.'];
  if(p.gd>0.92*V) return ['warning','!','<b>VRAM nearly full</b> ('+gb(p.gd)+' of '+gb(V)+').'];
  if(ramTotal&&p.ru>0.92*ramTotal) return ['warning','!','<b>System RAM nearly full</b> ('+gb(p.ru)+' of '+gb(ramTotal)+'). Windows may start using the page file.'];
  if(p.mv>0||p.mr>1024) return ['good','✓','<b>Memory OK.</b> Model runners are using '+gb(p.mv)+' VRAM and '+gb(p.mr)+' RAM'+(p.ms>256?' (plus '+gb(p.ms)+' shared GPU memory, which is normal for Vulkan while VRAM has room).':'.')];
  return ['good','✓','<b>Memory OK.</b> No model loaded right now.'];
}

function render(){
  if(!meta)return;
  $('gpuName').textContent=meta.gpu+' · '+gb(meta.vram_total)+' VRAM'+(meta.vram_detected?'':' (assumed)')+(ramTotal?' · '+gb(ramTotal)+' RAM':'');
  const p=pts[pts.length-1];
  if(p){
    const [k,ic,txt]=status(p);
    $('bIco').style.background='var(--'+k+')';$('bIco').textContent=ic;$('bTxt').innerHTML=txt;
    const pv=Math.min(100,p.gd/meta.vram_total*100),pr=ramTotal?Math.min(100,p.ru/ramTotal*100):0;
    $('tV').innerHTML=gb(p.gd)+' <small>/ '+gb(meta.vram_total)+'</small>';$('mV').style.width=pv+'%';
    $('sV').textContent=pv.toFixed(0)+'% full · '+gb(Math.max(0,meta.vram_total-p.gd))+' free';
    $('tS').textContent=gb(p.gs);$('mS').style.width=Math.min(100,p.gs/meta.vram_total*100)+'%';
    $('tR').innerHTML=gb(p.ru)+' <small>/ '+gb(ramTotal)+'</small>';$('mR').style.width=pr+'%';
    $('sR').textContent=pr.toFixed(0)+'% full · '+gb(Math.max(0,ramTotal-p.ru))+' free';
    $('tMV').innerHTML=gb(p.mv)+'<span>on GPU</span>';$('tMR').innerHTML=gb(p.mr)+'<span>in RAM</span>';
    const act=procs.filter(r=>r.llm&&(r.vram>0||r.ram>200)).map(r=>r.name);
    $('sM').textContent=act.length?'Active: '+[...new Set(act)].join(', '):'No model loaded';
  }
  const V=meta.vram_total;
  chart('pG','lgG',[
    {k:'gd',label:'VRAM used (all apps)',c:COL.vram,area:true},
    {k:'mv',label:'Model runners',c:COL.model},
    {k:'gs',label:'Shared GPU memory',c:COL.shared}],
    {cap:V,capLabel:gb(V)+' VRAM limit'});
  chart('pR','lgR',[
    {k:'ru',label:'RAM used (all apps)',c:COL.ram,area:true},
    {k:'mr',label:'Model runners',c:COL.model}],
    {cap:ramTotal,capLabel:gb(ramTotal)+' installed'});
  procTable();evList();
  $('foot').innerHTML=(err?'<span class="err">Sampling error: '+esc(err)+'</span><br>':'')+
    'Logging every sample to '+esc(logPath||'…')+'. Close the console window to stop the monitor.'+
    (meta.demo?' · DEMO DATA':'');
}

function niceStep(max){const steps=[128,256,512,1024,2048,4096,8192,16384,32768];return steps.find(s=>Math.ceil(max/s)<=5)||32768;}

function chart(id,lgId,series,o){
  const el=$(id),W=el.clientWidth,H=el.clientHeight,m={l:52,r:12,t:16,b:24};
  const now=last||Date.now()/1000,t0=now-win;
  let d=pts.filter(p=>p.t>=t0);
  const stride=Math.max(1,Math.ceil(d.length/(W-m.l-m.r)));
  if(stride>1)d=d.filter((_,i)=>i%stride===0||i===d.length-1);
  let ymax=o.cap||1024;series.forEach(s=>d.forEach(p=>{if(p[s.k]>ymax)ymax=p[s.k];}));
  ymax*=1.05;const step=niceStep(ymax);ymax=Math.ceil(ymax/step)*step;
  const X=t=>m.l+(t-t0)/win*(W-m.l-m.r),Y=v=>m.t+(1-v/ymax)*(H-m.t-m.b);
  const gap=(meta.interval||1)*5;
  let s=`<svg viewBox="0 0 ${W} ${H}">`;
  for(let v=0;v<=ymax+1;v+=step){const y=Y(v).toFixed(1);
    s+=`<line x1="${m.l}" x2="${W-m.r}" y1="${y}" y2="${y}" stroke="${v?'#303030':'#474747'}" stroke-width="1"/>`;
    s+=`<text x="${m.l-8}" y="${+y+4}" fill="#9c9c9c" font-size="11" text-anchor="end">${v===0?'0':v>=1024?(v/1024)+' GB':v+' MB'}</text>`;}
  const nt=W<500?3:5;for(let i=0;i<=nt;i++){const t=t0+win*i/nt;
    s+=`<text x="${X(t)}" y="${H-6}" fill="#9c9c9c" font-size="11" text-anchor="${i===0?'start':i===nt?'end':'middle'}">${hms(t)}</text>`;}
  if(o.cap){const y=Y(o.cap).toFixed(1);
    s+=`<line x1="${m.l}" x2="${W-m.r}" y1="${y}" y2="${y}" stroke="#9c9c9c" stroke-dasharray="4 4" stroke-width="1.5"/>`;
    s+=`<text x="${W-m.r}" y="${+y-5}" fill="#9c9c9c" font-size="11" text-anchor="end">${o.capLabel}</text>`;}
  series.forEach(se=>{
    let line='',area='',seg=[];const flush=()=>{if(seg.length){
      line+='M'+seg.map(q=>q.join(',')).join('L');
      if(se.area)area+=`M${seg[0][0]},${Y(0)}L`+seg.map(q=>q.join(',')).join('L')+`L${seg[seg.length-1][0]},${Y(0)}Z`;}seg=[];};
    d.forEach((p,i)=>{if(i&&p.t-d[i-1].t>gap*stride)flush();seg.push([X(p.t).toFixed(1),Y(p[se.k]).toFixed(1)]);});flush();
    if(area)s+=`<path d="${area}" fill="${se.c}" opacity=".14"/>`;
    s+=`<path d="${line}" fill="none" stroke="${se.c}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;});
  const h=hover[id];let hp=null;
  if(h!=null&&d.length){const tt=t0+(h-m.l)/(W-m.l-m.r)*win;hp=d.reduce((a,b)=>Math.abs(b.t-tt)<Math.abs(a.t-tt)?b:a);
    const x=X(hp.t);s+=`<line x1="${x}" x2="${x}" y1="${m.t}" y2="${H-m.b}" stroke="#9c9c9c" stroke-width="1"/>`;
    series.forEach(se=>s+=`<circle cx="${x}" cy="${Y(hp[se.k])}" r="5" fill="${se.c}" stroke="#191919" stroke-width="2"/>`);}
  s+=`<rect x="${m.l}" y="0" width="${W-m.l-m.r}" height="${H}" fill="transparent" data-plot="${id}"/></svg>`;
  el.innerHTML=s;
  const lp=pts[pts.length-1]||{};
  $(lgId).innerHTML=series.map(se=>`<span><i class="ln" style="background:${se.c}"></i>${se.label} <b class="num">${gb(lp[se.k])}</b></span>`).join('')+
    (o.cap?`<span><i class="dash"></i>${o.capLabel}</span>`:'');
  const tip=$('tip');
  if(hp){const r=el.getBoundingClientRect();
    tip.innerHTML=`<div class="t">${hms(hp.t)}</div>`+series.map(se=>`<div class="r"><span class="sw" style="background:${se.c}"></span>${se.label}<b class="num">${gb(hp[se.k])}</b></div>`).join('');
    tip.style.display='block';const x=r.left+window.scrollX+X(hp.t);const tw=tip.offsetWidth;
    tip.style.left=(x+14+tw>window.scrollX+innerWidth?x-14-tw:x+14)+'px';tip.style.top=(r.top+window.scrollY+10)+'px';}
  else if(hover.active===id)tip.style.display='none';
}

document.addEventListener('mousemove',e=>{
  const rect=e.target.closest&&e.target.closest('[data-plot]');
  if(rect){const id=rect.dataset.plot;const r=$(id).getBoundingClientRect();hover={[id]:e.clientX-r.left,active:id};}
  else if(hover.active){hover={};$('tip').style.display='none';}
  else return;
  render();
});
window.addEventListener('resize',render);

function procTable(){
  const rows=[...procs].sort((a,b)=>(b.llm-a.llm)||((b.vram+b.ram)-(a.vram+a.ram)));
  if(!rows.length){$('procs').innerHTML='<div class="empty">No model runners detected. Start Ollama or llama-server and they will show up here.</div>';return;}
  $('procs').innerHTML='<table><thead><tr><th>Process</th><th>PID</th><th>VRAM</th><th>Shared GPU</th><th>RAM</th></tr></thead><tbody>'+
    rows.map(r=>`<tr><td>${esc(r.name)}${r.llm?'<span class="tag">model runner</span>':''}${r.llm&&!r.vram&&r.ram<200?' <span class="sub">idle</span>':''}</td>`+
      `<td class="num sub">${r.pid}</td><td class="num">${gb(r.vram)}</td><td class="num">${gb(r.shared)}</td><td class="num">${gb(r.ram)}</td></tr>`).join('')+'</tbody></table>';
}
function evList(){
  const ico={load:['▲','var(--vram)'],unload:['▼','var(--ink-2)'],start:['+','var(--good)'],stop:['×','var(--ink-2)'],info:['i','var(--ink-2)']};
  const ev=[...events].reverse().slice(0,40);
  $('events').innerHTML=ev.length?ev.map(e=>{const [c,col]=ico[e.kind]||ico.info;
    return `<li><time class="num">${hms(e.t)}</time><span class="ev-ico" style="color:${col}">${c}</span><span>${esc(e.text)}</span></li>`}).join('')
    :'<li class="empty">Nothing yet. Load or unload a model to see events here.</li>';
}
poll();
</script></body></html>
"""

if __name__ == "__main__":
    main()
