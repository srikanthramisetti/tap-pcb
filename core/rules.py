"""Deterministic warning rules. Each gives severity, explanation, the numbers and a fix."""
import numpy as np

from . import data

ORDER = {"critical": 0, "caution": 1, "info": 2}


TJ_ABSURD = 200.0       # degC: no plastic-packaged part survives here; the ratings are 125 to 175


def _likely_causes(c, spec, ambient):
    """What to look at first when a part comes out too hot, most telling first. Every number is worked out from the inputs."""
    out, watts = [], c["power_W"]
    num = lambda k: float(spec[k]) if spec.get(k) not in (None, "") else None
    if num("theta_ja") and c.get("tj_max"):
        allowed = (c["tj_max"] - ambient) / num("theta_ja")
        if watts > allowed:
            out.append(f"The power is too high for the package: with its own θJA of {num('theta_ja'):g} K/W it can shed about {allowed:.1f} W, and {watts:.1f} W is entered")
    kind = spec.get("type")
    if kind in ("buck", "boost") and watts and num("vout") and num("iload"):       # blank when the power was typed in
        eta = num("vout") * num("iload") / (num("vout") * num("iload") + watts)
        out.append(f"Efficiency {eta:.0%}: read it off the datasheet curve at your input voltage, {num('vout'):g} V out and {num('iload'):g} A. At 95 % the loss would be "
                   f"{num('vout') * num('iload') * 0.05 / 0.95:.1f} W, part of it in the inductor")
    if num("iload") and kind in ("buck", "boost", "ldo", "mosfet", "diode"):
        out.append(f"Load current {num('iload'):g} A: is it drawn all the time, or is it the rating or a short peak?")
    if spec.get("power_override") not in (None, ""):
        out.append("The power was typed in as an override")
    out.append("The board copper, or a missing heat path (bolts, standoffs, thermal pad)")
    return out


def _implausible(project, results, warn):
    """Results that cannot be real are called that, with the inputs to check, before anything is derived from them."""
    specs = {c.get("id"): c for c in project.get("components", [])}
    ambient = float(project.get("environment", {}).get("ground_ambient_C", 25))
    for c in results.get("components", []):
        spec = specs.get(c.get("id"), {})
        if c["tj"] > TJ_ABSURD:
            warn("critical", "IMPLAUSIBLE", f"{c['name']}: {c['tj']:.0f} °C is not a believable result. Check inputs",
                 "A real part would have shut down or failed long before. The calculation follows the inputs, so one of them is probably wrong. Likely causes: "
                 + "; ".join(f"({n}) {t}" for n, t in enumerate(_likely_causes(c, spec, ambient), 1)) + ".",
                 f"Tj {c['tj']:.0f} °C with {c['power_W']:.2f} W ({c['formula']})" if c.get("formula") else f"Tj {c['tj']:.0f} °C with {c['power_W']:.2f} W",
                 "Correct the inputs of this part first. Its temperature also heats its neighbours and shortens every solder life below.")
        if spec.get("type") in ("buck", "boost") and spec.get("power_override") in (None, "") and not spec.get("efficiency_curve") and float(spec.get("efficiency") or 0) >= 0.995:
            warn("caution", "EFFICIENCY", f"{c['name']}: efficiency of 100 % means no heat at all",
                 "No converter reaches it. Versions before 2.5 could read this from a datasheet line about duty cycle.",
                 c.get("formula") or "", "Enter the efficiency at your load from the datasheet curve.")
        if spec.get("type") == "mosfet" and int(spec.get("pins") or 0) > 8:
            warn("caution", "PINS", f"{c['name']}: entered as a MOSFET, but it has {spec['pins']} pins on the netlist",
                 "A single power MOSFET has 3 to 8. This looks like another kind of part, so its power is probably wrong.",
                 c.get("formula") or "", "Check the part type and values of this row.")
    fires = {q.get("connector"): q for q in (project.get("power") or {}).get("pyros") or [] if q.get("connector")}
    amps = {float(q.get("current_A") or 0) for q in fires.values() if not q.get("driver")}
    held = [c["name"] for c in results.get("components", []) if (s := specs.get(c.get("id"), {})).get("type") == "mosfet" and not c.get("pulse")
            and s.get("iload") not in (None, "") and float(s["iload"]) in amps - {0.0}]
    if held:
        warn("caution", "PYRO_STEADY", f"{len(held)} MOSFETs carry a pyro current all the time",
             "Their load current equals that of a pyro channel with no MOSFET assigned. A firing lasts milliseconds; as entered, it heats the board without end.",
             ", ".join(held), "Choose the driving MOSFET of each pyro channel (Power step).")
    joints = results.get("joints") or []
    molten = [j for j in joints if j.get("molten")]
    if molten:
        names = sorted({j["component"] for j in molten})
        warn("critical", "MOLTEN", f"Solder would melt under {', '.join(names[:6])}{' ...' if len(names) > 6 else ''}. Check inputs",
             "The board there is above the melting point of the solder, so a number of cycles has no meaning and is not shown for these joints.",
             f"hottest joint {max(j['T_hot'] for j in molten):.0f} °C ({molten[0]['alloy']})", "Correct the power of the hottest part first.")
    board = max((b["T_max"] for b in results.get("bodies", []) if b.get("role") == "pcb"), default=None)
    tg = max((data("materials")["materials"].get(b.get("material"), {}).get("tg_C") or project.get("custom_materials", {}).get(b.get("material"), {}).get("tg_C") or 0
              for b in project.get("bodies", []) if b.get("role") == "pcb"), default=0)
    if board is not None and tg and board > tg:
        warn("critical" if board > TJ_ABSURD else "caution", "BOARD_TG", f"The board reaches {board:.0f} °C, above the glass transition of its laminate",
             f"Ordinary FR-4 softens from {tg:g} °C: it expands several times faster and loses stiffness, which the stress model does not follow. Boards rated for higher temperature exist.",
             f"{board:.0f} °C against {tg:g} °C", "Check the inputs of the hottest part; if they are right, use a high-Tg laminate and give the heat another way out.")


