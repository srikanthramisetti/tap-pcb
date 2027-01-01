"""v2.5: a connector set to Pyro is the only place a pyro channel is declared; its card follows the table, both ways."""
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not (ROOT / "ui" / "dist" / "index.html").exists(), reason="UI not built")


def test_connector_and_channel_are_one_thing(tmp_path, monkeypatch):
    from server import app as A
    from shell.main import serve

    monkeypatch.setenv("PCBSIM_HOME", str(tmp_path))
    A.session.reset()
    p = A.session.project
    p["bodies"] = [dict(id=f"b{i}", name=r, ref=r, role="component", part="connector" if r[0] == "J" else "transistor", group="board",
                        bbox=[[i, 0, 0], [i + 1, 1, 1]], volume=1.0) for i, r in enumerate(["J2", "J3", "U8"])]
    p["components"] = [dict(id="c1", name="U8", body="b2", type="mosfet", iload=10, rds_on_mOhm=3.3)]
    url, server = serve()
    channels = lambda: [(q["connector"], q["current_A"]) for q in A.session.project["power"].get("pyros", [])]
    with sync_api.sync_playwright() as pw:
        b = pw.chromium.launch(channel="msedge", args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        page = b.new_page(viewport={"width": 1500, "height": 950})
        page.goto(url)
        page.get_by_role("navigation", name="Steps").get_by_role("button").nth(5).click()
        kind, amps = lambda r: page.get_by_role("row", name=r).get_by_role("combobox"), lambda r: page.get_by_label(f"Current of {r}")
        kind("J2").select_option("pyro")
        amps("J2").fill("10")
        amps("J2").press("Tab")
        summary = page.get_by_test_id("pyro-summary")
        summary.wait_for(timeout=10_000)
        page.wait_for_function("document.querySelector('[data-testid=pyro-summary]').innerText.includes('J2: 10 A')", timeout=10_000)
        assert "No driving MOSFET set for J2" in summary.inner_text()
        page.get_by_label("Driven by").select_option("c1")
        page.get_by_label("Peak current").fill("7")            # on the channel card: the table shows the same number
        page.get_by_label("Peak current").press("Tab")
        page.wait_for_function("[...document.querySelectorAll('[aria-label=\"Current of J2\"], label')].length > 0")
        assert amps("J2").input_value() == "7"
        kind("J3").select_option("pyro")
        page.get_by_role("heading", name="Connector J3").wait_for(timeout=10_000)
        kind("J2").select_option("signal")
        page.get_by_role("heading", name="Connector J2").wait_for(state="detached", timeout=10_000)
        assert [c for c, _ in channels()] == ["J3"]
        page.get_by_role("button", name="Undo").click()         # the channels coming back from the service must not empty the history
        page.get_by_role("heading", name="Connector J2").wait_for(timeout=10_000)
        b.close()
    server.should_exit = True
    A.session.reset()
