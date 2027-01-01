"""v2.5 physics audit: each test checks one model against an analytic result or a value printed in a source named in docs/PHYSICS_AUDIT.md."""
import numpy as np
import pytest

from core import air, simulate as S, thermal
from core.mesh import box_mesh
from core.thermal import Component, Environment, ThermalModel, ThermalSetup, contact_conductance

SB = air.SIGMA


def plates(gap, eps, T0, T1, h=0.01, hit=True, pressure=101325.0):
    """Two square plates facing each other across `gap`, the outer faces held at T0 and T1. Returns (model, T, watts from 0 to 1)."""
    side, t = 0.1, 0.002
    m = box_mesh([(0, 0, 0, side, side, t), (0, 0, t + gap, side, side, 2 * t + gap)], (h, h, 0.001))
    c = m.nodes[m.surf].mean(1)
    inner0 = (m.surf_body == 0) & np.isclose(c[:, 2], t)
    inner1 = (m.surf_body == 1) & np.isclose(c[:, 2], t + gap)
    twin = np.full(len(c), -1)
    a, b = np.nonzero(inner0)[0], np.nonzero(inner1)[0]
    for f in a:
        twin[f] = b[np.argmin(np.linalg.norm(c[b, :2] - c[f, :2], axis=1))]
    for f in b:
        twin[f] = a[np.argmin(np.linalg.norm(c[a, :2] - c[f, :2], axis=1))]
    held = lambda body, z: (m.surf_body == body) & np.isclose(c[:, 2], z)
    s = ThermalSetup(mesh=m, k=np.array([np.eye(3) * 400.0] * 2), rho_cp=np.full(2, 3e6), emissivity=np.full(2, eps), roles=["other"] * 2,
                     internal=inner0 | inner1, gap=np.where(inner0 | inner1, gap, 1.0), hit=twin if hit else None,
                     boundaries={"a": dict(mode="fixed", faces=held(0, 0.0), T=T0), "b": dict(mode="fixed", faces=held(1, 2 * t + gap), T=T1),
                                 "e": dict(mode="flux", faces=~(inner0 | inner1 | held(0, 0.0) | held(1, 2 * t + gap)), q=0.0)},
                     seal_pressure=pressure)
    model = ThermalModel(s, "cpu")
    T = model.steady(Environment(ambient=25.0))
    led = {}
    model.boundary(T, Environment(ambient=25.0), led)
    lo = m.node_body == 0
    G = np.zeros(model.n)
    G[:len(lo)] = lo
    A = model.K + model.fixed + model.boundary(T, Environment(ambient=25.0))[0]
    return model, T, float(G @ (A @ T))


def test_narrow_air_layer_conducts_and_radiates_between_the_two_faces():
    gap, eps, a, b = 3e-3, 0.8, 100.0, 40.0
    _, _, q = plates(gap, eps, a, b)
    Ta, Tb = a + 273.15, b + 273.15
    k = float(air.k_effective(*[air.properties(70.0)[i] for i in (0, 3)], 101325 * (70 + 273.15) / 298.15, gap))
    expected = 0.01 * (k * (a - b) / gap + SB * (Ta ** 4 - Tb ** 4) / (2 / eps - 1))
    assert q == pytest.approx(expected, rel=0.01)


def test_radiation_across_a_wide_cavity_is_fourth_power():
    """In vacuum, 20 mm apart, 300 K difference: the old mean-temperature form was wrong here."""
    eps, a, b = 0.8, 350.0, 50.0
    _, _, q = plates(0.02, eps, a, b, pressure=1e-6)
    assert q == pytest.approx(0.01 * SB * ((a + 273.15) ** 4 - (b + 273.15) ** 4) / (2 / eps - 1), rel=0.01)


