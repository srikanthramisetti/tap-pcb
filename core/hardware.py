"""Mounting holes from drill data, and bolts placed in them. Dimensions come from data/fasteners.json."""
import numpy as np

from . import copper, data

TOL = 0.25      # mm: a hole is taken as a clearance hole for a size when its drill is this close to the ISO 273 value
MIN_D = 2.2     # shortcut: drill hits narrower than this are never mounting holes; a plated hit under 3 mm is treated as a via pad


def catalog():
    return data("fasteners")["sizes"]


def detect(holes):
    """Mounting-hole candidates: [{index, x, y, d, size or None}] from the drill hits (Gerber mm)."""
    cat = catalog()
    out = []
    for i, h in enumerate(holes):
        if h["d"] < MIN_D or h.get("plated") is True and h["d"] < 3.0:
            continue
        size = next((s for s, v in cat.items() if abs(v["clearance_hole"] - h["d"]) <= TOL), None)
        out.append(dict(index=i, x=h["x"], y=h["y"], d=h["d"], size=size, plated=h.get("plated")))
    return out


def to_board(project, x, y, folder):
    """CAD position (mm, unplaced board frame) of a Gerber point on the back face of the PCB body."""
    pcb = next(b for b in project["bodies"] if b.get("role") == "pcb")
    box = np.array(pcb["bbox"], float)
    na, ua, va, _ = copper.frame(project)
    at = copper.placement(project, folder)
    if at is None:
        raise ValueError("The board outline is missing: import the profile Gerber first")
    u, v = copper.to_cad(project["fab"]["outline"], at["cfg"])((x, y))
    c = box.mean(0)
    pos = c.copy()
    pos[ua], pos[va] = c[ua] + u, c[va] + v
    pos[na] = box[0][na]
    return [round(float(t), 3) for t in pos]


def bolts(project, folder, size=None, indices=None):
    """New connection records for the detected holes (all of them, or the given indices). size overrides the detected one."""
    cat = catalog()
    holes = detect(project["fab"]["holes"])
    made = []
    for h in holes:
        if indices is not None and h["index"] not in indices:
            continue
        s = size or h["size"]
        if s not in cat:
            continue
        v = cat[s]
        made.append(dict(id=f"H{h['index']}", name=f"{s} bolt at hole {h['index']}", pos=to_board(project, h["x"], h["y"], folder), size=s,
                         torque_Nm=0.0, washer_od_mm=v["washer_od"], interface="bolted", roughness_um=1.6, from_hole=h["index"],
                         standoff=dict(material="al6061", length_mm=8, od_mm=v["washer_od"], id_mm=v["clearance_hole"])))
    return made
