"""Builds the Windows download with Praetorium.exe, which needs no Python: python tools\\build-exe.py [--uncommitted]

Once, to make the packaging environment (.venv-build, git-ignored; it uses the pywin32 and psutil already installed):

    python -m venv --system-site-packages .venv-build
    .venv-build\\Scripts\\python.exe -m pip install pyinstaller==6.22.3

Makes release\\Praetorium-<version>-windows.zip and a .sha256 file from the last commit. --uncommitted takes the project's files
as they are now instead (what git tracks or would track, never what it ignores), to try a change: not for a release. They are
copied to a work folder and PyInstaller packs them there, so no settings, profile or log can end up in it. In the zip, not in a
folder of their own so that Extract All leads straight to them: Praetorium.exe, _internal\\ (Python and the libraries), tools\\
(the optional sensor setup), licenses\\ and the texts for users. A folder and not one big .exe: that one would unpack itself into
the temp folder at every start (slower, and what virus scanners distrust most).

Every time in it is the commit's (--uncommitted: now) in UTC. Before the zip is written, every file is searched for this PC's
user name, name and folders, also inside the packed archives; settings, logs, developer notes and the like are refused too.
Then the zip is unpacked into a new folder and its Praetorium.exe must pass its self-test there, with no Python on the PATH (a
window opens for some seconds). If anything is wrong no zip is left. It changes nothing in git and sends nothing anywhere.
"""
import getpass
import hashlib
import importlib.metadata
import io
import marshal
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "release")
PYTHON = os.path.join(ROOT, ".venv-build", "Scripts", "python.exe")
# beside Praetorium.exe
BESIDE = ["tools/get-sensors.ps1", "tools/setup-sensors.ps1", "tools/sensor-reader.ps1", "README.md", "LICENSE",
          "THIRD-PARTY-NOTICES.md", "docs/screenshots"]
# never needed by Praetorium, only pulled in "just in case" (without ssl, OpenSSL needn't be shipped: it only talks to 127.0.0.1)
EXCLUDE = ["unittest", "pydoc", "pydoc_data", "test", "pip", "setuptools", "pkg_resources", "PIL", "numpy", "pythonwin", "win32ui",
           "adodbapi", "PyInstaller", "ssl", "_ssl", "_hashlib", "sqlite3", "bz2", "_bz2", "lzma", "_lzma", "_decimal", "pyexpat",
           "multiprocessing", "webview", "clr"]
# whose licence texts go into licenses\ besides Python's own, which covers what comes with Python (Tcl/Tk, Zstandard, libffi, ...)
LIBRARIES = ["pywin32", "psutil", "pyinstaller", "pyinstaller-hooks-contrib"]
UNWANTED = re.compile(r"(?i)(^|/)(HANDOFF\.md|CLAUDE\.md|AGENTS\.md|history\.md|design|data|logs|logs-archive|chat-profile|tests|release|"
                      r"profiles\.json|hub-settings\.json.*|\.git[^/]*|__pycache__|direct_url\.json)(/|$)|\.(log|db|csv|env|pem|key|py|pdb)$")
READ_ME = """PRAETORIUM {version}

START
  1. Extract the whole zip first (right-click it > Extract All).
  2. Double-click Praetorium.exe. You don't need Python or anything else.
     Praetorium.exe needs the "_internal" folder beside it: don't move it out on its own.

  "Windows protected your PC"? Click "More info", then "Run anyway". Windows says this because Praetorium isn't code
  signed. Do it only if you got the zip from https://github.com/Jack-Stack420/praetorium/releases
  If Smart App Control is on, it may block Praetorium with no such choice.

  A desktop icon and "Start with Windows": the gear button (bottom right in the Cockpit layout, top right in Classic),
  then the buttons at the bottom of that page.
  Closing the window keeps Praetorium running beside the clock: right-click its icon there to quit.

TO RUN AI MODELS you also need Ollama (https://ollama.com) or llama.cpp, and a model. Everything else works without them.

TEMPERATURES, FANS, DRIVE HEALTH (optional)
  Hardware tab > "Sensors: off" > "Set up...", then say Yes when Windows asks.

UPDATE     Quit Praetorium, extract the new version (into a new folder or over the old one) and start it. Your settings and
           logs are kept in %LOCALAPPDATA%\\Praetorium. Up to 0.9.0 they were in a "data" folder beside Praetorium.exe:
           it is copied there at the first start, or you are asked. Not asked? Put that folder beside this Praetorium.exe.
UNINSTALL  See README.md (any text editor opens it).
"""


