from dataclasses import replace
import json
import threading
import urllib.error
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from ubuntunes_player.library import Cancelled
from ubuntunes_player.lyrics import best_record, clean_version, display_lyrics
from ubuntunes_player.providers import Providers, cache_key
from ubuntunes_player.ui import Window
from ubuntunes_player.app import Application
from ubuntunes_player.providers import OnlineResult
from support import Case


class Router:
    def __init__(self, route):
        self.route, self.calls = route, []

    def get(self, url, contact, cancel, limit):
        self.calls.append(url)
        result = self.route(url)
        if result is None:
            raise urllib.error.HTTPError(url, 404, "Not found", {}, None)
        return json.dumps(result).encode()


class LyricsTests(Case):
    def options(self, **extra):
        return {**self.settings.data, "online_lyrics": True, **extra}

    def test_empty_instrumental_and_timing_only_lyrics_have_no_visible_content(self):
        for value in (None, "", " \n ", "Instrumental", "[Instrumental]", "No lyrics found.",
                      "[ar:Artist]\n[ti:Title]\n[00:00.00]", "[01:04.10]\n[Verse 1]", "♪ ♫"):
            with self.subTest(value=value):
                self.assertEqual(display_lyrics(value), "")
        self.assertEqual(display_lyrics("[ar:Artist]\n[00:01.00]First line\n[00:02.00][00:03.50]Second line"),
                         "First line\nSecond line")
        self.assertEqual(display_lyrics("日本語の歌詞"), "日本語の歌詞")

    def test_song_pane_is_blank_and_hidden_until_actual_lyrics_exist(self):
        texts, visible = [], []
        owner = SimpleNamespace(app=SimpleNamespace(settings=self.settings),
            lyrics=SimpleNamespace(set_text=texts.append), lyrics_box=SimpleNamespace(set_visible=visible.append))
        for text in ("", "Instrumental", "[00:01.00]", "A real fixture line"):
            Window._update_lyrics(owner, SimpleNamespace(lyrics=text))
        self.assertEqual(visible, [False, False, False, True])
        self.assertEqual(texts[:3], ["", "", ""])
        self.settings.data["show_lyrics"] = False
        Window._update_lyrics(owner, SimpleNamespace(lyrics="A real fixture line"))
        self.assertEqual((texts[-1], visible[-1]), ("", False))

    def test_edited_title_and_album_get_a_normalized_fallback_despite_legacy_miss(self):
        song = self.track(artist="Band", album="Album (Deluxe Edition)")
        song = replace(song, title="Song (Clean Album Version)", duration_ms=300500)
        old = self.paths.cache / ("lyrics-"+cache_key(song.artist, song.album, song.title, song.duration_ms,
                                                    self.settings.data["lyrics_url"])+".json.miss")
        old.write_text("not found")
        def route(url):
            query = parse_qs(urlsplit(url).query)
            if query["track_name"] == ["Song"] and "album_name" not in query:
                return {"plainLyrics": "Matched fixture lyrics"}
            return None
        client = Router(route)
        provider = Providers(self.paths.cache, client)
        result = provider.lookup(song, self.options(), threading.Event())
        self.assertEqual(result.lyrics, "Matched fixture lyrics")
        self.assertEqual(len(client.calls), 3)
        self.assertEqual(parse_qs(urlsplit(client.calls[-1]).query)["duration"], ["300.5"])
        cached = provider.lookup(song, self.options(online_lyrics=False), threading.Event())
        self.assertEqual(cached.lyrics, result.lyrics)
        self.assertEqual(len(client.calls), 3)

    def test_search_matches_artist_title_and_duration_without_accepting_other_versions(self):
        song = replace(self.track(artist="Band", album="Album"), title="Song", duration_ms=300000)
        def record(**extra):
            return {"artistName": "Band", "trackName": "Song", "albumName": "Album",
                    "duration": 300, "plainLyrics": "Correct fixture lyrics", **extra}
        records = [record(artistName="Wrong Band", plainLyrics="Wrong artist"),
            record(trackName="Other Song", plainLyrics="Wrong song"),
            record(trackName="Song (Live)", plainLyrics="Live version"),
            record(duration=350, plainLyrics="Wrong length"),
            record(albumName="Other compilation", plainLyrics="Less specific"), record()]
        client = Router(lambda url: records if urlsplit(url).path.endswith("/search") else None)
        result = Providers(self.paths.cache, client).lookup(song, self.options(), threading.Event())
        self.assertEqual(result.lyrics, "Correct fixture lyrics")
        self.assertTrue(client.calls[-1].startswith("https://lrclib.net/api/search?"))
        self.assertIsNone(best_record(song, records[:4]))
        self.assertEqual(clean_version("Song - 2019 Remaster"), "Song")
        self.assertEqual(clean_version("Song (Demo)"), "Song (Demo)")

    def test_instrumental_and_empty_results_stay_blank_and_cache_without_retry_loops(self):
        song = self.track(artist="Band", album="Album")
        client = Router(lambda _: {"instrumental": True, "plainLyrics": None, "syncedLyrics": None})
        provider = Providers(self.paths.cache, client)
        for _ in range(2):
            self.assertEqual(provider.lookup(song, self.options(), threading.Event()).lyrics, "")
        self.assertEqual(len(client.calls), 1)

    def test_explicit_retry_bypasses_cached_misses(self):
        song = self.track(artist="Band", album="Album")
        ready = False
        client = Router(lambda _: {"plainLyrics": "Available now"} if ready else None)
        provider = Providers(self.paths.cache, client)
        self.assertEqual(provider.lookup(song, self.options(), threading.Event()).lyrics, "")
        count = len(client.calls)
        ready = True
        self.assertEqual(provider.lookup(song, self.options(), threading.Event()).lyrics, "")
        self.assertEqual(len(client.calls), count)
        self.assertEqual(provider.lookup(song, self.options(_refresh_lyrics=True), threading.Event()).lyrics, "Available now")
        self.assertEqual(len(client.calls), count+1)

    def test_empty_search_payloads_can_recover_after_the_miss_cache_expires(self):
        song = self.track(artist="Band", album="Album")
        ready = False
        client = Router(lambda url: ({"plainLyrics": "Now available"} if ready else
                        ([] if urlsplit(url).path.endswith("/search") else {})))
        provider = Providers(self.paths.cache, client)
        self.assertEqual(provider.lookup(song, self.options(), threading.Event()).lyrics, "")
        for path in self.paths.cache.glob("lyrics-v2-*.json"):
            path.write_text(json.dumps({"_not_found": 0}))
        ready = True
        self.assertEqual(provider.lookup(song, self.options(), threading.Event()).lyrics, "Now available")

    def test_malformed_cached_response_does_not_permanently_break_lyrics(self):
        song = self.track(artist="Band", album="Album")
        key = cache_key(song.artist, song.album, song.title, song.duration_ms, self.settings.data["lyrics_url"])
        (self.paths.cache / f"lyrics-{key}.json").write_text("not JSON")
        client = Router(lambda _: {"syncedLyrics": "[00:01.00]Readable fixture line"})
        result = Providers(self.paths.cache, client).lookup(song, self.options(), threading.Event())
        self.assertEqual(result.lyrics, "Readable fixture line")

    def test_cancelled_fetch_does_not_publish_a_success_cache(self):
        song = self.track(artist="Band", album="Album")
        cancel = threading.Event()
        def route(_):
            cancel.set()
            return {"plainLyrics": "Cancelled fixture"}
        with self.assertRaises(Cancelled):
            Providers(self.paths.cache, Router(route)).lookup(song, self.options(), cancel)
        self.assertFalse(list(self.paths.cache.glob("lyrics-v2-*.json")))

    def test_provider_diagnostics_stay_out_of_the_player_and_retry_clears_stale_text(self):
        song = self.track(artist="Band", album="Album")
        statuses, observed = [], []
        def online(provider, track, options, done):
            observed.append((track, options))
            done(OnlineResult(track.id, message="Lyrics lookup unavailable: fixture failure"), None)
        player = SimpleNamespace(current=replace(song, lyrics="Previously fetched text"))
        window = SimpleNamespace(now_playing=lambda: None, refresh=lambda: None, status=statuses.append)
        app = SimpleNamespace(player=player, closing=False, settings=self.settings, db=self.db, window=window,
            jobs=SimpleNamespace(online=online), providers=object(), mpris=None)
        Application.request_online(app, refresh_lyrics=True)
        self.assertEqual(statuses, [])
        self.assertEqual(player.current.lyrics, "")
        self.assertTrue(observed[0][1]["_refresh_lyrics"])
