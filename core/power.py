"""Battery, harness, bus capacitor, regulators with UVLO and pyro pulses, in the time domain.

Backward Euler companion models: at each step every element reduces to a source and a resistance, so the bus
voltage is the high root of a quadratic (constant-power loads). Steps are refined after every pulse edge.
Cross-checked in the test suite against scipy.integrate.solve_ivp and the analytic Thevenin response.
"""
import numpy as np

RHO_CU = 1.724e-8  # ohm m at 20 degC, IACS annealed copper
DEFAULT_OCV = [[0.0, 3.27], [0.1, 3.69], [0.2, 3.73], [0.5, 3.82], [0.8, 3.98], [1.0, 4.20]]  # Li-ion, typical
DEFAULT_R_TEMP = [[-40, 4.0], [-20, 2.2], [0, 1.4], [25, 1.0], [45, 0.85], [60, 0.8]]          # R0 multiplier


def awg_resistance(awg, length_m):
    d = 0.127e-3 * 92 ** ((36 - awg) / 39)
    return RHO_CU * length_m / (np.pi * d * d / 4)


def fit_battery(curves, r0_ohm=None):
    """Per-cell OCV table and resistance from datasheet discharge curves [{current_A, points: [[soc, V]]}]."""
    curves = sorted(curves, key=lambda c: c["current_A"])
    socs = np.linspace(0, 1, 11)
    v = [np.interp(socs, *np.array(sorted(c["points"])).T) for c in curves]
    if len(curves) > 1:
        r0 = float(np.mean((v[0] - v[-1]) / (curves[-1]["current_A"] - curves[0]["current_A"])))
    elif r0_ohm:
        r0 = r0_ohm
    else:
        raise ValueError("One discharge curve needs a known series resistance.")
    ocv = v[0] + curves[0]["current_A"] * r0
    return {"ocv": [[float(s), float(o)] for s, o in zip(socs, ocv)], "r0_mohm": r0 * 1000}


def _circuit(cfg):
    b, h = cfg["battery"], cfg["harness"]
    ns, np_ = int(b.get("series", 1)), int(b.get("parallel", 1))
    table = np.array(b.get("ocv") or DEFAULT_OCV, float)
    rt = np.array(b.get("r_temp") or DEFAULT_R_TEMP, float)
    temp_factor = float(np.interp(b.get("temp_C", 25), rt[:, 0], rt[:, 1]))
    scale = ns / np_
    r0 = b.get("r0_mohm", 30) / 1000 * scale * temp_factor
    rc = [(p["r_mohm"] / 1000 * scale * temp_factor, p["c_F"] / scale) for p in b.get("rc", []) if p["r_mohm"] > 0]
    rh = awg_resistance(h.get("awg", 22), 2 * h.get("length_m", 0.5))  # out and back
    rh += (h.get("connector_mohm", 0) + h.get("fuse_mohm", 0)) / 1000
    L = h.get("inductance_uH", 0.0) * 1e-6
    cap = cfg.get("capacitor", {})
    return dict(ocv=lambda soc: ns * float(np.interp(soc, table[:, 0], table[:, 1])), r0=r0, rc=rc, rh=rh, L=L,
                C=cap.get("uF", 0) * 1e-6, esr=cap.get("esr_mohm", 0) / 1000,
                Q=b.get("capacity_mAh", 1000) / 1000 * np_ * 3600, soc=float(b.get("soc", 1.0)))


def _time_grid(edges, t_end, fine, coarse, window):
    t, out = 0.0, [0.0]
    edges = sorted(set(e for e in edges if 0 < e < t_end))
    k = 0          # edges passed so far
    while t < t_end - 1e-12:
        while k < len(edges) and edges[k] <= t + 1e-12:
            k += 1
        since = t - edges[k - 1] if k else np.inf
        # Fine right after a switching edge, then growing as the transient dies, so late pyro times stay cheap.
        dt = fine if since < window else min(max(coarse, since / 200), 0.05)
        nxt = edges[k] if k < len(edges) else t_end
        t = min(t + dt, nxt, t_end)
        out.append(t)
    return np.array(out)


