"""Opening a chat for a running profile.

llama.cpp: its own Chrome app window with a separate browser profile (chat-profile\\) that never
signs in or syncs. Its caches are cleared before launch, so a stale service worker from an
earlier llama-server run can't cause the chat page's "Error 500"; chat history is kept. Ollama has no chat page: a PowerShell window (Linux: a
terminal) runs `ollama run`.

When a run is stopped, the window opened for it is closed (close_chat). Only processes carrying the
Hub's own marks on their command line are touched.
"""
import json
import os
import re
import shutil
import subprocess
import webbrowser

import psutil

from . import ollama
from .system import LINUX
from .where import DATA

CHAT_PROFILE = os.path.join(DATA, "chat-profile")


LINUX_BROWSERS = ("chrome", "chromium")  # their process names
LINUX_COMMANDS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
MARK = "praetorium-chat"  # in the command line of a Linux terminal's shell that runs a chat


def _env(path):
    return os.path.expandvars(path)


def find_browser():
    """Chrome only: Edge signs a new profile into the Windows Microsoft account and starts syncing. Linux: also
    Chromium, but not as a snap, which can't use the chat's own folder."""
    if LINUX:
        found = filter(None, map(shutil.which, LINUX_COMMANDS))
        return next((p for p in found if not p.startswith("/snap/") and os.path.basename(os.path.realpath(p)) != "snap"
                     and not (p == "/usr/bin/chromium-browser" and os.path.isdir("/snap/chromium"))), None)
    for path in (r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
                 r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
                 r"%LocalAppData%\Google\Chrome\Application\chrome.exe"):
        if os.path.exists(_env(path)):
            return _env(path)
    return None


def chat_browsers():
    """Browser processes running with the Hub's chat profile (exactly that --user-data-dir)."""
    wanted = os.path.normcase(os.path.normpath(CHAT_PROFILE))
    found = []
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            if (p.info["name"] or "").lower() not in ("msedge.exe", "chrome.exe", *LINUX_BROWSERS):
                continue
            for arg in p.info["cmdline"] or []:
                key, _, value = arg.partition("=")
                if key == "--user-data-dir" and os.path.normcase(os.path.normpath(value.strip('"'))) == wanted:
                    found.append(p)
                    break
        except psutil.Error:
            pass
    return found


def chat_profile_in_use():
    """True if a browser is still running with the chat profile (an earlier chat window is open)."""
    return bool(chat_browsers())


CACHE_DIRS = [os.path.join("Default", d) for d in ("Service Worker", "Cache", "Code Cache", "GPUCache")] + \
             ["GrShaderCache", "ShaderCache"]


def clear_caches():
    """Delete the cache and service-worker folders (the cause of the chat page's Error 500)."""
    for d in CACHE_DIRS:
        shutil.rmtree(os.path.join(CHAT_PROFILE, d), ignore_errors=True)


def keepalive_arg(text):
    """`ollama run --keepalive` needs a unit: a plain number (seconds) or -1 is rejected, so
    300 -> 300s and -1 -> -1m (which Ollama shows as Forever)."""
    t = (text or "24h").strip()
    if t.lstrip("-").isdigit():
        return "-1m" if t.startswith("-") else t + "s"
    return t


def chat_command(url, browser):
    return [browser, f"--app={url}", f"--user-data-dir={CHAT_PROFILE}", "--no-first-run",
            "--no-default-browser-check", "--disable-sync", "--window-size=1100,860"]


def block_signin():
    """Before the profile's first launch, tell Chrome that signing in is not allowed in it."""
    prefs = os.path.join(CHAT_PROFILE, "Default", "Preferences")
    if not os.path.exists(prefs):
        os.makedirs(os.path.dirname(prefs), exist_ok=True)
        with open(prefs, "w", encoding="utf-8") as f:
            json.dump({"signin": {"allowed": False, "allowed_on_next_startup": False}}, f)


def open_web_chat(url):
    """Open `url` in the clean app window. Returns a short note if it had to fall back."""
    browser = find_browser()
    if not browser:
        webbrowser.open(url)
        return "Chrome was not found, so the default browser was used."
    if not chat_profile_in_use():  # drop only caches; chat history (IndexedDB/localStorage) is kept
        clear_caches()
        block_signin()
    subprocess.Popen(chat_command(url, browser), start_new_session=True, **_quiet())
    return ""


def _quiet():
    """Linux: what a browser prints stays out of the terminal Praetorium was started from."""
    return {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL} if LINUX else {}


def terminal(title, command):
    """The command line that runs `command` in a terminal window, or None without a terminal."""
    if shutil.which("gnome-terminal"):
        return ["gnome-terminal", "--title", title, "--", *command]
    for name in ("x-terminal-emulator", "konsole", "xfce4-terminal", "xterm"):
        if shutil.which(name):
            return [name, *(["-x"] if name == "xfce4-terminal" else ["-e"]), *command]
    return None


