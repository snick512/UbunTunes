"""Keep native dependencies at the presentation boundary."""
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Gst", "1.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa: E402


def accessible(widget, name):
    widget.get_accessible().set_name(name)
    return widget


def no_tooltips(widget):
    """Also suppress GTK's internally installed truncated-label tooltips."""
    widget.set_has_tooltip(False)
    if not getattr(widget, "_ubuntunes_no_tooltip", False):
        widget._ubuntunes_no_tooltip = True
        widget.connect("notify::has-tooltip", lambda w, *_: w.set_has_tooltip(False) if w.get_has_tooltip() else None)
        if isinstance(widget, Gtk.Container):
            widget.connect("add", lambda _, child: no_tooltips(child))
    if isinstance(widget, Gtk.Container):
        widget.forall(no_tooltips)


def button(icon=None, text=None, action=None, name=None):
    widget = Gtk.Button(label=text) if text is not None else Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
    if text is not None and icon:
        widget.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        widget.set_always_show_image(True)
    if action:
        widget.connect("clicked", lambda *_: action())
    accessible(widget, name or text or icon)
    return widget


def text_label(text="", css=None, wrap=False):
    widget = Gtk.Label(label=text, xalign=0)
    widget.set_line_wrap(wrap)
    widget.set_selectable(True)
    if css:
        widget.get_style_context().add_class(css)
    return widget


def scrolled(child):
    widget = Gtk.ScrolledWindow()
    widget.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    widget.add(child)
    return widget


def margin(widget, amount=16):
    for side in ("top", "bottom", "start", "end"):
        getattr(widget, "set_margin_"+side)(amount)
    return widget


def clear(container):
    for child in container.get_children():
        child.destroy()


def format_time(ms):
    seconds = max(0, int(ms)//1000)
    if seconds >= 3600:
        return f"{seconds//3600}:{seconds//60%60:02}:{seconds%60:02}"
    return f"{seconds//60}:{seconds%60:02}"
