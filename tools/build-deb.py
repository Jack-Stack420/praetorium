"""Builds the Linux download, one .deb for Ubuntu 24.04 or newer: python3 tools/build-deb.py [--uncommitted]

Makes release/Praetorium-<version>-linux.deb and a .sha256 file from the last commit. --uncommitted takes the project's files as
they are now instead, to try a change: not for a release. It needs only dpkg-deb, and a screen (DISPLAY) for the self-test.

In it: /usr/lib/praetorium (the program), /usr/bin/praetorium, the menu entry and the icons. Python and the few libraries are
Ubuntu's own packages: named under Depends, so Ubuntu's installer fetches what is missing, and kept up to date by Ubuntu.
Nothing in it writes to its own folder; settings and logs are in ~/.local/share/praetorium and no part of this file ever
touches them.

Every time in it is the commit's (--uncommitted: now) in UTC, and the same commit gives the same file. Every file is searched
for this PC's user name, name and folders. Then the .deb is unpacked (not installed) into a new read-only folder and must pass
its self-test there, with a home folder and a D-Bus of its own. If anything is wrong no .deb is left. Nothing is installed.
"""
import gzip
import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "release")
sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location("build_exe", os.path.join(ROOT, "tools", "build-exe.py"))
exe = importlib.util.module_from_spec(_spec)  # for what both downloads share: the sources, the search for private words
_spec.loader.exec_module(exe)

ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)
CONTROL = """Package: praetorium
Version: {version}
Architecture: all
Maintainer: The Praetorium authors <347958100+Jack-Stack420@users.noreply.github.com>
Installed-Size: {size}
Depends: python3 (>= 3.12), python3-tk, python3-psutil, python3-zstandard, python3-gi, gir1.2-glib-2.0, libx11-6, libxfixes3,
 x11-xserver-utils, xdg-utils, procps, fonts-dejavu-core, fonts-noto-core
Recommends: fonts-ubuntu, gnome-shell-extension-appindicator | gnome-shell-extension-appindicators, udisks2
Section: utils
Priority: optional
Homepage: https://github.com/Jack-Stack420/praetorium
Description: Runs local AI models and watches the PC while they run
 Starts and stops llama.cpp and Ollama models with one click, shows where the
 memory goes, logs every request, follows Claude Code and Codex usage, and
 watches temperatures, fans and drives. Everything stays on this PC.
"""
LAUNCHER = """#!/bin/sh
# Ubuntu's own Python, whatever other one is on the PATH
exec /usr/bin/python3 -sE "$(dirname "$(dirname "$(readlink -f "$0")")")/lib/praetorium/hub.py" "$@"
"""
MENU = """[Desktop Entry]
Type=Application
Name=Praetorium
Comment=Local AI models and this computer's hardware
Exec=praetorium
TryExec=praetorium
Icon=praetorium
Terminal=false
Categories=System;Monitor;
Keywords=AI;LLM;Ollama;llama.cpp;GPU;memory;temperature;
StartupWMClass=Praetorium
"""
# py3compile: compiled once here, as nobody can write to the program's folder later
POSTINST = """#!/bin/sh
set -e
if [ "$1" = configure ] && command -v py3compile >/dev/null; then
    py3compile -q /usr/lib/praetorium || true
fi
"""
# An update leaves an open Praetorium alone. A removal closes it, and takes the login file and the key of whoever is signed in.
PRERM = r"""#!/bin/sh
set -e
if [ "$1" = remove ]; then
    pkill -TERM -f '^/usr/bin/python3 -sE /usr/lib/praetorium/hub\.py' || true
    for run in /run/user/*; do
        id=${run##*/}
        [ -S "$run/bus" ] && [ "$id" != 0 ] || continue
        entry=$(getent passwd "$id") || continue
        name=$(echo "$entry" | cut -d: -f1)
        home=$(echo "$entry" | cut -d: -f6)
        timeout 10 runuser -u "$name" -- env HOME="$home" XDG_RUNTIME_DIR="$run" DBUS_SESSION_BUS_ADDRESS="unix:path=$run/bus" \
            /usr/bin/praetorium --forget >/dev/null 2>&1 || true
    done
fi
find /usr/lib/praetorium -type d -name __pycache__ -prune -exec rm -rf {} + || true
"""
COPYRIGHT = """Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: Praetorium
Source: https://github.com/Jack-Stack420/praetorium

Files: *
Copyright: The Praetorium authors
License: Expat
"""


