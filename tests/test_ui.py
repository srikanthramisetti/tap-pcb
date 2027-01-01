"""Drives the real UI in the installed Edge: tutorial, sample, assign, simulate, results, report.

Set PCBSIM_SHOTS to a folder to keep screenshots.
"""
import os
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
ROOT = Path(__file__).resolve().parent.parent


CLIPPED = """() => {
  const out = []
  const probe = document.createElement('span')
  probe.style.cssText = 'position:absolute;visibility:hidden;white-space:nowrap'
  document.body.appendChild(probe)
  for (const el of document.querySelectorAll('select')) {
    if (!el.offsetParent) continue
    const cs = getComputedStyle(el)
    probe.style.font = cs.font
    probe.textContent = el.options[el.selectedIndex]?.text ?? ''
    // Room for the text: the box minus left padding and the drop-down arrow.
    if (probe.offsetWidth > el.clientWidth - parseFloat(cs.paddingLeft) - 22) out.push('select ' + probe.textContent)
  }
  for (const el of document.querySelectorAll('button, th, td, label > span.cap')) {
    if (el.offsetParent && el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).overflowX === 'hidden') out.push(el.tagName + ' ' + el.textContent.slice(0, 30))
  }
  for (const el of document.querySelectorAll('.overflow-auto')) {
    if (el.offsetParent && el.scrollWidth > el.clientWidth + 1) out.push('needs sideways scrolling: ' + el.textContent.slice(0, 30))
  }
  probe.remove()
  return out
}"""


def clipped(page):
    return page.evaluate(CLIPPED)


def fab_files(tmp_path):
    """The sample board's own set: files of another board would not fit it, and the results would stay hidden."""
    from core import sample
    sample.fab(tmp_path / "fab")
    return [str(q) for q in (tmp_path / "fab").iterdir()]