def run(cmd, **kw):
    done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)
    if done.returncode:
        sys.exit((done.stdout + done.stderr)[-4000:] + f"\n{os.path.basename(cmd[0])} failed. Nothing was built.")
    return done.stdout


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, env={**os.environ, "TZ": "UTC"}, capture_output=True, text=True,
                          encoding="utf-8", check=True).stdout


def zip_time(stamp):
    """Seconds since 1970 as a zip holds it: UTC, whole 2 seconds."""
    t = datetime.fromtimestamp(stamp, timezone.utc)
    return (t.year, t.month, t.day, t.hour, t.minute, t.second // 2 * 2)


def sources(src, uncommitted):
    """The project's files in the new folder `src`: the last commit's, or as they are now."""
    if not uncommitted:
        data = subprocess.run(["git", "archive", "--format=zip", "HEAD"], cwd=ROOT, capture_output=True, check=True).stdout
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            z.extractall(src)
        return
    for path in git("ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0"):
        full = os.path.join(ROOT, path)
        if path and os.path.isfile(full):
            os.makedirs(os.path.dirname(os.path.join(src, path)), exist_ok=True)
            shutil.copyfile(full, os.path.join(src, path))


def version_info(version):
    """What Windows shows under Properties > Details."""
    numbers = tuple(int(n) for n in version.split(".")) + (0,)
    texts = {"CompanyName": "The Praetorium authors", "FileDescription": "Praetorium", "FileVersion": version,
             "InternalName": "Praetorium", "LegalCopyright": "The Praetorium authors, MIT License",
             "OriginalFilename": "Praetorium.exe", "ProductName": "Praetorium", "ProductVersion": version}
    strings = ", ".join(f"StringStruct({k!r}, {v!r})" for k, v in texts.items())
    return (f"VSVersionInfo(ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}), kids=["
            f"StringFileInfo([StringTable('040904B0', [{strings}])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])")


def licences(folder):
    """The licence texts of everything packed in, from the installed packages themselves."""
    os.makedirs(folder)
    shutil.copyfile(os.path.join(sys.base_prefix, "LICENSE.txt"), os.path.join(folder, "Python.txt"))
    paths = [p for p in run([PYTHON, "-c", "import sys; print('\\n'.join(sys.path[1:]))"]).splitlines() if p]
    for name in LIBRARIES:
        dist = next(iter(importlib.metadata.distributions(name=name, path=paths)), None)
        files = [f for f in (dist.files if dist else None) or [] if re.search(r"(?i)^(licen[cs]e|copying|notice)", f.name)
                 and (".dist-info" in f.parts[0] or name == "pywin32")]
        if not files:
            sys.exit(f"{name} isn't installed or comes without a licence text. Nothing was built.")
        text = "\n\n".join(f"---- {f.name}\n\n" + f.locate().read_text(encoding="utf-8", errors="replace") for f in files)
        with open(os.path.join(folder, f"{name}.txt"), "w", encoding="utf-8", newline="\r\n") as f:
            f.write(f"{name} {dist.version}\n\n{text}")


def make(work, stamp, uncommitted):
    """Packs the project in the empty folder `work`; returns (the finished folder, version)."""
    src = os.path.join(work, "src")
    sources(src, uncommitted)
    with open(os.path.join(src, "hub", "__init__.py"), encoding="utf-8") as f:
        version = re.search(r'^VERSION = "(\d+\.\d+\.\d+)"', f.read(), re.M)[1]
    run([PYTHON, "-B", "-c", "from hub import icon; icon.ensure_icons()"], cwd=src)  # drawn by our own code; not in git
    info = os.path.join(work, "version.txt")
    with open(info, "w", encoding="utf-8") as f:
        f.write(version_info(version))
    cmd = [PYTHON, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN", "--onedir", "--windowed", "--noupx",
           "--name", "Praetorium", "--icon", os.path.join(src, "assets", "praetorium.ico"), "--version-file", info,
           "--distpath", os.path.join(work, "dist"), "--workpath", os.path.join(work, "build"), "--specpath", work,
           "--collect-submodules", "hub", "--add-data", f"{os.path.join(src, 'assets')}{os.pathsep}assets"]
    for name in ("win32com.shell.shell", "win32com.shell.shellcon", "win32com.propsys.propsys", "win32com.propsys.pscon",
                 "win32com.server.exception", "win32com.server.policy", "win32timezone"):
        cmd += ["--hidden-import", name]
    for name in EXCLUDE:
        cmd += ["--exclude-module", name]
    run(cmd + [os.path.join(src, "hub.py")], cwd=src, env={**os.environ, "TZ": "UTC", "SOURCE_DATE_EPOCH": str(stamp),
                                                           "PYTHONHASHSEED": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    out = os.path.join(work, "dist", "Praetorium")
    for path in BESIDE:
        a, b = os.path.join(src, *path.split("/")), os.path.join(out, *path.split("/"))
        os.makedirs(os.path.dirname(b), exist_ok=True)
        (shutil.copytree if os.path.isdir(a) else shutil.copyfile)(a, b)
    with open(os.path.join(out, "READ ME FIRST.txt"), "w", encoding="utf-8", newline="\r\n") as f:
        f.write(READ_ME.format(version=version))
    licences(os.path.join(out, "licenses"))
    return out, version


def files_in(folder):
    """{path with /: full path} of every file under `folder`."""
    found = {}
    for where, _, names in os.walk(folder):
        for name in names:
            full = os.path.join(where, name)
            found[os.path.relpath(full, folder).replace("\\", "/")] = full
    return found


def contents(name, data):
    """(name, bytes) of a file and of everything in it if it is a zip."""
    yield name, data
    if data[:4] == b"PK\x03\x04":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for e in z.infolist():
                yield f"{name}:{e.filename}", z.read(e)


def packed(exe):
    """The same for the archives in Praetorium.exe, read by PyInstaller's own reader in the packaging environment."""
    code = ("import marshal, os, sys\n"
            "from PyInstaller.archive.readers import CArchiveReader\n"
            "a = CArchiveReader(sys.argv[1])\n"
            "out = []\n"
            "for name in a.toc:\n"
            "    if name.endswith('.pyz'):\n"
            "        z = a.open_embedded_archive(name)\n"
            "        out += [(name + ':' + n, z.extract(n, raw=True) or b'') for n in z.toc]\n"
            "    else:\n"
            "        out.append((name, a.extract(name)))\n"
            "marshal.dump(out, open(sys.argv[2], 'wb'))\n")
    with tempfile.TemporaryDirectory() as tmp:
        result = os.path.join(tmp, "packed")
        run([PYTHON, "-c", code, exe, result])
        with open(result, "rb") as f:
            return [(f"Praetorium.exe:{n}", bytes(d)) for n, d in marshal.load(f)]


def private_words(*more):
    """What must not be in the download: this PC's user name and name, and the folders it was built from."""
    home = os.path.expanduser("~")
    words = {home, getpass.getuser(), os.path.basename(home), socket.gethostname(), os.environ.get("COMPUTERNAME", ""), ROOT,
             tempfile.gettempdir(), os.path.realpath(tempfile.gettempdir()),
             os.path.dirname(ROOT) if len(os.path.dirname(ROOT)) > 3 else "", *more}
    words |= {w.replace("\\", "/") for w in words} | {w.replace("\\", "\\\\") for w in words}
    return {w for w in words if w}


def private_pattern(words):
    parts = [re.escape(w.encode(enc)) for w in sorted(words) for enc in ("utf-8", "utf-16-le")]
    return re.compile(rb"(?i)(?<![0-9a-z_])(?:" + b"|".join(parts) + rb")(?![0-9a-z_])")


def check(folder, words):
    """(what is wrong with the finished folder, as texts that don't repeat the private word; how many parts were looked at)."""
    files, items = files_in(folder), []
    wrong = [f"{name} doesn't belong in the download" for name in files if UNWANTED.search(name)]
    for name, full in files.items():
        with open(full, "rb") as f:
            items += contents(name, f.read())
    items += packed(files["Praetorium.exe"])
    pattern = private_pattern(words)
    wrong += [f"{name} holds a name or folder of this PC" for name, data in items if pattern.search(data)]
    return wrong, len(items)


def write_zip(folder, path, when):
    """The folder's files as a zip: sorted, every time `when`, nothing beside the files."""
    with zipfile.ZipFile(path, "w") as z:
        for rel, full in sorted(files_in(folder).items()):
            entry = zipfile.ZipInfo(rel, when)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            with open(full, "rb") as f:
                z.writestr(entry, f.read())
    with zipfile.ZipFile(path) as z:
        wrong = [e.filename for e in z.infolist() if e.date_time != when or e.extra or e.comment]
    if wrong:
        os.remove(path)
        sys.exit(f"Times or details that don't belong in the zip: {', '.join(wrong[:5])}. The zip was deleted.")


def selftest(path, folder):
    """Runs the zipped program's self-test from the new folder `folder`, without Python on the PATH; returns (passed, what it said)."""
    with zipfile.ZipFile(path) as z:
        z.extractall(folder)
    system = os.environ["SystemRoot"]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV", "TCL", "TK_"))}
    # its data goes to a temporary folder in a self-test; this one makes sure it can't come near this PC's
    env["LOCALAPPDATA"] = os.path.join(folder, "localappdata")
    os.makedirs(env["LOCALAPPDATA"])
    env["PATH"] = f"{system}\\System32;{system};{system}\\System32\\WindowsPowerShell\\v1.0"
    done = subprocess.run([os.path.join(folder, "Praetorium.exe"), "--selftest"], env=env, cwd=folder, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120)
    return done.returncode == 0 and "SELFTEST PASS" in done.stdout, (done.stdout + done.stderr).strip()


def main(argv):
    uncommitted = "--uncommitted" in argv
    if not os.path.isfile(PYTHON):
        sys.exit("No packaging environment (.venv-build): see the top of tools\\build-exe.py. Nothing was built.")
    if not uncommitted and git("status", "--porcelain").strip():
        sys.exit("Uncommitted changes: commit first, so the download matches a commit, or try them with --uncommitted. "
                 "Nothing was built.")
    began = time.time()
    stamp = int(began) if uncommitted else int(git("log", "-1", "--format=%ct", "HEAD"))
    os.makedirs(OUT, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="praetorium-build-", ignore_cleanup_errors=True) as work:
        folder, version = make(work, stamp, uncommitted)
        wrong, looked = check(folder, private_words(work, sys.base_prefix))
        if wrong:
            sys.exit("\n".join(wrong[:20]) + f"\n{len(wrong)} problem(s). Nothing was built.")
        size = sum(os.path.getsize(f) for f in files_in(folder).values())
        path = os.path.join(OUT, f"Praetorium-{version}-windows.zip")
        for old in (path, path + ".sha256"):
            if os.path.exists(old):
                os.remove(old)
        write_zip(folder, path, zip_time(stamp))
        passed, said = selftest(path, os.path.join(work, "fresh"))
        if not passed:
            os.remove(path)
            sys.exit(f"{said}\nThe packed Praetorium.exe failed its self-test. The zip was deleted.")
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    with open(path + ".sha256", "w", encoding="ascii", newline="\n") as f:
        f.write(f"{digest}  {os.path.basename(path)}\n")
    what = "UNCOMMITTED files (not for a release)" if uncommitted else "commit " + git("rev-parse", "--short", "HEAD").strip()
    print(f"Built {os.path.relpath(path, ROOT)} from {what} in {time.time() - began:.0f} s: "
          f"{os.path.getsize(path) / 2 ** 20:.1f} MB, unpacked {size / 2 ** 20:.1f} MB; {looked} files and packed parts checked, "
          f"nothing personal; self-test passed. SHA256 {digest}")


if __name__ == "__main__":
    main(sys.argv[1:])
