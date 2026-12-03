"""Run browser-independent playback logic with an available JavaScript engine."""
from pathlib import Path
import shutil
import subprocess
import unittest


class RemotePlaybackTests(unittest.TestCase):
    def run_javascript(self, code, expected):
        runtime = shutil.which("node") or shutil.which("gjs")
        if runtime is None:
            self.skipTest("JavaScript playback checks need Node.js or GJS")
        argument = "-c" if Path(runtime).name == "gjs" else "-e"
        result = subprocess.run([runtime, argument, code], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertIn(expected, result.stdout)

    def test_shuffle_repeat_and_playback_history(self):
        source = Path(__file__).resolve().parent.parent
        code = (source / "ubuntunes_player/remote_web/playback.js").read_text()
        code += "\n"+(source / "tests/remote_playback_test.js").read_text()
        self.run_javascript(code, "Remote playback checks passed")

    def test_lyrics_popup_stale_requests_and_browser_controls(self):
        source = Path(__file__).resolve().parent.parent
        fixture = (source / "tests/remote_ui_test.js").read_text()
        code = fixture.replace("// REMOTE_SOURCE", (source / "ubuntunes_player/remote_web/remote.js").read_text())
        code = (source / "ubuntunes_player/remote_web/playback.js").read_text()+"\n"+code
        self.run_javascript(code, "Remote UI checks passed")

    def test_independent_api_connections_and_scoped_sessions(self):
        source = Path(__file__).resolve().parent.parent
        fixture = (source / "tests/remote_connection_test.js").read_text()
        code = fixture.replace("// CONNECTION_SOURCE", (source / "ubuntunes_player/remote_web/connection.js").read_text())
        self.run_javascript(code, "Independent connection checks passed")

    def test_relay_dashboard_converts_gb_limits_and_saves_cycling_controls(self):
        source = Path(__file__).resolve().parent.parent
        fixture = (source / "tests/remote_admin_test.js").read_text()
        code = fixture.replace("// ADMIN_SOURCE", (source / "ubuntunes_player/remote_web/admin.js").read_text())
        self.run_javascript(code, "Remote administration checks passed")
