"""STEP import with names and positions, rigid transforms, clearances, display meshes and gmsh meshing.

CAD coordinates are millimetres. `build` returns a Mesh in metres.
"""
import re
import time
from pathlib import Path

import numpy as np

from .mesh import build_mesh

# Roles that move together when the board assembly is placed.
BOARD_GROUP = ("pcb", "component", "standoff", "thermal_pad", "bolt")


# Solids that carry the board's own copper, plating and finish. The Gerbers model these, so they are not parts.
BOARD_SOLIDS = re.compile(r"(?i)(^|[_\s-])(copper|pad|pads|via|vias|zone|zones|track|tracks|mask|soldermask|paste|silk|silkscreen|legend)\d*$")


def _useful(name):
    """An instance name worth showing: not empty, not '=>[0:1:1:2]', not an occurrence id like 'NAUO1'."""
    return bool(name) and not name.startswith("=>") and not re.fullmatch(r"(?i)NAUO\d*|#?\d+", name.strip())


def read_step(path, out_dir, info=None):
    """Write one BREP per physical component. Returns [{id, name, solids, bbox:[min,max] mm, volume mm3}].

    A component is the first assembly instance whose name is a reference designator (R5, U3, ...), with every solid
    below it, however deep, in one compound. Solids that are the board's copper, pads and vias are skipped.
    `info`, if given, is filled with what the file held: solids read, components, skipped copper solids and so on.
    """
    from OCP.BRep import BRep_Builder
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPCAFControl import STEPCAFControl_Reader
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDF import TDF_Label, TDF_LabelSequence
    from OCP.TDocStd import TDocStd_Document
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS_Compound
    from OCP.XCAFDoc import XCAFDoc_DocumentTool
    from .parts import ref_of

    doc = TDocStd_Document(TCollection_ExtendedString("pcbsim"))
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError(f"{Path(path).name} is not a readable STEP file")
    reader.Transfer(doc)
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())

    def name_of(label):
        attr = TDataStd_Name()
        if label.FindAttribute(TDataStd_Name.GetID_s(), attr):
            return attr.Get().ToExtString()
        return ""

    units = []          # [name, [solid, ...]]
    skipped = {}        # product name -> solids
    total = [0]

    def solids_of(label, location):
        ex = TopExp_Explorer(tool.GetShape_s(label).Moved(location), TopAbs_SOLID)
        out = []
        while ex.More():
            out.append(ex.Current())
            ex.Next()
        total[0] += len(out)
        return out

    def collect(label, location, unit):
        """Every solid under label goes into unit."""
        if tool.IsAssembly_s(label):
            kids = TDF_LabelSequence()
            tool.GetComponents_s(label, kids)
            for i in range(1, kids.Length() + 1):
                ref = TDF_Label()
                if tool.GetReferredShape_s(kids.Value(i), ref):
                    collect(ref, location.Multiplied(tool.GetLocation_s(kids.Value(i))), unit)
        else:
            unit[1].extend(solids_of(label, location))

    def holds_designator(label):
        """True when some instance below this label is named like R5 or U3: then it is a wrapper, not a part."""
        kids = TDF_LabelSequence()
        tool.GetComponents_s(label, kids)
        for i in range(1, kids.Length() + 1):
            ref = TDF_Label()
            if ref_of(name_of(kids.Value(i))) or (tool.GetReferredShape_s(kids.Value(i), ref) and tool.IsAssembly_s(ref) and holds_designator(ref)):
                return True
        return False

    def walk(label, location, fallback):
        """Above any component: find the instances that are components."""
        if not tool.IsAssembly_s(label):
            sol = solids_of(label, location)
            name = fallback if _useful(fallback) else name_of(label) or Path(path).stem
            if sol:
                units.append([name, sol])
            return
        kids = TDF_LabelSequence()
        tool.GetComponents_s(label, kids)
        for i in range(1, kids.Length() + 1):
            inst = kids.Value(i)
            ref = TDF_Label()
            if not tool.GetReferredShape_s(inst, ref):
                continue
            loc = location.Multiplied(tool.GetLocation_s(inst))
            own, prod = name_of(inst), name_of(ref)
            if BOARD_SOLIDS.search(prod) and not ref_of(own):
                tmp = ["", []]
                collect(ref, loc, tmp)
                total[0] += 0
                skipped[prod] = skipped.get(prod, 0) + len(tmp[1])
            elif ref_of(own) or not tool.IsAssembly_s(ref) or not holds_designator(ref):
                unit = [own if _useful(own) else fallback if kids.Length() == 1 and _useful(fallback) else prod or Path(path).stem, []]
                collect(ref, loc, unit)
                if unit[1]:
                    units.append(unit)
            else:
                walk(ref, loc, own if _useful(own) else prod)

    free = TDF_LabelSequence()
    tool.GetFreeShapes(free)
    for i in range(1, free.Length() + 1):
        walk(free.Value(i), TopLoc_Location(), name_of(free.Value(i)))
    if not units:
        raise ValueError(f"{Path(path).name} contains no solid bodies (surfaces only?)")

    from uuid import uuid4

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    bodies, seen = [], {}
    for name, shapes in units:
        seen[name] = seen.get(name, 0) + 1
        if len(shapes) == 1:
            shape = shapes[0]
        else:
            shape = TopoDS_Compound()
            builder = BRep_Builder()
            builder.MakeCompound(shape)
            for sh in shapes:
                builder.Add(shape, sh)
        bid = uuid4().hex[:8]
        write_brep(shape, out_dir / f"{bid}.brep")
        # The same name twice (two instances of one product) gets a count; a designator never repeats this way.
        label = name if seen[name] == 1 else f"{name} ({seen[name]})"
        bodies.append(dict(id=bid, name=label, solids=len(shapes), bbox=bbox(shape), volume=volume(shape)))
    if info is not None:
        info.update(solids=total[0], components=len(bodies), skipped=skipped,
                    named=sum(1 for b in bodies if ref_of(b["name"])))
    return bodies


