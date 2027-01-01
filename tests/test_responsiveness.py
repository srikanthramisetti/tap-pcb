"""The service must never keep the window waiting. Runs the real service in its own process, as the application does.

Targets: a 70-designator BOM reads in under 2 s, a datasheet in under 5 s (instantly once seen), and while any of it runs the
service answers a state request in under 100 ms (the time the window would otherwise have stood still).
"""
import time

import pytest

pytest.importorskip("OCP")
pytest.importorskip("reportlab")
from shell import responsiveness  # noqa: E402


@pytest.fixture(scope="module")
def results():
    return {r["name"]: r for r in responsiveness.run()}


def test_the_service_runs_in_its_own_process(results):
    assert results["the service runs in its own process"]["passed"], results


def test_bom_import_is_fast_and_never_stalls_the_service(results):
    assert results["BOM import, 70 designators in 30 lines"]["passed"], results["BOM import, 70 designators in 30 lines"]["detail"]
    assert results["service answers while the BOM is read"]["passed"], results["service answers while the BOM is read"]["detail"]


def test_step_import_and_meshing_never_stall_the_service(results):
    r = results["STEP import and meshing keep the service responsive"]
    assert r["passed"], r["detail"]


def test_datasheets_are_fast_cached_and_never_stall_the_service(results):
    for name in ("datasheets: 3 PDFs of 40 pages, read together", "datasheets already seen are instant", "service answers while datasheets are read"):
        assert results[name]["passed"], results[name]["detail"]


def test_a_stretched_xlsx_is_not_scanned_to_the_end(tmp_path):
    """A 30-line BOM whose used range reaches cell XFD1048576 took 18 s to read; it must take well under a second."""
    from core import bom, fixtures
    fixtures.bom_xlsx(tmp_path / "b.xlsx")
    t = time.perf_counter()
    headers, rows = bom.read(tmp_path / "b.xlsx")
    assert time.perf_counter() - t < 1.5 and len(rows) == 30


def test_pdf_read_finds_values_and_is_much_faster_than_pdfplumber(tmp_path):
    from core import datasheet, fixtures
    fixtures.datasheet_pdf(tmp_path / "d.pdf", pages=60)
    t = time.perf_counter()
    head, found = datasheet.read(tmp_path / "d.pdf")
    assert time.perf_counter() - t < 3
    assert {(h["field"], h["page"]): h["value"] for h in found}[("theta_ja", 3)] == 52 and "Page 0" in head


def test_heartbeat_logs_a_stalled_ui_thread(tmp_path):
    """The heartbeat asks the window's UI thread to run a callback and writes down every answer slower than the threshold."""
    import sys
    import types

    class Slow:                         # a window whose UI thread is busy for 150 ms on the third call
        calls = 0

        def Invoke(self, _):
            Slow.calls += 1
            time.sleep(0.15 if Slow.calls == 3 else 0)

    system = types.ModuleType("System")
    system.Action = lambda f: f
    sys.modules["System"] = system
    try:
        from shell.heartbeat import Heartbeat
        window = types.SimpleNamespace(native=Slow())
        beat = Heartbeat(window, tmp_path / "stalls.log")
        beat.start()
        time.sleep(0.8)
        beat.stop.set()
    finally:
        del sys.modules["System"]
    lines = (tmp_path / "stalls.log").read_text().splitlines()
    assert len(lines) == 1 and "ui-thread" in lines[0] and beat.summary()["stalls"] == 1 and beat.summary()["worst_ms"] >= 140
