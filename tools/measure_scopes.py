"""Times one scope and analysis preset on a .pcbsim, stage by stage, with the peak memory of the process.

  python tools/measure_scopes.py PROJECT.pcbsim --scope avionics --preset quick [--mesh 5] [--home DIR] [--json OUT]

Runs core.scope.cut and core.simulate.simulate in this process (no UI, no worker pool), so the numbers are the solver's own.
--home keeps the mesh cache between runs (a second run of the same scope then skips meshing); without it a fresh, empty
cache is used. --json appends one line with the measured stage times, sizes and the estimate made before the run.
"""
import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("--scope", default="avionics")
    ap.add_argument("--preset", default="standard")
    ap.add_argument("--mesh", type=float)
    ap.add_argument("--home")
    ap.add_argument("--json")
    a = ap.parse_args()
    os.environ["PCBSIM_HOME"] = a.home or tempfile.mkdtemp(prefix="scope-home-")
    from diagnose_merge import unpack
    from measure_solve import memory

    from core import estimate, simulate
    geom = tempfile.mkdtemp(prefix="scope-geom-")
    project = unpack(a.project, geom)
    project["scope"] = {**(project.get("scope") or {}), "kind": a.scope}
    project["analysis"] = {"preset": a.preset}
    if a.mesh:
        project["solver"] = {**project.get("solver", {}), "mesh_mm": a.mesh}
    run, guess = estimate.prepare(project, geom)
    plan = guess["scope"]
    print(f"scope {a.scope}: {len(plan['included'])} bodies in, {len(plan['clipped'])} cut, {len(plan['excluded'])} out, "
          f"{len(plan['coarse'])} coarse; {plan['lo']:.0f}..{plan['hi']:.0f} mm on {'XYZ'[plan['axis']]}", flush=True)
    print(f"estimate: {guess['total']['seconds'][0]:.0f}-{guess['total']['seconds'][1]:.0f} s, "
          f"{guess['memory_gb'][1]:.1f} GB, {guess['tets']:,} tets, blocks first: {guess['blocks']} (exact merge ~{guess['exact_merge_s']:.0f} s)", flush=True)
    run["_estimate"] = guess
    t0 = time.perf_counter()
    last = [""]

    def progress(f, m):
        if m != last[0]:
            last[0] = m
            print(f"{time.perf_counter() - t0:8.1f} s  {f:5.3f}  {memory(os.getpid())[1] / 1e9:5.2f} GB  {m}", flush=True)

    results, _ = simulate.simulate(run, geom, progress)
    peak = memory(os.getpid())[1] / 1e9
    total = time.perf_counter() - t0
    print(f"total {total:.1f} s, peak {peak:.2f} GB, mesh {results['mesh']['nodes']:,} nodes {results['mesh']['tets']:,} tets", flush=True)
    for k, v in results["timing"].items():
        e = guess["stages"].get(k, {}).get("seconds")
        print(f"   {k:11s} {v:8.1f} s   estimate {'-' if e is None else f'{e[0]:.0f}-{e[1]:.0f} s'}", flush=True)
    estimate.record(results)        # as the app does after every run: the next estimate on this home folder follows it
    if a.json:
        row = dict(scope=a.scope, preset=a.preset, total_s=total, peak_gb=peak, timing=results["timing"], mesh=results["mesh"],
                   estimate=guess, structural=results.get("joint_info"), unknowns=results["performance"]["unknowns"])
        with open(a.json, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, default=str) + "\n")


if __name__ == "__main__":
    main()
