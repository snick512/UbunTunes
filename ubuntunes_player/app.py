"""Application lifecycle: worker jobs, config reloads, and native windows."""
from dataclasses import replace
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path

from . import APP_ID
from .config import Paths, Settings
from .database import Database
from .gtk import Gio, GLib, Gtk, no_tooltips
from .jobs import Jobs
from .library import is_audio
from .player import Player
from .providers import Providers
from .dialogs import center_dialog

LOG = logging.getLogger(__name__)


class Application(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.paths = Paths.xdg()
        self.window = None
        self.player = None
        self.db = None
        self.jobs = None
        self.mpris = None
        self.theme = None
        self.remote = None
        self.relay = None
        self.remote_cache_timer = 0
        self.monitor = None
        self.reload_timer = self.save_timer = 0
        self.startup_error = None
        self.closing = False

    def do_startup(self):
        Gtk.Application.do_startup(self)
        # Resolve the bundled icon when running directly from a source checkout.
        icons = Path(__file__).resolve().parent.parent / "data"
        if (icons / f"{APP_ID}.svg").is_file():
            Gtk.IconTheme.get_default().prepend_search_path(str(icons))
        Gtk.Window.set_default_icon_name(APP_ID)
        try:
            self.paths.prepare(legacy=Paths.legacy_xdg())
            log_path = self.paths.cache / "ubuntunes.log"
            handler = RotatingFileHandler(log_path, maxBytes=1024*1024, backupCount=2)
            os.chmod(log_path, 0o600)
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
            logging.getLogger("ubuntunes_player").addHandler(handler)
            logging.getLogger("ubuntunes_player").setLevel(logging.INFO)
            self.settings = Settings(self.paths.settings)
            if not self.paths.settings.exists():
                self.settings.save()
            self.db = Database(self.paths.database)
            self.jobs = Jobs(GLib.idle_add, self.paths.database, self.paths.cache)
            self.providers = Providers(self.paths.cache)
            self.player = Player(self.db, self.settings, notify=self.player_event)
            if self.settings.data["record_usage"]:
                self.db.usage("launches")
            from .mpris import MPRIS
            self.mpris = MPRIS(self)
            self.monitor = Gio.File.new_for_path(str(self.paths.settings.parent)).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
            self.monitor.connect("changed", self._config_changed)
            from .remote import RemoteServer
            self.remote = RemoteServer(self.paths.database, providers=self.providers, cache=self.paths.cache, settings_path=self.paths.settings)
            from .relay_client import RelayClient
            self.relay = RelayClient(self.paths, self.providers)
            self.apply_remote()
            self.remote_cache_timer = GLib.timeout_add_seconds(60, self.prune_remote_cache)
        except Exception as error:
            LOG.exception("Could not initialize the player")
            self.startup_error = str(error)

    def do_activate(self):
        if self.closing:
            return
        if self.startup_error:
            dialog = Gtk.MessageDialog(message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.CLOSE,
                                      text="UbunTunes could not start")
            dialog.format_secondary_text(self.startup_error+"\n\nExisting settings and library files have been preserved.")
            dialog.connect("response", lambda w, *_: (w.destroy(), self.quit()))
            self.add_window(dialog)
            no_tooltips(dialog)
            center_dialog(dialog)
            dialog.show_all()
            return
        if self.window is None:
            from .theme import Theme
            from .ui import Window
            self.theme = Theme(self.apply_theme)
            self.apply_theme()
            self.window = Window(self)
        self.window.present()

    def do_open(self, files, count, hint):
        self.activate()
        if self.startup_error:
            return
        self.offer_paths([file.get_path() for file in files if file.get_path()])

    def offer_paths(self, paths):
        folders = []
        for path in paths:
            path = Path(path).expanduser().absolute()
            if path.is_dir():
                folders.append(str(path))
            elif is_audio(path):
                folders.append(str(path.parent))
        if folders and self.window:
            self.window.open_settings("Library", folders=list(dict.fromkeys(folders)))

    def apply_theme(self):
        if self.theme and not self.closing:
            self.theme.apply(self.settings.data)
        self.apply_remote()

    def apply_remote(self):
        if self.relay and not self.closing:
            self.relay.configure(self.settings.data, system_light=bool(self.theme and self.theme.system_light))
        if self.remote and not self.closing:
            previous_error = self.remote.error
            self.remote.configure(self.settings.data, system_light=bool(self.theme and self.theme.system_light))
            if self.remote.error and self.remote.error != previous_error:
                LOG.warning("%s", self.remote.error)
                if self.window:
                    self.window.status(self.remote.error)
            dialog = self.window.settings_dialog if self.window else None
            if dialog:
                dialog.update_remote_status()

    def apply_settings(self):
        self.apply_theme()
        self.player.backend.volume(self.settings.data["volume"])
        self.player.configure_shuffle_history()
        if self.window:
            self.window.apply_settings()
            self.window.now_playing()
        if self.mpris:
            self.mpris.changed()
        self.request_online()
        # Deliberately no scan here: applying/reloading settings only saves preferences.

    def prune_remote_cache(self):
        if self.closing:
            return False
        def done(_, error):
            if error:
                LOG.warning("Transcoded cache cleanup unavailable: %s", error)
        self.jobs.submit(self.remote.transcodes.prune, done)
        return True

    def _config_changed(self, monitor, file, other, event):
        if self.closing or not any(f and f.get_basename() == "settings.json" for f in (file, other)):
            return
        if self.reload_timer:
            GLib.source_remove(self.reload_timer)
        self.reload_timer = GLib.timeout_add(400, self.reload_settings)

    def reload_settings(self):
        self.reload_timer = 0
        if self.closing:
            return False
        try:
            if self.settings.changed():
                self.settings.reload()
                self.apply_settings()
                if self.window:
                    self.window.status("External settings changes loaded")
        except (ValueError, OSError) as error:
            LOG.warning("Settings reload refused: %s", error)
            if self.window:
                self.window.error(error)
        return False

    def save_settings(self):
        self.save_timer = 0
        if not self.closing:
            try:
                previous = self.settings.fingerprint
                self.settings.save()
                dialog = self.window.settings_dialog if self.window else None
                if dialog and dialog.fingerprint == previous:
                    dialog.fingerprint = self.settings.fingerprint
            except (ValueError, OSError) as error:
                LOG.warning("Settings save refused: %s", error)
                if self.window:
                    self.window.status(str(error))
        return False

    def schedule_settings_save(self):
        if self.save_timer:
            GLib.source_remove(self.save_timer)
        self.save_timer = GLib.timeout_add(700, self.save_settings)

    def scan(self):
        if self.closing:
            return
        roots = self.settings.roots()
        if not roots:
            self.window.scan_state("Add a music folder before scanning.")
            return

        def done(result, error):
            if self.closing:
                return
            if error:
                LOG.error("Library scan failed", exc_info=(type(error), error, error.__traceback__))
                self.window.scan_state(str(error))
                self.window.error(error)
            else:
                self.window.scan_state(result.message())
                self.player.library_updated()
                self.window.refresh()
                if self.player.current:
                    self.window.now_playing()
                    self.request_online()
            if self.window.settings_dialog:
                self.window.settings_dialog.update_stats()

        def progress(count, path):
            if self.window:
                self.window.scan_state(f"Scanning… {count:,} files checked · {Path(path).name}")

        started = self.jobs.start_scan(roots, done, progress)
        self.window.scan_state("Indexing music in the background…" if started else "A library scan is already running.")

    def request_online(self, refresh_lyrics=False):
        if not self.player or self.closing:
            return
        track = self.player.current
        if track is None:
            self.jobs.cancel_online()
            return
        options = self.settings.data
        if refresh_lyrics:
            indexed = self.db.track(track.id)
            self.player.current = track = replace(track, lyrics=indexed.lyrics if indexed else "")
            options = {**options, "_refresh_lyrics": True}
            if self.window:
                self.window.now_playing()

        def done(result, error):
            if self.closing or self.player.current is None or self.player.current.id != track.id:
                return
            if error:
                LOG.warning("Provider lookup failed: %s", error)
                return
            changed = 0
            if result.art_path and Path(result.art_path).name.startswith("cover-"):
                changed = self.db.set_art(track, result.art_path)
            self.player.current = replace(self.player.current,
                art_path=result.art_path or self.player.current.art_path,
                lyrics=result.lyrics or self.player.current.lyrics)
            if self.window:
                self.window.now_playing()
                if changed:
                    self.window.refresh()
                if result.message:
                    LOG.info("Provider lookup: %s", result.message)
            if self.mpris:
                self.mpris.changed()
        self.jobs.online(self.providers, track, options, done)

    def player_event(self, kind, value):
        if self.closing:
            return
        if self.window:
            if kind == "position":
                self.window.position()
            elif kind in ("track", "state"):
                self.window.now_playing()
            elif kind == "options":
                self.window.options_changed()
            elif kind == "shuffle_history" and self.window.settings_dialog:
                self.window.settings_dialog.update_shuffle_history()
            elif kind == "queue" and self.window.query.view == "queue":
                self.window.refresh()
            elif kind == "error":
                self.window.status(value)
                LOG.warning("Playback: %s", value)
        if kind == "track":
            self.request_online()
        if kind == "options":
            if self.save_timer:
                GLib.source_remove(self.save_timer)
            self.save_timer = GLib.timeout_add(700, self.save_settings)
        if self.mpris and kind not in ("position", "shuffle_history"):
            self.mpris.changed(kind, value)

    def do_shutdown(self):
        self.closing = True
        if self.relay:
            self.relay.close()
        if self.remote:
            self.remote.close()
        if self.window:
            self.window.closing()
        for name in ("reload_timer", "save_timer", "remote_cache_timer"):
            value = getattr(self, name)
            if value:
                GLib.source_remove(value)
                setattr(self, name, 0)
        if self.monitor:
            self.monitor.cancel()
        if self.jobs:
            self.jobs.close()
        if self.mpris:
            self.mpris.close()
        if self.player:
            self.player.close()
        if hasattr(self, "settings") and not self.startup_error:
            try:
                self.settings.save()
            except (OSError, ValueError) as error:
                LOG.warning("Shutdown settings save refused: %s", error)
        if self.db:
            self.db.close()
        Gtk.Application.do_shutdown(self)
