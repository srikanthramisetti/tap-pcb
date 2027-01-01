"""Before a run: elements, memory and time per stage as ranges. After a run: the measured stage times are stored and the
next estimates follow them.

The cost model is a size measure per stage (tetrahedra, thermal unknowns, structural dofs) times a cost per unit measured
on the development machine (RTX 4060 laptop, see tools/measure_scopes.py and CHANGELOG 2.4.0). On another machine, or after
a run that took longer than predicted, a per-stage factor learned from the last runs scales it. Element counts come from the
last mesh of the same part at the same size when there was one, else from the part's volume and thickness.
"""
import ctypes
import json
import os
import threading
import time
from pathlib import Path

import numpy as np

from . import components, copper, geometry, linsolve, loads, scope, simulate, structural

VERSION = 2         # 2: the board's copper grid (v3.1) changed the size and the speed of every thermal stage
NAMES = dict(mesh="meshing", steady="steady thermal", limits="maximum safe load", flight="transient flight", cycle="power cycles",
             structural="structural and solder", power="power and UVLO", dynamics="vibration and shock", checks="clearances and checks")
LIMIT_SOLVES = 3        # steady solves' worth of work per output in the search for the maximum safe load
LONG_S = 600            # over this the page warns and suggests a smaller scope or a lighter preset

# Seconds per unit, measured on the development machine; see CHANGELOG 2.4.0 for the runs behind them.
COST = dict(
    load_s_per_body=0.12,        # read, place and clip one part (a real rocket, avionics bay: 10.2 s for 85 parts)
    merge_s_per_body=0.25,       # exact merge, simple solids: decides whether components start as blocks
    merge_s_per_extra_solid=1.2,
    merge_block_s_per_body=0.025,
    tets_per_s=7000.0,           # gmsh 3D Delaunay with optimisation (15.8 s for 99.6k)
    classify_s_per_face=25e-6,
    cache_s_per_tet=4e-6,
    # Measured in 3.1 with the copper grid and multigrid: the sample board (278k unknowns, 2 outputs) and the sample bay (288k).
    steady_s_per_node_gpu=2.2e-5,       # 4.6 s and 7.4 s, with the temperature feedback iterations
    steady_s_per_node=3.3e-5,           # 9.2 s
    limit_s_per_node_gpu=4.4e-6,        # one solve in the search for the safe load: 14.6 s in all
    limit_s_per_node=2.6e-5,            # 87 s
    step_s_per_node_gpu=9.5e-7,         # one implicit time step: 36 s for 130 steps
    step_s_per_node_cpu=5.7e-6,         # not measured: the CPU to GPU ratio of the safe-load solves
    step_s_per_node_lu=1.7e-6,   # up to linsolve.LU_LIMIT unknowns, one factorisation reused (sample bay: 15k nodes, 300 steps 7.8 s)
    steady_s_per_node_lu=4.0e-5, # sample bay: 0.6 s
    struct_direct_s_per_dof=7.0e-5,     # per joint mode at or below structural.DIRECT_LIMIT dofs: LU and all snapshots (sample: 74k dofs, 11.6 s)
    cycle_steps=10 + 2 * 60,     # a coarse start cycle and two settled cycles of 60 steps (a real rocket: 2 cycles)
    struct_assemble_s_per_dof=3.1e-5,   # element stiffness, once per run (8.4 s for 269k dofs)
    struct_setup_s_per_dof=1.1e-5,      # per joint mode: springs, supports, p-multigrid setup
    struct_solve_s_per_dof=2.0e-4,      # one CG solve to 1e-9 from nothing (280 iterations, 55 s for 269k dofs)
    struct_solve_gpu_s_per_dof=3.0e-5,  # the same on the GPU (170 iterations, 7.6 s)
    struct_gpu_setup_s=8.0,             # per joint mode: CuPy start, copying the matrix, eigenvalue estimate
    struct_recycled=0.4,                # a later snapshot, started from the earlier solutions, against a first solve
    dyn_s_per_dof=2.0e-4,
    clearance_s_per_fixed=0.2,
)
# Peak resident memory of the job process, measured in 2.5 on a real payload section (103k nodes, 325k tetrahedra, 328k dofs: meshing 0.76,
# steady 0.71, structural 2.3, vibration 2.74 GB) and, for the direct solver, on plates of 65k and 139k dofs (1.1 and 3.0 GB).
MEM = dict(base_gb=0.42, gb_per_node=3e-6, gb_per_frame_node=8e-9, gb_per_dof=4.8e-6, dyn_gb_per_dof=6.2e-6, direct_gb_per_dof=2.0e-5, gb_per_tet_meshing=1.0e-6)
BOARD_ROLES = ("pcb", "component", "standoff", "thermal_pad")
TETS_PER_BODY_MIN = dict(standoff=1200)      # small posts are meshed finely where they meet the board; others 150
TETS_PER_ELEMENT = 15.0     # tetrahedra per (h² · min(h, thickness)) of volume: 2.5 times a uniform fill, on both the sample
                            # bay and a real rocket (tube 2.5, sled 2.5, fins 3.5, angle bars 1.2)
