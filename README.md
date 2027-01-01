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
2. Right-click the downloaded file and choose **Properties**. If there is an **Unblock** box at the bottom, tick it and press **OK**. This tells Windows that you trust this download.
3. Right-click the file again, choose **Extract All**, and extract it to `C:\tap-pcb`.
4. Open the new folder until you see `install.bat`, and double-click **`install.bat`**.
   - If Windows shows a blue box, "Windows protected your PC", click **More info**, then **Run anyway**. Windows shows it for downloaded files that it does not know.
   - If it asks to install **uv** or **Node.js**, press **Y**. These are two free tools that the program needs.
   - It then downloads about 4 GB, so it can take a while. Wait until it says **Installed**.
5. Double-click **`run.bat`** to open the program, and press **Try the sample**.

Something went wrong? See [Problems with the installation](#problems-with-the-installation).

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

## Problems with the installation

| What you see | What to do |
|---|---|
| **"Windows protected your PC"** | Click **More info**, then **Run anyway** |
| **"Smart App Control blocked a file that may be unsafe"** | See [Smart App Control](#smart-app-control) below |
| **"Unpack the zip first"** | You started `install.bat` inside the zip. Right-click the zip, choose **Extract All**, and use the new folder |
| **"uv is missing"** or **"Node.js is missing"** | Run `install.bat` again and press **Y** |
| **The download stops** | Run `install.bat` again. It continues with what is already there |
| **"A check did not pass"** | Read the lines above it. If only a "responsiveness" line says FAIL, the computer was busy: close other programs and run `install.bat` again. If anything else failed, the program may not work: please report it |
| **It says "Installed", but nothing opens with `run.bat`** | See [The program does not open](#the-program-does-not-open) below |

### Smart App Control

Smart App Control is a strict Windows 11 check. It blocks script files that come from the internet, whatever is in them, and it has no **Run anyway** button. If you downloaded the zip from this page and trust it:

1. Press **Okay**, and delete the folder that you extracted. Keep the zip.
2. Right-click the zip and choose **Properties**.
3. At the bottom, tick **Unblock** and press **OK**.
4. Choose **Extract All** again, and start `install.bat` in the new folder.

**The program may still not run on such a computer.** Many of the files it needs have no digital signature, and Smart App Control can block those too. There is no fix for that yet. Please do not turn Smart App Control off just for this program: it protects your whole computer, and you may not be able to turn it on again without resetting Windows.

### The program does not open

`run.bat` opens a black window first. Wait a minute, and keep that window open: closing it closes the program. If the program cannot start, the black window shows the reason.

If you downloaded the program before 3 January 2027, `run.bat` may do nothing at all. Download it again, or start the program like this:

1. Open the folder that contains `run.bat`.
2. Click the address bar at the top of the folder window, type `cmd` and press Enter.
3. Paste this line and press Enter:
   ```
   .venv\Scripts\python.exe shell\main.py
   ```

What the message means:

- **It mentions an "Application Control policy", or Windows shows a Smart App Control message:** see [Smart App Control](#smart-app-control).
- **It mentions `webview`, `pythonnet` or `clr`:** only the window fails, and you can use your browser instead. Open `cmd` in the folder as above, paste the line below, open the `http://127.0.0.1:...` address that it shows, and keep the black window open while you work.
  ```
  .venv\Scripts\python.exe shell\main.py --serve
  ```
- **Anything else:** [open an issue](https://github.com/srikanthramisetti/tap-pcb/issues) with a screenshot of the message. Issues are public, and the message can show your Windows user name, so cover it first.

More problems and answers are in the [instructions](INSTRUCTIONS.md#7-if-something-goes-wrong).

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
