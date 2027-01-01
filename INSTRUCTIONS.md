# Instructions

Thermal Analysis for PCBs is experimental. Use its results to compare designs and to find hot spots, and measure your real board before you rely on a number.

- [1. What you need](#1-what-you-need)
- [2. Download](#2-download)
- [3. Install](#3-install)
- [4. Try the sample](#4-try-the-sample)
- [5. Your own board](#5-your-own-board)
- [6. Update or remove](#6-update-or-remove)
- [7. If something goes wrong](#7-if-something-goes-wrong)

## 1. What you need

| | |
|---|---|
| Computer | 64-bit Windows 11, about 5 GB of free disk space. 16 GB of memory is a good start; large models need more |
| [Node.js](https://nodejs.org) | Version 22 or newer. Builds the interface |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | Installs Python 3.12 and the packages. You do not need your own Python |
| Internet | For the installation only. Afterwards the program works offline |
| NVIDIA graphics card | Optional. It speeds up large models |

`install.bat` offers to install Node.js and uv if they are missing, so you can go straight to the download. To install them yourself, open PowerShell and run:

```powershell
winget install -e --id astral-sh.uv --source winget
winget install -e --id OpenJS.NodeJS.LTS --source winget
```

## 2. Download

**As a zip:** [download the program](https://github.com/srikanthramisetti/tap-pcb/archive/refs/heads/main.zip). Right-click the file, choose **Properties**, tick **Unblock** if the box is there, and press **OK**. Then right-click it again, choose **Extract All**, and extract it to a folder with a short path, such as `C:\tap-pcb`. Do not start `install.bat` from inside the zip.

**With Git:**

```powershell
git clone https://github.com/srikanthramisetti/tap-pcb.git
cd tap-pcb
```

## 3. Install

Choose one of these.

### With a double-click

1. Open the folder until you see `install.bat`, and double-click it.
2. If Windows shows a blue box, "Windows protected your PC", click **More info**, then **Run anyway**. Windows shows it for downloaded files that it does not know. To see what the file does first, open it in Notepad.
3. If it asks to install uv or Node.js, press **Y**. Windows may ask for permission, and the first time it may ask you to accept the terms of its app installer.
4. Wait. It downloads about 4 GB, builds the interface and runs the self-test. It is done when it says **Installed**.

### With Claude Code

[Claude Code](https://claude.com/claude-code) reads the `CLAUDE.md` file in this folder by itself. Start it in the folder:

```powershell
claude
```

Then ask, for example:

- *Install this, run the self-test and open the program.*
- *The self-test failed. Find out why.*
- *Update this to the latest version and check that it still works.*

Claude Code asks before it runs commands, unless you have changed that setting. It automates the installation, the tests and work on the code. It does not enter your board: that is done in the program's window.

### By hand

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
cd ui; npm ci; npm run build; cd ..
.venv\Scripts\python.exe shell\main.py --selftest
```

### The self-test

- **The first 17 lines check the physics** against known answers. All of them must say PASS. The comparison of graphics card and processor says SKIP on a computer without an NVIDIA card.
- **Lines that start with "responsiveness" check speed.** A FAIL there means that the computer was busy or slow. Close other programs and run the test again.

## 4. Try the sample

1. Run **`run.bat`**.
2. Under **PCB only**, press **Try the sample**.
3. Open **Simulate** and press **Simulate**. It takes about half a minute.
4. Look at **Results**: the temperature map, the heat flow in each copper layer, and the maximum safe load.

## 5. Your own board

Have these ready:

| You need | Where it comes from |
|---|---|
| The board with its parts, as STEP | KiCad: *File > Export > STEP*. Altium: *File > Export > STEP 3D* |
| Gerber files of **every** copper layer, and the board outline | KiCad: *File > Fabrication Outputs > Gerbers*. Altium: *File > Fabrication Outputs* |
| Drill files (Excellon) | The same menus |
| The stack-up: copper thickness, distance between layers, **plating in the holes** | Your board fabricator. Gerber files do not hold these values |
| The parts list (CSV or XLSX) and datasheets (PDF) | Recommended |
| The largest current of each output, and the hottest air around the board | Your design |

Then, in **PCB only**:

1. **PCB model:** drop the STEP file.
2. **Fab data:** drop the Gerber and drill files, and enter the stack-up. Show a copper layer over the board, check that the pads lie under the parts, and confirm.
3. **BOM & datasheets:** drop the parts list and the PDFs. Check each suggested value against the PDF. The reader can pick the wrong column.
4. **Load:** enter the supply, the largest current of each output and the air temperature.
5. **Simulate**, then read the **Warnings** first and the temperatures after.
6. **Report:** save the project or export a PDF.

To put the board into a rocket or an enclosure, press **Add the rocket structure**. The [user guide](docs/USER_GUIDE.md) explains every step of both modes.

**No heat map?** That is on purpose. A file or a stack-up value is missing, and the page says which one.

## 6. Update or remove

**Update:** download the new version into a new folder, or run `git pull`. Then run `install.bat` again.

**Remove:** delete the program folder. Your settings, parts library and automatic backup are in `%APPDATA%\PCBThermalSim`. Delete that folder too if you do not want to keep them.

## 7. If something goes wrong

| What you see | What to do |
|---|---|
| "uv is missing" or "Node.js is missing" | Run `install.bat` again and press **Y**, or install it yourself (section 1) |
| "Unpack the zip first" | You started `install.bat` inside the zip. Right-click the zip, choose **Extract All**, and use the new folder |
| "Smart App Control blocked a file", or there is no **Run anyway** | See [Smart App Control](README.md#smart-app-control). A work or school computer may not allow the program at all |
| The download stops or fails | Run `install.bat` again. It continues with what is already there |
| An error about a path that is too long | Move the folder to a short path such as `C:\tap-pcb` |
| The window does not open | See [The program does not open](README.md#the-program-does-not-open). Also look in `%APPDATA%\PCBThermalSim\app.log`. Check that the Microsoft Edge WebView2 Runtime is installed; Windows 11 normally includes it |
| The 3D view is slow | See "If the 3D view is slow" in the [user guide](docs/USER_GUIDE.md) |
| "Not enough memory" | Choose the lighter setting that the program offers, or close other programs |
| A temperature looks impossible | Read the warnings in Results. The cause is usually an efficiency or a current that was entered wrongly |

Still stuck? [Open an issue](https://github.com/srikanthramisetti/tap-pcb/issues) with the message you saw and the last lines of `app.log`. The log can contain your file and folder names, so read it before you post it. Do not attach designs that you may not share.
