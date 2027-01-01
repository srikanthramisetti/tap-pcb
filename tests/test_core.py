import copy

import numpy as np
import pytest
from scipy.integrate import solve_ivp

from core import air, components, data, datasheet, power, project, rules, solder
from core.mesh import box_mesh


def test_every_data_entry_has_a_source():
    for group in ("materials", "solders"):
        for name, entry in data(group)[group].items():
            assert entry["source"], name
            assert isinstance(entry["unverified"], list), name


def test_mesh_splits_nodes_at_interfaces():
    m = box_mesh([(0, 0, 0, 1, 1, 1), (0, 0, 1, 1, 1, 2)], 0.5)
    pairs, area = m.interfaces[(0, 1)]
    assert area.sum() == pytest.approx(1.0)
    assert np.allclose(m.nodes[pairs[:, 0]], m.nodes[pairs[:, 1]])
    assert not set(pairs[:, 0]) & set(pairs[:, 1])
    assert m.volumes().sum() == pytest.approx(2.0)


@pytest.mark.parametrize("part, watts", [
    ({"type": "ldo", "vin": 5, "vout": 3.3, "iload": 0.5, "iq_mA": 10}, 1.7 * 0.5 + 5 * 0.01),
    ({"type": "buck", "vout": 5, "iload": 2, "efficiency": 0.8}, 10 * 0.2 / 0.8),
    ({"type": "buck", "vout": 5, "iload": 1, "efficiency_curve": [[0, 0.5], [2, 0.9]]}, 5 * 0.3 / 0.7),
    ({"type": "mosfet", "iload": 2, "rds_on_mOhm": 100, "rds_tc_pct": 0.5, "rds_temp_C": 125}, 4 * 0.15),
    ({"type": "resistor", "iload": 3, "resistance_ohm": 0.1}, 0.9),
    ({"type": "diode", "iload": 2, "vf": 0.4}, 0.8),
    ({"type": "generic", "watts": 1.5}, 1.5),
    ({"type": "resistor", "power_override": 2.0}, 2.0),
])
def test_power_formulas(part, watts):
    assert components.power(part)[0] == pytest.approx(watts)


def test_missing_input_is_reported_by_name():
    with pytest.raises(ValueError, match="U9: enter vin"):
        components.power({"type": "ldo", "name": "U9", "vout": 3.3, "iload": 1})


def test_datasheet_lines():
    lines = ["RθJA Junction-to-ambient thermal resistance 45.2 °C/W",
             "RθJC(top) Junction-to-case (top) thermal resistance 28 °C/W",
             "RθJC(bot) Junction-to-case (bottom) thermal resistance 3.1 °C/W",
             "RθJB Junction-to-board thermal resistance 12.5 °C/W",
             "ψJT Junction-to-top characterization parameter 0.8 °C/W",
             "TJ Operating junction temperature –40 150 °C",
             "RDS(on) Static drain-source on-resistance 4.5 6 mΩ",
             "UVLO rising threshold 4.1 4.3 4.5 V"]
    got = {h["field"]: h["value"] for h in datasheet.extract_lines(lines, 3)}
    assert got["theta_ja"] == 45.2 and got["theta_jb"] == 12.5
    assert got["theta_jc"] == 28 and got["theta_jc_bot"] == 3.1
    assert got["psi_jt"] == 0.8 and got["tj_max"] == 150
    assert got["uvlo_rising"] == 4.3


def test_datasheet_pdf_round_trip(tmp_path):
    from reportlab.pdfgen import canvas

    path = tmp_path / "d.pdf"
    c = canvas.Canvas(str(path))
    c.drawString(72, 720, "Junction-to-ambient thermal resistance 52 C/W")
    c.showPage()
    c.drawString(72, 720, "Maximum junction temperature 125 °C")
    c.save()
    got = {(h["field"], h["page"]): h["value"] for h in datasheet.extract(path)}
    assert got[("theta_ja", 1)] == 52 and got[("tj_max", 2)] == 125


