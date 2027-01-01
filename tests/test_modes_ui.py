"""Both modes in the real page, from the start screen to the PDF report."""
import os
import re
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
from test_ui import ROOT, clipped

pytestmark = pytest.mark.skipif(not (ROOT / "ui" / "dist" / "index.html").exists(), reason="UI not built")


def steps(folder):
    """The sample as a user would export it: the board and the rocket in two STEP files."""
    import cadquery as cq
    from core import sample

    box = lambda size, at: cq.Workplane("XY").box(*size).translate(at)
    board, rocket = cq.Assembly(name="board"), cq.Assembly(name="rocket")
    y = sample.BOARD_Y
    board.add(box((70, 1.6, 90), (0, y + 0.8, 0)), name="PCB")
    for name, ((sx, sy, sz), (x, z)) in sample.PARTS.items():
        board.add(box((sx, sy, sz), (x, y + 1.6 + sy / 2, z)), name=name.split()[0])
    bore = cq.Workplane("XY").circle(47).extrude(160).translate((0, 0, -80))
    rocket.add(cq.Workplane("XY").circle(49).circle(47).extrude(160).translate((0, 0, -80)), name="Airframe")
    rocket.add(box((100, 3, 110), (0, -20, 0)).intersect(bore), name="Avionics sled")
    for i, (x, z) in enumerate(sample.BOLTS, 1):
        rocket.add(cq.Workplane("XZ").circle(3).circle(1.6).extrude(8).translate((x, y, z)), name=f"Spacer:{i}")
    out = folder / "board.step", folder / "rocket.step"
    board.export(str(out[0]))
    rocket.export(str(out[1]))
    return out


@pytest.fixture
def page(tmp_path, monkeypatch):
    from server import app as service
    from shell.main import serve

    service.session.reset()
    url, server = serve()
    errors = []
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        page = browser.new_page(viewport={"width": 1500, "height": 920}, accept_downloads=True)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.goto(url)
        page.get_by_test_id("start").wait_for(timeout=20_000)
        yield page
        browser.close()
    server.should_exit = True
    service.session.reset()
    assert not errors, errors


def shot(page, name):
    page.wait_for_timeout(700)
    if os.environ.get("PCBSIM_SHOTS"):
        page.screenshot(path=str(Path(os.environ["PCBSIM_SHOTS"]) / f"{name}.png"))
    assert not clipped(page), (name, clipped(page))


def step(page, name):
    page.get_by_role("navigation", name="Steps").get_by_role("button", name=re.compile(f"^{re.escape(name)}:")).click()


def fill(page, label, value):
    page.get_by_label(label, exact=True).fill(str(value))


def part(page, name, kind, **values):
    page.locator("tr[data-id]", has_text=name).first.click()
    page.get_by_label("Type", exact=True).select_option(kind)
    for label, v in values.items():
        fill(page, label.replace("_", " "), v)


def pdf_text(page, tmp_path):
    import pypdfium2
    step(page, "Report")
    with page.expect_download(timeout=120_000) as d:
        page.get_by_role("button", name="Export PDF", exact=True).click()
    f = tmp_path / "report.pdf"
    d.value.save_as(f)
    if os.environ.get("PCBSIM_SHOTS"):
        d.value.save_as(Path(os.environ["PCBSIM_SHOTS"]) / f"{tmp_path.name}.pdf")
    return " ".join(" ".join(p.get_textpage().get_text_range() for p in pypdfium2.PdfDocument(str(f))).split())


def copper(page, tmp_path):
    """The Gerber and drill files, then the stack-up typed by hand: nothing is assumed for it."""
    from core import sample
    sample.fab(tmp_path / "fab")
    step(page, "Fab data")
    page.get_by_test_id("fab-input").set_input_files([str(f) for f in (tmp_path / "fab").iterdir()])
    page.get_by_test_id("stackup").wait_for(timeout=60_000)
    page.get_by_test_id("step-notice").get_by_text("copper plating thickness in the holes").wait_for(timeout=10_000)
    for i in range(1, 5):
        fill(page, f"Copper {i}", 35)
    for i, mm in enumerate((0.2, 1.06, 0.2), 1):
        fill(page, f"Dielectric {i}", mm)
    fill(page, "Via plating", 25)
    page.get_by_test_id("alignment").get_by_text("Orientation found automatically").wait_for(timeout=30_000)
    page.get_by_label("Show this layer over the 3D board").select_option("board-F_Cu.gtl")
    page.wait_for_timeout(1500)
    shot(page, "copper-over-board")
    page.get_by_label("Show this layer over the 3D board").select_option("")