PCB_PER_PART = 0.06         # the board is refined around each part on it: 2.8x with 5 parts, 13x with 72


def history_file():
    return components.user_dir() / "estimates.json"


_lock = threading.Lock()


def _history():
    try:
        h = json.loads(history_file().read_text(encoding="utf-8"))
        return h if h.get("version") == VERSION else {"version": VERSION, "bodies": {}, "runs": []}
    except (OSError, ValueError):
        return {"version": VERSION, "bodies": {}, "runs": []}


def size_of(b, mesh_mm):
    """The element size geometry.build gives this part, and its thickness, both mm."""
    dims = np.sort(np.subtract(b["bbox"][1], b["bbox"][0]))
    h = b.get("mesh_mm") or (mesh_mm if b.get("role") == "pcb" else min(mesh_mm, max(dims[2] / 4, dims[0], 0.6)))
    fill = b["volume"] / max(float(np.prod(np.maximum(dims, 1e-3))), 1e-9)
    t = max(min(dims[0], fill * dims[0] * 1.2), 0.2)      # a plate: its thickness; a tube: about its wall
    return float(h), float(t)


def body_key(b, h, cut, block=False):
    span = f"{cut['lo']:.1f}:{cut['hi']:.1f}" if b["id"] in (cut or {}).get("bodies", []) else ""
    return f"{b['id']}|{b['volume']:.3f}|{h:.3g}|{span}|{'block' if block else ''}"


def tets_of(b, mesh_mm, cut, known, block=False, parts=0):
    """(tetrahedra, learned) for one part. parts: the number of components, for the board's refinement."""
    h, t = size_of(b, mesh_mm)
    seen = known.get(body_key(b, h, cut, block))
    if seen:
        return int(seen), True
    dims = np.subtract(b["bbox"][1], b["bbox"][0])
    v, t = (float(np.prod(dims)), float(dims.min())) if block else (b["volume"], t)
    if cut and b["id"] in cut.get("bodies", []):        # only the length inside the scope is meshed
        k, (lo, hi) = int(cut["axis"]), (b["bbox"][0][int(cut["axis"])], b["bbox"][1][int(cut["axis"])])
        v *= max(0.0, min(hi, cut["hi"]) - max(lo, cut["lo"])) / max(hi - lo, 1e-9)
    n = TETS_PER_ELEMENT * v / (h * h * min(h, t))
    if b.get("role") == "pcb":
        n *= 1 + PCB_PER_PART * parts
    return int(max(TETS_PER_BODY_MIN.get(b.get("role"), 150), n)), False