def write_brep(shape, path):
    from OCP.BRepTools import BRepTools

    BRepTools.Write_s(shape, str(path))


def load_brep(path):
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Shape

    shape = TopoDS_Shape()
    if not BRepTools.Read_s(shape, str(path), BRep_Builder()):
        raise ValueError(f"cannot read geometry {path}")
    return shape


def bbox(shape):
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    v = box.Get()
    return [list(v[:3]), list(v[3:])]


def volume(shape):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return abs(props.Mass())


def rotation(r_deg):
    """R = Rz·Ry·Rx, the same convention as three.js Euler order 'ZYX'."""
    rx, ry, rz = np.radians(r_deg)
    cx, sx, cy, sy, cz, sz = np.cos(rx), np.sin(rx), np.cos(ry), np.sin(ry), np.cos(rz), np.sin(rz)
    Rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    Rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return Rz @ Ry @ Rx


def matrix(t, r, pivot):
    M = np.eye(4)
    R = rotation(r)
    M[:3, :3] = R
    M[:3, 3] = np.asarray(t, float) + pivot - R @ pivot
    return M


def board_pivot(bodies):
    boxes = [b["bbox"] for b in bodies if b.get("role") == "pcb"] or [b["bbox"] for b in bodies
                                                                      if b.get("role") in BOARD_GROUP]
    if not boxes:
        return np.zeros(3)
    boxes = np.array(boxes, float)
    return (boxes[:, 0].min(0) + boxes[:, 1].max(0)) / 2


def body_matrices(project):
    """4x4 world transform (mm) per body id: board group placement, then the body's own."""
    placement = project.get("placement", {})
    board = placement.get("board", {})
    pivot = board_pivot(project["bodies"])
    G = matrix(board.get("t", [0, 0, 0]), board.get("r", [0, 0, 0]), pivot)
    out = {}
    for b in project["bodies"]:
        M = G if b.get("role") in BOARD_GROUP else np.eye(4)
        own = placement.get("bodies", {}).get(b["id"])
        if own:
            centre = np.mean(b["bbox"], axis=0)
            M = matrix(own.get("t", [0, 0, 0]), own.get("r", [0, 0, 0]), (M @ np.r_[centre, 1])[:3]) @ M
        out[b["id"]] = M
    return out


def transformed(shape, M):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Trsf

    if np.allclose(M, np.eye(4)):
        return shape
    t = gp_Trsf()
    t.SetValues(*[float(v) for v in M[:3].ravel()])
    return BRepBuilderAPI_Transform(shape, t, True).Shape()


def tessellate(shape, tolerance=None):
    """(vertices (n,3) float32, triangles (m,3) uint32) for display.

    The display mesh is coarser than the solver mesh and scales with the part: 0.1 mm on a chip, up to 0.8 mm on an airframe.
    """
    import cadquery as cq

    if tolerance is None:
        lo, hi = bbox(shape)
        tolerance = min(max(float(np.linalg.norm(np.subtract(hi, lo))) * 0.0015, 0.1), 0.8)
    v, t = cq.Shape.cast(shape).tessellate(tolerance, 0.35)
    return (np.array([(p.x, p.y, p.z) for p in v], np.float32).reshape(-1, 3),
            np.array(t, np.uint32).reshape(-1, 3))


