"""Local bridge between the UI and the physics core. Bound to 127.0.0.1 and protected by a per-launch token."""
import atexit
import copy
import hashlib
import json
import logging
import multiprocessing as mp
import re
import os
import secrets
import shutil
import struct
import tempfile
import threading
import time
import traceback
import zipfile
from logging.handlers import RotatingFileHandler
from pathlib import Path

import numpy as np
from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from core import bom as bomlib, connectors, copper, copperflow, flight, hardware, fabrication, loads, parts, structbom, ROOT, __version__, components, data, datasheet, geometry, power, pyro, project as projectfile, report, solder
from core import estimate as estimator, scope as scopes
from core.linsolve import gpu_status
from core.simulate import ProjectError, solver_settings, validate

from . import pool
from .worker import run_job

TOKEN = secrets.token_urlsafe(24)
HOME = components.user_dir()
# Per process, so a second window cannot wipe the first one's geometry. Removed on exit.
WORK = Path(tempfile.mkdtemp(prefix="pcbsim-"))
atexit.register(shutil.rmtree, WORK, ignore_errors=True)
GEOM = WORK / "bodies"
FAB = WORK / "fab"
AUTOSAVE = HOME / "autosave.pcbsim"
MAX_UPLOAD = 512 * 1024 * 1024
UI_DIST = ROOT / "ui" / "dist"

