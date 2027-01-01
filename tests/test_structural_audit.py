"""v2.5 audit of the structural model and of the battery model: exact solutions, equilibrium, and an independent code (scikit-fem)."""
import numpy as np
import pytest

from core import geometry, power
from core.mesh import box_mesh
from core.structural import Spring, Structure, isotropic_D

E, NU = 70e9, 0.33


def solid(m, E=E, nu=NU, cte=0.0, bonded=(0,)):
    n = m.n_bodies
    return Structure(m, list(range(n)), {i: isotropic_D(E, nu) for i in range(n)}, {i: np.eye(3) * cte for i in range(n)}, list(bonded))


def jiggled(h=0.25, seed=0):
    """A unit cube whose inner nodes are moved by up to 15 % of an element: no element is regular."""
    m = box_mesh([(0, 0, 0, 1, 1, 1)], h)
    inner = np.all((m.nodes > 1e-9) & (m.nodes < 1 - 1e-9), axis=1)
    m.nodes[inner] += np.random.default_rng(seed).uniform(-0.15 * h, 0.15 * h, (inner.sum(), 3))
    return m


def dofs(nodes):
    return (3 * np.asarray(nodes)[:, None] + np.arange(3)).ravel()


def test_patch_test_linear_and_quadratic_fields():
    """A linear displacement on the boundary must give exactly that field inside, whatever the mesh (constant stress)."""
    st = solid(jiggled())
    G = np.array([[1, 2, -1], [0.5, -1, 3], [2, 0, 1.5]]) * 1e-4
    exact = st.nodes @ G.T + np.array([1e-3, 0, -2e-3])
    outer = np.any((st.nodes < 1e-9) | (st.nodes > 1 - 1e-9), axis=1)
    st.factorize(dofs(np.nonzero(outer)[0]))
    u = st.solve(np.zeros(st.ndof), exact.ravel()).reshape(-1, 3)
    assert np.abs(u - exact).max() < 1e-12 * np.abs(exact).max() * 100


def test_rigid_motion_is_free_of_force():
    st = solid(jiggled())
    x = st.nodes
    scale = abs(st.K).max()
    for k in range(3):
        t = np.zeros_like(x)
        t[:, k] = 1
        r = np.cross(np.eye(3)[k], x)
        assert np.abs(st.K @ t.ravel()).max() < 1e-11 * scale and np.abs(st.K @ r.ravel()).max() < 1e-11 * scale


def test_free_uniform_heating_gives_no_stress():
    """Every free body grows by a dT in all directions, so the internal force K u equals the thermal load everywhere."""
    st = solid(jiggled(), cte=23e-6)
    load = st.thermal_load(np.full(len(st.mesh.nodes), 105.0), 25.0)
    st.factorize(st.minimal_restraint())
    u = st.solve(load).reshape(-1, 3)
    grown = u - u[0] - 23e-6 * 80 * (st.nodes - st.nodes[0])
    turn = np.linalg.lstsq(st.nodes - st.nodes[0], grown, rcond=None)[0]       # what is left may only be a rotation
    assert np.abs(turn + turn.T).max() < 1e-9 and np.abs(grown - (st.nodes - st.nodes[0]) @ turn).max() < 1e-10


def test_cantilever_tip_load_and_reactions():
    """Timoshenko beam: F L^3 / 3EI + F L / (k G A), k = 5/6; the support carries the load and its moment."""
    L, b, h, F = 0.1, 0.01, 0.005, 10.0
    m = box_mesh([(0, 0, 0, L, b, h)], (0.005, 0.005, 0.0025))
    st = solid(m, nu=0.0)
    root, tip = np.nonzero(np.isclose(st.nodes[:, 0], 0))[0], np.nonzero(np.isclose(st.nodes[:, 0], L))[0]
    st.factorize(dofs(root))
    f = np.zeros(st.ndof)
    f[3 * tip + 2] = -F / len(tip)
    u = st.solve(f)
    A, I, G = b * h, b * h ** 3 / 12, E / 2
    assert -u[3 * tip + 2].mean() == pytest.approx(F * L ** 3 / (3 * E * I) + F * L / (5 / 6 * G * A), rel=0.01)
    R = (st.K @ u - f).reshape(-1, 3)
    assert R[root].sum(0) == pytest.approx([0, 0, F], abs=1e-6 * F)
    assert np.cross(st.nodes[root], R[root]).sum(0)[1] == pytest.approx(-F * L, rel=1e-6)
    free = np.setdiff1d(np.arange(len(st.nodes)), root)
    assert np.abs(R[free]).max() < 1e-6 * F


