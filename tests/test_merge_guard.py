"""The merge of all parts used to sit at 1% for minutes without a word, then fail in the mesher.

What a real project showed (111 parts, 72 components, 38 airframe parts): the exact merge took 355 s; with the
components as plain blocks it takes 22-30 s. After the merge the mesher failed on awkward airframe parts (a rod in a bore, a
bearing). These tests cover what the app does about it: blocks, named failures with a retry, a time budget for the merge, a
heartbeat in every stage. The user's own project is not in the repo; tools/diagnose_merge.py reproduces the numbers on it."""
import queue
import time

import pytest

from core import geometry, sample
from server import app as appmod
from server import worker


@pytest.fixture(scope="module")
def sample_project(tmp_path_factory):
    d = tmp_path_factory.mktemp("geom")
    return sample.project(d), d


def test_components_become_blocks_and_the_mesh_still_builds(sample_project):
    project, d = sample_project
    names = sorted(b["name"] for b in project["bodies"] if b["role"] == "component")
    mesh, info = geometry.build({**project, "simplify": True}, d, 8.0)
    assert sorted(info["simplified"]) == names
    assert len(mesh.tets) > 0
    assert set(info["stages"]) == {"load", "merge", "tetrahedra"}      # the per-stage timing table


def test_a_named_part_can_be_forced_to_a_block(sample_project):
    project, d = sample_project
    sled = next(b for b in project["bodies"] if "sled" in b["name"])
    _, info = geometry.build({**project, "block_bodies": [sled["id"]]}, d, 8.0)
    assert info["simplified"] == [sled["name"]]


def test_exact_shapes_are_kept_when_nothing_asks_for_blocks(sample_project):
    project, d = sample_project
    _, info = geometry.build(project, d, 8.0)
    assert info["simplified"] == []


BODIES = [dict(id=c, name=f"part {c}", volume=i) for i, c in enumerate("abcdefg")]


def test_a_part_the_mesher_names_is_retried_as_a_block(monkeypatch):
    calls, logs = [], []

    def fake(project, geom_dir, mesh_mm, log):
        calls.append(list(project["block_bodies"]))
        if not project["block_bodies"]:
            raise geometry.MeshFailure("The mesher failed on part c: periodic surface.", body="c")
        return "mesh", {}

    monkeypatch.setattr(geometry, "build", fake)
    assert geometry.build_retrying({"bodies": BODIES}, "dir", 5, logs.append) == ("mesh", dict(dropped=[], blocked=["c"]))
    assert calls == [[], ["c"]]
    assert "part c as a plain block" in logs[0]


def test_an_unnamed_failure_tries_the_overlapping_parts_one_by_one(monkeypatch):
    calls = []

    def fake(project, geom_dir, mesh_mm, log):
        calls.append(list(project["block_bodies"]))
        if len(project["block_bodies"]) < 2:
            raise geometry.MeshFailure("PLC error", body=None, candidates=["e", "b", "a"])
        return "mesh", {}

    monkeypatch.setattr(geometry, "build", fake)
    geometry.build_retrying({"bodies": BODIES}, "dir", 5, lambda s: None)
    assert calls == [[], ["e"], ["e", "b"]]


def test_it_gives_up_after_four_blocks_with_a_message_that_says_what_failed(monkeypatch):
    calls = []

    def fake(project, geom_dir, mesh_mm, log):
        calls.append(1)
        raise geometry.MeshFailure("The mesher failed on part x: boom.", candidates=list("abcdefg"))

    monkeypatch.setattr(geometry, "build", fake)
    with pytest.raises(ValueError, match="mesher failed on part x.*too awkward"):
        geometry.build_retrying({"bodies": BODIES}, "dir", 5, lambda s: None)
    assert len(calls) == 5


class _Job:
    terminated = False

    def terminate(self):
        self.terminated = True

    def join(self, t):
        pass


