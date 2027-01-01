"""Bill of materials: KiCad / Altium / supplier CSV and XLSX -> one row per reference designator."""
import csv
import io
import json
import re
from pathlib import Path

from . import components, parts

FIELDS = ["ref", "value", "footprint", "mpn", "manufacturer", "qty"]
LABEL = {"ref": "Designator", "value": "Value", "footprint": "Footprint", "mpn": "Part number (MPN)", "manufacturer": "Manufacturer", "qty": "Quantity"}
SYNONYMS = {
    "ref": ("designator", "reference", "references", "refdes", "ref", "refs", "referencedesignator"),
    "value": ("value", "comment", "val"),
    "footprint": ("footprint", "package", "pattern", "case", "libref"),
    "mpn": ("mpn", "manufacturerpartnumber", "manufacturerpart", "mfrpartnumber", "partnumber", "mfrpn", "manufacturerpn", "mfgpartno", "mpnumber", "mfr.partno"),
    "manufacturer": ("manufacturer", "mfr", "mfg", "manufacturername", "mfrname"),
    "qty": ("quantity", "qty", "count"),
}
MAX_ROWS = 20000
MAX_COLS = 60           # a BOM has a dozen columns; a sheet whose used range was stretched to column XFD must not be scanned to the end
BLANK_RUN = 200         # ...nor to row 1,048,576: stop after this many empty rows in a row


def _norm(h):
    return re.sub(r"[^a-z0-9.]", "", str(h).lower())


