"""Checks that the service stays responsive while it does heavy work. Run by `pcbsim --selftest` and by the test suite.

The service runs in its own process, as in the real application. While an import runs, a probe thread asks it for the
application state every 20 ms; the slowest answer is how long the window would have waited, so it must stay under 100 ms.
"""
import json
import re
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

LIMIT_STALL_S = 0.1
LIMIT_BOM_S = 2.0
LIMIT_PDF_S = 5.0


class Service:
    def __init__(self):
        from shell.main import start_backend
        self.url, self.proc = start_backend()
        self.token = re.search(r'pcbsim-token" content="([^"]+)"', urllib.request.urlopen(self.url).read().decode()).group(1)

    def call(self, path, files=None, field="files", method=None):
        req = urllib.request.Request(self.url + "api/" + path, headers={"x-token": self.token}, method=method or ("POST" if files is not None else "GET"))
        if files is not None:
            boundary = "----x" + str(time.time_ns())
            body = b"".join(b"--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n\r\n%s\r\n" % (boundary.encode(), field.encode(), Path(f).name.encode(), Path(f).read_bytes()) for f in files)
            req.data = body + f"--{boundary}--\r\n".encode()
            req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
        reply = urllib.request.urlopen(req, timeout=600)
        body = reply.read()
        return json.loads(body) if "json" in reply.headers.get("content-type", "") else body

    def stop(self):
        try:
            self.call("quit", [], field="x")
        except Exception:
            pass
        try:
            self.proc.wait(10)
        except Exception:
            self.proc.kill()


class Probe:
    """Asks the service for its state every 20 ms and remembers the slowest answer."""

    def __init__(self, service):
        self.service, self.worst, self.n, self._stop = service, 0.0, 0, threading.Event()

    def __enter__(self):
        def loop():
            while not self._stop.is_set():
                t = time.perf_counter()
                self.service.call("state")
                self.worst = max(self.worst, time.perf_counter() - t)
                self.n += 1
                time.sleep(0.02)
        self._t = threading.Thread(target=loop, daemon=True)
        self._t.start()
        return self

    def __exit__(self, *a):
        self._stop.set()
        self._t.join()


def run():
    """-> [{name, passed, detail}]"""
    from core import fixtures

    out = []
    add = lambda name, ok, detail: out.append(dict(name=name, passed=bool(ok), detail=detail))
    work = Path(tempfile.mkdtemp(prefix="pcbsim-resp-"))
    svc = Service()
    time.sleep(2)           # the service warms its GPU query and spreadsheet reader in the background for its first second or two
    try:
        import os
        add("the service runs in its own process", svc.proc.pid != os.getpid(), f"pid {svc.proc.pid}, window process {os.getpid()}")

        fixtures.bom_xlsx(work / "bom.xlsx")
        with Probe(svc) as probe:
            t = time.perf_counter()
            state = svc.call("bom", [work / "bom.xlsx"], field="file")
            took = time.perf_counter() - t
        add("BOM import, 70 designators in 30 lines", took < LIMIT_BOM_S and len(state["project"]["bom"]["parts"]) == 70, f"{took:.2f} s (limit {LIMIT_BOM_S:g} s), {len(state['project']['bom']['parts'])} designators")
        add("service answers while the BOM is read", probe.worst < LIMIT_STALL_S, f"slowest answer {probe.worst * 1000:.0f} ms over {probe.n} probes (limit {LIMIT_STALL_S * 1000:.0f} ms)")

        fixtures.step_with_parts(work / "board.step", 72)
        with Probe(svc) as probe:
            t = time.perf_counter()
            state = svc.call("import?group=board", [work / "board.step"])
            took = time.perf_counter() - t
            ids = [b["id"] for b in state["project"]["bodies"]]
            for i in ids[:40]:
                svc.call(f"mesh/{i}")
        add("STEP import and meshing keep the service responsive", probe.worst < LIMIT_STALL_S, f"{len(ids)} bodies in {took:.1f} s; slowest answer {probe.worst * 1000:.0f} ms over {probe.n} probes")

        pdfs = []
        for n in ("a", "b", "c"):
            f = work / f"{n}.pdf"
            fixtures.datasheet_pdf(f)
            pdfs.append(f)
        with Probe(svc) as probe:
            t = time.perf_counter()
            res = [None] * 3

            def one(i):
                res[i] = svc.call("datasheets", [pdfs[i]])
            threads = [threading.Thread(target=one, args=(i,)) for i in range(3)]
            [x.start() for x in threads]
            [x.join() for x in threads]
            first = time.perf_counter() - t
            t = time.perf_counter()
            for f in pdfs:
                svc.call("datasheets", [f])
            again = time.perf_counter() - t
        found = all(r and r[0]["suggestions"] for r in res)
        add("datasheets: 3 PDFs of 40 pages, read together", first < LIMIT_PDF_S and found, f"{first:.1f} s for all three (limit {LIMIT_PDF_S:g} s each), values found: {found}")
        add("datasheets already seen are instant", again < 0.5, f"{again * 1000:.0f} ms for 3")
        add("service answers while datasheets are read", probe.worst < LIMIT_STALL_S, f"slowest answer {probe.worst * 1000:.0f} ms over {probe.n} probes")
    finally:
        svc.stop()
    return out