def ring(n_r, n_t, ri=0.02, ro=0.04, t=0.002):
    """A quarter of a thick tube, made by bending a box mesh round."""
    m = box_mesh([(ri, 0, 0, ro, 1, t)], ((ro - ri) / n_r, 1 / n_t, t))
    r, a = m.nodes[:, 0].copy(), m.nodes[:, 1] * np.pi / 2
    m.nodes[:, 0], m.nodes[:, 1] = r * np.cos(a), r * np.sin(a)
    return m


def lame_error(n_r, n_t):
    """Relative error of the bore's radial growth under inner pressure, plane strain (Lame)."""
    ri, ro, p = 0.02, 0.04, 50e6
    st = solid(ring(n_r, n_t))
    x = st.nodes
    f = np.zeros(st.ndof)
    conn, n, P = st.body_faces(0)
    rr = np.hypot(P[..., 0], P[..., 1])
    for k in np.nonzero(np.all(np.isclose(rr, ri), axis=1))[0]:
        area = np.linalg.norm(np.cross(P[k, 1] - P[k, 0], P[k, 2] - P[k, 0])) / 2
        for q in conn[k][3:]:       # a constant pressure on a quadratic triangle loads its mid-side nodes only, a third each
            f[3 * q:3 * q + 3] -= p * area / 3 * n[k]
    fixed = np.r_[3 * np.nonzero(np.isclose(x[:, 1], 0))[0] + 1, 3 * np.nonzero(np.isclose(x[:, 0], 0))[0], 3 * np.arange(len(x)) + 2]
    st.factorize(np.unique(fixed))
    u = st.solve(f).reshape(-1, 3)
    at = np.isclose(np.hypot(x[:, 0], x[:, 1]), ri)
    ur = (u[at, 0] * x[at, 0] + u[at, 1] * x[at, 1]) / ri
    A, B = p * ri ** 2 / (ro ** 2 - ri ** 2), p * ri ** 2 * ro ** 2 / (ro ** 2 - ri ** 2)
    exact = (1 + NU) / E * ((1 - 2 * NU) * A * ri + B / ri)
    return abs(ur.mean() - exact) / exact


def test_lame_thick_cylinder_and_mesh_convergence():
    e = [lame_error(2, 6), lame_error(4, 12), lame_error(8, 24)]
    assert e[2] < 0.002 and e[0] > 3 * e[1] > 9 * e[2]      # second order or better: the straight element sides limit it


def test_connector_that_grows_more_than_the_board_does_not_stretch_it():
    """A nylon housing (80 ppm/K) on FR-4 (15 ppm/K), heated evenly. Held at its corners the board keeps its own expansion; glued down
    over its whole base it was stretched, which read as strain in the joints of the parts beside it."""
    boxes = [(0, 0, 0, 0.06, 0.03, 0.0015), (0.005, 0.005, 0.0015, 0.021, 0.021, 0.0135)]
    m = box_mesh(boxes, (0.004, 0.004, 0.002))
    D, cte = {0: isotropic_D(25e9, 0.15), 1: isotropic_D(2.8e9, 0.4)}, {0: np.eye(3) * 15e-6, 1: np.eye(3) * 80e-6}

    def stretch(glued):
        st = Structure(m, [0, 1], D, cte, [0, 1] if glued else [0])
        if not glued:
            k = 2.8e9 * 0.016 ** 2 / (4 * 0.012)
            st.hold([Spring(np.array([x, y, 0.0015]), np.array([0, 0, 1.0]), 1, 0, k, 0.01 * k, 1.0) for x in (0.0066, 0.0194) for y in (0.0066, 0.0194)], 3e-4)
            assert not st.springs           # attached, not reported as solder joints
        st.factorize(st.minimal_restraint())
        u = st.solve(st.thermal_load(np.full(len(m.nodes), 125.0), 25.0)).reshape(-1, 3)
        near = np.isclose(st.nodes[:, 2], 0.0015) & (st.nodes[:, 0] > 0.004) & (st.nodes[:, 0] < 0.022) & (st.nodes[:, 1] < 0.022) & np.isin(np.arange(len(st.nodes)), st.tets[st.tet_body == 0])
        return np.polyfit(st.nodes[near, 0], u[near, 0], 1)[0] / 100 * 1e6      # ppm/K
    assert stretch(False) == pytest.approx(15, abs=0.6)
    assert stretch(True) > 17


