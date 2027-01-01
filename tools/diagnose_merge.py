"""Reproduce the 'merging touching faces' stage on a .pcbsim outside the UI and the worker pools.

  python tools/diagnose_merge.py PROJECT.pcbsim [--mesh 5] [--timeout 300] [--pairs] [--simplify 0|1|2]

Writes a stack dump after --timeout seconds, then exits. --pairs times every pair of overlapping or
touching bodies with its own fragment call and prints the slowest ones with face counts."""
import argparse, faulthandler, json, os, sys, tempfile, time, zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def unpack(path, out):
    z = zipfile.ZipFile(path)
    project = json.loads(z.read("project.json"))
    for n in z.namelist():
        if n.startswith("bodies/") and n.endswith(".brep"):
            (Path(out) / Path(n).name).write_bytes(z.read(n))
    return project


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("--mesh", type=float, default=5.0)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--pairs", action="store_true")
    ap.add_argument("--simplify", type=int, default=0)
    a = ap.parse_args()
    out = tempfile.mkdtemp(prefix="merge-")
    project = {**unpack(a.project, out), "simplify": a.simplify}
    faulthandler.dump_traceback_later(a.timeout, exit=True)
    from core import geometry
    t0 = time.perf_counter()
    if a.pairs:
        pairs(project, out)
    else:
        mesh, info = geometry.build(project, out, a.mesh, lambda s: print(f"{time.perf_counter()-t0:7.1f}s  {s}", flush=True))
        print(f"done {time.perf_counter()-t0:.1f}s", info)


def pairs(project, out):
    """One fresh gmsh model per pair, so a slow pair cannot hide behind the others."""
    import gmsh
    import numpy as np
    from core import geometry
    bodies = project["bodies"]
    mats = geometry.body_matrices(project)
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)

    def load(i):
        occ = gmsh.model.occ
        t = [x for x in occ.importShapes(str(Path(out) / f"{bodies[i]['id']}.brep")) if x[0] == 3]
        M = mats[bodies[i]["id"]]
        if not np.allclose(M, np.eye(4)):
            occ.affineTransform(t, [float(v) for v in M[:3].ravel()])
        occ.synchronize()
        return t

    boxes, faces = [], []
    for i, b in enumerate(bodies):
        gmsh.model.add(f"m{i}")
        t = load(i)
        boxes.append(gmsh.model.getBoundingBox(*t[0]))
        faces.append(len(gmsh.model.getEntities(2)))
    todo = [(i, j) for i in range(len(bodies)) for j in range(i + 1, len(bodies))
            if not any(boxes[i][k] > boxes[j][k + 3] + 0.01 or boxes[j][k] > boxes[i][k + 3] + 0.01 for k in range(3))]
    print(len(todo), "bounding-box-touching pairs of", len(bodies) * (len(bodies) - 1) // 2, flush=True)
    timed = []
    for i, j in todo:
        gmsh.model.add("pair")
        a, b = load(i), load(j)
        print(f"  start {bodies[i]['name']} x {bodies[j]['name']}", flush=True)
        t0 = time.perf_counter()
        gmsh.model.occ.fragment(a, b)
        if time.perf_counter() - t0 > 1:
            print(f"  slow {time.perf_counter() - t0:.1f}s", flush=True)
        timed.append((time.perf_counter() - t0, bodies[i]["name"], faces[i], bodies[j]["name"], faces[j]))
        gmsh.model.remove()
    timed.sort(reverse=True)
    print(f"total of pair times {sum(t[0] for t in timed):.2f}s")
    for r in timed[:20]:
        print(f"{r[0]:8.3f}s  {r[1]} ({r[2]} faces) x {r[3]} ({r[4]} faces)")


if __name__ == "__main__":
    main()
