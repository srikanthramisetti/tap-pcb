"""Copper current solve against R = rho L / (w t), and the sad paths."""
import pytest

from core import copperflow
from core.selftest import HEAD

RHO, T_UM = 1.68e-8, 35.0


def strip(folder, L=40.0, w=2.0, second_layer=False):
    folder.mkdir(parents=True, exist_ok=True)
    mm = lambda v: int(round(v * 1e6))
    (folder / "o-Edge_Cuts.gm1").write_text(HEAD.format(fn="Profile,NP") + f"%ADD10C,0.1*%\nD10*\nX0Y0D02*\nG01*\nX{mm(L)}Y0D01*\nX{mm(L)}Y{mm(w)}D01*\nX0Y{mm(w)}D01*\nX0Y0D01*\nM02*\n")
    for i, where in enumerate(["Top", "Bot"] if second_layer else ["Top"]):
        pad = "%ADD11R,{}X{}*%\nD11*\nX{}Y{}D03*\n".format(L, w, mm(L / 2), mm(w / 2))
        (folder / f"c{i}.gbr").write_text(HEAD.format(fn=f"Copper,L{i + 1},{where}") + pad + "M02*\n")


def path(L, w, amps=1.0, layer=1, vias=()):
    return dict(sources=[dict(x=1.0, y=w / 2, layer=layer, amps=amps)], sinks=[dict(x=L - 1.0, y=w / 2, layer=layer, amps=amps)],
                vias=list(vias), board_t_mm=1.6)


def test_strip_resistance(tmp_path):
    strip(tmp_path)
    out = copperflow.solve(tmp_path, {}, path(40, 2), [T_UM], RHO, pad_radius_mm=1.0)
    expected = RHO * 38e-3 / (2e-3 * T_UM * 1e-6)        # centre to centre of the two terminals
    assert out["drop_V"][0] / 1.0 == pytest.approx(expected, rel=0.08)
    assert out["joule_W"] == pytest.approx(out["drop_V"][0] * 1.0, rel=0.02)      # P = I V
    assert out["peak_A_per_mm2"] == pytest.approx(1.0 / (2.0 * T_UM * 1e-3), rel=0.25)


def test_two_layers_joined_by_barrels_halve_the_resistance(tmp_path):
    strip(tmp_path, second_layer=True)
    vias = [dict(x=x, y=1.0, d=0.3) for x in range(2, 39, 2)]       # a barrel every 2 mm joins the layers
    one = copperflow.solve(tmp_path, {}, path(40, 2, layer=1), [T_UM, T_UM], RHO, pad_radius_mm=1.0)
    both = copperflow.solve(tmp_path, {}, path(40, 2, layer=0, vias=vias), [T_UM, T_UM], RHO, pad_radius_mm=1.0)
    assert both["resistance_mOhm"] == pytest.approx(one["resistance_mOhm"] / 2, rel=0.03)


def test_errors(tmp_path):
    strip(tmp_path)
    bad = path(40, 2)
    bad["sinks"][0]["x"] = 500.0
    with pytest.raises(ValueError, match="No copper"):
        copperflow.solve(tmp_path, {}, bad, [T_UM], RHO)
    unbalanced = path(40, 2)
    unbalanced["sinks"][0]["amps"] = 0.5
    with pytest.raises(ValueError, match="differ"):
        copperflow.solve(tmp_path, {}, unbalanced, [T_UM], RHO)
    with pytest.raises(ValueError, match="thicknesses"):
        copperflow.solve(tmp_path, {}, path(40, 2), [T_UM, T_UM], RHO)


def test_api_and_thermal_coupling(tmp_path):
    from fastapi.testclient import TestClient

    from core import sample
    from core.simulate import Prepared
    from server import app as srv

    geom = tmp_path / "bodies"
    p = sample.project(geom)                    # with its Gerber files; the net runs along the 2.5 mm trace at R1
    net = "".join(f"317{'NETA':<17}{ref:<6} {pin:<4}  A01X{int(x * 1000):+07d}Y{int(sample.CENTRE[1] * 1000 - 30000):+07d}X0000Y0000R000S0\n" for ref, pin, x in (("J1", "1", 79.0), ("U1", "1", 90.0)))
    (tmp_path / "fab" / "n.d356").write_text("P  CODE 00\nP  UNITS CUST 1\n" + net)
    with TestClient(srv.app, base_url="http://127.0.0.1", headers={"x-token": srv.TOKEN}) as c:
        c.post("/api/new")
        c.post("/api/fab", files=[("files", (f.name, f.read_bytes())) for f in (tmp_path / "fab").iterdir()])
        assert c.get("/api/currents/nets").json() == {"NETA": ["J1", "U1"]}
        path = dict(net="NETA", source="J1", amps=1.0, sinks=[dict(ref="U1", amps=0.4)])
        missing = c.post("/api/currents/run", json=dict(paths=[path]))
        assert missing.status_code == 400 and "copper thickness of every layer" in missing.json()["detail"]
        srv.session.project["pcb"] = p["pcb"]
        bad = c.post("/api/currents/run", json=dict(paths=[path]))
        assert bad.status_code == 400 and "add up" in bad.json()["detail"]
        st = c.post("/api/currents/run", json=dict(paths=[dict(net="NETA", source="J1", amps=1.0, sinks=[dict(ref="U1")])])).json()
        res = st["project"]["currents"]["results"][0]
        assert res["joule_W"] == pytest.approx(res["drop_V"][0] * 1.0, rel=0.03) and res["sinks"][0]["assumed"]
        # the Joule heat reaches the thermal model as heat on board nodes, conserving watts
        p["currents"] = st["project"]["currents"]
        prep = Prepared(p, geom)
        prep.thermal()
        assert prep.board_heat[1].sum() == pytest.approx(res["joule_W"], rel=1e-5)
