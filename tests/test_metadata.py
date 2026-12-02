from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from types import SimpleNamespace
from unittest.mock import patch
import wave

from ubuntunes_player.database import Database, Query
from ubuntunes_player.library import discover, scan
from ubuntunes_player.metadata import save_metadata, validate_changes, write_tags
from ubuntunes_player.metadata_ui import MetadataEditor
from support import Case, wav


MUTAGEN = importlib.util.find_spec("mutagen") is not None


class MetadataTests(Case):
    def test_library_corrections_update_search_and_albums_without_changing_audio_or_identity(self):
        track = self.track("Untitled", artist="Wrong artist", album="Wrong album")
        before = Path(track.path).read_bytes()
        self.db.flag(track.id, "liked")
        self.db.played(track.id)
        self.db.shuffle_played(track.id)
        playlist = self.db.playlist_save("Keep this")
        self.db.playlist_add(playlist, [track.id])
        self.db.queue_save([track.id, track.id], 1)
        self.db.edit_metadata([track.id], {"title": "Song ' & <new>", "artist": "Avenged Sevenfold",
            "album_artist": "Avenged Sevenfold", "album": "City of Evil", "year": 2005, "track_no": 3})
        updated = self.db.track(track.id)
        self.assertEqual(self.db.ids(Query(search="Avenged Sevenfold")), [track.id])
        self.assertEqual(self.db.collections(False)[0]["album"], "City of Evil")
        self.assertEqual((updated.liked, updated.play_count), (1, 1))
        self.assertEqual(self.db.ids(Query("playlist", playlist=playlist)), [track.id])
        self.assertEqual(self.db.queue(), [track.id, track.id])
        self.assertEqual(self.db.shuffle_history()[0]["track_id"], track.id)
        self.assertEqual(Path(track.path).read_bytes(), before)
        with Database(self.paths.database) as reopened:
            self.assertEqual(reopened.track(track.id), updated)
            self.assertEqual(json.loads(updated.tags)["title"], [updated.title])

    def test_corrections_survive_rescans_and_reset_restores_the_latest_source(self):
        path = wav(self.root / "music/source.wav")
        scan(self.paths.database, self.paths.cache, [path.parent])
        track = self.db.by_path(path)
        self.db.edit_metadata([track.id], {"title": "Corrected title", "artist": "Correct artist", "lyrics": "User lyrics"})
        path.with_suffix(".lrc").write_text("Sidecar lyrics")
        scan(self.paths.database, self.paths.cache, [path.parent])
        self.assertEqual(self.db.track(track.id).title, "Corrected title")
        self.assertEqual(self.db.track(track.id).lyrics, "User lyrics")
        self.assertEqual(self.db.metadata_state(track.id)["source"]["fields"]["title"], "source")
        self.assertEqual(self.db.metadata_state(track.id)["source"]["fields"]["lyrics"], "Sidecar lyrics")
        wav(path, seconds=.25)
        def fresh(path, cache, cancel):
            return replace(discover(path, cache, cancel), title="New file tag", artist="New source artist")
        scan(self.paths.database, self.paths.cache, [path.parent], metadata=fresh)
        self.assertEqual(self.db.track(track.id).title, "Corrected title")
        self.db.reset_metadata([track.id])
        self.assertEqual(self.db.track(track.id).title, "New file tag")
        self.assertEqual(self.db.track(track.id).artist, "New source artist")
        self.assertEqual(self.db.track(track.id).lyrics, "Sidecar lyrics")
        self.assertIsNone(self.db.metadata_state(track.id))

    def test_bulk_editor_changes_only_checked_fields_and_keeps_individual_titles(self):
        tracks = [self.track("One"), self.track("Two")]
        owner = SimpleNamespace(bulk=True, selected_tracks=tracks,
            widgets={"title": SimpleNamespace(get_text=lambda: "Wrong shared title"),
                     "album": SimpleNamespace(get_text=lambda: "New shared album")},
            enabled={"title": SimpleNamespace(get_active=lambda: False), "album": SimpleNamespace(get_active=lambda: True)})
        changes = MetadataEditor.collect(owner)
        self.assertEqual(changes, {"album": "New shared album"})
        self.db.edit_metadata([t.id for t in tracks], changes)
        self.assertEqual([self.db.track(t.id).title for t in tracks], ["One", "Two"])
        self.assertTrue(all(self.db.track(t.id).album == "New shared album" for t in tracks))

    def test_invalid_changes_and_missing_selected_tracks_roll_back_the_batch(self):
        track = self.track()
        for changes in ({"title": ""}, {"track_no": -1}, {"year": True}, {"disc_no": "1.5"},
                        {"mbid": "wrong"}, {"artist": "two\nlines"}, {"liked": 1}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.db.edit_metadata([track.id], changes)
        with self.assertRaises(ValueError):
            self.db.edit_metadata([track.id, 999999], {"title": "Must roll back"})
        self.assertEqual(self.db.track(track.id), track)
        self.assertIsNone(self.db.metadata_state(track.id))

    def test_unchanged_lyrics_with_trailing_newlines_are_not_silently_edited(self):
        track = self.track(lyrics="A line\n\n")
        text_buffer = SimpleNamespace(get_start_iter=lambda: None, get_end_iter=lambda: None,
                                      get_text=lambda *_: track.lyrics)
        owner = SimpleNamespace(bulk=False, selected_tracks=[track], widgets={
            "lyrics": SimpleNamespace(get_buffer=lambda: text_buffer),
            "artist": SimpleNamespace(get_text=lambda: "New artist")})
        self.assertEqual(MetadataEditor.collect(owner), {"artist": "New artist"})
        self.assertEqual(validate_changes({"lyrics": track.lyrics})["lyrics"], track.lyrics)

    def test_unmounted_library_can_be_edited_and_reset_without_tag_dependencies(self):
        track = self.track()
        Path(track.path).unlink()
        with patch.dict(sys.modules, {"mutagen": None}):
            result = save_metadata(self.paths.database, [track.id, track.id], {"artist": "Fixed"})
            self.assertEqual(result.saved, (track.id,))
            save_metadata(self.paths.database, [track.id], {}, reset=True)
        self.assertEqual(self.db.track(track.id).artist, track.artist)

    def test_backups_exports_and_cascade_include_metadata_corrections(self):
        track = self.track()
        self.db.edit_metadata([track.id], {"genre": "New genre"})
        backup = self.root / "backup.sqlite3"
        self.db.backup(backup)
        with Database(backup) as restored:
            self.assertEqual(restored.metadata_state(track.id), self.db.metadata_state(track.id))
            restored.reset_metadata([track.id])
            self.assertEqual(restored.track(track.id).genre, track.genre)
        sql = self.root / "export.sql"
        self.db.export_mysql(sql)
        self.assertIn("INSERT INTO `metadata_overrides`", sql.read_text())
        with self.db.connection:
            self.db.connection.execute("DELETE FROM tracks WHERE id=?", (track.id,))
        self.assertIsNone(self.db.metadata_state(track.id))

    def test_album_correction_clears_stale_online_art_and_keeps_local_art(self):
        online = self.track("Online", album="Wrong", art_path=str(self.paths.cache / "cover-old.img"))
        local = self.track("Local", album="Wrong", art_path=str(self.root / "music/cover.jpg"))
        self.db.edit_metadata([online.id, local.id], {"album": "Correct"})
        self.assertEqual(self.db.track(online.id).art_path, "")
        self.assertEqual(self.db.track(local.id).art_path, local.art_path)

    def test_concurrent_indexing_and_correction_do_not_lose_the_correction(self):
        track = self.track()
        barrier = threading.Barrier(2)
        def indexing():
            with Database(self.paths.database) as db:
                barrier.wait()
                for index in range(8):
                    db.upsert(replace(track, title=f"Source {index}"))
        def editing():
            with Database(self.paths.database) as db:
                barrier.wait()
                db.edit_metadata([track.id], {"title": "User correction"})
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(indexing), pool.submit(editing)]
            for future in futures:
                future.result(timeout=5)
        self.assertEqual(self.db.track(track.id).title, "User correction")
        self.db.reset_metadata([track.id])
        self.assertEqual(self.db.track(track.id).title, "Source 7")

    def test_file_write_failure_keeps_original_audio_and_reports_the_track(self):
        if not MUTAGEN:
            self.skipTest("Optional Mutagen is unavailable")
        track = self.track()
        original = Path(track.path).read_bytes()
        with patch("ubuntunes_player.metadata._write_file", side_effect=OSError("No space left")):
            result = save_metadata(self.paths.database, [track.id], {"title": "New"}, write_files=True)
        self.assertEqual(result.saved, ())
        self.assertIn("No space left", result.errors[0][1])
        self.assertEqual(Path(track.path).read_bytes(), original)
        self.assertEqual(self.db.track(track.id).title, track.title)
        self.assertEqual(list(Path(track.path).parent.glob(".ubuntunes-tags-*")), [])

    def test_missing_mutagen_and_cancel_leave_files_and_library_untouched(self):
        track = self.track()
        original = Path(track.path).read_bytes()
        with patch.dict(sys.modules, {"mutagen": None}), self.assertRaisesRegex(ValueError, "Mutagen"):
            write_tags(track.path, {"title": "New"})
        cancel = threading.Event()
        cancel.set()
        result = save_metadata(self.paths.database, [track.id], {"title": "New"}, cancel=cancel)
        self.assertEqual(result.saved, ())
        self.assertEqual(Path(track.path).read_bytes(), original)
        self.assertEqual(self.db.track(track.id).title, track.title)

    def test_cancel_during_tag_work_does_not_publish_the_temporary_file(self):
        if not MUTAGEN:
            self.skipTest("Optional Mutagen is unavailable")
        track = self.track()
        original = Path(track.path).read_bytes()
        cancel = threading.Event()
        with patch("ubuntunes_player.metadata._write_file", side_effect=lambda *_: cancel.set()):
            result = save_metadata(self.paths.database, [track.id], {"title": "New"}, write_files=True, cancel=cancel)
        self.assertEqual(result.saved, ())
        self.assertEqual(Path(track.path).read_bytes(), original)
        self.assertEqual(list(Path(track.path).parent.glob(".ubuntunes-tags-*")), [])

    def test_wav_file_tags_preserve_pcm_pictures_and_counts(self):
        if not MUTAGEN:
            self.skipTest("Optional Mutagen is unavailable")
        from mutagen.wave import WAVE
        from mutagen.id3 import APIC, TRCK
        track = self.track()
        audio = WAVE(track.path)
        audio.add_tags()
        audio.tags.add(APIC(encoding=3, mime="image/png", type=3, desc="cover", data=b"picture fixture"))
        audio.tags.add(TRCK(encoding=3, text=["1/12"]))
        audio.save()
        with wave.open(track.path, "rb") as source:
            original_pcm = source.readframes(source.getnframes())
        self.db.availability(track.id, False)
        result = save_metadata(self.paths.database, [track.id], {"title": "Updated", "artist": "Björk",
            "album_artist": "Band", "album": "New album", "track_no": 3, "year": 2001, "lyrics": "Words\nNext line"}, write_files=True)
        self.assertEqual(result.errors, ())
        audio = WAVE(track.path)
        self.assertEqual(str(audio.tags["TIT2"]), "Updated")
        self.assertEqual(str(audio.tags["TRCK"]), "3/12")
        self.assertEqual(audio.tags.getall("APIC")[0].data, b"picture fixture")
        with wave.open(track.path, "rb") as source:
            self.assertEqual(source.readframes(source.getnframes()), original_pcm)
        self.assertEqual(self.db.track(track.id).title, "Updated")
        self.assertEqual(self.db.track(track.id).available, 1)
        self.assertEqual(self.db.metadata_state(track.id)["values"]["title"], "Updated")
        scan(self.paths.database, self.paths.cache, [Path(track.path).parent])
        self.assertEqual(self.db.track(track.id).title, "Updated")
        self.db.reset_metadata([track.id])
        self.assertEqual(self.db.track(track.id).title, "Updated")

    def test_common_file_formats_preserve_decoded_audio_when_tags_change(self):
        if not MUTAGEN or not shutil.which("ffmpeg"):
            self.skipTest("Optional Mutagen and FFmpeg are needed for tag integration fixtures")
        import mutagen
        source = wav(self.root / "source.wav", seconds=.25)
        formats = (("flac", []), ("mp3", []), ("m4a", []), ("ogg", []), ("opus", []), ("aiff", []))
        for extension, options in formats:
            with self.subTest(extension=extension):
                path = self.root / ("fixture."+extension)
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(source), *options, str(path)], check=True, capture_output=True)
                def decoded_digest():
                    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "md5", "-"],
                                          capture_output=True, check=True).stdout
                original = decoded_digest()
                write_tags(path, {"title": "Corrected", "artist": "Artist", "album": "Album", "album_artist": "Album Artist",
                    "genre": "Rock", "year": 2026, "track_no": 2, "disc_no": 1,
                    "mbid": "00000000-1111-2222-3333-444444444444", "lyrics": "Words"})
                self.assertEqual(decoded_digest(), original)
                self.assertIsNotNone(mutagen.File(path).tags)
                discovered = discover(path, self.paths.cache, threading.Event())
                self.assertEqual((discovered.title, discovered.artist, discovered.album), ("Corrected", "Artist", "Album"))
