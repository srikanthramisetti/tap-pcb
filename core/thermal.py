"""Transient and steady heat conduction on a linear tet mesh with contact, convection and radiation.

Everything that is not solid conduction is a conductance, either between two unknowns (`couple`) or between an
unknown and a known temperature (`ground`). That keeps the system symmetric positive definite.
Extra unknowns after the mesh nodes: cavity gas, mean radiant node, one junction per two-resistor component.
"""
from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as sp

from . import air
from .linsolve import Solver
from .mesh import Mesh

LEAK = 1e-6      # W/K to ambient, shared by all unknowns, so isolated parts never make the matrix singular
CLAMP_H = 1.0e6  # W/m2K used to impose a temperature
# Air layers up to this thickness only conduct (Nu = 1): the critical Rayleigh number of a layer is 1708 (Hollands 1976), which at
# sea level and 50 K across the layer is 8.5 mm. Faces closer than this are linked straight to the face they look at.
NARROW_GAP = 8e-3


@dataclass
class Environment:
    ambient: float = 25.0
    pressure: float = 101325.0
    skin: float | None = None   # imposed temperature on external structure surfaces
    flux: float = 0.0           # aero heat flux on external structure surfaces, W/m2
    g: float = 9.80665          # magnitude of acceleration felt by the air; ~0 in coast
    sink: float | None = None   # radiative sink for external surfaces (sky or space), default ambient


@dataclass
class Component:
    name: str
    power: float
    body_nodes: np.ndarray                 # nodes that receive power when there is no junction node
    board_nodes: np.ndarray
    board_weights: np.ndarray
    top_nodes: np.ndarray
    top_weights: np.ndarray
    theta_jc: float | None = None
    theta_jb: float | None = None
    theta_ja: float | None = None
    psi_jt: float | None = None
    theta_jc_bot: float | None = None
    body_weights: np.ndarray | None = None

    @property
    def r_board(self):
        """K/W from the junction to the board nodes under the package."""
        return self.theta_jb or self.theta_jc_bot


@dataclass
class ThermalSetup:
    mesh: Mesh
    k: np.ndarray                          # (n_bodies,3,3)
    rho_cp: np.ndarray                     # (n_bodies,)
    emissivity: np.ndarray                 # (n_bodies,)
    roles: list
    contact_h: dict = field(default_factory=dict)   # (a,b) -> scalar or per-pair array, W/m2K
    links: list = field(default_factory=list)       # (nodes_i, nodes_j, G per pair W/K)
    components: list = field(default_factory=list)
    boundaries: dict = field(default_factory=dict)  # body index -> {"mode":..., ...}; or any key -> {"faces": bool per surf face, ...}
    internal: np.ndarray | None = None              # bool per exterior face
    gap: np.ndarray | None = None                   # m per exterior face
    hit: np.ndarray | None = None                   # per exterior face: the exterior face its normal points at, -1 for none
    up: np.ndarray | None = None                    # unit vector against gravity; None: every face uses the vertical-plate formula
    sealed: bool = True
    seal_pressure: float = 101325.0
    seal_temp: float = 25.0
    vent_flow: float = 0.5e-3               # m3/s of air exchanged by a vented cavity
    h_scale: float = 1.0                            # calibration factor on convection
    board_heat: tuple | None = None                 # (node indices, watts) of Joule heat in board copper


def conduction_matrix(nodes, tets, k_tet):
    p = nodes[tets]
    J = p[:, 1:] - p[:, :1]                              # (M,3,3) edge rows
    Ji = np.linalg.inv(J)                                # columns are grad N1..N3
    grad = np.concatenate([-Ji.sum(axis=2)[:, :, None], Ji], axis=2)   # (M,3,4)
    V = np.abs(np.linalg.det(J)) / 6
    Ke = np.einsum("mia,mij,mjb->mab", grad, k_tet, grad) * V[:, None, None]
    n = len(nodes)
    return sp.csr_matrix((Ke.ravel(), (np.repeat(tets, 4, 1).ravel(), np.tile(tets, (1, 4)).ravel())), (n, n))


