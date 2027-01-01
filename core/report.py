"""PDF report with reportlab; plots with matplotlib."""
import base64
import datetime
import io
from xml.sax.saxutils import escape

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.collections import PolyCollection
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (Image, KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle)

from . import __version__, data, loads

ACCURACY = ("This is an engineering estimator for ranking hotspots, comparing placements and finding weak solder "
            "joints. It is not a certified replacement for Ansys or for environmental testing.")
LIMITS = [
    "No CFD: convection uses published formulas for vertical and level plates, with the rocket (or the board alone) in the orientation stated above.",
    "Radiation uses a single mean-radiant node per enclosure, not computed view factors.",
    "Structural analysis is linear elastic. Solder creep and plasticity are not integrated.",
    "PCB stiffness is isotropic and uses the average copper share of the board; the heat flow uses the copper as drawn.",
    "Vibration and shock fatigue are not analysed.",
    "Board: a via barrel conducts through its copper wall only, any filling is left out, and so is the solder mask layer.",
    "Harness and battery losses are not fed back into the thermal model.",
]
MODES = {"board": "PCB only: the bare board in open air, no structure", "structure": "PCB in structure: the board mounted inside the rocket"}
THEMES = {
    "dark": dict(page="#0a0a12", text="#e4e8f5", muted="#9aa3c0", accent="#00f0ff", line="#2e3352", head="#171929"),
    "white": dict(page="#ffffff", text="#14161f", muted="#4a5170", accent="#00707a", line="#b8bdd0", head="#e9ebf4"),
}
SEV = {"critical": "#d5104f", "caution": "#a86f00", "info": "#4a5170"}


def _fig(fig, width=174):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=160, facecolor="white", bbox_inches="tight")
    w, h = fig.get_size_inches()
    plt.close(fig)
    buf.seek(0)
    return Image(buf, width=width * mm, height=width * mm * h / w)


def _render_3d(fields, key, title, keep):
    """Isometric view of the chosen bodies' surface coloured by temperature (painter's algorithm)."""
    p, tri, T = fields["positions"], fields["indices"], fields[key]
    tri = tri[np.isin(fields["vertex_body"][tri[:, 0]], keep)]
    c, s = np.cos(np.radians(35)), np.sin(np.radians(35))
    # Look down on the thinnest direction of what is shown (the board normal), tilted for depth.
    used = p[np.unique(tri)]
    order_axes = np.argsort(np.ptp(used, axis=0))[::-1]
    p = p[:, [order_axes[0], order_axes[2], order_axes[1]]]
    a, b = np.cos(np.radians(55)), np.sin(np.radians(55))
    R = np.array([[1, 0, 0], [0, b, -a], [0, a, b]]) @ np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    q = p @ R.T
    order = np.argsort(q[tri].mean(axis=1)[:, 2])
    fig, ax = plt.subplots(figsize=(7, 5))
    coll = PolyCollection(q[tri[order], :2], array=T[tri[order]].mean(axis=1), cmap="inferno", edgecolors="face",
                          linewidths=0.2)
    ax.add_collection(coll)
    ax.autoscale()
    ax.set_aspect("equal")
    ax.axis("off")
    ax.set_title(title, fontsize=10)
    fig.colorbar(coll, ax=ax, shrink=0.8, label="°C")
    return _fig(fig, 150)


