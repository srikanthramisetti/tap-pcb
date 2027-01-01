"""Project document -> mesh, thermal, structural, solder, power, warnings."""
import copy
import gc
import os
import sys
import time
from pathlib import Path

import numpy as np

from . import air, boardmesh, components as comps, copper, data, geometry, loads, meshcache, power as powersim, pyro, rules, solder
from .project import fingerprint
from .structural import Spring, Structure, isotropic_D
from .thermal import NARROW_GAP, Component, Environment, ThermalModel, ThermalSetup, contact_conductance, two_resistor

BOLT_D = {"M2": 2.0, "M2.5": 2.5, "M3": 3.0, "M4": 4.0, "M5": 5.0, "M6": 6.0, "M8": 8.0}
NUT_FACTOR = 0.2          # Shigley, dry steel fasteners
PACKAGE_CONTACT_H = 5000  # W/m2K, part soldered or glued to the board, no thermal data: assumption
SOLDER_GAP = 0.3e-3       # m: a part body this close above the board is a soldered part whose CAD model leaves the joint out
DEFAULT_SOLVER = {"mesh_mm": 4.0, "backend": "auto", "scheme": "euler", "dt_s": 2.0, "default_contact_h": 1000.0,
                  "joint_mode": "relaxed", "T_ref": 25.0, "solder": "SAC305"}
GRIDS = {"coarse": 2.0, "normal": 1.0, "fine": 0.5}      # factor on the board's cell sizes
JOINT_ETA = {"relaxed": 0.01, "elastic": 1.0}


class ProjectError(ValueError):
    """A problem the user can fix."""


def materials_of(project):
    return {**data("materials")["materials"], **project.get("custom_materials", {})}


def solver_settings(project):
    return {**DEFAULT_SOLVER, **project.get("solver", {})}


def fab_folder(geom_dir):
    return Path(geom_dir).parent / "fab"


def validate(project, geom_dir):
    """Plain-language list of what stops a simulation. The copper is part of it: no temperature is worked out without it."""
    problems = []
    if not project.get("bodies"):
        return ["Import at least one STEP file."]
    if loads.is_board(project):
        problems = loads.problems(project)
        project = loads.apply(project)
    bodies = project["bodies"]
    if not any(b.get("role") == "pcb" for b in bodies):
        problems.append("Give one body the role PCB (PCB model step).")
    copper_problems = copper.problems(project, fab_folder(geom_dir))
    mats = materials_of(project)
    missing = [b["name"] for b in bodies if b.get("material") not in mats]
    if missing:
        problems.append(f"Assign a material to: {', '.join(missing[:8])}{'…' if len(missing) > 8 else ''} (PCB model or Structure step).")
    for c in project.get("components", []) if not problems or not loads.is_board(project) else []:     # without the loads no power is known
        try:
            comps.power(c)
        except ValueError as e:
            problems.append(str(e) + " (BOM & datasheets step)." if not loads.is_board(project) or c.get("type") not in loads.IN_PATH
                            else f"{e}, or choose the output whose current it carries (Load step).")
    if any(r.get("t_s") in (None, "") for r in project.get("environment", {}).get("profile", [])):
        problems.append("Every flight-profile row needs a time (Simulate step).")
    return copper_problems + problems


def _environment(row, h_amb=25.0):
    alt = float(row.get("alt_m", 0) or 0)
    isa_t, p = air.isa(alt)
    num = lambda k, d: d if row.get(k) in (None, "") else float(row[k])
    return Environment(ambient=num("ambient_C", isa_t), pressure=p, skin=num("skin_C", None),
                       flux=num("flux_W_m2", 0.0), g=num("accel_g", 1.0) * air.G0, sink=num("sink_C", None))


def profile_env(profile):
    """t -> Environment, linearly interpolated between flight-profile rows."""
    rows = sorted(profile, key=lambda r: r["t_s"])
    t = [r["t_s"] for r in rows]
    envs = [_environment(r) for r in rows]

    def at(time_s):
        out = Environment()
        for name in ("ambient", "flux", "g"):
            setattr(out, name, float(np.interp(time_s, t, [getattr(e, name) for e in envs])))
        alt = float(np.interp(time_s, t, [float(r.get("alt_m", 0) or 0) for r in rows]))
        out.pressure = air.isa(alt)[1]
        for name in ("skin", "sink"):
            vals = [getattr(e, name) for e in envs]
            if any(v is not None for v in vals):
                setattr(out, name, float(np.interp(time_s, t, [e.ambient if v is None else v
                                                               for v, e in zip(vals, envs)])))
        return out

    return at


MESH_LIMIT = 150          # above this many bodies, passive parts without power are not meshed
PASSIVE = ("resistor", "capacitor", "ferrite", "testpoint", "diode", "led", "fuse", "inductor")


def thin_out(project):
    """Large boards: leaves out the 3D body of small passives that dissipate nothing, so the mesh stays solvable.

    A part is kept if it has a component record (power, thermal data), or the user ticked 'mesh this body'. Returns
    (project to mesh, [names left out]). The board still carries them through its copper; only their own mass and
    conduction are dropped, and the results say so.
    """
    bodies = project["bodies"]
    if len(bodies) <= MESH_LIMIT:
        return project, []
    used = {c.get("body") for c in project.get("components", [])}
    drop = [b for b in bodies if b.get("role") == "component" and b["id"] not in used and b.get("part") in PASSIVE
            and b.get("mesh") is not True]
    if not drop:
        return project, []
    gone = {b["id"] for b in drop}
    return {**project, "bodies": [b for b in bodies if b["id"] not in gone]}, sorted(b["name"] for b in drop)


