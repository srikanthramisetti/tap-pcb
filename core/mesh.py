"""Tetrahedral mesh with one node set per body, plus exterior faces and body-to-body interfaces."""
from dataclasses import dataclass

import numpy as np

# Local faces of a tet and the vertex opposite each.
FACES = np.array([[1, 2, 3], [0, 3, 2], [0, 1, 3], [0, 2, 1]])


@dataclass
class Mesh:
    nodes: np.ndarray        # (N,3) metres
    tets: np.ndarray         # (M,4), positive volume
    tet_body: np.ndarray     # (M,)
    node_body: np.ndarray    # (N,)
    n_bodies: int
    surf: np.ndarray         # (S,3) exterior faces, wound outward
    surf_body: np.ndarray    # (S,)
    interfaces: dict         # (a,b), a<b -> (pairs (k,2) node ids, area per pair (k,) m2)

    def volumes(self):
        return tet_volumes(self.nodes, self.tets)

    def surf_area_normal(self):
        p = self.nodes[self.surf]
        n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
        a2 = np.linalg.norm(n, axis=1)
        return a2 / 2, n / np.maximum(a2, 1e-30)[:, None]


def tet_volumes(p, t):
    a = p[t[:, 0]]
    return np.einsum("ij,ij->i", p[t[:, 1]] - a, np.cross(p[t[:, 2]] - a, p[t[:, 3]] - a)) / 6


def build_mesh(points, tets, tet_body, n_bodies=None):
    """points (metres) and tets that share nodes where bodies touch -> Mesh with nodes split per body."""
    points = np.asarray(points, float)
    tets = np.array(tets, np.int64)
    tet_body = np.asarray(tet_body, np.int64)
    n_bodies = n_bodies or int(tet_body.max()) + 1
    neg = tet_volumes(points, tets) < 0
    tets[neg] = tets[neg][:, [0, 2, 1, 3]]

    # Split nodes: one copy per (body, geometric node).
    key = tet_body[:, None] * len(points) + tets
    uniq, inv = np.unique(key, return_inverse=True)
    new_tets = inv.reshape(tets.shape)
    node_body = uniq // len(points)
    geo = uniq % len(points)
    nodes = points[geo]

    faces = new_tets[:, FACES].reshape(-1, 3)
    owner = np.repeat(tet_body, 4)
    gkey = np.sort(geo[faces], axis=1)
    order = np.lexsort(gkey.T[::-1])
    sk = gkey[order]
    same = np.all(sk[1:] == sk[:-1], axis=1)
    paired = np.zeros(len(order), bool)
    paired[:-1] |= same
    paired[1:] |= same
    ext = order[~paired]
    surf, surf_body = faces[ext], owner[ext]

    first, second = order[:-1][same], order[1:][same]
    diff = owner[first] != owner[second]
    first, second = first[diff], second[diff]
    swap = owner[first] > owner[second]
    first[swap], second[swap] = second[swap], first[swap]

    interfaces = {}
    if len(first):
        fa, fb = faces[first], faces[second]
        # Order both triples by geometric id so that columns correspond.
        fa = np.take_along_axis(fa, np.argsort(geo[fa], axis=1), 1)
        fb = np.take_along_axis(fb, np.argsort(geo[fb], axis=1), 1)
        p = nodes[fa]
        area = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1) / 2
        for a, b in {(int(x), int(y)) for x, y in zip(owner[first], owner[second])}:
            sel = (owner[first] == a) & (owner[second] == b)
            pairs = np.stack([fa[sel].ravel(), fb[sel].ravel()], 1)
            w = np.repeat(area[sel] / 3, 3)
            up, ui = np.unique(pairs, axis=0, return_inverse=True)
            interfaces[(a, b)] = (up, np.bincount(ui.ravel(), weights=w))
    return Mesh(nodes, new_tets, tet_body, node_body, n_bodies, surf, surf_body, interfaces)


def box_mesh(boxes, h):
    """Structured tet mesh of axis-aligned boxes [(x0,y0,z0,x1,y1,z1)] in metres, conformal where they touch.

    Used by the validation suite so it can run without CAD or gmsh. Later boxes win where boxes overlap.
    """
    boxes = np.asarray(boxes, float)
    h = np.broadcast_to(h, 3)
    axes = []
    for d in range(3):
        cuts = np.unique(np.round(np.r_[boxes[:, d], boxes[:, d + 3]], 12))
        ax = [cuts[:1]]
        for a, b in zip(cuts[:-1], cuts[1:]):
            ax.append(np.linspace(a, b, max(1, int(np.ceil((b - a) / h[d] - 1e-9))) + 1)[1:])
        axes.append(np.concatenate(ax))
    nx, ny, nz = (len(a) for a in axes)
    pts = np.stack(np.meshgrid(*axes, indexing="ij"), -1).reshape(-1, 3)
    centres = np.stack(np.meshgrid(*[(a[1:] + a[:-1]) / 2 for a in axes], indexing="ij"), -1).reshape(-1, 3)
    owner = np.full(len(centres), -1)
    for i, b in enumerate(boxes):
        owner[np.all((centres > b[:3]) & (centres < b[3:]), axis=1)] = i
    idx = np.arange(nx * ny * nz).reshape(nx, ny, nz)
    c = np.stack([idx[i:nx - 1 + i, j:ny - 1 + j, k:nz - 1 + k].ravel()
                  for i in (0, 1) for j in (0, 1) for k in (0, 1)], 1)  # corners indexed by 4i+2j+k
    # Kuhn split: six tets round the 0-7 diagonal, conformal between neighbours.
    kuhn = [(0, 4, 6, 7), (0, 6, 2, 7), (0, 2, 3, 7), (0, 3, 1, 7), (0, 1, 5, 7), (0, 5, 4, 7)]
    tets = np.concatenate([c[:, list(k)] for k in kuhn])
    body = np.tile(owner, 6)
    keep = body >= 0
    tets = tets[keep]
    used, inv = np.unique(tets, return_inverse=True)
    return build_mesh(pts[used], inv.reshape(tets.shape), body[keep], len(boxes))
