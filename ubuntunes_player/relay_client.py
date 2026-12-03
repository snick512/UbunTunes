"""Desktop publisher: outbound catalog sync, upload requests and transfer budgets."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import threading
import time
import uuid

from .appearance import APPEARANCE_DEFAULTS, palette
from .config import atomic_write
from .database import Database, Query, Track
from .library import Cancelled
from .relay_protocol import RELAY_DEFAULTS, catalog_record, digest
from .relay_sync import UploadQueue, window_open
from .relay_transport import RelayError, RelayTransport
from .transcode import TranscodeError, TranscodeSizeError, temporary_mp3


class TransferBudget:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        try:
            self.data = json.loads(self.path.read_text())
            if not isinstance(self.data, dict) or not isinstance(self.data.get("source"), str):
                raise ValueError()
        except (OSError, ValueError):
            self.data = {"source": uuid.uuid4().hex, "day": "", "bytes": 0}
            self._save()
        self.next_send = 0

    def _save(self):
        atomic_write(self.path, json.dumps(self.data).encode())

    def reserve(self, size, limit_mb):
        with self.lock:
            day = datetime.now(timezone.utc).date().isoformat()
            if self.data.get("day") != day:
                self.data.update(day=day, bytes=0)
            if limit_mb and self.data["bytes"]+size > limit_mb*1024**2:
                raise RelayError("The daily relay upload budget is reached. It resets at midnight UTC.", 429)
            self.data["bytes"] += size
            self._save()
            return day

    def refund(self, size, day):
        with self.lock:
            if self.data.get("day") == day:
                self.data["bytes"] = max(0, self.data["bytes"]-size)
                self._save()

    def used(self):
        with self.lock:
            return self.data["bytes"] if self.data.get("day") == datetime.now(timezone.utc).date().isoformat() else 0

    def throttle(self, size, rate, cancel):
        if cancel.is_set():
            raise Cancelled("Relay upload cancelled")
        if not rate:
            return
        with self.lock:
            now = time.monotonic()
            target = max(now, self.next_send)
            self.next_send = target+size/(rate*1024)
        if target > now and cancel.wait(target-now):
            raise Cancelled("Relay upload cancelled")


class Publisher:
    def __init__(self, paths, options, providers, budget, transport, status, system_light=False, clock=None):
        self.paths, self.options, self.providers = paths, deepcopy(options), providers
        self.budget, self.transport = budget, transport
        self.source = budget.data["source"]
        self.outbox = UploadQueue(paths.database.parent / "relay-upload.sqlite3")
        self.server_url = options["relay_url"]
        self.clock = clock or time.time
        self.cancel = threading.Event()
        self.status = lambda message: status(message) if not self.cancel.is_set() else None
        self.wake = threading.Event()
        self.executor = ThreadPoolExecutor(max_workers=options["relay_upload_workers"], thread_name_prefix="ubuntunes-upload")
        self.lock = threading.RLock()
        self.pending = {}
        self.in_progress = {}
        self.digest = ""
        self.last_catalog = 0
        self.force_catalog = True
        self.caps = {}
        self.system_light = system_light
        self.last_error = ""

    @property
    def full_once(self):
        return self.outbox.full_requested(self.server_url)

    @full_once.setter
    def full_once(self, enabled):
        self.outbox.request_full(self.server_url, enabled)

    def queue_tracks(self, ids):
        count = self.outbox.add(self.server_url, ids)
        self.force_catalog = True
        self.wake.set()
        return count

    def _send_selected(self):
        entries = self.outbox.batch(self.server_url)
        if not entries:
            return
        with Database(self.paths.database, read_only=True) as db:
            ids = [identity for identity, _ in entries if db.track(identity) is not None]
        if ids:
            try:
                self.transport.json("/uplink/queue", {"source": self.source, "ids": ids})
            except RelayError as error:
                if error.status in (404, 409):
                    self.force_catalog = True
                raise
        self.outbox.acknowledge(self.server_url, entries)

    def _theme(self):
        colors = palette(self.options, self.system_light)
        return {**{key: self.options[key] for key in APPEARANCE_DEFAULTS}, "accent": self.options["accent"],
                "theme": "light" if colors["light"] else "dark", "show_lyrics": self.options["show_lyrics"],
                "online_lyrics": self.options["online_lyrics"],
                "remote_preload_enabled": self.options["remote_preload_enabled"], "remote_preload_tracks": self.options["remote_preload_tracks"]}

    def active_uploads(self):
        with self.lock:
            return [{"id": key[0], "kind": key[1], "revision": key[2],
                     **self.in_progress.get(key, {"phase": "preparing", "bytes": 0, "total": 0})}
                    for key, future in self.pending.items() if not future.done()]

    def _progress(self, job, phase, sent=0, total=0):
        with self.lock:
            self.in_progress[(job["id"], job["kind"], job["revision"])] = {"phase": phase, "bytes": sent, "total": total}

    def sync_catalog(self):
        with Database(self.paths.database, read_only=True) as db:
            fields = ("id", "path", "title", "artist", "album_artist", "album", "genre", "year", "track_no", "disc_no",
                      "duration_ms", "size", "mtime", "lyrics", "art_path", "mbid", "liked", "starred")
            stamps, records = {}, []
            for row in db.connection.execute("SELECT "+",".join(fields)+" FROM tracks ORDER BY id"):
                if self.cancel.is_set():
                    raise Cancelled("Catalog sync cancelled")
                records.append(catalog_record(Track(**dict(row)), stamps))
            playlists = [{**item, "tracks": db.ids(Query("playlist", playlist=item["id"]))} for item in db.playlists()]
        theme = self._theme()
        snapshot = digest((records, playlists, theme))
        hello = self.transport.json("/uplink/poll", {"source": self.source, "limit": 0, "active": self.active_uploads()})
        self.caps = hello
        if (self.options["relay_sync_liked"] or self.options["relay_sync_starred"]) and hello.get("favorite_sync") is not True:
            raise RelayError("Update the remote UbunTunes server to enable automatic Liked/Starred syncing.", 409)
        if self.options["relay_upload_mp3"] and hello.get("mp3_upload") is not True:
            raise RelayError("Update the remote UbunTunes server to receive desktop-converted MP3 uploads.", 409)
        if hello.get("catalog_digest") != snapshot:
            self.status(f"Replicating the library catalog · {len(records):,} songs…")
            self.transport.json("/uplink/catalog/begin", {"source": self.source, "snapshot": snapshot})
            batch, size = [], 0
            for record in records:
                encoded_size = len(json.dumps(record, ensure_ascii=False).encode())
                if batch and (len(batch) >= 200 or size+encoded_size > 1024**2):
                    self.transport.json("/uplink/catalog/batch", {"source": self.source, "snapshot": snapshot, "records": batch})
                    batch, size = [], 0
                batch.append(record)
                size += encoded_size
            if batch:
                self.transport.json("/uplink/catalog/batch", {"source": self.source, "snapshot": snapshot, "records": batch})
            self.transport.json("/uplink/catalog/commit", {"source": self.source, "snapshot": snapshot,
                                                          "playlists": playlists, "theme": theme})
        self.digest, self.last_catalog, self.force_catalog = snapshot, time.monotonic(), False

    def _open(self, track, kind, *, check_limit=True):
        if kind == "lyrics":
            text = self.providers.lyrics(track, self.options, self.cancel) if self.providers else track.lyrics
            raw = text.encode("utf-8")
            return io.BytesIO(raw), len(raw)
        path = track.path if kind == "audio" else track.art_path
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                raise RelayError("The requested desktop file is unavailable.")
            if kind == "audio" and ((track.size and info.st_size != track.size) or
                    (track.mtime and info.st_mtime_ns//1000 != track.mtime)):
                raise RelayError("The music file changed. Run a desktop library scan before uploading it.", 409)
            maximum = min(self.options["relay_max_upload_mb"], self.caps.get("max_upload_mb", 128))*1024**2 if kind == "audio" else 16*1024**2
            if check_limit and info.st_size > maximum:
                raise RelayError("This file exceeds the configured relay upload size limit.", 413)
            return os.fdopen(descriptor, "rb"), info.st_size
        except Exception:
            os.close(descriptor)
            raise

    @contextmanager
    def _payload(self, track, kind):
        convert = kind == "audio" and self.options["relay_upload_mp3"] and Path(track.path).suffix.lower() != ".mp3"
        handle, size = self._open(track, kind, check_limit=not convert)
        with handle:
            if not convert:
                yield handle, size, "original"
                return
            original = os.fstat(handle.fileno())
            maximum = min(self.options["relay_max_upload_mb"], self.caps.get("max_upload_mb", 128))*1024**2
            self.status("Preparing a temporary 192 kbps MP3 for remote upload…")
            with temporary_mp3(handle, self.paths.cache / "relay-upload", self.cancel, maximum) as converted:
                after = os.fstat(handle.fileno())
                if (original.st_size, original.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                    raise RelayError("The music file changed during conversion. Run a desktop library scan and retry.", 409)
                yield converted, os.fstat(converted.fileno()).st_size, "mp3-192k"

    def upload(self, job):
        charged = 0
        sent = 0
        day = None
        try:
            with Database(self.paths.database, read_only=True) as db:
                track = db.track(job["id"])
            if track is None:
                raise RelayError("This song is no longer in the desktop library.", 404)
            record = catalog_record(track)
            revision = record[{"audio": "revision", "art": "art_revision", "lyrics": "lyrics_revision"}[job["kind"]]]
            if revision != job["revision"]:
                self.force_catalog = True
                raise RelayError("The catalog changed. Synchronizing the current metadata before retrying.", 409)
            converting = job["kind"] == "audio" and self.options["relay_upload_mp3"] and Path(track.path).suffix.lower() != ".mp3"
            self._progress(job, "transcoding" if converting else "preparing")
            with self._payload(track, job["kind"]) as (handle, size, audio_format):
                day = self.budget.reserve(size, self.options["relay_daily_mb"])
                charged = size
                self._progress(job, "uploading", total=size)
                def before_chunk(length, position):
                    self.budget.throttle(length, self.options["relay_upload_kbps"], self.cancel)
                    self._progress(job, "uploading", position, size)
                rate = self.options["relay_upload_kbps"]
                chunk_size = min(65536, max(1024, rate*1024)) if rate else 65536
                class Chunked:
                    def read(self, wanted):
                        return handle.read(min(wanted, chunk_size))
                headers = {"X-UbunTunes-Revision": revision, "X-UbunTunes-Sync": "full" if job.get("bulk") else "demand"}
                if audio_format != "original":
                    headers["X-UbunTunes-Audio-Format"] = audio_format
                _, sent = self.transport.upload(f"/uplink/upload/{track.id}?kind={job['kind']}", Chunked(), size, headers, before_chunk)
                self.last_error = ""
        except Exception as error:
            sent = getattr(error, "sent", sent)
            if isinstance(error, Cancelled) or self.cancel.is_set():
                return
            message = str(error) if isinstance(error, (RelayError, TranscodeError)) else "The desktop could not read or upload this file. Reconnect its drive and check the relay connection."
            self.status(message)
            self.last_error = message
            retry = 3600 if getattr(error, "status", 0) in (413, 429) or isinstance(error, TranscodeSizeError) else 30
            try:
                self.transport.json("/uplink/result", {"id": job["id"], "kind": job["kind"], "revision": job["revision"],
                                                       "error": message, "retry": retry})
            except Exception:
                pass
        finally:
            if charged and sent < charged:
                self.budget.refund(charged-sent, day)

    def tick(self):
        if self.force_catalog or time.monotonic()-self.last_catalog >= self.options["relay_metadata_seconds"]:
            self.sync_catalog()
        self._send_selected()
        with self.lock:
            self.pending = {key: future for key, future in self.pending.items() if not future.done()}
            self.in_progress = {key: info for key, info in self.in_progress.items() if key in self.pending}
            slots = max(0, self.options["relay_upload_workers"]-len(self.pending))
        now = self.clock()
        in_window = window_open(self.options, datetime.fromtimestamp(now).astimezone())
        next_batch = self.outbox.next_batch(self.server_url)
        interval = self.options["relay_sync_interval_minutes"]*60
        all_tracks = self.options["relay_sync_all"] or self.full_once
        wanted = all_tracks or self.options["relay_sync_liked"] or self.options["relay_sync_starred"]
        ready = in_window and (not interval or now >= next_batch)
        response = self.transport.json("/uplink/poll", {"source": self.source, "limit": slots,
            "full": bool(all_tracks and ready), "liked": self.options["relay_sync_liked"] and ready,
            "starred": self.options["relay_sync_starred"] and ready, "active": self.active_uploads()})
        self.caps = response
        if response.get("catalog_digest") != self.digest:
            self.force_catalog = True
        if self.full_once and response.get("tracks") == response.get("synced", response.get("uploaded")):
            self.full_once = False
        with self.lock:
            background_started = False
            for job in response.get("jobs", []):
                key = (job["id"], job["kind"], job["revision"])
                if key not in self.pending and not self.cancel.is_set():
                    self.pending[key] = self.executor.submit(self.upload, job)
                    background_started = background_started or job.get("bulk", False)
            active = len(self.pending)
        if background_started and interval:
            self.outbox.defer(self.server_url, interval, now)
        paused = ""
        if wanted and not in_window:
            paused = f" · automatic sync waits for {self.options['relay_schedule_start']}–{self.options['relay_schedule_end']} local time"
        elif wanted and interval and now < next_batch:
            paused = f" · next automatic batch in {max(1, int((next_batch-now+59)//60))} min"
        self.status(f"Relay connected · {response.get('tracks', 0):,} catalog songs · "
                    f"{response.get('uploaded', 0):,} audio copies · {active:,} transfers"+paused+
                    ("\n"+self.last_error if self.last_error else ""))

    def run(self):
        backoff = 2
        while not self.cancel.is_set():
            try:
                self.tick()
                backoff = 2
            except Cancelled:
                break
            except Exception as error:
                if self.cancel.is_set():
                    break
                message = str(error) if isinstance(error, RelayError) else "Connection unavailable"
                self.status("Relay disconnected · "+message+" · retrying automatically")
                backoff = min(60, backoff*2)
            self.wake.wait(backoff)
            self.wake.clear()

    def close(self):
        self.cancel.set()
        self.wake.set()
        if hasattr(self.transport, "close"):
            self.transport.close()
        self.executor.shutdown(wait=False, cancel_futures=True)


class RelayClient:
    def __init__(self, paths, providers=None, transport_factory=RelayTransport):
        self.paths, self.providers, self.transport_factory = paths, providers, transport_factory
        self.publisher = self.thread = None
        self.signature = None
        self.status = "Relay is off."
        self.budget = None

    def _status(self, message):
        self.status = message

    def configure(self, options, system_light=False):
        signature = digest(({key: options[key] for key in RELAY_DEFAULTS if key.startswith("relay_")},
                            {key: options[key] for key in (*APPEARANCE_DEFAULTS, "theme", "accent", "show_lyrics", "online_lyrics", "lyrics_url", "contact", "remote_preload_enabled", "remote_preload_tracks")}, system_light))
        if signature == self.signature:
            return
        schedule_changed = bool(self.publisher and self.publisher.options["relay_url"] == options["relay_url"] and
            any(self.publisher.options[key] != options[key] for key in
                ("relay_schedule_enabled", "relay_schedule_start", "relay_schedule_end", "relay_sync_interval_minutes")))
        self.close()
        self.signature = signature
        if not options["relay_enabled"]:
            self.status = "Relay is off."
            return
        try:
            self.budget = self.budget or TransferBudget(self.paths.settings.parent / "relay-state.json")
            transport = self.transport_factory(options["relay_url"], options["relay_upload_key"])
            self.publisher = Publisher(self.paths, options, self.providers, self.budget, transport, self._status, system_light)
            if schedule_changed:
                self.publisher.outbox.defer(options["relay_url"], 0, now=0)
        except (OSError, ValueError, sqlite3.Error):
            if self.publisher:
                self.publisher.close()
                self.publisher = None
            self.signature = None
            self.status = "The relay could not open its profile state. Check the configuration folder and relay URL."
            return
        self.status = "Connecting to the relay and replicating the library…"
        self.thread = threading.Thread(target=self.publisher.run, name="ubuntunes-relay", daemon=True)
        self.thread.start()

    def sync(self, full=False):
        if self.publisher:
            self.publisher.force_catalog = True
            if full:
                self.publisher.full_once = True
            self.publisher.wake.set()

    def queue_tracks(self, ids):
        if not self.publisher:
            raise ValueError("Enable remote library sync in Settings → Remote before syncing songs.")
        return self.publisher.queue_tracks(ids)

    def pause_library(self):
        if self.publisher:
            self.publisher.full_once = False
            for key in ("relay_sync_all", "relay_sync_liked", "relay_sync_starred"):
                self.publisher.options[key] = False
            self.publisher.wake.set()

    def progress(self):
        if not self.publisher:
            return ""
        publisher = self.publisher
        used = self.budget.used()/1024**2
        limit = publisher.options["relay_daily_mb"]
        quota = f"{limit:,} MiB" if limit else "unlimited"
        queued = publisher.outbox.count(publisher.server_url)
        return f"Today: {used:,.1f} MiB / {quota} · resets at midnight UTC · {queued:,} selections waiting to be sent"

    def close(self):
        if self.publisher:
            self.publisher.close()
        if self.thread:
            self.thread.join(timeout=2)
        self.publisher = self.thread = None
        self.signature = None
