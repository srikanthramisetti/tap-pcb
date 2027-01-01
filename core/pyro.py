"""Pyro channels. The connector table is the one place a pyro connector is declared; its channel in power.pyros follows from it.

A channel carries {name, connector, driver (component id of its MOSFET), mode, current_A, t_fire_ms, duration_ms}. Channels without a
connector were entered by hand (projects older than 2.5) and are left alone.
"""
import re

PULSE_MS, SPACING_MS, FIRST_MS = 50, 100, 20      # where a new channel starts; shown in the Power step for the user to change


def is_pyro(c):
    return c.get("kind") == "pyro"


def drivers(points, refs):
    """{connector ref: designator of the transistor that switches it} from netlist points. The transistor is the part with a U or Q
    designator on a net that belongs to this connector alone: the battery and ground nets reach every pyro connector."""
    nets = {}
    for p in points:
        if not p["via"]:
            nets.setdefault(p["net"], set()).add(p["ref"].upper())
    refs = {r.upper() for r in refs}
    out = {}
    for members in nets.values():
        mine = members & refs
        parts = [m for m in members if re.match(r"(U|Q|M|T)\d", m)]
        if len(mine) == 1 and len(parts) == 1:
            out.setdefault(mine.pop(), parts[0])
    return out


def sync(project, points=None):
    """Makes power.pyros agree with the connector table: one channel per connector set to Pyro, none for the others. What the user
    entered on a channel (timing, pulse, igniter, driver) is kept. points: netlist points, to fill in the driving MOSFET."""
    power = project.setdefault("power", {})
    have = power.get("pyros") or []
    wanted = {c["ref"]: c for c in project.get("connectors") or [] if is_pyro(c) and c.get("ref")}
    channels = [q for q in have if not q.get("connector") or q["connector"] in wanted]
    known = {q.get("connector") for q in channels}
    for ref in sorted(set(wanted) - known, key=lambda r: (len(r), r)):
        channels.append(dict(name=f"Pyro {ref}", connector=ref, mode="current", t_fire_ms=FIRST_MS + SPACING_MS * len(channels), duration_ms=PULSE_MS))
    if not channels and not have:
        return project
    found = drivers(points, wanted) if points else {}
    ids = {(c.get("name") or "").upper(): c["id"] for c in project.get("components", []) if c.get("type") == "mosfet" and c.get("id")}
    for q in channels:
        if q.get("connector"):
            q["current_A"] = float(wanted[q["connector"]].get("amps") or 0)
            if "driver" not in q and found.get(q["connector"].upper()) in ids:
                q["driver"] = ids[found[q["connector"].upper()]]
    power["pyros"] = channels
    return project


def pulsed(project):
    """{component id: channel} for the MOSFETs that only conduct while a pyro channel fires."""
    return {q["driver"]: q for q in (project.get("power") or {}).get("pyros") or [] if q.get("driver")}


def pulse(channel, spec, power_of, theta_jc, heat_capacity, tj):
    """What one firing does to its MOSFET: energy, and an upper bound of the junction rise. The transient impedance of a pulse never
    exceeds the steady θJC, and the package is taken to keep all the heat, so rise <= P·θJC + E/C."""
    amps = float(channel.get("current_A") or 0) if channel.get("mode", "current") == "current" else float(spec.get("iload") or 0)
    ms = float(channel.get("duration_ms") or PULSE_MS)
    watts, _ = power_of({**spec, "iload": amps}, tj)
    energy = watts * ms * 1e-3
    rise = None if not theta_jc else watts * theta_jc + energy / max(heat_capacity, 1e-9)
    return dict(channel=channel.get("name"), connector=channel.get("connector"), current_A=amps, duration_ms=ms, watts=watts, energy_J=energy, rise_K=rise)
