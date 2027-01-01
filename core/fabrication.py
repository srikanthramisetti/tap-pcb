"""Fabrication data: Gerber / Excellon copper, outline, drills, pick-and-place and IPC-D-356, read with gerbonara.

Everything here is derived from the files, so a saved project keeps the files and re-reads them on open.
User corrections (layer kind/side) are the only thing stored on top, in project["fab"]["overrides"].
"""
import csv
import hashlib
import io
import json
import math
import re
import warnings
import zipfile
from pathlib import Path

import numpy as np

KINDS = ["copper", "mask", "silk", "paste", "outline", "drill", "other"]
SIDES = ["top", "bottom", "inner", "none"]
PX_PER_MM = 12.0
MAX_PX = 2400
MAX_ZIP = 1 << 30
GERBER_EXT = {".gbr", ".ger", ".gtl", ".gbl", ".gts", ".gbs", ".gto", ".gbo", ".gtp", ".gbp", ".gko", ".gm1", ".gml",
              ".g1", ".g2", ".g3", ".g4", ".g5", ".g6", ".gp1", ".gd1", ".art", ".pho"}
DRILL_EXT = {".drl", ".xln", ".exc", ".txt", ".drd"}
MIL = 0.0254


def unpack(files, folder):
    """Copies uploaded files (zips are extracted, flat) into folder. Returns the names written."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    names = []
    for path in files:
        path = Path(path)
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as z:
                if sum(i.file_size for i in z.infolist()) > MAX_ZIP:
                    raise ValueError(f"{path.name} is larger than 1 GB when unpacked")
                for i in z.infolist():
                    name = Path(i.filename).name       # flat: no path tricks
                    if i.is_dir() or not name or name.startswith("."):
                        continue
                    (folder / name).write_bytes(z.read(i))
                    names.append(name)
        else:
            (folder / path.name).write_bytes(path.read_bytes())
            names.append(path.name)
    return names


# ---------- layer table ----------

def _guess(path, layer_stack_keys):
    """(kind, side, order) from the file's own attributes (X2 .FileFunction) or its name. Used when gerbonara has no key."""
    n = path.name.lower()
    ext = path.suffix.lower()
    side = "bottom" if re.search(r"(back|bottom|\bb[._-]|_b\b|\.gb[a-z]$)", n) else "top" if re.search(
        r"(front|top|\bf[._-]|_f\b|\.gt[a-z]$)", n) else "none"
    if ext in DRILL_EXT or "drill" in n or n.endswith(".drl"):
        return "drill", "none"
    if "edge" in n or "outline" in n or ext in (".gko", ".gm1", ".gml"):
        return "outline", "none"
    if "mask" in n or ext in (".gts", ".gbs"):
        return "mask", side
    if "silk" in n or "legend" in n or ext in (".gto", ".gbo"):
        return "silk", side
    if "paste" in n or ext in (".gtp", ".gbp"):
        return "paste", side
    if "cu" in n or ext in (".gtl", ".gbl") or re.search(r"\.g\d$", ext):
        return "copper", ("inner" if re.search(r"(in\d|inner|\.g\d$)", n) else side)
    return "other", side


def _function(layer):
    """Parses a Gerber X2 FileFunction attribute such as 'Copper,L2,Inr'."""
    attrs = getattr(layer, "file_attrs", None) or {}
    fn = attrs.get(".FileFunction") or attrs.get("FileFunction")
    return [str(x) for x in fn] if fn else []


def _classify_function(fn):
    if not fn:
        return None
    head = fn[0].lower()
    kind = {"copper": "copper", "soldermask": "mask", "legend": "silk", "solderpaste": "paste", "profile": "outline"}.get(head)
    if kind is None:
        return None
    where = " ".join(fn[1:]).lower()
    side = "bottom" if "bot" in where else "top" if "top" in where else "inner" if "inr" in where or "inner" in where else "none"
    if kind == "outline":
        side = "none"
    order = next((int(x[1:]) for x in fn if re.fullmatch(r"L\d+", x)), None)
    return kind, side, order


