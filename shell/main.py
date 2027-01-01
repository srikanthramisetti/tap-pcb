"""Launcher: starts the local service and shows it in a native WebView2 window.

  pcbsim              open the application
  pcbsim --selftest   run the validation suite headless (exit code 0 = all pass)
  pcbsim --serve      service only, print the address (for a browser)
"""
import argparse
import multiprocessing
import os
import socket
import sys
import threading
import time
from pathlib import Path

# A windowed .exe has no stdout or stderr, and some libraries write to them unconditionally.
for _stream in ("stdout", "stderr"):
    if getattr(sys, _stream) is None:
        setattr(sys, _stream, open(os.devnull, "w", encoding="utf-8"))

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


# Chromium flags for the WebView2 window. The 3D view must use the discrete GPU where there is one (a laptop's default is the
# integrated one), keep drawing when the window is covered, and not slow its timers or free its memory in the background.
WEBVIEW_FLAGS = ("--force_high_performance_gpu --ignore-gpu-blocklist --enable-gpu-rasterization --enable-zero-copy "
                 "--disable-renderer-backgrounding --disable-background-timer-throttling --disable-backgrounding-occluded-windows "
                 "--disable-features=CalculateNativeWinOcclusion,IntensiveWakeUpThrottling")


def webview_environment(env=os.environ):
    """Adds the flags above to whatever WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS already holds (a debugging port, say)."""
    if not env.get("PCBSIM_NO_GPU_FLAGS"):
        env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = f"{env.get('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS', '')} {WEBVIEW_FLAGS}".strip()
    return env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"]


def keep_memory(window):
    """Asks WebView2 not to trim the page's memory when the window is minimised: paging it back in is what makes a restore slow.

    The browser core is created after the window is shown, so this waits for it. Runs on its own thread.
    """
    import logging
    log = logging.getLogger("pcbsim")
    from System import Action      # WebView2 objects may only be touched on the window's own thread
    from Microsoft.Web.WebView2.Core import CoreWebView2MemoryUsageTargetLevel as Level

    result = []

    def apply():
        core = window.native.webview.CoreWebView2
        if core is not None:
            core.MemoryUsageTargetLevel = Level.Normal
            result.append(str(core.MemoryUsageTargetLevel))

    for _ in range(80):
        try:
            window.native.Invoke(Action(apply))
        except Exception as e:      # older WebView2 runtimes have no such property
            log.info("memory target level not set: %s", str(e)[:200])
            return
        if result:
            log.info("memory target level now %s", result[0])
            return
        time.sleep(0.25)
    log.info("memory target level not set: browser core never appeared")


def selftest():
    from core import components, selftest as suite

    results = suite.run()
    lines = []
    for r in results:
        if r.get("skipped"):
            lines.append(f"SKIP  {r['name']}: {' '.join(r['skipped'].split())[:200]}")
        else:
            lines.append(f"{'PASS' if r['passed'] else 'FAIL'}  {r['name']}: expected {r['expected']:.6g}, got {r['got']:.6g}")
    ran = [r for r in results if not r.get("skipped")]
    lines.append(f"{sum(r['passed'] for r in ran)}/{len(ran)} passed, {len(results) - len(ran)} skipped")
    try:
        from shell.responsiveness import run as responsiveness
        fast = responsiveness()
    except Exception as e:          # a self-test that cannot start the service has found a problem
        fast = [dict(name="the service starts", passed=False, detail=f"{type(e).__name__}: {e}")]
    lines += [f"{'PASS' if r['passed'] else 'FAIL'}  responsiveness, {r['name']}: {r['detail']}" for r in fast]
    lines.append(f"{sum(r['passed'] for r in fast)}/{len(fast)} responsiveness checks passed")
    text = "\n".join(lines)
    # A windowed .exe has no console, so the result is always written to a file too.
    (components.user_dir() / "selftest.txt").write_text(text, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(text)
    return 0 if all(r["passed"] for r in results) and all(r["passed"] for r in fast) else 1


class Api:
    """Functions the page can call. Only a save-file dialog is exposed."""

    def __init__(self):
        self._window = None

    def save_dialog(self, filename):
        import webview

        chosen = self._window.create_file_dialog(webview.FileDialog.SAVE, save_filename=filename)
        if not chosen:
            return None
        return chosen if isinstance(chosen, str) else chosen[0]


def _job_object():
    """A Windows job that kills everything in it when this process ends, however it ends. The service and its worker processes
    go in it, so a crash or a kill of the window never leaves them running."""
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    class Basic(ctypes.Structure):
        _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t),
                    ("e", wintypes.DWORD), ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

    class Counters(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in "abcdef"]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("Io", Counters), ("a", ctypes.c_size_t), ("b", ctypes.c_size_t), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t)]

    job = k.CreateJobObjectW(None, None)
    info = Extended()
    info.Basic.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not job or not k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        return None, k
    return job, k


