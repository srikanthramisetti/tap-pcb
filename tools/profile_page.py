"""CPU-profiles the page's main thread in the real window while one import runs and prints the heaviest functions.

  python tools/profile_page.py            (board STEP loaded first, then the synthetic airframe is imported under the profiler)
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "tools"))
PORT = 9335


def main():
    from playwright.sync_api import sync_playwright
    from make_structure import build
    home = Path(os.environ["TEMP"]) / f"pcbsim-prof-{int(time.time())}"
    home.mkdir()
    env = dict(os.environ, PCBSIM_HOME=str(home), WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=f"--remote-debugging-port={PORT}")
    proc = subprocess.Popen([sys.executable, str(HERE / "shell" / "main.py")], env=env, cwd=str(HERE))
    try:
        for _ in range(240):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=1)
                break
            except OSError:
                time.sleep(0.5)
        with sync_playwright() as p:
            b = p.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
            page = next(pg for c in b.contexts for pg in c.pages if "127.0.0.1" in pg.url)
            page.get_by_test_id("start-structure").click()
            page.wait_for_timeout(2000)
            rail = page.get_by_role("navigation", name="Steps").get_by_role("button")
            structure = build(str(home / "structure.step"))
            rail.nth(1).click()
            page.get_by_test_id("file-input").set_input_files(str(HERE / "samples/user/real_board/board.step"))
            page.get_by_role("heading", name="Board bodies").wait_for(timeout=300_000)
            page.wait_for_timeout(4000)
            rail.nth(2).click()
            cdp = page.context.new_cdp_session(page)
            cdp.send("Profiler.enable")
            cdp.send("Profiler.setSamplingInterval", {"interval": 200})
            cdp.send("Profiler.start")
            page.get_by_test_id("file-input").set_input_files(structure)
            page.get_by_role("heading", name="Structure bodies").wait_for(timeout=300_000)
            page.wait_for_timeout(6000)
            prof = cdp.send("Profiler.stop")["profile"]
            nodes = {n["id"]: n for n in prof["nodes"]}
            self_us = {}
            for nid, dt in zip(prof["samples"], prof["timeDeltas"]):
                self_us[nid] = self_us.get(nid, 0) + dt
            rows = {}
            for nid, us in self_us.items():
                f = nodes[nid]["callFrame"]
                k = f"{f['functionName'] or '(anonymous)'} {f['url'].split('/')[-1]}:{f['lineNumber']}"
                rows[k] = rows.get(k, 0) + us
            for k, us in sorted(rows.items(), key=lambda x: -x[1])[:14]:
                print(f"{us / 1000:8.0f} ms  {k}")
            b.close()
    finally:
        proc.terminate()


if __name__ == "__main__":
    main()
