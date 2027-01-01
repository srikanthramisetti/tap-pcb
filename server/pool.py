"""Worker processes for the work that holds the GIL: reading STEP files, meshing, collision checks and PDF text.

Each pool is a few spawned processes started on first use (and warmed at start-up, so the first import does not pay for loading
the CAD kernel). A pool can be cancelled: its workers are killed and the next call gets fresh ones. The functions at the bottom
run inside the workers and import their libraries there, so this module stays cheap to import.
"""
import multiprocessing as mp
import os
import struct
import threading
from concurrent.futures import CancelledError, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool


MAX_AFTER_CANCEL = 3     # a call the user did not cancel is retried this many times if the user cancels again


class Cancelled(Exception):
    pass


class Workers:
    def __init__(self, n, warm=None):
        self.n, self.warm, self._pool, self._gen = n, warm, None, 0     # _gen counts cancels
        self._lock = threading.Lock()
        self._active = 0             # calls in flight

    @property
    def gen(self):
        return self._gen

    def _get(self):
        with self._lock:
            if self._pool is None:
                self._pool = ProcessPoolExecutor(max_workers=self.n, mp_context=mp.get_context("spawn"))
            return self._pool

    def start(self):
        """Load the libraries in every worker now, in the background."""
        if self.warm:
            for _ in range(self.n):
                self._get().submit(self.warm)

    def run(self, fn, *args, cancellable=False, since=None):
        """Runs fn in a worker and waits. If a cancel killed the workers while this call was in flight, a `cancellable` call (an
        import the user pressed Cancel on) raises Cancelled; any other call (a mesh, a collision check) runs again on fresh
        workers, because the user did not cancel it: up to MAX_AFTER_CANCEL times, since the user may press Cancel again. A worker
        that died on its own (bad file, out of memory) gets one more try, then its error is raised. `since` is the cancel counter read when the
        user's request began: a Cancel pressed after that, even before this call reached a worker, still counts."""
        with self._lock:
            self._active += 1
        try:
            return self._run(fn, args, cancellable, since)
        finally:
            with self._lock:
                self._active -= 1

    def release(self):
        """Ends the idle workers to give back their memory (0.37 GB for each CAD worker); the next call starts new ones."""
        with self._lock:
            if self._active or self._pool is None:
                return
            pool, self._pool = self._pool, None
        self._kill(pool)

    def _run(self, fn, args, cancellable, since):
        after_cancel, died = 0, False
        while True:
            seen = self._gen if since is None else since
            if cancellable and self._gen != seen:
                raise Cancelled("Cancelled")
            pool = self._get()       # the pool this call is using: only this one is dropped if it breaks, never a newer one
            try:
                try:
                    future = pool.submit(fn, *args)
                except (BrokenProcessPool, RuntimeError):   # the pool was shut down by a cancel between _get and submit
                    raise BrokenProcessPool("pool closed") from None
                if cancellable and self._gen != seen:      # a Cancel landed between the check above and the submit
                    self._drop(pool)
                    raise Cancelled("Cancelled")
                return future.result()
            except (BrokenProcessPool, CancelledError):     # CancelledError: the call was still queued when a cancel shut the pool
                self._drop(pool)
                if self._gen != seen:
                    if cancellable:
                        raise Cancelled("Cancelled") from None
                    after_cancel += 1
                    since = None       # counted now; a further cancel is a new one
                    if after_cancel > MAX_AFTER_CANCEL:
                        raise BrokenProcessPool("cancelled too many times in a row") from None
                elif died:
                    raise
                else:
                    died = True

    @staticmethod
    def _kill(pool):
        """Stop every worker of this pool now. shortcut: reaches into ProcessPoolExecutor's process table; there is no public way to kill a busy worker."""
        for p in list((getattr(pool, "_processes", None) or {}).values()):
            p.kill()
        pool.shutdown(wait=False, cancel_futures=True)

    def _drop(self, pool):
        """A call found `pool` broken. Forget it, but only if it is still the current one: another call may already have started fresh workers."""
        with self._lock:
            if self._pool is pool:
                self._pool = None
        self._kill(pool)

    def kill(self):
        with self._lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            self._kill(pool)

    def cancel(self):
        self._gen += 1
        self.kill()


def cores():
    return max(1, (os.cpu_count() or 2) - 1)


def _warm_geometry():
    import cadquery  # noqa: F401
    from OCP.STEPCAFControl import STEPCAFControl_Reader  # noqa: F401


def _warm_pdf():
    import pypdfium2  # noqa: F401


geometry = Workers(min(3, cores()), _warm_geometry)
pdfs = Workers(min(3, cores()), _warm_pdf)


# Everything below runs inside a worker process.

def step_job(path, out_dir):
    from core import geometry as g
    info = {}
    return g.read_step(path, out_dir, info), info


def mesh_job(path):
    from core import geometry as g
    v, t = g.tessellate(g.load_brep(path))
    return struct.pack("<II", len(v), len(t)) + v.tobytes() + t.tobytes()


def clearance_job(project, geom_dir):
    from core import geometry as g
    return g.clearances(project, geom_dir)


def pdf_job(path):
    from core import datasheet
    return datasheet.read(path)
