"""Power rows are linked to the parts library by the BOM part number, and each row says exactly what it still needs."""
import json

from fastapi.testclient import TestClient

from core import components

BOM = [("U6", "IRLR7843TRPBF", "TO-252"), ("U7", "IRLR7843TRPBF", "TO-252"), ("U4", "TLP 281-4", "SOIC-16"),
       ("U1", "TLV62569DBVR", "SOT-23-5"), ("U2", "TPS56C215RNNR", "QFN-18")]


def _setup(monkeypatch, tmp_path, lib):
    from server import app as A
    monkeypatch.setenv("PCBSIM_HOME", str(tmp_path))
    (tmp_path / "parts_library.json").write_text(json.dumps(lib), encoding="utf-8")
    A.session.reset()
    A.session.project["bom"] = dict(parts=[dict(ref=r, value="x", footprint=f, mpn=m, manufacturer="") for r, m, f in BOM])
    kinds = {"U6": "transistor", "U7": "transistor"}
    A.session.project["bodies"] = [dict(id=f"b{i}", name=r, ref=r, role="component", part=kinds.get(r, "ic"), group="board", bbox=[[0, 0, 0], [1, 1, 1]], volume=1.0)
                                   for i, (r, _, _) in enumerate(BOM)]
    return A


def test_rows_get_part_number_and_library_values(monkeypatch, tmp_path):
    A = _setup(monkeypatch, tmp_path, {"IRLR7843TRPBF": {"theta_jc": 1.05, "theta_ja": 50, "rds_on_mOhm": 3.3, "source": "R237495.pdf"},
                                       "TLP 281-4": {"tj_max": 125, "source": "TLP281-4_DS.pdf"}})
    assert A._auto_components() == 5
    rows = {c["name"]: c for c in A.session.project["components"]}
    assert rows["U6"]["mpn"] == rows["U7"]["mpn"] == "IRLR7843TRPBF"
    assert (rows["U6"]["type"], rows["U6"]["rds_on_mOhm"], rows["U6"]["theta_jc"]) == ("mosfet", 3.3, 1.05)
    assert rows["U4"]["mpn"] == "TLP 281-4" and rows["U4"]["tj_max"] == 125
    assert rows["U1"]["mpn"] == "TLV62569DBVR" and "theta_ja" not in rows["U1"]      # not in the library yet: still carries its part number


def test_rows_relink_when_the_library_gets_the_part_later(monkeypatch, tmp_path):
    A = _setup(monkeypatch, tmp_path, {})
    A._auto_components()
    u1 = next(c for c in A.session.project["components"] if c["name"] == "U1")
    assert "theta_ja" not in u1
    components.save_part("TLV62569DBVR", {"theta_ja": 90, "rds_on_mOhm": 100})
    c = TestClient(A.app, base_url="http://127.0.0.1")
    r = c.post("/api/components/auto", headers={"x-token": A.TOKEN})
    assert r.status_code == 200
    assert next(c for c in A.session.project["components"] if c["name"] == "U1")["theta_ja"] == 90
