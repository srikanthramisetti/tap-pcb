"""The parts library reaches the parts of the open project at once: after a datasheet or a BOM is added, replaced, edited or removed.
In 3.0 a saved datasheet changed only the library file, and a replaced one never reached a part that already had a value."""
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core import components, project as projectfile

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def app(monkeypatch, tmp_path):
    from server import app as A
    monkeypatch.setenv("PCBSIM_HOME", str(tmp_path))
    monkeypatch.setattr(A, "_copper", lambda: [])        # the copper gate has its own tests
    A.session.reset()
    A.session.project["bodies"] = [dict(id=f"b{i}", name=r, ref=r, role="component", part=k, group="board", bbox=[[i * 5, 0, 0], [i * 5 + 3, 3, 1]], volume=9.0)
                                   for i, (r, k) in enumerate((("U1", "ic"), ("U2", "ic"), ("Q1", "transistor")))]
    A.client = TestClient(A.app, base_url="http://127.0.0.1", headers={"x-token": A.TOKEN})
    yield A
    A.session.reset()


def bom(A, **mpn):
    text = "Reference,Value,Footprint,MPN\n" + "".join(f"{r},x,QFN,{m}\n" for r, m in mpn.items())
    return A.client.post("/api/bom", files=dict(file=("b.csv", text.encode()))).json()


def save(A, name, source="a.pdf", **values):
    return A.client.post("/api/library", json=dict(part_number=name, part=dict(values, sources={k: f"{source} p.4" for k in values}, source=source))).json()


def row(st, name):
    return next(c for c in st["project"]["components"] if c["name"] == name)


def current(A):
    """Pretends the last run used the inputs as they are."""
    A.session.results = dict(inputs=projectfile.fingerprint(A.session.project), board_view=dict(names=[]), components=[], bodies=[])


def test_a_datasheet_reaches_the_parts_when_saved_replaced_and_removed(app):
    bom(app, U1="BUCK-5000", U2="BUCK-5000", Q1="NFET-30X")
    current(app)
    st = save(app, "BUCK-5000", theta_jc=50, tj_max=125)
    assert st["updated"] == ["U1", "U2"] and row(st, "U1")["theta_jc"] == 50 and row(st, "U1")["sources"]["theta_jc"] == "a.pdf p.4"
    assert st["results"] and st["stale"]                 # the old results stay visible, marked as out of date
    assert next(d for d in st["bom"]["datasheets"] if d["part_number"] == "BUCK-5000")["in_library"] and "BUCK-5000" in st["library"]

    st["project"]["components"][1]["tj_max"] = 150      # U2: typed over
    st["project"]["components"][1]["psi_jt"] = 3        # and a value the datasheet did not have
    app.client.put("/api/project", json=st["project"])
    current(app)
    st = save(app, "BUCK-5000", source="b.pdf", theta_jc=1.05, tj_max=130, theta_jb=9, psi_jt=1)
    assert [row(st, "U1").get(k) for k in ("theta_jc", "tj_max", "theta_jb", "psi_jt")] == [1.05, 130, 9, 1]
    assert [row(st, "U2").get(k) for k in ("theta_jc", "tj_max", "theta_jb", "psi_jt")] == [1.05, 150, 9, 3]
    assert row(st, "U1")["source"] == "b.pdf" and st["stale"]

    st = app.client.post("/api/library/remove", json=dict(part_number="BUCK-5000")).json()
    assert "theta_jc" not in row(st, "U1") and "library_key" not in row(st, "U1") and "BUCK-5000" not in st["library"]
    assert row(st, "U2")["tj_max"] == 150 and row(st, "U2")["psi_jt"] == 3 and "theta_jc" not in row(st, "U2")
    assert app.client.post("/api/library/remove", json=dict(part_number="BUCK-5000")).status_code == 404


def test_a_replaced_or_removed_bom_moves_the_parts_to_their_new_entries(app):
    save(app, "BUCK-5000", theta_jc=50, tj_max=125)
    save(app, "NFET-30X", theta_jc=2, rds_on_mOhm=3.3)
    st = bom(app, U1="BUCK-5000", U2="BUCK-5000", Q1="NFET-30X")
    assert row(st, "Q1")["type"] == "mosfet" and row(st, "Q1")["rds_on_mOhm"] == 3.3
    save(app, "LDO-99Z", theta_jc=7)
    app.session.project["components"][1]["mpn"] = "LDO-99Z"         # the user says U2 is another part
    current(app)
    st = bom(app, U1="LDO-99Z", U2="BUCK-5000", Q1="OTHER-1")
    assert (row(st, "U1")["mpn"], row(st, "U1")["theta_jc"]) == ("LDO-99Z", 7) and "tj_max" not in row(st, "U1") and st["stale"]
    assert (row(st, "U2")["mpn"], row(st, "U2")["theta_jc"]) == ("LDO-99Z", 7)
    assert row(st, "Q1")["type"] == "generic" and "rds_on_mOhm" not in row(st, "Q1")
    st = app.client.post("/api/bom/remove").json()
    assert st["project"]["bom"] is None and st["bom"] is None and "theta_jc" not in row(st, "U1") and "mpn" not in row(st, "U1")
    assert row(st, "U2")["theta_jc"] == 7               # its part number was typed, not taken from the BOM


