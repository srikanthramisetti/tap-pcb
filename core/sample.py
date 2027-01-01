"""The tutorial project: a small avionics board on a sled inside an aluminium airframe tube.

Geometry is generated with CadQuery, written to STEP and imported like any user file.
"""
from pathlib import Path

from . import fabrication, geometry
from .project import EMPTY

# name: (role, material, size (x, y, z) mm, centre)
BOARD_Y = -10.5  # underside of the PCB
PARTS = {
    "U1 buck": ((8, 1.2, 8), (-16, -28)),
    "U2 LDO": ((6.5, 1.6, 3.5), (14, -26)),
    "Q1 pyro FET": ((6, 1.0, 5), (18, 24)),
    "U3 MCU": ((12, 1.4, 12), (-6, 6)),
    "R1 shunt": ((6.3, 0.6, 3.2), (2, 30)),
}
BOLTS = [(x, z) for x in (-30, 30) for z in (-40, 40)]


def write_step(path):
    import cadquery as cq

    def box(size, centre):
        return cq.Workplane("XY").box(*size).translate(centre)

    bore = cq.Workplane("XY").circle(47).extrude(160).translate((0, 0, -80))
    tube = cq.Workplane("XY").circle(49).circle(47).extrude(160).translate((0, 0, -80))
    sled = box((100, 3, 110), (0, -20, 0)).intersect(bore)
    assy = cq.Assembly(name="sample")
    assy.add(tube, name="airframe tube")
    assy.add(sled, name="avionics sled")
    assy.add(box((70, 1.6, 90), (0, BOARD_Y + 0.8, 0)), name="PCB")
    for i, (x, z) in enumerate(BOLTS, 1):
        standoff = cq.Workplane("XZ").circle(3).circle(1.6).extrude(8).translate((x, BOARD_Y, z))
        assy.add(standoff, name=f"standoff {i}")
    for name, ((sx, sy, sz), (x, z)) in PARTS.items():
        assy.add(box((sx, sy, sz), (x, BOARD_Y + 1.6 + sy / 2, z)), name=name)
    assy.export(str(path))


def gerber(function, shapes):
    """One Gerber X2 file. shapes: ("rect", x, y, w, h), ("disc", x, y, d), ("line", x1, y1, x2, y2, width) or ("clear", shape)."""
    apertures, body = {}, []
    num = lambda v: str(int(round(v * 1e6)))
    ap = lambda text: apertures.setdefault(text, 10 + len(apertures))
    for s in shapes:
        dark, s = (False, s[1]) if s[0] == "clear" else (True, s)
        body.append("%LPD*%" if dark else "%LPC*%")
        if s[0] == "line":
            body += [f"D{ap(f'C,{s[5]:.4f}')}*", f"X{num(s[1])}Y{num(s[2])}D02*", f"X{num(s[3])}Y{num(s[4])}D01*"]
        else:
            body += [f"D{ap(f'R,{s[3]:.4f}X{s[4]:.4f}' if s[0] == 'rect' else f'C,{s[3]:.4f}')}*", f"X{num(s[1])}Y{num(s[2])}D03*"]
    head = [f"%TF.FileFunction,{function}*%", "%FSLAX46Y46*%", "%MOMM*%", *(f"%ADD{n}{a}*%" for a, n in apertures.items()), "G01*"]
    return "\n".join([*head, *body, "M02*"]) + "\n"


def drill(hits, plated=True, layers=4):
    """One Excellon file: hits are (x, y, diameter) in mm."""
    sizes = sorted({h[2] for h in hits})
    out = ["M48", f"; #@! TF.FileFunction,{'Plated' if plated else 'NonPlated'},1,{layers},{'PTH' if plated else 'NPTH'}", "FMAT,2", "METRIC",
           *(f"T{i + 1}C{d:.3f}" for i, d in enumerate(sizes)), "%", "G90", "G05"]
    for i, d in enumerate(sizes):
        out += [f"T{i + 1}", *(f"X{x:.4f}Y{y:.4f}" for x, y, dd in hits if dd == d)]
    return "\n".join([*out, "M30"]) + "\n"


