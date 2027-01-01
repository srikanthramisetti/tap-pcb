# User guide: Thermal Analysis for PCBs

Not installed yet? See [INSTRUCTIONS.md](../INSTRUCTIONS.md).

## Start screen: choose a mode (new in version 3)

The program opens with two choices. Each card says which files you need, what comes out and how long a run takes. Below them are **Open project**, the last autosave and your recent projects. **Home** in the top bar brings you back here; if a project is open, the program asks whether to save it before it is replaced.

| | PCB only | PCB in structure |
|---|---|---|
| Question | How hot does my board get, and how much load can it take? | How does my board perform inside my rocket? |
| Steps | PCB model, Fab data, BOM & datasheets, Load, Simulate, Results, Report | Fab data, PCB model, Structure, BOM & datasheets, Placement, Power, Simulate, Results, Report |
| Needs a structure | No | Yes |

**From PCB only to PCB in structure:** press **Add the rocket structure** under the steps. Everything you entered stays. The currents worked out from your loads become the load currents of the parts, and pyro pulses become pyro channels. Projects saved by older versions open in PCB in structure.

Both modes use the same thermal solver.

## The rule for heat maps (new in version 3.1)

Heat maps, heat flow and the safe load are calculated from the real copper in your fabrication files. Nothing is averaged or assumed. You need:

* every copper layer as a Gerber file, inner planes included,
* the board outline,
* the drill files (Excellon), with plated and unplated holes told apart,
* the stack-up from your fabricator: copper thickness of each layer, distance between the layers, plating in the holes,
* a good fit between the copper and the 3D board.

If one of them is missing, no temperature is shown, in the app or in the PDF. The Fab data step says exactly what is missing.

## PCB only: how hot, and how much load?

1. **PCB model.** Drop the STEP file of the board with its parts.
2. **Fab data.** Drop the Gerber and drill files, enter the stack-up and check the fit. See *Step 1. Fab data* below.
3. **BOM & datasheets.** As in the other mode. In this mode regulators also have **Rated output** (from the recommended operating conditions) and **Worst efficiency** (the lowest value of the datasheet curves over your input voltages and loads). You do not enter the current or the input voltage of a part: they follow from the loads.
4. **Load.**
   * **Supply:** lowest and highest voltage, and what the supply can deliver.
   * **Largest load of each output:** press *A row for every rail* and enter the most each rail has to deliver. **Delivered by** names the regulator behind the rail. It is filled in from the name of the rail until you choose another. Add a row for a connector fed straight from the supply. If you do not know a load, the program can offer the regulator's rated current. It is used only when you press the button, and it is called an assumption on the page and in the report. Nothing else is filled in for you.
   * **Pyro pulse:** current, length and the MOSFET it runs through. It never counts as a steady load.
   * **Power path:** which regulator feeds which, and which current runs through each MOSFET, diode and resistor in the line.
   * **Surroundings and limits:** the highest air temperature, orientation, altitude, radiation, and the **margin to Tj max** that every part must keep.
   * **What the result will assume** lists everything the result rests on. The same list is printed in the report.
5. **Simulate.** One analysis, the worst case: every output at its maximum at once, held to what each regulator and the supply can deliver; the highest air temperature; the worst input voltage of each regulator (highest for an LDO or buck, lowest for a boost); the worst efficiency; Rds(on) at the junction temperature it reaches.
6. **Results.** The note at the top names the load case: which currents, which air temperature.
   * **Maximum load** starts with a line such as "Safe load: 54% of what you entered". It gives the highest current of each rail before the first part reaches its derated limit, names the part and suggests what would help. The first table raises all outputs together, by one factor. Below it, each output is raised alone while the others stay at the load you entered. These single figures do not hold for all outputs at the same time. When a regulator or the supply reaches its rating before anything gets too hot, that rating is the answer and is named.
   * **Temperatures** lists every part with its junction temperature, the datasheet maximum, the **limit** and the room to it. The limit is the datasheet maximum minus your margin. The safe load is found against the same limit.
   * **Surface and junction.** The surface is the hottest point you could touch. The junction is the chip inside the part. It is hotter, and the datasheet limit is for the junction.
   * **"Would shut down".** Many regulators switch themselves off at a temperature given in the datasheet. Above it the app says so. The board cannot run at that load, so the calculated temperature is not a state it reaches.
   * **Heat map and heat flow of each layer.** Choose the copper layer under the 3D view. The arrows follow the calculated heat through the copper of that layer.

