"""Measures the 3D view in a real Edge window: orbit, zoom, idle gaps, the cost of a project edit. Prints JSON.

  python tools/measure_perf.py <board.step> [structure.step] [--args "--flag --flag"] [--software] [--dpr 2]

Run it before and after a change and compare. The numbers come from the page's own debug counters (ui/src/perf.ts).
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def exercise(page, board, structure=None):
    """Loads the board (and structure), then orbits, zooms and idles. Returns the page's own counters."""
    import math
    out = {}
    rail = page.get_by_role("navigation", name="Steps").get_by_role("button")
    t0 = time.time()
    rail.nth(1).click()
    page.get_by_test_id("file-input").set_input_files(str(board))
    page.get_by_text("Board bodies").wait_for(timeout=300_000)
    out["import_board_s"] = round(time.time() - t0, 1)
    if structure:
        rail.nth(2).click()
        t0 = time.time()
        page.get_by_test_id("file-input").set_input_files(str(structure))
        page.wait_for_timeout(8000)
        out["import_structure_s"] = round(time.time() - t0, 1)
    rail.nth(1).click()
    page.evaluate("window.__perf.start()")
    last, same = -1, 0
    for _ in range(120):          # every display mesh has arrived when the geometry counter stops growing
        n = page.evaluate("window.__perf.snapshot().geometries")
        same = same + 1 if n == last else 0
        last = n
        if same >= 6 and n > 0:
            break
        page.wait_for_timeout(500)
    box = page.get_by_test_id("viewport").bounding_box()
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.evaluate("window.__perf.reset()")
    page.wait_for_timeout(4000)
    out["idle"] = page.evaluate("window.__perf.snapshot()")
    page.evaluate("window.__perf.reset()")
    page.mouse.move(cx, cy)
    page.mouse.down()
    t = time.time()
    while time.time() - t < 5:
        a = (time.time() - t) * 3
        page.mouse.move(cx + 220 * math.cos(a), cy + 120 * math.sin(a))
    page.mouse.up()
    out["orbit"] = page.evaluate("window.__perf.snapshot()")
    page.evaluate("window.__perf.reset()")
    for i in range(30):
        page.mouse.wheel(0, -120 if i % 2 == 0 else 120)
        page.wait_for_timeout(30)
    out["zoom"] = page.evaluate("window.__perf.snapshot()")
    # One project edit as the page sees it: the PUT that follows every change.
    out["project_put_ms"] = page.evaluate("""async () => {
        const tok = document.querySelector('meta[name=pcbsim-token]').content
        const s = await (await fetch('/api/state', {headers: {'x-token': tok}})).json()
        const t = performance.now()
        await fetch('/api/project', {method: 'PUT', headers: {'x-token': tok, 'content-type': 'application/json'}, body: JSON.stringify(s.project)})
        return [performance.now() - t, s.project.bodies.length] }""")
    return out


def measure(board, structure=None, extra_args=(), software=False, headless=False, dpr=1.0):
    from playwright.sync_api import sync_playwright

    from shell.main import serve

    url, server = serve()
    args = list(extra_args) + (["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] if software else [])
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=headless, args=args)
        page = b.new_page(viewport={"width": 1500, "height": 950}, device_scale_factor=dpr)
        page.goto(url)
        page.get_by_test_id("start-structure").click()
        page.wait_for_timeout(1000)
        out = {"args": args, **exercise(page, board, structure)}
        b.close()
    server.should_exit = True
    return out


if __name__ == "__main__":
    a = sys.argv[1:]
    extra = a[a.index("--args") + 1].split() if "--args" in a else []
    files = [x for x in a if x.lower().endswith((".step", ".stp"))]
    dpr = float(a[a.index("--dpr") + 1]) if "--dpr" in a else 1.0
    print(json.dumps(measure(files[0], files[1] if len(files) > 1 else None, extra, "--software" in a, dpr=dpr), indent=1))