def _session(restarts):
    s = appmod.Session.__new__(appmod.Session)
    s.events = []
    s.project = {"bodies": [dict(name="U2", solids=20), dict(name="R1", solids=1), dict(name="J1", solids=7)]}
    s.start = lambda kind, args, simplify=False: restarts.append((kind, simplify))
    s.job = _Job()
    return s


def test_a_merge_over_its_budget_is_stopped_and_run_again_with_blocks():
    restarts = []
    s = _session(restarts)
    job = s.job
    stage = dict(message="merging touching faces: 111 bodies", since=time.monotonic() - appmod.MERGE_BUDGET_S - 1)
    assert s._stuck(job, stage, "simulate", {}, False)
    assert job.terminated and restarts == [("simulate", True)]
    note = s.events[-1]["message"]
    assert "Merging touching faces took more than" in note and "U2 (20 solids)" in note and "J1 (7 solids)" in note


def test_a_merge_over_budget_with_blocks_ends_with_an_error_that_names_the_stage():
    restarts = []
    s = _session(restarts)
    stage = dict(message="merging touching faces: 111 bodies", since=time.monotonic() - appmod.MERGE_BUDGET_BLOCKS_S - 1)
    assert s._stuck(s.job, stage, "simulate", {}, True)
    assert restarts == [] and s.events[-1]["type"] == "error"
    assert "merging touching faces" in s.events[-1]["message"] and "U2" in s.events[-1]["message"]


def test_a_slow_merge_inside_its_budget_and_other_stages_are_left_alone():
    restarts = []
    s = _session(restarts)
    fresh = dict(message="merging touching faces: 111 bodies", since=time.monotonic() - 10)
    slow_solve = dict(message="thermal solve", since=time.monotonic() - 3600)
    assert not s._stuck(s.job, fresh, "simulate", {}, False)
    assert not s._stuck(s.job, slow_solve, "simulate", {}, False)
    assert not s.job.terminated and restarts == []


def test_the_job_reports_every_few_seconds_so_a_silent_stage_never_looks_frozen(monkeypatch, tmp_path):
    monkeypatch.setattr(worker, "HEARTBEAT_S", 0.2)
    import core.simulate

    def slow(project, geom_dir, progress, *stage_hooks):      # partial and started since 2.4
        progress(0.05, "merging touching faces: 3 bodies")
        time.sleep(1.5)                       # a native call that cannot report
        raise ValueError("stop here")

    monkeypatch.setattr(core.simulate, "simulate", slow)
    q = queue.Queue()
    worker.run_job("simulate", {}, str(tmp_path), str(tmp_path), {}, q)
    events = []
    while not q.empty():
        events.append(q.get())
    beats = [e for e in events if e.get("heartbeat")]
    assert len(beats) >= 5
    assert all(e["message"].startswith("merging touching faces: 3 bodies · ") and e["message"].endswith(" s") for e in beats)
    assert events[-1]["type"] == "error"


def test_the_real_heartbeat_is_well_inside_the_stall_limit():
    assert worker.HEARTBEAT_S * 6 <= appmod.STALL_S


def test_a_stage_with_no_progress_for_a_minute_says_so_in_the_progress_line():
    stage = dict(message="thermal solve", since=time.monotonic() - appmod.STALL_S - 30)
    beat = dict(type="progress", message="thermal solve · 90 s", heartbeat=True)
    appmod._track_stage(stage, beat)
    assert beat["message"].endswith("no progress for 90 s, still working")
    fresh = dict(type="progress", message="thermal solve · 5 s", heartbeat=True)
    appmod._track_stage(dict(message="thermal solve", since=time.monotonic() - 5), fresh)
    assert "no progress" not in fresh["message"]
    # real progress restarts the clock
    moved = dict(type="progress", message="structural solve")
    appmod._track_stage(stage, moved)
    assert stage["message"] == "structural solve" and time.monotonic() - stage["since"] < 1
