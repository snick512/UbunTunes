"""Exercise the relay API and publisher with memory transports and loopback TCP."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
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
from ubuntunes_player.transcode import TranscodeCache
from ubuntunes_player.web_export import ASSETS, export
from support import Case
from test_remote import MemorySocket


class RelayTests(Case):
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
            active=True, cancel=threading.Event(), server_port=8770, hostnames={"localhost"},
            allowed_origins={"https://player.example.test"}, public_authorities={"music.example.test"},
            settings=self.config, config_path=self.config_path, store=self.store)
        self.server.counter = lambda key: _HTTPServer.counter(self.server, key)
        def refresh():
            self.server.access.update(relay_options(self.config, self.store.theme()), False)
        def configure():
            self.server.allowed_origins = set(self.config["allowed_origins"])
            self.transcodes.configure(relay_options(self.config))
            refresh()
        self.server.refresh_theme, self.server.configure = refresh, configure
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

    def test_global_upload_slots_and_full_sync_quota_preserve_previous_copies(self):
        songs = [self.track("song"+str(index)) for index in range(8)]
        self.publisher.sync_catalog()
        self.config["upload_slots"] = 2
        first = self.store.heartbeat(self.publisher.source, True, 3)
        second = self.store.heartbeat(self.publisher.source, True, 3)
        self.assertEqual(len(first["jobs"]), 2)
        self.assertEqual(len(second["jobs"]), 0, "Repeated polls must not exceed global parallel slots")
        self.config["storage_mb"] = 1  # A small fixture quota exercises the same admission logic.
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
            self.publisher.tick()
            self.drain()
            code, headers, body = playing.result(timeout=10)
        self.assertEqual((code, body), (200, Path(song.path).read_bytes()))
        self.assertEqual(headers["Access-Control-Allow-Origin"], "https://player.example.test")
