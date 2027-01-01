"""How much of the rocket a run simulates.

A scope is a slab of the rocket between two planes across its long axis. The board (PCB, parts, standoffs, bolts) is always
in. An airframe part that crosses a plane is cut there (geometry.build intersects it with the slab), and the cut face is held
at the environment temperature, or at the temperature a whole-rocket run found there. Parts entirely outside are left out.
"""
import numpy as np

from . import geometry, simulate

KINDS = ("avionics", "payload", "whole", "custom")
DEFAULT = {"kind": "avionics", "margin_mm": 50.0, "cut_thermal": "environment"}
COARSE = 2.0            # airframe farther than the margin from the board is meshed this many times coarser
TOL = 0.01              # mm: a part reaching less than this past a plane is not cut


def settings(project):
    """The scope settings with defaults, every value checked: the page sends them and a bad one must not stop a run."""
    s = {**DEFAULT, **(project.get("scope") or {})}
    pair = lambda v: [float(v[0]), float(v[1])] if isinstance(v, (list, tuple)) and len(v) == 2 else None
    try:
        margin = max(float(s.get("margin_mm")), 0.0)
    except (TypeError, ValueError):
        margin = DEFAULT["margin_mm"]
    try:
        planes, payload = pair(s.get("planes")), pair(s.get("payload"))
    except (TypeError, ValueError):
        planes = payload = None
    ticks = s.get("ticks") if isinstance(s.get("ticks"), dict) else {}
    return dict(kind=s["kind"] if s.get("kind") in KINDS else DEFAULT["kind"], margin_mm=margin, planes=planes, payload=payload,
                ticks={str(k): bool(v) for k, v in ticks.items()},
                cut_thermal="coarse" if s.get("cut_thermal") == "coarse" else "environment")