def evaluate(project, results, prep=None):
    out = []

    def warn(severity, code, title, explanation, numbers, fix):
        out.append(dict(severity=severity, code=code, title=title, explanation=explanation, numbers=numbers, fix=fix))

    targets = project.get("targets", {})
    margin_K = float(targets.get("tj_margin_K", 15))
    uv_margin = float(targets.get("uvlo_margin_V", 0.5))
    target = float(targets.get("cycles", 10000))

    _implausible(project, results, warn)
    for c in results.get("components", []):
        shot = c.get("pulse")
        if shot:
            warn("info", "PYRO_PULSE", f"{c['name']}: heats only while {shot['channel']} fires",
                 "Its current is a pulse, so it adds no steady heat. The rise during a pulse is bounded by P·θJC plus the pulse energy stored in the package.",
                 f"{shot['current_A']:g} A for {shot['duration_ms']:g} ms, {shot['watts']:.2f} W, {shot['energy_J'] * 1e3:.1f} mJ"
                 + (f", junction rise at most {shot['rise_K']:.2f} K" if shot["rise_K"] is not None else ", junction rise unknown: enter θJC"),
                 "Check the pulse length of the channel (Power step).")
        if c.get("shuts_down"):
            warn("critical", "SHUTDOWN", f"{c['name']} would shut down",
                 f"In the {c['case']} case its junction would pass the {c['t_shutdown']:g} °C at which it switches itself off. It cannot run like this, so the temperatures of this case are not a state the board reaches.",
                 f"{c['power_W']:.2f} W; the calculation, which keeps the part running, ends at {c['tj']:.0f} °C ({c['method']})",
                 "Reduce the load to the safe load, add copper or thermal vias under the part, or choose a more efficient one.")
        elif c["tj_max"] is not None and c["tj"] > c["tj_max"]:
            warn("critical", "TJ_OVER", f"{c['name']}: junction above datasheet maximum",
                 f"Peak junction temperature in the {c['case']} case exceeds the rating.",
                 f"Tj {c['tj']:.1f} °C, limit {c['tj_max']:.0f} °C, {c['power_W']:.2f} W ({c['method']})",
                 "Reduce dissipation, add copper or thermal vias under the part, or give it a path to the structure.")
        elif c["tj_max"] is not None and c["margin"] < 0:
            warn("caution", "TJ_MARGIN", f"{c['name']}: junction above your limit",
                 f"It is below the datasheet maximum, but closer to it than the {margin_K:.0f} K you asked for ({c['case']} case).",
                 f"Tj {c['tj']:.1f} °C, limit {c['tj_max'] - margin_K:.0f} °C ({c['tj_max']:.0f} °C datasheet maximum minus {margin_K:g} K)",
                 "Improve the heat path or derate the load.")
        if c["tj_max"] is None:
            warn("info", "NO_TJMAX", f"{c['name']}: no maximum junction temperature",
                 "Without a rating the margin cannot be checked.", f"Tj {c['tj']:.1f} °C",
                 "Enter Tj max from the datasheet (BOM & datasheets step).")
        if not c["has_thermal_data"] and c["power_W"] > 0:
            warn("caution", "NO_THETA", f"{c['name']}: no thermal data",
                 "The reported temperature is the package surface, not the junction.",
                 f"{c['power_W']:.2f} W dissipated", "Enter θJC and θJB, or at least θJA (BOM & datasheets step).")
        if "fallback" in c["method"]:
            warn("info", "THETA_JA", f"{c['name']}: junction estimated from θJA",
                 "θJA is measured on a JEDEC test board and does not describe this board.", c["method"],
                 "Enter θJC and θJB if the datasheet gives them.")

    loose = (results.get("joint_info") or {}).get("unattached") or []
    if loose:
        warn("info", "UNATTACHED", f"{len(loose)} parts are not attached to the board",
             "They share no surface with the board and have no solder joint, so they carry no load in the stress calculation (they are held in place, not removed).",
             ", ".join(loose[:8]) + (f" and {len(loose) - 8} more" if len(loose) > 8 else ""),
             "Give a part a package with joints in the parts list, or check that its body touches the board.")

    by_part = {}
    for j in results.get("joints", []):
        if j["damage_at_target"] > 1 and not j.get("molten"):
            by_part.setdefault(j["component"], []).append(j)
    for name, js in by_part.items():
        worst = js[0]
        warn("critical", "FATIGUE", f"{name}: solder life below target",
             f"{len(js)} joint(s) reach mean life before {target:,.0f} power cycles plus the planned flights.",
             f"worst joint {worst['joint']}: N50 = {worst['cycles']:,.0f} cycles, Δγ = {worst['dgamma'] * 100:.3f} %, "
             f"ΔT = {worst['dT']:.1f} K, survival at target {worst['survival'] * 100:.1f} %",
             "Lower the temperature swing, raise the solder standoff, use a smaller or compliant (leaded) package, "
             "or match board and package expansion (underfill).")
    for j in [j for j in results.get("joints", []) if not j.get("molten")][:1]:
        if j["damage_at_target"] <= 1 and j["survival"] < 0.99:
            warn("caution", "SURVIVAL", f"{j['component']}: survival at target below 99 %",
                 "Mean life exceeds the target but the spread of fatigue life does not leave much room.",
                 f"N50 = {j['cycles']:,.0f}, survival at {target:,.0f} cycles = {j['survival'] * 100:.1f} % (β = {j['beta']})",
                 "Increase margin on temperature swing or joint height.")

    power = results.get("power")
    if power:
        if power["collapsed"]:
            warn("critical", "COLLAPSE", "Battery cannot supply the load",
                 "The power demand had no solution: the bus collapses.", f"minimum bus {power['v_min']:.2f} V",
                 "Use a lower-resistance battery, stagger pyro firing or give pyros their own battery.")
        for r in power["regulators"]:
            fix = ("Add bulk capacitance at the regulator, shorten or thicken the harness, stagger pyro channels, "
                   "or power pyros from a separate battery.")
            if r["never_starts"]:
                warn("critical", "UVLO_START", f"{r['name']}: never starts",
                     "The resting voltage is below the rising UVLO threshold.",
                     f"rest {power['v_rest']:.2f} V, UVLO rising {r['uvlo_rising']:.2f} V", "Raise the supply voltage.")
            elif r["reset"]:
                rec = "does not recover" if r["never_recovers"] else f"out for {r['recovery_ms']:.1f} ms"
                warn("critical", "UVLO_RESET", f"{r['name']}: reset during pyro firing",
                     "Input voltage fell through the falling UVLO threshold.",
                     f"min {r['min_vin']:.2f} V at {r['t_min'] * 1000:.1f} ms, threshold {r['uvlo_falling']:.2f} V, {rec}",
                     fix)
            elif r["uvlo_falling"] and r["margin"] < uv_margin:
                warn("caution", "UVLO_MARGIN", f"{r['name']}: small UVLO margin",
                     f"Margin is below your {uv_margin:.2f} V threshold.",
                     f"min {r['min_vin']:.2f} V, threshold {r['uvlo_falling']:.2f} V, margin {r['margin']:.2f} V", fix)
            if r.get("dropout_violation"):
                warn("caution", "DROPOUT", f"{r['name']}: LDO drops out of regulation",
                     "Input fell below output plus dropout, so the rail sags with it.",
                     f"output falls to {r['min_vout']:.2f} V", fix)
    elif project.get("mode") != "board" and project.get("power", {}).get("battery") is None:
        warn("info", "NO_POWER", "Power system not analysed", "No battery was entered.", "",
             "Fill in the Power step to check UVLO margins.")

    th, perf, mesh = results.get("thermal", {}), results.get("performance", {}), results.get("mesh", {})
    if th and not (th["steady_converged"] and perf.get("converged", True)):
        warn("critical", "NO_CONVERGE", "A solve did not converge", "Treat the temperatures as unreliable.",
             f"energy balance error {th['balance_error'] * 100:.2f} %", "Refine the mesh and check for unconnected parts.")
    if th and (th.get("balance") or {}).get("error", 0) > 0.01:
        b = th["balance"]
        warn("critical", "HEAT_BALANCE", "Heat in and heat out do not match", "At steady state every watt dissipated must leave through a boundary. The difference is above 1 %, so do not rely on the temperatures.",
             f"dissipated {b['dissipated_W']:.3f} W, leaving {b['net_out_W']:.3f} W", "Report this project: it is an error of the program, not of your inputs.")
    if th and th["cycle_converged"] is False:       # None: the power cycle was not run
        warn("caution", "CYCLE_NOT_PERIODIC", "Power cycle did not settle",
             "The temperature swing was still drifting after the maximum number of cycles.",
             f"{th['cycles_run']} cycles simulated", "Treat joint life as approximate.")
    if mesh.get("poor_fraction", 0) > 0.02 or mesh.get("min_quality", 1) < 0.01:
        warn("caution", "MESH", "Poor mesh quality", "Very flat elements reduce accuracy.",
             f"minimum quality {mesh['min_quality']:.3f}, {mesh['poor_fraction'] * 100:.1f} % of elements below 0.1",
             "Use a smaller mesh size or clean slivers in the CAD model.")

    env = project.get("environment", {})
    profile = env.get("profile") or []
    if env.get("cavity", "sealed") == "sealed" and profile and max(float(r.get("alt_m", 0) or 0) for r in profile) > 15000:
        conducted = sum(f["watts"] for f in results.get("flows", [])
                        if f["from_"] != "outside" and f["to"] not in ("cavity gas", "enclosure radiation", "outside"))
        if not project.get("connections") and conducted < 0.1:
            warn("critical", "NO_HEAT_PATH", "Sealed cavity at altitude with no conduction path",
                 "Only gas and radiation can remove heat.", f"{th.get('total_power_W', 0):.2f} W dissipated",
                 "Add standoffs or a thermal pad to the structure.")
    if profile and any(float(r.get("accel_g", 1) if r.get("accel_g") is not None else 1) < 0.05 for r in profile):
        warn("info", "ZERO_G", "Coast phase: buoyant convection is off",
             "Near zero acceleration only conduction through the gas and radiation remain.", "", "No action needed.")

    if prep is not None:
        for c in prep.contact_notes:
            if c.get("virtual"):
                warn("info", "VIRTUAL_LINK", f"{c['connection']}: modelled as a standoff link",
                     "These bodies do not touch at this fastener, so a conductance link was added.",
                     f"{c['between'][0]} ↔ {c['between'][1]}: {c['conductance_W_K']:.3f} W/K over {c['length_mm']:.1f} mm",
                     "Check the standoff material and size (Placement step).")
        unverified = sorted({prep.mats[i]["name"] for i in range(len(prep.mats)) if prep.mats[i].get("unverified")})
        if unverified:
            warn("info", "UNVERIFIED_DATA", "Some material data is not verified against a primary source",
                 "Check these values before relying on absolute numbers.", ", ".join(unverified),
                 "See data/materials.json, or define custom materials with your own values.")
    lost = (results.get("joint_info") or {}).get("unseated") or []
    if lost:
        warn("info", "UNSEATED", f"{len(lost)} solder joints could not be placed",
             "Nowhere near these pads do the part and the board face each other in the mesh, so they are left out instead of being given a false strain.",
             ", ".join(lost[:10]) + (" ..." if len(lost) > 10 else ""), "Check the part's position on the board, or mesh it with its real shape.")
    if results.get("joints"):
        warn("info", "FATIGUE_SCATTER", "Solder life is an estimate within a factor of about two, for joints like those tested",
             "The model is Engelmaier's, with his published constants for this alloy. He reports predictions within a factor of 2 of accelerated tests on leadless parts; pad size, voids and coating are not in it.",
             ", ".join(sorted({j["alloy"] for j in results["joints"]})) + " (data/solders.json)",
             "Compare with your own thermal-cycling data or IPC-9701 results.")

    for c in results.get("clearances", []):
        if c["collision"]:
            warn("critical", "COLLISION", f"{c['a_name']} intersects {c['b_name']}", "The placement is not buildable.",
                 f"overlap {c['overlap']:.1f} mm³", "Move or rotate the board (Placement step).")
        elif c["near"]:
            warn("caution", "CLEARANCE", f"{c['a_name']} nearly touches {c['b_name']}",
                 "Vibration or tolerance could close this gap.", f"{c['distance']:.2f} mm", "Increase the clearance.")
    model = results.get("pcb_model") or {}
    if model.get("notes"):
        warn("info", "PCB_COPPER", "The board copper is taken from the Gerber and drill files",
             " ".join(model["notes"]), f"{len(model['layers'])} layers, {model['cells']:,} cells, {model['cell_mm']:.2f} mm under hot parts, {model['coarse_mm']:.2f} mm elsewhere",
             "Compare each layer with the 3D board (Fab data step) and the stack-up with your fabricator's data.")
    blocks = (results.get("mesh") or {}).get("simplified") or []
    if blocks:
        shown = ", ".join(blocks[:8]) + (f" and {len(blocks) - 8} more" if len(blocks) > 8 else "")
        warn("caution", "SIMPLIFIED", f"{len(blocks)} parts were meshed as plain blocks",
             "Merging their real shapes was too slow or the mesher could not handle them, so each was replaced by its "
             "bounding box. A block is heavier and fatter than the part: its thermal mass, and the path through its "
             f"leads, are not the real ones. Parts: {shown}.",
             f"{len(blocks)} parts",
             "Check these parts' shapes (STEP files with overlapping solids merge slowly), or accept the result as an estimate.")
    if results.get("lifted"):
        names = results["lifted"]
        warn("info", "LIFTED", f"{len(names)} parts are drawn just above the board",
             "Their CAD bodies stop short of the board surface by less than 0.3 mm, where the solder is. They are treated as soldered down, so their heat reaches the board.",
             ", ".join(names[:12]) + (" ..." if len(names) > 12 else ""), "No action needed if these parts are soldered.")
    if results.get("unmeshed"):
        names = results["unmeshed"]
        warn("info", "UNMESHED", f"{len(names)} small parts were not meshed",
             "The board has more bodies than can be meshed together. Passives without power were left out of the mesh; their solder pads and the board copper are still modelled, their own mass and conduction are not.",
             ", ".join(names[:12]) + (" ..." if len(names) > 12 else ""), "Tick 'mesh this body' on a part (PCB model step) if it matters.")
    have = {c.get("body") for c in project.get("components", [])}
    told = {c.get("id") for c in project.get("components", []) if c.get("iload") == 0}       # "no steady current" is an answer
    unknown = [c["name"] for c in results.get("components", []) if not c["power_W"] and not c.get("pulse") and c.get("id") not in told]
    unknown += [b["name"] for b in project.get("bodies", []) if b.get("part") in ("ic", "transistor", "led") and b["id"] not in have]
    if unknown:
        warn("info", "POWER_UNKNOWN", f"{len(unknown)} parts with no power entered",
             "These may dissipate heat but have no power in the model, so they count as 0 W. That is a gap in the inputs, not a result.",
             ", ".join(unknown[:15]) + (" ..." if len(unknown) > 15 else ""), "Add a component with its electrical values or a power override (BOM & datasheets step).")
    if results.get("thermal", {}).get("copper_heat_W"):
        warn("info", "COPPER_HEAT", "Joule heat in board copper is included",
             "The solved copper current paths add heat to the board where the current flows.",
             f"{results['thermal']['copper_heat_W'] * 1e3:.2f} mW in total", "Edit the current paths under Copper current.")
    return sorted(out, key=lambda w: ORDER[w["severity"]])
