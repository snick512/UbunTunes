"""Bounded preparation leases for browser look-ahead, released after use or expiry."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import threading
import time


@dataclass
class Job:
    track: object
    format: str
    cancel: threading.Event = field(default_factory=threading.Event)
    context: object = None
    state: str = "preparing"
    error: str = ""
    retry_at: float = 0


class Preloader:
    TTL = 90
    MAX_JOBS = 10
    MAX_PLAYERS = 16

    def __init__(self, discard=None):
        self.lock = threading.RLock()
        self.jobs, self.plans = {}, {}
        self.discard = discard
        self.closed = threading.Event()
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ubuntunes-preload")
        self.thread = threading.Thread(target=self._maintain, name="ubuntunes-preload-cleanup", daemon=True)
        self.thread.start()

    @staticmethod
    def key(track, format):
        return track.id, track.path, format

    def _release(self, key):
        job = self.jobs.pop(key)
        job.cancel.set()
        if job.context:
            job.context.__exit__(None, None, None)
        if self.discard:
            self.discard(job.track.id)

    def _prune(self):
        now = time.monotonic()
        self.plans = {owner: plan for owner, plan in self.plans.items() if plan[0] > now}
        wanted = {key for _, keys in self.plans.values() for key in keys}
        for key in list(self.jobs):
            if key not in wanted:
                self._release(key)

    def replace(self, owner, entries, current, factory):
        with self.lock:
            self._prune()
            if self.closed.is_set():
                return []
            if owner not in self.plans and len(self.plans) >= self.MAX_PLAYERS:
                raise ValueError("Too many active web players are preparing music.")
            keys = [self.key(track, format) for track, format in entries]
            # Retain the prepared current song for seeking until it leaves playback.
            keys += [key for key in self.jobs if key[0] == current and key in self.plans.get(owner, (0, []))[1]]
            self.plans[owner] = time.monotonic()+self.TTL, keys
            self._prune()
            for position, (track, format) in enumerate(entries):
                key = self.key(track, format)
                if key in self.jobs and self.jobs[key].state == "error" and self.jobs[key].retry_at <= time.monotonic():
                    self._release(key)
                if key not in self.jobs and len(self.jobs) < self.MAX_JOBS:
                    job = self.jobs[key] = Job(track, format)
                    self.executor.submit(self._prepare, key, job, factory, position+2)
            return [{"id": track.id, "format": format, "state": self.jobs[key].state if key in self.jobs else "waiting"}
                    for track, format in entries for key in [self.key(track, format)]]

    def _prepare(self, key, job, factory, priority):
        context = None
        try:
            context = factory(job.track, job.format, job.cancel, priority)
            context.__enter__()
            with self.lock:
                if job.cancel.is_set() or self.closed.is_set():
                    context.__exit__(None, None, None)
                else:
                    job.context, job.state = context, "ready"
        except Exception as error:
            with self.lock:
                job.state, job.error = "error", str(error)[:500]
                job.retry_at = time.monotonic()+5

    def _maintain(self):
        while not self.closed.wait(5):
            with self.lock:
                self._prune()

    def forget(self, token=None):
        with self.lock:
            self.plans = {owner: plan for owner, plan in self.plans.items() if token is not None and owner[0] != token}
            self._prune()

    def close(self):
        self.closed.set()
        with self.lock:
            self.plans.clear()
            self._prune()
        self.executor.shutdown(wait=False, cancel_futures=True)
