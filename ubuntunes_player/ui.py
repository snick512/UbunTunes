"""Native three-column GTK interface. Widgets only run on the main thread."""
from dataclasses import replace
import json
import logging
from pathlib import Path
import sqlite3

from . import APP_ID, APP_NAME
from .database import Database, Query
from .browser import PageCursor, read_page
from .navigation import History, Location
from .dialogs import center_dialog
from .columns import ColumnLayout, DEFAULT_LAYOUT
from .appearance import palette
from .lyrics import display_lyrics
from .gtk import (Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango, accessible, button, clear,
                  format_time, margin, no_tooltips, scrolled, text_label)
from . import shortcuts

PAGE_SIZE = 300
LOG = logging.getLogger(__name__)


class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=APP_NAME)
        self.app = app
        self.alive = True
        self.generation = 0
        self.query = Query("home")
        self.mode = "artists"
        self.history = History()
        self.pages = PageCursor()
        self.browser_kind = "artists"
        self.render_source = 0
        self.scroll_check_source = 0
        self.browser_future = None
        self.search_timer = 0
        self.more_show_timer = self.more_hide_timer = 0
        self.more_hovered = set()
        self.settings_dialog = None
        self.help_dialog = None
        self.metadata_dialog = None
        self.selected_playlist = 0
        self.updating = False
        self.switching_search = False
        self.set_default_size(app.settings.data["window_width"], app.settings.data["window_height"])
        self.set_size_request(920, 580)
        self.set_icon_name(APP_ID)
        self.connect("delete-event", self._close)
        self.connect("key-press-event", self._key)
        self._header()
        self.root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(self.root)
        self.columns = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.root.pack_start(self.columns, True, True, 0)
        self.sidebar = self._sidebar()
        self.columns.pack1(self.sidebar, False, False)
        self.right_split = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.columns.pack2(self.right_split, True, False)
        self.center = self._center()
        self.right_split.pack1(self.center, True, False)
        self.details = self._details()
        self.right_split.pack2(self.details, False, False)
        self.columns.set_position(app.settings.data["sidebar_width"])
        self.right_split.set_position(max(380, app.settings.data["window_width"]-app.settings.data["sidebar_width"]-app.settings.data["details_width"]))
        self._transport()
        self.status_label = text_label("", "status")
        self.status_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.status_label.set_margin_start(24)
        self.status_label.set_margin_end(24)
        self.status_label.set_margin_bottom(4)
        self.status_label.set_no_show_all(True)
        self.root.pack_end(self.status_label, False, False, 0)
        self.drag_dest_set(Gtk.DestDefaults.ALL, [Gtk.TargetEntry.new("text/uri-list", 0, 0)], Gdk.DragAction.COPY)
        self.connect("drag-data-received", self._drop)
        no_tooltips(self)
        self.show_all()
        self.apply_settings()
        self.nav.select_row(self.nav_rows["home"])
        self.refresh()
        self.now_playing()

    def _header(self):
        bar = Gtk.HeaderBar(show_close_button=True)
        bar.get_style_context().add_class("main-header")
        self.set_titlebar(bar)
        navigation = accessible(Gtk.Box(spacing=2), "Browsing history")
        navigation.get_style_context().add_class("history-controls")
        self.history_back = button("go-previous-symbolic", action=lambda: self.history_step(-1), name="Go back")
        self.history_forward = button("go-next-symbolic", action=lambda: self.history_step(1), name="Go forward")
        for control in (self.history_back, self.history_forward):
            control.get_style_context().add_class("icon-button")
            control.set_sensitive(False)
            navigation.pack_start(control, False, False, 0)
        bar.pack_start(navigation)
        brand = Gtk.Label(label=APP_NAME, xalign=0)
        brand.get_style_context().add_class("wordmark")
        bar.pack_start(brand)
        self.search = accessible(Gtk.SearchEntry(), "Search your music")
        self.search.set_placeholder_text("Search artists, albums, songs…")
        self.search.set_width_chars(34)
        self.search.set_max_width_chars(48)
        self.search.set_hexpand(True)
        self.search.connect("search-changed", self._search_changed)
        bar.set_custom_title(self.search)
        settings = button("emblem-system-symbolic", action=lambda: self.open_settings(), name="Settings")
        settings.get_style_context().add_class("icon-button")
        bar.pack_end(settings)
        self.help_button = accessible(Gtk.MenuButton(label="Help"), "Help menu")
        self.help_button.get_style_context().add_class("quiet")
        self.help_menu = Gtk.Menu()
        self.menu_item(self.help_menu, "Keyboard shortcuts", lambda: self.show_help(0))
        self.menu_item(self.help_menu, "Using UbunTunes", lambda: self.show_help(1))
        self.menu_item(self.help_menu, "Configure shortcuts…", lambda: self.open_settings("Shortcuts"))
        self.menu_item(self.help_menu, "About UbunTunes", self.about)
        self.help_menu.show_all()
        self.help_button.set_popup(self.help_menu)
        no_tooltips(self.help_menu)
        bar.pack_end(self.help_button)

    def _sidebar(self):
        box = margin(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10), 14)
        box.get_style_context().add_class("sidebar")
        box.set_size_request(164, -1)
        box.pack_start(text_label("COLLECTION", "eyebrow"), False, False, 12)
        self.nav = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.nav.get_style_context().add_class("navigation")
        self.nav_rows = {}
        for view, name, icon in (("home", "Home", "go-home-symbolic"),
                ("library", "Library", "folder-music-symbolic"), ("liked", "Liked", "emblem-favorite-symbolic"),
                ("starred", "Starred", "starred-symbolic"), ("queue", "Up next", "view-list-symbolic")):
            row = Gtk.ListBoxRow()
            row.view = view
            line = Gtk.Box(spacing=12)
            line.pack_start(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU), False, False, 0)
            line.pack_start(Gtk.Label(label=name, xalign=0), True, True, 0)
            row.add(line)
            self.nav.add(row)
            self.nav_rows[view] = row
        self.nav.connect("row-activated", lambda _, row: self.navigate(row.view))
        box.pack_start(self.nav, False, False, 0)
        line = Gtk.Box(spacing=8)
        line.pack_start(text_label("PLAYLISTS", "eyebrow"), True, True, 0)
        add = button("list-add-symbolic", action=self.playlist_dialog, name="New playlist")
        add.get_style_context().add_class("icon-button")
        line.pack_end(add, False, False, 0)
        box.pack_start(line, False, False, 12)
        self.playlists = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.playlists.get_style_context().add_class("navigation")
        self.playlists.connect("row-activated", lambda _, row: self.navigate("playlist", playlist=row.playlist_id))
        box.pack_start(scrolled(self.playlists), True, True, 0)
        manage = button("folder-music-symbolic", text="Manage library", action=lambda: self.open_settings("Library"))
        manage.get_style_context().add_class("quiet")
        box.pack_end(manage, False, False, 8)
        self.refresh_playlists()
        return box

    def refresh_playlists(self):
        clear(self.playlists)
        for playlist in self.app.db.playlists():
            row = Gtk.ListBoxRow()
            row.playlist_id = playlist["id"]
            label = Gtk.Label(label=playlist["name"], xalign=0)
            label.set_ellipsize(Pango.EllipsizeMode.END)
            row.add(label)
            row.connect("button-press-event", self._playlist_context, playlist)
            self.playlists.add(row)
            if playlist["id"] == self.selected_playlist:
                self.playlists.select_row(row)
        self.playlists.show_all()

    def _center(self):
        box = margin(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20), 26)
        box.get_style_context().add_class("collection-pane")
        top = Gtk.Box(spacing=12)
        headings = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.heading = text_label("Your music", "title")
        self.heading.set_ellipsize(Pango.EllipsizeMode.END)
        self.heading.set_max_width_chars(30)
        self.summary = text_label("", "muted")
        self.summary.set_ellipsize(Pango.EllipsizeMode.END)
        headings.pack_start(self.heading, False, False, 0)
        headings.pack_start(self.summary, False, False, 0)
        top.pack_start(headings, True, True, 0)
        self.browser_activity = Gtk.Spinner()
        self.browser_activity.set_no_show_all(True)
        self.browser_activity.set_valign(Gtk.Align.CENTER)
        top.pack_end(self.browser_activity, False, False, 4)
        play = button("media-playback-start-symbolic", text="Play", action=self.play_view, name="Play this collection")
        self.collection_play = play
        play.set_valign(Gtk.Align.CENTER)
        play.get_style_context().add_class("primary")
        top.pack_end(play, False, False, 0)
        box.pack_start(top, False, False, 0)
        self.segments = Gtk.Box(spacing=12)
        self.segment_buttons = {}
        group = None
        for key, title in (("artists", "Artists"), ("albums", "Albums"), ("songs", "Songs")):
            segment = Gtk.RadioButton.new_with_label_from_widget(group, title)
            group = segment
            segment.set_mode(False)
            segment.get_style_context().add_class("segment")
            segment.connect("toggled", self._segment, key)
            self.segment_buttons[key] = segment
            self.segments.pack_start(segment, False, False, 0)
        box.pack_start(self.segments, False, False, 0)
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        box.pack_start(self.stack, True, True, 0)
        self.model = Gtk.ListStore(str, str, str, str, str, str, int, str, bool)
        self.tree = accessible(Gtk.TreeView(model=self.model), "Songs; click an artist or album to open it, or right-click for actions")
        self.tree.set_enable_search(False)
        self.tree.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        self.collection_columns = {}
        self.song_columns = {}
        self.collection_cursor = None
        for key, title, index in (("marks", "", 5), ("title", "Song", 1), ("artist", "Artist", 2),
                                  ("album", "Album", 3), ("duration", "Time", 4)):
            cell = Gtk.CellRendererText()
            cell.set_property("ellipsize", Pango.EllipsizeMode.END)
            cell.set_property("ypad", 10)
            cell.set_property("xpad", 8)
            cell.set_property("underline", Pango.Underline.NONE)
            if index == 1:
                cell.set_property("weight", Pango.Weight.MEDIUM)
            column = Gtk.TreeViewColumn(title, cell, text=index, foreground=7)
            if index in (2, 3):
                self.collection_columns[column] = "artist" if index == 2 else "album"
            column.add_attribute(cell, "foreground-set", 8)
            column.set_expand(False)
            column.set_resizable(True)
            column.set_reorderable(True)
            column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
            column.set_min_width(42 if key in ("marks", "duration") else 80)
            column.set_fixed_width(DEFAULT_LAYOUT["widths"][key])
            self.song_columns[key] = column
            self.tree.append_column(column)
        spacer = Gtk.TreeViewColumn()
        spacer.set_expand(True)
        self.tree.append_column(spacer)
        self.column_layout = ColumnLayout(self.tree, self.song_columns, spacer, self._columns_changed)
        self.column_layout.apply(self.app.settings.data["column_layout"])
        self.tree.connect("row-activated", self._activate_track)
        self.tree.connect("button-press-event", self._track_press)
        self.tree.connect("key-press-event", self._tree_key)
        self.tree.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.tree.connect("motion-notify-event", self._tree_pointer)
        self.tree.connect("leave-notify-event", lambda tree, _: self._tree_pointer(tree))
        self.song_scroll = scrolled(self.tree)
        self.song_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.stack.add_named(self.song_scroll, "songs")
        self.cards = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                 column_spacing=16, row_spacing=20)
        self.cards.set_min_children_per_line(1)
        self.cards.set_max_children_per_line(4)
        self.cards.set_valign(Gtk.Align.START)
        self.card_scroll = scrolled(self.cards)
        self.stack.add_named(self.card_scroll, "cards")
        for scroll in (self.song_scroll, self.card_scroll):
            adjustment = scroll.get_vadjustment()
            adjustment.connect("value-changed", lambda *_: self._schedule_scroll_check())
            adjustment.connect("changed", lambda *_: self._schedule_scroll_check())
            scroll.connect("map", lambda *_: self._schedule_scroll_check())
        empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, valign=Gtk.Align.CENTER,
                        halign=Gtk.Align.CENTER)
        empty.pack_start(Gtk.Image.new_from_icon_name("folder-music-symbolic", Gtk.IconSize.DIALOG), False, False, 0)
        self.empty_label = text_label("Add your music folders", "subtitle", True)
        self.empty_label.set_justify(Gtk.Justification.CENTER)
        empty.pack_start(self.empty_label, False, False, 0)
        empty.pack_start(button(text="Open Library settings", action=lambda: self.open_settings("Library")), False, False, 0)
        self.stack.add_named(empty, "empty")
        return box

    def _details(self):
        body = margin(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12), 20)
        body.set_size_request(224, -1)
        self.art = Gtk.Image()
        self.art.set_size_request(224, 224)
        self.art.get_style_context().add_class("cover")
        self.art.set_margin_bottom(10)
        accessible(self.art, "Playing album artwork")
        body.pack_start(self.art, False, False, 0)
        self.track_title = text_label("Nothing playing", "track-title", True)
        self.track_artist = text_label("Select a song from your library", "muted", True)
        self.track_album = text_label("", "muted", True)
        for label, kind in ((self.track_artist, "artist"), (self.track_album, "album")):
            self._connect_music_link(label, kind)
        for label in (self.track_title, self.track_artist, self.track_album):
            label.set_max_width_chars(26)
            body.pack_start(label, False, False, 0)
        line = Gtk.Box(spacing=8)
        self.track_actions = line
        self.like_button = button(text="♡ Like", action=lambda: self.flag_current("liked"))
        self.star_button = button(text="☆ Star", action=lambda: self.flag_current("starred"))
        for action in (self.like_button, self.star_button):
            action.get_style_context().add_class("quiet")
            line.pack_start(action, True, True, 0)
        body.pack_start(line, False, False, 6)
        self.file_details = Gtk.Expander(label="File details", expanded=True)
        file_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.metadata = text_label("", "metadata", True)
        self.metadata.set_max_width_chars(28)
        file_box.pack_start(self.metadata, False, False, 4)
        tags = button(text="View all tags", action=self.all_tags)
        tags.get_style_context().add_class("quiet")
        file_box.pack_start(tags, False, False, 0)
        file_box.pack_start(button(text="Edit metadata…", action=lambda: self.edit_metadata(
            [self.app.player.current.id]) if self.app.player.current else None), False, False, 0)
        self.file_details.add(file_box)
        body.pack_start(self.file_details, False, False, 0)
        self.lyrics_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.lyrics_box.set_no_show_all(True)
        self.lyrics_box.set_margin_top(12)
        self.lyrics_box.pack_start(text_label("LYRICS", "eyebrow"), False, False, 0)
        self.lyrics = text_label("", wrap=True)
        self.lyrics.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.lyrics.set_max_width_chars(28)
        self.lyrics_box.pack_start(self.lyrics, False, False, 0)
        for child in self.lyrics_box.get_children():
            child.show_all()
        body.pack_start(self.lyrics_box, False, False, 0)
        pane = scrolled(body)
        pane.get_style_context().add_class("details")
        return pane

    @staticmethod
    def image(widget, path, size):
        try:
            if not path:
                raise ValueError("No artwork")
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), size, size, True)
            widget.set_from_pixbuf(pixbuf)
        except (GLib.Error, ValueError):
            widget.set_from_icon_name("audio-x-generic-symbolic", Gtk.IconSize.DIALOG)
            widget.set_pixel_size(min(size, 80))

    def _transport(self):
        self.transport_wrap = margin(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), 16)
        shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        shell.get_style_context().add_class("transport")
        self.transport_wrap.pack_start(shell, False, False, 0)
        self.transport = Gtk.Box(spacing=10)
        shell.pack_start(self.transport, False, False, 0)
        self.transport_art = Gtk.Image()
        self.transport_art.set_size_request(42, 42)
        self.transport_art.get_style_context().add_class("cover")
        accessible(self.transport_art, "Playing album thumbnail")
        self.transport.pack_start(self.transport_art, False, False, 0)
        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        labels.set_size_request(128, -1)
        self.transport_title = text_label("Your music, ready.", "transport-title")
        self._connect_music_link(self.transport_title, "album")
        self.transport_title.set_ellipsize(Pango.EllipsizeMode.END)
        self.transport_title.set_max_width_chars(22)
        self.transport_artist = text_label("UbunTunes", "muted")
        self._connect_music_link(self.transport_artist, "artist")
        self.transport_artist.set_ellipsize(Pango.EllipsizeMode.END)
        self.transport_artist.set_max_width_chars(22)
        labels.pack_start(self.transport_title, False, False, 0)
        labels.pack_start(self.transport_artist, False, False, 0)
        self.transport.pack_start(labels, False, False, 0)
        controls = Gtk.Box(spacing=10)
        controls.pack_start(button("media-skip-backward-symbolic", action=self.app.player.previous,
                                   name="Previous track"), False, False, 0)
        self.play_button = button("media-playback-start-symbolic", action=lambda: self.action("play_pause"), name="Play / pause")
        self.play_button.get_style_context().add_class("primary")
        controls.pack_start(self.play_button, False, False, 0)
        controls.pack_start(button("media-skip-forward-symbolic", action=self.app.player.next,
                                   name="Next track"), False, False, 0)
        self.transport.set_center_widget(controls)
        self.more = accessible(Gtk.MenuButton(), "More playback controls")
        self.more.add(Gtk.Image.new_from_icon_name("view-more-symbolic", Gtk.IconSize.BUTTON))
        self.transport.pack_end(self.more, False, False, 0)
        sound = Gtk.Box(spacing=4)
        sound.pack_start(button("audio-volume-high-symbolic", action=self.app.player.mute, name="Mute / restore volume"), False, False, 0)
        self.volume = accessible(Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 0.01), "Volume")
        self.volume.set_draw_value(False)
        self.volume.set_size_request(86, -1)
        self.volume.connect("value-changed", lambda w: self.app.player.volume(w.get_value()) if not self.updating else None)
        sound.pack_start(self.volume, False, False, 0)
        self.transport.pack_end(sound, False, False, 0)
        position = Gtk.Box(spacing=10)
        self.elapsed = text_label("0:00", "time")
        self.elapsed.set_width_chars(5)
        position.pack_start(self.elapsed, False, False, 0)
        self.seek = accessible(Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 1), "Playback position")
        self.seek.get_style_context().add_class("seek-slider")
        self.seek.set_draw_value(False)
        self.seek.set_hexpand(True)
        self.seek.connect("change-value", self._seek)
        position.pack_start(self.seek, True, True, 0)
        self.length = text_label("0:00", "time")
        self.length.set_width_chars(5)
        self.length.set_xalign(1)
        position.pack_start(self.length, False, False, 0)
        shell.pack_start(position, False, False, 0)
        self.popover = Gtk.Popover.new(self.more)
        self.popover.set_modal(False)
        self.more.set_popover(self.popover)
        self.more.connect("toggled", lambda w: self.popover.set_modal(True) if w.get_active() else None)
        self.extras = margin(Gtk.Box(spacing=8), 10)
        self.shuffle_button = button(text="Shuffle", action=self.app.player.shuffle, name="Real shuffle")
        self.repeat_button = button(text="Repeat off", action=self.app.player.repeat)
        for widget in (self.shuffle_button, self.repeat_button,
                       button("media-playback-stop-symbolic", action=self.app.player.stop, name="Stop"),
                       button("view-list-symbolic", action=lambda: self.navigate("queue"), name="Up next")):
            self.extras.pack_start(widget, False, False, 0)
        self.popover.add(self.extras)
        self.more.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.popover.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.more.connect("enter-notify-event", self._more_enter)
        self.more.connect("leave-notify-event", self._more_leave)
        self.popover.connect("enter-notify-event", self._more_enter)
        self.popover.connect("leave-notify-event", self._more_leave)
        self.more.connect("button-press-event", self._more_press)
        self.popover.connect("closed", self._more_closed)
        self.root.pack_start(self.transport_wrap, False, False, 0)
        no_tooltips(self.popover)

    def _more_press(self, widget, event):
        if event.button == 1 and self.popover.get_visible() and not self.popover.get_modal():
            self.popover.set_modal(True)
            self.more.set_active(True)
            return True
        self.popover.set_modal(True)
        return False

    def _more_closed(self, *_):
        self.more_hovered.clear()
        self.popover.set_modal(False)
        self.more.set_active(False)

    def _more_enter(self, widget, event):
        self.more_hovered.add(widget)
        self._cancel_more_timers()
        if self.app.settings.data["hide_extra_controls"] and not self.popover.get_visible():
            def show():
                self.more_show_timer = 0
                if self.alive:
                    self.popover.set_modal(False)
                    self.popover.show_all()  # Opaque immediately; no popup fade.
                return False
            self.more_show_timer = GLib.timeout_add(90, show)
        return False

    def _more_leave(self, widget, event):
        if event.detail == Gdk.NotifyType.INFERIOR:
            return False
        self.more_hovered.discard(widget)
        self._cancel_more_timers()
        def hide():
            self.more_hide_timer = 0
            if self.alive and not self.popover.get_modal() and not self.more_hovered:
                self.popover.hide()
            return False
        self.more_hide_timer = GLib.timeout_add(240, hide)
        return False

    def _cancel_more_timers(self):
        for name in ("more_show_timer", "more_hide_timer"):
            value = getattr(self, name)
            if value:
                GLib.source_remove(value)
                setattr(self, name, 0)

    def apply_settings(self):
        self.column_layout.apply(self.app.settings.data["column_layout"])
        colors = palette(self.app.settings.data, getattr(self.app.theme, "system_light", False))
        for row in self.model:
            row[7] = colors["muted"]
        self._cancel_more_timers()
        self.more_hovered.clear()
        self.popover.hide()
        hide = self.app.settings.data["hide_extra_controls"]
        target = self.popover if hide else self.transport
        if self.extras.get_parent() != target:
            self.extras.get_parent().remove(self.extras)
            if hide:
                self.popover.add(self.extras)
            else:
                self.transport.pack_end(self.extras, False, False, 0)
        self.more.set_visible(hide)
        if not hide:
            self.extras.show_all()
        top = self.app.settings.data["controls_position"] == "top"
        self.root.reorder_child(self.transport_wrap, 0 if top else 1)
        self._update_lyrics(self.app.player.current)
        self.options_changed()
        self.update_help()

    def _columns_changed(self, layout):
        if self.alive and self.app.settings.data["column_layout"] != layout:
            self.app.settings.data["column_layout"] = layout
            self.app.schedule_settings_save()

    def options_changed(self):
        options = self.app.settings.data
        self.updating = True
        self.volume.set_value(options["volume"])
        self.updating = False
        repeat = "queue" if options["shuffle"] and options["repeat"] == "one" else options["repeat"]
        self.repeat_button.set_label("Repeat: " + repeat)
        style = self.shuffle_button.get_style_context()
        (style.add_class if options["shuffle"] else style.remove_class)("active")

    def position(self):
        player = self.app.player
        self.elapsed.set_text(format_time(player.position_ms))
        self.length.set_text(format_time(player.duration_ms))
        self.seek.set_range(0, max(1, player.duration_ms))
        self.seek.set_value(player.position_ms)

    def _seek(self, widget, scroll, value):
        self.app.player.seek(value)
        return True

    def now_playing(self):
        player = self.app.player
        track = player.current
        self.play_button.set_image(Gtk.Image.new_from_icon_name(
            "media-playback-pause-symbolic" if player.state == "Playing" else "media-playback-start-symbolic", Gtk.IconSize.BUTTON))
        if track:
            self.track_title.set_text(track.title)
            self._set_music_link(self.track_artist, "artist", track.artist)
            self._set_music_link(self.track_album, "album", track.album)
            self._set_music_link(self.transport_title, "album", track.title, destination=track.album)
            self._set_music_link(self.transport_artist, "artist", track.artist)
            self.like_button.set_label("♥ Liked" if track.liked else "♡ Like")
            self.star_button.set_label("★ Starred" if track.starred else "☆ Star")
            quality = [format_time(track.duration_ms), track.filetype]
            if track.codec:
                quality.append(track.codec)
            if track.bitrate:
                quality.append(f"{track.bitrate/1000:.0f} kb/s" + (" (estimated)" if not self._has_bitrate(track) else ""))
            if track.sample_rate:
                quality.append(f"{track.sample_rate/1000:g} kHz · {track.channels} channels")
            if track.genre or track.year:
                quality.append(" · ".join(str(x) for x in (track.genre, track.year or "") if x))
            quality.append(f"{track.size/1024/1024:.1f} MiB")
            self.metadata.set_text("\n".join(quality))
            self.image(self.art, track.art_path, 230)
            self.image(self.transport_art, track.art_path, 42)
        else:
            self.track_title.set_text("Nothing playing")
            self.track_artist.set_text("Choose a song from your library")
            self.track_album.set_text("")
            accessible(self.track_artist, "Artist")
            accessible(self.track_album, "Album")
            self.transport_title.set_text("Your music, ready.")
            accessible(self.transport_title, "Track title")
            self.transport_artist.set_text(APP_NAME)
            accessible(self.transport_artist, "Artist")
            self.metadata.set_text("")
            self.image(self.art, "", 230)
            self.image(self.transport_art, "", 42)
        self.like_button.set_sensitive(track is not None)
        self.star_button.set_sensitive(track is not None)
        self.track_actions.set_visible(track is not None)
        self.file_details.set_visible(track is not None)
        self._update_lyrics(track)
        for label in (self.track_artist, self.track_album, self.transport_artist, self.transport_title):
            label.set_sensitive(track is not None)
        self.position()

    def _update_lyrics(self, track):
        text = display_lyrics(track.lyrics) if track is not None and self.app.settings.data["show_lyrics"] else ""
        self.lyrics.set_text(text)
        self.lyrics_box.set_visible(bool(text))

    def _connect_music_link(self, label, kind):
        label.get_style_context().add_class("music-link")
        label.set_track_visited_links(False)
        label.connect("activate-link", self._now_playing_link, kind)

    @staticmethod
    def _set_music_link(label, kind, text, destination=None):
        label.set_markup(f'<a href="ubuntunes:{kind}"><span underline="none">{GLib.markup_escape_text(text)}</span></a>')
        accessible(label, f"Go to {kind}: {destination if destination is not None else text}")

    def _now_playing_link(self, label, uri, kind):
        track = self.app.player.current
        if track is not None and uri == f"ubuntunes:{kind}":
            self.open_track_collection(track, kind)
        # Internal navigation must never launch a URL in an external app.
        return True

    def open_track_collection(self, track, kind):
        if kind == "album":
            query = Query.for_album(track)
            self._open_collection("album", query.artist, query.album,
                                  album_key=query.album_key, edition=query.edition)
        else:
            self._open_collection(kind, track.artist)

    def _open_collection(self, kind, artist, album="", *, album_key="", edition=""):
        if kind not in ("artist", "album"):
            return
        self.navigate(kind, artist=artist, album=album if kind == "album" else "", search="",
                      album_key=album_key if kind == "album" else "", edition=edition if kind == "album" else "")

    @staticmethod
    def _has_bitrate(track):
        try:
            tags = json.loads(track.tags)
            return bool(tags.get("bitrate") or tags.get("nominal-bitrate"))
        except (ValueError, AttributeError):
            return False

    def status(self, message):
        self.status_label.set_text(str(message))
        self.status_label.set_visible(bool(message))

    def _segment(self, widget, mode):
        if widget.get_active():
            if hasattr(self, "stack") and not self.updating:
                self._remember_location()
            self.mode = mode
            if hasattr(self, "stack") and not self.updating:
                self.history.visit(Location(self.query, self.mode))
                self._history_buttons()
                self.refresh()

    def _remember_location(self):
        self.query = replace(self.query, search=self.search.get_text())
        self.history.update(Location(self.query, self.mode))

    def _history_buttons(self):
        self.history_back.set_sensitive(self.history.can_back)
        self.history_forward.set_sensitive(self.history.can_forward)

    def history_step(self, direction):
        self._remember_location()
        location = self.history.step(direction)
        if location is not None:
            query = location.query
            self.navigate(query.view, query.artist, query.album, query.playlist,
                          search=query.search, mode=location.mode, record=False,
                          album_key=query.album_key, edition=query.edition)

    def navigate(self, view, artist="", album="", playlist=0, *, search=None, mode=None, record=True,
                 album_key="", edition=""):
        if record:
            self._remember_location()
        if search is not None:
            self.switching_search = True
            self.search.set_text(search)
            self.switching_search = False
        if self.search_timer:
            GLib.source_remove(self.search_timer)
            self.search_timer = 0
        self.selected_playlist = playlist
        self.query = Query(view, self.search.get_text(), artist, album, playlist,
                           album_key if view == "album" else "", edition if view == "album" else "")
        self.updating = True
        if mode is not None:
            self.mode = mode
        elif view == "artist":
            self.mode = "albums"
        elif view in ("album", "liked", "starred", "queue", "playlist"):
            self.mode = "songs"
        self.segment_buttons[self.mode].set_active(True)
        self.updating = False
        if record:
            self.history.visit(Location(self.query, self.mode))
        self._history_buttons()
        self.nav.unselect_all()
        self.playlists.unselect_all()
        if view in self.nav_rows:
            self.nav.select_row(self.nav_rows[view])
        elif view == "playlist":
            for row in self.playlists.get_children():
                if row.playlist_id == playlist:
                    self.playlists.select_row(row)
                    break
        self.refresh()

    def _search_changed(self, *_):
        if self.switching_search:
            return
        if self.search_timer:
            GLib.source_remove(self.search_timer)
            self.search_timer = 0
        def run():
            self.search_timer = 0
            if self.alive:
                self.query = replace(self.query, search=self.search.get_text())
                self.refresh()
            return False
        self.search_timer = GLib.timeout_add(180, run)

    def _cancel_browser_sources(self):
        if self.browser_future:
            self.browser_future.cancel()
            self.browser_future = None
        for name in ("render_source", "scroll_check_source"):
            source = getattr(self, name)
            if source:
                GLib.source_remove(source)
                setattr(self, name, 0)

    def refresh(self):
        if not self.alive:
            return
        self.generation += 1
        self.pages.reset()
        self._cancel_browser_sources()
        query = self.query
        self.collection_play.set_label("Play")
        self.collection_play.set_image(Gtk.Image.new_from_icon_name("media-playback-start-symbolic", Gtk.IconSize.BUTTON))
        accessible(self.collection_play, "Play this collection")
        songs = self.mode == "songs" or query.view in ("album", "liked", "starred", "queue", "playlist")
        self.browser_kind = "songs" if songs else self.mode
        self.segments.set_visible(query.view in ("home", "library", "artist"))
        title = {"home": "Your music", "library": "Your library", "liked": "Liked songs",
                 "starred": "Starred songs", "queue": "Up next", "artist": query.artist,
                 "album": query.album}.get(query.view, "Playlist")
        if query.view == "playlist":
            title = next((p["name"] for p in self.app.db.playlists() if p["id"] == query.playlist), "Playlist")
        self.heading.set_text(title)
        self.model.clear()
        clear(self.cards)
        for scroll in (self.song_scroll, self.card_scroll):
            scroll.get_vadjustment().set_value(0)
        self.stack.set_visible_child_name("songs" if songs else "cards")
        self.summary.set_text("Opening your collection…")
        self._fetch_browser_page()

    def _fetch_browser_page(self):
        if not self.alive:
            return
        request = self.pages.begin()
        if request is None:
            return
        query, mode = self.query, self.browser_kind
        songs = mode == "songs"
        limit = PAGE_SIZE if songs else 48
        self.browser_activity.show()
        self.browser_activity.start()

        def done(page, error):
            if not self.alive or not self.pages.current(request):
                return
            if error:
                self.pages.fail(request)
                self.browser_activity.stop()
                self.browser_activity.hide()
                self.summary.set_text("Collection unavailable")
                self.error(error)
                return
            if page.total is not None:
                detail = f"{page.total:,} songs"
                if query.view == "album":
                    detail += " · " + query.artist
                    if query.edition:
                        detail += " · " + query.edition
                self.summary.set_text(detail)
            if not page.items and request.offset == 0:
                self.empty_label.set_text("No matching music" if query.search else "Add music to your library")
                self.stack.set_visible_child_name("empty")
            cursor = 0

            def render():
                nonlocal cursor
                if not self.alive or not self.pages.current(request):
                    return False
                end = min(cursor+(100 if songs else 8), len(page.items))
                muted = palette(self.app.settings.data, getattr(self.app.theme, "system_light", False))["muted"]
                for index in range(cursor, end):
                    item = page.items[index]
                    if songs:
                        marks = ("♥ " if item.liked else "")+("★" if item.starred else "")
                        position = page.positions[index] if page.positions else request.offset+index
                        self.model.append((str(item.id), item.title, item.artist, item.album,
                            format_time(item.duration_ms), marks, position, muted, not bool(item.available)))
                    else:
                        self._card(item, mode == "artists")
                cursor = end
                if not songs:
                    self.cards.show_all()
                if cursor < len(page.items):
                    return True
                self.render_source = 0
                self.pages.finish(request, len(page.items), page.has_more)
                self.browser_activity.stop()
                self.browser_activity.hide()
                self._schedule_scroll_check()
                return False
            self.render_source = GLib.idle_add(render)
        self.browser_future = self.app.jobs.submit(lambda: read_page(self.app.paths.database, query, mode, limit,
            request.offset, include_total=request.offset == 0), done)

    def _schedule_scroll_check(self):
        if self.alive and not self.scroll_check_source:
            self.scroll_check_source = GLib.timeout_add(40, self._check_scroll_position)

    def _check_scroll_position(self):
        self.scroll_check_source = 0
        if not self.alive or self.pages.busy or not self.pages.has_more:
            return False
        name = self.stack.get_visible_child_name()
        scroll = {"songs": self.song_scroll, "cards": self.card_scroll}.get(name)
        if scroll is None or not scroll.get_mapped():
            return False
        adjustment = scroll.get_vadjustment()
        viewport = adjustment.get_page_size()
        remaining = adjustment.get_upper()-adjustment.get_value()-viewport
        if viewport > 1 and remaining <= max(180, viewport*0.65):
            self._fetch_browser_page()
        return False

    def _card(self, item, artist):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.set_size_request(164, -1)
        card.get_style_context().add_class("card")
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        art = Gtk.Image()
        art.set_size_request(164, 164)
        art.get_style_context().add_class("cover")
        self.image(art, item["art_path"], 164)
        content.pack_start(art, False, False, 0)
        label = Gtk.Label(label=item["artist"] if artist else item["album"], xalign=0)
        label.get_style_context().add_class("card-title")
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_max_width_chars(18)
        content.pack_start(label, False, False, 0)
        widget = Gtk.Button()
        widget.add(content)
        widget.get_style_context().add_class("collection-button")
        accessible(widget, (item["artist"] if artist else item["album"]+" · "+item["edition"])+"; open collection")
        query = Query("artist" if artist else "album", artist=item["artist"], album="" if artist else item["album"],
                      album_key="" if artist else item["album_key"], edition="" if artist else item["edition"])
        widget.connect("clicked", lambda *_: self._open_collection(query.view, query.artist, query.album,
                                                                 album_key=query.album_key, edition=query.edition))
        widget.connect("button-press-event", self._collection_context, query, item)
        card.pack_start(widget, False, False, 0)
        sub = Gtk.Label(label=f"{item['count']:,} songs" if artist else "", xalign=0)
        sub.set_ellipsize(Pango.EllipsizeMode.END)
        sub.set_max_width_chars(18)
        sub.get_style_context().add_class("card-subtitle")
        if not artist:
            sub.get_style_context().add_class("music-link")
            sub.set_track_visited_links(False)
            self._set_music_link(sub, "artist", item["artist"])
            def open_artist(*_):
                self._open_collection("artist", item["artist"])
                return True
            sub.connect("activate-link", open_artist)
        card.pack_start(sub, False, False, 0)
        if not artist:
            edition = text_label(item["edition"], "card-subtitle", True)
            edition.set_max_width_chars(22)
            edition.set_ellipsize(Pango.EllipsizeMode.END)
            edition.set_lines(2)
            card.pack_start(edition, False, False, 0)
            info = " · ".join(str(value) for value in (item["year"] or "", item["formats"] or "",
                                                    f"{item['count']:,} songs") if value)
            details = text_label(info, "card-subtitle", True)
            details.set_max_width_chars(22)
            card.pack_start(details, False, False, 0)
        self.cards.add(card)
        no_tooltips(card)

    def _collection_context(self, widget, event, query, item):
        if event.button != 3:
            return False
        menu = Gtk.Menu()
        self.menu_item(menu, "Play collection", lambda: self.play_query(query))
        self.menu_item(menu, "Add to queue", lambda: self.queue_query(query))
        self.menu_item(menu, "Open collection", lambda: self._open_collection(query.view, query.artist, query.album,
                                                                           album_key=query.album_key, edition=query.edition))
        track = self.app.db.track(item["track_id"])
        if track:
            self.menu_item(menu, "Show in folder", lambda: self.reveal(track))
            self.menu_item(menu, "Copy folder path", lambda: self.copy(str(Path(track.path).parent)))
        self.popup(menu, event)
        return True

    def play_query(self, query, start_id=None):
        def work():
            with Database(self.app.paths.database) as db:
                return db.ids(query)
        def done(ids, error):
            if error:
                self.error(error)
            elif self.alive and ids:
                start = ids.index(start_id) if start_id in ids else None
                self.app.player.play_collection(ids, start)
        self.app.jobs.submit(work, done)

    def queue_query(self, query):
        def work():
            with Database(self.app.paths.database) as db:
                return db.ids(query)
        self.app.jobs.submit(work, lambda ids, error: self.error(error) if error else self.app.player.append(ids))

    def play_view(self):
        self.play_query(self.query)

    def _activate_track(self, tree, path, column):
        row = self.model[path]
        if column in self.collection_columns:
            track = self.app.db.track(int(row[0]))
            if track:
                self.open_track_collection(track, self.collection_columns[column])
            return
        if self.query.view == "queue":
            self.app.player.failed.clear()
            self.app.player.start(row[6])
        else:
            self.play_query(self.query, int(row[0]))

    def _track_press(self, tree, event):
        if event.button == 1 and event.type == Gdk.EventType.BUTTON_PRESS:
            # Ctrl/Shift retain ordinary multi-selection in the song list.
            selecting = event.state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
            hit = tree.get_path_at_pos(int(event.x), int(event.y))
            if hit and hit[1] in self.collection_columns and not selecting:
                track = self.app.db.track(int(self.model[hit[0]][0]))
                if track:
                    self.open_track_collection(track, self.collection_columns[hit[1]])
                    return True
        return self._track_context(tree, event)

    def _tree_pointer(self, tree, event=None):
        window = tree.get_bin_window()
        if window:
            hit = tree.get_path_at_pos(int(event.x), int(event.y)) if event else None
            linked = hit and hit[1] in self.collection_columns
            if linked and self.collection_cursor is None:
                self.collection_cursor = Gdk.Cursor.new_from_name(tree.get_display(), "pointer")
            window.set_cursor(self.collection_cursor if linked else None)
        return False

    def _tree_key(self, widget, event):
        if event.keyval == Gdk.KEY_Menu or (event.keyval == Gdk.KEY_F10 and event.state & Gdk.ModifierType.SHIFT_MASK):
            self._track_context(widget, None)
            return True
        return False

    def _selected(self):
        model, paths = self.tree.get_selection().get_selected_rows()
        return [(int(model[path][0]), int(model[path][6])) for path in paths]

    def _track_context(self, widget, event):
        if event is not None:
            if event.button != 3:
                return False
            hit = widget.get_path_at_pos(int(event.x), int(event.y))
            if not hit:
                return False
            selection = widget.get_selection()
            if not selection.path_is_selected(hit[0]):
                selection.unselect_all()
                selection.select_path(hit[0])
        selected = self._selected()
        if not selected:
            return False
        ids = [s[0] for s in selected]
        position = selected[0][1]
        track = self.app.db.track(ids[0])
        if track is None:
            return False
        menu = Gtk.Menu()
        self.menu_item(menu, "Play", lambda: self.app.player.start(position) if self.query.view == "queue" else self.play_query(self.query, track.id))
        self.menu_item(menu, "Add to queue", lambda: self.app.player.append(ids))
        self.menu_item(menu, "Edit metadata…", lambda: self.edit_metadata(ids))
        self.menu_item(menu, "Sync to remote server", lambda: self.sync_remote_tracks(ids))
        playlists = Gtk.Menu()
        for playlist in self.app.db.playlists():
            self.menu_item(playlists, playlist["name"], lambda p=playlist: self._playlist_add(p["id"], ids))
        self.menu_item(playlists, "New playlist…", lambda: self.playlist_dialog(add_ids=ids))
        item = Gtk.MenuItem(label="Add to playlist")
        item.set_submenu(playlists)
        menu.append(item)
        if self.query.view == "playlist":
            playlist_id = self.query.playlist
            self.menu_item(menu, "Remove from playlist", lambda: self._playlist_remove(playlist_id, ids))
            self.menu_item(menu, "Move up", lambda: self._playlist_move(playlist_id, track.id, -1))
            self.menu_item(menu, "Move down", lambda: self._playlist_move(playlist_id, track.id, 1))
        if self.query.view == "queue":
            self.menu_item(menu, "Remove from queue", lambda: self._queue_remove(selected))
            self.menu_item(menu, "Move up", lambda: self.app.player.move(position, -1))
            self.menu_item(menu, "Move down", lambda: self.app.player.move(position, 1))
        self.menu_item(menu, "Unlike" if track.liked else "Like", lambda: self.flag(track.id, "liked"))
        self.menu_item(menu, "Unstar" if track.starred else "Star", lambda: self.flag(track.id, "starred"))
        menu.append(Gtk.SeparatorMenuItem())
        self.menu_item(menu, "Go to artist", lambda: self.open_track_collection(track, "artist"))
        self.menu_item(menu, "Go to album", lambda: self.open_track_collection(track, "album"))
        self.menu_item(menu, "Copy file path", lambda: self.copy(track.path))
        self.menu_item(menu, "Copy file URL", lambda: self.copy(Path(track.path).as_uri()))
        self.menu_item(menu, "Show in folder", lambda: self.reveal(track))
        self.popup(menu, event, widget)
        return True

    def sync_remote_tracks(self, ids):
        relay = getattr(self.app, "relay", None)
        if not relay or not self.app.settings.data["relay_enabled"]:
            self.open_settings("Remote")
            self.status("Enable remote library sync in Settings → Remote, then right-click songs to sync them.")
            return
        try:
            count = relay.queue_tracks(ids)
            self.status(f"Queued {count:,} song{'s' if count != 1 else ''} for the remote server")
        except (OSError, sqlite3.Error, ValueError) as error:
            self.error(str(error))

    def _queue_remove(self, selected):
        for _, position in sorted(selected, key=lambda x: x[1], reverse=True):
            self.app.player.remove(position)

    def edit_metadata(self, ids):
        if self.metadata_dialog:
            if self.metadata_dialog.busy:
                center_dialog(self.metadata_dialog, self)
                self.metadata_dialog.present()
                return self.metadata_dialog
            self.metadata_dialog.destroy()
        tracks = [track for identity in dict.fromkeys(ids) if (track := self.app.db.track(identity))]
        if not tracks:
            return None
        from .metadata_ui import MetadataEditor
        try:
            self.metadata_dialog = MetadataEditor(self, tracks)
        except Exception as error:
            LOG.exception("Could not open metadata editor")
            self.error(f"Could not open metadata editor: {error}")
        return self.metadata_dialog

    def metadata_saved(self, ids):
        if not self.alive or not ids:
            return
        player = self.app.player
        if player.current and player.current.id in ids:
            self.app.jobs.cancel_online()
            player.current = self.app.db.track(player.current.id)
            self.now_playing()
            self.app.request_online()
            if self.app.mpris:
                self.app.mpris.changed()
        track = self.app.db.track(ids[0])
        if track and self.query.view == "album":
            query = Query.for_album(track)
            self.navigate("album", artist=query.artist, album=query.album, search="",
                          album_key=query.album_key, edition=query.edition)
        else:
            self.refresh()
        self.status(f"Metadata saved for {len(ids):,} tracks")

    def _playlist_add(self, playlist, ids):
        try:
            self.app.db.playlist_add(playlist, ids)
            self.status("Added to playlist")
            if self.query.view == "playlist":
                self.refresh()
        except sqlite3.Error as error:
            self.error(error)

    def _playlist_remove(self, playlist, ids):
        self.app.db.playlist_remove(playlist, ids)
        self.refresh()

    def _playlist_move(self, playlist, track, delta):
        self.app.db.playlist_move(playlist, track, delta)
        self.refresh()

    def _playlist_context(self, widget, event, playlist):
        if event.button != 3:
            return False
        menu = Gtk.Menu()
        self.menu_item(menu, "Play playlist", lambda: self.play_query(Query("playlist", playlist=playlist["id"])))
        self.menu_item(menu, "Rename…", lambda: self.playlist_dialog(playlist))
        self.menu_item(menu, "Delete playlist…", lambda: self.delete_playlist(playlist))
        self.popup(menu, event)
        return True

    def playlist_dialog(self, playlist=None, add_ids=None):
        dialog = Gtk.Dialog(transient_for=self, modal=True, use_header_bar=True)
        dialog.set_title("Rename playlist" if playlist else "New playlist")
        dialog.set_default_size(460, -1)
        dialog.set_resizable(False)
        content = margin(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16), 24)
        content.pack_start(text_label("Give your playlist a name", "subtitle"), False, False, 0)
        entry = accessible(Gtk.Entry(), "Playlist name")
        entry.get_style_context().add_class("playlist-entry")
        entry.set_placeholder_text("A name for this mix…")
        entry.set_text(playlist["name"] if playlist else "")
        entry.set_activates_default(True)
        content.pack_start(entry, False, False, 0)
        error_label = text_label("", "error", True)
        content.pack_start(error_label, False, False, 0)
        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.END)
        buttons.pack_start(button(text="Cancel", action=lambda: dialog.response(Gtk.ResponseType.CANCEL)), False, False, 0)
        save = button(text="Save" if playlist else "Create", action=lambda: dialog.response(Gtk.ResponseType.OK))
        save.get_style_context().add_class("primary")
        save.set_can_default(True)
        buttons.pack_start(save, False, False, 0)
        content.pack_start(buttons, False, False, 4)
        dialog.get_content_area().add(content)
        save.set_sensitive(bool(entry.get_text().strip()))
        entry.connect("changed", lambda w: save.set_sensitive(bool(w.get_text().strip())))
        dialog.set_default(save)

        def response(widget, answer):
            if answer == Gtk.ResponseType.OK:
                try:
                    identity = self.app.db.playlist_save(entry.get_text(), playlist["id"] if playlist else None)
                    if add_ids:
                        self.app.db.playlist_add(identity, add_ids)
                    self.refresh_playlists()
                    if self.query.view == "playlist":
                        self.refresh()
                except (ValueError, sqlite3.Error) as error:
                    error_label.set_text("That playlist name is already in use." if isinstance(error, sqlite3.IntegrityError) else str(error))
                    return
            dialog.destroy()
        dialog.connect("response", response)
        no_tooltips(dialog)
        center_dialog(dialog, self)
        dialog.show_all()
        entry.grab_focus()

    def delete_playlist(self, playlist):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.OK_CANCEL, text=f"Delete “{playlist['name']}”? ")
        dialog.format_secondary_text("The songs stay in your library and on disk.")
        def response(widget, answer):
            if answer == Gtk.ResponseType.OK:
                self.app.db.playlist_delete(playlist["id"])
                self.refresh_playlists()
                if self.query.playlist == playlist["id"]:
                    self.navigate("library")
            widget.destroy()
        dialog.connect("response", response)
        no_tooltips(dialog)
        center_dialog(dialog, self)
        dialog.show_all()

    def flag(self, identity, field):
        self.app.db.flag(identity, field)
        relay = getattr(self.app, "relay", None)
        if relay:
            relay.sync()
        if self.app.player.current and self.app.player.current.id == identity:
            self.app.player.current = self.app.db.track(identity)
            self.now_playing()
        self.refresh()

    def flag_current(self, field):
        if self.app.player.current:
            self.flag(self.app.player.current.id, field)

    @staticmethod
    def copy(text):
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clipboard.set_text(text, -1)
        clipboard.store()

    def reveal(self, track):
        uri = Path(track.path).as_uri()
        def ready(source, result):
            try:
                connection = Gio.bus_get_finish(result)
                connection.call("org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                    "org.freedesktop.FileManager1", "ShowItems", GLib.Variant("(ass)", ([uri], "")),
                    None, Gio.DBusCallFlags.NONE, 2000, None, shown)
            except GLib.Error:
                self.open_uri(Path(track.path).parent.as_uri())
        def shown(connection, result):
            try:
                connection.call_finish(result)
            except GLib.Error:
                self.open_uri(Path(track.path).parent.as_uri())
        Gio.bus_get(Gio.BusType.SESSION, None, ready)

    def open_uri(self, uri):
        try:
            Gio.AppInfo.launch_default_for_uri(uri, None)
        except GLib.Error as error:
            self.error(error)

    def all_tags(self):
        track = self.app.player.current
        if not track:
            return
        dialog = Gtk.Dialog(title="File metadata", transient_for=self, use_header_bar=True)
        dialog.set_default_size(600, 540)
        view = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        try:
            tags = json.dumps(json.loads(track.tags), ensure_ascii=False, indent=2)
        except ValueError:
            tags = track.tags
        view.get_buffer().set_text(track.path+"\n\n"+tags)
        dialog.get_content_area().pack_start(scrolled(margin(view)), True, True, 0)
        no_tooltips(dialog)
        center_dialog(dialog, self)
        dialog.show_all()

    @staticmethod
    def menu_item(menu, name, callback):
        item = Gtk.MenuItem(label=name)
        item.connect("activate", lambda *_: callback())
        menu.append(item)
        return item

    @staticmethod
    def popup(menu, event=None, widget=None):
        no_tooltips(menu)
        menu.show_all()
        if event:
            menu.popup_at_pointer(event)
        else:
            menu.popup_at_widget(widget, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None)

    def error(self, error):
        if not self.alive:
            return
        self.status(str(error))
        dialog = Gtk.MessageDialog(transient_for=self, message_type=Gtk.MessageType.ERROR,
                                   buttons=Gtk.ButtonsType.CLOSE, text=APP_NAME)
        dialog.format_secondary_text(str(error))
        dialog.connect("response", lambda w, *_: w.destroy())
        no_tooltips(dialog)
        center_dialog(dialog, self)
        dialog.show_all()

    def open_settings(self, page="Appearance", folders=None):
        if not self.settings_dialog:
            from .preferences import Preferences
            try:
                self.settings_dialog = Preferences(self)
            except Exception as error:
                LOG.exception("Could not open Settings")
                self.error(f"Could not open Settings: {error}")
                return
        self.settings_dialog.select_page(page)
        if folders:
            self.settings_dialog.add_folders(folders)
        center_dialog(self.settings_dialog, self)
        self.settings_dialog.present()

    def scan_state(self, message=None):
        if message:
            self.status(message)
        if self.settings_dialog:
            self.settings_dialog.scan_state(message)

    def _drop(self, widget, context, x, y, selection, info, timestamp):
        paths = [Gio.File.new_for_uri(uri).get_path() for uri in selection.get_uris()]
        self.app.offer_paths([p for p in paths if p])
        Gtk.drag_finish(context, True, False, timestamp)

    def _key(self, widget, event):
        if self.settings_dialog and self.settings_dialog.capture:
            return False
        parsed = shortcuts.from_event(event)
        if parsed is None:
            return False
        focused = self.get_focus()
        text_input = isinstance(focused, (Gtk.Entry, Gtk.TextView, Gtk.SpinButton))
        for action in shortcuts.ACTIONS:
            if shortcuts.parse(self.app.settings.data["shortcuts"][action.id]) != parsed:
                continue
            mods, key = parsed
            if text_input:
                allowed = {"search", "settings", "help_menu", "shortcut_guide", "back", "history_back", "history_forward", "new_playlist",
                           "home", "library", "liked", "starred", "queue", "quit", "rescan"}
                printable = Gdk.keyval_to_unicode(event.keyval) >= 32
                if action.id not in allowed or (printable and not mods):
                    return False
            if isinstance(focused, Gtk.Button) and not mods and key in ("space", "Return", "KP_Enter"):
                return False
            if key == "Escape" and self.popover.get_visible():
                self.popover.popdown()
                self.more.set_active(False)
                return True
            if key == "Escape" and self.help_menu.get_visible():
                return False
            self.action(action.id)
            return True
        return False

    def action(self, name):
        player = self.app.player
        actions = {
            "play_pause": lambda: self.play_view() if not player.ids else player.toggle(),
            "stop": player.stop, "next": player.next, "previous": player.previous,
            "seek_back": lambda: player.seek(player.position_ms-10000),
            "seek_forward": lambda: player.seek(player.position_ms+10000),
            "shuffle": player.shuffle, "repeat": player.repeat,
            "volume_up": lambda: player.volume(self.app.settings.data["volume"]+0.05),
            "volume_down": lambda: player.volume(self.app.settings.data["volume"]-0.05), "mute": player.mute,
            "like": lambda: self.flag_current("liked"), "star": lambda: self.flag_current("starred"),
            "new_playlist": self.playlist_dialog, "search": self.search.grab_focus,
            "settings": self.open_settings, "rescan": lambda: self.open_settings("Library"),
            "help_menu": self.open_help_menu, "shortcut_guide": self.show_help,
            "quit": self.app.quit, "back": self.back,
            "history_back": lambda: self.history_step(-1), "history_forward": lambda: self.history_step(1),
        }
        if name in ("home", "library", "liked", "starred", "queue"):
            self.navigate(name)
        elif name in actions:
            actions[name]()

    def back(self):
        self.navigate("library", search="")
        self.tree.grab_focus()

    def open_help_menu(self):
        self.help_button.grab_focus()
        self.help_button.set_active(True)
        self.help_menu.select_first(False)

    def show_help(self, page=0):
        from .help import Help
        if not self.help_dialog:
            self.help_dialog = Help(self)
        self.help_dialog.notebook.set_current_page(page)
        center_dialog(self.help_dialog, self)
        self.help_dialog.present()

    def update_help(self):
        if self.help_dialog:
            self.help_dialog.update_bindings()

    def about(self):
        from . import __version__
        dialog = Gtk.AboutDialog(transient_for=self, modal=True, program_name=APP_NAME,
            version=__version__, comments="A native Python music player for Linux and Wayland.",
            logo_icon_name=APP_ID)
        dialog.connect("response", lambda w, *_: w.destroy())
        no_tooltips(dialog)
        center_dialog(dialog, self)
        dialog.show_all()

    def _close(self, *_):
        self.app.quit()
        return True

    def closing(self):
        if not self.alive:
            return
        self.alive = False
        self.app.settings.data["column_layout"] = self.column_layout.snapshot()
        if self.metadata_dialog:
            self.metadata_dialog.destroy()
        self.generation += 1
        self.pages.reset()
        self._cancel_browser_sources()
        self._cancel_more_timers()
        if self.search_timer:
            GLib.source_remove(self.search_timer)
            self.search_timer = 0
        width, height = self.get_size()
        self.app.settings.data.update(window_width=width, window_height=height,
            sidebar_width=max(100, self.columns.get_position()),
            details_width=max(100, self.right_split.get_allocated_width()-self.right_split.get_position()))
