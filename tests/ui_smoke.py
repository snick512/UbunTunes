"""Run on a graphical desktop: isolated real-window smoke checks."""
import os
import gc
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import time
import traceback
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ubuntunes_player.gtk import Gio, GLib, Gtk, no_tooltips

if not Gtk.init_check()[0]:
    print("UI smoke test needs access to a graphical display; no UI tests were run.")
    raise SystemExit(77)

from ubuntunes_player.app import Application
from ubuntunes_player.database import Database, Query, Track


def verify_dialog(dialog, parent):
    assert dialog.get_transient_for() is parent
    placement = dialog._ubuntunes_dialog_placement
    assert placement.parent is parent
    monitor = placement.monitor()
    if monitor is not None:
        area = monitor.get_workarea()
        width, height = dialog.get_default_size()
        assert width <= max(1, area.width-32)
        assert height <= max(1, area.height-32)


class NoMPRIS:
    def __init__(self, app):
        pass
    def changed(self, *args):
        pass
    def close(self):
        pass


class Smoke(Application):
    failed = False

    def do_activate(self):
        super().do_activate()
        GLib.idle_add(self.exercise)

    def exercise(self):
        try:
            assert self.startup_error is None, self.startup_error
            window = self.window
            assert window.get_title() == "UbunTunes"
            assert set(window.nav_rows) == {"home", "library", "liked", "starred", "queue"}
            assert not window.transport_title.get_sensitive()
            assert window.segments.get_spacing() == 12
            assert not hasattr(window, "load_more")
            window.open_settings("Library", [str(Path.home() / "Music")])
            form = window.settings_dialog
            assert form is not None
            assert form.player_window is window
            verify_dialog(form, window)
            picker = form.choose_folder()
            assert isinstance(picker, Gtk.FileChooserDialog)
            assert picker.get_visible()
            gc.collect()
            assert form.file_choosers.dialogs["library"] is picker
            assert form.choose_folder() is picker
            assert picker.get_transient_for() is form
            verify_dialog(picker, form)
            assert picker.get_select_multiple()
            picker.response(Gtk.ResponseType.CANCEL)
            assert "library" not in form.file_choosers.dialogs
            assert not self.jobs.scanning
            assert form.notebook.get_tab_pos() == Gtk.PositionType.LEFT
            assert form.notebook.get_current_page() == form.pages["Library"]
            assert form.apply()
            form.select_page("Appearance")
            form.fields["background_color"][0].set_text("#201735")
            form.fields["text_color"][0].set_text("#eeddee")
            form.fields["font_family"][0].set_text("Sans")
            form.fields["font_size"][0].set_value(13)
            assert form.apply()
            window.song_columns["artist"].set_fixed_width(530)
            window.tree.move_column_after(window.song_columns["album"], None)
            assert form.apply()
            assert self.settings.data["column_layout"]["widths"]["artist"] == 530
            assert self.settings.data["column_layout"]["order"][0] == "album"
            window.refresh()
            assert window.song_columns["artist"].get_fixed_width() == 530
            form.reset_appearance()
            form.reset_columns()
            assert form.apply()
            assert window.song_columns["artist"].get_fixed_width() == 180
            assert set(form.pages) == {"Appearance", "Library", "Artwork & lyrics", "Playback", "Remote", "Shortcuts", "Dashboard"}
            form.select_page("Remote")
            assert not self.remote.running
            assert form.fields["remote_port"][0].get_value_as_int() == 8765
            assert not form.remote_password.get_visibility()
            assert not form.remote_open.get_sensitive()
            assert form.fields["remote_transcode_mode"][0].get_active_id() == "auto"
            assert form.fields["remote_transcode_cache_mb"][0].get_value_as_int() == 1024
            assert form.fields["remote_transcode_cache_days"][0].get_value_as_int() == 30
            assert not form.fields["relay_enabled"][0].get_active()
            assert form.fields["remote_preload_enabled"][0].get_active()
            assert form.fields["remote_preload_tracks"][0].get_value_as_int() == 2
            assert not form.fields["relay_upload_mp3"][0].get_active()
            form.fields["relay_upload_mp3"][0].set_active(True)
            assert not form.fields["relay_sync_liked"][0].get_active()
            assert not form.fields["relay_sync_starred"][0].get_active()
            form.fields["relay_sync_liked"][0].set_active(True)
            form.fields["relay_sync_starred"][0].set_active(True)
            assert not form.fields["relay_upload_key"][0].get_visibility()
            form.fields["relay_schedule_enabled"][0].set_active(True)
            form.fields["relay_schedule_start"][0].set_text("22:00")
            form.fields["relay_schedule_end"][0].set_text("06:00")
            form.fields["relay_sync_interval_minutes"][0].set_value(30)
            assert form.apply()
            assert self.settings.data["relay_schedule_start"] == "22:00"
            assert self.settings.data["relay_sync_interval_minutes"] == 30
            assert self.settings.data["relay_upload_mp3"]
            assert self.settings.data["relay_sync_liked"] and self.settings.data["relay_sync_starred"]
            form.pause_relay_sync()
            assert not self.settings.data["relay_sync_liked"] and not self.settings.data["relay_sync_starred"]
            assert not self.relay.publisher
            assert not self.jobs.scanning
            assert self.db.count() == 0
            form.select_page("Shortcuts")
            form.reset_shortcuts()
            assert form.apply()
            form.select_page("Playback")
            form.fields["shuffle_history_limit"][0].set_value(250)
            assert form.apply()
            assert self.settings.data["shuffle_history_limit"] == 250
            assert self.player.real_shuffle.recent.maxlen == 250
            form.clear_shuffle_log()
            assert self.db.shuffle_history() == []
            window.show_help()
            assert window.help_dialog is not None
            verify_dialog(window.help_dialog, window)
            window.help_dialog.destroy()
            form.destroy()
            assert window.settings_dialog is None
            window.action("settings")
            assert window.settings_dialog is not None
            window.settings_dialog.destroy()
            window.action("rescan")
            assert window.settings_dialog is not None
            assert window.settings_dialog.notebook.get_current_page() == window.settings_dialog.pages["Library"]
            window.settings_dialog.destroy()
            window.playlist_dialog()
            dialogs = [w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.Dialog) and w.get_title() == "New playlist"]
            assert len(dialogs) == 1
            verify_dialog(dialogs[0], window)
            dialogs[0].destroy()
            for theme in ("light", "dark", "system"):
                self.settings.data["theme"] = theme
                self.apply_settings()
            self.settings.data["hide_extra_controls"] = False
            self.apply_settings()
            assert window.extras.get_parent() == window.transport
            self.settings.data["hide_extra_controls"] = True
            self.apply_settings()
            assert window.extras.get_parent() == window.popover
            track_id = self.db.upsert(Track(path=str(self.paths.cache / "navigation.wav"),
                title="Navigation fixture", artist="Artist & <friends>", album="Album <Vol. 1>"))
            track = self.db.track(track_id)
            self.player.current = track
            window.now_playing()
            assert not window.lyrics_box.get_visible()
            self.player.current = replace(track, lyrics="[ar:Fixture]\n[00:01.00]A readable fixture line")
            window.now_playing()
            assert window.lyrics.get_text() == "A readable fixture line"
            assert window.lyrics_box.get_visible()
            assert all(child.get_visible() for child in window.lyrics_box.get_children())
            self.player.current = replace(track, lyrics="Instrumental")
            window.now_playing()
            window.lyrics_box.show_all()
            assert window.lyrics.get_text() == ""
            assert not window.lyrics_box.get_visible()
            self.player.current = track
            window.now_playing()
            assert window.track_artist.get_text() == track.artist
            assert window.track_album.get_text() == track.album
            assert 'underline="none"' in window.track_artist.get_label()
            assert 'underline="none"' in window.track_album.get_label()
            assert window.transport_title.get_text() == track.title
            assert 'underline="none"' in window.transport_title.get_label()
            assert window.transport_title.get_sensitive()
            assert window.transport_artist.get_sensitive()
            for column in window.collection_columns:
                assert all(cell.get_property("underline") == 0 for cell in column.get_cells())
            queue_before = list(self.player.ids)
            for label, kind in ((window.track_artist, "artist"), (window.track_album, "album"),
                                (window.transport_artist, "artist"), (window.transport_title, "album")):
                window.search.set_text("unrelated search")
                assert label.emit("activate-link", f"ubuntunes:{kind}")
                assert window.query.view == kind
                assert window.query.artist == track.artist
                assert window.search.get_text() == ""
                if kind == "album":
                    assert window.query.album == track.album
                    assert window.query.album_key == Query.for_album(track).album_key
            for column, kind in window.collection_columns.items():
                window.model.clear()
                window.model.append((str(track_id), track.title, track.artist, track.album,
                    "0:00", "", 0, "#888899", False))
                window._activate_track(window.tree, Gtk.TreePath.new_from_indices([0]), column)
                assert window.query.view == kind
                assert window.query.artist == track.artist
            assert self.player.ids == queue_before
            assert self.player.state == "Stopped"
            assert not hasattr(window, "playback_state")
            window.navigate("library", search="remembered filter", mode="artists")
            window.navigate("artist", artist=track.artist, search="")
            window.open_track_collection(track, "album")
            window.history_back.clicked()
            assert window.query.view == "artist" and window.mode == "albums"
            window.history_back.clicked()
            assert window.query.view == "library" and window.mode == "artists"
            assert window.search.get_text() == "remembered filter"
            window.history_forward.clicked()
            assert window.query.view == "artist" and window.search.get_text() == ""
            window.history_forward.clicked()
            assert window.query.album_key == Query.for_album(track).album_key
            window.history_back.clicked()
            window.navigate("liked", search="")
            assert not window.history_forward.get_sensitive()
            assert self.player.ids == queue_before
            no_tooltips(window)
            def verify(widget):
                assert not widget.get_has_tooltip(), type(widget).__name__
                if isinstance(widget, Gtk.Container):
                    widget.forall(verify)
            verify(window)
            self.start_metadata_check(track_id)
        except Exception:
            self.failed = True
            traceback.print_exc()
        if self.failed:
            self.quit()
        return False

    def start_metadata_check(self, track_id):
        self.metadata_identity = track_id
        editor = self.window.edit_metadata([track_id])
        assert editor is self.window.metadata_dialog
        verify_dialog(editor, self.window)
        editor.widgets["artist"].set_text("Edited & <artist>")
        editor.write_files.set_active(False)
        editor.save()
        self.metadata_deadline = time.monotonic()+10
        GLib.timeout_add(60, self.check_metadata)

    def check_metadata(self):
        try:
            assert time.monotonic() < self.metadata_deadline, "Metadata edit did not finish"
            if self.window.metadata_dialog is not None:
                return True
            track = self.db.track(self.metadata_identity)
            assert track.artist == "Edited & <artist>"
            assert self.player.current.artist == track.artist
            assert self.player.state == "Stopped"
            assert not self.jobs.scanning
            self.start_continuous_browsing_check()
            return False
        except Exception:
            self.failed = True
            traceback.print_exc()
            self.quit()
            return False

    def start_continuous_browsing_check(self):
        for index in range(335):
            self.db.upsert(Track(path=str(self.paths.cache / f"browse-{index}.flac"),
                title=f"Song {index:04}", artist=f"Artist {index//5:03}", album=f"Album {index//5:03}"))
        self.expected_songs = self.db.count()
        self.expected_albums = len(self.db.collections(artists=False, limit=10000))
        self.browse_phase = "songs"
        self.browse_deadline = time.monotonic()+15
        self.window.mode = "songs"
        self.window.segment_buttons["songs"].set_active(True)
        self.window.navigate("library")
        GLib.timeout_add(60, self.check_continuous_browsing)

    def check_continuous_browsing(self):
        try:
            window = self.window
            assert time.monotonic() < self.browse_deadline, "Continuous browsing never reached the final page"
            if window.pages.busy:
                return True
            if not window.pages.has_more:
                if self.browse_phase == "songs":
                    assert len(window.model) == self.expected_songs
                    self.browse_phase = "albums"
                    window.segment_buttons["albums"].set_active(True)
                    return True
                assert len(window.cards.get_children()) == self.expected_albums
                print("UI smoke checks passed, including plain navigation links and automatic scrolling across song and album pages.")
                self.quit()
                return False
            scroll = window.song_scroll if self.browse_phase == "songs" else window.card_scroll
            adjustment = scroll.get_vadjustment()
            adjustment.set_value(max(0, adjustment.get_upper()-adjustment.get_page_size()))
            return True
        except Exception:
            self.failed = True
            traceback.print_exc()
            self.quit()
            return False


with tempfile.TemporaryDirectory(prefix="ubuntunes-ui-") as folder:
    for variable, suffix in (("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache")):
        os.environ[variable] = str(Path(folder) / suffix)
    with patch("ubuntunes_player.mpris.MPRIS", NoMPRIS):
        app = Smoke()
        app.set_application_id("io.github.ubuntunes.Test")
        app.set_flags(Gio.ApplicationFlags.HANDLES_OPEN | Gio.ApplicationFlags.NON_UNIQUE)
        status = app.run(["ubuntunes-ui-test"])
        if app.jobs:
            app.jobs.executor.shutdown(wait=True, cancel_futures=True)
        raise SystemExit(1 if app.failed else status)