class Prepared:
    """Geometry-dependent data: mesh, surface classification, board frame and the thermal model."""

    def __init__(self, project, geom_dir, progress=lambda f, m: None):
        problems = validate(project, geom_dir)
        project, self.unmeshed = thin_out(loads.apply(project))
        if problems:
            raise ProjectError("\n".join(problems))
        self.geom_dir = geom_dir
        self.settings = solver_settings(project)
        mesh_mm = float(self.settings["mesh_mm"])
        progress(0.02, "meshing")
        t0 = time.perf_counter()
        project = meshcache.with_known_failures(project, geom_dir, mesh_mm)
        key = meshcache.key(project, geom_dir, mesh_mm)
        hit = meshcache.load(key)
        if hit:
            self.mesh, self.mesh_info, self.internal, self.gap, self.hit = hit
            self.mesh_info.update(cached=True)
            progress(0.12, f"mesh from cache: {len(self.mesh.nodes)} nodes, {len(self.mesh.tets)} tets (meshing skipped)")
        else:
            self.mesh, self.mesh_info = geometry.build_retrying(project, geom_dir, mesh_mm, lambda s: progress(0.05, s))
            progress(0.12, f"mesh: {len(self.mesh.nodes)} nodes, {len(self.mesh.tets)} tets; classing surfaces")
            t = time.perf_counter()
            self.internal, self.gap, self.hit = geometry.ray_classify(self.mesh)
            self.mesh_info["stages"]["classify"] = round(time.perf_counter() - t, 2)
            self.mesh_info["cached"] = False
            new = [i for i in self.mesh_info.get("blocked", []) if i not in project.get("block_bodies", [])]
            meshcache.remember_failures(project, geom_dir, mesh_mm, new)
            if new:     # saved under the key the next run computes, which has these parts as blocks
                key = meshcache.key({**project, "block_bodies": sorted(set(project.get("block_bodies", [])) | set(new))}, geom_dir, mesh_mm)
            meshcache.save(key, self.mesh, self.mesh_info, self.internal, self.gap, self.hit)
        self.mesh_info["seconds"] = time.perf_counter() - t0
        gone = set(self.mesh_info.get("dropped") or [])
        if gone:        # parts whose box crossed the scope but whose shape did not: the mesh was made without them
            project = {**project, "bodies": [b for b in project["bodies"] if b["id"] not in gone],
                       "components": [c for c in project.get("components", []) if c.get("body") not in gone]}
        self.project = project
        self.bodies = project["bodies"]
        from .estimate import body_key, size_of     # estimate imports this module
        count = np.bincount(self.mesh.tet_body, minlength=len(self.bodies))
        blocked = set(self.mesh_info.get("simplified") or [])
        self.mesh_info["body_tets"] = {body_key(b, size_of(b, mesh_mm)[0], project.get("cut"), b["name"] in blocked): int(n)
                                       for b, n in zip(self.bodies, count)}
        self.index = {b["id"]: i for i, b in enumerate(self.bodies)}
        self.mats = [materials_of(project)[b["material"]] for b in self.bodies]
        if blocked:         # a block is larger than its part: it keeps the part's mass and heat capacity
            size = np.bincount(self.mesh.tet_body, np.abs(self.mesh.volumes()), self.mesh.n_bodies) * 1e9
            self.mats = [{**m, "density": m["density"] * b["volume"] / size[i]} if b["name"] in blocked and size[i] > 0 else m
                         for i, (m, b) in enumerate(zip(self.mats, self.bodies))]
        self.matrices = geometry.body_matrices(project)
        self._board_frame()
        progress(0.5, "reading the copper layers")
        self._board_copper()
        self.pulsed = pyro.pulsed(project)
        self.components = [self._component(c) for c in project.get("components", [])]
        self._contacts()

    # ---- board frame ---------------------------------------------------------------------------------------
    def _board_frame(self):
        self.pcb = next(i for i, b in enumerate(self.bodies) if b.get("role") == "pcb")
        M = self.matrices[self.bodies[self.pcb]["id"]]
        self.M_board, self.R_board = M, M[:3, :3]
        box = np.array(self.bodies[self.pcb]["bbox"], float)
        ext = box[1] - box[0]
        self.na = int(np.argmin(ext))
        self.ua, self.va = [a for a in range(3) if a != self.na]
        self.board_box = box
        self.thickness = float(ext[self.na]) * 1e-3
        # Mesh node positions in the unplaced CAD frame of the board assembly, mm.
        inv = np.linalg.inv(M)
        self.cad = self.mesh.nodes * 1e3 @ inv[:3, :3].T + inv[:3, 3]

    def world(self, p_cad):
        return (self.M_board[:3, :3] @ p_cad + self.M_board[:3, 3]) * 1e-3

    def _board_copper(self):
        """The board from its Gerber layers, drill hits and stack-up: self.grid, and self.tmesh, the mesh the heat flow is solved on."""
        m, cu, folder = self.mats[self.pcb], materials_of(self.project)["copper"], fab_folder(self.geom_dir)
        place = self.place = copper.placement(self.project, folder)
        frame = copper.frame(self.project)
        rec, _ = copper.read(folder, (self.project.get("fab") or {}).get("overrides"))
        f, mid = copper.to_gerber(rec["outline"], place["cfg"]), frame[3].mean(0)[[self.ua, self.va]]
        hot = []
        for c in self.project.get("components", []):
            box = self._footprint(c)
            if box and self._warm(c):
                q = f(np.array(box)[:, [self.ua, self.va]] - mid)
                hot.append((*q.min(0), *q.max(0)))
        scale = GRIDS.get(self.settings.get("board_grid"), 1.0)
        g = self.grid = copper.Grid(self.project, folder, m["k"], m.get("k_z", m["k"]), cu.get("k_board", cu["k"]), m["density"] * m["cp"], cu["density"] * cu["cp"], hot, scale,
                                     int(copper.MAX_CELLS / min(scale, 1.0) ** 2))
        self.tmesh, self.tcad = boardmesh.attach(self.mesh, self.internal, self.gap, self.hit, self.pcb, self.cad, frame, self.R_board, g, place)
        drawn = self.thickness * 1e3
        notes = [f"{g.n_vias} plated holes join the copper layers where they are drilled."]
        if abs(drawn - g.thickness * 1e3) > 0.1 * drawn:
            notes.append(f"The stack-up adds up to {g.thickness * 1e3:.2f} mm but the STEP board is {drawn:.2f} mm thick. The stack-up is used for the heat flow, the STEP model for bending.")
        if g.fine_mm > 1.2 * copper.FINE_MM * scale:
            notes.append(f"The board is large: the smallest cells are {g.fine_mm:.2f} mm instead of {copper.FINE_MM * scale:g} mm.")
        if scale > 1:
            notes.append("The coarse board grid was chosen: good for a quick look, several kelvin off under small hot parts.")
        notes.append("Bending, solder strain and vibration use the average copper share of the board, not the local one.")
        # In-plane expansion is stiffness weighted: copper is far stiffer than the laminate. Mechanical only.
        share = min(float(np.dot(g.t_cu, g.coverage)) / g.thickness, 1.0)
        den = (1 - share) * m["E"] + share * cu["E"]
        cte = ((1 - share) * m["E"] * m["cte"] + share * cu["E"] * cu["cte"]) / den
        self.pcb_props = dict(E=den, cte_xy=cte, cte_z=m.get("cte_z", m["cte"]))
        self.pcb_model = dict(source="gerber", layers=[l["name"] for l in g.layers], files=[l["file"] for l in g.layers], coverage=g.coverage,
                              copper_um=[t * 1e6 for t in g.t_cu], dielectric_mm=[t * 1e3 for t in g.t_die], plating_um=(self.project["pcb"] or {}).get("plating_um"),
                              k_laminate=[m["k"], m.get("k_z", m["k"])], k_copper=cu.get("k_board", cu["k"]), vias=g.n_vias, cells=g.n, cell_mm=g.fine_mm, coarse_mm=g.coarse_mm,
                              align=dict(place["cfg"], score=place["score"], second=place["second"], by=place["by"]), notes=notes)

    def _warm(self, c):
        """Whether a part may make heat, now or at another load."""
        if loads.is_board(self.project) and c.get("type") in loads.REGULATORS + loads.IN_PATH:
            return True
        try:
            return comps.power(c)[0] > 0
        except ValueError:
            return True

    def _footprint(self, c):
        """(lo, hi) CAD box of a part, mm, or None when it has neither a body nor a footprint."""
        body = self.index.get(c.get("body"))
        if body is not None:
            pts = self.cad[self.mesh.node_body == body]
            return pts.min(0), pts.max(0)
        fp = c.get("footprint")
        if not fp:
            return None
        bc = self.board_box.mean(0)
        lo, hi = bc.copy(), bc.copy()
        for axis, centre, size in ((self.ua, fp["u"], fp["w"]), (self.va, fp["v"], fp["h"])):
            lo[axis], hi[axis] = bc[axis] + centre - size / 2, bc[axis] + centre + size / 2
        na = self.na
        z = self.board_box[0][na] if fp.get("side") == "bottom" else self.board_box[1][na]
        lo[na], hi[na] = (z - 1, z) if fp.get("side") == "bottom" else (z, z + 1)
        return lo, hi

    def _joule_heat(self):
        """Joule heat of the solved copper current paths, placed in the copper it flows in. (nodes, watts) or None."""
        cur = self.project.get("currents") or {}
        fab = self.project.get("fab")
        # A pyro line carries its current for milliseconds: its Joule heat is no part of a steady state.
        short = {c["ref"] for c in self.project.get("connectors") or [] if pyro.is_pyro(c)}
        maps = [r["map"] for r in cur.get("results", []) if r.get("map") and cur.get("use", True)
                and r.get("source") not in short and not short & {s.get("ref") for s in r.get("sinks") or []}]
        if not maps or not fab or not fab.get("outline"):
            return None
        g, w = self.grid, np.zeros(self.grid.n)
        px = g.r.scale
        for mp in maps:
            for li, watts in enumerate(mp.get("layer_watts") or [mp["watts"]]):
                grid = np.asarray(watts)
                rr, cc = np.nonzero(grid > 0)
                x, y = (mp["x0"] + (cc + 0.5) * mp["cell_mm"] - g.box[0]) * px, (g.box[3] - mp["y1"] + (rr + 0.5) * mp["cell_mm"]) * px
                c = np.clip(np.searchsorted(g.xe, x, "right") - 1, 0, g.nx - 1)
                r = np.clip(np.searchsorted(g.ye, y, "right") - 1, 0, g.ny - 1)
                at = g.index[g.sheet_layer.index(li)][r, c]
                ok = at >= 0
                np.add.at(w, at[ok], grid[rr, cc][ok])
        keep = np.nonzero(w > 0)[0]
        return (keep + self.tmesh.first, w[keep]) if len(keep) else None

    def tensor(self, body, xy, z):
        """Transversely isotropic tensor with the board normal as the odd axis, in world coordinates."""
        local = np.eye(3) * xy
        na = self.na
        if body != self.pcb:
            ext = np.subtract(*self.bodies[body]["bbox"][::-1])
            na = int(np.argmin(ext))
        local[na, na] = z
        R = self.matrices[self.bodies[body]["id"]][:3, :3]
        return R @ local @ R.T

    def conductivity(self):
        out = []
        for i, m in enumerate(self.mats):
            if "k_z" in m:
                ext = np.subtract(*self.bodies[i]["bbox"][::-1])
                flat = ext.min() < 0.15 * ext.max()
                out.append(self.tensor(i, m["k"], m["k_z"] if flat else m["k"]))
            else:
                out.append(np.eye(3) * m["k"])
        return np.array(out)

    # ---- components ----------------------------------------------------------------------------------------
    def _component(self, c):
        mesh, na, ua, va = self.mesh, self.na, self.ua, self.va
        bc = self.board_box.mean(0)
        body = self.index.get(c.get("body"))
        box = self._footprint(c)
        if box is None:
            raise ProjectError(f"{c.get('name')}: pick a body or enter a footprint (BOM & datasheets step).")
        lo, hi = box
        centre = (lo + hi) / 2
        side = 1.0 if centre[na] >= bc[na] else -1.0
        face = self.board_box[1 if side > 0 else 0][na]
        inside, area, pads = self._pads(c, lo, hi, side)
        if body is None:
            nodes, top, weights = inside, inside, area
        else:
            nodes = np.nonzero(mesh.node_body == body)[0]
            outer = hi[na] if side > 0 else lo[na]
            top = nodes[np.abs(self.cad[nodes, na] - outer) < 0.05]
            if not len(top):
                top = nodes
            V = np.abs(mesh.volumes())
            weights = np.bincount(mesh.tets.ravel(), weights=np.repeat(V / 4, 4), minlength=len(mesh.nodes))[nodes]
        channel = self.pulsed.get(c.get("id")) if c.get("type") == "mosfet" and c.get("power_override") in (None, "") else None    # a typed power wins
        if channel:
            watts, formula = 0.0, f"0 W between firings: it conducts for {channel.get('duration_ms', pyro.PULSE_MS):g} ms when {channel.get('name')} fires"
        else:
            watts, formula = comps.power(c)
        num = lambda k: float(c[k]) if c.get(k) not in (None, "") else None
        t = Component(name=c.get("name", "part"), power=watts, body_nodes=nodes, board_nodes=inside,
                      board_weights=area, top_nodes=top, top_weights=np.ones(len(top)),
                      theta_jc=num("theta_jc"), theta_jb=num("theta_jb"), theta_ja=num("theta_ja"),
                      psi_jt=num("psi_jt"), theta_jc_bot=num("theta_jc_bot"), body_weights=weights)
        return dict(spec=c, thermal=t, body=body, centre=centre, lo=lo, hi=hi, side=side, face=face, formula=formula, channel=channel, pads=pads)

    def _pads(self, c, lo, hi, side):
        """(grid unknowns, area m2, True) of the solder pads under a part; (..., False) for its whole footprint when the files show none.
        A part known by the resistance to its bottom pad alone (θJC bottom, no θJB) passes its heat through its largest pad."""
        g, first = self.grid, self.tmesh.first
        name = "top" if side == self.place["top"] else "bottom"
        q = copper.to_gerber(g.box, self.place["cfg"])(np.array([lo, hi])[:, [self.ua, self.va]] - self.board_box.mean(0)[[self.ua, self.va]])
        got = g.pads_in(name, q.min(0), q.max(0), biggest=not c.get("theta_jb") and bool(c.get("theta_jc_bot")))
        if got is not None and len(got[0]):
            return got[0] + first, got[1], True
        s = 0 if name == "top" else len(g.sheet_layer) - 1
        k = g.index[s][np.ix_((g.y >= q[:, 1].min()) & (g.y <= q[:, 1].max()), (g.x >= q[:, 0].min()) & (g.x <= q[:, 0].max()))]
        k = k[k >= 0]
        if not len(k):          # smaller than a cell
            own = np.nonzero(g.sheet == s)[0]
            k = own[[np.argmin(np.hypot(g.x[g.col[own]] - q[:, 0].mean(), g.y[g.row[own]] - q[:, 1].mean()))]]
        return k + first, g.area[k], False

    # ---- contacts and bolts --------------------------------------------------------------------------------
    def _contacts(self):
        s, mesh, cad = self.settings, self.tmesh, self.tcad
        scale = self.project.get("calibration", {}).get("contact_scale", 1.0)
        h = {key: np.full(len(area), float(s["default_contact_h"]) * scale) for key, (_, area) in mesh.interfaces.items()}
        roles = [b.get("role") for b in self.bodies]
        replaced = {c["body"] for c in self.components if c["body"] is not None and two_resistor(c["thermal"])}
        for (a, b) in mesh.interfaces:
            pair = {roles[a], roles[b]}
            if "component" in pair and "pcb" in pair:
                comp = a if roles[a] == "component" else b
                h[(a, b)][:] = 0.0 if comp in replaced else PACKAGE_CONTACT_H * scale
        links, notes = [], []
        self.lifted, self.no_pads = self._solder(h, roles, replaced, links, scale)
        mats = self.mats
        for con in self.project.get("connections", []):
            pos = np.asarray(con["pos"], float)
            d_bolt = BOLT_D.get(con.get("size", "M3"), 3.0)
            washer = float(con.get("washer_od_mm") or 2 * d_bolt)
            torque = float(con.get("torque_Nm") or 0)
            force = torque / (NUT_FACTOR * d_bolt * 1e-3) if torque else 0.0
            foot = washer / 2 + self.thickness * 1e3           # 45 degree pressure cone through the board
            rough = float(con.get("roughness_um") or 1.6)
            kind = con.get("interface", "bolted")
            d = cad - pos
            radial = np.hypot(d[:, self.ua], d[:, self.va])
            stand = con.get("standoff") or {}
            reach = float(stand.get("length_mm") or 12) + self.thickness * 1e3 + 1

            def joint_h(a, b, area):
                if con.get("h_override"):
                    return float(con["h_override"]) * scale
                if kind == "pad":
                    return float(con.get("pad_k") or 3.0) / (float(con.get("pad_t_mm") or 1.0) * 1e-3) * scale
                if kind == "bonded" or not force:
                    return PACKAGE_CONTACT_H * scale
                return contact_conductance(force / area, mats[a]["k"], mats[b]["k"], rough, rough,
                                           min(mats[a].get("hardness", 3e8), mats[b].get("hardness", 3e8))) * scale

            touched = []
            for (a, b), (pairs, area) in mesh.interfaces.items():
                if "component" in (roles[a], roles[b]):
                    continue
                near = (radial[pairs[:, 0]] <= foot) & (np.abs(d[pairs[:, 0], self.na]) <= reach)
                if near.any():
                    A = float(area[near].sum())
                    value = joint_h(a, b, A)
                    h[(a, b)][near] = value
                    touched.append((a, b))
                    notes.append(dict(connection=con.get("name", "bolt"), between=[self.bodies[a]["name"], self.bodies[b]["name"]],
                                      h_W_m2K=value, area_mm2=A * 1e6, pressure_MPa=force / A / 1e6, preload_N=force))
            if not any(self.pcb in t for t in touched) or not touched:
                link = self._virtual_link(con, pos, radial, foot, force, stand, washer, d_bolt, joint_h, reach)
                if link:
                    links.append(link[:3])
                    notes.append(link[3])
        self.contact_h, self.links, self.contact_notes = h, links, notes

    def _solder(self, h, roles, replaced, links, scale):
        """Joins every soldered part to its pads through the solder joint: the pads of the Gerber files under its outline, and the underside
        of its body. This covers parts drawn a solder gap above the board, which share no surface with it. A part without pads in the files
        keeps the assumed contact over its whole footprint. Returns (names drawn above the board, names without pads)."""
        mesh, lifted, bare = self.tmesh, [], []
        solders = data("solders")["solders"]
        touching = {b for pair in mesh.interfaces for b in pair if self.pcb in pair}
        spec = {c["body"]: c for c in self.components if c["body"] is not None}
        from scipy.spatial import cKDTree
        for i, role in enumerate(roles):
            if role != "component" or i in replaced:
                continue
            known = spec.get(i)
            if known:
                lo, hi, side, (cells, area, pads) = known["lo"], known["hi"], known["side"], (known["thermal"].board_nodes, known["thermal"].board_weights, known["pads"])
            else:
                own = self.cad[self.mesh.node_body == i]
                lo, hi = own.min(0), own.max(0)
                side = 1.0 if (lo + hi)[self.na] / 2 >= self.board_box.mean(0)[self.na] else -1.0
                cells, area, pads = self._pads({}, lo, hi, side)
            face = self.board_box[1 if side > 0 else 0][self.na]
            above = (lo[self.na] - face) if side > 0 else (face - hi[self.na])
            if above > SOLDER_GAP * 1e3 + 1e-6:
                continue        # not on the board
            if i not in touching:
                lifted.append(self.bodies[i]["name"])
            if not pads:
                bare.append(self.bodies[i]["name"])
                if i in touching:
                    continue
            nodes = np.nonzero(self.mesh.node_body == i)[0]
            under = np.abs(self.cad[nodes, self.na] - (lo if side > 0 else hi)[self.na]) < 0.05
            nodes = nodes[under] if under.any() else nodes
            along = [self.ua, self.va]
            pick = nodes[cKDTree(self.cad[nodes][:, along]).query(self.tcad[cells][:, along])[1]]
            if pads:
                pkg = {**solder.PACKAGE_DEFAULTS["leadless"], **((known["spec"].get("package") if known else None) or {})}
                k = solders[pkg.get("solder") or self.settings["solder"]]["k"]
                value = k / (float(pkg.get("standoff_h") or solder.PACKAGE_DEFAULTS["leadless"]["standoff_h"]) * 1e-3)
                for pair in h:
                    if set(pair) == {i, self.pcb}:
                        h[pair][:] = 0.0        # the pads carry the heat, not the gap under the body
            else:
                value = PACKAGE_CONTACT_H
            links.append((cells, pick, value * scale * area))
        return lifted, bare

    def _virtual_link(self, con, pos, radial, foot, force, stand, washer, d_bolt, joint_h, reach):
        """Bolt or standoff between bodies that do not touch: contact, standoff, contact in series."""
        from scipy.spatial import cKDTree
        mesh, na = self.tmesh, self.na
        near = (radial <= foot + 0.5) & (np.abs(self.tcad[:, na] - pos[na]) <= reach)
        near[mesh.inert] = False
        board = np.nonzero(near & (mesh.node_body == self.pcb))[0]
        others = [i for i, b in enumerate(self.bodies) if b.get("role") in ("structure", "other")]
        cand = np.nonzero(near & np.isin(mesh.node_body, others))[0]
        if not len(board) or not len(cand):
            return None
        target = mesh.node_body[cand[np.argmin(np.linalg.norm(self.tcad[cand] - pos, axis=1))]]
        other = cand[mesh.node_body[cand] == target]
        other = other[np.argsort(np.linalg.norm(self.tcad[other] - pos, axis=1))[: max(len(board), 4)]]
        pick = other[cKDTree(mesh.nodes[other]).query(mesh.nodes[board])[1]]
        L = max(float(np.mean(np.linalg.norm(mesh.nodes[board] - mesh.nodes[pick], axis=1))), 1e-4)
        mats = materials_of(self.project)
        sm = mats.get(stand.get("material", "al6061"), mats["al6061"])
        od, hole = float(stand.get("od_mm") or washer), float(stand.get("id_mm") or d_bolt)
        A_foot = np.pi / 4 * (washer ** 2 - d_bolt ** 2) * 1e-6
        A_cs = np.pi / 4 * max(od ** 2 - hole ** 2, 0.1) * 1e-6
        R = 1 / (joint_h(self.pcb, target, A_foot) * A_foot) + 1 / (joint_h(target, target, A_foot) * A_foot) + L / (sm["k"] * A_cs)
        G = 1 / R + mats["steel_alloy"]["k"] * np.pi / 4 * (d_bolt * 1e-3) ** 2 / L
        note = dict(connection=con.get("name", "bolt"), between=[self.bodies[self.pcb]["name"], self.bodies[target]["name"]],
                    conductance_W_K=G, length_mm=L * 1e3, preload_N=force, virtual=True)
        return board, pick, np.full(len(board), G / len(board)), note

    # ---- thermal model -------------------------------------------------------------------------------------
    def thermal(self):
        env = self.project.get("environment", {})
        rho_cp = np.array([m["density"] * m["cp"] for m in self.mats])
        self.board_heat = self._joule_heat()
        mesh = self.tmesh
        internal = mesh.internal
        shine = 1.0
        if loads.is_board(self.project):        # no enclosure: only a face close to another one does not see the room
            internal = internal & (mesh.gap <= NARROW_GAP) & (mesh.hit >= 0)
            shine = 1e-9 if env.get("radiation") is False else 1.0
        setup = ThermalSetup(
            mesh=mesh, k=self.conductivity(), rho_cp=rho_cp, board_heat=self.board_heat,
            emissivity=np.array([shine * float(b.get("emissivity") or m["emissivity"]) for b, m in zip(self.bodies, self.mats)]),
            roles=[b.get("role") for b in self.bodies], contact_h=self.contact_h, links=self.links,
            components=[c["thermal"] for c in self.components],
            boundaries={**{i: dict(b["bc"]) for i, b in enumerate(self.bodies) if b.get("bc", {}).get("mode", "auto") != "auto"},
                        **self.cut_boundaries()},
            internal=internal, gap=mesh.gap, hit=mesh.hit, up=self.up(), sealed=env.get("cavity", "sealed") == "sealed",
            vent_flow=float(env.get("vent_flow_lps", 0.5)) * 1e-3,
            seal_temp=float(env.get("ground_ambient_C", 25)),
            h_scale=float(self.project.get("calibration", {}).get("h_scale", 1.0)))
        return ThermalModel(setup, self.settings["backend"])

    def up(self):
        """Unit vector against gravity. The rocket is taken to stand upright, and in flight the thrust and drag act along it too, so
        this is its long axis; which end is the nose does not change the sum over both sides of a board. None without a structure.
        A board alone lies as the user chose (None: it stands on edge)."""
        if loads.is_board(self.project):
            way = (self.project.get("environment") or {}).get("orientation", "level")
            top = 1.0 if sum(c["side"] for c in self.components) >= 0 else -1.0     # the side with more of the listed parts
            return None if way == "vertical" else self.R_board[:, self.na] * (top if way == "level" else -top)
        axis = self.project.get("long_axis")
        if axis is None:
            frame = [i for i, b in enumerate(self.bodies) if b.get("role") == "structure"]
            if not frame:
                return None
            axis = int(np.argmax(np.ptp(self.mesh.nodes[np.isin(self.mesh.node_body, frame)], axis=0)))
        return np.eye(3)[axis]

    def cut_boundaries(self):
        """Exterior faces lying on a scope plane of a part the scope cut: {"cut <body> <plane>": bc}. See scope.py."""
        cut = self.project.get("cut") or {}
        clip = [self.index[i] for i in cut.get("bodies", []) if i in self.index]
        if not clip:
            return {}
        x = self.tmesh.nodes[self.tmesh.surf][:, :, int(cut["axis"])] * 1e3
        out = {}
        for b in clip:
            mine = self.tmesh.surf_body == b
            for name in ("lo", "hi"):
                faces = mine & np.all(np.abs(x - float(cut[name])) < 1e-3, axis=1)
                if faces.any():
                    bc = dict(mode="cut", faces=faces)
                    t = (cut.get("temps") or {}).get(f"{self.bodies[b]['id']} {name}")
                    if t is not None:
                        bc["T"] = float(t)
                    out[f"cut {b} {name}"] = bc
        return out

    def ground_env(self):
        e = self.project.get("environment", {})
        height = float(e.get("altitude_m") or 0) if loads.is_board(self.project) else 0.0
        return Environment(ambient=float(e.get("ground_ambient_C", 25)), pressure=air.isa(height)[1], g=air.G0)


