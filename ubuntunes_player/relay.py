"""Standalone, GTK-free relay API and browser server: python -m ubuntunes_player.relay."""
import argparse
import fcntl
from contextlib import contextmanager
from dataclasses import replace
import getpass
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import signal
import threading
from urllib.parse import urlsplit

from .config import atomic_write, normalize
from .database import Database
from .lyrics import display_lyrics
from .remote import ASSETS, MIME, _Access, _Handler, _HTTPServer, _RequestError
from .remote_auth import hash_password
from .relay_protocol import api_url
from .relay_store import RelayStore, StoreError
from .transcode import TranscodeCache


LOG = logging.getLogger(__name__)
SERVER_DEFAULTS = {"version": 1, "bind": "127.0.0.1", "port": 8770, "public_url": "",
    "data_dir": "", "upload_key": "", "admin_key": "", "username": "listener", "password_hash": "",
    "login_required": True, "allowed_origins": [], "storage_mb": 10240, "storage_policy": "cycle",
    "disk_reserve_mb": 256, "source_expiry_days": 0,
    "max_upload_mb": 128, "upload_slots": 2, "max_tracks": 250000, "catalog_mb": 128,
    "wait_seconds": 180, "transcode_cache_mb": 1024, "transcode_cache_days": 30, "transcode_mode": "mp3",
    "record_usage": True}
EDITABLE = ("storage_mb", "storage_policy", "disk_reserve_mb", "source_expiry_days", "max_upload_mb", "upload_slots", "transcode_cache_mb",
            "transcode_cache_days", "transcode_mode", "allowed_origins", "username", "login_required",
            "max_tracks", "catalog_mb", "wait_seconds", "record_usage")


def server_settings(data):
    if not isinstance(data, dict):
        raise ValueError("Relay settings must be a JSON object.")
    result = {**SERVER_DEFAULTS, **data}
    if result["version"] != 1 or type(result["version"]) is not int:
        raise ValueError("Unsupported relay configuration version.")
    result["public_url"] = api_url(result["public_url"], secure=True, empty=False)
    if not isinstance(result["data_dir"], str) or not Path(result["data_dir"]).is_absolute():
        raise ValueError("Set an absolute relay data directory.")
    if not isinstance(result["bind"], str) or not result["bind"] or any(c.isspace() for c in result["bind"]):
        raise ValueError("Invalid relay bind address.")
    for key in ("upload_key", "admin_key"):
        value = result[key]
        if not isinstance(value, str) or not 32 <= len(value) <= 256 or not re.fullmatch(r"[a-zA-Z0-9_-]+", value):
            raise ValueError("Generate separate upload/admin keys of at least 32 characters.")
    if hmac.compare_digest(result["upload_key"], result["admin_key"]):
        raise ValueError("Use different upload and admin keys.")
    if result["storage_policy"] not in ("cycle", "pause"):
        raise ValueError("storage_policy must be cycle or pause.")
    for key, lower, upper in (("port", 1024, 65535), ("storage_mb", 64, 1048576), ("disk_reserve_mb", 8, 1048576), ("source_expiry_days", 0, 3650),
                             ("max_upload_mb", 1, 2048), ("upload_slots", 1, 3), ("max_tracks", 1, 1000000),
                             ("catalog_mb", 1, 1024), ("wait_seconds", 1, 600)):
        if type(result[key]) is not int or not lower <= result[key] <= upper:
            raise ValueError(f"{key} must be between {lower} and {upper}.")
    validated = relay_options(result)
    result["allowed_origins"] = validated["remote_allowed_origins"]
    return result


def relay_options(settings, theme=None):
    return normalize({**(theme or {}), "remote_enabled": True, "remote_port": settings["port"],
        "record_usage": settings["record_usage"],
        "remote_auth_enabled": settings["login_required"], "remote_username": settings["username"],
        "remote_password_hash": settings["password_hash"], "remote_transcode_mode": settings["transcode_mode"],
        "remote_transcode_cache_mb": settings["transcode_cache_mb"], "remote_transcode_cache_days": settings["transcode_cache_days"],
        "remote_allowed_origins": settings["allowed_origins"], "remote_public_url": settings["public_url"]})


