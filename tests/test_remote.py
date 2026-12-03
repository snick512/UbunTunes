"""Exercise the real HTTP listener against isolated SQLite and audio fixtures."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from http.client import HTTPConnection, HTTPResponse, IncompleteRead
import io
import json
import socket
import shutil
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import patch

from ubuntunes_player.appearance import palette
from ubuntunes_player.config import Settings, normalize
from ubuntunes_player.database import Database, Query, Track
from ubuntunes_player.preferences import Preferences
from ubuntunes_player.providers import Providers, cache_key
from ubuntunes_player.remote import RemoteServer, _Handler, _HTTPServer
from ubuntunes_player.remote_auth import hash_password, verify_password
from support import Case
from ubuntunes_player.remote_preload import Preloader


PASSWORD = "  music 密碼 !  "
PASSWORD_HASH = hash_password(PASSWORD)


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


class MemorySocket:
    """Transport HTTP bytes through the actual request handler without sockets."""
    def __init__(self, data, port=8765):
        self.input = io.BytesIO(data)
        self.output = io.BytesIO()
        self.port = port

    def makefile(self, *_):
        return self.input

    def sendall(self, data):
        self.output.write(data)

    def getsockname(self):
        return "127.0.0.1", self.port


class MemoryListener:
    """Only replace the listener; all handlers, SQLite reads and counters are real."""
    counter = _HTTPServer.counter

    def __init__(self, address, database, access, providers=None, transcodes=None):
        self.server_port = address[1]
        self.database, self.access = database, access
        self.active = True
        self.providers = providers
        self.transcodes = transcodes
        self.cancel = threading.Event()
        self.hostnames = {"localhost"}
        self.stopped = threading.Event()
        self.preloader = Preloader()

    def serve_forever(self, **_):
        self.stopped.wait()

    def disconnect(self):
        self.active = False
        self.cancel.set()
        self.preloader.close()

    def shutdown(self):
        self.stopped.set()

    def server_close(self):
        self.preloader.close()
        self.preloader.executor.shutdown(wait=True, cancel_futures=True)


class RemoteSettingsTests(Case):
    def test_disabled_server_never_opens_a_listener(self):
        remote = RemoteServer(self.paths.database)
        with patch("ubuntunes_player.remote._HTTPServer") as listener:
            remote.configure(self.settings.data)
            listener.assert_not_called()
        self.assertFalse(remote.running)
        self.assertEqual(remote.error, "")

    def test_defaults_and_validation(self):
        defaults = normalize({})
        self.assertFalse(defaults["remote_enabled"])
        self.assertFalse(defaults["remote_auth_enabled"])
        self.assertEqual(defaults["remote_port"], 8765)
        for change in ({"remote_enabled": 1}, {"remote_auth_enabled": "yes"}, {"remote_port": True},
                       {"remote_port": 0}, {"remote_port": 1023}, {"remote_port": 65536},
                       {"remote_port": 1234.5}, {"remote_port": "8765"}, {"remote_username": []},
                       {"remote_username": "user\n"}, {"remote_username": " user"},
                       {"remote_password_hash": "plaintext"}, {"remote_auth_enabled": True},
                       {"remote_auth_enabled": True, "remote_username": "listener"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                normalize(change)
        self.assertEqual(normalize({"remote_port": 65535})["remote_port"], 65535)

    def test_salted_passwords_roundtrip_without_saving_plaintext(self):
        self.assertTrue(verify_password(PASSWORD, PASSWORD_HASH))
        self.assertFalse(verify_password(PASSWORD.strip(), PASSWORD_HASH))
        self.assertFalse(verify_password("wrong", PASSWORD_HASH))
        self.assertFalse(verify_password(PASSWORD, "bad hash"))
        self.assertNotEqual(hash_password(PASSWORD), PASSWORD_HASH)
        self.settings.data.update(remote_auth_enabled=True, remote_username="listener", remote_password_hash=PASSWORD_HASH)
        self.settings.save()
        self.assertNotIn(PASSWORD, self.paths.settings.read_text())
        self.assertEqual(Settings(self.paths.settings).data["remote_password_hash"], PASSWORD_HASH)

    def test_preferences_keep_saved_password_when_empty_and_hash_replacement(self):
        self.settings.data.update(remote_username="listener", remote_password_hash=PASSWORD_HASH)
        buffer = SimpleNamespace(get_start_iter=lambda: None, get_end_iter=lambda: None, get_text=lambda *_: "")
        owner = SimpleNamespace(draft=deepcopy(self.settings.data), app=SimpleNamespace(settings=self.settings),
            fields={}, folders=SimpleNamespace(get_buffer=lambda: buffer), reset_columns_pending=False,
            remote_password=SimpleNamespace(get_text=lambda: ""))
        self.assertEqual(Preferences.collect(owner)["remote_password_hash"], PASSWORD_HASH)
        owner.remote_password.get_text = lambda: "new password"
        result = Preferences.collect(owner)
        self.assertTrue(verify_password("new password", result["remote_password_hash"]))
        self.assertNotIn("new password", json.dumps(result))


class RemoteRequestTests(Case):
    def setUp(self):
        super().setUp()
        listener = patch("ubuntunes_player.remote._HTTPServer", MemoryListener)
        listener.start()
        self.addCleanup(listener.stop)
        self.options = normalize({"remote_enabled": True, "remote_port": 8765})
        self.remote = RemoteServer(self.paths.database, host="127.0.0.1", providers=Providers(self.paths.cache))
        self.addCleanup(self.remote.close)
        self.remote.configure(self.options)
        self.assertTrue(self.remote.running, self.remote.error)

    def test_listener_reconfiguration_failure_retry_disable_and_session_reset(self):
        if not isinstance(self.remote.server, MemoryListener):
            self.skipTest("The socket suite separately exercises real bind failures")
        self.protect()
        self.login()
        previous = self.remote.server
        self.options["remote_port"] = 8766
        with patch("ubuntunes_player.remote._HTTPServer", side_effect=OSError(98, "Address already in use")):
            self.remote.configure(self.options)
        self.assertFalse(previous.active)
        self.assertFalse(self.remote.running)
        self.assertIn("8766", self.remote.error)
        self.assertIn("already in use", self.remote.error)
        self.assertFalse(self.remote.access.sessions)
        self.remote.configure(self.options)
        self.assertTrue(self.remote.running)
        self.assertFalse(self.remote.error)
        self.options["remote_enabled"] = False
        self.remote.configure(self.options)
        self.assertFalse(self.remote.running)
        self.assertFalse(self.remote.urls)
        self.assertIsNone(self.remote.thread)

    def request(self, path, *, method="GET", data=None, cookie=None, headers=None):
        request_headers = {"Host": f"127.0.0.1:{self.options['remote_port']}", **(headers or {})}
        if cookie:
            request_headers["Cookie"] = cookie
        body = b""
        if data is not None:
            body = json.dumps(data).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
            request_headers["Content-Length"] = str(len(body))
        raw = f"{method} {path} HTTP/1.0\r\n"+"".join(f"{key}: {value}\r\n" for key, value in request_headers.items())+"\r\n"
        connection = MemorySocket(raw.encode()+body, self.options["remote_port"])
        _Handler(connection, ("127.0.0.1", 12345), self.remote.server)
        with HTTPResponse(MemorySocket(connection.output.getvalue()), method=method) as response:
            response.begin()
            return response.status, dict(response.getheaders()), response.read()

    def get_json(self, path, **kwargs):
        status, _, body = self.request(path, **kwargs)
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def protect(self):
        self.options.update(remote_auth_enabled=True, remote_username="listener", remote_password_hash=PASSWORD_HASH)
        self.remote.configure(self.options)

    def login(self):
        status, headers, body = self.request("/api/login", method="POST", data={"username": "listener", "password": PASSWORD})
        self.assertEqual(status, 200, body)
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])
        return headers["Set-Cookie"].split(";")[0]

    def test_public_shell_and_theme_expose_only_appearance(self):
        self.protect()
        self.options.update(theme="light", background_color="#f8e7ef", accent_color="#aabbcc", font_family="DejaVu Sans", font_size=15)
        self.remote.configure(self.options)
        for path in ("/", "/remote.css", "/playback.js", "/remote.js"):
            status, headers, body = self.request(path)
            self.assertEqual(status, 200)
            self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertTrue(body)
        theme = self.get_json("/api/theme")
        self.assertEqual(theme["bg"], "#f8e7ef")
        self.assertEqual(theme["accent"], "#aabbcc")
        self.assertEqual(theme["font_size"], 15)
        self.assertTrue(theme["light"])
        self.assertEqual(set(theme), set(palette(self.options)) | {"font_family", "font_size", "lyrics_enabled", "transcode_mode", "transcode_available", "preload_enabled", "preload_tracks"})
        self.assertNotIn(PASSWORD_HASH, json.dumps(theme))
        self.assertEqual(self.get_json("/api/session"), {"login_required": True, "authenticated": False, "password_change": False})

    def test_web_password_change_persists_native_settings_and_revokes_sessions(self):
        self.protect()
        self.settings.save(self.options)
        self.remote.settings_path = self.paths.settings
        self.remote.server.password_writer = self.remote._save_password
        cookie = self.login()
        other = self.login()
        status, _, _ = self.request("/api/password", method="POST", cookie=cookie,
            data={"current_password": PASSWORD, "new_password": "new native password"})
        self.assertEqual(status, 200)
        saved = Settings(self.paths.settings).data
        self.assertTrue(verify_password("new native password", saved["remote_password_hash"]))
        self.assertEqual(self.request("/api/tracks", cookie=other)[0], 401)
        self.assertEqual(self.request("/api/tracks", cookie=cookie)[0], 401)
        self.assertNotIn("new native password", self.paths.settings.read_text())
        self.assertEqual(self.get_json("/api/session"), {"login_required": True, "authenticated": False, "password_change": True})

    def test_search_flags_playlist_order_and_exact_album_editions_without_paths(self):
        first = self.track("Straße <&>", artist="Björk", album="Album")
        second = self.track("Other", artist="Björk", album="Album")
        edition = self.db.upsert(Track(path=str(self.root / "other-edition/Other.wav"), title="Other edition", artist="Björk", album="Album"))
        self.db.flag(first.id, "liked")
        self.db.flag(second.id, "starred")
        playlist = self.db.playlist_save("Night <mix>")
        self.db.playlist_add(playlist, [second.id, first.id])
        result = self.get_json("/api/tracks?search=STRASSE")
        self.assertEqual([track["id"] for track in result["tracks"]], [first.id])
        self.assertNotIn("path", result["tracks"][0])
        self.assertNotIn(str(self.root), json.dumps(result))
        self.assertEqual(self.get_json("/api/tracks?view=liked")["tracks"][0]["id"], first.id)
        self.assertEqual(self.get_json("/api/tracks?view=starred")["tracks"][0]["id"], second.id)
        result = self.get_json(f"/api/tracks?view=playlist&playlist={playlist}")
        self.assertEqual([track["id"] for track in result["tracks"]], [second.id, first.id])
        key = Query.for_album(first).album_key
        result = self.get_json("/api/tracks?view=album&album_key="+key)
        self.assertEqual({track["id"] for track in result["tracks"]}, {first.id, second.id})
        self.assertNotIn(edition, [track["id"] for track in result["tracks"]])
        self.assertEqual(self.get_json("/api/playlists")["playlists"], [{"id": playlist, "name": "Night <mix>"}])
        result = self.get_json("/api/tracks?limit=1&offset=1")
        self.assertEqual((len(result["tracks"]), result["total"], result["offset"]), (1, 3, 1))
        self.assertEqual(self.get_json(f"/api/queue?view=playlist&playlist={playlist}")["ids"], [second.id, first.id])
        self.assertEqual(set(self.get_json("/api/queue?view=album&album_key="+key)["ids"]), {first.id, second.id})
        self.assertEqual(self.get_json("/api/track/"+str(first.id)), self.get_json("/api/tracks?view=liked")["tracks"][0])

    def test_queue_snapshot_includes_songs_beyond_the_visible_page_without_paths(self):
        ids = [self.db.upsert(Track(path=str(self.root / f"music/track-{index}.wav"), title=f"Song {index:04}"))
               for index in range(230)]
        self.assertEqual(len(self.get_json("/api/tracks")["tracks"]), 100)
        self.assertEqual(self.get_json("/api/queue")["ids"], ids)
        self.assertEqual(self.db.queue(), [], "Browser shuffle must not change the desktop queue")

    def test_lyrics_clean_local_text_and_hide_missing_instrumental_or_disabled_lyrics(self):
        song = self.track(lyrics="[ar:Artist]\n[00:01.00]First line\n[00:02.00]Second <line>")
        self.assertEqual(self.get_json(f"/api/lyrics/{song.id}"),
                         {"track_id": song.id, "lyrics": "First line\nSecond <line>"})
        for raw in ("", "Instrumental", "[00:02.00]", "No lyrics found."):
            self.db.upsert(replace(song, lyrics=raw))
            self.assertEqual(self.get_json(f"/api/lyrics/{song.id}")["lyrics"], "")
        self.db.upsert(song)
        self.options["show_lyrics"] = False
        self.remote.configure(self.options)
        self.assertEqual(self.get_json(f"/api/lyrics/{song.id}")["lyrics"], "")
        self.assertFalse(self.get_json("/api/theme")["lyrics_enabled"])

    def test_lyrics_reuse_cache_and_online_preference_without_artwork_requests(self):
        song = self.track(artist="Band", album="Album")
        key = cache_key(song.artist, song.album, song.title, song.duration_ms, self.options["lyrics_url"])
        cached = self.paths.cache / f"lyrics-v2-{key}.json"
        cached.write_text(json.dumps({"syncedLyrics": "[00:01.00]Cached line"}))
        with patch.object(self.remote.providers.client, "get") as get:
            self.assertEqual(self.get_json(f"/api/lyrics/{song.id}")["lyrics"], "Cached line")
            get.assert_not_called()
        cached.unlink()
        self.options.update(online_lyrics=True, online_artwork=True, contact="fixture@example.invalid")
        self.remote.configure(self.options)
        with patch.object(self.remote.providers.client, "get", return_value=b'{"plainLyrics":"Fetched line"}') as get:
            self.assertEqual(self.get_json(f"/api/lyrics/{song.id}")["lyrics"], "Fetched line")
            self.assertEqual(get.call_count, 1)
            self.assertTrue(get.call_args.args[0].startswith(self.options["lyrics_url"]+"?"))
        cached.unlink()
        with patch.object(self.remote.providers.client, "get", side_effect=OSError("Fixture failure")):
            for path in self.paths.cache.glob("lyrics-request-*.json"):
                path.unlink()
            self.assertEqual(self.get_json(f"/api/lyrics/{song.id}")["lyrics"], "")

    def test_stream_head_ranges_suffixes_and_invalid_ranges(self):
        song = self.track()
        expected = self.root.joinpath(song.path).read_bytes()
        size = len(expected)
        status, headers, body = self.request(f"/stream/{song.id}")
        self.assertEqual((status, body), (200, expected))
        self.assertEqual(headers["Content-Type"], "audio/wav")
        self.assertEqual(headers["Accept-Ranges"], "bytes")
        status, headers, body = self.request(f"/stream/{song.id}", method="HEAD")
        self.assertEqual((status, body, int(headers["Content-Length"])), (200, b"", size))
        for requested, start, end in (("bytes=0-19", 0, 19), ("bytes=44-", 44, size-1),
                                     ("bytes=-20", size-20, size-1), (f"bytes={size-2}-{size+100}", size-2, size-1),
                                     (f"bytes=-{size+100}", 0, size-1)):
            with self.subTest(requested=requested):
                status, headers, body = self.request(f"/stream/{song.id}", headers={"Range": requested})
                self.assertEqual((status, body), (206, expected[start:end+1]))
                self.assertEqual(headers["Content-Range"], f"bytes {start}-{end}/{size}")
        for requested in (f"bytes={size}-", "bytes=-0", "bytes=5-3", "bytes=", "bytes=0-2,4-6", "items=0-1"):
            with self.subTest(requested=requested):
                status, headers, body = self.request(f"/stream/{song.id}", headers={"Range": requested})
                self.assertEqual((status, body), (416, b""))
                self.assertEqual(headers["Content-Range"], f"bytes */{size}")

    def test_transcoded_audio_has_safari_probe_ranges_head_and_reuses_its_copy(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("Transcoded HTTP checks need FFmpeg")
        song = self.track()
        with patch.object(self.remote.transcodes, "_encode", wraps=self.remote.transcodes._encode) as encode:
            status, headers, body = self.request(f"/stream/{song.id}?format=mp3")
            self.assertEqual(status, 200, body)
            self.assertEqual(headers["Content-Type"], "audio/mpeg")
            self.assertTrue(body.startswith(b"ID3"))
            self.assertEqual(headers["Accept-Ranges"], "bytes")
            for value, start, end in (("bytes=0-1", 0, 1), ("bytes=100-299", 100, 299),
                                      ("bytes=-16", len(body)-16, len(body)-1)):
                code, fields, data = self.request(f"/stream/{song.id}?format=mp3", headers={"Range": value})
                self.assertEqual((code, data), (206, body[start:end+1]))
                self.assertEqual(fields["Content-Range"], f"bytes {start}-{end}/{len(body)}")
            code, fields, data = self.request(f"/stream/{song.id}?format=mp3", method="HEAD")
            self.assertEqual((code, int(fields["Content-Length"]), data), (200, len(body), b""))
            self.assertEqual(encode.call_count, 1)
        self.assertEqual(self.db.queue(), [])
        self.assertEqual(self.db.track(song.id).play_count, 0)

    def test_conversion_login_modes_missing_ffmpeg_and_errors(self):
        song = self.track()
        self.protect()
        with patch.object(self.remote.transcodes, "_encode") as encode:
            self.assertEqual(self.request(f"/stream/{song.id}?format=mp3")[0], 401)
            self.assertEqual(self.request(f"/api/stream-error/{song.id}")[0], 401)
            encode.assert_not_called()
        cookie = self.login()
        self.options["remote_transcode_mode"] = "original"
        self.remote.configure(self.options)
        self.assertEqual(self.request(f"/stream/{song.id}", cookie=cookie)[0], 200)
        self.assertEqual(self.request(f"/stream/{song.id}?format=mp3", cookie=cookie)[0], 503)
        self.assertIn("disabled", self.get_json(f"/api/stream-error/{song.id}", cookie=cookie)["error"])
        self.options["remote_transcode_mode"] = "auto"
        self.remote.configure(self.options)
        self.remote.transcodes.ffmpeg = None
        code, _, body = self.request(f"/stream/{song.id}?format=mp3", cookie=cookie)
        self.assertEqual(code, 503)
        self.assertIn("Install FFmpeg", json.loads(body)["error"])
        self.assertEqual(self.request(f"/stream/{song.id}", cookie=cookie)[0], 200)
        self.assertEqual(self.request(f"/stream/{song.id}?format=unknown", cookie=cookie)[0], 400)

    def test_login_logout_expiry_and_credential_rotation_protect_all_media(self):
        song = self.track()
        self.protect()
        for path in ("/api/tracks", "/api/playlists", "/api/queue", f"/api/track/{song.id}",
                     f"/api/lyrics/{song.id}", f"/stream/{song.id}", f"/art/{song.id}"):
            self.assertEqual(self.request(path)[0], 401)
        self.assertEqual(self.request(f"/stream/{song.id}", method="HEAD")[0], 401)
        self.assertEqual(self.request("/api/tracks", cookie="ubuntunes_remote=guessed")[0], 401)
        self.assertEqual(self.request("/api/login", method="POST", data={"username": "listener", "password": "wrong"})[0], 401)
        cookie = self.login()
        self.assertEqual(self.request(f"/stream/{song.id}", cookie=cookie)[0], 200)
        self.assertTrue(self.get_json("/api/session", cookie=cookie)["authenticated"])
        self.options["accent"] = "blue"
        self.remote.configure(self.options)
        self.assertEqual(self.request("/api/tracks", cookie=cookie)[0], 200, "Appearance changes must preserve sessions")
        self.assertEqual(self.request("/api/logout", method="POST", data={}, cookie=cookie)[0], 200)
        self.assertEqual(self.request("/api/tracks", cookie=cookie)[0], 401)
        cookie = self.login()
        with self.remote.access.lock:
            self.remote.access.sessions[cookie.split("=", 1)[1]] = 0
        self.assertEqual(self.request("/api/tracks", cookie=cookie)[0], 401)
        cookie = self.login()
        self.options["remote_username"] = "renamed"
        self.remote.configure(self.options)
        self.assertEqual(self.request("/api/tracks", cookie=cookie)[0], 401)

    def test_login_attempts_are_rate_limited_and_cross_origin_requests_are_rejected(self):
        self.protect()
        self.assertEqual(self.request("/api/login", method="POST", data={"username": "listener", "password": PASSWORD},
                                     headers={"Origin": "https://elsewhere.invalid"})[0], 403)
        self.assertEqual(self.request("/api/tracks", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.request("/api/theme", headers={"Host": f"elsewhere.invalid:{self.options['remote_port']}"})[0], 403)
        for _ in range(12):
            self.assertEqual(self.request("/api/login", method="POST", data={"username": "listener", "password": "wrong"})[0], 401)
        status, headers, _ = self.request("/api/login", method="POST", data={"username": "listener", "password": PASSWORD})
        self.assertEqual(status, 429)
        self.assertEqual(headers["Retry-After"], "60")

    def test_arbitrary_paths_symlinks_devices_and_nonimage_art_are_not_served(self):
        song = self.track()
        secret = self.root / "settings.json"
        secret.write_text("secret settings")
        path = self.root / "music/song.wav"
        path.unlink()
        path.symlink_to(secret)
        self.assertEqual(self.request(f"/stream/{song.id}")[0], 404)
        for raw in ("/../../settings.json", "/%2e%2e/settings.json", "/settings.json", "/stream/999999", "/stream/1?path=/etc/passwd"):
            self.assertEqual(self.request(raw)[0], 404)
        invalid = self.db.upsert(Track(path=str(secret), title="not audio"))
        self.assertEqual(self.request(f"/stream/{invalid}")[0], 404)
        fake = self.root / "cover.svg"
        fake.write_text("<svg><script>alert(1)</script></svg>")
        self.db.upsert(replace(song, art_path=str(fake)))
        self.assertEqual(self.request(f"/art/{song.id}")[0], 404)
        fifo = self.root / "pipe.wav"
        import os
        os.mkfifo(fifo)
        fifo_id = self.db.upsert(Track(path=str(fifo), title="pipe"))
        self.assertEqual(self.request(f"/stream/{fifo_id}")[0], 404)

    def test_artwork_missing_files_and_reconnected_drive(self):
        song = self.track()
        image = self.root / "cover.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\nfixture image")
        self.db.upsert(replace(song, art_path=str(image)))
        status, headers, body = self.request(f"/art/{song.id}")
        self.assertEqual((status, body, headers["Content-Type"]), (200, image.read_bytes(), "image/png"))
        self.db.availability(song.id, False)
        self.assertEqual(self.request(f"/stream/{song.id}")[0], 200, "Reconnected files must play despite cached availability")
        self.root.joinpath(song.path).unlink()
        self.assertEqual(self.request(f"/stream/{song.id}")[0], 404)

    def test_concurrent_requests_use_separate_connections_and_preserve_desktop_queue(self):
        song = self.track()
        self.db.queue_save([song.id], 0)
        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = list(pool.map(lambda _: self.request(f"/stream/{song.id}", headers={"Range": "bytes=0-43"}), range(16)))
        self.assertTrue(all(status == 206 and len(body) == 44 for status, _, body in responses))
        self.assertEqual(self.db.queue(), [song.id])
        self.assertEqual(self.db.track(song.id).play_count, 0)
        self.assertEqual(self.db.shuffle_history(), [])
        self.assertEqual(self.db.statistics()["remote_streams"], 16)
        before = self.db.statistics()["remote_streams"]
        self.options["record_usage"] = False
        self.remote.configure(self.options)
        self.request("/")
        self.request(f"/stream/{song.id}")
        self.assertEqual(self.db.statistics()["remote_streams"], before)
        self.assertNotIn("remote_visits", self.db.statistics())

    def test_invalid_parameters_and_readonly_database(self):
        for params in ("limit=201", "limit=0", "offset=-1", "view=unknown", "playlist=9223372036854775808"):
            with self.subTest(params=params):
                self.assertEqual(self.request("/api/tracks?"+params)[0], 400)
        song = self.track()
        with Database(self.paths.database, read_only=True) as db:
            self.assertEqual(db.track(song.id).title, song.title)
            with self.assertRaises(sqlite3.OperationalError):
                db.flag(song.id, "liked")


class RemoteSocketTests(RemoteRequestTests):
    """Repeat the request checks over real TCP when the host permits listeners."""
    def setUp(self):
        Case.setUp(self)
        try:
            port = free_port()
        except PermissionError:
            self.skipTest("This environment does not permit network sockets")
        self.options = normalize({"remote_enabled": True, "remote_port": port})
        self.remote = RemoteServer(self.paths.database, host="127.0.0.1", providers=Providers(self.paths.cache))
        self.addCleanup(self.remote.close)
        self.remote.configure(self.options)
        self.assertTrue(self.remote.running, self.remote.error)

    def request(self, path, *, method="GET", data=None, cookie=None, headers=None):
        connection = HTTPConnection("127.0.0.1", self.options["remote_port"], timeout=5)
        request_headers = {**(headers or {})}
        if cookie:
            request_headers["Cookie"] = cookie
        body = None
        if data is not None:
            body = json.dumps(data).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        try:
            connection.request(method, path, body=body, headers=request_headers)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def test_port_changes_disable_and_bind_failures_leave_no_old_listener(self):
        old_port = self.options["remote_port"]
        self.options["remote_port"] = free_port()
        self.remote.configure(self.options)
        self.assertEqual(self.request("/api/tracks")[0], 200)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", old_port), timeout=1)
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            running_port = self.options["remote_port"]
            self.options["remote_port"] = occupied.getsockname()[1]
            self.remote.configure(self.options)
            self.assertFalse(self.remote.running)
            self.assertIn(str(self.options["remote_port"]), self.remote.error)
            with self.assertRaises(OSError):
                socket.create_connection(("127.0.0.1", running_port), timeout=1)
        self.remote.configure(self.options)
        self.assertTrue(self.remote.running)
        self.assertEqual(self.remote.error, "")
        self.options["remote_enabled"] = False
        self.remote.configure(self.options)
        self.assertFalse(self.remote.running)
        self.assertFalse(self.remote.urls)
        self.assertFalse(self.remote.thread)

    def test_stop_disconnects_in_progress_streams(self):
        path = self.root / "large.wav"
        with path.open("wb") as handle:
            handle.truncate(64*1024*1024)
        song_id = self.db.upsert(Track(path=str(path), title="large stream"))
        connection = HTTPConnection("127.0.0.1", self.options["remote_port"], timeout=5)
        self.addCleanup(connection.close)
        connection.request("GET", f"/stream/{song_id}")
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.remote.stop()
        try:
            received = response.read()
        except IncompleteRead as error:
            received = error.partial
        self.assertLess(len(received), 64*1024*1024)

