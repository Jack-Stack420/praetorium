# Third-party notices

Praetorium itself is under the MIT License (`LICENSE`). Its source holds no code, fonts, images or binaries from others: the
icons are drawn by its own code (`hub\icon.py`), and the window uses Windows' own fonts (Segoe UI, Segoe MDL2 Assets).

## Shipped in the Windows download only
The download with `Praetorium.exe` has these packed in, unchanged, so nobody has to install them. The full licence texts are
in its `licenses` folder.

| Program | Used for | Licence | Licence file |
| --- | --- | --- | --- |
| Python 3.15, with parts it comes with: Tcl/Tk (and its LibTomMath, public domain), Zstandard, libffi, zlib, Microsoft's Visual C++ runtime | runs Praetorium; the window | PSF License; the others under their own licences | `Python.txt` |
| psutil | processes, CPU, memory, network | BSD-3-Clause | `psutil.txt` |
| pywin32 | Windows calls: performance counters, WMI, tray, shortcuts | PSF-2.0 | `pywin32.txt` |
| PyInstaller's starter program and start-up code | `Praetorium.exe` itself | GPL-2.0 with an exception that allows shipping it with any program; Apache-2.0 for the start-up code | `pyinstaller.txt`, `pyinstaller-hooks-contrib.txt` |

The Linux download (`.deb`) has nothing from others in it: Python, Tkinter, psutil, python-zstandard and PyGObject are Ubuntu's own
packages, which Ubuntu installs with it, under their own licences.

Everything below is not shipped: you install it yourself, from its makers and under their own licences, if you want the part of
Praetorium that uses it.

## Python packages (needed only to run from the source)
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
| AMD driver (`atiadlxx.dll`) | GPU readings on Windows, read only | AMD's driver licence | comes with the AMD driver |
| Google Chrome | the "Open chat" window (else your default browser) | Google's terms | https://www.google.com/chrome/ |
| LibreHardwareMonitor library (`LibreHardwareMonitorLib.dll` and the DLLs that come with it: HidSharp, BlackSharp.Core, RAMSPDToolkit-NDD, DiskInfoToolkit, System.*) | CPU, board, memory and drive temperatures, fans, drive health | MPL-2.0 (the library); its bundled DLLs under their own licences (Apache-2.0, MIT and others) | https://github.com/LibreHardwareMonitor/LibreHardwareMonitor |
| PawnIO driver | the driver LibreHardwareMonitor reads the chips through | its own terms | https://pawnio.eu/ |

The optional sensor setup (the "Set up…" button, `tools\get-sensors.ps1`) has Windows' `winget` install LibreHardwareMonitor and
PawnIO from their makers if they are missing, then copies the LibreHardwareMonitor DLLs, on your own PC, from there to
`%ProgramFiles%\Praetorium-Sensors` (`tools\setup-sensors.ps1`). Nothing from them is in this repository or in the download;
PawnIO in particular is freeware under its maker's own terms and is not ours to pass on.

Praetorium also reads, never writes, the log files that Claude Code and Codex keep on your PC (metadata only).
