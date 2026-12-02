"""Persistent desktop selections and local-time windows for paced relay syncing."""
from contextlib import closing, contextmanager
from datetime import datetime
import os
from pathlib import Path
import sqlite3
import time


def window_open(options, now=None):
    """The end is exclusive; an equal start/end means all day, including overnight."""
    if not options["relay_schedule_enabled"]:
        return True
    now = now or datetime.now().astimezone()
    minute = now.hour*60+now.minute
    def minutes(value):
        hour, minute = map(int, value.split(":"))
        return hour*60+minute
    start, end = (minutes(options[key]) for key in ("relay_schedule_start", "relay_schedule_end"))
    if start == end:
        return True
    return start <= minute < end if start < end else minute >= start or minute < end


class UploadQueue:
    """Outbox entries are scoped to the selected server and acknowledged by version."""
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS outbox(
                    server TEXT NOT NULL, track_id INTEGER NOT NULL,
                    generation INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY(server,track_id));
                CREATE TABLE IF NOT EXISTS schedule(server TEXT PRIMARY KEY,next_batch REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS full_sync(server TEXT PRIMARY KEY);
            """)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            yield db

    def add(self, server, ids):
        ids = list(ids)
        if any(type(identity) is not int or not 1 <= identity <= 2**53-1 for identity in ids):
            raise ValueError("Select indexed songs to sync to the remote server.")
        ids = list(dict.fromkeys(ids))
        with self.db() as db:
            db.executemany("INSERT INTO outbox(server,track_id) VALUES(?,?) "
                           "ON CONFLICT(server,track_id) DO UPDATE SET generation=generation+1",
                           [(server, identity) for identity in ids])
        return len(ids)

    def batch(self, server):
        with self.db() as db:
            return db.execute("SELECT track_id,generation FROM outbox WHERE server=? ORDER BY rowid LIMIT 200", (server,)).fetchall()

    def acknowledge(self, server, entries):
        with self.db() as db:
            db.executemany("DELETE FROM outbox WHERE server=? AND track_id=? AND generation=?",
                           [(server, *entry) for entry in entries])

    def count(self, server):
        with self.db() as db:
            return db.execute("SELECT COUNT(*) FROM outbox WHERE server=?", (server,)).fetchone()[0]

    def next_batch(self, server):
        with self.db() as db:
            row = db.execute("SELECT next_batch FROM schedule WHERE server=?", (server,)).fetchone()
            return row[0] if row else 0

    def full_requested(self, server):
        with self.db() as db:
            return db.execute("SELECT 1 FROM full_sync WHERE server=?", (server,)).fetchone() is not None

    def request_full(self, server, enabled):
        with self.db() as db:
            if enabled:
                db.execute("INSERT OR IGNORE INTO full_sync VALUES(?)", (server,))
            else:
                db.execute("DELETE FROM full_sync WHERE server=?", (server,))

    def defer(self, server, seconds, now=None):
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO schedule VALUES(?,?)", (server, (time.time() if now is None else now)+seconds))
