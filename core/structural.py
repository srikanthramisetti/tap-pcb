"""Linear thermoelasticity on 10-node tets. Linear tets lock in bending, which a thin PCB cannot afford.

Solder joints are springs between a point on one body's surface and a point on another's.
"""
from dataclasses import dataclass

import time

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import LinearOperator, cg, splu

from .mesh import FACES, Mesh

EDGES = np.array([[0, 1], [1, 2], [2, 0], [0, 3], [1, 3], [2, 3]])
_A, _B = 0.5854101966249685, 0.1381966011250105
GAUSS = np.array([[_A, _B, _B, _B], [_B, _A, _B, _B], [_B, _B, _A, _B], [_B, _B, _B, _A]])
DIRECT_LIMIT = 150_000
ELEMENT_BLOCK = 16_384   # elements assembled at a time
JOINT_ALIGN = 2e-5      # m: largest sideways offset between the two ends of a solder joint
# CG goal, relative residual. Looser is not safe: at 1e-7 the joint strains of the sample board (soft joints) are 5e-4 off the
# direct solve, at 1e-9 4e-6.
RTOL = 1e-9
TIME_LIMIT_S = 600      # one iterative structural solve may take this long before it stops with an explanation


def isotropic_D(E, nu):
    lam, mu = E * nu / ((1 + nu) * (1 - 2 * nu)), E / (2 * (1 + nu))
    D = np.zeros((6, 6))
    D[:3, :3] = lam
    D[np.arange(3), np.arange(3)] += 2 * mu
    D[np.arange(3, 6), np.arange(3, 6)] = mu
    return D


@dataclass
class Spring:
    point: np.ndarray    # world, metres
    normal: np.ndarray   # unit, pointing from body_b (board) to body_a (component)
    body_a: int
    body_b: int
    kn: float            # N/m
    kt: float
    height: float        # m, solder standoff used for shear strain
    radius: float = 0.0  # m, pad radius: the joint carries the mean displacement over its pad (0: a point)


