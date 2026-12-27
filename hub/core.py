"""The Hub without a window: profiles, runner, monitors, tray and alerts.

The window makes one HubCore and passes itself as `ui` (see HubUI). The work between clicks is
done by the functions in pumps(); the window calls each of them from its Tk event loop, so popups
stay on its thread. Nothing here imports tkinter.
"""
import dataclasses
import datetime as dt
import glob
import os
import queue
import re
import shlex
import subprocess
import threading
import time

import psutil

from . import chat, cleanup, detect, library, machine as machines, minitext, ollama, settings, usage
from .agents import AgentMonitor
from .derived import DerivedJobs
from .gpu import GpuMonitor
from .hardware import HardwareMonitor
from .profiles import ProfileStore, llama_command
from .runner import IDLE, READY, STARTING, STOPPING, Runner, log_prefix
from .sampler import LOG_DIR, Monitor
from .sensors import SensorSwitch
from .system import LINUX, say
from .traffic import TrafficMonitor
from .tuning import OVERFLOW_MB
from .usage import UsagePoller

LOOK_EVERY = 15.0  # seconds between quick looks for new or removed models
SETTLE = 1.0  # a model file must keep its size this long: one still being copied waits for the next look
QUIT_TITLE = "Model still running"
RUNNING_TITLE = "Profile is running"
RUNNING_TEXT = "Stop this profile before deleting it."
HINT_TITLE = "Praetorium is still running"
HINT_TEXT = say("It is in the notification area. Right-click its icon to quit.",
                "Its icon is in the bar at the top. Click it for the menu, also to quit.")
MINI_HOTKEY_TITLE = "Mini panel hotkey"
TEMPS_EVERY = 2.0  # seconds between updates of the tray's temperature icons
# where a click on an alert's notification leads: (tab, Hardware sub-tab or None)
PLACES = {"gpu": ("Hardware", "Graphics"), "heat": ("Hardware", None), "agents": ("Agents", None),
          "runner": ("Models", None)}


def delete_question(p):
    return (f"Delete the settings, notes and tuning results of \"{p.name}\"?\nThe model itself stays on this PC, so it "
            "stays in the list, with default settings.\nThis can't be undone.")


def make_sensors():
    """Windows needs a reader that runs as administrator, with a switch; Linux shows the temperatures to everyone."""
    if LINUX:
        from .hwmon import Sensors
        return Sensors()
    return SensorSwitch()


def ollama_journal():
    """Linux: Ollama's service logs to the system journal, besides the file `ollama serve` may write."""
    if LINUX:
        from . import journal
        return {"journal": journal.Follower()}
    return {}


class HubUI:
    """What HubCore asks of the window. popup and error may block until the user answers (Tk does)."""

    def show_status(self, text):
        """A model started, stopped or changed state; `text` is the header's status line."""

    def refresh_tuning(self):
        """A tuning result was added to a profile."""

    def models_changed(self):
        """The models on the PC were looked up: core.store.profiles is the new list."""

    def popup(self, title, text):
        """A warning the user should see."""

    def error(self, title, text):
        """Something failed."""

    def is_hidden(self):
        return False

    def show_window(self):
        pass

    def show_place(self, place):
        """After show_window(), for a click on an alert's notification: (tab, sub-tab or None)."""

    def hide_to_tray(self):
        pass

    def quit_app(self):
        """Quit was chosen: ask quit_question() if there is one, then close."""