def world_boxes(project):
    """id -> (lo, hi) world bounding box in mm, after placement."""
    mats = geometry.body_matrices(project)
    out = {}
    for b in project["bodies"]:
        lo, hi = np.array(b["bbox"], float)
        corners = np.array([[x, y, z, 1.0] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
        w = (mats[b["id"]] @ corners.T).T[:, :3]
        out[b["id"]] = (w.min(0), w.max(0))
    return out


def _board(b):
    return b.get("role") in geometry.BOARD_GROUP


def _bulkheads(project, boxes, k, centre):
    """Plates across the axis nearest below and above the board: the walls of the section it sits in."""
    frame = [b for b in project["bodies"] if not _board(b)]
    lo = np.min([boxes[b["id"]][0] for b in frame], axis=0)
    hi = np.max([boxes[b["id"]][1] for b in frame], axis=0)
    cross = np.delete(hi - lo, k)
    below, above = None, None
    for b in frame:
        a, z = boxes[b["id"]]
        ext = z - a
        if ext[k] > 0.1 * np.delete(ext, k).min() or np.any(np.delete(ext, k) < 0.5 * cross):
            continue
        if z[k] <= centre and (below is None or z[k] > below[1]):
            below = (a[k], z[k])
        if a[k] >= centre and (above is None or a[k] < above[0]):
            above = (a[k], z[k])
    return (below[0] if below else lo[k]), (above[1] if above else hi[k])


def plan(project):
    """Everything the page and the run need to know about the chosen scope, from bounding boxes only (milliseconds).

    Returns dict(kind, axis, lo, hi, extent, regions {kind: [lo, hi]}, included, clipped, coarse, excluded, notes)."""
    s = settings(project)
    bodies = project["bodies"]
    kind = s["kind"]
    if not bodies:
        return dict(kind=kind, axis=2, lo=0.0, hi=0.0, extent=[0.0, 0.0], regions={}, included=[], clipped=[], coarse=[],
                    excluded=[], frame=False, notes=[])
    boxes = world_boxes(project)
    frame = [b for b in bodies if not _board(b)]
    every_lo = np.min([v[0] for v in boxes.values()], axis=0)
    every_hi = np.max([v[1] for v in boxes.values()], axis=0)
    k = int(np.argmax((np.max([boxes[b["id"]][1] for b in frame], axis=0) - np.min([boxes[b["id"]][0] for b in frame], axis=0))
                      if frame else every_hi - every_lo))
    extent = [float(every_lo[k]), float(every_hi[k])]
    board = [boxes[b["id"]] for b in bodies if _board(b)] or list(boxes.values())
    b_lo, b_hi = min(v[0][k] for v in board), max(v[1][k] for v in board)
    margin = s["margin_mm"]
    clamp = lambda a, z: [float(max(min(a, z), extent[0])), float(min(max(a, z), extent[1]))]
    named = [b for b in frame if any(w in b["name"].lower() for w in ("payload", "avionics", "e-bay", "ebay"))]
    if named:
        proposed = [min(boxes[b["id"]][0][k] for b in named), max(boxes[b["id"]][1][k] for b in named)]
    elif frame:
        proposed = list(_bulkheads(project, boxes, k, (b_lo + b_hi) / 2))
    else:
        proposed = extent
    regions = dict(avionics=clamp(b_lo - margin, b_hi + margin), payload=clamp(*(s["payload"] or proposed)), whole=extent)
    regions["custom"] = clamp(*(s["planes"] or regions["avionics"]))
    lo, hi = regions[kind]
    ticks = s["ticks"] if kind == "custom" else {}
    near_lo = np.min([v[0] for v in board], axis=0)
    near_hi = np.max([v[1] for v in board], axis=0)
    included, clipped, excluded, coarse = [], [], [], []
    for b in bodies:
        a, z = boxes[b["id"]]
        if _board(b):
            included.append(b["id"])
            continue
        inside = z[k] > lo + TOL and a[k] < hi - TOL
        forced = ticks.get(b["id"])
        if forced is False or (forced is None and not inside):
            excluded.append(b["id"])
            continue
        included.append(b["id"])
        if forced is None and kind != "whole" and (a[k] < lo - TOL or z[k] > hi + TOL):
            clipped.append(b["id"])
        gap = np.linalg.norm(np.maximum(0, np.maximum(near_lo - z, a - near_hi)))
        if gap > margin:
            coarse.append(b["id"])
    names = {b["id"]: b["name"] for b in bodies}
    notes = []
    if kind != "whole" and frame:
        notes.append(f"Airframe outside {lo:.0f} to {hi:.0f} mm along {'XYZ'[k]} is left out: {len(excluded)} parts.")
        if clipped:
            how = ("held at the temperature the last whole-rocket run found there" if s["cut_thermal"] == "coarse"
                   else "held at the air temperature (ground ambient; in flight the profile's skin or ambient temperature)")
            notes.append(f"{len(clipped)} parts are cut at those planes; the cut faces are {how}.")
    if coarse:
        notes.append(f"{len(coarse)} airframe parts more than {margin:.0f} mm from the board are meshed {COARSE:g} times coarser.")
    notes.append("Structural: the airframe is not part of the structural model in any scope. The board is held at its fasteners, "
                 "which move with the mean temperature of the airframe in scope; there is no full-airframe structural response.")
    return dict(kind=kind, axis=k, lo=float(lo), hi=float(hi), extent=extent, regions=regions, included=included,
                clipped=clipped, coarse=coarse, excluded=excluded, frame=bool(frame), notes=notes,
                margin_mm=margin, excluded_names=[names[i] for i in excluded][:40])


def cut(project, coarse_temps=None):
    """-> (project to simulate, plan). The project keeps only the bodies in scope; project["cut"] tells geometry.build which
    to cut and Prepared where the cut faces are. coarse_temps: {"<body id> lo|hi": °C} from a whole-rocket run (see coarse_temps), for cut_thermal='coarse'."""
    p = plan(project)
    keep = set(p["included"])
    s = settings(project)
    bodies = []
    for b in project["bodies"]:
        if b["id"] not in keep:
            continue
        if b["id"] in p["coarse"] and not b.get("mesh_mm"):
            b = {**b, "mesh_mm": COARSE * float(simulate.solver_settings(project)["mesh_mm"])}
        bodies.append(b)
    out = {**project, "bodies": bodies,
           "components": [c for c in project.get("components", []) if c.get("body") is None or c["body"] in keep]}
    if p["frame"]:
        out["long_axis"] = p["axis"]        # read by Prepared.up: the parts left in scope may no longer show it
    if p["clipped"] or p["coarse"]:
        temps = coarse_temps if s["cut_thermal"] == "coarse" and coarse_temps else {}
        out["cut"] = dict(axis=p["axis"], lo=p["lo"], hi=p["hi"], bodies=p["clipped"], coarse=bool(p["coarse"]),
                          temps={i: float(t) for i, t in temps.items() if i.split()[0] in keep})
    return out, p


def coarse_temps(field, project):
    """{"<body id> lo|hi": °C}: the steady temperature a whole-rocket run found on each part where this scope cuts it.

    field: dict(positions (n,3) mm, steady (n,), body_ids [id per vertex]) from that run's surface. The mean over the
    part's surface within 3 mm of the plane; a part with no surface there takes its nearest point."""
    p = plan(project)
    if not field or not p["clipped"]:
        return {}
    pos, T, ids = np.asarray(field["positions"]), np.asarray(field["steady"]), np.asarray(field["body_ids"])
    out = {}
    for b in p["clipped"]:
        mine = ids == b
        if not mine.any():
            continue
        x = pos[mine, p["axis"]]
        for name in ("lo", "hi"):
            d = np.abs(x - p[name])
            near = d < 3.0
            out[f"{b} {name}"] = float(T[mine][near].mean() if near.any() else T[mine][np.argmin(d)])
    return out
