# Praetorium

A small Windows desktop app for running local AI models and keeping an eye on the PC while they run. It starts and stops
llama.cpp and Ollama models with one click, shows where your VRAM and RAM go, logs every request, follows your Claude Code
and Codex usage, and watches temperatures, fans and drives. Everything stays on your PC.

![The Models tab: launch profiles on the left, live VRAM and RAM on the right](docs/screenshots/models.png)

## What it does
- **Models**: every model it finds on the PC (Ollama, the Hugging Face and llama.cpp caches, usual `.gguf` folders)
  becomes a launch profile. Start, Stop and Open chat; one model at a time. A live memory monitor shows VRAM, shared GPU
  memory and RAM, what the VRAM is used for (weights, context, working buffers), and warns when a model spills out of VRAM.
  Each run's peak memory and speed are saved with its profile.
- **Library**: the models on disk with their sizes and which profiles use them. Delete sends cached files to the Recycle
  Bin (never deletes for good) and asks Ollama to remove its own models.
- **Hardware**: processor, memory, graphics, drives, network, motherboard and a specs page, with charts. GPU readings come
  from NVIDIA's NVML, read only. Temperatures, fans and drive health need the optional sensor setup (below).
- **Traffic**: one row per model request: tokens, speed, time, result, and which program sent it.
- **Agents**: Claude Code and Codex sessions, runs and token counts, read from their own log files (metadata only, never
  prompt or reply text), with alerts for long or failed runs and Codex plan limits.
- **History**: one day, 7 or 30 days added up from the logs.
- **Tray and mini panel**: lives in the notification area with CPU and GPU temperature icons; a small always-on-top panel
  (Ctrl+Alt+M) shows the key numbers.
- **Alerts**: GPU, CPU, RAM, drive and board heat, a stopped fan, drive health, and the agent alerts above, as popups or
  Windows notifications.

![The Hardware tab's Overview: processor, memory, graphics, drives and network with mini charts](docs/screenshots/hardware.png)

![The Traffic tab: one row per model request with tokens, speed, time and result](docs/screenshots/traffic.png)

*The screenshots show made-up demo data.*

## Needs
- Windows 11 (built and tested there; Windows 10 may work but is untested).
- Python 3.14 or newer (with Tkinter, which the python.org installer includes), plus two packages:
  `python -m pip install psutil pywin32`
- To run models: [llama.cpp](https://github.com/ggml-org/llama.cpp) (`llama-server` on the PATH) and/or
  [Ollama](https://ollama.com). Praetorium never downloads a model.
- For GPU readings: an NVIDIA card and driver.
- For "Open chat" on llama.cpp models: Google Chrome (otherwise your default browser is used).

## Run it
```
python hub.py
```
or double-click `Start Praetorium.bat` (no console window).

| Command | What it does |
| --- | --- |
| `python hub.py --tray` | start hidden in the notification area |
| `python hub.py --shortcut` | make a desktop shortcut (and replace an existing one in your Startup folder with one that starts in the tray) |
| `python hub.py --selftest` | open the window and close it after about a second |

Closing the window hides it to the tray; quit from the tray icon's menu.

## Optional: temperatures, fans and drive health
Windows doesn't expose these without a driver. Praetorium can use the
[LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) library through a small read-only
reader that runs as a scheduled task:
1. Install the [PawnIO](https://pawnio.eu/) driver and LibreHardwareMonitor
   (`winget install LibreHardwareMonitor.LibreHardwareMonitor`).
2. In an **administrator** PowerShell, from Praetorium's folder:
   `powershell -ExecutionPolicy Bypass -File tools\setup-sensors.ps1`
3. Turn on the **Sensors** switch on the Hardware tab.

The reader only reads: it never changes fan speeds, clocks or power limits and opens no network port. Run the setup again
after updating LibreHardwareMonitor or PawnIO; `-Remove` takes it away again.

## Where it keeps things
Next to `hub.py`: `hub-settings.json` (alert limits and switches), `profiles.json` (your profile settings, made when you
first save one) and `logs\` (one CSV a day per kind of reading, request and agent logs, llama-server logs). Old daily logs
are cleaned up only after you allow it once (`python -m hub.cleanup` shows what would go). None of it leaves your PC;
the only network traffic is to the model servers on 127.0.0.1.

## Safety
- Hardware access is read only (NVML Get calls only; no fan, RGB, clock or power control).
- One model at a time; programs it didn't start are never stopped or killed.
- Deleting a model asks first, with Cancel as the default, and cached files only go to the Recycle Bin.

## Tests
Every test uses fake servers, fake readings and temporary folders; none loads a model.
```
python tests\test_detect.py
python tests\test_everyday.py
python tests\test_history.py
python tests\test_library.py
python tests\test_mini.py
python tests\test_specs.py
```
`python tests\golden.py OUT.txt [--against OLD.txt]` records (and compares) everything the window shows, copies and logs,
from fake data.

`llm_monitor.py` (with `Start LLM Monitor.bat`) is the older stand-alone memory monitor in a browser window; `--demo`
shows it with made-up data.

## Licence
MIT, see `LICENSE`. Third-party programs and libraries Praetorium works with are listed in `THIRD-PARTY-NOTICES.md`.