def test_heat_out_equals_heat_in_itemised():
    m = box_mesh([(0, 0, 0, 0.05, 0.05, 0.005)], 0.005)
    nodes = np.arange(len(m.nodes))
    comp = Component(name="q", power=3.0, body_nodes=nodes, board_nodes=np.array([], int), board_weights=np.array([]),
                     top_nodes=np.array([], int), top_weights=np.array([]))
    s = ThermalSetup(mesh=m, k=np.array([np.eye(3) * 200.0]), rho_cp=np.array([2.4e6]), emissivity=np.array([0.85]), roles=["other"],
                     components=[comp])
    model = ThermalModel(s, "cpu")
    T = model.steady(Environment(ambient=25.0))
    b = model.balance
    assert b["dissipated_W"] == pytest.approx(3.0) and b["net_out_W"] == pytest.approx(3.0, rel=1e-3) and b["error"] < 1e-3
    A = 2 * 0.05 ** 2 + 4 * 0.05 * 0.005
    Ts = T[nodes].mean()
    assert b["out_W"]["radiation to outside"] == pytest.approx(A * 0.85 * SB * ((Ts + 273.15) ** 4 - 298.15 ** 4), rel=5e-3)
    assert b["out_W"]["convection to outside air"] == pytest.approx(A * float(air.natural_h(Ts, 25.0, 101325.0, 0.05)) * (Ts - 25), rel=5e-3)


def plate(up, roles=("other",), watts=3.0):
    m = box_mesh([(0, 0, 0, 0.1, 0.06, 0.002)], (0.01, 0.01, 0.001))
    n = np.arange(len(m.nodes))
    none = dict(board_nodes=np.array([], int), board_weights=np.array([]), top_nodes=np.array([], int), top_weights=np.array([]))
    s = ThermalSetup(mesh=m, k=np.array([np.eye(3) * 400.0]), rho_cp=np.array([2.4e6]), emissivity=np.array([1e-9]), roles=list(roles), up=up,
                     components=[Component(name="q", power=watts, body_nodes=n, **none)])
    model = ThermalModel(s, "cpu")
    return model, model.steady(Environment(ambient=25.0))[n].mean()


def test_level_plate_formulas_against_the_textbook():
    """Lienhard, A Heat Transfer Textbook 6th ed., eqs. 8.35, 8.37 and 8.38, worked by hand for a 100 x 60 mm plate at 65 C in 25 C air."""
    k, mu, Pr, T = (float(v) for v in air.properties(45.0))
    a = air.data("air")
    rho = 101325 / (a["R"] * T)
    ra = lambda L: air.G0 / T * 40 * L ** 3 * rho ** 2 * a["cp"] / (mu * k)
    Ls = 0.1 * 0.06 / (2 * 0.16)
    lam = 0.560 * ra(Ls) ** 0.25 / (1 + (0.492 / Pr) ** (9 / 16)) ** (4 / 9)
    assert 1 < ra(Ls) < 1e7 and lam < 10
    up = 1.4 / np.log(1 + 1.4 / lam) * k / Ls
    down = 0.58 * ra(0.06) ** 0.2 * k / 0.06
    assert float(air.natural_h_level(65.0, 25.0, 101325.0, Ls, 0.06, 1)) == pytest.approx(up, rel=2e-3)
    assert float(air.natural_h_level(65.0, 25.0, 101325.0, Ls, 0.06, -1)) == pytest.approx(down, rel=2e-3)
    # a cold plate swaps its sides
    assert float(air.natural_h_level(5.0, 25.0, 101325.0, Ls, 0.06, -1)) > float(air.natural_h_level(5.0, 25.0, 101325.0, Ls, 0.06, 1))
    Ts = plate(np.array([0, 0, 1.0]))[1]
    lost = lambda t: 0.006 * (t - 25) * float(air.natural_h_level(t, 25.0, 101325.0, Ls, 0.06, 1) + air.natural_h_level(t, 25.0, 101325.0, Ls, 0.06, -1)) \
        + 2 * 0.16 * 0.002 * (t - 25) * float(air.natural_h(t, 25.0, 101325.0, 0.1))
    assert lost(Ts) == pytest.approx(3.0, rel=0.01)


