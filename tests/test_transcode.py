from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from ubuntunes_player.config import normalize
from ubuntunes_player.library import Cancelled
from ubuntunes_player.transcode import TranscodeCache, TranscodeError
from support import Case


class TranscodeTests(Case):
    def setUp(self):
        super().setUp()
        self.cache = TranscodeCache(self.paths.cache / "transcoded")
        self.cache.configure(self.settings.data)
        self.addCleanup(self.finish)

    def finish(self):
        self.cache.close()
        self.cache.executor.shutdown(wait=True)

    def read(self, track, cancel=None):
        with self.cache.lease(track, cancel) as handle:
            return handle.read()

    def require_ffmpeg(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("Real conversion checks need FFmpeg and FFprobe")

    def test_transcode_preferences_validation_and_defaults(self):
        self.assertEqual(self.settings.data["remote_transcode_mode"], "auto")
        self.assertEqual(self.settings.data["remote_transcode_cache_mb"], 1024)
        self.assertEqual(self.settings.data["remote_transcode_cache_days"], 30)
        for change in ({"remote_transcode_mode": "h264"}, {"remote_transcode_cache_mb": True},
                       {"remote_transcode_cache_mb": 63}, {"remote_transcode_cache_mb": 102401},
                       {"remote_transcode_cache_mb": 128.5}, {"remote_transcode_cache_days": -1},
                       {"remote_transcode_cache_days": True}, {"remote_transcode_cache_days": 3651}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                normalize(change)
        self.assertEqual(normalize({"remote_transcode_cache_days": 0})["remote_transcode_cache_days"], 0)

    def test_real_wav_flac_ogg_opus_and_aac_become_seekable_mp3_without_editing_sources(self):
        self.require_ffmpeg()
        wave = self.track("source")
        fixtures = [("flac", "flac"), ("ogg", "libvorbis"), ("opus", "libopus"), ("m4a", "aac"), ("aac", "aac")]
        tracks = [wave]
        for extension, codec in fixtures:
            path = self.root / ("fixture."+extension)
            result = subprocess.run([self.cache.ffmpeg, "-nostdin", "-v", "error", "-y", "-i", wave.path,
                "-c:a", codec, str(path)], capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            from dataclasses import replace
            tracks.append(replace(wave, path=str(path)))
        for track in tracks:
            with self.subTest(path=Path(track.path).suffix):
                original = hashlib.sha256(Path(track.path).read_bytes()).hexdigest()
                body = self.read(track)
                self.assertTrue(body.startswith(b"ID3"))
                received = self.root / "received.mp3"
                received.write_bytes(body)
                result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,sample_rate,channels:format=duration",
                    "-of", "json", str(received)], capture_output=True, text=True, check=True, timeout=10)
                record = json.loads(result.stdout)
                self.assertEqual(record["streams"][0], {"codec_name": "mp3", "sample_rate": "44100", "channels": 2})
                self.assertTrue(.8 < float(record["format"]["duration"]) < 1.5)
                self.assertEqual(hashlib.sha256(Path(track.path).read_bytes()).hexdigest(), original)
        self.assertEqual(self.cache.statistics()["files"], len(tracks))
        self.assertFalse(list(self.cache.directory.glob("*.part")))

    def test_cache_reuse_coalesces_concurrent_encodes_and_source_changes_invalidate(self):
        self.require_ffmpeg()
        song = self.track()
        entered, release = threading.Event(), threading.Event()
        encode = self.cache._encode
        def delayed(*args):
            entered.set()
            if not release.wait(3):
                raise TranscodeError("Fixture did not release its encoder")
            return encode(*args)
        with patch.object(self.cache, "_encode", side_effect=delayed) as calls:
            with ThreadPoolExecutor(max_workers=8) as requests:
                pending = [requests.submit(self.read, song) for _ in range(8)]
                self.assertTrue(entered.wait(2))
                release.set()
                bodies = [request.result(timeout=5) for request in pending]
            self.assertEqual(calls.call_count, 1)
        self.assertTrue(all(body == bodies[0] for body in bodies))
        with patch.object(self.cache, "_encode", wraps=encode) as calls:
            self.assertEqual(self.read(song), bodies[0])
            self.assertEqual(calls.call_count, 0)
            info = Path(song.path).stat()
            os.utime(song.path, ns=(info.st_atime_ns, info.st_mtime_ns+1))
            self.read(song)
            self.assertEqual(calls.call_count, 1)

    def test_lru_size_expiry_and_clear_only_remove_our_idle_files(self):
        self.cache.directory.mkdir()
        now = time.time()
        paths = []
        for index in range(3):
            path = self.cache.directory / (f"{index:064x}.mp3")
            with path.open("wb") as handle:
                handle.truncate(32*1024**2)
            os.utime(path, (now-900+index*100, now-900+index*100))
            paths.append(path)
        self.cache.limit = 64*1024**2
        self.cache.prune()
        self.assertFalse(paths[0].exists())
        self.assertTrue(paths[1].exists() and paths[2].exists())
        self.assertLessEqual(self.cache.statistics()["bytes"], self.cache.limit)
        os.utime(paths[1], (now-2*86400, now-2*86400))
        self.cache.days = 0
        self.cache.prune()
        self.assertTrue(paths[1].exists())
        self.cache.days = 1
        self.cache.prune()
        self.assertFalse(paths[1].exists())
        note = self.cache.directory / "keep.txt"
        note.write_text("keep")
        partial = self.cache.directory / ("."+"a"*64+".orphan.part")
        partial.write_bytes(b"interrupted output")
        self.assertEqual(self.cache.clear(), 1)
        self.assertFalse(paths[2].exists() or partial.exists())
        self.assertEqual(note.read_text(), "keep")

    def test_clear_keeps_an_open_stream_readable_and_removes_it_after_release(self):
        self.require_ffmpeg()
        song = self.track()
        with self.cache.lease(song) as handle:
            self.assertEqual(self.cache.clear(), 0)
            self.assertTrue(handle.read().startswith(b"ID3"))
            self.assertEqual(self.cache.statistics()["files"], 1)
        self.assertEqual(self.cache.statistics()["files"], 0)
        self.assertTrue(Path(song.path).exists())

    def test_missing_ffmpeg_disabled_conversion_corruption_and_low_disk_space_are_actionable(self):
        song = self.track()
        self.cache.ffmpeg = None
        with self.assertRaisesRegex(TranscodeError, "Install FFmpeg"):
            self.read(song)
        self.cache.configure({**self.settings.data, "remote_transcode_mode": "original"})
        with self.assertRaisesRegex(TranscodeError, "disabled"):
            self.read(song)
        self.require_ffmpeg()
        self.cache.configure(self.settings.data)
        with patch("ubuntunes_player.transcode.shutil.disk_usage", return_value=SimpleNamespace(free=0)):
            with self.assertRaisesRegex(TranscodeError, "free disk space"):
                self.read(song)
        Path(song.path).write_bytes(b"not valid audio")
        with self.assertRaisesRegex(TranscodeError, "could not convert"):
            self.read(song)
        self.assertFalse(list(self.cache.directory.glob("*.part")))

    def test_cancellation_terminates_ffmpeg_and_removes_partial_outputs(self):
        song = self.track()
        self.cache.ffmpeg = "/fixture/ffmpeg"
        entered = threading.Event()
        class Process:
            terminated = False
            returncode = None
            def poll(self):
                return self.returncode
            def terminate(self):
                self.terminated = True
                self.returncode = -15
            def wait(self, timeout=None):
                return self.returncode
        process = Process()
        def start(*args, **kwargs):
            entered.set()
            return process
        with patch("ubuntunes_player.transcode.subprocess.Popen", side_effect=start):
            with ThreadPoolExecutor(max_workers=1) as requests:
                result = requests.submit(self.read, song)
                self.assertTrue(entered.wait(2))
                self.cache.cancel_jobs()
                with self.assertRaises(Cancelled):
                    result.result(timeout=3)
        self.assertTrue(process.terminated)
        self.assertFalse(list(self.cache.directory.glob("*.part")))
        self.assertEqual(self.cache.statistics()["files"], 0)

    def test_missing_symlink_and_special_sources_are_rejected(self):
        song = self.track()
        path = Path(song.path)
        path.unlink()
        with self.assertRaisesRegex(TranscodeError, "unavailable"):
            self.read(song)
        secret = self.root / "settings.json"
        secret.write_text("private")
        path.symlink_to(secret)
        with self.assertRaisesRegex(TranscodeError, "unavailable"):
            self.read(song)
        path.unlink()
        os.mkfifo(path)
        with self.assertRaisesRegex(TranscodeError, "unavailable"):
            self.read(song)
