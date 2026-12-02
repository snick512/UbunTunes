"""Owned, asynchronous GTK file dialogs that do not depend on a desktop portal."""
import logging
from pathlib import Path

from .gtk import Gtk, no_tooltips
from .dialogs import center_dialog

LOG = logging.getLogger(__name__)


class FileChoosers:
    def __init__(self, parent, on_error, factory=None):
        self.parent, self.on_error = parent, on_error
        self.factory = factory or Gtk.FileChooserDialog
        self.dialogs = {}
        self.closed = False

    def open(self, key, title, action, accept, on_accept, *, multiple=False, folder=None, name=None):
        if self.closed:
            return None
        if key in self.dialogs:
            center_dialog(self.dialogs[key], self.parent)
            self.dialogs[key].present()
            return self.dialogs[key]
        dialog = None
        try:
            dialog = self.factory(title=title, transient_for=self.parent, action=action,
                                  modal=True, use_header_bar=True)
            dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, accept, Gtk.ResponseType.ACCEPT)
            dialog.set_default_response(Gtk.ResponseType.ACCEPT)
            dialog.set_destroy_with_parent(True)
            dialog.set_local_only(True)
            dialog.set_select_multiple(multiple)
            dialog.set_default_size(860, 620)
            if folder and Path(folder).expanduser().is_dir():
                dialog.set_current_folder(str(Path(folder).expanduser()))
            if name:
                dialog.set_current_name(name)
                dialog.set_do_overwrite_confirmation(True)
            # NativeDialog is not a Gtk.Window and can disappear when its last
            # Python reference goes away. Keep explicit ownership for all pickers.
            self.dialogs[key] = dialog
            def destroyed(widget):
                if self.dialogs.get(key) is widget:
                    del self.dialogs[key]
            dialog.connect("destroy", destroyed)
            def response(widget, answer):
                if self.closed or self.dialogs.get(key) is not widget:
                    widget.destroy()
                    return
                try:
                    paths = widget.get_filenames() if answer == Gtk.ResponseType.ACCEPT else []
                    widget.destroy()
                    if paths and not self.closed:
                        on_accept(paths)
                except Exception as error:
                    widget.destroy()
                    LOG.exception("Could not accept a file selection")
                    if not self.closed:
                        self.on_error(str(error))
            dialog.connect("response", response)
            no_tooltips(dialog)
            center_dialog(dialog, self.parent)
            dialog.show_all()
            dialog.present()
            return dialog
        except Exception as error:
            if dialog is not None:
                dialog.destroy()
            LOG.exception("Could not open file picker")
            self.on_error(f"Could not open the file picker: {error}")
            return None

    def close(self):
        self.closed = True
        dialogs = list(self.dialogs.values())
        self.dialogs.clear()
        for dialog in dialogs:
            dialog.destroy()