class RelayHandler(_Handler):
    def _key(self, role):
        value = self.headers.get("Authorization", "")
        expected = "Bearer "+self.server.settings[role+"_key"]
        if not hmac.compare_digest(value.encode(), expected.encode()):
            raise _RequestError(401, "A valid "+role+" key is required.")

    def _json_body(self, limit=2*1024**2):
        size = int(self.headers.get("Content-Length", "0"))
        if self.headers.get("Transfer-Encoding") or not 1 <= size <= limit:
            raise _RequestError(413, "This API request exceeds its size limit.")
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            raise _RequestError(415, "Send a JSON request.")
        value = json.loads(self.rfile.read(size))
        if not isinstance(value, dict):
            raise ValueError("JSON object required")
        return value

    def _dispatch(self, action):
        def guarded():
            try:
                action()
            except StoreError as error:
                raise _RequestError(error.status, str(error)) from None
        try:
            super()._dispatch(guarded)
        except (ConnectionError, TimeoutError):
            pass

    def _get(self):
        if self.route == "/client-config.js":
            # The relay's own player also works behind a reverse-proxy URL prefix.
            config = "globalThis.UBUNTUNES_CONFIG = "+json.dumps({"apiUrl": self.server.settings["public_url"]})+";\n"
            self._bytes(config.encode(), "text/javascript; charset=utf-8")
            return
        if self.route in ("/admin.html", "/admin.js"):
            name = self.route[1:]
            self._bytes((ASSETS / name).read_bytes(), "text/html; charset=utf-8" if name.endswith("html") else "text/javascript; charset=utf-8")
            return
        if self.route == "/admin-api/status":
            self._key("admin")
            self._json({"settings": {key: self.server.settings[key] for key in EDITABLE},
                        "library": self.server.store.statistics(), "transcoded": self.server.transcodes.statistics()})
            return
        if self.route == "/api/theme":
            self.server.refresh_theme()
            with self.server.access.lock:
                theme = dict(self.server.access.theme)
            with self.server.store.db() as db:
                catalog_revision = self.server.store._meta(db, "catalog_digest")
            self._json({**theme, "transcode_mode": self.server.transcodes.mode,
                        "transcode_available": self.server.transcodes.available, "relay": True,
                        "catalog_revision": catalog_revision})
            return
        match = re.fullmatch(r"/api/(prepare|stream-error)/([0-9]{1,16})", self.route)
        if match:
            self._require_login()
            track = self._track(match[2])
            state = self.server.store.status(track.id)
            if self.server.transcodes.contains(state["encoded_key"]):
                state.update(state="ready", prefer_mp3=True, retryable=False, error="")
            elif match[1] == "prepare":
                self.server.store.request(track.id)
                state = self.server.store.status(track.id)
            elif state["state"] == "ready":
                state["error"] = self.server.transcodes.error_for(track)
                state["state"] = "error"
            state.pop("encoded_key", None)
            self._json(state)
            return
        super()._get()

    def _post(self):
        if self.route.startswith("/uplink/"):
            self._key("upload")
            match = re.fullmatch(r"/uplink/upload/([0-9]{1,16})", self.route)
            if match:
                length = int(self.headers.get("Content-Length", "-1"))
                if self.headers.get("Transfer-Encoding"):
                    raise _RequestError(400, "Use a known upload length.")
                result = self.server.store.receive(int(match[1]), self.params.get("kind", ["audio"])[0],
                    self.headers.get("X-UbunTunes-Revision", ""), self.rfile, length,
                    bulk=self.headers.get("X-UbunTunes-Sync") == "full", cancel=self.server.cancel,
                    audio_format=self.headers.get("X-UbunTunes-Audio-Format", "original"))
            else:
                data = self._json_body()
                if self.route == "/uplink/poll":
                    result = self.server.store.heartbeat(data.get("source"), data.get("full") is True, data.get("limit", 1),
                        liked=data.get("liked") is True, starred=data.get("starred") is True, active=data.get("active"))
                elif self.route == "/uplink/queue":
                    result = self.server.store.queue_tracks(data.get("source"), data.get("ids"))
                elif self.route == "/uplink/catalog/begin":
                    result = self.server.store.begin(data.get("source"), data.get("snapshot"))
                elif self.route == "/uplink/catalog/batch":
                    result = self.server.store.batch(data.get("source"), data.get("snapshot"), data.get("records"))
                elif self.route == "/uplink/catalog/commit":
                    theme = data.get("theme", {})
                    if not isinstance(theme, dict):
                        raise _RequestError(400, "Invalid theme settings.")
                    # Only public appearance/lyrics preferences may travel from the desktop.
                    allowed = ("theme", "accent", "font_size", "font_family", "background_color", "surface_color",
                               "text_color", "muted_text_color", "accent_color", "show_lyrics", "online_lyrics",
                               "remote_preload_enabled", "remote_preload_tracks")
                    clean = {key: value for key, value in theme.items() if key in allowed}
                    relay_options(self.server.settings, clean)
                    result = self.server.store.commit(data.get("source"), data.get("snapshot"), data.get("playlists", []), clean)
                    self.server.refresh_theme()
                elif self.route == "/uplink/result":
                    self.server.store.report(data.get("id"), data.get("kind"), data.get("revision"), data.get("error", "Upload failed"), data.get("retry", 60))
                    result = {"ok": True}
                else:
                    raise _RequestError(404, "Unknown publisher endpoint.")
            self._json(result)
            return
        if self.route.startswith("/admin-api/"):
            self._key("admin")
            data = self._json_body()
            if self.route == "/admin-api/settings":
                changed = {key: value for key, value in data.items() if key in EDITABLE}
                if data.get("new_password"):
                    changed["password_hash"] = hash_password(data["new_password"])
                with self.server.settings_lock:
                    settings = server_settings({**self.server.settings, **changed})
                    atomic_write(self.server.config_path, (json.dumps(settings, indent=2)+"\n").encode())
                    self.server.settings.update(settings)
                    self.server.configure()
                    if any(key in changed for key in ("storage_mb", "storage_policy", "disk_reserve_mb", "source_expiry_days")):
                        self.server.store.prune()
            elif self.route == "/admin-api/clear-uploaded":
                self.server.store.prune(clear=True)
            elif self.route == "/admin-api/clear-transcoded":
                self.server.transcodes.clear()
            else:
                raise _RequestError(404, "Unknown admin endpoint.")
            self._json({"ok": True})
            return
        super()._post()

    def _lyrics(self, track):
        self._require_login()
        options = self.server.store.theme()
        if not options.get("show_lyrics", True):
            self._json({"track_id": track.id, "lyrics": ""})
            return
        with self.server.store.db() as db:
            record, ready, _ = self.server.store._record(db, track.id)
        if not ready and (record["has_lyrics"] or options.get("online_lyrics")):
            self.server.store.request(track.id, "lyrics")
            # Poll briefly in the background request, without delaying audio.
            import time
            deadline = time.monotonic()+20
            while time.monotonic() < deadline and not self.server.cancel.wait(.5):
                self._require_login()
                with self.server.store.db() as db:
                    _, ready, _ = self.server.store._record(db, track.id)
                if ready:
                    break
            track = self._track(str(track.id))
        self._json({"track_id": track.id, "lyrics": display_lyrics(track.lyrics),
                    "pending": bool(not ready and (record["has_lyrics"] or options.get("online_lyrics")))})

    def _file(self, track, *, artwork):
        if artwork and track.art_path:
            with self.server.store.lease(track.id, "art", self.server.cancel, self._require_login) as path:
                super()._file(replace(track, art_path=str(path)), artwork=True)
        else:
            super()._file(track, artwork=artwork)

    @contextmanager
    def _audio_open(self, track, profile):
        key = self.server.store.encoded(track.id)
        if profile == "mp3" and self.server.transcodes.contains(key):
            self._stream_mime = "audio/mpeg"
            with self.server.transcodes.lease_existing(key, self._require_login) as handle:
                yield handle
            return
        with self.server.store.lease(track.id, "audio", self.server.cancel, self._require_login,
                                     priority=getattr(self, "_preload_priority", 0)) as path:
            track = replace(track, path=str(path))
            already_mp3 = path.suffix.lower() == ".mp3"
            self._stream_mime = "audio/mpeg" if already_mp3 or profile == "mp3" else MIME.get(path.suffix[1:], "application/octet-stream")
            if profile == "mp3" and not already_mp3 and hasattr(self, "_preload_priority"):
                descriptor, candidate = self.server.transcodes._source(track.path)
                os.close(descriptor)
                if not self.server.transcodes.contains(candidate):
                    self._preload_generated = candidate
            opening = self._open(path) if already_mp3 else super()._audio_open(track, profile)
            with opening as handle:
                if profile == "mp3" and not already_mp3:
                    descriptor, key = self.server.transcodes._source(track.path)
                    os.close(descriptor)
                    self.server.store.encoded(track.id, key, revision=path.stem)
                yield handle

    def _audio_mime(self, track, converted):
        return self._stream_mime


