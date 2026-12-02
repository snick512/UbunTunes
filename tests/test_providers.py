from dataclasses import replace
import json
import threading
import urllib.error
from urllib.parse import parse_qs, urlsplit

from ubuntunes_player.providers import HTTPSRedirect, OnlineResult, Providers
from support import Case


class FakeHTTP:
    def __init__(self):
        self.calls = []

    def get(self, url, contact, cancel, limit):
        self.calls.append(url)
        if "musicbrainz" in url:
            return json.dumps({"releases": [{"id": "00000000-1111-2222-3333-444444444444", "score": 100,
                "cover-art-archive": {"front": True}}]}).encode()
        if "coverartarchive" in url:
            return b"image fixture"
        return json.dumps({"plainLyrics": "A lyric line", "syncedLyrics": ""}).encode()


class ProviderTests(Case):
    def test_offline_defaults_and_local_metadata_make_no_requests(self):
        client = FakeHTTP()
        provider = Providers(self.paths.cache, client)
        song = self.track(artist="Band", album="Album")
        result = provider.lookup(song, self.settings.data, threading.Event())
        self.assertEqual(client.calls, [])
        self.assertEqual(result.track_id, song.id)
        settings = {**self.settings.data, "online_artwork": True, "online_lyrics": True}
        provider.lookup(song, settings, threading.Event())
        self.assertEqual(len(client.calls), 1, "Opted-in lyrics must work without personal contact details")
        self.assertIn("lrclib.net", client.calls[0])
        provider.lookup(replace(song, lyrics="Local fixture lyrics"), settings, threading.Event())
        self.assertEqual(len(client.calls), 1, "Local lyrics stay preferred")

    def test_requests_cache_endpoint_encoding_and_lyrics(self):
        client = FakeHTTP()
        provider = Providers(self.paths.cache, client)
        song = self.track(artist="Band & friends", album="Quotes \" + disc", album_artist="Band & friends")
        settings = {**self.settings.data, "online_artwork": True, "online_lyrics": True, "contact": "me@example.org"}
        result = provider.lookup(song, settings, threading.Event())
        self.assertEqual(result.lyrics, "A lyric line")
        self.assertTrue(result.art_path)
        self.assertEqual(len(client.calls), 3)
        query = parse_qs(urlsplit(client.calls[0]).query)["query"][0]
        self.assertIn(r'\"', query)
        self.assertIn(r'\+', query)
        lyric_query = parse_qs(urlsplit(client.calls[2]).query)
        self.assertEqual(lyric_query["artist_name"], [song.artist])
        offline = {**settings, "online_artwork": False, "online_lyrics": False}
        cached = provider.lookup(song, offline, threading.Event())
        self.assertEqual(cached.lyrics, result.lyrics)
        self.assertEqual(cached.art_path, result.art_path)
        self.assertEqual(len(client.calls), 3)

    def test_not_found_is_cached_and_http_redirects_stay_https(self):
        class NotFound:
            count = 0
            def get(self, url, *args):
                self.count += 1
                raise urllib.error.HTTPError(url, 404, "Not found", {}, None)
        client = NotFound()
        provider = Providers(self.paths.cache, client)
        song = self.track(artist="Band", album="Album")
        options = {**self.settings.data, "online_lyrics": True, "contact": "me@example.org"}
        provider.lookup(song, options, threading.Event())
        initial = client.count
        self.assertGreater(initial, 0)
        provider.lookup(song, options, threading.Event())
        self.assertEqual(client.count, initial, "Cached misses must stop repeated fallback requests")
        with self.assertRaisesRegex(ValueError, "insecure"):
            HTTPSRedirect().redirect_request(None, None, 302, "Found", {}, "http://insecure.example/image")