def tj_with_pulse(prep, c, tj):
    """(junction temperature with the rise of one firing on top, the firing or None) of a part in prep.components."""
    if not c["channel"]:
        return tj, None
    if "heat" not in c:
        c["heat"] = float(np.abs(prep.mesh.volumes())[prep.mesh.tet_body == c["body"]].sum() * prep.mats[c["body"]]["density"] * prep.mats[c["body"]]["cp"]) if c["body"] is not None else 0
    shot = pyro.pulse(c["channel"], c["spec"], comps.power, c["thermal"].theta_jc, c["heat"], min(tj, 200))
    return tj + (shot["rise_K"] or 0), shot


def steady_with_temperature_feedback(prep, model, env, progress=None, start=None, tol=1e-3):
    """Steady state with every MOSFET's dissipation at its own junction temperature.

    A MOSFET whose losses rise faster than the board can remove them has no steady state (thermal runaway): the resistance is then
    held at its 200 °C value, which is far above any rating, and the junction warning says so."""
    fets = [i for i, c in enumerate(prep.components)
            if c["spec"].get("type") == "mosfet" and c["spec"].get("power_override") in (None, "") and not c["channel"]]

    def update(T):
        tj, moved = model.junction_temperatures(T, env.ambient), 0.0
        for i in fets:
            c = prep.components[i]
            before = c["thermal"].power
            c["thermal"].power, c["formula"] = comps.power(c["spec"], min(tj[i][0], 200))
            moved = max(moved, abs(c["thermal"].power - before))
        return moved

    return model.steady(env, progress=progress, start=start, update=update if fets else None, tol=tol)


