"""Exercise the relay API and publisher with memory transports and loopback TCP."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from http.client import HTTPConnection, HTTPResponse
import io
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from ubuntunes_player.config import normalize
from ubuntunes_player.database import Database, Query
from ubuntunes_player.providers import Providers
from ubuntunes_player.relay import EDITABLE, RelayHTTPServer, RelayHandler, initialize, relay_options, server_settings
from ubuntunes_player.relay_client import Publisher, RelayClient, TransferBudget
from ubuntunes_player.relay_protocol import api_url, catalog_record, digest
from ubuntunes_player.relay_store import RelayStore, StoreError
from ubuntunes_player.relay_transport import RelayError, RelayTransport
from ubuntunes_player.remote import _Access, _HTTPServer
from ubuntunes_player.remote_preload import Preloader
from ubuntunes_player.transcode import TranscodeCache
from ubuntunes_player.web_export import ASSETS, export
from support import Case
from test_remote import MemorySocket


class RelayCase(Case):
    def setUp(self):
        super().setUp()
        self.config_path = self.root / "relay.json"
        self.config = initialize(self.config_path, "http://127.0.0.1:8770", "https://player.example.test", password="listener password")
        self.store = RelayStore(self.config["data_dir"], self.config)
        access = _Access()
        access.update(relay_options(self.config), False)
        self.transcodes = TranscodeCache(self.store.directory / "cache/transcoded")
        self.transcodes.configure(relay_options(self.config))
        self.addCleanup(self.transcodes.close)
        self.server = SimpleNamespace(database=self.store.database, access=access, providers=None, transcodes=self.transcodes,
            usage_database=self.store.state_database, database_cache_kib=self.store.databases.CACHE_KIB,
            active=True, cancel=threading.Event(), server_port=8770, hostnames={"localhost"},
            allowed_origins={"https://player.example.test"}, public_authorities={"music.example.test"},
            settings=self.config, config_path=self.config_path, store=self.store)
        self.server.settings_lock = threading.RLock()
        self.server.preloader = Preloader(self.store.discard_preload)
        self.addCleanup(self.server.preloader.close)
        self.server.counter = lambda key: _HTTPServer.counter(self.server, key)
        def refresh():
            self.server.access.update(relay_options(self.config, self.store.theme()), False)
        def configure():
            self.server.allowed_origins = set(self.config["allowed_origins"])
            self.transcodes.configure(relay_options(self.config))
            self.transcodes.minimum_free = self.config["disk_reserve_mb"]*1024**2
            refresh()
        self.server.refresh_theme, self.server.configure = refresh, configure
        self.server.password_writer = lambda expected, encoded: RelayHTTPServer._save_password(self.server, expected, encoded)
        self.options = normalize({"relay_enabled": True, "relay_url": "http://127.0.0.1:8770", "relay_upload_key": self.config["upload_key"],
                                  "relay_upload_kbps": 0, "relay_daily_mb": 0})
        self.messages = []
        owner = self
        class Transport:
            uploads = 0
            def json(self, path, data=None):
                status, _, raw = owner.request(path, method="GET" if data is None else "POST", data=data, key=owner.config["upload_key"])
                result = json.loads(raw)
                if status >= 300:
                    raise RelayError(result.get("error", "Relay error"), status)
                return result
            def upload(self, path, handle, length, headers, before_chunk):
                data = bytearray()
                while len(data) < length:
                    block = handle.read(min(65536, length-len(data)))
                    before_chunk(len(block), len(data))
                    data.extend(block)
                self.uploads += 1
                status, _, raw = owner.request(path, method="POST", raw=bytes(data), key=owner.config["upload_key"], headers=headers)
                result = json.loads(raw)
                if status >= 300:
                    error = RelayError(result.get("error", "Upload failed"), status)
                    error.sent = length
                    raise error
                return result, length
        self.transport = Transport()
        budget = TransferBudget(self.paths.settings.parent / "relay-state.json")
        self.publisher = Publisher(self.paths, self.options, Providers(self.paths.cache), budget, self.transport, self.messages.append)
        self.addCleanup(self.finish_publisher)

    def finish_publisher(self):
        self.server.preloader.close()
        self.server.preloader.executor.shutdown(wait=True, cancel_futures=True)
        self.publisher.close()
        self.publisher.executor.shutdown(wait=True)
        self.transcodes.close()
        self.transcodes.executor.shutdown(wait=True)

    def request(self, path, *, method="GET", data=None, raw=None, key=None, cookie=None, headers=None):
        headers = {"Host": "127.0.0.1:8770", **(headers or {})}
        if key:
            headers["Authorization"] = "Bearer "+key
        if cookie:
            headers["Cookie"] = cookie
        body = raw or b""
        if data is not None:
            body = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
        elif raw is not None:
            headers["Content-Type"] = "application/octet-stream"
        if method == "POST":
            headers["Content-Length"] = str(len(body))
        request = f"{method} {path} HTTP/1.0\r\n"+"".join(f"{name}: {value}\r\n" for name, value in headers.items())+"\r\n"
        connection = MemorySocket(request.encode()+body, 8770)
        RelayHandler(connection, ("127.0.0.1", 1234), self.server)
        with HTTPResponse(MemorySocket(connection.output.getvalue()), method=method) as response:
            response.begin()
            return response.status, dict(response.getheaders()), response.read()

    def login(self, cross=False):
        status, headers, raw = self.request("/api/login", method="POST", data={"username": "listener", "password": "listener password"},
            headers={"Origin": "https://player.example.test"} if cross else {})
        self.assertEqual(status, 200, raw)
        return json.loads(raw), headers["Set-Cookie"].split(";")[0]

    def drain(self):
        for future in list(self.publisher.pending.values()):
            future.result(timeout=10)

    def marked_track(self, name="song", *, liked=False, starred=False):
        song = self.track(name)
        # Indexing preserves user marks; set these through the normal flag API.
        for field, enabled in (("liked", liked), ("starred", starred)):
            if enabled:
                self.db.flag(song.id, field)
        return self.db.track(song.id)


class RelayTests(RelayCase):
    def test_catalog_and_playlists_exist_before_any_audio_upload_without_local_paths(self):
        song = self.track("Song <&>", artist="The Band", album="Album", album_artist="The Band")
        playlist = self.db.playlist_save("A mix")
        self.db.playlist_add(playlist, [song.id])
        self.publisher.sync_catalog()
        login, _ = self.login(True)
        status, _, raw = self.request("/api/tracks", key=login["token"], headers={"Origin": "https://player.example.test"})
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)["tracks"][0]["title"], song.title)
        self.assertNotIn(str(self.root), raw.decode())
        self.assertEqual(self.store.statistics()["tracks"], 1)
        self.assertEqual(self.store.statistics()["uploaded"], 0)
        self.assertEqual(self.transport.uploads, 0)
        with Database(self.store.database, read_only=True) as db:
            self.assertEqual(db.ids(Query("playlist", playlist=playlist)), [song.id])
            self.assertFalse(Path(db.track(song.id).path).exists())

    def test_browser_demand_is_uploaded_then_streamed_and_reused_offline_with_transcoding(self):
        song = self.track(artist="Band", album="Album")
        original = Path(song.path).read_bytes()
        self.publisher.sync_catalog()
        self.store.request(song.id)
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 1)
        login, _ = self.login(True)
        status, fields, body = self.request(f"/stream/{song.id}?media={login['media_token']}")
        self.assertEqual((status, body), (200, original))
        self.assertEqual(fields["Content-Type"], "audio/wav")
        if shutil.which("ffmpeg"):
            status, fields, encoded = self.request(f"/stream/{song.id}?format=mp3&media={login['media_token']}")
            self.assertEqual(status, 200, encoded)
            self.assertTrue(encoded.startswith(b"ID3"))
            self.assertEqual(fields["Content-Type"], "audio/mpeg")
            self.store.prune(clear=True)
            self.assertEqual(self.store.statistics()["uploaded"], 0)
            for endpoint in ("prepare", "stream-error"):
                code, _, state = self.request(f"/api/{endpoint}/{song.id}", key=login["token"])
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(state)["state"], "ready")
                self.assertFalse(json.loads(state)["retryable"], "A cached song must not loop through upload retries after a browser playback failure")
                self.assertEqual(json.loads(state)["error"], "")
            uploads = self.transport.uploads
            status, _, again = self.request(f"/stream/{song.id}?format=mp3&media={login['media_token']}")
            self.assertEqual((status, again), (200, encoded))
            self.assertEqual(self.transport.uploads, uploads)
        self.assertEqual(Path(song.path).read_bytes(), original)

    def test_waiting_stream_finishes_automatically_after_desktop_poll(self):
        song = self.track()
        self.publisher.sync_catalog()
        login, _ = self.login()
        with ThreadPoolExecutor(max_workers=1) as browser:
            response = browser.submit(self.request, f"/stream/{song.id}?media={login['media_token']}")
            deadline = time.monotonic()+3
            while self.store.statistics()["pending"] == 0 and time.monotonic() < deadline:
                with self.store.changed:
                    self.store.changed.wait(.02)
            self.assertEqual(self.store.statistics()["pending"], 1)
            self.publisher.tick()
            self.drain()
            status, _, body = response.result(timeout=5)
        self.assertEqual(status, 200)
        self.assertEqual(body, Path(song.path).read_bytes())

    def test_browser_upload_admin_and_media_roles_are_separate(self):
        song = self.track()
        self.publisher.sync_catalog()
        login, _ = self.login(True)
        self.assertEqual(self.request("/api/tracks", key=self.config["upload_key"])[0], 401)
        self.assertEqual(self.request("/uplink/poll", method="POST", data={"source": "a"*32}, key=login["token"])[0], 401)
        self.assertEqual(self.request("/admin-api/status", key=self.config["upload_key"])[0], 401)
        self.assertEqual(self.request("/api/tracks?media="+login["media_token"])[0], 401)
        self.assertEqual(self.request("/api/tracks", key=login["media_token"])[0], 401)
        self.assertEqual(self.request("/uplink/poll", method="POST", data={"source": "a"*32}, key=self.config["admin_key"])[0], 401)
        self.assertEqual(self.request("/api/logout", method="POST", data={}, key=login["token"])[0], 200)
        self.assertEqual(self.request(f"/stream/{song.id}?media={login['media_token']}")[0], 401)

    def test_cors_preflight_exact_origins_and_public_proxy_host(self):
        status, headers, _ = self.request("/api/tracks", method="OPTIONS", headers={"Origin": "https://player.example.test"})
        self.assertEqual(status, 204)
        self.assertEqual(headers["Access-Control-Allow-Origin"], "https://player.example.test")
        self.assertIn("Authorization", headers["Access-Control-Allow-Headers"])
        self.assertEqual(self.request("/api/theme", headers={"Origin": "https://untrusted.example.test"})[0], 403)
        self.assertEqual(self.request("/api/theme", headers={"Host": "music.example.test"})[0], 200)
        self.assertEqual(self.request("/api/theme", headers={"Host": "untrusted.example.test"})[0], 403)

    def test_cross_site_media_requires_the_scoped_grant_not_ambient_cookies(self):
        song = self.track()
        self.publisher.sync_catalog()
        self.store.request(song.id)
        self.publisher.tick()
        self.drain()
        login, cookie = self.login()
        self.assertEqual(self.request(f"/stream/{song.id}", cookie=cookie, headers={"Sec-Fetch-Site": "same-site"})[0], 401)
        self.assertEqual(self.request(f"/stream/{song.id}?media={login['media_token']}", headers={"Sec-Fetch-Site": "cross-site"})[0], 200)

    def test_interrupted_uploads_requeue_and_orphan_parts_are_removed(self):
        song = self.track()
        self.publisher.sync_catalog()
        self.store.request(song.id)
        job = self.store.heartbeat(self.publisher.source)["jobs"][0]
        with self.assertRaises(StoreError):
            self.store.receive(song.id, "audio", job["revision"], io.BytesIO(b"partial"), song.size)
        with self.store.db() as db:
            row = db.execute("SELECT status,lease_until FROM relay_requests WHERE track_id=?", (song.id,)).fetchone()
        self.assertEqual((row[0], row[1]), ("queued", 0))
        orphan = self.store.directory / "incoming/.upload-1234abcd"
        orphan.parent.mkdir(exist_ok=True)
        orphan.write_bytes(b"interrupted transfer")
        self.store.prune()
        self.assertFalse(orphan.exists())
        self.assertEqual(self.store.active_uploads, 0)
        self.assertEqual(self.store.reserved, 0)

    def test_full_sync_obeys_daily_budget_and_metadata_stays_complete(self):
        for number in range(8):
            self.track("Song"+str(number))
        self.publisher.options.update(relay_daily_mb=1, relay_sync_all=True)
        self.publisher.sync_catalog()
        for _ in range(8):
            self.publisher.tick()
            self.drain()
        stats = self.store.statistics()
        self.assertEqual(stats["tracks"], 8)
        self.assertTrue(0 < stats["uploaded"] < 8)
        self.assertLessEqual(self.publisher.budget.data["bytes"], 1024**2)
        self.assertIn("daily relay upload budget", self.publisher.last_error)

    def test_automatic_liked_starred_and_union_sync_only_matching_songs_once(self):
        songs = [self.marked_track("Liked only", liked=True), self.marked_track("Starred only", starred=True),
                 self.marked_track("Both marks", liked=True, starred=True), self.track("Unmarked")]
        cases = ((False, False, False, ()), (True, False, False, (0, 2)),
                 (False, True, False, (1, 2)), (True, True, False, (0, 1, 2)),
                 (True, True, True, (0, 1, 2, 3)))
        for liked, starred, all_tracks, indices in cases:
            with self.subTest(liked=liked, starred=starred, all_tracks=all_tracks):
                self.store.prune(clear=True)
                with self.store.db() as db, db:
                    db.execute("DELETE FROM relay_requests")
                self.publisher.options.update(relay_sync_liked=liked, relay_sync_starred=starred, relay_sync_all=all_tracks)
                before = self.transport.uploads
                for _ in range(5):
                    self.publisher.tick()
                    self.drain()
                with self.store.db() as db:
                    uploaded = {row[0] for row in db.execute("SELECT id FROM relay_catalog WHERE audio_cached=1")}
                self.assertEqual(uploaded, {songs[index].id for index in indices})
                self.assertEqual(self.transport.uploads-before, len(indices), "A song with both marks must upload once")

    def test_new_likes_sync_and_removed_likes_stop_queued_automatic_uploads(self):
        first = self.marked_track("First liked", liked=True)
        pending = self.marked_track("Queued liked", liked=True)
        starred = self.marked_track("Starred", starred=True)
        later = self.track("Like later")
        self.publisher.options.update(relay_sync_liked=True, relay_sync_starred=True)
        self.publisher.tick()
        self.drain()
        self.db.flag(pending.id, "liked")
        self.publisher.force_catalog = True
        self.publisher.tick()
        self.drain()
        with self.store.db() as db:
            uploaded = {row[0] for row in db.execute("SELECT id FROM relay_catalog WHERE audio_cached=1")}
        self.assertEqual(uploaded, {first.id, starred.id})
        self.db.flag(later.id, "liked")
        self.publisher.force_catalog = True
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 3)
        self.publisher.queue_tracks([pending.id])
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 4, "A manual upload still works after removing a mark")
        self.db.flag(first.id, "liked")
        self.publisher.force_catalog = True
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 4, "Removing a mark must preserve existing remote copies")

    def test_disabling_liked_sync_skips_its_pending_jobs_while_starred_sync_continues(self):
        first = self.marked_track("First liked", liked=True)
        self.marked_track("Pending liked", liked=True)
        starred = self.marked_track("Starred", starred=True)
        self.publisher.options.update(relay_sync_liked=True, relay_sync_starred=True)
        self.publisher.tick()
        self.drain()
        self.publisher.options["relay_sync_liked"] = False
        for _ in range(3):
            self.publisher.tick()
            self.drain()
        with self.store.db() as db:
            uploaded = {row[0] for row in db.execute("SELECT id FROM relay_catalog WHERE audio_cached=1")}
        self.assertEqual(uploaded, {first.id, starred.id})

    def test_favorite_sync_honors_the_window_batch_spacing_and_daily_quota(self):
        for number in range(8):
            self.marked_track("Favorite"+str(number), liked=number % 2 == 0, starred=number % 2 == 1)
        self.publisher.options.update(relay_sync_liked=True, relay_sync_starred=True, relay_daily_mb=1,
            relay_schedule_enabled=True, relay_schedule_start="22:00", relay_schedule_end="06:00", relay_sync_interval_minutes=30)
        self.publisher.clock = lambda: datetime(2026, 12, 2, 12).timestamp()
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 0)
        self.publisher.clock = lambda: datetime(2026, 12, 2, 23).timestamp()
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 1)
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 1, "Favorite uploads must respect the saved batch interval")
        for _ in range(8):
            self.publisher.outbox.defer(self.options["relay_url"], 0, now=0)
            self.publisher.tick()
            self.drain()
        self.assertTrue(1 < self.store.statistics()["uploaded"] < 8)
        self.assertLessEqual(self.publisher.budget.used(), 1024**2)
        self.assertIn("daily relay upload budget", self.publisher.last_error)

    def test_favorite_sync_reports_when_the_remote_server_needs_an_update(self):
        self.marked_track(liked=True)
        self.publisher.options["relay_sync_liked"] = True
        original = self.transport.json
        def legacy(path, data=None):
            result = original(path, data)
            if path == "/uplink/poll":
                result.pop("favorite_sync", None)
            return result
        with patch.object(self.transport, "json", side_effect=legacy), self.assertRaisesRegex(RelayError, "Update the remote"):
            self.publisher.tick()
        self.assertEqual(self.transport.uploads, 0)

    def test_manual_selections_sync_outside_schedule_with_art_lyrics_and_own_web_player(self):
        song = self.track("Selected", artist="The Band", lyrics="Local lyrics")
        cover = self.root / "cover.png"
        cover.write_bytes(b"\x89PNG\r\n\x1a\ncover fixture")
        self.db.upsert(replace(song, art_path=str(cover)))
        other = self.track("Also selected")
        unused = self.track("Leave for scheduled sync")
        self.publisher.options.update(relay_sync_all=True, relay_schedule_enabled=True,
            relay_schedule_start="23:00", relay_schedule_end="23:30", background_color="#201735")
        self.publisher.clock = lambda: datetime(2026, 12, 2, 12).timestamp()
        self.assertEqual(self.publisher.queue_tracks([song.id, other.id, song.id]), 2)
        for _ in range(5):
            self.publisher.tick()
            self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 2)
        self.assertEqual(self.store.status(unused.id)["state"], "waiting")
        self.assertEqual(self.publisher.outbox.count(self.options["relay_url"]), 0)
        before = self.transport.uploads
        self.publisher.queue_tracks([song.id])
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.transport.uploads, before, "Syncing an existing remote copy must not upload duplicates")
        with self.store.db() as db, db:
            self.store._set(db, "last_seen", 0)
        login, _ = self.login()
        self.assertEqual(self.request(f"/art/{song.id}?media={login['media_token']}")[2], cover.read_bytes())
        status, _, raw = self.request(f"/api/lyrics/{song.id}", key=login["token"])
        self.assertEqual((status, json.loads(raw)["lyrics"]), (200, "Local lyrics"))
        self.assertEqual(self.request(f"/stream/{song.id}?media={login['media_token']}")[2], Path(song.path).read_bytes())
        status, _, page = self.request("/")
        self.assertEqual(status, 200)
        for control in (b'id="shuffle"', b'id="repeat"', b'id="lyrics-dialog"'):
            self.assertIn(control, page)
        self.assertEqual(json.loads(self.request("/api/theme")[2])["bg"], "#201735")
        self.config["public_url"] = "https://music.example.test/library"
        status, _, config = self.request("/client-config.js")
        self.assertEqual(status, 200)
        public = json.loads(config.decode().split("=", 1)[1].rstrip(";\n"))
        self.assertEqual(public, {"apiUrl": "https://music.example.test/library"})
        self.assertNotIn(self.config["upload_key"], config.decode())
        self.assertNotIn(self.config["admin_key"], config.decode())

    def test_failed_submission_and_restart_keep_the_selected_songs_queued(self):
        song = self.track()
        self.publisher.queue_tracks([song.id])
        self.publisher.sync_catalog()
        original = self.transport.json
        def unavailable(path, data=None):
            if path == "/uplink/queue":
                raise RelayError("Connection unavailable")
            return original(path, data)
        with patch.object(self.transport, "json", side_effect=unavailable), self.assertRaises(RelayError):
            self.publisher.tick()
        self.publisher.close()
        self.publisher.executor.shutdown(wait=True)
        self.publisher = Publisher(self.paths, self.options, None, self.publisher.budget, self.transport, self.messages.append)
        self.assertEqual(self.publisher.outbox.count(self.options["relay_url"]), 1)
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 1)

    def test_background_batches_are_spaced_across_restarts_and_manual_sync_bypasses_spacing(self):
        songs = [self.track("spaced"+str(index)) for index in range(3)]
        self.publisher.options.update(relay_sync_interval_minutes=60)
        self.publisher.full_once = True
        self.publisher.clock = lambda: 10000
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 1)
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 1)
        self.publisher.queue_tracks([songs[-1].id])
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 2)
        self.publisher.close()
        self.publisher.executor.shutdown(wait=True)
        self.publisher = Publisher(self.paths, self.publisher.options, None, self.publisher.budget,
                                   self.transport, self.messages.append, clock=lambda: 10000)
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 2, "Restarting must not bypass the batch interval")
        self.publisher.clock = lambda: 14000
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 3)
        self.publisher.tick()
        self.assertFalse(self.publisher.full_once, "A one-time library sync must finish after the remote copies are complete")

    def test_manual_sync_respects_daily_quota_and_file_limit(self):
        songs = [self.track("manual"+str(index)) for index in range(8)]
        self.publisher.options["relay_daily_mb"] = 1
        self.publisher.queue_tracks([song.id for song in songs])
        for _ in songs:
            self.publisher.tick()
            self.drain()
        self.assertTrue(0 < self.store.statistics()["uploaded"] < 8)
        self.assertLessEqual(self.publisher.budget.used(), 1024**2)
        self.assertIn("daily relay upload budget", self.publisher.last_error)
        large = self.track("Too large")
        Path(large.path).write_bytes(b"x"*(1024**2+1))
        self.db.upsert(replace(large, size=1024**2+1))
        self.publisher.options.update(relay_daily_mb=0, relay_max_upload_mb=1)
        self.publisher.queue_tracks([large.id])
        before = self.transport.uploads
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.transport.uploads, before)
        self.assertIn("upload size limit", self.publisher.last_error)

    def test_pause_library_sync_retains_the_ability_to_sync_selected_songs(self):
        songs = [self.track("pause"+str(index)) for index in range(2)]
        self.publisher.options.update(relay_sync_all=True, relay_sync_liked=True, relay_sync_starred=True)
        self.publisher.full_once = True
        client = RelayClient(self.paths)
        client.publisher = self.publisher
        client.pause_library()
        self.assertFalse(self.publisher.full_once)
        self.assertFalse(self.publisher.options["relay_sync_all"])
        self.assertFalse(self.publisher.options["relay_sync_liked"])
        self.assertFalse(self.publisher.options["relay_sync_starred"])
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 0)
        client.queue_tracks([songs[0].id])
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 1)

    def test_client_reconfiguration_preserves_queued_selections_and_one_time_pass(self):
        song = self.track()
        client = RelayClient(self.paths, transport_factory=lambda *args: self.transport)
        self.addCleanup(client.close)
        with patch("ubuntunes_player.relay_client.threading.Thread"):
            client.configure(self.options)
            client.queue_tracks([song.id])
            client.sync(full=True)
            client.publisher.outbox.defer(self.options["relay_url"], 1800, now=1000)
            client.configure({**self.options, "relay_upload_kbps": 256})
            self.assertTrue(client.publisher.full_once)
            self.assertEqual(client.publisher.outbox.count(self.options["relay_url"]), 1)
            self.assertEqual(client.publisher.outbox.next_batch(self.options["relay_url"]), 2800)
            client.configure({**self.options, "relay_sync_interval_minutes": 30})
            self.assertTrue(client.publisher.full_once)
            self.assertEqual(client.publisher.outbox.next_batch(self.options["relay_url"]), 0,
                             "Changing the schedule must immediately replace the previous batch delay")
            client.close()

    def test_manual_queue_api_requires_upload_credentials_and_valid_catalog_identities(self):
        song = self.track()
        self.publisher.sync_catalog()
        login, _ = self.login()
        data = {"source": self.publisher.source, "ids": [song.id]}
        self.assertEqual(self.request("/uplink/queue", method="POST", data=data, key=login["token"])[0], 401)
        self.assertEqual(self.request("/uplink/queue", method="POST", data=data, key=self.config["admin_key"])[0], 401)
        for ids in ([True], ["1"], [song.id, 999999], list(range(1, 202))):
            code, _, _ = self.request("/uplink/queue", method="POST", data={**data, "ids": ids}, key=self.config["upload_key"])
            self.assertIn(code, (400, 404))
        self.assertEqual(self.store.statistics()["pending"], 0, "Invalid batches must not partially enqueue songs")

    def test_deferred_full_sync_tracks_do_not_starve_later_songs_and_demand_wins(self):
        template = catalog_record(self.track())
        snapshot = "a"*64
        self.store.begin(self.publisher.source, snapshot)
        self.store.batch(self.publisher.source, snapshot, [{**template, "id": number} for number in range(1, 106)])
        self.store.commit(self.publisher.source, snapshot, [], {})
        with self.store.db() as db, db:
            db.executemany("INSERT INTO relay_requests VALUES(?,'audio',?,'error',1,0,?,'Too large')",
                           [(number, template["revision"], time.time()+3600) for number in range(1, 101)])
        jobs = self.store.heartbeat(self.publisher.source, full=True)["jobs"]
        self.assertEqual([job["id"] for job in jobs], [101])
        self.assertEqual(self.store.heartbeat(self.publisher.source, full=False)["jobs"], [],
                         "Disabling full sync must pause pending background uploads")
        self.store.request(105)
        jobs = self.store.heartbeat(self.publisher.source, full=False)["jobs"]
        self.assertEqual([(job["id"], job["bulk"]) for job in jobs], [(105, False)])

    def test_failed_demand_retries_after_backoff_without_another_browser_request(self):
        song = self.track()
        self.publisher.sync_catalog()
        self.store.request(song.id)
        job = self.store.heartbeat(self.publisher.source)["jobs"][0]
        self.store.report(song.id, "audio", job["revision"], "Reconnect drive", retry=30)
        self.assertGreater(self.store.status(song.id)["retry_after"], 0)
        self.assertEqual(self.store.heartbeat(self.publisher.source)["jobs"], [])
        with self.store.db() as db, db:
            db.execute("UPDATE relay_requests SET retry_at=0 WHERE track_id=?", (song.id,))
        jobs = self.store.heartbeat(self.publisher.source)["jobs"]
        self.assertEqual([item["id"] for item in jobs], [song.id])

    def test_restarted_desktop_recovers_abandoned_upload_reservations_immediately(self):
        song = self.track("Abandoned upload")
        self.publisher.sync_catalog()
        self.store.request(song.id)
        self.config["upload_slots"] = 1
        assigned = self.store.heartbeat(self.publisher.source)["jobs"]
        self.assertEqual([job["id"] for job in assigned], [song.id])
        # The former desktop exited after claiming the job, before sending bytes.
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 1,
                         "A reconnected desktop must not wait five minutes for an abandoned lease")

    def test_long_desktop_conversion_renews_its_lease_without_duplicate_jobs(self):
        song = self.track("Slow conversion")
        self.publisher.sync_catalog()
        self.publisher.options["relay_upload_mp3"] = True
        self.config["upload_slots"] = 1
        self.store.request(song.id)
        started, release = threading.Event(), threading.Event()
        @contextmanager
        def slow_payload(track, kind):
            started.set()
            if not release.wait(5):
                raise TimeoutError("Slow conversion fixture did not release")
            with Path(track.path).open("rb") as handle:
                yield handle, track.size, "original"
        with patch.object(self.publisher, "_payload", slow_payload):
            try:
                self.publisher.tick()
                self.assertTrue(started.wait(2))
                with self.store.db() as db, db:
                    db.execute("UPDATE relay_requests SET lease_until=0")
                self.publisher.tick()
                state = self.store.status(song.id)
                self.assertEqual(state["state"], "transcoding")
                self.assertIn("192 kbps", state["error"])
                self.assertTrue(state["desktop_online"])
                self.assertEqual(self.store.heartbeat(self.publisher.source)["jobs"], [])
                with self.store.db() as db:
                    self.assertGreater(db.execute("SELECT lease_until FROM relay_requests").fetchone()[0], time.time())
            finally:
                release.set()
                self.drain()
        self.assertEqual(self.store.statistics()["uploaded"], 1)

    def test_reconciliation_protects_a_transfer_already_arriving_at_the_server(self):
        song = self.track("Transfer in progress")
        self.publisher.sync_catalog()
        self.store.request(song.id)
        self.config["upload_slots"] = 1
        job = self.store.heartbeat(self.publisher.source)["jobs"][0]
        started, release = threading.Event(), threading.Event()
        class Slow(io.BytesIO):
            def read(self, size):
                started.set()
                if not release.wait(5):
                    raise TimeoutError("Incoming upload fixture did not release")
                return super().read(size)
        with ThreadPoolExecutor(max_workers=1) as uploads:
            receiving = uploads.submit(self.store.receive, song.id, "audio", job["revision"],
                                       Slow(Path(song.path).read_bytes()), song.size)
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(self.store.heartbeat(self.publisher.source, active=[])["jobs"], [])
                state = self.store.status(song.id)
                self.assertEqual((state["state"], state["total"]), ("uploading", song.size))
            finally:
                release.set()
            self.assertTrue(receiving.result(timeout=5)["ok"])
        self.assertEqual(self.store.receiving, {})

    def test_upload_status_distinguishes_actual_progress_errors_and_a_missing_uploader(self):
        song = self.track("Honest upload status")
        self.publisher.sync_catalog()
        login, _ = self.login()
        code, _, body = self.request(f"/api/prepare/{song.id}", key=login["token"])
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["state"], "queued", "Report state after the song has been enqueued")
        job = self.store.heartbeat(self.publisher.source)["jobs"][0]
        self.store.heartbeat(self.publisher.source, limit=0,
            active=[{**job, "phase": "uploading", "bytes": 25, "total": 100}])
        state = self.store.status(song.id)
        self.assertEqual(state["state"], "uploading")
        self.assertIn("25%", state["error"])
        self.store.report(song.id, "audio", job["revision"], "The daily upload quota was reached", retry=60)
        state = self.store.status(song.id)
        self.assertEqual(state["state"], "error")
        self.assertIn("quota", state["error"])
        self.assertGreater(state["retry_after"], 0)
        with self.store.db() as db, db:
            db.execute("DELETE FROM relay_requests")
            self.store._set(db, "last_poll", time.time()-100)
            self.store._set(db, "last_seen", time.time())
        state = self.store.status(song.id)
        self.assertEqual(state["state"], "offline", "Metadata updates alone do not prove an uploader is polling")
        self.assertFalse(state["desktop_online"])

    def test_active_upload_reports_are_bounded_and_validated(self):
        song = self.track()
        self.publisher.sync_catalog()
        job = {"id": song.id, "kind": "audio", "revision": catalog_record(song)["revision"], "phase": "preparing"}
        for active in (True, [job]*4, [job, job], [{**job, "phase": "unknown"}],
                       [{**job, "bytes": 2, "total": 1}], [{**job, "bytes": True}], [{**job, "revision": "bad"}]):
            with self.subTest(active=active):
                code, _, _ = self.request("/uplink/poll", method="POST", key=self.config["upload_key"],
                    data={"source": self.publisher.source, "active": active})
                self.assertEqual(code, 400)

    def test_global_upload_slots_and_pause_policy_preserve_previous_copies(self):
        songs = [self.track("song"+str(index)) for index in range(8)]
        self.publisher.sync_catalog()
        self.config["upload_slots"] = 2
        first = self.store.heartbeat(self.publisher.source, True, 3)
        second = self.store.heartbeat(self.publisher.source, True, 3)
        self.assertEqual(len(first["jobs"]), 2)
        self.assertEqual(len(second["jobs"]), 0, "Repeated polls must not exceed global parallel slots")
        self.config["storage_mb"] = 1  # A small fixture quota exercises the same admission logic.
        self.config["storage_policy"] = "pause"
        for song in songs[:5]:
            record = catalog_record(song)
            self.store.receive(song.id, "audio", record["revision"], io.BytesIO(Path(song.path).read_bytes()), song.size, bulk=True)
        record = catalog_record(songs[5])
        with self.assertRaises(StoreError) as failure:
            self.store.receive(songs[5].id, "audio", record["revision"], io.BytesIO(Path(songs[5].path).read_bytes()), songs[5].size, bulk=True)
        self.assertEqual(failure.exception.status, 507)
        self.assertEqual(self.store.statistics()["uploaded"], 5)
        self.store.receive(songs[5].id, "audio", record["revision"], io.BytesIO(Path(songs[5].path).read_bytes()), songs[5].size)
        self.store.prune()
        self.assertEqual(self.store.statistics()["uploaded"], 5)
        self.assertEqual(self.store.statistics()["tracks"], 8)

    def test_snapshot_is_atomic_and_a_different_publisher_cannot_replace_it(self):
        song = self.track()
        self.publisher.sync_catalog()
        snapshot = "f"*64
        self.store.begin(self.publisher.source, snapshot)
        with Database(self.store.database, read_only=True) as db:
            self.assertEqual(db.count(), 1, "An incomplete snapshot must not empty the visible catalog")
        with self.assertRaises(StoreError):
            self.store.begin("b"*32, snapshot)
        self.assertEqual(self.store.statistics()["tracks"], 1)
        self.db.connection.execute("DELETE FROM tracks WHERE id=?", (song.id,))
        self.db.connection.commit()
        self.publisher.sync_catalog()
        self.assertEqual(self.store.statistics()["tracks"], 0)

    def test_changed_catalog_cannot_adopt_a_finished_conversion_of_an_old_revision(self):
        song = self.track()
        self.publisher.sync_catalog()
        original = catalog_record(song)
        snapshot = "c"*64
        changed = {**original, "revision": "f"*64}
        self.store.begin(self.publisher.source, snapshot)
        self.store.batch(self.publisher.source, snapshot, [changed])
        self.store.commit(self.publisher.source, snapshot, [], {})
        self.store.encoded(song.id, "b"*64, revision=original["revision"])
        self.assertEqual(self.store.encoded(song.id), "", "A stale conversion must not become the new song's offline copy")

    def test_admin_limits_password_changes_and_cache_controls_are_private(self):
        song = self.track()
        self.publisher.sync_catalog()
        login, _ = self.login()
        code, _, body = self.request("/admin-api/status", key=self.config["admin_key"])
        self.assertEqual(code, 200, body)
        self.assertNotIn(self.config["upload_key"], body.decode())
        self.assertNotIn(self.config["admin_key"], body.decode())
        code, _, body = self.request("/admin-api/settings", method="POST", key=self.config["admin_key"],
            data={"storage_mb": 2048, "new_password": "a new listener password"})
        self.assertEqual(code, 200, body)
        self.assertEqual(json.loads(self.config_path.read_text())["storage_mb"], 2048)
        self.assertNotIn("a new listener password", self.config_path.read_text())
        self.assertEqual(self.request("/api/tracks", key=login["token"])[0], 401)
        self.assertEqual(stat.S_IMODE(self.config_path.stat().st_mode), 0o600)
        self.assertEqual(self.request("/admin-api/clear-uploaded", method="POST", data={}, key=self.config["admin_key"])[0], 200)
        self.assertEqual(self.store.statistics()["tracks"], 1)

    def test_relay_settings_export_and_headless_import(self):
        for change in ({"relay_enabled": True}, {"relay_upload_workers": 4}, {"relay_daily_mb": -1},
                       {"relay_upload_kbps": True}, {"relay_url": "http://remote.example.test"},
                       {"remote_allowed_origins": ["*"]}, {"remote_allowed_origins": ["https://player.example.test/path"]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                normalize(change)
        self.assertEqual(api_url("https://PLAYER.example.test:443/", origin=True), "https://player.example.test")
        path = export(self.root / "static", "https://music.example.test")
        self.assertEqual({item.name for item in path.iterdir()}, set(ASSETS))
        exported = "".join(item.read_text() for item in path.iterdir())
        self.assertNotIn(self.config["upload_key"], exported)
        self.assertNotIn(self.config["admin_key"], exported)
        self.assertIn('href="./remote.css"', (path / "index.html").read_text())
        result = subprocess.run([sys.executable, "-c", "import sys; sys.modules['gi']=None; import ubuntunes_player.relay"],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_budget_reservations_refunds_and_restart_persistence(self):
        budget = self.publisher.budget
        day = budget.reserve(700000, 1)
        with self.assertRaises(RelayError):
            budget.reserve(700000, 1)
        budget.refund(600000, day)
        loaded = TransferBudget(budget.path)
        self.assertEqual(loaded.data["source"], budget.data["source"])
        self.assertEqual(loaded.data["bytes"], 100000)
        loaded.reserve(5000000, 0)
        self.assertEqual(loaded.data["bytes"], 5100000)

    def test_combined_rate_limit_is_shared_across_parallel_uploads(self):
        budget = self.publisher.budget
        cancel = threading.Event()
        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda _: budget.throttle(65536, 512, cancel), range(3)))
        self.assertGreaterEqual(time.monotonic()-started, .20)

    def test_live_outbound_transport_catalog_upload_and_browser_stream(self):
        try:
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
        except PermissionError:
            self.skipTest("This host does not permit loopback sockets")
        settings = server_settings({**self.config, "port": port, "public_url": f"http://127.0.0.1:{port}"})
        service = RelayHTTPServer(settings, self.config_path)
        thread = threading.Thread(target=service.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        thread.start()
        def close():
            service.disconnect()
            service.shutdown()
            service.server_close()
            service.transcodes.close()
            thread.join(timeout=2)
        self.addCleanup(close)
        self.publisher.transport = RelayTransport(settings["public_url"], settings["upload_key"])
        song = self.track("Live outbound", artist="Relay Band")
        self.publisher.sync_catalog()
        def browser(path, data=None):
            connection = HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                connection.request("GET" if data is None else "POST", path,
                    body=json.dumps(data).encode() if data is not None else None,
                    headers={"Content-Type": "application/json", "Origin": "https://player.example.test"})
                response = connection.getresponse()
                return response.status, dict(response.getheaders()), response.read()
            finally:
                connection.close()
        code, _, raw = browser("/api/login", {"username": "listener", "password": "listener password"})
        self.assertEqual(code, 200, raw)
        media = json.loads(raw)["media_token"]
        with ThreadPoolExecutor(max_workers=1) as user:
            playing = user.submit(browser, f"/stream/{song.id}?media={media}")
            deadline = time.monotonic()+3
            while service.store.statistics()["pending"] == 0 and time.monotonic() < deadline:
                with service.store.changed:
                    service.store.changed.wait(.02)
            abandoned = self.publisher.transport.json("/uplink/poll", {"source": self.publisher.source, "limit": 1})
            self.assertEqual([job["id"] for job in abandoned["jobs"]], [song.id])
            self.publisher.tick()
            self.drain()
            code, headers, body = playing.result(timeout=10)
        self.assertEqual((code, body), (200, Path(song.path).read_bytes()))
        self.assertEqual(headers["Access-Control-Allow-Origin"], "https://player.example.test")
        selected = self.track("Live selection")
        self.publisher.queue_tracks([selected.id])
        self.publisher.tick()
        self.drain()
        self.assertEqual(service.store.statistics()["uploaded"], 2)
        code, _, body = browser(f"/stream/{selected.id}?media={media}")
        self.assertEqual((code, body), (200, Path(selected.path).read_bytes()))
        if shutil.which("ffmpeg"):
            converted = self.track("Live MP3 upload")
            self.publisher.options["relay_upload_mp3"] = True
            self.publisher.queue_tracks([converted.id])
            self.publisher.tick()
            self.drain()
            code, headers, body = browser(f"/stream/{converted.id}?format=mp3&media={media}")
            self.assertEqual((code, headers["Content-Type"]), (200, "audio/mpeg"))
            self.assertTrue(body.startswith(b"ID3"))
            self.assertEqual(service.transcodes.statistics()["files"], 0)
            self.assertEqual(list((self.paths.cache / "relay-upload").iterdir()), [])
