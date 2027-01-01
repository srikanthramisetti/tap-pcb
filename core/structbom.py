"""Structure BOM: a sheet of part names and materials (.xlsx, .csv) -> a material for every body of the rocket.

Nothing is guessed. A name that only looks like a body or a library material is a suggestion the user has to confirm, a value with an
unknown unit or outside the possible range stops its row, and a property that is known from nowhere is listed as missing.

project["structure_bom"] = {file, headers, header_row, mapping: {field: {col, unit}}, remembered, table: [[row number, cells]],
rows: {body name: row number | None}, materials: {name in the file: library id}}. The last two are what the user confirmed.
"""
import difflib
import functools
import hashlib
import io
import re
from pathlib import Path

from . import bom, data

# field -> (template heading, standard unit, {unit: factor to SI}, possible range in SI, heading words)
PROPERTIES = {
    "k": ("Conductivity", "W/mK", {"w/mk": 1, "w/mc": 1, "w/m/k": 1, "wm1k1": 1, "w/cmk": 100, "w/cmc": 100, "btu/hrftf": 1.7307},
          (0.01, 2500), ("conductivity", "thermalconductivity", "k", "thermalcond")),
    "cp": ("Specific heat", "J/kgK", {"j/kgk": 1, "j/kgc": 1, "j/kg/k": 1, "jkg1k1": 1, "kj/kgk": 1000, "kj/kgc": 1000, "j/gk": 1000, "j/gc": 1000, "btu/lbf": 4186.8},
           (50, 6000), ("specificheat", "cp", "heatcapacity", "specificheatcapacity")),
    "density": ("Density", "kg/m3", {"kg/m3": 1, "g/cm3": 1000, "g/cc": 1000, "g/ml": 1000, "kg/l": 1000, "t/m3": 1000, "kg/mm3": 1e9, "lb/in3": 27679.9, "lb/ft3": 16.0185},
                (10, 23000), ("density", "massdensity", "rho")),
    "E": ("Young's modulus", "GPa", {"gpa": 1e9, "mpa": 1e6, "n/mm2": 1e6, "pa": 1, "n/m2": 1, "ksi": 6.894757e6, "psi": 6894.757, "msi": 6.894757e9},
          (1e5, 1.3e12), ("youngsmodulus", "youngmodulus", "elasticmodulus", "modulusofelasticity", "modulus", "tensilemodulus", "e")),
    "nu": ("Poisson ratio", "", {"": 1, "1": 1, "01": 1}, (0.0, 0.4999), ("poissonratio", "poissonsratio", "poisson", "nu")),
    "cte": ("CTE", "ppm/K", {"ppm/k": 1e-6, "ppm/c": 1e-6, "ppm/degc": 1e-6, "um/mk": 1e-6, "um/mc": 1e-6, "um/m/k": 1e-6, "1e6/k": 1e-6, "106/k": 1e-6, "106/c": 1e-6,
                             "1/k": 1, "/k": 1, "1/c": 1, "/c": 1, "ppm/f": 1.8e-6, "uin/inf": 1.8e-6},
            (-1e-5, 5e-4), ("cte", "thermalexpansion", "thermalexpansioncoefficient", "coefficientofthermalexpansion", "expansioncoefficient")),
    "emissivity": ("Emissivity", "", {"": 1, "1": 1, "01": 1, "%": 0.01}, (0.01, 1.0), ("emissivity", "surfaceemissivity")),
    "strength": ("Strength", "MPa", {"mpa": 1e6, "n/mm2": 1e6, "pa": 1, "n/m2": 1, "gpa": 1e9, "ksi": 6.894757e6, "psi": 6894.757},
                 (1e4, 7e9), ("strength", "yieldstrength", "yield", "yieldstress", "tensilestrength", "ultimatetensilestrength", "uts")),
}
NAMES = {"part": ("Part name", ("partname", "bodyname", "componentname", "component", "body", "part", "partnumber", "partno", "filename", "name", "title", "description")),
         "material": ("Material", ("material", "materialname", "mat", "materialspecification"))}
REQUIRED = ("k", "density", "cp", "cte", "E", "nu", "emissivity")
BOARD_ROLES = ("pcb", "component", "standoff", "bolt", "thermal_pad")
EMPTY_CELLS = ("", "-", "–", "—", "n/a", "na", "none", "nan", "tbd", "?")
MAX_BODY_SUGGESTIONS = 3