log = logging.getLogger("pcbsim")
if not log.handlers:
    log.setLevel(logging.INFO)
    handler = RotatingFileHandler(HOME / "app.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)


def _track_stage(stage, event):
    """Keeps when the current stage began. A heartbeat is not progress; after STALL_S seconds without progress it says so."""
    now = time.monotonic()
    if not event.get("heartbeat"):
        if event.get("message") != stage["message"]:
            stage.update(message=event.get("message"), since=now)
    elif now - stage["since"] > STALL_S:
        event["message"] += f" · no progress for {now - stage['since']:.0f} s, still working"


class Session:
    def __init__(self):
        self.lock = threading.Lock()
        self.events = []
        self.job = None
        self.reset()

    def reset(self):
        self.cancel()
        pool.geometry.cancel()
        pool.pdfs.cancel()
        shutil.rmtree(WORK, ignore_errors=True)
        GEOM.mkdir(parents=True, exist_ok=True)
        self.project = copy.deepcopy(projectfile.EMPTY)
        self.results = None
        self.fields = None
        self.mesh_cache = {}
        self.bom_rows = None
        self.step_info = None    # what the last STEP import held, shown under the parts list
        self.fab = None          # parsed Gerber layers and netlist, rebuilt from WORK/fab when needed
        # shortcut: the last whole-rocket surface field lives in memory only, so 'cut faces from a whole-rocket run' needs
        # that run in this session; keep it in the .pcbsim if users ask for it across sessions.
        self.coarse = None
        self.stage = None        # the stage the running simulation is in, from its 'stage' events
        self.watch = {}          # peak memory of the running job and the least free RAM seen while it ran

    def emit(self, **event):
        # A solver can report hundreds of steps a second. The page needs ten a second: more only floods the socket.
        if event.get("type") == "progress":
            now = time.monotonic()
            if now - getattr(self, "_last_progress", 0) < 0.1:
                return
            self._last_progress = now
        self.events.append(event)

    def busy(self):
        return self.job is not None and self.job.is_alive()

    def cancel(self):
        job, self.job = getattr(self, "job", None), None
        if job is not None and job.is_alive():
            job.terminate()
            job.join(5)
            kept = self._finish("cancelled")
            self.emit(type="cancelled", partial=bool(kept))

    def start(self, kind, args, simplify=False):
        if self.busy():
            raise HTTPException(409, "A run is already in progress. Cancel it first.")
        ctx = mp.get_context("spawn")
        queue = ctx.Queue()
        if kind == "simulate":
            pool.geometry.release()
            pool.pdfs.release()
            project = self.run_project()
            self.stage, self.watch = "mesh", dict(peak=0.0, min_free=None, at=0.0)
        else:
            project = self.project
        if simplify:
            project = {**project, "simplify": True}
        job = ctx.Process(target=run_job, args=(kind, project, str(GEOM), str(WORK), args, queue), daemon=True)
        job.start()
        self.job = job
        threading.Thread(target=self._pump, args=(job, queue, kind, args, simplify), daemon=True).start()

    def coarse_temps(self):
        return scopes.coarse_temps(self.coarse, self.project) if self.coarse else None

    def run_project(self):
        """What a simulate job gets: only the bodies in scope (see core.scope), the estimate made now (compared with the
        measured times afterwards) and the fingerprint of the whole project, so the results go stale when anything changes."""
        run, est = estimator.prepare(self.project, GEOM, self.coarse_temps())
        run.update(_estimate=est, _inputs=projectfile.fingerprint(self.project), _scope=scope_summary(est["scope"], loads.is_board(self.project)))
        return run

    def _finish(self, status):
        """A run that ended early keeps the stages that finished. Returns their names ([] when none had)."""
        r = self.results
        if not r or not r.get("running"):
            return []
        r["status"], r["stopped_in"], r["running"] = status, r["running"], None
        return ["mesh"] + r["analysis"]["done"]

    def _load(self, name):
        r = json.loads((WORK / f"{name}.json").read_text(encoding="utf-8"))
        with np.load(WORK / f"{name}_fields.npz") as f:
            return r, {k: f[k] for k in f.files}

    def _watch(self, job):
        """About once a second: the job's peak memory and the least free RAM, for the message if it dies."""
        now = time.monotonic()
        if now - self.watch.get("at", 0) < 1.0 or not job.pid:
            return
        self.watch["at"] = now
        self.watch["peak"] = max(self.watch.get("peak", 0.0), estimator.process_memory(job.pid)[1])
        free, total = estimator.free_memory()
        if free is not None:
            self.watch["min_free"] = free if self.watch.get("min_free") is None else min(self.watch["min_free"], free)
            self.watch["total"] = total

    def _died(self, job, kind):
        """The job process ended without a word: say so, with the stage, the exit code and the likely cause."""
        self.job = None
        code = job.exitcode
        stage = estimator.NAMES.get(self.stage, self.stage or kind)
        cause = likely_cause(code, self.watch)
        kept = self._finish(f"stopped during {stage}") if kind == "simulate" else []
        hint = lighter(self.project) if kind == "simulate" else None
        log.error("%s process exited with code %s during %s; peak %.2f GB, least free %s GB", kind, code, stage,
                  self.watch.get("peak", 0), self.watch.get("min_free"))
        text = (f"The {kind} process stopped during '{stage}' (exit code {code}{f' = 0x{code & 0xFFFFFFFF:08X}' if code else ''}). "
                f"Likely cause: {cause}. ")
        if kind == "simulate":
            text += (f"The stages that had finished are kept: {', '.join(estimator.NAMES[s] for s in kept)}. " if kept
                     else "No stage had finished, so there are no results. ") + f"Try {hint['text']}."
        self.emit(type="error", kind=kind, message=text, partial=bool(kept), suggest=hint)

    def _suspects(self):
        """The parts most likely to make a merge slow: the ones made of several overlapping solids."""
        heavy = sorted((b for b in self.project["bodies"] if b.get("solids", 1) > 1), key=lambda b: -b["solids"])[:4]
        return ", ".join(f"{b['name']} ({b['solids']} solids)" for b in heavy) or "none stands out"

    def _stuck(self, job, stage, kind, args, simplified):
        """True when the job was stopped here. The merge is one native call that cannot report inside itself, so it gets
        a time budget: over it, the job is stopped and run again with the components as plain blocks (see geometry._block).
        Any other stage with no progress for STALL_S seconds only gets a visible note; the user decides to cancel."""
        waited = time.monotonic() - stage["since"]
        if stage["message"].startswith(geometry.MERGE_STAGE):
            budget = MERGE_BUDGET_BLOCKS_S if simplified else MERGE_BUDGET_S
            if waited > budget:
                self.job = None
                job.terminate()
                job.join(5)
                if simplified:
                    self.emit(type="error", kind=kind, message=(
                        f"Stage 'merging touching faces' did not finish in {waited:.0f} s, even with the components as plain "
                        f"blocks. Parts made of many overlapping solids merge slowest: {self._suspects()}. "
                        "Remove or simplify those parts in the STEP file, or hide the structure parts you do not need."))
                else:
                    log.warning("merge over %d s, running again with components as blocks (%s)", budget, self._suspects())
                    self.emit(type="progress", kind=kind, fraction=0.05, message=(
                        f"Merging touching faces took more than {budget} s (slowest suspects: {self._suspects()}). "
                        "Running again with the components as plain blocks."))
                    self.start(kind, args, simplify=True)
                return True
        return False

    def _pump(self, job, queue, kind, args=None, simplified=False):
        try:
            self._relay(job, queue, kind, args, simplified)
        except Exception as e:      # every run ends with results or an error, even when this thread itself fails
            log.error("monitoring the %s job failed\n%s", kind, traceback.format_exc())
            if self.job is job:
                self.job = None
                job.terminate()
                self._finish(f"failed: {e}")
                self.emit(type="error", kind=kind, message=f"The {kind} run could not be followed ({type(e).__name__}: {e}). "
                                                           "Finished stages are kept; details are in the log file.")

    def _relay(self, job, queue, kind, args, simplified):
        import queue as q

        stage = dict(message="", since=time.monotonic())
        while True:
            if self.job is job and self._stuck(job, stage, kind, args, simplified):
                return
            if self.job is job:
                self._watch(job)
            try:
                event = queue.get(timeout=0.2)
            except q.Empty:
                if job.is_alive():
                    continue
                if self.job is job:     # died without reporting: crash or out of memory, not cancel
                    self._died(job, kind)
                return
            except (EOFError, OSError):     # the pipe broke because the process died mid-message
                job.join(5)
                if self.job is job:
                    self._died(job, kind)
                return
            if self.job is not job:
                return
            if event["type"] == "progress":
                _track_stage(stage, event)
            elif event["type"] == "stage":
                self.stage = event["stage"]
            elif event["type"] == "partial":
                self.results, self.fields = self._load("partial")
            if event["type"] == "done":
                if kind == "simulate":
                    self.results, self.fields = self._load("results")
                    self.results["status"] = "complete"
                    try:
                        estimator.record(self.results)
                    except OSError as e:
                        log.warning("could not store the run's timings: %s", e)
                    if (self.results.get("scope") or {}).get("kind") == "whole" and self.fields is not None:
                        ids = [b["id"] for b in self.results["bodies"]]
                        self.coarse = dict(positions=self.fields["positions"], steady=self.fields["steady"],
                                           body_ids=[ids[i] for i in self.fields["vertex_body"]])
                self.job = None
                self.emit(**event)
                return
            if event["type"] == "error":
                log.error("%s failed: %s", kind, event.get("trace", event["message"]))
                event.pop("trace", None)
                self.job = None
                if kind == "simulate":
                    kept = self._finish(f"failed: {event['message']}")
                    event["partial"] = bool(kept)
                    if kept:
                        event["message"] += f" The stages that had finished are kept: {', '.join(estimator.NAMES[s] for s in kept)}."
                    if event.get("oom"):
                        event["suggest"] = lighter(self.project)
                        event["message"] += f" Try {event['suggest']['text']}."
                self.emit(**event)
                return
            self.emit(**event)


def scope_summary(plan, board=False):
    """What the results and the report say about the scope a run used."""
    if board:
        return dict(kind="board", label="Board alone", axis=plan["axis"], lo=plan["lo"], hi=plan["hi"], included=len(plan["included"]), excluded=0, clipped=0, coarse=0, notes=[], reduced=False)
    label = dict(avionics="Avionics bay only", payload="Payload section only", whole="Whole rocket", custom="Custom scope")[plan["kind"]]
    return dict(kind=plan["kind"], label=label, axis=plan["axis"], lo=plan["lo"], hi=plan["hi"], included=len(plan["included"]),
                excluded=len(plan["excluded"]), clipped=len(plan["clipped"]), coarse=len(plan["coarse"]), notes=plan["notes"],
                reduced=bool(plan["excluded"] or plan["clipped"]))


NTSTATUS = {0xC0000017: "out of memory", 0xC000012D: "out of memory (the Windows page file is full)",
            0xC0000005: "a crash inside a native library (access violation)", 0xC00000FD: "a stack overflow in a native library",
            0xC0000409: "a native library stopped the process (fast fail)"}


def likely_cause(code, watch):
    """Plain words for why a job process ended without a message, from its exit code and the memory seen while it ran."""
    peak, free, total = watch.get("peak", 0.0), watch.get("min_free"), watch.get("total")
    seen = f"it used up to {peak:.1f} GB" + (f" and the least free memory seen was {free:.1f} GB of {total:.0f} GB" if free is not None else "")
    u = None if code is None else code & 0xFFFFFFFF
    if u in (0xC0000017, 0xC000012D) or (free is not None and total and free < 0.06 * total):
        return f"out of memory ({seen})"
    if u in NTSTATUS:
        return f"{NTSTATUS[u]} ({seen})"
    if total and peak > 0.6 * total:
        return f"probably out of memory ({seen})"
    return f"not known; it was not short of memory ({seen}). The log file has details"


def lighter(project):
    """The next lighter setting to offer after a run that died or would not fit."""
    mm = float(solver_settings(project)["mesh_mm"])
    coarser = dict(mesh_mm=round(mm * 1.5, 1), text=f"a coarser mesh ({mm * 1.5:.1f} mm instead of {mm:g} mm)")
    if loads.is_board(project):
        return coarser
    s = scopes.settings(project)
    from core.simulate import analysis
    preset, todo = analysis(project)
    if "dynamics" in todo:
        return dict(analysis="standard", text="the Standard preset (no vibration and shock)")
    if s["kind"] == "whole":
        return dict(scope="payload", text="the Payload section scope")
    if s["kind"] in ("payload", "custom"):
        return dict(scope="avionics", text="the Avionics bay scope")
    if preset != "quick":
        return dict(analysis="quick", text="the Quick check preset")
    return coarser


MERGE_BUDGET_S = geometry.MERGE_BUDGET_S   # the exact merge of all parts; over it, run again with the components as plain blocks
MERGE_BUDGET_BLOCKS_S = 180   # the same merge with blocks; over it, stop with an error that names the stage
STALL_S = 60                  # no progress for this long in any stage: say so in the progress line
session = Session()
_autosave_lock = threading.Lock()
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def _authorised(headers, query):
    host = (headers.get("host") or "").split(":")[0]
    supplied = headers.get("x-token") or query.get("token") or ""
    return host in ("127.0.0.1", "localhost") and secrets.compare_digest(supplied, TOKEN)


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.url.path.startswith("/api/") and not _authorised(request.headers, request.query_params):
        return JSONResponse({"detail": "Not authorised"}, 403)
    return await call_next(request)


@app.exception_handler(Exception)
async def unexpected(_: Request, exc: Exception):
    log.error("request failed\n%s", "".join(traceback.format_exception(exc)))
    return JSONResponse({"detail": f"{type(exc).__name__}: {exc}"}, 500)


@app.exception_handler(ValueError)
async def bad_value(_: Request, exc: ValueError):
    return JSONResponse({"detail": str(exc)}, 400)


def _recent():
    f = HOME / "recent.json"
    try:
        return [p for p in json.loads(f.read_text(encoding="utf-8")) if Path(p).exists()]
    except (OSError, ValueError):
        return []


def _remember(path):
    items = [str(path)] + [p for p in _recent() if p != str(path)]
    (HOME / "recent.json").write_text(json.dumps(items[:8]), encoding="utf-8")


_gpu = None


def _part_rows():
    """Value/footprint per designator: pick-and-place first, the BOM fills what it lacks."""
    pnp = list((session.project.get("fab") or {}).get("parts") or [])
    have = {p["ref"].upper() for p in pnp}
    extra = [dict(ref=b["ref"], value=b["value"], package=b["footprint"]) for b in (session.project.get("bom") or {}).get("parts", []) if b["ref"] not in have]
    return pnp + extra


def _connector_classes():
    """Power or signal for every connector in the netlist, measured from the Gerber copper. Silent when there is no netlist."""
    try:
        pts = _net_points()
        refs = {p["ref"].upper() for p in pts if re.match(r"(J|P|CN)\d", p["ref"].upper())}
        rec, parsed, _ = _fab()
        session.project["connector_class"] = connectors.classify(rec, parsed, pts, refs) if refs else {}
    except (HTTPException, OSError, ValueError, KeyError):
        session.project["connector_class"] = {}
    _sync_from_netlist()


def _sync_from_netlist():
    """Pyro channels follow the connector table (core/pyro.py); the netlist names the MOSFET of each and the pin count of every part."""
    p = session.project
    try:
        pts = _net_points()
    except (HTTPException, OSError, ValueError, KeyError):
        pts = []
    pins = {}
    for q in pts:
        if not q["via"]:
            pins.setdefault(q["ref"].upper(), set()).add(q["pin"])
    names = {b["id"]: (b.get("ref") or "").upper() for b in p["bodies"]}
    for c in p["components"]:
        n = len(pins.get(names.get(c.get("body")) or (c.get("name") or "").upper(), ()))
        if n:
            c["pins"] = n
    pyro.sync(p, pts)


def _auto_ignore():
    """Parts the user marked 'no dissipation' in an earlier project come back marked, matched by value and footprint."""
    known = connectors.remembered_ignores()
    if not known:
        return
    now = set(session.project.get("ignored") or [])
    for p in (session.project.get("bom") or {}).get("parts", []):
        if f"{p['value']} {p['footprint']}".strip().lower() in known:
            now.add(p["ref"].upper())
    session.project["ignored"] = sorted(now)


def _quiet_refs():
    """Designators that need no thermal data: marked by the user, classed as test point, hole, fiducial or jumper, or a connector whose copper is signal-width."""
    rows = {r["ref"].upper(): r for r in _part_rows()}
    quiet = set(session.project.get("ignored") or [])
    quiet |= {ref for ref, r in rows.items() if parts.classify(ref, r.get("value", ""), r.get("package", ""))[0] in parts.QUIET}
    quiet |= {ref for ref, c in (session.project.get("connector_class") or {}).items() if c["level"] == "signal"}
    powered = {b["ref"].upper() for b in session.project["bodies"] if b.get("ref") and any(c["body"] == b["id"] for c in session.project["components"])}
    return sorted(quiet - powered)


DISSIPATING = ("ic", "transistor", "led")


def _auto_components():
    """Fills 'Parts that dissipate power' from the STEP bodies, the BOM and the parts library: every IC, transistor and LED that
    is not marked 'no thermal data'. A part found in the library by its part number gets the library's type, electrical
    values and datasheet numbers; any other starts as a generic 0 W part, which the page lists as 'assign power'. Adds only what
    is missing: nothing already in the list is changed or removed. Returns how many it added."""
    p = session.project
    have = {c["body"] for c in p["components"]}
    quiet = set(_quiet_refs())
    rows = {r["ref"].upper(): r for r in (p.get("bom") or {}).get("parts", [])}
    added = 0
    for b in p["bodies"]:
        ref = (b.get("ref") or "").upper()
        if b.get("role") != "component" or b["id"] in have or b.get("part") not in DISSIPATING or ref in quiet:
            continue
        key = bomlib.key_of(rows[ref]) if ref in rows else b.get("mpn", "")
        entry = dict(id=f"C{secrets.token_hex(4)}", body=b["id"], name=ref or b["name"], type="generic", watts=0, package=dict(type="leadless"))
        entry["auto"] = "from the STEP model" + (f" and the BOM ({key})" if key else "")
        p["components"].append(entry)
        added += 1
    _link_components()
    return added


def _link_components():
    """Brings every row in step with its BOM row (looked up by designator) and the parts library. Safe to repeat. Returns the names of the
    rows that changed; the results then show as out of date by themselves (project.stale)."""
    p = session.project
    lib = components.library()
    rows = {r["ref"].upper(): r for r in (p.get("bom") or {}).get("parts", [])}
    bodies = {b["id"]: b for b in p["bodies"]}
    changed = []
    for c in p["components"]:
        b = bodies.get(c.get("body")) or {}
        ref = (b.get("ref") or c.get("name") or "").upper()
        if components.link(c, lib, rows.get(ref) or dict(mpn=b.get("mpn", "")), b.get("part")):
            changed.append(c["name"])
    return changed


def _bom_info(quiet=None):
    b = session.project.get("bom")
    if not b:
        return None
    quiet = set(_quiet_refs()) if quiet is None else quiet
    pnp = (session.project.get("fab") or {}).get("parts") or []
    names = [x["name"] for x in session.project["bodies"] if x.get("role") == "component"]
    return dict(reconcile=bomlib.reconcile(b["parts"], pnp, names, quiet), datasheets=bomlib.needed([x for x in b["parts"] if x["ref"] not in quiet], session.project["bodies"], components.library()))


_gpu_lock = threading.Lock()


def _gpu_info():
    """Asking CuPy what it can see takes about 0.7 s the first time; warm() does it in the background at start-up."""
    global _gpu
    with _gpu_lock:
        if _gpu is None:
            _gpu = gpu_status()
    return _gpu


def _copper():
    """What is missing for the real copper (core/copper.py). While it is not empty no temperature, heat flow or safe load is shown."""
    return copper.problems(session.project, FAB) if session.project["bodies"] else []


def _hidden():
    """Why the stored results may not be shown, or None: the copper behind them is missing, or an older version averaged it."""
    if session.results is None:
        return None
    if not session.results.get("board_view"):
        return "The stored results come from an earlier version that averaged the copper over the board. They are not shown. Simulate again."
    missing = _copper()
    return "The stored results are not shown, because the copper of the board is not known. " + " ".join(missing) if missing else None


def state():
    _gpu_info()
    mats = data("materials")["materials"]
    quiet = set(_quiet_refs())
    return dict(
        version=__version__, project=session.project, results=None if (hidden := _hidden()) else session.results, hidden=hidden, copper_problems=_copper(), busy=session.busy(),
        stale=projectfile.stale(session.project, session.results),
        problems=validate(session.project, GEOM), recent=_recent(), autosave=AUTOSAVE.exists(),
        audit=data("audit"), gpu=dict(available=_gpu[0], name=_gpu[1]), log_file=str(HOME / "app.log"),
        materials=mats, solders=data("solders")["solders"], component_types=components.TYPES,
        packages=solder.PACKAGE_DEFAULTS, library=components.library(),
        structure_review=structbom.review(session.project), step_info=session.step_info, quiet_refs=sorted(quiet), part_classes=parts.classes(), bom=_bom_info(quiet), match=parts.report(session.project["bodies"], (session.project.get("fab") or {}).get("parts"), quiet))


@app.get("/api/state")
def get_state():
    return state()


_autosave_timer = None
_autosave_pending = False


def _autosave_write():
    global _autosave_pending
    _autosave_pending = False
    if not session.project["bodies"]:
        return
    try:
        with _autosave_lock:
            projectfile.save(AUTOSAVE, session.project, GEOM, fab_dir=FAB)
    except Exception as e:      # the project can change under the zip; the next edit schedules another write
        log.warning("autosave failed: %s", e)


def _autosave_soon(delay=5.0):
    """Zipping every body into the autosave takes 0.3 to 0.6 s of Python and holds the GIL, which stalls the window itself.
    So it runs once, a few seconds after the last edit, on its own thread, and never inside a request."""
    global _autosave_timer, _autosave_pending
    if _autosave_timer is not None:
        _autosave_timer.cancel()
    _autosave_pending = True
    _autosave_timer = threading.Timer(delay, _autosave_write)
    _autosave_timer.daemon = True
    _autosave_timer.start()


atexit.register(lambda: _autosave_pending and _autosave_write())


@app.put("/api/project")
def put_project(project: dict = Body(...)):
    known = {b["id"] for b in session.project["bodies"]}
    # Geometry lives here; the client may edit, hide or delete bodies but not invent them.
    for b in project.get("bodies", []):
        if b.get("id") not in known and not (GEOM / f"{b.get('id')}.brep").exists():
            raise HTTPException(400, "Unknown body in project")
        if not str(b.get("id", "")).isalnum():
            raise HTTPException(400, "Invalid body id")
    session.project = {**projectfile.EMPTY, **project}
    _sync_from_netlist()
    _autosave_soon()
    return dict(problems=validate(session.project, GEOM), copper_problems=_copper(), hidden=_hidden(), stale=projectfile.stale(session.project, session.results))


@app.post("/api/new")
def new_project(body: dict = Body(default={})):
    session.reset()
    if body.get("mode") == "board":
        session.project["mode"] = "board"
    return state()


@app.post("/api/upgrade")
def upgrade_project():
    """PCB only -> PCB in structure. Everything entered stays; the worked-out currents become the entered ones."""
    if loads.problems(session.project):
        raise HTTPException(400, " ".join(loads.problems(session.project)))
    session.project = loads.upgrade(session.project)
    session.results = session.fields = None
    _autosave_soon()
    return state()


@app.post("/api/loads")
def work_out_loads(project: dict = Body(...)):
    """PCB only: the current, input voltage and heat of every part at the entered loads, and what the result will rest on."""
    problems, net = loads.problems(project), loads.Net(project)
    got = dict(components=project.get("components", [])) if problems else loads.solve(project)
    return dict(problems=problems, preview=power_preview(got["components"]), assumptions=loads.assumptions(project), delivered={o["id"]: loads.source(o, net.regs) for o in net.outputs + net.pulses},
                over=got.get("over", []), **{k: got.get(k) for k in ("outputs", "rails", "supply")})


def _upload_to(file: UploadFile, suffixes):
    name = Path(file.filename or "upload").name
    if Path(name).suffix.lower() not in suffixes:
        raise HTTPException(400, f"{name}: expected {' or '.join(suffixes)}")
    target = WORK / "uploads" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    with target.open("wb") as out:
        while chunk := file.file.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD:
                raise HTTPException(413, "File is larger than 512 MB")
            out.write(chunk)
    return target


def _match_by_position(added, info):
    """Names a body with no designator after the pick-and-place part nearest to it.

    The STEP and the pick-and-place share the board's origin only sometimes, so the two clouds are first moved
    onto each other by their centres. A match is kept only when most bodies find one part within 1.5 mm and no
    part is claimed twice; otherwise nothing is renamed.
    """
    rows = (session.project.get("fab") or {}).get("parts") or []
    todo = [b for b in added if not parts.ref_of(b["name"]) and b.get("name") and "pcb" not in b["name"].lower()]
    if not rows or not todo:
        return
    from scipy.spatial import cKDTree
    pts = np.array([[r["x"], r["y"]] for r in rows if r.get("side", "top") == "top"] or [[0, 0]])
    cen = np.array([np.mean(np.array(b["bbox"]), axis=0)[:2] for b in todo])
    tree = cKDTree(pts)
    d, i = tree.query(cen - cen.mean(0) + pts.mean(0))
    good = d < 1.5
    if good.mean() < 0.5 or len(set(i[good])) < good.sum():
        info["position_match"] = "tried, no reliable match"
        return
    top = [r for r in rows if r.get("side", "top") == "top"]
    for b, k, g in zip(todo, i, good):
        if g:
            b["name"] = top[k]["ref"]
    info["position_match"] = f"{int(good.sum())} of {len(todo)} named by position"


def _sweep_geometry():
    """Removes geometry files no body refers to: what a cancelled import had already written."""
    keep = {b["id"] for b in session.project["bodies"]}
    for f in GEOM.glob("*.brep"):
        if f.stem not in keep:
            f.unlink(missing_ok=True)


@app.post("/api/import")
def import_step(files: list[UploadFile] = File(...), group: str = "board"):
    if group not in ("board", "structure"):
        raise HTTPException(400, "Unknown group")
    added, info = [], dict(solids=0, components=0, named=0, skipped={}, files=[])
    for n, file in enumerate(files):
        path = _upload_to(file, (".step", ".stp"))
        since = pool.geometry.gen
        session.emit(type="progress", kind="import", fraction=0.1 + 0.6 * n / len(files), message=f"reading {file.filename} ({n + 1} of {len(files)})")
        try:
            got, one = pool.geometry.run(pool.step_job, str(path), str(GEOM), cancellable=True, since=since)
        except pool.Cancelled:
            _sweep_geometry()
            raise HTTPException(499, "Import cancelled") from None
        added += got
        info["files"].append(file.filename)
        for k in ("solids", "components", "named"):
            info[k] += one[k]
        info["skipped"].update({k: v for k, v in one["skipped"].items() if v})
    # A second import of the same group replaces the first. A body with the same name keeps its id (so bolts and
    # placement still point at it) and every field the user set.
    old = {b["name"]: b for b in session.project["bodies"] if b.get("group", "board") == group}
    session.project["bodies"] = [b for b in session.project["bodies"] if b.get("group", "board") != group]
    kept = 0
    for b in added:
        o = old.get(b["name"])
        # The page caches display meshes by id, so an id is reused only when the shape is the same one.
        same = o and abs(o["volume"] - b["volume"]) < 1e-6 * max(o["volume"], 1) and np.allclose(o["bbox"], b["bbox"], atol=1e-6)
        if o and not same:
            b["_old"], kept = o, kept + 1
        if same:
            os.replace(GEOM / f"{b['id']}.brep", GEOM / f"{o['id']}.brep")
            b["id"], kept = o["id"], kept + 1
            session.mesh_cache.pop(o["id"], None)       # the geometry under this id was just replaced
            b["_old"] = o
    info["kept"] = kept
    session.emit(type="progress", kind="import", fraction=0.8, message="matching bodies to the pick-and-place file")
    _match_by_position(added, info)
    mats = data("materials")["materials"]
    remap = {}
    for b in added:
        # A first guess from the name, so obvious cases need no clicks. Everything stays editable.
        n = b["name"].lower()
        if group == "structure":
            role = "structure"
        else:
            role = ("pcb" if "pcb" in n or "board" in n else "standoff" if "standoff" in n or "spacer" in n
                    else "bolt" if "bolt" in n or "screw" in n else "component")
            if role == "pcb" and any(x.get("role") == "pcb" for x in session.project["bodies"] + added[: added.index(b)]):
                role = "component"
        b.update(role=role, group=group, material="fr4" if role == "pcb" else "steel_alloy" if role == "bolt" else None)
        o = b.pop("_old", None)
        if o and o["id"] != b["id"]:
            remap[o["id"]] = b["id"]
        if o:
            marks = o.get("src") or {}
            b["src"] = dict(marks)
            for field in ("role", "material", "part"):
                if marks.get(field) == "user" or (field == "material" and "material" not in marks and o.get("material")):
                    b[field] = o.get(field)
            for field in ("mesh", "mesh_mm", "emissivity", "bc", "hidden", "mpn", "value"):
                if field in o:
                    b[field] = o[field]
        assert b["material"] is None or b["material"] in mats
    session.project["bodies"] = session.project["bodies"] + added
    # Power entries follow their part to its new id; an entry whose part is gone is dropped, so the list never shows a part twice.
    alive = {b["id"] for b in session.project["bodies"]}
    for c in session.project["components"]:
        c["body"] = remap.get(c.get("body"), c.get("body"))
    session.project["components"] = [c for c in session.project["components"] if c.get("body") is None or c["body"] in alive]
    if group == "board":
        parts.apply(session.project["bodies"], _part_rows())
    session.results = session.fields = None
    session.step_info = info
    _auto_ignore()
    if group == "board":
        _auto_components()
    else:
        structbom.assign(session.project)
    return state()


def _fab(overrides=None):
    """Parses WORK/fab. Cached; pass overrides to re-read after the user corrects the layer table."""
    if session.fab is None or overrides is not None:
        rec, parsed, nets = fabrication.analyse(FAB, overrides if overrides is not None else (session.project.get("fab") or {}).get("overrides"))
        session.fab = (rec, parsed, nets)
        session.project["fab"] = {**rec, **{k: v for k, v in (session.project.get("fab") or {}).items() if k in ("align", "no_holes")}}
    return session.fab


@app.post("/api/fab")
def import_fab(files: list[UploadFile] = File(...)):
    """Gerber/Excellon/pick-and-place/netlist files, or zips of them. Adds to what is already loaded."""
    shutil.rmtree(FAB / "_in", ignore_errors=True)
    paths = [_upload_to(f, (".zip", ".gbr", ".ger", ".gtl", ".gbl", ".gts", ".gbs", ".gto", ".gbo", ".gtp", ".gbp", ".gko", ".gm1",
                           ".gml", ".g1", ".g2", ".g3", ".g4", ".g5", ".g6", ".drl", ".xln", ".exc", ".csv", ".pos", ".txt",
                           ".d356", ".ipc", ".net", ".xml", ".gbrjob", ".art", ".pho", ".tsv")) for f in files]
    try:
        fabrication.unpack(paths, FAB)
    except zipfile.BadZipFile as e:
        raise HTTPException(400, "That zip file is damaged") from e
    session.fab = session.project["fab"] = None        # another set of files: its alignment is checked afresh
    try:
        _fab(overrides={})
    except Exception as e:
        raise HTTPException(400, f"Could not read the fabrication files: {e}") from e
    parts.apply(session.project["bodies"], _part_rows())
    _connector_classes()
    _auto_components()
    session.results = session.fields = None
    return state()


@app.post("/api/fab/layers")
def fab_layers(body: dict = Body(...)):
    """The user's corrections to the layer table: {file: {kind, side}}."""
    clean = {}
    for name, o in (body.get("overrides") or {}).items():
        if o.get("kind") in fabrication.KINDS and o.get("side", "none") in fabrication.SIDES:
            clean[str(name)] = dict(kind=o["kind"], side=o.get("side", "none"))
            if isinstance(o.get("plated"), bool):
                clean[str(name)]["plated"] = o["plated"]
    if not FAB.is_dir():
        raise HTTPException(400, "Import fabrication files first")
    _fab(overrides=clean)
    _connector_classes()
    return state()


@app.get("/api/fab/render")
def fab_render(files: str):
    if not FAB.is_dir():
        raise HTTPException(404, "No fabrication files")
    rec, parsed, _ = _fab()
    png, meta = fabrication.render_png(FAB, parsed, rec, [f for f in files.split("|") if f])
    return Response(png, media_type="image/png", headers={"x-raster": json.dumps(meta)})


@app.get("/api/fab/placement")
def fab_placement():
    """Where the copper lies on the 3D board: the match that was found, and the corner and directions for drawing a layer over the model."""
    p = session.project
    if not FAB.is_dir() or not p.get("fab"):
        raise HTTPException(404, "No fabrication files")
    at, frame = copper.placement(p, FAB), copper.frame(p)
    if at is None:
        raise HTTPException(404, "Needs the board outline and a body with the role PCB")
    M = geometry.body_matrices(p)[next(b["id"] for b in p["bodies"] if b.get("role") == "pcb")]
    return {**at, **copper.corners(p["fab"]["outline"], at, frame, lambda q: M[:3, :3] @ q + M[:3, 3], 2)}


@app.delete("/api/fab")
def clear_fab():
    shutil.rmtree(FAB, ignore_errors=True)
    session.fab = None
    session.project["fab"] = None
    return state()


def _set_bom(bom):
    """Takes a new BOM, or None. What the old one gave to the bodies goes with it."""
    _link_components()          # rows of an older version learn first which values came from the BOM and the library they were made with
    was = {b["ref"]: b["mpn"] for b in (session.project.get("bom") or {}).get("parts", [])}
    now = {b["ref"]: b["mpn"] for b in (bom or {}).get("parts", [])}
    session.project["bom"] = bom
    for body in session.project["bodies"]:
        ref = body.get("ref")
        if now.get(ref):
            body["mpn"] = now[ref]
        elif body.get("mpn") and body["mpn"] == was.get(ref):
            del body["mpn"]
    parts.apply(session.project["bodies"], _part_rows())


def _read_bom(headers, rows, mapping, name):
    got, skipped = bomlib.apply_mapping(rows, mapping)
    _set_bom(dict(file=name, headers=headers, mapping=mapping, parts=got, skipped=skipped, rows=len(rows)))


_bom_cache = {}


@app.post("/api/bom")
def import_bom(file: UploadFile = File(...)):
    path = _upload_to(file, (".csv", ".xlsx", ".xlsm", ".txt", ".tsv"))
    try:
        key = hashlib.sha1(path.read_bytes()).hexdigest()
        if key not in _bom_cache:       # the same file is not parsed twice
            _bom_cache.clear()
            _bom_cache[key] = bomlib.read(path)
        headers, rows = _bom_cache[key]
    except (OSError, ValueError, KeyError) as e:
        raise HTTPException(400, f"Could not read the BOM: {e}") from e
    except Exception as e:      # openpyxl raises many types on damaged workbooks
        raise HTTPException(400, f"Could not read {path.name}: {e}") from e
    session.bom_rows = rows
    mapping = bomlib.remembered(headers)
    remembered = mapping is not None
    mapping = mapping or bomlib.suggest(headers)
    _read_bom(headers, rows, mapping, path.name)
    session.project["bom"]["remembered"] = remembered
    session.project["bom"]["preview"] = rows[:6]
    _auto_ignore()
    _auto_components()
    return state()


@app.post("/api/bom/remove")
def remove_bom():
    _set_bom(None)
    session.bom_rows = None
    _link_components()
    return state()


@app.post("/api/bom/mapping")
def bom_mapping(body: dict = Body(...)):
    b = session.project.get("bom")
    rows = getattr(session, "bom_rows", None)
    if not b or rows is None:
        raise HTTPException(400, "Import the BOM file again to change its columns")
    mapping = {k: int(v) for k, v in (body.get("mapping") or {}).items() if k in bomlib.FIELDS and v not in (None, "")}
    if "ref" not in mapping:
        raise HTTPException(400, "Choose the designator column")
    bomlib.remember(b["headers"], mapping)
    _read_bom(b["headers"], rows, mapping, b["file"])
    session.project["bom"]["preview"] = rows[:6]
    _auto_components()
    return state()


@app.post("/api/structure-bom")
def import_structure_bom(file: UploadFile = File(...)):
    path = _upload_to(file, (".csv", ".xlsx", ".xlsm", ".txt", ".tsv"))
    try:
        sheet = structbom.read(path)
    except Exception as e:      # openpyxl raises many types on damaged workbooks
        raise HTTPException(400, f"Could not read {path.name}: {e}") from e
    old = session.project.get("structure_bom") or {}
    # What was confirmed for the last version of the file still holds for the same names.
    sheet["materials"] = old.get("materials") or {}
    session.project["structure_bom"] = sheet
    return _bom_applied()


def _bom_applied(override=()):
    structbom.assign(session.project, override)
    _autosave_soon()
    return {**state(), "stale": projectfile.stale(session.project, session.results)}


@app.post("/api/structure-bom/update")
def update_structure_bom(body: dict = Body(...)):
    """mapping: which column is what. rows: {body name: row or null}. materials: {name in the file: library id}. use_file: ids of bodies
    set by hand that shall take the file's material. remove: forget the file (materials already given stay)."""
    sheet = session.project.get("structure_bom")
    if not sheet:
        raise HTTPException(400, "Import a structure BOM first")
    if body.get("remove"):
        session.project["structure_bom"] = None
        for b in session.project["bodies"]:
            if (b.get("src") or {}).get("material") == "bom":
                b["src"]["material"] = "user"
        for m in (session.project.get("custom_materials") or {}).values():
            m.pop("bom", None)
        return _bom_applied()
    if body.get("mapping") is not None:
        sheet["mapping"] = structbom.clean_mapping(body["mapping"], sheet["headers"])
        bomlib.remember(["structure", *sheet["headers"]], sheet["mapping"])
        sheet["remembered"] = True
    numbers = {n for n, _ in sheet["table"]}
    for name, row in (body.get("rows") or {}).items():
        if row is not None and row not in numbers:
            raise HTTPException(400, f"There is no row {row}")
        sheet["rows"][name] = row
    sheet["materials"].update({k: v for k, v in (body.get("materials") or {}).items() if v})
    return _bom_applied(set(body.get("use_file") or []))


@app.post("/api/structure-template")
def structure_template(body: dict = Body(default={})):
    if not structbom.structure_bodies(session.project):
        raise HTTPException(400, "Import the structure STEP file first: the template lists its bodies")
    content = structbom.template(session.project)
    if body.get("path"):
        target = Path(body["path"]).with_suffix(".xlsx")
        target.write_bytes(content)
        return dict(path=str(target))
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


PDF_CACHE_MAX = 200


def _pdf_read(path):
    """-> (text of the first pages, suggested values). Cached by the file's content and name (which holds the package code), so a PDF seen before is instant."""
    since = pool.pdfs.gen
    key = hashlib.sha1(path.read_bytes() + path.stem.encode() + repr(datasheet.RULES).encode() + str(datasheet.VERSION).encode()).hexdigest()
    cache = HOME / "pdfcache" / f"{key}.json"
    try:
        d = json.loads(cache.read_text(encoding="utf-8"))
        return d["text"], d["found"]
    except (OSError, ValueError, KeyError):
        pass
    try:
        text, found = pool.pdfs.run(pool.pdf_job, str(path), cancellable=True, since=since)
    except pool.Cancelled:
        raise HTTPException(499, "Cancelled") from None
    cache.parent.mkdir(exist_ok=True)
    tmp = cache.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(dict(text=text[:30000], found=found)), encoding="utf-8")
    tmp.replace(cache)          # a half-written file is never seen under its real name
    old = sorted(cache.parent.glob("*.json"), key=lambda f: f.stat().st_mtime)
    for f in old[:-PDF_CACHE_MAX]:
        f.unlink(missing_ok=True)
    for f in cache.parent.glob("*.tmp"):
        if time.time() - f.stat().st_mtime > 3600:      # left by a crash
            f.unlink(missing_ok=True)
    return text, found


