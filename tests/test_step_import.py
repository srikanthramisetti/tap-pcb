"""STEP import: one row per physical component, designators as names, copper solids set aside, re-import replaces."""
import os
import tempfile
from pathlib import Path

import pytest

pytest.importorskip("OCP")


from core.fixtures import box as _box, make_step


@pytest.fixture
def step(tmp_path):
    p = tmp_path / "b.step"
    make_step(p, [
        ("R1", "R_0402", [_box(0, 0)]),
        ("U1", "QFN", [_box(10, 0, 5, 5), _box(10, 0, 0.3, 0.3, 1.0, 0.6), _box(14, 0, 0.3, 0.3, 1.0, 0.6)]),
        ("NAUO1", "Conn_Body", [_box(30, 0), _box(33, 0)]),
        ("NAUO2", "Board_copper", [_box(0, 10), _box(3, 10), _box(6, 10)]),
        ("Board_PCB", "Board_PCB", [_box(-5, -5, 50, 30, 0, 1.6)]),
    ])
    return p


def test_one_row_per_component_and_no_occurrence_names(step, tmp_path):
    from core import geometry
    info = {}
    bodies = geometry.read_step(step, tmp_path / "g", info)
    names = sorted(b["name"] for b in bodies)
    assert not any("NAUO" in n for n in names), names
    assert info["solids"] == 1 + 3 + 2 + 3 + 1
    assert info["skipped"] == {"Board_copper": 3}
    assert {"R1", "U1", "Board_PCB"} <= set(names)
    u1 = next(b for b in bodies if b["name"] == "U1")
    assert u1["solids"] == 3 and (tmp_path / "g" / f"{u1['id']}.brep").exists()
    # The unnamed multi-solid connector is one row, called after its product.
    assert "Conn_Body" in names and len(bodies) == 4


def test_reimport_replaces_and_keeps_choices(step):
    from fastapi.testclient import TestClient
    from server import app as A
    c = TestClient(A.app, base_url="http://127.0.0.1")
    h = {"x-token": A.TOKEN}

    def imp():
        with open(step, "rb") as f:
            return c.post("/api/import", files=[("files", ("b.step", f))], headers=h)

    A.session.reset()
    assert imp().status_code == 200
    n = len(A.session.project["bodies"])
    u1 = next(b for b in A.session.project["bodies"] if b["name"] == "U1")
    u1.update(material="alumina"); u1.setdefault("src", {})["material"] = "user"
    old_id = u1["id"]
    assert imp().status_code == 200
    bodies = A.session.project["bodies"]
    assert len(bodies) == n, "a second import must replace the first, not add to it"
    new = next(b for b in bodies if b["name"] == "U1")
    assert new["id"] == old_id and new["material"] == "alumina"
    r1 = next(b for b in bodies if b["name"] == "R1")
    assert r1["part"] == "resistor" and r1["material"]
    assert A.session.step_info["skipped"] == {"Board_copper": 3}


def test_unnamed_components_are_named_by_position(tmp_path):
    from fastapi.testclient import TestClient
    from server import app as A
    p = tmp_path / "u.step"
    make_step(p, [("NAUO1", "Res", [_box(100, 50)]), ("NAUO2", "Cap", [_box(110, 50)]), ("Board_PCB", "Board_PCB", [_box(90, 40, 40, 20, 0, 1.6)])])
    A.session.reset()
    # Pick-and-place centres sit in a board frame 90 mm to the left and 40 mm below the STEP's frame.
    A.session.project["fab"] = {"parts": [dict(ref="R7", x=11.0, y=10.5, side="top", value="1k", package="0402"),
                                           dict(ref="C3", x=21.0, y=10.5, side="top", value="1u", package="0402")]}
    c = TestClient(A.app, base_url="http://127.0.0.1")
    with open(p, "rb") as f:
        assert c.post("/api/import", files=[("files", ("u.step", f))], headers={"x-token": A.TOKEN}).status_code == 200
    names = {b["name"] for b in A.session.project["bodies"]}
    assert {"R7", "C3"} <= names, names


def test_reimport_with_a_changed_shape_gets_a_new_id_but_keeps_choices(tmp_path):
    """The page caches display meshes by id, so a body whose shape changed must not reuse its old id."""
    from fastapi.testclient import TestClient
    from server import app as A
    c = TestClient(A.app, base_url="http://127.0.0.1")
    A.session.reset()
    first, second = tmp_path / "a.step", tmp_path / "b.step"
    make_step(first, [("U1", "QFN", [_box(0, 0, 5, 5)]), ("Board_PCB", "Board_PCB", [_box(-5, -5, 50, 30, 0, 1.6)])])
    make_step(second, [("U1", "QFN", [_box(0, 0, 8, 8)]), ("Board_PCB", "Board_PCB", [_box(-5, -5, 50, 30, 0, 1.6)])])

    def imp(p):
        with open(p, "rb") as f:
            assert c.post("/api/import", files=[("files", ("x.step", f))], headers={"x-token": A.TOKEN}).status_code == 200
    imp(first)
    u1 = next(b for b in A.session.project["bodies"] if b["name"] == "U1")
    u1.update(material="alumina"); u1.setdefault("src", {})["material"] = "user"
    old_id = u1["id"]
    imp(second)
    new = next(b for b in A.session.project["bodies"] if b["name"] == "U1")
    assert new["id"] != old_id and new["material"] == "alumina"
    pcb = next(b for b in A.session.project["bodies"] if b["name"] == "Board_PCB")
    assert pcb["id"] in {b["id"] for b in A.session.project["bodies"]} and len(A.session.project["bodies"]) == 2