def put(folder, path, text, mode=0o644):
    full = os.path.join(folder, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as f:
        f.write(text if isinstance(text, bytes) else text.encode())
    os.chmod(full, mode)


def draw_icons(src):
    """{size: PNG}, drawn by our own code."""
    code = "import sys; from hub import icon; sys.stdout.buffer.write(icon._png(icon._pixels(int(sys.argv[1]), False)))"
    drawing = {s: subprocess.Popen([sys.executable, "-B", "-c", code, str(s)], cwd=src, stdout=subprocess.PIPE) for s in ICON_SIZES}
    pictures = {s: p.communicate()[0] for s, p in drawing.items()}
    if any(p.returncode for p in drawing.values()):
        sys.exit("The icons couldn't be drawn. Nothing was built.")
    return pictures


def make(work, stamp, uncommitted):
    """The package's files in work/deb; returns (that folder, Praetorium's version, the package's)."""
    src, deb = os.path.join(work, "src"), os.path.join(work, "deb")
    exe.sources(src, uncommitted)
    with open(os.path.join(src, "hub", "__init__.py"), encoding="utf-8") as f:
        version = re.search(r'^VERSION = "(\d+\.\d+\.\d+)"', f.read(), re.M)[1]
    # the time after it makes every later build of the same version an update
    full = f"{version}-{datetime.fromtimestamp(stamp, timezone.utc):%Y%m%d.%H%M%S}"
    for path in exe.files_in(src):
        if path == "hub.py" or re.fullmatch(r"hub/([\w-]+/)*[\w-]+\.py", path):
            with open(os.path.join(src, path), "rb") as f:
                put(deb, f"usr/lib/praetorium/{path}", f.read())
    put(deb, "usr/bin/praetorium", LAUNCHER, 0o755)
    put(deb, "usr/share/applications/praetorium.desktop", MENU)
    for size, png in draw_icons(src).items():
        put(deb, f"usr/share/icons/hicolor/{size}x{size}/apps/praetorium.png", png)
    with open(os.path.join(src, "LICENSE"), encoding="utf-8") as f:
        licence = "".join(f" {line.strip() or '.'}\n" for line in f.read().strip().splitlines())
    put(deb, "usr/share/doc/praetorium/copyright", COPYRIGHT + licence)
    changes = (f"praetorium ({full}) stable; urgency=medium\n\n  * See https://github.com/Jack-Stack420/praetorium/releases\n\n"
               f" -- The Praetorium authors <347958100+Jack-Stack420@users.noreply.github.com>  "
               f"{datetime.fromtimestamp(stamp, timezone.utc):%a, %d %b %Y %H:%M:%S} +0000\n")
    put(deb, "usr/share/doc/praetorium/changelog.Debian.gz", gzip.compress(changes.encode(), 9, mtime=stamp))
    size = sum(os.path.getsize(f) for f in exe.files_in(deb).values())
    put(deb, "DEBIAN/control", CONTROL.format(version=full, size=size // 1024 + 1))
    put(deb, "DEBIAN/postinst", POSTINST, 0o755)
    put(deb, "DEBIAN/prerm", PRERM, 0o755)
    for where, folders, names in os.walk(deb, topdown=False):
        os.chmod(where, 0o755)
        for name in [*names, "."]:
            os.utime(os.path.join(where, name), (stamp, stamp))
    return deb, version, full


def check(deb, words):
    pattern, wrong = exe.private_pattern(words), []
    for name, full in exe.files_in(deb).items():
        with open(full, "rb") as f:
            if pattern.search(f.read()):
                wrong.append(f"{name} holds a name or folder of this PC")
    return wrong


def own_place(folder):
    """Environment for a Praetorium that can't come near the real home folder, desktop settings or D-Bus."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "XDG_", "DBUS_")) and k != "WAYLAND_DISPLAY"}
    env.update(HOME=folder, GSETTINGS_BACKEND="memory", GIO_USE_VFS="local")
    for key, name in (("XDG_DATA_HOME", "data"), ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"), ("XDG_RUNTIME_DIR", "run")):
        env[key] = os.path.join(folder, name)
        os.makedirs(env[key], mode=0o700)
    return env


def selftest(path, folder):
    """Unpacks the .deb and runs its self-test there; returns (passed, what it said)."""
    root, home = os.path.join(folder, "root"), os.path.join(folder, "home")
    os.makedirs(root)
    exe.run(["dpkg-deb", "-x", path, root])
    before = sorted(exe.files_in(root))
    subprocess.run(["chmod", "-R", "a-w", root], check=True)  # as it is for a user once installed
    try:
        done = subprocess.run(["dbus-run-session", "--", os.path.join(root, "usr/bin/praetorium"), "--selftest"], env=own_place(home),
                              cwd=folder, capture_output=True, text=True, errors="replace", timeout=120)
        same = before == sorted(exe.files_in(root))
    finally:
        subprocess.run(["chmod", "-R", "u+w", root], check=True)
    said = (done.stdout + done.stderr).strip()
    return done.returncode == 0 and "SELFTEST PASS" in done.stdout and same, said if same else said + "\nIt wrote to its own folder."


def main(argv):
    uncommitted = "--uncommitted" in argv
    if not uncommitted and exe.git("status", "--porcelain").strip():
        sys.exit("Uncommitted changes: commit first, or try them with --uncommitted. Nothing was built.")
    if not os.environ.get("DISPLAY"):
        sys.exit("No screen (DISPLAY) for the self-test. Nothing was built.")
    os.umask(0o022)
    stamp = int(time.time()) if uncommitted else int(exe.git("log", "-1", "--format=%ct", "HEAD"))
    os.makedirs(OUT, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="praetorium-build-") as work:
        deb, version, full = make(work, stamp, uncommitted)
        wrong = check(deb, exe.private_words(work) - {tempfile.gettempdir()})  # /tmp is no name of this PC's
        if wrong:
            sys.exit("\n".join(wrong[:20]) + "\nNothing was built.")
        path = os.path.join(OUT, f"Praetorium-{version}-linux.deb")
        for old in (path, path + ".sha256"):
            if os.path.exists(old):
                os.remove(old)
        exe.run(["dpkg-deb", "--root-owner-group", "-Zxz", "--build", deb, path], env={**os.environ, "SOURCE_DATE_EPOCH": str(stamp)})
        try:
            passed, said = selftest(path, os.path.join(work, "fresh"))
        except (SystemExit, OSError, subprocess.SubprocessError) as e:
            passed, said = False, str(e)
        if not passed:
            os.remove(path)
            sys.exit(f"{said}\nThe unpacked program failed its self-test. The .deb was deleted.")
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    with open(path + ".sha256", "w", encoding="ascii") as f:
        f.write(f"{digest}  {os.path.basename(path)}\n")
    what = "UNCOMMITTED files (not for a release)" if uncommitted else "commit " + exe.git("rev-parse", "--short", "HEAD").strip()
    print(f"Built {os.path.relpath(path, ROOT)} ({full}) from {what}: {os.path.getsize(path) / 1024:.0f} KB; nothing personal; "
          f"self-test passed. SHA256 {digest}")


if __name__ == "__main__":
    main(sys.argv[1:])