# ---- reading the sheet ------------------------------------------------------------------------------------
def _unit(text):
    t = str(text or "").lower().replace("µ", "u").replace("μ", "u").replace("³", "3").replace("²", "2").replace("⁻", "").replace("¹", "1").replace("⁶", "6")
    return re.sub(r"[^a-z0-9/%]", "", t.replace("deg", "").replace("kelvin", "k").replace("×", ""))


def _heading(text):
    """'Young's modulus (GPa)' -> ('youngsmodulus', 'GPa'). The unit is None when the heading has none."""
    text = str(text).strip()
    m = re.match(r"^([^(\[]+)[(\[](.*)[)\]]\s*$", text) or re.match(r"^(.+?),\s*([^,]+)$", text) or re.match(r"^(.+?)\s+in\s+(\S+)$", text, re.I)
    name, unit = (m.group(1), m.group(2).strip()) if m else (text, None)
    return re.sub(r"[^a-z0-9]", "", name.lower()), unit


def suggest(headers):
    """{field: {col, unit}} for the headings that are recognised. unit is None when the heading does not give a known one."""
    out, heads = {}, [_heading(h) for h in headers]
    for field, words in {**{f: w for f, (_, w) in NAMES.items()}, **{f: p[4] for f, p in PROPERTIES.items()}}.items():
        for w in words:
            col = next((i for i, (n, _) in enumerate(heads) if n == w and i not in [c["col"] for c in out.values()]), None)
            if col is not None:
                unit = _unit(heads[col][1]) if heads[col][1] else ""
                out[field] = dict(col=col) if field in NAMES else dict(col=col, unit=unit if unit in PROPERTIES[field][2] else None)
                break
    return out


def read(path):
    """The sheet as stored in the project, columns suggested or remembered. Row numbers are those of the file."""
    sheets = [g for g in bom._grids(path) if any(any(r) for r in g)]
    if not sheets:
        raise ValueError(f"{Path(path).name} is empty")
    best = None
    for grid in sheets:
        for i, row in enumerate(grid[:60]):
            got = suggest(row)
            if "part" in got and len(got) > 1:
                best = (grid, i)
                break
        if best:
            break
    if best is None:        # unknown headings: the first line with two filled cells, for the user to map
        grid = max(sheets, key=len)
        i = next((i for i, r in enumerate(grid) if sum(map(bool, r)) >= 2), None)
        if i is None:
            raise ValueError(f"{Path(path).name}: no line with column headings was found")
        best = (grid, i)
    grid, i = best
    width = max(j for j, c in enumerate(grid[i]) if c) + 1
    headers = (grid[i] + [""] * width)[:width]
    table = [[n + 1, (r + [""] * width)[:width]] for n, r in enumerate(grid) if n > i and any(r[:width])]
    known = bom.remembered(["structure", *headers])
    return dict(file=Path(path).name, headers=headers, header_row=i + 1, mapping=known or suggest(headers), remembered=bool(known), table=table, rows={}, materials={})


def clean_mapping(mapping, headers):
    """The user's column choices, checked. Raises ValueError with what is wrong."""
    out = {}
    for field, v in (mapping or {}).items():
        if field not in NAMES and field not in PROPERTIES or not v or v.get("col") in (None, ""):
            continue
        col = int(v["col"])
        if not 0 <= col < len(headers):
            raise ValueError("No such column")
        out[field] = dict(col=col) if field in NAMES else dict(col=col, unit=v.get("unit") if v.get("unit") in PROPERTIES[field][2] else None)
    if "part" not in out:
        raise ValueError("Choose the column with the part names")
    return out


def _number(text):
    """'2,700' -> 2700, '0,33' -> 0.33, '152 W/mK' -> (152, 'W/mK'). None when there is no number."""
    m = re.fullmatch(r"([-+]?\d[\d.,]*(?:[eE][-+]?\d+)?|[-+]?\.\d+)\s*(.*)", text.strip())
    if not m:
        return None
    n = m.group(1)
    if re.fullmatch(r"[-+]?[1-9]\d{0,2}(,\d{3})+(\.\d+)?", n):
        n = n.replace(",", "")
    elif n.count(",") == 1 and "." not in n:
        n = n.replace(",", ".")
    try:
        return float(n), m.group(2).strip()
    except ValueError:
        return None


def _show(field, si):
    label, unit, units = PROPERTIES[field][:3]
    n = float(f"{si / units[_unit(unit)]:.4g}")
    return f"{f'{n:,.0f}' if abs(n) >= 1000 else f'{n:g}'}{' ' + unit if unit else ''}"


