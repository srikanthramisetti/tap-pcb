"""Suggest thermal and electrical values from a datasheet PDF. Every value needs user confirmation."""
import re
from pathlib import Path

VERSION = 6          # raise it when the extraction logic changes: cached results from an older version are then ignored

NUM = r"(-?\d+(?:\.\d+)?)"
CW = r"[°º˚o]?\s*C\s*/\s*W|K\s*/\s*W"
TH = r"(?:R\s*[_]?\s*(?:θ|Θ|ϴ|th|TH)\s*\(?\s*{0}\s*\)?|(?:θ|Θ|ϴ)\s*{0}|junction[\s\-–]+to[\s\-–]+{1})"

# field -> (pattern that identifies the line, pattern for the value, plausible range)
RULES = {
    "theta_ja": (TH.format("J\\s*-?\\s*A", "ambient"), rf"{NUM}\s*(?:{CW})", (0.5, 1000)),
    "theta_jb": (TH.format("J\\s*-?\\s*B", "board"), rf"{NUM}\s*(?:{CW})", (0.1, 500)),
    "theta_jc": (TH.format("J\\s*-?\\s*C", "case"), rf"{NUM}\s*(?:{CW})", (0.05, 500)),
    "psi_jt": (r"(?:ψ|Ψ)\s*JT|junction[\s\-–]+to[\s\-–]+top", rf"{NUM}\s*(?:{CW})", (0.01, 100)),
    "tj_max": (r"junction\s+temperature|\bT\s*J\b.*(?:max|operating)|\bTJ\(max\)", rf"{NUM}\s*[°º˚]\s*C(?!\s*/)",
               (85, 225)),
    # The temperature at which the chip switches itself off. Hysteresis is far below the range.
    "t_shutdown": (r"thermal\s+shut\s?down|\bshut\s?down\s+temperature", rf"{NUM}\s*[°º˚]\s*C(?!\s*/)", (100, 250)),
    "rds_on_mOhm": (r"R\s*DS\s*\(?\s*on\s*\)?|on[\s-]resistance", rf"{NUM}\s*(m?)\s*(?:Ω|Ω|ohm)", (0.05, 100000)),
    "uvlo_rising": (r"(?:UVLO|under[\s-]?voltage).*(?:rising|turn[\s-]on|start)", rf"{NUM}\s*V\b", (0.5, 100)),
    "uvlo_falling": (r"(?:UVLO|under[\s-]?voltage).*(?:falling|turn[\s-]off|stop)", rf"{NUM}\s*V\b", (0.5, 100)),
    # A figure of 100 % is a duty cycle or a chart axis, never a converter's efficiency: it would mean no heat at all.
    "efficiency": (r"efficiency", rf"{NUM}\s*%(?!\s*duty)", (30, 99.5)),
    # The load a regulator is made for. Current limits, ripple and test conditions ("IOUT = 1 A") are other things.
    "iout_max": (r"^(?!.*(?:limit|ripple|short|peak|leakage|regulation|=)).*?(?:(?:output|load)\s+current|step-?\s?down|buck|boost|step-?\s?up|\bLDO\b|low[\s-]dropout)",
                 rf"(?<![\w.]){NUM}\s*-?\s*(m?)A\b", (0.01, 200)),
}
ABSOLUTE = r"absolute\s+maximum"
# Headings that end an absolute maximum table.
OPERATING = r"recommended\s+operating|electrical\s+(?:characteristics|specifications)|thermal\s+(?:information|characteristics|resistance)|esd\s+ratings"


THERMAL = ("theta_ja", "theta_jb", "theta_jc", "psi_jt")
# A table row with empty min/typ columns: "R θJC Junction-to-Case ––– ––– 1.05". The unit sits in the column heading or on the next line.
TABLE_TAIL = rf"(?:[–—−-]{{1,3}}\s+)+{NUM}\s*(?:{CW})?\s*$"


def _labelled(line):
    """True if the line names one of the quantities: a value on it belongs to that label, not to the line above."""
    return bool(re.search(r"junction[\s\-–]+to|" + "|".join(k for k, _, _ in RULES.values()), line, re.I))


def _packages(lines, n):
    """The package codes over the columns of a thermal table whose first row is line n: "THERMAL METRIC(1) DBV | (5 Pins) | DDC ..."."""
    for h in range(n - 1, max(n - 12, -1), -1):
        if re.search(r"thermal\s+metric\s*(?:\(\d\)|\s|$)", lines[h], re.I):
            text = re.sub(r"\([^)]*\)", " ", " ".join(lines[h:n]))
            return [t for t in re.findall(r"\b[A-Z]{2,4}\b", text) if t not in ("UNIT", "PINS", "PIN")]
    return []


