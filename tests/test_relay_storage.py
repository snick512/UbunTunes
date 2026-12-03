"""Rolling storage admission, bounded catalog maintenance and legacy migration."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, ExitStack
from dataclasses import replace
import io
import json
from pathlib import Path
import sqlite3
import stat
import threading
import tracemalloc
from types import SimpleNamespace
from unittest.mock import patch

from ubuntunes_player.database import Database
from ubuntunes_player.relay import server_settings
from ubuntunes_player.relay_database import RelayDatabases
from ubuntunes_player.relay_protocol import catalog_record
from ubuntunes_player.relay_store import RelayStore, StoreError
from ubuntunes_player.transcode import TranscodeError
from test_relay import RelayCase


class RollingStorageTests(RelayCase):
    def songs(self, count=8):
        songs = [self.track("rolling"+str(index)) for index in range(count)]
        self.publisher.sync_catalog()
        self.config["storage_mb"] = 1  # Small fixtures exercise the production byte accounting.
        return songs

    def upload(self, song, *, stamp=None, bulk=True):
        record = catalog_record(song)
        with ExitStack() as stack:
            if stamp is not None:
                stack.enter_context(patch("ubuntunes_player.relay_store.time.time", return_value=stamp))
            return self.store.receive(song.id, "audio", record["revision"], io.BytesIO(Path(song.path).read_bytes()), song.size, bulk=bulk)

    def resident(self):
        with self.store.db() as db:
            return {row[0] for row in db.execute("SELECT id FROM relay_catalog WHERE audio_cached=1")}

    def test_background_uploads_replace_the_oldest_upload_even_after_it_was_played(self):
        songs = self.songs()
        for index, song in enumerate(songs[:5]):
            self.upload(song, stamp=100+index)
        with self.store.lease(songs[0].id, "audio", threading.Event(), lambda: None):
            pass
        self.upload(songs[5], stamp=200)
        self.assertEqual(self.resident(), {song.id for song in songs[1:6]})
        stats = self.store.statistics()
        self.assertEqual((stats["tracks"], stats["uploaded"], stats["evicted_tracks"]), (8, 5, 1))
        self.assertLessEqual(stats["bytes"], stats["limit_bytes"])
        with Database(self.store.database, read_only=True) as db:
            self.assertIsNotNone(db.track(songs[0].id), "Eviction must keep the searchable catalog entry")
            self.assertFalse(db.track(songs[0].id).available)
        self.assertTrue(Path(songs[0].path).is_file(), "Eviction must preserve the desktop original")

    def test_playing_and_prepared_songs_are_protected_then_a_lower_limit_applies_on_release(self):
        songs = self.songs()
        for index, song in enumerate(songs[:5]):
            self.upload(song, stamp=100+index)
        with self.store.lease(songs[0].id, "audio", threading.Event(), lambda: None):
            self.upload(songs[5])
            self.assertIn(songs[0].id, self.resident())
            self.assertNotIn(songs[1].id, self.resident())
            self.config["storage_mb"] = 0  # Exercise a shrink below a pinned file's size.
            self.store.prune()
            self.assertEqual(self.resident(), {songs[0].id})
        self.assertEqual(self.resident(), set())
        self.assertEqual(self.store.pins, {})

    def test_a_too_large_upload_or_all_pinned_storage_keeps_existing_copies(self):
        songs = self.songs()
        for song in songs[:5]:
            self.upload(song)
        with ExitStack() as stack:
            for song in songs[:5]:
                stack.enter_context(self.store.lease(song.id, "audio", threading.Event(), lambda: None))
            with self.assertRaises(StoreError) as failure:
                self.upload(songs[5])
            self.assertEqual(failure.exception.status, 507)
            self.assertEqual(self.resident(), {song.id for song in songs[:5]})
        large = self.track("oversized")
        Path(large.path).write_bytes(b"x"*(2*1024**2))
        large = self.db.track(self.db.upsert(replace(large, size=2*1024**2)))
        self.publisher.sync_catalog()
        with self.assertRaises(StoreError) as failure:
            self.upload(large)
        self.assertEqual(failure.exception.status, 507)
        self.assertEqual(len(self.resident()), 5, "An impossible upload must not empty the cache")
        self.assertEqual(self.store.reserved, 0)
        self.assertEqual(list(self.store.directory.glob("media/*/.upload-*")), [])

    def test_low_disk_space_reclaims_old_songs_before_using_the_reserve(self):
        songs = self.songs()
        for index, song in enumerate(songs[:3]):
            self.upload(song, stamp=100+index)
        self.config["storage_mb"] = 64
        free = self.config["disk_reserve_mb"]*1024**2+songs[3].size//2
        with patch("ubuntunes_player.relay_store.shutil.disk_usage", return_value=SimpleNamespace(free=free)):
            self.upload(songs[3])
        self.assertEqual(self.resident(), {songs[1].id, songs[2].id, songs[3].id})

    def test_artwork_pins_protect_the_song_and_its_cover_is_removed_with_it(self):
        cover = self.root / "cover.png"
        cover.write_bytes(b"\x89PNG\r\n\x1a\n"+b"x"*99992)
        oldest = self.track("with-cover", art_path=str(cover))
        others = [self.track("cover-cycle"+str(index)) for index in range(6)]
        self.publisher.sync_catalog()
        self.config["storage_mb"] = 1
        for index, song in enumerate([oldest, *others[:4]]):
            self.upload(song, stamp=100+index)
        record = catalog_record(oldest)
        self.store.receive(oldest.id, "art", record["art_revision"], io.BytesIO(cover.read_bytes()), cover.stat().st_size)
        with self.store.lease(oldest.id, "art", threading.Event(), lambda: None) as art_path:
            self.upload(others[4])
            self.assertTrue(art_path.is_file())
            self.assertIn(oldest.id, self.resident())
            self.assertNotIn(others[0].id, self.resident())
        self.upload(others[5])
        self.assertFalse(art_path.exists())
        self.assertNotIn(oldest.id, self.resident())

    def test_remote_conversion_preserves_the_free_disk_reserve(self):
        song = self.songs(1)[0]
        self.upload(song)
        self.transcodes.ffmpeg = "/fixture/ffmpeg"
        self.transcodes.minimum_free = 256*1024**2
        with patch("ubuntunes_player.transcode.shutil.disk_usage", return_value=SimpleNamespace(free=128*1024**2)):
            with self.assertRaisesRegex(TranscodeError, "free disk space"):
                with self.transcodes.lease(song):
                    pass
        self.assertEqual(list(self.transcodes.directory.glob("*.part")), [])

    def test_parallel_admission_counts_upload_reservations_in_the_limit(self):
        songs = self.songs()
        for song in songs[:5]:
            self.upload(song)
        ready, release = [threading.Event(), threading.Event()], threading.Event()
        class Slow(io.BytesIO):
            def __init__(self, raw, started):
                super().__init__(raw)
                self.started = started
            def read(self, size):
                self.started.set()
                if not release.wait(5):
                    raise TimeoutError("Parallel upload fixture did not release")
                return super().read(size)
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(self.store.receive, song.id, "audio", catalog_record(song)["revision"],
                Slow(Path(song.path).read_bytes(), ready[index]), song.size, bulk=True)
                for index, song in enumerate(songs[5:7])]
            try:
                self.assertTrue(all(event.wait(3) for event in ready))
                stats = self.store.statistics()
                self.assertEqual(stats["reserved_bytes"], songs[5].size+songs[6].size)
                self.assertLessEqual(stats["bytes"]+stats["reserved_bytes"], stats["limit_bytes"])
            finally:
                release.set()
            for future in futures:
                self.assertTrue(future.result()["ok"])
        self.assertEqual(self.store.reserved, 0)
        self.assertLessEqual(self.store.statistics()["bytes"], 1024**2)

    def test_large_library_sync_finishes_once_without_reuploading_evicted_songs(self):
        songs = self.songs()
        self.publisher.full_once = True
        for _ in range(12):
            self.publisher.tick()
            self.drain()
        self.assertFalse(self.publisher.full_once)
        self.assertEqual(self.transport.uploads, len(songs))
        self.assertEqual(len(self.resident()), 5)
        self.publisher.options["relay_sync_all"] = True
        for _ in range(4):
            self.publisher.tick()
            self.drain()
        self.assertEqual(self.transport.uploads, len(songs), "Full sync must not cycle the same library indefinitely")
        self.store.request(songs[0].id)
        self.publisher.tick()
        self.drain()
        self.assertIn(songs[0].id, self.resident(), "An evicted song must upload on playback demand")
        self.assertEqual(self.transport.uploads, len(songs)+1)

    def test_admin_sets_a_five_gb_limit_and_rejects_invalid_limits_and_policies(self):
        code, _, body = self.request("/admin-api/settings", method="POST", key=self.config["admin_key"],
            data={"storage_mb": 4768, "storage_policy": "cycle", "disk_reserve_mb": 128})
        self.assertEqual(code, 200, body)
        disk = json.loads(self.config_path.read_text())
        self.assertEqual((disk["storage_mb"], disk["disk_reserve_mb"], disk["storage_policy"]), (4768, 128, "cycle"))
        code, _, body = self.request("/admin-api/status", key=self.config["admin_key"])
        self.assertEqual(code, 200)
        self.assertLessEqual(json.loads(body)["library"]["limit_bytes"], 5_000_000_000)
        for changed in ({"storage_mb": 0}, {"storage_mb": True}, {"disk_reserve_mb": 7},
                        {"disk_reserve_mb": False}, {"storage_policy": "unknown"}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                server_settings({**self.config, **changed})

    def test_legacy_database_migrates_without_losing_catalog_requests_or_usage(self):
        songs = self.songs(2)
        self.upload(songs[0])
        self.store.request(songs[1].id)
        pending = "a"*64
        self.store.begin(self.publisher.source, pending)
        self.store.batch(self.publisher.source, pending, [catalog_record(songs[0])])
        self.server.counter("remote_visits")
        with self.store.db() as db, db:
            for name, schema in (("relay_requests", "relay_state"), ("relay_staging", "relay_import")):
                db.execute(f"CREATE TABLE main.{name} AS SELECT * FROM {schema}.{name}")
            db.execute("INSERT OR REPLACE INTO main.usage SELECT * FROM relay_state.usage")
        self.store.state_database.unlink()
        self.store.staging_database.unlink()
        connect = RelayDatabases.connect
        class Interrupted:
            def __init__(self, db):
                self.db = db
            def __getattr__(self, name):
                return getattr(self.db, name)
            def __enter__(self):
                self.db.__enter__()
                return self
            def __exit__(self, *args):
                return self.db.__exit__(*args)
            def execute(self, sql, args=()):
                if sql.startswith("DROP TABLE IF EXISTS main.relay_requests"):
                    raise RuntimeError("Simulated interruption before retiring legacy tables")
                return self.db.execute(sql, args)
        @contextmanager
        def interrupted(databases):
            with connect(databases) as db:
                yield Interrupted(db)
        with patch.object(RelayDatabases, "connect", interrupted):
            with self.assertRaisesRegex(RuntimeError, "Simulated interruption"):
                RelayStore(self.store.directory, self.config)
        with closing(sqlite3.connect(self.store.state_database)) as db, db:
            db.execute("UPDATE usage SET value=3 WHERE key='remote_visits'")
        migrated = RelayStore(self.store.directory, self.config)
        self.assertEqual(migrated.statistics()["tracks"], 2)
        self.assertEqual(migrated.statistics()["uploaded"], 1)
        self.assertEqual(migrated.statistics()["pending"], 1)
        self.assertEqual(migrated.statistics()["usage"]["remote_visits"], 3, "Restart must preserve the newer separated state")
        with migrated.db() as db:
            self.assertEqual(migrated._meta(db, "publisher"), self.publisher.source)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM relay_import.relay_staging").fetchone()[0], 1)
            tables = {row[0] for row in db.execute("SELECT name FROM main.sqlite_master WHERE type='table'")}
            self.assertIn("relay_meta", tables)
            self.assertFalse(tables & {"relay_requests", "relay_staging"})
            for schema in ("main", "relay_state", "relay_import"):
                self.assertEqual(db.execute(f"PRAGMA {schema}.cache_size").fetchone()[0], -512)
            self.assertEqual(db.execute("PRAGMA temp_store").fetchone()[0], 1)
        self.assertEqual(RelayStore(self.store.directory, self.config).statistics()["usage"]["remote_visits"], 3)
        for file in (migrated.database, migrated.state_database, migrated.staging_database):
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
            with closing(sqlite3.connect(file)) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_catalog_maintenance_does_not_materialize_the_whole_catalog(self):
        template = catalog_record(self.track())
        snapshot = "a"*64
        self.store.begin(self.publisher.source, snapshot)
        for start in range(1, 6001, 200):
            self.store.batch(self.publisher.source, snapshot, [{**template, "id": identity} for identity in range(start, start+200)])
        self.store.commit(self.publisher.source, snapshot, [], {})
        tracemalloc.start()
        try:
            self.store.prune()
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 1024**2, "Cleanup should stream catalog rows with bounded memory")
        self.assertEqual(self.store.statistics()["tracks"], 6000)