def read_layers(folder):
    """Opens every Gerber/Excellon file. Returns (layers, objects) where objects holds parsed gerbonara layers by file name."""
    from gerbonara import ExcellonFile, GerberFile, LayerStack

    warnings.simplefilter("ignore")
    folder = Path(folder)
    found, parsed, keyed, drills = [], {}, {}, set()
    try:
        stack = LayerStack.open(folder)
        for key, layer in stack.graphic_layers.items():
            keyed[Path(layer.original_path).name] = key
            parsed[Path(layer.original_path).name] = layer
        for layer in stack.drill_layers:
            parsed[Path(layer.original_path).name] = layer
            drills.add(Path(layer.original_path).name)
    except ValueError:
        # gerbonara could not map the whole set (generic names). Read each file alone and classify by attributes and name.
        parsed.clear()
        for p in sorted(folder.iterdir()):
            ext = p.suffix.lower()
            try:
                if ext in DRILL_EXT and b"M48" in p.read_bytes()[:2000]:
                    parsed[p.name] = ExcellonFile.open(p)
                    drills.add(p.name)
                elif ext in GERBER_EXT:
                    parsed[p.name] = GerberFile.open(p)
            except Exception:       # unreadable file: listed as "other" below, not dropped
                continue
    for name, layer in parsed.items():
        path = folder / name
        is_drill = name in drills
        fn = _classify_function(_function(layer))
        if is_drill:
            kind, side, order = "drill", "none", None
        elif fn:
            kind, side, order = fn
        else:
            kind, side = _guess(path, None)
            order = None
            key = keyed.get(name)
            if key:                          # gerbonara's own detection, e.g. ('inner_1', 'copper')
                kind = {"copper": "copper", "mask": "mask", "silk": "silk", "paste": "paste", "outline": "outline"}.get(key[1], kind)
                side = "inner" if key[0].startswith("inner") else key[0] if key[0] in ("top", "bottom") else side
                if key[0].startswith("inner"):
                    order = int(key[0].split("_")[1]) + 1
        found.append(dict(file=name, kind=kind, side=side, order=order, name=_label(kind, side, order), auto=True))
    # Files gerbonara did not recognise are listed, never silently dropped.
    seen = set(parsed)
    for p in sorted(folder.iterdir()):
        if p.name not in seen and p.suffix.lower() in GERBER_EXT | {".gbrjob"}:
            if p.suffix.lower() == ".gbrjob":
                continue
            found.append(dict(file=p.name, kind="other", side="none", order=None, name=p.name, auto=True))
    found.sort(key=lambda l: (KINDS.index(l["kind"]), {"top": 0, "inner": 1, "bottom": 2, "none": 3}[l["side"]], l["order"] or 0, l["file"]))
    return found, parsed


def _label(kind, side, order):
    base = {"copper": "Copper", "mask": "Solder mask", "silk": "Silkscreen", "paste": "Paste", "outline": "Board outline",
            "drill": "Drill", "other": "Other"}[kind]
    where = {"top": "top", "bottom": "bottom", "inner": f"inner {order}" if order else "inner", "none": ""}[side]
    return f"{base} {where}".strip()


# ---------- geometry ----------

def _prims(layer):
    for obj in layer.objects:
        try:
            yield from obj.to_primitives("mm")
        except Exception:        # one bad object must not lose the layer
            continue


def outline_polyline(layer):
    segs = []
    for p in _prims(layer):
        n = type(p).__name__
        if n == "Line":
            segs.append(((p.x1, p.y1), (p.x2, p.y2)))
        elif n == "ArcPoly":
            pts = p.approximate_arcs().outline
            segs += list(zip(pts, pts[1:] + pts[:1]))
        elif n == "Arc":
            segs.append(((p.x1, p.y1), (p.x2, p.y2)))
    return segs


def drill_kind(path):
    """(plated or None, first layer, last layer) of a drill file from its X2 comment, else from PTH / NPTH in its name."""
    try:
        m = re.search(r"\.FileFunction,(\w+),(\d+),(\d+)", path.read_bytes()[:4000].decode("latin-1"))
    except OSError:
        m = None
    word = m.group(1).lower() if m else ""
    plated = {"plated": True, "nonplated": False}.get(word)
    if plated is None and word != "mixedplating":
        name = re.sub(r"[^a-z]", " ", path.stem.lower()).split()
        plated = False if {"npth", "nonplated"} & set(name) or "non plated" in " ".join(name) else True if {"pth", "plated"} & set(name) else None
    return plated, int(m.group(2)) if m else None, int(m.group(3)) if m else None


