"""Bounded upcoming-song preparation and listener password changes."""
import json
import shutil
import stat
import threading
import time

from ubuntunes_player.config import normalize
from ubuntunes_player.remote_auth import verify_password
from test_relay import RelayCase


class PreloadTests(RelayCase):
    client = "browser-plan-0123456789"

    def plan(self, token, tracks, current=None):
        return self.request("/api/prefetch", method="POST", key=token,
            data={"client": self.client, "current": current, "tracks": tracks})

    def ready(self, count):
        deadline = time.monotonic()+5
        while time.monotonic() < deadline:
            with self.server.preloader.lock:
                if sum(job.state == "ready" for job in self.server.preloader.jobs.values()) == count:
                    return
            self.server.cancel.wait(.02)
        self.fail("Upcoming songs did not finish preparing")

    def test_upcoming_uploads_follow_the_plan_and_release_after_playback(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("Prepared audio check needs FFmpeg")
        earlier = self.track("Second in plan")
        upcoming = self.track("First in plan")
        self.publisher.options["relay_upload_mp3"] = True
        self.publisher.sync_catalog()
        login, _ = self.login()
        entries = [{"id": upcoming.id, "format": "mp3"}, {"id": earlier.id, "format": "mp3"}]
        self.assertEqual(self.plan(login["token"], entries)[0], 200)
        deadline = time.monotonic()+2
        while self.store.statistics()["pending"] < 2 and time.monotonic() < deadline:
            self.server.cancel.wait(.02)
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.store.status(upcoming.id)["state"], "ready", "The closest upcoming song must upload first")
        self.publisher.tick()
        self.drain()
        self.ready(2)
        self.assertEqual(list((self.paths.cache / "relay-upload").iterdir()), [])
        self.assertEqual(self.transcodes.statistics()["files"], 0, "Desktop-prepared MP3 must not be encoded twice")
        self.plan(login["token"], [entries[1]], current=upcoming.id)
        self.assertEqual(len(self.server.preloader.jobs), 2, "The playing prepared song stays available for seeking")
        self.plan(login["token"], [], current=earlier.id)
        self.assertEqual(len(self.server.preloader.jobs), 1)
        self.plan(login["token"], [])
        self.server.preloader.executor.shutdown(wait=True)
        self.assertEqual(self.server.preloader.jobs, {})
        self.assertEqual(self.store.pins, {})
        self.assertEqual(self.store.statistics()["uploaded"], 2, "Releasing buffers must preserve the remote music library")

    def test_new_relay_conversion_cache_is_discarded_after_the_prepared_song_is_released(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("Prepared audio check needs FFmpeg")
        song = self.track()
        self.publisher.sync_catalog()
        login, _ = self.login()
        self.plan(login["token"], [{"id": song.id, "format": "mp3"}])
        deadline = time.monotonic()+2
        while not self.store.statistics()["pending"] and time.monotonic() < deadline:
            self.server.cancel.wait(.02)
        self.publisher.tick()
        self.drain()
        self.ready(1)
        self.assertEqual(self.transcodes.statistics()["files"], 1)
        self.plan(login["token"], [])
        self.assertEqual(self.transcodes.statistics()["files"], 0)
        self.assertEqual(self.store.pins, {})

    def test_expired_plans_cancel_unstarted_uploads_and_manual_requests_survive(self):
        songs = [self.track("pending"+str(index)) for index in range(2)]
        self.publisher.sync_catalog()
        login, _ = self.login()
        self.plan(login["token"], [{"id": song.id, "format": "original"} for song in songs])
        deadline = time.monotonic()+2
        while self.store.statistics()["pending"] < 2 and time.monotonic() < deadline:
            self.server.cancel.wait(.02)
        self.store.request(songs[0].id)
        with self.server.preloader.lock:
            for owner, (_, keys) in list(self.server.preloader.plans.items()):
                self.server.preloader.plans[owner] = 0, keys
            self.server.preloader._prune()
        self.server.preloader.executor.shutdown(wait=True)
        with self.store.db() as db:
            rows = db.execute("SELECT track_id,priority FROM relay_requests").fetchall()
        self.assertEqual([(row[0], row[1]) for row in rows], [(songs[0].id, 0)])

    def test_preload_is_authenticated_bounded_and_respects_disabled_settings(self):
        song = self.track()
        self.publisher.sync_catalog()
        self.assertEqual(self.plan(None, [{"id": song.id, "format": "original"}])[0], 401)
        login, _ = self.login()
        self.assertEqual(self.plan(login["token"], [{"id": song.id, "format": "original"}]*3)[0], 400)
        self.publisher.options["remote_preload_enabled"] = False
        self.publisher.sync_catalog()
        self.assertEqual(self.plan(login["token"], [{"id": song.id, "format": "original"}])[0], 200)
        self.assertEqual(self.server.preloader.jobs, {})
        for values in ({"remote_preload_enabled": 1}, {"remote_preload_tracks": 0}, {"remote_preload_tracks": 6}):
            with self.assertRaises(ValueError):
                normalize(values)

    def test_web_password_change_checks_the_current_password_and_revokes_old_grants(self):
        self.publisher.sync_catalog()
        login, cookie = self.login()
        second, _ = self.login()
        session = json.loads(self.request("/api/session", key=login["token"])[2])
        self.assertTrue(session["password_change"])
        before = self.config_path.read_bytes()
        data = {"current_password": "wrong password", "new_password": "new browser password"}
        self.assertEqual(self.request("/api/password", method="POST", data=data, key=login["token"])[0], 400)
        self.assertEqual(self.config_path.read_bytes(), before)
        data["current_password"] = "listener password"
        self.assertEqual(self.request("/api/password", method="POST", data=data, key=self.config["upload_key"])[0], 401)
        code, _, body = self.request("/api/password", method="POST", data=data, key=login["token"])
        self.assertEqual(code, 200, body)
        self.assertTrue(verify_password("new browser password", json.loads(self.config_path.read_text())["password_hash"]))
        self.assertNotIn("new browser password", self.config_path.read_text())
        self.assertEqual(stat.S_IMODE(self.config_path.stat().st_mode), 0o600)
        for token in (login["token"], second["token"]):
            self.assertEqual(self.request("/api/tracks", key=token)[0], 401)
        self.assertFalse(self.server.access.authorized_media(login["media_token"]))
        code, _, _ = self.request("/api/login", method="POST", data={"username": "listener", "password": "new browser password"})
        self.assertEqual(code, 200)

    def test_password_change_is_hidden_and_cannot_enable_auth_when_login_is_disabled(self):
        self.config["login_required"] = False
        self.server.configure()
        session = json.loads(self.request("/api/session")[2])
        self.assertFalse(session["password_change"])
        before = self.config_path.read_bytes()
        code, _, _ = self.request("/api/password", method="POST", data={"current_password": "", "new_password": "should not enable"})
        self.assertEqual(code, 404)
        self.assertEqual(self.config_path.read_bytes(), before)
        self.assertFalse(self.config["login_required"])

    def test_password_changes_are_rate_limited_and_preserve_external_config_edits(self):
        login, _ = self.login()
        data = {"current_password": "incorrect", "new_password": "another password"}
        for _ in range(14):
            code, _, _ = self.request("/api/password", method="POST", data=data, key=login["token"])
        self.assertEqual(code, 429)
        self.server.access.attempts.clear()
        disk = json.loads(self.config_path.read_text())
        disk["storage_mb"] += 64
        self.config_path.write_text(json.dumps(disk))
        data["current_password"] = "listener password"
        code, _, _ = self.request("/api/password", method="POST", data=data, key=login["token"])
        self.assertEqual(code, 409)
        self.assertEqual(json.loads(self.config_path.read_text()), disk)
