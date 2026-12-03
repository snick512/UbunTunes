"""Desktop MP3 preparation, relay playback and deletion of every upload copy."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
from unittest.mock import patch

from ubuntunes_player.database import Database
from ubuntunes_player.config import normalize
from ubuntunes_player.library import Cancelled
from ubuntunes_player.relay_protocol import catalog_record
from ubuntunes_player.relay_store import StoreError
from ubuntunes_player.relay_transport import RelayError
from ubuntunes_player.transcode import temporary_mp3
from support import wav
from test_relay import RelayCase


class RelayUploadTests(RelayCase):
    def require_encoder(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("MP3 upload checks need FFmpeg and FFprobe")

    def assert_no_upload_copies(self):
        directory = self.paths.cache / "relay-upload"
        self.assertEqual(list(directory.iterdir()) if directory.exists() else [], [])

    def uploaded(self, track):
        with Database(self.store.database, read_only=True) as db:
            return db.track(track.id)

    def test_pre_upload_conversion_is_optional_validated_and_saved(self):
        self.assertFalse(normalize({})["relay_upload_mp3"])
        for value in (1, "true", None, []):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize({"relay_upload_mp3": value})
        self.settings.save({"relay_upload_mp3": True})
        self.assertTrue(self.settings.reload()["relay_upload_mp3"])

    def test_mp3_is_prepared_before_upload_and_served_directly_with_correct_metadata(self):
        self.require_encoder()
        song = self.track("Space saver", artist="The Band", album="The Album")
        original = Path(song.path).read_bytes()
        self.publisher.options["relay_upload_mp3"] = True
        self.publisher.sync_catalog()
        login, _ = self.login()
        with ThreadPoolExecutor(max_workers=1) as browser:
            # The pending request starts with WAV metadata and must return MP3 MIME.
            response = browser.submit(self.request, f"/stream/{song.id}?media={login['media_token']}")
            deadline = time.monotonic()+3
            while self.store.statistics()["pending"] == 0 and time.monotonic() < deadline:
                with self.store.changed:
                    self.store.changed.wait(.02)
            self.publisher.tick()
            self.drain()
            code, headers, body = response.result(timeout=10)
        self.assertEqual((code, headers["Content-Type"]), (200, "audio/mpeg"))
        self.assertTrue(body.startswith(b"ID3"))
        self.assertLess(len(body), len(original))
        self.assertEqual(self.publisher.budget.used(), len(body))
        self.assertEqual(Path(song.path).read_bytes(), original)
        self.assert_no_upload_copies()
        remote = self.uploaded(song)
        self.assertEqual((Path(remote.path).suffix, remote.filetype, remote.size), (".mp3", "mp3", len(body)))
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,bit_rate",
            "-of", "json", remote.path], capture_output=True, text=True, timeout=10, check=True)
        self.assertEqual(json.loads(probe.stdout)["streams"][0], {"codec_name": "mp3", "bit_rate": "192000"})
        self.transcodes.ffmpeg = None
        code, headers, again = self.request(f"/stream/{song.id}?format=mp3&media={login['media_token']}")
        self.assertEqual((code, again), (200, body), "An uploaded MP3 must not need a relay encoder or another copy")
        self.assertEqual(self.transcodes.statistics()["files"], 0)
        code, headers, probe_bytes = self.request(f"/stream/{song.id}?media={login['media_token']}", headers={"Range": "bytes=0-1"})
        self.assertEqual((code, headers["Content-Type"], probe_bytes), (206, "audio/mpeg", body[:2]))
        self.db.flag(song.id, "liked")
        self.publisher.sync_catalog()
        refreshed = self.uploaded(song)
        self.assertEqual((refreshed.path, refreshed.size, refreshed.liked), (remote.path, len(body), 1))
        code, _, raw = self.request(f"/api/track/{song.id}", key=login["token"])
        metadata = json.loads(raw)
        self.assertEqual((metadata["title"], metadata["artist"], metadata["mime_type"]), (song.title, song.artist, "audio/mpeg"))

    def test_existing_mp3_is_sent_unchanged_even_when_the_desktop_encoder_is_unavailable(self):
        self.require_encoder()
        wave = self.track("Keep MP3")
        path = Path(wave.path).with_suffix(".MP3")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", wave.path,
            "-c:a", "libmp3lame", "-b:a", "320k", str(path)], capture_output=True, timeout=15, check=True)
        identity = self.db.upsert(replace(wave, id=0, path=str(path), size=path.stat().st_size))
        song = self.db.track(identity)
        original = path.read_bytes()
        self.publisher.options["relay_upload_mp3"] = True
        self.publisher.queue_tracks([song.id])
        with patch("ubuntunes_player.transcode.shutil.which", return_value=None), patch(
                "ubuntunes_player.relay_client.temporary_mp3", side_effect=AssertionError("MP3 must not be re-encoded")):
            self.publisher.tick()
            self.drain()
        self.assertEqual(Path(self.uploaded(song).path).read_bytes(), original)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(self.publisher.budget.used(), len(original))
        self.assert_no_upload_copies()

    def test_flac_ogg_and_aac_sources_arrive_as_192_kbps_mp3(self):
        self.require_encoder()
        wave = self.track("Other formats")
        self.publisher.options["relay_upload_mp3"] = True
        for extension, codec in (("flac", "flac"), ("ogg", "libvorbis"), ("m4a", "aac")):
            with self.subTest(extension=extension):
                path = Path(wave.path).with_suffix("."+extension)
                subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", wave.path,
                    "-c:a", codec, str(path)], capture_output=True, timeout=15, check=True)
                original = path.read_bytes()
                identity = self.db.upsert(replace(wave, id=0, path=str(path), size=len(original)))
                song = self.db.track(identity)
                self.publisher.queue_tracks([song.id])
                self.publisher.tick()
                self.drain()
                remote = self.uploaded(song)
                probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,bit_rate",
                    "-of", "json", remote.path], capture_output=True, text=True, timeout=10, check=True)
                self.assertEqual(json.loads(probe.stdout)["streams"][0], {"codec_name": "mp3", "bit_rate": "192000"})
                self.assertEqual(Path(remote.path).suffix, ".mp3")
                self.assertEqual(path.read_bytes(), original)
                self.assert_no_upload_copies()

    def test_source_modification_during_preparation_discards_the_temporary_copy(self):
        self.require_encoder()
        song = self.track()
        self.publisher.options["relay_upload_mp3"] = True
        self.publisher.queue_tracks([song.id])
        from contextlib import contextmanager
        @contextmanager
        def changed(*args, **kwargs):
            with temporary_mp3(*args, **kwargs) as handle:
                with open(song.path, "ab") as original:
                    original.write(b"changed by another process")
                yield handle
        with patch("ubuntunes_player.relay_client.temporary_mp3", side_effect=changed):
            self.publisher.tick()
            self.drain()
        self.assertEqual(self.transport.uploads, 0)
        self.assertEqual(self.publisher.budget.used(), 0)
        self.assertIn("changed during conversion", self.publisher.last_error)
        self.assert_no_upload_copies()

    def test_file_and_daily_limits_apply_to_the_converted_copy(self):
        self.require_encoder()
        song = self.track("Large original")
        wav(song.path, seconds=8)
        source = Path(song.path)
        self.db.upsert(replace(song, size=source.stat().st_size))
        original = source.read_bytes()
        self.assertGreater(len(original), 1024**2)
        self.publisher.options.update(relay_upload_mp3=True, relay_max_upload_mb=1, relay_daily_mb=1)
        self.config["max_upload_mb"] = 1
        self.publisher.queue_tracks([song.id])
        self.publisher.tick()
        self.drain()
        remote = self.uploaded(song)
        self.assertEqual(remote.filetype, "mp3")
        self.assertLess(remote.size, 1024**2)
        self.assertEqual(self.publisher.budget.used(), remote.size)
        self.assertEqual(source.read_bytes(), original)
        self.assert_no_upload_copies()

    def test_oversized_mp3_is_stopped_without_uploading_or_leaving_partial_files(self):
        self.require_encoder()
        song = self.track("Long original")
        wav(song.path, seconds=60)
        self.db.upsert(replace(song, size=Path(song.path).stat().st_size))
        self.publisher.options.update(relay_upload_mp3=True, relay_max_upload_mb=1)
        self.publisher.queue_tracks([song.id])
        self.publisher.tick()
        self.drain()
        self.assertEqual(self.transport.uploads, 0)
        self.assertEqual(self.publisher.budget.used(), 0)
        self.assertIn("converted MP3 exceeds", self.publisher.last_error)
        self.assert_no_upload_copies()

    def test_upload_failure_and_cancellation_delete_the_mp3_and_refund_unsent_bytes(self):
        self.require_encoder()
        song = self.track()
        self.publisher.options["relay_upload_mp3"] = True
        for cancelled in (False, True):
            with self.subTest(cancelled=cancelled):
                self.publisher.queue_tracks([song.id])
                before = self.publisher.budget.used()
                def interrupted(path, handle, length, headers, before_chunk):
                    copies = list((self.paths.cache / "relay-upload").glob("*/*.mp3"))
                    self.assertEqual(len(copies), 1, "The copy must exist while it is being sent")
                    self.assertEqual(headers["X-UbunTunes-Audio-Format"], "mp3-192k")
                    if cancelled:
                        raise Cancelled("Upload cancelled")
                    block = handle.read(4096)
                    before_chunk(len(block), 0)
                    error = RelayError("Connection lost")
                    error.sent = len(block)
                    raise error
                with patch.object(self.transport, "upload", side_effect=interrupted):
                    self.publisher.tick()
                    self.drain()
                self.assert_no_upload_copies()
                self.assertEqual(self.publisher.budget.used()-before, 0 if cancelled else 4096)
                self.assertEqual(self.store.statistics()["uploaded"], 0)

    def test_missing_encoder_and_failed_conversion_never_fall_back_to_an_original_upload(self):
        song = self.track("Broken original")
        self.publisher.options["relay_upload_mp3"] = True
        self.publisher.queue_tracks([song.id])
        with patch("ubuntunes_player.transcode.shutil.which", return_value=None):
            self.publisher.tick()
            self.drain()
        self.assertIn("Install FFmpeg on the desktop", self.publisher.last_error)
        self.assertEqual(self.transport.uploads, 0)
        self.assert_no_upload_copies()
        if not shutil.which("ffmpeg"):
            return
        Path(song.path).write_bytes(b"invalid audio")
        self.db.upsert(replace(song, size=13))
        self.publisher.queue_tracks([song.id])
        self.publisher.tick()
        self.drain()
        self.assertIn("FFmpeg could not convert", self.publisher.last_error)
        self.assertEqual(self.transport.uploads, 0)
        self.assertEqual(self.publisher.budget.used(), 0)
        self.assert_no_upload_copies()

    def test_source_changes_and_disabling_conversion_keep_remote_paths_consistent(self):
        self.require_encoder()
        song = self.track()
        self.publisher.options["relay_upload_mp3"] = True
        self.publisher.queue_tracks([song.id])
        self.publisher.tick()
        self.drain()
        old = Path(self.uploaded(song).path)
        wav(song.path, seconds=2)
        self.db.upsert(replace(song, size=Path(song.path).stat().st_size))
        self.publisher.queue_tracks([song.id])
        self.publisher.tick()
        self.drain()
        current = Path(self.uploaded(song).path)
        self.assertFalse(old.exists())
        self.assertNotEqual(current, old)
        self.assertEqual(current.suffix, ".mp3")
        self.publisher.options["relay_upload_mp3"] = False
        self.publisher.sync_catalog()
        self.assertEqual(self.uploaded(song).path, str(current), "A setting change must preserve existing remote copies")
        self.store.prune(clear=True)
        self.publisher.queue_tracks([song.id])
        self.publisher.tick()
        self.drain()
        remote = self.uploaded(song)
        self.assertEqual(Path(remote.path).suffix, ".wav")
        self.assertEqual(Path(remote.path).read_bytes(), Path(song.path).read_bytes())
        self.assert_no_upload_copies()

    def test_server_rejects_invalid_conversion_headers_and_non_mp3_bodies(self):
        song = self.track()
        self.publisher.sync_catalog()
        revision = catalog_record(song)["revision"]
        for kind, audio_format, body in (("audio", "aac", b"ID3junk"), ("art", "mp3-192k", b"ID3junk"),
                                          ("audio", "mp3-192k", b"not an MP3")):
            with self.subTest(kind=kind, audio_format=audio_format), self.assertRaises(StoreError):
                self.store.receive(song.id, kind, revision, io.BytesIO(body), len(body), audio_format=audio_format)
        with self.assertRaises(StoreError) as error:
            self.store.receive(song.id, "audio", revision, io.BytesIO(b"ID3junk"), 7)
        self.assertEqual(error.exception.status, 409, "Original uploads must retain their source-size validation")
        self.assertEqual(self.store.statistics()["uploaded"], 0)
        self.assertFalse(list(self.store.directory.glob("media/*/.upload-*")))

    def test_older_relays_report_the_required_mp3_upload_update(self):
        self.publisher.options["relay_upload_mp3"] = True
        original = self.transport.json
        def legacy(path, data=None):
            result = original(path, data)
            result.pop("mp3_upload", None)
            return result
        with patch.object(self.transport, "json", side_effect=legacy), self.assertRaisesRegex(RelayError, "Update the remote"):
            self.publisher.tick()
        self.assert_no_upload_copies()

    def test_cancelling_the_encoder_removes_its_partial_temporary_output(self):
        song = self.track()
        entered, cancel = threading.Event(), threading.Event()
        class Process:
            returncode = None
            def poll(self):
                return self.returncode
            def terminate(self):
                self.returncode = -15
            def wait(self, timeout=None):
                return self.returncode
        process = Process()
        def start(command, **kwargs):
            Path(command[-1]).write_bytes(b"partial MP3")
            entered.set()
            return process
        def convert():
            with open(song.path, "rb") as source:
                with temporary_mp3(source, self.paths.cache / "relay-upload", cancel, 1024**2):
                    self.fail("Cancelled encoding must not reach upload")
        with patch("ubuntunes_player.transcode.shutil.which", return_value="/fixture/ffmpeg"), patch(
                "ubuntunes_player.transcode.subprocess.Popen", side_effect=start), ThreadPoolExecutor(max_workers=1) as worker:
            result = worker.submit(convert)
            self.assertTrue(entered.wait(2))
            cancel.set()
            with self.assertRaises(Cancelled):
                result.result(timeout=3)
        self.assertEqual(process.returncode, -15)
        self.assert_no_upload_copies()
