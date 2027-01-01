"""The board from its Gerber copper, drill hits and stack-up: known answers for traces, gaps, vias and planes, the match to the 3D
board, and everything that has to stop a run when a file or a value is missing."""
import numpy as np
import pytest
import scipy.sparse as sp
from scipy.sparse.linalg import spsolve

from core import copper, sample

K_CU, K_XY, K_Z = 400.0, 0.8, 0.3


def board(folder, box, layers, hits=(), mask=((), ()), copper_um=None, dielectric_mm=None, plating_um=25, **grid):
    """A Grid of a hand-made board."""
    n = len(layers)
    sample.write_fab(folder, box, layers, mask, list(hits))
    p = dict(bodies=[], pcb=dict(copper_um=copper_um or [35] * n, dielectric_mm=dielectric_mm or [1.5 / max(n - 1, 1)] * (n - 1), plating_um=plating_um))
    return copper.Grid(p, folder, grid.pop("k_sheet", K_XY), grid.pop("k_z", K_Z), K_CU, 2e6, 3.4e6, **grid)


def solve(g, fixed, watts=None, sink=0.0):
    """Temperatures with `fixed` {cell: °C} and `watts` per cell; sink: W/K per cell to 0 °C."""
    A = (g.K + sp.diags(np.broadcast_to(sink, g.n).astype(float))).tocsr()
    b = np.zeros(g.n) if watts is None else np.array(watts, float)
    T, free = np.zeros(g.n), np.ones(g.n, bool)
    for k, v in fixed.items():
        T[k], free[k] = v, False
    b -= A @ T
    T[free] = spsolve(A[free][:, free].tocsc(), b[free])
    return T


def cell(g, x, y, s=0):
    return int(g.index[s, np.argmin(np.abs(g.y - y)), np.argmin(np.abs(g.x - x))])


def column(g, x, s=0):
    k = g.index[s][:, np.argmin(np.abs(g.x - x))]
    return k[k >= 0]


# ---- known answers ----------------------------------------------------------------------------------------------------
def through(g, a, b):
    """W/K between two sets of cells of the grid."""
    T = solve(g, {**{k: 1.0 for k in a}, **{k: 0.0 for k in b}})
    return float((g.K @ T)[a].sum())


def test_a_straight_trace_conducts_k_w_t_over_l(tmp_path):
    """2 mm wide, 35 um thick, on a laminate that hardly conducts: G = k w t / L."""
    g = board(tmp_path, (0, 0, 40, 10), [[("rect", 20, 5, 40, 2)], []], k_sheet=1e-6, k_z=1e-9)
    a, b = column(g, 2), column(g, 38)
    L = abs(g.x[g.col[b[0]]] - g.x[g.col[a[0]]]) * 1e-3
    assert through(g, a, b) == pytest.approx(K_CU * 2e-3 * 35e-6 / L, rel=0.02)


def test_a_cut_in_the_copper_is_a_cut_in_the_heat_path(tmp_path):
    """The same share of copper, once whole and once cut by 0.3 mm: an averaged board could not tell them apart."""
    laminate = dict(k_sheet=0.01, k_z=0.01)
    whole = board(tmp_path / "a", (0, 0, 40, 10), [[("rect", 20, 5, 40, 2)], []], **laminate)
    cut = board(tmp_path / "b", (0, 0, 40, 10), [[("rect", 20, 5, 40, 2), ("clear", ("rect", 20, 5, 0.3, 4))], []], **laminate)
    assert cut.coverage[0] == pytest.approx(whole.coverage[0], rel=0.01)
    a, b = through(whole, column(whole, 15), column(whole, 25)), through(cut, column(cut, 15), column(cut, 25))
    assert b < 0.1 * a