def holes(parsed, layers):
    """Every drill hit: position, size, whether it is plated (None: the files do not say) and the copper layers it joins."""
    out = []
    for l in layers:
        if l["kind"] != "drill" or l["file"] not in parsed:
            continue
        for o in parsed[l["file"]].objects:
            tool = getattr(o, "tool", None)
            d = getattr(tool, "diameter", None)
            if d is None:
                continue
            kind = type(o).__name__
            if kind == "Flash":
                own = getattr(o, "plated", None)
                out.append(dict(x=round(float(o.x), 4), y=round(float(o.y), 4), d=round(float(d), 4),
                                plated=l["plated"] if l.get("plated") is not None else None if own is None else bool(own),
                                span=l.get("span"), file=l["file"]))
    return out


def slots(parsed, layers):
    """Milled slots of the drill files: [{x1, y1, x2, y2, d, plated}]."""
    out = []
    for l in layers:
        if l["kind"] == "drill" and l["file"] in parsed:
            for o in parsed[l["file"]].objects:
                d = getattr(getattr(o, "tool", None), "diameter", None)
                if d and type(o).__name__ == "Line":
                    out.append(dict(x1=float(o.x1), y1=float(o.y1), x2=float(o.x2), y2=float(o.y2), d=float(d), plated=l.get("plated")))
    return out


def bounds(segs):
    if not segs:
        return None
    xs = [p[0] for s in segs for p in s]
    ys = [p[1] for s in segs for p in s]
    return [min(xs), min(ys), max(xs), max(ys)]


class Raster:
    """A top-view bitmap of one layer in board millimetres (y up). Pixels are 1/PX_PER_MM mm."""

    def __init__(self, box):
        x0, y0, x1, y1 = box
        self.scale = min(PX_PER_MM, MAX_PX / max(x1 - x0, y1 - y0, 1e-6))
        self.x0, self.y1 = x0, y1
        self.w = max(int(math.ceil((x1 - x0) * self.scale)) + 1, 2)
        self.h = max(int(math.ceil((y1 - y0) * self.scale)) + 1, 2)

    def px(self, x, y):
        return ((x - self.x0) * self.scale, (self.y1 - y) * self.scale)


def draw(layer, raster):
    """Boolean array: True where the layer has copper/ink. Dark and clear polarity are applied in file order. A pixel belongs to a
    shape when its centre lies in it, so areas are right on average (PIL's own shapes come out up to a third too large)."""
    img = np.zeros((raster.h, raster.w), bool)
    s = raster.scale

    def window(x0, y0, x1, y1):
        """Slices of the pixels in a box, and their centres in pixel units. None when the box is off the raster."""
        c0, c1 = max(int(x0), 0), min(int(x1) + 2, raster.w)
        r0, r1 = max(int(y0), 0), min(int(y1) + 2, raster.h)
        if c0 >= c1 or r0 >= r1:
            return None
        return (slice(r0, r1), slice(c0, c1)), np.arange(c0, c1) + 0.5, np.arange(r0, r1)[:, None] + 0.5

    for p in _prims(layer):
        n = type(p).__name__
        dark = bool(getattr(p, "polarity_dark", True))
        if n == "Circle":
            (cx, cy), r = raster.px(p.x, p.y), p.r * s
            got = window(cx - r, cy - r, cx + r, cy + r)
            if got:
                at, x, y = got
                img[at][(x - cx) ** 2 + (y - cy) ** 2 <= r * r] = dark
        elif n == "Line":
            (ax, ay), (bx, by) = raster.px(p.x1, p.y1), raster.px(p.x2, p.y2)
            r = max(p.width * s, 1) / 2
            got = window(min(ax, bx) - r, min(ay, by) - r, max(ax, bx) + r, max(ay, by) + r)
            if got:
                at, x, y = got
                dx, dy = bx - ax, by - ay
                t = np.clip(((x - ax) * dx + (y - ay) * dy) / max(dx * dx + dy * dy, 1e-12), 0, 1)
                img[at][(x - ax - t * dx) ** 2 + (y - ay - t * dy) ** 2 <= r * r] = dark
        elif n == "Rectangle":
            c, sn = math.cos(p.rotation), math.sin(p.rotation)
            _fill(img, [raster.px(p.x + c * dx - sn * dy, p.y + sn * dx + c * dy)
                        for dx, dy in ((-p.w / 2, -p.h / 2), (p.w / 2, -p.h / 2), (p.w / 2, p.h / 2), (-p.w / 2, p.h / 2))], dark)
        elif n == "ArcPoly":
            _fill(img, [raster.px(x, y) for x, y in p.approximate_arcs().outline], dark)
    return img


