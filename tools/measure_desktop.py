"""Drives the real desktop window (pywebview + WebView2) through the browser debugging port.

  python tools/measure_desktop.py <board.step> [structure.step] [--exe path\\to\\pcbsim.exe] [--restore]

Starts shell/main.py (or the .exe) with WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS carrying --remote-debugging-port, attaches
Playwright, runs the same orbit/zoom/idle measurement as tools/measure_perf.py and, with --restore, minimises the window
and times how long the page takes to paint again after it is restored. Windows only.
"""
import ctypes
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
PORT = 9333
TITLE = None


def find_window():
    user32 = ctypes.windll.user32
    found = []
    cb = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)(lambda h, _: (found.append(h) if user32.IsWindowVisible(h) or user32.IsIconic(h) else None, True)[1])
    user32.EnumWindows(cb, 0)
    for h in found:
        n = user32.GetWindowTextLengthW(h)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(h, buf, n + 1)
        if buf.value.startswith("Thermal Analysis for PCBs"):
            return h
    return None


class Cdp:
    """Raw debugging-protocol client. Playwright's own attach forces the page to count as visible, which hides exactly what
    a restore test needs to see, so this talks to the window directly."""

    def __init__(self):
        from websockets.sync.client import connect
        tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=2))
        tab = next(t for t in tabs if t["type"] == "page" and "127.0.0.1" in t["url"])
        self.ws, self.n = connect(tab["webSocketDebuggerUrl"], max_size=None), 0

    def ev(self, js):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": "Runtime.evaluate", "params": {"expression": js, "returnByValue": True, "awaitPromise": True}}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("id") == self.n:
                return m["result"]["result"].get("value")


def restore_times(rounds=3, away=5.0):
    """Minimise, wait, restore. Milliseconds from the restore call to: the page becoming visible, its first animation
    frame, and five frames in a row each under 40 ms apart (usable). Also whether WebGL contexts were lost."""
    user32 = ctypes.windll.user32
    h = find_window()
    assert h, "window not found"
    page = Cdp()
    page.ev("""(() => { window.__r = { lost: 0, vis: 0, frames: [] }
        document.addEventListener('visibilitychange', () => { if (!document.hidden) window.__r.vis = Date.now() })
        document.querySelectorAll('canvas').forEach(c => c.addEventListener('webglcontextlost', () => window.__r.lost++))
        const tick = () => { window.__r.frames.push(Date.now()); requestAnimationFrame(tick) }
        requestAnimationFrame(tick); return 1 })()""")
    rows = []
    for _ in range(rounds):
        user32.ShowWindow(h, 6)                       # SW_MINIMIZE
        time.sleep(away)
        hidden = page.ev("document.hidden")
        page.ev("window.__r.frames.length = 0; window.__r.vis = 0")
        t = time.time() * 1000
        user32.ShowWindow(h, 9)                       # SW_RESTORE
        time.sleep(1.5)
        frames = page.ev("window.__r.frames")
        vis = page.ev("window.__r.vis")
        usable = next((frames[i + 4] for i in range(len(frames) - 4) if all(frames[i + j + 1] - frames[i + j] < 40 for j in range(4))), None)
        rows.append(dict(hidden_while_minimised=hidden, visible_ms=round(vis - t, 1) if vis else None,
                         first_frame_ms=round(frames[0] - t, 1) if frames else None, usable_ms=round(usable - t, 1) if usable else None))
    return dict(rounds=rows, webgl_context_lost=page.ev("window.__r.lost"))


def run(board, structure=None, exe=None, restore=False, extra_env="", away=5.0, rounds=3):
    from playwright.sync_api import sync_playwright
    from measure_perf import exercise

    env = dict(os.environ)
    env["PCBSIM_HOME"] = str(Path(os.environ.get("TEMP", ".")) / "pcbsim-desktop")
    env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = f"--remote-debugging-port={PORT} {extra_env}".strip()
    cmd = [str(exe)] if exe else [sys.executable, str(ROOT / "shell" / "main.py")]
    proc = subprocess.Popen(cmd, env=env, cwd=str(ROOT))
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
            page.wait_for_timeout(1500)
            out = dict(window=page.evaluate("[innerWidth, innerHeight, devicePixelRatio]"), **exercise(page, board, structure))
            b.close()
        if restore:
            out["restore"] = restore_times(rounds, away)
        return out
    finally:
        proc.terminate()


if __name__ == "__main__":
    a = sys.argv[1:]
    files = [x for x in a if x.lower().endswith((".step", ".stp"))]
    exe = a[a.index("--exe") + 1] if "--exe" in a else None
    env = a[a.index("--env") + 1] if "--env" in a else ""
    away = float(a[a.index("--away") + 1]) if "--away" in a else 5.0
    rounds = int(a[a.index("--rounds") + 1]) if "--rounds" in a else 3
    print(json.dumps(run(files[0], files[1] if len(files) > 1 else None, exe, "--restore" in a, env, away, rounds), indent=1))
