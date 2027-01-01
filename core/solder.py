"""Joint layout, strain-range based fatigue life and Weibull survival."""
import numpy as np

# Package styles and their default joint geometry (mm). All user editable.
PACKAGE_DEFAULTS = {
    "chip": {"pad_d": 0.8, "standoff_h": 0.075},
    "leadless": {"n_per_side": 4, "pad_d": 0.5, "standoff_h": 0.075},
    "bga": {"nx": 10, "ny": 10, "pitch": 0.8, "pad_d": 0.4, "standoff_h": 0.3},
    "leaded": {"n_per_side": 4, "pad_d": 0.6, "standoff_h": 0.1, "lead_stiffness": 50.0},  # N/mm
}
MAX_JOINTS = 60


def layout(pkg, lu, lv):
    """Joint positions (mm, relative to the package centre, in board axes) and joint area (mm2)."""
    style = pkg.get("type", "leadless")
    p = {**PACKAGE_DEFAULTS[style], **pkg}
    d = p["pad_d"]
    hu, hv = max(lu / 2 - d / 2, 0), max(lv / 2 - d / 2, 0)
    pts = []
    if style == "chip":
        # Two terminals on the long ends, two springs each so the part cannot spin about the terminal axis.
        long_u = lu >= lv
        a, b = (hu, lv / 4) if long_u else (hv, lu / 4)
        pts = [(sa * a, sb * b) if long_u else (sb * b, sa * a) for sa in (-1, 1) for sb in (-1, 1)]
        area = np.pi * d * d / 8
    elif style == "bga":
        nx, ny, pitch = int(p["nx"]), int(p["ny"]), p["pitch"]
        xs = (np.arange(nx) - (nx - 1) / 2) * pitch
        ys = (np.arange(ny) - (ny - 1) / 2) * pitch
        # The perimeter carries the largest strain.
        pts = [(x, y) for i, x in enumerate(xs) for j, y in enumerate(ys) if i in (0, nx - 1) or j in (0, ny - 1)]
        area = np.pi * d * d / 4
    else:
        n = max(int(p["n_per_side"]), 2)
        tu, tv = np.linspace(-hu, hu, n), np.linspace(-hv, hv, n)
        if style == "leaded":
            pts = [(s * hu, v) for s in (-1, 1) for v in tv] if lv >= lu else [(u, s * hv) for s in (-1, 1) for u in tu]
        else:
            pts = [(u, s * hv) for s in (-1, 1) for u in tu] + [(s * hu, v) for s in (-1, 1) for v in tv[1:-1]]
        area = np.pi * d * d / 4
    pts = np.array(pts, float)
    if len(pts) > MAX_JOINTS:   # keep the joints farthest from the neutral point
        pts = pts[np.argsort(-np.linalg.norm(pts, axis=1), kind="stable")[:MAX_JOINTS]]
    return pts, float(area), p


def strain_range(gammas):
    """Largest vector difference of shear strain between any two snapshots. gammas: (snapshots, joints, 3)."""
    g = np.asarray(gammas)
    out = np.zeros(g.shape[1])
    for i in range(len(g)):
        out = np.maximum(out, np.linalg.norm(g - g[i], axis=2).max(axis=0))
    return out


def engelmaier_dg(L_D, h, alpha_c, dT_c, alpha_s, dT_s, F=1.0):
    """Leadless analytical strain range."""
    return F * L_D / h * abs(alpha_c * dT_c - alpha_s * dT_s)


def exponent(params, T_sj, dwell_min):
    return params["c0"] + params["c1"] * T_sj + params["c2"] * np.log(1 + params["t0"] / max(dwell_min, 1e-3))


def life(dg, two_ef, c):
    """Mean (50 %) cycles to failure."""
    dg = np.maximum(np.asarray(dg, float), 1e-12)
    return np.minimum(0.5 * (dg / two_ef) ** (1 / np.asarray(c, float)), 1e12)


def survival(n, n50, beta):
    return np.exp(-np.log(2) * (np.asarray(n, float) / np.maximum(n50, 1e-9)) ** beta)