def _fill(img, pts, value):
    """Sets the pixels whose centre lies inside a polygon (even-odd rule)."""
    if len(pts) < 3:
        return
    a = np.asarray(pts, float) - 0.5            # pixel centres now sit on whole numbers
    b = np.roll(a, -1, axis=0)
    h, w = img.shape
    r0, r1 = max(int(np.ceil(a[:, 1].min())), 0), min(int(np.floor(a[:, 1].max())), h - 1)
    c0, c1 = max(int(np.ceil(a[:, 0].min())), 0), min(int(np.floor(a[:, 0].max())), w - 1)
    if r0 > r1 or c0 > c1:
        return
    lo, hi = np.minimum(a[:, 1], b[:, 1]), np.maximum(a[:, 1], b[:, 1])
    first = np.maximum(np.ceil(lo), r0).astype(int)
    n = np.maximum(np.minimum(np.ceil(hi) - 1, r1).astype(int) - first + 1, 0)       # rows with lo <= row < hi
    e = np.repeat(np.arange(len(a)), n)
    row = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n) + first[e]
    x = a[e, 0] + (row - a[e, 1]) * (b[e, 0] - a[e, 0]) / np.where(b[e, 1] == a[e, 1], 1, b[e, 1] - a[e, 1])
    cross = np.zeros((r1 - r0 + 1, c1 - c0 + 2), np.int32)
    np.add.at(cross, (row - r0, np.clip(np.ceil(x), c0, c1 + 1).astype(int) - c0), 1)
    inside = np.cumsum(cross, axis=1)[:, :-1] % 2 == 1
    img[r0:r1 + 1, c0:c1 + 1][inside] = value


def board_mask(segs, raster):
    """Inside of the outline without its cut-outs. None when the outline is not closed."""
    from PIL import Image, ImageDraw
    from scipy.ndimage import binary_dilation, label

    img = Image.new("L", (raster.w + 2, raster.h + 2), 0)
    d = ImageDraw.Draw(img)
    for a, b in segs:
        d.line([tuple(v + 1 for v in raster.px(*a)), tuple(v + 1 for v in raster.px(*b))], fill=255, width=2)
    parts, _ = label(np.asarray(img) == 0)
    size = np.bincount(parts.ravel())
    size[0] = size[parts[0, 0]] = 0             # the line itself and everything outside it
    k = int(np.argmax(size))
    if size[k] < 0.2 * raster.w * raster.h:
        return None                             # open outline: copper.problems() refuses it
    return binary_dilation(parts == k)[1:-1, 1:-1]


# ---------- pick and place, netlist ----------

_HEAD = {
    "ref": ("ref", "refdes", "designator", "reference"), "val": ("val", "value", "comment"),
    "package": ("package", "footprint", "pattern"), "x": ("posx", "centerx", "midx", "x", "refx"),
    "y": ("posy", "centery", "midy", "y", "refy"), "rot": ("rot", "rotation", "angle"),
    "side": ("side", "layer", "tb"),
}