def test_a_board_that_stands_up_keeps_the_vertical_formula():
    assert plate(np.array([1.0, 0, 0]), roles=("pcb",))[1] == pytest.approx(plate(None, roles=("pcb",))[1], abs=1e-6)


def test_standard_atmosphere_is_geometric_altitude():
    """Table 4 of the US Standard Atmosphere 1976 at the layer bases, given there in geopotential height."""
    z = lambda h: air.R0 * h / (air.R0 - h)
    for h, T, p in ((11000, 216.65, 22632.06), (20000, 216.65, 5474.889), (32000, 228.65, 868.0187), (47000, 270.65, 110.9063), (71000, 214.65, 3.95642)):
        t, got = air.isa(z(h))
        assert t + 273.15 == pytest.approx(T, abs=0.01) and got == pytest.approx(p, rel=1e-3)
    assert air.isa(30000)[1] == pytest.approx(1197.0, rel=2e-3)          # geometric 30 km; geopotential would give 1172


def test_air_properties_and_vertical_plate():
    """A Heat Transfer Textbook, Table A.6 at 300 K, and eqn (8.13b) written out for a 0.1 m plate at 80 °C in 20 °C air."""
    k, mu, Pr, T = air.properties(26.85)
    assert (k, mu, Pr) == (pytest.approx(0.0264), pytest.approx(1.854e-5), pytest.approx(0.707))
    # film 323.15 K: nu = mu/rho, alpha = nu/Pr
    k, mu, Pr, T = (float(x) for x in air.properties(50.0))
    rho = 101325 / (287.053 * T)
    nu, al = mu / rho, k / (rho * 1007)
    Ra = 9.80665 / T * 60 * 0.1 ** 3 / (nu * al)
    Nu = (0.825 + 0.387 * Ra ** (1 / 6) / (1 + (0.492 / Pr) ** (9 / 16)) ** (8 / 27)) ** 2
    assert 3e6 < Ra < 6e6 and float(air.natural_h(80, 20, 101325, 0.1)) == pytest.approx(Nu * k / 0.1, rel=2e-3)
    laminar = 0.68 + 0.670 * Ra ** 0.25 / (1 + (0.492 / Pr) ** (9 / 16)) ** (4 / 9)      # (8.13a), "more accurate for laminar"
    assert Nu == pytest.approx(laminar, rel=0.12)


def test_contact_conductance_written_out():
    h = contact_conductance(1e6, 150.0, 150.0, 1.6, 1.6, 1e9)
    s = np.hypot(1.6, 1.6)
    assert h == pytest.approx(1.25 * 150 * 2 ** 0.5 * 0.076 * 1.6 ** 0.52 / (s * 1e-6) * 1e-3 ** 0.95)
    assert contact_conductance(1e9, 150.0, 150.0, 1.6, 1.6, 1e9) == contact_conductance(2.3e7, 150.0, 150.0, 1.6, 1.6, 1e9)


@pytest.fixture(scope="module")
def bay(tmp_path_factory):
    pytest.importorskip("OCP")
    from core import sample

    d = tmp_path_factory.mktemp("bay")
    p = sample.project(d)
    prep = S.Prepared(p, d)
    model = prep.thermal()
    return prep, model, S.steady_with_temperature_feedback(prep, model, prep.ground_env())


def test_board_in_a_sealed_tube_balances_overall_and_part_by_part(bay):
    prep, model, T = bay
    b = model.balance
    assert b["error"] < 0.01 and b["net_out_W"] == pytest.approx(sum(c["thermal"].power for c in prep.components), rel=0.01)
    net = {}
    for f in S.heat_flows(prep, model, T, prep.ground_env()):
        net[f["from_"]] = net.get(f["from_"], 0) + f["watts"]
        net[f["to"]] = net.get(f["to"], 0) - f["watts"]
    for c in prep.components:       # what a junction or a body makes is what leaves it
        name, watts = c["thermal"].name, c["thermal"].power
        got = net.get(f"{name} junction", 0) + net.get(prep.bodies[c["body"]]["name"], 0)
        assert got == pytest.approx(watts, abs=0.01 * max(watts, 0.1) + 0.01), name