def parse(sheet):
    """-> (rows [{row, part, material, values {field: SI}, bad: bool}], errors [{row, column, text}], columns without a usable unit)."""
    mapping, rows, errors = sheet["mapping"], [], []
    no_unit = [f for f, m in mapping.items() if f in PROPERTIES and m.get("unit") is None]
    cell = lambda cells, f: cells[mapping[f]["col"]].strip() if f in mapping and mapping[f]["col"] < len(cells) else ""
    for number, cells in sheet["table"]:
        part, material = cell(cells, "part"), cell(cells, "material")
        material = "" if material.lower() in EMPTY_CELLS else material
        values, before = {}, len(errors)
        say = lambda field, text: errors.append(dict(row=number, column=sheet["headers"][mapping[field]["col"]], text=text))
        for field, (label, unit, units, (lo, hi), _) in PROPERTIES.items():
            text = cell(cells, field)
            if field in no_unit or text.lower() in EMPTY_CELLS:
                continue
            got = _number(text)
            if got is None:
                say(field, f"{label}: '{text}' is not a number")
                continue
            use = _unit(got[1]) if got[1] else mapping[field]["unit"]
            if use not in units:
                say(field, f"{label}: the unit '{got[1]}' is not known. Use {unit or 'a plain number'}")
                continue
            si = got[0] * units[use]
            if not lo <= si <= hi:
                fits = [t for u, t in unit_options(field) if units[u] != units[use] and lo <= got[0] * units[u] <= hi]
                shown = got[1] or _heading(sheet["headers"][mapping[field]["col"]])[1] or use
                say(field, f"{label}: {text}{'' if got[1] or not shown else ' ' + shown} is outside what is possible ({_show(field, lo)} to {_show(field, hi)})"
                    + (f". Is it in {' or '.join(fits[:3])}?" if fits else ""))
                continue
            values[field] = si
        if not part:
            if material or values:
                errors.append(dict(row=number, column="", text="No part name in this row"))
            continue
        rows.append(dict(row=number, part=part, material=material, values=values, bad=len(errors) > before))
    return rows, errors, no_unit


PRETTY = {"w/mk": "W/mK", "w/cmk": "W/cmK", "j/kgk": "J/kgK", "kj/kgk": "kJ/kgK", "j/gk": "J/gK", "btu/hrftf": "Btu/(hr·ft·°F)", "btu/lbf": "Btu/(lb·°F)", "gpa": "GPa", "mpa": "MPa",
          "n/mm2": "N/mm2", "pa": "Pa", "ppm/k": "ppm/K", "um/mk": "µm/mK", "1/k": "1/K", "ppm/f": "ppm/°F"}


def unit_options(field):
    """[(unit, text)] to choose from, one per factor."""
    seen, out = set(), []
    for u, f in PROPERTIES[field][2].items():
        if f not in seen:
            seen.add(f)
            out.append((u, PRETTY.get(u, u) or "plain number"))
    return out


# ---- names ------------------------------------------------------------------------------------------------
INSTANCE = r"(?::\d+|_\d{1,3}|#\d+|\(\d+\)|<\d+>)$"


def _flat(name):
    return re.sub(r"\.(sldprt|sldasm|ipt|iam|prt|par|step|stp|f3d)$", "", re.sub(r"\s+", "", str(name)).lower())


def _base(name):
    return re.sub(INSTANCE, "", _flat(name)) or _flat(name)


def structure_bodies(project):
    return [b for b in project.get("bodies", []) if b.get("role") == "structure" or b.get("role") not in BOARD_ROLES and b.get("group") == "structure"]


def _loose(name):
    return re.sub(r"-\d{1,3}$", "", _base(name))


def _index(rows):
    """Rows by the four ways a name is compared, so a long sheet is not searched once per body."""
    out = [{}, {}, {}, {}]
    for r in rows:
        for by, key in zip(out, (r["part"].strip(), _flat(r["part"]), _base(r["part"]), _loose(r["part"]))):
            by.setdefault(key, []).append(r)
    return out


@functools.lru_cache(4096)      # asked again with every state the page fetches
def _similar(base, names):
    return difflib.get_close_matches(base, names, MAX_BODY_SUGGESTIONS, 0.6)