def test_a_cleared_value_stays_cleared_and_an_unchanged_library_leaves_results_current(app):
    st = bom(app, U1="BUCK-5000")
    st = save(app, "BUCK-5000", theta_jc=50, theta_ja=60)
    row(st, "U1")["theta_ja"] = None
    app.client.put("/api/project", json=st["project"])
    current(app)
    st = save(app, "BUCK-5000", theta_jc=50, theta_ja=60)
    assert row(st, "U1").get("theta_ja") is None and not st["stale"]
    assert row(save(app, "BUCK-5000", theta_jc=50, theta_ja=65), "U1").get("theta_ja") is None


def test_rows_of_a_3_0_project_learn_what_came_from_the_library():
    """There a row held no record. A value equal to the library follows it; one that differs was typed and stays."""
    old = {"IRLR7843TRPBF": dict(theta_jc=50, rds_on_mOhm=3.3, sources=dict(theta_jc="R.pdf p.1"), source="R.pdf")}
    new = {"IRLR7843TRPBF": dict(theta_jc=1.05, rds_on_mOhm=3.3, sources=dict(theta_jc="R.pdf p.1"), source="R.pdf")}
    base = dict(type="mosfet", mpn="IRLR7843TRPBF", library_key="IRLR7843TRPBF", rds_on_mOhm=3.3, sources=dict(theta_jc="R.pdf p.1"))
    u6, u8, bom_row = dict(base, theta_jc=50), dict(base, theta_jc=1.2), dict(mpn="IRLR7843TRPBF")
    for c in (u6, u8):
        components.link(c, old, bom_row, "transistor")
        components.link(c, new, bom_row, "transistor")
    assert u6["theta_jc"] == 1.05 and u8["theta_jc"] == 1.2 and u8["sources"]["theta_jc"] == components.TYPED


@pytest.mark.skipif(not (ROOT / "ui" / "dist" / "index.html").exists(), reason="UI not built")
def test_the_page_follows_the_library_without_a_restart(app, tmp_path):
    sync_api = pytest.importorskip("playwright.sync_api")
    from reportlab.pdfgen import canvas
    from shell.main import serve
    from test_ui import clipped

    def pdf(name, jc):
        c = canvas.Canvas(str(tmp_path / name))
        for n, line in enumerate(["BUCK-5000 step-down converter", f"Thermal resistance junction to case (top) RthetaJC {jc} \xb0C/W", "Junction temperature TJ max 125 \xb0C"]):
            c.drawString(40, 800 - n * 20, line)
        c.save()
        return str(tmp_path / name)

    table = tmp_path / "bom.csv"
    table.write_text("Reference,Value,Footprint,MPN\nU1,x,QFN,BUCK-5000\nU2,x,QFN,BUCK-5000\n")
    url, server = serve()
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        page = b.new_page(viewport={"width": 1500, "height": 950})
        page.goto(url)
        page.get_by_role("navigation", name="Steps").get_by_role("button").nth(3).click()
        page.get_by_test_id("bom-input").set_input_files(str(table))
        jc = page.get_by_role("textbox", name="θJC (top)", exact=True)
        pick = lambda n: page.locator("tr[data-id]", has_text=n).first.click()
        see = lambda v: sync_api.expect(jc).to_have_value(v, timeout=10_000)
        page.locator("tr[data-id]", has_text="U1").first.wait_for(timeout=10_000)
        pick("U2")
        jc.fill("4")                                    # typed by the user
        pick("U1")
        for name, value in (("BUCK-5000.pdf", "12.5"), ("BUCK-5000 rev B.pdf", "8.5")):
            page.get_by_test_id("pdf-input").set_input_files(pdf(name, value))
            page.get_by_role("button", name="Save confirmed values for BUCK-5000").click(timeout=30_000)
            sync_api.expect(page.get_by_role("button", name="Save confirmed values for BUCK-5000")).to_have_count(0, timeout=10_000)
            see(value)                                  # U1 is still selected and shows the new value
            assert value in page.get_by_test_id("library").inner_text()
        pick("U2")
        see("4")
        assert "library 8.5" in page.get_by_test_id("library-differs").inner_text()
        if os.environ.get("PCBSIM_SHOTS"):
            page.screenshot(path=str(Path(os.environ["PCBSIM_SHOTS"]) / "library.png"))
        assert not clipped(page), clipped(page)
        page.get_by_role("button", name="Use the library's values").click()
        see("8.5")
        page.get_by_test_id("library").get_by_role("button", name="Edit BUCK-5000").click()
        card = page.locator("section", has=page.get_by_role("heading", name="Enter BUCK-5000 by hand"))
        card.get_by_role("textbox", name="θJC (top)", exact=True).fill("9.5")
        card.get_by_label("Source").fill("rev C page 5")
        card.get_by_role("button", name="Save to library").click()
        sync_api.expect(card).to_have_count(0, timeout=10_000)
        see("9.5")
        page.get_by_role("button", name="Remove BUCK-5000").click()
        page.get_by_role("button", name="Remove BUCK-5000").click()
        see("")
        page.get_by_role("button", name="Remove BOM").click()
        page.get_by_role("button", name="Remove BOM").click()
        sync_api.expect(page.get_by_role("heading", name="Datasheets the solver needs")).to_have_count(0, timeout=10_000)
        b.close()
    server.should_exit = True