**Take Tj max from the recommended operating conditions.** Many datasheets also list a higher value under absolute maximum ratings. That is where damage starts, not where a part should work. The datasheet reader offers the operating value first when it finds both.

**The model:** a bare board in still air. No fan, enclosure or neighbouring board. Losses in connectors, cables and traces are left out.

## Structure BOM: materials from a file (new in version 3)

In the Structure step, after the STEP file:

1. **Download template** gives an Excel file with the names of your bodies filled in. Bodies that differ only in an instance number share one row. The second sheet lists the material names the program knows.
2. Fill in **Material**, any of the values, or both, and **Import BOM** (`.xlsx` or `.csv`). A parts list exported from your CAD tool works too. If its headings are not recognised, choose the columns once; they are remembered for files with the same headings.

| Column | Unit in the template | Also read when the heading names it |
|---|---|---|
| Conductivity | W/mK | W/cmK, Btu/(hr·ft·°F) |
| Specific heat | J/kgK | kJ/kgK, J/gK, Btu/(lb·°F) |
| Density | kg/m3 | g/cm3, kg/mm3, lb/in3, lb/ft3 |
| Young's modulus | GPa | MPa, Pa, psi, ksi, Msi |
| Poisson ratio, Emissivity | – | % for emissivity |
| CTE | ppm/K | µm/(m·K), 1/K, ppm/°F |
| Strength | MPa | Pa, GPa, psi, ksi |

* **Values in the file win over the library.** With only a material name, all values come from the library. The name has to be a full library name or a known short form such as `6061-T6`. "Aluminium 6061" does not say which temper, so you are asked.
* **Names** match exactly, then without regard to case and spaces, then without an instance number (`:1`, `_2`), so one row serves every instance. Anything that only looks similar is a suggestion: press **Yes** or **No**.
* **The table** shows what is matched, what needs your answer, which properties are missing and which bodies are not in the file; below it are rows that match no body. Click a row to see the body in the 3D view. Tick several to give them one material.
* **Nothing is guessed.** A body with a missing property gets no material until you name a library material to fill the rest from. A value that is not possible (density 2.7 kg/m3) or has an unknown unit is reported with its row number, and that row is not used. A heading without a unit is not read until you choose the unit.
* **By hand** still works in the table below and wins over the file. *Use the file's* goes back.
* **Sources:** select a body and open *Every value and its source*. The report lists them too.

Strength is kept and listed, but no calculation uses it yet: the airframe is not part of the stress model.

## The steps

The rail on the left holds the steps of the mode. The numbers in the sections below are those of PCB in structure. Each step shows **not started**, **incomplete**, **ready** or **done**; hover over a step to see what is missing. Press **Ctrl+K** to search for any action or setting, and **?** for shortcuts.

In the 3D view, drag with the left button to orbit, drag with the right button to pan, and use the wheel to zoom. Click a body to select it, or to read its temperature once there are results.

## Step 1. Fab data

Drop the Gerber and drill files (or a zip of them) on the step. Add the pick-and-place CSV and an IPC-D-356 netlist the same way; several drops add to each other. The step guesses each file's type and side from its Gerber X2 attributes or name. Correct any row in the table. Switch layers on in the viewer (drag to pan, wheel to zoom).