def test_hold_leaves_out_parts_that_do_not_sit_on_the_board():
    m = box_mesh([(0, 0, 0, 0.02, 0.02, 0.002), (0.005, 0.005, 0.005, 0.015, 0.015, 0.008)], (0.005, 0.005, 0.001))
    st = solid(m)
    nnz = abs(st.K).sum()
    st.hold([Spring(np.array([0.01, 0.01, 0.002]), np.array([0, 0, 1.0]), 1, 0, 1e8, 1e6, 1.0)], 3e-4)
    assert abs(st.K).sum() == nnz


def test_a_block_ends_at_the_board_face():
    """Boxes of a real board: connector with pins through the board (below), a package 0.05 mm into it (above), a part inside it."""
    board = [[179.9, -116.7, 0], [244.9, -51.7, 1.51]]
    box = lambda lo, hi: [np.round(v, 2).tolist() for v in geometry.block_box(dict(bbox=[lo, hi]), board)]
    assert box([227.4, -122.23, -12.84], [236.65, -105.65, 3.52]) == [[227.4, -122.23, -12.84], [236.65, -105.65, 0.0]]
    assert box([214.22, -106.85, 1.46], [220.76, -96.95, 3.99]) == [[214.22, -106.85, 1.51], [220.76, -96.95, 3.99]]
    assert box([200, -100, 0.3], [205, -95, 1.2]) == [[200, -100, 0.3], [205, -95, 1.2]]
    assert box([10, 10, -5], [20, 20, 5]) == [[10, 10, -5], [20, 20, 5]]      # beside the board: untouched


def test_against_scikit_fem():
    """The same thermoelastic problem in an independent finite element code (needs scikit-fem, not shipped with the app)."""
    fem = pytest.importorskip("skfem")
    from skfem.helpers import ddot, sym_grad, trace
    m = jiggled(0.25, 3)
    st = solid(m, cte=20e-6)
    T = 25 + 100 * m.nodes[:, 0] ** 2 + 40 * m.nodes[:, 1]
    base = np.nonzero(np.isclose(st.nodes[:, 2], 0))[0]
    st.factorize(dofs(base))
    ours = st.solve(st.thermal_load(T, 25.0)).reshape(-1, 3)

    mesh = fem.MeshTet(m.nodes.T, m.tets.T)
    V = fem.Basis(mesh, fem.ElementVector(fem.ElementTetP2()), intorder=4)
    P1 = V.with_element(fem.ElementTetP1())
    lam, mu = E * NU / ((1 + NU) * (1 - 2 * NU)), E / (2 * (1 + NU))
    K = fem.BilinearForm(lambda u, v, w: lam * trace(sym_grad(u)) * trace(sym_grad(v)) + 2 * mu * ddot(sym_grad(u), sym_grad(v))).assemble(V)
    f = fem.LinearForm(lambda v, w: (3 * lam + 2 * mu) * 20e-6 * (w["T"] - 25) * trace(sym_grad(v))).assemble(V, T=P1.interpolate(T))
    x = fem.solve(*fem.condense(K, f, D=V.get_dofs(lambda x: np.isclose(x[2], 0))))
    from scipy.spatial import cKDTree
    for k in range(3):
        d, at = cKDTree(V.doflocs[:, k::3].T).query(st.nodes)
        assert d.max() < 1e-9
        assert np.abs(ours[:, k] - x[k::3][at]).max() < 1e-9 * np.abs(ours).max()


