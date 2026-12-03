"""On-demand MP3 copies, deduplicated jobs, and a bounded private disk cache."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time

from .library import Cancelled, is_audio


PROFILE = "mp3-192k-44100-stereo-v1"
CACHE_FILE = re.compile(r"[0-9a-f]{64}\.mp3")
PART_FILE = re.compile(r"\.[0-9a-f]{64}\.[a-zA-Z0-9_-]+\.part")


class TranscodeError(Exception):
    """Safe to display in Settings or an authenticated browser."""


class TranscodeSizeError(TranscodeError):
    """The converted copy exceeded its configured size limit."""


def encode_mp3(descriptor, destination, cancel, executable, *, timeout=600, maximum=2*1024**3, minimum_free=8*1024**2):
    """Encode a 192 kbit/s copy, consuming the source descriptor on every exit."""
    destination = Path(destination)
    name = None
    process = None
    try:
        if cancel.is_set():
            raise Cancelled("Audio conversion cancelled")
        if shutil.disk_usage(destination.parent).free < max(16*1024**2, minimum_free):
            raise TranscodeError("Not enough free disk space for audio conversion. Clear the transcoded cache or free some space.")
        output, name = tempfile.mkstemp(prefix="."+destination.stem+".", suffix=".part", dir=destination.parent)
        os.close(output)
        command = [executable, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-protocol_whitelist", "file,pipe", "-threads", "1", "-i", f"/proc/self/fd/{descriptor}",
            "-map", "0:a:0", "-vn", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
            "-c:a", "libmp3lame", "-b:a", "192k", "-ar", "44100", "-ac", "2", "-threads", "1",
            "-filter_threads", "1", "-write_xing", "1", "-id3v2_version", "3", "-f", "mp3", name]
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, pass_fds=(descriptor,))
        deadline = time.monotonic()+timeout
        while process.poll() is None:
            if cancel.wait(.1):
                raise Cancelled("Audio conversion cancelled")
            if time.monotonic() > deadline:
                raise TranscodeError("Audio conversion took too long. Try a shorter track or the original audio mode.")
            if os.stat(name).st_size > maximum:
                raise TranscodeSizeError("The converted MP3 exceeds the configured file size limit.")
            if shutil.disk_usage(destination.parent).free < minimum_free:
                raise TranscodeError("Audio conversion stopped because its output exceeded the available storage limit.")
        if cancel.is_set():
            raise Cancelled("Audio conversion cancelled")
        if os.stat(name).st_size > maximum:
            raise TranscodeSizeError("The converted MP3 exceeds the configured file size limit.")
        if shutil.disk_usage(destination.parent).free < minimum_free:
            raise TranscodeError("Audio conversion stopped to preserve the configured free disk space.")
        if process.returncode or os.stat(name).st_size == 0:
            raise TranscodeError("FFmpeg could not convert this track. Check that this FFmpeg build supports its codec and the libmp3lame encoder.")
        os.replace(name, destination)
        name = None
    except OSError:
        raise TranscodeError("Audio conversion could not access FFmpeg or its cache. Check permissions and free disk space.") from None
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        os.close(descriptor)
        if name:
            Path(name).unlink(missing_ok=True)


@contextmanager
def temporary_mp3(source, directory, cancel, maximum):
    """Keep an upload copy only while its caller is sending it, including errors."""
    executable = shutil.which("ffmpeg")
    if not executable:
        raise TranscodeError("Install FFmpeg on the desktop to convert tracks to 192 kbps MP3 before uploading.")
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="upload-", dir=directory) as folder:
        path = Path(folder) / "track.mp3"
        encode_mp3(os.dup(source.fileno()), path, cancel, executable, maximum=maximum)
        with path.open("rb") as handle:
            yield handle


@dataclass
class _Job:
    cancel: threading.Event = field(default_factory=threading.Event)
    future: object = None


class TranscodeCache:
    GRACE_SECONDS = 30
    MAX_JOBS = 4
    TIMEOUT = 600
    MAX_OUTPUT = 2 * 1024**3

    def __init__(self, directory):
        self.directory = Path(directory)
        self.lock = threading.RLock()
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ubuntunes-transcode")
        self.jobs = {}
        self.pins = {}
        self.remove_when_idle = set()
        self.errors = {}
        self.mode = "auto"
        self.limit = 1024**3
        self.minimum_free = 8*1024**2
        self.days = 30
        self.ffmpeg = shutil.which("ffmpeg")
        self.closed = False
        self.maintenance_error = ""

    @property
    def available(self):
        return bool(self.ffmpeg)

    def configure(self, options):
        with self.lock:
            self.mode = options["remote_transcode_mode"]
            self.limit = options["remote_transcode_cache_mb"] * 1024**2
            self.days = options["remote_transcode_cache_days"]
            self.ffmpeg = shutil.which("ffmpeg")
            if self.mode == "original":
                self.cancel_jobs()
            try:
                self._prune()
                self.maintenance_error = ""
            except OSError:
                self.maintenance_error = "Cache cleanup could not access its folder. Check permissions."

    @staticmethod
    def _source(path):
        if not Path(path).is_absolute() or not is_audio(path):
            raise TranscodeError("The indexed music file is unavailable.")
        descriptor = None
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                raise OSError("Not a regular file")
            identity = (PROFILE, str(path), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
            key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
            return descriptor, key
        except (OSError, ValueError):
            if descriptor is not None:
                os.close(descriptor)
            raise TranscodeError("Music file is unavailable. Reconnect its drive and try again.") from None

    def _files(self):
        result = []
        try:
            for path in self.directory.iterdir():
                if CACHE_FILE.fullmatch(path.name):
                    try:
                        info = path.lstat()
                        if stat.S_ISREG(info.st_mode):
                            result.append((path, info.st_size, info.st_mtime))
                    except FileNotFoundError:
                        pass
        except FileNotFoundError:
            pass
        return result

    def _prune(self):
        now = time.time()
        files = sorted(self._files(), key=lambda item: item[2])
        total = sum(size for _, size, _ in files)
        for path, size, touched in files:
            key = path.stem
            if self.pins.get(key):
                continue
            expired = self.days > 0 and now-touched >= self.days*86400
            oversized = total > self.limit and now-touched >= self.GRACE_SECONDS
            if expired or oversized or key in self.remove_when_idle:
                path.unlink(missing_ok=True)
                total -= size
                self.remove_when_idle.discard(key)
        # A prior interrupted process may have left a temporary output.
        try:
            for path in self.directory.iterdir():
                if PART_FILE.fullmatch(path.name) and path.name.split(".")[1] not in self.jobs:
                    info = path.lstat()
                    if stat.S_ISREG(info.st_mode) and now-info.st_mtime > 3600:
                        path.unlink(missing_ok=True)
        except FileNotFoundError:
            pass

    def statistics(self):
        with self.lock:
            files = self._files()
            return {"bytes": sum(size for _, size, _ in files), "files": len(files),
                    "jobs": len(self.jobs), "active": sum(self.pins.values()), "available": self.available,
                    "error": self.maintenance_error}

    def prune(self):
        with self.lock:
            try:
                self._prune()
                self.maintenance_error = ""
            except OSError:
                self.maintenance_error = "Cache cleanup could not access its folder. Check permissions."
                raise

    def clear(self):
        """Remove our copies; active readers finish before their copy is deleted."""
        with self.lock:
            self.remove_when_idle.update(self.pins)
            self.remove_when_idle.update(self.jobs)
            removed = 0
            for path, _, _ in self._files():
                if not self.pins.get(path.stem):
                    path.unlink(missing_ok=True)
                    removed += 1
            if self.directory.exists():
                for path in self.directory.iterdir():
                    if PART_FILE.fullmatch(path.name) and path.name.split(".")[1] not in self.jobs:
                        if stat.S_ISREG(path.lstat().st_mode):
                            path.unlink(missing_ok=True)
            self.errors.clear()
            return removed

    def discard(self, key):
        """Release a transient prepared copy without disturbing other cached music."""
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
            return
        with self.lock:
            if self.pins.get(key) or key in self.jobs:
                self.remove_when_idle.add(key)
            else:
                (self.directory / (key+".mp3")).unlink(missing_ok=True)

    def _complete(self, key, job):
        with self.lock:
            if self.jobs.get(key) is job:
                self.jobs.pop(key)
            try:
                job.future.result()
                self.errors.pop(key, None)
            except Cancelled:
                pass
            except Exception as error:
                if len(self.errors) >= 100:
                    self.errors.pop(next(iter(self.errors)))
                self.errors[key] = str(error) if isinstance(error, TranscodeError) else "Audio conversion failed."
            self._prune()

    @contextmanager
    def lease(self, track, cancel=None, authorize=None):
        descriptor, key = self._source(track.path)
        pinned = False
        handle = None
        try:
            with self.lock:
                if self.closed or self.mode == "original":
                    raise TranscodeError("Audio conversion is disabled in Settings → Remote.")
                if not self.available:
                    raise TranscodeError("Install FFmpeg on the UbunTunes computer to play this format in your browser.")
                self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                path = self.directory / (key+".mp3")
                self.pins[key] = self.pins.get(key, 0)+1
                pinned = True
                self._prune()
                try:
                    # Never follow a replacement symlink in the cache.
                    output = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                    if not stat.S_ISREG(os.fstat(output).st_mode) or os.fstat(output).st_size == 0:
                        os.close(output)
                        raise FileNotFoundError()
                    handle = os.fdopen(output, "rb")
                except FileNotFoundError:
                    job = self.jobs.get(key)
                    if job is None:
                        if len(self.jobs) >= self.MAX_JOBS:
                            raise TranscodeError("Audio conversion is busy. Try playing again in a moment.")
                        job = _Job()
                        self.jobs[key] = job
                        # Only the worker closes the submitted descriptor.
                        worker_fd = os.dup(descriptor)
                        try:
                            job.future = self.executor.submit(self._encode, worker_fd, key, job.cancel, self.ffmpeg)
                        except Exception:
                            os.close(worker_fd)
                            self.jobs.pop(key, None)
                            raise
                        job.future.add_done_callback(lambda _, k=key, j=job: self._complete(k, j))
                else:
                    job = None
                if handle:
                    os.utime(path, None, follow_symlinks=False)
            if job:
                while True:
                    if cancel and cancel.is_set():
                        raise Cancelled("Audio conversion cancelled")
                    if authorize:
                        authorize()
                    try:
                        job.future.result(timeout=.1)
                        break
                    except FutureTimeout:
                        continue
                with self.lock:
                    handle = os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb")
                    os.utime(path, None, follow_symlinks=False)
            if authorize:
                authorize()
            yield handle
        finally:
            os.close(descriptor)
            if handle:
                handle.close()
            if pinned:
                with self.lock:
                    self.pins[key] -= 1
                    if not self.pins[key]:
                        self.pins.pop(key)
                        pending = self.jobs.get(key)
                        if pending:
                            pending.cancel.set()
                        if key in self.remove_when_idle:
                            (self.directory / (key+".mp3")).unlink(missing_ok=True)
                            if not pending:
                                self.remove_when_idle.discard(key)
                    self._prune()

    def _encode(self, descriptor, key, cancel, executable):
        encode_mp3(descriptor, self.directory / (key+".mp3"), cancel, executable,
                   timeout=self.TIMEOUT, maximum=self.MAX_OUTPUT, minimum_free=self.minimum_free)

    def error_for(self, track):
        descriptor, key = self._source(track.path)
        os.close(descriptor)
        with self.lock:
            if not self.available:
                return "Install FFmpeg on the UbunTunes computer to enable compatible audio."
            if self.mode == "original":
                return "Compatible audio is disabled in Settings → Remote."
            return self.errors.get(key, "Unable to play this song. Check that its drive is connected, then try Play again.")

    def contains(self, key):
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
            return False
        try:
            info = (self.directory / (key+".mp3")).lstat()
            return stat.S_ISREG(info.st_mode) and info.st_size > 0
        except FileNotFoundError:
            return False

    @contextmanager
    def lease_existing(self, key, authorize=None):
        if not self.contains(key):
            raise FileNotFoundError("No retained conversion")
        handle = None
        with self.lock:
            if self.closed or self.mode == "original":
                raise TranscodeError("Compatible audio is disabled.")
            path = self.directory / (key+".mp3")
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                os.close(descriptor)
                raise FileNotFoundError("No retained conversion")
            handle = os.fdopen(descriptor, "rb")
            self.pins[key] = self.pins.get(key, 0)+1
            os.utime(path, None, follow_symlinks=False)
        try:
            if authorize:
                authorize()
            yield handle
        finally:
            handle.close()
            with self.lock:
                self.pins[key] -= 1
                if not self.pins[key]:
                    self.pins.pop(key)
                    if key in self.remove_when_idle:
                        path.unlink(missing_ok=True)
                        self.remove_when_idle.discard(key)
                self._prune()

    def cancel_jobs(self):
        with self.lock:
            for job in self.jobs.values():
                job.cancel.set()

    def close(self):
        with self.lock:
            self.closed = True
            self.cancel_jobs()
        self.executor.shutdown(wait=False)
