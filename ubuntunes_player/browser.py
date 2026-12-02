"""Paged collection reads and stale-result protection for continuous browsing."""
from dataclasses import dataclass

from .database import Database, SEARCH_SQL


@dataclass(frozen=True)
class PageRequest:
    generation: int
    offset: int


class PageCursor:
    """Keep a page busy until its rows have actually finished rendering."""
    def __init__(self):
        self.generation = 0
        self.offset = 0
        self.busy = False
        self.has_more = True

    def reset(self):
        self.generation += 1
        self.offset = 0
        self.busy = False
        self.has_more = True

    def begin(self):
        if self.busy or not self.has_more:
            return None
        self.busy = True
        return PageRequest(self.generation, self.offset)

    def current(self, request):
        return self.busy and request.generation == self.generation and request.offset == self.offset

    def finish(self, request, loaded, has_more):
        if not self.current(request):
            return False
        self.offset += loaded
        self.busy = False
        self.has_more = bool(loaded and has_more)
        return True

    def fail(self, request):
        if self.current(request):
            self.busy = False
            self.has_more = False


@dataclass(frozen=True)
class CollectionPage:
    items: list
    positions: list
    total: int | None
    has_more: bool


def read_page(database, query, mode, limit, offset=0, include_total=True):
    """Use a worker-owned connection; reading pages never initiates a scan."""
    songs = mode == "songs"
    with Database(database) as db:
        total = db.count(query) if include_total else None
        if songs:
            items = db.tracks(query, limit+1, offset)
            positions = []
            if query.view == "queue":
                positions = [row[0] for row in db.connection.execute(f"""
                    SELECT q.position FROM queue q JOIN tracks t ON t.id=q.track_id
                    WHERE ubuntunes_contains({SEARCH_SQL},?)
                    ORDER BY q.position LIMIT ? OFFSET ?""", (query.search, limit, offset))]
        else:
            items = db.collections(mode == "artists", query.search, query.artist, limit+1, offset)
            positions = []
    return CollectionPage(items[:limit], positions, total, len(items) > limit)
