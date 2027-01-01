"""PCB only mode: loads to powers, ratings, pulses, and the maximum safe load. No structure anywhere."""
import copy

import pytest

from core import loads, project as projectfile, report, sample, simulate as S


@pytest.fixture(scope="module")
def board(tmp_path_factory):
    geom = tmp_path_factory.mktemp("board") / "geom"
    p = sample.board(geom)
    r, fields = S.simulate(p, geom)
    return p, geom, r, fields


def spec(p, i):
    return next(c for c in p["components"] if c["id"] == i)


def test_currents_follow_the_chain_and_the_worst_input_voltage(tmp_path):
    p = sample.board(tmp_path)
    got = loads.solve(p)
    u1, u2, r1 = (next(c for c in got["components"] if c["id"] == i) for i in ("U1", "U2", "R1"))
    assert u2["iload"] == pytest.approx(0.3) and u2["vin"] == 5.0
    assert u1["iload"] == pytest.approx(1.2 + 0.3 + 0.005)             # its own output, the LDO's current and quiescent current
    assert u1["vin"] == 8.4 and u1["efficiency"] == 0.86               # worst input voltage and worst efficiency
    supply = 5.0 * u1["iload"] / (0.86 * 6.5)                           # most current at the lowest supply voltage; the pyro is a pulse
    assert got["supply"]["amps"] == pytest.approx(supply) and r1["iload"] == pytest.approx(supply)
    assert not got["over"]


def test_loads_are_held_to_regulator_and_supply_ratings(tmp_path):
    p = sample.board(tmp_path)
    p["load"]["outputs"][1]["amps"] = 5.0
    got = loads.solve(p)
    assert next(c for c in got["components"] if c["id"] == "U2")["iload"] == pytest.approx(1.0, rel=1e-6)
    assert got["over"][0][0] == "U2" and "rated for 1 A" in " ".join(loads.assumptions(p))
    p["load"]["supply"]["i_max"] = 0.5
    assert loads.solve(p)["supply"]["amps"] == pytest.approx(0.5, rel=1e-6)


def test_a_missing_load_is_asked_for_and_never_filled_in(tmp_path):
    p = sample.board(tmp_path)
    p["load"]["outputs"][0]["amps"] = None
    assert any("maximum current of 5 V rail" in m for m in S.validate(p, tmp_path))
    p["load"]["outputs"] = []
    text = " ".join(S.validate(p, tmp_path))
    assert "U1" in text and "U2" in text
    p = sample.board(tmp_path)
    p["load"]["supply"] = {}
    assert any("supply voltage" in m for m in S.validate(p, tmp_path))
    p = sample.board(tmp_path)
    p["load"]["fed_by"] = {"U2": "U1", "U1": "U2"}
    assert any("circle" in m for m in S.validate(p, tmp_path))
    p = sample.board(tmp_path)
    p["load"]["outputs"][0].update(assumed="datasheet rated current")
    assert any("not a measured load" in m for m in loads.assumptions(p))


def test_board_mode_needs_no_structure(board):
    p, geom, r, _ = board
    assert r["mode"] == "board" and not any(b["role"] == "structure" for b in p["bodies"])
    assert r["analysis"]["done"] == ["steady", "limits", "checks"] or r["analysis"]["done"] == ["steady", "limits"]
    out = r["thermal"]["balance"]["out_W"]
    assert r["thermal"]["balance_error"] < 0.01 and set(out) <= {"convection to outside air", "radiation to outside", "numerical leak"}
    assert all(c["tj"] > 40 for c in r["components"])
    q1 = next(c for c in r["components"] if c["id"] == "Q1")
    assert q1["power_W"] == 0 and q1["pulse"]["current_A"] == 5 and q1["pulse"]["duration_ms"] == 50


def test_what_delivers_a_load_is_filled_in_and_no_entered_load_is_asked_for_again(tmp_path):
    p = sample.board(tmp_path / "geom")
    regs = loads.Net(p).regs
    by = lambda name, chosen=None: loads.source(dict(name=name, **{"from": chosen}), regs)
    assert (by("5 V rail of U1"), by("3V3 sensors"), by("3.3V"), by("Connector 1"), by("5 V rail", "supply")) == ("U1", "U2", "U2", "supply", "supply")
    for o in p["load"]["outputs"]:
        o.pop("from")
    assert not loads.problems(p) and loads.solve(p)["outputs"][0]["feed"].startswith("U1")
    p["load"]["outputs"][1]["from"] = "supply"          # chosen, and wrong: say what is wrong instead of asking for the load again
    text = " ".join(loads.problems(p))
    assert "3.3 V rail: this load is delivered by the supply, so U2 LDO has none" in text and "Enter the maximum load" not in text
    p["load"]["outputs"][1:] = [dict(id="oP", name="Igniter", **{"from": "U2"}, amps=1.0, pulse_ms=50, driver="Q1")]
    assert not loads.problems(p)                        # a rail that feeds only a pyro pulse has its load


