"""Compatible JSON preferences with atomic, conflict-aware writes."""
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit

from .shortcuts import DEFAULTS as SHORTCUTS, validate as validate_shortcuts
from .appearance import APPEARANCE_DEFAULTS, COLOR_FIELDS
from .columns import DEFAULT_LAYOUT, normalize_layout
from .shuffle import HISTORY_LIMIT, validate_history_limit
from .remote_auth import REMOTE_DEFAULTS, validate_remote
from .relay_protocol import RELAY_DEFAULTS, validate_relay


DEFAULTS = {
    "version": 1, "theme": "system", "accent": "green", "controls_position": "bottom",
    "hide_extra_controls": True, "watched_directories": [], "show_lyrics": True,
    "online_artwork": False, "online_lyrics": False,
    "musicbrainz_url": "https://musicbrainz.org/ws/2", "cover_art_url": "https://coverartarchive.org",
    "lyrics_url": "https://lrclib.net/api/get", "contact": "", "volume": 0.75,
    "shuffle": False, "repeat": "off", "record_usage": True,
    "shuffle_history_limit": HISTORY_LIMIT,
    "window_width": 1380, "window_height": 860, "sidebar_width": 220, "details_width": 300,
    "shortcuts": SHORTCUTS,
    "column_layout": DEFAULT_LAYOUT, "metadata_write_files": False,
    **APPEARANCE_DEFAULTS,
    **REMOTE_DEFAULTS,
    **RELAY_DEFAULTS,
}


@dataclass(frozen=True)
class Paths:
    settings: Path
    database: Path
    cache: Path

    @classmethod
    def xdg(cls):
        return cls._xdg("ubuntunes")

    @classmethod
    def legacy_xdg(cls):
        return cls._xdg("neon-music")

    @classmethod
    def _xdg(cls, name):
        def directory(variable, fallback):
            value = os.environ.get(variable, "")
            return Path(value) if value and Path(value).is_absolute() else Path.home() / fallback
        return cls(directory("XDG_CONFIG_HOME", ".config") / name / "settings.json",
                   directory("XDG_DATA_HOME", ".local/share") / name / "library.sqlite3",
                   directory("XDG_CACHE_HOME", ".cache") / name)

    def prepare(self, legacy=None):
        for path in (self.settings.parent, self.database.parent, self.cache):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        if legacy is not None:
            from .migration import import_profile
            import_profile(self, legacy)


def normalize(data):
    if not isinstance(data, dict):
        raise ValueError("Settings must contain a JSON object.")
    result = deepcopy(DEFAULTS)
    result.update(deepcopy(data))
    for retired in ("watch_enabled", "rescan_seconds", "audio_effects", "download_directory",
                    "yt_dlp_path", "youtube_audio_format", "youtube_js_runtime", "relay_web_url"):
        result.pop(retired, None)
    if type(result["version"]) is not int or result["version"] != 1:
        raise ValueError("Unsupported settings version. Expected version 1.")
    for key, choices in {
        "theme": ("system", "dark", "light"), "accent": ("green", "purple", "blue", "pink", "red", "orange"),
        "controls_position": ("top", "bottom"), "repeat": ("off", "all", "one"),
    }.items():
        if result[key] not in choices:
            raise ValueError(f"{key} must be one of: {', '.join(choices)}.")
    for key in ("hide_extra_controls", "show_lyrics", "online_artwork", "online_lyrics", "shuffle", "record_usage", "metadata_write_files"):
        if type(result[key]) is not bool:
            raise ValueError(f"{key} must be true or false.")
    for key in COLOR_FIELDS:
        if not isinstance(result[key], str) or (result[key] and not re.fullmatch(r"#[0-9a-fA-F]{6}", result[key])):
            raise ValueError(f"{key} must be empty for the theme default or a #RRGGBB color.")
        result[key] = result[key].lower()
    if (not isinstance(result["font_family"], str) or len(result["font_family"]) > 200
            or any(ord(character) < 32 or ord(character) == 127 for character in result["font_family"])):
        raise ValueError("font_family must be a single-line font family name.")
    if type(result["font_size"]) not in (float, int) or not math.isfinite(result["font_size"]) or not 6 <= result["font_size"] <= 32:
        raise ValueError("font_size must be between 6 and 32 points.")
    result["column_layout"] = normalize_layout(result["column_layout"])
    result["shuffle_history_limit"] = validate_history_limit(result["shuffle_history_limit"])
    validate_remote(result)
    validate_relay(result)
    if (type(result["volume"]) not in (int, float) or not math.isfinite(result["volume"])
            or not 0 <= result["volume"] <= 1):
        raise ValueError("volume must be a number from 0 to 1.")
    for key in ("window_width", "window_height", "sidebar_width", "details_width"):
        if type(result[key]) is not int or not 100 <= result[key] <= 16384:
            raise ValueError(f"{key} must be an integer between 100 and 16384.")
    for key in ("musicbrainz_url", "cover_art_url", "lyrics_url"):
        if not isinstance(result[key], str):
            raise ValueError(f"{key} must be an HTTPS URL.")
        url = urlsplit(result[key])
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.fragment:
            raise ValueError(f"{key} must be an HTTPS URL without credentials or fragments.")
    if not isinstance(result["contact"], str) or any(c in result["contact"] for c in "\r\n\x00"):
        raise ValueError("contact must be a single line of text.")
    roots = result["watched_directories"]
    if not isinstance(roots, list) or any(not isinstance(p, str) or not p.strip() or "\x00" in p for p in roots):
        raise ValueError("watched_directories must contain nonempty folder paths.")
    if not isinstance(result["shortcuts"], dict):
        raise ValueError("shortcuts must contain a JSON object.")
    result["shortcuts"] = {**SHORTCUTS, **result["shortcuts"]}
    validate_shortcuts(result["shortcuts"])
    return result


def atomic_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(name):
            os.unlink(name)


class Settings:
    def __init__(self, path):
        self.path = Path(path)
        self.data = deepcopy(DEFAULTS)
        self.fingerprint = None
        self.reload()

    def _read(self):
        try:
            return self.path.read_bytes()
        except FileNotFoundError:
            return None

    @staticmethod
    def _hash(raw):
        return hashlib.sha256(raw).digest() if raw is not None else None

    def reload(self):
        raw = self._read()
        if raw is None:
            data = normalize({})
        else:
            def reject_constant(value):
                raise ValueError(f"Invalid JSON constant: {value}")
            data = normalize(json.loads(raw, parse_constant=reject_constant))
        self.data = data
        self.fingerprint = self._hash(raw)
        return data

    def changed(self):
        return self._hash(self._read()) != self.fingerprint

    def save(self, data=None):
        clean = normalize(self.data if data is None else data)
        if self.changed():
            raise ValueError("Settings changed in another editor. Reload them before saving.")
        raw = (json.dumps(clean, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
        atomic_write(self.path, raw)
        self.data = clean
        self.fingerprint = self._hash(raw)

    def roots(self):
        return list(dict.fromkeys(str(Path(p).expanduser().absolute()) for p in self.data["watched_directories"]))