def _grids(path):
    """Every sheet as rows of text, the first line of the file first."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        import openpyxl

        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        out = []
        for ws in wb.worksheets:
            rows, blank = [], 0
            for r in ws.iter_rows(values_only=True, max_row=MAX_ROWS, max_col=MAX_COLS):
                row = ["" if c is None else str(c).strip() for c in r]
                blank = 0 if any(row) else blank + 1
                if blank > BLANK_RUN:
                    break
                rows.append(row)
            out.append(rows)
        wb.close()
        return out
    if ext in (".csv", ".txt", ".tsv"):
        text = path.read_bytes().decode("utf-8-sig", errors="replace")
        delim = max(",;\t", key=lambda c: text[:4000].count(c))
        return [[[c.strip() for c in r] for r in csv.reader(io.StringIO(text), delimiter=delim)][:MAX_ROWS]]
    raise ValueError(f"{path.name}: a BOM is a .csv or .xlsx file")


def _grid(path):
    return max(_grids(path), key=len)


def read(path):
    """-> (headers, rows). The header row is the first one that names a designator and one more known column."""
    grid = _grid(path)
    for i, row in enumerate(grid):
        names = {_norm(c) for c in row}
        if names & set(SYNONYMS["ref"]) and len(names & {s for k, v in SYNONYMS.items() if k != "ref" for s in v}) >= 1:
            width = max((j for j, c in enumerate(row) if c), default=-1) + 1
            return row[:width], [r[:width] + [""] * (width - len(r)) for r in grid[i + 1:] if any(r)]
    raise ValueError(f"{Path(path).name}: no header row with a designator column was found")


def suggest(headers):
    out = {}
    for field, names in SYNONYMS.items():
        for i, h in enumerate(headers):
            if _norm(h) in names and i not in out.values():
                out[field] = i
                break
    return out


def _store():
    return components.user_dir() / "bom_mappings.json"


def remembered(headers):
    try:
        return json.loads(_store().read_text(encoding="utf-8")).get("|".join(_norm(h) for h in headers))
    except (OSError, ValueError):
        return None


def remember(headers, mapping):
    try:
        data = json.loads(_store().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data["|".join(_norm(h) for h in headers)] = mapping
    _store().write_text(json.dumps(data, indent=1), encoding="utf-8")


def expand(text):
    """'C1, C2 C5-C8' -> C1 C2 C5 C6 C7 C8. Anything that is not a designator ('-', '') is dropped."""
    out = []
    for tok in re.split(r"[,;\s]+", str(text).strip()):
        m = re.fullmatch(r"([A-Za-z]+)(\d+)[-–]([A-Za-z]*)(\d+)", tok)
        if m and (not m.group(3) or m.group(3).upper() == m.group(1).upper()) and 0 <= int(m.group(4)) - int(m.group(2)) < 500:
            out += [f"{m.group(1).upper()}{n}" for n in range(int(m.group(2)), int(m.group(4)) + 1)]
        elif re.fullmatch(r"[A-Za-z]{1,4}\d+[A-Za-z]?", tok):
            out.append(tok.upper())
    return out


def apply_mapping(rows, mapping):
    """-> (parts [{ref, value, footprint, mpn, manufacturer}], lines without a designator)."""
    got, skipped = [], 0
    cell = lambda r, f: r[mapping[f]].strip() if f in mapping and mapping[f] is not None and mapping[f] < len(r) else ""
    for r in rows:
        refs = expand(cell(r, "ref"))
        if not refs:
            skipped += 1
            continue
        for ref in refs:
            got.append(dict(ref=ref, value=cell(r, "value"), footprint=cell(r, "footprint"), mpn=cell(r, "mpn"), manufacturer=cell(r, "manufacturer")))
    return got, skipped


def reconcile(bom, pnp, body_names, quiet=frozenset()):
    """Which designators each of the three sources knows. Lists are what disagrees.

    A designator missing from the STEP is only Info: connectors, test points and custom footprints are often left out
    of a 3D model. `quiet` designators (no thermal data needed) are left out of the lists and counted instead.
    """
    b, p = {x["ref"] for x in bom}, {x["ref"].upper() for x in pnp}
    s = {parts.ref_of(n) for n in body_names} - {None}
    row = lambda name, a, c, level: dict(name=name, level=level, only_a=sorted(a - c - quiet)[:80], only_c=sorted(c - a - quiet)[:80],
                                         n_a=len(a - c - quiet), n_c=len(c - a - quiet), n_quiet=len((a ^ c) & quiet))
    return dict(bom=len(b), pnp=len(p), step=len(s),
                bom_vs_pnp=row("pnp", b, p, "caution") if pnp else None, bom_vs_step=row("step", b, s, "info") if s else None,
                pnp_vs_step=row("step", p, s, "info") if pnp and s else None)


# Classes whose datasheet values the solver uses, and why.
NEEDED = {
    "ic": "It dissipates power. Thermal resistance and the junction limit set its temperature; regulators also need efficiency and UVLO.",
    "transistor": "Conduction loss needs Rds(on); junction temperature needs thermal resistance and the limit.",
    "led": "Junction temperature needs thermal resistance and the limit.",
}


def key_of(p):
    return p["mpn"] or (f"{p['value']} {p['footprint']}".strip() if p["value"] and p["value"] != "-" else "")


def needed(bom, bodies, library):
    """One row per part number: the datasheet the solver needs, why, and whether the library already has it."""
    cls = {b["ref"]: b.get("part") for b in bodies if b.get("ref")}
    groups = {}
    for p in bom:
        c = cls.get(p["ref"]) or parts.classify(p["ref"], p["value"], p["footprint"])[0]
        if c not in NEEDED:
            continue
        key = key_of(p)
        if not key:
            continue
        g = groups.setdefault(key, dict(part_number=key, refs=[], cls=c, why=NEEDED[c], manufacturer=p["manufacturer"]))
        g["refs"].append(p["ref"])
    for g in groups.values():
        g["library_key"] = components.find_library(library, g["part_number"])       # the same lookup that fills the parts
        g["in_library"] = g["library_key"] is not None
    return sorted(groups.values(), key=lambda g: (g["in_library"], g["part_number"]))


def match_pdf(filename, text, wanted):
    """Part numbers a datasheet is for: found in its file name or its first pages. Case and punctuation do not matter."""
    flat = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    name, body = flat(Path(filename).stem), flat(text)
    hits = []
    for w in wanted:
        k = flat(w)
        if len(k) >= 4 and (k in name or k in body or (len(name) >= 4 and name in k)):
            hits.append(w)
    return hits