def free_memory():
    """(free RAM GB, total RAM GB) from Windows; (None, None) elsewhere."""
    try:
        class Status(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        s = Status()
        s.dwLength = ctypes.sizeof(s)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
        return s.ullAvailPhys / 1e9, s.ullTotalPhys / 1e9
    except (AttributeError, OSError):
        return None, None


def process_memory(pid):
    """(current, peak) working set of a process in GB, from Windows; (0, 0) when it cannot be read."""
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
    try:
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = wintypes.HANDLE
        h = k.OpenProcess(0x1010, False, pid)       # query information + read memory
        if not h:
            return 0.0, 0.0
        c = Counters()
        c.cb = ctypes.sizeof(c)
        k.K32GetProcessMemoryInfo(wintypes.HANDLE(h), ctypes.byref(c), c.cb)
        k.CloseHandle(wintypes.HANDLE(h))
        return c.WorkingSetSize / 1e9, c.PeakWorkingSetSize / 1e9
    except (AttributeError, OSError):
        return 0.0, 0.0


def app_memory():
    """dict(total_gb, parts [(what, GB)]): the working sets of this program's own processes: the window (with its browser engine), the
    service and its workers. Pages that processes share count in each, so the sum is slightly high."""
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                    ("module", wintypes.DWORD), ("threads", wintypes.DWORD), ("parent", wintypes.DWORD), ("pri", ctypes.c_long),
                    ("flags", wintypes.DWORD), ("exe", ctypes.c_wchar * 260)]
    try:
        k = ctypes.windll.kernel32
        k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        snap = wintypes.HANDLE(k.CreateToolhelp32Snapshot(2, 0))
        e, found = Entry(), {}
        e.dwSize = ctypes.sizeof(e)
        more = k.Process32FirstW(snap, ctypes.byref(e))
        while more:
            found[e.pid] = (e.parent, e.exe.lower())
            more = k.Process32NextW(snap, ctypes.byref(e))
        k.CloseHandle(snap)
    except (AttributeError, OSError):
        return dict(total_gb=0.0, parts=[])
    me = root = os.getpid()
    while found.get(root) and found.get(found[root][0], (0, ""))[1] == found[root][1]:      # the window started the service: same program
        root = found[root][0]
    mine, todo = [], [root]
    while todo:
        p = todo.pop()
        mine.append(p)
        todo += [c for c, (parent, _) in found.items() if parent == p and c not in mine and c not in todo]
    under = lambda p, top: p == top or (p in found and p != root and under(found[p][0], top))
    parts = {"window": 0.0, "service": process_memory(me)[0], "workers": 0.0}
    for p in mine:
        if p != me:
            parts["workers" if under(p, me) else "window"] += process_memory(p)[0]
    return dict(total_gb=sum(parts.values()), parts=[(n, v) for n, v in parts.items() if v > 0])


def check_memory(est, free_gb=None, gpu=None):
    """dict(level 'ok' | 'warn' | 'refuse', message) for an estimate against the memory free now."""
    free, total = (free_gb, None) if free_gb is not None else free_memory()
    low, need = est["memory_gb"]
    out = dict(level="ok", message="", free_gb=free, total_gb=total, need_gb=need, app=app_memory())
    most = f" (most of it in the {est['memory_stage']} stage)" if est.get("memory_stage") else ""
    mine = f" This app itself uses {out['app']['total_gb']:.1f} GB of the rest." if out["app"]["total_gb"] else ""
    if free is None:
        return out
    # Refused only when even the low end does not fit: the high end is cautious (2x for parts never meshed) and refusing on
    # it stopped runs that fit.
    if low > free:
        out.update(level="refuse", message=f"This run needs at least {low:.1f} GB of memory{most} but only {free:.1f} GB is free.{mine} "
                                            "Close other programs, or choose a smaller scope, a lighter preset or a coarser mesh.")
    elif need > 0.75 * free:
        out.update(level="warn", message=f"This run needs at least {low:.1f} GB and up to {need:.1f} GB{most}, and {free:.1f} GB is free: it may slow down "
                                          "or stop if other programs take more.")
    g_free, g_total = gpu or (None, None)
    if g_free is not None and est["nodes"] > 150_000:
        g_need = est["nodes"] * 1.5e-6
        if g_need > g_free:
            out["gpu"] = f"The GPU has {g_free:.1f} GB free and the thermal solve needs about {g_need:.1f} GB: it will run on the CPU."
    return out


def free_gpu():
    """(free GB, total GB) of the CUDA device, or (None, None)."""
    try:
        import cupy as cp
        free, total = cp.cuda.runtime.memGetInfo()
        return free / 1e9, total / 1e9
    except Exception:       # no CuPy, no driver, no device: no GPU check
        return None, None


def _factors(hist):
    """Per stage: (median, low, high) of measured / predicted over the last runs on this machine."""
    out = {}
    for stage in NAMES:
        r = [x[stage] for x in hist["runs"][-12:] if x.get(stage)]
        if r:
            out[stage] = (float(np.median(r)), float(min(r)), float(max(r)), len(r))
    return out


def estimate(project, geom_dir=None, coarse_temps=None):
    """dict(stages {name: dict(seconds [lo, hi], gb, label, model_s, factor, runs)}, total, memory_gb [lo, hi], tets, nodes, dofs,
    scope plan, expect, long) for the project's scope and analysis. Bounding boxes and stored history only: milliseconds."""
    return prepare(project, geom_dir, coarse_temps)[1]


