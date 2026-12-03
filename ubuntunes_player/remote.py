"""Optional, bounded HTTP music server. No GTK objects cross into request threads."""
from contextlib import closing, contextmanager
from copy import copy
import errno
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import stat
import threading
import time
from urllib.parse import parse_qs, urlsplit

from .appearance import palette
from .database import Database, Query
from .library import Cancelled, is_audio
from .lyrics import display_lyrics
from .remote_auth import hash_password, verify_password
from .remote_preload import Preloader
from .transcode import TranscodeCache, TranscodeError


LOG = logging.getLogger(__name__)
ASSETS = Path(__file__).with_name("remote_web")
COOKIE = "ubuntunes_remote"
SESSION_SECONDS = 12 * 60 * 60
MIME = {"mp3": "audio/mpeg", "mp2": "audio/mpeg", "flac": "audio/flac",
        "ogg": "audio/ogg", "oga": "audio/ogg", "opus": "audio/ogg",
        "wav": "audio/wav", "wave": "audio/wav", "m4a": "audio/mp4",
        "m4b": "audio/mp4", "aac": "audio/aac", "alac": "audio/mp4",
        "aif": "audio/aiff", "aiff": "audio/aiff", "wma": "audio/x-ms-wma",
        "mka": "audio/x-matroska", "ac3": "audio/ac3", "ape": "audio/ape"}


