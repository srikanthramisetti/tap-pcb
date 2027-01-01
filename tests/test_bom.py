"""BOM import (KiCad, Altium and supplier layouts), reconciliation, datasheet needs and batch PDF matching."""
import glob
import io
from pathlib import Path

import pytest

from core import bom

CSV = """Title,My board
Some,notes
Reference,Value,Footprint,Manufacturer,Manufacturer-PN,Qty
"C1, C2",100n,C_0402,Murata,GRM155,2
R1-R3,10k,R_0402,,,3
U1,TPS62130,QFN-16,TI,TPS62130RGTR,1
U2,TPS62130,QFN-16,TI,TPS62130RGTR,1
D1,LED red,LED_0603,,,1
-,Mounting hardware,,,,1
"""


def write(tmp_path, text=CSV, name="b.csv"):
    p = tmp_path / name
    p.write_text(text)
    return p


def test_read_finds_header_below_a_title_block(tmp_path):
    headers, rows = bom.read(write(tmp_path))
    assert headers[0] == "Reference" and len(rows) == 6
    m = bom.suggest(headers)
    assert (m["ref"], m["mpn"], m["footprint"]) == (0, 4, 2)
    got, skipped = bom.apply_mapping(rows, m)
    assert [p["ref"] for p in got] == ["C1", "C2", "R1", "R2", "R3", "U1", "U2", "D1"] and skipped == 1


def test_xlsx(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Designator", "Comment", "Footprint", "MPN"])
    ws.append(["U1, U2", "MCU", "QFN", "RP2350"])
    wb.save(tmp_path / "a.xlsx")
    headers, rows = bom.read(tmp_path / "a.xlsx")
    got, _ = bom.apply_mapping(rows, bom.suggest(headers))
    assert [(p["ref"], p["mpn"]) for p in got] == [("U1", "RP2350"), ("U2", "RP2350")]


def test_expand():
    assert bom.expand("C1, C2 C5-C8, -, TP1-3, junk") == ["C1", "C2", "C5", "C6", "C7", "C8", "TP1", "TP2", "TP3"]


def test_mapping_is_remembered(tmp_path):
    headers = ["Zeta ref", "Zeta value", "Zeta other"]          # not a layout any other test uses
    assert bom.remembered(headers) is None
    bom.remember(headers, {"ref": 0, "value": 3})
    assert bom.remembered(headers) == {"ref": 0, "value": 3}
    assert bom.remembered(["Other", "Headers"]) is None


def test_reconcile_and_needed():
    parts = [dict(ref=r, value="", footprint="", mpn=m, manufacturer="") for r, m in (("U1", "TPS62130"), ("U2", "TPS62130"), ("C1", ""), ("D1", ""))]
    rec = bom.reconcile(parts, [dict(ref="U1"), dict(ref="C1"), dict(ref="Q9")], ["U1", "U2", "C1"])
    assert rec["bom_vs_pnp"]["only_a"] == ["D1", "U2"] and rec["bom_vs_pnp"]["only_c"] == ["Q9"] and rec["bom_vs_step"]["only_a"] == ["D1"]
    need = bom.needed(parts, [dict(ref="U1", part="ic"), dict(ref="U2", part="ic")], {})
    assert len(need) == 1 and need[0]["refs"] == ["U1", "U2"] and need[0]["part_number"] == "TPS62130" and not need[0]["in_library"]
    assert bom.needed(parts, [], {"TPS62130": {}})[0]["in_library"]


def test_pdf_matching_ignores_case_and_punctuation():
    assert bom.match_pdf("tps-62130.pdf", "", ["TPS62130", "LM317"]) == ["TPS62130"]
    assert bom.match_pdf("sbvs123.pdf", "Datasheet LM 317 regulator", ["LM317"]) == ["LM317"]
    assert bom.match_pdf("x.pdf", "nothing", ["TPS62130"]) == []


def test_api_flow(tmp_path):
    from fastapi.testclient import TestClient
    from reportlab.pdfgen import canvas
    from server import app as srv

    pdf = tmp_path / "TPS62130RGTR datasheet.pdf"
    c = canvas.Canvas(str(pdf))
    c.drawString(72, 700, "TPS62130RGTR step-down converter")
    c.showPage()
    c.drawString(72, 700, "Thermal resistance junction to case (top) RthetaJC 12.5 \xb0C/W")
    c.drawString(72, 680, "Junction temperature TJ max 125 \xb0C")
    c.save()
    with TestClient(srv.app, base_url="http://127.0.0.1", headers={"x-token": srv.TOKEN}) as cl:
        cl.post("/api/new")
        st = cl.post("/api/bom", files=dict(file=("b.csv", CSV.encode()))).json()
        info = st["bom"]
        assert st["project"]["bom"]["mapping"]["ref"] == 0 and {d["part_number"]: d["refs"] for d in info["datasheets"]} == {"TPS62130RGTR": ["U1", "U2"], "LED red LED_0603": ["D1"]}
        st = cl.post("/api/bom/mapping", json=dict(mapping={"ref": 0, "mpn": 3})).json()      # the manufacturer column
        assert "TI" in [d["part_number"] for d in st["bom"]["datasheets"]]
        st = cl.post("/api/bom/mapping", json=dict(mapping={"ref": 0, "mpn": 4})).json()
        assert "TPS62130RGTR" in [d["part_number"] for d in st["bom"]["datasheets"]]
        out = cl.post("/api/datasheets", files=[("files", (pdf.name, pdf.read_bytes()))]).json()
        assert out[0]["parts"] == ["TPS62130RGTR"] and not any(srv.WORK.glob("uploads/*.pdf"))
        sug = {s["field"]: s for s in out[0]["suggestions"]}
        assert sug["theta_jc"]["value"] == 12.5 and sug["theta_jc"]["page"] == 2 and "12.5" in sug["theta_jc"]["snippet"] and sug["tj_max"]["value"] == 125
        assert cl.post("/api/bom", files=dict(file=("x.csv", b"a,b\n1,2\n"))).status_code == 400


REAL = sorted(glob.glob(str(Path(__file__).resolve().parent.parent / "samples" / "user" / "boms" / "*")))


@pytest.mark.skipif(not REAL, reason="samples/user/boms is not in the repository")
@pytest.mark.parametrize("path", REAL)
def test_real_boms(path):
    headers, rows = bom.read(path)
    got, _ = bom.apply_mapping(rows, bom.suggest(headers))
    assert got and all(p["ref"] for p in got)