# ---- structural and solder ---------------------------------------------------------------------------------
def _terminals(prep, i, eta):
    """Springs that hold a part without a joint model (connectors, passives) at the corners of its footprint: as stiff as the part
    itself across the board, eta times that along it. Its pins hold it, it is not glued down: glued, the 80 ppm/K of four nylon
    connector housings stretched a real board to 2600 ppm next to the MOSFETs where the laminate alone grows 1490 (100 K)."""
    sel = prep.mesh.node_body == i
    lo, hi = prep.cad[sel].min(0), prep.cad[sel].max(0)
    size, centre = (hi - lo) * 1e-3, (lo + hi) / 2
    side = 1.0 if centre[prep.na] >= prep.board_box[:, prep.na].mean() else -1.0
    normal = prep.R_board[:, prep.na] * side
    kn = prep.mats[i]["E"] * size[prep.ua] * size[prep.va] / (4 * size[prep.na])
    out = []
    for a in (0.1, 0.9):
        for b in (0.1, 0.9):
            q = lo.copy()
            q[prep.ua] += a * (hi - lo)[prep.ua]
            q[prep.va] += b * (hi - lo)[prep.va]
            q[prep.na] = prep.board_box[1 if side > 0 else 0][prep.na]
            out.append(Spring(prep.world(q), normal, i, prep.pcb, kn, eta * kn, 1.0))
    return out


