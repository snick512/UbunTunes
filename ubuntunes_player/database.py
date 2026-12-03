"""SQLite storage; schema version 1 remains compatible with the original player."""
from contextlib import closing
from dataclasses import asdict, dataclass, replace
import json
import os
from pathlib import Path
import sqlite3
import time

from .shuffle import HISTORY_LIMIT, validate_history_limit
from .editions import album_artist, album_key, disc_number, edition_label, normalized
from .metadata import FIELDS, apply_changes, source_snapshot, validate_changes


ALBUM_KEY_SQL = "ubuntunes_album_key(t.path,t.album_artist,t.artist,t.album,t.mbid)"
ALBUM_ARTIST_SQL = "ubuntunes_album_artist(t.album_artist,t.artist)"
SEARCH_SQL = "t.title||' '||t.artist||' '||t.album||' '||t.album_artist"


SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
 id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
 artist TEXT NOT NULL, album_artist TEXT NOT NULL, album TEXT NOT NULL,
 genre TEXT NOT NULL, codec TEXT NOT NULL, filetype TEXT NOT NULL, mbid TEXT NOT NULL,
 lyrics TEXT NOT NULL, art_path TEXT NOT NULL, tags TEXT NOT NULL,
 year INTEGER NOT NULL DEFAULT 0, track_no INTEGER NOT NULL DEFAULT 0,
 disc_no INTEGER NOT NULL DEFAULT 0, bitrate INTEGER NOT NULL DEFAULT 0,
 sample_rate INTEGER NOT NULL DEFAULT 0, channels INTEGER NOT NULL DEFAULT 0,
 duration_ms INTEGER NOT NULL DEFAULT 0, size INTEGER NOT NULL DEFAULT 0,
 mtime INTEGER NOT NULL DEFAULT 0, liked INTEGER NOT NULL DEFAULT 0,
 starred INTEGER NOT NULL DEFAULT 0, available INTEGER NOT NULL DEFAULT 1,
 play_count INTEGER NOT NULL DEFAULT 0, last_played INTEGER NOT NULL DEFAULT 0,
 added INTEGER NOT NULL DEFAULT (strftime('%s','now')));
