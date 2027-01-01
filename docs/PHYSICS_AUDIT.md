# Physics audit, Thermal Analysis for PCBs 3.1

Version 3.1 was checked on 23 to 26 December 2026. The sections marked 2.5 and 3.0 are older; they are kept because the models they cover are still in use. "The development board" is a real four-layer power board used during development. Its design is not published, so results on it are described here without its data.

**Checking a model against a source does not replace a measurement.** It shows that the right equation is used and solved correctly. It does not show that your board, your inputs and your air match the model.

"Verified" means: the source was opened and the equation or value was compared with it, or the result was compared with an exact solution. Everything else is called "unverified".

## Version 3.1 in plain words

- **The board is now calculated from your copper.** Every trace, pour, gap, thermal pad and via is taken from the Gerber and drill files, layer by layer. Before, each layer was a sheet with an average share of copper.
- **Real copper matters.** On the development board the hottest regulator came out clearly hotter than with averaged copper, and the safe load fell, because the average gave it copper that is not there.
- **Compared with eight published measurements** on small two-layer boards, the app read the temperature rise between 1 % too high and 24 % too low. It is more often too low. Leave more room than that.
- **Compared with one datasheet's test board**, one package comes out 1 to 7 % low and the other 38 % low. Nothing was adjusted to hide this. See section 4.3.

### Changed in version 3.1

| # | What was wrong or open | Evidence | Fix | Effect |
|---|---|---|---|---|
| 26 | Copper averaged over mesh cells and one mixed material through the depth | A cut across a trace leaves the average unchanged but stops the heat | The copper grid, section 4.1 | Parts with little copper around them get hotter |
| 27 | Pure copper, 401 W/mK, used for board copper | Graebner, *Electronics Cooling*, October 1995: 385 ± 15 measured in board layers | 385 | Slightly hotter |
| 28 | Surface slope of bolted joints, 0.125 σ^0.402, had no source | Lambert and Fletcher 1997, quoted by Bahrami et al. 2004, p. 6: m = 0.076 σ^0.52 | Used, both slopes combined as root of the sum of squares | Bolted joints conduct less. Only PCB in structure |
| 29 | A tiny numerical heat leak grew with the number of unknowns | Energy balance on the larger grid | One total of 1e-6 W/K shared by all | None visible |

## Changed in version 3.0

Three open items of 2.5 changed temperatures. They are fixed.

| # | What was open | Evidence | Fix | Effect |
|---|---|---|---|---|
| 23 | No gravity direction: a level board used the vertical-plate formula | Lienhard, sections 8.4, eqs. 8.35, 8.37 and 8.38 | Level faces use the level-plate formulas. "Up" is the rocket's long axis, or the orientation you choose in PCB only mode | An 80 x 80 mm board loses 5 to 9 % less heat by convection when level; the upper side loses about 2.4 times as much as the lower |
| 24 | MOSFET resistance 4 % low at 175 °C | IRLR7843 datasheet, Fig. 4 | A curve through its three points (within 1 %), used when you did not enter a coefficient | Under 1 % at 100 °C |
| 25 | Solder joint temperature left out the hot spot right under a part | Section 4.1 | Added for parts with θJC and θJB. It sets the joint's mean temperature and the melting check. The strain does not change | Joint temperature up by the power into the board times about 2 K/W |

Two choices to know about. The lower side of a warm level board uses the formula for a long strip (eq. 8.38). A disc (eq. 8.39) loses about 40 % more, so this side is on the warm side of the truth. Faces within 45 degrees of level count as level, all others as vertical.

Still open, because they need data nobody entered or a different solver (the spacing of the copper layers and the averaged copper were closed in 3.1): all converter loss placed in the chip, one radiant node for the cavity, and joint hot spots under parts without θJB. The full list is under "What could not be verified".

## Discrepancies found in 2.5

