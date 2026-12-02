from dataclasses import replace
from pathlib import Path
import sqlite3

from ubuntunes_player.database import Database, Query
from support import Case


class DatabaseTests(Case):
    def test_original_c_schema_and_all_data_survive(self):
        path = self.root / "existing.sqlite3"
        with sqlite3.connect(path) as legacy:
            legacy.executescript((Path(__file__).parent / "fixtures/legacy_v1.sql").read_text())
        with Database(path) as db:
            track = db.track(42)
            self.assertEqual((track.title, track.liked, track.starred, track.play_count, track.added),
                             ("Before the rewrite", 1, 1, 7, 123456))
            self.assertEqual(db.ids(Query("playlist", playlist=5)), [42])
            self.assertEqual(db.queue(), [42, 42])
            self.assertEqual(db.queue_index(), 1)
            self.assertEqual(db.statistics()["launches"], 9)
            db.upsert(replace(track, title="Updated metadata", mtime=999))
            self.assertEqual(db.track(42).liked, 1)
            self.assertEqual(db.track(42).play_count, 7)

    def test_unicode_search_and_parameterized_values(self):
        one = self.track("Straße", artist="Björk", album="O'Brien; DROP TABLE tracks;")
        self.track("Another", artist="Elsewhere")
        self.assertEqual(self.db.ids(Query(search="STRASSE")), [one.id])
        self.assertEqual(self.db.ids(Query(search="BJÖRK")), [one.id])
        self.assertEqual(self.db.ids(Query(search="DROP TABLE tracks")), [one.id])
        self.assertEqual(self.db.count(), 2)

    def test_metadata_upsert_preserves_flags_counts_and_identity(self):
        track = self.track()
        self.db.flag(track.id, "liked")
        self.db.flag(track.id, "starred")
        self.db.played(track.id)
        updated_id = self.db.upsert(replace(track, title="New title", mtime=1))
        updated = self.db.track(updated_id)
        self.assertEqual(updated_id, track.id)
        self.assertEqual((updated.title, updated.liked, updated.starred, updated.play_count), ("New title", 1, 1, 1))
        self.db.availability(track.id, False)
        self.assertEqual(self.db.track(track.id).available, 0)
        self.assertEqual(self.db.ids(Query("liked")), [track.id])

    def test_playlist_order_removal_duplicates_and_cascade(self):
        ids = [self.track(str(n)).id for n in range(4)]
        playlist = self.db.playlist_save("A mix")
        self.db.playlist_add(playlist, ids+[ids[0]])
        self.assertEqual(self.db.ids(Query("playlist", playlist=playlist)), ids)
        self.db.playlist_remove(playlist, [ids[1]])
        self.db.playlist_move(playlist, ids[3], -1)
        self.assertEqual(self.db.ids(Query("playlist", playlist=playlist)), [ids[0], ids[3], ids[2]])
        self.db.playlist_save("Renamed", playlist)
        self.assertEqual(self.db.playlists()[0]["name"], "Renamed")
        self.db.playlist_delete(playlist)
        self.assertEqual(self.db.connection.execute("SELECT COUNT(*) FROM playlist_tracks").fetchone()[0], 0)
        self.assertEqual(self.db.count(), 4)

    def test_queue_duplicate_entries_are_preserved(self):
        ids = [self.track(str(n)).id for n in range(2)]
        queue = [ids[0], ids[1], ids[0]]
        self.db.queue_save(queue, 2)
        self.assertEqual(self.db.queue(), queue)
        self.assertEqual(self.db.queue_index(), 2)
        self.assertEqual(self.db.ids(Query("queue")), queue)

    def test_online_art_updates_only_matching_missing_covers_and_noops(self):
        a = self.track("A", album="Tagged", album_artist="Band")
        b = self.track("B", album="Tagged", album_artist="Band")
        c = self.track("C", album="Tagged", album_artist="Other")
        local = self.track("D", album="Tagged", album_artist="Band", art_path="/local.png")
        self.assertEqual(self.db.set_art(a, "/cover.img"), 2)
        self.assertEqual(self.db.set_art(a, "/cover.img"), 0)
        self.assertEqual(self.db.track(b.id).art_path, "/cover.img")
        self.assertEqual(self.db.track(c.id).art_path, "")
        self.assertEqual(self.db.track(local.id).art_path, "/local.png")
        unknown = self.track("E")
        other = self.track("F")
        self.assertEqual(self.db.set_art(unknown, "/unknown.img"), 1)
        self.assertEqual(self.db.track(other.id).art_path, "")

    def test_consistent_backup_and_complete_mysql_export(self):
        song = self.track("Quotes ' and ☃")
        playlist = self.db.playlist_save("Late night")
        self.db.playlist_add(playlist, [song.id])
        self.db.queue_save([song.id], 0)
        self.db.usage("launches")
        backup = self.root / "backup.sqlite3"
        self.db.backup(backup)
        with Database(backup) as copied:
            self.assertEqual(copied.track(song.id), self.db.track(song.id))
            self.assertEqual(copied.queue(), [song.id])
        export = self.root / "export.sql"
        self.db.export_mysql(export)
        text = export.read_text()
        for table in ("tracks", "playlists", "playlist_tracks", "queue", "state", "usage"):
            self.assertIn(f"CREATE TABLE `{table}`", text)
            self.assertIn(f"INSERT INTO `{table}`", text)
        self.assertIn(song.title.encode().hex(), text)
        self.assertTrue(text.endswith("COMMIT;\n"))
        with self.assertRaises(ValueError):
            self.db.backup(self.paths.database)
        alias = self.root / "database-alias"
        alias.symlink_to(self.paths.database)
        with self.assertRaises(ValueError):
            self.db.export_mysql(alias)

    def test_usage_reset_and_future_database_rejection(self):
        song = self.track()
        self.db.played(song.id)
        self.db.usage("listened_seconds", 12)
        self.assertEqual(self.db.statistics()["listened_seconds"], 12)
        self.db.reset_usage()
        self.assertEqual(self.db.track(song.id).play_count, 0)
        self.assertNotIn("plays", self.db.statistics())
        future = self.root / "future.sqlite3"
        with sqlite3.connect(future) as db:
            db.execute("PRAGMA user_version=99")
        with self.assertRaisesRegex(ValueError, "newer version"):
            Database(future)

    def test_shuffle_history_is_bounded_persistent_exported_and_independent_of_stats(self):
        songs = [self.track(str(n)) for n in range(3)]
        played = [songs[n%3].id for n in range(127)]
        for track_id in played:
            self.db.shuffle_played(track_id)
        self.assertEqual([r["track_id"] for r in self.db.shuffle_history()], played[-100:])
        with Database(self.paths.database) as reopened:
            records = reopened.shuffle_history()
            self.assertEqual(len(records), 100)
            self.assertTrue(all(r["played_at"] > 0 and r["title"] for r in records))
        self.db.reset_usage()
        self.assertEqual(len(self.db.shuffle_history()), 100)
        backup = self.root / "history-backup.sqlite3"
        self.db.backup(backup)
        with Database(backup) as restored:
            self.assertEqual(restored.shuffle_history(), self.db.shuffle_history())
        export = self.root / "history.sql"
        self.db.export_mysql(export)
        self.assertIn("INSERT INTO `shuffle_history`", export.read_text())
        self.db.clear_shuffle_history()
        self.assertEqual(self.db.shuffle_history(), [])
        self.assertEqual(self.db.count(), 3)
