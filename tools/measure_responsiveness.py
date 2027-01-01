"""Times every import in the real desktop window and counts window freezes while it runs.

  python tools/measure_responsiveness.py [--root <source tree>] [--inprocess] [--xlsx] [--pdfs N] [--pages N] [--exe path]

Launches the window (WebView2) with a debugging port, drives the UI like a user (fabrication files, STEP, BOM, datasheet PDFs,
orbit) and reports for each phase: seconds taken, window freezes (the heartbeat's ui-stalls.log: the window's own UI thread
answering slower than 100 ms) and the longest main-thread task inside the page. Needs samples/user/real_board and Edge WebView2.
"""
import json
import math
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "tools"))
PORT = 9334
G = HERE / "samples" / "user" / "real_board"


def make_bom(path, xlsx=False):
    """30 lines, 70 designators: one line per value and footprint, designators joined, as an export would write them."""
    import csv
    rows = list(csv.DictReader(open(G / "pos.csv")))
    by = {}
    for r in rows:
        by.setdefault((r["Val"], r["Package"]), []).append(r["Ref"])
    lines = [["Designator", "Value", "Footprint", "MPN", "Manufacturer", "Quantity"]] + [[", ".join(refs), v, p, "", "", len(refs)] for (v, p), refs in by.items()]
    if xlsx:        # Excel and Altium often leave formatting far outside the data, which stretches the used range
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        for r in lines:
            ws.append(r)
        ws["XFD1048576"].font = openpyxl.styles.Font(bold=True)
        wb.save(path)
    else:
        import io
        out = io.StringIO()
        csv.writer(out).writerows(lines)
        Path(path).write_text(out.getvalue())
    return len(lines) - 1


def make_pdfs(folder, n, pages, names):
    """Datasheet-sized PDFs with the lines the extractor looks for on some pages."""
    from reportlab.pdfgen import canvas
    out = []
    for i in range(n):
        f = folder / f"{names[i % len(names)]}.pdf"
        c = canvas.Canvas(str(f))
        for p in range(pages):
            for line in range(50):
                c.drawString(40, 800 - line * 15, f"Page {p} line {line}: operating conditions table, ordering information, pin description {line * p}")
            if p == 2:
                c.drawString(40, 40, "Junction-to-ambient thermal resistance 52 C/W")
            c.showPage()
        c.save()
        out.append(f)
    return out


class Stalls:
    def __init__(self, path):
        self.path, self.seen = Path(path), 0

    def take(self):
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        new, self.seen = lines[self.seen:], len(lines)
        ms = [int(l.split()[-2]) for l in new if l.strip().endswith("ms")]
        return dict(freezes=len(ms), worst_ms=max(ms, default=0))


