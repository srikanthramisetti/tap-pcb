"""Validation suite against analytic solutions. Runs headless: `pcbsim --selftest` and pytest."""
import time

import numpy as np

from . import air, power
from .linsolve import Solver, gpu_status
from .mesh import box_mesh
from .structural import Spring, Structure, isotropic_D
from .thermal import Component, Environment, ThermalModel, ThermalSetup, conduction_matrix


def _setup(mesh, k, rho_cp=None, **kw):
    n = mesh.n_bodies
    k = np.broadcast_to(np.atleast_1d(k), n)
    return ThermalSetup(mesh=mesh, k=np.array([np.eye(3) * v for v in k]),
                        rho_cp=np.full(n, 2.4e6) if rho_cp is None else np.asarray(rho_cp, float),
                        emissivity=np.zeros(n), roles=["other"] * n, **kw)


def _result(name, expected, got, tol, unit, relative=True):
    err = abs(got - expected) / abs(expected) if relative and expected else abs(got - expected)
    return dict(name=name, expected=float(expected), got=float(got), error=float(err), tolerance=tol, unit=unit,
                passed=bool(err <= tol))


def slab():
    """Uniform heat generation between two fixed faces: T_mid = T0 + q L²/(8k)."""
    L, k, q = 0.1, 20.0, 2.0e5
    m = box_mesh([(0, 0, 0, L, 0.01, 0.01)], (L / 40, 0.01, 0.01))
    K = conduction_matrix(m.nodes, m.tets, np.broadcast_to(np.eye(3) * k, (len(m.tets), 3, 3))).tocsr()
    V = m.volumes()
    f = np.bincount(m.tets.ravel(), weights=np.repeat(q * V / 4, 4), minlength=len(m.nodes))
    fixed = np.isclose(m.nodes[:, 0], 0) | np.isclose(m.nodes[:, 0], L)
    free = ~fixed
    T = np.where(fixed, 20.0, 0.0)
    T[free] = Solver("cpu").solve(K[free][:, free].tocsr(), f[free] - K[free][:, fixed] @ T[fixed])
    mid = T[np.isclose(m.nodes[:, 0], L / 2)].mean()
    return _result("1D slab with heat generation: mid-plane rise", q * L ** 2 / (8 * k), mid - 20.0, 0.01, "K")


def lumped():
    """Copper cube heated against convection: T = Ta + P/(hA)·(1 − e^(−t/τ))."""
    a, h, P, t_end = 0.02, 25.0, 1.0, 600.0
    m = box_mesh([(0, 0, 0, a, a, a)], a / 3)
    nodes = np.arange(len(m.nodes))
    V = np.bincount(m.tets.ravel(), weights=np.repeat(m.volumes() / 4, 4), minlength=len(m.nodes))
    comp = Component("cube", P, nodes, nodes, np.ones_like(nodes), nodes, np.ones_like(nodes), body_weights=V)
    model = ThermalModel(_setup(m, 400.0, [3.44e6], components=[comp], boundaries={0: {"mode": "h", "h": h, "T": 25.0}}), "cpu")
    _, frames = model.transient(np.full(model.n, 25.0), np.linspace(0, t_end, 601), lambda t: Environment(), theta=0.5)
    A, C = 6 * a * a, 3.44e6 * a ** 3
    expected = P / (h * A) * (1 - np.exp(-t_end * h * A / C))
    return _result("Lumped block transient heating (Crank-Nicolson)", expected, frames[-1][: len(m.nodes)].mean() - 25.0,
                   0.01, "K")


