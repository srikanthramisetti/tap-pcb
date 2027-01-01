"""The 3D view must stay smooth with a board and a heavy airframe loaded. Runs in the installed Edge on the real GPU.

Targets from the user: 60 fps while orbiting, no freeze over 200 ms, input latency under 100 ms. Skipped where Edge or the
sample board is missing. Software rendering (a machine with no GPU) would fail the frame-rate target by design, so the
frame-rate check is skipped when the page reports a software renderer.
"""
import sys
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
ROOT = Path(__file__).resolve().parent.parent
BOARD = ROOT / "samples" / "user" / "real_board" / "board.step"
sys.path.insert(0, str(ROOT / "tools"))

pytestmark = [
    pytest.mark.skipif(not (ROOT / "ui" / "dist" / "index.html").exists(), reason="UI not built"),
    pytest.mark.skipif(not BOARD.exists(), reason="samples/user board not present"),
]


@pytest.fixture(scope="module")
def page_and_numbers(tmp_path_factory):
    from make_structure import build
    from measure_perf import exercise
    from shell.main import serve

    structure = build(str(tmp_path_factory.mktemp("s") / "structure.step"))
    url, server = serve()
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", args=["--force_high_performance_gpu"])
        page = b.new_page(viewport={"width": 1500, "height": 950})
        page.goto(url)
        page.get_by_test_id("start-structure").click()
        page.wait_for_timeout(800)
        numbers = exercise(page, BOARD, structure)
        yield page, numbers
        b.close()
    server.should_exit = True
    from server import app
    app.session.reset()      # the next test starts from an empty project, as in a fresh app


def test_orbit_is_smooth(page_and_numbers):
    _, n = page_and_numbers
    orbit, zoom, idle = n["orbit"], n["zoom"], n["idle"]
    assert orbit["calls"] < 60, f"{orbit['calls']} draw calls: the board's bodies should be merged"
    assert idle["renderFps"] == 0, "the view must not redraw when nothing changes"
    for phase in (orbit, zoom, idle):
        assert phase["worstGapMs"] < 200, f"froze for {phase['worstGapMs']:.0f} ms"
        assert phase["longTaskMaxMs"] < 200
        assert phase["inputLatencyMaxMs"] < 100
    if not __import__("re").search("swiftshader|software|basic render", orbit["gpu"], __import__("re").I):
        assert orbit["renderFps"] >= 60, f"{orbit['renderFps']} fps while orbiting on {orbit['gpu']}"


def test_a_project_edit_does_not_block_the_service(page_and_numbers):
    _, n = page_and_numbers
    ms, bodies = n["project_put_ms"]
    assert bodies > 50 and ms < 100, f"saving a project edit took {ms:.0f} ms (the autosave must run later, off the request)"


def test_debug_overlay_and_notice(page_and_numbers):
    page, _ = page_and_numbers
    page.keyboard.press("Control+Shift+D")
    page.wait_for_timeout(900)
    text = page.get_by_test_id("perf-overlay").inner_text()
    assert "draw calls" in text and "GPU" in text and "triangles" in text
    page.keyboard.press("Control+Shift+D")
    assert page.get_by_test_id("perf-overlay").count() == 0
    # An incomplete step explains itself and never blocks.
    rail = page.get_by_role("navigation", name="Steps").get_by_role("button")
    rail.nth(3).click()
    page.get_by_test_id("step-notice").wait_for(timeout=5000)
    assert "counts as 0 W" in page.get_by_test_id("step-notice").inner_text(), "the list of parts that dissipate power fills itself from the STEP model"
    page.get_by_role("button", name="Continue anyway").click()
    page.get_by_role("heading", name="05Placement").wait_for(timeout=5000)