@app.post("/api/datasheets")
def read_datasheets(files: list[UploadFile] = File(...)):
    """Reads PDFs, matches each to the part numbers the BOM needs and suggests values. The PDFs are not kept."""
    wanted = [g["part_number"] for g in (_bom_info() or {}).get("datasheets", [])]
    out = []
    for f in files:
        path = _upload_to(f, (".pdf",))
        try:
            text, found = _pdf_read(path)
            out.append(dict(file=path.name, parts=bomlib.match_pdf(path.name, text, wanted), suggestions=found, warnings=datasheet.check(datasheet.best(found))))
        except Exception as e:
            out.append(dict(file=path.name, parts=[], suggestions=[], error=f"Could not read this PDF ({type(e).__name__}). Enter the values by hand."))
        finally:
            path.unlink(missing_ok=True)
    return out


def _net_points():
    fab = session.project.get("fab") or {}
    name = fab.get("netlist_file")
    if not name or not (FAB / name).exists():
        raise HTTPException(400, "Load an IPC-D-356 netlist first (Fab data step)")
    return fabrication.netlist_points(FAB / name)


@app.get("/api/currents/nets")
def current_nets():
    """Nets with at least two real parts, for choosing a current path."""
    nets = {}
    for p in _net_points():
        if not p["via"]:
            nets.setdefault(p["net"], set()).add(p["ref"])
    return {n: sorted(r) for n, r in sorted(nets.items()) if len(r) >= 2}