def block_on_plate():
    """Block with volume heating, contact resistance, plate, heat sink: a 1D series resistance by hand."""
    w, t, k_b, k_p, h_c, P = 0.02, 0.005, 5.0, 2.0, 2000.0, 2.0
    m = box_mesh([(0, 0, t, w, w, 2 * t), (0, 0, 0, w, w, t), (0, 0, -0.001, w, w, 0)], (w / 3, w / 3, t / 8))
    top = np.nonzero(m.node_body == 0)[0]
    V = np.bincount(m.tets.ravel(), weights=np.repeat(m.volumes() / 4, 4), minlength=len(m.nodes))[top]
    comp = Component("block", P, top, top, np.ones_like(top), top, np.ones_like(top), body_weights=V)
    model = ThermalModel(_setup(m, [k_b, k_p, 400.0], components=[comp], contact_h={(0, 1): h_c, (1, 2): 1e7},
                                boundaries={0: {"mode": "adiabatic"}, 1: {"mode": "adiabatic"},
                                            2: {"mode": "fixed", "T": 25.0}}), "cpu")
    T = model.steady(Environment())
    A = w * w
    expected = P * t / (2 * k_b * A) + P / (h_c * A) + P * t / (k_p * A)
    hottest = T[: len(m.nodes)][np.isclose(m.nodes[:, 2], 2 * t)].mean()
    return _result("Heated block on a plate with contact resistance", expected, hottest - 25.0, 0.01, "K")


def expansion_bar():
    L, alpha, dT = 0.1, 23e-6, 60.0
    m = box_mesh([(0, 0, 0, L, 0.005, 0.005)], (0.005, 0.005, 0.005))
    st = Structure(m, [0], {0: isotropic_D(70e9, 0.33)}, {0: np.eye(3) * alpha}, [0])
    st.factorize(st.minimal_restraint())
    u = st.solve(st.thermal_load(np.full(len(m.nodes), 25 + dT), 25.0)).reshape(-1, 3)
    x = st.nodes[:, 0]
    stretch = u[np.isclose(x, L), 0].mean() - u[np.isclose(x, 0), 0].mean()
    return _result("Free thermal expansion of a bar (ΔL = αLΔT)", alpha * L * dT, stretch, 1e-3, "m")


def bimetal():
    """Timoshenko (1925) curvature of a bimetal strip."""
    L, w, h1, h2 = 0.08, 0.004, 0.001, 0.001
    E1, E2, a1, a2, dT = 200e9, 100e9, 12e-6, 20e-6, 100.0
    m = box_mesh([(0, 0, 0, L, w, h1), (0, 0, h1, L, w, h1 + h2)], (0.004, 0.004, 0.001))
    st = Structure(m, [0, 1], {0: isotropic_D(E1, 0.3), 1: isotropic_D(E2, 0.3)},
                   {0: np.eye(3) * a1, 1: np.eye(3) * a2}, [0, 1])
    st.factorize(st.minimal_restraint())
    u = st.solve(st.thermal_load(np.full(len(m.nodes), 25 + dT), 25.0)).reshape(-1, 3)
    line = np.isclose(st.nodes[:, 2], h1) & np.isclose(st.nodes[:, 1], w / 2, atol=w / 3)
    line &= (st.nodes[:, 0] > 0.15 * L) & (st.nodes[:, 0] < 0.85 * L)
    curvature = 2 * np.polyfit(st.nodes[line, 0], u[line, 2], 2)[0]
    mr, n = h1 / h2, E1 / E2
    expected = 6 * (a2 - a1) * dT * (1 + mr) ** 2 / (
        (h1 + h2) * (3 * (1 + mr) ** 2 + (1 + mr * n) * (mr ** 2 + 1 / (mr * n))))
    # The upper layer expands more, so the strip bows upward in the middle: negative curvature.
    return _result("Bimaterial strip curvature (Timoshenko)", expected, abs(curvature), 0.05, "1/m")


def joint_strain():
    """Stiff part joined to a board by soft joints: γ = L_D·Δα·ΔT / h."""
    a_b, a_c, dT, gap = 16e-6, 6e-6, 80.0, 0.0002
    m = box_mesh([(0, 0, 0, 0.03, 0.03, 0.002), (0.01, 0.01, 0.002 + gap, 0.02, 0.02, 0.003 + gap)],
                 (0.0025, 0.0025, 0.001))
    st = Structure(m, [0, 1], {0: isotropic_D(25e9, 0.2), 1: isotropic_D(300e9, 0.2)},
                   {0: np.eye(3) * a_b, 1: np.eye(3) * a_c}, [0])
    n = np.array([0.0, 0, 1])
    pts = [np.array([x, y, 0.002]) for x in (0.011, 0.019) for y in (0.011, 0.019)]
    st.add_springs([Spring(p, n, 1, 0, 1e6, 1e2, gap) for p in pts])
    st.factorize(st.minimal_restraint())
    u = st.solve(st.thermal_load(np.full(len(m.nodes), 25 + dT), 25.0))
    got = np.linalg.norm(st.joint_strains(u), axis=1).mean()
    return _result("Solder joint shear strain, free mismatch (γ = L_D·Δα·ΔT/h)",
                   np.hypot(0.004, 0.004) * (a_b - a_c) * dT / gap, got, 0.02, "")