@pytest.mark.parametrize("d", [0.3, 1.0])
def test_a_trace_and_a_via_in_series(tmp_path, d):
    """Trace on top, one plated hole, trace at the bottom. The hole alone: k pi (r^2 - (r - plating)^2) / length."""
    box, plate = (0, 0, 20, 10), 25e-6
    pads = [("rect", 10, 5, 8, 8)]
    g = board(tmp_path, box, [pads, pads], [(10, 5, d)], copper_um=[1000, 1000], k_sheet=1e-6, k_z=1e-9, hot=[(9, 4, 11, 6)])      # 1 mm copper: the pads add almost nothing
    r = d / 2 * 1e-3
    length = 1.5e-3 + 1e-3              # between the middles of the two copper sheets
    exact = K_CU * np.pi * (r ** 2 - (r - plate) ** 2) / length
    near = lambda s: [k for k in g.index[s].ravel() if k >= 0 and np.hypot(g.x[g.col[k]] - 10, g.y[g.row[k]] - 5) > 3 and np.hypot(g.x[g.col[k]] - 10, g.y[g.row[k]] - 5) < 3.9]
    got = through(g, near(0), near(len(g.sheet_layer) - 1))
    spread = 2 * np.log(3.0 / (d / 2)) / (2 * np.pi * K_CU * 1e-3)
    assert g.n_vias == 1 and 1 / got == pytest.approx(1 / exact + spread, rel=0.03)


def test_an_unplated_hole_and_a_blind_via_do_not_reach_the_other_side(tmp_path):
    pads = [("rect", 10, 5, 8, 8)]
    sample.write_fab(tmp_path, (0, 0, 20, 10), [pads] * 4, ((), ()), [], bare=[(10, 5, 1.0)])
    p = dict(bodies=[], pcb=dict(copper_um=[35] * 4, dielectric_mm=[.2, 1, .2], plating_um=25))
    make = lambda: copper.Grid(p, tmp_path, 1e-6, 1e-9, K_CU, 2e6, 3.4e6)
    assert make().n_vias == 0
    (tmp_path / "board-PTH.drl").write_text(sample.drill([(8, 5, 0.3)]).replace("Plated,1,4,PTH", "Plated,1,2,Blind"))
    g = make()
    first = [g.sheet_layer.index(i) for i in range(4)]
    assert g.n_vias == 1
    assert through(g, [cell(g, 8.3, 5, first[0])], [cell(g, 8.3, 5, first[1])]) > 1e-3 > through(g, [cell(g, 8.3, 5, first[0])], [cell(g, 8.3, 5, first[2])]) * 100


def spreading_exact(lo, hi, box, layers, sink):
    """K/W, mean over the source: a layered plate (box: x0, y0, x1, y1; layers from the heated face down: thickness, k along, k across)
    heated evenly over the rectangle lo-hi of one face, with a sink of `sink` W/m3K through its volume. Separation of variables: a
    cosine series along the plate, and across each layer kz Z'' = (kxy l^2 + sink) Z, passed from layer to layer as an admittance."""
    terms = []
    for i in (0, 1):
        L, a, c = box[i + 2] - box[i], hi[i] - lo[i], (lo[i] + hi[i]) / 2 - box[i]
        m = np.arange(int(min(20 * L / a, 3000)) + 1)
        terms.append((m * np.pi / L, np.where(m == 0, 1, 2) / L * (np.cos(m * np.pi * c / L) * np.sinc(m * a / (2 * L))) ** 2))
    (lx, wx), (ly, wy) = terms
    l2 = lx[:, None] ** 2 + ly ** 2
    Y = np.zeros(l2.shape)              # nothing leaves through the far face
    for t, kxy, kz in reversed(layers):
        g = np.sqrt((kxy * l2 + sink) / kz)
        own, th = kz * g, np.tanh(g * t)
        Y = own * (Y + own * th) / (own + Y * th)
    return float(wx @ (1 / Y) @ wy)