| # | What was wrong | Evidence | Fix |
|---|---|---|---|
| 4 | An efficiency of 100 %, so 0 W | The reader took "100% Duty Cycle" for the efficiency | Efficiency is never read next to "duty" or from the next line, and must lie between 30 and 99.5 %. A warning marks 100 % |
| 5 | Pyro MOSFETs heated without end | A firing lasts milliseconds | A MOSFET with a channel makes 0 W between firings. The rise during one pulse is added to Tj |
| 6 | The two ends of a joint did not face each other | The nearest board point was a millimetre away. The growth of that millimetre was read as shear of a 0.075 mm joint: 14 % strain | The ends are moved until they face each other. The nearest-point search is now exact |
| 7 | Connectors glued to the board over their whole base | Heating the whole board evenly by 100 K stretched it 2600 ppm next to the MOSFETs; the laminate alone grows 1489 | Parts without a joint model are held at the corners of their footprint: stiff across the board, free along it |
| 8 | Part blocks ran through the board | The box round a connector's pins removed 9 x 11 mm of board and put nylon there | A block ends at the board face, on the side where the part is, and keeps the real part's mass |
| 9 | Solder constants for SAC and SnAg could not be traced | Engelmaier's paper, Table 1, gives other values | His table is used. It is shorter at low strain (0.1 %: 1.56 million cycles against 3.68 million), longer at 14 % (27 against 12) |
| 10 | Joint drawn as a gap: a part 0.06 mm above the board was cooled by air only | Its temperature was far below that of its neighbours | Up to 0.3 mm counts as soldered |
| 11 | Board mesh too coarse under small parts | 3.5 mm converter at 2.9 W: 107 to 111 °C on the normal mesh, 120.3 °C with 0.5 mm elements | Nine elements across any heat source narrower than 5 mm: 119.2 °C |
| 12 | Air gaps up to 8 mm exchanged heat with the average air of the bay | Exact solution for two facing plates | They conduct to the face they look at |
| 13 | Cavity radiation linearised at one mean temperature | Exact two-plate solution | (Ta² + Tr²)(Ta + Tr), iterated |
| 14 | MOSFET resistance updated for temperature once | Energy balance per part | Repeated until it settles |
| 15 | Altitude used as geopotential height | US Standard Atmosphere 1976 | Converted; at 11 km the pressure is 22 700 Pa, not 22 632 |
| 16 | Air table, molecule size, wall-jump factor, contact pressure limit | Lienhard Table A.6; Trott et al.; Song and Yovanovich | Values and limits from the sources |
| 17 | Vibration used solder stiffness after creep (1 %) | Creep takes minutes, a vibration cycle milliseconds | Elastic value |
| 18 | "Power cycle did not settle" shown when no cycle ran | Code reading | Shown only after a cycle |
| 19 | A joint above the melting point of its solder still got a life | SAC305 melts from 217 °C | "Solder melts": no number |
| 20 | Vibration stage factorised the stiffness a second time | 23.4 GB committed | Section 10 |
| 21 | Even nine elements across a small part are too coarse, and smearing the copper layers is wrong by up to a factor of two right under it | Datasheet θJA of six packages out of seven came out 16 to 59 % low; exact layered solution; own finite-volume solver | The missing resistance was computed exactly for each part and added. Replaced in 3.1 by the copper grid, section 4.1 |
| 22 | Datasheet reader took the columns of a table with several packages for min, typ and max | TLV62569, p. 4: ψJT differs between the DBV and DDC packages | The column of the package in the part number is read; without one, the highest value |

### Heat balance

Heat made equals heat leaving within 0.0003 % on the development board (target 1 %). It is checked in every run, shown under Results > Power, and a warning appears above 1 %.

**Where the scope is cut.** Cut faces are held at the air temperature, which could be too kind. On the development board, cutting the rocket at the payload section instead of solving all of it changed the hottest part by about 1 K.

## 2. Component power