def prepare(project, geom_dir=None, coarse_temps=None):
    """-> (project for the simulate job, estimate). The job's project holds only the bodies in scope (scope.cut) and, when
    the exact merge of the board's parts is predicted to take longer than geometry.MERGE_BUDGET_S, meshes the components
    as plain blocks from the start instead of after a wasted attempt (the parts made of many overlapping solids are slow)."""
    project = loads.apply(project)
    run, plan = scope.cut(project, coarse_temps)
    full = run
    preset, todo = simulate.analysis(project)
    settings = simulate.solver_settings(run)
    mesh_mm = float(settings["mesh_mm"])
    run, _ = simulate.thin_out(run)
    C = COST
    extra = sum(max(int(b.get("solids", 1)) - 1, 0) for b in run["bodies"] if b.get("role") == "component")
    exact = C["merge_s_per_body"] * len(run["bodies"]) + C["merge_s_per_extra_solid"] * extra
    blocks = exact > geometry.MERGE_BUDGET_S
    if blocks:
        full, run = {**full, "simplify": True}, {**run, "simplify": True}
    hist = _history()
    known = hist["bodies"]
    cut = run.get("cut")
    parts = sum(1 for b in run["bodies"] if b.get("role") == "component")
    per = [(b,) + tets_of(b, mesh_mm, cut, known, blocks and b.get("role") == "component", parts) for b in run["bodies"]]
    tets = sum(t for _, t, _ in per)
    learned = sum(1 for *_, k in per if k)
    board_tets = sum(t for b, t, _ in per if b.get("role") in BOARD_ROLES)
    env = project.get("environment", {})
    profile = env.get("profile") or []
    if len(profile) >= 2:
        span = max(r["t_s"] for r in profile) - min(r["t_s"] for r in profile)
        flight_steps = int(min(max(np.ceil(span / float(settings["dt_s"])), 10), 2000))
    else:
        flight_steps = 0
    merge = C["merge_block_s_per_body"] * len(per) if blocks else exact
    cached = False
    if geom_dir is not None:
        from . import meshcache
        try:
            keyed = meshcache.with_known_failures(run, geom_dir, mesh_mm)
            cached = (meshcache.folder() / f"{meshcache.key(keyed, geom_dir, mesh_mm)}.npz").exists()
        except OSError:
            cached = False
    # Snapshots with a load: the cycle's 9 to 11, the flight's, else the steady state alone (the uniform ambient one is free).
    snaps = (11 if "cycle" in todo else 1) + (11 if "flight" in todo and flight_steps else 0)
    solves = 1 + C["struct_recycled"] * (snaps - 1)
    gpu_free = free_gpu()[0] is not None
    frames = 1 + (61 if "cycle" in todo else 0) + (min(flight_steps, 121) if "flight" in todo else 0)
    dyn = project.get("dynamics") or {}
    shaken = any(dyn.get(k) for k in ("quasi_static", "vibration", "shock"))        # without inputs the stage only says so

    cells = copper.cell_count(run, simulate.GRIDS.get(settings.get("board_grid"), 1.0))

    def cost(tets, board_tets):
        """(seconds, GB) per stage, nodes and dofs, for a mesh of this size. The solver each stage uses depends on the size."""
        nodes = tets / 3.5 + 40 * len(per) + cells
        dofs = 4.3 * board_tets          # quadratic elements: 269k free dofs for 63k board tetrahedra
        surf = 2.2 * nodes ** (2 / 3) * len(per) ** (1 / 3) * 2.0
        thermal_gpu = gpu_free and (settings.get("backend") == "gpu" or (settings.get("backend") == "auto" and nodes > linsolve.GPU_AUTO_MIN))
        lu = nodes <= linsolve.LU_LIMIT and not thermal_gpu
        steady = C["steady_s_per_node_lu" if lu else "steady_s_per_node_gpu" if thermal_gpu else "steady_s_per_node"]
        limit = C["steady_s_per_node_lu" if lu else "limit_s_per_node_gpu" if thermal_gpu else "limit_s_per_node"]
        step = C["step_s_per_node_gpu"] if thermal_gpu else C["step_s_per_node_lu"] if lu else C["step_s_per_node_cpu"]
        sec = dict(
            mesh=(2 + C["cache_s_per_tet"] * tets) if cached else
            C["load_s_per_body"] * len(per) + merge + tets / C["tets_per_s"] + surf * C["classify_s_per_face"],
            steady=steady * nodes,
            limits=limit * nodes * LIMIT_SOLVES * (1 + len((project.get("load") or {}).get("outputs") or [])),
            flight=step * nodes * flight_steps,
            cycle=step * nodes * C["cycle_steps"],
            power=0.5,
            checks=C["clearance_s_per_fixed"] * sum(1 for b in run["bodies"] if b.get("role") not in BOARD_ROLES + ("bolt",)) + 2,
            dynamics=(C["dyn_s_per_dof"] * dofs) if shaken else 0.1)
        direct = dofs <= structural.DIRECT_LIMIT
        if direct:
            sec["structural"] = dofs * (C["struct_assemble_s_per_dof"] + 2 * C["struct_direct_s_per_dof"])
        else:
            gpu = settings.get("backend") != "cpu" and gpu_free
            per_solve = C["struct_solve_gpu_s_per_dof"] if gpu else C["struct_solve_s_per_dof"]
            sec["structural"] = (C["struct_assemble_s_per_dof"] * dofs
                                 + 2 * (dofs * (C["struct_setup_s_per_dof"] + per_solve * solves) + (C["struct_gpu_setup_s"] if gpu else 0)))
        gb = dict(mesh=MEM["base_gb"] + MEM["gb_per_tet_meshing"] * tets,
                  steady=MEM["base_gb"] + MEM["gb_per_node"] * nodes,
                  structural=MEM["base_gb"] + MEM["gb_per_node"] * nodes + MEM["direct_gb_per_dof" if direct else "gb_per_dof"] * dofs)
        gb["dynamics"] = gb["steady"] if not shaken else gb["structural"] if direct else MEM["base_gb"] + MEM["gb_per_node"] * nodes + MEM["dyn_gb_per_dof"] * dofs
        gb["flight"] = gb["cycle"] = gb["steady"] + MEM["gb_per_frame_node"] * frames * nodes
        return sec, gb, nodes, dofs

    # Unmeasured parts: detail inside a part sets its element size, not its volume (a bearing pressed into a fin of the user
    # rocket gave 108k tetrahedra against 3k predicted; the whole rocket 556k against 101k). The upper end is the cost of a
    # mesh 3x as large, which may also take another solver (more than DIRECT_LIMIT dofs, more than LU_LIMIT unknowns).
    sure, grow = (0.7, 1.0) if learned == len(per) else (0.5, 3.0)
    seconds, gb, nodes, dofs = cost(tets, board_tets)
    high = [(b, t if k else t * grow) for b, t, k in per]           # a part meshed before has a known count: only the others may be larger
    seconds_hi, gb_hi, _, _ = cost(sum(t for _, t in high), sum(t for b, t in high if b.get("role") in BOARD_ROLES))
    factors = _factors(hist)
    stages = {}
    for s in ["mesh"] + todo + ["checks"]:
        base = seconds[s]
        both = gb.get(s, gb["steady"]), gb_hi.get(s, gb_hi["steady"])       # a larger mesh may need less: over DIRECT_LIMIT nothing is factorised
        med, lo, hi, n = factors.get(s, (1.0, 1.0, 1.0, 0))
        spread = (lo * sure, hi / sure) if n >= 2 else (sure, 1 / 0.7)
        stages[s] = dict(label=NAMES[s], seconds=[base * med * spread[0], seconds_hi[s] * med * spread[1]], model_s=base,
                         factor=med, runs=n,
                         gb=[min(both) * (0.85 if grow == 1 else 0.7), max(both) * 1.15])
    stages["mesh"]["cached"] = cached
    total = [sum(v["seconds"][0] for v in stages.values()), sum(v["seconds"][1] for v in stages.values())]
    # The stages run one after the other in one process and each gives back what it held: the run needs its largest stage, not the sum.
    largest = max(stages, key=lambda s: stages[s]["gb"][1])
    out = dict(scope=plan, preset=preset, stages=stages, seconds={s: v["seconds"][1] for s, v in stages.items()},
               total=dict(seconds=total), memory_gb=[max(v["gb"][i] for v in stages.values()) for i in (0, 1)], memory_stage=NAMES[largest], tets=int(tets), nodes=int(nodes), dofs=int(dofs),
               bodies=len(per), learned_bodies=learned, long=total[1] > LONG_S, expect=expectations(project, plan, todo, flight_steps),
               blocks=blocks, exact_merge_s=exact)
    if blocks:
        out["expect"]["get"][0]["how"] += f"; components meshed as plain blocks (their exact shapes would take about {exact:.0f} s to merge)"
    return full, out


