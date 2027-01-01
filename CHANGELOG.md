# Changelog

## 3.1.0

The heat map and the heat flow come from the real copper in your Gerber files. **Temperatures change, on some boards a lot.** Results of older versions are marked as out of date. Sources, tests, before and after: [docs/PHYSICS_AUDIT.md](docs/PHYSICS_AUDIT.md).

### New
- **Real copper.** Every trace, pour, gap, plane, thermal pad and plated hole is taken from the Gerber and drill files, layer by layer. Copper is no longer averaged, and typed copper coverage is gone.
- **Fab data is part of both modes.** Without all copper layers, the outline, the drill files, a complete stack-up and a good fit to the 3D board, no heat map, heat flow or safe load is shown, in the app or in the PDF. The page says exactly what is missing.
- **Fab stack-up.** You enter copper thickness, the distance between layers and the plating in the holes. The values of a Gerber job file can be taken over with one click. Nothing is filled in silently, and the report lists every value with where it came from.
- **Layers over the 3D board**, to check the fit by eye.
- **Heat map of each copper layer** in Results, and **heat flow arrows** that follow the calculated heat through that layer.
- **Thermal shutdown.** Above the shutdown temperature of a part the app says that it would shut down, and does not show that temperature as if the part ran there.
- **Parts library table** with Edit and Remove. BOM and datasheet values can be removed too.

### Fixed
- **The parts library did not reach the parts.** A new or changed datasheet was stored, but parts that already had a value kept the old one. Now every upload, replacement, edit and removal reaches the parts at once, results are marked as out of date, and values you typed stay.
- **"Enter the maximum load"** no longer appears for a load that was entered.
- The maximum junction temperature and θJC are read from more datasheet layouts (found with the IRLR7843).

### Physics
- Copper in the board conducts 385 W/mK (measured in boards) instead of 401 (pure copper).
- Bolted joints use a published surface slope. They conduct less than before. This changes PCB in structure only.
- New checks: a trace and via with a known answer (also in the self-test), a datasheet's own test board, and eight published measurements.

### Changed
- "Fed by" is now **Delivered by** and fills itself in.
- Every number names its load case. Margin and safe load use one limit: Tj max minus your margin. It is shown in the table.
- "× 0.54" is now "Safe load: 54% of what you entered".
- The results explain the difference between surface and junction temperature.

### Not done
- **No comparison with your own hardware. Checking sources does not replace a measurement.** Against eight published measurements the app read the temperature rise between 1 % too high and 24 % too low.
- One of two packages of the TLV62569 datasheet comes out 38 % low on the standard test board. The datasheet does not name its board.
- Published values for FR-4 through the board run from 0.29 to 0.59 W/mK. The app uses 0.29.
- The survival figure of solder joints uses a spread that published tests of SAC305 ball joints do not support. See the audit.
- `PHYSICS_AUDIT.md` lists what is still unverified.

## 3.0.0

Two modes, and materials from a file. **Temperatures change a little** for level boards and for MOSFETs; see Physics.

### New
- **Start screen** with PCB only and PCB in structure: files needed, results, run time, Open project, recent projects. It replaces the first-run dialog. Each mode shows its own steps.
- **PCB only.** Loads per rail or connector, supply range, highest air temperature, copper and thickness go in. Current, input voltage and heat of every regulator, MOSFET, diode and resistor are worked out from them. Loads are held to the ratings of each regulator and the supply. Missing loads are asked for; the rated current is only offered, and marked as an assumption when accepted.
- **Maximum safe load:** the highest current of all rails together, and of each rail alone, before the first part reaches its derated limit, with the part and what would help. 111-part board: 29 s for the whole run, 8 s of it the search.
- **Upgrade** from PCB only to PCB in structure without entering anything again. Older projects open in PCB in structure.
- **Structure BOM** (.xlsx, .csv) with a template, column mapping that is remembered, units from the headings, range checks with row numbers, name matching with confirmation, and a source for every value.
- **The report** names the mode and lists the assumptions of the run.

### Physics
- **Level plates.** A board that lies flat now uses the published formulas for level plates, which differ between its upper and lower side. Before, every surface used the vertical-plate formula. "Up" is the rocket's long axis, or the orientation you choose in PCB only.
- **MOSFET resistance** follows a typical datasheet curve with temperature instead of a straight line.
- **Solder joints** include the local temperature rise under a part.