CFG = {"battery": {"series": 2, "r0_mohm": 40, "capacity_mAh": 500, "soc": 0.8, "rc": [{"r_mohm": 20, "c_F": 0.1}]},
       "harness": {"awg": 24, "length_m": 1.0, "inductance_uH": 20},
       "capacitor": {"uF": 2200, "esr_mohm": 30}, "regulators": [],
       "pyros": [{"current_A": 6, "t_fire_ms": 5, "duration_ms": 20}], "duration_ms": 40}


def test_power_matches_scipy_solve_ivp():
    r = power.simulate(CFG, dt_fine=5e-7, dt_coarse=2e-6)
    c = power._circuit(CFG)
    (R1, C1), = c["rc"]

    def rhs(t, y):
        i, vc, v1 = y
        load = 6.0 if 0.005 <= t < 0.025 else 0.0
        bus = vc + c["esr"] * (i - load)
        return [(c["ocv"](0.8) - i * c["r0"] - v1 - i * c["rh"] - bus) / c["L"], (i - load) / c["C"],
                i / C1 - v1 / (R1 * C1)]

    y, lows = [0.0, c["ocv"](0.8), 0.0], []
    for a, b, load in ((0, 0.005, 0), (0.005, 0.025, 6), (0.025, 0.04, 0)):
        sol = solve_ivp(rhs, (a, b - 1e-12), y, method="Radau", rtol=1e-8, atol=1e-10, max_step=5e-5)
        lows.append(min(sol.y[1] + c["esr"] * (sol.y[0] - load)))
        y = sol.y[:, -1]
    assert r["v_min"] == pytest.approx(min(lows), abs=0.005)


def _with_buck(uvlo_falling, pyro_ohm=0.3):
    cfg = copy.deepcopy(CFG)
    cfg["pyros"] = [{"mode": "resistance", "resistance_ohm": pyro_ohm, "t_fire_ms": 5, "duration_ms": 30}]
    cfg["regulators"] = [{"name": "B", "type": "buck", "vout": 5, "iload": 1, "efficiency": 0.9,
                          "uvlo_falling": uvlo_falling, "uvlo_rising": uvlo_falling + 0.3, "restart_ms": 1}]
    cfg["duration_ms"] = 80
    return cfg


def test_uvlo_reset_and_recovery():
    r = power.simulate(_with_buck(6.0))["regulators"][0]
    assert r["reset"] and not r["never_recovers"] and r["recovery_ms"] > 20
    ok = power.simulate(_with_buck(4.0, pyro_ohm=2.0))["regulators"][0]
    assert not ok["reset"] and ok["margin"] > 0


def test_collapse_and_never_starts():
    cfg = _with_buck(6.0)
    cfg["regulators"][0]["uvlo_rising"] = 9.0
    assert power.simulate(cfg)["regulators"][0]["never_starts"]


def test_battery_fit_recovers_resistance():
    socs = np.linspace(0, 1, 11)
    ocv = 3.5 + 0.7 * socs
    curves = [{"current_A": i, "points": np.stack([socs, ocv - i * 0.05], 1).tolist()} for i in (0.5, 2.0)]
    fit = power.fit_battery(curves)
    assert fit["r0_mohm"] == pytest.approx(50) and fit["ocv"][-1][1] == pytest.approx(4.2)


def test_atmosphere():
    assert air.isa(0) == (pytest.approx(15.0), pytest.approx(101325))
    assert air.isa(11019.1)[1] == pytest.approx(22632, rel=0.001)      # 11 km geopotential, the tropopause of the standard
    assert air.isa(150_000)[1] < 1e-3
    assert air.natural_h(80, 20, 101325, 0.1) > air.natural_h(80, 20, 2000, 0.1) > 0