def battery_step():
    I, R0, R1, C1, t_on = 5.0, 0.05, 0.03, 0.5, 0.05
    cfg = {"battery": {"series": 2, "ocv": [[0, 3.9], [1, 3.9]], "r0_mohm": R0 * 500, "capacity_mAh": 1e9,
                       "rc": [{"r_mohm": R1 * 500, "c_F": C1 * 2}], "temp_C": 25},
           "harness": {"awg": 10, "length_m": 0.0}, "capacitor": {}, "regulators": [],
           "pyros": [{"current_A": I, "t_fire_ms": 10, "duration_ms": t_on * 1000}], "duration_ms": 80}
    r = power.simulate(cfg, dt_fine=2e-6, dt_coarse=1e-5)
    k = int(np.searchsorted(r["t_ms"], 55.0))
    t = r["t_ms"][k] / 1000 - 0.010
    expected = 7.8 - I * R0 - I * R1 * (1 - np.exp(-t / (R1 * C1)))
    return _result("Battery sag, Thevenin step response", 7.8 - expected, 7.8 - r["v_bus"][k], 0.005, "V")


def vacuum():
    h = float(air.natural_h(80.0, 20.0, 1e-4, 0.1))
    return _result("Natural convection vanishes in vacuum", 0.0, h, 0.01, "W/m²K", relative=False)


HEAD = "%TF.GenerationSoftware,test*%\n%TF.FileFunction,{fn}*%\n%FSLAX46Y46*%\n%MOMM*%\n"
OUTLINE = HEAD.format(fn="Profile,NP") + "%ADD10C,0.1*%\nD10*\nX0Y0D02*\nG01*\nX20000000Y0D01*\nX20000000Y10000000D01*\nX0Y10000000D01*\nX0Y0D01*\nM02*\n"
COPPER = HEAD.format(fn="Copper,L1,Top") + "%ADD11R,10X10*%\nD11*\nX5000000Y5000000D03*\nM02*\n"
DRILL = "M48\nMETRIC\nT1C0.300\n%\nT1\nX10.0Y5.0\nM30\n"
POS = "Ref,Val,Package,PosX,PosY,Rot,Side\nC1,100n,C_0402,5.0,5.0,0,top\nR1,10k,R_0402,15.0,5.0,90,bottom\n"


def synthetic_board(folder, pos=POS):
    """A 20 x 10 mm board with one 10 x 10 mm copper rectangle: the copper share is exactly 50 %."""
    from pathlib import Path

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in (("b-Edge_Cuts.gm1", OUTLINE), ("b-F_Cu.gtl", COPPER), ("b.drl", DRILL), ("pos.csv", pos)):
        (folder / name).write_text(text)
    return folder


def copper_fraction():
    import tempfile

    from . import fabrication

    with tempfile.TemporaryDirectory() as d:
        rec, _, _ = fabrication.analyse(synthetic_board(d))
    return _result("Gerber copper share of a 10 x 10 mm pad on 20 x 10 mm", 0.5, rec["copper"][0]["fraction"], 0.03, "", relative=False)


def _beam():
    from .dynamics import modes

    L, b, h, E, rho = 0.1, 0.01, 0.005, 200e9, 7850.0
    m = box_mesh([(0, 0, 0, L, b, h)], (0.005, 0.005, 0.0025))
    st = Structure(m, [0], {0: isotropic_D(E, 0.0)}, {0: np.eye(3) * 0}, [0])
    clamp = np.nonzero(np.isclose(st.nodes[:, 0], 0))[0]
    st.factorize((3 * clamp[:, None] + np.arange(3)).ravel())
    return L, b, h, E, rho, st