def _quoted(text):
    """A PowerShell single-quoted string."""
    return "'" + text.replace("'", "''") + "'"


def ollama_chat_command(profile, exe_path):
    q = _quoted
    title = re.sub(r"\s*\(ollama\)\s*$", "", profile.name, flags=re.I) + " chat"
    if LINUX:  # after the chat the window stays until Enter, as the model may have said why it ended
        script = '"$1" run "$2" "--keepalive=$3"; read -r -p "The chat has ended. Press Enter to close. "'
        return terminal(title, ["bash", "-c", script, MARK, exe_path, ollama.run_model(profile),
                                keepalive_arg(profile.keep_alive)])
    ps = f"$Host.UI.RawUI.WindowTitle = {q(title)}; & {q(exe_path)} run {q(ollama.run_model(profile))} --keepalive={keepalive_arg(profile.keep_alive)}"
    return ["powershell.exe", "-NoExit", "-Command", ps]


def open_ollama_chat(profile):
    exe_path = ollama.exe()
    if not exe_path:
        return "Ollama was not found." if LINUX else "ollama.exe was not found."
    model = ollama.run_model(profile)
    try:
        here = ollama.norm(model) in ollama.installed_models()
    except Exception as e:
        return f"Ollama didn't answer ({type(e).__name__}), so no chat was opened."
    if not here:  # `ollama run` would download it
        return f"{model} is not in Ollama. Praetorium never downloads models."
    command = ollama_chat_command(profile, exe_path)
    if not command:
        return "No terminal program was found to open the chat in."
    subprocess.Popen(command, start_new_session=True, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    return ""


def open_chat(profile):
    """Open the right kind of chat for a running profile. Returns an error/note text or ""."""
    if profile.kind == "ollama":
        return open_ollama_chat(profile)
    return open_web_chat(f"http://127.0.0.1:{profile.port}")


def _close_windows(pids):
    """Ask the windows of these processes to close, as clicking their X would."""
    if LINUX:
        for pid in pids:
            try:
                psutil.Process(pid).terminate()  # Chrome saves its things and closes on this
            except psutil.Error:
                pass
        return
    try:
        import win32con
        import win32gui
        import win32process
    except ImportError:
        return  # they are killed after the wait instead

    def visit(hwnd, _):
        try:
            if win32gui.IsWindowVisible(hwnd) and win32process.GetWindowThreadProcessId(hwnd)[1] in pids:
                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        except win32gui.error:  # closed in the meantime
            pass
        return True

    win32gui.EnumWindows(visit, None)


def _kill(procs):
    for p in procs:
        try:
            p.kill()  # psutil checks the pid hasn't been reused
        except psutil.Error:
            pass
    psutil.wait_procs(procs, timeout=3)


def close_web_chat(grace=3):
    """Close the Hub's chat browser: politely first, then kill what is left. Other browser windows
    use another profile, so they are never matched."""
    procs = chat_browsers()
    if not procs:
        return
    _close_windows({p.pid for p in procs})
    psutil.wait_procs(procs, timeout=grace)
    _kill(chat_browsers())


def is_chat_shell(name, cmdline):
    """True for a PowerShell (Linux: bash) chat window the Hub opened (for any profile)."""
    if LINUX:
        return (name or "") == "bash" and list(cmdline or [])[3:4] == [MARK]
    line = " ".join(cmdline or [])
    return (name or "").lower() == "powershell.exe" and "$Host.UI.RawUI.WindowTitle" in line         and " --keepalive=" in line


def ollama_chat_shells(profile):
    """The chat windows the Hub opened for this profile, also by an earlier Hub session."""
    names = (ollama.derived_name(profile), profile.model)
    runs = [f"run {_quoted(m)} --keepalive=" for m in names]
    found = []
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            if LINUX:
                if is_chat_shell(p.info["name"], p.info["cmdline"]) and p.info["cmdline"][5] in names:
                    found.append(p)
                continue
            if (p.info["name"] or "").lower() != "powershell.exe":
                continue
            line = " ".join(p.info["cmdline"] or [])
            if "$Host.UI.RawUI.WindowTitle" in line and any(r in line for r in runs):
                found.append(p)
        except psutil.Error:
            pass
    return found


def close_ollama_chat(profile):
    """Kill the chat's shell and its `ollama run`. Nothing else under it is touched: `ollama run`
    may have started the Ollama app itself, which must stay up."""
    for shell in ollama_chat_shells(profile):
        procs = [shell]
        try:
            for child in shell.children():
                if child.name().lower() in ("ollama.exe", "ollama") and "run" in child.cmdline():
                    procs.insert(0, child)
        except psutil.Error:
            pass
        _kill(procs)


def close_chat(profile):
    """Close the chat window of a run that is being stopped."""
    if profile.kind == "ollama":
        close_ollama_chat(profile)
    else:
        close_web_chat()