def extract_lines(lines, page, part=""):
    """Each hit: field, value (the one chosen), candidates (every in-range number found on the row), page, snippet.

    A value is only ever read from its own row. If the row has none, the next row is used only when that row names no quantity of
    its own: otherwise the number on it belongs to the next label (the IRLR7843 row for θJC has no unit, and the number below it is θJA).
    part: the part number (the file name will do). A table with a column per package is then read from the column of its package.
    """
    out, codes, absolute = [], [], False
    for n, line in enumerate(lines):
        absolute = (absolute or bool(re.search(ABSOLUTE, line, re.I))) and not re.search(OPERATING, line, re.I)
        if re.search(r"junction[\s\-–]+to", line, re.I):
            codes = _packages(lines, n) or codes
        for field, (key, value, (lo, hi)) in RULES.items():
            m = re.search(key, line, re.I)
            if not m or field == "iout_max" and absolute or field == "tj_max" and re.search("shut", line, re.I):
                continue
            tail = line[m.end():]
            found = list(re.finditer(value, tail, re.I))
            if not found and field in THERMAL:
                row = re.search(TABLE_TAIL, tail)
                found = [row] if row else []
            if not found and field in ("efficiency", "iout_max"):       # "up to 95% efficiency": the number comes first
                found = list(re.finditer(value, line[:m.end()], re.I))
            if not found and field not in ("efficiency", "iout_max") and n + 1 < len(lines) and not _labelled(lines[n + 1]):
                found = list(re.finditer(value, lines[n + 1], re.I))
            if not found and field == "t_shutdown":     # a heading row, its value on one of the next two: "Junction temperature rising 150" / "°C"
                below = re.search(rf"(?:temperature|threshold|rising)\s+{NUM}\s*[°º˚]\s*C", " ".join(lines[n + 1:n + 3]), re.I)
                found = [below] if below else []
            if not found and field == "tj_max":         # a table whose columns were read apart: the page holds one bare "-55 to + 175"
                ranges = [r for r in (re.fullmatch(r"\s*[–—−-]\s*\d+\s*to\s*\+?\s*(\d+)\s*", x) for x in lines) if r]
                found = ranges if len(ranges) == 1 else []
            if not found:
                continue
            values = []
            for f in found:
                # Min / typ / max columns carry the unit once: take up to two bare numbers before the first match.
                before = []
                if f is found[0]:
                    run = re.search(r"((?:(?<![\w.])\d+(?:\.\d+)?\s+){1,2})$", f.string[: f.start()])
                    before = run.group(1).split() if run else []
                for text in [*before, f.group(1)]:
                    v = float(text)
                    if field == "rds_on_mOhm" and f.group(2) != "m":
                        v *= 1000
                    if field == "iout_max" and f.group(2) == "m":
                        v /= 1000
                    values.append(v)
            columns = re.findall(rf"(?<![\w.]){NUM}(?![\w.])", tail[:found[0].end()]) if field in THERMAL and found[0].string == tail else []
            packaged = len(codes) > 1 and len(columns) == len(codes)
            if packaged:                        # one column per package, not min / typ / max
                mine = [i for i, code in enumerate(codes) if code in part.upper()]
                values = [float(columns[i]) for i in (mine if len(mine) == 1 else range(len(codes)))]
            values = [v for v in values if lo <= v <= hi]
            if not values:
                continue
            # Min / typ / max columns: take the worst case for limits, the typical for the rest.
            v = max(values) if field in ("tj_max", "rds_on_mOhm", "iout_max", "theta_ja", "theta_jb", "theta_jc") or packaged else (
                values[len(values) // 2])
            name = field
            if field == "theta_jc" and re.search(r"bot|pad", line, re.I):
                name = "theta_jc_bot"
            if field == "efficiency":
                v /= 100
                values = [x / 100 for x in values]
            if field == "tj_max" and found[0].string != tail and found[0].string != line:
                line = f"{line.strip()} | {found[0].string.strip()}"
            hit = dict(field=name, value=v, candidates=sorted(set(values)), page=page, snippet=line.strip()[:200])
            if field == "rds_on_mOhm" and len(values) >= 2:       # "2.6 3.3 mΩ": typical then maximum. The maximum is the default.
                hit.update(typ=values[-2], max=values[-1])
            if absolute:
                hit["absolute"] = True
            out.append(hit)
    return out


def check(values):
    """Warnings for a set of confirmed values {field: number}. A wrong label shows up as numbers that cannot all be true."""
    w = []
    ja = values.get("theta_ja")
    for f, label in (("theta_jc", "θJC"), ("theta_jc_bot", "θJC (bottom)"), ("theta_jb", "θJB")):
        if ja and values.get(f) is not None and values[f] >= ja:
            w.append(f"{label} ({values[f]:g}) must be smaller than θJA ({ja:g}): one of them is probably the wrong number.")
    if ja and values.get("psi_jt") is not None and values["psi_jt"] > ja:
        w.append(f"ψJT ({values['psi_jt']:g}) is larger than θJA ({ja:g}).")
    for f, (_, _, (lo, hi)) in RULES.items():
        name = "theta_jc" if f == "theta_jc_bot" else f
        if f in values and not lo <= values[f] <= hi:
            w.append(f"{f} = {values[f]:g} is outside the plausible range {lo:g} to {hi:g}.")
    return w


def best(found):
    """{field: value} from extracted hits, the chosen value of each field (the first hit of a field wins)."""
    out = {}
    for h in found:
        out.setdefault(h["field"], h["value"])
    return out


def read(path, head_pages=3, max_pages=80):
    """One pass over the PDF. -> (text of the first pages, hits). pdfium reads a 77-page datasheet in 0.7 s where pdfplumber took 12.6 s."""
    import pypdfium2 as pdfium

    found, seen, head = [], set(), []
    doc = pdfium.PdfDocument(str(path))
    try:
        for n in range(min(len(doc), max_pages)):
            page = doc[n]
            text = page.get_textpage().get_text_range()
            page.close()
            if n < head_pages:
                head.append(text)
            for hit in extract_lines(text.splitlines(), n + 1, Path(path).stem):
                key = (hit["field"], hit["value"])
                if key not in seen:
                    seen.add(key)
                    found.append(hit)
    finally:
        doc.close()
    # The first hit of a field is the one offered: an absolute maximum is a damage limit, so an operating limit comes before it.
    return " ".join(head), sorted(found, key=lambda h: bool(h.get("absolute")))


def extract(path):
    return read(path)[1]
