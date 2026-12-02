"""Manual, cancellable library indexing. No directory monitors or timers."""
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import threading
import time

from .config import atomic_write
from .database import Database, Track

AUDIO_EXTENSIONS = frozenset("mp3 flac ogg oga opus wav wave m4a m4b aac wma ape aif aiff alac mp2 ac3 mka".split())


class Cancelled(Exception):
    pass


def check_cancel(cancel):
    if cancel.is_set():
        raise Cancelled("Scan cancelled. Files already indexed were kept.")


def is_audio(path):
    return Path(path).suffix.lower().lstrip(".") in AUDIO_EXTENSIONS


def sidecar_lyrics(path):
    for suffix in (".lrc", ".txt"):
        candidate = Path(path).with_suffix(suffix)
        try:
            if candidate.stat().st_size <= 1024*1024:
                with candidate.open("rb") as handle:
                    data = handle.read(1024*1024+1)
                if len(data) <= 1024*1024:
                    return data.decode("utf-8", errors="replace")
        except OSError:
            pass
    return ""


def folder_art(folder):
    try:
        entries = {p.name.casefold(): p for p in Path(folder).iterdir() if p.is_file()}
        for stem in ("cover", "folder", "front"):
            for suffix in (".jpg", ".png", ".jpeg"):
                if stem+suffix in entries:
                    return str(entries[stem+suffix])
    except OSError:
        pass
    return ""


def gst_modules():
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
    return Gst