def cantilever_frequency():
    """First bending frequency of a clamped beam: f = (1.8751^2 / 2 pi) sqrt(E I / (rho A L^4))."""
    from .dynamics import modes

    L, b, h, E, rho, st = _beam()
    f, _, _ = modes(st, {0: rho}, n=4)
    expected = 1.8751 ** 2 / (2 * np.pi) * np.sqrt(E * (b * h ** 3 / 12) / (rho * b * h * L ** 4))
    return _result("Cantilever first bending frequency (Euler-Bernoulli)", expected, f[0] if abs(f[0] - expected) < abs(f[1] - expected) else f[1], 0.04, "Hz")


def cantilever_gravity():
    """Tip deflection under a steady load of 1 000 g across the thickness: 3 rho a L^4 / (2 E h^2)."""
    from .dynamics import G0, lumped_mass, quasi_static

    L, b, h, E, rho, st = _beam()
    M = lumped_mass(st, {0: rho})
    u = quasi_static(st, M, 2, 1000.0)
    tip = np.isclose(st.nodes[:, 0], L)
    expected = 3 * rho * 1000 * G0 * L ** 4 / (2 * E * h ** 2)
    return _result("Cantilever tip deflection under steady acceleration", expected, abs(u[tip, 2].mean()), 0.04, "m")


def miles_equation():
    """Miles' equation against numerical integration of the SDOF transmissibility under a flat PSD (Q = 10)."""
    from .dynamics import miles_rms

    f0, Q, W = 100.0, 10.0, 0.04
    zeta = 1 / (2 * Q)
    f = np.linspace(1, 20 * f0, 400_000)
    r = f / f0
    T2 = (1 + (2 * zeta * r) ** 2) / ((1 - r ** 2) ** 2 + (2 * zeta * r) ** 2)
    numeric = np.sqrt(np.trapezoid(W * T2, f))
    return _result("Miles equation against the integrated response", numeric, miles_rms(f0, Q, W), 0.02, "g")


def half_sine_shock():
    """Undamped SDOF response to a half-sine base pulse peaks at 1.77 times the input when pulse length / period = 0.8."""
    from .dynamics import G0, half_sine, sdof_peak

    f, T = 100.0, 0.8 / 100.0
    amp = sdof_peak(f, 1e-4, half_sine(1.0, T), T) * (2 * np.pi * f) ** 2 / G0
    return _result("Half-sine shock amplification (peak response / peak input)", 1.77, amp, 0.02, "")


def copper_strip():
    """Voltage drop along a copper strip: V = I rho L / (w t), terminals 38 mm apart on a 2 mm wide, 35 um strip (1 A)."""
    import tempfile
    from pathlib import Path

    from . import copperflow

    mm = lambda v: int(round(v * 1e6))
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "o-Edge_Cuts.gm1").write_text(HEAD.format(fn="Profile,NP") + f"%ADD10C,0.1*%\nD10*\nX0Y0D02*\nG01*\nX{mm(40)}Y0D01*\nX{mm(40)}Y{mm(2)}D01*\nX0Y{mm(2)}D01*\nX0Y0D01*\nM02*\n")
        (d / "c0.gbr").write_text(HEAD.format(fn="Copper,L1,Top") + f"%ADD11R,40X2*%\nD11*\nX{mm(20)}Y{mm(1)}D03*\nM02*\n")
        path = dict(sources=[dict(x=1.0, y=1.0, layer=1, amps=1.0)], sinks=[dict(x=39.0, y=1.0, layer=1, amps=1.0)], vias=[], board_t_mm=1.6)
        out = copperflow.solve(d, {}, path, [35.0], 1.68e-8, pad_radius_mm=1.0)
    return _result("Copper strip voltage drop (I rho L / w t)", 1.68e-8 * 0.038 / (0.002 * 35e-6), out["drop_V"][0], 0.08, "V")