def local_urls(port):
    """Find local IPv4 links without contacting an external service."""
    addresses = {"127.0.0.1"}
    try:
        addresses.update(row[4][0] for row in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    try:
        import fcntl
        import struct
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            for _, interface in socket.if_nameindex():
                try:
                    result = fcntl.ioctl(probe, 0x8915, struct.pack("256s", interface.encode()[:15]))
                    addresses.add(socket.inet_ntoa(result[20:24]))
                except OSError:
                    pass
    except (ImportError, OSError):
        pass
    network = [address for address in sorted(addresses) if not ipaddress.ip_address(address).is_loopback
               and not ipaddress.ip_address(address).is_unspecified]
    return [f"http://{address}:{port}/" for address in ["127.0.0.1", *network]]


class _Access:
    def __init__(self):
        self.lock = threading.RLock()
        self.credentials = None
        self.sessions = {}
        self.attempts = {}
        self.media_sessions = {}
        self.password_lock = threading.Lock()

    def update(self, options, system_light):
        with self.lock:
            credentials = (options["remote_auth_enabled"], options["remote_username"], options["remote_password_hash"])
            if self.credentials != credentials:
                self.sessions.clear()
                self.attempts.clear()
                self.media_sessions.clear()
            self.credentials = credentials
            self.record_usage = options["record_usage"]
            self.lyrics_options = {key: options[key] for key in ("show_lyrics", "online_lyrics", "lyrics_url", "contact")}
            self.theme = {**palette(options, system_light), "font_family": options["font_family"],
                          "font_size": options["font_size"], "lyrics_enabled": options["show_lyrics"],
                          "preload_enabled": options["remote_preload_enabled"], "preload_tracks": options["remote_preload_tracks"]}

    def change_password(self, token, current, password, address, save):
        with self.password_lock:
            with self.lock:
                expected = self.credentials
                if not expected[0] or save is None:
                    raise _RequestError(404, "Password changes are unavailable.")
                if self.sessions.get(token, 0) <= time.monotonic():
                    raise _RequestError(401, "Please sign in to change your password.")
            # Reuse the login verifier and its bounded rate limiter, then discard
            # its temporary session. The original session must still be valid.
            verified, status = self.login(expected[1], current, address)
            if status != 200:
                raise _RequestError(status if status == 429 else 400,
                    "Too many attempts. Try again in a minute." if status == 429 else "Current password is incorrect.")
            self.logout(verified)
            encoded = hash_password(password)
            with self.lock:
                if self.credentials != expected or self.sessions.get(token, 0) <= time.monotonic():
                    raise _RequestError(409, "Your login changed. Sign in again before changing the password.")
            save(expected, encoded)

    def authorized(self, token):
        with self.lock:
            return not self.credentials[0] or self.sessions.get(token, 0) > time.monotonic()

    def login(self, username, password, address):
        now = time.monotonic()
        with self.lock:
            count, reset = self.attempts.get(address, (0, now + 60))
            if reset <= now:
                count, reset = 0, now + 60
            if count >= 12:
                return None, 429
            if len(self.attempts) >= 256 and address not in self.attempts:
                self.attempts.pop(next(iter(self.attempts)))
            self.attempts[address] = count + 1, reset
            credentials = self.credentials
        # Hash outside the lock so streaming remains responsive during a login.
        password_ok = verify_password(password, credentials[2])
        username_ok = hmac.compare_digest(username.encode("utf-8"), credentials[1].encode("utf-8"))
        with self.lock:
            if credentials != self.credentials or not credentials[0] or not (username_ok and password_ok):
                return None, 401
            self.sessions = {key: expires for key, expires in self.sessions.items() if expires > now}
            if len(self.sessions) >= 128:
                self.sessions.pop(next(iter(self.sessions)))
            token = secrets.token_urlsafe(32)
            self.sessions[token] = time.monotonic() + SESSION_SECONDS
            return token, 200

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)

    def media_token(self, parent):
        with self.lock:
            if not self.credentials[0] or self.sessions.get(parent, 0) <= time.monotonic():
                return ""
            self.media_sessions = {key: value for key, value in self.media_sessions.items()
                                   if self.sessions.get(value[0], 0) > time.monotonic()}
            for token, (owner, _) in self.media_sessions.items():
                if owner == parent:
                    return token
            token = secrets.token_urlsafe(32)
            self.media_sessions[token] = (parent, self.sessions[parent])
            return token

    def authorized_media(self, token):
        with self.lock:
            parent, expires = self.media_sessions.get(token, (None, 0))
            return expires > time.monotonic() and self.sessions.get(parent, 0) > time.monotonic()


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True
    request_queue_size = 16

    def __init__(self, address, database, access, providers=None, transcodes=None, handler=None):
        self.database = database
        self.access = access
        self.providers = providers
        self.transcodes = transcodes
        self.cancel = threading.Event()
        self.active = True
        self.slots = threading.BoundedSemaphore(24)
        self.connections = set()
        self.connections_lock = threading.Lock()
        self.hostnames = {"localhost", socket.gethostname().lower(), socket.getfqdn().lower(),
                          socket.gethostname().lower()+".local"}
        self.allowed_origins = set()
        self.public_authorities = set()
        self.password_writer = None
        super().__init__(address, handler or _Handler)
        self.preloader = Preloader()

    def process_request(self, request, address):
        request.settimeout(15)
        if not self.active or not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        with self.connections_lock:
            if not self.active:
                self.slots.release()
                self.shutdown_request(request)
                return
            self.connections.add(request)
        try:
            super().process_request(request, address)
        except Exception:
            self.release(request)
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.release(request)

    def release(self, request):
        with self.connections_lock:
            self.connections.discard(request)
        self.slots.release()

    def disconnect(self):
        self.active = False
        self.cancel.set()
        self.preloader.close()
        with self.connections_lock:
            for connection in list(self.connections):
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def server_close(self):
        if hasattr(self, "preloader"):
            self.preloader.close()
        super().server_close()

    def counter(self, key):
        if not self.access.record_usage:
            return
        try:
            with closing(sqlite3.connect(getattr(self, "usage_database", self.database), timeout=.5)) as db:
                db.execute("PRAGMA cache_size=-256")
                with db:
                    db.execute("INSERT INTO usage VALUES(?,1) ON CONFLICT(key) DO UPDATE SET value=value+1", (key,))
        except sqlite3.Error:
            LOG.debug("Remote counter could not be recorded")


class _RequestError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


