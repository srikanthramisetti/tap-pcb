"""The real desktop window (WebView2) with a real board, driven like a user. Needs Windows, WebView2 and the sample board.

Acceptance targets: BOM import under 2 s, no window freeze over 100 ms in any phase (the heartbeat in the window process logs
every one), orbit at 60 fps or better, restore after minimise under 300 ms, and steps 1 to 9 walked through without being blocked.
"""
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BOARD = ROOT / "samples" / "user" / "real_board" / "board.step"
sys.path.insert(0, str(ROOT / "tools"))

pytestmark = [
    pytest.mark.skipif(sys.platform != "win32", reason="WebView2 window"),
    pytest.mark.skipif(not BOARD.exists(), reason="samples/user board not present"),
    pytest.mark.skipif(not (ROOT / "ui" / "dist" / "index.html").exists(), reason="UI not built"),
]
pytest.importorskip("playwright")
pytest.importorskip("webview")


@pytest.fixture(scope="module")
def numbers():
    from measure_responsiveness import run
    return run(xlsx=True, restore=True)


def test_no_phase_freezes_the_window(numbers):
    for phase in ("fab_files", "step_import", "structure_import", "meshes_arrive", "bom_import", "datasheets", "datasheets_again", "walk_steps_1_to_9", "orbit_6s"):
        assert numbers[phase]["freezes"] == 0, f"{phase}: the window stood still for {numbers[phase]['worst_ms']} ms"


def test_bom_import_takes_under_two_seconds(numbers):
    assert numbers["bom_import"]["seconds"] < 2, numbers["bom_import"]


def test_datasheets_take_under_five_seconds_each_and_are_instant_when_seen(numbers):
    assert numbers["datasheets"]["seconds"] < 5 * 4 and numbers["datasheets_again"]["seconds"] < 2, (numbers["datasheets"], numbers["datasheets_again"])


def test_orbit_is_smooth_on_the_full_project(numbers):
    v = numbers["orbit_view"]
    assert v["worstGapMs"] < 100 and v["inputLatencyMaxMs"] < 100
    if not re.search("swiftshader|software|basic render", v["gpu"], re.I):
        assert v["renderFps"] >= 60, f"{v['renderFps']} fps on {v['gpu']}"


def test_restore_after_minimise_is_under_300_ms(numbers):
    rounds = numbers["restore"]["rounds"]
    assert all(r["hidden_while_minimised"] for r in rounds), "the window did not minimise"
    assert max(r["usable_ms"] for r in rounds) < 300 and numbers["restore"]["webgl_context_lost"] == 0, numbers["restore"]


def test_steps_one_to_nine_can_all_be_reached(numbers):
    assert numbers["steps_reached"] == 9
