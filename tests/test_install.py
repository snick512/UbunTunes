import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from ubuntunes_player import APP_ID, APP_NAME, __version__


SOURCE = Path(__file__).resolve().parent.parent


class InstallTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="ubuntunes-install-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.target = self.root / "stage/opt/ubuntunes"
        self.environment = {**os.environ, "DISPLAY": "", "WAYLAND_DISPLAY": "",
            "XDG_CONFIG_HOME": str(self.root / "config"), "XDG_DATA_HOME": str(self.root / "data"),
            "XDG_CACHE_HOME": str(self.root / "cache")}

    def install(self, *arguments):
        return subprocess.run([sys.executable, str(SOURCE / "scripts/install.py"),
            "--destdir", str(self.root / "stage"), "--prefix", "/opt/ubuntunes", *arguments],
            cwd=self.root, env=self.environment, text=True, capture_output=True, check=True)

    def test_relocatable_launcher_desktop_icon_and_source_package_match(self):
        self.assertIn("Installed UbunTunes", self.install().stdout)
        launcher = self.target / "bin/ubuntunes"
        self.assertTrue(launcher.stat().st_mode & stat.S_IXUSR)
        result = subprocess.run([sys.executable, str(launcher), "--version"], cwd=self.root,
            env=self.environment, text=True, capture_output=True, check=True)
        self.assertEqual(result.stdout.strip(), f"{APP_NAME} {__version__} (Python)")
        result = subprocess.run([sys.executable, str(launcher), "--print-paths"], cwd=self.root,
            env=self.environment, text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout)["settings"], str(self.root / "config/ubuntunes/settings.json"))
        self.assertFalse((self.root / "config").exists(), "Read-only CLI commands must not migrate or create profiles")
        relay = self.target / "bin/ubuntunes-relay"
        self.assertTrue(relay.stat().st_mode & stat.S_IXUSR)
        result = subprocess.run([sys.executable, str(relay), "--help"], cwd=self.root,
            env=self.environment, text=True, capture_output=True, check=True)
        self.assertIn("outbound-upload music relay", result.stdout)
        self.assertFalse((self.root / "relay.json").exists())
        package = self.target / "share/ubuntunes/ubuntunes_player"
        self.assertEqual({p.name for p in package.glob("*.py")},
                         {p.name for p in (SOURCE / "ubuntunes_player").glob("*.py")})
        for asset in (SOURCE / "ubuntunes_player/remote_web").iterdir():
            self.assertEqual((package / "remote_web" / asset.name).read_bytes(), asset.read_bytes())
        desktop = (self.target / f"share/applications/{APP_ID}.desktop").read_text()
        for value in (f"Name={APP_NAME}", "Exec=ubuntunes %F", f"Icon={APP_ID}"):
            self.assertIn(value, desktop)
        icon = ET.parse(self.target / f"share/icons/hicolor/scalable/apps/{APP_ID}.svg")
        self.assertEqual(icon.find("{http://www.w3.org/2000/svg}title").text, APP_NAME)
        self.assertFalse(list(self.target.rglob("yt-dlp*")))

    def test_upgrade_retires_old_application_code_without_removing_unrelated_files(self):
        legacy = self.target / "share/neon-music"
        package = legacy / "neon_music"
        package.mkdir(parents=True)
        (package / "youtube.py").write_text("retired code")
        (legacy / "yt-dlp_linux").write_bytes(b"retired executable")
        note = legacy / "personal-note.txt"
        note.write_text("keep")
        library = legacy / "library.sqlite3"
        library.write_bytes(b"preserve legacy library")
        old_launcher = self.target / "bin/neon-music"
        old_launcher.parent.mkdir(parents=True)
        old_launcher.write_text("old launcher")
        old_desktop = self.target / "share/applications/io.github.neon_music.Player.desktop"
        old_desktop.parent.mkdir(parents=True)
        old_desktop.write_text("old desktop entry")
        self.install()
        self.assertFalse(package.exists())
        self.assertFalse((legacy / "yt-dlp_linux").exists())
        self.assertFalse(old_launcher.exists())
        self.assertFalse(old_desktop.exists())
        self.assertEqual(note.read_text(), "keep")
        self.assertEqual(library.read_bytes(), b"preserve legacy library")
        # A subsequent upgrade also removes stale code from a new-name install.
        retired = self.target / "share/ubuntunes/ubuntunes_player/youtube.py"
        retired.write_text("retired code")
        self.install()
        self.assertFalse(retired.exists())

    def test_uninstall_keeps_profiles_music_and_other_applications(self):
        self.install()
        protected = [self.root / "config/ubuntunes/settings.json", self.root / "data/ubuntunes/library.sqlite3",
                     self.root / "music/song.flac", self.target / "share/ubuntunes/library.sqlite3",
                     self.target / "bin/unrelated-app"]
        for path in protected:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"keep")
        self.install("--uninstall")
        self.assertFalse((self.target / "bin/ubuntunes").exists())
        self.assertFalse((self.target / "bin/ubuntunes-relay").exists())
        self.assertFalse((self.target / "share/ubuntunes/ubuntunes_player").exists())
        self.assertFalse((self.target / f"share/applications/{APP_ID}.desktop").exists())
        self.assertTrue(all(path.read_bytes() == b"keep" for path in protected))