def clearances(project, geom_dir, near_mm=1.0, flags_only=False):
    """Distance from every board-group body to every fixed body whose bounding box is close. flags_only: when even the nearest
    bounding box is farther than near_mm, report that box gap (a lower bound, lower_bound=True) instead of the exact distance; the
    collision and near flags are the same, and the exact distance to a spline-surfaced fin can take seconds."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape

    mats = body_matrices(project)
    shapes = {b["id"]: transformed(load_brep(Path(geom_dir) / f"{b['id']}.brep"), mats[b["id"]])
              for b in project["bodies"]}
    boxes = {k: np.array(bbox(s)) for k, s in shapes.items()}
    moving = [b for b in project["bodies"] if b.get("role") in ("pcb", "component")]
    fixed = [b for b in project["bodies"] if b.get("role") not in BOARD_GROUP]
    out = []
    box_gap = lambda A, B: float(np.linalg.norm(np.maximum(0, np.maximum(A[0] - B[1], B[0] - A[1]))))
    for f in fixed:
        best = None
        # Nearest boxes first: once a box is farther than the best distance found, no later part can be closer or overlap,
        # so the exact (slow) distance is computed for a few parts per airframe body instead of for every part.
        for gap, m in sorted(((box_gap(boxes[m["id"]], boxes[f["id"]]), m) for m in moving), key=lambda x: x[0]):
            if best and gap > best["distance"]:
                break
            if flags_only and gap > near_mm:
                # every later part is farther still: none can collide or be near
                best = best or dict(a=m["id"], b=f["id"], a_name=m["name"], b_name=f["name"], distance=gap, overlap=0.0, lower_bound=True)
                break
            d = BRepExtrema_DistShapeShape(shapes[m["id"]], shapes[f["id"]])
            dist = d.Value() if d.IsDone() else gap
            overlap = 0.0
            if dist < 1e-6:
                common = BRepAlgoAPI_Common(shapes[m["id"]], shapes[f["id"]])
                overlap = volume(common.Shape())
            if best is None or (overlap, -dist) > (best["overlap"], -best["distance"]):
                best = dict(a=m["id"], b=f["id"], a_name=m["name"], b_name=f["name"], distance=float(dist),
                            overlap=float(overlap))
        if best:
            best["collision"] = best["overlap"] > 0.01
            best["near"] = not best["collision"] and best["distance"] < near_mm
            out.append(best)
    return out


MERGE_STAGE = "merging touching faces"      # the progress text of the merge; server.app watches for it
MERGE_BUDGET_S = 60     # the exact merge of all parts; over it (or predicted over it, see estimate.prepare) components become blocks


class MeshFailure(ValueError):
    """gmsh could not mesh a face; `body` is the id of the part the face belongs to (None if unknown)."""

    def __init__(self, message, body=None, candidates=()):
        super().__init__(message)
        self.body = body
        self.candidates = list(candidates)    # ids of parts that overlap another part, smallest first: the next to try


class OutsideScope(ValueError):
    """Parts whose bounding box crosses the scope but whose shape has nothing inside it: run again without them."""

    def __init__(self, ids):
        super().__init__(f"{len(ids)} parts have nothing inside the scope")
        self.ids = list(ids)


def _slab(occ, tags, cut):
    """The part's solids between the two scope planes (world mm), [] when nothing is left."""
    k, lo, hi = int(cut["axis"]), float(cut["lo"]), float(cut["hi"])
    a, z = np.full(3, -1e5), np.full(3, 2e5)
    a[k], z[k] = lo, hi - lo
    out, _ = occ.intersect(tags, [(3, occ.addBox(*a, *z))], removeObject=True, removeTool=True)
    return [t for t in out if t[0] == 3]


def block_box(b, board=None):
    """The box a part is replaced by. board: the board's bbox when the part sits in the same frame. The bounding box of a
    through-hole part holds its pins, so it runs through the board: whole, it took a 9 x 11 mm piece out of a real board under
    each connector and put nylon there. It ends at the board face, on the side where most of the part is."""
    lo, hi = np.array(b["bbox"][0], float), np.array(b["bbox"][1], float)
    if board is None:
        return lo, hi
    p, q = np.array(board[0], float), np.array(board[1], float)
    n = int(np.argmin(q - p))
    above, below = hi[n] - q[n], p[n] - lo[n]
    if np.all(np.minimum(hi, q) > np.maximum(lo, p)) and max(above, below) > 0.1:
        if above >= below:
            lo[n] = q[n]
        else:
            hi[n] = p[n]
    return lo, hi


