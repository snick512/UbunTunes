"""Session browsing history, independent of playback and the GTK widgets."""
from dataclasses import dataclass

from .database import Query


@dataclass(frozen=True)
class Location:
    query: Query = Query("home")
    mode: str = "artists"


class History:
    def __init__(self, initial=Location(), limit=100):
        self.entries = [initial]
        self.position = 0
        self.limit = max(2, limit)

    @property
    def can_back(self):
        return self.position > 0

    @property
    def can_forward(self):
        return self.position+1 < len(self.entries)

    def update(self, location):
        # Typing a filter updates the current page, not one entry per keystroke.
        self.entries[self.position] = location

    def visit(self, location):
        if location == self.entries[self.position]:
            return
        del self.entries[self.position+1:]
        self.entries.append(location)
        if len(self.entries) > self.limit:
            del self.entries[:-self.limit]
        self.position = len(self.entries)-1

    def step(self, direction):
        target = self.position+direction
        if direction not in (-1, 1) or not 0 <= target < len(self.entries):
            return None
        self.position = target
        return self.entries[target]
