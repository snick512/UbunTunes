"""Separate, disk-backed relay catalog, transfer state and catalog import staging."""
from contextlib import contextmanager
import os
from pathlib import Path

from .database import Database


SCHEMA = """
CREATE TABLE IF NOT EXISTS main.relay_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS main.relay_catalog(id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
 data TEXT NOT NULL,audio_cached INTEGER NOT NULL DEFAULT 0,lyrics_ready INTEGER NOT NULL DEFAULT 0,
 encoded_key TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS relay_state.relay_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS relay_state.relay_requests(track_id INTEGER NOT NULL,
 kind TEXT NOT NULL,revision TEXT NOT NULL,status TEXT NOT NULL,priority INTEGER NOT NULL DEFAULT 0,
 lease_until REAL NOT NULL DEFAULT 0,retry_at REAL NOT NULL DEFAULT 0,error TEXT NOT NULL DEFAULT '',
 PRIMARY KEY(track_id,kind));
CREATE INDEX IF NOT EXISTS relay_state.requests_waiting ON relay_requests(status,retry_at,priority);
CREATE TABLE IF NOT EXISTS relay_state.relay_uploaded(track_id INTEGER PRIMARY KEY,revision TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS relay_state.relay_files(path TEXT PRIMARY KEY,track_id INTEGER NOT NULL,
 kind TEXT NOT NULL,size INTEGER NOT NULL,uploaded_at REAL NOT NULL,touched REAL NOT NULL);
CREATE INDEX IF NOT EXISTS relay_state.files_oldest ON relay_files(uploaded_at,path);
CREATE INDEX IF NOT EXISTS relay_state.files_track ON relay_files(track_id);
CREATE TABLE IF NOT EXISTS relay_state.usage(key TEXT PRIMARY KEY,value INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS relay_import.relay_staging(id INTEGER PRIMARY KEY,data TEXT NOT NULL);
"""


class RelayDatabases:
    CACHE_KIB = 512

    def __init__(self, directory):
        directory = Path(directory)
        self.catalog = directory / "library.sqlite3"
        self.state = directory / "relay-state.sqlite3"
        self.staging = directory / "catalog-staging.sqlite3"
        with self.connect() as db:
            db.executescript(SCHEMA)
            # Commit the copies before retiring legacy tables. If interrupted, a
            # restart finishes retirement without overwriting the newer state.
            migrated = db.execute("SELECT 1 FROM relay_state.relay_meta WHERE key='database_layout'").fetchone()
            if not migrated:
                # WAL commits are atomic per file. Finish the staging copy
                # before committing the state marker, then retire main tables.
                with db:
                    if db.execute("SELECT 1 FROM main.sqlite_master WHERE type='table' AND name='relay_staging'").fetchone():
                        db.execute("INSERT OR IGNORE INTO relay_import.relay_staging SELECT * FROM main.relay_staging")
                with db:
                    for name in ("relay_requests", "usage"):
                        if db.execute("SELECT 1 FROM main.sqlite_master WHERE type='table' AND name=?", (name,)).fetchone():
                            db.execute(f"INSERT OR IGNORE INTO relay_state.{name} SELECT * FROM main.{name}")
                    db.execute("INSERT OR REPLACE INTO relay_state.relay_meta VALUES('database_layout','2')")
            # Keep the catalog digest/theme in the catalog's own transaction.
            # Also tolerate a profile created by an earlier split-layout build.
            with db:
                db.execute("INSERT OR IGNORE INTO main.relay_meta SELECT key,value FROM relay_state.relay_meta WHERE key<>'database_layout'")
            with db:
                db.execute("DELETE FROM relay_state.relay_meta WHERE key<>'database_layout'")
            with db:
                for name in ("relay_requests", "relay_staging"):
                    db.execute(f"DROP TABLE IF EXISTS main.{name}")
                db.execute("DELETE FROM main.usage")
        for path in (self.catalog, self.state, self.staging):
            os.chmod(path, 0o600)

    @contextmanager
    def connect(self):
        with Database(self.catalog, cache_kib=self.CACHE_KIB) as library:
            db = library.connection
            for name, path in (("relay_state", self.state), ("relay_import", self.staging)):
                db.execute(f"ATTACH DATABASE ? AS {name}", (str(path),))
                db.execute(f"PRAGMA {name}.journal_mode=WAL")
                db.execute(f"PRAGMA {name}.cache_size=-{self.CACHE_KIB}")
            yield db
