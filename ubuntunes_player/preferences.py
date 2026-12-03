"""Settings dashboard; the only place that initiates a library scan."""
from copy import deepcopy
from pathlib import Path
import sqlite3

from .config import normalize
from .appearance import APPEARANCE_DEFAULTS
from .columns import DEFAULT_LAYOUT
from .database import Database
from .filechooser import FileChoosers
from .dialogs import center_dialog
from .gtk import (Gdk, Gio, GLib, Gtk, accessible, button, margin, no_tooltips,
                  scrolled, text_label)
from . import shortcuts
from .shuffle import MAX_HISTORY_LIMIT
from .remote_auth import hash_password


class Preferences(Gtk.Dialog):
    def __init__(self, window):
        super().__init__(title="Settings", transient_for=window, use_header_bar=True)
        # Gtk.Dialog.window is a native struct field, not an application reference.
        self.player_window = window
        self.app = window.app
        self.draft = deepcopy(self.app.settings.data)
        self.fingerprint = self.app.settings.fingerprint
        self.capture = None
        self.fields = {}
        self.pages = {}
        self.key_buttons = {}
        self.pickers = {}
        self.reset_columns_pending = False
        self.file_choosers = FileChoosers(self, lambda error: self.error_label.set_text(error))
        self.folder_check_generation = 0
        self.folder_check_future = None
        self.cache_generation = 0
        self.cache_future = None
        self.relay_status_timer = 0
        self.set_default_size(900, 740)
        self.set_size_request(760, 560)
        self.connect("key-press-event", self._key)
        self.connect("focus-out-event", lambda *_: self.cancel_capture())
        self.connect("destroy", self._destroy)
        self.notebook = Gtk.Notebook(scrollable=True)
        self.notebook.set_tab_pos(Gtk.PositionType.LEFT)
        self.notebook.set_show_border(False)
        self.notebook.get_style_context().add_class("settings-tabs")
        self.get_content_area().pack_start(self.notebook, True, True, 0)
        self._appearance()
        self._library()
        self._providers()
        self._playback()
        self._remote()
        self._shortcuts()
        self._dashboard()
        footer = margin(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10), 14)
        self.error_label = text_label("", "error", True)
        footer.pack_start(self.error_label, False, False, 0)
        line = Gtk.Box(spacing=10)
        reload_button = button(text="Reload settings", action=self.reload)
        reload_button.get_style_context().add_class("quiet")
        line.pack_start(reload_button, False, False, 0)
        close_button = button(text="Close", action=self.destroy)
        close_button.get_style_context().add_class("quiet")
        line.pack_end(close_button, False, False, 0)
        apply = button(text="Apply", action=self.apply)
        apply.get_style_context().add_class("primary")
        line.pack_end(apply, False, False, 0)
        footer.pack_start(line, False, False, 0)
        self.get_content_area().pack_end(footer, False, False, 0)
        no_tooltips(self)
        center_dialog(self, window)
        self.show_all()
        self.scan_state()

    def _page(self, name, subtitle):
        content = margin(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18), 24)
        content.pack_start(text_label(name, "title"), False, False, 0)
        content.pack_start(text_label(subtitle, "muted", True), False, False, 0)
        tab = Gtk.Label(label=name, xalign=0)
        tab.set_width_chars(15)
        index = self.notebook.append_page(scrolled(content), tab)
        self.pages[name] = index
        return content

    def _row(self, page, name, widget):
        row = Gtk.Box(spacing=16)
        label = text_label(name, wrap=True)
        label.set_max_width_chars(38)
        row.pack_start(label, True, True, 0)
        row.pack_end(widget, False, False, 0)
        page.pack_start(row, False, False, 0)
        return widget

    def _combo(self, page, name, key, values):
        combo = accessible(Gtk.ComboBoxText(), name)
        for value, label in values:
            combo.append(value, label)
        combo.set_active_id(self.draft[key])
        self.fields[key] = (combo, "combo")
        return self._row(page, name, combo)

    def _switch(self, page, name, key):
        widget = accessible(Gtk.Switch(active=self.draft[key]), name)
        widget.set_valign(Gtk.Align.CENTER)
        self.fields[key] = (widget, "switch")
        return self._row(page, name, widget)

    def _entry(self, page, name, key):
        page.pack_start(text_label(name), False, False, 0)
        entry = accessible(Gtk.Entry(text=self.draft[key]), name)
        self.fields[key] = (entry, "entry")
        page.pack_start(entry, False, False, 0)
        return entry

    def _appearance(self):
        page = self._page("Appearance", "Make UbunTunes feel at home on your desktop.")
        self._combo(page, "Theme", "theme", [("system", "Follow system (dark fallback)"), ("dark", "Dark"), ("light", "Light")])
        self._combo(page, "Accent color", "accent", [(s, s.capitalize()) for s in ("green", "purple", "blue", "pink", "red", "orange")])
        page.pack_start(text_label("Custom colors", "subtitle"), False, False, 0)
        page.pack_start(text_label("Leave a color empty to follow the theme. Background and text colors also adjust the surrounding surfaces and secondary text.", "muted", True), False, False, 0)
        for name, key in (("Background", "background_color"), ("Surfaces and controls", "surface_color"),
                          ("Text", "text_color"), ("Secondary text", "muted_text_color"), ("Custom accent", "accent_color")):
            self._color(page, name, key)
        font = self._entry(page, "Font family", "font_family")
        font.set_placeholder_text("System font")
        page.pack_start(button(text="Choose font family…", action=lambda: self.choose_font(font)), False, False, 0)
        size = accessible(Gtk.SpinButton.new_with_range(6, 32, .5), "Font size in points")
        size.set_digits(1)
        size.set_value(self.draft["font_size"])
        self.fields["font_size"] = (size, "scale")
        self._row(page, "Font size (points)", size)
        page.pack_start(button(text="Reset custom colors and font", action=self.reset_appearance), False, False, 0)
        page.pack_start(button(text="Reset song column layout", action=self.reset_columns), False, False, 0)
        self.layout_notice = text_label("Song column widths and order save automatically when you resize or drag their headers.", "muted", True)
        page.pack_start(self.layout_notice, False, False, 0)
        self._combo(page, "Floating controls", "controls_position", [("bottom", "Bottom"), ("top", "Top")])
        self._switch(page, "Keep extra controls in the More popup", "hide_extra_controls")
        page.pack_start(text_label("Hover over More for extra actions, or click to keep them open. Tooltips are disabled throughout the player.", "muted", True), False, False, 0)

    def _color(self, page, name, key):
        line = Gtk.Box(spacing=8)
        entry = accessible(Gtk.Entry(text=self.draft[key]), name+" color")
        entry.set_width_chars(9)
        entry.set_max_length(7)
        entry.set_placeholder_text("Theme")
        self.fields[key] = (entry, "entry")
        line.pack_start(entry, False, False, 0)
        line.pack_start(button(text="Choose…", action=lambda: self.choose_color(entry, name)), False, False, 0)
        line.pack_start(button(text="Reset", action=lambda: entry.set_text("")), False, False, 0)
        self._row(page, name, line)

    def choose_color(self, entry, name):
        if entry in self.pickers:
            center_dialog(self.pickers[entry], self)
            self.pickers[entry].present()
            return self.pickers[entry]
        picker = Gtk.ColorChooserDialog(title=name+" color", transient_for=self, modal=True, use_header_bar=True)
        picker.set_use_alpha(False)
        color = Gdk.RGBA()
        color.parse(entry.get_text() or "#111418")
        picker.set_rgba(color)
        def response(widget, answer):
            if answer == Gtk.ResponseType.OK:
                value = widget.get_rgba()
                entry.set_text("#"+"".join(f"{round(channel*255):02x}" for channel in (value.red, value.green, value.blue)))
            widget.destroy()
        self.pickers[entry] = picker
        picker.connect("destroy", lambda *_: self.pickers.pop(entry, None))
        picker.connect("response", response)
        no_tooltips(picker)
        center_dialog(picker, self)
        picker.show_all()
        return picker

    def choose_font(self, entry):
        if "font" in self.pickers:
            center_dialog(self.pickers["font"], self)
            self.pickers["font"].present()
            return self.pickers["font"]
        picker = Gtk.FontChooserDialog(title="Choose font family", transient_for=self, modal=True, use_header_bar=True)
        if hasattr(picker, "set_level"):
            picker.set_level(Gtk.FontChooserLevel.FAMILY)
        picker.set_font((entry.get_text() or "Sans")+" 11")
        def response(widget, answer):
            if answer == Gtk.ResponseType.OK:
                description = widget.get_font_desc()
                if description:
                    entry.set_text(description.get_family())
            widget.destroy()
        self.pickers["font"] = picker
        picker.connect("destroy", lambda *_: self.pickers.pop("font", None))
        picker.connect("response", response)
        no_tooltips(picker)
        center_dialog(picker, self)
        picker.show_all()
        return picker

    def reset_appearance(self):
        for key, value in APPEARANCE_DEFAULTS.items():
            widget, kind = self.fields[key]
            (widget.set_value if kind == "scale" else widget.set_text)(value)

    def reset_columns(self):
        self.reset_columns_pending = True
        self.draft["column_layout"] = deepcopy(DEFAULT_LAYOUT)
        self.layout_notice.set_text("The default column layout will be restored when you click Apply.")

    def _library(self):
        page = self._page("Library", "Add folders, then request a scan. Your music files stay where they are.")
        page.pack_start(text_label("Music folders · one per line", "subtitle"), False, False, 0)
        self.folders = accessible(Gtk.TextView(wrap_mode=Gtk.WrapMode.NONE), "Music folders, one path per line")
        self.folders.get_buffer().set_text("\n".join(self.draft["watched_directories"]))
        area = scrolled(self.folders)
        area.set_min_content_height(150)
        page.pack_start(area, False, False, 0)
        page.pack_start(button(text="+ Add folder…", action=self.choose_folder), False, False, 0)
        self.folder_status = text_label("", "muted", True)
        self.folder_status.set_max_width_chars(65)
        page.pack_start(self.folder_status, False, False, 0)
        page.pack_start(button(text="Check folder access", action=self.check_folders), False, False, 0)
        self.folders.get_buffer().connect("changed", self._folders_changed)
        page.pack_start(text_label("After remounting a drive, its music must be reachable at the saved path to preserve existing library links. If your file manager sees a drive but the player cannot, restart the player after mounting it.", "muted", True), False, False, 0)
        page.pack_start(text_label("Scans run only when you click Scan library now. Apply saves your folder list. There are no startup scans, timers, or music-directory watchers.", "muted", True), False, False, 0)
        line = Gtk.Box(spacing=12)
        self.scan_button = button(text="Scan library now", action=self.start_scan)
        self.scan_button.get_style_context().add_class("primary")
        self.cancel_button = button(text="Cancel scan", action=self.cancel_scan)
        self.spinner = Gtk.Spinner()
        line.pack_start(self.scan_button, False, False, 0)
        line.pack_start(self.cancel_button, False, False, 0)
        line.pack_start(self.spinner, False, False, 0)
        page.pack_start(line, False, False, 0)
        self.scan_label = text_label("Ready to scan when you are.", "muted", True)
        page.pack_start(self.scan_label, False, False, 0)
        self._switch(page, "Write audio tags by default in the metadata editor", "metadata_write_files")
        page.pack_start(text_label("Right-click songs to edit metadata, or use Edit metadata in the file details. Library corrections survive rescans and work with disconnected drives. Optional file writing requires Mutagen (python3-mutagen).", "muted", True), False, False, 0)

    def choose_folder(self):
        return self.file_choosers.open("library", "Add music folders", Gtk.FileChooserAction.SELECT_FOLDER,
                                       "Add folders", self.add_folders, multiple=True)

    def _folders_changed(self, *_):
        self.folder_check_generation += 1
        self.folder_status.set_text("Folder list changed. Check folder access or scan to verify the paths.")

    def check_folders(self):
        if self.folder_check_future:
            self.folder_check_future.cancel()
        buffer = self.folders.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
        roots = list(dict.fromkeys(line.strip() for line in text.splitlines() if line.strip()))
        self.folder_check_generation += 1
        generation = self.folder_check_generation
        self.folder_status.set_text("Checking configured folder paths…")
        def work():
            import os
            reports = []
            for raw in roots:
                folder = Path(raw).expanduser().absolute()
                try:
                    status = "Available" if folder.is_dir() and os.access(folder, os.R_OK | os.X_OK) else "Unavailable or unreadable"
                except OSError:
                    status = "Unavailable or unreadable"
                reports.append(f"{status}: {folder}")
            return "\n".join(reports) or "No music folders configured."
        def done(message, error):
            if generation == self.folder_check_generation and self.player_window.settings_dialog is self:
                self.folder_status.set_text(str(error) if error else message)
        self.folder_check_future = self.app.jobs.submit(work, done)

    def add_folders(self, paths):
        buffer = self.folders.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
        folders = [line.strip() for line in text.splitlines() if line.strip()]
        known = {str(Path(p).expanduser().absolute()) for p in folders}
        for path in paths:
            normalized = str(Path(path).expanduser().absolute())
            if normalized not in known:
                folders.append(normalized)
                known.add(normalized)
        buffer.set_text("\n".join(folders))
        self.scan_label.set_text("Folders added to this draft. Click Scan library now to index them.")
        self.check_folders()

    def start_scan(self):
        if self.app.jobs.scanning:
            return
        if self.apply():
            self.app.scan()

    def cancel_scan(self):
        self.app.jobs.scan_cancel.set()
        self.scan_label.set_text("Cancelling… Files already indexed will be kept.")

    def scan_state(self, message=None):
        scanning = self.app.jobs.scanning
        self.scan_button.set_sensitive(not scanning)
        self.cancel_button.set_sensitive(scanning)
        if scanning:
            self.spinner.start()
        else:
            self.spinner.stop()
        if message:
            self.scan_label.set_text(message)
        elif scanning:
            self.scan_label.set_text("A library scan is running in the background.")
        if not scanning:
            self.check_folders()

    def _providers(self):
        page = self._page("Artwork & lyrics", "Local artwork and lyrics are preferred. Online services receive track metadata when enabled.")
        self._switch(page, "Show lyrics", "show_lyrics")
        self._switch(page, "Fetch missing covers from MusicBrainz / Cover Art Archive", "online_artwork")
        self._switch(page, "Fetch missing lyrics from LRCLIB", "online_lyrics")
        self._entry(page, "Contact email or URL (required for artwork, optional for lyrics)", "contact")
        self._entry(page, "MusicBrainz API URL", "musicbrainz_url")
        self._entry(page, "Cover Art Archive URL", "cover_art_url")
        self._entry(page, "Lyrics API URL", "lyrics_url")
        page.pack_start(button(text="Retry lyrics for current track", action=self.retry_lyrics), False, False, 0)
        page.pack_start(text_label("Online lookup is off by default. Artwork needs a contact address; lyrics identify UbunTunes without requiring personal contact details. Cached lyrics remain available offline. Missing lyrics stay hidden. Local lyrics can use matching .lrc or .txt files; timestamps are removed from the reading view.", "muted", True), False, False, 0)

    def retry_lyrics(self):
        if self.apply():
            self.app.request_online(refresh_lyrics=True)

    def _playback(self):
        page = self._page("Playback", "Playback choices are saved in the same human-readable JSON file.")
        self._switch(page, "Real shuffle", "shuffle")
        memory = accessible(Gtk.SpinButton.new_with_range(1, MAX_HISTORY_LIMIT, 1), "Real shuffle recent-song memory")
        memory.set_digits(0)
        memory.set_numeric(True)
        memory.set_value(self.draft["shuffle_history_limit"])
        self.fields["shuffle_history_limit"] = (memory, "integer")
        self._row(page, "Remember recent songs", memory)
        page.pack_start(text_label("Choose how many recent plays to remember across launches (1–10,000; default 100). Older songs get priority. Every distinct available song in the queue still plays before automatic repeats, even when the queue exceeds this memory size. Changing settings or editing the queue keeps session exclusions.", "muted", True), False, False, 0)
        self._combo(page, "Repeat", "repeat", [("off", "Off"), ("all", "Queue"), ("one", "Current track")])
        page.pack_start(text_label("Real shuffle stops after a complete round when Repeat is off. Either repeat mode starts another complete round; repeating a single track applies when real shuffle is off.", "muted", True), False, False, 0)
        page.pack_start(text_label("Previous follows the songs actually played, including skipped tracks. Next retraces those songs forward before shuffling to a fresh track. Clearing shuffle memory also clears this session's playback navigation history.", "muted", True), False, False, 0)
        self.shuffle_count = text_label("", "muted", True)
        page.pack_start(self.shuffle_count, False, False, 0)
        self.shuffle_log = accessible(Gtk.TextView(editable=False, cursor_visible=False,
            wrap_mode=Gtk.WrapMode.WORD_CHAR), "Recent real shuffle plays, newest first")
        area = scrolled(self.shuffle_log)
        area.set_min_content_height(170)
        self.shuffle_expander = Gtk.Expander()
        self.shuffle_expander.add(area)
        page.pack_start(self.shuffle_expander, False, False, 0)
        self._row(page, "Shuffle memory", button(text="Clear real shuffle log", action=self.clear_shuffle_log))
        page.pack_start(text_label("Clearing the log also resets session exclusions. The song currently playing stays excluded. Playlists, favorites, and usage counters are retained.", "muted", True), False, False, 0)
        self.update_shuffle_history()
        self.volume = accessible(Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, .01), "Playback volume")
        self.volume.set_value(self.draft["volume"])
        self.volume.set_size_request(220, -1)
        self.volume.set_draw_value(False)
        self.fields["volume"] = (self.volume, "scale")
        self._row(page, "Volume", self.volume)
        page.pack_start(text_label("Desktop media keys use MPRIS. Browsing keeps the playback queue intact; right-click tracks to add, remove, or reorder songs.", "muted", True), False, False, 0)

    def update_shuffle_history(self):
        limit = self.app.settings.data["shuffle_history_limit"]
        records = self.app.db.shuffle_history(limit)
        excluded = len(self.app.player.real_shuffle.played)
        self.shuffle_expander.set_label(f"Recent plays · last {limit:,}")
        self.shuffle_count.set_text(f"Recent plays: {len(records):,} / {limit:,} · Excluded this round: {excluded:,}")
        lines = [f"{n}. {row['title']} — {row['artist']}" for n, row in enumerate(reversed(records), 1)]
        self.shuffle_log.get_buffer().set_text("\n".join(lines) if lines else "No recent plays recorded.")

    def clear_shuffle_log(self):
        self.app.player.clear_shuffle_history()
        self.update_shuffle_history()
        self.player_window.status("Real shuffle log cleared; the current song stays excluded while playing.")

    def _remote(self):
        page = self._page("Remote", "Listen to your indexed music in a browser on your network. UbunTunes must stay open.")
        self._switch(page, "Enable remote web player", "remote_enabled")
        port = accessible(Gtk.SpinButton.new_with_range(1024, 65535, 1), "Remote server port")
        port.set_numeric(True)
        port.set_value(self.draft["remote_port"])
        self.fields["remote_port"] = (port, "integer")
        self._row(page, "Port", port)
        login = self._switch(page, "Require username and password", "remote_auth_enabled")
        username = self._entry(page, "Username", "remote_username")
        username.set_max_length(100)
        page.pack_start(text_label("Password"), False, False, 0)
        self.remote_password = accessible(Gtk.Entry(), "Remote password")
        self.remote_password.set_visibility(False)
        self.remote_password.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        self.remote_password.set_max_length(1024)
        self.remote_password.set_placeholder_text("Leave empty to keep the saved password" if self.draft["remote_password_hash"] else "Set a password")
        page.pack_start(self.remote_password, False, False, 0)
        def sensitivity(*_):
            username.set_sensitive(login.get_active())
            self.remote_password.set_sensitive(login.get_active())
        login.connect("notify::active", sensitivity)
        sensitivity()
        page.pack_start(text_label("Apply starts or stops the server and updates its port or login. Passwords are stored as salted hashes. Changing the login signs out existing sessions.", "muted", True), False, False, 0)
        page.pack_start(text_label("The web player uses your desktop colors and plays audio on the browsing device. FFmpeg can convert unsupported formats to compatible MP3 audio on demand.", "muted", True), False, False, 0)
        page.pack_start(text_label("The server uses HTTP and is intended for a trusted network. Without a login, anyone who can reach the selected port can listen.", "muted", True), False, False, 0)
        self.remote_status = text_label("", "muted", True)
        self.remote_status.set_max_width_chars(65)
        page.pack_start(self.remote_status, False, False, 0)
        self.remote_open = button(text="Open web player", action=self.open_remote)
        page.pack_start(self.remote_open, False, False, 0)
        page.pack_start(Gtk.Separator(), False, False, 4)
        page.pack_start(text_label("Audio compatibility and cache", "subtitle"), False, False, 0)
        self._combo(page, "Web audio", "remote_transcode_mode", [
            ("auto", "Automatic (original with MP3 fallback)"), ("mp3", "Compatible MP3 for every track"),
            ("original", "Original audio only")])
        for name, key, lower, upper in (("Maximum cache size (MiB)", "remote_transcode_cache_mb", 64, 102400),
                                        ("Remove after unused days (0 = keep)", "remote_transcode_cache_days", 0, 3650)):
            field = accessible(Gtk.SpinButton.new_with_range(lower, upper, 1), name)
            field.set_numeric(True)
            field.set_value(self.draft[key])
            self.fields[key] = (field, "integer")
            self._row(page, name, field)
        page.pack_start(text_label("Apply saves these choices. Oldest unused conversions are removed to meet the size limit; expiry counts days since last use. Active and very recent streams can temporarily exceed the limit. Original music files stay untouched.", "muted", True), False, False, 0)
        self.cache_status = text_label("", "muted", True)
        page.pack_start(self.cache_status, False, False, 0)
        self.clear_transcodes_button = button(text="Clear transcoded cache", action=self.clear_transcoded_cache)
        page.pack_start(self.clear_transcodes_button, False, False, 0)
        page.pack_start(Gtk.Separator(), False, False, 4)
        page.pack_start(text_label("Remote library sync · outbound relay", "subtitle"), False, False, 0)
        page.pack_start(text_label("Connect your remote UbunTunes server once, then right-click any song or selection → Sync to remote server. The server hosts its own UbunTunes web player with your colors, playlists and playback controls. No incoming desktop port is needed.", "muted", True), False, False, 0)
        self._switch(page, "Enable remote library sync", "relay_enabled")
        self._entry(page, "Remote server URL", "relay_url").set_placeholder_text("https://music.example.com")
        key = self._entry(page, "Desktop upload key (from the server configuration)", "relay_upload_key")
        key.set_visibility(False)
        key.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        self._switch(page, "Convert non-MP3 tracks to 192 kbps MP3 before upload", "relay_upload_mp3")
        page.pack_start(text_label("Space saver: FFmpeg on this desktop prepares a temporary MP3 for each non-MP3 audio upload. Existing MP3 files are sent unchanged. Temporary copies are deleted after upload, failure or cancellation; your originals stay untouched. Quotas and file limits count the uploaded copy. Existing remote copies are reused.", "muted", True), False, False, 0)
        page.pack_start(text_label("Automatic library sync", "subtitle"), False, False, 0)
        self._switch(page, "Sync the library automatically, including new tracks", "relay_sync_all")
        self._switch(page, "Automatically sync Liked tracks", "relay_sync_liked")
        self._switch(page, "Automatically sync Starred tracks", "relay_sync_starred")
        page.pack_start(text_label("With whole-library sync off, choose Liked, Starred, or both to sync just those favorites. New marks are picked up automatically. These options use the same schedule and upload limits; removing a mark leaves existing remote copies intact.", "muted", True), False, False, 0)
        self._switch(page, "Use a daily time window for library sync", "relay_schedule_enabled")
        self._entry(page, "Start time (local, 24-hour HH:MM)", "relay_schedule_start")
        self._entry(page, "End time (local, 24-hour HH:MM)", "relay_schedule_end")
        for name, setting, lower, upper in (("Parallel uploads", "relay_upload_workers", 1, 3),
            ("Combined upload rate (KiB/s; 0 = unlimited)", "relay_upload_kbps", 0, 1048576),
            ("Daily upload quota (MiB; 0 = unlimited)", "relay_daily_mb", 0, 1048576),
            ("Maximum single audio upload (MiB)", "relay_max_upload_mb", 1, 2048),
            ("Automatic batch interval (minutes; 0 = continuous)", "relay_sync_interval_minutes", 0, 1440),
            ("Catalog refresh interval (seconds)", "relay_metadata_seconds", 15, 3600)):
            spin = accessible(Gtk.SpinButton.new_with_range(lower, upper, 1), name)
            spin.set_numeric(True)
            spin.set_value(self.draft[setting])
            self.fields[setting] = (spin, "integer")
            self._row(page, name, spin)
        page.pack_start(text_label("A window can span midnight, for example 22:00–06:00; equal times allow all day. Spacing spreads library uploads over time. Right-click selections and web playback requests can upload at any time; all uploads share your daily quota, speed and file-size limits. Transfers already underway may finish after the window closes.", "muted", True), False, False, 0)
        page.pack_start(text_label("Seamless web playback", "subtitle"), False, False, 0)
        self._switch(page, "Prepare upcoming songs automatically", "remote_preload_enabled")
        ahead = accessible(Gtk.SpinButton.new_with_range(1, 5, 1), "Upcoming songs to prepare")
        ahead.set_value(self.draft["remote_preload_tracks"])
        self.fields["remote_preload_tracks"] = (ahead, "integer")
        self._row(page, "Upcoming songs to prepare", ahead)
        page.pack_start(text_label("The web player's Real Shuffle reserves its upcoming songs, requests uploads and compatible audio ahead of time, and buffers the next song while music plays. Quotas and upload limits still apply. Temporary MP3 upload copies are deleted; unused browser buffers and preparation leases are released. Browser and network conditions can still affect transitions.", "muted", True), False, False, 0)
        self.relay_status = text_label("", "muted", True)
        self.relay_status.set_max_width_chars(65)
        page.pack_start(self.relay_status, False, False, 0)
        page.pack_start(button(text="Sync catalog now", action=lambda: self.sync_relay(False)), False, False, 0)
        page.pack_start(button(text="Queue whole library sync", action=lambda: self.sync_relay(True)), False, False, 0)
        page.pack_start(button(text="Pause library sync", action=self.pause_relay_sync), False, False, 0)
        page.pack_start(button(text="Open remote web player", action=self.open_relay_web), False, False, 0)
        page.pack_start(text_label("Upload limits apply to full sync too. The daily budget resets at midnight UTC. The desktop must be open for uncached requests; uploaded or retained converted songs can play while it is offline. Browser login credentials are separate from the desktop upload key.", "muted", True), False, False, 0)
        page.pack_start(Gtk.Separator(), False, False, 4)
        page.pack_start(text_label("Separately hosted web players", "subtitle"), False, False, 0)
        self._entry(page, "Public URL for this desktop API (optional)", "remote_public_url")
        page.pack_start(text_label("Allowed web-player origins · one per line", "muted", True), False, False, 0)
        self.web_origins = accessible(Gtk.TextView(), "Allowed web-player origins")
        self.web_origins.get_buffer().set_text("\n".join(self.draft["remote_allowed_origins"]))
        area = scrolled(self.web_origins)
        area.set_min_content_height(90)
        page.pack_start(area, False, False, 0)
        page.pack_start(text_label("Set exact origins such as https://player.example.com when an independent web player connects to this desktop API. Configure relay origins in the relay's admin page instead. Uploads to an Internet relay require HTTPS.", "muted", True), False, False, 0)
        page.pack_start(button(text="Refresh server status", action=self.update_remote_status), False, False, 0)
        self.update_remote_status()
        self.update_relay_status()
        self.relay_status_timer = GLib.timeout_add_seconds(2, self.update_relay_status)

    def update_relay_status(self):
        relay = getattr(self.app, "relay", None)
        try:
            detail = relay.progress() if relay and hasattr(relay, "progress") else ""
        except (OSError, ValueError, sqlite3.Error):
            detail = "Sync progress is temporarily unavailable."
        self.relay_status.set_text((relay.status if relay else "Relay is off.")+("\n"+detail if detail else ""))
        return True

    def sync_relay(self, full):
        if self.apply() and self.app.relay:
            try:
                self.app.relay.sync(full)
            except (OSError, sqlite3.Error, ValueError) as error:
                self.error_label.set_text(str(error))
            self.update_relay_status()

    def pause_relay_sync(self):
        for key in ("relay_sync_all", "relay_sync_liked", "relay_sync_starred"):
            self.fields[key][0].set_active(False)
        if self.apply() and self.app.relay:
            try:
                self.app.relay.pause_library()
            except (OSError, sqlite3.Error, ValueError) as error:
                self.error_label.set_text(str(error))
            self.update_relay_status()

    def open_relay_web(self):
        if not self.apply():
            return
        api = self.app.settings.data["relay_url"]
        if api:
            self.player_window.open_uri(api.rstrip("/")+"/")

    def update_remote_status(self):
        remote = self.app.remote
        if remote and remote.error:
            message = remote.error
        elif remote and remote.running:
            auth = "Login required" if self.app.settings.data["remote_auth_enabled"] else "No login required"
            message = "Remote is running · "+auth+"\n\n"+"\n".join(remote.urls)
        else:
            message = "Remote is off. Enable it and click Apply to start listening in a browser."
        self.remote_status.set_text(message)
        self.remote_open.set_sensitive(bool(remote and remote.running))
        self.refresh_transcoded_cache()

    def refresh_transcoded_cache(self):
        self.cache_generation += 1
        generation = self.cache_generation
        if self.cache_future:
            self.cache_future.cancel()
        if not self.app.remote:
            return
        def done(stats, error):
            if generation != self.cache_generation or self.player_window.settings_dialog is not self:
                return
            if error:
                self.cache_status.set_text("Could not read the transcoded cache. Check its folder permissions.")
                return
            ffmpeg = "FFmpeg found" if stats["available"] else "Install FFmpeg to enable compatible audio"
            limit = self.app.settings.data["remote_transcode_cache_mb"]
            self.cache_status.set_text(f"{ffmpeg}\n{stats['bytes']/1024**2:,.1f} MiB used · {limit:,} MiB saved limit · "
                f"{stats['files']:,} cached files · {stats['jobs']:,} conversions"+
                ("\n"+stats["error"] if stats["error"] else ""))
        self.cache_future = self.app.jobs.submit(self.app.remote.transcodes.statistics, done)

    def clear_transcoded_cache(self):
        self.clear_transcodes_button.set_sensitive(False)
        def done(count, error):
            if self.player_window.settings_dialog is not self:
                return
            self.clear_transcodes_button.set_sensitive(True)
            self.error_label.set_text("Could not clear the transcoded cache. Check folder permissions." if error else
                f"Cleared {count:,} cached files. Active copies are removed when their current transfers finish.")
            self.refresh_transcoded_cache()
        self.app.jobs.submit(self.app.remote.transcodes.clear, done)

    def open_remote(self):
        if self.app.remote and self.app.remote.running:
            self.player_window.open_uri(self.app.remote.urls[0])

    def _shortcuts(self):
        page = self._page("Shortcuts", "Select a binding and press your combination. Backspace clears it; Escape cancels recording.")
        page.pack_start(button(text="Restore default shortcuts", action=self.reset_shortcuts), False, False, 0)
        section = ""
        for action in shortcuts.ACTIONS:
            if action.section != section:
                section = action.section
                page.pack_start(text_label(section.upper(), "eyebrow"), False, False, 8)
            key = button(text=shortcuts.label(self.draft["shortcuts"][action.id]),
                         action=lambda a=action: self.begin_capture(a), name=f"Change shortcut for {action.label}")
            key.set_size_request(180, -1)
            self.key_buttons[action.id] = key
            self._row(page, action.label, key)

    def begin_capture(self, action):
        self.cancel_capture()
        self.capture = action.id
        self.key_buttons[action.id].set_label("Press keys…")
        self.key_buttons[action.id].grab_focus()

    def cancel_capture(self):
        if self.capture:
            self.key_buttons[self.capture].set_label(shortcuts.label(self.draft["shortcuts"][self.capture]))
            self.capture = None
        return False

    def _key(self, widget, event):
        if not self.capture:
            if event.keyval == Gdk.KEY_Escape:
                self.destroy()
                return True
            return False
        if event.keyval == Gdk.KEY_Escape:
            self.cancel_capture()
            return True
        parsed = shortcuts.from_event(event)
        if parsed is None:
            return True
        identity = self.capture
        self.draft["shortcuts"][identity] = "" if event.keyval == Gdk.KEY_BackSpace else shortcuts.encode(parsed)
        self.cancel_capture()
        return True

    def reset_shortcuts(self):
        self.cancel_capture()
        self.draft["shortcuts"].update(shortcuts.DEFAULTS)
        for identity, widget in self.key_buttons.items():
            widget.set_label(shortcuts.label(self.draft["shortcuts"][identity]))

    def _dashboard(self):
        page = self._page("Dashboard", "Your library, local usage counters, and data tools.")
        self._switch(page, "Record local usage statistics", "record_usage")
        self.stats = text_label("", wrap=True)
        page.pack_start(self.stats, False, False, 0)
        self.update_stats()
        self._row(page, "Local counters", button(text="Reset counters", action=self.reset_stats))
        page.pack_start(Gtk.Separator(), False, False, 4)
        page.pack_start(text_label("Preferences and database", "subtitle"), False, False, 0)
        paths = text_label(f"Settings\n{self.app.paths.settings}\n\nLibrary\n{self.app.paths.database}\n\nCache\n{self.app.paths.cache}", "muted", True)
        paths.set_max_width_chars(64)
        page.pack_start(paths, False, False, 0)
        page.pack_start(button(text="Edit settings JSON…", action=self.edit_json), False, False, 0)
        page.pack_start(button(text="Back up SQLite database…", action=lambda: self.export(False)), False, False, 0)
        page.pack_start(button(text="Export MySQL / MariaDB snapshot…", action=lambda: self.export(True)), False, False, 0)
        page.pack_start(text_label("SQLite remains the live database. SQL export includes all tables and can be imported into an empty MySQL/MariaDB database.", "muted", True), False, False, 0)

    def update_stats(self):
        stats = self.app.db.statistics()
        self.stats.set_text(f"{stats['tracks']:,} tracks · {stats['playlists']:,} playlists · {stats['unavailable']:,} unavailable\n"
            f"{stats.get('launches', 0):,} launches · {stats.get('plays', 0):,} plays · {stats.get('listened_seconds', 0)//60:,} minutes listened\n"
            f"{stats.get('remote_visits', 0):,} remote visits · {stats.get('remote_streams', 0):,} remote streams")

    def reset_stats(self):
        self.app.db.reset_usage()
        self.app.player.listened = 0
        self.update_stats()
        self.error_label.set_text("Local counters reset.")

    def edit_json(self):
        if not self.app.paths.settings.exists():
            if not self.apply():
                return
        self.player_window.open_uri(self.app.paths.settings.as_uri())

    def export(self, mysql):
        def selected(paths):
            destination = paths[0]
            # Separate connection on a worker; UI and playback remain responsive.
            def work():
                with Database(self.app.paths.database) as db:
                    (db.export_mysql if mysql else db.backup)(destination)
                return destination
            def done(path, error):
                if self.player_window.alive:
                    if error:
                        self.player_window.error(error)
                    else:
                        self.player_window.status(f"Saved {path}")
            self.app.jobs.submit(work, done)
        return self.file_choosers.open("sql" if mysql else "backup", "Export SQL snapshot" if mysql else "Back up library",
            Gtk.FileChooserAction.SAVE, "Export" if mysql else "Back up", selected,
            name="ubuntunes.sql" if mysql else "ubuntunes-backup.sqlite3")

    def collect(self):
        data = deepcopy(self.draft)
        for key in ("window_width", "window_height", "sidebar_width", "details_width", "volume"):
            data[key] = self.app.settings.data[key]
        if not self.reset_columns_pending:
            data["column_layout"] = deepcopy(self.app.settings.data["column_layout"])
        for key, (widget, kind) in self.fields.items():
            if kind == "combo":
                data[key] = widget.get_active_id()
            elif kind == "switch":
                data[key] = widget.get_active()
            elif kind == "scale":
                data[key] = widget.get_value()
            elif kind == "integer":
                data[key] = widget.get_value_as_int()
            else:
                data[key] = widget.get_text().strip()
        buffer = self.folders.get_buffer()
        paths = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
        data["watched_directories"] = list(dict.fromkeys(line.strip() for line in paths.splitlines() if line.strip()))
        password = getattr(self, "remote_password", None)
        if password is not None and password.get_text():
            data["remote_password_hash"] = hash_password(password.get_text())
        origins = getattr(self, "web_origins", None)
        if origins is not None:
            buffer = origins.get_buffer()
            data["remote_allowed_origins"] = [line.strip() for line in buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True).splitlines() if line.strip()]
        return normalize(data)

    def apply(self):
        self.cancel_capture()
        try:
            if self.fingerprint != self.app.settings.fingerprint:
                raise ValueError("Settings changed while this window was open. Use Reload settings before applying this draft.")
            self.app.settings.save(self.collect())
            self.draft = deepcopy(self.app.settings.data)
            self.reset_columns_pending = False
            self.layout_notice.set_text("Song column widths and order save automatically when you resize or drag their headers.")
            self.fingerprint = self.app.settings.fingerprint
            self.app.apply_settings()
            self.remote_password.set_text("")
            self.remote_password.set_placeholder_text("Leave empty to keep the saved password" if self.draft["remote_password_hash"] else "Set a password")
            self.error_label.set_text(self.app.remote.error if self.app.remote else "")
            self.player_window.status(self.app.remote.error if self.app.remote and self.app.remote.error else "Settings saved")
            return True
        except (ValueError, OSError) as error:
            self.error_label.set_text(str(error))
            return False

    def reload(self):
        try:
            self.app.settings.reload()
            self.app.apply_settings()
            page = self.notebook.get_current_page()
            self.destroy()
            self.player_window.open_settings(list(self.pages)[page])
        except (ValueError, OSError) as error:
            self.error_label.set_text(str(error))

    def select_page(self, name):
        self.notebook.set_current_page(self.pages.get(name, 0))

    def _destroy(self, *_):
        self.capture = None
        self.folder_check_generation += 1
        self.cache_generation += 1
        if self.relay_status_timer:
            GLib.source_remove(self.relay_status_timer)
            self.relay_status_timer = 0
        if self.cache_future:
            self.cache_future.cancel()
        if self.folder_check_future:
            self.folder_check_future.cancel()
        self.file_choosers.close()
        for picker in list(self.pickers.values()):
            picker.destroy()
        if self.player_window.settings_dialog is self:
            self.player_window.settings_dialog = None
