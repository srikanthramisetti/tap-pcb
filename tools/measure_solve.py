"""Times a full simulation of a real four-layer board with the synthetic airframe: stage by stage, with the solver process's memory.

  python tools/measure_solve.py [--holes N] [--mesh mm] [--timeout s]

Reads the board from samples/user/real_board (not in git). Prints one line per progress event with the elapsed time and the
solver process's working set, then the mesh size and what the result holds.
"""
import argparse
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))


def memory(pid):
    """(current, peak) working set in bytes of a process, from Windows (no extra package)."""
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = wintypes.HANDLE
    h = k.OpenProcess(0x1010, False, pid)       # query information + read memory
    if not h:
        return 0, 0
    c = Counters()
    c.cb = ctypes.sizeof(c)
    k.K32GetProcessMemoryInfo(wintypes.HANDLE(h), ctypes.byref(c), c.cb)
    k.CloseHandle(wintypes.HANDLE(h))
    return c.WorkingSetSize, c.PeakWorkingSetSize


def sp_nodes(G):
    """Dof graph -> node graph (3 dofs per node)."""
    import numpy as np
    import scipy.sparse as sp
    n = G.shape[0] // 3
    P = sp.csr_matrix((np.ones(G.shape[0]), (np.arange(G.shape[0]), np.arange(G.shape[0]) // 3)), (G.shape[0], n))
    return (P.T @ G @ P).tocsr()


def diagnose(project, A):
    import numpy as np
    import scipy.sparse.linalg as sla

    from core import simulate as S
    t = time.time()
    prep = S.Prepared(project, str(A.GEOM), lambda f, m: None)
    print(f"mesh: {len(prep.mesh.nodes)} nodes, {len(prep.mesh.tets)} tets, built in {time.time() - t:.1f} s", flush=True)
    orig = sla.cg

    def watched(A_, b, **kw):
        hist, t0 = [], time.time()
        bn = np.linalg.norm(b)

        def cb(x):
            hist.append(np.linalg.norm(A_ @ x - b) / bn)
            if len(hist) % 25 == 0:
                print(f"   iter {len(hist):5d}  rel residual {hist[-1]:.2e}  {time.time() - t0:6.1f} s", flush=True)
        S.structural_cg_callback = cb
        return orig(A_, b, callback=cb, **kw)
    import core.structural as ST
    ST.cg = watched
    t = time.time()
    st, joints, preload, nodes, x_c, supported = S.structural_model(prep, S.JOINT_ETA["relaxed"])
    print(f"model + factorise: {time.time() - t:.1f} s; dofs {st.ndof}, free {len(st.free)}, nnz {st.Kff.nnz}, joints {len(joints)}, supported {supported}", flush=True)
    print(f"parts left unattached (grounded): {len(st.unattached)}", flush=True)
    T = np.full(len(prep.mesh.nodes) + 8, 60.0)
    T[: len(prep.mesh.nodes)] += 30 * np.random.default_rng(0).random(len(prep.mesh.nodes))
    t = time.time()
    u = st.solve(st.thermal_load(T[: len(prep.mesh.nodes)], 25.0) + preload)
    print(f"solve: {time.time() - t:.1f} s, |u|max {np.abs(u).max():.3e}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--holes", type=int, default=240)
    ap.add_argument("--timeout", type=float, default=900)
    ap.add_argument("--inproc", action="store_true", help="run in this process and dump the Python stack every 60 s (to see where it is)")
    ap.add_argument("--diagnose", action="store_true", help="build the structural model and report its size and the CG residual per iteration")
    ap.add_argument("--plain", action="store_true", help="board only, no structure")
    a = ap.parse_args()
    os.environ["PCBSIM_HOME"] = tempfile.mkdtemp(prefix="solve_")
    from fastapi.testclient import TestClient

    from make_structure import build
    from server import app as A

    c = TestClient(A.app, base_url="http://127.0.0.1")
    H = {"x-token": A.TOKEN}
    A.session.reset()
    board = ROOT / "samples" / "user" / "real_board" / "board.step"
    t0 = time.time()
    up = lambda p, g: c.post(f"/api/import?group={g}", files=[("files", (p.name, p.read_bytes()))], headers=H)
    assert up(board, "board").status_code == 200
    if not a.plain:
        s = Path(tempfile.mkdtemp()) / "structure.step"
        build(str(s), a.holes)
        assert up(s, "structure").status_code == 200
    print(f"imported in {time.time() - t0:.1f} s", flush=True)
    p = A.session.project
    for b in p["bodies"]:
        b["material"] = {"pcb": "fr4", "structure": "al6061"}.get(b.get("role"), "emc")
    big = sorted((b for b in p["bodies"] if b.get("role") == "component"), key=lambda b: -b["volume"])[:10]
    have = {c["body"] for c in p["components"]}
    for b in big:                                                 # the ten largest parts dissipate 0.3 W each, leadless joints
        if b["id"] not in have:
            p["components"].append(dict(id=f"C{b['id']}", body=b["id"], name=b.get("ref") or b["name"], type="generic", watts=0.3, package=dict(type="leadless")))
    for comp in p["components"]:
        comp.update(type="generic", watts=0.3)
    probs = A.validate(p, A.GEOM)
    print("roles:", {r: sum(1 for b in p["bodies"] if b.get("role") == r) for r in {b.get("role") for b in p["bodies"]}}, "components:", len(p["components"]), "problems:", probs, flush=True)
    if a.diagnose:
        diagnose(p, A)
        return
    if a.inproc:
        import faulthandler

        from core.simulate import simulate
        faulthandler.dump_traceback_later(60, repeat=True)
        t0 = time.time()
        res, _ = simulate(p, str(A.GEOM), lambda f, m: print(f"{time.time() - t0:7.1f} s  {f:.3f} {m}", flush=True))
        print(f"total {time.time() - t0:.1f} s", flush=True)
        return
    r = c.post("/api/job", json=dict(kind="simulate"), headers=H)
    print("start:", r.status_code, r.text[:200], flush=True)
    if r.status_code != 200:
        return
    t0, peak, stop = time.time(), 0, False

    def watch():
        nonlocal peak
        while not stop:
            j = A.session.job
            if j is not None and j.pid:
                peak = max(peak, memory(j.pid)[1])
            time.sleep(0.25)

    threading.Thread(target=watch, daemon=True).start()
    seen = 0
    while time.time() - t0 < a.timeout:
        for e in A.session.events[seen:]:
            if e.get("type") in ("progress", "done", "error", "cancelled"):
                print(f"{time.time() - t0:7.1f} s  rss {peak / 1e9:5.2f} GB  {e.get('type')} {e.get("fraction", 0):.3f} {e.get('message', '')}" if e.get("type") == "progress" else f"{time.time() - t0:7.1f} s  {e}", flush=True)
        seen = len(A.session.events)
        if not A.session.busy():
            break
        time.sleep(0.5)
    else:
        print(f"STILL RUNNING after {a.timeout:.0f} s; peak {peak / 1e9:.2f} GB", flush=True)
        j = A.session.job
    stop = True
    res = A.session.results
    print(f"total {time.time() - t0:.1f} s, peak {peak / 1e9:.2f} GB, results: {'yes' if res else 'no'}", flush=True)
    A.session.cancel()
    A.session.reset()


if __name__ == "__main__":
    main()