def _block(occ, b, tags, board=None):
    """A plain block of the part's bounding box: what the merge gets for a part whose real shape is too slow to merge
    or cannot be meshed. Heavier than the part, so the results say which parts were turned into blocks."""
    occ.remove(tags, recursive=True)
    lo, hi = block_box(b, board)
    return [(3, occ.addBox(*lo, *(hi - lo)))]


HEAT_CELLS = 9          # board elements across the short side of a small heat source, see _refine_under_parts
SMALL_SOURCE_MM = 5.0   # wider parts are resolved by the normal mesh: 6.5 mm MOSFETs moved less than 0.5 K in the same study


def _refine_under_parts(gmsh, bodies, mats, board, mesh_mm, sources):
    """Board elements under a heat source: its short side / HEAT_CELLS, 0.3 mm at the finest. Copper makes a board conduct some 40 times better
    along than through, so under a small package it acts like a plate 6 times as thick and needs elements through the thickness too:
    with one, a 3.5 mm converter read 12 K too cool (docs/PHYSICS_AUDIT.md, section 8). The heat flow itself is solved on the copper grid;
    this mesh carries bending and solder."""
    if board is None:
        return
    lo, hi = np.array(board["bbox"][0], float), np.array(board["bbox"][1], float)
    n = int(np.argmin(hi - lo))
    M, field, fields = mats[board["id"]], gmsh.model.mesh.field, []
    for b in bodies:
        if b["id"] not in sources or not np.allclose(mats[b["id"]], M):
            continue
        a, z = np.maximum(b["bbox"][0], lo), np.minimum(b["bbox"][1], hi)
        a[n], z[n] = lo[n], hi[n]
        flat = np.delete(z - a, n)
        h = max(flat.min() / HEAT_CELLS, 0.3)
        if not 0 < flat.min() < SMALL_SOURCE_MM or h >= mesh_mm:
            continue
        corners = np.array([[(a, z)[i >> k & 1][k] for k in range(3)] for i in range(8)]) @ M[:3, :3].T + M[:3, 3]
        f = field.add("Box")
        for name, v in zip(("XMin", "YMin", "ZMin", "XMax", "YMax", "ZMax"), np.r_[corners.min(0), corners.max(0)]):
            field.setNumber(f, name, float(v))
        field.setNumber(f, "VIn", float(h))
        field.setNumber(f, "VOut", float(mesh_mm))
        field.setNumber(f, "Thickness", float(2 * (mesh_mm - h)))
        fields.append(f)
    if fields:
        low = field.add("Min")
        field.setNumbers(low, "FieldsList", fields)
        field.setAsBackgroundMesh(low)
        gmsh.option.setNumber("Mesh.MeshSizeMin", min(gmsh.option.getNumber("Mesh.MeshSizeMin"), 0.3))


def _mesh_failure(gmsh, error, owner, bodies, claims):
    """gmsh names a surface number; say which bodies that surface belongs to."""
    m = re.search(r"surface (\d+)", str(error))
    found = []
    if m:
        up, _ = gmsh.model.getAdjacencies(2, int(m.group(1)))
        found = sorted({owner[v] for v in up if v in owner})
    names = ", ".join(bodies[i]["name"] for i in found)
    where = f" on {names}" if names else ""
    # The smallest part of the face is blamed: a rod in a bore fails on the rod, not on the frame around it.
    blame = min(found, key=lambda i: bodies[i]["volume"]) if found else None
    # Only airframe parts overlapping each other count: a connector's leads sinking into the board is how every board looks.
    clash = [sorted(i for i in who if bodies[i].get("role") == "structure") for who in claims.values()]
    clash = [c for c in clash if len(c) > 1]
    shared = sorted({i for c in clash for i in c}, key=lambda i: bodies[i]["volume"])
    pairs = sorted({" with ".join(bodies[i]["name"] for i in c[:2]) for c in clash})
    note = f" These parts overlap each other in volume: {'; '.join(pairs[:6])}." if pairs else ""
    return MeshFailure(f"The mesher failed{where}: {error}.{note}", bodies[blame]["id"] if blame is not None else None,
                       [bodies[i]["id"] for i in shared])