| Formula | Source | Status | Test |
|---|---|---|---|
| Buck, boost: P = Vout·I·(1 − η)/η | Definition of efficiency. 5 V at 10 A and 94.5 %: 2.9 W | verified | `test_core` |
| MOSFET: P = I²·Rds(on)·(1 + 0.4 %/K·(Tj − 25)) + switching | IRLR7843 datasheet, Fig. 4: 1.24 at 85 °C, 1.5 at 140 °C, 1.67 at 175 °C. Since 3.0 a curve gives 1.24, 1.49, 1.67 when no coefficient is entered | verified within 1 % | `test_mosfet_resistance_rise_follows_the_datasheet_curve` |
| LDO: (Vin − Vout)·I + Vin·Iq; diode Vf·I; resistor I²R | Definitions | verified | `test_core` |
| Pyro pulse: E = P·t, rise ≤ P·θJC + E/C | Upper bound: the transient impedance never exceeds θJC, and no heat leaves the package | verified as a bound | `test_pyro_mosfet_heats_by_the_pulse_only` |

All of a converter's loss is put in the chip. Part of it is in the inductor, so the chip is on the hot side.

## 3. Junction temperature

| Model | Source | Status |
|---|---|---|
| Two resistors, junction to top (θJC) and to the board under the package (θJB), when both are known | ROHM application note 62AN156E, "Two-Resistor Model for Thermal Simulation" | verified |
| With only θJC: case + P·θJC. The case is the hottest point of the body | Definition in TI SPRA953C. Slightly conservative | verified |
| ψJT: top + P·ψJT, without a heat sink | TI SPRA953C | verified |
| θJA only as a last resort, never mixed with the others | TI SPRA953C: "RθJA is not a constant" | verified |
| No double counting | With two resistors, the junction node replaces the package-to-board contact | verified by code and by `test_board_in_a_sealed_tube_balances_overall_and_part_by_part` |
| Kelvin and Celsius | Absolute temperature only in radiation, gas properties and the atmosphere; all else are differences. Solder T is °C, as in Engelmaier's equation | verified by reading every use and by the radiation tests |

θJB is defined at the board 1 mm from the package edge. Applied under the package, as here, it is conservative. Of the JESD51 family only JESD51-7 (the test board) was opened. JESD51-2, -3, -8 and -12 were **not**: the definitions come from the TI and ROHM notes that quote them.

## 4. Heat transfer

| Model as implemented | Source and range | Status | Test |
|---|---|---|---|
| Board: copper as drawn, layer by layer | Section 4.1 | verified | `tests/test_copper.py` |
| Vertical plate, Churchill and Chu: Nu = [0.825 + 0.387 Ra^(1/6) / (1 + (0.492/Pr)^(9/16))^(8/27)]² | Lienhard, eq. 8.13b, all Ra, properties at the film temperature | verified | `test_air_properties_and_vertical_plate` |
| Density scales Ra with p²; vacuum: none | Definition of Ra | verified | `vacuum` self-test |
| Thin gas layer: k/(1 + 2βλ/gap) | Trott et al.: accommodation 0.80 ± 0.02 for nitrogen on steel | fixed | `test_physics` |
| Gap up to 8 mm: conduction only | Hollands: Nu = 1 below Ra 1708 | fixed | `test_narrow_air_layer_...` |
| Radiation: σε(T⁴ − T⁴); facing plates 1/(1/ε1 + 1/ε2 − 1) | Lienhard, ch. 10 | fixed | `test_radiation_across_a_wide_cavity_is_fourth_power` |
| Bolted contact: h = 1.25 k (m/σ)(P/H)^0.95 | Song and Yovanovich, J. Thermophysics 2(1), 1988. P/H from 1e-6 to 2.3e-2 | verified | `test_contact_conductance_written_out` |
| Surface slope: m = 0.076 σ^0.52 for each face; σ and m of both faces as √(a² + b²) | Lambert and Fletcher 1997, as quoted by Bahrami, Yovanovich and Culham, 2004, pp. 2, 3 and 6. The original paper was not opened | verified in the quoting paper | `test_contact_conductance_written_out` |
| Atmosphere | US Standard Atmosphere 1976, Table 4 | fixed | `test_standard_atmosphere_is_geometric_altitude` |
| Level plates: eqs. 8.35, 8.37a and b (rising side), 8.38 (trapped side) | Lienhard, section 8.4 | added in 3.0 | `test_level_plate_formulas_against_the_textbook` |