@app.post("/api/currents/run")
def run_currents(body: dict = Body(...)):
    """Solves the DC current of each path through the Gerber copper. A path: {net, source, amps, sinks: [{ref, amps?}], temp_C?}."""
    p = session.project
    fab = p.get("fab")
    if not fab or not fab.get("copper"):
        raise HTTPException(400, "Load Gerber and drill files first (Fab data step)")
    points = _net_points()
    mats = data("materials")["materials"]
    cu = {**mats, **p.get("custom_materials", {})}["copper"]
    if "resistivity_ohm_m" not in cu:
        raise HTTPException(400, "The copper material has no resistivity")
    n_layers = len(fab["copper"])
    pcb = p.get("pcb") or {}
    thick, plating = [float(v) for v in pcb.get("copper_um") or [] if v], pcb.get("plating_um")
    if len(thick) != n_layers or not plating:
        raise HTTPException(400, "Enter the copper thickness of every layer and the plating in the holes first (Board stack-up)")
    holes = fab["holes"]
    board_t = float(next((b["bbox"][1][i] - b["bbox"][0][i] for b in p["bodies"] if b.get("role") == "pcb" for i in [min(range(3), key=lambda k: b["bbox"][1][k] - b["bbox"][0][k])]), 1.6))
    results, paths = [], body.get("paths") or []
    for path in paths:
        try:
            net, src, amps = path["net"], path["source"], float(path["amps"])
            if amps <= 0:
                raise ValueError("Enter the current in amperes")
            on_net = [q for q in points if q["net"] == net]
            sinks = path.get("sinks") or []
            if not sinks:
                raise ValueError("Choose at least one sink part")
            given = sum(float(s["amps"]) for s in sinks if s.get("amps") not in (None, ""))
            blank = [s for s in sinks if s.get("amps") in (None, "")]
            if given > amps * (1 + 1e-9) or (not blank and abs(given - amps) > 1e-6 * amps):
                raise ValueError(f"The sink currents add up to {given:g} A but the source carries {amps:g} A")
            share = (amps - given) / len(blank) if blank else 0.0
            src_pins = [q for q in on_net if q["ref"] == src]
            terms_src = [dict(x=q["x"], y=q["y"], layer=q["layer"], amps=amps / len(src_pins)) for q in src_pins]
            terms_sink = []
            for s in sinks:
                a = float(s["amps"]) if s.get("amps") not in (None, "") else share
                pins = [q for q in on_net if q["ref"] == s["ref"]]
                if not pins:
                    raise ValueError(f"{s['ref']} has no pin on net {net}")
                terms_sink += [dict(x=q["x"], y=q["y"], layer=q["layer"], amps=a / len(pins)) for q in pins]
            if not terms_src:
                raise ValueError(f"{src} has no pin on net {net}")
            vias = []
            for q in on_net:
                if q["via"] or q["layer"] == 0:
                    d = min(holes, key=lambda h: (h["x"] - q["x"]) ** 2 + (h["y"] - q["y"]) ** 2, default=None)
                    if d and (d["x"] - q["x"]) ** 2 + (d["y"] - q["y"]) ** 2 < 0.2 ** 2:
                        vias.append(dict(x=q["x"], y=q["y"], d=d["d"]))
            temp = float(path.get("temp_C", p["environment"].get("ground_ambient_C", 25)))
            rho = cu["resistivity_ohm_m"] * (1 + cu.get("resistivity_tempco_per_K", 0.00393) * (temp - 20))
            out = copperflow.solve(FAB, fab.get("overrides"), dict(sources=terms_src, sinks=terms_sink, vias=vias, board_t_mm=board_t), thick, rho, plating_um=float(plating))
            out.update(net=net, source=src, temp_C=temp, sinks=[dict(ref=s["ref"], amps=(float(s["amps"]) if s.get("amps") not in (None, "") else share), assumed=s.get("amps") in (None, "")) for s in sinks],
                       notes=[f"Terminals are discs of {copperflow.PAD_RADIUS_MM} mm radius; real pad shapes are not read.",
                              f"Copper resistivity {rho:.3e} ohm m at {temp:g} C (annealed copper: PCB copper is slightly higher).",
                              ("Copper thickness " + ", ".join(f"{t:g}" for t in thick) + f" um per layer, plating {float(plating):g} um, as entered."),
                              f"{len(vias)} barrels matched to drill hits."]
                       + ([f"Sink current was not given for {', '.join(s['ref'] for s in blank)}: the remainder was split equally."] if blank else []))
            results.append(out)
        except (ValueError, KeyError) as e:
            raise HTTPException(400, f"{path.get('net', 'path')}: {e}") from e
    p["currents"] = dict(use=bool(body.get("use", True)), paths=paths, results=results)
    session.results = session.fields = None
    return state()