def write_fab(folder, box, copper, mask, hits, bare=(), paste=None):
    """A fabrication set: box (x0, y0, x1, y1); copper: shapes per layer from the top; mask: (top openings, bottom openings)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    x0, y0, x1, y1 = box
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    n = len(copper)
    files = {"board-Edge_Cuts.gm1": gerber("Profile,NP", [("line", *a, *b, 0.1) for a, b in zip(corners, corners[1:])])}
    for i, shapes in enumerate(copper):
        name = "F_Cu.gtl" if i == 0 else "B_Cu.gbl" if i == n - 1 else f"In{i}_Cu.g{i}"
        files["board-" + name] = gerber(f"Copper,L{i + 1},{'Top' if i == 0 else 'Bot' if i == n - 1 else 'Inr'}", shapes)
    for side, name, shapes in (("Top", "F_Mask.gts", mask[0]), ("Bot", "B_Mask.gbs", mask[1])):
        files["board-" + name] = gerber(f"Soldermask,{side}", shapes)
        files["board-" + name.replace("Mask.gts", "Paste.gtp").replace("Mask.gbs", "Paste.gbp")] = gerber(f"Paste,{side}", shapes)
    if hits:
        files["board-PTH.drl"] = drill(hits, True, n)
    if bare:
        files["board-NPTH.drl"] = drill(bare, False, n)
    for name, text in files.items():
        (folder / name).write_text(text, encoding="ascii")


CENTRE = (100.0, 100.0)     # Gerber position of the sample board's centre


def fab(folder):
    """Copper of the sample board: pads and short pours on top, a ground plane, a split supply plane, a ground pour at the bottom."""
    from .solder import layout

    at = lambda x, z: (CENTRE[0] + x, CENTRE[1] - z)        # the board is seen from above: +z points down the page
    x0, y0, x1, y1 = box = (CENTRE[0] - 35, CENTRE[1] - 45, CENTRE[0] + 35, CENTRE[1] + 45)
    packages = {"U1 buck": dict(type="leadless", n_per_side=4, pad_d=0.6), "U2 LDO": dict(type="leaded", n_per_side=3, pad_d=0.8),
                "Q1 pyro FET": dict(type="leadless", n_per_side=3, pad_d=0.7), "U3 MCU": dict(type="bga", nx=10, ny=10, pitch=1.0, pad_d=0.45),
                "R1 shunt": dict(type="chip", pad_d=1.2)}
    top, pads, vias = [], [], []
    for name, ((sx, _, sz), (x, z)) in PARTS.items():
        pts, _, _ = layout(packages[name], sx, sz)
        d = packages[name]["pad_d"]
        cx, cy = at(x, z)
        for du, dv in {(round(a, 4), round(b, 4)) for a, b in pts}:
            pads.append(("rect", cx + du, cy - dv, d, d))
        if packages[name]["type"] == "leadless":            # a bottom pad with vias to the ground plane
            pads.append(("rect", cx, cy, sx * 0.55, sz * 0.55))
            vias += [(cx + i * 1.0, cy + j * 1.0, 0.3) for i in (-1, 0, 1) for j in (-1, 0, 1)]
        elif packages[name]["type"] == "leaded":            # its tab side sits on a pour
            top.append(("rect", cx, cy - sz / 2 - 2, sx + 4, 5))
            vias += [(cx + i * 1.5, cy - sz / 2 - 3, 0.3) for i in (-2, -1, 0, 1, 2)]
        elif packages[name]["type"] == "bga":
            vias += [(cx + (i - 4) * 1.0, cy + (j - 4) * 1.0, 0.3) for i in range(0, 9, 2) for j in range(0, 9, 2)]
    (bx, by), (lx, ly), (rx, ry) = at(-16, -28), at(14, -26), at(2, 30)
    top += [("line", bx + 4, by, lx - 4, ly, 1.5), ("line", rx, ry, rx - 25, ry, 2.5), ("line", rx, ry, rx + 12, ry, 2.5), ("line", *at(18, 20), *at(18, 10), 2.0)]
    bolts = [(*at(x, z), 3.2) for x, z in BOLTS]
    plane = [("rect", *CENTRE, 69, 89)]
    rings = [("clear", ("disc", x, y, 5.0)) for x, y, _ in bolts]
    power = [*plane, ("clear", ("line", x0, CENTRE[1] + 5, x1, CENTRE[1] + 5, 0.5)), *(("clear", ("disc", x, y, 0.8)) for x, y, _ in vias), *rings]
    write_fab(folder, box, [[*top, *pads, *(("disc", x, y, 0.6) for x, y, _ in vias)], [*plane, *rings], power, [*plane, *rings]], (pads, []), vias, bolts)


STACK = dict(copper_um=[35, 35, 35, 35], dielectric_mm=[0.2, 1.06, 0.2], plating_um=25, source={"all": "sample value"})


def project(geom_dir):
    """Import the sample geometry into geom_dir and return the filled-in project."""
    import copy

    geom_dir = Path(geom_dir)
    geom_dir.mkdir(parents=True, exist_ok=True)
    step = geom_dir / "sample.step"
    write_step(step)
    bodies = geometry.read_step(step, geom_dir)
    for b in bodies:
        name = b["name"]
        role, material = ("component", "emc")
        if "tube" in name:
            role, material = "structure", "al_anodized"
        elif "sled" in name:
            role, material = "structure", "al6061"
        elif "standoff" in name:
            role, material = "standoff", "al6061"
        elif name == "PCB":
            role, material = "pcb", "fr4"
        elif name.startswith("R1"):
            material = "alumina"
        b.update(role=role, material=material)
    body = {b["name"]: b["id"] for b in bodies}
    src = "sample value, not from a datasheet"

    def part(name, **kw):
        return dict(id=name.split()[0], body=body[name], name=name, source=src, **kw)

    p = copy.deepcopy(EMPTY)
    p.update(name="Sample avionics bay", bodies=bodies)
    p["components"] = [
        part("U1 buck", type="buck", vin=8.0, vout=5.0, iload=1.2, efficiency=0.88, theta_jc=12, theta_jb=9,
             theta_ja=42, tj_max=125, package={"type": "leadless", "n_per_side": 4, "pad_d": 0.6, "standoff_h": 0.075}),
        part("U2 LDO", type="ldo", vin=5.0, vout=3.3, iload=0.35, iq_mA=5, theta_jc=15, theta_jb=12, theta_ja=62,
             tj_max=125, package={"type": "leaded", "n_per_side": 3, "pad_d": 0.8, "standoff_h": 0.12,
                                  "lead_stiffness": 80}),
        part("Q1 pyro FET", type="mosfet", iload=1.0, rds_on_mOhm=18, rds_tc_pct=0.4, theta_jc=4, theta_jb=8,
             tj_max=150, package={"type": "leadless", "n_per_side": 3, "pad_d": 0.7, "standoff_h": 0.08}),
        part("U3 MCU", type="generic", watts=0.45, theta_ja=40, theta_jc=14, theta_jb=22, tj_max=105,
             package={"type": "bga", "nx": 10, "ny": 10, "pitch": 1.0, "pad_d": 0.45, "standoff_h": 0.3}),
        part("R1 shunt", type="resistor", iload=3.0, resistance_ohm=0.05, theta_jb=25, tj_max=155,
             package={"type": "chip", "pad_d": 1.2, "standoff_h": 0.075}),
    ]
    p["connections"] = [dict(id=f"B{i}", name=f"M3 bolt {i}", pos=[x, BOARD_Y + 1.6, z], size="M3", torque_Nm=0.5,
                             washer_od_mm=6, interface="bolted", roughness_um=1.6,
                             standoff={"material": "al6061", "length_mm": 8, "od_mm": 6, "id_mm": 3.2})
                        for i, (x, z) in enumerate(BOLTS, 1)]
    # time, altitude, outside air, airframe skin, acceleration in g
    rows = [(0, 0, 35, 40, 1), (3, 150, 34, 45, 8), (8, 800, 30, 85, 0.3), (25, 3000, 15, 95, 0.05),
            (40, 2600, 17, 70, 1), (120, 900, 27, 50, 1), (240, 0, 35, 42, 1), (600, 0, 35, 40, 1)]
    p["environment"] = dict(cavity="sealed", ground_ambient_C=35, flights=10, vent_flow_lps=0.5,
                            cycle={"on_s": 900, "off_s": 900, "cycles": 500},
                            profile=[dict(t_s=t, alt_m=a, ambient_C=amb, skin_C=skin, accel_g=g)
                                     for t, a, amb, skin, g in rows])
    p["power"] = dict(
        battery={"series": 2, "parallel": 1, "capacity_mAh": 450, "soc": 0.6, "r0_mohm": 45,
                 "rc": [{"r_mohm": 20, "c_F": 40}], "temp_C": 5},
        harness={"awg": 22, "length_m": 0.6, "inductance_uH": 0.8, "connector_mohm": 30, "fuse_mohm": 25},
        capacitor={"uF": 470, "esr_mohm": 60},
        regulators=[dict(name="U1 buck 5V", type="buck", vout=5.0, iload=1.2, efficiency=0.88, uvlo_rising=6.5,
                         uvlo_falling=6.1, restart_ms=2, branch_mohm=15)],
        pyros=[dict(name="Drogue", mode="resistance", resistance_ohm=1.1, line_mohm=150, t_fire_ms=20, duration_ms=50),
               dict(name="Main", mode="resistance", resistance_ohm=1.1, line_mohm=150, t_fire_ms=150, duration_ms=50)])
    fab(geom_dir.parent / "fab")
    p["pcb"] = copy.deepcopy(STACK)
    p["fab"] = fabrication.analyse(geom_dir.parent / "fab")[0]
    p["solver"] = {"mesh_mm": 4.0, "dt_s": 2.0}
    return p


def board(geom_dir):
    """The same board without its rocket, for PCB only mode: supply -> U1 buck 5 V -> U2 LDO 3.3 V, R1 in the supply line, Q1 fires a pyro."""
    p = project(geom_dir)
    p.update(name="Sample board", mode="board", bodies=[b for b in p["bodies"] if b["role"] in ("pcb", "component")], connections=[], power={}, environment=dict(ground_ambient_C=40))
    for c in p["components"]:
        for k in ("vin", "iload"):
            c.pop(k, None)
    p["components"][0].update(iout_max=6.0, efficiency_min=0.86)
    p["components"][1].update(iout_max=1.0)
    p["load"] = dict(supply=dict(v_min=6.5, v_max=8.4, i_max=10.0), fed_by={"U2": "U1"}, carries={"R1": "supply"}, outputs=[
        dict(id="o5", name="5 V rail", **{"from": "U1"}, amps=1.2), dict(id="o3", name="3.3 V rail", **{"from": "U2"}, amps=0.3),
        dict(id="oP", name="Drogue", **{"from": "supply"}, amps=5.0, pulse_ms=50, driver="Q1")])
    return p