class ThermalModel:
    def __init__(self, s: ThermalSetup, backend="auto"):
        m = s.mesh
        self.s = s
        self.n_nodes = len(m.nodes)
        self.gas = self.n_nodes
        self.rad = self.n_nodes + 1
        self.junction = {}
        n = self.n_nodes + 2
        for i, c in enumerate(s.components):
            if two_resistor(c):
                self.junction[i] = n
                n += 1
        self.n = n
        K = conduction_matrix(m.nodes, m.tets, s.k[m.tet_body])
        self.inert = getattr(m, "inert", None)      # a board modelled by its copper layers (boardmesh.py)
        if self.inert is not None:
            K = (K + m.K).tocsr()
        self.K = sp.csr_matrix((K.data, K.indices, np.r_[K.indptr, np.full(n - self.n_nodes, K.indptr[-1])]), (n, n))
        V = np.abs(m.volumes())
        cap = np.bincount(m.tets.ravel(), weights=np.repeat(V * s.rho_cp[m.tet_body] / 4, 4), minlength=self.n_nodes)
        self.C = np.zeros(n)
        self.C[: self.n_nodes] = cap
        if self.inert is not None:
            self.C[: self.n_nodes] += m.C
        self.solver = Solver(backend)
        self._pattern = None
        self._surfaces()
        self._fixed_couplings()

    # ---- geometry-only quantities -------------------------------------------------------------------------
    def _surfaces(self):
        s, m = self.s, self.s.mesh
        area, normal = m.surf_area_normal()
        internal = np.zeros(len(area), bool) if s.internal is None else s.internal
        gap = np.full(len(area), 1.0) if s.gap is None else s.gap
        nn = self.n_nodes
        lump = lambda w: np.bincount(m.surf.ravel(), weights=np.repeat(w / 3, 3), minlength=nn)
        self._near_faces(area, internal, gap)
        internal = internal & ~self.direct
        self.Ai = lump(area * internal)
        self.Ae = lump(area * ~internal)
        self.gap = np.where(self.Ai > 0, lump(area * internal * gap) / np.maximum(self.Ai, 1e-30), 1.0)
        L = np.zeros(m.n_bodies)
        for b in range(m.n_bodies):
            p = m.nodes[m.node_body == b]
            if len(p):
                L[b] = max(np.ptp(p, axis=0).max(), 1e-3)
        self.L = L[m.node_body]
        self._level_faces(area, normal, lump)
        self.eps = s.emissivity[m.node_body]
        self.structure = np.array([s.roles[b] == "structure" for b in range(m.n_bodies)])[m.node_body]
        for b, bc in s.boundaries.items():
            if "faces" in bc:       # a set of exterior faces (a scope's cut), not a whole body
                own = lump(area * bc["faces"])
                bc["_area"] = own
                self.Ae = np.maximum(self.Ae - lump(area * bc["faces"] * ~internal), 0.0)
                self.Ai = np.maximum(self.Ai - lump(area * bc["faces"] * internal), 0.0)
            elif bc.get("mode", "auto") != "auto":
                sel = m.node_body == b
                bc["_area"] = np.where(sel, self.Ae + self.Ai, 0.0)
                self.Ae = np.where(sel, 0.0, self.Ae)
                self.Ai = np.where(sel, 0.0, self.Ai)

    def _level_faces(self, area, normal, lump):
        """Per node: the share of its area on faces that look up and down, and the size of the level plate they belong to. Parts on the
        board sit in the board's own air layer, so they take the board's size; on a board that stands up they stay vertical plates."""
        s, m = self.s, self.s.mesh
        self.level = None
        if s.up is None:
            return
        up = np.asarray(s.up, float)
        # shortcut: a face within 45 degrees of level counts as level, any other as vertical; slopes need eq. 8.13a with g cos(angle).
        facing = np.where(normal @ up > 0.7, 1, np.where(normal @ up < -0.7, -1, 0))
        side = np.stack([a for a in np.eye(3) if abs(a @ up) < 0.7][:2])
        size = np.array([np.ptp(m.nodes[m.node_body == b] @ side.T, axis=0) if (m.node_body == b).any() else (1.0, 1.0) for b in range(m.n_bodies)])
        size = np.maximum(size, 1e-3)
        if "pcb" in s.roles:
            pcb = s.roles.index("pcb")
            thin = np.eye(3)[np.argmin(np.ptp(m.nodes[m.node_body == pcb], axis=0))]
            for b, role in enumerate(s.roles):
                if role in ("pcb", "component", "thermal_pad"):
                    size[b] = size[pcb]
                    if abs(thin @ up) < 0.7:
                        facing[m.surf_body == b] = 0
        total = np.maximum(lump(area), 1e-30)
        self.level = dict(up=lump(area * (facing > 0)) / total, down=lump(area * (facing < 0)) / total,
                          a_over_p=(size[:, 0] * size[:, 1] / (2 * size.sum(1)))[m.node_body], width=size.min(1)[m.node_body])

    def convection(self, T, T_fluid, p, g, at=slice(None)):
        """W/m2K of natural convection at the nodes `at`, by which way their faces look."""
        q = self.level
        if q is None:
            return air.natural_h(T, T_fluid, p, self.L[at], g)
        up, down = q["up"][at], q["down"][at]
        size, h = (q["a_over_p"][at], q["width"][at]), np.zeros(len(T))
        fluid = np.broadcast_to(T_fluid, T.shape)
        for share, way in ((up, 1), (down, -1), (1 - up - down, 0)):
            k = np.nonzero(share > 1e-9)[0]
            if len(k):
                one = air.natural_h_level(T[k], fluid[k], p, size[0][k], size[1][k], way, g) if way else air.natural_h(T[k], fluid[k], p, self.L[at][k], g)
                h[k] += share[k] * one
        return h

    def _near_faces(self, area, internal, gap):
        """Faces that look at another face across a narrow air layer. Each pair of facing surfaces is seen from both sides, so each
        side carries half of the exchange; a face that is not seen back carries all of it."""
        s, m = self.s, self.s.mesh
        self.direct = np.zeros(len(area), bool)
        if s.hit is None:
            self.near = None
            return
        taken = np.zeros(len(area), bool)          # faces that have a boundary condition of their own
        for b, bc in s.boundaries.items():
            if "faces" in bc:
                taken |= bc["faces"]
            elif bc.get("mode", "auto") != "auto":
                taken |= m.surf_body == b
        self.direct = internal & (gap <= NARROW_GAP) & (s.hit >= 0) & ~taken
        i = np.nonzero(self.direct)[0]
        j = s.hit[i]
        back = self.direct[j] & (m.surf_body[s.hit[j]] == m.surf_body[i])
        e = np.clip(s.emissivity, 1e-3, 1.0)
        exchange = 1 / (1 / e[m.surf_body[i]] + 1 / e[m.surf_body[j]] - 1)      # infinite parallel grey plates
        self.near = dict(i=m.surf[i], j=m.surf[j], area=area[i] * np.where(back, 0.5, 1.0), gap=gap[i], e=exchange)

    def near_links(self, T, p):
        """(nodes i, nodes j, W/K by conduction, W/K by radiation) of the narrow air layers; nine node pairs per pair of faces."""
        q = self.near
        Ti, Tj = T[q["i"]].mean(1), T[q["j"]].mean(1)
        k, _, _, Tair = air.properties((Ti + Tj) / 2)
        cond = air.k_effective(k, Tair, p, q["gap"]) / q["gap"] * q["area"] * self.s.h_scale
        a, b = Ti + 273.15, Tj + 273.15
        rad = air.SIGMA * q["e"] * (a ** 2 + b ** 2) * (a + b) * q["area"]
        return np.repeat(q["i"], 3, axis=1).ravel(), np.tile(q["j"], (1, 3)).ravel(), np.repeat(cond / 9, 9), np.repeat(rad / 9, 9)

    def cavity_pressure(self, T, env):
        s = self.s
        return s.seal_pressure * (T[self.gas] + 273.15) / (s.seal_temp + 273.15) if s.sealed else env.pressure

    def _fixed_couplings(self):
        s = self.s
        I, J, G = [], [], []

        def add(i, j, g):
            I.append(np.broadcast_to(i, np.shape(g)).ravel())
            J.append(np.broadcast_to(j, np.shape(g)).ravel())
            G.append(np.ravel(g))

        for key, (pairs, area) in s.mesh.interfaces.items():
            h = np.broadcast_to(s.contact_h.get(key, 0.0), area.shape)
            add(pairs[:, 0], pairs[:, 1], h * area)
        for ni, nj, g in s.links:
            add(ni, nj, g)
        for i, j in self.junction.items():
            c = s.components[i]
            add(j, c.board_nodes, c.board_weights / c.board_weights.sum() / c.r_board)
            add(j, c.top_nodes, c.top_weights / c.top_weights.sum() / c.theta_jc)
        self.fixed = self._laplacian(I, J, G)

    def _laplacian(self, I, J, G):
        if not I:
            return sp.csr_matrix((self.n, self.n))
        i, j, g = (np.concatenate(x) for x in (I, J, G))
        return sp.csr_matrix((np.r_[g, g, -g, -g], (np.r_[i, j, i, j], np.r_[i, j, j, i])), (self.n, self.n))

    def power_vector(self, scale=1.0):
        P = np.zeros(self.n)
        for i, c in enumerate(self.s.components):
            if i in self.junction:
                P[self.junction[i]] += c.power * scale
            elif len(c.body_nodes):
                w = c.body_weights if c.body_weights is not None else np.ones(len(c.body_nodes))
                np.add.at(P, c.body_nodes, c.power * scale * w / w.sum())
        if self.s.board_heat is not None:
            np.add.at(P, self.s.board_heat[0], self.s.board_heat[1] * scale)
        return P

    # ---- temperature dependent part ------------------------------------------------------------------------
    def boundary(self, T, env: Environment, ledger=None):
        """Coupling Laplacian, ground conductances Gb, and G*T_ground + fluxes. ledger, a dict, receives the watts that leave
        through each kind of boundary at temperature T."""
        I, J, G, Gb, rhs = self._exchange(T, env, ledger)
        return self._laplacian(I, J, G), Gb, rhs

    def _exchange(self, T, env, ledger=None):
        s, nn = self.s, self.n_nodes
        Tn = T[:nn]
        Gb = np.full(self.n, LEAK / self.n)
        rhs = Gb * env.ambient

        def leave(label, watts):
            if ledger is not None:
                ledger[label] = ledger.get(label, 0.0) + float(watts)

        def ground(sel_g, Tg, label):
            Gb[:nn] += sel_g
            rhs[:nn] += sel_g * Tg
            leave(label, np.sum(sel_g * (Tn - Tg)))

        skin = (env.skin is not None) & self.structure & (self.Ae > 0)
        ext = np.where(skin, 0.0, self.Ae)
        out = np.nonzero(ext)[0]            # most unknowns of a board lie inside it
        h, hr = np.zeros(nn), np.zeros(nn)
        h[out] = self.convection(Tn[out], env.ambient, env.pressure, env.g, out) * s.h_scale
        sink = env.ambient if env.sink is None else env.sink
        Tk, Ak = Tn[out] + 273.15, sink + 273.15
        hr[out] = self.eps[out] * air.SIGMA * (Tk ** 2 + Ak ** 2) * (Tk + Ak)
        ground(h * ext, env.ambient, "convection to outside air")
        ground(hr * ext, sink, "radiation to outside")
        if env.skin is not None:
            ground(np.where(skin, CLAMP_H * self.Ae, 0.0), env.skin, "imposed skin temperature")
        if env.flux:
            heated = env.flux * np.where(self.structure & ~skin, self.Ae, 0.0)
            rhs[:nn] += heated
            leave("aerodynamic heating", -heated.sum())

        for b, bc in s.boundaries.items():
            mode = bc.get("mode", "auto")
            if mode == "fixed":
                ground(CLAMP_H * bc["_area"], bc["T"], "fixed temperature surfaces")
            elif mode == "cut":     # where a scope cut the airframe: the air (skin in flight) unless a whole-rocket run gave T
                ground(CLAMP_H * bc["_area"], bc["T"] if "T" in bc else env.ambient if env.skin is None else env.skin, "scope cut faces (rest of the rocket)")
            elif mode == "h":
                ground(bc["h"] * bc["_area"], bc.get("T", env.ambient), "surfaces with a given h")
            elif mode == "flux":
                rhs[:nn] += bc["q"] * bc["_area"]
                leave("surfaces with a given heat flux", -np.sum(bc["q"] * bc["_area"]))

        I, J, G = [], [], []
        inner = np.nonzero(self.Ai > 0)[0]
        Tgas = T[self.gas] if s.sealed else env.ambient
        p = self.cavity_pressure(T, env)
        if not s.sealed:
            # Gas floats; vent flow carries enthalpy to ambient.
            mcp = p / (air.data("air")["R"] * (env.ambient + 273.15)) * s.vent_flow * air.data("air")["cp"]
            Gb[self.gas] += mcp
            rhs[self.gas] += mcp * env.ambient
            leave("air flowing through the vents", mcp * (T[self.gas] - env.ambient))
        if len(inner):
            Ti, gap = Tn[inner], self.gap[inner]
            k, _, _, Tair = air.properties((Ti + Tgas) / 2)
            h_int = np.maximum(self.convection(Ti, Tgas, p, env.g, inner),
                               2 * air.k_effective(k, Tair, p, gap) / np.maximum(gap, 1e-4)) * s.h_scale
            I.append(inner)
            J.append(np.full(len(inner), self.gas))
            G.append(h_int * self.Ai[inner])
            Ta, Tr = Ti + 273.15, T[self.rad] + 273.15        # the radiant node carries the mean emissive power as a temperature
            I.append(inner)
            J.append(np.full(len(inner), self.rad))
            # Surface resistance (1-e)/eA in series with space resistance (1-f)/A, f = the body's share of
            # the cavity area: exact for parallel plates and for a small body in a large enclosure.
            body = s.mesh.node_body[inner]
            share = np.bincount(body, weights=self.Ai[inner])[body] / self.Ai[inner].sum()
            e = np.clip(self.eps[inner], 1e-3, 1.0)
            G.append(air.SIGMA * (Ta ** 2 + Tr ** 2) * (Ta + Tr) * self.Ai[inner] / ((1 - e) / e + np.maximum(1 - share, 0.02)))
        if self.near is not None and len(self.near["area"]):
            i, j, cond, rad = self.near_links(T, p)
            I.append(i)
            J.append(j)
            G.append(cond + rad)
        leave("numerical leak", LEAK / self.n * np.sum(T - env.ambient))
        return I, J, G, Gb, rhs

    def filled(self, T):
        """The nodes of the PCB's tetrahedra take the temperature of the copper grid around them; they are not part of the solve."""
        if self.inert is not None:
            T[self.inert] = self.s.mesh.fill @ T[: self.n_nodes]
        return T

    def _system(self, T, env, scale):
        I, J, G, Gb, rhs = self._exchange(T, env)
        if self.inert is not None:
            Gb[self.inert], rhs[self.inert] = 1e-6, 1e-6 * T[self.inert]        # small: the solver's stopping test looks at the whole right side
        i, j, g = (np.concatenate(x) if x else np.zeros(0, t) for x, t in ((I, int), (J, int), (G, float)))
        if self._pattern is None or not (np.array_equal(self._pattern[0], i) and np.array_equal(self._pattern[1], j)):
            # the places of the entries do not change from one solve to the next: only their values are added up again
            base = (self.K + self.fixed).tocoo()
            d = np.arange(self.n)
            code = np.r_[base.row.astype(np.int64) * self.n + base.col, i.astype(np.int64) * self.n + j, j.astype(np.int64) * self.n + i,
                         i.astype(np.int64) * self.n + i, j.astype(np.int64) * self.n + j, d * self.n + d]
            keys, at = np.unique(code, return_inverse=True)
            n_b, n_g = base.nnz, len(i)
            self._pattern = (i, j, np.bincount(at[:n_b], base.data, len(keys)), at[n_b:n_b + 2 * n_g], at[n_b + 2 * n_g:n_b + 4 * n_g], at[n_b + 4 * n_g:],
                             keys % self.n, np.searchsorted(keys, np.arange(self.n + 1) * self.n))
        _, _, data, off, on, diag, col, ptr = self._pattern
        data = data.copy()
        if len(g):
            data -= np.bincount(off, np.r_[g, g], len(data))
            data += np.bincount(on, np.r_[g, g], len(data))
        data[diag] += Gb
        return sp.csr_matrix((data, col, ptr), (self.n, self.n)), rhs + self.power_vector(scale)

    # ---- solves --------------------------------------------------------------------------------------------
    def steady(self, env: Environment, scale=1.0, tol=1e-3, max_iter=80, progress=None, start=None, update=None):
        """start: a field close to the answer (another load case); the stopping test is the same. update(T): called before each solve to
        set powers that depend on the temperature; returns the largest change in watts, which must also settle."""
        if start is None:
            T = np.full(self.n, env.ambient if env.skin is None else env.skin, float)
            T[self.power_vector(scale) > 0] += 5.0
        else:
            T = np.array(start, float)
        self.steady_converged, last = False, np.inf
        for it in range(max_iter):
            moved = update(T) if update and (it or start is not None) else 0.0
            A, b = self._system(T, env, scale)
            new = self.filled(self.solver.solve(A, b, T))
            change = np.max(np.abs(new - T))
            T = new if it < 8 or change < 0.7 * last else 0.7 * new + 0.3 * T      # damped only when it does not settle by itself
            last = change
            if progress:
                progress(min(0.95, (it + 1) / 20), f"steady iteration {it + 1}: change {change:.3g} K")
            if change < tol and moved < 1e-4 and (it or not update):
                self.steady_converged = True
                break
        self.heat_balance(T, env, scale)
        return T

    def heat_balance(self, T, env, scale=1.0):
        """First-law check of a steady field: the watts dissipated against the watts leaving through every boundary, each
        evaluated at the final temperatures. Sets balance (itemised) and balance_error (fraction of the larger side)."""
        out = {}
        self.boundary(T, env, out)
        made = float(self.power_vector(scale).sum())
        gained = made + sum(-q for q in out.values() if q < 0)      # dissipation plus boundaries that heat the model
        lost = sum(q for q in out.values() if q > 0)
        self.balance_error = abs(gained - lost) / max(gained, lost, 1e-6)
        self.balance = dict(dissipated_W=made, out_W={k: v for k, v in sorted(out.items(), key=lambda x: -abs(x[1])) if abs(v) > 1e-6},
                            net_out_W=float(sum(out.values())), error=self.balance_error)

    def transient(self, T0, times, env_at, scale_at=lambda t: 1.0, theta=1.0, store_every=1, progress=None):
        """theta=1 implicit Euler, 0.5 Crank-Nicolson (midpoint form). Coefficients are lagged one step."""
        T = np.array(T0, float)
        kind = np.float32 if self.n > 100_000 else float        # 120 stored frames of a fine board would not fit in memory otherwise
        frames, stamps = [T.astype(kind)], [times[0]]
        massless, before = self.C == 0, None
        for i in range(1, len(times)):
            dt = times[i] - times[i - 1]
            tm = times[i - 1] + theta * dt
            A, b = self._system(T, env_at(tm), scale_at(tm))
            Cdt = self.C / (theta * dt)
            guess = T if before is None else T + (T - before[0]) * dt * theta / before[1]
            # A step is solved to 1e-7: 1e-5 K after eight steps against 1e-13 (300k unknowns), in half the time of 1e-10.
            mid = self.filled(self.solver.solve((A + sp.diags(Cdt)).tocsr(), b + Cdt * T, guess, 1e-7, round(theta * dt, 6)))
            new = (mid - (1 - theta) * T) / theta
            new[massless] = mid[massless]
            before, T = (T, dt), new
            if i % store_every == 0 or i == len(times) - 1:
                frames.append(T.astype(kind))
                stamps.append(times[i])
            if progress:
                progress(i / (len(times) - 1), f"t = {times[i]:.0f} s, max {T[: self.n_nodes].max():.1f} °C")
        return np.array(stamps), np.array(frames)

    def junction_temperatures(self, T, env_ambient):
        """Tj per component with the method used, for one temperature field."""
        out = []
        for i, c in enumerate(self.s.components):
            body = T[c.body_nodes].max() if len(c.body_nodes) else np.nan
            top = np.average(T[c.top_nodes], weights=c.top_weights) if len(c.top_nodes) else body
            board = np.average(T[c.board_nodes], weights=c.board_weights) if len(c.board_nodes) else body
            if i in self.junction:
                tj, how = T[self.junction[i]], "two-resistor network (θJB, θJC)"
            elif c.theta_jb or c.theta_jc_bot:
                tj, how = board + c.power * c.r_board, "board temperature + P·θJB"
            elif c.psi_jt:
                tj, how = top + c.power * c.psi_jt, "top temperature + P·ψJT"
            elif c.theta_jc:
                tj, how = body + c.power * c.theta_jc, "case temperature + P·θJC"
            elif c.theta_ja:
                tj = max(env_ambient + c.power * c.theta_ja, body)
                how = "ambient + P·θJA (fallback, not specific to this board)"
            else:
                tj, how = body, "package temperature (no θ data)"
            out.append((float(tj), how))
        return out

    def periodic_cycle(self, env, on_s, off_s, steps=40, tol=0.5, max_cycles=30, theta=1.0, progress=None):
        """Temperatures over one power cycle once it repeats. Returns times, frames, cycles run, converged."""
        period = on_s + off_s
        times = np.unique(np.r_[np.linspace(0, on_s, steps // 2 + 1), np.linspace(on_s, period, steps // 2 + 1)])
        scale = lambda t: 1.0 if t <= on_s else 0.0
        # The duty-weighted steady state is already close to the periodic mean.
        T = self.steady(env, scale=on_s / period)
        # One cycle with a sixth of the steps first: when the parts cool fully in the off time the mean is a poor start (on a
        # user rocket the first full cycle changed by 136 K, the second by 0.6 K). It only moves the start; the cycles below,
        # their steps and the settled test are unchanged.
        coarse = max(steps // 6, 4)
        T = self.transient(T, np.unique(np.r_[np.linspace(0, on_s, coarse // 2 + 1), np.linspace(on_s, period, coarse // 2 + 1)]),
                           lambda t: env, scale, theta=theta)[1][-1]
        starts = [T]
        for cycle in range(1, max_cycles + 1):
            _, frames = self.transient(T, times, lambda t: env, scale, theta=theta)
            change = np.max(np.abs(frames[-1] - frames[0]))
            if progress:
                progress(cycle / max_cycles, f"power cycle {cycle}: start-to-end change {change:.2f} K")
            if change < tol:
                return times, frames, cycle, True
            T = frames[-1]
            starts.append(T)
            if len(starts) >= 3:       # Aitken extrapolation of the slow exponential tail
                d1, d2 = starts[-2] - starts[-3], starts[-1] - starts[-2]
                r = float(d2 @ d1 / max(d1 @ d1, 1e-30))
                if 0 < r < 0.999:
                    T = starts[-1] + d2 * r / (1 - r)
                    starts = [T]
        return times, frames, max_cycles, False


def two_resistor(c):
    """The junction node replaces the package-to-board contact only when both paths are known."""
    return bool(c.theta_jc and (c.theta_jb or c.theta_jc_bot))


def contact_conductance(pressure, k1, k2, rough1_um, rough2_um, hardness):
    """Yovanovich plastic contact correlation for bare metallic joints, W/m2K: h = 1.25 ks m/sigma (P/H)^0.95, valid for P/H from 1e-6 to
    2.3e-2 and held at the end values outside. The air in the joint is left out, which is conservative."""
    ks = 2 * k1 * k2 / (k1 + k2)
    sigma = np.hypot(rough1_um, rough2_um) * 1e-6
    slope = np.hypot(0.076 * rough1_um ** 0.52, 0.076 * rough2_um ** 0.52)       # Lambert and Fletcher 1997, as given by Bahrami et al., IJTC 2004, p. 6
    return 1.25 * ks * slope / sigma * (np.clip(pressure / hardness, 1e-6, 2.3e-2)) ** 0.95