class HubCore:
    """The services start as it is made and run until close(). Any of them can be passed in.

    The window may call in from other threads than the pump's. `lock` guards the profiles, the
    status and the settings; it is never held while calling the front end, whose window thread
    may be the one waiting for it.
    """

    def __init__(self, ui, store=None, runner=None, monitor=None, tray=None, gpu=None, traffic=None,
                 agents=None, settings_path=settings.PATH, hardware=None, machine=None):
        self.ui = ui
        self.machine = machine or machines.detect()  # what every layout is built for
        graphics = self.machine.graphics
        self.lock = threading.RLock()
        self._chat_lock = threading.Lock()  # one chat window is opened at a time
        self.settings_path = settings_path
        self.settings = settings.load(settings_path)
        self.status_text = "Nothing running"
        self.running_since = self._up = None  # when the ready model came up, and its profile id
        self.store = store or ProfileStore()
        self.found = None  # the last library.scan()
        self._ollama_known = None  # the models Ollama last listed, kept while it doesn't answer
        self._looks = queue.Queue()  # what the threads of look_for_models() and _check() found
        self._looking = False  # one of them runs
        self._look_again = False
        self._look_due = 0.0
        self.derived = DerivedJobs()
        self.runner = runner or Runner()
        self.monitor = monitor or Monitor(graphics=graphics)
        if hasattr(self.runner, "peaks"):
            self.runner.peaks.own_memory = graphics.live and not graphics.builtin
            self.monitor.listeners.append(self.runner.peaks.add)
        self.usage = UsagePoller(getattr(self.runner, "usage_target", lambda: None))
        self.monitor.context_source = self.usage.context_tokens
        self.usage.start()
        self.monitor.start()  # samples the whole time the Hub is open
        self.gpu = gpu or GpuMonitor(settings=self.settings, **({"reader": graphics.reader} if graphics.reader else {}))
        if graphics.live:
            self.gpu.start()
        self.traffic = traffic or TrafficMonitor(self._llama_run, self._ollama_label, **ollama_journal())
        self.traffic.start()
        if hasattr(self.traffic, "tally"):
            self.runner.ollama_tally = self.traffic.tally
        self.agents = agents or AgentMonitor(settings=self.settings)
        self.agents.start()
        self.hardware = hardware or HardwareMonitor(sensors=make_sensors(), machine=self.machine)
        if hasattr(self.hardware, "apply_settings"):
            self.hardware.apply_settings(self.settings)
        self.sensors = getattr(self.hardware, "sensors", None)  # the Hardware tab's switch
        if self.sensors:
            self.sensors.begin(self.settings["sensors"])
        for owner, name in ((self.monitor, "csv"), (self.gpu, "csv"), (self.hardware, "csv"), (self.hardware, "sensor_csv")):
            log = getattr(owner, name, None)
            if log is not None:
                log.detailed = self.model_running
        self.hardware.start()
        # old raw logs, once a day, only after the user confirmed the first clean-up (cleanup.py)
        self.cleaner = cleanup.Cleaner(settings_source=lambda: settings.load(self.settings_path))
        self.cleaner.start()
        self.tray = None  # set by start_tray(), once the window can answer it
        self._tray_waiting = tray
        self._handling = False  # a runner event is being handled (its popup may still be open)
        self._warning = set()  # alert sources whose popup is still open
        self._hint_shown = False
        self._temps_due = 0.0
        self.mini = None  # the mini panel (minipanel.py), if the window started one
        self._mini_on = False
        self._mini_through = False  # kept here: the panel's own field is its thread's
        self._mini_told = False  # the hotkey problem was told once
        self._closed = False

    def model_running(self):
        """Whether the logs get every reading (dailycsv.py): a model runs or starts, here or in another
        program; also when that isn't known."""
        return self.runner.state != IDLE or getattr(self.monitor, "model_running", None) is not False

    def start_tray(self):
        tray, self._tray_waiting = self._tray_waiting, None
        self.tray = tray if tray is not None and tray.start() else None

    # ---- the models on the PC
    def look_for_models(self):
        """Look at what is on the PC, on a thread; pump_models takes the answer. The window calls it as
        it opens, so the list is never older than that."""
        if self._looking:
            self._look_again = True  # it may be a quick look, or have missed a change
        else:
            self._look(lambda: library.scan())

    def _look(self, work):
        if self._closed:
            return
        self._looking = True

        def run():
            try:
                self._looks.put(work())
            except Exception as e:
                self._looks.put(e)

        threading.Thread(target=run, daemon=True).start()

    @staticmethod
    def _check(found, files):
        """A full look if a quick one shows other models than `found`, else None."""
        look = library.quick_look(files)
        in_ollama, on_disk = library.changes(found, look)
        if on_disk:
            time.sleep(SETTLE)
            on_disk = library.quick_look()[1] == look[1]
        return library.scan() if in_ollama or on_disk else None

    def pump_models(self):
        try:
            found = self._looks.get_nowait()
        except queue.Empty:
            if self.found and not self._looking and time.monotonic() >= self._look_due:
                found, hidden = self.found, self.ui.is_hidden()  # hidden: leaves the drives alone
                if found.ollama_problem or not hidden:
                    self._look(lambda: self._check(found, not hidden))
            return
        self._looking = False
        self._look_due = time.monotonic() + LOOK_EVERY
        if isinstance(found, Exception):
            if self.found is None:  # show the empty list rather than "Looking" for ever
                self.models_found(library.Library([], f"Could not look for models ({type(found).__name__})."))
        elif found is not None:
            self.models_found(found)
        if self._look_again:
            self._look_again = False
            self.look_for_models()

    def models_found(self, found):
        """Take up a fresh library.Library (from here or the Library tab) as the models there are."""
        with self.lock:
            first = self.found is None
            self.found = listing = found
            if not found.ollama_problem:
                first = first or self._ollama_known is None  # it runs now: something may be loaded in it
                self._ollama_known = [m for m in found.models if m.source == library.OLLAMA]
            elif self._ollama_known:  # closed since: its models are still on the PC
                listing = dataclasses.replace(found, models=self._ollama_known + found.models)
            self.store.detected(listing)
        self.ui.models_changed()
        if first:
            self.adopt()

    def model_problem(self, p):
        """Why `p` can't be saved or started, as its model isn't on the PC; or None. Looks again before
        saying no."""
        if detect.problem(p, self.store.found) is None:
            return None
        self.models_found(library.scan())
        return detect.problem(p, self.store.found)

    def adopt(self):
        """Pick up a server left running by an earlier session."""
        if hasattr(self.runner, "adopt_async"):
            self.runner.adopt_async(self.store.profiles)

    def close(self):
        with self.lock:
            if self._closed:
                return
            self._closed = True
        if self.tray:
            self.tray.stop()  # removes the icon
            self.tray = None
        self.usage.stop()
        self.monitor.stop()  # flushes and closes the CSV
        self.gpu.stop()
        self.traffic.stop()
        self.agents.stop()
        self.hardware.stop()
        self.cleaner.stop()
        if self.mini:
            self.mini.stop()
            self.mini = None
        if self.sensors:
            self.sensors.close()  # ends the reader if it is on

    # ---- the pump
    def pumps(self):
        """(first delay ms, interval ms, function). Each runs on its own, so a popup waiting for OK in
        one doesn't hold the others back: the window schedules the next call before making this one."""
        return [(100, 150, self.pump_tray), (200, 200, self.pump_runner),
                (500, 500, self.pump_gpu_alerts), (500, 500, self.pump_agent_alerts),
                (500, 500, self.pump_heat_alerts), (500, 500, self.pump_derived), (300, 1000, self.pump_mini),
                (50, 200, self.pump_models)]

    # ---- runner events
    def pump_runner(self):
        if self._handling:  # an earlier event's popup is still open: the rest wait for it
            return
        self._handling = True
        try:
            while True:
                self._handle(self.runner.events.get_nowait())
        except queue.Empty:
            pass
        finally:
            self._handling = False

    def _handle(self, ev):
        kind = ev[0]
        if kind == "state":
            _, state, text = ev
            with self.lock:
                p = self.runner.profile
                if state == READY and p:
                    text = (f"{p.name} · loaded in Ollama" if p.kind == "ollama"
                            else f"{p.name} · running on http://127.0.0.1:{p.port}")
                elif state == STARTING:
                    text += " (loading the model)"
                text = self.status_text = text or "Nothing running"
                self._note_uptime(state, p)
            self.ui.show_status(text)
        elif kind == "ready":
            if ev[1].open_chat:
                self.open_chat(ev[1])
        elif kind == "tuning":
            self.save_tuning(ev[1], ev[2])
        elif kind == "overflow":
            self.warn(
                "VRAM overflow",
                f"{ev[1]} has {ev[2] / 1024:.1f} GB in shared GPU memory beyond what it pinned on purpose "
                f"(above {OVERFLOW_MB / 1024:.0f} GB), so it has spilled out of VRAM and will be slow.\n\n"
                "Put fewer layers on the GPU (llama.cpp: raise --n-cpu-moe or lower -ngl; "
                "Ollama: lower num_gpu) or use a smaller context.",
                f"{ev[1]} has spilled {ev[2] / 1024:.1f} GB into shared GPU memory and will be slow.",
                PLACES["runner"])
        elif kind == "cpu" and self.machine.graphics.live:  # else it is always there
            text = (f"{ev[1]} is {ev[2]:.0f}% on the CPU (Ollama couldn't fit it all in VRAM), so it will be "
                    "slower. Lower num_ctx to fit it fully on the GPU.")
            self.warn("Partly on the CPU", text, text, PLACES["runner"])
        elif kind == "error":
            self.ui.error(ev[1], ev[2])

    def _note_uptime(self, state, p):
        if state != READY or not p:
            self.running_since = self._up = None
        elif self._up != p.id:
            self._up, self.running_since = p.id, time.time()
            proc = getattr(self.runner, "proc", None)
            if p.kind == "llama" and proc:  # also right for a server found already running
                try:
                    self.running_since = psutil.Process(proc.pid).create_time()
                except (psutil.Error, ValueError):
                    pass

    # ---- for the window
    def chip(self, now=None):
        """(text, "ready" | "busy" | "off") for the header's status chip."""
        with self.lock:
            return self._chip(now)

    def _chip(self, now):
        p, state = self.runner.profile, self.runner.state
        if p and state == READY:
            minutes = int(((now or time.time()) - self.running_since) // 60) if self.running_since else 0
            up = "" if minutes < 1 else f" {minutes} min" if minutes < 60 else \
                f" {minutes // 60} h {minutes % 60:02d} min"
            return f"{p.name} · running{up}", "ready"
        if p and state in (STARTING, STOPPING):
            return f"{'Loading' if state == STARTING else 'Stopping'} {p.name}…", "busy"
        return self.status_text, "off"

    @staticmethod
    def command_text(p):
        """The profile's command, to paste into a terminal."""
        if p.kind == "ollama":
            return f"ollama run {ollama.run_model(p)} --keepalive={chat.keepalive_arg(p.keep_alive)}"
        if LINUX:
            return shlex.join(llama_command(p))
        return " ".join(a if " " not in a or a.startswith(('"', "'")) else subprocess.list2cmdline([a])
                        for a in llama_command(p))

    def server_log(self, p=None, log_dir=LOG_DIR):
        """The server log of `p` (by default the running llama.cpp model, else Ollama's), or None."""
        running = self.runner.profile
        if p is None:
            p = running
        if p is None or p.kind == "ollama":
            return usage.OLLAMA_LOG
        peaks = getattr(self.runner, "peaks", None)
        if running and running.id == p.id and peaks and peaks.log_path():
            return peaks.log_path()
        prefix = log_prefix(p)
        named = re.compile(re.escape(prefix) + r"\d{8}-\d{6}\.log")
        found = [f for f in glob.glob(os.path.join(glob.escape(log_dir), prefix + "*.log"))
                 if named.fullmatch(os.path.basename(f))]
        return max(found, key=os.path.basename, default=None)

    @staticmethod
    def csv_path(kind, current="", log_dir=LOG_DIR):
        """The CSV being written (`current`), else today's: "memory", "gpu", "requests", "hardware" or
        "sensors"."""
        return current or os.path.join(log_dir, f"hub-{kind}-{dt.date.today().isoformat()}.csv")

    def save_tuning(self, profile_id, entry):
        with self.lock:
            p = self.store.get(profile_id)
            if p is None:  # deleted in the meantime
                return
            p.tuning.append(entry)
            self.store.upsert(p)  # also the first thing worth keeping of a model never edited
        self.ui.refresh_tuning()

    # ---- profiles
    def save_profile(self, profile):
        """Add or replace a profile; its derived Ollama model follows in the background."""
        with self.lock:
            old = self.store.get(profile.id)
            if old:  # a run may have ended while it was being edited: keep its tuning result
                profile.tuning = old.tuning
            self.store.upsert(profile)
            self.derived.saved(profile, old)

    def delete_problem(self, profile_id):
        """(title, text) saying why the profile can't be deleted now, or None."""
        running = self.runner.profile
        if running is not None and running.id == profile_id:
            return RUNNING_TITLE, RUNNING_TEXT
        return None

    def delete_profile(self, profile_id):
        """False (and nothing deleted) if no such profile is saved or it is running."""
        with self.lock:
            p = self.store.get(profile_id)
            if p is None or not self.store.is_saved(profile_id) or self.delete_problem(profile_id):
                return False
            self.store.delete(profile_id)
            self.derived.deleted(p)
        return True

    # ---- alerts
    def warn(self, title, text, short, place=None):
        """A popup, or a tray notification (`short`) when the window is hidden or minimised. A click
        on the notification opens the window at `place` (see PLACES)."""
        if self.tray and self.ui.is_hidden():
            self.tray.notify(title, short, warning=True, place=place)
        else:
            self.ui.popup(title, text)

    def pump_gpu_alerts(self):
        self._pump_alerts("gpu", self.gpu.alerts)

    def pump_agent_alerts(self):
        self._pump_alerts("agents", self.agents.alerts)

    def pump_heat_alerts(self):
        alerts = getattr(self.hardware, "alerts", None)
        if alerts is not None:
            self._pump_alerts("heat", alerts)

    def pump_derived(self):
        """A derived Ollama model couldn't be updated: say so (in a popup, even when hidden)."""
        if "derived" in self._warning:
            return
        try:
            problem = self.derived.errors.get_nowait()
        except queue.Empty:
            return
        self._warning.add("derived")
        try:
            self.ui.popup(*problem)
        finally:
            self._warning.discard("derived")

    def _pump_alerts(self, source, alerts):
        if source in self._warning:  # one popup at a time from each
            return
        try:
            alert = alerts.get_nowait()
        except queue.Empty:
            return
        self._warning.add(source)
        try:
            self.warn(*alert, PLACES.get(source))
        finally:
            self._warning.discard(source)

    # ---- actions
    def start(self, profile_id):
        """Start a profile's model."""
        p = self.store.get(profile_id)
        problem = p and detect.problem(p, self.store.found)
        if problem:  # deleted since the last look
            self.look_for_models()
            self.ui.popup(detect.MISSING_TITLE, problem)
            return
        with self.lock:
            p = self.store.get(profile_id)
            if p and not self._closed:
                self.runner.start(p)

    def stop(self):
        self.runner.stop()

    def open_chat(self, profile=None):
        """`profile`'s chat, or the running model's."""
        if profile is None:
            if self.runner.state != READY or not self.runner.profile:
                return
            profile = self.runner.profile
        try:
            with self._chat_lock:
                problem = chat.open_chat(profile)
        except Exception as e:  # e.g. the browser could not be launched
            problem = str(e)
        if problem:
            self.ui.popup("Open chat", problem)

    # ---- quitting
    def quit_question(self):
        """The yes / no / cancel question to ask before quitting, or None if no model is running."""
        if self.runner.state == IDLE or not self.runner.profile:
            return None
        return (f"{self.runner.profile.name} is still running.\n\n"
                "Yes: stop it and quit\nNo: leave it running and quit "
                "(Praetorium finds it again next time you open it)\nCancel: keep Praetorium open")

    def stop_for_quit(self):
        """Stop the model and keep its tuning result: no pump will run after this."""
        self.runner.shutdown()
        try:
            while True:
                ev = self.runner.events.get_nowait()
                if ev[0] == "tuning":
                    self.save_tuning(ev[1], ev[2])
        except queue.Empty:
            pass

    # ---- tray
    def tray_state(self):
        with self.lock:
            return self._tray_state()

    def _tray_state(self):
        r = self.runner
        running = r.profile
        if running is None:
            status = "Nothing running"
        elif r.state == STARTING:
            status = f"Loading {running.name}…"
        elif r.state == STOPPING:
            status = f"Stopping {running.name}…"
        else:
            status = f"{running.name} is running"
        profiles = [(p.id, p.name,
                     r.state in (IDLE, READY) and not (running and running.id == p.id),
                     bool(running and running.id == p.id)) for p in self.store.profiles]
        return {"status": status, "running": r.state == READY, "profiles": profiles,
                "can_stop": r.state != IDLE, "can_chat": r.state == READY,
                "mini": None if not self.mini else {"shown": self._mini_on, "through": self._mini_through,
                                                    "hotkey": getattr(self.mini, "hotkey_ok", False)}}

    def pump_tray(self):
        if not self.tray:
            return
        self.tray.set_state(self.tray_state())
        now = time.monotonic()
        if now >= self._temps_due and hasattr(self.tray, "set_temps"):
            self._temps_due = now + TEMPS_EVERY
            self.tray.set_temps(self.tray_temps() if self.settings.get("tray_temps", True) else None)
        try:
            action = self.tray.actions.get_nowait()
        except queue.Empty:
            return
        self.handle_tray(action)

    def handle_tray(self, action):
        what = action[0]
        if what == "toggle":
            if self.ui.is_hidden():
                self.ui.show_window()
            else:
                self.ui.hide_to_tray()
        elif what == "open":
            self.ui.show_window()
            if len(action) > 1 and action[1]:
                self.ui.show_place(action[1])
        elif what == "start":
            self.start(action[1])
        elif what == "stop":
            self.stop()
        elif what == "chat":
            self.open_chat()
        elif what == "mini":
            self.show_mini(not self._mini_on)
        elif what == "mini_through":
            self.mini_through(not self._mini_through)
        elif what == "quit":
            self.ui.quit_app()

    def tray_temps(self):
        """{"cpu": (°C or None, at or above its warning limit, hover text), "gpu": ...}. The processor's
        comes from the sensor reader (package or hottest core, the higher), only with fresh readings."""
        gpu = cpu = None
        g = getattr(self.gpu, "latest", None)
        if g:
            gpu = g.get("temp")
        h = getattr(self.hardware, "latest", None) or {}
        sensors = h.get("sensors") or {}
        reading = sensors.get("reading") or {}
        heat = [v for v in ((reading.get("cpu") or {}).get(k) for k in ("package", "hottest")) if v is not None]
        if heat:
            cpu = max(heat)
        s = self.settings
        on = bool(self.sensors and self.sensors.status()[0] != "off") if self.sensors else False

        def tip(name, value, why):
            return f"{name} {value:.0f} °C" if value is not None else f"{name} temperature: {why}"

        cpu_why = "no reading yet" if on else "turn Sensors on (Hardware tab)"
        found = {"cpu": (cpu, cpu is not None and 0 < s["cpu_alert_temp_c"] <= cpu, tip("Processor", cpu, cpu_why)),
                 "gpu": (gpu, gpu is not None and 0 < s["gpu_alert_temp_c"] <= gpu,
                         tip("Graphics" if self.machine.graphics.builtin else "Graphics card", gpu, "not read"))}
        return found if self.machine.graphics.live and "temp" not in self.machine.graphics.absent else {"cpu": found["cpu"]}

    # ---- the mini panel
    def start_mini(self, panel=None):
        """Make the mini panel (hidden) and show it if it was on when the Hub closed. `panel` is for tests."""
        s = self.settings
        if panel is None:
            from .minipanel import HOTKEY, MiniPanel
            panel = MiniPanel(s["mini_x"], s["mini_y"], s["mini_opacity"], s["mini_click_through"],
                              HOTKEY if s["mini_hotkey"] else None, s["color"])
        if not panel.start():
            return
        self.mini = panel
        self._mini_through = bool(s["mini_click_through"])
        if s["mini_panel"]:
            self.show_mini(True, save=False)

    def show_mini(self, on, save=True):
        if not self.mini:
            return
        self._mini_on = bool(on)
        if on:
            self.mini.set_rows(minitext.lines(self))
        self.mini.show(on)
        if save:
            self._save_quietly({"mini_panel": self._mini_on})

    def mini_through(self, on):
        if self.mini:
            self._mini_through = bool(on)
            self.mini.set_through(on)
            self._save_quietly({"mini_click_through": bool(on)})

    def _save_quietly(self, changes):
        """A choice made on the panel or the tray: it works even if it can't be saved."""
        try:
            self.save_settings(changes)
        except (OSError, ValueError):
            pass

    def pump_mini(self):
        """What was done on the panel, then its rows (only while it shows: readings already taken)."""
        if not self.mini:
            return
        while True:
            try:
                action = self.mini.actions.get_nowait()
            except queue.Empty:
                break
            what = action[0]
            if what == "toggle":
                self.show_mini(not self._mini_on)
            elif what == "hide":
                self.show_mini(False)
            elif what == "opacity":
                self._save_quietly({"mini_opacity": action[1]})
            elif what == "through":
                self._mini_through = bool(action[1])
                self._save_quietly({"mini_click_through": action[1]})
            elif what == "moved":
                self._save_quietly({"mini_x": action[1], "mini_y": action[2]})
            elif what == "hotkey_failed" and self.tray and not self._mini_told:
                self._mini_told = True
                from .minipanel import HOTKEY_TEXT
                self.tray.notify(MINI_HOTKEY_TITLE, f"{HOTKEY_TEXT} couldn't be set up: {action[1]}. "
                                 "Show the mini panel from the tray menu instead.", warning=True)
        if self._mini_on:
            self.mini.set_rows(minitext.lines(self))

    def tray_hint(self):
        """Once a session, as the window hides: Windows may tuck a new icon behind the ^ arrow."""
        if self.tray and not self._hint_shown:
            self._hint_shown = True
            self.tray.notify(HINT_TITLE, HINT_TEXT)

    # ---- settings
    def save_settings(self, changes):
        """Write `changes` to hub-settings.json and use them at once. Raises ValueError or OSError."""
        with self.lock:
            self.apply_settings(settings.save(changes, self.settings_path))

    def apply_settings(self, new):
        """Monitors and alerts take up new numbers on their next sample, without a restart."""
        self.settings = dict(new)
        self.gpu.apply_settings(self.settings)
        self.agents.apply_settings(self.settings)
        if hasattr(self.hardware, "apply_settings"):
            self.hardware.apply_settings(self.settings)

    def set_look(self, changes):
        """Keep the chosen {"layout": name, "color": name} (either or both) and colour the mini panel. The window has
        changed already; returns why the choice couldn't be saved, or None."""
        problem = None
        try:
            self.save_settings(changes)
        except (OSError, ValueError) as e:
            problem = f"It couldn't be saved ({type(e).__name__}), so Praetorium won't remember it."
            with self.lock:
                self.settings.update(changes)  # for this session
        if self.mini and "color" in changes:
            self.mini.set_colors(changes["color"])
            if self._mini_on:
                self.mini.set_rows(minitext.lines(self))
        return problem

    def set_sensors(self, on):
        """The sensor switch. It works even if the choice can't be saved; then returns why."""
        if not self.sensors:
            return None
        self.sensors.set(on)
        try:
            self.save_settings({"sensors": bool(on)})
        except (OSError, ValueError) as e:
            return f"The sensor switch couldn't be saved ({type(e).__name__}), so Praetorium won't remember it."
        return None

    # ---- what the traffic monitor needs to know (called on its thread)
    def _llama_run(self):
        """The llama-server the Hub is running, if its log is known."""
        p, proc = self.runner.profile, getattr(self.runner, "proc", None)
        peaks = getattr(self.runner, "peaks", None)
        log = peaks.log_path() if peaks and p and p.kind == "llama" else None
        if not log:
            return None
        return {"log": log, "pid": proc.pid if proc else None, "port": p.port, "model": p.name,
                "model_id": p.model}

    def _ollama_label(self, name):
        """(name to show, model id) for a loaded Ollama model; a profile's name if it is one's."""
        for p in list(self.store.profiles):
            if p.kind == "ollama" and ollama.norm(ollama.run_model(p)) == ollama.norm(name):
                return p.name, p.model
        return name, name