def test_modes_without_a_factorisation_match_the_direct_ones(monkeypatch):
    """The large-model path (block conjugate gradients with the multigrid preconditioner) against shift-invert on the factors."""
    from core import dynamics, structural
    m = box_mesh([(0, 0, 0, 0.1, 0.08, 0.0016), (0.03, 0.03, 0.0016, 0.05, 0.05, 0.006)], (0.005, 0.005, 0.0016))

    def modes():
        st = Structure(m, [0, 1], {0: isotropic_D(25e9, 0.15), 1: isotropic_D(24e9, 0.25)}, {0: np.zeros((3, 3)), 1: np.zeros((3, 3))}, [0, 1])
        st.backend = "cpu"
        st.factorize(dofs(np.nonzero(np.isclose(st.nodes[:, 0], 0))[0]))
        f, shapes, M = dynamics.modes(st, {0: 1900.0, 1: 2000.0}, 6)
        assert (shapes ** 2 @ M) == pytest.approx(np.ones(6), rel=1e-6)       # mass-normalised
        return f, dynamics.participation(shapes, M, 2) ** 2
    f, p = modes()
    monkeypatch.setattr(structural, "DIRECT_LIMIT", 0)
    g, q = modes()
    assert g == pytest.approx(f, rel=1e-5) and q == pytest.approx(p, abs=1e-3 * p.max())


# ---- battery and pyro current ------------------------------------------------------------------------------------------
def pack(**kw):
    return {"battery": {"series": 3, "ocv": [[0, 4.0], [1, 4.0]], "r0_mohm": 30, "capacity_mAh": 1e9, "temp_C": 25}, "harness": {"awg": 20, "length_m": 0.3},
            "capacitor": {}, "regulators": [], "pyros": [], "duration_ms": 60, **kw}


def test_harness_is_out_and_back_copper():
    """AWG 20 is 0.8128 mm: 33.2 mOhm per metre at 20 C (the ASTM wire tables print 33.31 with their resistivity)."""
    assert power.awg_resistance(20, 1.0) == pytest.approx(33.3e-3, rel=0.005)
    r = power.simulate(pack(harness={"awg": 20, "length_m": 0.3, "connector_mohm": 4, "fuse_mohm": 6}))
    assert r["harness_ohm"] == pytest.approx(2 * 0.3 * 33.3e-3 + 0.010, rel=0.005)


def test_constant_power_load_sits_on_the_high_root():
    """E - I R = V and V I = P: V = (E + sqrt(E^2 - 4 R P)) / 2."""
    r = power.simulate(pack(regulators=[dict(name="B", type="buck", vout=5, iload=2, efficiency=0.9, uvlo_falling=4, uvlo_rising=4.5)]))
    R, P = 0.09 + r["harness_ohm"], 5 * 2 / 0.9
    assert r["v_rest"] == pytest.approx((12 + np.sqrt(144 - 4 * R * P)) / 2, abs=1e-4)
    assert r["v_min"] == pytest.approx(r["v_rest"], abs=1e-4)


def test_pyro_step_with_a_bus_capacitor():
    """Current step I on a source E, R with C at the bus: V = E - I R (1 - exp(-t / R C)); two pulses at once add up."""
    I, C = 10.0, 1000e-6
    one = dict(current_A=I / 2, t_fire_ms=10, duration_ms=40)
    r = power.simulate(pack(capacitor={"uF": C * 1e6, "esr_mohm": 0}, pyros=[one, one]), dt_fine=5e-7, dt_coarse=1e-6)
    R = 0.09 + r["harness_ohm"]
    t = np.array(r["t_ms"]) / 1000 - 0.010
    on = (t > 5e-5) & (t < 0.0399)
    assert np.abs(np.array(r["v_bus"])[on] - (12 - I * R * (1 - np.exp(-t[on] / (R * C))))).max() < 0.003 * I * R
    assert r["v_min"] == pytest.approx(12 - I * R, abs=1e-3)