class Structure:
    def __init__(self, mesh: Mesh, bodies, D, cte, bonded):
        """bodies: indices to include. D: {body: 6x6}. cte: {body: 3x3}. bonded: bodies merged where they touch."""
        self.mesh = mesh
        sel = np.isin(mesh.tet_body, bodies)
        tets, self.tet_body, self.tet_p1 = mesh.tets[sel], mesh.tet_body[sel], mesh.tets[sel]
        # Merge coincident nodes of bonded bodies so they act as one solid.
        rep = np.arange(len(mesh.nodes))
        bn = np.nonzero(np.isin(mesh.node_body, bonded))[0]
        if len(bn):
            _, first, inv = np.unique(np.round(mesh.nodes[bn], 9), axis=0, return_index=True, return_inverse=True)
            rep[bn] = bn[first][inv.ravel()]
        t = rep[tets]
        used, inv = np.unique(t, return_inverse=True)
        t = inv.reshape(t.shape)
        corner = mesh.nodes[used]
        e = np.sort(t[:, EDGES].reshape(-1, 2), axis=1)
        ue, ei = np.unique(e, axis=0, return_inverse=True)
        self.tets = np.hstack([t, len(corner) + ei.reshape(len(t), 6)])
        self.nodes = np.vstack([corner, corner[ue].mean(axis=1)])
        self.edges = ue              # corner pair of each mid-edge node; the corner nodes come first (p-multigrid below)
        self.ndof = 3 * len(self.nodes)
        self.D, self.cte = D, cte
        self.springs = []
        self.unattached = []         # bodies the solver left out because nothing holds them
        self.progress = None         # optional callable(message), called while an iterative solve runs
        self.time_limit_s = TIME_LIMIT_S
        self.seed = []               # full displacement vectors from another solve of this model, to start CG from (see start)
        self.backend = "auto"        # "cpu" keeps the iterative solve off the GPU
        self.on_gpu = False
        self.gpu_note = ""           # why the iterative solve ran on the CPU, when it did
        self._assemble()
        self._faces = {}

    def _assemble(self):
        p = self.nodes[self.tets[:, :4]]
        J = p[:, 1:] - p[:, :1]
        Ji = np.linalg.inv(J)
        gL = np.concatenate([-Ji.sum(axis=2)[:, None, :], np.swapaxes(Ji, 1, 2)], axis=1)  # (M,4,3)
        self.vol = np.abs(np.linalg.det(J)) / 6
        D = np.array([self.D[b] for b in range(self.mesh.n_bodies) if b in self.D])
        lookup = {b: i for i, b in enumerate(b for b in range(self.mesh.n_bodies) if b in self.D)}
        Dm = D[np.array([lookup[b] for b in self.tet_body])]
        a = np.array([self.cte[b] for b in self.tet_body])
        eth = np.stack([a[:, 0, 0], a[:, 1, 1], a[:, 2, 2], 2 * a[:, 1, 2], 2 * a[:, 0, 2], 2 * a[:, 0, 1]], 1)
        sig = np.einsum("mij,mj->mi", Dm, eth)
        M = len(p)
        self._fth = np.zeros((M, 30, 4))      # force per unit nodal temperature rise
        self.dofs = (3 * self.tets[:, :, None] + np.arange(3)).reshape(M, 30).astype(np.int32)
        self.K = sp.csr_matrix((self.ndof, self.ndof))
        # A block of elements at a time: all 900 entries of every element at once were 2.5 GB on a real board.
        for i in range(0, M, ELEMENT_BLOCK):
            s = slice(i, i + ELEMENT_BLOCK)
            Ke, self._fth[s] = self._elements(gL[s], Dm[s], sig[s], self.vol[s] / 4)
            dofs = self.dofs[s]
            self.K = self.K + sp.csr_matrix((Ke.ravel(), (np.repeat(dofs, 30, 1).ravel(), np.tile(dofs, (1, 30)).ravel())), self.K.shape)

    @staticmethod
    def _elements(gL, Dm, sig, w):
        """Stiffness (m,30,30) and thermal force (m,30,4) of a block of elements. w: volume per Gauss point."""
        M = len(gL)
        Ke = np.zeros((M, 30, 30))
        fT = np.zeros((M, 30, 4))
        for L in GAUSS:
            dN = np.empty((M, 10, 3))
            dN[:, :4] = (4 * L - 1)[None, :, None] * gL
            for k, (i, j) in enumerate(EDGES):
                dN[:, 4 + k] = 4 * (L[j] * gL[:, i] + L[i] * gL[:, j])
            B = np.zeros((M, 6, 30))
            x, y, z = dN[:, :, 0], dN[:, :, 1], dN[:, :, 2]
            B[:, 0, 0::3] = x
            B[:, 1, 1::3] = y
            B[:, 2, 2::3] = z
            B[:, 3, 1::3], B[:, 3, 2::3] = z, y
            B[:, 4, 0::3], B[:, 4, 2::3] = z, x
            B[:, 5, 0::3], B[:, 5, 1::3] = y, x
            Ke += np.einsum("mik,mij,mjl->mkl", B, Dm, B, optimize=True) * w[:, None, None]
            fT += np.einsum("mik,mi->mk", B, sig)[:, :, None] * (w[:, None] * L[None, :])[:, None, :]
        return Ke, fT

    def thermal_load(self, T, T_ref):
        """T: temperature at every node of the thermal mesh."""
        dT = T[self.tet_p1] - T_ref
        fe = np.einsum("mkn,mn->mk", self._fth, dT)
        return np.bincount(self.dofs.ravel(), weights=fe.ravel(), minlength=self.ndof)

    # ---- surface interpolation and springs -----------------------------------------------------------------
    def body_faces(self, body):
        """Boundary faces of one body: (6-node face connectivity, outward unit normals, corner coords)."""
        if body not in self._faces:
            t = self.tets[self.tet_body == body]
            f = t[:, FACES].reshape(-1, 3)
            _, idx, count = np.unique(np.sort(f, axis=1), axis=0, return_index=True, return_counts=True)
            own = idx[count == 1]
            tet, face = own // 4, own % 4
            corners = t[tet[:, None], FACES[face]]
            conn = [corners]
            for i, j in ((0, 1), (1, 2), (2, 0)):
                li, lj = FACES[face][:, i], FACES[face][:, j]
                k = np.array([_EDGE_INDEX[a, b] for a, b in zip(li, lj)], dtype=int)
                conn.append(t[tet, 4 + k][:, None])
            conn = np.hstack(conn)
            p = self.nodes[corners]
            n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
            n /= np.linalg.norm(n, axis=1, keepdims=True)
            self._faces[body] = (conn, n, p)
        return self._faces[body]

    def locate(self, body, point, direction):
        """Nodes, shape values and position of the point on `body` surface facing `direction` nearest to `point`."""
        conn, n, p = self.body_faces(body)
        facing = np.nonzero(n @ direction > 0.7)[0]
        if not len(facing):
            facing = np.arange(len(conn))
        p, n = p[facing], n[facing]
        v0, v1, v2 = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0], point - p[:, 0]
        d00, d01, d11 = (v0 * v0).sum(1), (v0 * v1).sum(1), (v1 * v1).sum(1)
        d20, d21 = (v2 * v0).sum(1), (v2 * v1).sum(1)
        den = d00 * d11 - d01 * d01
        b1 = (d11 * d20 - d01 * d21) / den
        b2 = (d00 * d21 - d01 * d20) / den
        L = np.stack([1 - b1 - b2, b1, b2], 1)
        out = L.min(1) < 0             # foot of the perpendicular outside the triangle: the nearest point is on one of its edges
        if out.any():
            po, near = p[out], np.full(out.sum(), np.inf)
            for i, j in ((0, 1), (1, 2), (2, 0)):
                e = po[:, j] - po[:, i]
                t = np.clip(((point - po[:, i]) * e).sum(1) / (e * e).sum(1), 0, 1)
                d = np.linalg.norm(po[:, i] + t[:, None] * e - point, axis=1)
                w = np.zeros((len(t), 3))
                w[:, i], w[:, j] = 1 - t, t
                closer = d < near
                near[closer] = d[closer]
                L[np.nonzero(out)[0][closer]] = w[closer]
        q = np.einsum("mi,mij->mj", L, p)
        best = np.argmin(np.linalg.norm(q - point, axis=1))
        l = L[best]
        N = np.r_[l * (2 * l - 1), 4 * l[0] * l[1], 4 * l[1] * l[2], 4 * l[2] * l[0]]
        return conn[facing[best]], N, q[best]

    def seat(self, s):
        """Both ends of a joint, one above the other: ((nodes, shape values) on body a, same on body b, position), or None.

        The two bodies' nearest surface points to the pad centre need not face each other: where another part's block covers the
        board under a corner, the nearest board point is a millimetre away, and the free expansion of that millimetre of board was
        read as shear of a 0.075 mm joint (14 % on a real board, 11 cycles). So the ends are projected onto each other in turn
        until they line up, which ends at the nearest place where both surfaces exist."""
        x = s.point
        for _ in range(60):
            na, Na, qa = self.locate(s.body_a, x, -s.normal)
            nb, Nb, qb = self.locate(s.body_b, qa, s.normal)
            d = qa - qb
            if np.linalg.norm(d - (d @ s.normal) * s.normal) <= JOINT_ALIGN:
                return (na, Na), (nb, Nb), (qa + qb) / 2
            x = qb
        return None

    def pad(self, s, centre):
        """The joint's ends at four points spread over its pad (r/sqrt 2, 90 degrees apart, equal weights: exact for the mean of a
        cubic over a disc), where both surfaces are there. A point reads one element's corner: on a real board a 0.04 mm lip,
        cut where a part is drawn slightly into the board, moved 2 to 3 um against the board around it."""
        if not s.radius:
            return [centre]
        e1 = np.cross(s.normal, np.eye(3)[np.argmin(np.abs(s.normal))])
        e1 /= np.linalg.norm(e1)
        e2 = np.cross(s.normal, e1)
        flat = lambda d: np.linalg.norm(d - (d @ s.normal) * s.normal)
        out = []
        for d in (e1 + e2, e1 - e2, -e1 + e2, -e1 - e2):
            x = centre[2] + s.radius / 2 * d
            na, Na, qa = self.locate(s.body_a, x, -s.normal)
            nb, Nb, qb = self.locate(s.body_b, x, s.normal)
            if flat(qa - x) <= JOINT_ALIGN and flat(qb - x) <= JOINT_ALIGN:
                out.append(((na, Na), (nb, Nb), (qa + qb) / 2))
        return out or [centre]

    def hold(self, springs, reach):
        """Attaches parts that have no joint model by the given springs, which are not reported as joints. Springs over a gap larger
        than reach (m) are left out: the part does not sit on the board there."""
        def near(s):
            at = self.seat(s)
            if at is None:
                return False
            (na, Na), (nb, Nb), _ = at
            return abs((Na @ self.nodes[na] - Nb @ self.nodes[nb]) @ s.normal) <= reach
        own = self.springs
        self.springs = []
        self.add_springs([s for s in springs if near(s)])
        self.springs = own

    def add_springs(self, springs):
        """Adds the joints and returns the seated position of each, None for one that has no place where its bodies face each other."""
        rows, cols, vals, places = [], [], [], []
        for s in springs:
            seated = self.seat(s)
            if seated is None:
                places.append(None)
                continue
            over = self.pad(s, seated)
            places.append(np.mean([x for _, _, x in over], axis=0))
            nodes, at = np.unique(np.concatenate([np.r_[a[0], b[0]] for a, b, _ in over]), return_inverse=True)
            N = np.bincount(at.ravel(), np.concatenate([np.r_[a[1], -b[1]] for a, b, _ in over])) / len(over)
            dofs = (3 * nodes[:, None] + np.arange(3)).ravel()
            B = np.kron(N, np.eye(3))                      # relative displacement u_a - u_b
            nn = np.outer(s.normal, s.normal)
            k = s.kn * nn + s.kt * (np.eye(3) - nn)
            Ke = B.T @ k @ B
            rows.append(np.repeat(dofs, len(dofs)))
            cols.append(np.tile(dofs, len(dofs)))
            vals.append(Ke.ravel())
            self.springs.append((s, dofs, B))
        if rows:
            self.K = (self.K + sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                                             self.K.shape)).tocsr()
        return places

    def joint_strains(self, u):
        """Shear strain vector (3,) per spring for one displacement solution."""
        out = []
        for s, dofs, B in self.springs:
            d = B @ u[dofs]
            out.append((d - (d @ s.normal) * s.normal) / s.height)
        return np.array(out).reshape(-1, 3)

    # ---- constraints and solve -----------------------------------------------------------------------------
    def minimal_restraint(self):
        """3-2-1 restraint on three well separated nodes: removes rigid motion without stressing anything."""
        ids = self.tets[:, :4].ravel()
        piece = self._pieces()
        ids = ids[piece[ids] == np.bincount(piece).argmax()]      # on the largest connected piece (the board): a part floating free cannot carry the restraint
        x = self.nodes[ids]
        c = x.mean(0)
        a = np.argmax(np.linalg.norm(x - c, axis=1))
        b = np.argmax(np.linalg.norm(x - x[a], axis=1))
        ab = (x[b] - x[a]) / np.linalg.norm(x[b] - x[a])
        perp = (x - x[a]) - np.outer((x - x[a]) @ ab, ab)
        cc = np.argmax(np.linalg.norm(perp, axis=1))
        normal = np.cross(ab, perp[cc])
        # Choose global components that actually resist each rotation.
        ax = np.argsort(np.abs(ab))                  # two axes least aligned with AB
        third = int(np.argmax(np.abs(normal)))
        return np.r_[3 * ids[a] + np.arange(3), 3 * ids[b] + ax[:2], 3 * ids[cc] + third]

    def _pieces(self):
        """Label of the connected piece of every node: nodes are connected by elements and by solder springs."""
        from scipy.sparse.csgraph import connected_components

        if getattr(self, "_piece_of", None) is not None and self._piece_k is self.K:
            return self._piece_of
        K = self.K.tocoo()
        n = self.ndof // 3
        G = sp.csr_matrix((np.ones(K.nnz, np.int8), (K.row // 3, K.col // 3)), (n, n))
        self._piece_of, self._piece_k = connected_components(G, directed=False)[1], self.K
        return self._piece_of

    def ground_unattached(self, fixed):
        """A body that shares no node with the board and has no spring to it can move freely, which makes the stiffness matrix
        singular: the iterative solver then never converges (measured on a real four-layer board: 39 parts floating, residual stuck at
        2e-2 after 275 iterations). Such a piece cannot load anything else, so all its dofs are fixed at zero and it is reported.
        Returns the dofs to fix and sets self.unattached to the body indices left out."""
        piece = self._pieces()
        held = np.unique(piece[np.unique(np.asarray(fixed, int) // 3)])      # pieces that carry a support
        loose = ~np.isin(piece, held)
        self.unattached = sorted(set(self.tet_body[np.isin(piece[self.tets[:, 0]], np.unique(piece[loose]))].tolist())) if loose.any() else []
        return np.nonzero(np.repeat(loose, 3))[0]

    def factorize(self, fixed_dofs):
        fixed = np.unique(np.r_[fixed_dofs, self.ground_unattached(fixed_dofs)].astype(int))
        free = np.setdiff1d(np.arange(self.ndof), fixed)
        K = self.K.tocsr()
        self.fixed, self.free = fixed, free
        self.Kfc = K[free][:, fixed]
        self.Kff = K[free][:, free]
        if len(free) <= DIRECT_LIMIT:
            lu = splu(self.Kff.tocsc(), permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0, options={"SymmetricMode": True})
            self._solve, self.precond = lu.solve, None
        else:
            import pyamg
            from pyamg.relaxation.relaxation import gauss_seidel

            # p-multigrid: a Gauss-Seidel sweep on the quadratic (10-node) system around an SA-AMG cycle on the linear system of
            # the corner nodes (P2 -> P1 by the element's own shape functions). Measured on the avionics bay of a real rocket,
            # 269k free dofs: setup 2 s and 289 iterations, 58 s, against 16 s and 447 iterations, 169 s, for SA on the quadratic
            # system; joint strains equal to 4e-8.
            nc, ne = len(self.nodes) - len(self.edges), len(self.edges)
            mid = nc + np.arange(ne)
            Pn = sp.csr_matrix((np.r_[np.ones(nc), np.full(2 * ne, 0.5)],
                                (np.r_[np.arange(nc), mid, mid], np.r_[np.arange(nc), self.edges[:, 0], self.edges[:, 1]])),
                               (len(self.nodes), nc))
            coarse = np.setdiff1d(np.arange(3 * nc), fixed)
            P = sp.kron(Pn, sp.eye(3), format="csr")[free][:, coarse].tocsr()
            Kr = self.Kff
            X = self.nodes[:nc]
            B = np.zeros((3 * nc, 6))
            for d in range(3):
                B[d::3, d] = 1
            B[0::3, 3], B[1::3, 3] = -X[:, 1], X[:, 0]
            B[1::3, 4], B[2::3, 4] = -X[:, 2], X[:, 1]
            B[2::3, 5], B[0::3, 5] = -X[:, 0], X[:, 2]
            # CG needs a symmetric preconditioner. pyamg's default smoothers (Gauss-Seidel forward before, forward after) are not, and
            # CG then stalls: measured on a real four-layer board, residual 2e-2 after 275 iterations and rising.
            sym = ("gauss_seidel", {"sweep": "symmetric"})
            ml = pyamg.smoothed_aggregation_solver((P.T @ Kr @ P).tocsr(), B=B[coarse], smooth="energy", presmoother=sym,
                                                   postsmoother=sym)
            Mc = ml.aspreconditioner()

            def vcycle(r):
                x = np.zeros_like(r)
                gauss_seidel(Kr, x, r, iterations=1, sweep="forward")
                x += P @ Mc.matvec(P.T @ (r - Kr @ x))
                gauss_seidel(Kr, x, r, iterations=1, sweep="backward")     # backward after forward: symmetric, as CG needs
                return x

            M = LinearOperator(Kr.shape, vcycle)
            gpu, self.gpu_note = _gpu_multigrid(Kr, P, Mc) if self.backend != "cpu" else (None, "CPU chosen in the solver settings")
            self.on_gpu = gpu is not None
            self.precond = (lambda r: gpu[0].asnumpy(gpu[3].matvec(gpu[0].asarray(r)))) if gpu else vcycle       # for dynamics.modes
            seen = [(x[free], Kr @ x[free]) for x in self.seed[-12:] if len(x) == self.ndof and np.any(x[free])]   # (x, K x)

            def start(b):
                """The best combination of the earlier solutions in the energy norm (a Galerkin projection): CG starts from it
                and still stops at the same residual, so the answer is as exact; temperature snapshots of one power cycle span few
                shapes, so the later solves start close."""
                if not seen:
                    return None
                X, KX = np.column_stack([s[0] for s in seen]), np.column_stack([s[1] for s in seen])
                c = np.linalg.lstsq(X.T @ KX, X.T @ b, rcond=1e-12)[0]
                return X @ c

            def solve(b):
                t0, hist, it = time.monotonic(), [], [0]

                def watch(x):
                    it[0] += 1
                    if it[0] % 10:          # the residual costs a matrix product: look every tenth iteration
                        return
                    hist.append(residual(x) / bnorm)
                    if self.progress:
                        left = ""
                        if len(hist) >= 3 and hist[-1] < hist[-2] < hist[-3]:      # decades still to go, at the rate of the last ten iterations
                            per_it = np.log10(hist[-2] / hist[-1]) / 10
                            left = f", about {(np.log10(hist[-1]) - np.log10(RTOL)) / per_it * (time.monotonic() - t0) / it[0]:.0f} s left"
                        self.progress(f"structural solve{' (GPU)' if gpu else ''}: iteration {it[0]}, residual {hist[-1]:.1e} (goal {RTOL:.0e}){left}")
                    if time.monotonic() - t0 > self.time_limit_s:
                        raise ValueError(f"The structural solve did not converge in {self.time_limit_s:.0f} s (residual {hist[-1]:.1e} after {it[0]} iterations). "
                                         "Use a coarser mesh size in the solver settings, or check that every part touches the board or has a joint.")

                bnorm = float(np.linalg.norm(b)) or 1.0
                x0 = start(b)
                if gpu:
                    cp, gcg, Kg, Mg = gpu
                    bg = cp.asarray(b)
                    residual = lambda x: float(cp.linalg.norm(Kg @ x - bg))
                    x, info = gcg(Kg, bg, x0=None if x0 is None else cp.asarray(x0), M=Mg, rtol=RTOL, maxiter=2000, callback=watch)
                    x = cp.asnumpy(x)
                else:
                    residual = lambda x: float(np.linalg.norm(Kr @ x - b))
                    x, info = cg(Kr, b, x0=x0, M=M, rtol=RTOL, maxiter=2000, callback=watch)
                if info:
                    raise ValueError(f"The structural solve stopped at residual {hist[-1] if hist else float('nan'):.1e} after {it[0]} iterations. "
                                     "Use a coarser mesh size in the solver settings, or check that every part touches the board or has a joint.")
                if np.any(x):
                    seen[:] = (seen + [(x, Kr @ x)])[-12:]
                return x

            self._solve = solve

    def solve(self, load, fixed_values=None):
        """fixed_values: full-length vector read at the fixed dofs (default zero)."""
        u = np.zeros(self.ndof)
        if fixed_values is not None:
            u[self.fixed] = fixed_values[self.fixed]
        u[self.free] = self._solve(load[self.free] - self.Kfc @ u[self.fixed])
        return u


def _gpu_multigrid(Kr, P, Mc, degree=4):
    """((cupy, cg, K on the GPU, preconditioner), "") or (None, why not). The same two-level p-multigrid as on the CPU, with the Gauss-Seidel
    sweeps replaced by Chebyshev-Jacobi smoothing (matrix products only, symmetric with the same polynomial before and after);
    the small corner-node SA cycle stays on the CPU. Measured on the avionics bay of a real rocket, 269k dofs, RTX 4060 laptop:
    170 iterations, 7.6 s against 289 iterations, 55 s on the CPU; joint strains equal to 3e-8."""
    try:
        import cupy as cp
        import cupyx.scipy.sparse as csp
        from cupyx.scipy.sparse.linalg import LinearOperator as GpuOperator, cg as gcg

        free_b, _ = cp.cuda.runtime.memGetInfo()
        need = 4 * (Kr.nnz * 12 + P.nnz * 24) + 40 * Kr.shape[0] * 8
        if free_b < need:
            return None, f"the GPU has {free_b / 1e9:.1f} GB free, the solve needs about {need / 1e9:.1f} GB"
        Kg, Pg, PTg = csp.csr_matrix(Kr), csp.csr_matrix(P), csp.csr_matrix(P.T.tocsr())
        dinv = 1 / cp.asarray(Kr.diagonal())
        v = cp.asarray(np.random.default_rng(0).random(Kr.shape[0]))
        for _ in range(15):                # largest eigenvalue of D^-1 K, by power iteration
            v = dinv * (Kg @ v)
            lam = float(cp.linalg.norm(v))
            v /= lam
        hi, lo = 1.1 * lam, 1.1 * lam / 30
        theta, delta = (hi + lo) / 2, (hi - lo) / 2

        def smooth(r):
            sigma = theta / delta
            rho = 1 / sigma
            d = dinv * r / theta
            x, res = d.copy(), r
            for _ in range(degree - 1):
                res = res - Kg @ d
                new = 1 / (2 * sigma - rho)
                d = new * rho * d + 2 * new / delta * (dinv * res)
                rho = new
                x += d
            return x

        def vcycle(r):
            x = smooth(r)
            x += Pg @ cp.asarray(Mc.matvec(cp.asnumpy(PTg @ (r - Kg @ x))))
            return x + smooth(r - Kg @ x)

        return (cp, gcg, Kg, GpuOperator(Kg.shape, matvec=vcycle, dtype=cp.float64)), ""
    except Exception as e:      # no CuPy, no device, out of GPU memory: the CPU path
        return None, f"GPU not usable ({type(e).__name__}: {e})"


_EDGE_INDEX = {}
for _k, (_i, _j) in enumerate(EDGES):
    _EDGE_INDEX[int(_i), int(_j)] = _EDGE_INDEX[int(_j), int(_i)] = _k