* **Checks** warn when the drill hits or part positions fall outside the outline, when the job file disagrees with the outline, or when positions look like mils or a mirrored axis.
* **Fab stack-up.** Gerber files do not hold thicknesses, so enter them from your fabricator: copper of each layer, the insulation between the layers, and the plating in the holes. If your files include a Gerber job file (`.gbrjob`), **Use the job file's values** takes over copper and insulation. That file holds what was set in the design tool; compare it with your fabricator's. The plating is never in the files. The table shows where each value came from.
* **Copper alignment to the 3D board.** The app finds how the copper sits on the board from the solder paste under the parts. Choose a layer under **Show this layer over the 3D board** and check that the pads lie under the parts. Swap, mirror or shift the copper if they do not, then press **The copper fits the board**. A board that does not fit is refused.
* **Holes.** If a drill file does not say whether its holes are plated, set it in the layer table.
* IPC-2581 files are detected but not read yet.

## Step 2. PCB model: part types and matching (new in version 2)

Each body is classified from its designator: R, C, L, FB, D, LED, Q, U, J, P, Y, F, SW, TP. A body whose name is not a known designator goes to **Needs review**. The badge next to the material says whether it is a default, from the BOM, or chosen by you; **Reclassify** never overwrites your choice. Search, collapse groups, tick rows (shift-click for a range) and set type, role or material for all of them at once, or use *Apply … to all* for the selected part's type. **Undo** reverses a bulk edit.

The default material of each class is a stand-in listed in `data/part_defaults.json` with its source and what is unverified. *Match to the pick-and-place list* shows designators with no 3D body and bodies not in the list. On boards with more than 150 bodies, passives without power are left out of the mesh unless you tick *Always mesh this body*; the results list them.

## Step 4. BOM and datasheets (new in version 2)

Drop a KiCad, Altium or supplier BOM (`.csv` or `.xlsx`). The header row and columns are found automatically; correct a column if needed and the choice is remembered for BOMs with the same headings. The step compares the BOM, the pick-and-place file and the STEP model and lists what only one of them has. It then lists the datasheets the solver needs (ICs, transistors and LEDs, with the reason), one per part number. Drop all the PDFs at once: each is matched by file name or first pages, values the solver uses are suggested with page and text, and you confirm them. Confirmed values go to the parts library with their source; the PDF is not kept. **The library reaches the parts at once:** whatever you upload, replace, edit or remove changes the parts that use it, and old results are marked as out of date. Values you typed yourself stay. The table **Parts library** at the end of the step lists every stored part, which parts of this project use it, and has **Edit** and **Remove**. If a PDF cannot be read, enter the values by hand with their source.

## 1. Import

Drop STEP files (`.step`, `.stp`) on the window. Body names and positions come from the file, so export the assembly with names that mean something. A `.pcbsim` file dropped here opens a saved project.

## 2. Assign

Give every body a **role** and a **material**. Select a body in the table or in the view. Bodies still missing either one show their name in amber.

* **Boundary** sets how a body's exposed surfaces lose heat. Leave it on *Automatic* unless you know better.
* **Material** adds your own material. The built-in ones show their source, and any value that was not checked against that source.

## 3. Components

Add one entry for each part that gets warm: from the imported component bodies, or as a rectangular footprint on the board.

* Pick the **type** and enter the electrical values. The formula and result appear under the fields. **Override power** replaces the result.
* Give **θJC** and **θJB** if the datasheet has them. With both, the junction temperature uses a two-resistor model. θJA alone is a weak fallback, because it was measured on a test board that is not yours.
* **Read datasheet** (or drag a PDF onto a row) suggests values with page numbers. Check each against the PDF before pressing **Use**. Table layouts vary and the reader can pick the wrong column.
* **Solder joints** sets the package type and joint size. The defaults are typical values, so enter yours if you know them.

## 4. Placement

Move the board assembly or one body with the on-screen handles or by typing offsets. The clearance table flags collisions and near misses.

**Placement sweep** tries every combination of the offsets you list, up to 100, and ranks them by peak temperature, then by joint life. It solves steady state only.

## 5. Connections

Bolts carry much of the heat out of a board. **From standoffs** creates one bolt for each standoff or bolt body. Torque sets the clamp force, which sets the contact conductance. Choose *Thermal pad* to use a pad's conductivity and thickness instead.

## 6. Environment

Enter the flight profile row by row, or paste CSV in the order time, altitude, air, skin, flux, acceleration. **Skin** is the airframe temperature from your aerothermal estimate; the app does not compute it.