def build(project, geom_dir, mesh_mm=4.0, log=lambda s: None):
    """Mesh all bodies with gmsh. Returns (Mesh in metres, quality dict).
    Parts listed in project["block_bodies"], and every component when project["simplify"] is set (both set by the
    retries in server.app and Prepared, never saved), are meshed as plain blocks, see _block."""
    import gmsh

    simplify = bool(project.get("simplify"))
    forced = set(project.get("block_bodies", []))
    cut = project.get("cut") or {}
    clip = set(cut.get("bodies", []))
    simplified, outside = [], []
    stages = {}
    t_stage = time.perf_counter()
    bodies = project["bodies"]
    mats = body_matrices(project)
    board = next((b for b in bodies if b.get("role") == "pcb"), None)
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        inputs, sizes = [], []
        for b in bodies:
            tags = occ.importShapes(str(Path(geom_dir) / f"{b['id']}.brep"))
            tags = [t for t in tags if t[0] == 3]
            if not tags:
                raise ValueError(f"{b['name']}: no solid in geometry")
            if b["id"] in forced or (simplify and b.get("role") == "component"):
                same = board is not None and b is not board and b.get("role") in BOARD_GROUP and np.allclose(mats[b["id"]], mats[board["id"]])
                tags = _block(occ, b, tags, board["bbox"] if same else None)
                simplified.append(b["name"])
            M = mats[b["id"]]
            if not np.allclose(M, np.eye(4)):
                occ.affineTransform(tags, [float(v) for v in M[:3].ravel()])
            if b["id"] in clip:
                tags = _slab(occ, tags, cut)
                if not tags:
                    outside.append(b["id"])
                    continue
            inputs.append(tags)
            dims = np.sort(np.subtract(b["bbox"][1], b["bbox"][0]))
            override = b.get("mesh_mm")
            # Fine enough to resolve the part, never finer than the global size asks for on large flat bodies.
            h = override or min(mesh_mm, max(dims[2] / 4, dims[0], 0.6))
            if b.get("role") == "pcb":
                h = override or mesh_mm
            sizes.append(float(h))
        if outside:
            raise OutsideScope(outside)
        flat = [t for tags in inputs for t in tags]
        stages["load"] = time.perf_counter() - t_stage
        t_stage = time.perf_counter()
        if len(flat) > 1:
            log(f"{MERGE_STAGE}: {len(inputs)} bodies" + (f", {len(simplified)} parts simplified" if simplified else ""))
            _, out_map = occ.fragment(flat, [])
        else:
            out_map = [flat]
        occ.synchronize()
        stages["merge"] = time.perf_counter() - t_stage
        log(f"merged in {stages['merge']:.0f} s; generating tetrahedra")
        t_stage = time.perf_counter()
        # Where bodies overlap, the smaller one owns the shared volume (a part embedded in the board).
        owner, claims = {}, {}
        k = 0
        for i, tags in enumerate(inputs):
            for _ in tags:
                for dim, tag in out_map[k]:
                    claims.setdefault(tag, set()).add(i)
                    if tag not in owner or bodies[i]["volume"] < bodies[owner[tag]]["volume"]:
                        owner[tag] = i
                k += 1
        point_size = {}
        for tag, i in owner.items():
            for d, p in gmsh.model.getBoundary([(3, tag)], combined=False, oriented=False, recursive=True):
                if d == 0:
                    point_size[p] = min(point_size.get(p, 1e9), sizes[i])
        for p, h in point_size.items():
            gmsh.model.mesh.setSize([(0, p)], h)
        # A scope meshes the airframe far from the board coarser (scope.COARSE); without one the cap stays the global size.
        gmsh.option.setNumber("Mesh.MeshSizeMax", float(max(sizes) if cut.get("coarse") else mesh_mm))
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 16)
        gmsh.option.setNumber("Mesh.MeshSizeMin", min(sizes) * 0.5)
        _refine_under_parts(gmsh, bodies, mats, board, mesh_mm, {c.get("body") for c in project.get("components", [])})
        log("generating tetrahedra")
        try:
            gmsh.model.mesh.generate(3)
        except Exception as e:
            raise _mesh_failure(gmsh, e, owner, bodies, claims) from e
        stages["tetrahedra"] = time.perf_counter() - t_stage
        node_tags, coords, _ = gmsh.model.mesh.getNodes()
        lookup = np.zeros(int(node_tags.max()) + 1, np.int64)
        lookup[node_tags.astype(np.int64)] = np.arange(len(node_tags))
        points = np.asarray(coords).reshape(-1, 3) * 1e-3
        tets, tet_body, quality = [], [], []
        for tag, i in owner.items():
            etypes, etags, enodes = gmsh.model.mesh.getElements(3, tag)
            for et, tg, nd in zip(etypes, etags, enodes):
                if et != 4:
                    continue
                tets.append(lookup[np.asarray(nd, np.int64)].reshape(-1, 4))
                tet_body.append(np.full(len(tg), i))
                quality.append(np.asarray(gmsh.model.mesh.getElementQualities(tg, "minSICN")))
        missing = [b["name"] for i, b in enumerate(bodies) if i not in owner.values()]
        if missing:
            raise ValueError(f"Bodies lost in meshing (fully inside another body?): {', '.join(missing)}")
    finally:
        gmsh.finalize()
    tets, tet_body, quality = np.concatenate(tets), np.concatenate(tet_body), np.concatenate(quality)
    mesh = build_mesh(points, tets, tet_body, len(bodies))
    info = dict(nodes=len(mesh.nodes), tets=len(mesh.tets), min_quality=float(quality.min()),
                poor_fraction=float((quality < 0.1).mean()), mesh_mm=mesh_mm,
                stages={k: round(v, 2) for k, v in stages.items()}, simplified=simplified)
    return mesh, info


