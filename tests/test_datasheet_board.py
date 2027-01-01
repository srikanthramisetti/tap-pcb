"""Two outside checks of the whole board model. A datasheet's own test board: the package's θJC and θJB go in, on the
board that JEDEC JESD51-7 (February 1999) describes, and the θJA of the same table should come out. And temperatures measured on diodes, from a
journal paper. Nothing here is adjusted to fit; the error is reported in docs/PHYSICS_AUDIT.md."""
import copy

import numpy as np
import pytest

from core import fabrication, geometry, sample
from core.project import EMPTY
from core.simulate import Prepared

# TLV62569 datasheet (TI SLVSDG1C): thermal table on p. 4, package drawings on pp. 21 and 24 (middle of each tolerance).
# leads: (rows of pins at y, x of each) in mm from the package centre.
DBV = dict(theta_ja=188.2, theta_jc=137.5, theta_jb=41.2, psi_jb=40.6, size=(2.9, 2.8, 1.1), foot=(0.4, 0.45), pins=[(-.95, -1), (0, -1), (.95, -1), (-.95, 1), (.95, 1)])
DDC = dict(theta_ja=106.2, theta_jc=52.9, theta_jb=31.2, psi_jb=31.6, size=(2.9, 2.8, 0.95), foot=(0.4, 0.45), pins=[(x, s) for s in (-1, 1) for x in (-.95, 0, .95)])
AT = (38.1, 38.1)       # section 6.1: centre of the 76.2 mm square away from the connector


def jedec(folder, part, gap_mm=0.25, watts=0.5, planes=True):
    """JESD51-7: 76.2 x 114.3 x 1.6 mm FR-4, 70 um traces 0.25 mm wide and 25 mm long, two whole 74.2 mm planes of 35 um, 0.25 to 0.5 mm
    between a trace layer and its plane, no thermal vias, 0.85 mm holes with 1.25 mm lands and at most 1.55 mm clearance."""
    (lx, ly, h), (w, foot) = part["size"], part["foot"]
    pads, traces, holes = [], [], []
    for x, s in part["pins"]:
        y = s * (ly / 2 - foot / 2)
        end = (AT[0] + x / .95 * 2.54, AT[1] + s * (ly / 2 + 25))         # figure 5: flared to 2.54 mm
        pads.append(("rect", AT[0] + x, AT[1] + y, w, foot))
        traces.append(("line", AT[0] + x, AT[1] + y, *end, 0.25))
        holes.append((*end, 0.85))
    lands = [("disc", x, y, 1.25) for x, y, _ in holes]
    plane = [("rect", *AT, 74.2, 74.2), *(("clear", ("disc", x, y, 1.55)) for x, y, _ in holes)]
    sample.write_fab(folder / "fab", (0, 0, 114.3, 76.2), [[*pads, *traces, *lands], plane if planes else [], plane if planes else [], lands], (pads, lands), holes)
    p = project(folder, (114.3, 76.2), (lx, ly, h), (AT[0] - 57.15, AT[1] - 38.1), 25, [70, 35, 35, 70], [gap_mm, 1.39 - 2 * gap_mm, gap_mm])
    p["components"][0].update(watts=watts, theta_jc=part["theta_jc"], theta_jb=part["theta_jb"])
    return p


def project(folder, board, part, at, air_C, copper_um, dielectric_mm):
    """One part on a level bare board, with the fabrication files already in folder/fab."""
    import cadquery as cq

    assy = cq.Assembly(name="board")
    assy.add(cq.Workplane("XY").box(*board, 1.6), name="PCB")
    assy.add(cq.Workplane("XY").box(*part).translate((*at, 0.8 + part[2] / 2)), name="U1")
    (folder / "geom").mkdir(parents=True)
    assy.export(str(folder / "board.step"))
    p = copy.deepcopy(EMPTY)
    p.update(name="test board", mode="board", bodies=geometry.read_step(folder / "board.step", folder / "geom"), environment=dict(ground_ambient_C=air_C))
    for b in p["bodies"]:
        b.update(role="pcb", material="fr4") if b["name"] == "PCB" else b.update(role="component", material="emc")
    p["components"] = [dict(id="U1", name="U1", body=next(b["id"] for b in p["bodies"] if b["role"] == "component"), type="generic", tj_max=150)]
    p["pcb"] = dict(copper_um=copper_um, dielectric_mm=dielectric_mm, plating_um=25)
    p["fab"] = fabrication.analyse(folder / "fab")[0]
    p["fab"]["align"] = dict(swap=False, flip_u=False, flip_v=False, confirmed=True)      # one part alone cannot show the orientation
    return p


