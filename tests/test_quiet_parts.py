"""Parts that need no thermal data must never raise Caution or block a step. The four designators are from a real board."""
from fastapi.testclient import TestClient

from core import bom, connectors, parts

FOUR = ["J11", "J12", "J5", "J8"]


def test_missing_from_step_is_info_and_quiet_ones_are_counted_not_listed():
    b = [dict(ref=r) for r in FOUR + ["R1"]]
    pnp = [dict(ref=r) for r in FOUR + ["R1"]]
    rec = bom.reconcile(b, pnp, ["R1"], quiet=set(FOUR))
    assert rec["bom_vs_step"]["level"] == "info" and rec["pnp_vs_step"]["level"] == "info"
    assert rec["bom_vs_step"]["only_a"] == [] and rec["bom_vs_step"]["n_quiet"] == 4
    # Without the quiet set they are listed, still as Info and not as Caution.
    rec = bom.reconcile(b, pnp, ["R1"])
    assert rec["bom_vs_step"]["only_a"] == sorted(FOUR) and rec["bom_vs_step"]["level"] == "info"
    assert bom.reconcile(b, pnp[:-1], ["R1"])["bom_vs_pnp"]["level"] == "caution"


def test_footprint_and_prefix_classes():
    assert parts.classify("TP3")[0] == "testpoint" and parts.classify("FID1")[0] == "nothermal"
    assert parts.classify("JP2")[0] == "nothermal" and parts.classify("H4")[0] == "nothermal"
    assert parts.classify("X1", package="TestPoint_Pad_D1.0mm")[0] == "nothermal"
    assert parts.classify("J5", package="PinHeader_1x02")[0] == "connector"


def test_connectors_read_power_from_net_copper(tmp_path):
    """The synthetic board has one 10 x 10 mm copper area. A pin there on PWR_5V is power; on a GPIO net it stays signal."""
    from core import fabrication
    from core.selftest import synthetic_board
    synthetic_board(tmp_path)
    rec = lambda net, ref, x: f"317{net:<17}{ref:<6}-   1  A01X{x:+06d}Y+005000"
    (tmp_path / "n.d356").write_text("P  UNITS CUST 1\n" + "\n".join([rec("PWR_5V", "J1", 5000), rec("GPIO1", "J2", 6000), rec("GND", "J3", 4000), rec("NC", "J4", 18000)]) + "\n")
    pts = fabrication.netlist_points(tmp_path / "n.d356")
    rec, parsed, _ = fabrication.analyse(tmp_path, {})
    out = connectors.classify(rec, parsed, pts, {"J1", "J2", "J3", "J4"})
    assert out["J1"]["level"] == "high", out["J1"]
    assert out["J2"]["level"] == "signal" and out["J3"]["level"] == "signal"
    assert out["J4"]["level"] == "unknown", "a pin with no copper under it is reported, not guessed"


def test_ignore_endpoint_remembers_and_protects_powered_parts():
    from server import app as A
    A.session.reset()
    c = TestClient(A.app, base_url="http://127.0.0.1")
    h = {"x-token": A.TOKEN}
    A.session.project["bom"] = dict(parts=[dict(ref=r, value="Conn", footprint="PinHeader", mpn="", manufacturer="") for r in FOUR])
    A.session.project["fab"] = dict(parts=[dict(ref=r, value="", package="") for r in FOUR])
    A.session.project["bodies"] = [dict(id="p1", name="J5", ref="J5", role="component", part="connector", group="board", bbox=[[0, 0, 0], [1, 1, 1]], volume=1.0)]
    A.session.project["components"] = [dict(id="c1", body="p1")]
    out = c.post("/api/ignore", json=dict(refs=FOUR, ignore=True), headers=h).json()
    assert out["refused"] == ["J5"], "a part with power entered is not ignored"
    assert set(out["project"]["ignored"]) == {"J11", "J12", "J8"}
    assert {"J11", "J12", "J8"} <= set(out["quiet_refs"]) and "J5" not in out["quiet_refs"]
    # A later project with the same value and footprint starts with them ignored.
    A.session.reset()
    A.session.project["bom"] = dict(parts=[dict(ref="J99", value="Conn", footprint="PinHeader", mpn="", manufacturer="")])
    A._auto_ignore()
    assert A.session.project["ignored"] == ["J99"]
    c.post("/api/ignore", json=dict(refs=["J99"], ignore=False), headers=h)
    A.session.reset()
    A.session.project["bom"] = dict(parts=[dict(ref="J98", value="Conn", footprint="PinHeader", mpn="", manufacturer="")])
    A._auto_ignore()
    assert A.session.project.get("ignored") == []


def test_progress_events_are_throttled_and_final_events_are_kept():
    from server import app as A
    A.session.reset()
    A.session.events.clear()
    for i in range(500):
        A.session.emit(type="progress", kind="simulate", fraction=i / 500, message="x")
    A.session.emit(type="done", kind="simulate")
    kinds = [e["type"] for e in A.session.events]
    assert kinds.count("progress") < 10 and kinds[-1] == "done"


def test_project_put_leaves_the_autosave_for_later(monkeypatch):
    import time
    from server import app as A
    A.session.reset()
    A.session.project["bodies"] = [dict(id="a1", name="R1", group="board", role="pcb", material="fr4", bbox=[[0, 0, 0], [1, 1, 1]], volume=1.0)]
    (A.GEOM / "a1.brep").write_text("x")
    called = []
    monkeypatch.setattr(A.projectfile, "save", lambda *a, **k: called.append(time.time()))
    c = TestClient(A.app, base_url="http://127.0.0.1")
    r = c.put("/api/project", json=A.session.project, headers={"x-token": A.TOKEN})
    assert r.status_code == 200 and called == [], "the zip must not run inside the request"
    A._autosave_timer.cancel()
    A._autosave_write()
    assert len(called) == 1


def test_footprint_rule_does_not_hide_real_parts():
    assert parts.classify("U1", package="Analogous_Switch_QFN")[0] == "ic"
    assert parts.classify("X1", package="Logo_Silk_10mm")[0] == "nothermal"
