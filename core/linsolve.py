"""SPD sparse solves: CPU (LU or AMG-CG) with a CuPy path for large systems and automatic fallback."""
import time

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import LinearOperator, cg, splu

LU_LIMIT = 60_000       # above this, sparse LU fill-in costs more than AMG
GPU_AUTO_MIN = 50_000   # below this the CPU is faster than moving data to the GPU (84k unknowns: GPU 0.8 s, CPU 5.4 s per step)
RTOL = 1e-10


def gpu_status():
    """(available, description)."""
    try:
        import cupy as cp
        import cupyx.scipy.sparse as csp

        a = csp.identity(4, format="csr", dtype=cp.float64)
        (a @ cp.ones(4)).get()
        name = cp.cuda.runtime.getDeviceProperties(0)["name"].decode()
        return True, name
    except Exception as e:  # missing driver, DLL or device: all mean "use the CPU"
        return False, f"{type(e).__name__}: {e}"


class Solver:
    """Solves a sequence of slowly changing SPD systems, reusing the preconditioner."""

    def __init__(self, backend="auto"):
        self.requested = backend
        self.backend = "cpu"
        self.note = ""
        self.seconds = 0.0
        self.solves = 0
        self._pre = {}
        self._gpu_pre = {}
        self.converged = True

    def solve(self, A, b, x0=None, tol=RTOL, kind=None):
        """tol: residual against b. kind: systems of one kind (a time step length, say) share a preconditioner; the last three are kept."""
        t0 = time.perf_counter()
        n = A.shape[0]
        use_gpu = self.requested == "gpu" or (self.requested == "auto" and n > GPU_AUTO_MIN)
        x = None
        if use_gpu:
            try:
                x = self._gpu(A, b, x0, tol, (kind, A.shape))
                self.backend = "gpu"
            except Exception as e:
                self.note = f"GPU failed, used CPU: {type(e).__name__}: {e}"
                self.requested = "cpu"
        if x is None:
            x = self._cpu(A, b, x0, tol, (kind, A.shape))
            self.backend = "cpu"
        self.seconds += time.perf_counter() - t0
        self.solves += 1
        return x

    def _build(self, A):
        if A.shape[0] <= LU_LIMIT:
            lu = splu(A.tocsc(), permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0,
                      options={"SymmetricMode": True})
            return "lu", LinearOperator(A.shape, lu.solve), lu
        # A lumped air node touches every wall around it: its dense row makes the coarse AMG levels dense (7.3M nonzeros on a
        # 3k-unknown level for the payload section of a real rocket, 84k unknowns: 56 s per solve). Those few nodes get diagonal
        # scaling and the AMG sees the rest: 5 s per solve; CG takes care of the low-rank coupling.
        A = A.tocsr()
        ml, rest, hub = self._hierarchy(A)
        inner = ml.aspreconditioner()
        if not len(hub):
            return "amg", inner, (ml, rest, hub)
        d_hub = A.diagonal()[hub]

        def apply(r):
            z = np.empty_like(r)
            z[rest] = inner.matvec(r[rest])
            z[hub] = r[hub] / d_hub
            return z

        return "amg", LinearOperator(A.shape, apply), (ml, rest, hub)

    @staticmethod
    def _hierarchy(A):
        """Classical multigrid: copper next to laminate changes the conductivity 500-fold from one cell to the next, where smoothed
        aggregation needs 92 iterations and this 37 (a real board, 495k unknowns)."""
        import pyamg

        rows = np.diff(A.indptr)
        hub = np.nonzero(rows > max(1000, 50 * np.median(rows)))[0]
        rest = np.setdiff1d(np.arange(A.shape[0]), hub)
        return pyamg.ruge_stuben_solver(A[rest][:, rest].tocsr() if len(hub) else A, max_coarse=500), rest, hub

    @staticmethod
    def _keep(store, key, make):
        """store[key], made anew when it is missing; the oldest of more than three goes."""
        if key not in store:
            while len(store) > 2:
                store.pop(next(iter(store)))
            store[key] = make()
        return store[key]

    def _cpu(self, A, b, x0, tol, key):
        for attempt in (0, 1):
            if attempt:
                self._pre.pop(key, None)
            kind, M, obj = self._keep(self._pre, key, lambda: self._build(A))
            guess = obj.solve(b) if kind == "lu" else (None if x0 is None else x0.copy())
            bn = np.linalg.norm(b) or 1.0
            if guess is not None and np.linalg.norm(A @ guess - b) <= tol * bn:
                return guess
            iterations = [0]
            x, info = cg(A, b, x0=guess, M=M, rtol=tol, maxiter=40 if attempt == 0 else 1000,
                         callback=lambda _: iterations.__setitem__(0, iterations[0] + 1))
            if info == 0:
                if kind == "lu" and iterations[0] > 8:   # stale factorisation: rebuilding is cheaper from here on
                    self._pre.pop(key)
                return x
        self.converged = False
        return x

    def _gpu(self, A, b, x0, tol, key):
        import cupy as cp
        import cupyx.scipy.sparse as csp
        from cupyx.scipy.sparse.linalg import LinearOperator as CLinOp, cg as ccg

        A = A.tocsr().astype(np.float64)
        Ag, r = csp.csr_matrix(A), cp.asarray(b)
        for attempt in (0, 1):          # the multigrid of an earlier, similar system is tried first
            if attempt:
                self._gpu_pre.pop(key, None)
            cycle = self._keep(self._gpu_pre, key, lambda: self._gpu_cycle(A))
            x, info = ccg(Ag, r, x0=None if x0 is None else cp.asarray(x0), M=CLinOp(Ag.shape, matvec=cycle, dtype=cp.float64),
                          rtol=tol, maxiter=300 if attempt == 0 else 5000)
            if info == 0:
                break
        else:
            self.converged = False
        return cp.asnumpy(x)

    def _gpu_cycle(self, A):
        """The multigrid V-cycle on the graphics card, with a damped Jacobi smoother (a sweep from both sides keeps it symmetric for CG)."""
        import cupy as cp
        import cupyx.scipy.sparse as csp
        from pyamg.util.linalg import approximate_spectral_radius

        if A.shape[0] <= LU_LIMIT:
            d = 1.0 / cp.asarray(A.diagonal())
            return lambda v: d * v
        ml, rest, hub = self._hierarchy(A)
        levels = []
        for l in ml.levels[:-1]:
            a = l.A.tocsr()
            d = 1.0 / a.diagonal()
            w = (4 / 3) / approximate_spectral_radius(sp.diags(d) @ a)
            levels.append((csp.csr_matrix(a), cp.asarray(w * d), csp.csr_matrix(l.P.tocsr()), csp.csr_matrix(l.R.tocsr())))
        last = cp.asarray(np.linalg.pinv(ml.levels[-1].A.toarray()))

        def cycle(k, r):
            if k == len(levels):
                return last @ r
            a, w, P, R = levels[k]
            x = w * r
            x = x + P @ cycle(k + 1, R @ (r - a @ x))
            return x + w * (r - a @ x)

        if not len(hub):
            return lambda v: cycle(0, v)
        rest, hub_g, d_hub = cp.asarray(rest), cp.asarray(hub), cp.asarray(A.diagonal()[hub])

        def apply(r):
            z = cp.empty_like(r)
            z[rest] = cycle(0, r[rest])
            z[hub_g] = r[hub_g] / d_hub
            return z

        return apply
