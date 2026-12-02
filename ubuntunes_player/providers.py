"""Optional, bounded HTTPS requests for artwork and lyrics."""
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
import hashlib
import json
from pathlib import Path
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from . import __version__
from .config import atomic_write
from .library import Cancelled, check_cancel
from .lyrics import display_lyrics, record_lyrics, lookup_queries, query_url, search_endpoint, best_record


class HTTPSRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise ValueError("Provider redirected to an insecure URL.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class HTTPClient:
    def __init__(self):
        self.lock = threading.Lock()
        self.next_request = {}
        self.opener = urllib.request.build_opener(HTTPSRedirect())

    def get(self, url, contact, cancel, limit=8*1024*1024):
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("Providers require HTTPS.")
        while not self.lock.acquire(timeout=0.1):
            check_cancel(cancel)
        try:
            check_cancel(cancel)
            wait = self.next_request.get(parsed.hostname, 0)-time.monotonic()
            if wait > 20:
                raise ValueError("Provider is backing off; try again later.")
            if wait > 0 and cancel.wait(wait):
                check_cancel(cancel)
            self.next_request[parsed.hostname] = time.monotonic()+1.1
            identity = f"UbunTunes/{__version__}"+(f" ({contact})" if contact else "")
            request = urllib.request.Request(url, headers={
                "User-Agent": identity, "Accept": "application/json, image/*;q=0.9"})
            try:
                with self.opener.open(request, timeout=8) as response:
                    length = response.headers.get("Content-Length")
                    if length and int(length) > limit:
                        raise ValueError("Provider response exceeds the size limit.")
                    deadline = time.monotonic()+20
                    chunks, size = [], 0
                    while True:
                        check_cancel(cancel)
                        if time.monotonic() > deadline:
                            raise ValueError("Provider request timed out.")
                        chunk = response.read(min(65536, limit+1-size))
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > limit:
                            raise ValueError("Provider response exceeds the size limit.")
                        chunks.append(chunk)
                    return b"".join(chunks)
            except urllib.error.HTTPError as error:
                if error.code in (429, 503):
                    retry = error.headers.get("Retry-After", "60")
                    try:
                        delay = float(retry)
                    except ValueError:
                        try:
                            delay = parsedate_to_datetime(retry).timestamp()-time.time()
                        except (ValueError, TypeError, OverflowError):
                            delay = 60
                    self.next_request[parsed.hostname] = time.monotonic()+max(1, min(86400, delay))
                error.close()
                raise
        finally:
            self.lock.release()


@dataclass(frozen=True)
class OnlineResult:
    track_id: int
    art_path: str = ""
    lyrics: str = ""
    message: str = ""


def cache_key(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def lucene(text):
    return re.sub(r'([+\-!(){}\[\]^"~*?:\\/&|])', r'\\\1', text)


class Providers:
    def __init__(self, cache, client=None):
        self.cache = Path(cache)
        self.client = client or HTTPClient()

    def lyrics(self, track, options, cancel):
        """Read or fetch just lyrics, without starting an artwork request."""
        check_cancel(cancel)
        if not options["show_lyrics"]:
            return ""
        local = display_lyrics(track.lyrics)
        instrumental = isinstance(track.lyrics, str) and track.lyrics.strip().casefold() in ("instrumental", "[instrumental]", "(instrumental)")
        if local or instrumental:
            return local
        return self._lyrics(track, options, options["contact"].strip(), cancel)

    def _fetch(self, url, destination, contact, cancel, limit, *, force=False, miss_seconds=6*3600):
        miss = destination.with_suffix(destination.suffix+".miss")
        if not force and destination.is_file():
            return destination.read_bytes()
        if not force and miss.exists() and time.time()-miss.stat().st_mtime < miss_seconds:
            return None
        try:
            data = self.client.get(url, contact, cancel, limit)
            check_cancel(cancel)
            atomic_write(destination, data)
            miss.unlink(missing_ok=True)
            return data
        except urllib.error.HTTPError as error:
            if error.code == 404:
                error.close()
                atomic_write(miss, b"not found\n")
                return None
            raise

    def _lyrics(self, track, options, contact, cancel):
        key = cache_key(track.artist, track.album, track.title, track.duration_ms, options["lyrics_url"])
        destination = self.cache / f"lyrics-v2-{key}.json"
        force = options.get("_refresh_lyrics", False)
        if not force:
            for path in (destination, self.cache / f"lyrics-{key}.json"):
                try:
                    record = json.loads(path.read_bytes())
                    if isinstance(record, dict):
                        if record_lyrics(record) or record.get("instrumental") is True:
                            return record_lyrics(record)
                        missed = record.get("_not_found")
                        if type(missed) in (int, float) and 0 <= time.time()-missed < 3600:
                            return ""
                except (ValueError, OSError, TypeError):
                    pass
        if not options["online_lyrics"]:
            return ""
        queries = lookup_queries(track)
        if not queries:
            return ""
        def fetch(url, limit=1024*1024):
            path = self.cache / f"lyrics-request-{cache_key(url)}.json"
            raw = self._fetch(url, path, contact, cancel, limit, force=force, miss_seconds=3600)
            if raw is None:
                return None
            try:
                value = json.loads(raw)
                if isinstance(value, dict) and not record_lyrics(value) and value.get("instrumental") is not True:
                    path.unlink(missing_ok=True)
                if value == []:
                    path.unlink(missing_ok=True)
                return value
            except (ValueError, TypeError):
                path.unlink(missing_ok=True)
                raise ValueError("Lyrics service returned invalid JSON.") from None
        record = None
        for query in queries:
            candidate = fetch(query_url(options["lyrics_url"], query))
            if isinstance(candidate, dict) and (record_lyrics(candidate) or candidate.get("instrumental") is True):
                record = candidate
                break
        endpoint = search_endpoint(options["lyrics_url"])
        if record is None and endpoint:
            parameters = {key: value for key, value in queries[-1].items() if key in ("artist_name", "track_name")}
            url = query_url(endpoint, parameters)
            record = best_record(track, fetch(url, 4*1024*1024))
            if record is None:
                (self.cache / f"lyrics-request-{cache_key(url)}.json").unlink(missing_ok=True)
        check_cancel(cancel)
        atomic_write(destination, json.dumps(record if record is not None else {"_not_found": time.time()}, ensure_ascii=False).encode())
        return record_lyrics(record)

    def lookup(self, track, options, cancel):
        art = track.art_path if track.art_path and Path(track.art_path).is_file() else ""
        lyrics = display_lyrics(track.lyrics)
        messages = []
        art_key = cache_key(track.album_artist, track.album, track.mbid, options["musicbrainz_url"], options["cover_art_url"])
        art_file = self.cache / f"cover-{art_key}.img"
        if not art and art_file.is_file():
            art = str(art_file)
        contact = options["contact"].strip()
        if not art and options["online_artwork"] and contact:
            try:
                release = ""
                try:
                    release = str(uuid.UUID(track.mbid))
                except (ValueError, AttributeError):
                    pass
                if not release and track.album != "Unknown album" and track.album_artist != "Unknown artist":
                    query = f'artist:"{lucene(track.album_artist)}" AND release:"{lucene(track.album)}"'
                    url = options["musicbrainz_url"].rstrip("/")+"/release/?"+urllib.parse.urlencode({"query": query, "fmt": "json", "limit": 5})
                    search_file = self.cache / f"release-{art_key}.json"
                    raw = self._fetch(url, search_file, contact, cancel, 1024*1024)
                    for item in json.loads(raw or b"{}").get("releases", []):
                        if int(item.get("score", 0)) >= 90 and item.get("cover-art-archive", {}).get("front"):
                            release = str(uuid.UUID(item["id"]))
                            break
                if release:
                    url = options["cover_art_url"].rstrip("/")+f"/release/{release}/front-500"
                    raw = self._fetch(url, art_file, contact, cancel, 8*1024*1024)
                    if raw:
                        art = str(art_file)
            except Cancelled:
                raise
            except Exception as error:
                messages.append(f"Artwork lookup unavailable: {error}")
        instrumental = isinstance(track.lyrics, str) and track.lyrics.strip().casefold() in ("instrumental", "[instrumental]", "(instrumental)")
        if not lyrics and not instrumental and options["show_lyrics"]:
            try:
                lyrics = self._lyrics(track, options, contact, cancel)
            except Cancelled:
                raise
            except Exception as error:
                messages.append(f"Lyrics lookup unavailable: {error}")
        check_cancel(cancel)
        return OnlineResult(track.id, art, lyrics if isinstance(lyrics, str) else "", " · ".join(messages))