def structural_model(prep, eta):
    """Board assembly with solder-joint springs, supports and preload."""
    project, mesh = prep.project, prep.mesh
    roles = [b.get("role") for b in prep.bodies]
    jointed = {c["body"]: c for c in prep.components
               if c["body"] is not None and c["spec"].get("package", {}).get("type", "leadless") != "none"}
    bonded = [i for i, r in enumerate(roles) if r in ("pcb", "standoff", "thermal_pad")]
    held = [i for i, r in enumerate(roles) if r == "component" and i not in jointed]
    include = sorted(set(bonded) | set(jointed) | set(held))
    D, cte = {}, {}
    for i in include:
        m = prep.mats[i]
        if i == prep.pcb:
            D[i] = isotropic_D(prep.pcb_props["E"], m["nu"])
            cte[i] = prep.tensor(i, prep.pcb_props["cte_xy"], prep.pcb_props["cte_z"])
        else:
            D[i] = isotropic_D(m["E"], m["nu"])
            cte[i] = np.eye(3) * m["cte"]
    # The element stiffness does not depend on the joints: assemble it once per run and add each joint mode's springs to a copy.
    if getattr(prep, "_structure", None) is None:
        prep._structure = Structure(mesh, include, D, cte, bonded)
    gc.collect()        # the last joint mode's matrices: the solver closures refer to themselves, so only the collector frees them
    st = copy.copy(prep._structure)
    st.springs = []
    st.seed = getattr(prep, "_solutions", [])
    st.backend = prep.settings.get("backend", "auto")

    springs, joints = [], []
    solders = data("solders")["solders"]
    normal_cad = np.eye(3)[prep.na]
    for body, c in jointed.items():
        pkg = c["spec"].get("package") or {}
        alloy = pkg.get("solder") or prep.settings["solder"]
        sm = solders[alloy]
        lu, lv = c["hi"][prep.ua] - c["lo"][prep.ua], c["hi"][prep.va] - c["lo"][prep.va]
        pts, area_mm2, p = solder.layout(pkg, lu, lv)
        h, A = p["standoff_h"] * 1e-3, area_mm2 * 1e-6
        G = sm["E"] / (2 * (1 + sm["nu"]))
        kn, kt = sm["E"] * A / h, eta * G * A / h
        if p.get("type") == "leaded" and p.get("lead_stiffness"):
            kl = p["lead_stiffness"] * 1000
            kn, kt = 1 / (1 / kn + 1 / kl), 1 / (1 / kt + 1 / kl)
        normal = prep.R_board @ normal_cad * c["side"]
        for n, (du, dv) in enumerate(pts):
            q = c["centre"].copy()
            q[prep.ua] += du
            q[prep.va] += dv
            q[prep.na] = c["face"]
            springs.append(Spring(prep.world(q), normal, body, prep.pcb, kn, kt, h, float(np.sqrt(A / np.pi))))
            joints.append(dict(component=c["spec"].get("name"), comp_id=c["spec"].get("id"), body=body, number=n + 1,
                               alloy=alloy, L_D=float(np.hypot(du, dv)) * 1e-3, h=h, type=p.get("type", "leadless"),
                               pos_mm=(prep.world(q) * 1e3).tolist()))
    places = st.add_springs(springs)
    st.hold([s for i in held for s in _terminals(prep, i, eta)], SOLDER_GAP)
    kept = []
    centre_of = {b: prep.world(c["centre"]) for b, c in jointed.items()}
    n_hat = prep.R_board[:, prep.na]
    for j, x in zip(joints, places):
        if x is None:
            continue
        moved = float(np.linalg.norm(x * 1e3 - np.asarray(j["pos_mm"])))
        if moved > 0.05:        # seated where both surfaces exist: the distance to the neutral point is that of the real place
            r = x - centre_of[j["body"]]
            j.update(L_D=float(np.linalg.norm(r - (r @ n_hat) * n_hat)), pos_mm=(x * 1e3).tolist())
        kept.append(j)
    lost = [f"{j['component']} joint {j['number']}" for j, x in zip(joints, places) if x is None]
    joints = kept
    prep.unseated = lost

    # Supports: clamp the back face under each washer, press on the front face with the preload.
    inv = np.linalg.inv(prep.M_board)
    all_board = np.unique(st.tets[st.tet_body == prep.pcb])
    cad = st.nodes[all_board] * 1e3 @ inv[:3, :3].T + inv[:3, 3]
    fixed, load, centres = [], np.zeros(st.ndof), []
    normal = prep.R_board[:, prep.na]
    lo_face, hi_face = prep.board_box[0][prep.na], prep.board_box[1][prep.na]
    to_cad = lambda nodes: st.nodes[nodes] * 1e3 @ inv[:3, :3].T + inv[:3, 3]
    posts = [i for i, r in enumerate(roles) if r == "standoff" and i in include]
    post_nodes = np.unique(st.tets[np.isin(st.tet_body, posts)]) if posts else np.array([], int)
    post_cad = to_cad(post_nodes) if len(post_nodes) else np.zeros((0, 3))
    for con in project.get("connections", []):
        pos = np.asarray(con["pos"], float)
        d = BOLT_D.get(con.get("size", "M3"), 3.0)
        r = float(con.get("washer_od_mm") or 2 * d) / 2
        near = np.hypot(cad[:, prep.ua] - pos[prep.ua], cad[:, prep.va] - pos[prep.va]) <= r
        if not near.any():
            continue
        back = all_board[near & (np.abs(cad[:, prep.na] - lo_face) < 0.05)]
        front = all_board[near & (np.abs(cad[:, prep.na] - hi_face) < 0.05)]
        if not len(back):
            back = all_board[near]
        # With a modelled standoff, hold its far end so that the post can flex; else hold the board itself.
        held = back
        under = np.hypot(post_cad[:, prep.ua] - pos[prep.ua], post_cad[:, prep.va] - pos[prep.va]) <= r + 0.5
        if under.any():
            height = post_cad[under, prep.na]
            far = height.min() if abs(height.min() - lo_face) > abs(height.max() - hi_face) else height.max()
            held = post_nodes[under][np.abs(height - far) < 0.05]
        fixed.append(held)
        centres.append(st.nodes[held].mean(0))
        force = float(con.get("torque_Nm") or 0) / (NUT_FACTOR * d * 1e-3)
        if force and len(front) and held is back:
            np.add.at(load, (3 * front[:, None] + np.arange(3)).ravel(), np.tile(-normal * force / len(front), len(front)))
    supported = bool(fixed)
    if supported:
        nodes = np.unique(np.concatenate(fixed))
        dofs = (3 * nodes[:, None] + np.arange(3)).ravel()
        x_c = np.mean(centres, axis=0)
    else:
        dofs, nodes, x_c = st.minimal_restraint(), np.array([], int), np.zeros(3)
    st.factorize(dofs)
    st.K = None         # the solver has its own copy; prep._structure keeps the one without joints
    return st, joints, load, nodes, x_c, supported


def solve_snapshots(prep, eta, snapshots, progress=None):
    """Joint shear strain vectors and board displacement for each temperature field."""
    st, joints, preload, support_nodes, x_c, supported = structural_model(prep, eta)
    st.progress = progress
    if progress and st.gpu_note and len(st.free) > 0:
        progress(f"structural solve on the CPU: {st.gpu_note}")
    prep.structural_note = st.gpu_note
    prep.unattached = [prep.bodies[b]["name"] for b in st.unattached]
    T_ref = float(prep.settings["T_ref"])
    struct = [i for i, b in enumerate(prep.bodies) if b.get("role") == "structure"]
    a_s = float(np.mean([prep.mats[i]["cte"] for i in struct])) if struct else prep.pcb_props["cte_xy"]
    s_nodes = np.isin(prep.mesh.node_body, struct)
    gammas, deflection = [], 0.0
    board_nodes = np.unique(st.tets[st.tet_body == prep.pcb])
    normal = prep.R_board[:, prep.na]
    for T in snapshots:
        values = np.zeros(st.ndof)
        if len(support_nodes):
            dT = (T[: len(prep.mesh.nodes)][s_nodes].mean() if struct else T[prep.mesh.node_body == prep.pcb].mean()) - T_ref
            values.reshape(-1, 3)[support_nodes] = a_s * dT * (st.nodes[support_nodes] - x_c)
        u = st.solve(st.thermal_load(T[: len(prep.mesh.nodes)], T_ref) + preload, values)
        prep._solutions = (getattr(prep, "_solutions", []) + [u])[-12:]     # start vectors for the other joint mode
        gammas.append(st.joint_strains(u))
        w = u.reshape(-1, 3)[board_nodes] @ normal
        deflection = max(deflection, float(np.ptp(w)))
    return joints, np.array(gammas), deflection, supported


def _pick(frames, mean, n=9):
    idx = set(np.linspace(0, len(frames) - 1, min(n, len(frames))).astype(int).tolist())
    idx |= {int(mean.argmax()), int(mean.argmin())}
    return sorted(idx)