def run(root=HERE, inprocess=False, xlsx=False, pdfs=4, pages=40, exe=None, restore=False):
    from playwright.sync_api import sync_playwright
    home = Path(os.environ.get("TEMP", ".")) / f"pcbsim-resp-{'old' if inprocess else 'new'}-{int(time.time())}"      # a fresh folder: the last run's browser may still hold the old one
    home.mkdir(parents=True)
    work = home / "inputs"
    work.mkdir()
    env = dict(os.environ, PCBSIM_HOME=str(home), WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=f"--remote-debugging-port={PORT}")
    if inprocess:
        env["PCBSIM_INPROCESS"] = "1"
    cmd = [str(exe)] if exe else [sys.executable, str(Path(root) / "shell" / "main.py")]
    n_bom = make_bom(work / ("bom.xlsx" if xlsx else "bom.csv"), xlsx)
    stalls, out = Stalls(home / "ui-stalls.log"), {}
    proc = subprocess.Popen(cmd, env=env, cwd=str(root))
    try:
        for _ in range(240):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=1)
                break
            except OSError:
                time.sleep(0.5)
        else:
            raise RuntimeError("the window never opened its debugging port")
        with sync_playwright() as p:
            b = p.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
            page = next(pg for c in b.contexts for pg in c.pages if "127.0.0.1" in pg.url)
            page.get_by_test_id("start-structure").click()
            page.wait_for_timeout(2500)
            stalls.take()
            page.evaluate("""() => { window.__lt = []; try { new PerformanceObserver(l => l.getEntries().forEach(e => window.__lt.push(e.duration))).observe({type: 'longtask'}) } catch (e) {} }""")
            rail = page.get_by_role("navigation", name="Steps").get_by_role("button")

            def idle():
                """The import card (or, in older versions, the overlay) is gone: the application has finished."""
                page.wait_for_function("!document.querySelector('div.fixed.inset-0.z-40, [data-testid=import-progress]')", polling=100, timeout=600_000)

            def phase(name, action, wait):
                page.evaluate("window.__lt.length = 0")
                t = time.time()
                action()
                wait()
                idle()
                out[name] = dict(seconds=round(time.time() - t, 2), **stalls.take(), page_longtask_ms=round(max(page.evaluate("window.__lt"), default=0)))

            fab = sorted(str(f) for f in (G / "gerber").glob("*")) + [str(G / "pos.csv"), str(G / "netlist.d356")]
            rail.nth(0).click()
            phase("fab_files", lambda: page.get_by_test_id("fab-input").set_input_files(fab), lambda: page.wait_for_timeout(500) or page.get_by_test_id("fab-view").wait_for(timeout=300_000))
            rail.nth(1).click()
            phase("step_import", lambda: page.get_by_test_id("file-input").set_input_files(str(G / "board.step")), lambda: page.get_by_role("heading", name="Board bodies").wait_for(timeout=300_000))
            from make_structure import build
            structure = build(str(work / "structure.step"))
            rail.nth(2).click()
            phase("structure_import", lambda: page.get_by_test_id("file-input").set_input_files(structure), lambda: page.get_by_role("heading", name="Structure bodies").wait_for(timeout=300_000))
            rail.nth(1).click()
            # every display mesh has arrived when the page stops creating geometries
            page.evaluate("window.__perf.start()")
            phase("meshes_arrive", lambda: None, lambda: _settle(page))
            rail.nth(3).click()
            bom = work / ("bom.xlsx" if xlsx else "bom.csv")
            phase("bom_import", lambda: page.get_by_test_id("bom-input").set_input_files(str(bom)), lambda: page.get_by_text(__import__("re").compile(r"\d+ lines, \d+ designators")).wait_for(timeout=600_000))
            out["bom_lines"] = n_bom
            if pdfs:
                files = make_pdfs(work, pdfs, pages, ["IRLR7843", "TLP281", "TLV62569", "TPS56C215"])
                phase("datasheets", lambda: page.get_by_test_id("pdf-input").set_input_files([str(f) for f in files]), lambda: page.get_by_text("This datasheet is for").first.wait_for(timeout=600_000))
                phase("datasheets_again", lambda: page.get_by_test_id("pdf-input").set_input_files([str(f) for f in files]), lambda: page.wait_for_function(f"[...document.querySelectorAll('button')].filter(b => b.textContent === 'Dismiss').length >= {2 * pdfs}", polling=200, timeout=600_000))
            def walk():
                """Steps 1 to 9 in order, pressing Continue anyway wherever a step says something is left: nothing may stop it."""
                names = ["Fab data", "PCB model", "Structure", "BOM & datasheets", "Placement", "Power", "Simulate", "Results", "Report"]
                reached = []
                for i, name in enumerate(names):
                    if i == 0 or not reached or reached[-1] != i:
                        rail.nth(i).click()
                    page.get_by_role("heading", name=f"{i + 1:02d}{name}").wait_for(timeout=10_000)
                    reached.append(i)
                    if i < len(names) - 1 and page.get_by_role("button", name="Continue anyway").count():
                        page.get_by_role("button", name="Continue anyway").click()
                        page.get_by_role("heading", name=f"{i + 2:02d}{names[i + 1]}").wait_for(timeout=10_000)
                        reached.append(i + 1)
                out["steps_reached"] = len(set(reached))
            phase("walk_steps_1_to_9", walk, lambda: None)
            rail.nth(1).click()
            page.wait_for_timeout(1500)
            page.evaluate("window.__perf.reset()")
            box = page.get_by_test_id("viewport").bounding_box()
            cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

            def orbit():
                page.mouse.move(cx, cy)
                page.mouse.down()
                t = time.time()
                while time.time() - t < 6:
                    a = (time.time() - t) * 3
                    page.mouse.move(cx + 220 * math.cos(a), cy + 120 * math.sin(a))
                page.mouse.up()
            phase("orbit_6s", orbit, lambda: None)
            snap = page.evaluate("window.__perf.snapshot()")
            out["orbit_view"] = {k: snap[k] for k in ("renderFps", "worstGapMs", "calls", "triangles", "gpu", "inputLatencyMaxMs")}
            b.close()
        if restore:
            import measure_desktop
            measure_desktop.PORT = PORT
            out["restore"] = measure_desktop.restore_times(3, 3.0)
    finally:
        proc.terminate()
        time.sleep(1)
    return out


def _settle(page):
    last, same = -1, 0
    for _ in range(120):
        n = page.evaluate("window.__perf.snapshot().geometries")
        same = same + 1 if n == last else 0
        last = n
        if same >= 4 and n > 0:
            return
        page.wait_for_timeout(500)


if __name__ == "__main__":
    a = sys.argv[1:]
    get = lambda k, d=None: a[a.index(k) + 1] if k in a else d
    print(json.dumps(run(Path(get("--root", HERE)), "--inprocess" in a, "--xlsx" in a, int(get("--pdfs", 4)), int(get("--pages", 40)), get("--exe"), "--restore" in a), indent=1))