@pytest.mark.skipif(not (ROOT / "ui" / "dist" / "index.html").exists(), reason="UI not built")
def test_main_workflow(tmp_path):
    from server import app as service
    from shell.main import serve

    service.session.reset()      # an earlier test in this process may have left a project loaded; the tutorial only shows on an empty one
    shots = Path(os.environ.get("PCBSIM_SHOTS") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    url, server = serve()
    errors = []
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        page = browser.new_page(viewport={"width": 1500, "height": 920}, accept_downloads=True)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.goto(url)
        page.get_by_test_id("tutorial-sample").click()
        page.get_by_role("heading", name="02PCB model").wait_for(timeout=120_000)
        page.wait_for_timeout(2500)
        assert not clipped(page), clipped(page)
        page.set_viewport_size({"width": 1024, "height": 700})
        page.wait_for_timeout(500)
        assert not clipped(page), clipped(page)
        page.set_viewport_size({"width": 1500, "height": 920})
        page.screenshot(path=str(shots / "2-assign.png"))

        rail = page.get_by_role("navigation", name="Steps")
        for step, name in ((1, "fab-data"), (3, "structure"), (4, "bom"), (5, "placement"), (6, "power")):
            rail.get_by_role("button").nth(step - 1).click()
            page.wait_for_timeout(1500)
            page.screenshot(path=str(shots / f"{step}-{name}.png"))
            assert not clipped(page), f"clipped text on step {step}"

        rail.get_by_role("button").nth(3).click()
        bom, pdf = tmp_path / "bom.csv", tmp_path / "TPS62130RGTR.pdf"
        bom.write_text("Reference,Value,Footprint,MPN,Qty\nU1,TPS62130,QFN-16,TPS62130RGTR,1\nU3,MCU,QFN-48,RP2350A,1\nC1,100n,C_0402,,1\n")
        from reportlab.pdfgen import canvas
        c = canvas.Canvas(str(pdf))
        c.drawString(72, 700, "TPS62130RGTR step-down converter")
        c.drawString(72, 680, "Thermal resistance junction to case (top) RthetaJC 12.5 \xb0C/W")
        c.save()
        page.get_by_test_id("bom-input").set_input_files(str(bom))
        page.get_by_role("heading", name="Datasheets the solver needs").wait_for(timeout=30_000)
        page.get_by_test_id("pdf-input").set_input_files(str(pdf))
        page.get_by_text("This datasheet is for").wait_for(timeout=60_000)
        page.wait_for_timeout(500)
        page.screenshot(path=str(shots / "4-bom-loaded.png"))
        assert not clipped(page), clipped(page)

        rail.get_by_role("button").nth(0).click()
        page.get_by_test_id("fab-input").set_input_files(fab_files(tmp_path))
        page.get_by_role("heading", name="Layer viewer").wait_for(timeout=60_000)
        page.wait_for_function("document.querySelector('[data-testid=fab-view] img')?.naturalWidth > 10", timeout=30_000)
        page.wait_for_timeout(500)
        page.screenshot(path=str(shots / "1-fab-loaded.png"))
        assert not clipped(page), clipped(page)

        rail.get_by_role("button").nth(6).click()
        # v2.4: scope and analysis before the run, each with its estimate; a body tick is one undo step.
        page.get_by_test_id("estimate").wait_for(timeout=30_000)
        page.get_by_test_id("scope-custom").click()
        tube = "document.querySelector('[aria-label=\"Simulate airframe tube\"]')"
        page.wait_for_function(f"{tube}?.checked === true", timeout=15_000)
        page.get_by_label("Simulate airframe tube").click()
        page.wait_for_function(f"{tube}?.checked === false", timeout=15_000)
        page.get_by_role("button", name="Undo").click()
        page.wait_for_function(f"{tube}?.checked === true", timeout=15_000)
        page.get_by_test_id("scope-avionics").click()
        page.get_by_test_id("preset-quick").click()
        page.wait_for_function("document.querySelector('[data-testid=estimate]')?.textContent.includes('What you will get')", timeout=15_000)
        page.wait_for_timeout(800)
        page.screenshot(path=str(shots / "7-scope.png"))
        assert not clipped(page), clipped(page)
        assert "this app" in page.get_by_test_id("app-memory").inner_text()
        page.get_by_test_id("simulate").click()
        page.get_by_role("tab", name="Hotspots").wait_for(timeout=400_000)
        page.wait_for_timeout(2500)
        page.screenshot(path=str(shots / "9-results-warnings.png"))
        for tab in ("Hotspots", "Solder", "Power"):
            page.get_by_role("tab", name=tab).click()
            page.wait_for_timeout(2000)
            page.screenshot(path=str(shots / f"9-results-{tab.lower()}.png"))
        assert "imbalance" in page.get_by_test_id("heat-balance").inner_text()          # v2.5: the live heat balance
        page.get_by_role("button", name="Heat flow").click()
        page.wait_for_timeout(1500)
        page.screenshot(path=str(shots / "9-results-flow.png"))

        rail.get_by_role("button").nth(8).click()
        with page.expect_download(timeout=120_000) as download:
            page.get_by_role("button", name="Export PDF", exact=True).click()
        download.value.save_as(shots / "report.pdf")
        assert (shots / "report.pdf").read_bytes()[:4] == b"%PDF"
        with page.expect_download(timeout=60_000) as download:
            page.get_by_role("button", name="Save .pcbsim", exact=True).click()
        download.value.save_as(shots / "sample.pcbsim")
        page.keyboard.press("Control+k")
        page.get_by_label("Search actions").fill("about")
        page.keyboard.press("Enter")
        assert "physics audit" in page.get_by_test_id("audit").inner_text().lower() and "unverified" in page.get_by_test_id("audit").inner_text().lower()
        page.get_by_role("button", name="Run validation now").click()
        page.get_by_role("cell", name="Bimaterial strip curvature (Timoshenko)").wait_for(timeout=200_000)
        page.screenshot(path=str(shots / "about.png"))
        browser.close()
    server.should_exit = True
    assert not errors, errors
