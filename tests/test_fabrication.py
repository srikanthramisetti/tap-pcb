"""Fabrication import: a hand-written board with a known answer, then the real fixtures when they are present."""
import shutil
from pathlib import Path

import pytest

from core import fabrication

from core.selftest import POS, synthetic_board as board


def test_known_board(tmp_path):
    rec, parsed, _ = fabrication.analyse(board(tmp_path))
    kinds = {l["file"]: (l["kind"], l["side"]) for l in rec["layers"]}
    assert kinds["b-F_Cu.gtl"] == ("copper", "top") and kinds["b-Edge_Cuts.gm1"][0] == "outline" and kinds["b.drl"][0] == "drill"
    assert rec["outline"] == pytest.approx([0, 0, 20, 10], abs=0.01)
    assert rec["copper"][0]["fraction"] == pytest.approx(0.5, abs=0.03)   # 10 x 10 of 20 x 10 mm
    assert rec["holes"] == [dict(x=10.0, y=5.0, d=0.3, plated=rec["holes"][0]["plated"], span=None, file="b.drl")]
    assert [p["ref"] for p in rec["parts"]] == ["C1", "R1"] and rec["parts"][1]["side"] == "bottom"
    assert not [c for c in rec["checks"] if c["level"] == "warn"]


def test_mil_positions_are_flagged(tmp_path):
    rec, _, _ = fabrication.analyse(board(tmp_path, POS.replace("C_0402,5.0,5.0", "C_0402,196.85,196.85").replace("R_0402,15.0,5.0", "R_0402,590.55,196.85")))
    warn = [c["text"] for c in rec["checks"] if c["level"] == "warn"]
    assert warn and "mils" in warn[0]


def test_user_override_wins(tmp_path):
    folder = board(tmp_path)
    rec, _, _ = fabrication.analyse(folder, {"b-F_Cu.gtl": dict(kind="silk", side="top")})
    assert not rec["copper"] and next(l for l in rec["layers"] if l["file"] == "b-F_Cu.gtl")["auto"] is False


def test_pnp_in_mils_and_title_block(tmp_path):
    f = tmp_path / "p.csv"
    f.write_text("Altium pick and place\nUnits: mil\nDesignator,Comment,Layer,Footprint,Center-X(mil),Center-Y(mil),Rotation\nC1,1u,TopLayer,0402,1000mil,500mil,90\n")
    parts = fabrication.read_pnp(f)
    assert parts[0]["x"] == pytest.approx(25.4) and parts[0]["y"] == pytest.approx(12.7) and parts[0]["rot"] == 90


def test_zip_is_flat_and_safe(tmp_path):
    import zipfile
    z = tmp_path / "x.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("../../evil.gbr", "x")
        zf.writestr("sub/ok.gbr", "y")
    out = tmp_path / "out"
    fabrication.unpack([z], out)
    assert sorted(p.name for p in out.iterdir()) == ["evil.gbr", "ok.gbr"] and not (tmp_path / "evil.gbr").exists()


def test_api_round_trip(tmp_path):
    from fastapi.testclient import TestClient
    from server import app as srv

    folder = board(tmp_path / "in")
    with TestClient(srv.app, base_url="http://127.0.0.1", headers={"x-token": srv.TOKEN}) as c:
        c.post("/api/new")
        files = [("files", (p.name, p.read_bytes())) for p in folder.iterdir()]
        st = c.post("/api/fab", files=files).json()
        assert st["project"]["fab"]["copper"][0]["fraction"] > 0.4
        r = c.get("/api/fab/render", params=dict(files="b-F_Cu.gtl|b-Edge_Cuts.gm1"))
        assert r.content[:4] == b"\x89PNG" and r.headers["x-raster"]
        st = c.post("/api/fab/layers", json=dict(overrides={"b-F_Cu.gtl": dict(kind="other", side="none")})).json()
        assert not st["project"]["fab"]["copper"]
        saved = tmp_path / "p.pcbsim"
        assert c.post("/api/save", json=dict(path=str(saved))).status_code == 200
        c.post("/api/new")
        assert c.post("/api/open", files=dict(file=("p.pcbsim", saved.read_bytes()))).status_code == 200
        r = c.get("/api/fab/render", params=dict(files="b-Edge_Cuts.gm1"))     # files came back with the project
        assert r.status_code == 200
        assert c.post("/api/fab", files=[("files", ("x.exe", b"MZ"))]).status_code == 400


USER = Path(__file__).resolve().parent.parent / "samples" / "user"


@pytest.mark.skipif(not USER.is_dir(), reason="samples/user is not in the repository")
@pytest.mark.parametrize("name,copper,min_parts", [("real_board", 4, 50), ("rp2350b", 2, 40), ("altium_mb1848", 4, 100), ("altium_webench", 4, 10)])
def test_real_boards(tmp_path, name, copper, min_parts):
    src = USER / name
    if not src.is_dir():
        pytest.skip(f"{name} not exported")
    for p in src.rglob("*"):
        if p.is_file():
            shutil.copy(p, tmp_path / p.name)
    rec, _, nets = fabrication.analyse(tmp_path)
    assert len(rec["copper"]) == copper and len(rec["parts"]) >= min_parts and rec["holes"] and nets
    assert all(0 < c["fraction"] < 1 for c in rec["copper"])
