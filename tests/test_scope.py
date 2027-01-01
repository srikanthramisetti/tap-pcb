"""v2.4: the simulation scope (what is cut away and how the cut is held), the time and memory estimate, the memory check,
the mesh cache and the words shown when a job process dies."""
import json

import numpy as np
import pytest

pytest.importorskip("OCP")
from core import estimate, meshcache, sample, scope  # noqa: E402
from core import simulate as S  # noqa: E402


@pytest.fixture(scope="module")
def bay(tmp_path_factory):
    d = tmp_path_factory.mktemp("bay")
    return sample.project(d), d


def _ids(p, *names):
    return {b["id"] for b in p["bodies"] if any(n in b["name"] for n in names)}


def test_avionics_plan_cuts_the_airframe_around_the_board(bay):
    p, _ = bay
    p = dict(p, scope=dict(kind="avionics", margin_mm=5))
    plan = scope.plan(p)
    assert plan["axis"] == 2                                 # the tube runs along z
    assert plan["lo"] == pytest.approx(-50, abs=0.5) and plan["hi"] == pytest.approx(50, abs=0.5)   # board ±45 plus 5 mm
    frame = _ids(p, "tube", "sled")
    assert frame <= set(plan["clipped"])                     # both cross the planes
    board = {b["id"] for b in p["bodies"] if b["role"] != "structure"}
    assert board <= set(plan["included"]) and not plan["excluded"]
    whole = scope.plan(dict(p, scope=dict(kind="whole")))
    assert not whole["clipped"] and len(whole["included"]) == len(p["bodies"])


def test_custom_ticks_leave_a_body_out(bay):
    p, _ = bay
    tube = _ids(p, "tube").pop()
    plan = scope.plan(dict(p, scope=dict(kind="custom", planes=[-200, 200], ticks={tube: False})))
    assert tube in plan["excluded"] and tube not in plan["included"]
    run, _ = scope.cut(dict(p, scope=dict(kind="custom", planes=[-200, 200], ticks={tube: False})))
    assert tube not in {b["id"] for b in run["bodies"]}


def test_settings_reject_bad_values():
    s = scope.settings(dict(scope=dict(kind="nonsense", margin_mm="x", planes=["a", 3], ticks=[1])))
    assert s["kind"] == "avionics" and s["margin_mm"] == 50 and s["cut_thermal"] == "environment"


def test_cut_faces_are_held_at_the_environment(bay):
    p, d = bay
    p = dict(p, scope=dict(kind="avionics", margin_mm=5), analysis=dict(preset="quick"))
    run, plan = scope.cut(p)
    prep = S.Prepared(run, d)
    zz = prep.mesh.nodes[:, 2] * 1e3
    assert zz.min() > -50.5 and zz.max() < 50.5            # the tube (±80 mm) was clipped to the slab
    bcs = prep.cut_boundaries()
    assert {k.split()[-1] for k in bcs} == {"lo", "hi"} and all(bc["faces"].any() for bc in bcs.values())
    model = prep.thermal()
    T = S.steady_with_temperature_feedback(prep, model, prep.ground_env())
    on_cut = np.unique(prep.tmesh.surf[np.any([bc["faces"] for bc in bcs.values()], axis=0)])
    amb = float(p["environment"]["ground_ambient_C"])
    assert np.abs(T[on_cut] - amb).max() < 0.5             # held at ambient, the board still warmer
    assert T[: len(prep.mesh.nodes)].max() > amb + 1


def test_estimate_grows_with_a_finer_mesh_and_learns(bay, monkeypatch, tmp_path):
    p, d = bay
    monkeypatch.setenv("PCBSIM_HOME", str(tmp_path))
    coarse = estimate.estimate(dict(p, solver=dict(p["solver"], mesh_mm=6.0)), d)
    fine = estimate.estimate(dict(p, solver=dict(p["solver"], mesh_mm=2.0)), d)
    assert fine["tets"] > coarse["tets"] and fine["total"]["seconds"][1] > coarse["total"]["seconds"][1]
    assert fine["memory_gb"][1] >= coarse["memory_gb"][1]
    for s in fine["stages"].values():
        assert 0 < s["seconds"][0] < s["seconds"][1]
    # a run whose element counts were guessed teaches no factor (its ratio holds the size error too)
    before = fine["stages"]["steady"]["model_s"]
    estimate.record(dict(estimate=fine, timing=dict(steady=2 * before), mesh={}))
    assert not json.loads(estimate.history_file().read_text())["runs"]
    # two runs with every count known that took twice the model's time: the next estimate follows them
    sized = dict(fine, learned_bodies=fine["bodies"])
    for _ in range(2):
        estimate.record(dict(estimate=sized, timing=dict(steady=2 * before), mesh={}))
    again = estimate.estimate(dict(p, solver=dict(p["solver"], mesh_mm=2.0)), d)
    assert again["stages"]["steady"]["factor"] == pytest.approx(2.0)
    assert again["stages"]["steady"]["seconds"][1] > fine["stages"]["steady"]["seconds"][1]
    assert json.loads(estimate.history_file().read_text())["runs"]


def test_estimate_lists_what_is_not_included(bay):
    p, d = bay
    e = estimate.estimate(dict(p, scope=dict(kind="avionics", margin_mm=5), analysis=dict(preset="quick")), d)
    miss = " ".join(m["what"] for m in e["expect"]["miss"])
    assert "structural response" in miss and "flight" in miss.lower()


