"""Daily sync windows and durable, server-scoped manual selections."""
from datetime import datetime
import stat

from ubuntunes_player.config import normalize
from ubuntunes_player.relay_sync import UploadQueue, window_open
from support import Case


class RelaySyncTests(Case):
    def test_windows_cover_start_end_overnight_and_all_day_in_local_wall_time(self):
        options = normalize({"relay_schedule_enabled": True, "relay_schedule_start": "09:00", "relay_schedule_end": "17:30"})
        for hour, minute, expected in ((8, 59, False), (9, 0, True), (17, 29, True), (17, 30, False)):
            self.assertEqual(window_open(options, datetime(2026, 12, 2, hour, minute)), expected)
        options.update(relay_schedule_start="22:00", relay_schedule_end="06:00")
        for hour, expected in ((21, False), (22, True), (0, True), (5, True), (6, False), (12, False)):
            self.assertEqual(window_open(options, datetime(2026, 12, 2, hour)), expected)
        options["relay_schedule_end"] = "22:00"
        self.assertTrue(window_open(options, datetime(2026, 12, 2, 12)))
        options.update(relay_schedule_end="06:00", relay_schedule_enabled=False)
        self.assertTrue(window_open(options, datetime(2026, 12, 2, 12)))

    def test_schedule_validation_and_roundtrip(self):
        for change in ({"relay_schedule_start": "24:00"}, {"relay_schedule_end": "02:60"},
                       {"relay_schedule_start": "9:00"}, {"relay_schedule_end": 6},
                       {"relay_schedule_enabled": 1}, {"relay_sync_interval_minutes": -1},
                       {"relay_sync_interval_minutes": 1441}, {"relay_sync_interval_minutes": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                normalize(change)
        options = normalize({"relay_schedule_enabled": True, "relay_schedule_start": "23:00",
                             "relay_schedule_end": "07:00", "relay_sync_interval_minutes": 30})
        self.settings.save(options)
        self.assertEqual(self.settings.reload(), options)

    def test_favorite_sync_defaults_validation_and_saved_preferences(self):
        defaults = normalize({})
        self.assertFalse(defaults["relay_sync_liked"])
        self.assertFalse(defaults["relay_sync_starred"])
        for key in ("relay_sync_liked", "relay_sync_starred"):
            for value in (1, "true", None, []):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    normalize({key: value})
        options = normalize({"relay_sync_liked": True, "relay_sync_starred": True})
        self.settings.save(options)
        restored = self.settings.reload()
        self.assertTrue(restored["relay_sync_liked"])
        self.assertTrue(restored["relay_sync_starred"])
        self.assertFalse(restored["relay_sync_all"])

    def test_selections_survive_restart_and_do_not_leak_to_other_servers(self):
        path = self.paths.database.parent / "relay-upload.sqlite3"
        queue = UploadQueue(path)
        first, second = "https://first.example.test", "https://second.example.test"
        self.assertEqual(queue.add(first, [1, 1, 2]), 2)
        old = queue.batch(first)
        queue.add(first, [1])
        queue.acknowledge(first, old)
        reopened = UploadQueue(path)
        self.assertEqual([identity for identity, _ in reopened.batch(first)], [1], "A selection requeued during submission must survive its old acknowledgement")
        self.assertEqual(reopened.batch(second), [])
        reopened.defer(first, 1800, now=1000)
        self.assertEqual(UploadQueue(path).next_batch(first), 2800)
        self.assertEqual(reopened.next_batch(second), 0)
        queue.request_full(first, True)
        self.assertTrue(UploadQueue(path).full_requested(first))
        self.assertFalse(reopened.full_requested(second))
        reopened.request_full(first, False)
        self.assertFalse(queue.full_requested(first))
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