def read_pnp(path):
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    lines = [l for l in text.splitlines() if l.strip() and not l.lstrip().startswith(("#", "//", "="))]
    # Altium and others put a title block above the header: find the row that names a designator and an X.
    start = next((i for i, l in enumerate(lines) if re.search(r"(?i)\b(ref|designator|refdes)", l) and re.search(r"(?i)\bx\b|pos.?x|center.?x|mid.?x", l)), None)
    if start is None:
        raise ValueError(f"{Path(path).name}: no header row with a designator and X/Y columns")
    delim = max(",;\t", key=lambda c: lines[start].count(c))
    rows = list(csv.reader(io.StringIO("\n".join(lines[start:])), delimiter=delim, skipinitialspace=True))
    head = rows[0]
    norm = [re.sub(r"[^a-z]", "", re.sub(r"\(.*?\)", "", h.lower())) for h in head]
    col = {}
    for key, names in _HEAD.items():
        for i, h in enumerate(norm):
            if h in names and key not in col:
                col[key] = i
    units = re.findall(r"\((\w+)\)", " ".join(head).lower())     # "Center-X(mil)"; plain "mm" columns need no scale
    scale = MIL if "mil" in units else 25.4 if "in" in units or "inch" in units else 1.0
    parts = []
    for r in rows[1:]:
        try:
            if not r[col["ref"]].strip():
                continue
            parts.append(dict(ref=r[col["ref"]].strip(), value=r[col["val"]].strip() if "val" in col else "",
                              package=r[col["package"]].strip() if "package" in col else "",
                              x=float(re.sub(r"[^\d.\-+eE]", "", r[col["x"]])) * scale,
                              y=float(re.sub(r"[^\d.\-+eE]", "", r[col["y"]])) * scale,
                              rot=float(r[col["rot"]]) if "rot" in col and r[col["rot"]].strip() else 0.0,
                              side="bottom" if "side" in col and r[col["side"]].strip().lower().startswith(("b", "bot")) else "top"))
        except (IndexError, ValueError, KeyError):
            continue
    if not parts:
        raise ValueError(f"{Path(path).name}: no parts could be read")
    return parts


def read_netlist(path):
    """IPC-D-356 test-point records: {net: [(refdes, pin)]}. Only 317/327 (through-hole/SMD) records are used."""
    nets = {}
    for line in Path(path).read_text(encoding="latin-1", errors="replace").splitlines():
        if line[:3] in ("317", "327") and len(line) >= 31:
            net, ref, pin = line[3:20].strip(), line[20:26].strip(), line[27:31].strip()
            if ref and ref != "VIA" and net:
                nets.setdefault(net, []).append((ref, pin))
    return nets


def netlist_points(path):
    """Every IPC-D-356 record with a position: [{net, ref, pin, x, y, layer, via}] in millimetres.

    layer is 0 for a hole through the board (access code A00), else the copper layer number counted from the top.
    """
    text = Path(path).read_text(encoding="latin-1", errors="replace")
    # P UNITS CUST 0 = inch with 0.0001 resolution; CUST 1 and SI = millimetre with 0.001 resolution.
    unit = 0.001 if re.search(r"UNITS\s+(CUST\s*1|SI)", text) else 0.0001 * 25.4
    out = []
    for line in text.splitlines():
        if line[:3] not in ("317", "327"):
            continue
        m = re.search(r"A(\d\d)X([+-]?\d+)Y([+-]?\d+)", line)
        if not m:
            continue
        ref = line[20:26].strip()
        out.append(dict(net=line[3:20].strip(), ref=ref, pin=line[27:31].strip(), x=int(m.group(2)) * unit, y=int(m.group(3)) * unit,
                        layer=int(m.group(1)), via=ref == "VIA"))
    return out


# ---------- job file ----------

def read_job(folder):
    for p in Path(folder).glob("*.gbrjob"):
        try:
            j = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        g = j.get("GeneralSpecs", {})
        return dict(thickness_mm=g.get("BoardThickness"), layers=g.get("LayerNumber"), size=g.get("Size"),
                    stack=[dict(kind="copper" if m.get("Type") == "Copper" else "dielectric", name=m.get("Name"), mm=m.get("Thickness"), material=m.get("Material"))
                           for m in j.get("MaterialStackup") or [] if m.get("Type") in ("Copper", "Dielectric")], file=p.name,
                    software=(j.get("Header", {}).get("GenerationSoftware") or {}).get("Application"))
    return {}


# ---------- whole board ----------

