"""End to end on the sample project, including the server's access control."""
import os

import pytest


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    from core import sample
    from core.simulate import simulate

    geom = tmp_path_factory.mktemp("geom")
    p = sample.project(geom)
    p["environment"]["profile"] = p["environment"]["profile"][:4]
    results, fields = simulate(p, geom)
    return p, geom, results, fields


def test_sample_results_are_sane(run):
    _, _, r, fields = run
    assert r["thermal"]["balance_error"] < 1e-3 and r["thermal"]["steady_converged"]
    assert 35 < r["thermal"]["T_max"] < 150
    assert len(r["components"]) == 5 and all(c["tj"] > 35 for c in r["components"])
    assert r["joints"] and all(j["cycles"] > 0 and 0 <= j["survival"] <= 1 for j in r["joints"])
    assert r["power"]["v_min"] < r["power"]["v_rest"]
    assert fields["peak"].shape[0] == fields["positions"].shape[0]


def test_report(run, tmp_path):
    from core import report

    p, _, r, fields = run
    for white in (True, False):
        out = tmp_path / f"r{white}.pdf"
        report.build(out, p, r, fields, white=white)
        assert out.read_bytes()[:4] == b"%PDF" and out.stat().st_size > 30_000


def test_placement_changes_clearance(run):
    from core import geometry

    p, geom, _, _ = run
    moved = {**p, "placement": {"board": {"t": [0, 58, 0], "r": [0, 0, 0]}, "bodies": {}}}
    assert any(c["collision"] for c in geometry.clearances(moved, geom))
    assert not any(c["collision"] for c in geometry.clearances(p, geom))


def test_server_requires_token_and_local_host():
    from fastapi.testclient import TestClient

    from server.app import TOKEN, app

    with TestClient(app, base_url="http://127.0.0.1") as c:
        assert c.get("/api/state").status_code == 403
        assert c.get("/api/state", headers={"x-token": "wrong"}).status_code == 403
        assert c.get("/api/state", headers={"x-token": TOKEN, "host": "evil.example"}).status_code == 403
        ok = c.get("/api/state", headers={"x-token": TOKEN})
        assert ok.status_code == 200 and "SAC305" in ok.json()["solders"]


def test_sweep_ranks_colliding_positions_last(run):
    from core.simulate import sweep

    p, geom, _, _ = run
    rows = sweep(p, geom, {"ty": [58, 0]})
    assert [r["status"] for r in rows] == ["ok", "collision"]
    assert rows[0]["T_max"] > p["environment"]["ground_ambient_C"] and rows[0]["min_cycles"] > 0


def test_calibration_recovers_a_known_convection_factor(run):
    from core.simulate import Prepared, calibrate

    p, geom, _, _ = run
    # What a board with twice the convection would read at U1.
    prep = Prepared({**p, "calibration": {"h_scale": 2.0}}, geom)
    model = prep.thermal()
    env = prep.ground_env()
    top = prep.components[0]["thermal"].top_nodes
    measured = float(model.steady(env)[top].mean())
    out = calibrate(p, geom, "U1", measured)
    assert abs(out["factor"] - 2.0) < 0.1
