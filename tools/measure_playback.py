"""Frame time of the 3D view while a finished result plays back. Runs the board-only simulation first (about a minute).

  python tools/measure_playback.py
Uses the installed Edge on the real GPU, the way test_perf does. Prints the page's own frame counters for idle and for playback.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main():
    os.environ["PCBSIM_HOME"] = tempfile.mkdtemp(prefix="playback_")
    from fastapi.testclient import TestClient
    from playwright.sync_api import sync_playwright

    from server import app as A
    from shell.main import serve

    c = TestClient(A.app, base_url="http://127.0.0.1")
    H = {"x-token": A.TOKEN}
    A.session.reset()
    board = ROOT / "samples" / "user" / "real_board" / "board.step"
    assert c.post("/api/import?group=board", files=[("files", (board.name, board.read_bytes()))], headers=H).status_code == 200
    p = A.session.project
    for b in p["bodies"]:
        b["material"] = {"pcb": "fr4"}.get(b.get("role"), "emc")
    have = {x["body"] for x in p["components"]}
    for b in sorted((b for b in p["bodies"] if b.get("role") == "component"), key=lambda b: -b["volume"])[:10]:
        if b["id"] not in have:
            p["components"].append(dict(id=f"C{b['id']}", body=b["id"], name=b.get("ref") or b["name"], type="generic", watts=0.3, package=dict(type="leadless")))
    t0 = time.time()
    assert c.post("/api/job", json=dict(kind="simulate"), headers=H).status_code == 200
    while A.session.busy():
        time.sleep(0.5)
    assert A.session.results, [e for e in A.session.events if e.get("type") == "error"]
    print(f"simulation finished in {time.time() - t0:.1f} s; {len(A.session.results['bodies'])} bodies, frames per case: {[len(v) for v in A.session.fields.values()][:6]}", flush=True)
    url, server = serve()
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="msedge", args=["--force_high_performance_gpu"])
        page = b.new_page(viewport={"width": 1500, "height": 950})
        page.goto(url)
        page.wait_for_timeout(1500)
        page.get_by_role("navigation", name="Steps").get_by_role("button").nth(7).click()
        page.evaluate("window.__perf.start()")
        page.wait_for_timeout(6000)                      # let every mesh arrive
        page.evaluate("window.__perf.reset()")
        page.wait_for_timeout(3000)
        idle = page.evaluate("window.__perf.snapshot()")
        page.evaluate("window.__perf.reset()")
        page.get_by_role("button", name="Temperature", exact=True).click()
        page.wait_for_timeout(1500)
        page.get_by_label("Result case").select_option("cycle")
        page.evaluate("window.__perf.reset()")
        page.get_by_role("button", name="Play").click()
        page.wait_for_timeout(8000)
        assert page.get_by_role("button", name="Pause").count() == 1, "playback did not start"
        play = page.evaluate("window.__perf.snapshot()")
        for name, s in (("idle", idle), ("playback", play)):
            print(name, {k: (round(v, 1) if isinstance(v, float) else v) for k, v in s.items() if k in ("rafFps", "renderFps", "renderMsMean", "renderMsMax", "worstGapMs", "longTasks", "longTaskMaxMs", "calls", "triangles", "gpu")}, flush=True)
        b.close()
    server.should_exit = True
    A.session.reset()


if __name__ == "__main__":
    main()