def _demand(regs, on, vin):
    """Constant current (A) and constant power (W) drawn from the bus."""
    I, P, each = 0.0, 0.0, []
    for r, enabled, v in zip(regs, on, vin):
        iq = r.get("iq_mA", 0) / 1000
        if not enabled:
            each.append(0.0)
            continue
        if r.get("type", "buck") == "ldo":
            i = r.get("iload", 0) + iq
            I += i
        else:
            p = r.get("vout", 3.3) * r.get("iload", 0) / max(r.get("efficiency", 0.85), 0.05)
            P += p
            I += iq
            i = p / max(v, 1.0) + iq
        each.append(i)
    return I, P, each


def simulate(cfg, dt_fine=None, dt_coarse=None):
    c = _circuit(cfg)
    regs = cfg.get("regulators", [])
    pyros = cfg.get("pyros", [])
    extra = cfg.get("constant_current_A", 0.0)
    pulses = [(p.get("t_fire_ms", 10) / 1000, p.get("duration_ms", 50) / 1000, p) for p in pyros]
    last = max((t + d for t, d, _ in pulses), default=0.0)
    t_end = cfg.get("duration_ms") and cfg["duration_ms"] / 1000 or last + 0.2
    shortest = min((d for _, d, _ in pulses), default=0.05)
    fine = dt_fine or min(2e-6, shortest / 200)
    coarse = dt_coarse or min(50e-6, shortest / 100)
    edges = [e for t, d, _ in pulses for e in (t, t + d)]
    ts = _time_grid(edges, t_end, fine, coarse, window=1.5e-3)

    # DC operating point with no pyro firing.
    soc, V = c["soc"], c["ocv"](c["soc"])
    on = [V >= r.get("uvlo_rising", 0) for r in regs]
    R_dc = c["r0"] + sum(r for r, _ in c["rc"]) + c["rh"]
    for _ in range(100):
        I, P, _ = _demand(regs, on, [V] * len(regs))
        current = I + extra + P / max(V, 1.0)
        V = 0.5 * V + 0.5 * (c["ocv"](soc) - current * R_dc)
    i = current
    vrc = [i * r for r, _ in c["rc"]]
    vc = V
    vin = [V] * len(regs)
    off_since = [None] * len(regs)
    good_since = [None] * len(regs)
    resets = [[] for _ in regs]
    collapsed = False
    rec = np.zeros((len(ts), 2 + 2 * len(regs)))  # V, I, vin..., enabled...

    def store(k):
        rec[k, 0], rec[k, 1] = V, i
        rec[k, 2:2 + len(regs)] = vin
        rec[k, 2 + len(regs):] = on

    store(0)
    for k in range(1, len(ts)):
        t, dt = ts[k], ts[k] - ts[k - 1]
        tm = t - dt / 2
        g_pyro, i_pyro = 0.0, 0.0
        for start, dur, p in pulses:
            if start <= tm < start + dur:
                if p.get("mode", "current") == "resistance":
                    g_pyro += 1 / (p.get("resistance_ohm", 1.0) + p.get("line_mohm", 0) / 1000)
                else:
                    i_pyro += p.get("current_A", 0.0)
        a = [(v / (1 + dt / (r * cap))) for v, (r, cap) in zip(vrc, c["rc"])]
        b = [(dt / cap) / (1 + dt / (r * cap)) for r, cap in c["rc"]]
        E = c["ocv"](soc) - sum(a) + c["L"] / dt * i
        Rs = max(c["L"] / dt + c["r0"] + sum(b) + c["rh"], 1e-6)
        gc = 1 / (c["esr"] + dt / c["C"]) if c["C"] > 0 else 0.0
        for attempt in range(3):  # repeat the step if a regulator changes state
            I, P, each = _demand(regs, on, vin)
            S = E / Rs + vc * gc - I - extra - i_pyro
            g = 1 / Rs + gc + g_pyro
            disc = S * S - 4 * g * P
            if disc < 0:
                collapsed = True
            V_new = max((S + np.sqrt(max(disc, 0.0))) / (2 * g), 0.0)
            vin_new = [V_new - cur * r.get("branch_mohm", 0) / 1000 for cur, r in zip(each, regs)]
            changed = False
            for n, r in enumerate(regs):
                if on[n] and vin_new[n] < r.get("uvlo_falling", 0):
                    on[n], off_since[n], good_since[n] = False, t, None
                    resets[n].append([t, None])
                    changed = True
            if not changed:
                break
        V, vin = V_new, vin_new
        i = (E - V) / Rs
        vrc = [ak + bk * i for ak, bk in zip(a, b)]
        if c["C"] > 0:
            vc += dt / c["C"] * (V - vc) * gc
        soc = max(soc - i * dt / c["Q"], 0.0)
        for n, r in enumerate(regs):
            if not on[n]:
                if vin[n] >= r.get("uvlo_rising", 0):
                    good_since[n] = t if good_since[n] is None else good_since[n]
                    if t - good_since[n] >= r.get("restart_ms", 1.0) / 1000:
                        on[n] = True
                        if resets[n]:
                            resets[n][-1][1] = t
                else:
                    good_since[n] = None
        store(k)

    out_regs = []
    for n, r in enumerate(regs):
        col = rec[:, 2 + n]
        k = int(col.argmin())
        fall = r.get("uvlo_falling", 0)
        rr = resets[n]
        res = dict(name=r.get("name", f"REG{n + 1}"), min_vin=float(col[k]), t_min=float(ts[k]), uvlo_falling=fall,
                   uvlo_rising=r.get("uvlo_rising", 0), margin=float(col[k] - fall), reset=bool(rr),
                   recovery_ms=None if not rr or rr[0][1] is None else (rr[-1][1] or ts[-1]) * 1000 - rr[0][0] * 1000,
                   never_recovers=bool(rr) and rr[-1][1] is None,
                   never_starts=bool(not rec[0, 2 + len(regs) + n]))
        if r.get("type") == "ldo":
            vout = r.get("vout", 3.3)
            res["min_vout"] = float(min(vout, max(col.min() - r.get("dropout", 0.3), 0)))
            res["dropout_violation"] = bool(res["min_vout"] < vout - 1e-6)
        out_regs.append(res)

    kmin = int(rec[:, 0].argmin())
    # Keep extrema when thinning the trace for plotting.
    step = max(len(ts) // 2000, 1)
    keep = set(range(0, len(ts), step)) | {kmin, len(ts) - 1, int(rec[:, 1].argmax())}
    keep |= {int(rec[:, 2 + n].argmin()) for n in range(len(regs))}
    keep |= {min(int(np.searchsorted(ts, e - 1e-12)), len(ts) - 1) for e in edges}   # or the plot slopes across a step
    keep = sorted(keep)
    return dict(
        t_ms=(ts[keep] * 1000).tolist(), v_bus=rec[keep, 0].tolist(), i_batt=rec[keep, 1].tolist(),
        v_in={r["name"]: rec[keep, 2 + n].tolist() for n, r in enumerate(out_regs)},
        v_rest=float(rec[0, 0]), v_min=float(rec[kmin, 0]), t_min_ms=float(ts[kmin] * 1000),
        i_peak=float(rec[:, 1].max()), regulators=out_regs, collapsed=collapsed, soc_end=float(soc),
        harness_ohm=float(c["rh"]), r0_ohm=float(c["r0"]),
        pulses=[dict(name=p.get("name", "PYRO"), t_ms=s * 1000, duration_ms=d * 1000) for s, d, p in pulses])