@app.post("/api/flight")
def read_flight(file: UploadFile = File(...)):
    path = _upload_to(file, (".csv", ".txt"))
    try:
        return flight.parse(path.read_text(encoding="utf-8-sig", errors="replace"))
    finally:
        path.unlink(missing_ok=True)


@app.get("/api/hardware/holes")
def hardware_holes():
    fab = session.project.get("fab")
    if not fab:
        raise HTTPException(400, "Load the drill files first (Fab data step)")
    return dict(holes=hardware.detect(fab["holes"]), catalog=hardware.catalog())


@app.post("/api/hardware/bolts")
def hardware_bolts(body: dict = Body(default={})):
    """One bolt per detected mounting hole (or the listed ones). Holes that already have a bolt are skipped."""
    p = session.project
    if not p.get("fab") or not any(b.get("role") == "pcb" for b in p["bodies"]):
        raise HTTPException(400, "Needs drill data (Fab data step) and a PCB body (PCB model step)")
    have = {c.get("from_hole") for c in p["connections"]}
    new = [c for c in hardware.bolts(p, FAB, body.get("size"), body.get("indices")) if c["from_hole"] not in have]
    p["connections"] = p["connections"] + new
    session.results = session.fields = None
    return state()


@app.post("/api/ignore")
def ignore(body: dict = Body(...)):
    """Mark designators 'ignore, no dissipation' (or take the mark off). Remembered in this project and across projects.

    A part with a power value entered in the BOM step is refused: it does dissipate.
    """
    refs = {str(r).upper() for r in body.get("refs", []) if str(r).strip()}
    on = bool(body.get("ignore", True))
    powered = {b["ref"].upper() for b in session.project["bodies"] if b.get("ref") and any(c["body"] == b["id"] for c in session.project["components"])}
    blocked = sorted(refs & powered) if on else []
    refs -= set(blocked)
    now = set(session.project.get("ignored") or [])
    session.project["ignored"] = sorted(now | refs if on else now - refs)
    by_ref = {p["ref"].upper(): p for p in (session.project.get("bom") or {}).get("parts", [])}
    keys = {f"{by_ref[r]['value']} {by_ref[r]['footprint']}".strip().lower() for r in refs if r in by_ref}
    connectors.remember_ignores({k for k in keys if k}, on)
    out = state()
    out["refused"] = blocked
    return out