def analyse(folder, overrides=None):
    """Reads everything in folder. Returns the project["fab"] record plus the parsed layers (kept out of the record)."""
    folder = Path(folder)
    overrides = overrides or {}
    layers, parsed = read_layers(folder)
    for l in layers:
        o = overrides.get(l["file"])
        if o:
            l.update(kind=o.get("kind", l["kind"]), side=o.get("side", l["side"]), auto=False)
            l["name"] = _label(l["kind"], l["side"], l["order"])
        if l["kind"] == "drill":
            plated, a, b = drill_kind(folder / l["file"])
            l.update(plated=(o or {}).get("plated", plated), span=[a, b] if a else None)
    outlines = [l for l in layers if l["kind"] == "outline" and l["file"] in parsed]
    segs = [s for l in outlines for s in outline_polyline(parsed[l["file"]])]
    box = bounds(segs)
    hs = holes(parsed, layers)
    pnp_file = next((p for p in sorted(folder.iterdir()) if p.suffix.lower() in (".csv", ".pos", ".txt", ".tsv")
                     and _looks_pnp(p)), None)
    parts, pnp_err = [], None
    if pnp_file:
        try:
            parts = read_pnp(pnp_file)
        except ValueError as e:
            pnp_err = str(e)
    net_file = next(iter(sorted(folder.glob("*.d356")) + sorted(folder.glob("*.ipc")) + sorted(folder.glob("*.net"))), None)
    nets = read_netlist(net_file) if net_file else {}
    job = read_job(folder)
    rec = dict(files=sorted(p.name for p in folder.iterdir()), layers=layers, overrides=overrides, outline=box,
               holes=hs, slots=slots(parsed, layers), parts=parts, pnp_file=pnp_file.name if pnp_file else None, pnp_error=pnp_err,
               netlist_file=net_file.name if net_file else None, nets=len(nets), net_pins=sum(len(v) for v in nets.values()),
               job=job, ipc2581=sorted(p.name for p in folder.glob("*.xml") if _is_ipc2581(p)))
    rec["copper"] = copper_stats(parsed, layers, segs, box)
    used = hashlib.sha1()
    for l in sorted(layers, key=lambda l: l["file"]):
        used.update(l["file"].encode() + (folder / l["file"]).read_bytes())
    rec["digest"] = used.hexdigest()
    rec["checks"] = checks(rec)
    return rec, parsed, nets


def _looks_pnp(p):
    try:
        head = p.read_text(encoding="utf-8-sig", errors="replace")[:4000]
    except OSError:
        return False
    return bool(re.search(r"(?i)\b(ref|designator|refdes)", head) and re.search(r"(?i)pos.?x|center.?x|mid.?x", head))


def _is_ipc2581(p):
    try:
        return b"IPC-2581" in p.read_bytes()[:3000]
    except OSError:
        return False


def copper_stats(parsed, layers, segs, box):
    """Copper fraction per copper layer, measured on a bitmap of the board. The result of this replaces the typed coverage."""
    if not box:
        return []
    r = Raster(box)
    inside = board_mask(segs, r)
    area_note = "board outline"
    if inside is None:
        inside = np.ones((r.h, r.w), bool)
        area_note = "bounding rectangle (outline is not a closed loop)"
    out = []
    for l in layers:
        if l["kind"] == "copper" and l["file"] in parsed:
            cu = draw(parsed[l["file"]], r) & inside
            out.append(dict(file=l["file"], name=l["name"], side=l["side"], order=l["order"],
                            fraction=round(float(cu.sum() / max(inside.sum(), 1)), 4), measured_on=area_note,
                            px_mm=round(r.scale, 2)))
    return out


