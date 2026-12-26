"""Talks to the local Ollama service: load a model, list loaded models, unload one.

Rules: the Hub only ever runs `ollama stop <model>` to unload. It never kills the
Ollama service or the tray app.
"""
import http.client
import json
import os
import re
import shutil
import socket
import subprocess

from .system import LINUX, say

HOST, PORT = "127.0.0.1", 11434
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# a number of seconds (or -1 = forever), or a duration like 24h, 90m, 1h30m
KEEP_ALIVE_RE = re.compile(r"^(-?\d+|(\d+(\.\d+)?(ms|h|m|s))+)$")


def exe(env=None):
    path = (env or os.environ).get("PATH", "")
    found = shutil.which("ollama", path=path)
    if found:
        return found
    fallback = "/usr/local/bin/ollama" if LINUX else os.path.expandvars(r"%LocalAppData%\Programs\Ollama\ollama.exe")
    return fallback if os.path.exists(fallback) else None


def norm(name):
    """Canonical model name, so 'llama3' and 'llama3:latest' compare equal."""
    n = name.strip().lower()
    return n if ":" in n.rsplit("/", 1)[-1] else n + ":latest"


def _get(path, timeout=3):
    conn = http.client.HTTPConnection(HOST, PORT, timeout=timeout)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        data = resp.read()
        if resp.status != 200:
            raise RuntimeError(f"Ollama answered {resp.status} for {path}")
        return json.loads(data or b"{}")
    finally:
        conn.close()


def is_up():
    try:
        _get("/api/version")
        return True
    except Exception:
        return False


def loaded_models():
    """Names of models currently loaded in memory, or None if the service can't be reached."""
    try:
        return [m.get("name") or m.get("model") or "" for m in _get("/api/ps").get("models", [])]
    except Exception:
        return None


def running(model):
    """The /api/ps entry of a loaded model (context_length, size, size_vram, ...), or None."""
    try:
        for m in _get("/api/ps").get("models", []):
            if norm(m.get("name") or m.get("model") or "") == norm(model):
                return m
    except Exception:
        pass
    return None


def cpu_percent(entry):
    """How much of a loaded model (its /api/ps entry) is not on the GPU."""
    size, on_gpu = entry.get("size") or 0, entry.get("size_vram") or 0
    return (size - on_gpu) * 100 / size if size > on_gpu else 0


def model_file(model):
    """The weights file name (sha256-...) behind a model, as Ollama's log shows it, or None."""
    try:
        modelfile = json.loads(_send("POST", "/api/show", {"model": model}, timeout=10)).get("modelfile", "")
    except Exception:
        return None
    m = re.search(r"^FROM\s+.*?(sha256-[0-9a-f]{64})", modelfile, re.M)  # the first FROM is the model
    return m[1] if m else None


def is_loaded(model):
    loaded = loaded_models()
    return loaded is not None and norm(model) in {norm(n) for n in loaded if n}


def derived_name(profile):
    return f"hub-{profile.id}"


def needs_derived(profile):
    return bool(profile.system_prompt.strip()) or profile.num_ctx is not None


def run_model(profile):
    """The model Start, Open chat and adopt use. `ollama run` can't take a system prompt or num_ctx,
    so those are built into a derived model; every way of chatting then shares one loaded copy."""
    return derived_name(profile) if needs_derived(profile) else profile.model


def _send(method, path, body, timeout=120):
    conn = http.client.HTTPConnection(HOST, PORT, timeout=timeout)
    try:
        conn.request(method, path, json.dumps(body), {"Content-Type": "application/json"})
        resp = conn.getresponse()
        data = resp.read()
        if resp.status != 200:
            raise RuntimeError(_error_text(resp.status, data))
        return data
    finally:
        conn.close()


def _error_text(status, data):
    try:
        msg = json.loads(data).get("error", "")
    except Exception:
        msg = data.decode("utf-8", "replace")[:300]
    return msg or f"Ollama answered {status}"


def installed_models():
    return {norm(m.get("name") or m.get("model") or "") for m in _get("/api/tags").get("models", [])}


def delete(model):
    """Ask Ollama to delete a model (its /api/delete). Only the Library tab does this to a base model,
    after its checks (removal.py)."""
    _send("DELETE", "/api/delete", {"model": model})


def remove_derived(profile):
    """Delete this profile's derived model, if there is one. Never touches the base model."""
    name = derived_name(profile)
    if norm(name) in installed_models():
        _send("DELETE", "/api/delete", {"model": name})


def sync_derived(profile):
    """(Re)create the derived model from the profile's current settings, or remove it if the
    profile no longer needs one. Raises on failure. Never downloads anything."""
    if not needs_derived(profile):
        remove_derived(profile)
        return
    if norm(profile.model) not in installed_models():
        raise RuntimeError(f"The model {profile.model} is not installed in Ollama.")
    body = {"model": derived_name(profile), "from": profile.model, "stream": False}
    if profile.system_prompt.strip():
        body["system"] = profile.system_prompt.strip()
    # num_gpu goes in too: `ollama run` would otherwise ask for different options and reload
    params = {k: v for k, v in (("num_ctx", profile.num_ctx), ("num_gpu", profile.num_gpu)) if v is not None}
    if params:
        body["parameters"] = params
    reply = json.loads(_send("POST", "/api/create", body) or b"{}")  # same as `ollama create`
    if reply.get("error"):
        raise RuntimeError(reply["error"])


def keep_alive_value(text):
    """Value for the API: whole numbers are seconds (ints), anything else is a duration string."""
    text = (text or "24h").strip()
    return int(text) if re.fullmatch(r"-?\d+", text) else text


def load(profile, hold):
    """Load the model into memory and keep it there (blocks until loaded).
    `hold(conn)` receives the HTTP connection so another thread can abort the load."""
    model = run_model(profile)
    body = {"model": model, "prompt": "", "stream": False,
            "keep_alive": keep_alive_value(profile.keep_alive)}
    if model == profile.model and profile.num_gpu is not None:  # a derived model carries its own
        body["options"] = {"num_gpu": profile.num_gpu}
    conn = http.client.HTTPConnection(HOST, PORT, timeout=1800)
    hold(conn)
    try:
        conn.request("POST", "/api/generate", json.dumps(body), {"Content-Type": "application/json"})
        resp = conn.getresponse()
        data = resp.read()
        if resp.status != 200:
            raise RuntimeError(_error_text(resp.status, data))
    finally:
        conn.close()


def abort(conn):
    """Drop an in-flight load request; Ollama cancels the load when the client disconnects."""
    try:
        if conn.sock:
            conn.sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        conn.close()
    except Exception:
        pass


def stop(model, env=None):
    """`ollama stop <model>`. Returns an error text, or "" on success."""
    path = exe(env)
    if not path:
        return say("ollama.exe was not found.", "The ollama program was not found.")
    try:
        r = subprocess.run([path, "stop", model], capture_output=True, text=True, timeout=30,
                           creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return "`ollama stop` did not finish within 30 s."
    return "" if r.returncode == 0 else (r.stderr or r.stdout or f"exit code {r.returncode}").strip()
