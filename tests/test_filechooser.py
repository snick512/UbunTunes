import gc
import weakref
from unittest.mock import patch

from ubuntunes_player.filechooser import FileChoosers
from ubuntunes_player.gtk import Gtk
from support import Case


class FakeDialog:
    def __init__(self, **options):
        self.options, self.signals = options, {}
        self.paths = []
        self.visible = self.destroyed = False
        self.presented = 0

    def add_buttons(self, *args):
        self.buttons = args

    def set_default_response(self, value):
        self.default_response = value

    def set_destroy_with_parent(self, value):
        self.destroy_with_parent = value

    def set_local_only(self, value):
        self.local_only = value

    def set_select_multiple(self, value):
        self.multiple = value

    def set_default_size(self, *args):
        pass

    def set_current_folder(self, value):
        self.folder = value

    def set_current_name(self, value):
        self.name = value

    def set_do_overwrite_confirmation(self, value):
        self.overwrite_confirmation = value

    def connect(self, signal, callback):
        self.signals[signal] = callback

    def get_filenames(self):
        return list(self.paths)

    def show_all(self):
        self.visible = True

    def present(self):
        self.presented += 1

    def response(self, value):
        self.signals["response"](self, value)

    def destroy(self):
        if not self.destroyed:
            self.destroyed, self.visible = True, False
            if callback := self.signals.get("destroy"):
                callback(self)


class FileChooserTests(Case):
    def setUp(self):
        super().setUp()
        self.errors, self.selected = [], []
        self.tooltips = patch("ubuntunes_player.filechooser.no_tooltips")
        self.tooltips.start()
        self.addCleanup(self.tooltips.stop)
        placement = patch("ubuntunes_player.filechooser.center_dialog")
        self.center = placement.start()
        self.addCleanup(placement.stop)
        self.owner = object()
        self.pickers = FileChoosers(self.owner, self.errors.append, FakeDialog)
        self.addCleanup(self.pickers.close)

    def open(self, **kwargs):
        return self.pickers.open("library", "Add folders", Gtk.FileChooserAction.SELECT_FOLDER,
            "Add", self.selected.append, **kwargs)

    def test_picker_survives_return_and_reuses_visible_dialog(self):
        picker = self.open(multiple=True)
        reference = weakref.ref(picker)
        del picker
        gc.collect()
        self.assertIsNotNone(reference(), "The settings window must own its live file picker")
        picker = reference()
        self.assertTrue(picker.visible)
        self.assertTrue(picker.multiple)
        self.assertTrue(picker.options["modal"])
        self.assertIs(picker.options["transient_for"], self.owner)
        self.assertTrue(picker.destroy_with_parent)
        self.assertIs(self.open(), picker)
        self.assertEqual(picker.presented, 2)
        self.assertEqual(self.center.call_count, 2)
        self.center.assert_called_with(picker, self.owner)

    def test_accept_adds_all_folders_once_and_cancel_adds_nothing(self):
        picker = self.open(multiple=True)
        picker.paths = [str(self.root / "Music one"), str(self.root / "Music two")]
        picker.response(Gtk.ResponseType.ACCEPT)
        self.assertEqual(self.selected, [picker.paths])
        self.assertTrue(picker.destroyed)
        self.assertEqual(self.pickers.dialogs, {})
        picker.response(Gtk.ResponseType.ACCEPT)
        self.assertEqual(len(self.selected), 1)
        again = self.open()
        self.assertIsNot(again, picker)
        again.paths = ["ignored"]
        again.response(Gtk.ResponseType.CANCEL)
        self.assertEqual(len(self.selected), 1)

    def test_parent_close_destroys_pickers_and_ignores_late_selection(self):
        picker = self.open()
        picker.paths = [str(self.root)]
        self.pickers.close()
        self.assertTrue(picker.destroyed)
        picker.response(Gtk.ResponseType.ACCEPT)
        self.assertEqual(self.selected, [])
        self.assertIsNone(self.open())

    def test_save_picker_and_creation_errors_are_reported(self):
        picker = self.pickers.open("backup", "Back up", Gtk.FileChooserAction.SAVE,
            "Save", self.selected.append, folder=self.root, name="library.sqlite3")
        self.assertEqual(picker.folder, str(self.root))
        self.assertEqual(picker.name, "library.sqlite3")
        self.assertTrue(picker.overwrite_confirmation)
        def broken(**kwargs):
            raise RuntimeError("fixture dialog error")
        owner = FileChoosers(self.owner, self.errors.append, broken)
        with self.assertLogs("ubuntunes_player.filechooser", level="ERROR"):
            self.assertIsNone(owner.open("picker", "Select", Gtk.FileChooserAction.OPEN, "Open", self.selected.append))
        self.assertIn("fixture dialog error", self.errors[0])
