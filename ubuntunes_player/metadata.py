"""Validated library corrections and optional, atomic audio-tag writes."""
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import shutil
import tempfile
from uuid import UUID


FIELDS = {"title": "Title", "artist": "Artist", "album_artist": "Album artist", "album": "Album",
          "genre": "Genre", "year": "Year", "track_no": "Track number", "disc_no": "Disc number",
          "mbid": "MusicBrainz release ID", "lyrics": "Lyrics"}
NUMBERS = frozenset(("year", "track_no", "disc_no"))
TAG_KEYS = {"title": "title", "artist": "artist", "album_artist": "album-artist", "album": "album",
            "genre": "genre", "year": "datetime", "track_no": "track-number", "disc_no": "album-disc-number",
            "mbid": "musicbrainz-albumid", "lyrics": "lyrics"}


def validate_changes(changes):
    if not isinstance(changes, dict) or any(key not in FIELDS for key in changes):
        raise ValueError("Choose supported metadata fields to edit.")
    result = {}
    for key, value in changes.items():
        if key in NUMBERS:
            if isinstance(value, str):
                try:
                    value = int(value.strip() or "0")
                except ValueError:
                    raise ValueError(f"{FIELDS[key]} must be a whole number.") from None
            if type(value) is not int or not 0 <= value <= 9999:
                raise ValueError(f"{FIELDS[key]} must be between 0 and 9999; use 0 for unknown.")
        else:
            if not isinstance(value, str) or "\x00" in value:
                raise ValueError(f"{FIELDS[key]} must contain text without null characters.")
            if key != "lyrics":
                value = value.strip()
            if len(value.encode()) > (1024*1024 if key == "lyrics" else 16384) or (key != "lyrics" and any(c in value for c in "\r\n")):
                raise ValueError(f"{FIELDS[key]} is too long or contains multiple lines.")
            if key == "title" and not value:
                raise ValueError("Enter a track title.")
            if key == "artist" and not value:
                value = "Unknown artist"
            if key == "album" and not value:
                value = "Unknown album"
            if key == "mbid" and value:
                try:
                    value = str(UUID(value))
                except ValueError:
                    raise ValueError("MusicBrainz release ID must be a UUID or empty.") from None
        result[key] = value
    return result


def apply_changes(track, changes):
    try:
        tags = json.loads(track.tags)
    except (ValueError, TypeError):
        tags = {}
    if not isinstance(tags, dict):
        tags = {}
    for key, value in changes.items():
        if key == "year":
            tags.pop("date", None)
        if key == "disc_no":
            tags.pop("album-volume-number", None)
        if value:
            tags[TAG_KEYS[key]] = [str(value)]
        else:
            tags.pop(TAG_KEYS[key], None)
    return replace(track, **changes, tags=json.dumps(tags, ensure_ascii=False))


def source_snapshot(track):
    return {"fields": {key: getattr(track, key) for key in FIELDS}, "tags": track.tags}