def add_parts(page, board):
    page.get_by_test_id("file-input").set_input_files(str(board))
    page.wait_for_function("document.body.innerText.includes('bodies. Names and positions')", timeout=90_000)
    step(page, "BOM & datasheets")
    page.get_by_role("heading", name="Parts that dissipate power").wait_for()


def test_board_mode_from_a_clean_start_to_the_report_and_on_to_the_structure(page, tmp_path):
    board, _ = steps(tmp_path)
    shot(page, "start")
    page.get_by_test_id("start-board").click()
    rail = page.get_by_role("navigation", name="Steps")
    rail.get_by_role("button", name=re.compile("^Fab data")).wait_for(timeout=20_000)
    names = [t.split("\n")[1] for t in rail.get_by_role("button").all_inner_texts() if "\n" in t]
    assert names == ["PCB model", "Fab data", "BOM & datasheets", "Load", "Simulate", "Results", "Report"]
    add_parts(page, board)
    part(page, "U1", "buck", Output_voltage=5, Worst_efficiency=0.86, Rated_output=3, **{"θJC (top)": 12, "θJB": 9, "Tj max": 125})
    part(page, "U2", "ldo", Output_voltage=3.3, Rated_output=1, **{"θJC (top)": 15, "θJB": 12, "Tj max": 125, "Thermal shutdown": 130})
    part(page, "U3", "generic", Power=0.4, **{"θJC (top)": 14, "θJB": 22, "Tj max": 105})
    assert page.get_by_label("Load current").count() == 0       # it is worked out from the loads
    shot(page, "board-bom")
    step(page, "Load")
    page.get_by_test_id("step-notice").get_by_text("Enter the supply voltage").wait_for(timeout=10_000)
    fill(page, "Lowest voltage", 6.5)
    fill(page, "Highest voltage", 8.4)
    page.get_by_test_id("add-rails").click()
    page.get_by_label("What feeds U2").select_option(label="U1")
    rows = page.get_by_test_id("load-row")
    rows.nth(0).get_by_label("Maximum load").fill("1.2")
    rows.nth(1).get_by_role("button", name="Assume the rated 1 A").click()       # offered, and only taken when clicked
    rows.nth(1).get_by_text("Assumption you accepted").wait_for()
    fill(page, "Highest air temperature", 40)
    page.get_by_test_id("assumptions").get_by_text("not a measured load").wait_for(timeout=10_000)
    page.wait_for_function("document.querySelector('[data-testid=rails]')?.innerText.includes('2.2')", timeout=10_000)    # 1.2 A of its own + 1 A for the LDO
    shot(page, "board-load")
    # Q1 and R1 became parts too; nothing runs through them here.
    for label in ("Current through Q1", "Current through R1"):
        if page.get_by_label(label).count():
            page.get_by_label(label).select_option("none")
    copper(page, tmp_path)
    step(page, "Simulate")
    page.get_by_test_id("estimate").wait_for(timeout=30_000)
    shot(page, "board-simulate")
    page.get_by_test_id("simulate").click()
    page.get_by_test_id("max-load").wait_for(timeout=200_000)
    assert re.fullmatch(r"Safe load: \d+% of what you entered", page.get_by_test_id("max-factor").inner_text())
    note = page.get_by_test_id("case-note").inner_text()
    assert "5 V rail of U1 1.20 A" in note and "40 °C" in note
    # U2 was given a thermal shutdown below what the calculation reaches: no temperature is shown as if it ran there.
    assert "U2 would shut down" in note and "U2 junction" not in page.locator("body").inner_text()
    shot(page, "board-limits")
    page.get_by_role("tab", name="Temperatures").click()
    assert "U2" in page.get_by_test_id("board-parts").inner_text()
    shot(page, "board-temperatures")
    page.get_by_label("Copper layer").select_option("1")
    page.wait_for_timeout(1500)
    shot(page, "board-inner-plane")
    page.get_by_role("button", name="Heat flow").click()
    page.get_by_label("Copper layer").select_option("0")
    page.wait_for_timeout(1500)
    shot(page, "board-flow")
    text = pdf_text(page, tmp_path)
    for wanted in ("PCB only", "Maximum safe load", "datasheet rated current, accepted by you", "still air", "3.3 V rail of U2", "Safe load: ", "would shut down (above 130)", "Delivered by"):
        assert wanted in text, wanted
    # On to the structure: nothing is typed again.
    page.get_by_test_id("upgrade").click()
    page.wait_for_function("document.querySelector('[data-testid=mode]')?.innerText === 'PCB in structure'", timeout=20_000)
    assert rail.get_by_role("button").count() == 9
    step(page, "BOM & datasheets")
    page.locator("tr[data-id]", has_text="U2").first.click()
    assert page.get_by_label("Load current").input_value() == "1" and page.get_by_label("Input voltage").input_value() == "5"
    # A project is open: the start screen asks before it is closed.
    page.get_by_role("button", name="Home").click()
    page.get_by_test_id("start-structure").click()
    page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
    page.get_by_test_id("resume").click()
    assert rail.get_by_role("button").count() == 9