@app.post("/api/reclassify")
def reclassify():
    """Re-reads designators for every body whose class or material the user has not set."""
    parts.apply(session.project["bodies"], _part_rows())
    return state()


@app.post("/api/sample")
def load_sample(mode: str = "structure"):
    from core import sample

    session.reset()
    session.project = (sample.board if mode == "board" else sample.project)(GEOM)
    parts.apply(session.project["bodies"])
    return state()


@app.get("/api/mesh/{body_id}")
def body_mesh(body_id: str):
    if not body_id.isalnum() or not (GEOM / f"{body_id}.brep").exists():
        raise HTTPException(404, "No such body")
    if body_id not in session.mesh_cache:
        session.mesh_cache[body_id] = pool.geometry.run(pool.mesh_job, str(GEOM / f"{body_id}.brep"))
    return Response(session.mesh_cache[body_id], media_type="application/octet-stream")


@app.post("/api/clearance")
def clearance(project: dict = Body(...)):
    if not all(str(b.get("id", "")).isalnum() for b in project.get("bodies", [])):
        raise HTTPException(400, "Invalid body id")
    return pool.geometry.run(pool.clearance_job, project, str(GEOM))


@app.post("/api/power-preview")
def power_preview(items: list = Body(...)):
    out = []
    for c in items:
        try:
            watts, formula = components.power(c)
            out.append(dict(id=c.get("id"), watts=watts, formula=formula))
        except (ValueError, TypeError) as e:
            out.append(dict(id=c.get("id"), error=str(e)))
    return out


