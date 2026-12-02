"""Worker lifetime and stale-result protection, independent of GTK widgets."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import threading

from .library import Cancelled, scan


class Jobs:
    def __init__(self, dispatch, database, cache, scan_function=scan):
        self.dispatch = dispatch
        self.database, self.cache = database, cache
        self.scan_function = scan_function
        self.executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="ubuntunes")
        self.scanning = False
        self.closed = False
        self.scan_cancel = threading.Event()
        self.online_cancel = threading.Event()
        self.online_generation = 0

    def submit(self, work, done):
        if self.closed:
            return None
        future = self.executor.submit(work)

        def completed(job):
            if self.closed:
                return
            try:
                result, error = job.result(), None
            except Exception as exc:
                result, error = None, exc

            def deliver():
                if not self.closed:
                    done(result, error)
                return False
            self.dispatch(deliver)
        future.add_done_callback(completed)
        return future

    def start_scan(self, roots, done, progress=None):
        if self.closed or self.scanning or not roots:
            return False
        self.scanning = True
        self.scan_cancel = threading.Event()
        cancel = self.scan_cancel

        def report(count, path):
            if progress and not self.closed and not cancel.is_set():
                def deliver():
                    if not self.closed and not cancel.is_set():
                        progress(count, path)
                    return False
                self.dispatch(deliver)

        def finished(result, error):
            self.scanning = False
            done(result, error)
        self.submit(lambda: self.scan_function(self.database, self.cache, tuple(roots), cancel, report), finished)
        return True

    def online(self, provider, track, options, done):
        self.online_cancel.set()
        self.online_cancel = threading.Event()
        cancel = self.online_cancel
        self.online_generation += 1
        generation = self.online_generation
        snapshot = deepcopy(options)

        def finished(result, error):
            if generation == self.online_generation and not cancel.is_set() and not isinstance(error, Cancelled):
                done(result, error)
        self.submit(lambda: provider.lookup(track, snapshot, cancel), finished)

    def cancel_online(self):
        self.online_generation += 1
        self.online_cancel.set()

    def close(self):
        self.closed = True
        self.scan_cancel.set()
        self.cancel_online()
        self.executor.shutdown(wait=False, cancel_futures=True)