def solve(folder, part, **kw):
    """(θJA, rise of the board 1 mm beside the package along a lead per watt, share of the heat that enters the board, heat balance error)"""
    p = jedec(folder, part, **kw)
    prep = Prepared(p, folder / "geom")
    model = prep.thermal()
    env = prep.ground_env()
    T = model.steady(env)
    c, g = prep.components[0]["thermal"], prep.grid
    tj = T[model.junction[0]]
    x, y = AT[0], AT[1] - part["size"][1] / 2 - 1.0
    k = g.index[0, np.argmin(np.abs(g.y - y)), np.argmin(np.abs(g.x - x))] + prep.tmesh.first
    into = (tj - np.average(T[c.board_nodes], weights=c.board_weights)) / c.r_board
    return (tj - env.ambient) / c.power, (T[k] - env.ambient) / c.power, into / c.power, model.balance_error


def test_the_six_pin_package_reads_its_stated_theta_ja(tmp_path):
    """7 % low with the planes 0.25 mm below the traces, 1 % low with 0.5 mm: the range the standard allows."""
    near, far = (solve(tmp_path / str(gap), DDC, gap_mm=gap) for gap in (0.25, 0.5))
    assert near[3] < 1e-3 and far[3] < 1e-3                 # energy balance
    assert near[0] < far[0] and near[0] == pytest.approx(DDC["theta_ja"], rel=0.12) and far[0] == pytest.approx(DDC["theta_ja"], rel=0.06)


def test_the_five_pin_package_fits_only_a_board_without_planes(tmp_path):
    """The table does not name its board. With planes the answer is 38 % below the stated 188.2, without them 4 % above. The stated board
    share, θJA - ψJB, is 148 K/W here and 75 for the six-pin package of the same size: one board cannot give both."""
    whole, bare = solve(tmp_path / "a", DBV), solve(tmp_path / "b", DBV, planes=False)
    assert whole[0] < DBV["theta_ja"] and bare[0] == pytest.approx(DBV["theta_ja"], rel=0.08)
    assert whole[0] == pytest.approx(116, rel=0.05)         # the error is known and written down, not tuned away


# Shen et al., "Thermal Modeling and Design Optimization of PCB Vias and Pads", IEEE Trans. Power Electronics 35(1), 2020, Fig. 24: a DPAK
# diode on a square copper pad, infrared camera on the case. Pad mm: (°C at 1 W, air °C). θJC 2.47 to the pad and 44.12 to the top (Fig. 19).
MEASURED = {(7.8, 8.4): (116.0, 26.6), (13.0, 14.0): (96.0, 26.7), (18.2, 19.6): (76.2, 26.2), (26.0, 28.0): (66.6, 26.9)}


@pytest.mark.parametrize("pad", list(MEASURED))
def test_against_measured_diodes_on_copper_pads(tmp_path, pad):
    """Two 70 um layers. Not stated, taken here: the board is 40 mm square (50 for the largest pad, both scaled from the photograph), 1.6 mm
    thick, the pad is on both sides without vias, and the air around it is free. The answer is up to 18 % low; it is not tuned."""
    measured, air_C = MEASURED[pad]
    size = 50.0 if pad[0] == 26 else 40.0
    copper = [("rect", size / 2, size / 2, *pad)]
    sample.write_fab(tmp_path / "fab", (0, 0, size, size), [copper, copper], ([("rect", size / 2, size / 2, 5.8, 6.2)], []), [(1, 1, 0.3)])
    p = project(tmp_path, (size, size), (6.6, 6.8, 2.3), (0, 0), air_C, [70, 70], [1.46])
    p["components"][0].update(watts=1.0, theta_jc=44.12, theta_jc_bot=2.47)
    prep = Prepared(p, tmp_path / "geom")
    model = prep.thermal()
    T = model.steady(prep.ground_env())
    c = prep.components[0]["thermal"]
    case = np.average(T[c.top_nodes], weights=c.top_weights)
    assert -0.22 < (case - air_C) / (measured - air_C) - 1 < 0.05
