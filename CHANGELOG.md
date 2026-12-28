# Changelog

One entry per version, newest first. The [Releases page](https://github.com/Jack-Stack420/praetorium/releases) has the downloads,
the dates and the full notes.

## 0.12.0
- **AMD graphics on Windows**: load, temperature, fan, power, clocks and memory, as far as the card tells them, for cards and for graphics
  inside the processor. New and tested with made-up readings only, not yet on a real card.
- `Praetorium.exe --graphics` prints what the graphics driver and Windows answer, for reports about wrong readings.
- With several graphics chips one is shown, a card before graphics inside the processor, then the one with the most memory. The others are
  named on Specs.
- Readings a chip never gives are left out of every page instead of showing as failed.
- Fixed: the weights of a model split over several cards are added up; only the last card's were counted.

## 0.11.0
- Praetorium for Ubuntu Linux, as one `.deb` file, with AMD and NVIDIA graphics.
- It looks at the hardware at every start and shows only what the PC has and Praetorium can read.

## 0.10.0
- Five layouts and twenty colors.
- Fixed: the cut-off date on History, wrapped text that could keep the window rearranging itself, table columns with larger text.

## 0.9.1
- Settings and history in one fixed place, `%LOCALAPPDATA%\Praetorium`.
- Logs about a tenth of their size, and four bugs fixed.

## 0.9.0
- First Windows download with `Praetorium.exe`: no Python needed.