CREATE INDEX IF NOT EXISTS tracks_artist ON tracks(artist,album,disc_no,track_no);
CREATE INDEX IF NOT EXISTS tracks_liked ON tracks(liked);
CREATE INDEX IF NOT EXISTS tracks_starred ON tracks(starred);
CREATE TABLE IF NOT EXISTS playlists(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS playlist_tracks(
 playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
 track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
 position INTEGER NOT NULL, PRIMARY KEY(playlist_id,track_id));
CREATE TABLE IF NOT EXISTS queue(position INTEGER PRIMARY KEY,
 track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY,value INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS usage(key TEXT PRIMARY KEY,value INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS shuffle_history(
 position INTEGER PRIMARY KEY AUTOINCREMENT,
 track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
 played_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS metadata_overrides(
 track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
 values_json TEXT NOT NULL, source_json TEXT NOT NULL);
PRAGMA user_version=1;
"""


@dataclass(frozen=True)
class Track:
    id: int = 0
    path: str = ""
    title: str = ""
    artist: str = "Unknown artist"
    album_artist: str = "Unknown artist"
    album: str = "Unknown album"
    genre: str = ""
    codec: str = ""
    filetype: str = ""
    mbid: str = ""
    lyrics: str = ""
    art_path: str = ""
    tags: str = "{}"
    year: int = 0
    track_no: int = 0
    disc_no: int = 0
    bitrate: int = 0
    sample_rate: int = 0
    channels: int = 0
    duration_ms: int = 0
    size: int = 0
    mtime: int = 0
    liked: int = 0
    starred: int = 0
    available: int = 1
    play_count: int = 0
    last_played: int = 0
    added: int = 0


@dataclass(frozen=True)
class Query:
    view: str = "library"
    search: str = ""
    artist: str = ""
    album: str = ""
    playlist: int = 0
    album_key: str = ""
    edition: str = ""

    @classmethod
    def for_album(cls, track):
        artist = album_artist(track.album_artist, track.artist)
        return cls("album", artist=artist, album=track.album,
            album_key=album_key(track.path, track.album_artist, track.artist, track.album, track.mbid),
            edition=edition_label(track.path, artist, track.album, track.mbid))


class Database:
    def __init__(self, path, *, read_only=False, cache_kib=None):
        self.path = Path(path)
        self.connection = (sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro", uri=True, timeout=5)
                           if read_only else sqlite3.connect(self.path, timeout=5))
        self.connection.row_factory = sqlite3.Row
        self.connection.create_function("ubuntunes_contains", 2,
            lambda text, part: (part or "").casefold() in (text or "").casefold(), deterministic=True)
        for name, arguments, function in (("ubuntunes_album_key", 5, album_key),
                ("ubuntunes_album_artist", 2, album_artist), ("ubuntunes_edition", 4, edition_label),
                ("ubuntunes_normalized", 1, normalized), ("ubuntunes_disc", 2, disc_number)):
            self.connection.create_function(name, arguments, function, deterministic=True)
        try:
            if cache_kib is not None:
                self.connection.execute(f"PRAGMA cache_size=-{int(cache_kib)}")
                self.connection.execute("PRAGMA temp_store=FILE")
            if self.connection.execute("PRAGMA user_version").fetchone()[0] > 1:
                raise ValueError("This library was created by a newer version of UbunTunes.")
            self.connection.execute("PRAGMA foreign_keys=ON")
            if not read_only:
                self.connection.execute("PRAGMA journal_mode=WAL")
                self.connection.executescript(SCHEMA)
                os.chmod(self.path, 0o600)
        except Exception:
            self.connection.close()
            raise

    def close(self):
        self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def track(self, track_id):
        row = self.connection.execute("SELECT * FROM tracks WHERE id=?", (track_id,)).fetchone()
        return Track(**dict(row)) if row else None

    def by_path(self, path):
        row = self.connection.execute("SELECT * FROM tracks WHERE path=?", (str(path),)).fetchone()
        return Track(**dict(row)) if row else None

    def upsert(self, track, *, source=True, source_fields=None):
        with self.connection:
            if not self.connection.in_transaction:
                self.connection.execute("BEGIN IMMEDIATE")
            old = self.by_path(track.path)
            state = self.metadata_state(old.id) if old else None
            if state:
                if source:
                    self.connection.execute("UPDATE metadata_overrides SET source_json=? WHERE track_id=?",
                        (json.dumps(source_snapshot(track), ensure_ascii=False), old.id))
                elif source_fields:
                    state["source"]["fields"].update(source_fields)
                    self.connection.execute("UPDATE metadata_overrides SET source_json=? WHERE track_id=?",
                        (json.dumps(state["source"], ensure_ascii=False), old.id))
                track = apply_changes(track, state["values"])
            values = asdict(track)
            for key in ("id", "liked", "starred", "play_count", "last_played", "added"):
                values.pop(key)
            columns = ",".join(values)
            updates = ",".join(f"{key}=excluded.{key}" for key in values if key != "path")
            self.connection.execute(f"INSERT INTO tracks({columns}) VALUES({','.join('?' for _ in values)}) "
                f"ON CONFLICT(path) DO UPDATE SET {updates}", tuple(values.values()))
        return self.by_path(track.path).id

    def metadata_state(self, track_id):
        row = self.connection.execute("SELECT values_json,source_json FROM metadata_overrides WHERE track_id=?", (track_id,)).fetchone()
        return {"values": json.loads(row[0]), "source": json.loads(row[1])} if row else None

    def _metadata_update(self, track):
        values = {key: getattr(track, key) for key in FIELDS}
        values["tags"] = track.tags
        old = self.track(track.id)
        if (old and Path(old.art_path).name.startswith("cover-")
                and Query.for_album(old).album_key != Query.for_album(track).album_key):
            values["art_path"] = ""
        self.connection.execute(f"UPDATE tracks SET {','.join(key+'=?' for key in values)} WHERE id=?",
                                (*values.values(), track.id))

    def edit_metadata(self, track_ids, changes):
        changes = validate_changes(changes)
        with self.connection:
            if not self.connection.in_transaction:
                self.connection.execute("BEGIN IMMEDIATE")
            for track_id in dict.fromkeys(track_ids):
                track = self.track(track_id)
                if track is None:
                    raise ValueError("A selected track is no longer in the library.")
                state = self.metadata_state(track_id) or {"values": {}, "source": source_snapshot(track)}
                state["values"].update(changes)
                original = replace(track, **state["source"]["fields"], tags=state["source"]["tags"])
                self._metadata_update(apply_changes(original, state["values"]))
                if state["values"]:
                    self.connection.execute("INSERT OR REPLACE INTO metadata_overrides VALUES(?,?,?)",
                        (track_id, json.dumps(state["values"], ensure_ascii=False), json.dumps(state["source"], ensure_ascii=False)))
                else:
                    self.connection.execute("DELETE FROM metadata_overrides WHERE track_id=?", (track_id,))

    def reset_metadata(self, track_ids):
        with self.connection:
            if not self.connection.in_transaction:
                self.connection.execute("BEGIN IMMEDIATE")
            for track_id in dict.fromkeys(track_ids):
                track, state = self.track(track_id), self.metadata_state(track_id)
                if track is None:
                    raise ValueError("A selected track is no longer in the library.")
                if state:
                    self._metadata_update(replace(track, **state["source"]["fields"], tags=state["source"]["tags"]))
                    self.connection.execute("DELETE FROM metadata_overrides WHERE track_id=?", (track_id,))

    def _select(self, query):
        sql = "FROM tracks t "
        args = [query.search]
        if query.view == "playlist":
            sql += "JOIN playlist_tracks p ON t.id=p.track_id "
        elif query.view == "queue":
            sql += "JOIN queue q ON t.id=q.track_id "
        sql += f"WHERE ubuntunes_contains({SEARCH_SQL},?) "
        if query.view in ("liked", "starred"):
            sql += f"AND t.{query.view}=1 "
        elif query.view == "playlist":
            sql += "AND p.playlist_id=? "
            args.append(query.playlist)
        elif query.view == "album" and query.album_key:
            sql += f"AND {ALBUM_KEY_SQL}=? "
            args.append(query.album_key)
        elif query.view in ("artist", "album"):
            sql += (f"AND (ubuntunes_normalized(t.artist)=ubuntunes_normalized(?) "
                    f"OR ubuntunes_normalized({ALBUM_ARTIST_SQL})=ubuntunes_normalized(?)) ")
            args.extend((query.artist, query.artist))
            if query.view == "album":
                sql += "AND ubuntunes_normalized(t.album)=ubuntunes_normalized(?) "
                args.append(query.album)
        order = {"playlist": "p.position,t.id", "queue": "q.position"}.get(query.view,
                 "t.artist COLLATE NOCASE,t.album COLLATE NOCASE,t.disc_no,t.track_no,t.title COLLATE NOCASE,t.id")
        if query.view == "album":
            order = "ubuntunes_disc(t.path,t.disc_no),t.track_no,t.title COLLATE NOCASE,t.id"
        return sql, args, order

    def tracks(self, query=Query(), limit=None, offset=0):
        sql, args, order = self._select(query)
        sql = f"SELECT t.* {sql} ORDER BY {order}"
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            args += [limit, offset]
        return [Track(**dict(row)) for row in self.connection.execute(sql, args)]

    def ids(self, query):
        sql, args, order = self._select(query)
        return [row[0] for row in self.connection.execute(f"SELECT t.id {sql} ORDER BY {order}", args)]

    def count(self, query=Query()):
        sql, args, _ = self._select(query)
        return self.connection.execute("SELECT COUNT(*) " + sql, args).fetchone()[0]

    def collections(self, artists=True, search="", artist="", limit=120, offset=0):
        matches = (f"ubuntunes_contains({SEARCH_SQL},?) AND (?='' "
                   f"OR ubuntunes_normalized(t.artist)=ubuntunes_normalized(?) "
                   f"OR ubuntunes_normalized({ALBUM_ARTIST_SQL})=ubuntunes_normalized(?))")
        if artists:
            sql = f"""SELECT MIN(t.artist) AS artist, MIN(t.album) AS album,
                MAX(t.art_path) AS art_path, MIN(t.id) AS track_id, COUNT(*) AS count
                FROM tracks t WHERE {matches} GROUP BY ubuntunes_normalized(t.artist)
                ORDER BY artist COLLATE NOCASE,track_id LIMIT ? OFFSET ?"""
        else:
            # Match the search against any song, then count the whole edition.
            # The same key is used for cards, album pages, playback and links.
            sql = f"""WITH editions AS (
                SELECT {ALBUM_KEY_SQL} AS album_key, MIN(t.id) AS track_id,
                COUNT(*) AS count, MAX(t.art_path) AS art_path, MAX(t.year) AS year,
                GROUP_CONCAT(DISTINCT NULLIF(t.filetype,'')) AS formats,
                MAX(CASE WHEN {matches} THEN 1 ELSE 0 END) AS matched
                FROM tracks t GROUP BY album_key)
                SELECT e.*, {ALBUM_ARTIST_SQL} AS artist, t.album,
                ubuntunes_edition(t.path,{ALBUM_ARTIST_SQL},t.album,t.mbid) AS edition
                FROM editions e JOIN tracks t ON t.id=e.track_id WHERE e.matched=1
                ORDER BY artist COLLATE NOCASE,t.album COLLATE NOCASE,
                edition COLLATE NOCASE,e.album_key LIMIT ? OFFSET ?"""
        return [dict(row) for row in self.connection.execute(sql, (search, artist, artist, artist, limit, offset))]

    def flag(self, track_id, field):
        if field not in ("liked", "starred"):
            raise ValueError("Unknown track flag")
        with self.connection:
            self.connection.execute(f"UPDATE tracks SET {field}=1-{field} WHERE id=?", (track_id,))

    def availability(self, track_id, available):
        with self.connection:
            self.connection.execute("UPDATE tracks SET available=? WHERE id=? AND available<>?",
                                    (int(available), track_id, int(available)))

    def set_art(self, track, path):
        with self.connection:
            cursor = self.connection.execute(f"""UPDATE tracks AS t SET art_path=? WHERE art_path=''
                AND (id=? OR (?<>'Unknown album' AND {ALBUM_KEY_SQL}=?))""",
                (str(path), track.id, track.album, Query.for_album(track).album_key))
        return cursor.rowcount

    def playlists(self):
        return [dict(row) for row in self.connection.execute("SELECT * FROM playlists ORDER BY name COLLATE NOCASE")]

    def playlist_save(self, name, playlist_id=None):
        name = name.strip()
        if not name:
            raise ValueError("Enter a name for the playlist.")
        with self.connection:
            if playlist_id is not None:
                self.connection.execute("UPDATE playlists SET name=? WHERE id=?", (name, playlist_id))
                return playlist_id
            return self.connection.execute("INSERT INTO playlists(name) VALUES(?)", (name,)).lastrowid

    def playlist_delete(self, playlist_id):
        with self.connection:
            self.connection.execute("DELETE FROM playlists WHERE id=?", (playlist_id,))

    def playlist_add(self, playlist_id, track_ids):
        with self.connection:
            position = self.connection.execute("SELECT COALESCE(MAX(position),-1)+1 FROM playlist_tracks WHERE playlist_id=?", (playlist_id,)).fetchone()[0]
            for track_id in track_ids:
                inserted = self.connection.execute("INSERT OR IGNORE INTO playlist_tracks VALUES(?,?,?)", (playlist_id, track_id, position)).rowcount
                position += inserted

    def playlist_remove(self, playlist_id, track_ids):
        with self.connection:
            self.connection.executemany("DELETE FROM playlist_tracks WHERE playlist_id=? AND track_id=?", [(playlist_id, i) for i in track_ids])
            ids = self.ids(Query("playlist", playlist=playlist_id))
            self.connection.executemany("UPDATE playlist_tracks SET position=? WHERE playlist_id=? AND track_id=?",
                                        [(n, playlist_id, i) for n, i in enumerate(ids)])

    def playlist_move(self, playlist_id, track_id, delta):
        ids = self.ids(Query("playlist", playlist=playlist_id))
        if track_id not in ids:
            return
        old = ids.index(track_id)
        new = max(0, min(len(ids)-1, old+delta))
        ids.insert(new, ids.pop(old))
        with self.connection:
            self.connection.executemany("UPDATE playlist_tracks SET position=? WHERE playlist_id=? AND track_id=?",
                                       [(n, playlist_id, i) for n, i in enumerate(ids)])

    def queue(self):
        return [r[0] for r in self.connection.execute("SELECT track_id FROM queue ORDER BY position")]

    def queue_save(self, ids, index):
        with self.connection:
            self.connection.execute("DELETE FROM queue")
            self.connection.executemany("INSERT INTO queue VALUES(?,?)", enumerate(ids))
            self.connection.execute("INSERT OR REPLACE INTO state VALUES('queue_index',?)", (index,))

    def queue_index(self):
        row = self.connection.execute("SELECT value FROM state WHERE key='queue_index'").fetchone()
        return row[0] if row else -1

    def available_ids(self, track_ids):
        """Check indexed availability in batches, without statting an entire disk."""
        unique = list(dict.fromkeys(track_ids))
        result = set()
        for offset in range(0, len(unique), 900):
            batch = unique[offset:offset+900]
            result.update(row[0] for row in self.connection.execute(
                f"SELECT id FROM tracks WHERE available=1 AND id IN ({','.join('?' for _ in batch)})", batch))
        return result

    def playback_paths(self, track_ids):
        """Read paths in batches; availability is a cache, not a playback gate."""
        unique = list(dict.fromkeys(track_ids))
        result = {}
        for offset in range(0, len(unique), 900):
            batch = unique[offset:offset+900]
            result.update(self.connection.execute(
                f"SELECT id,path FROM tracks WHERE id IN ({','.join('?' for _ in batch)})", batch))
        return result

    def shuffle_history(self, limit=HISTORY_LIMIT):
        """Chronological recent plays, with current titles for the settings log."""
        limit = validate_history_limit(limit)
        rows = self.connection.execute("""SELECT h.track_id,h.played_at,t.title,t.artist
            FROM shuffle_history h JOIN tracks t ON t.id=h.track_id
            ORDER BY h.position DESC LIMIT ?""", (limit,)).fetchall()
        return [dict(row) for row in reversed(rows)]

    def shuffle_played(self, track_id, limit=HISTORY_LIMIT):
        limit = validate_history_limit(limit)
        with self.connection:
            self.connection.execute("INSERT INTO shuffle_history(track_id,played_at) VALUES(?,?)",
                                    (track_id, time.time_ns()//1000000))
            self.connection.execute("""DELETE FROM shuffle_history WHERE position NOT IN
                (SELECT position FROM shuffle_history ORDER BY position DESC LIMIT ?)""", (limit,))

    def trim_shuffle_history(self, limit):
        limit = validate_history_limit(limit)
        with self.connection:
            self.connection.execute("""DELETE FROM shuffle_history WHERE position NOT IN
                (SELECT position FROM shuffle_history ORDER BY position DESC LIMIT ?)""", (limit,))

    def clear_shuffle_history(self):
        with self.connection:
            self.connection.execute("DELETE FROM shuffle_history")

    def usage(self, key, amount=1):
        if key not in ("launches", "plays", "listened_seconds", "remote_visits", "remote_streams"):
            raise ValueError("Unknown usage counter")
        with self.connection:
            self.connection.execute("INSERT INTO usage VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=value+excluded.value", (key, amount))

    def played(self, track_id):
        with self.connection:
            self.connection.execute("UPDATE tracks SET play_count=play_count+1,last_played=? WHERE id=?", (int(time.time()), track_id))
        self.usage("plays")

    def statistics(self):
        stats = {r[0]: r[1] for r in self.connection.execute("SELECT key,value FROM usage")}
        stats["tracks"] = self.count()
        stats["playlists"] = len(self.playlists())
        stats["unavailable"] = self.connection.execute("SELECT COUNT(*) FROM tracks WHERE available=0").fetchone()[0]
        return stats

    def reset_usage(self):
        with self.connection:
            self.connection.execute("DELETE FROM usage")
            self.connection.execute("UPDATE tracks SET play_count=0,last_played=0")

    def _destination(self, path):
        path = Path(path).expanduser().absolute()
        if path == self.path.absolute() or str(path) in (str(self.path)+"-wal", str(self.path)+"-shm"):
            raise ValueError("Choose a destination separate from the active database.")
        if path.exists() and os.path.samefile(path, self.path):
            raise ValueError("The destination is the active database.")
        return path

    def backup(self, path):
        path = self._destination(path)
        with closing(sqlite3.connect(path)) as target:
            self.connection.backup(target)
        os.chmod(path, 0o600)

    def export_mysql(self, path):
        path = self._destination(path)
        # Read a consistent SQLite snapshot, including WAL contents.
        with closing(sqlite3.connect(":memory:")) as snapshot:
            self.connection.backup(snapshot)
            with path.open("w", encoding="utf-8") as out:
                os.chmod(path, 0o600)
                out.write("-- UbunTunes snapshot; import into an empty MySQL/MariaDB database.\nSET NAMES utf8mb4;\nSTART TRANSACTION;\n")
                for table in ("tracks", "playlists", "playlist_tracks", "queue", "state", "usage", "shuffle_history", "metadata_overrides"):
                    columns = snapshot.execute(f"PRAGMA table_info({table})").fetchall()
                    primary = [c[1] for c in sorted(columns, key=lambda c: c[5]) if c[5]]
                    definition = [f"`{c[1]}` {'BIGINT' if c[2] == 'INTEGER' else 'LONGTEXT'}" + (" NOT NULL" if c[3] else "") for c in columns]
                    # Text primary/unique keys use bounded columns for server indexes.
                    definition = [d.replace("LONGTEXT", "VARCHAR(191)") if any(d.startswith(f"`{key}`") for key in primary) else d for d in definition]
                    if primary:
                        definition.append("PRIMARY KEY (" + ",".join(f"`{c}`" for c in primary) + ")")
                    out.write(f"CREATE TABLE `{table}` ({','.join(definition)}) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;\n")
                    for row in snapshot.execute(f"SELECT * FROM {table}"):
                        def sql_value(value):
                            if value is None:
                                return "NULL"
                            if isinstance(value, int):
                                return str(value)
                            data = str(value).encode("utf-8").hex()
                            return f"CONVERT(0x{data} USING utf8mb4)" if data else "''"
                        out.write(f"INSERT INTO `{table}` VALUES ({','.join(map(sql_value, row))});\n")
                out.write("COMMIT;\n")