def fatigue(prep, cycle_snaps, flight_snaps, progress=lambda f, m: None):
    """Joint table from temperature snapshots of the power cycle and (optionally) the flight."""
    if not any(c["body"] is not None for c in prep.components):
        return [], {}
    env = prep.project.get("environment", {})
    cycle = env.get("cycle", {})
    n_cycles = float(cycle.get("cycles", 500))
    n_flights = float(env.get("flights", 0)) if flight_snaps is not None else 0.0
    target = float(prep.project.get("targets", {}).get("cycles", 10000))
    snaps = list(cycle_snaps) + (list(flight_snaps) if flight_snaps is not None else [])
    n_c = len(cycle_snaps)
    primary = prep.settings["joint_mode"]
    results, info = {}, {}
    for k, mode in enumerate(("relaxed", "elastic")):
        progress(k / 2, f"structural solve ({mode} joints)")
        joints, gammas, deflection, supported = solve_snapshots(prep, JOINT_ETA[mode], snaps, lambda m, k=k: progress(k / 2, m))
        results[mode] = (joints, gammas)
        info = dict(board_deflection_um=deflection * 1e6, supported=supported, unattached=prep.unattached,
                    solver_note=getattr(prep, "structural_note", ""))
    info["unseated"] = prep.unseated
    joints = results[primary][0]
    if not joints:
        return [], info
    solders = data("solders")["solders"]
    cte_board = prep.pcb_props["cte_xy"]
    mesh = prep.mesh
    temps = {}
    for c in prep.components:
        under = c["thermal"].board_nodes
        if c["body"] is None:
            continue
        temps[c["body"]] = (np.array([T[: len(mesh.nodes)][mesh.node_body == c["body"]].mean() for T in snaps]),
                            np.array([np.average(T[under], weights=c["thermal"].board_weights) for T in snaps]))
    dwell_c = float(cycle.get("on_s", 600)) / 60
    flight_s = max((r["t_s"] for r in env.get("profile", [])), default=600)
    dg = {m: solder.strain_range(g[:, :, :][:n_c]) for m, (_, g) in results.items()}
    dg_f = {m: solder.strain_range(g[n_c:]) if flight_snaps is not None else None for m, (_, g) in results.items()}
    table = []
    for j, joint in enumerate(joints):
        alloy = solders[joint["alloy"]]
        beta = float(prep.project.get("targets", {}).get("weibull_beta") or alloy["weibull_beta"])
        tc, ts = temps[joint["body"]]
        mean = (tc + ts) / 2
        T_sj = float((mean[:n_c].max() + mean[:n_c].min()) / 2)
        dT = float(mean[:n_c].max() - mean[:n_c].min())
        eng, cm = alloy["eng"], alloy["cm"]
        c_exp = solder.exponent(eng, T_sj, dwell_c)
        d = float(dg[primary][j])
        n50 = float(solder.life(d, eng["two_ef"], c_exp))
        n50_cm = float(solder.life(d, cm["two_ef"], cm["c"]))
        other = "elastic" if primary == "relaxed" else "relaxed"
        n50_other = float(solder.life(dg[other][j], eng["two_ef"], c_exp))
        damage = target / n50
        flight_dg = n50_flight = None
        if flight_snaps is not None:
            flight_dg = float(dg_f[primary][j])
            f_mean = mean[n_c:]
            c_f = solder.exponent(eng, float((f_mean.max() + f_mean.min()) / 2), flight_s / 120)
            n50_flight = float(solder.life(flight_dg, eng["two_ef"], c_f))
            damage += n_flights / n50_flight
        hottest = float(max(tc.max(), ts.max()))
        molten = alloy.get("melt_C") is not None and hottest >= alloy["melt_C"]
        analytic = None
        if joint["type"] != "leaded":
            tc_c, ts_c = tc[:n_c], ts[:n_c]
            analytic = float(solder.engelmaier_dg(joint["L_D"], joint["h"], prep.mats[joint["body"]]["cte"],
                                                  np.ptp(tc_c), cte_board, np.ptp(ts_c)))
        table.append(dict(
            component=joint["component"], comp_id=joint["comp_id"], joint=joint["number"], alloy=joint["alloy"],
            pos_mm=joint["pos_mm"], L_D_mm=joint["L_D"] * 1e3, height_mm=joint["h"] * 1e3,
            dgamma=d, dgamma_analytic=analytic,
            difference_pct=None if analytic is None or analytic <= 0 else (d - analytic) / analytic * 100,
            T_mean=T_sj, dT=dT, T_hot=hottest, molten=molten, cycles=n50, cycles_coffin_manson=n50_cm,
            cycles_other_mode=n50_other, flight_dgamma=flight_dg, flight_cycles=n50_flight,
            damage_at_target=float(damage), survival=float(solder.survival(damage, 1.0, beta)), beta=beta))
    table.sort(key=lambda r: -r["damage_at_target"])
    info.update(joint_mode=primary, mission_cycles=n_cycles, flights=n_flights, target_cycles=target)
    return table, info