def test_mosfet_power_is_at_its_own_junction_temperature(bay):
    prep, model, T = bay
    tj = model.junction_temperatures(T, prep.ground_env().ambient)
    q = next(i for i, c in enumerate(prep.components) if c["spec"]["type"] == "mosfet")
    assert prep.components[q]["thermal"].power == pytest.approx(S.comps.power(prep.components[q]["spec"], tj[q][0])[0], rel=1e-3)


def test_a_part_drawn_a_solder_gap_above_the_board_is_soldered(bay):
    """Two bodies 0.06 mm apart: without pads in the files the link carries PACKAGE_CONTACT_H times the shared area, with pads solder k/h."""
    m = box_mesh([(0, 0, 0, 0.03, 0.03, 0.0016), (0.01, 0.01, 0.00166, 0.02, 0.02, 0.0036)], (0.005, 0.005, 0.0008))
    c, n = m.nodes[m.surf].mean(1), m.surf_area_normal()[1]
    from types import SimpleNamespace

    from core.geometry import ray_classify

    internal, gap, hit = ray_classify(m)
    top = np.nonzero((m.node_body == 0) & np.isclose(m.nodes[:, 2], 0.0016))[0]
    p = SimpleNamespace(mesh=m, tmesh=m, cad=m.nodes * 1e3, tcad=m.nodes * 1e3, pcb=0, bodies=[dict(name="PCB"), dict(name="Q1")], components=[],
                        board_box=np.array([[0, 0, 0], [30, 30, 1.6]]), na=2, ua=0, va=1, settings=dict(solder="SAC305"))
    for pads, value in ((False, S.PACKAGE_CONTACT_H), (True, data("solders")["solders"]["SAC305"]["k"] / (solder.PACKAGE_DEFAULTS["leadless"]["standoff_h"] * 1e-3))):
        p._pads = lambda spec, lo, hi, side: (top, np.full(len(top), 1e-4 / len(top)), pads)
        links = []
        assert S.Prepared._solder(p, {}, ["pcb", "component"], set(), links, 1.0) == (["Q1"], [] if pads else ["Q1"])
        assert links[0][2].sum() == pytest.approx(value * 1e-4, rel=1e-6) and (m.node_body[links[0][1]] == 1).all()
    under = (m.surf_body == 1) & (n[:, 2] < -0.9)
    assert np.allclose(gap[under], 6e-5, atol=1e-6) and (m.surf_body[hit[under]] == 0).all() and c[hit[under]][:, 2] == pytest.approx(0.0016)


# ---- solder fatigue ---------------------------------------------------------------------------------------------------
from core import data, pyro, rules, solder  # noqa: E402
from core.structural import Spring, Structure, isotropic_D  # noqa: E402


def cycles(dg, T_sj, dwell_min, alloy="Sn63Pb37"):
    eng = data("solders")["solders"][alloy]["eng"]
    return float(solder.life(dg, eng["two_ef"], solder.exponent(eng, T_sj, dwell_min)))


@pytest.mark.parametrize("dg, T_sj, life", [
    (0.0233, 35, 799), (0.0270, 35, 578), (0.0098, 35, 5422), (0.0119, 35, 3536), (0.1716, 35, 9), (0.0483, 35, 159),       # -55 to 125 °C
    (0.0043, 54.25, 25062), (0.0088, 54.25, 5467), (0.0036, 54.25, 36444), (0.0025, 54.25, 77105),    # power cycling, Tc 89, Ts 88, To 20 °C
    (0.0293, 56, 399), (0.0167, 56, 1347)])                                                           # the same, LCCC-52, Tc 96 °C