Limits: the rocket is taken to stand upright. Other cavity surfaces see one radiant node, not true view factors. ECSS-E-ST-31C was opened: it sets margins and process rules, not equations.

### 4.1 The board: real copper, layer by layer

The board is divided into flat cells, one sheet of cells for each copper layer and more inside thick insulation (`core/copper.py`). Cells are 0.15 mm wide or a twentieth of the part under parts that make heat, and up to 0.5 mm elsewhere.

| Model | Equation | Source | Status | Test |
|---|---|---|---|---|
| Along a copper layer | G = k·w·t / L per cell face; copper where the Gerber draws it, laminate where it does not | Fourier's law | verified, within 2 % | `test_a_straight_trace_conducts_k_w_t_over_l` |
| Gaps | no copper, no copper path | Fourier's law | verified: a 0.3 mm cut cuts the flow by more than 90 % | `test_a_cut_in_the_copper_is_a_cut_in_the_heat_path` |
| Between layers | G = k_z·A / d | Fourier's law | verified, see below | `test_a_small_source_on_whole_planes_matches_the_exact_solution` |
| Plated hole | G = k·π(r² − (r − t)²) / length | Shen et al. 2020, eq. 3; Würth, p. 12 | verified within 3 % for 0.3 and 1 mm holes | `test_a_trace_and_a_via_in_series`, self-test `trace_and_via` |
| Unplated, blind and buried holes | join only the layers the drill file names | geometry | verified | `test_an_unplated_hole_and_a_blind_via_...` |
| Heat flow arrows | flux through the cell faces, from the solved temperatures | Fourier's law | verified: the arrows across a cut add up to the heat put in | `test_arrows_carry_the_heat_that_flows` |

**A trace and a via with a known answer** (self-test): 18 mm of trace 2 mm wide, one 0.3 mm hole with 25 µm plating through 1.5 mm, 18 mm of trace. By hand 1523.9 K/W, app 1560.2 K/W, 2.4 % apart. The hand value leaves out the squeeze of the heat into the hole.

**A plated hole against Würth's table:** 0.6 mm hole, 1.6 mm board, 35 µm plating: 64 K/W in the table, 67.8 K/W with the formula.

Values used:

| Value | Used | Source | Status |
|---|---|---|---|
| Copper in the board | 385 W/mK | Graebner 1995: 385 ± 15 measured. Shen et al. use 393, Würth 380 | verified |
| FR-4 along the board | 0.81 W/mK | Graebner 1995; Shen et al. 2020, Table I | verified |
| FR-4 through the board | 0.29 W/mK | Shen et al. 2020, Table I. Graebner gives **0.59** for glass and epoxy | verified, but sources disagree by a factor of two. The lower value is used; it is on the hot side |
| Copper thickness, insulation, plating | yours | You enter them. The app never fills them in | your input |

### 4.2 Is the grid fine enough?

| Check | Result |
|---|---|
| Halving all cells, 3 mm part with narrow traces | under 3 % (`test_halving_the_cells_under_a_hot_part_changes_little`) |
| Halving all cells, development board | 1 % of the temperature rise |
| Small source on whole planes, exact layered solution | within 5 % |
| 2 mm source on laminate without any copper on that layer | up to 10 % **low** |
| Vias away from hot parts, where cells are 0.5 mm | 0.3 mm hole 8 % low, 1 mm hole 10 % high, 3 mm hole 10 % low. In the fine cells near hot parts within 1.2 % |

### 4.3 The whole chain against outside data

Nothing was adjusted to fit.

**A datasheet's own test board.** The TLV62569 datasheet gives θJA, θJB and θJC for two packages. θJB and θJC go in, on the board that JEDEC JESD51-7 describes (114.3 x 76.2 x 1.6 mm, 70 µm traces 0.25 mm wide, two whole planes of 35 µm, no thermal vias, still air). θJA should come out. JESD51-7 allows 0.25 to 0.50 mm between traces and plane. Test: `tests/test_datasheet_board.py`.

