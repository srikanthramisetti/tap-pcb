"""Times every import request of a real session and profiles the slow ones. Usage: python tools/profile_import.py [--profile]"""
import cProfile, io, pstats, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from fastapi.testclient import TestClient
from server import app as A

G = ROOT / "samples" / "user" / "real_board"


def make_bom(path):
    """A 30-line BOM with 70 designators, built from the pick-and-place file (one line per value, refs joined)."""
    import csv
    rows = list(csv.DictReader(open(G / "pos.csv")))
    by = {}
    for r in rows:
        by.setdefault((r["Val"], r["Package"]), []).append(r["Ref"])
    lines = ["Designator,Value,Footprint,MPN,Manufacturer,Quantity"]
    for (v, p), refs in list(by.items()):
        lines.append(f'"{", ".join(refs)}",{v},{p},,,{len(refs)}')
    Path(path).write_text("\n".join(lines))
    return len(rows), len(by)


def post(c, h, url, paths, field="files", **kw):
    t = time.perf_counter()
    r = c.post(url, files=[(field, (p.name, open(p, "rb"))) for p in paths], headers=h, **kw)
    return r, (time.perf_counter() - t) * 1000


def main(profile):
    A.session.reset()
    c = TestClient(A.app, base_url="http://127.0.0.1")
    h = {"x-token": A.TOKEN}
    out = {}
    r, out["step"] = post(c, h, "/api/import", [G / "board.step"]); assert r.status_code == 200, r.text[:300]
    fab = sorted((G / "gerber").glob("*")) + [G / "pos.csv", G / "netlist.d356"]
    r, out["fab"] = post(c, h, "/api/fab", fab); assert r.status_code == 200, r.text[:300]
    n_pnp, n_lines = make_bom(ROOT / "samples" / "user" / "_bom_test.csv")
    pr = cProfile.Profile() if profile else None
    if pr: pr.enable()
    r, out["bom"] = post(c, h, "/api/bom", [ROOT / "samples" / "user" / "_bom_test.csv"], field="file"); assert r.status_code == 200, r.text[:300]
    if pr: pr.disable()
    t = time.perf_counter(); c.get("/api/state", headers=h); out["state"] = (time.perf_counter() - t) * 1000
    out["rows"] = (n_pnp, n_lines, len(A.session.project["bodies"]))
    print({k: (round(v) if isinstance(v, float) else v) for k, v in out.items()})
    if pr:
        s = io.StringIO(); pstats.Stats(pr, stream=s).sort_stats("cumulative").print_stats(25); print(s.getvalue()[:5000])


if __name__ == "__main__":
    main("--profile" in sys.argv)