def test_fatigue_and_survival():
    assert solder.life(0.01, 0.65, -0.442) == pytest.approx(0.5 * (0.01 / 0.65) ** (1 / -0.442))
    assert solder.survival(1000, 1000, 4) == pytest.approx(0.5)
    sac = data("solders")["solders"]["SAC305"]["eng"]
    assert solder.exponent(sac, 60, 15) == pytest.approx(-0.480 - 9.3e-4 * 60 + 1.92e-2 * np.log(1 + 500 / 15))
    g = np.zeros((3, 1, 3))
    g[0, 0, 0], g[2, 0, 0] = 0.01, -0.02
    assert solder.strain_range(g)[0] == pytest.approx(0.03)
    for style in solder.PACKAGE_DEFAULTS:
        pts, area, _ = solder.layout({"type": style}, 8, 6)
        assert len(pts) >= 4 and area > 0 and np.abs(pts[:, 0]).max() <= 4 + 1e-9 or style == "bga"


def test_warning_rules():
    res = {"components": [{"name": "U1", "tj": 130, "tj_max": 125, "margin": -5, "case": "flight", "power_W": 1,
                           "method": "two-resistor", "has_thermal_data": True}]}
    codes = [w["code"] for w in rules.evaluate({}, res)]
    assert codes[0] == "TJ_OVER" and "NO_POWER" in codes


def test_project_round_trip(tmp_path):
    geom = tmp_path / "g"
    geom.mkdir()
    (geom / "abc123.brep").write_text("shape")
    p = {**project.EMPTY, "bodies": [{"id": "abc123", "name": "PCB"}]}
    f = tmp_path / "a.pcbsim"
    project.save(f, p, geom, {"ok": 1}, {"peak": np.arange(3.0)})
    p2, results, fields = project.load(f, tmp_path / "out")
    assert p2["bodies"] == p["bodies"] and results == {"ok": 1} and fields["peak"][2] == 2
    (tmp_path / "bad.pcbsim").write_text("junk")
    with pytest.raises(ValueError):
        project.load(tmp_path / "bad.pcbsim", tmp_path / "out2")


def test_stale_tracks_inputs_but_not_name_or_number_format():
    from core.project import EMPTY, fingerprint, stale

    p = {**EMPTY, "solver": {"dt_s": 2.0}}
    results = {"inputs": fingerprint(p)}
    assert not stale({**p, "name": "other", "solver": {"dt_s": 2}}, results)
    assert stale({**p, "solver": {"dt_s": 1}}, results)


def test_late_pyro_time_stays_cheap_and_accurate():
    from core import power

    cfg = {"battery": {"series": 2, "r0_mohm": 40, "capacity_mAh": 1e7}, "harness": {"awg": 22, "length_m": 0.5},
           "capacitor": {"uF": 470, "esr_mohm": 60}, "regulators": [{"vout": 5, "iload": 0.5, "uvlo_falling": 6}],
           "pyros": [{"current_A": 8, "t_fire_ms": 20, "duration_ms": 50}]}
    early = power.simulate(cfg)
    late = power.simulate({**cfg, "pyros": [{"current_A": 8, "t_fire_ms": 300_000, "duration_ms": 50}]})
    assert len(late["t_ms"]) < 10_000
    assert abs(late["v_min"] - early["v_min"]) < 0.02


def test_damaged_parts_library_is_set_aside():
    from core import components

    f = components.user_dir() / "parts_library.json"
    f.write_text("{not json", encoding="utf-8")
    assert components.library() == {}
    assert f.with_suffix(".damaged.json").read_text(encoding="utf-8") == "{not json"


def test_power_trace_keeps_the_sample_at_each_pulse_edge():
    from core import power

    r = power.simulate({"battery": {"series": 2}, "harness": {}, "capacitor": {"uF": 470},
                        "pyros": [{"current_A": 8, "t_fire_ms": 20, "duration_ms": 50}]})
    k = min(range(len(r["t_ms"])), key=lambda i: abs(r["t_ms"][i] - 20))
    assert abs(r["t_ms"][k] - 20) < 1e-6 and r["v_bus"][k] > r["v_rest"] - 0.01