| Package | Stated θJA, K/W | App | Error |
|---|---|---|---|
| DDC, 6 pins, plane at 0.25 mm | 106.2 | 98.9 | −7 % |
| DDC, 6 pins, plane at 0.50 mm | 106.2 | 105 | −1 % |
| DBV, 5 pins, plane at 0.25 mm | 188.2 | 116.0 | **−38 %** |
| DBV, 5 pins, board without planes | 188.2 | 195.4 | +4 % |

The datasheet does not name its board. The two packages are the same size and sit on nearly the same pads, but the stated values leave 148 K/W for the board under one and 75 K/W under the other. One board cannot give both, so the DBV value was probably found on a board without planes. That is our reading, **not** something the datasheet says.

**Measured temperatures.** Shen, Wang, Blaabjerg, Zhao and Long (2020), Fig. 24: a diode on four boards with different copper pads, each at 0.5 W and at 1 W, by infrared camera. That makes eight points.

| What we assumed about the boards | Error of the app's temperature rise |
|---|---|
| Copper pad on both sides, no vias | −3 % to −18 % |
| Copper pad on both sides, with vias | −14 % to −24 % |
| Copper pad on top only | +1 % to −15 % |

The paper does not state the board size (we scaled 40 and 50 mm from the photograph), the board thickness (1.6 mm taken), or, for these samples, the vias and the copper below. The photograph shows the boards over a table, while the app has free air on both sides. So part of the error belongs to these guesses and part to the app. **The app was too cool in nearly every case.** The test of all four boards at 1 W is `test_against_measured_diodes_on_copper_pads`.

### 4.4 Known limits of the board model

- Small plated holes count as copper within each layer, and holes are not filled with solder or resin.
- The solder mask is only used to find the pads. As a layer it is left out.
- The drill size is taken as the drilled size. If your files give the finished size, the barrels conduct about 15 % more, so the result is on the hot side.
- θJB is defined 1 mm beside the package. It is applied at the pads, which is on the hot side.
- Heat made in the traces by the current is only included after the copper current solve, which needs a netlist. PCB only leaves it out.

## 5. Solder fatigue