def test_memory_check_refuses_and_warns():
    est = dict(memory_gb=[1.6, 2.0], nodes=1000)
    assert estimate.check_memory(est, free_gb=1.5)["level"] == "refuse"     # not even the low end fits
    assert estimate.check_memory(est, free_gb=1.9)["level"] == "warn"       # the low end fits, the high end may not
    assert estimate.check_memory(est, free_gb=2.5)["level"] == "warn"
    assert estimate.check_memory(est, free_gb=8.0)["level"] == "ok"
    big = dict(memory_gb=[1, 1], nodes=2_000_000)
    assert "CPU" in estimate.check_memory(big, free_gb=8.0, gpu=(1.0, 8.0))["gpu"]


def test_memory_estimate_is_the_largest_stage(bay):
    """The headline, the stage table and the "needs at least" of a refusal are the same numbers; vibration costs nothing without inputs."""
    p, d = bay
    e = estimate.estimate(dict(p, analysis=dict(preset="full"), dynamics={}), d)
    for i in (0, 1):
        assert e["memory_gb"][i] == max(v["gb"][i] for v in e["stages"].values())
    assert e["stages"]["dynamics"]["gb"] == e["stages"]["power"]["gb"] and e["stages"]["dynamics"]["seconds"][1] < 1
    text = estimate.check_memory(e, free_gb=0.1)["message"]
    assert f"at least {e['memory_gb'][0]:.1f} GB" in text and e["memory_stage"] in text
    shaken = estimate.estimate(dict(p, analysis=dict(preset="full"), dynamics=dict(quasi_static=dict(g=5))), d)
    assert shaken["stages"]["dynamics"]["gb"][1] > e["stages"]["dynamics"]["gb"][1]
    assert estimate.app_memory()["total_gb"] > 0.02


def test_idle_workers_are_released_and_come_back():
    from server import pool
    w = pool.Workers(1)
    assert w.run(abs, -3) == 3
    w.release()
    assert w._pool is None and w.run(abs, -4) == 4
    w._active = 1           # a call in flight keeps them
    w.release()
    assert w._pool is not None
    w._active = 0
    w.kill()


def test_mesh_cache_key_ignores_power_and_environment(bay):
    p, d = bay
    k = meshcache.key(p, d, 4.0)
    other = dict(p, power={}, environment=dict(p["environment"], ground_ambient_C=10),
                 components=[dict(c, inputs={}) for c in p["components"]])
    assert meshcache.key(other, d, 4.0) == k
    assert meshcache.key(dict(p, components=[]), d, 4.0) != k           # the board is finer under small parts
    assert meshcache.key(p, d, 3.0) != k
    run, _ = scope.cut(dict(p, scope=dict(kind="avionics", margin_mm=5)))
    assert meshcache.key(run, d, 4.0) != k
    hot, _ = scope.cut(dict(p, scope=dict(kind="avionics", margin_mm=5)), {"x lo": 99.0})
    assert meshcache.key(hot, d, 4.0) == meshcache.key(run, d, 4.0)     # cut temperatures are thermal inputs only


def test_second_run_skips_meshing(bay):
    p, d = bay
    p = dict(p, scope=dict(kind="avionics", margin_mm=5))
    run, _ = scope.cut(p)
    S.Prepared(run, d)
    again, _ = scope.cut(dict(p, power={}, environment=dict(p["environment"], ground_ambient_C=10)))
    assert S.Prepared(again, d).mesh_info.get("cached")


def test_died_job_words():
    from server import app as A
    assert "out of memory" in A.likely_cause(0xC0000017, {})
    assert "out of memory" in A.likely_cause(1, dict(peak=12.0, min_free=0.3, total=16.0))
    assert "not known" in A.likely_cause(1, dict(peak=1.0, min_free=8.0, total=16.0))
    assert A.lighter(dict(scope=dict(kind="whole"), analysis=dict(preset="standard")))["scope"] == "payload"
    assert A.lighter(dict(scope=dict(kind="avionics"), analysis=dict(preset="full")))["analysis"] == "standard"
    assert A.lighter(dict(scope=dict(kind="avionics"), analysis=dict(preset="quick"), solver=dict(mesh_mm=4)))["mesh_mm"] == 6.0


def test_iterative_structural_solve_matches_direct(bay, monkeypatch):
    """p-multigrid CG with the recycled start (used above 150k dofs) gives the direct solver's joint strains."""
    from core import structural
    p, d = bay
    prep = S.Prepared(p, d)
    model = prep.thermal()
    T = S.steady_with_temperature_feedback(prep, model, prep.ground_env())
    snaps = [T, 0.5 * (T + float(p["environment"]["ground_ambient_C"])), T + 3.0]
    _, direct, _, _ = S.solve_snapshots(prep, S.JOINT_ETA["relaxed"], snaps)
    monkeypatch.setattr(structural, "DIRECT_LIMIT", 0)
    _, iterative, _, _ = S.solve_snapshots(prep, S.JOINT_ETA["relaxed"], snaps)
    scale = np.abs(direct).max()
    assert np.abs(iterative - direct).max() < 1e-5 * scale


def test_gpu_structural_solve_matches_direct(bay, monkeypatch):
    """The same check on the GPU path (Chebyshev smoothing), when there is a GPU."""
    pytest.importorskip("cupy")
    from core import structural
    p, d = bay
    prep = S.Prepared(p, d)
    T = S.steady_with_temperature_feedback(prep, prep.thermal(), prep.ground_env())
    _, direct, _, _ = S.solve_snapshots(prep, S.JOINT_ETA["relaxed"], [T])
    monkeypatch.setattr(structural, "DIRECT_LIMIT", 0)
    prep._structure, prep._solutions = None, []
    st = S.structural_model(prep, S.JOINT_ETA["relaxed"])[0]
    if not st.on_gpu:
        pytest.skip("no usable GPU")
    _, gpu, _, _ = S.solve_snapshots(prep, S.JOINT_ETA["relaxed"], [T])
    assert np.abs(gpu - direct).max() < 1e-5 * np.abs(direct).max()