def test_published_examples(dg, T_sj, life):
    """Peak & Fulton, ASME 93-WA/EEP-24, Table 3-1, every case: 60Sn40Pb, one cycle a day, Tsj = (Tc + Ts + 2 To)/4. Their ln(1 + f)
    with f = 1 cycle/day is this program's ln(1 + 360/tD) at tD = 360 minutes. Strain and life are
    printed rounded, so the answer must lie between the lives of the strains that round to the printed one, within 4 %."""
    assert 0.96 * cycles(dg + 5e-5, T_sj, 360) - 0.5 <= life <= 1.04 * cycles(dg - 5e-5, T_sj, 360) + 0.5


def test_published_strain_of_the_lccc():
    """Case 61: the published expansion mismatch is 511 ppm (Engelmaier 1983): alumina 6.7 ppm/K at 96 °C, FR4 15 ppm/K at 88 °C, from 20 °C."""
    assert solder.engelmaier_dg(1.0, 1.0, 6.7e-6, 96 - 20, 15e-6, 88 - 20) == pytest.approx(511e-6, rel=2e-3)


def test_fatigue_exponent_table_of_engelmaier():
    """Table 1 of his SAC/SnAg paper: exponent -1/m at 60 °C and 15 minutes, and the ductilities."""
    s = data("solders")["solders"]
    for alloy, ef2, c0, c1, c2, t0 in (("SAC305", 0.85, 0.480, 9.3e-4, -1.92e-2, 500), ("Sn63Pb37", 0.65, 0.442, 6.0e-4, -1.74e-2, 360),
                                       ("SnAg3.5", 0.55, 0.430, 6.3e-4, -1.82e-2, 400)):
        assert s[alloy]["eng"]["two_ef"] == ef2
        assert solder.exponent(s[alloy]["eng"], 60, 15) == pytest.approx(-(c0 + c1 * 60 + c2 * np.log(1 + t0 / 15)))
    # what the paper concludes: benign loading, SAC lives up to 3 times shorter than SnPb
    ratio = cycles(0.002, 50, 600) / cycles(0.002, 50, 600, "SAC305")
    assert 1 < ratio < 3.2


def test_joint_ends_are_seated_opposite_each_other():
    """The board stops 1 mm short under the pad (another part's block took it). The free expansion of that millimetre used to be read as
    shear of a 0.1 mm joint."""
    a_b, dT, h = 16e-6, 65.0, 1e-4
    m = box_mesh([(0, 0, 0, 0.02, 0.02, 0.002), (0.012, 0.004, 0.002 + h, 0.024, 0.016, 0.004 + h)], (0.004, 0.004, 0.001))
    st = Structure(m, [0, 1], {0: isotropic_D(22e9, 0.15), 1: isotropic_D(22e9, 0.15)}, {0: np.eye(3) * a_b, 1: np.eye(3) * a_b}, [0, 1])
    n = np.array([0, 0, 1.0])
    pads = [Spring(np.array([x, y, 0.002]), n, 1, 0, 1e6, 1e2, h) for x, y in ((0.0215, 0.006), (0.0215, 0.014), (0.013, 0.006), (0.013, 0.014))]
    places = st.add_springs(pads)
    assert places[0] == pytest.approx([0.02, 0.006, 0.002 + h / 2], abs=2e-5)       # moved to the edge of the board
    st.factorize(st.minimal_restraint())
    g = np.linalg.norm(st.joint_strains(st.solve(st.thermal_load(np.full(len(m.nodes), 25 + dT), 25.0))), axis=1)
    assert g.max() < 1e-3        # same material, same temperature: nothing shears. Unseated, 1.5 mm x 16 ppm x 65 K / 0.1 mm = 1.6 %
    nowhere = Spring(np.array([0.05, 0.05, 0.002]), n, 1, 0, 1e6, 1e2, h)
    assert st.seat(nowhere) is not None      # it slides back to the overlap; two bodies that never face each other give None:
    m2 = box_mesh([(0, 0, 0, 0.01, 0.01, 0.002), (0.02, 0, 0.0021, 0.03, 0.01, 0.004)], (0.005, 0.005, 0.001))
    st2 = Structure(m2, [0, 1], {0: isotropic_D(22e9, 0.15), 1: isotropic_D(22e9, 0.15)}, {0: np.eye(3) * a_b, 1: np.eye(3) * a_b}, [0, 1])
    assert st2.add_springs([Spring(np.array([0.021, 0.005, 0.002]), n, 1, 0, 1e6, 1e2, h)]) == [None] and not st2.springs


