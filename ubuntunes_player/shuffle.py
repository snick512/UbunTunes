"""Real shuffle: full session exclusions plus a bounded recent-play log."""
from collections import deque
import math
import random

HISTORY_LIMIT = 100
MAX_HISTORY_LIMIT = 10000


def validate_history_limit(value):
    if type(value) is not int or not 1 <= value <= MAX_HISTORY_LIMIT:
        raise ValueError(f"Real shuffle memory must be between 1 and {MAX_HISTORY_LIMIT} songs.")
    return value


class PlaybackHistory:
    """A session timeline; revisiting a song moves the cursor without branching."""
    def __init__(self):
        self.tracks = []
        self.position = -1

    def played(self, track_id, target=None):
        if target is not None and 0 <= target < len(self.tracks) and self.tracks[target] == track_id:
            self.position = target
            return
        del self.tracks[self.position+1:]
        if not self.tracks or self.tracks[-1] != track_id:
            self.tracks.append(track_id)
        del self.tracks[:-HISTORY_LIMIT]
        self.position = len(self.tracks)-1

    def clear(self, current=None):
        self.tracks = [] if current is None else [current]
        self.position = len(self.tracks)-1


class RealShuffle:
    """Track identities survive queue edits; recent history spans app launches.

    A cycle covers the distinct playable tracks in the active queue. The full
    played set is deliberately not capped by the recent-memory setting:
    truncating it would repeat tracks in larger libraries. Recent plays only
    influence priority.
    """

    def __init__(self, recent=(), rng=None, history_limit=HISTORY_LIMIT):
        self.recent = deque(recent, maxlen=validate_history_limit(history_limit))
        self.played = set()
        self.rng = rng or random.Random()

    def set_history_limit(self, limit):
        self.recent = deque(self.recent, maxlen=validate_history_limit(limit))

    def note_play(self, track_id):
        self.played.add(track_id)
        self.recent.append(track_id)

    def order(self, track_ids, *, restart=False, current=None):
        unique = list(dict.fromkeys(track_ids))
        pending = [track_id for track_id in unique if track_id not in self.played]
        if not pending and restart:
            self.played.difference_update(unique)
            pending = unique
        if not pending:
            return []
        # Prefer anything outside the rolling history. If the queue is small,
        # weight older plays more heavily without replaying one fixed order.
        recency = {track_id: index for index, track_id in enumerate(self.recent)}
        fresh = [track_id for track_id in pending if track_id not in recency]
        older = [track_id for track_id in pending if track_id in recency]
        self.rng.shuffle(fresh)
        # Exponential keys produce a weighted permutation without replacement.
        # The oldest logged play has the highest weight; every candidate still
        # has a chance, so short queues do not repeat an identical permutation.
        older.sort(key=lambda track_id: -math.log1p(-self.rng.random()) /
                   (len(self.recent)-recency[track_id]))
        ordered = fresh+older
        if current in ordered and len(ordered) > 1:
            ordered.remove(current)
            ordered.append(current)
        return ordered

    def clear(self, current=None):
        self.recent.clear()
        self.played.clear()
        # Clearing a log should not immediately reselect the song still playing.
        if current is not None:
            self.played.add(current)