def start_backend():
    """The service runs in its own process: parsing, meshing, PDF reading and the solver then cannot hold the window's GIL or
    UI thread. Returns (url, process). PCBSIM_INPROCESS=1 runs it inside the window instead (only to compare)."""
    import subprocess

    cmd = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(Path(__file__).resolve())]
    # No stdin pipe: a service blocked reading one makes every worker process it spawns hang at start-up on Windows.
    proc = subprocess.Popen(cmd + ["--backend", "--parent", str(os.getpid())], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, creationflags=0x08000000)   # CREATE_NO_WINDOW
    try:
        job, k = _job_object()
        if job:
            k.AssignProcessToJobObject(job, int(proc._handle))
            proc._job = job          # keeps the handle open for as long as the window process lives
    except Exception:
        pass                         # the service also watches for the window process ending
    box = []
    threading.Thread(target=lambda: box.append(proc.stdout.readline().decode().strip()), daemon=True).start()
    deadline = time.time() + 60
    while not box:
        if proc.poll() is not None or time.time() > deadline:
            raise RuntimeError("The local service did not start")
        time.sleep(0.05)
    return box[0], proc


def _wait_for_exit(pid):
    """Blocks until process `pid` has ended (a wait on the process handle, not a read, so nothing it spawns can hang on it)."""
    import ctypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    handle = k.OpenProcess(0x00100000, False, pid)          # SYNCHRONIZE
    if handle:
        k.WaitForSingleObject(handle, 0xFFFFFFFF)


def backend_main(parent):
    """--backend: serve, print the address, and stop when the window process ends or asks us to quit."""
    try:       # the service puts itself in a kill-on-close job before it starts any worker, so none can outlive it
        import ctypes
        job, k = _job_object()
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        if job:
            k.AssignProcessToJobObject(job, k.GetCurrentProcess())
            backend_main.job = job
    except Exception:
        pass
    url, server = serve()
    from server.app import quit_event, shutdown, warm
    warm()
    print(url, flush=True)
    if parent:
        threading.Thread(target=lambda: (_wait_for_exit(parent), quit_event.set()), daemon=True).start()
    quit_event.wait()
    shutdown()
    server.should_exit = True


def serve():
    import uvicorn

    from server.app import app

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    # log_config=None: a windowed executable has no stderr for uvicorn's default handlers.
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, ws_max_size=2 ** 24))
    threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True).start()
    deadline = time.time() + 30
    while not server.started:
        if time.time() > deadline:
            raise RuntimeError("The local service did not start")
        time.sleep(0.05)
    return f"http://127.0.0.1:{port}/", server


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--backend", action="store_true")
    ap.add_argument("--parent", type=int, default=0)
    args = ap.parse_args()
    if args.selftest:
        sys.exit(selftest())
    if args.backend:
        return backend_main(args.parent)
    inprocess = args.serve or os.environ.get("PCBSIM_INPROCESS")
    url, server = serve() if inprocess else start_backend()
    if inprocess:
        from server.app import warm
        warm()
    if args.serve:
        print(url, flush=True)
        while True:
            time.sleep(3600)
    import webview

    from core import __version__

    api = Api()
    webview.settings["ALLOW_DOWNLOADS"] = True
    webview_environment()
    api._window = webview.create_window(f"Thermal Analysis for PCBs {__version__}", url, js_api=api, width=1500, height=920,
                                        min_size=(1024, 700), background_color="#0a0a12")
    from core import components
    from shell.heartbeat import Heartbeat
    beat = Heartbeat(api._window, components.user_dir() / "ui-stalls.log")

    def shown():
        threading.Thread(target=keep_memory, args=(api._window,), daemon=True).start()
        beat.start()
    api._window.events.shown += shown
    # Its own browser profile: WebView2 applies the flags above only to the first window that opens a profile, so sharing
    # pywebview's default one with another app (or another copy of this one) would silently ignore them.
    webview.start(gui="edgechromium", storage_path=str(components.user_dir() / "webview"))
    beat.stop.set()
    if inprocess:
        from server.app import shutdown
        shutdown()
        server.should_exit = True
    else:
        try:
            server.wait(8)           # it sees this process end and cleans up
        except Exception:
            server.kill()


if __name__ == "__main__":
    multiprocessing.freeze_support()   # simulation child processes in the frozen executable
    main()
