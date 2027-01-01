"""The step-4 list and the datasheet card in the real UI: specific status per row, bulk edit, live formula, no label over the input."""
import json
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not (ROOT / "ui" / "dist" / "index.html").exists(), reason="UI not built")


def test_rows_status_bulk_edit_and_formula(tmp_path, monkeypatch):
    from core import components
    from server import app as A
    from shell.main import serve

    monkeypatch.setenv("PCBSIM_HOME", str(tmp_path))
    (tmp_path / "parts_library.json").write_text(json.dumps({"IRLR7843TRPBF": {"theta_jc": 1.05, "theta_ja": 50, "rds_on_mOhm": 3.3, "tj_max": 175, "source": "R237495.pdf"}}), encoding="utf-8")
    A.session.reset()
    refs = ["U6", "U7", "U8", "U9", "U1"]
    A.session.project["bom"] = dict(file="b.csv", headers=["ref", "mpn"], mapping={"ref": 0, "mpn": 1}, skipped=[], rows=5,
                                    parts=[dict(ref=r, value="x", footprint="TO-252", mpn="IRLR7843TRPBF" if r != "U1" else "TLV62569DBVR", manufacturer="") for r in refs])
    A.session.project["bodies"] = [dict(id=f"b{i}", name=r, ref=r, role="component", part="transistor" if r != "U1" else "ic", group="board",
                                        bbox=[[i, 0, 0], [i + 1, 1, 1]], volume=1.0) for i, r in enumerate(refs)]
    A._auto_components()
    url, server = serve()
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        page = b.new_page(viewport={"width": 1500, "height": 950})
        page.goto(url)
        page.get_by_role("navigation", name="Steps").get_by_role("button").nth(3).click()
        page.get_by_role("heading", name="Parts that dissipate power").wait_for(timeout=8000)
        row = lambda n: page.locator("tr[data-id]", has_text=n).first
        assert "IRLR7843TRPBF" in row("U6").inner_text()
        assert "needs load current" in row("U6").inner_text() and "type not set" not in row("U6").inner_text(), "linked: type and Rds(on) from the library"
        assert "θJC" not in row("U6").inner_text()
        assert "type not set" in row("U1").inner_text() and "needs θJC" in row("U1").inner_text()
        for r in ("U6", "U7", "U8", "U9"):
            page.get_by_label(f"Select {r}").check()
        bulk = page.get_by_test_id("bulk-edit")
        bulk.get_by_label("Set load current").fill("4")
        bulk.get_by_role("button", name="Apply to 4").click()
        page.wait_for_function("![...document.querySelectorAll('tr[data-id]')].some(r => /U[6-9]/.test(r.innerText) && r.innerText.includes('needs load current'))", timeout=5000)
        assert all("complete" in row(r).inner_text() for r in ("U6", "U7", "U8", "U9"))
        # Live formula for the selected MOSFET: I² · Rds(on) and its result, updating while typing.
        row("U6").click()
        f = page.get_by_test_id("power-formula")
        page.wait_for_function("document.querySelector('[data-testid=power-formula]')?.innerText.includes('4²')", timeout=5000)
        page.get_by_label("Current", exact=True).fill("5")
        page.wait_for_function("document.querySelector('[data-testid=power-formula]')?.innerText.includes('5²')", timeout=5000)
        assert "W" in f.inner_text() and "I²·Rds" in f.inner_text()
        assert "comes from the load current" in page.locator("body").inner_text()
        b.close()
    server.should_exit = True
    A.session.reset()


def test_datasheet_card_shows_each_value_with_its_candidates_and_nothing_over_it(tmp_path):
    """No label ('Page 1') sits on an input, the values come from their own rows, and typical and maximum Rds(on) are both offered."""
    from reportlab.pdfgen import canvas

    from server import app as A
    from shell.main import serve

    A.session.reset()
    A.session.project["bodies"] = [dict(id="b0", name="U6", ref="U6", role="component", part="transistor", group="board", bbox=[[0, 0, 0], [1, 1, 1]], volume=1.0)]
    A.session.project["bom"] = dict(file="b.csv", headers=["ref", "mpn"], mapping={"ref": 0, "mpn": 1}, skipped=[], rows=1,
                                    parts=[dict(ref="U6", value="x", footprint="TO-252", mpn="IRLR7843TRPBF", manufacturer="")])
    pdf = tmp_path / "IRLR7843TRPBF.pdf"
    c = canvas.Canvas(str(pdf))
    for n, line in enumerate(["IRLR7843TRPBF HEXFET Power MOSFET", "Thermal resistance",
                              "Junction-to-Case - - 1.05", "Junction-to-Ambient (PCB Mount) - - 50 C/W",
                              "Static Drain-to-Source On-Resistance - 2.6 3.3 mohm"]):
        c.drawString(40, 800 - n * 20, line)
    c.save()
    url, server = serve()
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        page = b.new_page(viewport={"width": 1500, "height": 950})
        page.goto(url)
        page.get_by_role("navigation", name="Steps").get_by_role("button").nth(3).click()
        page.get_by_test_id("pdf-input").set_input_files(str(pdf))
        card = page.get_by_role("heading", name="IRLR7843TRPBF.pdf")
        card.wait_for(timeout=15000)
        assert page.get_by_role("textbox", name="θJC (top)", exact=True).input_value() == "1.05"
        assert page.get_by_role("textbox", name="θJA", exact=True).input_value() == "50"
        assert page.get_by_role("textbox", name="Rds(on) mΩ", exact=True).input_value() == "3.3"
        page.get_by_role("button", name="typical 2.6").click()
        sync_api.expect(page.get_by_role("textbox", name="Rds(on) mΩ", exact=True)).to_have_value("2.6", timeout=5000)      # redrawn after the click
        # Swapped values are flagged where the user is looking.
        page.get_by_role("textbox", name="θJC (top)", exact=True).fill("60")
        page.get_by_role("alert").filter(has_text="must be smaller than θJA").wait_for(timeout=3000)
        # No hover tip that could cover an input, and the input is what is on top at its own centre.
        assert page.locator("label > span.cap[data-tip='Page 1']").count() == 0
        box = page.get_by_role("textbox", name="θJA", exact=True).bounding_box()
        top = page.evaluate("([x, y]) => document.elementFromPoint(x, y).getAttribute('aria-label')", [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2])
        assert top == "θJA"
        b.close()
    server.should_exit = True
    A.session.reset()