class _Handler(BaseHTTPRequestHandler):
    server_version = "UbunTunes"
    sys_version = ""

    def log_message(self, *_):
        # Do not log credentials, session cookies, music searches or track paths.
        pass

    def do_GET(self):
        self._dispatch(self._get)

    def do_HEAD(self):
        self._dispatch(self._get)

    def do_POST(self):
        self._dispatch(self._post)

    def do_OPTIONS(self):
        self._dispatch(self._options)

    def _options(self):
        if self.headers.get("Origin") not in getattr(self.server, "allowed_origins", set()):
            raise _RequestError(403, "This web-player origin is not allowed by the API.")
        self._bytes(b"", "text/plain", 204, {"Access-Control-Allow-Methods": "GET, HEAD, POST, OPTIONS",
            "Access-Control-Allow-Headers": "Authorization, Content-Type, X-UbunTunes-Revision, X-UbunTunes-Sync",
            "Access-Control-Max-Age": "600"})

    def _dispatch(self, action):
        self.replied = False
        try:
            if len(self.path) > 4096:
                raise _RequestError(414, "Request is too long.")
            host = urlsplit("http://"+self.headers.get("Host", ""))
            if (len(self.headers.get_all("Host", [])) != 1 or host.username or host.password
                    or host.path or host.query or host.fragment
                    or (host.netloc.lower() not in getattr(self.server, "public_authorities", set()) and
                        (host.port != self.server.server_port or
                         host.hostname not in self.server.hostnames | {self.connection.getsockname()[0]}))):
                raise _RequestError(403, "Use the remote address shown in Settings → Remote.")
            url = urlsplit(self.path)
            if url.scheme or url.netloc or not url.path.startswith("/"):
                raise _RequestError(400, "Invalid request.")
            self.route = url.path
            self.params = parse_qs(url.query, max_num_fields=12)
            self.token = None
            try:
                cookies = SimpleCookie(self.headers.get("Cookie", ""))
                if COOKIE in cookies:
                    self.token = cookies[COOKIE].value
            except CookieError:
                pass
            authorization = self.headers.get("Authorization", "")
            if authorization.startswith("Bearer ") and not self.route.startswith(("/uplink/", "/admin-api/")):
                self.token = authorization[7:]
            origin = self.headers.get("Origin")
            permitted = origin in getattr(self.server, "allowed_origins", set())
            media = self.route.startswith(("/stream/", "/art/"))
            if origin and origin not in ("http://"+self.headers["Host"], "https://"+self.headers["Host"]) and not permitted:
                raise _RequestError(403, "Allow this web-player origin in the API's settings first.")
            if self.headers.get("Sec-Fetch-Site") == "cross-site" and not permitted and not media:
                raise _RequestError(403, "Open the remote directly to continue.")
            action()
        except _RequestError as error:
            if not self.replied:
                self._json({"error": error.message}, error.status)
        except TranscodeError as error:
            if not self.replied:
                self._json({"error": str(error)}, 503, {"Retry-After": "3"})
        except Cancelled:
            if not self.replied and self.server.active:
                self._json({"error": "Audio conversion cancelled. Try Play again."}, 503)
        except (ValueError, OverflowError):
            if not self.replied:
                self._json({"error": "Invalid request values."}, 400)
        except (ConnectionError, TimeoutError):
            pass
        except (OSError, sqlite3.Error):
            if not self.replied:
                self._json({"error": "The music library is temporarily unavailable. Try again."}, 503)

    def _reply(self, status, content_type, length, headers=None):
        self.replied = True
        self.send_response(status)
        origin = self.headers.get("Origin")
        cors = ({"Access-Control-Allow-Origin": origin, "Vary": "Origin",
                 "Access-Control-Expose-Headers": "Content-Length, Content-Range, Accept-Ranges, Retry-After"}
                if origin in getattr(self.server, "allowed_origins", set()) else {})
        for name, value in {
            "Content-Type": content_type, "Content-Length": str(length), "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy":
                "cross-origin" if getattr(self.server, "allowed_origins", set()) else "same-origin",
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                "connect-src 'self' https: http:; img-src 'self' https: http:; media-src 'self' https: http:; font-src 'self'; "
                "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            **cors, **(headers or {}),
        }.items():
            self.send_header(name, value)
        self.end_headers()

    def _bytes(self, data, content_type, status=200, headers=None):
        self._reply(status, content_type, len(data), headers)
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, data, status=200, headers=None):
        self._bytes(json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                    "application/json; charset=utf-8", status, headers)

    def _require_login(self):
        if not self._is_authorized():
            raise _RequestError(401, "Please sign in to listen.")

    def _is_authorized(self):
        media = self.route.startswith(("/stream/", "/art/"))
        cross_resource = media and self.headers.get("Sec-Fetch-Site") in ("same-site", "cross-site")
        bearer = self.headers.get("Authorization", "").startswith("Bearer ")
        ordinary = self.server.access.authorized(self.token)
        if cross_resource and self.server.access.credentials[0] and not bearer:
            ordinary = False
        return ordinary or (media and self.server.access.authorized_media(self.params.get("media", [""])[0]))

    def _integer(self, name, default=0, maximum=2**63-1):
        value = int(self.params.get(name, [str(default)])[0])
        if not 0 <= value <= maximum:
            raise ValueError(name)
        return value

    def _query(self):
        view = self.params.get("view", ["library"])[0]
        if view not in ("library", "liked", "starred", "playlist", "artist", "album"):
            raise ValueError("view")
        return Query(view, search=self.params.get("search", [""])[0],
                     artist=self.params.get("artist", [""])[0], album_key=self.params.get("album_key", [""])[0],
                     playlist=self._integer("playlist"))

    @staticmethod
    def _track_data(track):
        return {key: getattr(track, key) for key in
                ("id", "title", "artist", "album_artist", "album", "duration_ms", "liked", "starred", "available")} | {
                "album_key": Query.for_album(track).album_key, "has_art": bool(track.art_path),
                "mime_type": MIME.get(Path(track.path).suffix.lower()[1:], "application/octet-stream")}

    def _track(self, raw_id):
        track_id = int(raw_id)
        if not 1 <= track_id <= 2**63-1:
            raise ValueError("track id")
        with self._library() as db:
            track = db.track(track_id)
        if track is None:
            raise _RequestError(404, "Track is no longer in the library.")
        return track

    def _library(self):
        return Database(self.server.database, read_only=True, cache_kib=getattr(self.server, "database_cache_kib", None))

    def _lyrics(self, track):
        with self.server.access.lock:
            options = dict(self.server.access.lyrics_options)
        text = display_lyrics(track.lyrics) if options["show_lyrics"] else ""
        if not text and options["show_lyrics"] and self.server.providers:
            try:
                text = self.server.providers.lyrics(track, options, self.server.cancel)
            except Cancelled:
                return
            except Exception:
                # Missing lyrics and provider failures should not distract from music.
                LOG.debug("Remote lyrics lookup unavailable")
        self._require_login()
        with self.server.access.lock:
            if not self.server.access.lyrics_options["show_lyrics"]:
                text = ""
        self._json({"track_id": track.id, "lyrics": display_lyrics(text)})

    def _get(self):
        if self.route == "/favicon.ico":
            self._bytes(b"", "image/x-icon", status=204)
            return
        static = {"/": ("index.html", "text/html; charset=utf-8"),
                  "/remote.css": ("remote.css", "text/css; charset=utf-8"),
                  "/playback.js": ("playback.js", "text/javascript; charset=utf-8"),
                  "/client-config.js": ("client-config.js", "text/javascript; charset=utf-8"),
                  "/connection.js": ("connection.js", "text/javascript; charset=utf-8"),
                  "/remote.js": ("remote.js", "text/javascript; charset=utf-8")}
        if self.route in static:
            filename, content_type = static[self.route]
            self._bytes((ASSETS / filename).read_bytes(), content_type)
            if self.route == "/" and self.command == "GET":
                self.server.counter("remote_visits")
            return
        if self.route == "/api/theme":
            with self.server.access.lock:
                theme = dict(self.server.access.theme)
            theme.update(transcode_mode=self.server.transcodes.mode, transcode_available=self.server.transcodes.available)
            self._json(theme)
            return
        if self.route == "/api/session":
            with self.server.access.lock:
                session = {"login_required": self.server.access.credentials[0],
                           "authenticated": self.server.access.authorized(self.token),
                           "password_change": bool(self.server.access.credentials[0] and getattr(self.server, "password_writer", None))}
            if session["login_required"] and session["authenticated"]:
                session["media_token"] = self.server.access.media_token(self.token)
            self._json(session)
            return
        self._require_login()
        if self.route == "/api/playlists":
            with self._library() as db:
                self._json({"playlists": db.playlists()})
        elif self.route == "/api/queue":
            with self._library() as db:
                ids = db.ids(self._query())
            self._json({"ids": ids})
        elif match := re.fullmatch(r"/api/(track|lyrics|stream-error)/([0-9]{1,19})", self.route):
            track = self._track(match[2])
            if match[1] == "lyrics":
                self._lyrics(track)
            elif match[1] == "stream-error":
                self._json({"error": self.server.transcodes.error_for(track)})
            else:
                self._json(self._track_data(track))
        elif self.route == "/api/tracks":
            query = self._query()
            limit, offset = self._integer("limit", 100, 200), self._integer("offset", 0, 10**9)
            if limit == 0:
                raise ValueError("limit")
            with self._library() as db:
                tracks = [self._track_data(track) for track in db.tracks(query, limit=limit, offset=offset)]
                self._json({"tracks": tracks, "total": db.count(query), "offset": offset})
        elif re.fullmatch(r"/(stream|art)/[0-9]{1,19}", self.route):
            kind, raw_id = self.route.strip("/").split("/")
            track = self._track(raw_id)
            self._file(track, artwork=kind == "art")
        else:
            raise _RequestError(404, "Not found.")

    def _post(self):
        origin = self.headers.get("Origin")
        if (origin is not None and origin not in ("http://"+self.headers["Host"], "https://"+self.headers["Host"])
                and origin not in getattr(self.server, "allowed_origins", set())):
            raise _RequestError(403, "Open the remote directly to continue.")
        if self.route not in ("/api/login", "/api/logout", "/api/password", "/api/prefetch"):
            raise _RequestError(404, "Not found.")
        if self.route in ("/api/password", "/api/prefetch"):
            self._require_login()
        length = int(self.headers.get("Content-Length", "0"))
        maximum = 16384 if self.route == "/api/password" else 8192
        if self.headers.get("Transfer-Encoding") or not 1 <= length <= maximum:
            raise _RequestError(413, "Invalid login request size.")
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            raise _RequestError(415, "Send JSON to this endpoint.")
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise ValueError("JSON object required")
        if self.route == "/api/prefetch":
            self._prefetch(data)
            return
        if self.route == "/api/password":
            current, new = data.get("current_password"), data.get("new_password")
            if not isinstance(current, str) or len(current) > 1024:
                raise ValueError("current password")
            self.server.access.change_password(self.token, current, new, self.client_address[0], getattr(self.server, "password_writer", None))
            if getattr(self.server, "preloader", None):
                self.server.preloader.forget()
            self._json({"ok": True, "reauthenticate": True}, headers={"Set-Cookie": f"{COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"})
            return
        if self.route == "/api/logout":
            if getattr(self.server, "preloader", None):
                self.server.preloader.forget(self.token)
            self.server.access.logout(self.token)
            self._json({"ok": True}, headers={"Set-Cookie": f"{COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"})
            return
        username, password = data.get("username"), data.get("password")
        if not isinstance(username, str) or len(username) > 100 or not isinstance(password, str) or len(password) > 1024:
            raise ValueError("credentials")
        token, status = self.server.access.login(username, password, self.client_address[0])
        if status != 200:
            self._json({"error": "Too many attempts. Try again in a minute." if status == 429 else "Incorrect username or password."},
                       status, {"Retry-After": "60"} if status == 429 else None)
            return
        self._json({"ok": True, "token": token, "media_token": self.server.access.media_token(token)},
                   headers={"Set-Cookie": f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_SECONDS}"})

    def _prefetch(self, data):
        client, items = data.get("client"), data.get("tracks", [])
        if not isinstance(client, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{16,80}", client) or not isinstance(items, list):
            raise ValueError("preload plan")
        with self.server.access.lock:
            theme = dict(self.server.access.theme)
        if len(items) > theme["preload_tracks"]:
            raise ValueError("too many upcoming tracks")
        current = data.get("current")
        if current is not None and (type(current) is not int or current < 1):
            raise ValueError("current track")
        entries = []
        if theme["preload_enabled"]:
            seen = set()
            for item in items:
                if not isinstance(item, dict) or type(item.get("id")) is not int or item.get("format") not in ("original", "mp3"):
                    raise ValueError("upcoming track")
                if item["id"] not in seen:
                    entries.append((self._track(str(item["id"])), item["format"]))
                    seen.add(item["id"])
        owner = (self.token, client)
        states = self.server.preloader.replace(owner, entries, current if theme["preload_enabled"] else None, self._prepare_audio)
        self._json({"tracks": states})

    def _prepare_audio(self, track, format, cancel, priority):
        worker = copy(self)
        original = self._require_login
        def authorize():
            if cancel.is_set() or not self.server.active:
                raise Cancelled("Upcoming song preparation cancelled")
            original()
        worker._require_login = authorize
        worker._preload_priority = priority
        @contextmanager
        def prepared():
            try:
                # Direct desktop playback can identify its conversion before opening.
                if format == "mp3":
                    try:
                        descriptor, key = self.server.transcodes._source(track.path)
                        os.close(descriptor)
                        if not self.server.transcodes.contains(key):
                            worker._preload_generated = key
                    except TranscodeError:
                        pass  # A relay may still be waiting for its desktop upload.
                with worker._audio_open(track, format) as handle:
                    yield handle
            finally:
                if getattr(worker, "_preload_generated", None):
                    self.server.transcodes.discard(worker._preload_generated)
        return prepared()

    @contextmanager
    def _open(self, path):
        descriptor = None
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise OSError("Not a regular file")
            handle = os.fdopen(descriptor, "rb")
            descriptor = None
        except (OSError, ValueError):
            raise _RequestError(404, "Music file is unavailable. Reconnect its drive and try again.") from None
        finally:
            if descriptor is not None:
                os.close(descriptor)
        with handle:
            yield handle

    def _file(self, track, *, artwork):
        path = track.art_path if artwork else track.path
        if not path or not Path(path).is_absolute() or (not artwork and not is_audio(path)):
            raise _RequestError(404, "File is unavailable.")
        profile = self.params.get("format", ["original"])[0] if not artwork else "original"
        if profile not in ("original", "mp3"):
            raise _RequestError(400, "Unknown audio format. Use original or mp3.")
        converted = profile == "mp3"
        opening = self._open(path) if artwork else self._audio_open(track, profile)
        with opening as handle:
            self._require_login()
            size = os.fstat(handle.fileno()).st_size
            if artwork:
                if size > 16*1024*1024:
                    raise _RequestError(404, "Artwork is unavailable.")
                magic = handle.read(12)
                mime = ("image/png" if magic.startswith(b"\x89PNG\r\n\x1a\n") else
                        "image/jpeg" if magic.startswith(b"\xff\xd8\xff") else
                        "image/gif" if magic.startswith((b"GIF87a", b"GIF89a")) else
                        "image/webp" if magic[:4] == b"RIFF" and magic[8:12] == b"WEBP" else None)
                if mime is None:
                    raise _RequestError(404, "Artwork is unavailable.")
            else:
                mime = self._audio_mime(track, converted)
            start, end, status = 0, size-1, 200
            headers = {"Accept-Ranges": "bytes"}
            requested = self.headers.get("Range") if not artwork else None
            if requested is not None:
                match = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", requested)
                valid = bool(match and any(match.groups()) and size)
                if valid:
                    first, last = match.groups()
                    if first:
                        start, end = int(first), min(int(last), size-1) if last else size-1
                    else:
                        start = max(0, size-int(last))
                    valid = start < size and end >= start
                if not valid:
                    self._reply(416, mime, 0, {**headers, "Content-Range": f"bytes */{size}"})
                    return
                status = 206
                headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            self._reply(status, mime, max(0, end-start+1), headers)
            if self.command == "HEAD":
                return
            if not artwork and start == 0:
                self.server.counter("remote_streams")
            handle.seek(start)
            remaining = end-start+1
            while remaining > 0 and self.server.active and self._is_authorized():
                block = handle.read(min(64*1024, remaining))
                if not block:
                    break
                self.wfile.write(block)
                remaining -= len(block)

    def _audio_open(self, track, profile):
        return (self.server.transcodes.lease(track, self.server.cancel, self._require_login)
                if profile == "mp3" else self._open(track.path))

    def _audio_mime(self, track, converted):
        return "audio/mpeg" if converted else MIME.get(Path(track.path).suffix.lower()[1:], "application/octet-stream")


class RemoteServer:
    """Own the listener from the application thread; changes never touch GTK here."""
    def __init__(self, database, *, host="0.0.0.0", providers=None, cache=None, settings_path=None):
        self.database = Path(database)
        self.host = host
        self.providers = providers
        cache = Path(cache) if cache is not None else (providers.cache if providers else self.database.parent / "cache")
        self.transcodes = TranscodeCache(cache / "transcoded")
        self.server = None
        self.thread = None
        self.access = _Access()
        self.error = ""
        self.settings_path = settings_path
        self.system_light = False
        self.password_lock = threading.Lock()

    @property
    def running(self):
        return self.server is not None

    @property
    def urls(self):
        return local_urls(self.server.server_port) if self.server else []

    def configure(self, options, system_light=False):
        self.system_light = system_light
        self.access.update(options, system_light)
        self.transcodes.configure(options)
        if not options["remote_enabled"]:
            self.stop()
            self.error = ""
            return
        if self.server and self.server.server_port == options["remote_port"]:
            self._configure_origins(options)
            return
        self.stop()
        try:
            server = _HTTPServer((self.host, options["remote_port"]), self.database, self.access, self.providers, self.transcodes)
        except OSError as error:
            reason = "The port is already in use." if error.errno == errno.EADDRINUSE else (error.strerror or "The listener could not be opened.")
            self.error = f"Could not start Remote on port {options['remote_port']}. {reason} Choose another port in Settings → Remote and Apply."
            return
        self.server = server
        server.password_writer = self._save_password if self.settings_path is not None else None
        self._configure_origins(options)
        self.error = ""
        self.thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .1}, name="ubuntunes-remote", daemon=True)
        self.thread.start()

    def _save_password(self, expected, encoded):
        from .config import Settings
        with self.password_lock:
            settings = Settings(self.settings_path)
            data = settings.data
            if (data["remote_auth_enabled"], data["remote_username"], data["remote_password_hash"]) != expected:
                raise _RequestError(409, "Login settings changed. Sign in again and retry.")
            settings.save({**data, "remote_password_hash": encoded})
            self.access.update(settings.data, self.system_light)

    def _configure_origins(self, options):
        self.server.allowed_origins = set(options.get("remote_allowed_origins", []))
        public = options.get("remote_public_url", "")
        self.server.public_authorities = {urlsplit(public).netloc.lower()} if public else set()

    def stop(self):
        self.transcodes.cancel_jobs()
        if self.server:
            self.server.disconnect()
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=2)
            self.server = self.thread = None
        with self.access.lock:
            self.access.sessions.clear()

    def close(self):
        self.stop()
        self.transcodes.close()