def test_one_limit_for_the_margin_and_the_safe_load(board):
    p, geom, r, _ = board
    for c in r["components"]:
        if c["tj_max"] is not None:
            assert c["limit"] == c["tj_max"] - r["limits"]["margin_K"] and c["margin"] == pytest.approx(c["limit"] - c["tj"])
    first = r["limits"]["all"]
    assert first["limit"] == next(c["limit"] for c in r["components"] if c["name"] == first["part"])
    assert (first["factor"] >= 1) == all(c["margin"] is None or c["margin"] >= -0.1 for c in r["components"])
    assert loads.safe_text(r["limits"], r["loads"]) == f"Safe load: {int(first['factor'] * 100 + 1e-6)}% of what you entered" and "1.20 A" in r["loads"]["case"]


@pytest.mark.parametrize("which", ["all", "o5", "o3"])
def test_the_maximum_safe_load_fed_back_lands_on_the_derated_limit(board, which):
    p, geom, r, _ = board
    lim = r["limits"]
    row = lim["all"] if which == "all" else next(x for x in lim["each"] if x["id"] == which)
    q = copy.deepcopy(p)
    for o in q["load"]["outputs"]:
        if which == "all" and o["id"] in row["amps"]:
            o["amps"] = row["amps"][o["id"]]
        elif o["id"] == which:
            o["amps"] = row["amps"]
    prep = S.Prepared(q, geom)
    model = prep.thermal()
    T = S.steady_with_temperature_feedback(prep, model, prep.ground_env())
    spare = {c["spec"]["name"]: float(c["spec"]["tj_max"]) - 15 - S.tj_with_pulse(prep, c, tj)[0]
             for c, (tj, _) in zip(prep.components, model.junction_temperatures(T, 40.0))}
    if row["reason"] == "heat":
        first = min(spare, key=spare.get)
        assert spare[first] == pytest.approx(0, abs=0.15) and first == row["part"]
    else:
        assert row["reason"] == "rating" and min(spare.values()) > 0 and "rated" in row["text"]
        assert loads.Net(q).capped({o["id"]: o["amps"] * 1.01 for o in q["load"]["outputs"] if not o.get("pulse_ms")})[1]
    assert row["fixes"]


def test_orientation_copper_weight_and_radiation_change_the_result_the_right_way(board):
    p, geom, r, _ = board

    def peak(**env):
        q = copy.deepcopy(p)
        q["pcb"].update(env.pop("pcb", {}))
        q["environment"].update(env)
        prep = S.Prepared(q, geom)
        model = prep.thermal()
        T = S.steady_with_temperature_feedback(prep, model, prep.ground_env())
        return T[:prep.tmesh.first + prep.grid.n].max()

    base = peak()
    assert base == pytest.approx(r["thermal"]["T_steady_max"], abs=1e-6)
    assert peak(radiation=False) > base + 3
    assert peak(altitude_m=3000) > base + 0.5
    assert abs(peak(orientation="vertical") - base) < 8
    assert peak(pcb=dict(copper_um=[70] * 4)) < base - 1           # twice the copper spreads the heat further


def test_upgrade_keeps_every_input_and_old_projects_open_in_structure_mode(board, tmp_path):
    p, geom, *_ = board
    up = loads.upgrade(p)
    assert up["mode"] == "structure" and up["load"] == p["load"] and up["bodies"] == p["bodies"]
    assert spec(up, "U1")["iload"] == pytest.approx(1.505) and spec(up, "U2")["vin"] == 5.0
    assert up["power"]["pyros"][0]["driver"] == "Q1" and up["environment"]["ground_ambient_C"] == 40
    assert not S.validate(up, geom)
    old = {k: v for k, v in up.items() if k not in ("mode", "load", "structure_bom")}
    f = tmp_path / "old.pcbsim"
    projectfile.save(f, old, geom)
    assert projectfile.load(f, tmp_path / "g2")[0]["mode"] == "structure"


def test_report_names_the_mode_the_assumptions_and_the_safe_load(board, tmp_path):
    import pypdfium2
    p, _, r, fields = board
    f = tmp_path / "r.pdf"
    report.build(f, p, r, fields)
    text = " ".join(" ".join(page.get_textpage().get_text_range() for page in pypdfium2.PdfDocument(str(f))).split())
    for wanted in ("PCB only", "still air", "component side up", "Maximum safe load", r["limits"]["all"]["part"] or "rated", "5 V rail", "Rds(on)"):
        assert wanted in text, wanted
    assert "Solder joint ranking" not in text and "Power and UVLO" not in text


def test_the_rail_named_is_the_one_whose_rating_ends_the_search(tmp_path):
    """The 3.3 V rail is already cut to its rating; raising the 5 V rail ends at the rating of U1, not of U2."""
    p = sample.board(tmp_path)
    p["load"]["outputs"][1]["amps"] = 5.0
    p["load"]["supply"]["i_max"] = None
    for c in p["components"]:
        c["tj_max"] = 2000
    row = next(x for x in S.simulate(p, tmp_path)[0]["limits"]["each"] if x["id"] == "o5")
    assert row["reason"] == "rating" and row["text"].startswith("U1") and "6 A" in row["text"]
