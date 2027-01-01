"""PCB only mode: a bare board in still air, loaded as hard as it can be.

The user enters the largest current of every output (a rail or a connector). From that follow the current, input voltage and power of every
regulator, switch and diode on the way, at the worst input voltage, held to what each regulator and the supply are rated for. The same
thermal model as in structure mode then gives temperatures, and max_load() finds how far the loads can go.

project["load"] = {supply: {v_min, v_max, i_max}, outputs: [{id, name, from, amps, assumed, pulse_ms, driver}], fed_by: {regulator id: regulator id},
carries: {part id: "supply" | regulator id | output id}}. "from" is "supply" or the id of the regulator that makes the rail. An output with
pulse_ms is a pyro line: a short pulse through its driver MOSFET, never a steady load.
"""
import re

import numpy as np

from . import components as comps, data

REGULATORS = ("ldo", "buck", "boost")
IN_PATH = ("mosfet", "diode", "resistor")
CLOSE_K = 0.05          # the maximum safe load is found to this many kelvin of the limit
SEARCH = 200.0          # and is not looked for beyond this many times the design load


def is_board(project):
    return project.get("mode") == "board"


def _num(v):
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def source(output, regs):
    """What delivers an output: the choice made in its row, else the regulator its name points to (its designator, or a voltage only one
    regulator makes), else the supply."""
    if output.get("from"):
        return output["from"]
    name = str(output.get("name") or "")
    refs = [i for i, c in regs.items() if c.get("name") and re.search(rf"(?<![A-Za-z0-9]){re.escape(str(c['name']).split()[0])}(?![A-Za-z0-9])", name, re.I)]
    volts = {float(f"{a}.{b}" if b and "." not in a else a) for a, b in re.findall(r"(\d+(?:\.\d+)?)\s*V(\d?)", name, re.I)}
    rails = [i for i, c in regs.items() if _num(c.get("vout")) in volts]
    return refs[0] if len(refs) == 1 else rails[0] if len(rails) == 1 else "supply"


class Net:
    """Who feeds whom. Currents are worked out from the far end of every chain back to the supply."""

    def __init__(self, project):
        load = project.get("load") or {}
        self.parts = {c["id"]: c for c in project.get("components", [])}
        self.regs = {i: c for i, c in self.parts.items() if c.get("type") in REGULATORS}
        rows = [{**o, "from": source(o, self.regs)} for o in load.get("outputs") or []]
        self.outputs = [o for o in rows if _num(o.get("pulse_ms")) is None]
        self.pulses = [o for o in rows if _num(o.get("pulse_ms")) is not None]
        fed = load.get("fed_by") or {}
        self.feed = {i: fed.get(i) if fed.get(i) in self.regs and fed.get(i) != i else "supply" for i in self.regs}
        s = load.get("supply") or {}
        self.v_max = _num(s.get("v_max"))
        self.v_min = _num(s.get("v_min")) or self.v_max
        self.i_max = _num(s.get("i_max"))
        self.loop = [i for i in self.regs if self._loops(i)]

    def _loops(self, i):
        seen = set()
        while i != "supply":
            if i in seen:
                return True
            seen.add(i)
            i = self.feed[i]
        return False

    def name(self, key):
        return "the supply" if key == "supply" else self.regs[key].get("name", key)

    def vin(self, i, high):
        """Input voltage of a regulator at the high or the low end of the supply."""
        up = self.feed[i]
        return (self.v_max if high else self.v_min) if up == "supply" else _num(self.regs[up].get("vout"))

    def below(self, key):
        """The regulators whose load ends up on key, key itself included."""
        return {i for i in self.regs if key == "supply" or i == key or self._under(i, key)}

    def _under(self, i, key):
        while i != "supply":
            i = self.feed[i]
            if i == key:
                return True
        return False

    def efficiency(self, i, amps):
        c = self.regs[i]
        return _num(c.get("efficiency_min")) or comps.efficiency_at(c, amps)

    def total(self, key, amps):
        """Current out of a rail: its own outputs plus what the regulators fed from it draw, at the lowest supply voltage."""
        out = sum(amps[o["id"]] for o in self.outputs if o.get("from", "supply") == key)
        for i, up in self.feed.items():
            if up != key:
                continue
            own, c = self.total(i, amps), self.regs[i]
            iq = (_num(c.get("iq_mA")) or 0) / 1000
            typed = _num(c.get("power_override"))
            power_in = _num(c["vout"]) * own + typed if typed is not None else _num(c["vout"]) * own / self.efficiency(i, own) if c["type"] != "ldo" else 0
            out += iq + (own if c["type"] == "ldo" else power_in / self.vin(i, False))
        return out

    def capped(self, amps):
        """-> (amps held to the ratings, [(key, rated A, A asked for)]). A rail over its rating has every load behind it cut by one factor."""
        amps, over = dict(amps), []
        depth = lambda i: 0 if i == "supply" else 1 + depth(self.feed[i])
        ratings = [(i, _num(self.regs[i].get("iout_max"))) for i in sorted(self.regs, key=depth, reverse=True)] + [("supply", self.i_max)]
        for key, rated in ratings:
            if not rated or self.total(key, amps) <= rated * (1 + 1e-9):
                continue
            over.append((key, rated, self.total(key, amps)))
            behind = self.below(key)
            mine = [o["id"] for o in self.outputs if key == "supply" or o.get("from", "supply") in behind]
            cut = lambda s: {**amps, **{i: amps[i] * s for i in mine}}
            lo, hi = 0.0, 1.0
            for _ in range(50):
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if self.total(key, cut(mid)) <= rated else (lo, mid)
            amps = cut(lo)
        return amps, over