Choose a **sealed** or **vented** bay, set the power on and off times for cycling, and set your target life in cycles.

## 7. Power

Enter the battery per cell, the harness, the bulk capacitor, each regulator with its UVLO thresholds, and each pyro channel with its firing time and pulse length. Channels with the same firing time fire together.

**Pyro channels come from the connectors.** Set a connector to **Pyro** in *Connections* and its channel appears here; change the type and the channel goes. Each row shows the connector, peak current, pulse length, firing time and the MOSFET that switches it. The app proposes the MOSFET from the netlist; check it. A summary says what the pyro check will compute. A MOSFET that switches a pyro channel heats for the pulse only: it makes no heat between firings, and the short temperature rise during the pulse is added to its junction.

To get the battery resistance from a datasheet, open **Fit from datasheet discharge curves** and type points from two curves at different currents.

## 8. Simulate

**Choose what to simulate first (new in 2.4).** The cards at the top each show the estimated time, the memory, the number of parts and what you get:

* **Avionics bay only:** the board, its mounting and the airframe within the margin (default 50 mm) along the rocket's axis. The quickest way to board and solder-joint results.
* **Payload section only:** between the two bulkheads nearest the board, as proposed by the app. Change the two planes in the fields or drag them in the 3D view.
* **Whole rocket:** everything. Parts far from the board are meshed twice as coarse.
* **Custom:** two planes as for the payload, and a tick box per airframe part. A ticked part is in whole; an unticked part is left out.

The 3D view shows the parts in scope bright and the rest faint. Every change, including dragging a plane, is undone with Ctrl+Z. Where the scope cuts a part, the cut face is held at the air temperature (ground ambient, in flight the profile). After a whole-rocket run in the same session you can choose its temperatures instead. Results from a reduced scope are labelled as such, in the app and in the report.

**Then choose the analysis.** *Quick check* is steady thermal, structural and solder, and power. *Standard* adds the flight and the power cycles. *Full* adds vibration and shock. Under the presets, each stage can be ticked on its own and shows its own time. The steady state always runs, because every other stage starts from it.

**The estimate.** The panel above **Simulate** gives the time per stage as a range, the memory against what is free now, and "what you will get" and "not included". The first estimate on a new model is rough (the range is wide). After each run the app stores the measured times and the element count of each part, and the next estimate follows them. Over 10 minutes the panel says *Long run* and offers a lighter setting; you may still run it. If the run will not fit in the free memory, the app says so before starting and offers a lighter setting or **Run anyway**.

**While it runs.** Each stage's results appear as soon as that stage finishes, thermal first, labelled "structural still running". **Cancel** keeps the stages that finished. If the run stops for any reason, including running out of memory, the message names the stage, the exit code and the likely cause. The finished stages are kept, and a lighter setting is offered. After the run, **Performance** shows the estimate against the measured time for every stage.

**Repeat runs are faster.** The mesh is kept for the same scope, geometry and mesh size. Changing only power, environment, materials or the analysis skips meshing. A part the mesher failed on once is meshed as a block from the start the next time.

Press **Simulate**. The log at the bottom shows progress, and **Cancel** stops the run. A 4 mm mesh is a reasonable start. Halve it and run again: if the answers move a lot, keep refining. The mesh size applies to the airframe too, so very small values make large models slow. To refine one part, set **Mesh size** on that body in step 2.

**Calibrate with a measurement:** power the real board on the bench, measure one part, and enter the reading. Say whether it is the package top (thermocouple or thermal camera) or the junction (on-chip sensor). The app finds a multiplier for convection or contact that matches it. Apply it only if the factor is plausible.

## 9. Results

Read the **Warnings** tab first. Each one gives the numbers and a fix. A warning that says **check inputs** means the result is not physically believable, for example a junction above 200 °C. Do not use that result, and do not design around it. The likely causes are listed, the most likely first.