### Datasheet reader
- Reads the rated output current of a regulator, never from the absolute maximum table.
- Offers the operating junction limit before the absolute maximum one.

### Changed
- Messages name steps instead of numbering them, because the two modes count differently.
- "Start over" is now **Home**.

### Not done
- No comparison with measured hardware.
- The lower side of a level board uses a cautious formula; a compact board may lose up to about 40 % more heat there.
- Strength from the structure BOM is listed but not used.
- `PHYSICS_AUDIT.md` lists what is still unverified.

## 2.5.0

Physics audit, memory, and one place for pyro channels. **Results change.** Sources, tests, before and after: [docs/PHYSICS_AUDIT.md](docs/PHYSICS_AUDIT.md).

### Physics corrected
- **Solder strain.** The two ends of a joint now face each other. Parts without a joint model (connectors) are held at their footprint corners instead of glued over the whole base. A block that stands in for a part ends at the board face and no longer cuts a hole in the board.
- **Solder life** uses Engelmaier's published constants for SnPb, SAC and SnAg. A joint above its melting point gets no life.
- **Board mesh:** nine elements across any heat source narrower than 5 mm. The normal mesh read a 3.5 mm converter about 12 K too cool at 2.9 W. The resistance that even this mesh misses is computed exactly from the copper layers under each part and added to it. Without it, small parts on boards with little copper read far too cool.
- **Parts drawn up to 0.3 mm above the board** are soldered to it instead of cooled by air only.
- **Pyro MOSFETs** heat during the pulse only. MOSFET resistance is iterated with temperature.
- **Air:** gaps up to 8 mm conduct to the face they look at; cavity radiation follows the fourth power; geometric altitude; air properties, molecule size and wall jump from sources.
- **Vibration** uses the elastic joint stiffness, not the creep-relaxed one.
- **The datasheet reader** no longer takes "100% Duty Cycle" for an efficiency, and reads the column of the right package when a table lists several.

### New
- **Heat balance** in Results > Power: heat made against heat leaving, by path, with a warning above 1 %.
- **"Check inputs" warnings** for a junction above 200 °C, molten solder, a board above its glass transition, 100 % efficiency, a MOSFET with more than 8 pins, and a pyro current entered as continuous.
- **Pyro channels come from the connectors.** Setting a connector to Pyro makes its channel, changing it removes it. Each shows its current, pulse, firing time and MOSFET, with a summary of the check.
- **Audit status** in About.

### Memory
- The vibration stage no longer factorises the stiffness a second time: committed memory 23.4 GB (and still growing when stopped) → 4.9 GB on the development board.
- Element matrices are built in blocks, finished solves are freed, and idle CAD and PDF helpers close when a run starts.
- The estimate is the largest stage, not an inflated guess, and names it. The app's own memory is shown apart from other programs. "1 to 1 s" is gone.

### Not done
- IPC-9701, IPC-2152 and JESD51 are paid documents and were not opened. The audit lists everything unverified.
- No comparison with measured hardware.

## 2.4.0

- Choose what to simulate: avionics bay, payload section, whole rocket or a custom scope, each with an estimate of time and memory.
- Presets (Quick check, Standard, Full). Results of each stage appear as soon as it finishes.
- Faster structural and thermal solvers with the same tolerances, and a mesh cache. The physics is unchanged.
- A run that stops always says in which stage and why, and keeps the finished stages.

## 2.3.0

- Fixed runs that sat at "merging touching faces". Parts that are too slow or too broken to merge are meshed as plain blocks and listed in the results.
- Every stage reports what it is doing and for how long.

## 2.2.0

- The window no longer freezes: the service runs in its own process, and imports run in worker processes with Cancel.
- Much faster BOM and datasheet imports.
- Every step says what blocks it and offers a fix.

## 2.1.0

- Parts that need no thermal data no longer block a step.
- Smoother 3D view and a faster restore after minimising.

## 2.0.0

- Gerber, drill, pick-and-place, netlist and BOM import, mounting hardware, copper current paths, flight events, vibration and shock.

## 1.0.0

- First version: STEP import, heat, solder fatigue, power and PDF report.