def _match(name, index):
    """-> (rows that name this body, how, rows that only look like it). The first rule that finds anything decides."""
    exact, by_flat, by_base, by_loose = index
    flat, base = _flat(name), _base(name)
    instance = {r["row"]: r for r in by_flat.get(base, []) + by_base.get(flat, [])}
    for how, got in (("exact name", exact.get(name.strip())), ("same name, other case or spaces", by_flat.get(flat)),
                     ("same part, other instance", [instance[n] for n in sorted(instance)])):
        if got:
            return got, how, []
    # Another instance of the same part ("Rod:1" for "Rod:2"), a SolidWorks "-1", or a similar spelling: only offered.
    like = {r["row"]: r for r in by_loose.get(_loose(name), []) + [r for n in _similar(base, tuple(by_base)) for r in by_base[n]]}
    return [], "", list(like.values())[:MAX_BODY_SUGGESTIONS]


def _material_key(name):
    return re.sub(r"[^a-z0-9]", "", str(name).lower().replace("aluminum", "aluminium"))


def find_material(name, library):
    """-> (library id or None, [ids that look like it]). Only a full name, id or listed alias counts as found."""
    key = _material_key(name)
    if not key:
        return None, []
    words = {i: {_material_key(x) for x in (i, m["name"], *m.get("aliases", []))} for i, m in library.items()}
    hit = next((i for i, w in words.items() if key in w), None)
    if hit:
        return hit, []
    numbers = set(re.findall(r"\d{3,}", key))
    score = {i: max(difflib.SequenceMatcher(None, key, w).ratio() for w in ws) + (0.5 if numbers & {n for w in ws for n in re.findall(r"\d{3,}", w)} else 0) for i, ws in words.items()}
    return None, [i for i in sorted(score, key=score.get, reverse=True) if score[i] >= 0.6][:MAX_BODY_SUGGESTIONS]


# ---- from rows to materials -------------------------------------------------------------------------------
def _library(project):
    own = {i: m for i, m in (project.get("custom_materials") or {}).items() if not m.get("bom")}
    return {**data("materials")["materials"], **own}


def resolve(row, sheet, library):
    """The material a row describes. -> dict(id, material (None when it is the library's own), missing, like, sources, notes)."""
    name, values = row["material"], row["values"]
    picked = (sheet.get("materials") or {}).get(name or f"row {row['row']}")
    lib, like = (picked, []) if picked in library else find_material(name, library)
    base = library.get(lib) or {}
    from_file = f"{sheet['file']} row {row['row']}"
    sources = {f: from_file if f in values else f"library: {base['name']}" for f in REQUIRED if f in values or f in base}
    if "strength" in values:
        sources["strength"] = from_file
    missing = [f for f in REQUIRED if f not in sources]
    notes = [f"{PROPERTIES[f][0]} {_show(f, v)} is {max(v / base[f], base[f] / v):.0f} times {'above' if v > base[f] else 'below'} the library value for {base['name']}"
             for f, v in values.items() if base.get(f) and v > 0 and base[f] > 0 and f != "emissivity" and max(v / base[f], base[f] / v) > 3]
    if lib and not values:
        return dict(id=lib, material=None, missing=[], like=[], sources=sources, notes=notes)
    if missing:
        return dict(id=None, material=None, missing=missing, like=like, sources=sources, notes=notes)
    made = {**{f: v for f, v in base.items() if f not in ("aliases", "checked", "source")}, **values}
    label = name or f"Material of {row['part']}"
    rest = [f for f in REQUIRED if f not in values]
    given = ", ".join(PROPERTIES[f][0].lower() for f in values)
    made.update(name=f"{label} (file)", bom=True, sources=sources, unverified=[f for f in base.get("unverified", []) if f not in values],
                source=f"{from_file}: {given}" + (f". Library {base['name']}: {', '.join(PROPERTIES[f][0].lower() for f in rest)}" if rest else ""))
    if "k" in values:          # a value along the plane of a laminate only holds for that library entry
        made.pop("k_z", None)
    if "cte" in values:
        made.pop("cte_z", None)
    same = hashlib.sha1(repr((label, sorted(values.items()), lib)).encode()).hexdigest()[:10]
    return dict(id=f"bom_{same}", material=made, missing=[], like=[], sources=sources, notes=notes)


