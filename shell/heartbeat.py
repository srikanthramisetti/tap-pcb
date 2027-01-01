"""Catches window freezes. A thread in the window process asks the window's own UI thread to run a tiny Python callback
every 25 ms and times the answer. "(Not responding)" is that thread being busy, so any answer slower than the threshold is
written to ui-stalls.log with the time and length. The callback is Python on purpose: it needs the GIL, exactly like the
window's own event handlers, so it also catches heavy Python work in the same process.
"""
import logging
import threading
import time

THRESHOLD_S = 0.1
log = logging.getLogger("pcbsim.heartbeat")


class Heartbeat:
    def __init__(self, window, path, threshold=THRESHOLD_S):
        self.window, self.path, self.threshold = window, path, threshold
        self.beats, self.stalls, self.worst = 0, 0, 0.0
        self.stop = threading.Event()

    def start(self):
        threading.Thread(target=self._run, name="heartbeat", daemon=True).start()

    def _note(self, kind, seconds):
        self.stalls += 1
        self.worst = max(self.worst, seconds)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {kind} {seconds * 1000:.0f} ms\n")

    def _run(self):
        from System import Action
        while not self.stop.wait(0.025):
            try:
                t = time.perf_counter()
                self.window.native.Invoke(Action(lambda: None))
                took = time.perf_counter() - t
            except Exception as e:      # the window is closing
                log.info("heartbeat stopped: %s", str(e)[:100])
                return
            self.beats += 1
            if took > self.threshold:
                self._note("ui-thread", took)

    def summary(self):
        return dict(beats=self.beats, stalls=self.stalls, worst_ms=round(self.worst * 1000))
