"""The board as it is made: Gerber copper, drill hits and the fab stack-up -> a layered conduction grid.

No copper is assumed or averaged. Each copper layer is drawn as a bitmap, and each grid cell joins its four neighbours through the
copper that really connects them: the pixel rows between two cell centres act side by side, the pixels of a row one after the other, so a
gap in the copper is a gap in the grid. Plated barrels join the layers where they are drilled. Whatever is missing for this is asked
for (`problems`); nothing is filled in.

Gerber x, y are millimetres seen from the top of the board. u, v are the two CAD axes along the board, from its centre.
"""
import itertools
from pathlib import Path

import numpy as np
import scipy.sparse as sp

from . import fabrication

FINE_MM = 0.15           # cell size under and around parts that make heat; checked by halving it (tests/test_copper.py)
COARSE_MM = 0.5
CELLS_ACROSS = 20        # cells across the short side of a part that makes heat
MARGIN_MM = 2.0          # the fine cells reach this far past such a part
MAX_CELLS = 400_000      # shortcut: more unknowns than this take too long for the load search; the cells grow instead, and the results say so
SHEET_MM = 0.7           # a dielectric thicker than this is split, so heat can also spread inside it
PX_PER_MM = 32.0
MAX_PX = 2600
LEAD_MM = 0.25           # pads reach out from under a part for the solder fillet: this much beside it still counts as under it
FILLED_MM = 1.5          # plated holes up to this size are vias and pin holes
SCORE_PX = 5.0           # bitmap for finding the orientation
FIT_MIN, FIT_LEAD = 0.5, 0.1     # share of the solder paste that must lie under parts, and its lead over the second-best orientation
SIZE_TOL_MM = 1.0
VIEW_PX = 420          # pixels of a layer picture along the longer side of the board
ARROWS = 44             # heat flow arrows along the longer side

_read, _placed = {}, {}


