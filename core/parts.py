"""Part classes from reference designators: the automatic first guess behind step 2 and the BOM merge."""
import re
from functools import lru_cache

from . import data

REVIEW = "review"
# Part classes that carry no dissipation: shown in a collapsed group and never asked for thermal data.
QUIET = ("testpoint", "nothermal")
# A footprint name settles it where the designator does not (a custom "TestPoint_Pad" labelled X1).
QUIET_FOOTPRINT = re.compile(r"(?i)test.?point|test.?pad|mounting.?hole|fiducial|solder.?jumper|jumper|(^|[^a-z])logo|mountinghole")


@lru_cache(maxsize=1)
def _defaults():
    return data("part_defaults")


def classes():
    return {k: dict(label=v["label"]) for k, v in _defaults()["classes"].items()}


def ref_of(name):
    """'C12', 'D2 #1' and 'U3_body' -> 'C12', 'D2', 'U3'; anything that is not a designator -> None."""
    if re.match(r"(?i)\s*NAUO\d*(?![A-Za-z0-9])", name or ""):
        return None  # a STEP occurrence id, not a designator
    m = re.match(r"^\s*([A-Za-z]{1,4}\d+[A-Za-z]?)(?![A-Za-z0-9])|^\s*([A-Za-z]{1,4}\d+[A-Za-z]?)_", name or "")
    return (m.group(1) or m.group(2)).upper() if m else None


def classify(ref, value="", package=""):
    """(class id, reason). Unknown or ambiguous designators go to REVIEW, never to a guess."""
    if package and QUIET_FOOTPRINT.search(package):
        return "nothermal", "footprint name says test point, hole, fiducial or jumper"
    if not ref:
        return REVIEW, "not a reference designator"
    letters = re.match(r"[A-Za-z]+", ref).group(0).upper()
    table = _defaults()["prefixes"]
    cls = table.get(letters)
    if cls is None:
        return REVIEW, f"prefix {letters} is not one of the known designators"
    if cls == "diode" and re.search(r"(?i)\bled\b|led[_-]", f"{value} {package}"):
        return "led", "D with LED in the value or footprint"
    return cls, f"prefix {letters}"


def default_material(cls):
    entry = _defaults()["classes"].get(cls)
    return entry and dict(material=entry["material"], source=entry["source"], unverified=entry["unverified"])


def label(cls):
    return "Needs review" if cls == REVIEW else _defaults()["classes"][cls]["label"]


def apply(bodies, parts=None, only_unset=True):
    """Fills part class, reference and default material on component bodies. Never overwrites a user's choice.

    bodies: project bodies; parts: pick-and-place rows [{ref, value, package}] or None.
    """
    by_ref = {p["ref"].upper(): p for p in (parts or [])}
    for b in bodies:
        if b.get("group", "board") != "board" or b.get("role") not in ("component", None, ""):
            continue
        src = b.setdefault("src", {})
        ref = ref_of(b["name"])
        row = by_ref.get(ref) if ref else None
        if ref:
            b["ref"] = ref
        if src.get("part") != "user":
            cls, why = classify(ref, (row or {}).get("value", ""), (row or {}).get("package", ""))
            b["part"], b["part_why"], src["part"] = cls, why, "default"
        # A material that arrived without a source mark (an older project, the sample) was chosen by someone: keep it.
        if src.get("material") != "user" and b["part"] != REVIEW and not (b.get("material") and "material" not in src):
            d = default_material(b["part"])
            b["material"], src["material"] = d["material"], "default"
        if src.get("role") != "user" and not b.get("role"):
            b["role"], src["role"] = ("component" if b["part"] != REVIEW else None), "default"


def report(bodies, parts=None, quiet=frozenset()):
    """How the STEP bodies line up with the pick-and-place list (by designator)."""
    by_ref = {p["ref"].upper() for p in (parts or [])}
    comp = [b for b in bodies if b.get("role") == "component"]
    refs = {ref_of(b["name"]) for b in comp} - {None}
    return dict(have_parts=bool(parts), parts=len(by_ref), bodies=len(comp), matched=len(refs & by_ref),
                unmatched_bodies=sorted(refs - by_ref) if parts else [], no_designator=sorted(b["name"] for b in comp if not ref_of(b["name"]))[:50],
                unmatched_parts=sorted(by_ref - refs - quiet) if parts else [], quiet_missing=len((by_ref - refs) & quiet) if parts else 0,
                review=sum(1 for b in comp if b.get("part") == REVIEW))