def problems(project):
    """What still has to be entered before the loads can be worked out."""
    net, out = Net(project), []
    if net.loop:
        return [f"{', '.join(net.regs[i].get('name', i) for i in net.loop)}: these regulators feed each other in a circle (Load step)."]
    if (net.regs or net.outputs) and not net.v_max:
        out.append("Enter the supply voltage (Load step).")
    elif net.v_min and net.v_max and net.v_min > net.v_max:
        out.append("The lowest supply voltage is above the highest (Load step).")
    known = {"supply", *net.regs}
    for o in net.outputs + net.pulses:
        if o.get("from", "supply") not in known:
            out.append(f"{o.get('name')}: choose what delivers it (Load step).")
        elif _num(o.get("amps")) is None or _num(o["amps"]) < 0:
            out.append(f"Enter the maximum current of {o.get('name')} (Load step).")
    loaded = {o["from"] for o in net.outputs + net.pulses}
    for i, c in net.regs.items():
        if not loaded & net.below(i):
            # A row with this rail's name or voltage that is set to the supply: the load is there, on the wrong source.
            astray = next((o for o in net.outputs if o["from"] == "supply" and source({**o, "from": None}, net.regs) == i), None)
            out.append(f"{astray['name']}: this load is delivered by the supply, so {c.get('name')} has none. Set 'Delivered by' to {c.get('name')} (Load step)." if astray
                       else f"Enter the maximum load on the rail of {c.get('name')}, 0 if nothing is connected (Load step).")
        settled = c["type"] == "ldo" or _num(c.get("power_override")) is not None or _num(c.get("efficiency_min")) or c.get("efficiency_curve")
        for k, label in (("vout", "output voltage"), *(() if settled else (("efficiency", "efficiency"),))):
            if not _num(c.get(k)):
                out.append(f"{c.get('name')}: enter its {label} (BOM & datasheets step).")
        eta = _num(c.get("efficiency_min")) or _num(c.get("efficiency"))
        if c["type"] != "ldo" and eta and not 0 < eta <= 1:
            out.append(f"{c.get('name')}: efficiency must be between 0 and 1.")
    if out:
        return out
    for i, c in net.regs.items():
        lo, hi, vout = net.vin(i, False), net.vin(i, True), _num(c["vout"])
        if c["type"] != "boost" and lo <= vout:
            out.append(f"{c.get('name')}: its input ({lo:g} V) is not above its output ({vout:g} V). Check the supply voltage and what feeds it (Load step).")
        if c["type"] == "boost" and hi >= vout:
            out.append(f"{c.get('name')}: a boost converter needs an input below its output, but gets {hi:g} V for {vout:g} V (Load step).")
    return out


