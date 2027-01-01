# Thermal Analysis for PCBs

**Find out how hot your circuit board gets, and how much current it can safely deliver, before you build it.**

![Status: experimental](https://img.shields.io/badge/status-experimental-orange) ![Platform: Windows 11](https://img.shields.io/badge/platform-Windows%2011-blue) ![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-green)

![Temperature map of the sample board](docs/screenshots/temperatures.png)

> [!WARNING]
> **This is experimental software. Do not rely on it for a safety decision.**
> It has not been checked against a board that we measured ourselves. Against eight measurements published by others, the calculated temperature rise was between 1 % too high and 24 % too low. Against one datasheet's test board, one package came out 38 % too low. It reads too cool more often than too hot, and its solder life figures are unverified. Measure your board before you trust a result. The [physics audit](docs/PHYSICS_AUDIT.md) has the details.

## What it does

- **Uses your real copper.** Heat flow is calculated through the traces, pours, planes, gaps and vias in your Gerber and drill files, not through an average.
- **Shows where the heat is and where it goes**, layer by layer, with the junction temperature of each part.
- **Finds the safe load:** how much current each output can deliver before the first part gets too hot.
- **Looks at the board inside a rocket or enclosure:** flight heating, power cycles, solder joint wear, vibration, and battery voltage sag.
- **Reads your files:** STEP, Gerber, Excellon drill, pick-and-place, IPC-D-356 netlist, BOM (CSV or XLSX) and datasheet PDFs.
- **Does not guess.** If copper layers, drill files or stack-up values are missing, it shows no temperatures and says what is missing.
- **Writes a PDF report** with every input, where it came from, and the limits of the result.

| Heat flow through the copper | Maximum safe load |
|---|---|
| ![Heat flow arrows in the top copper](docs/screenshots/heat-flow.png) | ![Maximum safe load of each output](docs/screenshots/safe-load.png) |

*All pictures show the made-up sample board.*

## Install

You need 64-bit Windows 11, an internet connection and about 5 GB of free disk space. You do not need to know programming, and you do not need Claude Code.

1. **[Download the program (zip)](https://github.com/srikanthramisetti/tap-pcb/archive/refs/heads/main.zip)**.
2. Right-click the downloaded file, choose **Extract All**, and extract it to `C:\tap-pcb`.
3. Open the new folder until you see `install.bat`, and double-click **`install.bat`**.
   - If Windows shows a blue box, "Windows protected your PC", click **More info**, then **Run anyway**. Windows shows it for downloaded files that it does not know.
   - If it asks to install **uv** or **Node.js**, press **Y**. These are two free tools that the program needs.
   - It then downloads about 4 GB, so it can take a while. Wait until it says **Installed**.
4. Double-click **`run.bat`** to open the program, and press **Try the sample**.

<details>
<summary>Install the two tools yourself instead</summary>

Open PowerShell, run these two commands, and then start `install.bat`:

```powershell
winget install -e --id astral-sh.uv --source winget
winget install -e --id OpenJS.NodeJS.LTS --source winget
```

</details>

There is no ready-made `.exe` yet. The [instructions](INSTRUCTIONS.md) explain every step, your first board, updates and common problems.

### Let Claude Code do it

If you use [Claude Code](https://claude.com/claude-code), it can do the installation for you. This repository includes a [CLAUDE.md](CLAUDE.md) file that Claude Code reads by itself. Open the folder, start `claude`, and ask:

> Install this, run the self-test and open the program.

It can also run the tests, explain an error, update the program, or help you change the code. You still enter your board in the program's window: there is no command for running a simulation yet.

## Documents

| Document | What is in it |
|---|---|
| [Instructions](INSTRUCTIONS.md) | Install, first run, your own board, updates, problems |
| [User guide](docs/USER_GUIDE.md) | Every step and setting |
| [Physics audit](docs/PHYSICS_AUDIT.md) | Each equation, its source, its test, and what is unverified |
| [Changelog](CHANGELOG.md) | What changed in each version |

## For developers

| Folder | Holds |
|---|---|
| `core/` | physics, with no interface or server code |
| `server/` | local service on 127.0.0.1, with a new access token at each start |
| `ui/` | React and three.js interface |
| `shell/` | desktop window and command line |
| `data/` | material, solder and air constants, each with its source |
| `tests/`, `tools/` | tests and measuring scripts |

```powershell
.venv\Scripts\python.exe -m pytest                     # all tests; browser tests use Microsoft Edge
.venv\Scripts\python.exe shell\main.py --selftest      # the built-in checks only
.\build_exe.bat                                        # builds dist\pcbsim\pcbsim.exe
```

Tests that need real board files in `samples/user/` are skipped when the files are not there.

## Help wanted

The most useful thing you can send is **a board with measured temperatures**. Please [open an issue](https://github.com/srikanthramisetti/tap-pcb/issues) with the measurement, the load and the air temperature. Issues are public, so do not attach a design that you may not share.

## License

[GPL-3.0-or-later](LICENSE). No warranty. The mesher, [Gmsh](https://gmsh.info), is under the GPL, and the other packages keep their own licenses.

Built with the help of Claude Code.