@app.post("/api/datasheet")
def read_datasheet(file: UploadFile = File(...)):
    path = _upload_to(file, (".pdf",))
    try:
        found = _pdf_read(path)[1]
        return dict(file=path.name, suggestions=found, warnings=datasheet.check(datasheet.best(found)))
    except Exception as e:  # pdf parsers raise many types on damaged files
        raise HTTPException(400, f"Could not read {path.name}: {e}") from e


@app.post("/api/library")
def add_part(body: dict = Body(...)):
    if not body.get("part_number"):
        raise HTTPException(400, "Enter a part number")
    return _save_library(str(body["part_number"]), body.get("part") or {})


@app.post("/api/library/remove")
def remove_part(body: dict = Body(...)):
    if body.get("part_number") not in components.library():
        raise HTTPException(404, "That part is not in the library")
    return _save_library(body["part_number"], None)


def _save_library(part_number, part):
    """Every change of the library reaches the parts of this project at once. updated: the parts whose values changed."""
    _link_components()          # as in _set_bom: before the old entry is gone
    before = json.dumps(session.project["components"], sort_keys=True, default=str)
    components.save_part(part_number, part)
    updated = _link_components()
    if json.dumps(session.project["components"], sort_keys=True, default=str) != before:
        _autosave_soon()
    return {**state(), "updated": updated}


@app.post("/api/components/auto")
def auto_components():
    """The button behind 'Add the parts from the STEP model and BOM'."""
    _auto_components()
    return state()


@app.post("/api/fit-battery")
def fit_battery(body: dict = Body(...)):
    return power.fit_battery(body["curves"], body.get("r0_ohm"))


