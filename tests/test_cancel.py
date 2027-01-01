"""Cancelling must stop only what the user cancelled. Meshes being fetched, and a collision check, never fail because of it."""
import threading
import time

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("OCP")
from core import fixtures  # noqa: E402
from server import app as A  # noqa: E402
from server import pool  # noqa: E402

H = {"x-token": A.TOKEN}


@pytest.fixture
def client():
    A.session.reset()
    yield TestClient(A.app, base_url="http://127.0.0.1")
    A.session.reset()


def _import(c, path, name="b.step"):
    return c.post("/api/import", files=[("files", (name, path.read_bytes()))], headers=H)


def _until(cond, what, timeout=60):
    """Waits for a condition, never for a fixed time."""
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, f"timed out waiting for {what}"
        time.sleep(0.005)


def _import_started():
    return any(e.get("type") == "progress" and e.get("kind") == "import" for e in A.session.events)


def _fetch_all(client, ids, results, threads=4):
    """Fetches every mesh with `threads` threads at once. results gets one status code per mesh."""
    todo = list(ids)
    lock = threading.Lock()

    def worker():
        while True:
            with lock:
                if not todo:
                    return
                i = todo.pop()
            results.append(client.get(f"/api/mesh/{i}", headers=H).status_code)

    ts = [threading.Thread(target=worker) for _ in range(threads)]
    for t in ts:
        t.start()
    return ts


def test_cancelling_an_import_does_not_break_meshes_being_fetched(client, tmp_path):
    """Four threads fetch meshes at once and the user cancels twice while they run: no 500, no missing mesh (the page's red banner)."""
    fixtures.step_with_parts(tmp_path / "small.step", 60)
    fixtures.step_with_parts(tmp_path / "big.step", 2000)
    ids = [b["id"] for b in _import(client, tmp_path / "small.step").json()["project"]["bodies"]]
    A.session.mesh_cache.clear()
    out = {}
    del A.session.events[:]
    big = threading.Thread(target=lambda: out.__setitem__("import", _import(client, tmp_path / "big.step", "big.step").status_code))
    big.start()
    _until(_import_started, "the import's first progress event")
    meshes = []
    fetchers = _fetch_all(client, ids, meshes)
    assert client.post("/api/cancel", json=dict(what="import"), headers=H).status_code == 200      # while the import and the fetches run
    _until(lambda: len(meshes) >= 3, "more meshes after the first cancel")
    assert client.post("/api/cancel", json=dict(what="import"), headers=H).status_code == 200      # pressed twice
    for t in fetchers + [big]:
        t.join(120)
    assert out["import"] == 499, "the cancelled import reports a cancel, not a server error"
    assert meshes == [200] * len(ids), f"meshes failed or were lost: {[m for m in meshes if m != 200]} ({len(meshes)} of {len(ids)})"
    assert not [f for f in A.GEOM.glob("*.brep") if f.stem not in {b["id"] for b in A.session.project["bodies"]}], "half-written geometry was left behind"


def test_a_failed_call_never_kills_workers_another_call_just_started():
    w = pool.Workers(1)
    old = w._get()
    w.cancel()                       # the user cancelled: `old` is gone, and the next call starts fresh workers
    fresh = w._get()
    w._drop(old)                     # the call that was using `old` now finds it broken
    assert w._pool is fresh, "the failed call threw away the new pool"
    w.kill()


def test_a_cancel_pressed_before_the_job_reaches_a_worker_still_cancels_it():
    w = pool.Workers(1)
    since = w.gen            # read when the request began
    w.cancel()               # the user pressed Cancel; the call had not been submitted yet
    with pytest.raises(pool.Cancelled):
        w.run(pool.cores, cancellable=True, since=since)
    assert w._pool is None, "no worker was started for a cancelled job"


def test_cancelling_the_import_leaves_a_running_simulation_alone(client, tmp_path):
    fixtures.step_with_parts(tmp_path / "big.step", 2000)
    assert client.post("/api/job", json=dict(kind="selftest"), headers=H).status_code == 200
    job = A.session.job
    assert A.session.busy()
    del A.session.events[:]
    out = {}
    big = threading.Thread(target=lambda: out.__setitem__("import", _import(client, tmp_path / "big.step", "big.step").status_code))
    big.start()
    _until(_import_started, "the import's first progress event")
    assert client.post("/api/cancel", json=dict(what="import"), headers=H).status_code == 200
    big.join(120)
    assert out["import"] == 499
    assert A.session.job is job and job.is_alive(), "cancelling the import stopped the simulation"
    assert not [e for e in A.session.events if e.get("type") == "cancelled"]
    assert client.post("/api/cancel", json=dict(what="solver"), headers=H).status_code == 200
    assert not job.is_alive()


def test_cancel_must_say_what(client):
    assert client.post("/api/cancel", json={}, headers=H).status_code == 400


def test_cancelling_a_simulation_leaves_the_geometry_workers_alone(client, tmp_path):
    fixtures.step_with_parts(tmp_path / "small.step", 12)
    project = _import(client, tmp_path / "small.step").json()["project"]
    project["bodies"][-1]["role"] = "structure"        # a collision check needs a fixed body to measure against
    before = pool.geometry._gen
    assert client.post("/api/job", json=dict(kind="selftest"), headers=H).status_code == 200
    result = {}
    check = threading.Thread(target=lambda: result.__setitem__("r", client.post("/api/clearance", json=project, headers=H)))
    check.start()
    assert client.post("/api/cancel", json=dict(what="solver"), headers=H).status_code == 200
    check.join(60)
    assert result["r"].status_code == 200, result["r"].text[:200]
    assert pool.geometry._gen == before, "a simulation cancel must not kill the geometry workers"


def test_reimport_with_a_changed_shape_does_not_list_a_part_twice(client, tmp_path):
    from core.fixtures import box, make_step
    spec = lambda w: [("U1", "P1", [box(0, 0, w)]), ("R2", "P2", [box(10, 0)]), ("Board_PCB", "PCB", [box(-5, -5, 60, 40, 0, 1.6)])]
    make_step(tmp_path / "a.step", spec(2.0))
    make_step(tmp_path / "b.step", spec(5.0))             # U1 got bigger: it is a different shape and gets a new id
    first = _import(client, tmp_path / "a.step").json()["project"]
    u1 = next(b for b in first["bodies"] if b["name"] == "U1")
    assert [c["body"] for c in first["components"]] == [u1["id"]]
    second = _import(client, tmp_path / "b.step").json()["project"]
    alive = {b["id"] for b in second["bodies"]}
    names = [c["name"] for c in second["components"]]
    assert names == ["U1"], f"the checklist would list the part twice: {names}"
    assert all(c["body"] in alive for c in second["components"]), "an entry points at a part that no longer exists"
