"""Dialog geometry and lifecycle checks that do not require a display server."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ubuntunes_player.dialogs import center_dialog, centered_bounds
from ubuntunes_player.gtk import Gdk, Gtk


def workarea(x=0, y=0, width=1920, height=1080):
    return SimpleNamespace(x=x, y=y, width=width, height=height)


class Display:
    def __init__(self, area, backend="GdkX11Display"):
        self.__gtype__ = SimpleNamespace(name=backend)
        self.monitors = [SimpleNamespace(get_workarea=lambda: area)] if area else []
        self.windows = {}

    def get_monitor_at_window(self, window):
        return self.windows.get(window)

    def get_primary_monitor(self):
        return self.monitors[0] if self.monitors else None

    def get_n_monitors(self):
        return len(self.monitors)

    def get_monitor(self, index):
        return self.monitors[index]


class Window:
    def __init__(self, display, parent=None):
        self.display, self.parent = display, parent
        self.native = object()
        self.signals = {}
        self.visible = False
        self.default = self.size = (860, 620)
        self.minimum = (-1, -1)
        self.moves, self.resizes = [], []

    def connect(self, signal, callback):
        self.signals[signal] = callback

    def get_display(self):
        return self.display

    def get_window(self):
        return self.native

    def get_transient_for(self):
        return self.parent

    def set_transient_for(self, parent):
        self.parent = parent

    def set_destroy_with_parent(self, enabled):
        self.destroy_with_parent = enabled

    def set_type_hint(self, value):
        self.hint = value

    def set_position(self, value):
        self.position = value

    def set_geometry_hints(self, widget, geometry, mask):
        self.maximum = (geometry.max_width, geometry.max_height)
        self.geometry_mask = mask

    def get_size_request(self):
        return self.minimum

    def set_size_request(self, width, height):
        self.minimum = (width, height)

    def get_default_size(self):
        return self.default

    def set_default_size(self, width, height):
        self.default = (width, height)

    def get_visible(self):
        return self.visible

    def get_size(self):
        return self.size

    def resize(self, width, height):
        self.size = (width, height)
        self.resizes.append(self.size)

    def move(self, x, y):
        self.moves.append((x, y))


class DialogPlacementTests(unittest.TestCase):
    def setUp(self):
        idle = patch("ubuntunes_player.dialogs.GLib.idle_add", return_value=101)
        self.idle = idle.start()
        self.addCleanup(idle.stop)
        remove = patch("ubuntunes_player.dialogs.GLib.source_remove")
        self.remove = remove.start()
        self.addCleanup(remove.stop)

    def test_bounds_respect_panels_negative_origins_and_logical_pixels(self):
        cases = (
            (workarea(0, 40, 1920, 1040), 860, 620, (530, 250, 860, 620)),
            (workarea(-1280, 24, 1280, 696), 1600, 1200, (-1264, 40, 1248, 664)),
            (workarea(0, 0, 960, 540), 860, 620, (50, 16, 860, 508)),
            (workarea(0, 0, 2, 2), 0, 0, (0, 0, 1, 1)),
        )
        for area, width, height, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(centered_bounds(area, width, height), expected)

    def test_small_parent_monitor_overrides_stale_picker_geometry(self):
        display = Display(workarea())
        parent = Window(display)
        area = workarea(-640, 24, 640, 456)
        display.windows[parent.native] = SimpleNamespace(get_workarea=lambda: area)
        dialog = Window(display, parent)
        dialog.default, dialog.minimum, dialog.size = (900, 740), (760, 560), (1500, 1000)
        center_dialog(dialog)
        self.assertEqual(dialog.default, (608, 424))
        self.assertEqual(dialog.minimum, (608, 424))
        self.assertEqual(dialog.geometry_mask, Gdk.WindowHints.MAX_SIZE)
        self.assertEqual(dialog.position, Gtk.WindowPosition.CENTER_ALWAYS)
        dialog.visible = True
        dialog._ubuntunes_dialog_placement.place()
        self.assertEqual(dialog.resizes, [(608, 424)])
        self.assertEqual(dialog.moves, [(-624, 40)])

    def test_wayland_uses_transient_centering_without_global_move_requests(self):
        display = Display(workarea(-960, 0, 960, 540), "GdkWaylandDisplay")
        parent, dialog = Window(display), Window(display)
        center_dialog(dialog, parent)
        self.assertIs(dialog.parent, parent)
        self.assertTrue(dialog.destroy_with_parent)
        self.assertEqual(dialog.hint, Gdk.WindowTypeHint.DIALOG)
        self.assertEqual(dialog.position, Gtk.WindowPosition.CENTER_ON_PARENT)
        self.assertEqual(dialog.default, (860, 508))
        dialog.visible = True
        dialog._ubuntunes_dialog_placement.place()
        self.assertEqual(dialog.size, (860, 508))
        self.assertEqual(dialog.moves, [])

    def test_reopening_recenters_without_duplicate_handlers(self):
        display = Display(workarea())
        dialog = Window(display, Window(display))
        center_dialog(dialog)
        placement = dialog._ubuntunes_dialog_placement
        callbacks = dict(dialog.signals)
        dialog.visible = True
        placement.place()
        self.assertEqual(dialog.moves, [(530, 230)])
        center_dialog(dialog)
        self.assertIs(dialog._ubuntunes_dialog_placement, placement)
        self.assertEqual(dialog.signals, callbacks)
        self.idle.assert_called_once()
        placement.place()
        self.assertEqual(dialog.moves, [(530, 230), (530, 230)])
        # Further allocations at the same size must not cause a geometry loop.
        placement.place()
        self.assertEqual(len(dialog.moves), 2)

    def test_monitor_change_updates_size_limits_and_center(self):
        display = Display(workarea(0, 0, 640, 480))
        parent = Window(display)
        dialog = Window(display, parent)
        center_dialog(dialog)
        self.assertEqual(dialog.maximum, (608, 448))
        area = workarea(1920, 0, 1920, 1080)
        display.windows[parent.native] = SimpleNamespace(get_workarea=lambda: area)
        dialog.visible = True
        dialog.size = (860, 620)
        dialog._ubuntunes_dialog_placement.place()
        self.assertEqual(dialog.maximum, (1888, 1048))
        self.assertEqual(dialog.moves, [(2450, 230)])

    def test_destroy_cancels_deferred_placement_and_late_allocations(self):
        dialog = Window(Display(workarea()))
        center_dialog(dialog)
        dialog.visible = True
        placement = dialog._ubuntunes_dialog_placement
        dialog.signals["map-event"]()
        dialog.signals["size-allocate"]()
        self.idle.assert_called_once()
        dialog.signals["destroy"]()
        self.remove.assert_called_once_with(101)
        dialog.signals["size-allocate"]()
        placement.place()
        self.assertEqual(dialog.moves, [])
        self.assertEqual(placement.source, 0)

    def test_natural_sizes_and_unavailable_monitor_have_safe_fallbacks(self):
        for area in (workarea(), None):
            with self.subTest(area=area):
                dialog = Window(Display(area, "GdkWaylandDisplay"))
                dialog.default = (-1, -1)
                center_dialog(dialog)
                self.assertEqual(dialog.default, (-1, -1))
                self.assertEqual(dialog.minimum, (-1, -1))
                self.assertEqual(dialog.position, Gtk.WindowPosition.CENTER_ALWAYS)
                dialog.visible = True
                dialog._ubuntunes_dialog_placement.place()