def test_the_exact_solution_gives_the_half_space_value():
    """A square heated evenly on a half-space: mean R k side = 0.4732 (the mean of 1/distance over a unit square, 2.9732, over 2 pi)."""
    a = 0.5e-3
    r = spreading_exact(np.array([-a, -a]), np.array([a, a]), np.array([-.05, -.05, .05, .05]), [(.05, 10., 10.)], 10 / .025 ** 2)
    assert r * 10 * 2 * a == pytest.approx(0.4732, rel=0.03)


@pytest.mark.parametrize("outer", [False, True])
@pytest.mark.parametrize("side", [2.0, 5.0])
def test_a_small_source_on_whole_planes_matches_the_exact_solution(tmp_path, outer, side):
    """Two or four whole planes, a small evenly heated square, heat leaving through the volume: against separation of variables."""
    size, h = 40.0, 2e4
    whole = [("rect", size / 2, size / 2, size + 2, size + 2)]
    lo, hi = np.array([size / 2 - side / 2] * 2), np.array([size / 2 + side / 2] * 2)
    die = [0.2, 1.06, 0.2]
    g = board(tmp_path, (0, 0, size, size), [whole if outer else [], whole, whole, whole if outer else []], dielectric_mm=die, hot=[(*lo, *hi)])
    inside = [k for k in g.index[0].ravel() if k >= 0 and np.all(np.abs([g.x[g.col[k]] - size / 2, g.y[g.row[k]] - size / 2]) < side / 2)]
    watts = np.zeros(g.n)
    watts[inside] = g.area[inside] / g.area[inside].sum()
    thick = np.zeros(g.n)
    slab = [0.035e-3 if l is not None else 0.0 for l in g.sheet_layer]
    for s, gap in enumerate(g.gap):
        slab[s] += gap / 2
        slab[s + 1] += gap / 2
    thick = np.array(slab)[g.sheet]
    T = solve(g, {}, watts, h * g.area * thick)
    got = np.average(T[inside], weights=g.area[inside])
    layers = [(35e-6, K_CU, K_CU)] if outer else []        # where an outer layer has no copper there is nothing: the board is thinner
    for d, cu in zip(die, (True, True, outer)):
        layers += [(d * 1e-3, K_XY, K_Z)] + ([(35e-6, K_CU, K_CU)] if cu else [])
    exact = spreading_exact(lo * 1e-3, hi * 1e-3, np.array([0, 0, size, size]) * 1e-3, layers, h)
    # A small source on laminate without any copper is up to 10 % low: the grid lets half of the laminate spread heat at the temperature of
    # its surface. Real parts sit on copper pads. The limit is stated in docs/PHYSICS_AUDIT.md.
    assert got == pytest.approx(exact, rel=0.05 if outer or side > 4 else 0.10), (got, exact)


def test_halving_the_cells_under_a_hot_part_changes_little(tmp_path):
    """The chosen cell size against one half as large, under a 3 mm part whose pads end in narrow traces."""
    box = (0, 0, 40, 40)
    top = [("rect", 20, 20, 1.6, 1.6), *(("rect", 20 + s * 1.3, 20 + y, 0.5, 0.3) for s in (-1, 1) for y in (-1, 0, 1)), *(("line", 20 + s * 1.3, 20 + y, 20 + s * 8, 20 + 4 * y, 0.25) for s in (-1, 1) for y in (-1, 0, 1))]
    plane = [("rect", 20, 20, 39, 39), ("clear", ("line", 24, 0, 24, 30, 0.3))]
    hot = [(18.5, 18.5, 21.5, 21.5)]
    rise = []
    for scale in (1.0, 0.5):
        g = board(tmp_path, box, [top, plane, plane, []], [(20, 20, 0.3)], (top[:7], []), dielectric_mm=[.1, 1.24, .1], hot=hot, scale=scale)
        cells, area = g.pads_in("top", (18.5, 18.5), (21.5, 21.5))
        w = np.zeros(g.n)
        w[cells] = area / area.sum()
        surface = np.isin(g.sheet, (0, len(g.sheet_layer) - 1)) * g.area * 10.0
        rise.append(np.average(solve(g, {}, w, surface)[cells], weights=area))
    assert rise[0] == pytest.approx(rise[1], rel=0.03), rise


