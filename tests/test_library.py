from dataclasses import replace
from pathlib import Path
import shutil
import subprocess
import threading
from unittest.mock import patch

from ubuntunes_player.library import discover, is_audio, scan
from support import Case, wav


class LibraryTests(Case):
    def test_unreadable_drive_is_reported_without_losing_track_identity(self):
        path = wav(self.root / 'drive/music/song.wav')
        folder = path.parent
        scan(self.paths.database, self.paths.cache, [folder])
        identity = self.db.by_path(path).id
        with patch('ubuntunes_player.library.os.access', return_value=False):
            result = scan(self.paths.database, self.paths.cache, [folder])
        self.assertEqual(result.unavailable_folders, (str(folder),))
        self.assertIn('unavailable', result.message())
        self.assertEqual(self.db.track(identity).available, 0)
        scan(self.paths.database, self.paths.cache, [folder])
        self.assertEqual(self.db.by_path(path).id, identity)
        self.assertEqual(self.db.track(identity).available, 1)

    def test_actual_gstreamer_discovery_and_manual_rescan(self):
        folder = self.root / "music"
        path = wav(folder / "Untitled.wav", seconds=.5, rate=48000, channels=1)
        first = scan(self.paths.database, self.paths.cache, [folder])
        self.assertEqual((first.indexed, first.failed), (1, 0))
        track = self.db.by_path(path)
        self.assertAlmostEqual(track.duration_ms, 500, delta=20)
        self.assertEqual((track.sample_rate, track.channels, track.title), (48000, 1, "Untitled"))
        self.assertGreater(track.bitrate, 0)
        self.db.flag(track.id, "liked")
        path.with_suffix(".lrc").write_text("[00:00.00]First line\n")
        cover = folder / "Cover.PNG"
        cover.write_bytes(b"cover fixture")
        second = scan(self.paths.database, self.paths.cache, [folder])
        self.assertEqual((second.indexed, second.unchanged), (0, 1))
        updated = self.db.by_path(path)
        self.assertEqual(updated.id, track.id)
        self.assertEqual(updated.liked, 1)
        self.assertIn("First line", updated.lyrics)
        self.assertEqual(updated.art_path, str(cover))
        cover.unlink()
        path.with_suffix(".lrc").unlink()
        scan(self.paths.database, self.paths.cache, [folder])
        self.assertEqual(self.db.by_path(path).art_path, "")
        self.assertEqual(self.db.by_path(path).lyrics, "")

    def test_hidden_symlink_and_overlapping_roots(self):
        folder = self.root / "music"
        wav(folder / "a.wav")
        wav(folder / "sub/b.wav")
        wav(folder / ".hidden/c.wav")
        wav(folder / ".secret.wav")
        outside = wav(self.root / "elsewhere/linked.wav")
        (folder / "linked.wav").symlink_to(outside)
        (folder / "linked-folder").symlink_to(outside.parent, target_is_directory=True)
        (folder / "not-audio.txt").write_text("text")
        result = scan(self.paths.database, self.paths.cache, [folder, folder / "sub"])
        self.assertEqual((result.indexed, result.unchanged, self.db.count()), (2, 0, 2))
        self.assertTrue(is_audio("test.MP3"))
        self.assertFalse(is_audio("test.pdf"))

    def test_missing_disk_and_restore_preserve_playlist(self):
        folder = self.root / "music"
        path = wav(folder / "a.wav")
        scan(self.paths.database, self.paths.cache, [folder])
        track = self.db.by_path(path)
        playlist = self.db.playlist_save("Keep this")
        self.db.playlist_add(playlist, [track.id])
        self.db.flag(track.id, "starred")
        parked = self.root / "unmounted"
        folder.rename(parked)
        scan(self.paths.database, self.paths.cache, [folder])
        self.assertEqual(self.db.track(track.id).available, 0)
        parked.rename(folder)
        scan(self.paths.database, self.paths.cache, [folder])
        restored = self.db.by_path(path)
        self.assertEqual((restored.id, restored.available, restored.starred), (track.id, 1, 1))
        self.assertEqual(self.db.connection.execute("SELECT track_id FROM playlist_tracks").fetchone()[0], track.id)

    def test_cancel_retains_committed_work_and_no_deletions(self):
        folder = self.root / "music"
        for i in range(4):
            wav(folder / f"{i}.wav")
        cancel = threading.Event()
        calls = []
        def metadata(path, cache, event):
            track = discover(path, cache, event)
            calls.append(path)
            if len(calls) == 2:
                event.set()
            return track
        result = scan(self.paths.database, self.paths.cache, [folder], cancel, metadata=metadata)
        self.assertTrue(result.cancelled)
        self.assertEqual(self.db.count(), 1)
        self.assertEqual(len(list(folder.glob("*.wav"))), 4)

    def test_corrupt_file_is_reported_without_losing_valid_tracks(self):
        folder = self.root / "music"
        wav(folder / "valid.wav")
        (folder / "corrupt.mp3").write_bytes(b"not an audio stream")
        result = scan(self.paths.database, self.paths.cache, [folder])
        self.assertEqual((result.indexed, result.failed), (1, 1))
        self.assertTrue(result.warnings)

    def test_flac_tags_when_encoder_available(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed; WAV discovery is tested separately")
        source = wav(self.root / "source.wav")
        target = self.root / "tagged.flac"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(source),
            "-metadata", "artist=Björk", "-metadata", "album=Debut", "-metadata", "title=Human Behaviour",
            "-metadata", "track=3", "-metadata", "date=1993", str(target)], check=True)
        track = discover(target, self.paths.cache, threading.Event())
        self.assertEqual((track.title, track.artist, track.album, track.track_no, track.year),
                         ("Human Behaviour", "Björk", "Debut", 3, 1993))
