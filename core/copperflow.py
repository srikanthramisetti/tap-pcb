"""DC current through the copper of one net: voltage drop, Joule heat and current density from the Gerber copper.

Each copper layer is a bitmap. A pixel joins its four neighbours with conductance t / rho (a square of copper); plated
barrels join layers. Current enters and leaves at discs around the terminal positions. Only the copper connected to a
terminal (directly or through barrels of the same net) is solved.
"""
import numpy as np
import scipy.sparse as sp
from scipy.ndimage import label

from . import fabrication

PX_PER_MM = 8.0
MAX_PX = 3_000_000
PAD_RADIUS_MM = 0.4      # shortcut: terminals are discs of this radius; real pad shapes are not read from the netlist
PLATING_UM = 25.0


def _layers(parsed, layers):
    cu = [l for l in layers if l["kind"] == "copper" and l["file"] in parsed]
    order = {"top": 0, "inner": 1, "bottom": 2}
    cu.sort(key=lambda l: (order.get(l["side"], 1), l["order"] or 0))
    return cu


def solve(folder, overrides, path, thickness_um, rho, pad_radius_mm=PAD_RADIUS_MM, px_per_mm=PX_PER_MM, plating_um=PLATING_UM):
    """path: {sources: [{x, y, layer, amps}], sinks: [{x, y, layer, amps}], vias: [{x, y, d}], board_t_mm}.

    layer is 0 (all layers) or the copper layer number from the top. thickness_um: one value per copper layer.
    Returns a dict of results (see the end of the function).
    """
    rec, parsed, _ = fabrication.analyse(folder, overrides)
    box = rec["outline"]
    layers = _layers(parsed, rec["layers"])
    n = len(layers)
    if len(thickness_um) != n:
        raise ValueError(f"{n} copper layers but {len(thickness_um)} thicknesses")
    r = fabrication.Raster(box)
    r.scale = min(px_per_mm, (MAX_PX / ((box[2] - box[0]) * (box[3] - box[1]) + 1e-9)) ** 0.5)
    r.w, r.h = int(np.ceil((box[2] - box[0]) * r.scale)) + 1, int(np.ceil((box[3] - box[1]) * r.scale)) + 1
    masks = [fabrication.draw(parsed[l["file"]], r) for l in layers]
    labels = [label(m)[0] for m in masks]
    pix_m = 1e-3 / r.scale

    def px(x, y):
        a, b = r.px(x, y)
        return int(round(b)), int(round(a))                       # row, col

    def disc(x, y, layer):
        """Copper pixels around (x, y) on the given layer (0: every layer): [(layer index, row, col)]."""
        row, col = px(x, y)
        rad = max(int(round(pad_radius_mm * r.scale)), 1)
        out = []
        for li in (range(n) if layer == 0 else [layer - 1]):
            if not 0 <= li < n:
                continue
            for dr in range(-rad, rad + 1):
                for dc in range(-rad, rad + 1):
                    rr, cc = row + dr, col + dc
                    if dr * dr + dc * dc <= rad * rad and 0 <= rr < r.h and 0 <= cc < r.w and masks[li][rr, cc]:
                        out.append((li, rr, cc))
        return out

    terms = {"sources": [], "sinks": []}
    for kind in terms:
        for t in path[kind]:
            d = disc(t["x"], t["y"], t["layer"])
            if not d:
                raise ValueError(f"No copper under the terminal at ({t['x']:.2f}, {t['y']:.2f}) mm on layer {t['layer'] or 'any'}: check the alignment of the netlist and the Gerber files.")
            terms[kind].append((d, float(t["amps"])))
    if not terms["sources"] or not terms["sinks"]:
        raise ValueError("A current path needs at least one source and one sink.")
    amps_in, amps_out = sum(a for _, a in terms["sources"]), sum(a for _, a in terms["sinks"])
    if abs(amps_in - amps_out) > 1e-9 * max(amps_in, 1):
        raise ValueError(f"Current in ({amps_in:g} A) and out ({amps_out:g} A) differ.")

    # Barrels of this net: pixels joined across layers.
    barrels = []
    for v in path.get("vias", []):
        spots = [(li,) + px(v["x"], v["y"]) for li in range(n)]
        spots = [s for s in spots if 0 <= s[1] < r.h and 0 <= s[2] < r.w and masks[s[0]][s[1], s[2]]]
        if len(spots) >= 2:
            rad = v["d"] / 2e3
            area = np.pi * (rad ** 2 - max(rad - plating_um * 1e-6, 0) ** 2)
            barrels.append((spots, rho * path["board_t_mm"] * 1e-3 / area))

    # Which (layer, label) regions take part: grow from the terminals through the barrels.
    take = {(li, int(labels[li][rr, cc])) for kind in terms for d, _ in terms[kind] for li, rr, cc in d}
    grew = True
    while grew:
        grew = False
        for spots, _ in barrels:
            keys = [(li, int(labels[li][rr, cc])) for li, rr, cc in spots]
            if any(k in take for k in keys) and not all(k in take for k in keys):
                take |= set(keys)
                grew = True
    index = [np.full(m.shape, -1, np.int64) for m in masks]
    total = 0
    for li in range(n):
        sel = np.isin(labels[li], [k[1] for k in take if k[0] == li]) & masks[li]
        index[li][sel] = np.arange(total, total + int(sel.sum()))
        total += int(sel.sum())
    hubs = total
    total += len(barrels)

    rows, cols, vals = [], [], []
    edges = []              # (a, b, g, layer index) for the power and density maps
    for li in range(n):
        g = thickness_um[li] * 1e-6 / rho
        idx = index[li]
        for a, b in ((idx[:, :-1], idx[:, 1:]), (idx[:-1, :], idx[1:, :])):
            ok = (a >= 0) & (b >= 0)
            ea, eb = a[ok], b[ok]
            rows.append(ea); cols.append(eb); vals.append(np.full(len(ea), g))
            edges.append((ea, eb, g, li))
    for k, (spots, rv) in enumerate(barrels):
        for li, rr, cc in spots:
            a = index[li][rr, cc]
            if a >= 0:
                rows.append(np.array([a])); cols.append(np.array([hubs + k])); vals.append(np.array([2.0 / rv]))
    A = np.concatenate(rows), np.concatenate(cols), np.concatenate(vals)
    W = sp.coo_matrix((A[2], (A[0], A[1])), (total, total)).tocsr()
    W = W + W.T
    L = sp.diags(np.asarray(W.sum(axis=1)).ravel()) - W
    b = np.zeros(total)
    for d, a in terms["sources"]:
        ids = [index[li][rr, cc] for li, rr, cc in d]
        b[ids] += a / len(ids)
    sink_ids = []
    for d, a in terms["sinks"]:
        ids = [index[li][rr, cc] for li, rr, cc in d]
        b[ids] -= a / len(ids)
        sink_ids.append(ids)
    ground = sink_ids[0][0]
    keep = np.ones(total, bool)
    keep[ground] = False
    Lr = L[keep][:, keep].tocsr()
    import pyamg

    ml = pyamg.smoothed_aggregation_solver(Lr)
    res = []
    x = ml.solve(b[keep], tol=1e-10, maxiter=400, residuals=res)
    v = np.zeros(total)
    v[keep] = x
    # results
    mean = lambda d: float(np.mean([v[index[li][rr, cc]] for li, rr, cc in d]))
    drops = [mean(d) - mean(terms["sinks"][0][0]) for d, _ in terms["sources"]]
    sink_v = [mean(d) for d, _ in terms["sinks"]]
    power = np.zeros((n, r.h, r.w))
    # nodes of layer li are numbered in raster order from first[li]: row/col of node k is where_of[li][.][k - first[li]]
    where_of = [np.nonzero(index[li] >= 0) for li in range(n)]
    first = [int(index[li][index[li] >= 0].min()) if (index[li] >= 0).any() else 0 for li in range(n)]
    jmax, jat = 0.0, None
    per_layer = []
    for ea, eb, g, li in edges:
        dv = v[ea] - v[eb]
        p = g * dv ** 2
        j = g * np.abs(dv) / (pix_m * thickness_um[li] * 1e-6)            # A/m2 across a pixel-wide strip
        per_layer.append(float(p.sum()))
        if len(j) and j.max() > jmax:
            k = int(np.argmax(j))
            where = np.argwhere(index[li] == ea[k])[0]
            jmax, jat = float(j.max()), (li, int(where[0]), int(where[1]))
        rr_, cc_ = where_of[li]
        np.add.at(power[li], (rr_[ea - first[li]], cc_[ea - first[li]]), p / 2)
        np.add.at(power[li], (rr_[eb - first[li]], cc_[eb - first[li]]), p / 2)
    via_p = 0.0
    for k, (spots, rv) in enumerate(barrels):
        for li, rr, cc in spots:
            a = index[li][rr, cc]
            if a >= 0:
                via_p += (2.0 / rv) * (v[a] - v[hubs + k]) ** 2
    joule = float(sum(per_layer) + via_p)
    cell = max(int(r.scale), 1)                                              # 1 mm cells for the map
    hh, ww = -(-r.h // cell), -(-r.w // cell)
    pad = np.pad(power, ((0, 0), (0, hh * cell - r.h), (0, ww * cell - r.w)))
    coarse = pad.reshape(n, hh, cell, ww, cell).sum(axis=(2, 4))
    return dict(
        amps=amps_in, joule_W=joule, via_W=float(via_p), layer_W={layers[i]["name"]: per_layer[i] for i in range(n)},
        drop_V=[float(d) for d in drops], resistance_mOhm=float(drops[0] / amps_in * 1e3) if amps_in else None,
        sink_V=[float(s - sink_v[0]) for s in sink_v],
        peak_A_per_mm2=jmax / 1e6, peak_at_mm=[float(box[0] + jat[2] / r.scale), float(box[3] - jat[1] / r.scale)] if jat else None,
        peak_layer=layers[jat[0]]["name"] if jat else None, px_per_mm=float(r.scale), nodes=int(total), barrels=len(barrels),
        map=dict(cell_mm=cell / r.scale, x0=float(box[0]), y1=float(box[3]), watts=coarse.sum(0).round(9).tolist(), layer_watts=coarse.round(9).tolist()),
        converged=bool(len(res) < 400))