def solve(project, amps=None):
    """-> dict(components, outputs, rails, supply, over). amps {output id: A} replaces the entered loads (max_load tries others).
    Needs a project with no problems()."""
    net = Net(project)
    asked = {o["id"]: _num(o["amps"]) for o in net.outputs}
    used, over = net.capped({**asked, **(amps or {})})
    carries = (project.get("load") or {}).get("carries") or {}
    flow = {key: net.total(key, used) for key in ["supply", *net.regs]} | used | {"none": 0.0}
    drives = {o["driver"]: _num(o["amps"]) for o in net.pulses if o.get("driver")}
    out = []
    for c in project.get("components", []):
        i = c["id"]
        if i in net.regs:
            # Most heat: an LDO and a buck at the highest input voltage, a boost at the lowest.
            c = {**c, "iload": flow[i], "vin": net.vin(i, c["type"] != "boost")}
            if _num(c.get("efficiency_min")):
                c.update(efficiency=_num(c["efficiency_min"]), efficiency_curve=None)
        elif i in drives:
            c = {**c, "iload": drives[i]}
        elif c.get("type") in IN_PATH and carries.get(i) in flow:
            c = {**c, "iload": flow[carries[i]]}
        out.append(c)
    return dict(components=out, over=over, flow=flow,
                outputs=[dict(id=o["id"], name=o.get("name"), feed=net.name(o.get("from", "supply")), asked=asked[o["id"]], amps=used[o["id"]], assumed=o.get("assumed"))
                         for o in net.outputs],
                rails=[dict(id=i, name=c.get("name"), type=c["type"], volts=_num(c["vout"]), amps=flow[i], rated=_num(c.get("iout_max")), vin=net.vin(i, c["type"] != "boost"))
                       for i, c in net.regs.items()],
                supply=dict(v_min=net.v_min, v_max=net.v_max, amps=flow["supply"], rated=net.i_max))


def apply(project):
    """The project as the solver sees it: the board alone in open air, with every current worked out. Applying it twice changes nothing."""
    if not is_board(project):
        return project
    keep = [b for b in project.get("bodies", []) if b.get("role") != "structure"]
    ids = {b["id"] for b in keep}
    out = {**project, "bodies": keep, "connections": [], "scope": {"kind": "whole"}, "dynamics": {}, "placement": {"board": {"t": [0, 0, 0], "r": [0, 0, 0]}, "bodies": {}},
           "components": [c for c in project.get("components", []) if c.get("body") is None or c["body"] in ids]}
    out["environment"] = {**(project.get("environment") or {}), "cavity": "vented", "profile": []}
    if problems(out):
        return out
    out["components"] = solve(out)["components"]
    pulses = [dict(name=o.get("name"), output=o["id"], driver=o.get("driver"), mode="current", current_A=_num(o["amps"]), t_fire_ms=20, duration_ms=_num(o["pulse_ms"]))
              for o in Net(out).pulses]
    out["power"] = {**(project.get("power") or {}), "pyros": pulses}
    return out


def upgrade(project):
    """The same project in structure mode. The worked-out currents become the entered ones, so nothing is typed twice."""
    if not is_board(project):
        return project
    got = apply(project)
    done = {c["id"]: c for c in got["components"]}
    kept = [q for q in (project.get("power") or {}).get("pyros") or [] if not q.get("output")]
    pulses = [q for q in got["power"].get("pyros") or [] if q.get("output")]
    return {**project, "mode": "structure", "components": [done.get(c["id"], c) for c in project.get("components", [])],
            "power": {**(project.get("power") or {}), "pyros": kept + pulses}}


def case_text(got):
    """The load case of a PCB only result, for the numbers that rest on it. got: loads.solve()."""
    rows = ", ".join(f"{o['name']} {o['amps']:.2f} A" for o in got["outputs"])
    return ("the load you entered, cut to the ratings" if got["over"] else "the load you entered") + (f": {rows}" if rows else "")


def safe_text(lim, got):
    """'Safe load: 54% of what you entered', rounded down."""
    return f"Safe load: {int(lim['all']['factor'] * 100 + 1e-6)}% of {'the load the ratings allow' if got['over'] else 'what you entered'}"