def test_arrows_carry_the_heat_that_flows(tmp_path):
    """The flux of a layer, summed across a section of the board, is the power that crosses it, and it points from hot to cold."""
    g = board(tmp_path, (0, 0, 40, 10), [[("rect", 20, 5, 40, 2)], []])
    every = range(len(g.sheet_layer))
    T = solve(g, {**{k: 10.0 for s in every for k in column(g, 2, s)}, **{k: 0.0 for s in every for k in column(g, 38, s)}})
    power = float((g.K @ T)[np.concatenate([column(g, 2, s) for s in every])].sum())
    at = np.argmin(np.abs(g.x - 20))
    dy = np.diff(g.ye) * 1e-3 / g.r.scale
    q = [g.flux(T, s) for s in every]
    assert sum((qx[:, at] * dy).sum() for qx, _ in q) == pytest.approx(power, rel=0.01)
    on, off = np.argmin(np.abs(g.y - 5)), np.argmin(np.abs(g.y - 1))
    assert q[0][0][on, at] > 20 * q[0][0][off, at] > 0


# ---- where the copper lies on the 3D board ----------------------------------------------------------------------------
PARTS = [(8, 6, 4, 4), (25, 12, 6, 3), (12, 20, 2, 5), (30, 24, 3, 3)]      # Gerber centre and size: no symmetry


def placed(folder, turn, parts=PARTS, size=(40, 30), step=(40, 30), shift=0.0):
    """A board of `size` with paste under PARTS, and a STEP board where the parts lie as `turn` says."""
    paste = [("rect", *p) for p in parts]
    sample.write_fab(folder, (0, 0, *size), [paste, [("rect", size[0] / 2, size[1] / 2, *size)]], (paste, []), [(1, 1, 0.3)])
    A = copper.matrix(turn)             # (u, v) -> (x, y); its inverse is its transpose
    boxes = []
    top = copper.top_side(turn, 2)
    for x, y, w, h in parts:
        c = np.array([x - size[0] / 2 + shift, y - size[1] / 2]) @ A
        e = np.abs(np.array([w, h]) @ A) / 2
        z = (0.8, 2) if top > 0 else (-2, -0.8)
        boxes.append([[c[0] - e[0], c[1] - e[1], z[0]], [c[0] + e[0], c[1] + e[1], z[1]]])
    ext = np.abs(np.array(step, float) @ A) / 2
    bodies = [dict(id="p", role="pcb", bbox=[[-ext[0], -ext[1], -0.8], [ext[0], ext[1], 0.8]]), *(dict(id=f"c{i}", role="component", bbox=b) for i, b in enumerate(boxes))]
    from core import fabrication
    return dict(bodies=bodies, fab=fabrication.analyse(folder)[0], pcb=dict(copper_um=[35, 35], dielectric_mm=[1.5], plating_um=25))


@pytest.mark.parametrize("n", range(8))
def test_every_orientation_is_found_from_the_parts(tmp_path, n):
    turn = dict(swap=bool(n & 1), flip_u=bool(n & 2), flip_v=bool(n & 4))
    p = placed(tmp_path, turn)
    at = copper.placement(p, tmp_path)
    assert {k: at["cfg"][k] for k in turn} == turn and at["score"] > 0.95 and not at["problems"]
    assert not copper.problems(p, tmp_path)
    xy = np.array([8.0, 6.0])
    box = p["fab"]["outline"]
    assert copper.to_gerber(box, at["cfg"])(copper.to_cad(box, at["cfg"])(xy)) == pytest.approx(xy)