def expectations(project, plan, todo, flight_steps):
    """What the run will give, with its fidelity, and what it will not."""
    kind = plan["kind"]
    detail = "board in full detail" if kind != "whole" or not plan["coarse"] else "board in full detail, distant airframe coarser"
    get, miss = [], []
    if loads.is_board(project):
        get = [dict(what="Board temperature map", how="bare board in still air"), dict(what="Junction temperature and margin of every listed part", how="at the maximum load"),
               dict(what="Maximum safe load per output", how="with the part that sets it")]
        return dict(get=get, miss=[dict(what="Solder life, flight, vibration, battery", how="need the structure mode")])
    get.append(dict(what="Hottest components and junction temperatures with margins", how=detail))
    get.append(dict(what="Board and airframe temperature map", how="parts in scope only" if kind != "whole" else detail))
    if "flight" in todo:
        (get if flight_steps else miss).append(dict(what="Junction temperatures over the flight",
                                                    how="profile" if flight_steps else "no flight profile rows entered"))
    if "cycle" in todo:
        get.append(dict(what="Temperature swing over one settled power cycle", how="transient, cycle repeated until it settles"))
    if "structural" in todo:
        get.append(dict(what="Weakest solder joints and cycle-life ranking", how="from the power-cycle swing" if "cycle" in todo
                        else "from steady on/off only: the swing is the full powered rise (conservative)"))
    if "power" in todo:
        battery = bool(project.get("power", {}).get("battery"))
        (get if battery else miss).append(dict(what="Battery sag and UVLO margin", how="pulse simulation" if battery else "no battery entered"))
    dyn = project.get("dynamics") or {}
    if "dynamics" in todo:
        has = any(dyn.get(k) for k in ("quasi_static", "vibration", "shock"))
        (get if has else miss).append(dict(what="Board modes, random vibration and shock", how="board on its fasteners" if has else "no vibration or shock inputs"))
    for s, text in (("flight", "Flight transient"), ("cycle", "Power-cycle transient"), ("structural", "Solder joints and board deflection"),
                    ("power", "Battery and UVLO"), ("dynamics", "Vibration and shock")):
        if s not in todo:
            miss.append(dict(what=text, how="stage not selected"))
    if kind != "whole" and plan["frame"]:
        miss.append(dict(what=f"Airframe outside {plan['lo']:.0f} to {plan['hi']:.0f} mm", how="left out; cut faces held at a temperature"))
    miss.append(dict(what="Full-airframe structural response", how="the airframe is not in the structural model in any scope"))
    return dict(get=get, miss=miss)


