"""The `.pcbsim` file: project document, geometry and results in one zip."""
import hashlib
import io
import json
import zipfile
from pathlib import Path

import numpy as np

from . import __version__

EMPTY = {"version": 1, "name": "Untitled", "bodies": [], "placement": {"board": {"t": [0, 0, 0], "r": [0, 0, 0]}, "bodies": {}},
         "components": [], "connections": [], "environment": {"cavity": "sealed", "ground_ambient_C": 25,
         "cycle": {"on_s": 600, "off_s": 600, "cycles": 500}, "flights": 10, "profile": []}, "power": {}, "solver": {},
         "targets": {"cycles": 10000, "tj_margin_K": 15, "uvlo_margin_V": 0.5}, "custom_materials": {}, "calibration": {}, "fab": None, "bom": None, "dynamics": {}, "currents": None, "connectors": [], "ignored": [], "connector_class": {}, "scope": {}, "analysis": {}, "mode": "structure", "load": {}, "structure_bom": None}


PHYSICS = 28      # raised when the model itself changes its answers: results of an older version are then shown as out of date


def fingerprint(project):
    """Identifies the inputs a set of results came from. The project name does not count."""
    def plain(x):
        if isinstance(x, dict):
            return {k: plain(v) for k, v in x.items() if v is not None}
        if isinstance(x, (list, tuple)):
            return [plain(v) for v in x]
        # The browser sends 2.0 back as 2.
        return int(x) if isinstance(x, float) and x.is_integer() else x

    inputs = {k: project.get(k) or {} for k in EMPTY if k not in ("name", "version", "fab", "bom", "currents", "connectors", "ignored", "connector_class", "structure_bom")}   # fab feeds "pcb" below once it is used
    for k in ("scope", "analysis"):     # new in 2.4: left out while unset, so results saved by 2.3 stay current
        if not inputs[k]:
            del inputs[k]
    inputs["components"] = [{k: v for k, v in c.items() if k not in ("lib", "library_key", "auto", "sources", "source", "mpn")} for c in inputs["components"] or []]     # where a value came from does not change the answer
    inputs["physics"] = PHYSICS
    inputs["pcb"] = {k: v for k, v in (project.get("pcb") or {}).items() if k in ("copper_um", "dielectric_mm", "plating_um")}
    fab = project.get("fab") or {}    # what the copper model reads: the files themselves (digest), the layer table, the alignment
    cur = project.get("currents") or {}
    inputs["joule_W"] = [round(r["joule_W"], 9) for r in cur.get("results", []) if cur.get("use", True)]   # what reaches the thermal solve
    inputs["fab"] = {k: fab.get(k) for k in ("overrides", "outline", "align", "no_holes", "digest")}
    return hashlib.sha256(json.dumps(plain(inputs), sort_keys=True).encode()).hexdigest()


def stale(project, results):
    return bool(results) and results.get("inputs", "") != fingerprint(project)


def save(path, project, geom_dir, results=None, fields=None, fab_dir=None):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")   # never leave a half-written project behind
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("project.json", json.dumps({**project, "app_version": __version__}, indent=1))
        for b in project.get("bodies", []):
            z.write(Path(geom_dir) / f"{b['id']}.brep", f"bodies/{b['id']}.brep")
        if fab_dir and Path(fab_dir).is_dir():
            for f in Path(fab_dir).iterdir():
                z.write(f, f"fab/{f.name}")
        if results is not None:
            z.writestr("results/results.json", json.dumps(results))
        if fields is not None:
            buf = io.BytesIO()
            np.savez(buf, **fields)
            z.writestr("results/fields.npz", buf.getvalue())
    tmp.replace(path)


def load(path, geom_dir, fab_dir=None):
    """Returns (project, results or None, fields or None) and writes the geometry into geom_dir."""
    geom_dir = Path(geom_dir)
    geom_dir.mkdir(parents=True, exist_ok=True)
    try:
        z = zipfile.ZipFile(path)
        project = json.loads(z.read("project.json"))
    except (zipfile.BadZipFile, KeyError, json.JSONDecodeError) as e:
        raise ValueError(f"{Path(path).name} is not a PCB simulator project") from e
    with z:
        if project.get("version", 1) > EMPTY["version"]:
            raise ValueError("This project was saved by a newer version of the application.")
        for b in project.get("bodies", []):
            bid = str(b["id"])
            if not bid.isalnum():          # ids become file names
                raise ValueError("Project contains an invalid body id")
            (geom_dir / f"{bid}.brep").write_bytes(z.read(f"bodies/{bid}.brep"))
        names = z.namelist()
        if fab_dir:
            for n in names:
                if n.startswith("fab/") and Path(n).name == n[4:]:    # flat names only
                    Path(fab_dir).mkdir(parents=True, exist_ok=True)
                    (Path(fab_dir) / n[4:]).write_bytes(z.read(n))
        results = json.loads(z.read("results/results.json")) if "results/results.json" in names else None
        fields = None
        if "results/fields.npz" in names:
            with np.load(io.BytesIO(z.read("results/fields.npz")), allow_pickle=False) as f:
                fields = {k: f[k] for k in f.files}
    return {**EMPTY, **project}, results, fields