# ---- pyro channels ----------------------------------------------------------------------------------------------------
def _net(net, *refs):
    return [dict(net=net, ref=r, pin=str(i), x=0, y=0, layer=1, via=False) for i, r in enumerate(refs)]


def test_connector_table_is_the_only_source_of_pyro_channels():
    pts = _net("+BATT", "J2", "J3", "U2", "C1") + _net("N1", "J2", "R25", "U8") + _net("N2", "J3", "R21", "U7") + _net("GND", "U7", "U8", "U2")
    assert pyro.drivers(pts, ["J2", "J3"]) == {"J2": "U8", "J3": "U7"}
    p = dict(connectors=[dict(ref="J2", kind="pyro", amps=10), dict(ref="J3", kind="pyro", amps=4), dict(ref="J6", kind="power", amps=1)],
             components=[dict(id="a", name="U8", type="mosfet"), dict(id="b", name="U7", type="mosfet")], power={})
    ch = pyro.sync(p, pts)["power"]["pyros"]
    assert [(q["connector"], q["current_A"], q["driver"]) for q in ch] == [("J2", 10, "a"), ("J3", 4, "b")]
    assert ch[0]["t_fire_ms"] != ch[1]["t_fire_ms"]
    ch[0]["duration_ms"] = 20
    p["connectors"][0]["amps"] = 6
    p["connectors"][1]["kind"] = "power"
    ch = pyro.sync(p, pts)["power"]["pyros"]
    assert [(q["connector"], q["current_A"], q["duration_ms"]) for q in ch] == [("J2", 6, 20)]      # kept, updated; J3's is gone
    ch[0]["driver"] = ""            # the user cleared it: not filled in again
    assert pyro.sync(p, pts)["power"]["pyros"][0]["driver"] == ""
    old = dict(power=dict(pyros=[dict(name="Drogue", current_A=3)]), connectors=[])
    assert pyro.sync(old)["power"]["pyros"] == [dict(name="Drogue", current_A=3)]      # entered by hand, older project
    assert "pyros" not in pyro.sync(dict(connectors=[]))["power"]


def test_pyro_mosfet_heats_by_the_pulse_only(tmp_path):
    pytest.importorskip("OCP")
    from core import sample

    p = sample.project(tmp_path)
    q1 = next(c for c in p["components"] if c["type"] == "mosfet")
    q1["iload"] = 10
    p["power"]["pyros"] = [dict(name="Pyro J2", connector="J2", driver=q1["id"], mode="current", current_A=10, t_fire_ms=20, duration_ms=50)]
    p["analysis"] = dict(preset="custom", stages=["steady"])
    r, _ = S.simulate(p, tmp_path)
    row = next(c for c in r["components"] if c["id"] == q1["id"])
    assert row["power_W"] == 0 and row["pulse"]["duration_ms"] == 50
    watts = 100 * 0.018 * (1 + 0.004 * (row["tj"] - row["pulse"]["rise_K"] - 25))
    assert row["pulse"]["watts"] == pytest.approx(watts, rel=1e-3) and row["pulse"]["energy_J"] == pytest.approx(watts * 0.05, rel=1e-3)
    assert watts * 4 < row["pulse"]["rise_K"] < watts * 4 + 2       # θJC 4 K/W, plus the energy stored in the package
    assert "PYRO_PULSE" in [w["code"] for w in r["warnings"]]
    assert r["thermal"]["balance"]["dissipated_W"] == pytest.approx(sum(c["power_W"] for c in r["components"]))
    q1["power_override"] = 0.5          # a power the user typed in wins over the pulse
    row = next(c for c in S.simulate(p, tmp_path)[0]["components"] if c["id"] == q1["id"])
    assert row["power_W"] == 0.5 and row["pulse"] is None