Engelmaier: N50 = ½ (Δγ / 2ε'f)^(1/c), c from the mean joint temperature and the dwell time. Strain by hand: Δγ = L_D·|α_c ΔT_c − α_s ΔT_s| / h.

| Check | Result | Status |
|---|---|---|
| Constants of each alloy | Engelmaier, Table 1 | fixed |
| 12 published cases: Peak and Fulton, ASME 93-WA/EEP-24, Table 3-1 | All 12 lives reproduced within 4 % plus the rounding of the printed strain | verified |
| Mismatch of a ceramic carrier, same paper | 511 ppm, exact | verified |
| Units: fraction, not percent; ppm/K; µm to m | `joint_strain` self-test: within 2 % | verified |
| The development board heated evenly by 100 K | Each joint reads 0.87 to 0.90 of the free mismatch; the rest is taken up by the solder. Before the fix: 1.35 to 3.58 | fixed |
| Weibull shape (β = 4) | IPC-9701 and IPC-SM-785 not opened. Published tests of SAC305 ball joints found **1.1 to 1.9** (Mi et al. 2014) | **unverified, and contradicted for SAC305** |

With a shape of 4 the first failures come late: 1 % of joints fail at 0.35 of the median life. With 1.5 they come at 0.06. So the *Survival* figure can be far too good. N50 does not depend on the shape. The value was left as it is, because the tests are for ball joints and yours are not. Enter your own if you have test data.

The published accuracy of the method is a factor of two in life. Creep-relaxed joints are assumed, which is conservative. Not covered: leads that flex (Engelmaier's "Caveat 5": stiff leads count as leadless), vibration life, underfill.

Not used: Darveaux and Anand models need solder creep simulation, which the app does not have.

## 6. Structure

| Test (`tests/test_structural_audit.py`, `core/selftest.py`) | Result |
|---|---|
| Patch test on an irregular mesh | exact to rounding |
| Rigid motion | no force |
| Free heating | no stress, exact growth |
| Bimetal strip, Timoshenko 1925 | within 5 % |
| Cantilever with tip load, Timoshenko beam | within 1 % |
| Reactions: force and moment | balance to 1e-6 |
| Thick tube under pressure, Lamé | within 0.2 %; second-order convergence |
| Same thermal stress problem in scikit-fem 12.0.2 | equal to 1e-9 (run for 2.5; skipped for 3.1, scikit-fem is not installed) |
| Vibration: beam frequency; new against direct solver | within 4 %; 1e-5 |

## 7. Battery and UVLO

| Test | Result |
|---|---|
| Harness: AWG 20, out and back | 33.3 mΩ/m within 0.5 % |
| Constant-power load, exact root | within 0.1 mV |
| Pyro step with a bus capacitor, E − IR(1 − e^(−t/RC)); two pulses at once | within 0.3 % |
| Thevenin step with one RC pair | within 0.5 % |

The default battery resistance is 30 mΩ per cell. It is **not** a value for your pack: a small pack may sag more.

## 8. Mesh, tolerance, CPU and GPU

Development board alone, 3.5 mm converter at 2.9 W, version 2.5 (the board now uses the grid of section 4.2):

| Mesh | Nodes | Converter, °C |
|---|---|---|
| 4 mm, before the fix | 17,693 | 110.6 |
| 2.2 mm, before | 22,320 | 107.5 |
| 0.8 mm board | 50,511 | 119.3 |
| 0.5 mm board | 112,203 | 120.3 |
| **4 mm with nine cells under small parts** | 28,568 | **119.2** |

- Global sizes of 6, 4 and 3 mm change the MOSFETs by less than 1 K and the worst strain by under 4 % (run before the finer mesh under small parts).
- The structural solve stops at a residual of 1e-9. At 1e-7 strains were 5e-4 off (measured for 2.4).
- CPU against GPU on the development board: every junction equal to 1e-6 K, joint strains to 1e-8. Steady stage 28 s on the GPU and 158 s on the CPU, structural 46 s and 94 s.

## 9. Plausibility warnings

A junction above 200 °C is reported as "not a believable result. Check inputs", with the likely causes in order and the numbers behind them. There are separate warnings for solder above its melting point, a board above its glass transition (120 °C for ordinary FR-4), an efficiency of 100 %, a "MOSFET" with more than 8 pins, a MOSFET that carries a pyro current all the time, and a heat imbalance above 1 %.

## 10. Memory

Same mesh request, the development board with four bolts and a vibration input added so that the last stage has work to do. RAM held / memory committed, GB, for the simulation process:

| Stage | v2.4 | v2.5 |
|---|---|---|
| Meshing | 0.8 / 2.0 | 0.9 / 2.3 |
| Steady thermal | 0.6 / 1.8 | 0.8 / 2.3 |
| Structural and solder | 3.6 / 5.3 | 2.6 / 4.5 |
| Vibration and shock | **5.4 / 23.4, stopped by a safety limit while still growing** | **3.0 / 4.9** (final code: 2.9 / 4.6) |
| Final checks | not reached (3.3 / 5.3 without vibration) | 1.4 / 2.9 |
| GPU, highest | 1.0 | 0.45 |

What was found:

- **Vibration:** a second, complete factorisation of the stiffness matrix. It is sparse, but its factors are not. Now the modes come from block conjugate gradients with the multigrid of the static solve. Frequencies agree with the direct method to 1e-5.
- **Assembly** built all element matrices at once. Now 16,384 elements at a time.
- **Finished solves stayed in memory** until Python's collector ran. Now freed after each stage.
- **Three CAD workers** held 0.37 GB each while idle. They now end when a simulation starts.
- **Leaks:** five runs in a row in one process stay at 1.03 GB. Each run is also its own process, so Windows takes everything back.
- **Not duplicated:** a run uses one process, so there are no mesh copies per worker.
- float64 is kept: strains are small differences of displacements.

The old estimate multiplied an unmeasured mesh by three and added 25 %. The new one is the largest stage: 2.4 to 4.0 GB for this case, 2.94 measured on the final code (197 s in all).

## What could not be verified

- **Standards not opened** (paid or blocked): JESD51-2, -3, -8 and -12, IPC-9701, IPC-SM-785, IPC-2152. Their content is used only through the sources named here.
- Textbooks by Incropera and Cengel, the Darveaux and Anand papers, Osterman's ECTC 2006 paper and the original paper of Lambert and Fletcher were not opened.
- The laminate of your board. FR-4 through the board is 0.29 in one source and 0.59 in another; this can move a hot part by tens of kelvin.
- The plating of your holes. It is not in Gerber or drill files.
- Weibull shape 4 for solder life. Published values for SAC305 ball joints are much lower.
- Elastic data of the solders. One dissertation (Zhou, 2008) reports 18 to over 40 GPa for SAC.
- Fields listed under `unverified` in `data/materials.json`: most emissivities, solder mask included, most hardness values, and all of nylon, PEEK, mould compound, thermal pad, carbon and glass laminate.
- Igniter, battery and harness values of your hardware.
- All of a converter's loss is put in the chip; the share in the inductor is not known. This is on the hot side.
- The cavity of the rocket is one radiant node, not true view factors, and the rocket stands upright.
- Joint hot spots under parts without θJB are left out.
- **No board was measured for this project.** A thermocouple on a hot part at a known load would be the most useful next check.
- The vibration stage was tested on the development board only with made-up bolts and inputs.

## Sources opened

1. J. H. Lienhard IV and V, *A Heat Transfer Textbook*, 6th ed., v6.00.
2. *US Standard Atmosphere, 1976*, pp. 3 to 7.
3. "Conduction heat transfer in a printed circuit board", *Electronics Cooling*, May 1998.
4. S. Song and M. M. Yovanovich, "Relative Contact Pressure", *J. Thermophysics* 2(1), 1988.
5. W. M. Trott et al., "Experimental Measurements of Thermal Accommodation Coefficients for Microscale Gas-Phase Heat Transfer", AIAA.
6. Texas Instruments, SPRA953C (thermal metrics) and SPRABI3B.
7. ROHM, 62AN156E and 66AN041E (two-resistor model).
8. W. Engelmaier, "Solder Creep-Fatigue Model Parameters for SAC & SnAg Lead-Free Solder Joint Reliability Estimation".
9. R. S. Peak and R. E. Fulton, ASME 93-WA/EEP-24.
10. J.-B. Libot and P. Milesi, *SMTA Journal* 38(1), 2025.
11. ECSS-E-ST-31C, 2008.
12. J-Tek lead-free electric matches, technical information sheet.
13. Datasheets: TPS56C215, IRLR7843, TLV62569 (TI), ADS1115 (TI, SBAS444E).
14. `ht` library documentation (Hollands' limit); Wikipedia, "Solder alloys" and "FR-4".

Opened for 3.1:

15. JEDEC JESD51-7, *High Effective Thermal Conductivity Test Board for Leaded Surface Mount Packages*, February 1999.
16. Y. Shen, H. Wang, F. Blaabjerg, H. Zhao, T. Long, "Thermal Modeling and Design Optimization of PCB Vias and Pads", *IEEE Trans. Power Electronics* 35(1), 2020, pp. 882 to 900: Table I, eq. 3, Figs. 19 and 24.
17. J. E. Graebner, "Thermal Conductivity of Printing Wiring Boards", *Electronics Cooling*, October 1995.
18. M. Bahrami, M. M. Yovanovich, J. R. Culham, "A Compact Model for Spherical Rough Contacts", TRIB2004-64015, International Joint Tribology Conference 2004, pp. 2, 3 and 6.
19. Texas Instruments SNVA753 and SPRA953C (pp. 3, 8, 10 and 11: test boards, ψJT, θJB, ψJB).
20. ROHM 64AN113E.
21. Würth Elektronik, slides on thermal interface material and thermal vias, p. 12.
22. J. Mi et al., *The Scientific World Journal*, 2014, article 807693: Weibull shape of SAC305 ball joints.
23. TLV62569 datasheet, pp. 4, 21 and 24.
