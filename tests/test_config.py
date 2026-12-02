from copy import deepcopy
import json
import os
import stat

from ubuntunes_player.config import DEFAULTS, Settings, normalize
from ubuntunes_player import shortcuts
from ubuntunes_player.columns import DEFAULT_LAYOUT
from ubuntunes_player.preferences import Preferences
from types import SimpleNamespace
from support import Case


class SettingsTests(Case):
    def test_custom_appearance_and_column_layout_roundtrip_in_json(self):
        self.settings.data.update(background_color="#201735", text_color="#eeddee", font_family="DejaVu Sans", font_size=14)
        self.settings.data["column_layout"]["order"] = ["album", "artist", "title", "duration", "marks"]
        self.settings.data["column_layout"]["widths"]["artist"] = 530
        self.settings.save()
        loaded = Settings(self.paths.settings)
        self.assertEqual(loaded.data, self.settings.data)

    def test_preferences_keep_live_column_changes_and_reset_only_when_requested(self):
        draft = deepcopy(self.settings.data)
        self.settings.data["column_layout"]["widths"]["artist"] = 530
        buffer = SimpleNamespace(get_start_iter=lambda: None, get_end_iter=lambda: None, get_text=lambda *_: "")
        owner = SimpleNamespace(draft=draft, app=SimpleNamespace(settings=self.settings), fields={},
            folders=SimpleNamespace(get_buffer=lambda: buffer), reset_columns_pending=False)
        self.assertEqual(Preferences.collect(owner)["column_layout"]["widths"]["artist"], 530)
        owner.reset_columns_pending = True
        owner.draft["column_layout"] = deepcopy(DEFAULT_LAYOUT)
        self.assertEqual(Preferences.collect(owner)["column_layout"], DEFAULT_LAYOUT)

    def test_existing_settings_migrate_without_losing_unknown_keys(self):
        original = {"watched_directories": ["~/Music"], "watch_enabled": True,
            "rescan_seconds": 5, "audio_effects": {"enabled": True, "bands": [12]*36},
            "download_directory": "~/Music/Old downloads", "yt_dlp_path": "/old/tool",
            "youtube_audio_format": "obsolete format", "youtube_js_runtime": {"old": "value"},
            "custom": {"hello": "世界"}, "shortcuts": {"play_pause": "<Alt>p", "future": "value"}}
        self.paths.settings.write_text(json.dumps(original))
        settings = Settings(self.paths.settings)
        self.assertNotIn("watch_enabled", settings.data)
        self.assertNotIn("rescan_seconds", settings.data)
        self.assertNotIn("audio_effects", settings.data)
        for retired in ("download_directory", "yt_dlp_path", "youtube_audio_format", "youtube_js_runtime"):
            self.assertNotIn(retired, settings.data)
        self.assertEqual(settings.data["shortcuts"]["play_pause"], "<Alt>p")
        self.assertEqual(len([a for a in shortcuts.ACTIONS if a.id in settings.data["shortcuts"]]), 28)
        settings.save()
        raw = json.loads(self.paths.settings.read_text())
        self.assertNotIn("audio_effects", raw)
        self.assertNotIn("youtube_js_runtime", raw)
        self.assertEqual(raw["custom"], original["custom"])
        self.assertEqual(raw["shortcuts"]["future"], "value")
        self.assertEqual(stat.S_IMODE(self.paths.settings.stat().st_mode), 0o600)

    def test_conflicting_and_invalid_external_edits_are_preserved(self):
        self.settings.save()
        other = Settings(self.paths.settings)
        other.data["accent"] = "pink"
        other.save()
        with self.assertRaisesRegex(ValueError, "another editor"):
            self.settings.save()
        self.settings.reload()
        self.assertEqual(self.settings.data["accent"], "pink")
        self.paths.settings.write_text('{"theme":')
        with self.assertRaises(ValueError):
            self.settings.reload()
        with self.assertRaises(ValueError):
            self.settings.save()
        self.assertEqual(self.paths.settings.read_text(), '{"theme":')
        self.assertEqual(self.settings.data["accent"], "pink")

    def test_validation_rejects_wrong_types_and_insecure_urls(self):
        for change in ({"theme": "grey"}, {"volume": True}, {"volume": float("nan")},
            {"volume": 2}, {"show_lyrics": 1}, {"window_width": 900.5}, {"version": 2},
            {"watched_directories": "~/Music"}, {"watched_directories": [""]},
            {"cover_art_url": "http://example.org"}, {"contact": "x\nInjected: value"},
            {"shortcuts": {"stop": "<Release>x"}}, {"shuffle_history_limit": 0},
            {"shuffle_history_limit": True}, {"shuffle_history_limit": 10001}, {"shuffle_history_limit": 3.5}):
            with self.subTest(change=change), self.assertRaises((TypeError, ValueError)):
                normalize(change)

    def test_atomic_roundtrip_and_literal_paths(self):
        self.settings.data["watched_directories"] = ["~/Music", "/tmp/$(do-not-run)", "~/Music"]
        self.settings.save()
        loaded = Settings(self.paths.settings)
        self.assertEqual(loaded.data, self.settings.data)
        self.assertEqual(len(loaded.roots()), 2)
        self.assertTrue(loaded.roots()[0].startswith(str(os.path.expanduser("~"))))
        self.assertIn("$(do-not-run)", loaded.roots()[1])
        self.assertEqual(list(self.paths.settings.parent.glob(".settings.json.*")), [])


class ShortcutTests(Case):
    def test_defaults_and_shift_question(self):
        shortcuts.validate(shortcuts.DEFAULTS)
        self.assertEqual(len(shortcuts.ACTIONS), 28)
        self.assertEqual(shortcuts.parse("<Shift>slash"), shortcuts.parse("<Shift>question"))
        self.assertEqual(shortcuts.parse("<Primary>f"), shortcuts.parse("<Control>F"))
        self.assertNotEqual(shortcuts.parse("<Control>r"), shortcuts.parse("<Control><Shift>r"))
        self.assertEqual(shortcuts.label("<Control>comma"), "Ctrl+,")
        self.assertIsNone(shortcuts.parse(""))

    def test_duplicate_bindings_and_modifier_keys_are_rejected(self):
        bindings = deepcopy(shortcuts.DEFAULTS)
        bindings["stop"] = "<Primary>f"
        with self.assertRaisesRegex(ValueError, "same shortcut"):
            shortcuts.validate(bindings)
        for key in ("<Control>", "Control_L", "ISO_Level3_Shift", "Caps_Lock", "<Release>q", "not_a_real_key", "<Bad>x"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                shortcuts.parse(key)
        bindings["stop"] = ""
        shortcuts.validate(bindings)