def _signature(folder, overrides):
    folder = Path(folder)
    if not folder.is_dir():
        return None
    files = tuple(sorted((p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in folder.iterdir() if p.is_file()))
    return (str(folder), files, repr(sorted((overrides or {}).items()))) if files else None


def read(folder, overrides=None):
    """(record, parsed layers) of a fabrication folder. Kept until a file changes: parsing takes seconds."""
    key = _signature(folder, overrides)
    if key is None:
        raise FileNotFoundError("no fabrication files")
    if key not in _read:
        while len(_read) > 1:
            _read.pop(next(iter(_read)))
        _read[key] = fabrication.analyse(folder, overrides)[:2]
    return _read[key]


def raster(box, scale):
    r = fabrication.Raster(box)
    r.scale = scale
    r.w, r.h = (max(int(np.ceil((box[i + 2] - box[i]) * scale - 1e-6)), 2) for i in (0, 1))
    return r


def copper_layers(rec, parsed):
    order = {"top": 0, "inner": 1, "bottom": 2}
    return sorted((l for l in rec["layers"] if l["kind"] == "copper" and l["file"] in parsed), key=lambda l: (order.get(l["side"], 1), l["order"] or 0))


def drawn(rec, parsed, kind, side, r):
    """The union of the layers of one kind and side, or None when there is none."""
    got = [fabrication.draw(parsed[l["file"]], r) for l in rec["layers"] if l["kind"] == kind and l["side"] == side and l["file"] in parsed]
    return np.any(got, axis=0) if got else None


# ---------- where the copper lies on the STEP board ----------

def frame(project):
    """(normal axis, u axis, v axis, box) of the PCB body in CAD millimetres, or None."""
    pcb = next((b for b in project.get("bodies", []) if b.get("role") == "pcb"), None)
    if pcb is None:
        return None
    box = np.array(pcb["bbox"], float)
    na = int(np.argmin(box[1] - box[0]))
    return (na, *[a for a in range(3) if a != na], box)


def matrix(cfg):
    """(u, v) -> (x, y) without the shift: the eight ways a rectangle fits on itself."""
    return np.diag([-1.0 if cfg.get("flip_u") else 1.0, -1.0 if cfg.get("flip_v") else 1.0]) @ (np.array([[0.0, 1.0], [1.0, 0.0]]) if cfg.get("swap") else np.eye(2))


def to_gerber(box, cfg):
    """Function from (u, v) mm to Gerber (x, y) mm. The centres match unless the user shifted the copper."""
    A, c = matrix(cfg), np.array([(box[0] + box[2]) / 2 + float(cfg.get("du") or 0), (box[1] + box[3]) / 2 + float(cfg.get("dv") or 0)])
    return lambda uv: np.asarray(uv, float) @ A.T + c


def to_cad(box, cfg):
    A, c = matrix(cfg), np.array([(box[0] + box[2]) / 2 + float(cfg.get("du") or 0), (box[1] + box[3]) / 2 + float(cfg.get("dv") or 0)])
    return lambda xy: (np.asarray(xy, float) - c) @ A


def top_side(cfg, na):
    """+1 when the top copper lies on the +normal side of the CAD board. Seen from the top, Gerber x, y are right-handed."""
    hand = -1.0 if na == 1 else 1.0         # x cross z points along -y
    return float(np.sign(np.linalg.det(matrix(cfg)))) * hand


def placement(project, folder):
    """How the Gerber copper sits on the STEP board: dict(cfg, top, score, second, by, problems).

    Of the eight orientations that match the size, the one that puts the solder paste under the parts is taken. The user can set it by
    hand (project["fab"]["align"]) and confirm it, which also settles boards without paste or without 3D parts."""
    rec, parsed = read(folder, (project.get("fab") or {}).get("overrides"))
    fr, box, user = frame(project), rec["outline"], (project.get("fab") or {}).get("align") or {}
    if fr is None or not box:
        return None
    na, ua, va, pbox = fr
    mid, half = pbox.mean(0), pbox[1][na] - pbox.mean(0)[na]
    parts = [np.array(b["bbox"], float) - mid for b in project["bodies"] if b.get("role") == "component"]
    key = (id(rec), pbox.tobytes(), b"".join(p.tobytes() for p in parts), repr(sorted(user.items())))
    if key in _placed:
        return _placed[key]
    size = pbox[1] - pbox[0]
    w, h = box[2] - box[0], box[3] - box[1]
    r = raster(box, min(SCORE_PX, 1500 / max(w, h)))
    pads, by = {}, "solder paste"
    for side in ("top", "bottom"):
        pads[side] = drawn(rec, parsed, "paste", side, r)
    if not any(p is not None and p.any() for p in pads.values()):
        by = "solder mask openings"
        pads = {side: drawn(rec, parsed, "mask", side, r) for side in pads}
    total = sum(p.sum() for p in pads.values() if p is not None)
    sums = {s: None if p is None else np.pad(np.cumsum(np.cumsum(p, 0), 1), ((1, 0), (1, 0))) for s, p in pads.items()}

    def score(cfg):
        """Share of the paste that lies under (or beside, for leads) a part on the same face."""
        f, top, hit = to_gerber(box, cfg), top_side(cfg, na), 0.0
        for side, p in pads.items():
            if p is None:
                continue
            under = np.zeros_like(p)
            for b in parts:
                if (b[:, na].mean() >= 0) != ((top > 0) == (side == "top")) or np.abs(b[:, na]).min() > half + 0.5:
                    continue
                c = np.array([r.px(*q) for q in f(b[:, [ua, va]])])
                lo, hi = np.maximum(np.round(c.min(0)).astype(int), 0), np.maximum(np.round(c.max(0)).astype(int), 0)
                under[lo[1]:hi[1], lo[0]:hi[0]] = True
            hit += (p & under).sum()
        return hit / max(total, 1)

    fits = lambda cfg: np.abs(np.abs(np.array([w, h]) @ matrix(cfg)) - size[[ua, va]]).max()
    shift = dict(du=float(user.get("du") or 0), dv=float(user.get("dv") or 0))
    all8 = [dict(swap=s, flip_u=a, flip_v=b, **shift) for s, a, b in itertools.product((False, True), repeat=3)]
    msgs, orient = [], [k for k in ("swap", "flip_u", "flip_v") if user.get(k) is not None]
    able = [c for c in all8 if fits(c) <= SIZE_TOL_MM]
    if not able:
        msgs.append(f"The Gerber outline is {w:.1f} × {h:.1f} mm but the STEP board is {size[ua]:.1f} × {size[va]:.1f} mm. They are not the same board, or the units differ, "
                    "or the wrong body has the role PCB.")
    ranked = sorted(((score(c), i) for i, c in enumerate(able or all8)), key=lambda x: (-x[0], x[1]))
    best, second = ranked[0], ranked[1] if len(ranked) > 1 else (0.0, 0)
    cfg = dict((able or all8)[best[1]])
    if orient:
        cfg = {**{k: bool(user.get(k)) for k in ("swap", "flip_u", "flip_v")}, **shift}
    got = score(cfg)
    known = bool(total and parts)
    if able and not user.get("confirmed"):
        look = "Compare the copper with the 3D board (Fab data step, Copper alignment) and press 'The copper fits the board' when it is right."
        if not known:
            msgs.append("The orientation of the copper on the 3D board cannot be checked: "
                        + ("no part is on the board model" if total else "there is no solder paste or solder mask layer") + f". {look}")
        elif got < FIT_MIN:
            msgs.append(f"The copper does not line up with the 3D board: only {got:.0%} of the {by} lies under a part. {look}")
        elif not orient and best[0] - second[0] < FIT_LEAD:
            msgs.append(f"Two orientations of the copper fit the 3D board almost equally well ({best[0]:.0%} and {second[0]:.0%} of the {by} under parts). {look}")
    out = dict(cfg=cfg, top=top_side(cfg, na), score=round(float(got), 3) if known else None, second=round(float(second[0]), 3) if known and not orient else None, by=by, problems=msgs)
    while len(_placed) > 7:
        _placed.pop(next(iter(_placed)))
    _placed[key] = out
    return out


# ---------- what is needed and missing ----------

def stack_of(project, n):
    """(copper thickness m per layer, dielectric thickness m between them, plating m) from the entered stack-up; None where nothing was entered."""
    pcb = project.get("pcb") or {}
    num = lambda v, unit: None if v in (None, "") or float(v) <= 0 else float(v) * unit
    pick = lambda name, count, unit: [num(v, unit) for v in ((pcb.get(name) or []) + [None] * count)[:count]]
    return pick("copper_um", n, 1e-6), pick("dielectric_mm", max(n - 1, 0), 1e-3), num(pcb.get("plating_um"), 1e-6)


def problems(project, folder):
    """Everything that stops the copper from being modelled as it is, in plain words. Empty: heat maps and safe loads may be shown."""
    try:
        rec, parsed = read(folder, (project.get("fab") or {}).get("overrides"))
    except FileNotFoundError:
        listed = (project.get("fab") or {}).get("files")
        return ["The Gerber and drill files are missing" + (f": this project lists {len(listed)} of them, but the files themselves were not saved with it" if listed else "")
                + ". Import every copper layer, the board outline and the drill files (Fab data step). Without them no temperature is calculated."]
    except Exception as e:      # a damaged file must be named, not end the page
        return [f"The fabrication files cannot be read: {type(e).__name__}: {e}. Import them again."]
    out = []
    lost = [l["file"] for l in rec["layers"] if l["kind"] in ("copper", "drill", "outline") and l["file"] not in parsed]
    if lost:
        out.append(f"These fabrication files cannot be read: {', '.join(lost)}. Export them again.")
    layers = copper_layers(rec, parsed)
    n, job = len(layers), rec.get("job") or {}
    if not n:
        out.append("No copper layer was found among the Gerber files. Import them, or set their kind in the layer table.")
    else:
        # How many layers the board has, by every file that says so: the job file, the numbers in the copper files, the depth of the drill hits.
        orders = [l["order"] for l in layers if l["order"]]
        spans = [l["span"][1] for l in rec["layers"] if l["kind"] == "drill" and l.get("span")]
        says = {"The job file says": job.get("layers"), "The copper files are numbered as if": max(orders, default=None), "The drill files say": max(spans, default=None)}
        for side in ("top", "bottom"):
            count = sum(l["side"] == side for l in layers)
            if count != 1 and not (side == "bottom" and n == 1 and max((v or 1 for v in says.values())) == 1):
                out.append(f"The {side} copper layer is missing." if not count else f"{count} files are marked as {side} copper: {', '.join(l['file'] for l in layers if l['side'] == side)}. Correct the layer table.")
        for who, many in says.items():
            if many and (many > n or who.startswith("The job") and many != n):
                lost = [f"L{k}" for k in range(1, many + 1) if k not in orders] if len(orders) == n else []
                out.append(f"{who} the board has {many} copper layers, but {n} were imported ({', '.join(l['name'] for l in layers)})." + (f" Missing: {', '.join(lost)}." if lost else ""))
                break
        else:
            if len(orders) != len(set(orders)):
                out.append(f"Two copper files have the same layer number ({', '.join(map(str, sorted(orders)))}). Correct the layer table.")
    if not rec["outline"]:
        out.append("The board outline is missing. Import the profile (edge cuts) Gerber, or mark it in the layer table.")
    elif any(c["measured_on"] != "board outline" for c in rec["copper"]):
        out.append("The board outline is not a closed line, so the shape of the board is unknown. Close the gap in the edge cuts and export them again.")
    if not (project.get("fab") or {}).get("no_holes"):
        if not any(l["kind"] == "drill" for l in rec["layers"]):
            out.append("The drill files are missing, so the vias are unknown. Import the Excellon files (.drl), or say that the board has no plated holes.")
        elif n > 1 and rec["holes"] and all(h["plated"] is False for h in rec["holes"]):
            out.append("The drill files hold only holes without plating, so the vias are missing. Import the plated drill file (often named PTH), or say that the board has no plated holes.")
    unknown = sorted({h["file"] for h in rec["holes"] if h["plated"] is None})
    if unknown:
        out.append(f"{', '.join(unknown)} does not say whether its holes are plated. Set it in the layer table.")
    if n and rec["outline"]:
        if rec["holes"]:
            x0, y0, x1, y1 = rec["outline"]
            inside = np.mean([x0 - 1 <= h["x"] <= x1 + 1 and y0 - 1 <= h["y"] <= y1 + 1 for h in rec["holes"]])
            if inside < 0.95:
                out.append(f"Only {inside:.0%} of the drill hits lie inside the board outline: the drill files and the Gerber files use different origins or units.")
        at = placement(project, folder)
        if at:
            out += at["problems"]
    if n:
        cu, die, plating = stack_of(project, n)
        gaps = [f"copper thickness of {l['name'].replace('Copper ', 'the ')} layer" for l, t in zip(layers, cu) if t is None]
        gaps += [f"dielectric thickness between copper layers {i + 1} and {i + 2}" for i, t in enumerate(die) if t is None]
        if plating is None and any(h["plated"] is not False for h in rec["holes"]):
            gaps.append("copper plating thickness in the holes")
        if gaps:
            out.append(f"The fab stack-up is incomplete. Gerber files do not hold it, so enter it from your fabricator: {'; '.join(gaps)}.")
    return out


# ---------- the grid ----------

class Grid:
    """Finite volumes: one sheet of cells per copper layer, plus one inside each thick dielectric.

    Unknown k is cell (row, col) of sheet self.sheet[k]. K is its conduction matrix in W/K, C its heat capacity in J/K."""

    def __init__(self, project, folder, k_sheet, k_z, k_cu, rho_cp, rho_cp_cu, hot=(), scale=1.0, limit=MAX_CELLS):
        """hot: Gerber boxes (x0, y0, x1, y1) of parts that make heat. The cells there are a CELLS_ACROSS-th of the part, between
        FINE_MM and COARSE_MM. scale: factor on all cell sizes, to check the answer against a finer grid."""
        rec, parsed = read(folder, (project.get("fab") or {}).get("overrides"))
        self.rec, self.layers = rec, copper_layers(rec, parsed)
        self.box = box = rec["outline"]
        n = len(self.layers)
        self.t_cu, self.t_die, plating = stack_of(project, n)
        self.thickness = sum(self.t_cu) + sum(self.t_die)
        r = self.r = raster(box, min(PX_PER_MM, MAX_PX / max(box[2] - box[0], box[3] - box[1])))
        segs = [s for l in rec["layers"] if l["kind"] == "outline" and l["file"] in parsed for s in fabrication.outline_polyline(parsed[l["file"]])]
        solid = fabrication.board_mask(segs, r)
        solid = np.ones((r.h, r.w), bool) if solid is None else solid
        for h in rec["holes"]:
            # A drilled hole is air. A small plated one stays whole here: its barrel joins the copper all round, no heat crosses the
            # middle of a via, and cells cut in half by the hole would hold the heat back where it leaves the barrel.
            if not h["plated"] or h["d"] > FILLED_MM:
                _disc(solid, r, h["x"], h["y"], h["d"] / 2)
        for s in rec.get("slots") or []:
            for t in np.linspace(0, 1, 2 + int(4 * np.hypot(s["x2"] - s["x1"], s["y2"] - s["y1"]) / s["d"])):
                _disc(solid, r, s["x1"] + t * (s["x2"] - s["x1"]), s["y1"] + t * (s["y2"] - s["y1"]), s["d"] / 2)
        self.solid = solid
        self.cu = [fabrication.draw(parsed[l["file"]], r) & solid for l in self.layers]
        self.coverage = [float(c.sum() / max(solid.sum(), 1)) for c in self.cu]
        self.pads = {}
        for side, c in (("top", self.cu[0]), ("bottom", self.cu[-1])):
            opening = drawn(rec, parsed, "mask", side, r)
            opening = drawn(rec, parsed, "paste", side, r) if opening is None else opening
            self.pads[side] = None if opening is None else opening & c

        # sheets from the top: the copper layer in each (None inside a dielectric), the dielectric that belongs to it, the distance to the next
        self.sheet_layer, self.gap, slab = [0], [], [0.0]
        for i, t in enumerate(self.t_die):
            m = int(np.ceil(t * 1e3 / SHEET_MM - 1e-9))
            for k in range(m):
                self.gap.append(t / m)
                slab[-1] += t / m / 2
                slab.append(t / m / 2)
                self.sheet_layer.append(i + 1 if k == m - 1 else None)
        gap = self.gap

        # cells
        want = (FINE_MM * scale, COARSE_MM * scale)
        while True:
            steps = [min(max(min(b[2] - b[0], b[3] - b[1]) * scale / CELLS_ACROSS, want[0]), want[1]) for b in hot]
            self.xe, self.ye = (_edges(size, r.scale, spans, want[1]) for size, spans in (
                (r.w, [(r.px(b[0], 0)[0], r.px(b[2], 0)[0], t) for b, t in zip(hot, steps)]), (r.h, [(r.px(0, b[3])[1], r.px(0, b[1])[1], t) for b, t in zip(hot, steps)])))
            if (len(self.xe) - 1) * (len(self.ye) - 1) * len(slab) <= limit:
                break
            want = (want[0], want[1] * 1.15) if want[1] < 4 * want[0] else (want[0] * 1.15, want[1])
        self.fine_mm, self.coarse_mm = (max(round(v * r.scale), 1) / r.scale for v in want)
        self.nx, self.ny = len(self.xe) - 1, len(self.ye) - 1
        px = 1e-3 / r.scale
        part = self.binned(solid) * px * px                          # board area in each cell, m2
        used = part > 0.02 * np.diff(self.ye)[:, None] * np.diff(self.xe) * px * px
        self.area2 = np.where(used, part, 0.0)
        self.index = np.full((len(slab), self.ny, self.nx), -1, np.int64)
        self.index[:, used] = np.arange(len(slab) * int(used.sum())).reshape(len(slab), -1)
        self.n = int(used.sum()) * len(slab)
        self.sheet, self.row, self.col = np.nonzero(self.index >= 0)
        self.area = self.area2[self.row, self.col]
        self.x = box[0] + (self.xe[:-1] + self.xe[1:]) / 2 / r.scale
        self.y = box[3] - (self.ye[:-1] + self.ye[1:]) / 2 / r.scale

        I, J, G = [], [], []
        self.C = np.zeros(self.n)
        self.gx, self.gy = [], []           # W/K between neighbours in x and y, for the heat flow arrows
        for s, layer in enumerate(self.sheet_layer):
            cu = self.cu[layer] if layer is not None else None
            t = self.t_cu[layer] if layer is not None else 0.0
            sheet = np.where(solid, slab[s] * k_sheet, 0.0)
            if cu is not None:
                sheet += np.where(cu, t * k_cu, np.where(solid, t * k_sheet, 0.0))
            gx, gy = _across(sheet, self.xe, self.ye), _across(sheet.T, self.ye, self.xe).T
            for g, a, b in ((gx, self.index[s][:, :-1], self.index[s][:, 1:]), (gy, self.index[s][:-1], self.index[s][1:])):
                ok = (a >= 0) & (b >= 0) & (g > 0)
                I.append(a[ok]); J.append(b[ok]); G.append(g[ok])
            self.gx.append(gx.astype(np.float32)); self.gy.append(gy.astype(np.float32))
            heat = part * (slab[s] * rho_cp)
            if cu is not None:
                metal = self.binned(cu) * px * px
                heat += t * (metal * rho_cp_cu + (part - metal) * rho_cp)
            self.C[self.index[s][used]] = heat[used]
        for s, d in enumerate(gap):
            I.append(self.index[s][used]); J.append(self.index[s + 1][used]); G.append((self.area2 * k_z / d)[used])

        # barrels: a ring of copper joins the sheets at the wall of the hole
        self.n_vias = 0
        first = [self.sheet_layer.index(i) for i in range(n)]
        for h in rec["holes"]:
            if not h["plated"] or plating is None:
                continue
            rad = h["d"] / 2
            wall = np.pi * (rad ** 2 - max(rad - plating * 1e3, 0.0) ** 2) * 1e-6
            a, b = h.get("span") or (1, n)
            cell = self._cell_at(h["x"] + rad, h["y"])
            strips = max(12, int(np.ceil(2 * np.pi * rad / cell)))
            turn = 2 * np.pi * (np.arange(strips) + 0.5) / strips
            off = rad + (0.5 / r.scale if h["d"] <= FILLED_MM else 0.6 * cell)
            c = np.searchsorted(self.xe, (h["x"] + off * np.cos(turn) - box[0]) * r.scale, "right") - 1
            q = np.searchsorted(self.ye, (box[3] - h["y"] - off * np.sin(turn)) * r.scale, "right") - 1
            ok = (c >= 0) & (c < self.nx) & (q >= 0) & (q < self.ny)
            c, q = c[ok], q[ok]
            c, q = c[used[q, c]], q[used[q, c]]
            if not len(c) or not 1 <= a < b <= n:
                continue
            self.n_vias += 1
            # shortcut: a barrel is cut into strips that do not exchange heat with each other except through the board around them
            for s in range(first[a - 1], first[b - 1]):
                I.append(self.index[s][q, c]); J.append(self.index[s + 1][q, c]); G.append(np.full(len(c), k_cu * wall / len(c) / (gap[s] + self._metal(s))))
        i, j, g = (np.concatenate(v) for v in (I, J, G))
        self.K = sp.csr_matrix((np.r_[g, g, -g, -g], (np.r_[i, j, i, j], np.r_[i, j, j, i])), (self.n, self.n))

    def _cell_at(self, x, y):
        """The larger side of the cell at a Gerber position, mm."""
        c = np.clip(np.searchsorted(self.xe, (x - self.box[0]) * self.r.scale, "right") - 1, 0, self.nx - 1)
        q = np.clip(np.searchsorted(self.ye, (self.box[3] - y) * self.r.scale, "right") - 1, 0, self.ny - 1)
        return max(self.xe[c + 1] - self.xe[c], self.ye[q + 1] - self.ye[q]) / self.r.scale

    def _metal(self, s):
        """Half of the copper sheets a barrel passes between sheet s and the next, m."""
        return sum(0.5 * self.t_cu[l] for l in (self.sheet_layer[s], self.sheet_layer[s + 1]) if l is not None)

    def binned(self, mask):
        """Number of set pixels in each cell."""
        c = np.pad(np.cumsum(np.cumsum(mask, 0, dtype=np.int64), 1), ((1, 0), (1, 0)))
        c = c[self.ye][:, self.xe]
        return (c[1:, 1:] - c[:-1, 1:] - c[1:, :-1] + c[:-1, :-1]).astype(float)

    def pads_in(self, side, lo, hi, biggest=False):
        """(cells, solder area m2 in each) of the pads that belong to a part covering the Gerber box lo-hi: each pad with half of its
        area inside, or the biggest of them alone. None when the files show no pad there."""
        from scipy.ndimage import label

        r, pads = self.r, self.pads[side]
        if pads is None:
            return None
        m = int(2 * r.scale)
        (a, d), (c, b) = r.px(*lo), r.px(*hi)           # y points down on the raster
        box = [int(round(v)) for v in (a, b, c, d)]
        r0, c0 = max(box[1] - m, 0), max(box[0] - m, 0)
        near = pads[r0:box[3] + m, c0:box[2] + m]
        if not near.any():
            return None
        own, k = label(near)
        inside, e = np.zeros(near.shape, bool), int(LEAD_MM * r.scale)
        inside[max(box[1] - e - r0, 0):box[3] + e - r0, max(box[0] - e - c0, 0):box[2] + e - c0] = True
        share = np.bincount(own[inside], minlength=k + 1) / np.maximum(np.bincount(own.ravel(), minlength=k + 1), 1)
        share[0] = 0
        if biggest and (share > 0.5).any():
            size = np.where(share > 0.5, np.bincount(own.ravel(), minlength=k + 1), 0)
            share[np.arange(k + 1) != np.argmax(size)] = 0
        row, col = np.nonzero(share[own] > 0.5)
        if not len(row):
            return None
        cell = self.index[0 if side == "top" else len(self.sheet_layer) - 1][
            np.searchsorted(self.ye, row + r0, "right") - 1, np.searchsorted(self.xe, col + c0, "right") - 1]
        k, n = np.unique(cell[cell >= 0], return_counts=True)
        return k, n * (1e-3 / r.scale) ** 2

    def flux(self, T, s):
        """Heat flow per metre of width (W/m) along x and y (Gerber) in sheet s, at the cell centres."""
        t = np.where(self.index[s] >= 0, T[self.index[s]], np.nan)
        dx, dy = np.diff(self.xe) * 1e-3 / self.r.scale, np.diff(self.ye) * 1e-3 / self.r.scale
        qx = np.nan_to_num(self.gx[s] * (t[:, :-1] - t[:, 1:])) / dy[:, None]
        qy = np.nan_to_num(self.gy[s] * (t[1:] - t[:-1])) / dx            # +y is towards smaller rows
        mean = lambda q, ax: 0.5 * (np.pad(q, [(0, 0)] * ax + [(1, 0)] + [(0, 0)] * (1 - ax)) + np.pad(q, [(0, 0)] * ax + [(0, 1)] + [(0, 0)] * (1 - ax)))
        return mean(qx, 1), mean(qy, 0)


def cell_count(project, scale=1.0):
    """About how many grid unknowns a run will have, from the bounding boxes alone (before the files are read)."""
    fr = frame(project)
    dielectric = [float(d) for d in (project.get("pcb") or {}).get("dielectric_mm") or [] if d]
    if fr is None:
        return 0
    _, ua, va, box = fr
    warm = {c.get("body") for c in project.get("components", [])}
    spans = ([], [])
    for b in project["bodies"]:
        if b["id"] in warm:
            lo, hi = np.array(b["bbox"], float)
            step = min(max(min(hi[ua] - lo[ua], hi[va] - lo[va]) / CELLS_ACROSS, FINE_MM), COARSE_MM) * scale
            for s, a in zip(spans, (ua, va)):
                s.append(((lo[a] - box[0][a]) * 10, (hi[a] - box[0][a]) * 10, step))
    nx, ny = (len(_edges(int((box[1][a] - box[0][a]) * 10), 10, s, COARSE_MM * scale)) - 1 for s, a in zip(spans, (ua, va)))
    sheets = 1 + sum(int(np.ceil(d / SHEET_MM - 1e-9)) for d in dielectric)
    return min(nx * ny * sheets, int(MAX_CELLS / min(scale, 1.0) ** 2))


def views(grid, place, fr, world, fields):
    """Pictures of every copper layer for the 3D view and the report: (record, arrays).

    fields: {name: unknowns of the grid}. Arrays: layer_<name> (layer, row, col) in °C, NaN off the board; layer_copper, the copper share of
    each pixel (0 to 255); arrow_xy, arrow_q (layer, n, 2): heat flow in W/m of width at the steady state. world: CAD mm -> world mm."""
    r, x0, y1 = grid.r, grid.box[0], grid.box[3]
    size = np.array([r.w, r.h]) / r.scale
    w, h = (max(int(round(v)), 2) for v in size / size.max() * VIEW_PX)
    cx, cy = (np.arange(w) + 0.5) * r.w / w, (np.arange(h) + 0.5) * r.h / h
    col, row = np.searchsorted(grid.xe, cx, "right") - 1, np.searchsorted(grid.ye, cy, "right") - 1
    sheets = [grid.sheet_layer.index(i) for i in range(len(grid.layers))]
    out = {f"layer_{k}": np.stack([np.where(grid.index[s][row][:, col] >= 0, T[grid.index[s][row][:, col]], np.nan) for s in sheets]).astype(np.float32) for k, T in fields.items()}
    ex, ey = np.linspace(0, r.w, w + 1).astype(int), np.linspace(0, r.h, h + 1).astype(int)
    px = np.outer(np.diff(ey), np.diff(ex))
    share = lambda m: np.diff(np.diff(np.pad(np.cumsum(np.cumsum(m, 0, dtype=np.int64), 1), ((1, 0), (1, 0)))[ey][:, ex], axis=0), axis=1)
    out["layer_copper"] = np.stack([share(c) * 255 // np.maximum(px, 1) for c in grid.cu]).astype(np.uint8)
    n = max(int(size.max() * 1.0 / ARROWS * r.scale), 1)          # one arrow for each square of n pixels: its area-weighted mean flow
    bx, by = np.minimum((grid.xe[:-1] + grid.xe[1:]) // 2 // n, (r.w - 1) // n), np.minimum((grid.ye[:-1] + grid.ye[1:]) // 2 // n, (r.h - 1) // n)
    nb = bx.max() + 1
    bins, area = (by[:, None] * nb + bx).ravel(), grid.area2.ravel()
    total = np.bincount(bins, area)
    live = np.nonzero(total > 0)[0]
    flat = lambda v: np.bincount(bins, (v * grid.area2).ravel())[live] / total[live]
    X, Y = np.broadcast_to(grid.x, grid.area2.shape), np.broadcast_to(grid.y[:, None], grid.area2.shape)
    out["arrow_xy"] = np.stack([flat(X), flat(Y)], 1).astype(np.float32)
    out["arrow_q"] = np.stack([np.stack([flat(q) for q in grid.flux(fields["steady"], s)], 1) for s in sheets]).astype(np.float32)
    # where the pictures lie: world position of the Gerber corner (x0, y1) of every layer, and the world directions of +x and +y
    where = corners(grid.box, place, fr, world, len(grid.sheet_layer))
    where["corners"] = [where["corners"][s] for s in sheets]
    return dict(where, names=[l["name"] for l in grid.layers], x0=float(x0), y1=float(y1), w_mm=float(size[0]), h_mm=float(size[1]),
                coverage=grid.coverage, cell_mm=grid.fine_mm, step_mm=n / r.scale), out


def corners(gerber_box, place, fr, world, n):
    """World position of the Gerber corner (x0, y1) at n depths from the top face to the bottom face, the world directions of +x and +y,
    and the size of the outline."""
    na, ua, va, box = fr
    back, mid = to_cad(gerber_box, place["cfg"]), box.mean(0)
    x0, y0, x1, y1 = gerber_box
    ends = (box[1][na], box[0][na]) if place["top"] > 0 else (box[0][na], box[1][na])

    def at(x, y, depth):
        p = np.zeros(3)
        p[ua], p[va] = back((x, y)) + mid[[ua, va]]
        p[na] = depth
        return world(p)

    o = at(x0, y1, ends[0])
    return dict(corners=[at(x0, y1, d).tolist() for d in np.linspace(*ends, n)], ex=(at(x0 + 1, y1, ends[0]) - o).tolist(), ey=(at(x0, y1 + 1, ends[0]) - o).tolist(),
                w_mm=float(x1 - x0), h_mm=float(y1 - y0))


def _disc(img, r, x, y, rad):
    (cx, cy), R = r.px(x, y), rad * r.scale
    r0, c0 = max(int(cy - R), 0), max(int(cx - R), 0)
    w = img[r0:int(cy + R) + 2, c0:int(cx + R) + 2]
    if w.size:
        yy, xx = np.ogrid[:w.shape[0], :w.shape[1]]
        w[(xx + c0 + 0.5 - cx) ** 2 + (yy + r0 + 0.5 - cy) ** 2 <= R * R] = False


def _edges(size, scale, spans, coarse):
    """Cell borders in pixels: the step (mm) of each span inside it and MARGIN_MM around it, the coarse step elsewhere."""
    m = max(int(round(coarse * scale)), 1)
    want = np.full(size + 1, m)
    for a, b, step in spans:
        at = slice(max(int(a - MARGIN_MM * scale), 0), max(int(b + MARGIN_MM * scale), 0))
        want[at] = np.minimum(want[at], max(int(round(step * scale)), 1))
    out = [0]
    while out[-1] < size:
        at, step = out[-1], want[out[-1]]
        ahead = np.nonzero(want[at:at + step] < step)[0]
        if len(ahead):              # stop at a finer zone
            step = max(int(ahead[0]), want[at + ahead[0]])
        out.append(min(at + step, size))
    if len(out) > 2 and out[-1] - out[-2] < (out[-2] - out[-3]) / 2:
        del out[-2]
    return np.array(out)


def _across(sheet, along, bands):
    """W/K between the centres of neighbouring cells along the rows of `sheet` (thickness times conductivity of each pixel, W/K)."""
    none = np.pad(np.cumsum(sheet <= 0, 1, dtype=np.int32), ((0, 0), (1, 0)))
    res = np.pad(np.cumsum(np.where(sheet > 0, 1 / np.where(sheet > 0, sheet, 1), 0.0), 1), ((0, 0), (1, 0)))
    mid = (along[:-1] + along[1:]) / 2
    lo, up = np.floor(mid).astype(int), np.ceil(mid).astype(int)
    at = (res[:, lo] + res[:, up]) / 2
    dR = np.diff(at, axis=1)
    open_ = none[:, up[1:]] - none[:, lo[:-1]] > 0
    g = np.where(open_, 0.0, 1 / np.where(open_, 1.0, dR))
    g = np.pad(np.cumsum(g, 0), ((1, 0), (0, 0)))
    return np.diff(g[bands], axis=0)
