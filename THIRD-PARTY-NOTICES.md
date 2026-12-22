# Third-party notices

Praetorium itself is under the MIT License (`LICENSE`). It ships no code, fonts, images or binaries from others: the
icons are drawn by its own code (`hub\icon.py`), and the window uses Windows' own fonts (Segoe UI, Segoe MDL2 Assets).
Everything below is something you install yourself, from its makers and under their own licences, if you want the part
of Praetorium that uses it.

## Python packages (needed)
| Package | Used for | Licence | Where to get it |
| --- | --- | --- | --- |
| psutil | processes, CPU, memory, network | BSD-3-Clause | https://pypi.org/project/psutil/ |
| pywin32 | Windows calls: performance counters, WMI, tray, shortcuts | PSF-2.0 | https://pypi.org/project/pywin32/ |

Python's own standard library (Tkinter, `compression.zstd`, ...) comes with Python under the PSF License.

## Programs Praetorium works with (optional, not shipped)
| Program | Used for | Licence | Where to get it |
| --- | --- | --- | --- |
| llama.cpp (`llama-server`) | running GGUF models | MIT | https://github.com/ggml-org/llama.cpp |
| Ollama | running Ollama models | MIT | https://ollama.com |
| NVIDIA driver (`nvml.dll`) | GPU readings, read only | NVIDIA's driver licence | comes with the NVIDIA driver |
| Google Chrome | the "Open chat" window (else your default browser) | Google's terms | https://www.google.com/chrome/ |
| LibreHardwareMonitor library (`LibreHardwareMonitorLib.dll` and the DLLs that come with it: HidSharp, BlackSharp.Core, RAMSPDToolkit-NDD, DiskInfoToolkit, System.*) | CPU, board, memory and drive temperatures, fans, drive health | MPL-2.0 (the library); its bundled DLLs under their own licences (Apache-2.0, MIT and others) | https://github.com/LibreHardwareMonitor/LibreHardwareMonitor |
| PawnIO driver | the driver LibreHardwareMonitor reads the chips through | its own terms | https://pawnio.eu/ |

The optional sensor setup (`tools\setup-sensors.ps1`, run once as administrator) only copies the LibreHardwareMonitor
DLLs, on your own PC, from where you installed them to `%ProgramFiles%\Praetorium-Sensors`. Nothing from them is in
this repository.

Praetorium also reads, never writes, the log files that Claude Code and Codex keep on your PC (metadata only).