class RelayHTTPServer(_HTTPServer):
    def __init__(self, settings, config_path):
        self.settings = settings
        self.settings_lock = threading.RLock()
        self.config_path = Path(config_path)
        directory = Path(settings["data_dir"])
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.process_lock = (directory / ".relay.lock").open("a+b")
        try:
            fcntl.flock(self.process_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.process_lock.close()
            raise ValueError("Another relay process is already using this data directory.") from None
        self.store = RelayStore(directory, settings)
        self.database_cache_kib = self.store.databases.CACHE_KIB
        self.usage_database = self.store.state_database
        self.store.prune()
        transcodes = TranscodeCache(self.store.directory / "cache/transcoded")
        access = _Access()
        access.update(relay_options(settings, self.store.theme()), False)
        transcodes.configure(relay_options(settings))
        super().__init__((settings["bind"], settings["port"]), self.store.database, access, None, transcodes, RelayHandler)
        self.preloader.discard = self.store.discard_preload
        self.password_writer = self._save_password
        self.configure()

    def _save_password(self, expected, encoded):
        with self.settings_lock:
            current = self.settings
            if (current["login_required"], current["username"], current["password_hash"]) != expected:
                raise _RequestError(409, "Login settings changed. Sign in again and retry.")
            disk = server_settings(json.loads(self.config_path.read_text()))
            if disk != current:
                raise _RequestError(409, "Server settings changed on disk. Reload them before changing the password.")
            settings = server_settings({**current, "password_hash": encoded})
            atomic_write(self.config_path, (json.dumps(settings, indent=2)+"\n").encode())
            current.update(settings)
            self.configure()

    def server_close(self):
        super().server_close()
        if hasattr(self, "process_lock"):
            self.process_lock.close()

    def refresh_theme(self):
        self.access.update(relay_options(self.settings, self.store.theme()), False)

    def configure(self):
        self.allowed_origins = set(self.settings["allowed_origins"])
        self.public_authorities = {urlsplit(self.settings["public_url"]).netloc.lower()}
        self.transcodes.configure(relay_options(self.settings))
        self.transcodes.minimum_free = self.settings["disk_reserve_mb"]*1024**2
        self.refresh_theme()


def initialize(path, public_url, web_origin=None, password=None):
    path = Path(path).absolute()
    if path.exists():
        raise ValueError("This configuration already exists; it has not been overwritten.")
    if password is None:
        password = getpass.getpass("Browser listener password: ")
        if password != getpass.getpass("Confirm password: "):
            raise ValueError("Passwords do not match.")
    settings = server_settings({"public_url": public_url, "data_dir": str(path.parent / "relay-data"),
        "upload_key": secrets.token_urlsafe(32), "admin_key": secrets.token_urlsafe(32),
        "password_hash": hash_password(password), "allowed_origins": [web_origin] if web_origin else []})
    atomic_write(path, (json.dumps(settings, indent=2)+"\n").encode())
    return settings


def main(argv=None):
    parser = argparse.ArgumentParser(description="UbunTunes outbound-upload music relay (Python + optional FFmpeg; no GTK)")
    parser.add_argument("--config", default="relay.json")
    parser.add_argument("--init", action="store_true")
    parser.add_argument("--public-url")
    parser.add_argument("--web-origin")
    args = parser.parse_args(argv)
    try:
        if args.init:
            if not args.public_url:
                parser.error("--init needs --public-url https://music.example.com")
            initialize(args.config, args.public_url, args.web_origin)
            print("Created", str(Path(args.config).absolute()))
            print("Desktop upload_key and separate web admin_key are stored in this private configuration.")
            print("Browser username: listener. Start the relay and open /admin.html to configure its limits.")
            return 0
        settings = server_settings(json.loads(Path(args.config).read_text()))
        server = RelayHTTPServer(settings, args.config)
    except (ValueError, OSError) as error:
        parser.exit(1, str(error)+"\n")
    stop = threading.Event()
    def maintenance():
        while not stop.wait(60):
            try:
                server.store.prune()
                server.transcodes.prune()
            except OSError:
                LOG.warning("Relay cache cleanup could not access its directory")
    thread = threading.Thread(target=maintenance, name="ubuntunes-relay-cleanup", daemon=True)
    thread.start()
    print("UbunTunes relay listening on", settings["bind"]+":"+str(settings["port"]))
    def terminate(*_):
        raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, terminate)
    try:
        server.serve_forever(poll_interval=.2)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.disconnect()
        server.server_close()
        server.transcodes.close()
        thread.join(timeout=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
