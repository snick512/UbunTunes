from dataclasses import replace
import json
import os
from pathlib import Path
import sqlite3
import stat
from unittest.mock import patch

from ubuntunes_player.config import Paths, Settings
from ubuntunes_player.database import Database, Query
from support import Case


class ProfileMigrationTests(Case):
    def destination(self, name="new"):
        return Paths(self.root/name/"config/settings.json", self.root/name/"data/library.sqlite3",
                     self.root/name/"cache")

    def test_xdg_paths_use_new_name_and_honor_absolute_overrides(self):
        environment = {name: str(self.root / suffix) for name, suffix in
            (("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"))}
        with patch.dict(os.environ, environment):
            paths, legacy = Paths.xdg(), Paths.legacy_xdg()
        self.assertEqual(paths.settings, self.root / "config/ubuntunes/settings.json")
        self.assertEqual(paths.database, self.root / "data/ubuntunes/library.sqlite3")
        self.assertEqual(paths.cache, self.root / "cache/ubuntunes")
        self.assertEqual(legacy.settings, self.root / "config/neon-music/settings.json")
        with patch.dict(os.environ, {name: "relative" for name in environment}), patch.object(Path, "home", return_value=self.root):
            fallback = Paths.xdg()
        self.assertEqual(fallback.settings, self.root / ".config/ubuntunes/settings.json")
        self.assertEqual(fallback.database, self.root / ".local/share/ubuntunes/library.sqlite3")

    def test_online_backup_imports_wal_and_retains_all_local_library_state(self):
        cover = self.paths.cache / "cover.png"
        cover.write_bytes(b"cover fixture")
        song = self.track("Previously saved audio", tags=json.dumps({"source": "original metadata"}), art_path=str(cover))
        self.db.flag(song.id, "liked")
        self.db.flag(song.id, "starred")
        self.db.played(song.id)
        self.db.availability(song.id, False)
        playlist = self.db.playlist_save("Keep this playlist")
        self.db.playlist_add(playlist, [song.id])
        self.db.queue_save([song.id, song.id], 1)
        self.db.shuffle_played(song.id)
        self.settings.data.update(accent="pink", watched_directories=[str(self.root / "music")], custom={"preserve": True})
        self.settings.save()
        original_settings = self.paths.settings.read_bytes()
        self.assertTrue(Path(str(self.paths.database)+"-wal").is_file())
        target = self.destination()
        target.prepare(legacy=self.paths)
        with Database(target.database) as imported:
            self.assertEqual(imported.track(song.id), self.db.track(song.id))
            self.assertEqual(imported.ids(Query("playlist", playlist=playlist)), [song.id])
            self.assertEqual(imported.queue(), [song.id, song.id])
            self.assertEqual(imported.queue_index(), 1)
            self.assertEqual(imported.shuffle_history(), self.db.shuffle_history())
            self.assertEqual(imported.statistics(), self.db.statistics())
            self.assertTrue(Path(imported.track(song.id).path).is_file())
            self.assertTrue(Path(imported.track(song.id).art_path).is_file())
        self.assertEqual(Settings(target.settings).data, self.settings.data)
        self.assertEqual(self.paths.settings.read_bytes(), original_settings)
        for path in (target.settings, target.database):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_existing_new_profile_is_never_replaced_and_import_is_repeatable(self):
        song = self.track()
        self.settings.save()
        target = self.destination()
        target.prepare(legacy=self.paths)
        newer = Settings(target.settings)
        newer.data["accent"] = "purple"
        newer.save()
        with Database(target.database) as imported:
            imported.upsert(replace(imported.track(song.id), title="New profile edit"))
        self.settings.data["accent"] = "red"
        self.settings.save()
        target.prepare(legacy=self.paths)
        self.assertEqual(Settings(target.settings).data["accent"], "purple")
        with Database(target.database) as imported:
            self.assertEqual(imported.track(song.id).title, "New profile edit")
            self.assertEqual(imported.count(), 1)

    def test_each_file_is_imported_independently_without_overwriting_settings(self):
        song = self.track()
        self.settings.save()
        target = self.destination()
        target.prepare()
        target.settings.write_text('{"accent":"blue"}')
        target.prepare(legacy=self.paths)
        self.assertEqual(target.settings.read_text(), '{"accent":"blue"}')
        with Database(target.database) as imported:
            self.assertEqual(imported.track(song.id), self.db.track(song.id))

    def test_failed_database_import_leaves_no_partial_database_and_can_retry(self):
        legacy = self.destination("broken")
        legacy.prepare()
        legacy.settings.write_text('{"accent":"orange"}')
        legacy.database.write_bytes(b"not a SQLite database")
        target = self.destination()
        with self.assertRaises(sqlite3.DatabaseError):
            target.prepare(legacy=legacy)
        self.assertFalse(target.database.exists())
        self.assertEqual(list(target.database.parent.glob(".profile-import-*")), [])
        legacy.database.unlink()
        self.db.backup(legacy.database)
        target.prepare(legacy=legacy)
        with Database(target.database) as imported:
            self.assertEqual(imported.count(), self.db.count())
        self.assertEqual(Settings(target.settings).data["accent"], "orange")

    def test_fresh_install_creates_directories_without_creating_a_library_or_scan(self):
        legacy, target = self.destination("absent"), self.destination()
        target.prepare(legacy=legacy)
        self.assertTrue(target.cache.is_dir())
        self.assertFalse(target.settings.exists())
        self.assertFalse(target.database.exists())
        self.assertFalse((target.settings.parent / ".profile-import.lock").exists())