def discover(path, cache, cancel):
    """Decode silently to preroll, polling in short intervals for cancellation."""
    Gst = gst_modules()
    path = Path(path)
    stat = path.stat()
    pipeline = Gst.ElementFactory.make("playbin", None)
    audio = Gst.ElementFactory.make("fakesink", None)
    video = Gst.ElementFactory.make("fakesink", None)
    if pipeline is None or audio is None or video is None:
        raise RuntimeError("GStreamer playback plugins are missing (playbin / fakesink).")
    pipeline.set_property("audio-sink", audio)
    pipeline.set_property("video-sink", video)
    pipeline.set_property("flags", 2)  # Audio only; never opens video or audio devices.
    pipeline.set_property("uri", path.as_uri())
    tags = Gst.TagList.new_empty()
    try:
        pipeline.set_state(Gst.State.PAUSED)
        deadline = time.monotonic()+10
        ready = False
        bus = pipeline.get_bus()
        while time.monotonic() < deadline:
            check_cancel(cancel)
            message = bus.timed_pop_filtered(50*Gst.MSECOND,
                Gst.MessageType.TAG | Gst.MessageType.ASYNC_DONE | Gst.MessageType.ERROR | Gst.MessageType.EOS)
            if message is None:
                continue
            if message.type == Gst.MessageType.ERROR:
                error, _ = message.parse_error()
                raise ValueError(error.message)
            if message.type == Gst.MessageType.TAG:
                tags.insert(message.parse_tag(), Gst.TagMergeMode.REPLACE)
            if message.type in (Gst.MessageType.ASYNC_DONE, Gst.MessageType.EOS):
                ready = True
                break
        if not ready:
            raise ValueError("Metadata discovery timed out.")
        while True:
            message = bus.pop_filtered(Gst.MessageType.TAG)
            if message is None:
                break
            tags.insert(message.parse_tag(), Gst.TagMergeMode.REPLACE)
        ok, duration = pipeline.query_duration(Gst.Format.TIME)
        duration_ms = int(duration // Gst.MSECOND) if ok and 0 < duration < Gst.CLOCK_TIME_NONE else 0
        rate = channels = 0
        caps = audio.get_static_pad("sink").get_current_caps()
        if caps and caps.get_size():
            structure = caps.get_structure(0)
            rate = structure.get_value("rate") if structure.has_field("rate") else 0
            channels = structure.get_value("channels") if structure.has_field("channels") else 0
        serialized = {}
        for n in range(tags.n_tags()):
            name = tags.nth_tag_name(n)
            values = []
            for i in range(tags.get_tag_size(name)):
                value = tags.get_value_index(name, i)
                if isinstance(value, (str, int, float, bool)):
                    values.append(str(value)[:4096])
                elif hasattr(value, "to_iso8601_string"):
                    values.append(value.to_iso8601_string())
            if values:
                serialized[name] = values

        def text(*names, default=""):
            for name in names:
                values = serialized.get(name)
                if values and values[0].strip():
                    return values[0].strip()
            return default

        def number(*names):
            try:
                return max(0, int(float(text(*names))))
            except (ValueError, OverflowError):
                return 0

        mtime = stat.st_mtime_ns // 1000
        art = ""
        for name in ("image", "preview-image"):
            if not tags.get_tag_size(name):
                continue
            sample = tags.get_value_index(name, 0)
            buffer = sample.get_buffer() if hasattr(sample, "get_buffer") else None
            if buffer is not None and 0 < buffer.get_size() <= 8*1024*1024:
                key = hashlib.sha256(f"{path}:{mtime}".encode()).hexdigest()
                destination = Path(cache) / f"embedded-{key}.img"
                atomic_write(destination, buffer.extract_dup(0, buffer.get_size()))
                art = str(destination)
                break
        artist = text("artist", default="Unknown artist")
        bitrate = number("bitrate", "nominal-bitrate")
        if not bitrate and duration_ms:
            bitrate = int(stat.st_size*8000/duration_ms)
        date = text("datetime", "date")[:4]
        return Track(path=str(path), title=text("title", default=path.stem), artist=artist,
            album_artist=text("album-artist", default=artist), album=text("album", default="Unknown album"),
            genre=text("genre"), codec=text("audio-codec", "codec"), filetype=path.suffix.lstrip(".").upper(),
            mbid=text("musicbrainz-albumid"), lyrics=text("lyrics") or sidecar_lyrics(path),
            art_path=art or folder_art(path.parent), tags=json.dumps(serialized, ensure_ascii=False),
            year=int(date) if date.isdigit() else 0, track_no=number("track-number"),
            disc_no=number("album-disc-number", "album-volume-number"), bitrate=bitrate, sample_rate=rate or 0,
            channels=channels or 0, duration_ms=duration_ms, size=stat.st_size, mtime=mtime)
    finally:
        pipeline.set_state(Gst.State.NULL)


@dataclass
class ScanResult:
    indexed: int = 0
    unchanged: int = 0
    failed: int = 0
    cancelled: bool = False
    warnings: tuple = ()
    unavailable_folders: tuple = ()

    def message(self):
        prefix = ("Scan cancelled; indexed files kept" if self.cancelled else
                  "Library folders unavailable" if self.unavailable_folders else "Library updated")
        text = f"{prefix} · {self.indexed} indexed · {self.unchanged} unchanged · {self.failed} skipped"
        return text + (" · " + self.warnings[0] if self.warnings else "")


def scan(database, cache, roots, cancel=None, progress=None, metadata=discover):
    cancel = cancel or threading.Event()
    result = ScanResult()
    warnings = []
    unavailable_folders = []
    roots = list(dict.fromkeys(Path(p).expanduser().absolute() for p in roots))
    seen = set()
    art_cache = {}
    last_progress = 0
    with Database(database) as db:
        try:
            for root in roots:
                check_cancel(cancel)
                try:
                    if root.is_symlink():
                        warnings.append(f"Symbolic link skipped: {root}")
                        continue
                    accessible = root.is_dir() and os.access(root, os.R_OK | os.X_OK)
                except OSError:
                    accessible = False
                if not accessible:
                    warnings.append(f"Folder unavailable or unreadable: {root}")
                    unavailable_folders.append(str(root))
                    continue

                def walk_error(error):
                    warnings.append(str(error))

                for folder, dirs, files in os.walk(root, followlinks=False, onerror=walk_error):
                    check_cancel(cancel)
                    dirs[:] = [d for d in dirs if not d.startswith(".") and not Path(folder, d).is_symlink()]
                    for name in files:
                        check_cancel(cancel)
                        path = Path(folder, name)
                        if name.startswith(".") or not is_audio(path) or path.is_symlink() or path in seen:
                            continue
                        seen.add(path)
                        try:
                            stat = path.stat()
                            old = db.by_path(path)
                            if old and old.mtime == stat.st_mtime_ns//1000 and old.size == stat.st_size:
                                if folder not in art_cache:
                                    art_cache[folder] = folder_art(folder)
                                embedded = old.art_path and Path(old.art_path).name.startswith("embedded-") and Path(old.art_path).is_file()
                                online = old.art_path and Path(old.art_path).name.startswith("cover-") and Path(old.art_path).is_file()
                                art = old.art_path if embedded else art_cache[folder] or (old.art_path if online else "")
                                state = db.metadata_state(old.id)
                                lyrics = sidecar_lyrics(path)
                                if not lyrics:
                                    try:
                                        source_tags = state["source"]["tags"] if state else old.tags
                                        lyrics = json.loads(source_tags).get("lyrics", [""])[0]
                                    except (ValueError, IndexError, TypeError):
                                        lyrics = old.lyrics
                                source_changed = state and state["source"]["fields"]["lyrics"] != lyrics
                                if old.available != 1 or old.art_path != art or old.lyrics != lyrics or source_changed:
                                    db.upsert(replace(old, available=1, art_path=art, lyrics=lyrics),
                                              source=False, source_fields={"lyrics": lyrics})
                                result.unchanged += 1
                            else:
                                track = metadata(path, cache, cancel)
                                check_cancel(cancel)
                                db.upsert(track)
                                result.indexed += 1
                        except Cancelled:
                            raise
                        except Exception as error:
                            result.failed += 1
                            if len(warnings) < 10:
                                warnings.append(f"{name}: {error}")
                        if progress and time.monotonic()-last_progress > 0.25:
                            progress(result.indexed+result.unchanged+result.failed, str(path))
                            last_progress = time.monotonic()
            # Preserve track IDs, flags and playlists when disks are disconnected.
            rows = db.connection.execute("SELECT id,path,available FROM tracks").fetchall()
            for row in rows:
                check_cancel(cancel)
                path = Path(row["path"])
                if any(path.is_relative_to(root) for root in roots):
                    try:
                        exists = path.is_file() and os.access(path, os.R_OK)
                    except OSError as error:
                        exists = False
                        if len(warnings) < 10:
                            warnings.append(f"Cannot access {path}: {error}")
                    if bool(row["available"]) != exists:
                        db.availability(row["id"], exists)
        except Cancelled:
            result.cancelled = True
    result.warnings = tuple(warnings[:10])
    result.unavailable_folders = tuple(unavailable_folders)
    return result
