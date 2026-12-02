"""Import the previous application's profile without moving original files."""
from contextlib import closing
import fcntl
import os
from pathlib import Path
import sqlite3
import tempfile


def import_profile(current, legacy):
    entries = ((legacy.settings, current.settings, False),
               (legacy.database, current.database, True))
    if not any(source.is_file() and not target.exists() for source, target, _ in entries):
        return
    # Serialize first launches. Each imported file is published atomically;
    # a failed/partial import can be retried without replacing an existing file.
    lock_path = current.settings.parent / ".profile-import.lock"
    with lock_path.open("a+b") as lock:
        os.chmod(lock_path, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        for source, target, database in entries:
            if target.exists() or not source.is_file():
                continue
            fd, name = tempfile.mkstemp(prefix=".profile-import-", dir=target.parent)
            os.close(fd)
            temporary = Path(name)
            try:
                if database:
                    # SQLite's backup includes committed WAL data, including
                    # tracks, playlists, favorites, queue, and shuffle history.
                    with closing(sqlite3.connect(source.absolute().as_uri()+"?mode=ro", uri=True)) as origin:
                        with closing(sqlite3.connect(temporary)) as destination:
                            origin.backup(destination)
                else:
                    with temporary.open("wb") as output:
                        output.write(source.read_bytes())
                        output.flush()
                        os.fsync(output.fileno())
                os.chmod(temporary, 0o600)
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