# The IRLR7843 datasheet as the PDF reader returns it: the θJC row has no unit, and the number below it is θJA's.
IRLR7843 = [
    "T J Operating Junction and -55 to + 175 °C",
    "R θJC Junction-to-Case ––– ––– 1.05",
    "R θJA Junction-to-Ambient (PCB Mount) (cid:1)(cid:2) ––– ––– 50 °C/W",
    "R DS(on) Static Drain-to-Source On-Resistance ––– 2.6 3.3 mΩ V GS = 10V, I D = 15A (cid:4)",
]


def test_each_value_is_read_from_its_own_row():
    got = {h["field"]: h for h in datasheet.extract_lines(IRLR7843, 1)}
    assert got["theta_jc"]["value"] == 1.05, "θJC took the number from the θJA row below it"
    assert got["theta_ja"]["value"] == 50
    assert got["tj_max"]["value"] == 175


def test_rds_on_reports_typical_and_maximum_and_defaults_to_maximum():
    hit = next(h for h in datasheet.extract_lines(IRLR7843, 2) if h["field"] == "rds_on_mOhm")
    assert (hit["typ"], hit["max"], hit["value"]) == (2.6, 3.3, 3.3) and hit["candidates"] == [2.6, 3.3]


def test_a_row_without_a_value_never_borrows_the_next_labelled_row():
    assert [h["field"] for h in datasheet.extract_lines(["Junction-to-Case", "Junction-to-Ambient 50 °C/W"], 1)] == ["theta_ja"]
    # an unlabelled continuation line is still used
    assert datasheet.extract_lines(["Junction-to-Ambient", "typ 50 °C/W"], 1)[0]["value"] == 50


def test_sanity_check_flags_swapped_thermal_resistances():
    assert datasheet.check({"theta_jc": 1.05, "theta_ja": 50}) == []
    warnings = datasheet.check({"theta_jc": 50, "theta_ja": 50})
    assert warnings and "θJC" in warnings[0]
    assert datasheet.check({"theta_jc": 60, "theta_ja": 50}) and datasheet.check({"theta_ja": 5000})


LIB = {
    "IRLR7843TRPBF": {"theta_jc": 1.05, "theta_ja": 50, "rds_on_mOhm": 3.3, "source": "R237495.pdf"},
    "TLP 281-4": {"tj_max": 125, "source": "TLP281-4_DS.pdf"},
    "~ SOT-23-5": {"rds_on_mOhm": 100, "theta_ja": 90, "source": "2410010303_Texas-Instruments-TLV62569DBVR_C141836.pdf"},
}


@pytest.mark.parametrize("mpn,key", [
    ("IRLR7843TRPBF", "IRLR7843TRPBF"),
    ("IRLR7843TRPBF-ND", "IRLR7843TRPBF"),      # a distributor suffix
    ("TLP281-4(TP,F)", "TLP 281-4"),            # spaces and dashes differ
    ("TLV62569DBVR", "~ SOT-23-5"),             # entry has no part number in its key, only in its file name
    ("LM358", None),
    ("IRLR78", None),                           # a shorter part number is not the longer library entry
    ("", None),
])
def test_library_lookup_by_part_number(mpn, key):
    assert components.find_library(LIB, mpn) == key


def test_link_fills_missing_only_and_sets_type_from_library():
    row = {"mpn": "IRLR7843TRPBF", "value": "", "footprint": ""}
    c = {"id": "x", "name": "U6", "type": "generic", "watts": 0}
    assert components.link(c, LIB, row, "transistor")
    assert (c["mpn"], c["type"], c["rds_on_mOhm"], c["theta_jc"]) == ("IRLR7843TRPBF", "mosfet", 3.3, 1.05)
    c["theta_jc"], c["type"] = 2.0, "mosfet"
    assert not components.link(c, LIB, row, "transistor")      # a second pass changes nothing
    assert c["theta_jc"] == 2.0                                # and a value the user typed is kept
    c2 = {"id": "y", "name": "U7", "type": "resistor", "watts": 0}
    components.link(c2, LIB, row, "transistor")
    assert c2["type"] == "resistor"                            # a type the user chose is kept