def test_structure_mode_from_a_clean_start_with_a_structure_bom(page, tmp_path):
    import openpyxl
    board, rocket = steps(tmp_path)
    page.get_by_test_id("start-structure").click()
    step(page, "PCB model")
    add_parts(page, board)
    part(page, "U1", "generic", Power=1.0, **{"θJC (top)": 12, "θJB": 9, "Tj max": 125})
    step(page, "Structure")
    page.get_by_test_id("file-input").set_input_files(str(rocket))
    page.get_by_role("heading", name="Materials from a structure BOM").wait_for(timeout=90_000)
    with page.expect_download() as d:
        page.get_by_role("button", name="Download template").click()
    f = tmp_path / "template.xlsx"
    d.value.save_as(f)
    book = openpyxl.load_workbook(f)
    sheet = book["Structure"]
    assert [c.value for c in sheet["A"]][1:] == ["Airframe", "Avionics sled", "Spacer"]
    sheet["A3"] = "Avionic sled plate"          # a name that only looks like the body
    sheet["B2"], sheet["C2"], sheet["B3"], sheet["B4"] = "6061-T6", 140, "PEEK", "Aluminium 6061"
    sheet.append(["Nose cone", "PEEK", None, None, 1.3])
    book.save(f)
    page.get_by_test_id("struct-bom-input").set_input_files(str(f))
    page.get_by_test_id("struct-bom").wait_for(timeout=20_000)
    assert "Row 5" in page.get_by_test_id("row-errors").inner_text() and "g/cm3" in page.get_by_test_id("row-errors").inner_text()
    assert "1 matched" in page.get_by_test_id("count-matched").inner_text() and "5 confirm" in page.get_by_test_id("count-confirm").inner_text()
    shot(page, "struct-bom")
    page.get_by_role("button", name="Confirm Avionics sled").click()
    page.get_by_test_id("count-matched").get_by_text("2 matched").wait_for(timeout=10_000)
    page.get_by_role("button", name="Use library values for Spacer:1").click()      # one answer for the material name, for every spacer
    page.get_by_test_id("count-matched").get_by_text("6 matched").wait_for(timeout=10_000)
    page.get_by_test_id("struct-review").get_by_text("Airframe", exact=True).click()
    page.get_by_text("Every value and its source").click()
    assert "template.xlsx row 2" in page.get_by_test_id("material-sources").inner_text() and "library: Aluminium 6061-T6" in page.get_by_test_id("material-sources").inner_text()
    shot(page, "struct-bom-done")
    copper(page, tmp_path)
    step(page, "Simulate")
    page.get_by_test_id("preset-quick").click()
    page.get_by_test_id("estimate").wait_for(timeout=30_000)
    page.get_by_test_id("simulate").click()
    page.get_by_role("tab", name="Hotspots").wait_for(timeout=300_000)
    text = pdf_text(page, tmp_path)
    for wanted in ("PCB in structure", "template.xlsx row 2", "rocket stands upright"):
        assert wanted in text, wanted
