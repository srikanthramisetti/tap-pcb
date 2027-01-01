"""Puts the copper grid (copper.Grid) in the place of the PCB's tetrahedra for the heat flow.

The thermal mesh keeps the numbers of the original mesh nodes, so every reader of a temperature field stays valid. The PCB's own nodes
take no part in the solve; after it they get the mean temperature of the grid cells around them (for bending, solder and the 3D view).
"""
from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp
from scipy.ndimage import distance_transform_edt
from scipy.spatial import cKDTree

from . import copper
from .mesh import FACES, Mesh


@dataclass
class ThermalMesh(Mesh):
    area: np.ndarray = None         # per exterior face, m2: a grid cell is one face with its unknown repeated three times
    normal: np.ndarray = None
    first: int = 0                  # number of the first grid unknown
    K: sp.csr_matrix = None         # conduction inside the board, all unknowns
    C: np.ndarray = None
    inert: np.ndarray = None        # nodes of the PCB's tetrahedra
    fill: sp.csr_matrix = None      # their temperature from the grid's
    internal: np.ndarray = None
    gap: np.ndarray = None
    hit: np.ndarray = None

    def surf_area_normal(self):
        return self.area, self.normal


def attach(mesh, internal, gap, hit, pcb, cad, frame, R, grid, place):
    """cad: mesh nodes in the unplaced board frame, mm. frame: copper.frame. R: rotation of the placed board. Returns
    (ThermalMesh, its nodes in the unplaced board frame in mm)."""
    na, ua, va, box = frame
    mid = box.mean(0)
    f = copper.to_gerber(grid.box, place["cfg"])
    where = lambda c: f(c[:, [ua, va]] - mid[[ua, va]])
    N, n_sheet = len(mesh.nodes), len(grid.sheet_layer)
    top = place["top"]

    # positions of the unknowns, m, in world coordinates
    uv = copper.to_cad(grid.box, place["cfg"])(np.stack([grid.x[grid.col], grid.y[grid.row]], 1)) + mid[[ua, va]]
    lo, hi = box[0][na], box[1][na]
    depth = np.linspace(hi, lo, n_sheet) if top > 0 else np.linspace(lo, hi, n_sheet)       # as drawn: only for pictures and nearest-node searches
    pts = np.zeros((grid.n, 3))
    pts[:, ua], pts[:, va], pts[:, na] = uv[:, 0], uv[:, 1], depth[grid.sheet]
    some = np.nonzero(mesh.node_body == pcb)[0]
    # world = R cad + shift, from any node of the board
    shift = mesh.nodes[some[0]] - R @ cad[some[0]] * 1e-3
    world = pts @ R.T * 1e-3 + shift

    # the PCB's boundary triangles, each with its number in mesh.surf or -1 where another body touches
    tets = mesh.tets[mesh.tet_body == pcb]
    tri = tets[:, FACES].reshape(-1, 3)
    code = np.sort(tri, 1)
    size = N + 1
    flat = lambda t: (t[:, 0] * size + t[:, 1]) * size + t[:, 2]
    keys, inv, count = np.unique(flat(code), return_inverse=True, return_counts=True)
    tri = tri[count[inv] == 1]
    old = np.nonzero(mesh.surf_body == pcb)[0]
    order = np.argsort(flat(np.sort(mesh.surf[old], 1)))
    sorted_keys = flat(np.sort(mesh.surf[old], 1))[order]
    mine = flat(np.sort(tri, 1))
    at = np.minimum(np.searchsorted(sorted_keys, mine), len(sorted_keys) - 1)
    surf_of = np.where(sorted_keys[at] == mine, old[order[at]], -1)

    height = cad[:, na]
    on = {side: np.all(np.abs(height[tri] - z) < 0.05, axis=1) for side, z in (("top", hi if top > 0 else lo), ("bottom", lo if top > 0 else hi))}
    faces, areas, normals, inherit, cell_at = [], [], [], [], {}
    pairs = {key: [[], [], []] for key in mesh.interfaces if pcb in key}      # grid unknown, other node, area | old pair number
    trees = {}
    for key in pairs:
        p, _ = mesh.interfaces[key]
        side = key.index(pcb)
        trees[key] = (cKDTree(cad[p[:, side]]), p[:, 1 - side])
    touching = {}                       # board node -> interfaces it belongs to
    for key in pairs:
        for node in np.unique(mesh.interfaces[key][0][:, key.index(pcb)]):
            touching.setdefault(int(node), set()).add(key)
    N_out = R[:, na]
    for side, s in (("top", 0), ("bottom", n_sheet - 1)):
        t = np.nonzero(on[side])[0]
        xy = where(cad[tri[t].ravel()]).reshape(-1, 3, 2)
        owner = _cover(xy, grid.x, grid.y)
        live = grid.index[s] >= 0
        if not (owner >= 0).any():
            raise ValueError("the PCB body has no flat face on its " + side + " side")
        # a cell the drawn board does not cover (a hole only the CAD model has, the last fraction of the edge) counts like its nearest neighbour
        near = distance_transform_edt(owner < 0, return_distances=False, return_indices=True)
        owner = owner[tuple(near)]
        cell_at[side] = owner
        r, c = np.nonzero(live)
        k, who = grid.index[s][r, c] + N, t[owner[r, c]]
        area = grid.area2[r, c]
        open_ = surf_of[who] >= 0
        faces.append(k[open_]); areas.append(area[open_]); inherit.append(surf_of[who[open_]])
        out = N_out * (1.0 if (side == "top") == (top > 0) else -1.0)
        normals.append(np.tile(out, (int(open_.sum()), 1)))
        for w in np.unique(who[~open_]):         # contact triangles
            sel = who == w
            both = set.intersection(*(touching.get(int(v), set()) for v in tri[w]))
            if not both:
                continue
            key = min(both, key=lambda q: trees[q][0].query(cad[tri[w]].mean(0))[0])
            q = trees[key][0].query(pts[k[sel] - N])[1]
            for box_, v in zip(pairs[key], (k[sel], q, area[sel])):
                box_.append(v)
    # faces across the board (its edge, walls of drawn holes): to the nearest unknown
    tree = cKDTree(pts)
    rim = np.nonzero(~on["top"] & ~on["bottom"] & (surf_of >= 0))[0]
    a_old, n_old = mesh.surf_area_normal()
    if len(rim):
        faces.append(tree.query(cad[tri[rim]].mean(1))[1] + N)
        areas.append(a_old[surf_of[rim]] * grid.thickness / ((hi - lo) * 1e-3)); normals.append(n_old[surf_of[rim]]); inherit.append(surf_of[rim])
    faces, areas, normals, inherit = (np.concatenate(v) for v in (faces, areas, normals, inherit))

    interfaces = {}
    for key, (p, area) in mesh.interfaces.items():
        if pcb not in key:
            interfaces[key] = (p, area)
            continue
        side = key.index(pcb)
        g, q, w = (np.concatenate(v) if v else np.zeros(0, int) for v in pairs[key])
        if not len(q):          # contact on a hole wall, or smaller than a cell
            g, q, w = tree.query(cad[p[:, side]])[1] + N, np.arange(len(area)), area
        else:                   # the contact area of the CAD model is kept
            w = w * (area.sum() / w.sum())
        q = q.astype(int)
        new = np.empty((len(g), 2), np.int64)
        new[:, side], new[:, 1 - side] = g, p[q, 1 - side]
        interfaces[key] = (new, w)

    keep = mesh.surf_body != pcb
    renumber = np.cumsum(keep) - 1
    n_keep = int(keep.sum())
    new_hit = np.r_[hit[keep], hit[inherit]]
    old_pcb = np.full(len(mesh.surf), -1)
    centre = cad[mesh.surf[old]].mean(1)
    face_tree = cKDTree(pts[faces - N])
    old_pcb[old] = n_keep + face_tree.query(centre)[1]
    seen = new_hit >= 0
    new_hit[seen] = np.where(keep[new_hit[seen]], renumber[new_hit[seen]], old_pcb[new_hit[seen]])

    # the PCB's nodes: mean of the cells nearest to them, or the nearest cell
    owner_node = cKDTree(cad[some]).query(pts)[1]
    got = np.bincount(owner_node, grid.area, len(some))
    empty = np.nonzero(got == 0)[0]
    rows, cols, vals = [owner_node], [np.arange(grid.n)], [grid.area / got[owner_node]]
    if len(empty):
        rows.append(empty); cols.append(tree.query(cad[some[empty]])[1]); vals.append(np.ones(len(empty)))
    total = N + grid.n
    rows, cols, vals = (np.concatenate(v) for v in (rows, cols, vals))
    fill = sp.csr_matrix((vals, (rows, cols + N)), (len(some), total))
    K = sp.csr_matrix((grid.K.data, grid.K.indices + N, np.r_[np.zeros(N, grid.K.indptr.dtype), grid.K.indptr]), (total, total))
    solid = mesh.tet_body != pcb
    return ThermalMesh(
        nodes=np.r_[mesh.nodes, world], tets=mesh.tets[solid], tet_body=mesh.tet_body[solid], node_body=np.r_[mesh.node_body, np.full(grid.n, pcb)],
        n_bodies=mesh.n_bodies, surf=np.r_[mesh.surf[keep], np.repeat(faces[:, None], 3, 1)], surf_body=np.r_[mesh.surf_body[keep], np.full(len(faces), pcb)],
        interfaces=interfaces, area=np.r_[a_old[keep], areas], normal=np.r_[n_old[keep], normals], first=N, K=K, C=np.r_[np.zeros(N), grid.C],
        inert=some, fill=fill, internal=np.r_[internal[keep], internal[inherit]], gap=np.r_[gap[keep], gap[inherit]], hit=new_hit), np.r_[cad, pts]