def stackup_rows(project):
    """Every stack-up value in use: [(what, value, where it came from)]. A value that was not entered says so."""
    pcb = project.get("pcb") or {}
    src = pcb.get("source") or {}
    show = lambda values, unit: " / ".join("not entered" if v in (None, "") else f"{float(v):g}" for v in values or [None]) + f" {unit}"
    rows = (("Copper thickness, top to bottom", "copper_um", "µm"), ("Dielectric thickness between the layers, top to bottom", "dielectric_mm", "mm"), ("Copper plating in the holes", "plating_um", "µm"))
    return [(what, show(pcb.get(key) if isinstance(pcb.get(key), list) else [pcb.get(key)], unit), src.get(key) or src.get("all") or "user entry") for what, key, unit in rows]


ORIENTATIONS = {"level": "level, component side up", "level_down": "level, component side down", "vertical": "standing on edge"}


ACCURACY = ("This is a calculation, not a measurement. Against eight published measurements on small two-layer boards it read the temperature rise between "
            "1 % too high and 24 % too low. Leave more room than that, or measure the hottest part.")


def assumptions(project):
    """What the result rests on and the user did not measure, in plain words. Shown on the page and printed in the report."""
    env, out = project.get("environment") or {}, []
    mats = {**data("materials")["materials"], **project.get("custom_materials", {})}
    body = next((b for b in project.get("bodies", []) if b.get("role") == "pcb"), None)
    if is_board(project):
        out.append(f"Bare board in still air, {ORIENTATIONS.get(env.get('orientation'), ORIENTATIONS['level'])}. Natural convection only: no fan, no enclosure, no nearby surfaces.")
        eps = body and (body.get("emissivity") or mats.get(body.get("material"), {}).get("emissivity"))
        out.append("Radiation to surroundings at the air temperature" + (f", board emissivity {eps:g}." if eps else ".") if env.get("radiation") is not False
                   else "Radiation is switched off: the board is cooled by air alone (warmer than real).")
        out.append(f"Air at {float(env.get('ground_ambient_C', 25)):g} °C, the highest expected, at {float(env.get('altitude_m') or 0):g} m altitude.")
    else:
        sealed = env.get("cavity", "sealed") == "sealed"
        out.append(f"The rocket stands upright. The bay is {'sealed' if sealed else 'vented'}, ground air {float(env.get('ground_ambient_C', 25)):g} °C.")
        out.append("Parts that touch without a fastener conduct with an assumed contact of "
                   f"{float((project.get('solver') or {}).get('default_contact_h', 1000)):g} W/m²K.")
    out.append("The copper of every layer is taken as drawn in the Gerber files and the plated holes from the drill files. Nothing is averaged.")
    out += [f"{what}: {value} ({source})." for what, value, source in stackup_rows(project)]
    fr4 = mats.get((body or {}).get("material"), {})
    if fr4.get("k"):
        out.append(f"Heat conduction: {mats['copper'].get('k_board', mats['copper']['k']):g} W/mK in the copper, {fr4['k']:g} along and {fr4.get('k_z', fr4['k']):g} through the insulation"
                   + (" (published values for FR-4 through the board run from 0.29 to 0.59)." if body.get("material") == "fr4" else "."))
    out.append(ACCURACY)
    if not is_board(project):
        return out
    if problems(project):
        return out
    got = solve(project)
    out.append("Every output carries its maximum current at the same time. Losses in connectors, traces and cables are left out.")
    for o in got["outputs"]:
        if o["assumed"]:
            out.append(f"{o['name']}: {o['asked']:g} A is not a measured load. It is the {o['assumed']}, accepted by you.")
    for key, rated, asked in got["over"]:
        out.append(f"{'The supply' if key == 'supply' else Net(project).name(key)} is asked for {asked:.3g} A but rated for {rated:g} A: the loads behind it are cut to fit.")
    for r in got["rails"]:
        if not r["rated"]:
            out.append(f"{r['name']}: no rated output current entered, so its load is not held to a rating.")
    for c in got["components"]:
        t = c.get("type")
        if c.get("power_override") not in (None, ""):
            out.append(f"{c.get('name')}: its power is typed in ({float(c['power_override']):g} W) and does not follow the load.")
        elif t in ("generic", "ic") and _num(c.get("watts")):
            out.append(f"{c.get('name')}: its power is typed in ({_num(c['watts']):g} W) and does not follow the load.")
        elif t in ("buck", "boost") and not _num(c.get("efficiency_min")):
            out.append(f"{c.get('name')}: only one efficiency is known, so it is taken as the worst case. Enter the lowest value of the datasheet curves over your input range.")
        elif t == "mosfet" and _num(c.get("rds_on_mOhm")):
            out.append(f"{c.get('name')}: Rds(on) {_num(c['rds_on_mOhm']):g} mΩ is taken as the datasheet maximum at 25 °C and raised with the junction temperature.")
    return out


