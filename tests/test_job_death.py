"""v2.4: a run never ends in silence. A job process that dies (here: killed, as Windows does when memory runs out) gives an
error with the stage, the exit code and a likely cause, and keeps the stages that finished; a run that will not fit in the
free memory is refused before it starts, with a lighter setting offered."""
import time

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("OCP")
from server import app as A  # noqa: E402

H = {"x-token": A.TOKEN}


@pytest.fixture
def client():
    A.session.reset()
    c = TestClient(A.app, base_url="http://127.0.0.1")
    assert c.post("/api/sample", headers=H).status_code == 200
    yield c
    A.session.cancel()
    A.session.reset()


def _until(cond, what, timeout=300):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, f"timed out waiting for {what}"
        time.sleep(0.01)


def _events(kind):
    return [e for e in A.session.events if e.get("type") == kind]


def test_killed_job_says_why_and_keeps_partial_results(client):
    A.session.project["analysis"] = dict(preset="standard")
    assert client.post("/api/job", json=dict(kind="simulate"), headers=H).status_code == 200
    _until(lambda: _events("partial") or _events("done"), "the first stage")
    assert not _events("done"), "the run finished before it could be killed"
    A.session.job.kill()
    _until(lambda: _events("error"), "the error")
    err = _events("error")[-1]
    assert "stopped during" in err["message"] and "exit code" in err["message"] and "Likely cause" in err["message"]
    assert err["partial"] and err["suggest"]["text"]
    r = A.session.results
    assert r["status"].startswith("stopped during") and "steady" in r["analysis"]["done"] and r["components"]
    assert client.get("/api/results", headers=H).status_code == 200


def test_run_refused_when_memory_is_short(client, monkeypatch):
    monkeypatch.setattr(A.estimator, "free_memory", lambda: (0.05, 16.0))
    r = client.post("/api/job", json=dict(kind="simulate"), headers=H)
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d["memory"]["level"] == "refuse" and "GB" in d["message"] and d["suggest"]["text"]
    assert not A.session.busy()
    r = client.post("/api/job", json=dict(kind="simulate", force=True), headers=H)     # the user may still run it
    assert r.status_code == 200
    A.session.cancel()
