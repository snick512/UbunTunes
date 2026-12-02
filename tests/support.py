from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
import wave

from ubuntunes_player.config import Paths, Settings
from ubuntunes_player.database import Database, Track


def wav(path, seconds=1, rate=44100, channels=2):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(bytes(int(rate*seconds)*channels*2))
    return path


class Case(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ubuntunes-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.paths = Paths(self.root / "config/settings.json", self.root / "data/library.sqlite3", self.root / "cache")
        self.paths.prepare()
        self.settings = Settings(self.paths.settings)
        self.db = Database(self.paths.database)
        self.addCleanup(self.db.close)

    def track(self, name="song", **kwargs):
        path = wav(self.root / "music" / (name+".wav"))
        track = Track(path=str(path), title=name, size=path.stat().st_size, duration_ms=1000, **kwargs)
        return self.db.track(self.db.upsert(track))