# ---- heat flow ---------------------------------------------------------------------------------------------
def heat_flows(prep, model, T, env):
    """Watts moving between bodies and out to gas, radiation and ambient in one temperature field."""
    mesh, names = prep.tmesh, [b["name"] for b in prep.bodies]
    flows = {}

    def add(a, b, q):
        if a > b:
            a, b, q = b, a, -q
        flows[a, b] = flows.get((a, b), 0.0) + float(q)

    for key, (pairs, area) in mesh.interfaces.items():
        h = np.broadcast_to(prep.contact_h.get(key, 0), area.shape)
        add(names[key[0]], names[key[1]], np.sum(h * area * (T[pairs[:, 0]] - T[pairs[:, 1]])))
    for ni, nj, g in prep.links:
        add(names[mesh.node_body[ni[0]]], names[mesh.node_body[nj[0]]], np.sum(g * (T[ni] - T[nj])))
    for i, j in model.junction.items():
        c = model.s.components[i]
        add(f"{c.name} junction", names[prep.pcb], (T[j] - np.average(T[c.board_nodes], weights=c.board_weights)) / c.r_board)
        add(f"{c.name} junction", names[prep.components[i]["body"] if prep.components[i]["body"] is not None else prep.pcb],
            (T[j] - np.mean(T[c.top_nodes])) / c.theta_jc)
    if model.near is not None and len(model.near["area"]):
        i, j, cond, rad = model.near_links(T, model.cavity_pressure(T, env))
        n_b = len(names)
        pair = mesh.node_body[i] * n_b + mesh.node_body[j]
        q = np.bincount(pair, weights=(cond + rad) * (T[i] - T[j]), minlength=n_b * n_b)
        for k in np.nonzero(q)[0]:
            if k // n_b != k % n_b:
                add(names[k // n_b], names[k % n_b], q[k])
    L, Gb, rhs = model.boundary(T, env)
    L = L.tocsr()
    n = len(mesh.nodes)
    for label, node in (("cavity gas", model.gas), ("enclosure radiation", model.rad)):
        g = -L[node, :n].toarray().ravel()
        q = g * (T[:n] - T[node])
        for b, value in enumerate(np.bincount(mesh.node_body, weights=q, minlength=len(names))):
            add(names[b], label, value)
    q = Gb[:n] * T[:n] - rhs[:n]
    for b, value in enumerate(np.bincount(mesh.node_body, weights=q, minlength=len(names))):
        add(names[b], "outside", value)
    out = [dict(from_=a, to=b, watts=q) if q >= 0 else dict(from_=b, to=a, watts=-q) for (a, b), q in flows.items()]
    return sorted((f for f in out if f["watts"] > 1e-3), key=lambda f: -f["watts"])


# ---- full run ----------------------------------------------------------------------------------------------
STAGES = ("steady", "limits", "flight", "cycle", "structural", "power", "dynamics")
PRESETS = dict(quick=("steady", "structural", "power"),
               standard=("steady", "flight", "cycle", "structural", "power"),
               full=("steady", "flight", "cycle", "structural", "power", "dynamics"),
               board=("steady", "limits"))
WEIGHTS = dict(mesh=60, steady=20, limits=40, flight=40, cycle=60, structural=120, power=1, dynamics=60, checks=10)   # s, progress bar only


def analysis(project):
    """(preset, stages to run in order). The steady state always runs: every other stage starts from it."""
    if loads.is_board(project):
        return "board", list(PRESETS["board"])
    a = project.get("analysis") or {}
    preset = a.get("preset") if a.get("preset") in PRESETS else "standard"
    chosen = a.get("stages") if isinstance(a.get("stages"), list) else PRESETS[preset]
    return preset, [s for s in STAGES if s in chosen or s == "steady" if s != "limits"]


def simulate(project, geom_dir, progress=lambda f, m: None, partial=None, started=lambda name: None):
    """Returns (results dict for JSON, fields dict of numpy arrays).

    Runs the stages project["analysis"] asks for. partial(results, fields), when given, receives the results so far after
    each stage (results["running"] names the next one), so the page can show thermal results while the structure solves."""
    t_start = time.perf_counter()
    preset, todo = analysis(project)
    est = (project.get("_estimate") or {}).get("seconds") or {}
    order = ["mesh"] + todo + ["checks"]
    weight = {s: max(float(est.get(s, WEIGHTS[s])), 0.1) for s in order}
    spans, at = {}, 0.0
    for s in order:
        spans[s] = (at / sum(weight.values()), (at + weight[s]) / sum(weight.values()))
        at += weight[s]

    def stage(name):
        lo, hi = spans[name]
        return lambda f, m: progress(lo + (hi - lo) * min(max(f, 0.0), 1.0), m)

    timing, clock = {}, [time.perf_counter()]

    def lap(name):
        now = time.perf_counter()
        timing[name] = round(now - clock[0], 2)
        clock[0] = now

    started("mesh")
    prep = Prepared(project, geom_dir, stage("mesh"))
    model = prep.thermal()
    lap("mesh")
    env_doc = project.get("environment", {})
    ground = prep.ground_env()
    theta = 0.5 if prep.settings["scheme"] == "cn" else 1.0
    profile = env_doc.get("profile") or []
    n = len(prep.mesh.nodes)
    got = dict(flight=None, cycle=None, joints=[], joint_info={}, power=None, dynamics=None, limits=None, skipped={})

    started("steady")
    stage("steady")(0, "thermal: steady state")
    T_steady = steady_with_temperature_feedback(prep, model, ground, stage("steady"))
    steady_ok, balance = model.steady_converged, model.balance
    flows = heat_flows(prep, model, T_steady, ground)
    lap("steady")

    worked = {k: v for k, v in loads.solve(prep.project).items() if k != "components"} if loads.is_board(project) else None
    if worked:
        worked["case"] = loads.case_text(worked)

    def collect(running):
        flight, cyc = got["flight"], got["cycle"]
        env_at = profile_env(profile) if flight else None
        g0, g1 = prep.tmesh.first, prep.tmesh.first + prep.grid.n        # the board's own cells
        every = T_steady[:g1].copy()
        for arr in ([cyc[1]] if cyc else []) + ([flight[1]] if flight else []):
            every = np.maximum(every, arr[:, :g1].max(axis=0))
        peak = every[:n]
        solid = np.r_[np.nonzero(prep.mesh.node_body != prep.pcb)[0], np.arange(g0, g1)]        # what is solved for; the PCB's mesh nodes are means of its cells
        cases = [("steady", T_steady[None], ground.ambient)]
        derating = float((project.get("targets") or {}).get("tj_margin_K", 15))
        if cyc:
            cases.append(("power cycle", cyc[1], ground.ambient))
        if flight:
            cases.append(("flight", flight[1], None))
        comp_rows = []
        for i, c in enumerate(prep.components):
            best = None
            for label, frames, amb in cases:
                stamps = flight[0] if label == "flight" else [None] * len(frames)
                for T, t in zip(frames, stamps):
                    a = amb if amb is not None else env_at(t).ambient
                    tj, how = model.junction_temperatures(T, a)[i]
                    if best is None or tj > best[0]:
                        best = (tj, how, label)
            spec = c["spec"]
            peak_tj, shot = tj_with_pulse(prep, c, best[0])
            if shot and shot["rise_K"] is not None:
                best = (peak_tj, f"board temperature + pulse rise of {shot['rise_K']:.2f} K at most", best[2])
            tj_max, off = loads._num(spec.get("tj_max")), loads._num(spec.get("t_shutdown"))
            limit = None if tj_max is None else tj_max - derating
            nodes = c["thermal"].body_nodes
            comp_rows.append(dict(
                id=spec.get("id"), name=spec.get("name"), power_W=c["thermal"].power, formula=c["formula"], pulse=shot,
                tj=best[0], method=best[1], case=best[2], tj_steady=model.junction_temperatures(T_steady, ground.ambient)[i][0],
                T_package_max=float(peak[nodes].max()), tj_max=tj_max,
                # One limit everywhere: what the safe load is searched against (loads.max_load) is also what the margin is counted from.
                limit=limit, margin=None if limit is None else limit - best[0], t_shutdown=off, shuts_down=off is not None and best[0] > off,
                has_thermal_data=any(spec.get(k) not in (None, "") for k in ("theta_ja", "theta_jc", "theta_jb", "psi_jt",
                                                                              "theta_jc_bot")),
                pos_mm=(prep.mesh.nodes[nodes].mean(axis=0) * 1e3).tolist()))
        bodies = []
        for i, b in enumerate(prep.bodies):
            sel = np.arange(g0, g1) if i == prep.pcb else np.nonzero(prep.mesh.node_body == i)[0]
            bodies.append(dict(id=b["id"], name=b["name"], role=b.get("role"), T_max=float(every[sel].max()),
                               T_steady_max=float(T_steady[sel].max()), T_steady_min=float(T_steady[sel].min())))
        mesh = prep.mesh
        used, tri = np.unique(mesh.surf, return_inverse=True)
        fields = dict(positions=(mesh.nodes[used] * 1e3).astype(np.float32), indices=tri.reshape(-1, 3).astype(np.uint32),
                      vertex_body=mesh.node_body[used].astype(np.uint16), steady=T_steady[used].astype(np.float32),
                      peak=peak[used].astype(np.float32))
        if cyc:
            fields.update(cycle=cyc[1][:, used].astype(np.float32), cycle_t=cyc[0].astype(np.float32))
        if flight:
            fields.update(flight=flight[1][:, used].astype(np.float32), flight_t=flight[0].astype(np.float32))
        view, layers = copper.views(prep.grid, prep.place, copper.frame(prep.project), lambda p: prep.world(p) * 1e3, dict(steady=T_steady[g0:g1], peak=every[g0:g1]))
        fields.update(layers)
        junctions = lambda frames, amb: {r["name"]: [model.junction_temperatures(T, amb(t))[i][0] for T, t in frames]
                                         for i, r in enumerate(comp_rows)}
        cpu_gpu = model.solver
        results = dict(
            components=comp_rows, bodies=bodies, joints=got["joints"], joint_info=got["joint_info"], power=got["power"],
            flows=flows, contacts=prep.contact_notes, pcb_model=prep.pcb_model, board_view=view, lifted=prep.lifted, no_pads=prep.no_pads, unmeshed=prep.unmeshed, dynamics=got["dynamics"],
            series=dict(
                cycle_t=cyc[0].tolist() if cyc else [], cycle_max=cyc[1][:, solid].max(1).tolist() if cyc else [],
                cycle_components=junctions(list(zip(cyc[1], cyc[0])), lambda t: ground.ambient) if cyc else {},
                flight_t=flight[0].tolist() if flight else [], flight_max=flight[1][:, solid].max(1).tolist() if flight else [],
                flight_components=junctions(list(zip(flight[1], flight[0])), lambda t: env_at(t).ambient) if flight else {}),
            thermal=dict(T_max=float(every[solid].max()), T_steady_max=float(T_steady[solid].max()), balance_error=balance["error"], balance=balance,
                         steady_converged=steady_ok, cycle_converged=cyc[3] if cyc else None, cycles_run=cyc[2] if cyc else 0,
                         total_power_W=float(sum(c["thermal"].power for c in prep.components)),
                         copper_heat_W=float(prep.board_heat[1].sum()) if prep.board_heat is not None else 0.0),
            mesh=prep.mesh_info,
            performance=dict(backend=cpu_gpu.backend, note=cpu_gpu.note, solve_seconds=cpu_gpu.seconds,
                             solves=cpu_gpu.solves, unknowns=model.n, converged=cpu_gpu.converged,
                             total_seconds=time.perf_counter() - t_start),
            mode="board" if loads.is_board(project) else "structure", assumptions=loads.assumptions(project), limits=got["limits"], loads=worked,
            inputs=project.get("_inputs") or fingerprint(project), scope=project.get("_scope"), estimate=project.get("_estimate"),
            analysis=dict(preset=preset, stages=todo, done=[s for s in timing if s != "mesh"], skipped=dict(got["skipped"])),
            timing=dict(timing), running=running, clearances=[])
        results["warnings"] = rules.evaluate(prep.project, results, prep)
        return results, fields

    def report(running):
        if partial:
            partial(*collect(running))

    rest = [s for s in todo if s != "steady"]
    report(rest[0] if rest else "checks")
    if "limits" in todo:
        started("limits")
        got["limits"] = loads.max_load(prep, model, ground, T_steady, stage("limits"))
        lap("limits")
    if "flight" in todo:
        started("flight")
        if len(profile) >= 2:
            env_at = profile_env(profile)
            t0, t1 = min(r["t_s"] for r in profile), max(r["t_s"] for r in profile)
            steps = int(min(max(np.ceil((t1 - t0) / float(prep.settings["dt_s"])), 10), 2000))
            times = np.linspace(t0, t1, steps + 1)
            stage("flight")(0, "thermal: flight transient")
            T0 = model.steady(env_at(t0))
            got["flight"] = model.transient(T0, times, env_at, theta=theta, store_every=max(steps // 120, 1),
                                            progress=stage("flight"))
        else:
            got["skipped"]["flight"] = "no flight profile rows (Environment, on the Simulate step)"
        lap("flight")
    if "cycle" in todo:
        cyc = env_doc.get("cycle", {})
        on_s, off_s = float(cyc.get("on_s", 600)), float(cyc.get("off_s", 600))
        started("cycle")
        stage("cycle")(0, "thermal: power cycle")
        got["cycle"] = model.periodic_cycle(ground, on_s, off_s, steps=60, theta=theta, progress=stage("cycle"))
        lap("cycle")
    if "flight" in todo or "cycle" in todo:
        report(next((s for s in rest if s not in ("flight", "cycle")), "checks"))

    if "structural" in todo:
        if got["cycle"]:
            frames = got["cycle"][1]
            cycle_snaps = frames[_pick(frames, frames[:, :n].mean(axis=1))]
        else:       # no power-cycle transient: the swing is unpowered to the full powered steady state (conservative)
            cycle_snaps = np.array([np.full_like(T_steady, ground.ambient), T_steady])
        flight_snaps = None
        if got["flight"]:
            frames = got["flight"][1]
            flight_snaps = frames[_pick(frames, frames[:, :n].mean(axis=1))]
        started("structural")
        stage("structural")(0, "structural and solder")
        got["joints"], got["joint_info"] = fatigue(prep, cycle_snaps, flight_snaps, stage("structural"))
        if not got["cycle"]:
            got["joint_info"]["from_steady"] = True
        lap("structural")
        report(next((s for s in rest if s in ("power", "dynamics")), "checks"))
    if "power" in todo:
        started("power")
        stage("power")(0, "power and UVLO")
        if project.get("power", {}).get("battery"):
            got["power"] = powersim.simulate(project["power"])
        else:
            got["skipped"]["power"] = "no battery entered (Power step)"
        lap("power")
    if "dynamics" in todo:
        started("dynamics")
        stage("dynamics")(0, "vibration and shock")
        got["dynamics"] = dynamic_analysis(prep)
        if got["dynamics"] is None:
            got["skipped"]["dynamics"] = "no vibration or shock inputs (on the Simulate step)"
        lap("dynamics")

    prep._structure, prep._solutions = None, []
    release_memory()
    started("checks")
    stage("checks")(0, "clearances and checks")
    results, fields = collect(None)
    results["clearances"] = geometry.clearances(prep.project, geom_dir, flags_only=True)
    results["warnings"] = rules.evaluate(prep.project, results, prep)
    lap("checks")
    results["timing"] = timing
    results["performance"]["total_seconds"] = time.perf_counter() - t_start
    from .estimate import process_memory        # estimate imports this module
    results["performance"]["memory_peak_gb"] = process_memory(os.getpid())[1]
    progress(1.0, "done")
    return results, fields


def release_memory():
    """Gives back what finished solves held, on the GPU too: CuPy keeps freed blocks for itself until told."""
    gc.collect()
    if "cupy" in sys.modules:
        sys.modules["cupy"].get_default_memory_pool().free_all_blocks()


def dynamic_analysis(prep):
    """Quasi-static g, modes, random vibration and shock, from project["dynamics"]. None when nothing was asked for."""
    from . import dynamics as dyn

    cfg = prep.project.get("dynamics") or {}
    if not any(cfg.get(k) for k in ("quasi_static", "vibration", "shock")):
        return None
    notes = ["Mass comes from the material densities. Every support moves together (one base input).",
             "Solder joints are springs with their elastic stiffness; the board uses the average copper share."]
    try:
        st, joints, _, _, _, supported = structural_model(prep, JOINT_ETA["elastic"])      # vibration is far too fast for solder to creep
        if not supported:
            return dict(error="The board has no supports (standoffs or bolts, Structure and Placement steps), so there is nothing to vibrate against.")
        rho = {i: m["density"] for i, m in enumerate(prep.mats)}
        freqs, shapes, M = dyn.modes(st, rho, n=int(cfg.get("n_modes", 6)))
    except Exception as e:     # a singular or huge model must not lose the thermal results
        return dict(error=f"{type(e).__name__}: {e}")
    where = lambda u: (st.nodes[int(np.argmax(np.linalg.norm(u, axis=1)))] * 1e3).tolist()
    at_joints = lambda u: {j["component"]: float(np.linalg.norm(u[np.argmin(np.linalg.norm(st.nodes - np.asarray(j["pos_mm"]) * 1e-3, axis=1))]) * 1e3)
                           for j in joints}
    out = dict(modes_Hz=[float(f) for f in freqs], notes=notes, cases=[])
    axis_of = lambda c: int(c.get("axis", 2))
    q = cfg.get("quasi_static")
    if q and q.get("g"):
        u = dyn.quasi_static(st, M, axis_of(q), float(q["g"]))
        out["cases"].append(dict(kind="quasi_static", title=f"Steady {float(q['g']):g} g along world axis {'XYZ'[axis_of(q)]}", max_mm=float(np.linalg.norm(u, axis=1).max() * 1e3),
                                 at_mm=where(u), joints_mm=at_joints(u)))
    v = cfg.get("vibration")
    if v and v.get("psd"):
        table = [[float(a), float(b)] for a, b in v["psd"]]
        u, per = dyn.random_response(freqs, shapes, M, axis_of(v), table, float(v["Q"]) if v.get("Q") else None)
        f = np.geomspace(table[0][0], table[-1][0], 2000)
        grms = float(np.sqrt(np.trapezoid([dyn.psd_at(table, x) for x in f], f)))
        if not v.get("Q"):
            notes.append("Amplification Q was not given: Q = sqrt(fn) (Steinberg's rule of thumb) was used for each mode.")
        out["cases"].append(dict(kind="vibration", title=f"Random vibration, {grms:.2f} g RMS input", max_mm=float(np.linalg.norm(u, axis=1).max() * 1e3),
                                 at_mm=where(u), joints_mm=at_joints(u), modes=per, input_grms=grms, note="3-sigma displacement"))
    for sh in cfg.get("shock") or []:
        try:
            if sh.get("kind") == "landing":
                peak, T = dyn.landing_pulse(sh["descent_mps"], sh.get("stop_mm"), sh.get("pulse_ms"))
                how = f"landing at {float(sh['descent_mps']):g} m/s, half-sine pulse of {T * 1e3:.1f} ms stopping it"
            else:
                peak, T = float(sh["peak_g"]), float(sh["pulse_ms"]) * 1e-3
                how = "half-sine pulse as entered"
            zeta = 1 / (2 * float(sh["Q"])) if sh.get("Q") else 1 / (2 * float(np.sqrt(freqs[0])))
            u = dyn.shock_response(freqs, shapes, M, axis_of(sh), peak, T, zeta)
            out["cases"].append(dict(kind="shock", title=f"{sh.get('name') or 'Shock'}: {peak:.0f} g, {T * 1e3:.1f} ms", max_mm=float(np.linalg.norm(u, axis=1).max() * 1e3),
                                     at_mm=where(u), joints_mm=at_joints(u), note=how, peak_g=peak, pulse_ms=T * 1e3))
        except (KeyError, ValueError, TypeError) as e:
            out["cases"].append(dict(kind="shock", title=sh.get("name") or "Shock", error=f"not run: {e}"))
    return out


# ---- placement sweep and calibration -------------------------------------------------------------------------
def sweep(project, geom_dir, grid, progress=lambda f, m: None):
    """grid: {tx: [...], ty, tz, rx, ry, rz} added to the board placement. Ranked by peak temperature then life."""
    import copy
    import itertools

    keys = ("tx", "ty", "tz", "rx", "ry", "rz")
    values = [grid.get(k) or [0] for k in keys]
    combos = list(itertools.product(*values))
    if len(combos) > 100:
        raise ProjectError(f"{len(combos)} positions is too many; keep the sweep under 100.")
    base = project.get("placement", {}).get("board", {"t": [0, 0, 0], "r": [0, 0, 0]})
    rows = []
    for n, combo in enumerate(combos):
        p = copy.deepcopy(project)
        place = dict(t=[base["t"][i] + combo[i] for i in range(3)], r=[base["r"][i] + combo[3 + i] for i in range(3)])
        p.setdefault("placement", {})["board"] = place
        progress(n / len(combos), f"position {n + 1} of {len(combos)}")
        row = dict(placement=place, offset=dict(zip(keys, combo)), T_max=None, min_cycles=None, status="ok")
        try:
            near = geometry.clearances(p, geom_dir)
            row["min_clearance_mm"] = min((c["distance"] for c in near), default=None)
            if any(c["collision"] for c in near):
                row["status"] = "collision"
            else:
                prep = Prepared(p, geom_dir)
                model = prep.thermal()
                env = prep.ground_env()
                T = steady_with_temperature_feedback(prep, model, env)
                nodes = len(prep.mesh.nodes)
                row["T_max"] = float(T[:nodes].max())
                tj = [t for t, _ in model.junction_temperatures(T, env.ambient)]
                row["tj_max"] = max(tj, default=None)
                cold = np.full_like(T, env.ambient)
                joints, _ = fatigue(prep, [cold, T], None)
                row["min_cycles"] = min((j["cycles"] for j in joints), default=None)
        except (ProjectError, ValueError, RuntimeError) as e:
            row["status"] = f"failed: {e}"
        rows.append(row)
    rows.sort(key=lambda r: (r["status"] != "ok", r["T_max"] or 1e9, -(r["min_cycles"] or 0)))
    return rows


def calibrate(project, geom_dir, component_id, measured_C, parameter="h_scale", progress=lambda f, m: None, at="top"):
    """Find the multiplier on convection (h_scale) or contact (contact_scale) that reproduces one measurement.

    at: "top" for a thermocouple or thermal camera on the package, "junction" for an on-chip sensor.
    """
    import copy

    from scipy.optimize import brentq

    ids = [c.get("id") for c in project.get("components", [])]
    if component_id not in ids:
        raise ProjectError("Pick the component where the temperature was measured.")
    i = ids.index(component_id)
    p = copy.deepcopy(project)
    p.setdefault("calibration", {})
    cache = {}

    def predicted(log_scale):
        p["calibration"] = {**project.get("calibration", {}), parameter: float(10 ** log_scale)}
        if "prep" not in cache or parameter == "contact_scale":
            cache["prep"] = Prepared(p, geom_dir)
        prep = cache["prep"]
        model = prep.thermal()
        model.s.h_scale = p["calibration"].get("h_scale", 1.0)
        env = prep.ground_env()
        T = steady_with_temperature_feedback(prep, model, env)
        c = model.s.components[i]
        value = (model.junction_temperatures(T, env.ambient)[i][0] if at == "junction"
                 else float(np.average(T[c.top_nodes], weights=c.top_weights)))
        cache[log_scale] = value
        progress(min(len(cache) / 14, 0.95), f"{parameter} = {10 ** log_scale:.3g}: {value:.1f} °C")
        return value

    base = predicted(0.0)
    lo, hi = predicted(-1.0), predicted(1.0)
    out = dict(parameter=parameter, measured=measured_C, simulated=base, difference=measured_C - base,
               range=[min(lo, hi), max(lo, hi)])
    if not min(lo, hi) <= measured_C <= max(lo, hi):
        out.update(factor=None, message="The measurement is outside what a 0.1x to 10x change can explain. "
                                        "Check the power and thermal data first.")
        return out
    root = brentq(lambda x: predicted(x) - measured_C, -1.0, 1.0, xtol=0.01)
    out.update(factor=float(10 ** root), message=f"Multiply {parameter} by {10 ** root:.2f} to match.")
    return out
