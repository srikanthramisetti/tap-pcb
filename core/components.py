"""Dissipated power per part type, and the reusable parts library."""
import json
import os
import re
from pathlib import Path

import numpy as np

TYPES = ("generic", "ldo", "buck", "boost", "mosfet", "resistor", "diode", "ic")


def _need(c, *keys):
    missing = [k for k in keys if c.get(k) in (None, "")]
    if missing:
        raise ValueError(f"{c.get('name', 'component')}: enter {', '.join(missing)}")
    return [float(c[k]) for k in keys]


def efficiency_at(c, iload):
    curve = c.get("efficiency_curve")
    if curve:
        pts = np.array(sorted(curve), float)
        return float(np.interp(iload, pts[:, 0], pts[:, 1]))
    return _need(c, "efficiency")[0]


def rds_rise(tj):
    """Rds(on) at a junction temperature over its 25 °C value, for a part whose own coefficient was not entered: a curve through the
    IRLR7843 datasheet (Fig. 4: 1.24 at 85, 1.50 at 140, 1.67 at 175 °C), within 1 %. Other silicon MOSFETs are similar, not equal."""
    x = tj - 25
    return 1 + 0.0037 * x + 5e-6 * x * x


def power(c, t_junction=None):
    """(watts, formula with numbers). A user override wins."""
    if c.get("power_override") not in (None, ""):
        return float(c["power_override"]), f"user override: {float(c['power_override']):.3g} W"
    kind = c.get("type", "generic")
    if kind == "ldo":
        vin, vout, i = _need(c, "vin", "vout", "iload")
        iq = float(c.get("iq_mA") or 0) / 1000
        p = (vin - vout) * i + vin * iq
        return max(p, 0), f"(Vin − Vout)·I + Vin·Iq = ({vin:g} − {vout:g})·{i:g} + {vin:g}·{iq:g} = {p:.3g} W"
    if kind in ("buck", "boost"):
        vout, i = _need(c, "vout", "iload")
        eta = efficiency_at(c, i)
        if not 0 < eta <= 1:
            raise ValueError(f"{c.get('name')}: efficiency must be between 0 and 1")
        p = vout * i * (1 - eta) / eta
        return p, f"Pout·(1 − η)/η = {vout * i:.3g}·(1 − {eta:.3g})/{eta:.3g} = {p:.3g} W"
    if kind == "mosfet":
        i, rds = _need(c, "iload", "rds_on_mOhm")
        tj = t_junction if t_junction is not None else float(c.get("rds_temp_C") or 85)
        r = rds / 1000 * (1 + float(c["rds_tc_pct"]) / 100 * (tj - 25) if c.get("rds_tc_pct") not in (None, "") else rds_rise(tj))
        sw = float(c.get("switching_W") or 0)
        return i * i * r + sw, f"I²·Rds({tj:.0f} °C) + Psw = {i:g}²·{r * 1000:.3g} mΩ + {sw:g} = {i * i * r + sw:.3g} W"
    if kind == "resistor":
        i, r = _need(c, "iload", "resistance_ohm")
        return i * i * r, f"I²·R = {i:g}²·{r:g} = {i * i * r:.3g} W"
    if kind == "diode":
        i, vf = _need(c, "iload", "vf")
        return vf * i, f"Vf·I = {vf:g}·{i:g} = {vf * i:.3g} W"
    watts = float(c.get("watts") or 0)
    return watts, f"entered directly: {watts:.3g} W"


def user_dir():
    d = Path(os.environ.get("PCBSIM_HOME") or Path(os.environ.get("APPDATA", Path.home())) / "PCBThermalSim")
    d.mkdir(parents=True, exist_ok=True)
    return d


def library():
    f = user_dir() / "parts_library.json"
    if not f.exists():
        return {}
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        f.replace(f.with_suffix(".damaged.json"))   # keep it for recovery instead of overwriting it
        return {}


def save_part(part_number, part):
    """Stores one entry; part None removes it."""
    lib = library()
    if part is None:
        lib.pop(part_number, None)
    else:
        lib[part_number] = {**part_values(part), **{k: part[k] for k in ABOUT if part.get(k)}}
    tmp = user_dir() / "parts_library.tmp"
    tmp.write_text(json.dumps(lib, indent=1), encoding="utf-8")
    tmp.replace(user_dir() / "parts_library.json")
    return lib