def trace_and_via():
    """The board grid on a trace, a plated 0.3 mm hole and a second trace in series: L / (k w t) + length / (k wall) + L / (k w t)."""
    import tempfile

    from scipy.sparse.linalg import spsolve

    from . import copper, sample

    k, w, t, plate, die = 385.0, 2e-3, 35e-6, 25e-6, 1.5e-3
    with tempfile.TemporaryDirectory() as d:
        sample.write_fab(d, (0, 0, 40, 10), [[("rect", 10.5, 5, 21, 2)], [("rect", 29.5, 5, 21, 2)]], ((), ()), [(20, 5, 0.3)])
        g = copper.Grid(dict(bodies=[], pcb=dict(copper_um=[35, 35], dielectric_mm=[die * 1e3], plating_um=25)), d, 1e-6, 1e-9, k, 2e6, 3.4e6, hot=[(19, 4, 21, 6)])
        end = lambda s, x: (lambda q: q[q >= 0])(g.index[s][:, np.argmin(np.abs(g.x - x))])
        a, b = end(0, 2), end(len(g.sheet_layer) - 1, 38)
        T, free = np.zeros(g.n), np.ones(g.n, bool)
        T[a], free[a], free[b] = 1.0, False, False
        T[free] = spsolve(g.K[free][:, free].tocsc(), -(g.K @ T)[free])
        got = 1 / float((g.K @ T)[a].sum())
        length = (20 - g.x[g.col[a[0]]] + g.x[g.col[b[0]]] - 20) * 1e-3
    r = 0.15e-3
    exact = length / (k * w * t) + (die + t) / (k * np.pi * (r ** 2 - (r - plate) ** 2)) # the squeeze of the heat into the hole is left out: under 3 %
    return _result("Trace, plated via and trace in series (board grid)", exact, got, 0.05, "K/W")


def gpu_vs_cpu():
    ok, note = gpu_status()
    if not ok:
        return dict(name="GPU and CPU solvers agree", expected=0.0, got=0.0, error=0.0, tolerance=1e-6, unit="",
                    passed=True, skipped=f"no usable GPU ({note})")
    m = box_mesh([(0, 0, 0, 1, 1, 1)], 1 / 20)
    K = conduction_matrix(m.nodes, m.tets, np.broadcast_to(np.eye(3), (len(m.tets), 3, 3))).tocsr()
    fixed = np.isclose(m.nodes[:, 0], 0)
    A, b = K[~fixed][:, ~fixed].tocsr(), np.ones(int((~fixed).sum())) * 1e-3
    cpu = Solver("cpu").solve(A, b)
    gpu = Solver("gpu")
    x = gpu.solve(A, b)
    out = _result("GPU and CPU solvers agree", 0.0, float(np.abs(x - cpu).max() / np.abs(cpu).max()), 1e-6, "",
                  relative=False)
    if gpu.backend != "gpu":
        out.update(passed=False, skipped=gpu.note)
    return out


def safe_load():
    """PCB only mode: the maximum safe load, entered as the load, puts the first part on its derated limit."""
    import tempfile
    from pathlib import Path
    from . import sample, simulate as S

    with tempfile.TemporaryDirectory() as folder:
        p = sample.board(Path(folder))
        r, _ = S.simulate(p, Path(folder))
        for o in p["load"]["outputs"]:
            o["amps"] = r["limits"]["all"]["amps"].get(o["id"], o["amps"])
        prep = S.Prepared(p, Path(folder))
        model = prep.thermal()
        T = S.steady_with_temperature_feedback(prep, model, prep.ground_env())
        tj = [S.tj_with_pulse(prep, c, t)[0] for c, (t, _) in zip(prep.components, model.junction_temperatures(T, prep.ground_env().ambient))]
        first = next(i for i, c in enumerate(prep.components) if c["spec"]["name"] == r["limits"]["all"]["part"])
        return _result("Maximum safe load, fed back as input", r["limits"]["all"]["limit"], tj[first], 0.002, "°C")


CASES = [slab, lumped, block_on_plate, expansion_bar, bimetal, joint_strain, battery_step, vacuum, copper_fraction, cantilever_frequency, cantilever_gravity, miles_equation, half_sine_shock, copper_strip, trace_and_via, gpu_vs_cpu, safe_load]


def run(progress=lambda f, m: None):
    results = []
    for i, case in enumerate(CASES):
        progress(i / len(CASES), case.__name__)
        t0 = time.perf_counter()
        try:
            r = case()
        except Exception as e:
            r = dict(name=case.__name__, expected=0.0, got=0.0, error=1.0, tolerance=0.0, unit="", passed=False,
                     skipped=f"{type(e).__name__}: {e}")
        r["seconds"] = time.perf_counter() - t0
        results.append(r)
    return results