def checks(rec):
    """Things that usually mean the files do not belong together: wrong units, a moved origin, mirrored coordinates."""
    msgs = []
    box = rec["outline"]
    if not box:
        msgs.append(dict(level="warn", text="No board outline layer was found. Set one layer to 'outline' in the table."))
        return msgs
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    job = rec.get("job") or {}
    size = job.get("size")
    if size and abs(size.get("X", 0) - w) > 0.5 or size and abs(size.get("Y", 0) - h) > 0.5:
        msgs.append(dict(level="warn", text=f"Job file says {size.get('X'):.2f} x {size.get('Y'):.2f} mm but the outline is {w:.2f} x {h:.2f} mm."))
    if w > 600 or h > 600:
        msgs.append(dict(level="warn", text=f"Outline is {w:.0f} x {h:.0f} mm. Gerber units may be inches read as millimetres or the reverse."))
    ncu = sum(1 for l in rec["layers"] if l["kind"] == "copper")
    if ncu == 0:
        msgs.append(dict(level="warn", text="No copper layer found."))
    if job.get("layers") and job["layers"] != ncu:
        msgs.append(dict(level="warn", text=f"Job file says {job['layers']} copper layers, found {ncu}."))

    def inside(px, py, pad=1.0):
        return x0 - pad <= px <= x1 + pad and y0 - pad <= py <= y1 + pad

    if rec["holes"]:
        frac = sum(inside(p["x"], p["y"]) for p in rec["holes"]) / len(rec["holes"])
        if frac < 0.95:
            msgs.append(dict(level="warn", text=f"Only {frac:.0%} of drill hits lie inside the outline. Drill and Gerber may use different origins or units."))
    parts = rec["parts"]
    if parts:
        frac = sum(inside(p["x"], p["y"]) for p in parts) / len(parts)
        if frac < 0.95:
            hint = ""
            for name, f in (("mils", lambda p: (p["x"] * MIL, p["y"] * MIL)), ("inches", lambda p: (p["x"] * 25.4, p["y"] * 25.4)), ("a mirrored Y axis", lambda p: (p["x"], y0 + y1 - p["y"])),
                            ("a mirrored X axis", lambda p: (x0 + x1 - p["x"], p["y"]))):
                if sum(inside(*f(p)) for p in parts) / len(parts) > 0.95:
                    hint = f" The positions fit if they are read as {name}."
                    break
            msgs.append(dict(level="warn", text=f"Only {frac:.0%} of pick-and-place positions lie inside the outline.{hint}"))
        else:
            msgs.append(dict(level="ok", text=f"{len(parts)} parts, all positions inside the outline."))
    elif rec["pnp_error"]:
        msgs.append(dict(level="warn", text=rec["pnp_error"]))
    else:
        msgs.append(dict(level="info", text="No pick-and-place file. Parts will be matched from the STEP model by name only."))
    if not rec["netlist_file"]:
        msgs.append(dict(level="info", text="No IPC-D-356 netlist. The copper current solver needs it."))
    msgs.append(dict(level="ok", text=f"Outline {w:.2f} x {h:.2f} mm, {ncu} copper layers, {len(rec['holes'])} drill hits."))
    return msgs


def render_png(folder, parsed, rec, names, colours=None):
    """One RGBA PNG: the named layer files stacked, each in its colour. Returns bytes."""
    from PIL import Image

    box = rec["outline"] or [0, 0, 100, 100]
    r = Raster(box)
    canvas = np.zeros((r.h, r.w, 4), np.uint8)
    palette = [(255, 80, 80), (80, 200, 255), (255, 200, 60), (120, 255, 140), (255, 120, 255), (200, 200, 200)]
    by_file = {l["file"]: l for l in rec["layers"]}
    for i, name in enumerate(names):
        l = by_file.get(name)
        if not l or name not in parsed:
            continue
        if l["kind"] == "drill":
            mask = np.zeros((r.h, r.w), bool)
            yy, xx = np.mgrid[0:r.h, 0:r.w]
            for hole in rec["holes"]:
                cx, cy = r.px(hole["x"], hole["y"])
                rad = max(hole["d"] / 2 * r.scale, 1.5)
                if 0 <= cx < r.w and 0 <= cy < r.h:
                    x0, x1 = int(max(cx - rad - 1, 0)), int(min(cx + rad + 2, r.w))
                    y0, y1 = int(max(cy - rad - 1, 0)), int(min(cy + rad + 2, r.h))
                    sub = (xx[y0:y1, x0:x1] - cx) ** 2 + (yy[y0:y1, x0:x1] - cy) ** 2 <= rad ** 2
                    mask[y0:y1, x0:x1] |= sub
        elif l["kind"] == "outline":
            from PIL import ImageDraw
            img = Image.new("L", (r.w, r.h), 0)
            dr = ImageDraw.Draw(img)
            for a, b in outline_polyline(parsed[name]):
                dr.line([r.px(*a), r.px(*b)], fill=255, width=2)
            mask = np.asarray(img) > 127
        else:
            mask = draw(parsed[name], r)
        colour = (colours or {}).get(name) or palette[i % len(palette)]
        canvas[mask] = (*colour, 190)
    buf = io.BytesIO()
    Image.fromarray(canvas, "RGBA").save(buf, "PNG")
    return buf.getvalue(), dict(x0=r.x0, y1=r.y1, scale=r.scale, w=r.w, h=r.h)
