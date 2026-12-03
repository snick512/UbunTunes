"""A relay's replicated catalog, durable request queue and bounded uploaded media."""
from contextlib import contextmanager
from dataclasses import asdict
import json
import os
import re
from pathlib import Path
import shutil
import stat
import tempfile
import threading
import time

from .database import Track
from .library import Cancelled
from .lyrics import display_lyrics
from .relay_database import RelayDatabases
from .relay_protocol import HASH, KINDS, clean_record


class StoreError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class RelayStore:
    def __init__(self, directory, settings):
        self.directory = Path(directory).absolute()
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.databases = RelayDatabases(self.directory)
        self.database = self.databases.catalog
        self.state_database = self.databases.state
        self.staging_database = self.databases.staging
        self.settings = settings
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.pins = {}
        self.reserved = 0
        self.active_uploads = 0
        self.temporary_uploads = set()
        self.receiving = {}
        self.desktop_jobs = {}
        self._recover_files()

    @contextmanager
    def db(self):
        with self.databases.connect() as db:
            yield db

    @staticmethod
    def _meta(db, key, fallback=""):
        row = db.execute("SELECT value FROM main.relay_meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else fallback

    @staticmethod
    def _set(db, key, value):
        db.execute("INSERT OR REPLACE INTO main.relay_meta VALUES(?,?)", (key, str(value)))

    def _publisher(self, db, source):
        if not isinstance(source, str) or not 16 <= len(source) <= 128 or not source.isalnum():
            raise StoreError("Invalid desktop identity.")
        owner = self._meta(db, "publisher")
        if owner and owner != source:
            raise StoreError("This relay belongs to another desktop profile. Use its original profile or a separate relay.", 409)
        self._set(db, "publisher", source)
        self._set(db, "last_seen", time.time())

    def begin(self, source, snapshot):
        if not isinstance(snapshot, str) or not HASH.fullmatch(snapshot):
            raise StoreError("Invalid catalog snapshot.")
        with self.lock, self.db() as db, db:
            self._publisher(db, source)
            db.execute("DELETE FROM relay_import.relay_staging")
            self._set(db, "staging", snapshot)
        return {"ok": True}

    def batch(self, source, snapshot, records):
        if not isinstance(records, list) or len(records) > 200:
            raise StoreError("Catalog batches must contain at most 200 songs.", 413)
        values = [clean_record(record) for record in records]
        with self.lock, self.db() as db, db:
            self._publisher(db, source)
            if self._meta(db, "staging") != snapshot:
                raise StoreError("The catalog snapshot expired. Start it again.", 409)
            db.executemany("INSERT OR REPLACE INTO relay_import.relay_staging VALUES(?,?)",
                [(record["id"], json.dumps(record, ensure_ascii=False)) for record in values])
            count, size = db.execute("SELECT COUNT(*),COALESCE(SUM(length(CAST(data AS BLOB))),0) FROM relay_import.relay_staging").fetchone()
            if count > self.settings["max_tracks"] or size > self.settings["catalog_mb"]*1024**2:
                raise StoreError("The replicated catalog exceeds this relay's configured catalog limit.", 413)
        return {"ok": True}

    def _paths(self, record):
        audio = self.directory / "media" / str(record["id"]) / (record["revision"]+"."+record.get("stored_extension", record["extension"]))
        art = self.directory / "art" / str(record["id"]) / (record["art_revision"]+".img") if record["art_revision"] else None
        return audio, art

    def commit(self, source, snapshot, playlists, theme):
        if not isinstance(playlists, list) or len(playlists) > 10000 or not isinstance(theme, dict):
            raise StoreError("Invalid catalog collections.")
        with self.changed, self.db() as db, db:
            self._publisher(db, source)
            if self._meta(db, "staging") != snapshot:
                raise StoreError("The catalog snapshot expired. Start it again.", 409)
            for row in db.execute("SELECT data FROM relay_import.relay_staging ORDER BY id"):
                record = json.loads(row[0])
                old = db.execute("SELECT c.data,c.lyrics_ready,c.encoded_key,t.lyrics FROM relay_catalog c JOIN tracks t ON t.id=c.id WHERE c.id=?",
                                 (record["id"],)).fetchone()
                previous = json.loads(old[0]) if old else {}
                same_audio = previous.get("revision") == record["revision"]
                if same_audio:
                    for key in ("stored_extension", "stored_size"):
                        if key in previous:
                            record[key] = previous[key]
                audio, art = self._paths(record)
                same_lyrics = previous.get("lyrics_revision") == record["lyrics_revision"]
                track = Track(id=record["id"], path=str(audio), title=record["title"], artist=record["artist"],
                    album_artist=record["album_artist"], album=record["album"], genre=record["genre"],
                    year=record["year"], track_no=record["track_no"], disc_no=record["disc_no"],
                    duration_ms=record["duration_ms"], size=record.get("stored_size", record["size"]), mtime=record["mtime"],
                    liked=int(bool(record["liked"])), starred=int(bool(record["starred"])),
                    mbid="relay:"+record["album_id"], filetype=audio.suffix[1:],
                    art_path=str(art) if art else "", lyrics=old[3] if old and same_lyrics else "",
                    available=int(self._regular(audio)))
                fields = asdict(track)
                # Keep remote listening counters while applying the desktop catalog.
                updates = [name for name in fields if name not in ("id", "play_count", "last_played", "added")]
                db.execute(f"INSERT INTO tracks({','.join(fields)}) VALUES({','.join('?' for _ in fields)}) "
                    f"ON CONFLICT(id) DO UPDATE SET {','.join(name+'=excluded.'+name for name in updates)}", tuple(fields.values()))
                encoded = old[2] if old and same_audio else ""
                db.execute("INSERT OR REPLACE INTO relay_catalog VALUES(?,?,?,?,?)", (record["id"], json.dumps(record),
                    int(self._regular(audio)), int(bool(old and same_lyrics and old[1])), encoded))
                if previous and previous.get("revision") != record["revision"]:
                    db.execute("DELETE FROM relay_state.relay_requests WHERE track_id=?", (record["id"],))
                    db.execute("DELETE FROM relay_state.relay_uploaded WHERE track_id=?", (record["id"],))
                elif previous and any(record[key] and not previous.get(key) for key in ("liked", "starred")):
                    # A newly selected favorite can be sent again after eviction.
                    db.execute("DELETE FROM relay_state.relay_uploaded WHERE track_id=?", (record["id"],))
            db.execute("DELETE FROM tracks WHERE id NOT IN (SELECT id FROM relay_import.relay_staging)")
            for table in ("relay_requests", "relay_uploaded"):
                db.execute(f"DELETE FROM relay_state.{table} WHERE track_id NOT IN (SELECT id FROM tracks)")
            db.execute("DELETE FROM playlists")
            for playlist in playlists:
                if (not isinstance(playlist, dict) or type(playlist.get("id")) is not int or playlist["id"] < 1
                        or not isinstance(playlist.get("name"), str) or not 1 <= len(playlist["name"]) <= 1000
                        or not isinstance(playlist.get("tracks"), list) or len(playlist["tracks"]) > self.settings["max_tracks"]):
                    raise StoreError("Invalid playlist.")
                db.execute("INSERT INTO playlists VALUES(?,?)", (playlist["id"], playlist["name"]))
                if any(type(track_id) is not int for track_id in playlist["tracks"]):
                    raise StoreError("Invalid playlist song.")
                ids = list(dict.fromkeys(playlist["tracks"]))
                for position, track_id in enumerate(ids):
                    if type(track_id) is not int:
                        raise StoreError("Invalid playlist song.")
                    db.execute("INSERT OR IGNORE INTO playlist_tracks SELECT ?,id,? FROM tracks WHERE id=?",
                               (playlist["id"], position, track_id))
            self._set(db, "catalog_digest", snapshot)
            self._set(db, "theme", json.dumps(theme))
            self._set(db, "staging", "")
            db.execute("DELETE FROM relay_import.relay_staging")
            self.changed.notify_all()
        self.prune()
        return {"ok": True}

    @staticmethod
    def _regular(path):
        try:
            return stat.S_ISREG(path.lstat().st_mode)
        except FileNotFoundError:
            return False

    def _record(self, db, track_id):
        row = db.execute("SELECT data,lyrics_ready,encoded_key FROM relay_catalog WHERE id=?", (track_id,)).fetchone()
        if row is None:
            raise StoreError("This song is no longer in the replicated library.", 404)
        return json.loads(row[0]), bool(row[1]), row[2]

    def _enqueue(self, db, track_id, kind, priority=0):
        record, lyrics_ready, _ = self._record(db, track_id)
        audio, art = self._paths(record)
        revision = record[{"audio": "revision", "art": "art_revision", "lyrics": "lyrics_revision"}[kind]]
        if (kind == "audio" and self._regular(audio)) or (kind == "art" and (art is None or self._regular(art))) or (kind == "lyrics" and lyrics_ready):
            return True
        old = db.execute("SELECT * FROM relay_state.relay_requests WHERE track_id=? AND kind=?", (track_id, kind)).fetchone()
        if old and old["revision"] == revision and (old["status"] in ("queued", "uploading") or old["retry_at"] > time.time()):
            rank = lambda value: 99 if value == 1 else value
            chosen = min((priority, old["priority"]), key=rank)
            db.execute("UPDATE relay_state.relay_requests SET priority=? WHERE track_id=? AND kind=?", (chosen, track_id, kind))
            return False
        db.execute("INSERT OR REPLACE INTO relay_state.relay_requests VALUES(?,?,?,'queued',?,0,0,'')", (track_id, kind, revision, priority))
        return False

    def request(self, track_id, kind="audio"):
        if kind not in KINDS:
            raise StoreError("Unknown upload kind.")
        with self.changed, self.db() as db, db:
            ready = self._enqueue(db, track_id, kind)
            self.changed.notify_all()
            return ready

    def queue_tracks(self, source, ids):
        if (not isinstance(ids, list) or len(ids) > 200
                or any(type(identity) is not int or not 1 <= identity <= 2**53-1 for identity in ids)):
            raise StoreError("Queue at most 200 indexed songs per request.")
        with self.changed, self.db() as db, db:
            self._publisher(db, source)
            for identity in dict.fromkeys(ids):
                record, _, _ = self._record(db, identity)
                # A manual sync includes local artwork and lyrics for later offline use.
                kinds = ["audio"] + (["art"] if record["art_revision"] else []) + (["lyrics"] if record["has_lyrics"] else [])
                for kind in kinds:
                    self._enqueue(db, identity, kind)
                    db.execute("UPDATE relay_state.relay_requests SET status='queued',retry_at=0,error='' "
                               "WHERE track_id=? AND kind=? AND status='error'", (identity, kind))
            self.changed.notify_all()
        return {"ok": True, "queued": len(set(ids))}

    def heartbeat(self, source, full=False, limit=1, *, liked=False, starred=False, active=None):
        running = None
        if active is not None:
            if not isinstance(active, list) or len(active) > 3:
                raise StoreError("Report at most three active desktop uploads.")
            running = {}
            for job in active:
                if (not isinstance(job, dict) or type(job.get("id")) is not int or job["id"] < 1
                        or job.get("kind") not in KINDS or not isinstance(job.get("revision"), str)
                        or not HASH.fullmatch(job["revision"]) or job.get("phase") not in ("preparing", "transcoding", "uploading")
                        or any(type(job.get(key, 0)) is not int or not 0 <= job.get(key, 0) <= 2**63-1 for key in ("bytes", "total"))
                        or job.get("bytes", 0) > job.get("total", 0)):
                    raise StoreError("Invalid active desktop upload.")
                key = job["id"], job["kind"], job["revision"]
                if key in running:
                    raise StoreError("Duplicate active desktop upload.")
                running[key] = {name: job.get(name, 0) for name in ("phase", "bytes", "total")}
        with self.changed, self.db() as db, db:
            self._publisher(db, source)
            now = time.time()
            self._set(db, "last_poll", now)
            if running is not None:
                self.desktop_jobs = running
                for row in db.execute("SELECT track_id,kind,revision FROM relay_state.relay_requests WHERE status='uploading'"):
                    # A claim is not a transfer. Recover lost poll responses and
                    # desktop restarts, while retaining real uploads/conversions.
                    retained = tuple(row) in running or tuple(row) in self.receiving
                    db.execute("UPDATE relay_state.relay_requests SET status=?,lease_until=? "
                               "WHERE track_id=? AND kind=? AND revision=?",
                               ("uploading" if retained else "queued", now+300 if retained else 0, *row))
            occupied = db.execute("SELECT COUNT(*) FROM relay_state.relay_requests WHERE status='uploading' AND lease_until>?", (now,)).fetchone()[0]
            limit = min(max(int(limit), 0), max(0, self.settings["upload_slots"]-occupied))
            eligible = "(? OR (? AND t.liked<>0) OR (? AND t.starred<>0))"
            filters = (bool(full), bool(liked), bool(starred))
            if (full or liked or starred) and limit:
                # A batch of oversized/deferred songs must not starve later songs.
                for row in db.execute("SELECT c.id FROM relay_catalog c JOIN tracks t ON t.id=c.id LEFT JOIN relay_state.relay_requests r "
                                      "ON r.track_id=c.id AND r.kind='audio' WHERE c.audio_cached=0 "
                                      "AND NOT EXISTS (SELECT 1 FROM relay_state.relay_uploaded u "
                                      "WHERE u.track_id=c.id AND u.revision=json_extract(c.data,'$.revision')) "
                                      "AND "+eligible+" AND (r.track_id IS NULL OR r.retry_at<=?) ORDER BY c.id LIMIT 100",
                                      (*filters, time.time())).fetchall():
                    self._enqueue(db, row[0], "audio", 1)
            rows = db.execute("SELECT r.* FROM relay_state.relay_requests r JOIN tracks t ON t.id=r.track_id "
                              "WHERE (r.status IN ('queued','error') OR (r.status='uploading' AND r.lease_until<?)) "
                              "AND r.retry_at<=? AND (r.priority<>1 OR "+eligible+") "
                              "ORDER BY CASE r.priority WHEN 1 THEN 99 ELSE r.priority END,r.track_id,r.kind LIMIT ?",
                              (now, now, *filters, limit)).fetchall()
            jobs = []
            for row in rows:
                db.execute("UPDATE relay_state.relay_requests SET status='uploading',lease_until=? WHERE track_id=? AND kind=?",
                           (now+300, row["track_id"], row["kind"]))
                jobs.append({"id": row["track_id"], "kind": row["kind"], "revision": row["revision"], "bulk": row["priority"] == 1})
            stats = db.execute("SELECT COUNT(*),COALESCE(SUM(audio_cached),0) FROM relay_catalog").fetchone()
            synced = db.execute("SELECT COUNT(*) FROM relay_catalog c JOIN relay_state.relay_uploaded u "
                                "ON u.track_id=c.id AND u.revision=json_extract(c.data,'$.revision')").fetchone()[0]
            self.changed.notify_all()
            return {"jobs": jobs, "catalog_digest": self._meta(db, "catalog_digest"), "tracks": stats[0], "uploaded": stats[1], "synced": synced,
                    "max_upload_mb": min(self.settings["max_upload_mb"], self.settings["storage_mb"]),
                    "upload_slots": self.settings["upload_slots"], "favorite_sync": True, "mp3_upload": True}

    def report(self, track_id, kind, revision, message, retry=60):
        if (type(track_id) is not int or track_id < 1 or kind not in KINDS
                or not isinstance(revision, str) or not HASH.fullmatch(revision) or type(retry) is not int):
            raise StoreError("Invalid upload result.")
        with self.changed, self.db() as db, db:
            db.execute("UPDATE relay_state.relay_requests SET status='error',error=?,retry_at=?,lease_until=0 "
                       "WHERE track_id=? AND kind=? AND revision=?", (str(message)[:500], time.time()+min(max(int(retry), 5), 86400),
                                                                  track_id, kind, revision))
            self.changed.notify_all()

    def status(self, track_id):
        with self.lock, self.db() as db:
            record, _, key = self._record(db, track_id)
            ready = self._regular(self._paths(record)[0])
            now = time.time()
            online = now-float(self._meta(db, "last_poll", "0")) < 30
            request = db.execute("SELECT status,error,retry_at FROM relay_state.relay_requests WHERE track_id=? AND kind='audio'", (track_id,)).fetchone()
            identity = track_id, "audio", record["revision"]
            online = online or identity in self.receiving
            progress = self.receiving.get(identity) or self.desktop_jobs.get(identity, {})
            sent, total = progress.get("bytes", 0), progress.get("total", 0)
            retry = 0
            if ready:
                state, message = "ready", ""
            elif request and request[0] == "error":
                state, message = "error", request[1]
                retry = max(0, int(request[2]-now+.999))
            elif identity in self.receiving or (online and progress.get("phase") == "uploading"):
                state, message = "uploading", "Uploading this song from your desktop…"
                if total:
                    message += f" {min(100, int(sent*100/total))}%"
            elif not online:
                state, message = "offline", "The desktop uploader is offline. Open UbunTunes and check Remote library sync."
            elif progress.get("phase") == "transcoding":
                state, message = "transcoding", "Converting this song to 192 kbps MP3 on your desktop…"
            elif progress.get("phase") == "preparing":
                state, message = "preparing", "The desktop is reading this song for upload…"
            elif request and request[0] == "uploading":
                state, message = "assigned", "Waiting for the desktop uploader to start this song…"
            elif request:
                state, message = "queued", "This song is queued for the desktop uploader…"
            else:
                state, message = "waiting", "Choose Play to request this song from your desktop."
            return {"state": state, "error": message, "retry_after": retry, "encoded_key": key,
                    "bytes": sent, "total": total, "desktop_online": online, "retryable": not ready}

    @contextmanager
    def lease(self, track_id, kind, cancel, authorize, priority=0):
        deadline = time.monotonic()+self.settings["wait_seconds"]
        path = None
        while True:
            authorize()
            if cancel.is_set():
                raise Cancelled("Relay request cancelled")
            with self.changed, self.db() as db, db:
                ready = self._enqueue(db, track_id, kind, priority)
                record, _, _ = self._record(db, track_id)
                path = self._paths(record)[0 if kind == "audio" else 1]
                if ready:
                    if path is None or not self._regular(path):
                        raise StoreError("Artwork is unavailable.", 404)
                    self.pins[str(path)] = self.pins.get(str(path), 0)+1
                    os.utime(path, None, follow_symlinks=False)
                    db.execute("UPDATE relay_state.relay_files SET touched=? WHERE path=?", (time.time(), str(path)))
                    break
                row = db.execute("SELECT status,error FROM relay_state.relay_requests WHERE track_id=? AND kind=?", (track_id, kind)).fetchone()
                if row and row[0] == "error":
                    raise StoreError(row[1] or "The desktop could not upload this song.", 503)
                if time.time()-float(self._meta(db, "last_seen", "0")) > 30:
                    raise StoreError("Waiting for your desktop. Keep UbunTunes open to send this song.", 503)
                if time.monotonic() > deadline:
                    raise StoreError("Waiting for your desktop to upload this song. Playback will retry automatically.", 503)
            with self.changed:
                self.changed.wait(.5)
        try:
            yield path
        finally:
            with self.lock:
                self.pins[str(path)] -= 1
                if not self.pins[str(path)]:
                    self.pins.pop(str(path))
            # A recently lowered limit can now reclaim the released song.
            with self.lock, self.db() as db, db:
                self._evict(db)

    def discard_preload(self, track_id):
        with self.changed, self.db() as db, db:
            db.execute("DELETE FROM relay_state.relay_requests WHERE track_id=? AND priority>=2 AND status='queued'", (track_id,))
            self.changed.notify_all()

    def theme(self):
        with self.db() as db:
            return json.loads(self._meta(db, "theme", "{}"))

    def encoded(self, track_id, key=None, revision=None):
        with self.lock, self.db() as db, db:
            record, _, existing = self._record(db, track_id)
            if key is not None and (revision is None or revision == record["revision"]):
                db.execute("UPDATE relay_catalog SET encoded_key=? WHERE id=?", (key, track_id))
                return key
            return existing

    def _entries(self, folder):
        """Stream managed directories without glob's per-directory entry lists."""
        def regular(directory):
            try:
                entries = os.scandir(directory)
            except FileNotFoundError:
                return
            with entries:
                for entry in entries:
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    if stat.S_ISREG(info.st_mode):
                        yield Path(entry.path), info
        base = self.directory / folder
        if folder == "incoming":
            yield from regular(base)
            return
        try:
            directories = os.scandir(base)
        except FileNotFoundError:
            return
        with directories:
            for entry in directories:
                if entry.name.isdigit() and entry.is_dir(follow_symlinks=False):
                    yield from regular(entry.path)

    def _files(self):
        for folder in ("media", "art"):
            for path, info in self._entries(folder):
                if HASH.fullmatch(path.stem):
                    yield path, info.st_size, info.st_mtime

    def _index_file(self, db, path, kind, size, timestamp=None):
        stamp = time.time() if timestamp is None else timestamp
        db.execute("INSERT INTO relay_state.relay_files VALUES(?,?,?,?,?,?) "
                   "ON CONFLICT(path) DO UPDATE SET size=excluded.size,uploaded_at=excluded.uploaded_at,touched=excluded.touched",
                   (str(path), int(path.parent.name), kind, size, stamp, stamp))

    def _recover_files(self):
        """Reconcile crash leftovers with bounded cursors, never a catalog-sized list."""
        with self.lock, self.db() as db, db:
            for table in ("relay_requests", "relay_uploaded"):
                db.execute(f"DELETE FROM relay_state.{table} WHERE track_id NOT IN (SELECT id FROM tracks)")
            for row in db.execute("SELECT path FROM relay_state.relay_files"):
                if not self._regular(Path(row[0])):
                    db.execute("DELETE FROM relay_state.relay_files WHERE path=?", (row[0],))
            for path, size, touched in self._files():
                row = db.execute("SELECT data FROM relay_catalog WHERE id=?", (int(path.parent.name),)).fetchone()
                known = row and path in self._paths(json.loads(row[0]))
                if not known and not self.pins.get(str(path)):
                    path.unlink(missing_ok=True)
                    db.execute("DELETE FROM relay_state.relay_files WHERE path=?", (str(path),))
                    continue
                indexed = db.execute("SELECT 1 FROM relay_state.relay_files WHERE path=?", (str(path),)).fetchone()
                if not indexed:
                    self._index_file(db, path, "audio" if path.parent.parent.name == "media" else "art", size, touched)
                else:
                    db.execute("UPDATE relay_state.relay_files SET size=?,touched=? WHERE path=?", (size, touched, str(path)))
                if known and path.parent.parent.name == "media":
                    revision = json.loads(row[0])["revision"]
                    db.execute("INSERT OR IGNORE INTO relay_state.relay_uploaded VALUES(?,?)", (int(path.parent.name), revision))

    def _evict(self, db, required=0, bulk=False, clear=False, exclude=None):
        total = db.execute("SELECT COALESCE(SUM(size),0) FROM relay_state.relay_files").fetchone()[0]
        limit = self.settings["storage_mb"]*1024**2
        reserve = self.settings.get("disk_reserve_mb", 256)*1024**2
        free = shutil.disk_usage(self.directory).free
        if required and self.reserved+required > limit:
            raise StoreError("This upload cannot fit within the relay storage limit.", 507)
        cycle = not bulk or self.settings.get("storage_policy", "cycle") == "cycle"
        days = self.settings["source_expiry_days"]
        now, cursor = time.time(), (-1.0, "")
        reclaim = max(0, total+self.reserved+required-limit, self.reserved+required+reserve-free)
        freed = 0
        db.execute("CREATE TEMP TABLE IF NOT EXISTS eviction_plan(track_id INTEGER PRIMARY KEY,size INTEGER NOT NULL)")
        db.execute("DELETE FROM temp.eviction_plan")
        # Keyset batches use the on-disk oldest-file index, even for a very large library.
        while True:
            rows = db.execute("SELECT f.path,f.track_id,f.uploaded_at FROM relay_state.relay_files f "
                              "WHERE (f.uploaded_at,f.path)>(?,?) AND (f.kind='audio' OR NOT EXISTS "
                              "(SELECT 1 FROM relay_state.relay_files a WHERE a.track_id=f.track_id AND a.kind='audio')) "
                              "ORDER BY f.uploaded_at,f.path LIMIT 128", cursor).fetchall()
            if not rows:
                break
            for row in rows:
                cursor = row[2], row[0]
                if db.execute("SELECT 1 FROM temp.eviction_plan WHERE track_id=?", (row[1],)).fetchone():
                    continue
                group = db.execute("SELECT COALESCE(SUM(size),0),MAX(touched) FROM relay_state.relay_files WHERE track_id=?", (row[1],)).fetchone()
                if not group[0] or row[1] == exclude:
                    continue
                needed = freed < reclaim
                expired = days > 0 and now-group[1] > days*86400
                if not (clear or expired or (needed and cycle)):
                    if not needed and not days and not clear:
                        break
                    continue
                if any(self.pins.get(item[0]) for item in db.execute("SELECT path FROM relay_state.relay_files WHERE track_id=?", (row[1],))):
                    continue
                db.execute("INSERT INTO temp.eviction_plan VALUES(?,?)", (row[1], group[0]))
                freed += group[0]
            if freed >= reclaim and not days and not clear:
                break
        if required and freed < reclaim:
            raise StoreError("Relay storage is occupied or its free-disk reserve is reached. Idle songs will be replaced when space is available.", 507)
        for row in db.execute("SELECT track_id FROM temp.eviction_plan"):
            for item in db.execute("SELECT path FROM relay_state.relay_files WHERE track_id=?", (row[0],)):
                Path(item[0]).unlink(missing_ok=True)
            db.execute("DELETE FROM relay_state.relay_files WHERE track_id=?", (row[0],))
            db.execute("UPDATE relay_catalog SET audio_cached=0 WHERE id=?", (row[0],))
            db.execute("UPDATE tracks SET available=0 WHERE id=?", (row[0],))
            if clear:
                db.execute("DELETE FROM relay_state.relay_uploaded WHERE track_id=?", (row[0],))
            self._set(db, "evicted_tracks", int(self._meta(db, "evicted_tracks", "0"))+1)

    def prune(self, clear=False):
        self._recover_files()
        with self.lock, self.db() as db, db:
            self._evict(db, clear=clear)
            if clear:
                db.execute("DELETE FROM relay_state.relay_uploaded WHERE track_id NOT IN "
                           "(SELECT track_id FROM relay_state.relay_files WHERE kind='audio')")
            for row in db.execute("SELECT id,data FROM relay_catalog"):
                record = json.loads(row[1])
                cached = int(self._regular(self._paths(record)[0]))
                db.execute("UPDATE relay_catalog SET audio_cached=? WHERE id=? AND audio_cached<>?", (cached, row[0], cached))
                db.execute("UPDATE tracks SET available=? WHERE id=? AND available<>?", (cached, row[0], cached))
            for folder in ("media", "art", "incoming"):
                for path, _ in self._entries(folder):
                    if re.fullmatch(r"\.upload-[a-z0-9_]{8}", path.name) and str(path) not in self.temporary_uploads:
                        path.unlink(missing_ok=True)

    def receive(self, track_id, kind, revision, stream, length, bulk=False, cancel=None, audio_format="original"):
        if kind not in KINDS or not HASH.fullmatch(revision):
            raise StoreError("Invalid upload target.")
        if audio_format not in ("original", "mp3-192k") or (audio_format != "original" and kind != "audio"):
            raise StoreError("Unsupported upload audio format.")
        converted = audio_format == "mp3-192k"
        maximum = {"audio": self.settings["max_upload_mb"]*1024**2, "art": 16*1024**2, "lyrics": 1024**2}[kind]
        if not 0 <= length <= maximum or (kind != "lyrics" and length == 0):
            raise StoreError("This upload exceeds the relay's per-file limit.", 413)
        temporary = None
        reserved = False
        received = False
        temporary_name = None
        try:
            with self.lock, self.db() as db, db:
                if self.active_uploads >= self.settings["upload_slots"]:
                    raise StoreError("The relay upload slots are busy. Retry shortly.", 429)
                record, _, _ = self._record(db, track_id)
                expected = record[{"audio": "revision", "art": "art_revision", "lyrics": "lyrics_revision"}[kind]]
                if revision != expected:
                    raise StoreError("The song changed. Refresh the replicated catalog before uploading.", 409)
                if kind == "audio" and not converted and record["size"] and length != record["size"]:
                    raise StoreError("The source file changed. Rescan the desktop library before uploading it.", 409)
                self._evict(db, required=length, bulk=bulk, exclude=track_id)
                self.reserved += length
                self.active_uploads += 1
                reserved = True
                target_record = {**record, "stored_extension": "mp3" if converted else record["extension"]}
                target = self._paths(target_record)[0 if kind == "audio" else 1] if kind != "lyrics" else None
                parent = target.parent if target else self.directory / "incoming"
                if parent is None:
                    raise StoreError("This song has no artwork.", 404)
                parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                descriptor, temporary = tempfile.mkstemp(prefix=".upload-", dir=parent)
                temporary_name = temporary
                self.temporary_uploads.add(temporary)
                self.receiving[(track_id, kind, revision)] = {"bytes": 0, "total": length}
            remaining, touched = length, 0
            with os.fdopen(descriptor, "wb") as output:
                while remaining:
                    if cancel and cancel.is_set():
                        raise Cancelled("Upload cancelled")
                    block = stream.read(min(64*1024, remaining))
                    if not block:
                        raise StoreError("The upload was interrupted. The desktop will retry it.", 400)
                    output.write(block)
                    remaining -= len(block)
                    with self.lock:
                        self.receiving[(track_id, kind, revision)]["bytes"] = length-remaining
                    if time.monotonic()-touched > 5:
                        with self.db() as db, db:
                            self._set(db, "last_seen", time.time())
                            db.execute("UPDATE relay_state.relay_requests SET lease_until=? WHERE track_id=? AND kind=?",
                                       (time.time()+300, track_id, kind))
                        touched = time.monotonic()
                output.flush()
                os.fsync(output.fileno())
            with self.changed, self.db() as db, db:
                current, _, _ = self._record(db, track_id)
                if current[{"audio": "revision", "art": "art_revision", "lyrics": "lyrics_revision"}[kind]] != revision:
                    raise StoreError("The catalog changed during this upload. Retry the current song.", 409)
                if kind == "lyrics":
                    text = display_lyrics(Path(temporary).read_text(encoding="utf-8"))
                    total = db.execute("SELECT COALESCE(SUM(length(CAST(lyrics AS BLOB))),0) FROM tracks WHERE id<>?", (track_id,)).fetchone()[0]
                    if total+len(text.encode()) > self.settings["catalog_mb"]*1024**2:
                        raise StoreError("The relay lyrics cache reached its catalog storage limit.", 413)
                    db.execute("UPDATE tracks SET lyrics=? WHERE id=?", (text, track_id))
                    db.execute("UPDATE relay_catalog SET lyrics_ready=1 WHERE id=?", (track_id,))
                else:
                    if converted:
                        with open(temporary, "rb") as audio:
                            magic = audio.read(3)
                        if not (magic == b"ID3" or (len(magic) >= 2 and magic[0] == 0xff and magic[1] & 0xe0 == 0xe0)):
                            raise StoreError("The converted upload is not an MP3 file.")
                    if kind == "art":
                        with open(temporary, "rb") as image:
                            magic = image.read(12)
                        if not (magic.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a"))
                                or (magic[:4] == b"RIFF" and magic[8:12] == b"WEBP")):
                            raise StoreError("Unsupported artwork image.")
                    os.replace(temporary, target)
                    temporary = None
                    self._index_file(db, target, kind, length)
                    if kind == "audio":
                        previous_audio = self._paths(current)[0]
                        current.update(stored_extension=target.suffix[1:], stored_size=length)
                        db.execute("UPDATE relay_catalog SET audio_cached=1,data=?,encoded_key='' WHERE id=?", (json.dumps(current), track_id))
                        db.execute("UPDATE tracks SET available=1,path=?,filetype=?,size=? WHERE id=?",
                                   (str(target), target.suffix[1:], length, track_id))
                        db.execute("INSERT OR REPLACE INTO relay_state.relay_uploaded VALUES(?,?)", (track_id, revision))
                        if previous_audio != target and not self.pins.get(str(previous_audio)):
                            previous_audio.unlink(missing_ok=True)
                            db.execute("DELETE FROM relay_state.relay_files WHERE path=?", (str(previous_audio),))
                db.execute("DELETE FROM relay_state.relay_requests WHERE track_id=? AND kind=? AND revision=?", (track_id, kind, revision))
                self.changed.notify_all()
                received = True
            return {"ok": True}
        finally:
            if temporary:
                Path(temporary).unlink(missing_ok=True)
            if reserved:
                with self.changed, self.db() as db, db:
                    self.reserved -= length
                    self.active_uploads -= 1
                    self.temporary_uploads.discard(temporary_name)
                    self.receiving.pop((track_id, kind, revision), None)
                    if not received:
                        db.execute("UPDATE relay_state.relay_requests SET status='queued',lease_until=0 WHERE track_id=? AND kind=? "
                                   "AND revision=? AND status='uploading'", (track_id, kind, revision))
                    self.changed.notify_all()

    def statistics(self):
        with self.lock, self.db() as db:
            files = db.execute("SELECT COALESCE(SUM(size),0),COUNT(*) FROM relay_state.relay_files").fetchone()
            return {"tracks": db.execute("SELECT COUNT(*) FROM relay_catalog").fetchone()[0],
                    "uploaded": db.execute("SELECT COUNT(*) FROM relay_catalog WHERE audio_cached=1").fetchone()[0],
                    "bytes": files[0], "files": files[1], "reserved_bytes": self.reserved,
                    "limit_bytes": self.settings["storage_mb"]*1024**2,
                    "evicted_tracks": int(self._meta(db, "evicted_tracks", "0")),
                    "free_bytes": shutil.disk_usage(self.directory).free,
                    "disk_reserve_bytes": self.settings.get("disk_reserve_mb", 256)*1024**2,
                    "pending": db.execute("SELECT COUNT(*) FROM relay_state.relay_requests WHERE status IN ('queued','uploading')").fetchone()[0],
                    "last_seen": float(self._meta(db, "last_seen", "0")),
                    "usage": {row[0]: row[1] for row in db.execute("SELECT key,value FROM relay_state.usage")}}
