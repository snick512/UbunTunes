from queue import Empty, Queue
from pathlib import Path
import threading
import time
from types import SimpleNamespace

from ubuntunes_player.jobs import Jobs
from ubuntunes_player.library import Cancelled, ScanResult
from ubuntunes_player.providers import OnlineResult
from support import Case, wav


class JobTests(Case):
    def test_internal_settings_save_keeps_a_preferences_draft_valid(self):
        from ubuntunes_player.app import Application
        self.settings.save()
        previous = self.settings.fingerprint
        dialog = SimpleNamespace(fingerprint=previous)
        app = SimpleNamespace(save_timer=0, closing=False, settings=self.settings,
            window=SimpleNamespace(settings_dialog=dialog, status=lambda _: None))
        self.settings.data["column_layout"]["widths"]["artist"] = 530
        Application.save_settings(app)
        self.assertNotEqual(previous, self.settings.fingerprint)
        self.assertEqual(dialog.fingerprint, self.settings.fingerprint)
        # A genuinely external edit still invalidates the old draft.
        other = __import__("ubuntunes_player.config", fromlist=["Settings"]).Settings(self.paths.settings)
        other.data["accent"] = "pink"
        other.save()
        self.settings.reload()
        previous_draft = dialog.fingerprint
        self.settings.data["column_layout"]["widths"]["album"] = 600
        Application.save_settings(app)
        self.assertEqual(dialog.fingerprint, previous_draft)
        self.assertNotEqual(dialog.fingerprint, self.settings.fingerprint)

    def test_manual_scan_completion_releases_cached_playback_failures(self):
        from ubuntunes_player.app import Application
        from ubuntunes_player.player import Player
        from test_player import FakeBackend
        track = self.track()
        player = Player(self.db, self.settings, FakeBackend())
        self.addCleanup(player.close)
        player.play_collection([track.id])
        player.failed.add(0)
        self.db.availability(track.id, False)
        player.current = self.db.track(track.id)
        self.settings.data['watched_directories'] = [str(Path(track.path).parent)]
        played = set(player.real_shuffle.played)
        window = SimpleNamespace(scan_state=lambda *args: None, refresh=lambda: None,
            now_playing=lambda: None, error=lambda error: self.fail(str(error)), settings_dialog=None)
        app = SimpleNamespace(closing=False, settings=self.settings, window=window,
            jobs=self.jobs, player=player, request_online=lambda: None)
        Application.scan(app)
        self.pump_until(lambda: not self.jobs.scanning)
        self.assertFalse(player.failed)
        self.assertEqual(player.current.available, 1)
        self.assertEqual(player.real_shuffle.played, played)
        self.assertEqual(player.ids, [track.id])

    def setUp(self):
        super().setUp()
        self.callbacks = Queue()
        self.jobs = Jobs(self.callbacks.put, self.paths.database, self.paths.cache)
        self.addCleanup(self.finish)

    def finish(self):
        self.jobs.close()
        self.jobs.executor.shutdown(wait=True, cancel_futures=True)

    def pump_until(self, predicate, timeout=5):
        end = time.monotonic()+timeout
        while not predicate() and time.monotonic() < end:
            try:
                self.callbacks.get(timeout=.1)()
            except Empty:
                pass
        self.assertTrue(predicate(), "Worker result was not delivered")

    def test_only_one_scan_and_cancellation(self):
        started = threading.Event()
        calls = []
        def scanner(database, cache, roots, cancel, progress):
            calls.append(roots)
            started.set()
            cancel.wait(3)
            return ScanResult(cancelled=cancel.is_set())
        self.jobs.scan_function = scanner
        results = []
        self.assertTrue(self.jobs.start_scan([self.root], lambda result, error: results.append(result)))
        self.assertTrue(started.wait(1))
        self.assertFalse(self.jobs.start_scan([self.root], lambda *_: None))
        self.jobs.scan_cancel.set()
        self.pump_until(lambda: bool(results))
        self.assertEqual(len(calls), 1)
        self.assertTrue(results[0].cancelled)
        self.assertFalse(self.jobs.scanning)

    def test_stale_provider_results_and_settings_snapshots(self):
        entered = threading.Event()
        release = threading.Event()
        received = []
        observed = []
        class Provider:
            def lookup(self, track, options, cancel):
                if track.id == 1:
                    entered.set()
                    release.wait(3)
                observed.append(options["accent"])
                return OnlineResult(track.id, lyrics=str(track.id))
        options = dict(self.settings.data)
        self.jobs.online(Provider(), SimpleNamespace(id=1), options, lambda r, e: received.append(r))
        self.assertTrue(entered.wait(1))
        options["accent"] = "pink"
        self.jobs.online(Provider(), SimpleNamespace(id=2), options, lambda r, e: received.append(r))
        self.pump_until(lambda: bool(received))
        release.set()
        self.jobs.executor.shutdown(wait=True)
        while not self.callbacks.empty():
            self.callbacks.get()()
        self.assertEqual([r.track_id for r in received], [2])
        self.assertIn("green", observed)
        self.assertIn("pink", observed)

    def test_shutdown_suppresses_pending_widget_callbacks(self):
        waiting = threading.Event()
        results = []
        future = self.jobs.submit(lambda: waiting.wait(2), lambda *args: results.append(args))
        self.jobs.close()
        waiting.set()
        if not future.cancelled():
            future.result(timeout=2)
        while not self.callbacks.empty():
            self.callbacks.get()()
        self.assertEqual(results, [])

    def test_real_apply_reload_and_open_paths_never_scan(self):
        # Exercise the real lifecycle methods with non-widget collaborators.
        from ubuntunes_player.app import Application
        from ubuntunes_player.player import Player
        from test_player import FakeBackend
        saved = self.settings
        saved.save()
        opened = []
        refreshed = []
        window = SimpleNamespace(apply_settings=lambda: refreshed.append("settings"),
            now_playing=lambda: None, status=lambda text: None, error=lambda error: self.fail(str(error)),
            open_settings=lambda page, folders: opened.extend(folders))
        player = Player(self.db, saved, FakeBackend())
        self.addCleanup(player.close)
        fake = SimpleNamespace(closing=False, settings=saved, player=player, window=window,
            mpris=None, apply_theme=lambda: None, request_online=lambda: None, reload_timer=0)
        fake.apply_settings = lambda: Application.apply_settings(fake)
        fake.apply_settings()
        self.assertFalse(self.jobs.scanning)
        file = wav(self.root / "new/song.wav")
        Application.offer_paths(fake, [str(file)])
        self.assertEqual(opened, [str(file.parent)])
        self.assertEqual(self.db.count(), 0)
        external = __import__("ubuntunes_player.config", fromlist=["Settings"]).Settings(saved.path)
        external.data["accent"] = "pink"
        external.save()
        Application.reload_settings(fake)
        self.assertEqual(saved.data["accent"], "pink")
        self.assertEqual(self.db.count(), 0)
        self.assertFalse(self.jobs.scanning)
        self.assertEqual(refreshed, ["settings", "settings"])