def _flat(x):
    return re.sub(r"[^a-z0-9]", "", str(x or "").lower())


def find_library(lib, mpn="", value="", footprint=""):
    """The library key that belongs to a BOM part, or None. Exact key first; then a library name that is the start of the BOM
    part number once spaces and dashes are ignored ('TLP 281-4' for 'TLP281-4(TP,F)'); then the part number inside the datasheet
    file name the entry was read from ('~ SOT-23-5' read from '...TLV62569DBVR....pdf')."""
    exact = [k for k in (mpn, f"{value} {footprint}".strip() if value and value != "-" else "") if k]
    for k in exact:
        if k in lib:
            return k
    m = _flat(mpn)
    if len(m) < 4:
        return None
    best, best_len = None, 0
    for key, part in lib.items():
        names = {_flat(key), _flat(key.split()[0] if key.split() else "")}
        for n in names:
            if len(n) >= 5 and m.startswith(n) and len(n) > best_len:
                best, best_len = key, len(n)
        if best is None and m in _flat(part.get("source")):
            best, best_len = key, 1
    return best


# What describes one use of a part and not the part itself: never copied to or from the library.
NOT_PART = ("id", "body", "name", "footprint", "package", "mpn", "pins", "vin", "iload", "watts", "power_override", "lib", "library_key", "auto")
ABOUT = ("type", "sources", "source", "snippets")
TYPED = "entered by you"


def part_values(part):
    """The datasheet values of a library entry, without the empty ones."""
    return {k: v for k, v in part.items() if k not in NOT_PART + ABOUT and v not in (None, "")}


def link(c, lib, row, part_class=None):
    """Brings one component row in step with its BOM row {mpn, value, footprint} and the parts library. Returns True when the row changed.

    c["lib"] remembers what the BOM and the library gave. A value that still equals it follows the library: it is filled, replaced or taken
    away. A value the user typed, or cleared, differs from it and is left alone."""
    before = json.dumps(c, sort_keys=True, default=str)
    given = c.get("lib")
    if given is None:       # a row from 3.0 or older: what equals the library came from it, everything else counts as typed
        now = part_values(lib.get(c.get("library_key")) or {})
        given = {k: v for k, v in now.items() if c.get(k) == v}
        if c.get("mpn") and c["mpn"] == row.get("mpn"):
            given["mpn"] = c["mpn"]
        told = (lib.get(c.get("library_key")) or {}).get("sources", {})
        c["sources"] = {k: TYPED if k in now and k not in given and v == told.get(k) else v for k, v in (c.get("sources") or {}).items()}
    follows = lambda k: c.get(k) == given[k] if k in given else c.get(k) in (None, "")
    lib_now, sources = {}, dict(c.get("sources") or {})

    def put(k, v, source=None):
        if follows(k):
            sources.pop(k, None)
            if v is None:
                c.pop(k, None)
            else:
                c[k] = v
                if source:
                    sources[k] = source
        if v is not None:
            lib_now[k] = v

    if row.get("mpn") or "mpn" in given:
        put("mpn", row.get("mpn") or None)
    key = find_library(lib, c.get("mpn") or "", row.get("value", ""), row.get("footprint", ""))
    part = lib[key] if key else {}
    values = part_values(part)
    for k in [*values, *(k for k in given if k not in values and k not in ("mpn", "type"))]:
        put(k, values.get(k), (part.get("sources") or {}).get(k))
    guess = part.get("type") or ("mosfet" if part_class == "transistor" and part.get("rds_on_mOhm") else None)
    if c.get("type", "generic") == given["type"] if "type" in given else c.get("type", "generic") == "generic" and not float(c.get("watts") or 0):
        if guess or "type" in given:
            c["type"] = guess or "generic"
        if guess:
            lib_now["type"] = guess
    elif "type" in given:
        lib_now["type"] = given["type"]
    c["sources"], c["lib"] = sources, lib_now
    c["source"] = ", ".join(dict.fromkeys(re.sub(r" p\.\d+$", "", v) for v in sources.values() if v != TYPED)) or (part.get("source") if values else None)
    if key:
        c["library_key"], c["auto"] = key, f"library: {key}"
    elif c.pop("library_key", None):
        c["auto"] = "not in the parts library"
    for k in ("sources", "source"):
        if not c[k]:
            del c[k]
    return json.dumps(c, sort_keys=True, default=str) != before
