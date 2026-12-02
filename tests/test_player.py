from ubuntunes_player.player import GstBackend, Player
from ubuntunes_player.library import gst_modules, scan
from ubuntunes_player.config import Settings
from ubuntunes_player.database import Database, Query, Track
import random
from pathlib import Path
from support import Case, wav
from unittest.mock import patch


class FakeBackend:
    def __init__(self):
        self.notify = lambda *args: None
        self.paths = []
        self.level = 0
        self.position = 0

    def load(self, path):
        self.paths.append(path)
        self.notify("state", "Playing")

    def play(self):
        self.notify("state", "Playing")

    def pause(self):
        self.notify("state", "Paused")

    def stop(self):
        self.notify("state", "Stopped")

    def seek(self, position):
        self.position = position
        return True

    def volume(self, value):
        self.level = value

    def close(self):
        pass


class PlayerTests(Case):
    def test_recent_memory_larger_than_100_is_saved_and_reloaded_in_full(self):
        self.settings.data["shuffle_history_limit"] = 250
        self.player.configure_shuffle_history()
        heard = []
        for index in range(260):
            self.player.play_collection(self.ids, index%len(self.ids))
            heard.append(self.player.current.id)
        self.assertEqual([row["track_id"] for row in self.db.shuffle_history(250)], heard[-250:])
        self.settings.save()
        reopened = Player(self.db, Settings(self.paths.settings), FakeBackend())
        self.addCleanup(reopened.close)
        self.assertEqual(list(reopened.real_shuffle.recent), heard[-250:])

    def test_configurable_recent_log_resizes_live_and_persists_without_resetting_the_round(self):
        self.settings.data["shuffle_history_limit"] = 7
        self.player.configure_shuffle_history()
        self.player.shuffle(True)
        for index in range(11):
            self.player.play_collection(self.ids, index%len(self.ids))
        self.assertEqual(len(self.db.shuffle_history(7)), 7)
        self.assertEqual(len(self.player.real_shuffle.recent), 7)
        self.player.pause()
        excluded, queue = set(self.player.real_shuffle.played), list(self.player.ids)
        loads = len(self.backend.paths)
        self.settings.data["shuffle_history_limit"] = 2
        self.player.configure_shuffle_history()
        self.assertEqual(len(self.db.shuffle_history(100)), 2)
        self.assertEqual(self.player.real_shuffle.played, excluded)
        self.assertEqual((self.player.ids, self.player.state, len(self.backend.paths)), (queue, "Paused", loads))
        self.settings.data["shuffle_history_limit"] = 250
        self.player.configure_shuffle_history()
        self.settings.save()
        again = Player(self.db, Settings(self.paths.settings), FakeBackend())
        self.addCleanup(again.close)
        self.assertEqual(again.real_shuffle.recent.maxlen, 250)
        self.assertEqual(list(again.real_shuffle.recent), list(self.player.real_shuffle.recent))

    def setUp(self):
        super().setUp()
        self.tracks = [self.track(str(i)) for i in range(4)]
        self.ids = [t.id for t in self.tracks]
        self.backend = FakeBackend()
        self.player = Player(self.db, self.settings, self.backend)
        self.addCleanup(self.player.close)

    def test_transport_persistent_queue_and_stats(self):
        self.player.play_collection(self.ids, 1)
        self.assertEqual((self.player.index, self.player.state), (1, "Playing"))
        self.player.toggle()
        self.assertEqual(self.player.state, "Paused")
        self.player.toggle()
        self.assertEqual(self.player.state, "Playing")
        self.assertEqual(self.db.track(self.ids[1]).play_count, 1)
        self.player.seek(600)
        self.assertEqual(self.backend.position, 600)
        self.player.next()
        self.assertEqual(self.player.current.id, self.ids[2])
        self.assertEqual(self.db.queue(), self.ids)
        self.assertEqual(self.db.queue_index(), 2)
        self.player.stop()
        self.assertEqual(self.player.position_ms, 0)
        self.assertEqual(self.player.state, "Stopped")

    def test_repeat_and_shuffle_without_repeats(self):
        self.player.shuffle(True)
        self.player.play_collection(self.ids)
        seen = [self.player.index]
        for _ in range(3):
            self.player.next(automatic=True)
            seen.append(self.player.index)
        self.assertEqual(len(set(seen)), 4)
        self.player.next(automatic=True)
        self.assertEqual(self.player.state, "Stopped")
        self.player.shuffle(False)
        self.player.repeat("one")
        self.player.start(1)
        self.player.next(automatic=True)
        self.assertEqual(self.player.index, 1)
        self.player.next()
        self.assertEqual(self.player.index, 2)
        self.player.repeat("all")
        self.player.start(3)
        self.player.next(automatic=True)
        self.assertEqual(self.player.index, 0)

    def test_shuffle_previous_retraces_actual_skips_and_next_rejoins_the_round(self):
        self.player.shuffle(True)
        # Starting at the final queue row makes queue-index Previous incorrect
        # regardless of which random track follows it.
        self.player.play_collection(self.ids, 3)
        heard = [self.player.current.id]
        for _ in range(2):
            self.player.next()
            heard.append(self.player.current.id)
        self.player.previous()
        self.assertEqual(self.player.current.id, heard[1])
        self.player.previous()
        self.assertEqual(self.player.current.id, heard[0])
        self.player.next()
        self.assertEqual(self.player.current.id, heard[1])
        self.player.next(automatic=True)
        self.assertEqual(self.player.current.id, heard[2])
        self.player.next()
        self.assertNotIn(self.player.current.id, heard)
        final = self.player.current.id
        self.assertEqual(self.player.real_shuffle.played, set(self.ids))
        self.assertEqual([row["track_id"] for row in self.db.shuffle_history()],
            heard+[heard[1], heard[0], heard[1], heard[2], final])
        self.player.next(automatic=True)
        self.assertEqual(self.player.state, "Stopped")

    def test_shuffle_previous_after_three_seconds_and_first_play_boundary(self):
        self.player.shuffle(True)
        self.player.play_collection(self.ids, 3)
        first = self.player.current.id
        self.assertFalse(self.player.can_previous, "Queue row position isn't playback history")
        loads = len(self.backend.paths)
        self.player.previous()
        self.assertEqual(self.player.current.id, first)
        self.assertEqual(len(self.backend.paths), loads)
        self.player.next()
        self.player.duration_ms = 60000
        self.player.seek(7000)
        self.player.previous()
        self.assertEqual(self.player.current.id, first)
        self.assertEqual(self.player.position_ms, 0)
        # The existing restart-current behavior is retained outside shuffle.
        self.player.shuffle(False)
        self.player.duration_ms = 60000
        self.player.seek(7000)
        loads = len(self.backend.paths)
        self.player.previous()
        self.assertEqual(self.player.current.id, first)
        self.assertEqual(len(self.backend.paths), loads)
        self.assertEqual(self.player.position_ms, 0)

    def test_shuffle_history_survives_queue_edits_and_skips_removed_or_missing_tracks(self):
        self.player.shuffle(True)
        self.player.play_collection(self.ids, 3)
        heard = [self.player.current.id]
        for _ in range(2):
            self.player.next()
            heard.append(self.player.current.id)
        self.player.remove(self.player.ids.index(heard[1]))
        old_position = self.player.ids.index(heard[0])
        self.player.move(old_position, -old_position)
        self.player.append([heard[0]])
        self.player.previous()
        self.assertEqual(self.player.current.id, heard[0])
        self.assertEqual(self.player.index, 0)
        self.player.next()
        self.assertEqual(self.player.current.id, heard[2])
        Path(self.db.track(heard[0]).path).unlink()
        loads = len(self.backend.paths)
        self.player.previous()
        self.assertEqual(self.player.current.id, heard[2])
        self.assertEqual(len(self.backend.paths), loads)
        self.assertEqual(self.player.state, "Playing")

    def test_shuffle_previous_skips_decoder_failures_without_adding_unheard_plays(self):
        self.player.shuffle(True)
        self.player.play_collection(self.ids, 3)
        heard = [self.player.current.id]
        for _ in range(2):
            self.player.next()
            heard.append(self.player.current.id)
        broken = {self.db.track(heard[1]).path}
        original = self.backend.load
        def load(path):
            if path in broken:
                self.backend.paths.append(path)
                self.backend.notify("error", "fixture decoder failure")
            else:
                original(path)
        self.backend.load = load
        self.player.previous()
        self.assertEqual(self.player.current.id, heard[0])
        self.assertEqual([row["track_id"] for row in self.db.shuffle_history()], heard+[heard[0]])
        self.player.next()
        self.assertEqual(self.player.current.id, heard[2])
        broken.add(self.db.track(heard[0]).path)
        loads = len(self.backend.paths)
        self.player.previous()
        self.assertEqual(self.player.state, "Stopped")
        self.assertEqual(len(self.backend.paths)-loads, 2)

    def test_shuffle_previous_ignores_unplayed_loads_and_handles_rapid_history_skips(self):
        self.player.shuffle(True)
        self.player.play_collection(self.ids, 3)
        heard = [self.player.current.id]
        for _ in range(2):
            self.player.next()
            heard.append(self.player.current.id)
        # Simulate a source that has not reached GStreamer's Playing state yet.
        self.backend.load = self.backend.paths.append
        self.player.next()
        unheard = self.player.current.id
        self.player.previous()
        self.assertEqual(self.player.current.id, heard[2])
        self.player.previous()
        self.assertEqual(self.player.current.id, heard[1])
        self.player.next()
        self.assertEqual(self.player.current.id, heard[2])
        self.backend.notify("state", "Playing")
        self.assertEqual(self.player.play_history.tracks, heard)
        self.assertNotIn(unheard, self.player.real_shuffle.played)
        self.assertEqual([row["track_id"] for row in self.db.shuffle_history()], heard+[heard[2]])

    def test_explicit_selection_replaces_forward_history_and_clear_removes_it(self):
        self.player.shuffle(True)
        self.player.play_collection(self.ids, 3)
        heard = [self.player.current.id]
        for _ in range(2):
            self.player.next()
            heard.append(self.player.current.id)
        self.player.previous()
        remaining = next(identity for identity in self.ids if identity not in heard)
        self.player.start(self.player.ids.index(remaining))
        self.assertEqual(self.player.play_history.tracks, heard[:2]+[remaining])
        self.player.next()
        self.assertEqual(self.player.state, "Stopped")
        self.player.previous()
        self.assertEqual(self.player.current.id, heard[1])
        self.player.clear_shuffle_history()
        self.assertEqual(self.player.play_history.tracks, [heard[1]])
        self.assertFalse(self.player.can_previous)
        self.player.previous()
        self.assertEqual(self.player.current.id, heard[1])
        self.assertEqual(self.db.shuffle_history(), [])

    def test_unavailable_files_decoder_errors_and_end_do_not_loop_forever(self):
        self.db.availability(self.ids[2], False)
        Path(self.tracks[2].path).unlink()
        self.player.play_collection(self.ids, 1)
        self.player.next()
        self.assertEqual(self.player.index, 3)
        self.player.next()
        self.assertEqual(self.player.state, "Stopped")
        self.player.repeat("all")
        self.player.play_collection(self.ids)
        for _ in range(4):
            self.backend.notify("error", "decoder failed")
        self.assertEqual(self.player.state, "Stopped")
        self.assertLessEqual(len(self.backend.paths), 6)

    def test_missing_queue_entries_do_not_break_shuffle_or_repeat_all(self):
        self.db.availability(self.ids[2], False)
        Path(self.tracks[2].path).unlink()
        self.player.shuffle(True)
        self.player.play_collection(self.ids)
        seen = [self.player.index]
        for _ in range(2):
            self.player.next(automatic=True)
            seen.append(self.player.index)
        self.assertEqual(set(seen), {0, 1, 3})
        self.assertEqual(len(seen), len(set(seen)))
        self.player.next(automatic=True)
        self.assertEqual(self.player.state, "Stopped")
        self.player.shuffle(False)
        self.player.repeat("all")
        self.db.availability(self.ids[3], False)
        Path(self.tracks[3].path).unlink()
        self.player.play_collection(self.ids, 1)
        self.player.next(automatic=True)
        self.assertEqual(self.player.index, 0)
        self.assertEqual(self.player.state, "Playing")

    def test_remounted_drive_plays_even_with_cached_unavailable_flags_in_both_modes(self):
        for shuffled in (False, True):
            with self.subTest(shuffle=shuffled):
                folder = self.root / f"drive-{shuffled}" / "Music"
                path = wav(folder / "external.wav")
                self.settings.data["watched_directories"] = [str(folder)]
                scan(self.paths.database, self.paths.cache, [folder])
                track = self.db.by_path(path)
                self.db.flag(track.id, "liked")
                playlist = self.db.playlist_save(f"External {shuffled}")
                self.db.playlist_add(playlist, [track.id])
                parked = folder.with_name("disconnected")
                folder.rename(parked)
                missing = scan(self.paths.database, self.paths.cache, [folder])
                self.assertEqual(missing.unavailable_folders, (str(folder),))
                self.assertIn("folders unavailable", missing.message())
                self.player.shuffle(shuffled)
                self.player.play_collection([track.id])
                self.assertEqual(self.player.state, "Stopped")
                self.assertEqual(self.db.track(track.id).available, 0)
                parked.rename(folder)
                # No directory scan: a playback request rechecks its candidate.
                self.player.play()
                self.assertEqual(self.player.state, "Playing")
                self.assertEqual(self.player.current.id, track.id)
                self.assertEqual(self.backend.paths[-1], str(path))
                self.assertEqual(self.db.track(track.id).available, 1)
                self.assertEqual(self.db.track(track.id).liked, 1)
                self.assertEqual(self.db.ids(Query('playlist', playlist=playlist)), [track.id])

    def test_explicit_play_and_manual_rescan_clear_stale_playback_failures(self):
        folder = Path(self.tracks[0].path).parent
        self.settings.data["watched_directories"] = [str(folder)]
        parked = folder.with_name("disconnected")
        folder.rename(parked)
        self.player.play_collection(self.ids, 0)
        self.assertTrue(self.player.failed)
        parked.rename(folder)
        self.player.start(0)
        self.assertEqual(self.player.current.id, self.ids[0])
        self.assertEqual(self.player.state, "Playing")
        played = set(self.player.real_shuffle.played)
        self.player.failed.update(range(len(self.ids)))
        self.db.availability(self.ids[0], False)
        self.player.current = self.db.track(self.ids[0])
        scan(self.paths.database, self.paths.cache, [folder])
        self.player.library_updated()
        self.assertFalse(self.player.failed)
        self.assertEqual(self.player.current.available, 1)
        self.assertEqual(self.player.real_shuffle.played, played)

    def test_unmounted_shuffle_reports_exact_folder_without_statting_every_song(self):
        folder = self.root / "absent-drive" / "Music"
        self.settings.data["watched_directories"] = [str(folder)]
        ids = [self.db.upsert(Track(path=str(folder / f"song-{n}.flac"), title=str(n), available=0)) for n in range(1001)]
        messages = []
        self.player.notify = lambda kind, value: messages.append(value) if kind == "error" else None
        self.player.shuffle(True)
        with patch("ubuntunes_player.player.Path.is_file", side_effect=AssertionError("Don't probe all files on an absent drive")):
            self.player.play_collection(ids)
        self.assertEqual(self.player.state, "Stopped")
        self.assertEqual(self.backend.paths, [])
        self.assertIn(str(folder), messages[-1])
        self.assertIn("Mount that drive", messages[-1])

    def test_queue_reordering_tracks_duplicate_positions(self):
        self.player.play_collection([self.ids[0], self.ids[1], self.ids[0]], 2)
        self.player.move(2, -1)
        self.assertEqual(self.player.index, 1)
        self.assertEqual(self.db.queue(), [self.ids[0], self.ids[0], self.ids[1]])
        self.player.remove(0)
        self.assertEqual(self.player.index, 0)
        self.player.remove(0)
        self.assertIsNone(self.player.current)
        self.assertEqual(self.player.state, "Stopped")
        self.player.append([self.ids[2]])
        self.assertEqual(self.db.queue(), [self.ids[1], self.ids[2]])

    def test_volume_mute_and_disabled_usage(self):
        self.player.volume(2)
        self.assertEqual(self.backend.level, 1)
        self.player.volume(.4)
        self.player.mute()
        self.assertEqual(self.backend.level, 0)
        self.player.mute()
        self.assertEqual(self.backend.level, .4)
        self.player.volume(float("nan"))
        self.assertEqual(self.backend.level, .4)
        self.settings.data["record_usage"] = False
        self.player.play_collection(self.ids)
        self.assertEqual(self.db.track(self.ids[0]).play_count, 0)

    def test_real_shuffle_deduplicates_and_survives_queue_edits_and_toggles(self):
        self.player.shuffle(True)
        self.player.play_collection(self.ids+[self.ids[0]])
        heard = [self.player.current.id]
        self.player.move(0, 1)
        self.player.append([heard[0]])
        self.player.shuffle(False)
        self.player.shuffle(True)
        for _ in range(3):
            self.player.next(automatic=True)
            heard.append(self.player.current.id)
        self.assertEqual(set(heard), set(self.ids))
        self.assertEqual(len(heard), len(set(heard)))
        self.player.next(automatic=True)
        self.assertEqual(self.player.state, "Stopped")

    def test_session_memory_survives_real_settings_apply_and_new_collections(self):
        from ubuntunes_player.app import Application
        from types import SimpleNamespace
        self.player.shuffle(True)
        self.player.play_collection(self.ids, 0)
        self.player.next(automatic=True)
        heard = {r["track_id"] for r in self.db.shuffle_history()}
        fake = SimpleNamespace(apply_theme=lambda: None, player=self.player, settings=self.settings,
            window=None, mpris=None, request_online=lambda: None)
        Application.apply_settings(fake)
        self.assertEqual(self.player.real_shuffle.played, heard)
        self.player.play_collection(list(reversed(self.ids)))
        self.assertNotIn(self.player.current.id, heard)
        heard.add(self.player.current.id)
        self.player.next(automatic=True)
        self.assertNotIn(self.player.current.id, heard)
        self.player.next(automatic=True)
        self.assertEqual(self.player.state, "Stopped")

    def test_real_shuffle_repeat_one_does_not_repeat_early(self):
        self.player.shuffle(True)
        self.player.repeat("one")
        self.player.play_collection(self.ids, 0)
        heard = [self.player.current.id]
        for _ in range(3):
            self.player.next(automatic=True)
            heard.append(self.player.current.id)
        self.assertEqual(set(heard), set(self.ids))
        last = self.player.current.id
        self.player.next(automatic=True)
        self.assertNotEqual(self.player.current.id, last)
        self.assertEqual(self.player.state, "Playing")

    def test_real_shuffle_history_persists_and_clear_preserves_music(self):
        self.player.play_collection(self.ids, 0)
        self.player.toggle()
        self.player.toggle()
        self.assertEqual([r["track_id"] for r in self.db.shuffle_history()], [self.ids[0]])
        self.player.next()
        with Database(self.paths.database) as reopened:
            player = Player(reopened, self.settings, FakeBackend())
            try:
                self.assertEqual(list(player.real_shuffle.recent), self.ids[:2])
                self.assertEqual(player.real_shuffle.played, set())
            finally:
                player.close()
        self.player.clear_shuffle_history()
        self.assertEqual(self.db.shuffle_history(), [])
        self.assertEqual(self.player.real_shuffle.played, {self.player.current.id})
        self.assertEqual(self.db.queue(), self.ids)
        self.assertEqual(self.db.track(self.ids[0]).play_count, 1)

    def test_actual_player_over_100_tracks_and_duplicate_rows_never_repeats(self):
        # Many distinct SQLite identities can use tiny fixture files; no decoder
        # is needed to verify the real queue/history integration at this scale.
        ids = list(self.ids)
        for n in range(4, 140):
            path = self.root / f"song-{n}.wav"
            path.touch()
            ids.append(self.db.upsert(Track(path=str(path), title=str(n))))
        self.player.real_shuffle.rng = random.Random(15)
        self.player.shuffle(True)
        self.player.play_collection(ids+ids[:5])
        heard = [self.player.current.id]
        for _ in range(len(ids)-1):
            self.player.next(automatic=True)
            heard.append(self.player.current.id)
        self.assertEqual(len(set(heard)), len(ids))
        self.assertEqual(set(heard), set(ids))
        self.assertEqual(len(self.player.real_shuffle.played), len(ids))
        self.assertEqual(self.player.play_history.tracks, heard[-100:])
        self.assertEqual([r["track_id"] for r in self.db.shuffle_history()], heard[-100:])
        self.player.next(automatic=True)
        self.assertEqual(self.player.state, "Stopped")

    def test_real_gstreamer_playback_to_silent_sink(self):
        Gst = gst_modules()
        from gi.repository import GLib
        sink = Gst.ElementFactory.make("fakesink", None)
        sink.set_property("sync", True)
        backend = GstBackend(audio_sink=sink)
        player = Player(self.db, self.settings, backend)
        try:
            self.db.availability(self.ids[0], False)
            player.play_collection(self.ids)
            loop = GLib.MainLoop()
            def check():
                if player.state == "Playing" and player.position_ms > 0:
                    loop.quit()
                    return False
                return True
            watcher = GLib.timeout_add(25, check)
            timed_out = []
            def timeout():
                timed_out.append(True)
                loop.quit()
                return False
            deadline = GLib.timeout_add(4000, timeout)
            loop.run()
            if timed_out:
                GLib.source_remove(watcher)
            else:
                GLib.source_remove(deadline)
            self.assertFalse(timed_out, "GStreamer never reached PLAYING with a positive position")
            self.assertEqual(player.state, "Playing")
            self.assertTrue(player.loaded)
            self.assertEqual(self.db.track(self.ids[0]).available, 1)
            self.assertGreater(player.duration_ms, 0)
            player.volume(.25)
            self.assertAlmostEqual(backend.pipeline.get_property("volume"), .25)
            player.seek(500)
            self.assertEqual(player.position_ms, 500)
        finally:
            player.close()