def _cover(xy, x, y):
    """Number of the triangle over each cell centre, -1 for none. x rises, y falls."""
    out = np.full((len(y), len(x)), -1)
    lo, hi = xy.min(1), xy.max(1)
    c0, c1 = np.searchsorted(x, lo[:, 0] - 1e-9), np.searchsorted(x, hi[:, 0] + 1e-9, "right")
    r0, r1 = np.searchsorted(-y, -hi[:, 1] - 1e-9), np.searchsorted(-y, -lo[:, 1] + 1e-9, "right")
    a, b, c = xy[:, 0], xy[:, 1], xy[:, 2]
    det = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
    for i in np.nonzero((c1 > c0) & (r1 > r0) & (np.abs(det) > 1e-12))[0]:
        px, py = x[c0[i]:c1[i]] - a[i, 0], (y[r0[i]:r1[i]] - a[i, 1])[:, None]
        s = (px * (c[i, 1] - a[i, 1]) - py * (c[i, 0] - a[i, 0])) / det[i]
        t = (py * (b[i, 0] - a[i, 0]) - px * (b[i, 1] - a[i, 1])) / det[i]
        out[r0[i]:r1[i], c0[i]:c1[i]][(s >= -1e-9) & (t >= -1e-9) & (s + t <= 1 + 1e-9)] = i
    return out