def _layers(fields, view):
    """Steady temperature of every copper layer as solved, with the heat flow through it as arrows. One scale for all layers."""
    T, q, xy, n = fields["layer_steady"], fields["arrow_q"], fields["arrow_xy"], len(view["names"])
    lo, hi = float(np.nanmin(T)), float(np.nanmax(T))
    x0, y1, w, h = view["x0"], view["y1"], view["w_mm"], view["h_mm"]
    cols = min(n, 2)
    rows = -(-n // cols)
    fig, axes = plt.subplots(rows, cols, figsize=(9, 4.1 * rows * min(max(h / w, 0.5), 1.6) + 0.6), squeeze=False, layout="constrained")
    for ax in axes.ravel()[n:]:
        ax.axis("off")
    for i, (ax, name) in enumerate(zip(axes.ravel(), view["names"])):
        extent = (x0, x0 + w, y1 - h, y1)
        im = ax.imshow(T[i], extent=extent, cmap="inferno", vmin=lo, vmax=max(hi, lo + 1), interpolation="nearest")
        cu = fields["layer_copper"][i] > 127
        if cu.any() and not cu.all():
            ax.contour(np.linspace(x0, x0 + w, cu.shape[1]), np.linspace(y1, y1 - h, cu.shape[0]), cu, levels=[0.5], colors="white", linewidths=0.25, alpha=0.6)
        size = np.hypot(q[i, :, 0], q[i, :, 1])
        top = float(np.percentile(size, 98)) or 1.0
        show = size > 0.02 * top
        length = view["step_mm"] * 1.7 * np.minimum(size[show], top) / top
        ax.quiver(xy[show, 0], xy[show, 1], *(q[i, show].T / size[show] * length), angles="xy", scale_units="xy", scale=1, pivot="mid", color="#00c8e0", width=0.0028)
        ax.set_title(f"{name}: longest arrows {top / 1000:.2g} W per mm of width or more", fontsize=8)
        ax.tick_params(labelsize=6)
    fig.colorbar(im, ax=axes.ravel().tolist(), shrink=0.7, label="°C")
    return _fig(fig)


def _line(series, xlabel, ylabel, title, hlines=()):
    fig, ax = plt.subplots(figsize=(8, 2.8))
    for label, x, y in series:
        ax.plot(x, y, label=label, linewidth=1.2)
    for label, y in hlines:
        ax.axhline(y, linestyle="--", linewidth=0.8, color="#d5104f", label=label)
    ax.set(xlabel=xlabel, ylabel=ylabel)
    ax.set_title(title, fontsize=10)
    ax.grid(alpha=0.3)
    ax.legend(fontsize=7, ncol=3)
    return _fig(fig)


def _tj(c, f):
    return f"would shut down (above {c['t_shutdown']:g})" if c.get("shuts_down") else f(c["tj"])


def _loads(results, para, table, h2, f):
    """PCB only: the loads that were applied and how far they can go."""
    got, lim, out = results.get("loads") or {}, results.get("limits") or {}, []
    if got:
        s = got["supply"]
        out += [para("Loads", h2), table(["Output", "Delivered by", "Entered A", "Applied A", "Source"],
                [[o["name"], o["feed"], f(o["asked"], 3), f(o["amps"], 3), o["assumed"] or "user entry"] for o in got["outputs"]], [44, 40, 24, 24, 42])]
        out += [Spacer(1, 4), table(["Rail of", "Output V", "Worst input V", "Current A", "Rated A"],
                [[r["name"], f(r["volts"], 2), f(r["vin"], 2), f(r["amps"], 3), f(r["rated"], 2)] for r in got["rails"]]
                + [["Supply", f"{s['v_min']:g} to {s['v_max']:g}", "–", f(s["amps"], 3), f(s["rated"], 2)]], [44, 30, 30, 30, 30])]
    top = lim.get("all")
    if top:
        out += [para("Maximum safe load", h2), para(loads.safe_text(lim, got) + ", all outputs together."),
                para(f"{top['text']} Limit of every part, here and in the table of temperatures: datasheet maximum junction temperature minus {lim['margin_K']:g} K.")]
        out += [para("• " + t) for t in top["fixes"]]
        out += [Spacer(1, 4), table(["Output, others at their applied load", "Applied A", "Maximum safe A", "What limits it"],
                [[r["name"], f(r["design"], 3), f(r["amps"], 3), r["text"]] for r in lim["each"]], [48, 22, 28, 76])]
    if lim.get("blind"):
        out.append(para("Not checked, because no maximum junction temperature is known: " + ", ".join(lim["blind"]) + "."))
    return out


def build(path, project, results, fields=None, images=(), white=True):
    if not results.get("board_view"):       # the service checks the files too; a report never shows figures from averaged copper
        raise ValueError("These results were not calculated from the board's Gerber copper. Load the fabrication files and simulate again.")
    th = THEMES["white" if white else "dark"]
    col = {k: colors.HexColor(v) for k, v in th.items()}
    base = ParagraphStyle("body", fontName="Helvetica", fontSize=9, leading=12.5, textColor=col["text"])
    small = ParagraphStyle("small", base, fontSize=7.5, leading=9.5)
    h1 = ParagraphStyle("h1", base, fontName="Helvetica-Bold", fontSize=18, leading=22, textColor=col["accent"])
    h2 = ParagraphStyle("h2", base, fontName="Helvetica-Bold", fontSize=12, leading=16, textColor=col["accent"],
                        spaceBefore=10, spaceAfter=4)
    para = lambda t, s=base: Paragraph(escape(str(t)), s)

    def table(header, rows, widths=None):
        if not rows:
            return para("None.")
        t = LongTable([[para(h, small) for h in header]] + [[para(v, small) for v in r] for r in rows],
                      colWidths=widths and [w * mm for w in widths], repeatRows=1, hAlign="LEFT")
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), col["head"]),
                               ("LINEBELOW", (0, 0), (-1, -1), 0.4, col["line"]), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        return t

    f = lambda v, d=1: "–" if v is None else (f"{v:,.0f}" if d == 0 else f"{v:.{d}f}")
    cyc = lambda v: "–" if v is None else (">1e9" if v > 1e9 else f"{v:,.0f}")
    mats = {**data("materials")["materials"], **project.get("custom_materials", {})}
    names = {b["id"]: b["name"] for b in project.get("bodies", [])}
    env, pw = project.get("environment", {}), project.get("power", {})
    alone = loads.is_board(project)
    project = loads.apply(project)
    story = [para(project.get("name", "Untitled"), h1),
             para(f"Mode: {MODES['board' if alone else 'structure']}", h2),
             para(f"{'PCB thermal' if alone else 'PCB thermal and solder-fatigue'} report · {datetime.date.today():%d %B %Y} · version {__version__}"),
             Spacer(1, 6), para(ACCURACY)]
    sc, an = results.get("scope") or {}, results.get("analysis") or {}
    if results.get("running") or results.get("status", "complete") != "complete":
        story.append(para(f"Partial result: {results.get('status') or 'stages still running'}. Finished: "
                          f"{', '.join(an.get('done', [])) or 'none'}.", h2))
    if sc.get("reduced"):
        story.append(para(f"Reduced scope: {sc['label']}. Results cover only the parts in this scope.", h2))

    story += [para("Assumptions of this run", h2)] + [para("• " + t) for t in results.get("assumptions") or loads.assumptions(project)]
    pm = results["pcb_model"]
    story += [para("Board copper and fab stack-up", h2), table(["Layer", "File", "Copper µm", "Copper area %"],
              [[n, file, f"{t:g}", f"{c * 100:.1f}"] for n, file, t, c in zip(pm["layers"], pm["files"], pm["copper_um"], pm["coverage"])], [40, 76, 26, 32]), Spacer(1, 4),
              table(["Stack-up value", "Used", "Where it came from"], [list(r) for r in loads.stackup_rows(project)], [70, 50, 54]),
              para(f"{pm['vias']} plated holes from the drill files. {pm['cells']:,} cells, {pm['cell_mm']:.2f} mm under hot parts and {pm['coarse_mm']:.2f} mm elsewhere."
                   + (f" {pm['align']['score']:.0%} of the {pm['align']['by']} lies under or beside a part of the 3D model." if pm["align"].get("score") is not None else ""))]
    if alone:
        story += _loads(results, para, table, h2, f)
    story += [para("Warnings", h2), table(["Severity", "Finding", "Numbers", "Suggested fix"],
              [[w["severity"].upper(), f"{w['title']}. {w['explanation']}", w["numbers"], w["fix"]]
               for w in results.get("warnings", [])], [18, 60, 46, 50])]

    th_r, mesh, perf = results["thermal"], results["mesh"], results["performance"]
    story += [para("Key results", h2), table(["Quantity", "Value"], [
        ["Load case of these numbers", (results.get("loads") or {}).get("case") or "worst of all cases that were run"],
        ["Hottest surface of the board and its parts", f"{th_r['T_max']:.1f} °C"], *([] if alone else [["Hottest surface, steady state", f"{th_r['T_steady_max']:.1f} °C"]]),
        *([["Hottest junction (inside a chip)", max(((c["tj"], f"{c['name']} {_tj(c, f)}" + ("" if c.get("shuts_down") else " °C")) for c in results["components"]))[1]]] if results["components"] else []),
        ["Total dissipated power", f"{th_r['total_power_W']:.2f} W"], *([] if alone else [
        ["Board deflection (thermal)", f(results.get("joint_info", {}).get("board_deflection_um")) + " µm"],
        ["Minimum bus voltage", f"{results['power']['v_min']:.2f} V" if results.get("power") else "not analysed"]])],
        [70, 90])]

    derate = float((project.get("targets") or {}).get("tj_margin_K", 15))
    story += [para(f"Junction temperatures at {results['loads']['case']}" if alone and results.get("loads") else "Junction temperatures, worst case of each part", h2),
              para(f"Limit: datasheet maximum minus {derate:g} K. Room: limit minus junction temperature; below zero the part is over its limit."), table(
        ["Component", "Power W", "Tj °C", "Tj max °C", "Limit °C", "Room K", "Case", "Method"],
        [[c["name"], f(c["power_W"], 2), _tj(c, f), f(c["tj_max"], 0), f(c.get("limit"), 0), "–" if c.get("shuts_down") else f(c["margin"]), c["case"], c["method"]]
         for c in sorted(results["components"], key=lambda c: -c["tj"])], [26, 15, 22, 15, 15, 14, 16, 51])]
    off = [c["name"] for c in results["components"] if c.get("shuts_down")]
    if off:
        story.append(para(f"{', '.join(off)} would shut down in this case. The heat maps below show the calculation with every part kept running; the board does not reach that state."))

    for url, caption in images:
        raw = base64.b64decode(url.split(",", 1)[-1])
        img = Image(io.BytesIO(raw))
        ratio = img.imageHeight / img.imageWidth
        img.drawWidth, img.drawHeight = 160 * mm, 160 * mm * ratio
        story.append(KeepTogether([img, para(caption, small)]))
    if fields is not None:
        # The mesh numbers the bodies the run simulated, which with a reduced scope is not the project's list.
        keep = [i for i, b in enumerate(results.get("bodies") or project["bodies"]) if b.get("role") != "structure"]
        if not alone:
            story.append(_render_3d(fields, "peak", "Board assembly: peak temperature over all cases", keep))
        story.append(_render_3d(fields, "steady", "Board at the maximum load, steady state" if alone else "Board assembly: steady state, powered, on the ground", keep))
        if "layer_steady" in fields:
            story.append(KeepTogether([para("Heat map and heat flow in every copper layer, steady state", h2), _layers(fields, results["board_view"]),
                                       para("From the Gerber copper, the drill hits and the stack-up above. White lines: edges of the copper. Arrows: solved heat flux, mean of one square each.", small)]))
    s = results["series"]
    if s["flight_t"]:
        story.append(_line([(n, s["flight_t"], v) for n, v in s["flight_components"].items()], "time s", "Tj °C",
                           "Junction temperatures over the flight"))
    if s["cycle_t"]:
        story.append(_line([(n, s["cycle_t"], v) for n, v in s["cycle_components"].items()], "time s", "Tj °C",
                           "Junction temperatures over one settled power cycle"))

    info = results.get("joint_info", {})
    if not alone:
        story += [para("Solder joint ranking", h2),
                  para(f"Target {cyc(info.get('target_cycles'))} power cycles; mission {cyc(info.get('mission_cycles'))} cycles "
                       f"and {f(info.get('flights'), 0)} flights. Joint model: {info.get('joint_mode', '–')}. "
                       "Cycles are mean (50 %) life; damage adds by Miner's rule."),
                  table(["Component", "Joint", "Alloy", "ΔT K", "Δγ % FEM", "Δγ % analytic", "N50 Engelmaier",
                         "N50 Coffin-Manson", "Survival %"],
                        [[j["component"], j["joint"], j["alloy"], f(j["dT"]), f(j["dgamma"] * 100, 3),
                          f(None if j["dgamma_analytic"] is None else j["dgamma_analytic"] * 100, 3), "solder melts" if j.get("molten") else cyc(j["cycles"]),
                          "–" if j.get("molten") else cyc(j["cycles_coffin_manson"]), "–" if j.get("molten") else f(j["survival"] * 100)] for j in results.get("joints", [])[:30]])]

    power = results.get("power")
    if power:
        story += [para("Power and UVLO", h2),
                  _line([("bus", power["t_ms"], power["v_bus"])] + [(n, power["t_ms"], v) for n, v in power["v_in"].items()],
                        "time ms", "V", "Bus and regulator input voltage",
                        [(f"{r['name']} UVLO", r["uvlo_falling"]) for r in power["regulators"] if r["uvlo_falling"]]),
                  table(["Regulator", "Min Vin V", "UVLO falling V", "Margin V", "Reset"],
                        [[r["name"], f(r["min_vin"], 2), f(r["uvlo_falling"], 2), f(r["margin"], 2),
                          "YES" if r["reset"] else "no"] for r in power["regulators"]])]

    story += [para("Inputs: bodies and materials", h2), table(
        ["Body", "Role", "Material", "k W/mK", "CTE ppm/K", "E GPa", "Source (* = fields not verified)"],
        [[b["name"], b.get("role"), m["name"] + (" *" if m.get("unverified") else ""), f(m["k"], 2), f(m["cte"] * 1e6),
          f(m["E"] / 1e9), m["source"]] for b in project["bodies"] for m in [mats[b["material"]]]],
        [26, 18, 30, 14, 16, 14, 56])]
    story += [para("Inputs: components", h2), table(
        ["Component", "Body", "Power formula", "θJA", "θJC", "θJB", "Tj max", "Data source"],
        [[c.get("name"), names.get(c.get("body"), "footprint"), r["formula"], c.get("theta_ja") or "–",
          c.get("theta_jc") or "–", c.get("theta_jb") or "–", c.get("tj_max") or "–", c.get("source", "user entry")]
         for c, r in zip(project.get("components", []), results["components"])], [24, 22, 50, 11, 11, 11, 13, 32])]
    if not alone:
        story += [para("Inputs: connections", h2), table(
            ["Name", "Size", "Torque N·m", "Washer mm", "Interface", "Position mm"],
            [[c.get("name"), c.get("size"), c.get("torque_Nm"), c.get("washer_od_mm"), c.get("interface"),
              ", ".join(f"{v:g}" for v in c.get("pos", []))] for c in project.get("connections", [])])]
        story += [para("Inputs: environment", h2),
                  para(f"Cavity {env.get('cavity')}, ground ambient {env.get('ground_ambient_C')} °C, power cycle "
                       f"{env.get('cycle', {}).get('on_s')} s on / {env.get('cycle', {}).get('off_s')} s off."),
                  table(["t s", "Altitude m", "Ambient °C", "Skin °C", "Flux W/m²", "Accel g"],
                        [[r.get(k, "–") for k in ("t_s", "alt_m", "ambient_C", "skin_C", "flux_W_m2", "accel_g")]
                         for r in env.get("profile", [])])]
    if pw.get("battery"):
        def flat(v):
            if isinstance(v, dict):
                return ", ".join(f"{a} {flat(b)}" for a, b in v.items())
            if isinstance(v, list):
                return "; ".join(flat(x) for x in v)
            return str(v)

        story += [para("Inputs: power system", h2), table(["Item", "Values"], [[k, flat(v)] for k, v in pw.items()],
                                                          [30, 144])]

    est, timing = results.get("estimate") or {}, results.get("timing") or {}
    if sc or est:
        story += [para("Scope and estimate", h2)]
        if sc:
            story += [para(f"{sc['label']}: {sc['included']} bodies simulated ({sc['clipped']} cut at the section planes, "
                           f"{sc['coarse']} meshed coarser), {sc['excluded']} left out.")] + [para("• " + t) for t in sc.get("notes", [])]
        if est:
            stages, (lo, hi), gb = est.get("stages", {}), est["total"]["seconds"], est["memory_gb"]
            story += [para(f"Preset {an.get('preset', '–')}. Estimated before the run: {lo:.0f}–{hi:.0f} s, "
                           f"{gb[0]:.1f}–{gb[1]:.1f} GB, about {est['tets']:,} tetrahedra. "
                           + (f"Measured peak memory {perf['memory_peak_gb']:.1f} GB." if perf.get('memory_peak_gb') else "")),
                      table(["Stage", "Estimate s", "Measured s"],
                            [[stages[k]["label"] if k in stages else k,
                              f"{stages[k]['seconds'][0]:.0f}–{stages[k]['seconds'][1]:.0f}" if k in stages else "–",
                              f(timing.get(k), 1)] for k in dict.fromkeys([*stages, *timing])], [60, 40, 40])]
            exp = est.get("expect") or {}
            story += [para("What this run gives", h2)] + [para(f"• {g['what']} ({g['how']})") for g in exp.get("get", [])]
            if exp.get("miss"):
                story += [para("Not included", h2)] + [para(f"• {m['what']} ({m['how']})") for m in exp["miss"]]

    story += [para("Mesh and solver", h2), para(
        f"{mesh['nodes']:,} nodes, {mesh['tets']:,} tetrahedra, target size {mesh['mesh_mm']} mm, minimum quality "
        f"{mesh['min_quality']:.3f}. Backend {perf['backend'].upper()}, {perf['unknowns']:,} thermal unknowns, "
        f"{perf['solves']} solves in {perf['solve_seconds']:.1f} s, total run {perf['total_seconds']:.0f} s. "
        f"Energy balance error {th_r['balance_error'] * 100:.3f} %.")]
    if th_r.get("balance"):
        b = th_r["balance"]
        story += [para(f"Steady heat balance: {b['dissipated_W']:.3f} W dissipated, {b['net_out_W']:.3f} W leaving: "
                       + ", ".join(f"{k} {v:.3f} W" for k, v in b["out_W"].items() if abs(v) >= 5e-4) + ".")]
    story += [para("Assumptions and limitations", h2)] + [para("• " + t) for t in ([t for t in LIMITS if t not in LIMITS[1:5]] if alone else LIMITS)]
    story += [para("Accuracy statement", h2), para(ACCURACY)]

    def page(canvas, doc):
        canvas.saveState()
        if not white:
            canvas.setFillColor(col["page"])
            canvas.rect(0, 0, *A4, fill=1, stroke=0)
        canvas.setStrokeColor(col["accent"])
        canvas.setLineWidth(1.2)
        canvas.line(18 * mm, A4[1] - 12 * mm, 70 * mm, A4[1] - 12 * mm)
        canvas.setFillColor(col["muted"])
        canvas.setFont("Helvetica", 7)
        canvas.drawString(18 * mm, 9 * mm, f"Engineering estimate, not a certification analysis. Thermal Analysis for PCBs {__version__}")
        canvas.drawRightString(A4[0] - 18 * mm, 9 * mm, f"Page {doc.page}")
        canvas.restoreState()

    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=17 * mm,
                      bottomMargin=15 * mm, title=f"{project.get('name')} report").build(
        story, onFirstPage=page, onLaterPages=page)
