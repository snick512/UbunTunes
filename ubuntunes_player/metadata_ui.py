"""Owned, asynchronous single-track and bulk metadata editor."""
import threading

from .dialogs import center_dialog
from .gtk import Gtk, accessible, button, margin, no_tooltips, scrolled, text_label
from .metadata import FIELDS, NUMBERS, save_metadata, validate_changes


class MetadataEditor(Gtk.Dialog):
    def __init__(self, player_window, tracks):
        super().__init__(title="Edit metadata", transient_for=player_window, modal=True, use_header_bar=True)
        self.player_window, self.app = player_window, player_window.app
        self.selected_tracks = tracks
        self.alive, self.busy = True, False
        self.cancel = threading.Event()
        self.widgets, self.enabled = {}, {}
        self.bulk = len(tracks) > 1
        self.set_default_size(700, 720)
        self.connect("destroy", self._destroy)
        self.connect("key-press-event", self._key)
        content = margin(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14), 22)
        content.pack_start(text_label(f"{len(tracks):,} tracks selected" if self.bulk else tracks[0].title, "subtitle", True), False, False, 0)
        note = ("Check Set beside each field you want to change. Unchecked fields keep each track's value."
                if self.bulk else "Correct the tags below to update search and album grouping immediately.")
        content.pack_start(text_label(note, "muted", True), False, False, 0)
        grid = Gtk.Grid(column_spacing=12, row_spacing=12)
        content.pack_start(grid, False, False, 0)
        for row, (key, name) in enumerate(FIELDS.items()):
            first = getattr(tracks[0], key)
            common = all(getattr(track, key) == first for track in tracks)
            if self.bulk:
                check = accessible(Gtk.CheckButton(label="Set"), "Change "+name)
                self.enabled[key] = check
                grid.attach(check, 0, row, 1, 1)
            label = Gtk.Label(label=name, xalign=0)
            grid.attach(label, 1, row, 1, 1)
            if key == "lyrics":
                widget = accessible(Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR), name)
                widget.get_buffer().set_text(str(first) if common else "")
                wrapper = scrolled(widget)
                wrapper.set_min_content_height(110)
            else:
                widget = accessible(Gtk.Entry(text=str(first) if common else ""), name)
                widget.set_activates_default(True)
                widget.set_placeholder_text("Mixed values" if not common else ("0 = unknown" if key in NUMBERS else ""))
                wrapper = widget
            self.widgets[key] = widget
            wrapper.set_hexpand(True)
            grid.attach(wrapper, 2, row, 1, 1)
            if self.bulk:
                widget.set_sensitive(False)
                check.connect("toggled", lambda control, target=widget: target.set_sensitive(control.get_active()))
        self.write_files = accessible(Gtk.CheckButton(label="Also write tags to the audio files"), "Also write tags to the audio files")
        self.write_files.set_active(self.app.settings.data["metadata_write_files"])
        content.pack_start(self.write_files, False, False, 0)
        content.pack_start(text_label("Library corrections survive rescans. File writing also saves the changed tags in supported audio files, needs Mutagen, and keeps filenames and audio unchanged. Reset library edits restores the latest indexed source tags. If a song belongs to a different release, also correct or clear its MusicBrainz release ID.", "muted", True), False, False, 0)
        self.get_content_area().pack_start(scrolled(content), True, True, 0)
        footer = margin(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12), 16)
        self.message = text_label("", "error", True)
        footer.pack_start(self.message, False, False, 0)
        buttons = Gtk.Box(spacing=10)
        self.reset_button = button(text="Reset library edits", action=lambda: self.save(reset=True))
        buttons.pack_start(self.reset_button, False, False, 0)
        self.spinner = Gtk.Spinner()
        buttons.pack_start(self.spinner, False, False, 0)
        self.save_button = button(text="Save", action=self.save)
        self.save_button.set_can_default(True)
        self.save_button.get_style_context().add_class("primary")
        buttons.pack_end(self.save_button, False, False, 0)
        buttons.pack_end(button(text="Cancel", action=self.destroy), False, False, 0)
        footer.pack_start(buttons, False, False, 0)
        self.get_content_area().pack_end(footer, False, False, 0)
        self.set_default(self.save_button)
        no_tooltips(self)
        center_dialog(self, player_window)
        self.show_all()

    def collect(self):
        changes = {}
        for key, widget in self.widgets.items():
            if self.bulk and not self.enabled[key].get_active():
                continue
            if key == "lyrics":
                buffer = widget.get_buffer()
                value = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
            else:
                value = widget.get_text()
            if not self.bulk and value == str(getattr(self.selected_tracks[0], key)):
                continue
            changes[key] = value
        return validate_changes(changes)

    def save(self, reset=False):
        if self.busy:
            return
        try:
            changes = {} if reset else self.collect()
            if not reset and not changes:
                self.message.set_text("Choose fields to change." if self.bulk else "No metadata changes to save.")
                return
        except ValueError as error:
            self.message.set_text(str(error))
            return
        ids = tuple(track.id for track in self.selected_tracks)
        write_files = self.write_files.get_active() and not reset
        self.busy = True
        self.save_button.set_sensitive(False)
        self.reset_button.set_sensitive(False)
        self.spinner.start()
        self.message.set_text("")
        def done(result, error):
            if result and result.saved and self.player_window.alive:
                self.player_window.metadata_saved(result.saved)
            if not self.alive:
                return
            self.busy = False
            self.spinner.stop()
            self.save_button.set_sensitive(True)
            self.reset_button.set_sensitive(True)
            if error:
                self.message.set_text(str(error))
            elif result.errors:
                details = "\n".join(f"Track {identity}: {message}" for identity, message in result.errors[:5])
                self.message.set_text(f"Saved {len(result.saved):,} of {len(ids):,} tracks.\n"+details)
            else:
                self.destroy()
        database, cancel = self.app.paths.database, self.cancel
        self.app.jobs.submit(lambda: save_metadata(database, ids, changes,
            write_files=write_files, reset=reset, cancel=cancel), done)

    def _key(self, _, event):
        if event.keyval == 65307:
            self.destroy()
            return True
        return False

    def _destroy(self, *_):
        self.alive = False
        self.cancel.set()
        if self.player_window.metadata_dialog is self:
            self.player_window.metadata_dialog = None
