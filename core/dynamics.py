"""Structural dynamics on the existing 10-node tet model: quasi-static g, modes, random vibration and shock.

Mass is lumped (HRZ: 1/32 of an element's mass on each corner, 7/48 on each mid-edge node). Random vibration uses Miles'
equation per mode and adds modes by square root of the sum of squares; shock uses the exact response of each mode to the
pulse and adds modes the same way. Both assume the supports move together (one base input).
"""
import numpy as np
from scipy.sparse.linalg import LinearOperator, eigsh

G0 = 9.80665


def lumped_mass(st, rho):
    """Nodal mass per dof. rho: density per mesh body (kg/m3)."""
    m_el = np.asarray([rho[b] for b in st.tet_body]) * st.vol
    w = np.r_[np.full(4, 1 / 32), np.full(6, 7 / 48)]
    node = np.bincount(st.tets.ravel(), weights=(m_el[:, None] * w[None, :]).ravel(), minlength=len(st.nodes))
    return np.repeat(node, 3)


def modes(st, rho, n=6):
    """(frequencies Hz, shapes (n, ndof) mass-normalised on the free dofs, nodal mass per dof)."""
    M = lumped_mass(st, rho)
    free = st.free
    k = min(n, len(free) - 2)
    if st.precond is None:      # shift-invert Lanczos on the factors the static solve already has
        vals, vecs = eigsh(st.Kff.tocsc(), k=k, M=_diag(M[free]), sigma=0, which="LM", OPinv=LinearOperator(st.Kff.shape, st._solve))
    else:
        vals, vecs = _lobpcg(st, M[free], k)
    order = np.argsort(vals)
    vals, vecs = vals[order], vecs[:, order]
    shapes = np.zeros((k, st.ndof))
    shapes[:, free] = vecs.T
    return np.sqrt(np.maximum(vals, 0)) / (2 * np.pi), shapes, M


