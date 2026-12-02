"""Queue and transport logic, with a replaceable GStreamer backend."""
from dataclasses import replace
import math
import os
from pathlib import Path
import time

from .shuffle import PlaybackHistory, RealShuffle


class GstBackend:
    def __init__(self, audio_sink=None):
        from .library import gst_modules
        self.Gst = Gst = gst_modules()
        from gi.repository import GLib
        self.pipeline = Gst.ElementFactory.make("playbin", "ubuntunes-playback")
        if self.pipeline is None:
            raise RuntimeError("GStreamer playbin is missing. Install the base playback plugins.")
        self.pipeline.set_property("flags", 2 | 16)  # AUDIO | SOFT_VOLUME
        if audio_sink is not None:
            self.pipeline.set_property("audio-sink", audio_sink)
        self.bus = self.pipeline.get_bus()
        self.bus.add_signal_watch()
        self.handler = self.bus.connect("message", self._message)
        self.notify = lambda *args: None
        self.tick = GLib.timeout_add(250, self._tick)

    def _message(self, bus, message):
        Gst = self.Gst
        if message.type == Gst.MessageType.ERROR:
            error, _ = message.parse_error()
            self.notify("error", error.message)
        elif message.type == Gst.MessageType.EOS:
            self.notify("eos", None)
        elif message.type == Gst.MessageType.STATE_CHANGED and message.src == self.pipeline:
            _, state, _ = message.parse_state_changed()
            self.notify("state", {Gst.State.PLAYING: "Playing", Gst.State.PAUSED: "Paused"}.get(state, "Stopped"))

    def _tick(self):
        ok, position = self.pipeline.query_position(self.Gst.Format.TIME)
        duration_ok, duration = self.pipeline.query_duration(self.Gst.Format.TIME)
        self.notify("position", (position//self.Gst.MSECOND if ok and position >= 0 else 0,
                                  duration//self.Gst.MSECOND if duration_ok and 0 < duration < self.Gst.CLOCK_TIME_NONE else 0))
        return True

    def load(self, path):
        self.pipeline.set_state(self.Gst.State.NULL)
        # Flush old source messages before assigning a new URI.
        self.bus.set_flushing(True)
        self.bus.set_flushing(False)
        self.pipeline.set_property("uri", Path(path).absolute().as_uri())
        self.play()

    def play(self):
        self.pipeline.set_state(self.Gst.State.PLAYING)

    def pause(self):
        self.pipeline.set_state(self.Gst.State.PAUSED)

    def stop(self):
        self.pipeline.set_state(self.Gst.State.NULL)

    def seek(self, position_ms):
        return self.pipeline.seek_simple(self.Gst.Format.TIME, self.Gst.SeekFlags.FLUSH | self.Gst.SeekFlags.KEY_UNIT,
                                         max(0, int(position_ms))*self.Gst.MSECOND)

    def volume(self, value):
        self.pipeline.set_property("volume", value)

    def close(self):
        from gi.repository import GLib
        GLib.source_remove(self.tick)
        self.pipeline.set_state(self.Gst.State.NULL)
        self.bus.disconnect(self.handler)
        self.bus.remove_signal_watch()


class Player:
    def __init__(self, database, settings, backend=None, notify=None):
        self.db = database
        self.settings = settings
        self.backend = backend if backend is not None else GstBackend()
        self.backend.notify = self._event
        self.notify = notify or (lambda *args: None)
        self.ids = self.db.queue()
        self.index = self.db.queue_index()
        if not 0 <= self.index < len(self.ids):
            self.index = -1
        self.current = self.db.track(self.ids[self.index]) if self.index >= 0 else None
        self.state = "Stopped"
        self.position_ms = 0
        self.duration_ms = self.current.duration_ms if self.current else 0
        limit = self.options["shuffle_history_limit"]
        self.db.trim_shuffle_history(limit)
        self.real_shuffle = RealShuffle((row["track_id"] for row in self.db.shuffle_history(limit)), history_limit=limit)
        self.play_history = PlaybackHistory()
        self.history_target = None
        self.history_direction = 0
        self.failed = set()
        self.last_source_error = ""
        self.counted = False
        self.loaded = False
        self.last_tick = time.monotonic()
        self.listened = 0.0
        self.unmuted = max(0.05, self.options["volume"])
        self.backend.volume(self.options["volume"])

    @property
    def options(self):
        return self.settings.data

    def _event(self, kind, value):
        if kind == "eos":
            self.next(automatic=True)
        elif kind == "error":
            target, direction = self.history_target, self.history_direction
            self.history_target = None
            self.history_direction = 0
            self.failed.add(self.index)
            self.notify("error", value)
            if self.options["shuffle"] and target is not None:
                if self._history_step(direction, after=target):
                    return
                if direction < 0:
                    self.stop()
                    return
            self.next(automatic=True)
        elif kind == "state":
            self._listen()
            self.state = value
            if value == "Playing" and self.current and not self.counted:
                self.counted = True
                self.play_history.played(self.current.id, self.history_target)
                self.history_target = None
                self.history_direction = 0
                self.real_shuffle.note_play(self.current.id)
                self.db.shuffle_played(self.current.id, self.real_shuffle.recent.maxlen)
                self.notify("shuffle_history", None)
                if self.options["record_usage"]:
                    self.db.played(self.current.id)
            self.notify("state", value)
        elif kind == "position":
            self._listen()
            self.position_ms, duration = value
            if duration:
                self.duration_ms = duration
            self.notify("position", (self.position_ms, self.duration_ms))

    def _listen(self):
        now = time.monotonic()
        if self.state == "Playing" and self.options["record_usage"]:
            self.listened += min(2.0, max(0, now-self.last_tick))
            if self.listened >= 5:
                seconds = int(self.listened)
                self.db.usage("listened_seconds", seconds)
                self.listened -= seconds
        self.last_tick = now

    def save_queue(self):
        self.db.queue_save(self.ids, self.index)
        self.notify("queue", None)

    def play_collection(self, ids, start=None):
        self.ids = list(ids)
        self.index = -1
        self.failed.clear()
        if start is None and self.options["shuffle"]:
            if not self._shuffle_next():
                self.save_queue()
        else:
            self.start(0 if start is None else start)

    def _missing_folders(self):
        missing = []
        for folder in self.options.get("watched_directories", []):
            path = Path(folder).expanduser().absolute()
            try:
                exists = path.is_dir()
            except OSError:
                exists = False
            if not exists:
                missing.append(path)
        return missing

    @staticmethod
    def _folder_error(folder):
        return f"Music folder unavailable: {folder}. Mount that drive at the saved path, then press Play again."

    def library_updated(self):
        """A manual scan may restore files that failed before a disk was mounted."""
        self.failed.clear()
        self.last_source_error = ""
        if self.current:
            self.current = self.db.track(self.current.id)

    def start(self, index, candidates=None, report_error=True, *, history_target=None, history_direction=0):
        self.last_source_error = ""
        if not self.ids:
            self.stop()
            self.save_queue()
            return False
        if candidates is None:
            # Explicit play requests retry previous failures. Automatic skips
            # pass a candidate list and keep their bounded failure exclusions.
            self.failed.clear()
            candidates = list(range(max(0, index), len(self.ids)))
        candidates = [candidate for candidate in candidates if 0 <= candidate < len(self.ids)]
        paths = self.db.playback_paths(self.ids[candidate] for candidate in candidates)
        missing = self._missing_folders()
        for candidate in candidates:
            if candidate in self.failed:
                continue
            path = Path(paths[self.ids[candidate]]) if self.ids[candidate] in paths else None
            blocked = next((folder for folder in missing if path and path.is_relative_to(folder)), None)
            if blocked is not None:
                self.last_source_error = self.last_source_error or self._folder_error(blocked)
                self.failed.add(candidate)
                continue
            try:
                exists = path is not None and path.is_file()
                readable = exists and os.access(path, os.R_OK)
            except OSError:
                exists = readable = False
            track = self.db.track(self.ids[candidate]) if readable else None
            if track:
                if not track.available:
                    self.db.availability(track.id, True)
                    track = replace(track, available=1)
                self.index, self.current = candidate, track
                self.position_ms, self.duration_ms = 0, track.duration_ms
                self.counted = False
                self.loaded = True
                self.history_target = history_target
                self.history_direction = history_direction
                self.save_queue()
                self.notify("track", track)
                self.backend.load(track.path)
                return True
            if path:
                reason = f"Cannot read music file: {path}. Check the drive's read permissions." if exists else f"Music file unavailable: {path}. Check the drive and Settings → Library."
                self.last_source_error = self.last_source_error or reason
            self.failed.add(candidate)
        self.stop()
        if report_error:
            self.notify("error", self.last_source_error or "No playable files remain in this queue. Check the folders in Settings → Library.")
        return False

    def toggle(self):
        if self.state == "Playing":
            self.backend.pause()
        else:
            self.play()

    def play(self):
        if self.current and self.loaded:
            self.backend.play()
        elif self.ids:
            self.failed.clear()
            if self.options["shuffle"]:
                self._shuffle_next()
            else:
                self.start(max(0, self.index))

    def pause(self):
        if self.state == "Playing":
            self.backend.pause()

    def stop(self):
        self._listen()
        self.backend.stop()
        self.state = "Stopped"
        self.position_ms = 0
        self.loaded = False
        self.history_target = None
        self.history_direction = 0
        self.notify("state", self.state)
        self.notify("position", (0, self.duration_ms))

    def next(self, automatic=False):
        if not self.ids:
            return
        if not automatic:
            self.failed.clear()
        if automatic and not self.options["shuffle"] and self.options["repeat"] == "one" and self.index not in self.failed:
            self.start(self.index)
            return
        if self.options["shuffle"]:
            if not self._history_step(1):
                self._shuffle_next()
        else:
            candidates = list(range(self.index+1, len(self.ids)))
            if self.options["repeat"] == "all":
                candidates += list(range(0, self.index+1))
            candidates = [i for i in candidates if i not in self.failed]
            if candidates:
                self.start(candidates[0], candidates)
            else:
                self.stop()

    def _shuffle_next(self):
        self.last_source_error = ""
        repeat = self.options["repeat"] in ("all", "one")
        current = self.current.id if self.current else None
        paths = self.db.playback_paths(self.ids)
        missing = self._missing_folders()
        blocked = {identity: folder for identity, raw in paths.items() for folder in missing if Path(raw).is_relative_to(folder)}
        # One attempt at the remaining songs and, when repeating, one new cycle.
        # Missing/failed files never cause an unbounded retry loop.
        for _ in range(2 if repeat else 1):
            failed_ids = {self.ids[i] for i in self.failed if 0 <= i < len(self.ids)}
            # Mounted files may still carry available=0 from an earlier scan.
            # Check candidate files on demand instead of permanently excluding
            # them. Reject missing roots once, without walking their songs.
            available = paths.keys()-failed_ids-blocked.keys()
            positions = {}
            for index, track_id in enumerate(self.ids):
                if track_id in available:
                    positions.setdefault(track_id, index)
            ordered = self.real_shuffle.order(positions, restart=repeat, current=current)
            if not ordered:
                break
            candidates = [positions[track_id] for track_id in ordered]
            if self.start(candidates[0], candidates, report_error=False):
                return True
        self.stop()
        if blocked:
            self.notify("error", self._folder_error(next(iter(blocked.values()))))
        elif self.last_source_error:
            self.notify("error", self.last_source_error)
        return False

    def clear_shuffle_history(self):
        current = self.current.id if self.current and self.loaded else None
        self.db.clear_shuffle_history()
        self.real_shuffle.clear(current)
        self.play_history.clear(current if self.counted else None)
        self.history_target = None
        self.history_direction = 0
        self.notify("shuffle_history", None)

    def configure_shuffle_history(self):
        limit = self.options["shuffle_history_limit"]
        if limit != self.real_shuffle.recent.maxlen:
            self.db.trim_shuffle_history(limit)
            self.real_shuffle.set_history_limit(limit)
            self.notify("shuffle_history", None)

    def _history_step(self, direction, after=None):
        history = self.play_history
        anchor = after if after is not None else self.history_target
        if anchor is None:
            anchor = history.position
        if anchor < 0 or direction not in (-1, 1):
            return False
        # A skipped load that never reached Playing isn't part of the timeline.
        # Previous should return to the last actual play in that case.
        include_current = direction < 0 and after is None and self.history_target is None and (
            not self.counted or self.current is None or self.current.id != history.tracks[anchor])
        first = anchor if include_current else anchor+direction
        positions = range(first, len(history.tracks)) if direction > 0 else range(first, -1, -1)
        queue_positions = {}
        for index, identity in enumerate(self.ids):
            if index not in self.failed:
                queue_positions.setdefault(identity, index)
        for target in positions:
            identity = history.tracks[target]
            index = queue_positions.get(identity)
            if index is None or (self.current and self.counted and self.current.id == identity):
                continue
            track = self.db.track(identity)
            if track and Path(track.path).is_file() and os.access(track.path, os.R_OK):
                if self.start(index, candidates=[index], report_error=False,
                              history_target=target, history_direction=direction):
                    return True
        return False

    @property
    def can_previous(self):
        if not self.options["shuffle"]:
            return self.index > 0 or self.position_ms > 3000
        anchor = self.history_target if self.history_target is not None else self.play_history.position
        if anchor < 0:
            return False
        return anchor > 0 or (self.current is not None and self.current.id != self.play_history.tracks[anchor]) or (
            self.loaded and self.position_ms > 0)

    def previous(self):
        if self.options["shuffle"]:
            self.failed.clear()
            if not self._history_step(-1):
                self.seek(0)
        elif self.position_ms > 3000:
            self.seek(0)
        elif self.ids:
            self.failed.clear()
            self.start(max(0, self.index-1))

    def seek(self, position_ms):
        if self.current and self.loaded:
            position = max(0, int(position_ms))
            if self.duration_ms:
                position = min(position, self.duration_ms)
            if self.backend.seek(position):
                self.position_ms = position
                self.notify("seeked", position)

    def volume(self, value):
        if not math.isfinite(value):
            return
        value = min(1.0, max(0.0, value))
        self.options["volume"] = value
        self.backend.volume(value)
        if value:
            self.unmuted = value
        self.notify("options", None)

    def mute(self):
        self.volume(0 if self.options["volume"] else self.unmuted)

    def shuffle(self, enabled=None):
        self.options["shuffle"] = not self.options["shuffle"] if enabled is None else bool(enabled)
        self.notify("options", None)

    def repeat(self, mode=None):
        choices = ("off", "all", "one")
        self.options["repeat"] = mode if mode in choices else choices[(choices.index(self.options["repeat"])+1)%3]
        self.notify("options", None)

    def append(self, ids):
        self.ids.extend(ids)
        self.save_queue()

    def remove(self, position):
        if not 0 <= position < len(self.ids):
            return
        was_current = position == self.index
        self.ids.pop(position)
        if position < self.index:
            self.index -= 1
        elif was_current:
            self.stop()
            self.current = None
            self.index = -1
            self.notify("track", None)
        self.failed.clear()
        self.save_queue()

    def move(self, position, delta):
        target = max(0, min(len(self.ids)-1, position+delta))
        self.ids.insert(target, self.ids.pop(position))
        if self.index == position:
            self.index = target
        elif position < self.index <= target:
            self.index -= 1
        elif target <= self.index < position:
            self.index += 1
        self.failed.clear()
        self.save_queue()

    def close(self):
        self._listen()
        if self.listened >= 1 and self.options["record_usage"]:
            self.db.usage("listened_seconds", int(self.listened))
        self.backend.close()
