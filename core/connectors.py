"""Which connectors carry power: read from the copper of the nets that reach their pins, not from the part name.

For every pin of a connector the net's copper is found on each Gerber copper layer and its typical width measured
(the median distance from the centre line to the edge, doubled). A wide trace or a plane is power; a thin one is signal.
"""
import json
import re

import numpy as np
from scipy.ndimage import distance_transform_edt, label, maximum_filter

from . import components, fabrication
from .copperflow import _layers

# shortcut: 0.5 mm of 1 oz copper carries roughly 1.5 A for a 10 K rise (IPC-2221 external curve); a rule of thumb for sorting
# connectors, not a rating. Entering real currents (Power step) overrides it.
HIGH_WIDTH_MM = 0.5
POWER_NAME = re.compile(r"(?i)^[+-]?(vbat|batt|vcc|vdd|vin|vout|vbus|vsys|vmot|pwr|power|pyro|fire|squib|ign)|^[+-]?\d+v\d*$")
# A net named like a signal is a signal however wide its copper is (a GPIO may run on a wide trace or a pour).
SIGNAL_NAME = re.compile(r"(?i)gpio|ctrl|ctl|sig\b|scl|sda|miso|mosi|sck|clk|uart|\btx|\brx|swd|swclk|data|adc|pwm|enable|reset|nrst|sense|detect|cont")
GROUND = re.compile(r"(?i)gnd|vss|earth|^0v$")


def _store():
    return components.user_dir() / "ignored_parts.json"


def remembered_ignores():
    """Parts the user marked 'no dissipation', across projects, by '<value> <footprint>'."""
    try:
        return set(json.loads(_store().read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def remember_ignores(keys, ignore=True):
    have = remembered_ignores()
    have = have | set(keys) if ignore else have - set(keys)
    _store().write_text(json.dumps(sorted(have)), encoding="utf-8")


def _width_mm(mask, region, scale):
    """Typical width of one connected copper region: 2 x the median distance to the edge along its ridge."""
    dist = distance_transform_edt(region)
    ridge = region & (dist >= maximum_filter(dist, size=3) - 1e-9) & (dist > 0)
    return float(2 * np.median(dist[ridge]) / scale) if ridge.any() else 0.0


def classify(rec, parsed, points, refs):
    """{ref: {level: 'high'|'signal'|'unknown', nets: [{net, width_mm}], why}} for the given connector designators.

    rec, parsed: from fabrication.analyse (already read by the caller); points: fabrication.netlist_points(...).
    Only pins of `refs` are measured.
    """
    layers = _layers(parsed, rec["layers"])
    mine = [p for p in points if p["ref"].upper() in refs and not p["via"]]
    if not layers or not mine:
        return {r: dict(level="unknown", nets=[], why="no copper layers or no netlist records for this part") for r in refs}
    r = fabrication.Raster(rec["outline"])
    masks = [fabrication.draw(parsed[l["file"]], r) for l in layers]
    labels = [label(m)[0] for m in masks]
    cache, out = {}, {}
    for ref in sorted(refs):
        nets = {}
        for p in (q for q in mine if q["ref"].upper() == ref):
            a, b = r.px(p["x"], p["y"])
            row, col = int(round(b)), int(round(a))
            widths = []
            for li in (range(len(layers)) if p["layer"] == 0 else [p["layer"] - 1]):
                if not (0 <= li < len(layers) and 0 <= row < r.h and 0 <= col < r.w):
                    continue
                lab = int(labels[li][row, col])
                if lab:
                    if (li, lab) not in cache:
                        cache[(li, lab)] = _width_mm(masks[li], labels[li] == lab, r.scale)
                    widths.append(cache[(li, lab)])
            w = max(widths, default=None)
            n = nets.setdefault(p["net"], dict(net=p["net"], width_mm=None))
            if w is not None:
                n["width_mm"] = max(w, n["width_mm"] or 0)
        rows = list(nets.values())
        hot = [n for n in rows if not GROUND.search(n["net"]) and not SIGNAL_NAME.search(n["net"]) and ((n["width_mm"] or 0) >= HIGH_WIDTH_MM or POWER_NAME.search(n["net"]))]
        measured = [n for n in rows if n["width_mm"] is not None]
        if hot:
            level, why = "high", "; ".join(f"{n['net']}: " + (f"{n['width_mm']:.2f} mm copper" if n["width_mm"] is not None else "power-style net name") for n in hot[:3])
        elif measured:
            level, why = "signal", f"widest non-ground copper on its pins is {max((n['width_mm'] for n in measured if not GROUND.search(n['net'])), default=0):.2f} mm"
        else:
            level, why = "unknown", "no copper found under its pins: check the Gerber and netlist alignment"
        out[ref] = dict(level=level, nets=rows[:12], why=why)
    for ref in refs:
        out.setdefault(ref, dict(level="unknown", nets=[], why="not in the netlist"))
    return out