* **Hotspots:** junction temperature and margin to the limit, flight and power-cycle plots, and the largest heat flows. The bar under the 3D view picks the case and plays it over time.
* **Solder:** joints ranked from weakest. *N50* is the cycle count at which half of identical joints would have failed. *Survival* is the share still working at your target. The finite-element and analytical strains are shown side by side; a large difference is a reason to look closer.
* **Power:** the lowest input voltage at each regulator, its margin over UVLO, and whether it resets. **Heat balance** shows the heat made and where it leaves. The two must agree within 1 %; if they do not, a warning appears.

The life figure depends strongly on the joint model. *Creep relaxed* is the conservative default and *Elastic* is the optimistic bound. Use the numbers to compare joints and designs, not to promise a service life.

## 10. Report

**Save .pcbsim** keeps geometry, inputs and results in one file. **Export PDF** needs results that match the current inputs, so simulate again after any change. It writes the inputs with their sources, the results, warnings and limits. **Add current 3D view** includes what you see on screen.

## Accuracy

The solver is checked against textbook solutions; run the check from **About**. Those checks show the equations are solved correctly. They do not show that your inputs match the hardware.

**Checking sources does not replace a measurement.** Against eight published measurements on small two-layer boards, the app read the temperature rise between 1 % too high and 24 % too low. Leave more room than that, and put a thermocouple or a thermal camera on the hottest part of your real board. [PHYSICS_AUDIT.md](PHYSICS_AUDIT.md) lists every equation, its source, its test and what is unverified.

Not modelled: air flow (convection comes from correlations), detailed radiation view factors and solder creep over time. The airframe is never part of the structural model, in any scope.

## When something goes wrong

The message says what to change. The full detail is in `%APPDATA%\PCBThermalSim\app.log`.


## Version 2.1 notes

### Parts that need no thermal data
Test points, mounting holes, fiducials, jumpers and footprints named like them are listed under **No thermal data needed** (collapsed) on step 2, and no datasheet is asked for them. Connectors whose pins sit on thin signal copper in the Gerbers join them; connectors on wide or power-named nets stay in the Connector group marked **carries power**: enter their currents in step 6.
To mark other parts yourself, tick them in the table and press **Ignore: no dissipation** (and **Stop ignoring** to undo). The mark is kept with the project and for the same value and footprint in later projects. A part with a power value is never ignored.
A designator that is in the BOM and the pick-and-place file but not in the STEP model is shown as **Information**. It never stops you.

### When a step says "incomplete"
Open the step: the notice at the top says exactly what is missing. Press **Continue anyway** to go on; results then carry the labels for whatever was assumed. Only a real error (no PCB body, a body with no material, a component with no power rule) disables **Simulate**, and the message names it.

### If the 3D view is slow
1. Press **Ctrl+Shift+D**. The panel shows the frame rate, draw calls, the longest freeze and the **GPU** the 3D view is using.
2. If the GPU is an integrated one (Intel, "AMD Radeon(TM) Graphics") or "SwiftShader", the view is not using your NVIDIA card. The app asks for the fast GPU itself, but Windows can override it. Set it by hand: **Settings → System → Display → Graphics**, add `.venv\Scripts\pythonw.exe` from the program folder (or `pcbsim.exe` if you built it), choose **Options → High performance → Save**, and restart the app.
3. The overlay and the warning in the corner of the 3D view show the result.
Frame rate while orbiting is measured by `tools/measure_desktop.py` against the real window; see CHANGELOG.md.

## Version 2.2 notes

### What blocks a step
Every step now starts with **What is blocking this step** (or **Still to do on this step**). Each line says in plain words what is missing and, where one click can fix it, has the button: **Add the 72 parts** fills *Parts that dissipate power*, **Assign power to U6** opens that part. Three kinds of line:
* **Error**: the simulation cannot run until it is fixed. **Continue anyway** still lets you open the next step.
* **Caution**: it runs, but a value is a guess (a part with no power counts as 0 W). It never blocks.
* **Info** (collapsed under "notes"): for your attention only. Parts missing from the STEP model, differences between the BOM and the pick-and-place file, and "no fasteners" are Info.