def _lobpcg(st, m, k, tol=1e-3, most=150):
    """The lowest modes of a large model without factorising it: block conjugate gradients on the Rayleigh quotient (LOBPCG), preconditioned
    by the multigrid of the static solve. Factorising a second copy of the stiffness took most of the memory of the run (CHANGELOG 2.5).
    tol: largest |K x - w2 M x| / |w2 M x| of the k modes wanted; the frequency error goes with its square. scipy's lobpcg gives the same
    modes but cannot stop on that and ran three times as long."""
    s = 1 / np.sqrt(m)                  # unknowns scaled by the mass: an ordinary eigenproblem
    K = st.Kff
    apply = lambda X: s[:, None] * (K @ (s[:, None] * X))
    n = k + 4                           # four spare vectors: the last wanted mode converges as fast as the first
    x = st.nodes[st.free // 3]          # start from the six rigid motions and noise: the first modes are smooth
    x = (x - x.mean(0)) / np.ptp(x)
    axis = st.free % 3
    X = np.random.default_rng(0).standard_normal((len(m), n)) * 0.1
    for j in range(min(6, n)):
        X[:, j] = (axis == j) if j < 3 else np.cross(np.eye(3)[j - 3], x)[np.arange(len(x)), axis]
    S = X / s[:, None]
    for it in range(most):
        S, _ = np.linalg.qr(S / np.linalg.norm(S, axis=0))
        AS = apply(S)
        vals, C = np.linalg.eigh(S.T @ AS)
        C = C[:, :n]
        X, R = S @ C, AS @ C
        R -= X * vals[:n]
        if (np.linalg.norm(R[:, :k], axis=0) / np.maximum(vals[:k], 1e-300)).max() < tol:
            return vals[:k], X[:, :k] * s[:, None]
        W = np.column_stack([st.precond(r) for r in (R / s[:, None]).T]) / s[:, None]
        S = np.hstack([X, W] + ([S[:, n:] @ C[n:]] if it else []))
    raise ValueError("The vibration modes did not converge. Use a coarser mesh size in the solver settings.")


def _diag(m):
    import scipy.sparse as sp

    return sp.diags(m).tocsc()


def participation(shapes, M, axis):
    """Modal participation factor for base motion along axis (0, 1 or 2)."""
    r = np.zeros(len(M))
    r[axis::3] = 1.0
    return shapes @ (M * r)


def quasi_static(st, M, axis, g):
    """Displacement field (nodes, 3) for a steady acceleration of g along axis: load = -M a."""
    a = np.zeros(len(M))
    a[axis::3] = g * G0
    return st.solve(-M * a).reshape(-1, 3)


def miles_rms(fn, Q, psd):
    """RMS acceleration (g) of a single-degree-of-freedom response to a flat PSD (g2/Hz): sqrt(pi/2 fn Q PSD)."""
    return float(np.sqrt(np.pi / 2 * fn * Q * psd))


def psd_at(table, f):
    """Log-log interpolation of a PSD table [[Hz, g2/Hz], ...]; zero outside it."""
    t = np.asarray(sorted(table), float)
    if not len(t) or f < t[0, 0] or f > t[-1, 0]:
        return 0.0
    return float(np.exp(np.interp(np.log(f), np.log(t[:, 0]), np.log(t[:, 1]))))


def random_response(freqs, shapes, M, axis, table, Q):
    """3-sigma displacement per node (m) and per-mode Grms. Q: one number, or None for Steinberg's sqrt(fn)."""
    gam = participation(shapes, M, axis)
    u2 = np.zeros(shapes.shape[1])
    per_mode = []
    for f, phi, g in zip(freqs, shapes, gam):
        q = Q if Q else float(np.sqrt(f))
        grms = miles_rms(f, q, psd_at(table, f))
        w = 2 * np.pi * f
        u2 += (g * phi * grms * G0 / w ** 2) ** 2
        per_mode.append(dict(f_Hz=float(f), Q=q, grms=grms))
    return 3 * np.sqrt(u2).reshape(-1, 3), per_mode


def sdof_peak(fn, zeta, pulse, T, steps=4000):
    """Largest |relative displacement| per unit g of base acceleration, for z'' + 2 zeta w z' + w2 z = -a(t).

    Exact piecewise integration of the linear ODE with the acceleration taken constant over each step.
    """
    w = 2 * np.pi * fn
    wd = w * np.sqrt(1 - zeta ** 2)
    t_end = max(T * 3, 4 / fn)
    dt = t_end / steps
    e = np.exp(-zeta * w * dt)
    c, s = np.cos(wd * dt), np.sin(wd * dt)
    A = e * np.array([[c + zeta * w / wd * s, s / wd], [-w ** 2 / wd * s, c - zeta * w / wd * s]])
    Bv = np.linalg.solve(np.array([[0, 1], [-w ** 2, -2 * zeta * w]]), (A - np.eye(2)) @ np.array([0, 1.0]))
    x = np.zeros(2)
    peak = 0.0
    for k in range(steps):
        a = pulse((k + 0.5) * dt) * G0
        x = A @ x - Bv * a
        peak = max(peak, abs(x[0]))
    return peak


def half_sine(peak_g, T):
    return lambda t: peak_g * np.sin(np.pi * t / T) if 0 <= t <= T else 0.0


def shock_response(freqs, shapes, M, axis, peak_g, T, zeta):
    gam = participation(shapes, M, axis)
    u2 = np.zeros(shapes.shape[1])
    for f, phi, g in zip(freqs, shapes, gam):
        u2 += (g * phi * sdof_peak(f, zeta, half_sine(peak_g, T), T)) ** 2
    return np.sqrt(u2).reshape(-1, 3)


def landing_pulse(descent_mps, stop_mm=None, pulse_ms=None):
    """Half-sine pulse (peak g, duration s) that stops a body falling at descent_mps.

    Half-sine of peak a and duration T removes speed v = 2 a T / pi. From a stopping distance d the mean deceleration is v2/2d
    and the half-sine peak is pi/2 times it. One of stop_mm or pulse_ms is required: nothing is assumed.
    """
    v = float(descent_mps)
    if pulse_ms:
        T = float(pulse_ms) * 1e-3
        return np.pi * v / (2 * T) / G0, T
    if stop_mm:
        d = float(stop_mm) * 1e-3
        a = np.pi / 2 * v ** 2 / (2 * d)
        return a / G0, np.pi * v / (2 * a)
    raise ValueError("Landing shock needs a stopping distance or a pulse duration.")
