# Praetorium

A small desktop app for Windows and Ubuntu Linux, for running local AI models and keeping an eye on the PC while they run. It starts and stops
llama.cpp and Ollama models with one click, shows where your VRAM and RAM go, logs every request, follows your Claude Code
and Codex usage, and watches temperatures, fans and drives. Everything stays on your PC.

## Install
On Ubuntu: [Install on Linux](#install-on-linux). On Windows:
1. Download **`Praetorium-0.12.0-windows.zip`** from the
   **[Releases page](https://github.com/Jack-Stack420/praetorium/releases/latest)**.
2. Right-click the zip > **Extract All** > **Extract**.
3. In the folder that opens, double-click **`Praetorium.exe`**. Done: no Python, no installer.

**Windows says "Windows protected your PC"?** Click **More info**, then **Run anyway**. Windows shows this because Praetorium
isn't code signed; do this only with the zip from the Releases page above.

**To run AI models** you also need [Ollama](https://ollama.com) (the easier one) or
[llama.cpp](https://github.com/ggml-org/llama.cpp) (`winget install llama.cpp` in PowerShell), and a model. Without them
Praetorium opens normally and everything else works. It never downloads a model by itself.

**Temperatures, fans and drive health** are optional: on the **Hardware** tab click **Sensors: off**, then **Set up…**, and
say Yes when Windows asks. [What that does](#optional-temperatures-fans-and-drive-health).

![The Models tab: live VRAM and RAM on the left, launch profiles on the right](docs/screenshots/models.png)

## What it does
- **Models**: every model it finds on the PC (Ollama, the Hugging Face and llama.cpp caches, usual `.gguf` folders)
  becomes a launch profile; one you add while the window is open is listed within about half a minute. Start, Stop and
  Open chat; one model at a time. A live memory monitor shows VRAM, shared GPU
  memory and RAM, what the VRAM is used for (weights, context, working buffers), and warns when a model spills out of VRAM.
  Each run's peak memory and speed are saved with its profile.
- **Library**: the models on disk with their sizes and which profiles use them. Delete sends cached files to the Recycle
  Bin (never deletes for good) and asks Ollama to remove its own models.
- **Hardware**: processor, memory, graphics, drives, network, motherboard and a specs page, with charts. GPU readings are
  read only: NVIDIA and AMD, on both systems (AMD on Windows is new and not yet tried on a real card: [testers welcome](#amd-testers-welcome)). Parts Praetorium can't read,
  or that the PC doesn't have, aren't shown. On Windows, temperatures, fans and drive health need the optional sensor setup (below).
- **Traffic**: one row per model request: tokens, speed, time, result, and which program sent it.
- **Agents**: Claude Code and Codex sessions, runs and token counts, read from their own log files (metadata only, never
  prompt or reply text), with alerts for long or failed runs and Codex plan limits.
- **History**: one day, 7 or 30 days added up from the logs.
- **Tray and mini panel**: lives in the notification area with CPU and GPU temperature icons; a small always-on-top panel
  (Ctrl+Alt+M) shows the key numbers.
- **Looks**: five layouts and twenty colors, seven of them light. Pick one with the gear button, on the **Look** card.
- **Alerts**: GPU, CPU, RAM, drive and board heat, a stopped fan, drive health, and the agent alerts above, as popups or
  Windows notifications.

![The Hardware tab's Overview: processor, memory, graphics, drives and network with mini charts](docs/screenshots/hardware.png)

![The Traffic tab: one row per model request with tokens, speed, time and result](docs/screenshots/traffic.png)

*The screenshots show made-up demo data.*

## Install on Linux
For Ubuntu 24.04 or newer with its normal (GNOME) desktop.
1. Get **`Praetorium-0.12.0-linux.deb`** from the [Releases page](https://github.com/Jack-Stack420/praetorium/releases/latest).
2. Double-click the file, then click **Install** in the window that opens and type your password. Ubuntu may warn that the file isn't
   from its own store, and it fetches the few standard packages Praetorium needs, so be online.
3. Press the **Super** (Windows) key, type **Praetorium** and open it. Right-click its icon there to pin it to the dock.

App Center shows no icon and "License: unknown" for every `.deb` opened this way; Praetorium's licence is MIT.

If double-clicking opens something else: right-click the file > **Open With** > **App Center**. Or in a terminal, in the file's folder:
`sudo apt install ./Praetorium-0.12.0-linux.deb`

- **Closing the window** hides it to the icon in the top bar; **Quit** is in that icon's menu.
- **Start at login** and **Mini panel key Ctrl+Alt+M** are buttons at the bottom of the gear button's page, both off at first. If a copy
  started from the source had switched them on, open the installed Praetorium once: they start that one from then on. If the
  other copy is still open, it asks whether to close it.
- **Models**: install [Ollama](https://ollama.com), or put llama.cpp's `llama-server` in `~/.local/bin`. Traffic shows Ollama's requests only
  if your account may read the system journal (the first account on Ubuntu may).
- **Temperatures, fans and drive health** need no setup.
- **Updating**: quit Praetorium, then open the new `.deb` the same way. Settings and history stay.
- **Uninstalling**: `sudo apt remove praetorium` in a terminal. It closes Praetorium and takes away the menu entry, the start at login
  and the key (for another user who isn't signed in, the key stays in GNOME Settings > Keyboard and does nothing). Your settings and
  history stay in `~/.local/share/praetorium`; delete that folder if you want them gone too.

**Doesn't work on Linux yet**
- The processor's own power use (Linux shows it to administrators only).
- The link speed of a Wi-Fi connection.
- Intel graphics: named on the Specs page, but no readings. NVIDIA (with its driver) and AMD graphics have them.
- The mini panel's key on desktops other than GNOME.

Tried on one laptop with AMD graphics inside its processor. **NVIDIA on Linux hasn't been tried on a real Linux desktop yet**, nor has a
separate AMD card. If you have one, please [say how it went](https://github.com/Jack-Stack420/praetorium/issues).

## Good to know
On Windows (for Linux see above):
- **Where to keep it**: move the whole extracted folder anywhere you own, for example to `C:\Apps\Praetorium`. Keep `_internal`
  beside `Praetorium.exe`.
- **Desktop icon and Start with Windows**: the gear button (bottom right in the Cockpit layout, top right in Classic), then the
  buttons at the bottom of that page. If you move the
  folder later, press them again.
- **Quitting**: closing the window hides it to the tray (beside the clock); quit from the tray icon's menu.
- **Updating**: quit Praetorium, extract the new version and start it. Your settings and history are kept apart from the program,
  so there is nothing to copy. Extracting over the old folder (say yes to replacing the files) keeps your desktop icon right;
  with a new folder, press the **Desktop shortcut** and **Start with Windows** buttons again and delete the old folder.
- **Updating from 0.9.0**, which kept them in a `data` folder beside `Praetorium.exe`: the first start of the new version copies
  that folder to the new place and checks the copy. If you extracted into a new folder, it looks for the old one (what your desktop
  icon opens, the folders next to the new one, `%LOCALAPPDATA%\Programs\Praetorium`) and asks first. Not found? Quit, put a copy of
  your old `data` folder beside the new `Praetorium.exe` and start it: it asks whether to use that one. The old folder is never
  changed or deleted; once you see your history in the new version you can delete it.
- **Smart App Control** (Windows 11), if it is on, may block programs that aren't code signed, with no "Run anyway". Then run
  Praetorium from the source (below).
- **Checking the download**: `Get-FileHash .\Praetorium-0.12.0-windows.zip` in PowerShell shows the SHA256, which should match
  the release page.
- **Uninstalling**: turn **Start with Windows** off, quit, and delete the program's folder, the desktop icon, and
  `%LOCALAPPDATA%\Praetorium` (your settings and history: keep it if you may come back; paste that into Explorer's address bar to
  get there). If you set up the sensors, first remove the reader (see below).

## Needs
Windows:
- Windows 11 (built and tested there; Windows 10 may work but is untested).
- To run models: Ollama and/or llama.cpp (`llama-server` on the PATH).
- For GPU readings: an NVIDIA or AMD graphics card, or AMD graphics inside the processor, with its maker's normal driver. Nothing
  else to install. Intel graphics are named on the Specs page, without readings.
- **AMD on Windows is new and not yet tried on a real card**: it was tested with made-up readings only. What a card doesn't tell is
  left out. [How to help](#amd-testers-welcome).
- With more than one, Praetorium shows one: a card before graphics inside the processor, then the one with the most memory. The
  others are named on the Specs page.
- For "Open chat" on llama.cpp models: Google Chrome (otherwise your default browser is used).

## AMD testers welcome
AMD graphics on Windows were built without an AMD card at hand, so a report helps a lot, also a short "it all works". Praetorium only
reads from the card and never changes a setting.
1. Open **Hardware > Graphics** and compare it with Task Manager (**Performance > GPU**) or AMD's own app: the name, load, temperature, fan,
   power, clocks and memory. Small differences are normal. Does something show 0 or a wild number, or is it missing?
2. In PowerShell, in Praetorium's folder, run `.\Praetorium.exe --graphics | Out-Host`. It prints what the driver and Windows answer, without
   serial numbers or program names.
3. [Open an issue](https://github.com/Jack-Stack420/praetorium/issues) (it is public and needs a free GitHub account) with your card, your
   Windows version, what was right or wrong, and what step 2 printed. A screenshot of the Graphics page helps too.

## Optional: temperatures, fans and drive health
Only on Windows; on Linux they need no setup.

Windows doesn't expose these without a driver. On the **Hardware** tab, click **Sensors: off**, then **Set up…** and **Yes**. A
window shows each step, and Windows asks for permission once or twice (your account must be an administrator). It
1. installs, only if missing and from their makers with Windows' own `winget`, the
   [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) library and the
   [PawnIO](https://pawnio.eu/) driver (Praetorium includes neither);
2. copies that library and Praetorium's small reader to `C:\Program Files\Praetorium-Sensors` and makes a scheduled task that
   runs it with admin rights, only while the switch is on. Praetorium itself never runs as administrator.

The reader only reads: it never changes fan speeds, clocks or power limits and opens no network port.

After updating LibreHardwareMonitor or PawnIO, run it again in PowerShell, from Praetorium's folder:
```
powershell -ExecutionPolicy Bypass -File tools\get-sensors.ps1
```
To remove the reader, in an **administrator** PowerShell (LibreHardwareMonitor and PawnIO stay; `winget uninstall` removes them):
```
powershell -ExecutionPolicy Bypass -File tools\setup-sensors.ps1 -Remove
```

## Run from the source, with Python
You don't need this if you use `Praetorium.exe`. It takes Python 3.14 or newer (with Tkinter, which the python.org installer
includes) and two packages:
```
python -m pip install psutil pywin32
```
Then
```
python hub.py
```
or double-click `Start Praetorium.bat` (no console window).

On Ubuntu: `sudo apt install python3-tk python3-psutil python3-zstandard python3-gi`, then `python3 hub.py`.

| Command | What it does |
| --- | --- |
| `python hub.py --tray` | start hidden in the notification area |
| `python hub.py --shortcut` | make a desktop shortcut (and replace an existing one in your Startup folder with one that starts in the tray) |
| `python hub.py --selftest` | open the window and close it after about a second |
| `python hub.py --graphics` | Windows: print what the graphics driver and Windows tell about the graphics, and end |

`Praetorium.exe` takes the same words; in PowerShell, `.\Praetorium.exe --selftest | Out-Host` shows what it prints.

## Where it keeps things
In `%LOCALAPPDATA%\Praetorium`, the same place for every version of `Praetorium.exe`, or next to `hub.py` when run from the source
(on Linux always `~/.local/share/praetorium`):
`hub-settings.json` (alert limits and switches), `profiles.json` (your profile settings, made when you
first save one) and `logs\` (one CSV a day per kind of reading, request and agent logs, llama-server logs). While a model
runs, the logs get every reading, one a second; otherwise one every 10 seconds, plus every new high of the day. That is about 6 MB
for a day without a model, sensors on, and some 2.5 MB for each hour with one (up to 0.9.0: about 60 MB a day). Charts and alerts always
use every reading. Old daily logs are cleaned up only after you allow it once: gear button > **Clean up old logs…** says how many files would
go and how much space that frees, and asks first. After a yes, Praetorium keeps the last 14 days by itself (`log_keep_days` in
`hub-settings.json`; `log_cleanup_ok` set to `false` there stops it). The History tab keeps its summary of every day. To see the list
of files: `.\Praetorium.exe --cleanup | Out-Host` in PowerShell (from the source: `python -m hub.cleanup`). None of it leaves your PC;
the only network traffic is to the model servers on 127.0.0.1.

## Safety
- Hardware access is read only (NVML Get calls; for AMD, the driver's files on Linux and its library's Get calls on Windows; Windows'
  own graphics queries; no fan, RGB, clock or power control).
- One model at a time; programs it didn't start are never stopped or killed.
- Deleting a model asks first, with Cancel as the default, and cached files only go to the Recycle Bin.

## Tests
Every test uses fake servers, fake readings and temporary folders; none loads a model.
```
python tests\test_amdwin.py
python tests\test_detect.py
python tests\test_everyday.py
python tests\test_history.py
python tests\test_library.py
python tests\test_logs.py
python tests\test_looks.py
python tests\test_mini.py
python tests\test_olddata.py
python tests\test_package.py
python tests\test_specs.py
python tests\test_traffic.py
```
`python tests\golden.py OUT.txt [--against OLD.txt]` records (and compares) everything the window shows, copies and logs,
from fake data.

`python tools\build-exe.py` builds the Windows download with `Praetorium.exe` (PyInstaller) from the last commit; the top of that
file says how to set it up once. `python3 tools/build-deb.py` builds the `.deb` on Ubuntu, with nothing to set up.

Only on Linux: `python3 tests/test_linux.py` and `python3 tests/test_linuxdesk.py`; on both: `test_machine.py`.

## Licence
MIT, see `LICENSE`. What is packed into the Windows download, and the programs Praetorium works with, are listed in `THIRD-PARTY-NOTICES.md`.
