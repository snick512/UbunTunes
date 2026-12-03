"""Public catalog records and validated connection/transfer preferences."""
import hashlib
import ipaddress
import json
from pathlib import Path
import re
from urllib.parse import urlsplit, urlunsplit


RELAY_DEFAULTS = {
    "relay_enabled": False, "relay_url": "", "relay_upload_key": "",
    "relay_sync_all": False, "relay_upload_workers": 1, "relay_upload_kbps": 1024,
    "relay_sync_liked": False, "relay_sync_starred": False,
    "relay_upload_mp3": False,
    "relay_daily_mb": 1024, "relay_max_upload_mb": 128, "relay_metadata_seconds": 60,
    "relay_schedule_enabled": False, "relay_schedule_start": "00:00", "relay_schedule_end": "00:00",
    "relay_sync_interval_minutes": 0,
    "remote_allowed_origins": [], "remote_public_url": "",
}
HASH = re.compile(r"[0-9a-f]{64}")
KINDS = ("audio", "art", "lyrics")
TEXT_FIELDS = ("title", "artist", "album_artist", "album", "genre")
NUMBER_FIELDS = ("year", "track_no", "disc_no", "duration_ms", "size", "mtime", "liked", "starred")


def api_url(value, *, secure=False, empty=True, origin=False):
    if value == "" and empty:
        return ""
    if not isinstance(value, str) or len(value) > 2048 or any(c.isspace() or ord(c) < 32 for c in value):
        raise ValueError("Enter a valid HTTP or HTTPS URL without spaces.")
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        raise ValueError("The API URL has an invalid port.") from None
    if (parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or "%" in parsed.netloc or "\\" in value
            or any(part in (".", "..") for part in parsed.path.split("/")) or "%" in parsed.path):
        raise ValueError("Enter an HTTP(S) URL without credentials, query strings or fragments.")
    local = parsed.hostname == "localhost"
    try:
        local = local or ipaddress.ip_address(parsed.hostname).is_loopback
    except ValueError:
        pass
    if secure and parsed.scheme != "https" and not local:
        raise ValueError("Relay uploads require HTTPS; HTTP is supported only on loopback for local testing.")
    if origin and parsed.path not in ("", "/"):
        raise ValueError("A web origin must contain only the scheme, hostname and optional port.")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("Invalid URL port.")
    host = parsed.hostname.lower()
    authority = "["+host+"]" if ":" in host else host
    if port is not None and (parsed.scheme, port) not in (("https", 443), ("http", 80)):
        authority += ":"+str(port)
    return urlunsplit((parsed.scheme, authority, parsed.path.rstrip("/"), "", ""))


def validate_relay(options):
    for key in ("relay_enabled", "relay_sync_all", "relay_sync_liked", "relay_sync_starred", "relay_schedule_enabled", "relay_upload_mp3"):
        if type(options[key]) is not bool:
            raise ValueError(f"{key} must be true or false.")
    options["relay_url"] = api_url(options["relay_url"], secure=True)
    options["remote_public_url"] = api_url(options["remote_public_url"])
    key = options["relay_upload_key"]
    if not isinstance(key, str) or len(key) > 256 or any(c.isspace() or ord(c) < 32 for c in key):
        raise ValueError("The relay upload key must be a single token without spaces.")
    if options["relay_enabled"] and (not options["relay_url"] or len(key) < 24):
        raise ValueError("Enter the relay API URL and its desktop upload key before enabling the relay.")
    for name, lower, upper in (("relay_upload_workers", 1, 3), ("relay_upload_kbps", 0, 1048576),
                              ("relay_daily_mb", 0, 1048576), ("relay_max_upload_mb", 1, 2048),
                              ("relay_metadata_seconds", 15, 3600), ("relay_sync_interval_minutes", 0, 1440)):
        if type(options[name]) is not int or not lower <= options[name] <= upper:
            raise ValueError(f"{name} must be an integer between {lower} and {upper}.")
    for key in ("relay_schedule_start", "relay_schedule_end"):
        if not isinstance(options[key], str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", options[key]):
            raise ValueError("Relay sync times must use 24-hour HH:MM, such as 22:00 or 06:30.")
    origins = options["remote_allowed_origins"]
    if not isinstance(origins, list) or len(origins) > 32:
        raise ValueError("Specify up to 32 allowed web-player origins.")
    options["remote_allowed_origins"] = list(dict.fromkeys(api_url(value, origin=True, empty=False) for value in origins))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def catalog_record(track, art_stamps=None):
    from .database import Query
    record = {field: getattr(track, field) for field in (*TEXT_FIELDS, *NUMBER_FIELDS)}
    record.update(id=track.id, extension=Path(track.path).suffix.lower().lstrip("."),
                  album_id=Query.for_album(track).album_key)
    record["revision"] = digest((track.id, track.path, track.size, track.mtime))
    art_stamps = {} if art_stamps is None else art_stamps
    if track.art_path not in art_stamps:
        try:
            info = Path(track.art_path).lstat() if track.art_path else None
            stamp = (info.st_size, info.st_mtime_ns) if info else None
        except OSError:
            stamp = None
        art_stamps[track.art_path] = digest((track.art_path, stamp)) if track.art_path else ""
    record["art_revision"] = art_stamps[track.art_path]
    record["lyrics_revision"] = digest((track.lyrics, track.title, track.artist, track.album))
    record["has_lyrics"] = bool(track.lyrics.strip())
    return record


def clean_record(record):
    from .library import AUDIO_EXTENSIONS
    if not isinstance(record, dict) or type(record.get("id")) is not int or not 1 <= record["id"] <= 2**53-1:
        raise ValueError("Invalid catalog track ID.")
    result = {"id": record["id"]}
    for name in TEXT_FIELDS:
        value = record.get(name, "")
        if not isinstance(value, str) or len(value.encode()) > 16384 or any(c in value for c in "\x00\r\n"):
            raise ValueError("Invalid catalog text.")
        result[name] = value
    for name in NUMBER_FIELDS:
        value = record.get(name, 0)
        if type(value) is not int or not 0 <= value <= 2**63-1:
            raise ValueError("Invalid catalog number.")
        result[name] = value
    for name in ("revision", "album_id", "lyrics_revision"):
        value = record.get(name, "")
        if not isinstance(value, str) or not HASH.fullmatch(value):
            raise ValueError("Invalid catalog revision.")
        result[name] = value
    art = record.get("art_revision", "")
    if not isinstance(art, str) or (art and not HASH.fullmatch(art)):
        raise ValueError("Invalid artwork revision.")
    result["art_revision"] = art
    extension = record.get("extension")
    if not isinstance(extension, str) or extension not in AUDIO_EXTENSIONS:
        raise ValueError("Unsupported catalog audio extension.")
    result["extension"] = extension
    if type(record.get("has_lyrics")) is not bool:
        raise ValueError("Invalid lyrics flag.")
    result["has_lyrics"] = record["has_lyrics"]
    return result