Step 4 is *done* when every IC, transistor and LED that is not marked "no thermal data" is in *Parts that dissipate power* and has a power value. The list fills itself from the STEP model, the BOM and the parts library when you import them; a part found in the library by its part number arrives with its saved type and values, any other starts at 0 W until you enter its power. You can edit or remove any entry; nothing you changed is overwritten. Placement is *done* when no bodies collide; having no fasteners is only information.

### Power rows, datasheets and the library
* A datasheet gives a part's **properties** (θJC, θJB, Rds(on), Tj max). The **power** it dissipates comes from the load current you enter. For a MOSFET the page shows P = I²·Rds(on) with your numbers and the result while you type.
* Each row of *Parts that dissipate power* has the BOM part number of its designator and is linked to the parts library by it; the last column says exactly what is missing ("type not set", "needs load current", "needs θJC"). Tick several rows to set their type and load current together.
* When a datasheet is read, every value found for a field is listed: pick the right one. Rds(on) offers typical and maximum; the maximum is the default. Values that cannot all be true, such as θJC larger than θJA, show a warning before you save.
* If a part was saved to the library with a wrong value by an older version, drop its datasheet PDF again and save the new values.

### Imports run in the background
Reading a STEP file, meshing, a collision check and reading a datasheet PDF all happen in separate worker processes, and the whole service runs in its own process. A card in the corner shows what is happening, how long it has taken, and **Cancel**. The window keeps responding; if it ever stands still for more than 100 ms the heartbeat writes the time and length to `%APPDATA%\PCBThermalSim\ui-stalls.log`.
Datasheet PDFs are remembered by their content: the second time the same file is dropped, the answer is instant. A 77-page datasheet reads in under a second.

### The airframe in the 3D view
The structure is drawn as an outline, not as stacked transparent surfaces. Clicks still pass through it to the board behind. Select a structure body and it is drawn solid.

## Version 2.3 notes

**"Merging touching faces" and long runs.** Before meshing, the app joins every part to the parts it touches. With STEP parts made of many overlapping solids (ICs and connectors with separate leads and body) this can take minutes. The progress line now always shows the stage and how long it has been on it. If the exact merge takes more than 60 seconds, the run restarts by itself with every component as a plain block; the results then list those parts under "parts were meshed as plain blocks". If the mesher fails on a part, the message names it and the app tries that part as a block (up to four). To keep exact shapes, simplify those parts in the STEP file: one solid per part, leads not overlapping the body.

## Version 2.4 notes

**Pick a scope before a long run.** On a full rocket, *Avionics bay only* with *Quick check* gives junction temperatures, the board temperature map and the solder joint ranking in one to two minutes. *Whole rocket* can take ten minutes or more the first time; the card says *Long run* when the estimate is over ten minutes.

**The first estimate on a new model is rough.** The app cannot see the detail inside a part before meshing it, so the range is wide (half to three times the model). After one run it knows each part's element count and the times on this computer.

**What a reduced scope leaves out.** Airframe outside the planes is not simulated, and the cut faces are held at the air temperature. The structural and solder results never include the airframe, whatever the scope.

**If a run stops.** The message says in which stage, the exit code and the likely cause (for example out of memory), and the stages that finished are kept. Use the lighter setting it offers, or close other programs and run again.

## Version 2.5 notes

**Results change in this version.** The physics was compared with published sources, and what did not agree was corrected. Run your projects again; do not compare new numbers with old ones. The list of corrections and their sources is in `PHYSICS_AUDIT.md`, and **About** shows the status of every model.

**Enter the efficiency at your load.** Read it from the datasheet curve for your input voltage, output voltage and current. The headline figure on the first page is a best case. At 10 A and 5 V, 80 % means 12.5 W of heat and 94.5 % means 2.9 W. An efficiency of 100 % means no heat at all, and the app warns about it.

**Ask your fabricator for the stack-up.** The temperature of a small part depends strongly on the copper right next to it and on the distance to the plane below.

**Enter the current the board draws, not the current the part can deliver.**

**Memory.** The stages run one after the other, so the memory you need is that of the largest stage, which the panel names. The line below shows what this app uses itself, apart from other programs. When a run starts, idle helper programs are closed to free memory.