# ---- maximum safe load ---------------------------------------------------------------------------------------
def max_load(prep, model, env, T0, progress=lambda f, m: None):
    """The highest currents before the first part reaches its derated limit (datasheet Tj max minus the wanted margin).

    all: every output raised by one factor. each: one output at a time, the others at their design load. Both by repeated steady solves
    of the full model, so a maximum entered as the load gives the limit back."""
    from .simulate import steady_with_temperature_feedback, tj_with_pulse      # simulate imports this module

    project, margin = prep.project, float(prep.project.get("targets", {}).get("tj_margin_K", 15))
    net = Net(project)
    design = {o["id"]: o["amps"] for o in solve(project)["outputs"]}        # already held to the ratings
    limits = [None if _num(c["spec"].get("tj_max")) is None else _num(c["spec"]["tj_max"]) - margin for c in prep.components]
    blind = [c["spec"].get("name") for c, l in zip(prep.components, limits) if l is None]
    out = dict(margin_K=margin, blind=blind, all=None, each=[])
    if not design or all(l is None for l in limits):
        return out
    before = [(c["spec"], c["thermal"].power, c["formula"]) for c in prep.components]
    last, watts = [T0], [sum(p for _, p, _ in before)]

    def excess(amps, tol=0.01):
        """(K over the limit, number of the first part, its Tj) at a load; leaves the powers of that load in prep."""
        for c, spec in zip(prep.components, solve(project, amps)["components"]):
            if not c["channel"]:
                c["spec"] = spec
                c["thermal"].power, c["formula"] = comps.power(spec)
        now = sum(c["thermal"].power for c in prep.components)
        guess = env.ambient + (last[0] - env.ambient) * (now / watts[0] if watts[0] > 0 else 1.0)       # the rise goes nearly with the heat
        T = last[0] = steady_with_temperature_feedback(prep, model, env, start=guess, tol=tol)
        watts[0] = sum(c["thermal"].power for c in prep.components)
        tj = [tj_with_pulse(prep, c, t)[0] for c, (t, _) in zip(prep.components, model.junction_temperatures(T, env.ambient))]
        over = [(t - l, i, t) for i, (t, l) in enumerate(zip(tj, limits)) if l is not None]
        return max(over)

    def search(amps_at, x0):
        """Largest x whose amps_at(x) keeps every part at or below its limit, and why it stops there."""
        rated = lambda x: net.capped(amps_at(x))[1]
        top = SEARCH * x0
        if rated(top):          # the ratings end the search before the heat may
            lo, hi = 0.0, top
            for _ in range(60):
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if not rated(mid) else (lo, mid)
            top = lo
        cold = excess(amps_at(0.0))
        if cold[0] > 0:
            return 0.0, "others", cold
        a, fa, got = 0.0, cold[0], cold
        x = min(x0, top)
        b = fb = None
        below = 0           # tries in a row that ended under the limit
        for _ in range(40):
            f = excess(amps_at(x))
            if f[0] <= 0:
                a, fa, got = x, f[0], f
                if f[0] > -CLOSE_K:
                    return x, "heat", f
                if x >= top:
                    return x, "rating", f
                below += 1
                if below > 1 and b is not None:
                    fb /= 2         # Illinois step: the curve bends upwards, so plain interpolation would creep up from below
            else:
                b, fb, below = x, f[0], 0
            if b is None:       # the rise grows between linearly and with the square of the load
                x = min(x * max(1.05, min((1 - f[0] / max(f[2] - env.ambient, 1.0)) ** 0.8, 8.0)), top)
                continue
            x = a + (b - a) * min(max(-fa / (fb - fa), 0.05), 0.95)
            if b - a < 1e-5 * b:
                return a, "heat", got
        return a, "heat", got

    def why(reason, got, beyond):
        """The limiting part or rating, where its heat gets stuck, and what would help."""
        if reason == "rating":
            top = net.capped(beyond)[1]
            key, rated = (top[0][0], top[0][1]) if top else ("supply", None)
            what = "The supply" if key == "supply" else net.name(key)
            return dict(part=None, tj=got[2], limit=None, text=f"{what} reaches its rated {rated:g} A before any part reaches its temperature limit."
                        if rated else "No part reaches its limit in the range searched.",
                        fixes=[f"Use a {'supply' if key == 'supply' else 'regulator'} with a higher current rating."] if rated else [])
        i = got[1]
        c = prep.components[i]
        t, spec, T = c["thermal"], c["spec"], last[0]
        A = model._system(T, env, 1.0)[0]
        full = model.power_vector()
        powers = [p["thermal"].power for p in prep.components]
        for p in prep.components:
            p["thermal"].power = p["thermal"].power if p is c else 0.0
        heat, model.s.board_heat = model.s.board_heat, None
        own_P = model.power_vector()
        own = float(model.junction_temperatures(model.filled(model.solver.solve(A, own_P, np.zeros(model.n))), 0.0)[i][0])
        for p, w in zip(prep.components, powers):
            p["thermal"].power = w
        model.s.board_heat = heat
        rise = got[2] - env.ambient
        others = max(rise - own, 0.0) if full.sum() > own_P.sum() + 1e-9 else 0.0
        package = max(got[2] - float(np.average(T[t.board_nodes], weights=t.board_weights)), 0.0)
        name, fixes = spec.get("name"), []
        kind = spec.get("type")
        if kind == "ldo":
            fixes.append(f"{name} burns {spec['vin'] - _num(spec['vout']):.3g} V times its current: feed it from a lower voltage, or use a buck converter.")
        elif kind in ("buck", "boost"):
            fixes.append(f"{name} loses {t.power:.2f} W: a more efficient converter, or a lower input voltage if the datasheet curve is better there.")
        elif kind == "mosfet":
            fixes.append(f"Use a MOSFET with a lower Rds(on) for {name}, or two in parallel.")
        elif kind == "diode":
            fixes.append(f"Use a diode with a lower forward voltage for {name}, or a MOSFET in its place.")
        if others > 0.35 * rise:
            hot = max((p for p in prep.components if p is not c), key=lambda p: p["thermal"].power)
            fixes.append(f"Other parts add {others:.0f} K of its {rise:.0f} K: move {name} away from {hot['spec'].get('name')} ({hot['thermal'].power:.2f} W), or cut that loss.")
        if package > 0.4 * rise:
            fixes.append(f"{package:.0f} K is lost between the chip and the board: choose a package with a lower θJB, or add thermal vias under its pad.")
        if rise - package > 0.4 * rise:
            fixes.append(f"The board under it is {rise - package:.0f} K above the air: more or thicker copper, a larger board, or moving air.")
        return dict(part=name, tj=got[2], limit=limits[i], rise_K=rise, own_K=own, others_K=others, package_K=package, watts=t.power, fixes=fixes,
                    text=(f"{name} reaches {limits[i]:.0f} °C ({limits[i] + margin:.0f} °C datasheet limit minus {margin:g} K)" if reason == "heat"
                          else f"{name} is above its {limits[i]:.0f} °C even with this load at zero: the other loads are too high") + ".")

    try:
        jobs = [(None, lambda x: {i: a * x for i, a in design.items()}, 1.0)] if any(design.values()) else []
        for o in net.outputs:
            jobs.append((o, lambda x, i=o["id"]: {**design, i: x}, design[o["id"]] or 1.0))
        for n, (o, amps_at, x0) in enumerate(jobs):
            progress(n / len(jobs), f"maximum safe load: {'all outputs together' if o is None else o.get('name')}")
            last[0], watts[0] = T0, sum(p for _, p, _ in before)
            x, reason, got = search(amps_at, x0)
            if reason == "heat":
                got = excess(amps_at(x), 1e-3)        # the powers and field of the answer, for the explanation
            row = dict(reason=reason, **why(reason, got, amps_at(x * 1.001)))      # just past the answer: which rating gives way
            if o is None:
                out["all"] = dict(factor=x, amps=amps_at(x), **row)
            else:
                out["each"].append(dict(id=o["id"], name=o.get("name"), design=design[o["id"]], amps=x, **row))
    finally:
        for c, (spec, watts, formula) in zip(prep.components, before):
            c["spec"], c["thermal"].power, c["formula"] = spec, watts, formula
    return out