def _plate_and_floater():
    """A plate (body 0) and a small block (body 1) 1 mm above it that touches nothing: it floats."""
    from core.mesh import box_mesh
    from core.structural import Structure, isotropic_D
    m = box_mesh([(0, 0, 0, 0.04, 0.04, 0.004), (0.01, 0.01, 0.005, 0.02, 0.02, 0.009)], (0.004, 0.004, 0.002))
    D, cte = {b: isotropic_D(70e9, 0.33) for b in (0, 1)}, {b: np.eye(3) * 23e-6 for b in (0, 1)}
    return m, Structure(m, [0, 1], D, cte, [0, 1])


def test_a_part_that_touches_nothing_is_left_out_and_the_solve_still_works():
    m, st = _plate_and_floater()
    st.factorize(st.minimal_restraint())
    assert st.unattached == [1]
    u = st.solve(st.thermal_load(np.full(len(m.nodes), 85.0), 25.0))
    assert np.isfinite(u).all() and abs(u).max() < 1e-3


def test_iterative_solve_converges_and_matches_the_direct_one(monkeypatch):
    """The AMG-preconditioned CG used on big models must converge (it stalled before the preconditioner was made symmetric)."""
    from core import structural
    m, st = _plate_and_floater()
    st.factorize(st.minimal_restraint())
    load = st.thermal_load(np.full(len(m.nodes), 85.0), 25.0)
    direct = st.solve(load)
    monkeypatch.setattr(structural, "DIRECT_LIMIT", 10)
    m, st2 = _plate_and_floater()
    messages = []
    st2.progress = messages.append
    st2.factorize(st2.minimal_restraint())
    assert np.allclose(st2.solve(load), direct, atol=1e-9 * abs(direct).max() + 1e-12, rtol=1e-5)


def test_a_solve_that_runs_too_long_stops_with_an_explanation(monkeypatch):
    from core import structural
    monkeypatch.setattr(structural, "DIRECT_LIMIT", 10)
    m, st = _plate_and_floater()
    st.time_limit_s = -1                      # already over time at the first look
    st.factorize(st.minimal_restraint())
    with pytest.raises(ValueError, match="coarser mesh"):
        st.solve(st.thermal_load(np.full(len(m.nodes), 85.0), 25.0))


def test_unattached_parts_are_reported_in_the_results():
    from core import rules
    out = rules.evaluate({}, {"joint_info": {"unattached": ["R1", "R2"]}})
    assert [w["code"] for w in out if w["code"] == "UNATTACHED"] == ["UNATTACHED"] and "R1, R2" in out[0]["numbers"]


def test_a_column_per_package_is_not_min_typ_max():
    """TLV62569 datasheet p. 4: before 2.5 the psi of another package was taken."""
    tlv = ["THERMAL METRIC(1) DBV", "(5 Pins)", "DDC", "(6 Pins)", "DRL", "(6 Pins) UNIT",
           "RθJA Junction-to-ambient thermal resistance 188.2 106.2 146.3 °C/W",
           "RθJC(top) Junction-to-case (top) thermal resistance 137.5 52.9 51.0 °C/W",
           "RθJB Junction-to-board thermal resistance 41.2 31.2 27.0 °C/W",
           "ψJT Junction-to-top characterization parameter 31.4 11.3 2.2 °C/W"]
    read = lambda part, lines=tlv: {h["field"]: h["value"] for h in datasheet.extract_lines(lines, 4, part)}
    assert read("TLV62569DBVR_C141836") == dict(theta_ja=188.2, theta_jc=137.5, theta_jb=41.2, psi_jt=31.4)
    assert read("TLV62569DDCR") == dict(theta_ja=106.2, theta_jc=52.9, theta_jb=31.2, psi_jt=11.3)
    assert read("C141836")["psi_jt"] == 31.4        # package unknown: the highest, and all three are offered
    ads = ["THERMAL METRIC(1) RUG (X2QFN) DYN (SOT) DGS (VSSOP)", "UNIT", "10 PINS 10 PINS 10 PINS", tlv[6]]
    assert read("ADS1115IDGSR", ads) == dict(theta_ja=146.3)


