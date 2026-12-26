"""What the user can change, in hub-settings.json (next to profiles.json).

Read once when the Hub starts. The file is written with the defaults if it doesn't exist. A typo
in it loses nothing: the default is used instead, and only save() (a change made in the Hub)
rewrites the file, keeping every other key as it was.
"""
import json
import math
import os
import shutil
import tempfile

from . import looks
from .where import DATA, OURS

PATH = os.path.join(DATA, "hub-settings.json")
DEFAULTS = {
    "gpu_alert_temp_c": 85,  # alert when the core is at or above this (0 = no temperature alert) ...
    "gpu_alert_seconds": 60,  # ... for this long in a row
    "gpu_alert_rearm_c": 80,  # and not again until it has been below this
    "cpu_alert_temp_c": 90,  # heat warnings from the sensor reader: at or above this (0 = off) ...
    "ram_alert_temp_c": 70,
    "ssd_alert_temp_c": 65,
    "hdd_alert_temp_c": 55,
    "board_alert_temp_c": 80,
    "heat_alert_seconds": 30,  # ... for this long in a row
    "fan_stop_alert_seconds": 15,  # a fan that was spinning reads 0 RPM this long (0 = off)
    "claude_long_run_minutes": 45,  # Agents tab: a run this long is worth an alert
    "claude_token_budget": 0,  # per 5-hour window, cache reads not counted; 0 = off
    "codex_long_run_minutes": 20,
    "codex_limit_warn_pct": 80,  # of the plan's 5-hour or weekly limit, as logged
    "codex_limit_high_pct": 95,
    "sensors": False,  # the Hardware tab's switch for the sensor reader
    "tray_temps": True,  # two more tray icons with the CPU and GPU temperatures
    "log_keep_days": 14,  # raw daily logs older than this are deleted once History holds their day ...
    "log_cleanup_ok": False,  # ... but only after the first clean-up was confirmed (python -m hub.cleanup)
    "mini_panel": False,  # the mini panel shows, remembered across restarts
    "mini_x": None,  # its top-left corner in screen pixels; None = top right of the main screen
    "mini_y": None,
    "mini_opacity": 85,  # percent, 30-100
    "mini_click_through": False,  # clicks go through it to what is underneath
    "mini_hotkey": True,  # Ctrl+Alt+M shows and hides it
    "layout": looks.DEFAULT_LAYOUT,  # Settings > Look, names from looks.py. A file without them is from before there was
    "color": looks.DEFAULT_COLOR,  # a choice and stays Classic; somebody new gets new_person()'s
}
POSITIONS = ("mini_x", "mini_y")  # whole screen pixels, may be below 0 (a screen left of or above the main one)
LOOKS = {"layout": looks.LAYOUTS, "color": looks.COLORS}
POSITIVE = ("gpu_alert_seconds", "gpu_alert_rearm_c", "heat_alert_seconds", "log_keep_days")  # 0 would mean nothing


def valid(key, value):
    """True if `value` can be used for the setting `key`."""
    default = DEFAULTS[key]
    if key in POSITIONS:
        return value is None or (isinstance(value, int) and not isinstance(value, bool) and abs(value) < 100000)
    if key in LOOKS:
        return isinstance(value, str) and value in LOOKS[key]
    if key == "mini_opacity":
        return isinstance(value, int) and not isinstance(value, bool) and 30 <= value <= 100
    if isinstance(default, bool):
        return isinstance(value, bool)
    if key == "log_keep_days" and not (isinstance(value, int) and value >= 2):
        return False  # whole days; today and yesterday are always kept
    return (isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
            and (value > 0 if key in POSITIVE else value >= 0))


def load(path=PATH):
    """DEFAULTS with the file's values on top. Unknown keys and unusable values are ignored."""
    settings = dict(DEFAULTS)
    try:
        with open(path, encoding="utf-8-sig") as f:  # Notepad may add a byte-order mark
            saved = json.load(f)
    except FileNotFoundError:
        try:
            _write(path, DEFAULTS)
        except OSError:
            pass
        return settings
    except (OSError, ValueError):
        return settings
    if isinstance(saved, dict):
        for key in DEFAULTS:
            if key in saved and valid(key, saved[key]):
                settings[key] = saved[key]
    return settings


def save(changes, path=PATH):
    """Write `changes` into the file and return the settings as load() now gives them.

    Every other key stays as it was, including ones the Hub doesn't know and values it can't use.
    A file that isn't a JSON object is first copied to <name>.bak. ValueError for an unknown key
    or unusable value, OSError if the file can't be read or written; the file is unchanged then.
    """
    bad = [key for key, value in changes.items() if key not in DEFAULTS or not valid(key, value)]
    if bad:
        raise ValueError("not a usable setting: " + ", ".join(bad))
    saved = {}
    try:
        with open(path, encoding="utf-8-sig") as f:
            saved = json.load(f)
    except FileNotFoundError:
        pass
    except ValueError:
        saved = None
    if not isinstance(saved, dict):
        shutil.copyfile(path, path + ".bak")
        saved = {}
    for key, default in DEFAULTS.items():
        saved.setdefault(key, default)
    saved.update(changes)
    _write(path, saved)
    return load(path)


def new_person(folder=DATA):
    """True if Praetorium was never used with this data folder: nothing of ours is in it, not even the note that older
    data was found and not wanted (where.RECORD). Ask before anything is written there."""
    try:
        return not {name.lower() for name in os.listdir(folder)} & (OURS | {"chat-profile"})
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _write(path, values):
    """Replace the file in one step, so a crash can't leave half of it."""
    handle, temp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), suffix=".tmp")
    try:
        with open(handle, "w", encoding="utf-8", newline="\n") as f:
            json.dump(values, f, indent=2)
            f.write("\n")
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.remove(temp)
