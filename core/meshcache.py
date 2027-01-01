"""Meshes kept on disk under a hash of what they were made from (the geometry, its placement, the scope cut and the mesh
settings), so a run that changes only power, environment or materials skips meshing. Stores the surface classification too."""
import hashlib
import json
import os
import threading
from pathlib import Path

import numpy as np

from . import components, geometry
from .mesh import Mesh

VERSION = 6         # bump when geometry.build or geometry.ray_classify change what they produce
KEEP = 6            # entries kept; the oldest go first


def folder():
    return components.user_dir() / "meshcache"


def key(project, geom_dir, mesh_mm):
    """Everything geometry.build reads, nothing else: a changed power, material or flight profile gives the same key."""
    mats = geometry.body_matrices(project)
    rows = []
    for b in project["bodies"]:
        brep = hashlib.sha1((Path(geom_dir) / f"{b['id']}.brep").read_bytes()).hexdigest()
        rows.append([b["id"], b["name"], b.get("role"), b.get("mesh_mm"), b["bbox"], b["volume"],
                     np.round(mats[b["id"]], 9).tolist(), brep])
    cut = {k: v for k, v in (project.get("cut") or {}).items() if k != "temps"}
    heat = sorted({str(c.get("body")) for c in project.get("components", [])} & {str(b["id"]) for b in project["bodies"]})     # the board is finer under them
    text = json.dumps([VERSION, geometry.HEAT_CELLS, heat, float(mesh_mm), bool(project.get("simplify")), sorted(project.get("block_bodies", [])), cut, rows],
                      sort_keys=True, default=float)
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def load(k):
    """(mesh, info, internal, gap, hit) or None."""
    f = folder() / f"{k}.npz"
    try:
        with np.load(f, allow_pickle=False) as z:
            d = {n: z[n] for n in z.files}
        info = json.loads(str(d["info"]))
    except (OSError, ValueError, KeyError):
        return None
    pairs = np.split(d["i_pairs"], np.cumsum(d["i_len"])[:-1]) if len(d["i_len"]) else []
    areas = np.split(d["i_area"], np.cumsum(d["i_len"])[:-1]) if len(d["i_len"]) else []
    interfaces = {(int(a), int(b)): (p.astype(np.int64), w) for (a, b), p, w in zip(d["i_keys"], pairs, areas)}
    mesh = Mesh(d["nodes"], d["tets"].astype(np.int64), d["tet_body"].astype(np.int64), d["node_body"].astype(np.int64),
                int(d["n_bodies"]), d["surf"].astype(np.int64), d["surf_body"].astype(np.int64), interfaces)
    os.utime(f)     # recently used: kept longest
    return mesh, info, d["internal"], d["gap"], d["hit"].astype(np.int64)


def save(k, mesh, info, internal, gap, hit):
    d = folder()
    d.mkdir(parents=True, exist_ok=True)
    keys = sorted(mesh.interfaces)
    tmp = d / f"{k}.{os.getpid()}.{threading.get_ident()}.tmp.npz"
    np.savez(tmp, nodes=mesh.nodes, tets=mesh.tets.astype(np.int32), tet_body=mesh.tet_body.astype(np.int32),
             node_body=mesh.node_body.astype(np.int32), n_bodies=mesh.n_bodies, surf=mesh.surf.astype(np.int32),
             surf_body=mesh.surf_body.astype(np.int32), internal=internal, gap=gap, hit=hit.astype(np.int32),
             i_keys=np.array(keys, np.int64).reshape(-1, 2), i_len=np.array([len(mesh.interfaces[q][0]) for q in keys], np.int64),
             i_pairs=np.concatenate([mesh.interfaces[q][0] for q in keys]).astype(np.int32) if keys else np.zeros((0, 2), np.int32),
             i_area=np.concatenate([mesh.interfaces[q][1] for q in keys]) if keys else np.zeros(0),
             info=json.dumps(info))
    tmp.replace(d / f"{k}.npz")         # a half-written entry is never seen under its real name
    for f in sorted(d.glob("*.npz"), key=lambda f: f.stat().st_mtime)[:-KEEP]:
        if ".tmp" not in f.name:
            f.unlink(missing_ok=True)


# ---- parts the mesher failed on ----------------------------------------------------------------------------------------
# The retry in geometry.build_retrying costs a full merge and mesh per failing part (on a real rocket, three parts and
# 240 s). The same part at the same place and size fails again, so it is remembered and meshed as a block from the start.
def _signature(b, geom_dir, matrix, mesh_mm):
    brep = hashlib.sha1((Path(geom_dir) / f"{b['id']}.brep").read_bytes()).hexdigest()
    return hashlib.sha1(json.dumps([brep, np.round(matrix, 9).tolist(), float(mesh_mm), b.get("mesh_mm")]).encode()).hexdigest()[:24]


def _failures():
    try:
        return json.loads((folder() / "failures.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def with_known_failures(project, geom_dir, mesh_mm):
    """The project with the parts that failed to mesh before added to block_bodies (unchanged when there are none)."""
    known = _failures()
    if not known:
        return project
    mats = geometry.body_matrices(project)
    ids = [b["id"] for b in project["bodies"] if _signature(b, geom_dir, mats[b["id"]], mesh_mm) in known]
    extra = [i for i in ids if i not in project.get("block_bodies", [])]
    return {**project, "block_bodies": sorted(set(project.get("block_bodies", [])) | set(extra))} if extra else project


def remember_failures(project, geom_dir, mesh_mm, ids):
    if not ids:
        return
    mats = geometry.body_matrices(project)
    known = _failures()
    known.update({_signature(b, geom_dir, mats[b["id"]], mesh_mm): b["name"] for b in project["bodies"] if b["id"] in ids})
    folder().mkdir(parents=True, exist_ok=True)
    tmp = folder() / f"failures.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(dict(list(known.items())[-500:])), encoding="utf-8")
    tmp.replace(folder() / "failures.json")