@app.post("/api/job")
def start_job(body: dict = Body(...)):
    kind = body.get("kind")
    if kind not in ("simulate", "sweep", "calibrate", "selftest"):
        raise HTTPException(400, "Unknown job")
    if kind != "selftest":
        problems = validate(session.project, GEOM)
        if problems:
            raise HTTPException(400, " ".join(problems))
    if kind == "simulate" and not session.busy():
        est = estimator.estimate(session.project, GEOM, session.coarse_temps())
        check = estimator.check_memory(est)
        if check["level"] == "refuse" and not body.get("force"):
            raise HTTPException(409, dict(message=check["message"], memory=check, suggest=lighter(session.project)))
    session.start(kind, body.get("args", {}))
    return dict(ok=True, cursor=len(session.events))


@app.get("/api/estimate")
def get_estimate():
    """Before a run: the chosen scope and preset in full, each scope card and preset in short, and the memory check."""
    p = session.project
    if not p["bodies"]:
        return None
    coarse = session.coarse_temps()
    now = estimator.estimate(p, GEOM, coarse)
    short = lambda e: dict(seconds=e["total"]["seconds"], memory_gb=e["memory_gb"], tets=e["tets"], long=e["long"],
                           included=len(e["scope"]["included"]), excluded=len(e["scope"]["excluded"]), expect=e["expect"],
                           stages={s: v["seconds"] for s, v in e["stages"].items()})
    if loads.is_board(p):
        gpu = estimator.free_gpu() if (_gpu or (False,))[0] else (None, None)
        return dict(current=now, cards={}, presets={}, memory=estimator.check_memory(now, gpu=gpu), gpu=dict(free_gb=gpu[0], total_gb=gpu[1]),
                    coarse_available=False, plan=now["scope"], lighter=lighter(p) if now["long"] else None)
    cards = {k: short(estimator.estimate({**p, "scope": {**(p.get("scope") or {}), "kind": k}}, GEOM, coarse)) for k in scopes.KINDS}
    presets = {k: short(estimator.estimate({**p, "analysis": {"preset": k}}, GEOM, coarse)) for k in ("quick", "standard", "full")}
    gpu = estimator.free_gpu() if (_gpu or (False,))[0] else (None, None)
    return dict(current=now, cards=cards, presets=presets, memory=estimator.check_memory(now, gpu=gpu),
                gpu=dict(free_gb=gpu[0], total_gb=gpu[1]), coarse_available=session.coarse is not None,
                plan=now["scope"], lighter=lighter(p) if now["long"] else None)


def warm():
    """Starts the geometry workers so the first import does not wait for the CAD kernel to load."""
    pool.geometry.start()
    threading.Thread(target=lambda: (_gpu_info(), __import__("openpyxl")), daemon=True).start()


quit_event = threading.Event()


@app.post("/api/quit")
def quit_service():
    """Tests and the self-test stop the service this way."""
    quit_event.set()
    return dict(ok=True)


def shutdown():
    """The window closed: stop the solver and the workers."""
    session.cancel()
    pool.geometry.cancel()
    pool.pdfs.cancel()


@app.post("/api/cancel")
def cancel(body: dict = Body(...)):
    """Stops what the user pressed Cancel on and nothing else: {what: 'import'} kills the import workers, {what: 'solver'} the running simulation."""
    what = body.get("what")
    if what == "import":
        pool.geometry.cancel()
        pool.pdfs.cancel()
    elif what == "solver":
        session.cancel()
    else:
        raise HTTPException(400, "Say what to cancel: 'import' or 'solver'")
    return dict(ok=True)


@app.websocket("/ws")
async def events(ws: WebSocket):
    import asyncio

    if not _authorised(ws.headers, ws.query_params):
        await ws.close(code=1008)
        return
    await ws.accept()
    cursor = len(session.events)
    try:
        while True:
            while cursor < len(session.events):
                await ws.send_json(session.events[cursor])
                cursor += 1
            await asyncio.sleep(0.1)
    except (WebSocketDisconnect, RuntimeError):
        return


@app.get("/api/results")
def get_results():
    if _hidden():
        raise HTTPException(409, _hidden())
    return session.results


@app.get("/api/fields")
def get_fields():
    """uint32 header length, JSON header [{name, dtype, shape}], then 4-byte aligned raw arrays."""
    if session.fields is None:
        raise HTTPException(404, "No results yet")
    if _hidden():
        raise HTTPException(409, _hidden())
    header = [dict(name=k, dtype=str(v.dtype), shape=list(v.shape)) for k, v in session.fields.items()]
    head = json.dumps(header).encode()
    head += b" " * (-len(head) % 4)
    parts = [struct.pack("<I", len(head)), head]
    for v in session.fields.values():
        raw = v.tobytes()
        parts.append(raw + b"\0" * (-len(raw) % 4))
    return Response(b"".join(parts), media_type="application/octet-stream")


def _save_to(path):
    projectfile.save(path, session.project, GEOM, session.results, session.fields, FAB)


@app.post("/api/save")
def save(body: dict = Body(default={})):
    if body.get("path"):
        path = Path(body["path"])
        if path.suffix.lower() != ".pcbsim":
            path = path.with_suffix(".pcbsim")
        _save_to(path)
        _remember(path)
        return dict(path=str(path))
    name = "".join(ch for ch in session.project.get("name", "project") if ch.isalnum() or ch in " -_").strip()
    path = WORK / f"{name or 'project'}.pcbsim"
    _save_to(path)
    return FileResponse(path, filename=path.name)


def _open(path):
    session.cancel()
    staging = HOME / "opening"
    FAB_STAGING = HOME / "opening-fab"
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(FAB_STAGING, ignore_errors=True)
    project, results, fields = projectfile.load(path, staging, FAB_STAGING)   # fails before touching the current session
    session.reset()
    for f in staging.glob("*.brep"):
        f.replace(GEOM / f.name)
    if FAB_STAGING.is_dir():
        shutil.copytree(FAB_STAGING, FAB, dirs_exist_ok=True)
    project.pop("app_version", None)
    session.project, session.results, session.fields = project, results, fields
    if FAB.is_dir() and project.get("fab"):
        try:
            _fab(overrides=project["fab"].get("overrides") or {})       # read again: an older version stored less about the files
        except Exception as e:      # a damaged file: copper.problems names it
            log.warning("fabrication files: %s", e)
    _sync_from_netlist()
    _link_components()          # the library may have changed since the project was saved
    return state()


@app.post("/api/open")
def open_upload(file: UploadFile = File(...)):
    path = _upload_to(file, (".pcbsim",))
    held = HOME / "opened.pcbsim"
    shutil.copy(path, held)
    return _open(held)


@app.post("/api/open-recent")
def open_recent(body: dict = Body(...)):
    if body.get("autosave"):
        return _open(AUTOSAVE)
    if body.get("path") not in _recent():
        raise HTTPException(404, "That file is no longer available")
    return _open(Path(body["path"]))


@app.post("/api/report")
def make_report(body: dict = Body(default={})):
    if session.results is None:
        raise HTTPException(400, "Run a simulation first")
    if _hidden():
        raise HTTPException(400, _hidden())
    if projectfile.stale(session.project, session.results):
        raise HTTPException(400, "Inputs changed since this run. Simulate again, then export.")
    target = Path(body["path"]).with_suffix(".pdf") if body.get("path") else WORK / "report.pdf"
    images = [(i["url"], i.get("caption", "")) for i in body.get("images", [])]
    report.build(target, session.project, session.results, session.fields, images, white=body.get("white", True))
    if body.get("path"):
        return dict(path=str(target))
    return FileResponse(target, filename="pcb-thermal-report.pdf", media_type="application/pdf")


@app.get("/")
def index():
    page = UI_DIST / "index.html"
    if not page.exists():
        return HTMLResponse("<h1>UI not built</h1><p>Run: cd ui &amp;&amp; npm install &amp;&amp; npm run build</p>", 503)
    return HTMLResponse(page.read_text(encoding="utf-8").replace("__TOKEN__", TOKEN))


if (UI_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=UI_DIST / "assets"), name="assets")