def test_rated_output_current_and_operating_junction_limit():
    """The rated output is offered as an assumption in PCB only mode, so an absolute maximum or a test condition must never pass for it."""
    page = ["TPS56C215 3.8-V to 17-V Input, 12-A Synchronous Step-Down Converter", "Integrated MOSFETs", "Output current limit 15 A",
            "6.1 Absolute Maximum Ratings", "Output current 20 A", "Operating junction temperature, TJ -40 150 °C",
            "6.3 Recommended Operating Conditions", "Output current, IOUT 0 12 A", "Operating junction temperature, TJ -40 125 °C",
            "6.5 Electrical Characteristics", "Load current IOUT = 1 A 2 A", "Thermal shutdown junction temperature 165 °C"]
    hits = datasheet.extract_lines(page, 1)
    assert {h["value"] for h in hits if h["field"] == "iout_max"} == {12}
    assert [(h["value"], h.get("absolute", False)) for h in hits if h["field"] == "tj_max"] == [(150, True), (125, False)]
    assert datasheet.extract_lines(["500 mA low-dropout linear regulator"], 1)[0]["value"] == 0.5


def test_junction_limit_and_thermal_shutdown_are_read_from_their_tables():
    """The rows as pdfium gives them for the IRLR7843 (values in a block of their own), the TLV62569 and the TPS56C215."""
    from core.datasheet import best, extract_lines
    fet = ["Absolute Maximum Ratings", "TJ Operating Junction and °C", "TSTG Storage Temperature Range", "RθJC Junction-to-Case ––– 1.05", "71", "300 (1.6mm from case)", "-55 to + 175"]
    assert best(extract_lines(fet, 1))["tj_max"] == 175
    assert "tj_max" not in best(extract_lines(fet + ["-40 to 85"], 1))          # two bare ranges: it cannot be told which is which
    tlv = ["TJ Operating junction temperature –40 125 °C", "TJSD Thermal shutdown", "Junction temperature rising 150", "°C", "Junction temperature falling 130"]
    assert (best(extract_lines(tlv, 4))["t_shutdown"], best(extract_lines(tlv, 4))["tj_max"]) == (150, 125)
    tps = ["THERMAL SHUTDOWN", "TSDN Thermal shutdown threshold", "Shutdown temperature 160 °C", "Hysteresis 15 °C"]
    assert best(extract_lines(tps, 6))["t_shutdown"] == 160
    assert "t_shutdown" not in best(extract_lines(["Thermal shutdown hysteresis 20 °C", "Operating range –40 to 85 °C"], 1))


def test_a_part_over_its_shutdown_temperature_is_never_called_running():
    from core import report, rules
    base = dict(name="U2", tj_max=150, limit=135, case="steady", power_W=6.0, method="network", has_thermal_data=True, formula="")
    codes = lambda **kw: [w["code"] for w in rules.evaluate({"targets": {"tj_margin_K": 15}}, {"components": [{**base, **kw}]}) if w["code"] in ("SHUTDOWN", "TJ_OVER", "TJ_MARGIN")]
    assert codes(tj=266.0, margin=-131.0, t_shutdown=160, shuts_down=True) == ["SHUTDOWN"]
    assert codes(tj=155.0, margin=-20.0) == ["TJ_OVER"] and codes(tj=140.0, margin=-5.0) == ["TJ_MARGIN"] and codes(tj=134.0, margin=1.0) == []
    assert "266" not in report._tj(dict(tj=266.0, t_shutdown=160, shuts_down=True), str)