def _write_file(path, changes):
    import mutagen
    from mutagen.id3 import ID3, TIT2, TPE1, TPE2, TALB, TCON, TDRC, TRCK, TPOS, TXXX, USLT
    from mutagen.mp4 import MP4
    audio = mutagen.File(path)
    if audio is None:
        raise ValueError("This audio format does not support tag writing here. Save library corrections instead.")
    if audio.tags is None:
        audio.add_tags()
    if isinstance(audio.tags, ID3):
        frames = {"title": TIT2, "artist": TPE1, "album_artist": TPE2, "album": TALB,
                  "genre": TCON, "year": TDRC, "track_no": TRCK, "disc_no": TPOS}
        for key, value in changes.items():
            if key in frames:
                frame = frames[key]
                old = audio.tags.get(frame.__name__)
                text = str(value) if value else ""
                if key in ("track_no", "disc_no") and old and "/" in str(old):
                    text += "/"+str(old).split("/", 1)[1]
                audio.tags.delall(frame.__name__)
                if value:
                    audio.tags.add(frame(encoding=3, text=[text]))
            elif key == "mbid":
                audio.tags.delall("TXXX:MusicBrainz Album Id")
                if value:
                    audio.tags.add(TXXX(encoding=3, desc="MusicBrainz Album Id", text=[value]))
            elif key == "lyrics":
                audio.tags.delall("USLT")
                if value:
                    audio.tags.add(USLT(encoding=3, lang="eng", desc="", text=value))
    elif isinstance(audio, MP4):
        keys = {"title": "\xa9nam", "artist": "\xa9ART", "album_artist": "aART", "album": "\xa9alb",
                "genre": "\xa9gen", "year": "\xa9day", "lyrics": "\xa9lyr",
                "mbid": "----:com.apple.iTunes:MusicBrainz Album Id", "track_no": "trkn", "disc_no": "disk"}
        for key, value in changes.items():
            atom = keys[key]
            if value:
                if key in ("track_no", "disc_no"):
                    total = audio.tags.get(atom, [(0, 0)])[0][1]
                    audio.tags[atom] = [(value, total)]
                else:
                    audio.tags[atom] = [value.encode() if key == "mbid" else str(value)]
            else:
                audio.tags.pop(atom, None)
    elif audio.__class__.__module__ in ("mutagen.flac", "mutagen.oggvorbis", "mutagen.oggopus", "mutagen.oggspeex", "mutagen.oggflac"):
        keys = {"album_artist": "albumartist", "year": "date", "track_no": "tracknumber",
                "disc_no": "discnumber", "mbid": "musicbrainz_albumid"}
        for key, value in changes.items():
            tag = keys.get(key, key)
            if value:
                audio.tags[tag] = [str(value)]
            else:
                audio.tags.pop(tag, None)
    else:
        raise ValueError("Tag writing supports MP3, FLAC, Ogg/Opus, M4A/MP4, WAV and AIFF. Save library corrections for other formats.")
    audio.save()


def write_tags(path, changes, *, cancel=None):
    changes = validate_changes(changes)
    if not changes:
        return
    try:
        import mutagen  # noqa: F401
    except ImportError:
        raise ValueError("Writing audio tags needs Mutagen. Install python3-mutagen, or save library corrections only.") from None
    path = Path(path)
    if path.is_symlink() or not path.is_file() or not os.access(path, os.W_OK):
        raise ValueError(f"Audio file is unavailable, read-only, or a symbolic link: {path}")
    before = path.stat()
    fd, name = tempfile.mkstemp(prefix=".ubuntunes-tags-", suffix=path.suffix, dir=path.parent)
    os.close(fd)
    temporary = Path(name)
    try:
        shutil.copy2(path, temporary)
        if cancel is not None and cancel.is_set():
            raise InterruptedError("Metadata editing cancelled.")
        _write_file(temporary, changes)
        if cancel is not None and cancel.is_set():
            raise InterruptedError("Metadata editing cancelled.")
        with temporary.open("rb") as output:
            os.fsync(output.fileno())
        after = path.stat()
        if path.is_symlink() or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
            raise ValueError("The audio file changed while editing. Reload its metadata and try again.")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class EditResult:
    saved: tuple
    errors: tuple


def save_metadata(database, track_ids, changes, *, write_files=False, reset=False, cancel=None):
    from .database import Database
    changes = validate_changes(changes)
    ids = tuple(dict.fromkeys(track_ids))
    with Database(database) as db:
        if not write_files or reset:
            if cancel is not None and cancel.is_set():
                return EditResult((), ())
            if reset:
                db.reset_metadata(ids)
            else:
                db.edit_metadata(ids, changes)
            return EditResult(ids, ())
        saved, errors = [], []
        for track_id in ids:
            if cancel is not None and cancel.is_set():
                break
            track = db.track(track_id)
            try:
                if track is None:
                    raise ValueError("Track is no longer in the library.")
                write_tags(track.path, changes, cancel=cancel)
                # A fresh source snapshot makes Reset library edits restore the
                # newly written file tags, while preserving other corrections.
                state = db.metadata_state(track_id)
                source = replace(track, **state["source"]["fields"], tags=state["source"]["tags"]) if state else track
                stat = Path(track.path).stat()
                db.upsert(replace(apply_changes(source, changes), size=stat.st_size, mtime=stat.st_mtime_ns//1000, available=1))
                db.edit_metadata((track_id,), changes)
                saved.append(track_id)
            except InterruptedError:
                break
            except Exception as error:
                errors.append((track_id, str(error)))
        return EditResult(tuple(saved), tuple(errors))