def record(results):
    """After a run: store each body's element count and measured / predicted per stage, for the next estimates."""
    est = results.get("estimate") or {}
    timing = results.get("timing") or {}
    if not est or not timing:
        return
    with _lock:
        hist = _history()
        # Only when every part's element count was known: otherwise the ratio holds the size guess too (a real rocket's first
        # whole run: 556k tetrahedra against 101k), and the next estimate, made from the learned counts, would count it twice.
        sized = est.get("learned_bodies") == est.get("bodies")
        ratios = {s: timing[s] / est["stages"][s]["model_s"] for s in timing
                  if sized and s in est.get("stages", {}) and est["stages"][s]["model_s"] > 0.05 and timing[s] > 0.05
                  and not (s == "mesh" and (results.get("mesh") or {}).get("cached"))}
        if ratios:
            hist["runs"] = (hist["runs"] + [ratios])[-30:]
        hist["bodies"].update(results.get("mesh", {}).get("body_tets") or {})
        f = history_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(hist), encoding="utf-8")
        tmp.replace(f)


def compare(results):
    """Rows of (stage, estimate [lo, hi] s, measured s) for the page and the report."""
    est = (results.get("estimate") or {}).get("stages") or {}
    return [dict(stage=s, label=NAMES.get(s, s), estimate=est.get(s, {}).get("seconds"), measured=v)
            for s, v in (results.get("timing") or {}).items()]
