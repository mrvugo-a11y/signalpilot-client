"""Serialize one MT5 connection. A waiting live order always beats the next read."""
import asyncio
import queue
import threading
import time
from contextlib import contextmanager


class TerminalGate:
    def __init__(self):
        self.condition = threading.Condition()
        self.busy = False
        self.waiting = 0

    def _enter(self, live):
        with self.condition:
            if live:
                self.waiting += 1
            try:
                while self.busy or (not live and self.waiting):
                    self.condition.wait()
                self.busy = True
            finally:
                if live:
                    self.waiting -= 1

    def __enter__(self):
        self._enter(True)
        return self

    def __exit__(self, *exc):
        with self.condition:
            self.busy = False
            self.condition.notify_all()

    @contextmanager
    def background(self):
        self._enter(False)
        try:
            yield
        finally:
            self.__exit__()

    def read(self, fn, *args, **kwargs):
        with self.background():
            return fn(*args, **kwargs)


class BackgroundReads:
    """Release MT5 between price/history calls, including retry sleeps."""
    def __init__(self, terminal, gate):
        self.terminal, self.gate = terminal, gate

    def __getattr__(self, name):
        attr = getattr(self.terminal, name)
        if not callable(attr):
            return attr
        return lambda *a, **kw: self.gate.read(attr, *a, **kw)


class PaperWorker:
    """One FIFO keeps edits and replies behind their original paper signal."""
    def __init__(self, engine, period, capacity=8192):
        self.engine = engine
        self.period = period
        self.queue = queue.Queue(capacity)
        self.closing = threading.Event()
        self.dropped = 0
        self.thread = threading.Thread(target=self.run, name="paper-tracking", daemon=True)

    def submit(self, event, edit):
        if self.closing.is_set():
            return
        try:
            self.queue.put_nowait((event, edit))
        except queue.Full:
            self.dropped += 1
            if self.dropped == 1 or self.dropped % 100 == 0:
                self.engine.log(f"Tracking backlog full. Skipped {self.dropped} paper messages.")

    def close(self):
        self.closing.set()
        self.thread.join()

    def run(self):
        eng = self.engine
        due = 0
        with asyncio.Runner() as runner:
            while not self.closing.is_set() or not self.queue.empty():
                if time.monotonic() >= due and not self.closing.is_set():
                    eng._track_update()
                    due = time.monotonic() + self.period
                try:
                    item = self.queue.get(timeout=0.1)
                except queue.Empty:
                    continue
                count = 0
                deadline = time.monotonic() + 0.25
                eng.tracker.defer_writes = True
                try:
                    while True:
                        event, edit = item
                        count += 1
                        try:
                            if eng._tracking(event.chat_id):
                                handler = eng._on_edit if edit else eng._on_new
                                runner.run(handler(event))
                        except Exception as exc:
                            eng.log(f"Tracking message failed: {exc}")
                        if count >= 128 or time.monotonic() >= deadline:
                            break
                        try:
                            item = self.queue.get_nowait()
                        except queue.Empty:
                            break
                finally:
                    try:
                        eng.tracker.flush_batch()
                    except Exception as exc:
                        eng.log(f"Could not save paper tracking: {exc}")
                    for _ in range(count):
                        self.queue.task_done()