def test_a_misaligned_or_different_board_is_refused(tmp_path):
    turn = dict(swap=False, flip_u=False, flip_v=False)
    p = placed(tmp_path / "a", turn, step=(50, 30))
    assert any("not the same board" in m for m in copper.problems(p, tmp_path / "a"))
    p = placed(tmp_path / "b", turn, shift=9.0)
    assert any("does not line up" in m for m in copper.problems(p, tmp_path / "b"))
    p["fab"]["align"] = dict(du=-9.0)            # moved by hand until it fits
    assert not copper.problems(p, tmp_path / "b")
    p = placed(tmp_path / "c", turn, parts=[(20, 15, 4, 4)])      # one part in the middle: every orientation fits
    assert any("Two orientations" in m for m in copper.problems(p, tmp_path / "c"))
    p["fab"]["align"] = dict(swap=False, flip_u=False, flip_v=False, confirmed=True)
    assert not copper.problems(p, tmp_path / "c")


# ---- what is missing is named -----------------------------------------------------------------------------------------
def test_each_missing_file_and_value_is_named(tmp_path):
    turn = dict(swap=False, flip_u=False, flip_v=False)
    p = placed(tmp_path / "f", turn)
    say = lambda: " ".join(copper.problems(p, tmp_path / "f"))
    assert say() == ""
    p["pcb"] = {}
    text = say()
    assert "stack-up is incomplete" in text and "the top layer" in text and "between copper layers 1 and 2" in text and "plating" in text
    p["pcb"] = dict(copper_um=[35, 35], dielectric_mm=[1.5], plating_um=25)
    for name, expect in (("board-PTH.drl", "drill files are missing"), ("board-B_Cu.gbl", "bottom copper layer is missing"), ("board-Edge_Cuts.gm1", "outline is missing")):
        f = tmp_path / "f" / name
        kept = f.read_bytes()
        f.unlink()
        assert expect in say(), name
        if name.endswith("drl"):
            p["fab"]["no_holes"] = True
            assert say() == ""
            p["fab"]["no_holes"] = False
        f.write_bytes(kept)
    edge = tmp_path / "f" / "board-Edge_Cuts.gm1"
    kept = edge.read_bytes()
    around = [("line", 0, 0, 40, 0, 0.1), ("line", 40, 0, 40, 30, 0.1), ("line", 40, 30, 0, 30, 0.1), ("line", 0, 30, 0, 0, 0.1)]
    edge.write_text(sample.gerber("Profile,NP", around))
    assert say() == ""
    edge.write_text(sample.gerber("Profile,NP", around[:3]))
    assert "outline is not a closed line" in say()
    edge.write_bytes(kept)
    f = tmp_path / "f" / "board-In1_Cu.g1"
    f.write_text(sample.gerber("Copper,L3,Inr", [("rect", 20, 15, 4, 4)]))
    assert "numbered as if the board has 3" not in say()            # L1, L2 and L3: complete, though the last calls itself bottom
    f.unlink()
    job = tmp_path / "f" / "x.gbrjob"
    job.write_text('{"GeneralSpecs": {"LayerNumber": 4}}')
    assert "4 copper layers, but 2 were imported" in say()
    job.unlink()
    drl = tmp_path / "f" / "board-PTH.drl"
    kept = drl.read_text()
    drl.write_text(kept.replace("Plated", "MixedPlating"))
    assert "whether its holes are plated" in say()
    assert copper.problems(p, tmp_path / "nothing")[0].startswith("The Gerber and drill files are missing")


def test_a_run_refuses_a_board_without_its_copper(tmp_path):
    """Both modes stop with the list; there is no default copper to fall back on."""
    from core import simulate as S
    for make in (sample.board, sample.project):
        geom = tmp_path / make.__name__ / "geom"
        p = make(geom)
        (S.fab_folder(geom) / "board-In1_Cu.g1").unlink()
        (S.fab_folder(geom) / "board-PTH.drl").unlink()
        with pytest.raises(S.ProjectError, match="copper layers, but 3 were imported.*Missing: L2(.|\n)*vias are missing"):
            S.Prepared(p, geom)