# ---- plausibility -----------------------------------------------------------------------------------------------------
def test_absurd_results_name_the_input_to_check():
    comp = dict(id="u2", name="U2", tj=348.0, tj_max=150.0, margin=-198.0, case="steady", power_W=12.5, method="two-resistor", has_thermal_data=True, formula="x")
    spec = dict(id="u2", type="buck", vout=5, iload=10, efficiency=0.8, theta_ja=29.5)
    joint = dict(component="U2", joint=1, alloy="SAC305", cycles=3.0, dgamma=.02, dT=300, damage_at_target=3000, survival=0, beta=4, T_hot=330.0, molten=True)
    p = dict(components=[spec, dict(id="u4", type="mosfet", iload=10, pins=16), dict(id="u1", type="buck", vout=3.3, iload=2, efficiency=1.0)],
             bodies=[dict(id="b", role="pcb", material="fr4")])
    res = dict(components=[comp, dict(comp, id="u4", name="U4", tj=60.0, margin=90.0, power_W=.4), dict(comp, id="u1", name="U1", tj=60.0, margin=90.0, power_W=0)],
               joints=[joint], bodies=[dict(role="pcb", T_max=330.0, name="PCB")])
    w = {x["code"]: x for x in rules.evaluate(p, res)}
    assert w["IMPLAUSIBLE"]["severity"] == "critical" and "Check inputs" in w["IMPLAUSIBLE"]["title"]
    assert "about 4.2 W, and 12.5 W" in w["IMPLAUSIBLE"]["explanation"] and "Efficiency 80%" in w["IMPLAUSIBLE"]["explanation"]
    assert "MOLTEN" in w and "FATIGUE" not in w and "BOARD_TG" in w and "PINS" in w and "EFFICIENCY" in w
    typed = dict(p, components=[dict(id="u2", type="buck", power_override=12.5, vout=5, iload="")])     # no current entered: must not fail
    assert "IMPLAUSIBLE" in {x["code"] for x in rules.evaluate(typed, dict(res, components=[comp]))}
    fine = dict(components=[dict(comp, tj=90.0, margin=60.0, power_W=1.0)], bodies=[dict(role="pcb", T_max=80.0, name="PCB")], joints=[])
    assert not {x["code"] for x in rules.evaluate(p, fine)} & {"IMPLAUSIBLE", "MOLTEN", "BOARD_TG"}


def test_efficiency_is_never_read_from_a_duty_cycle_line():
    from core import datasheet

    lines = ["1• Up to 95% Efficiency", "• Power Save Mode for Light Load Efficiency", "• 100% Duty Cycle for Lowest Dropout"]
    assert [h["value"] for h in datasheet.extract_lines(lines, 1) if h["field"] == "efficiency"] == [0.95]


def test_mosfet_resistance_rise_follows_the_datasheet_curve():
    """IRLR7843 datasheet, Fig. 4 (read off the curve): 1.24 at 85 C, 1.5 at 140 C, 1.67 at 175 C, relative to 25 C."""
    from core import components
    at = lambda t: components.power(dict(type="mosfet", iload=1, rds_on_mOhm=1000), t)[0]
    for t, factor in ((85, 1.24), (140, 1.5), (175, 1.67)):
        assert at(t) == pytest.approx(factor, rel=0.01)