def review(project):
    """What the file means for each body. Nothing is changed. None without a file."""
    sheet = project.get("structure_bom")
    if not sheet:
        return None
    rows, errors, no_unit = parse(sheet)
    library, by, out, used = _library(project), {r["row"]: r for r in rows}, [], set()
    chosen, index = sheet.get("rows") or {}, _index(rows)
    for b in structure_bodies(project):
        entry = dict(id=b["id"], name=b["name"], status="unmatched", row=None, how="", options=[], like=[], missing=[], notes=[], material=None, material_name="", sources={})
        if b["name"] in chosen:
            row, how, like = by.get(chosen[b["name"]]), "confirmed by you", []
            entry["how"] = "left out by you" if row is None else how
        else:
            got, how, like = _match(b["name"], index)
            facts = {repr((_material_key(r["material"]), sorted(r["values"].items()), r["bad"])) for r in got}
            row = got[0] if len(facts) == 1 else None
            if len(facts) > 1:
                like, entry["notes"] = got, [f"Rows {', '.join(str(r['row']) for r in got)} name this part with different data"]
            used |= {r["row"] for r in got} if row else set()
        if row is None:
            entry.update(options=[dict(row=r["row"], part=r["part"], material=r["material"]) for r in like], status="confirm" if like else "unmatched")
            out.append(entry)
            continue
        used.add(row["row"])
        got = resolve(row, sheet, library)
        m = got["material"] or library.get(got["id"]) or {}
        entry.update(row=row["row"], how=entry["how"] or how, material=got["id"], material_name=row["material"] or m.get("name", ""), missing=[PROPERTIES[f][0] for f in got["missing"]],
                     sources=got["sources"], notes=got["notes"], key=row["material"] or f"row {row['row']}",
                     like=[dict(id=i, name=library[i]["name"]) for i in got["like"]],
                     status="error" if row["bad"] else "matched" if got["id"] else "confirm" if got["like"] else "missing")
        out.append(entry)
    count = lambda s: sum(e["status"] == s for e in out)
    return dict(file=sheet["file"], header_row=sheet["header_row"], bodies=out, errors=errors, no_unit=[PROPERTIES[f][0] for f in no_unit],
                unused=[dict(row=r["row"], part=r["part"], material=r["material"]) for r in rows if r["row"] not in used], rows=len(rows),
                counts={s: count(s) for s in ("matched", "confirm", "missing", "error", "unmatched")},
                units={f: unit_options(f) for f in PROPERTIES}, fields=[[f, l] for f, (l, _) in NAMES.items()] + [[f, p[0]] for f, p in PROPERTIES.items()])


def assign(project, override=()):
    """Gives every matched body its material. One set by hand stays, unless its id is in override. -> how many were set."""
    got = review(project)
    if not got:
        return 0
    sheet, library, n = project["structure_bom"], _library(project), 0
    rows = {r["row"]: r for r in parse(sheet)[0]}
    bodies = {b["id"]: b for b in project["bodies"]}
    custom = {i: m for i, m in (project.get("custom_materials") or {}).items() if not m.get("bom")}
    for e in got["bodies"]:
        b = bodies[e["id"]]
        ours = (b.get("src") or {}).get("material") == "bom"
        if b.get("material") and not ours and e["id"] not in override:
            continue
        if e["status"] == "matched":
            made = resolve(rows[e["row"]], sheet, library)["material"]
            if made:
                custom[e["material"]] = made
            b["material"], b["src"] = e["material"], {**(b.get("src") or {}), "material": "bom"}
            n += 1
        elif ours:          # the file no longer says
            b["material"] = None
    # A material of the file that some body still uses (set by hand to it) is kept.
    old, inuse = project.get("custom_materials") or {}, {b.get("material") for b in project["bodies"]}
    project["custom_materials"] = {**{i: m for i, m in old.items() if i in inuse}, **custom}
    return n


# ---- template ---------------------------------------------------------------------------------------------
def template(project):
    """An .xlsx to fill in, one line per part of the STEP file (instances share a line), and the library names on a second sheet."""
    import openpyxl
    from openpyxl.styles import Font

    names = [b["name"] for b in structure_bodies(project)]
    bases = [_base(n) for n in names]
    lines = {}
    for n, base in zip(names, bases):
        lines.setdefault(base, re.sub(r"\s*" + INSTANCE, "", n) if bases.count(base) > 1 else n)
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Structure"
    sheet.append([l for l, _ in NAMES.values()] + [f"{p[0]} ({p[1]})" if p[1] else p[0] for p in PROPERTIES.values()])
    for name in lines.values():
        sheet.append([name])
        sheet.cell(sheet.max_row, 1).data_type = "s"        # a part called "=A1" stays text
    lib = book.create_sheet("Library materials")
    lib.append(["Names the program knows (write one of these under Material, or any other name with its values)"])
    for m in data("materials")["materials"].values():
        lib.append([m["name"]])
    for ws in book.worksheets:
        ws.freeze_panes = "A2"
        for c in ws[1]:
            c.font = Font(bold=True)
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = min(max(len(str(c.value or "")) for c in col) + 3, 48)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
