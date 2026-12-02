"""Consistent dialog placement and monitor-sized bounds for GTK 3 desktops."""
from .gtk import Gdk, GLib, Gtk


def centered_bounds(area, width, height, margin=16):
    """Workarea coordinates are logical pixels, including negative monitors."""
    width = min(max(1, width), max(1, area.width-2*margin))
    height = min(max(1, height), max(1, area.height-2*margin))
    return area.x+(area.width-width)//2, area.y+(area.height-height)//2, width, height


class DialogPlacement:
    def __init__(self, dialog, parent):
        self.dialog, self.parent = dialog, parent
        self.source = 0
        self.closed = False
        self.last = None
        self.area = None
        dialog.connect("map-event", self.queue)
        dialog.connect("size-allocate", self.queue)
        dialog.connect("destroy", self.close)

    def monitor(self):
        display = self.dialog.get_display()
        if display is None:
            return None
        window = self.parent.get_window() if self.parent is not None else self.dialog.get_window()
        return ((display.get_monitor_at_window(window) if window else None)
                or display.get_primary_monitor()
                or (display.get_monitor(0) if display.get_n_monitors() else None))

    def fit(self, area):
        self.area = (area.x, area.y, area.width, area.height)
        _, _, maximum_width, maximum_height = centered_bounds(area, area.width, area.height)
        hints = Gdk.Geometry()
        hints.max_width, hints.max_height = maximum_width, maximum_height
        self.dialog.set_geometry_hints(None, hints, Gdk.WindowHints.MAX_SIZE)
        minimum_width, minimum_height = self.dialog.get_size_request()
        self.dialog.set_size_request(min(minimum_width, maximum_width), min(minimum_height, maximum_height))
        width, height = self.dialog.get_default_size()
        self.dialog.set_default_size(min(width, maximum_width), min(height, maximum_height))

    def prepare(self):
        self.last = None
        dialog = self.dialog
        if self.parent is not None:
            dialog.set_transient_for(self.parent)
            dialog.set_destroy_with_parent(True)
        dialog.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        display_type = getattr(getattr(dialog.get_display(), "__gtype__", None), "name", "")
        self.x11 = "X11" in display_type
        # Wayland places transient top-level windows through the compositor.
        # A parent-centered hint is supported without requesting global moves.
        position = (Gtk.WindowPosition.CENTER_ALWAYS if self.x11 or self.parent is None
                    else Gtk.WindowPosition.CENTER_ON_PARENT)
        dialog.set_position(position)
        monitor = self.monitor()
        if monitor:
            self.fit(monitor.get_workarea())
        if dialog.get_visible():
            self.queue()

    def queue(self, *_):
        if not self.closed and not self.source:
            self.source = GLib.idle_add(self.place)
        return False

    def place(self):
        self.source = 0
        if self.closed or not self.dialog.get_visible():
            return False
        monitor = self.monitor()
        if monitor is None:
            return False
        area = monitor.get_workarea()
        if self.area != (area.x, area.y, area.width, area.height):
            self.fit(area)
        width, height = self.dialog.get_size()
        signature = (area.x, area.y, area.width, area.height, width, height)
        if signature == self.last:
            return False
        self.last = signature
        x, y, fitted_width, fitted_height = centered_bounds(area, width, height)
        if (width, height) != (fitted_width, fitted_height):
            self.dialog.resize(fitted_width, fitted_height)
        if self.x11:
            self.dialog.move(x, y)
        return False

    def close(self, *_):
        self.closed = True
        if self.source:
            GLib.source_remove(self.source)
            self.source = 0


def center_dialog(dialog, parent=None):
    """Apply before showing; repeated calls also recenter an existing dialog."""
    placement = getattr(dialog, "_ubuntunes_dialog_placement", None)
    if placement is None:
        parent = parent if parent is not None else dialog.get_transient_for()
        placement = DialogPlacement(dialog, parent)
        dialog._ubuntunes_dialog_placement = placement
    elif parent is not None:
        placement.parent = parent
    placement.prepare()
    return dialog