def build_retrying(project, geom_dir, mesh_mm, log):
    """build(), and when the mesher fails on a part, again with that part as a plain block (at most four parts)."""
    blocks = list(project.get("block_bodies", []))
    dropped = []
    while True:
        try:
            mesh, info = build({**project, "block_bodies": blocks}, geom_dir, mesh_mm, log)
            info.update(dropped=dropped, blocked=blocks)
            return mesh, info
        except OutsideScope as e:       # info["dropped"] tells the caller which bodies the mesh no longer has
            dropped += e.ids
            gone = set(e.ids)
            project = {**project, "bodies": [b for b in project["bodies"] if b["id"] not in gone]}
        except MeshFailure as e:
            nxt = e.body if e.body not in blocks and e.body is not None else next((c for c in e.candidates if c not in blocks), None)
            if nxt is None or len(blocks) >= 4:
                raise ValueError(f"{e} The face is too awkward to mesh at this size; try a smaller mesh size, "
                                 "or set a mesh size override on that part.") from e
            blocks.append(nxt)
            log(f"{e} Trying {next(b['name'] for b in project['bodies'] if b['id'] == nxt)} as a plain block.")


def ray_classify(mesh):
    """For each exterior face: does a ray along its outward normal hit the model (cavity facing), how far, and which face it hits (-1: none)."""
    import vtk
    from vtk.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray

    _, normals = mesh.surf_area_normal()
    cent = mesh.nodes[mesh.surf].mean(axis=1)
    pts = vtk.vtkPoints()
    pts.SetData(numpy_to_vtk(mesh.nodes, deep=True))
    cells = np.column_stack([np.full(len(mesh.surf), 3), mesh.surf]).astype(np.int64)
    arr = vtk.vtkCellArray()
    arr.SetCells(len(mesh.surf), numpy_to_vtkIdTypeArray(cells.ravel(), deep=True))
    poly = vtk.vtkPolyData()
    poly.SetPoints(pts)
    poly.SetPolys(arr)
    loc = vtk.vtkCellLocator()
    loc.SetDataSet(poly)
    loc.BuildLocator()
    reach = float(np.linalg.norm(np.ptp(mesh.nodes, axis=0))) * 1.1
    internal = np.zeros(len(mesh.surf), bool)
    gap = np.full(len(mesh.surf), 1.0)
    hit = np.full(len(mesh.surf), -1)
    t, sub, cid = vtk.mutable(0.0), vtk.mutable(0), vtk.mutable(0)
    x, pc = [0.0] * 3, [0.0] * 3
    cell = vtk.vtkGenericCell()
    for i, (c, n) in enumerate(zip(cent, normals)):
        p0, p1 = c + n * 2e-5, c + n * reach
        if loc.IntersectWithLine(p0, p1, 1e-9, t, x, pc, sub, cid, cell):
            internal[i] = True
            gap[i] = 2e-5 + float(t) * (reach - 2e-5)       # the ray starts 0.02 mm off the face
            hit[i] = int(cid)
    return internal, gap, hit
