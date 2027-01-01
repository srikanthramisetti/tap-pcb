"""Runs in a child process so the UI never freezes and cancel can simply terminate it."""
import json
import threading
import time
import traceback
from pathlib import Path

import numpy as np


HEARTBEAT_S = 5


def run_job(kind, project, geom_dir, work_dir, args, queue):
    stage = dict(fraction=0.0, message="starting", since=time.monotonic())

    def progress(fraction, message):
        if message != stage["message"]:
            stage.update(message=message, since=time.monotonic())
        stage["fraction"] = float(fraction)
        queue.put(dict(type="progress", kind=kind, fraction=float(fraction), message=message))

    done = threading.Event()

    def beat():
        # A native call (the merge, the mesher) can run for minutes without a word. This says, every few seconds, what
        # the job is on and for how long; "heartbeat" tells the session it is not progress, so it can still spot a stall.
        while not done.wait(HEARTBEAT_S):
            queue.put(dict(type="progress", kind=kind, fraction=stage["fraction"], heartbeat=True,
                           message=f"{stage['message']} · {time.monotonic() - stage['since']:.0f} s"))

    threading.Thread(target=beat, daemon=True).start()

    try:
        work = Path(work_dir)
        if kind == "simulate":
            from core.simulate import simulate

            def partial(results, fields):
                # Written beside, then renamed: the session never reads half a file. Kept if a later stage dies.
                _write(work, "partial", results, fields)
                queue.put(dict(type="partial", kind=kind, running=results.get("running"), done=results["analysis"]["done"]))

            def started(name):
                queue.put(dict(type="stage", kind=kind, stage=name))

            results, fields = simulate(project, geom_dir, progress, partial, started)
            _write(work, "results", results, fields)
            queue.put(dict(type="done", kind=kind))
        elif kind == "sweep":
            from core.simulate import sweep

            queue.put(dict(type="done", kind=kind, payload=_clean(sweep(project, geom_dir, args, progress))))
        elif kind == "calibrate":
            from core.simulate import calibrate

            out = calibrate(project, geom_dir, args["component_id"], float(args["measured_C"]),
                            args.get("parameter", "h_scale"), progress, args.get("at", "top"))
            queue.put(dict(type="done", kind=kind, payload=_clean(out)))
        else:
            from core import selftest

            queue.put(dict(type="done", kind=kind, payload=_clean(selftest.run(progress))))
    except MemoryError:
        queue.put(dict(type="error", kind=kind, oom=True, message=f"Out of memory during '{stage['message']}'.",
                       trace=traceback.format_exc()))
    except ValueError as e:        # something the user can fix
        queue.put(dict(type="error", kind=kind, message=str(e), trace=traceback.format_exc()))
    except Exception as e:
        queue.put(dict(type="error", kind=kind, message=f"{type(e).__name__}: {e}", trace=traceback.format_exc()))
    finally:
        done.set()


def _write(work, name, results, fields):
    """results -> {name}.json, fields -> {name}_fields.npz, each replaced in one step."""
    tmp = work / f"{name}.json.tmp"
    tmp.write_text(json.dumps(_clean(results)), encoding="utf-8")
    np.savez(work / f"{name}_fields.tmp.npz", **fields)
    (work / f"{name}_fields.tmp.npz").replace(work / f"{name}_fields.npz")
    tmp.replace(work / f"{name}.json")


def _clean(x):
    """NumPy scalars to Python, non-finite numbers to null: JSON has no NaN."""
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    if isinstance(x, np.generic):
        x = x.item()
    if isinstance(x, float) and not np.isfinite(x):
        return None
    return x
