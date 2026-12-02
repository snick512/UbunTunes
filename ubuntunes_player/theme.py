"""GTK styling and desktop portal appearance, with a dark fallback."""
from .gtk import Gdk, Gio, GLib, Gtk
from .appearance import palette, typography


def css(options, system_light=False):
    colors = palette(options, system_light)
    bg, panel, raised, ink, muted, line, accent, light = (colors[key] for key in
        ("bg", "panel", "raised", "ink", "muted", "line", "accent", "light"))
    return typography(f"""
        @define-color accent {accent};
        @define-color ink {ink};
        @define-color muted {muted};
        window, dialog {{ background: {bg}; color: {ink}; font-size: 10.5pt; }}
        headerbar {{ background: {bg}; color: {ink}; border: none; box-shadow: none;
                     padding: 10px 18px; min-height: 42px; }}
        headerbar .title {{ font-size: 12pt; font-weight: 600; }}
        .main-header {{ border-bottom: 1px solid alpha({line},0.55); }}
        .history-controls {{ background: alpha({muted},0.07); border-radius: 22px; padding: 2px; margin-right: 12px; }}
        .wordmark {{ color: {accent}; font-size: 12pt; font-weight: 800; letter-spacing: 4px; margin-right: 20px; }}
        .sidebar {{ background: transparent; }}
        .details {{ background: {panel}; border-left: 1px solid alpha({line},0.45); }}
        label {{ color: {ink}; }}
        .muted, .muted label {{ color: {muted}; }}
        label link, label link:visited {{ text-decoration-line: none; }}
        .music-link link, .music-link link:visited {{ color: {muted}; text-decoration-line: none; }}
        .music-link link:hover, .music-link link:focus {{ color: {accent}; text-decoration-line: none; }}
        .eyebrow {{ color: {muted}; font-size: 8.5pt; font-weight: 600; letter-spacing: 1.5px; }}
        .title {{ font-size: 24pt; font-weight: 700; letter-spacing: -0.6px; }}
        .subtitle {{ font-size: 13pt; font-weight: 600; }}
        .track-title {{ font-size: 17pt; font-weight: 700; }}
        .brand {{ color: {accent}; font-size: 18pt; font-weight: 700; }}
        button {{ background: {raised}; color: {ink}; border: 1px solid transparent;
                  border-radius: 12px; padding: 9px 14px; box-shadow: none; text-shadow: none; }}
        button:hover {{ background: mix({raised},{accent},0.08); }}
        button:focus {{ outline: 2px solid alpha({accent},0.7); outline-offset: 2px; }}
        button:disabled {{ opacity: 0.45; }}
        button.flat, button.quiet, button.icon-button {{ background: transparent; }}
        button.flat:hover, button.quiet:hover, button.icon-button:hover {{ background: alpha({muted},0.1); }}
        button.icon-button {{ padding: 8px; min-height: 18px; min-width: 18px; border-radius: 50%; }}
        button.primary {{ background: {accent}; color: {bg}; font-weight: 600;
                          border-radius: 24px; padding: 10px 22px; }}
        button.primary:hover {{ background: mix({accent},{ink},0.12); }}
        button.primary label, button.primary image {{ color: {bg}; }}
        button.segment {{ background: transparent; border-radius: 22px; padding: 9px 18px; min-width: 60px; }}
        button.segment label {{ color: {muted}; }}
        button.segment:hover {{ background: alpha({muted},0.07); }}
        button.segment:checked {{ background: alpha({accent},0.1); }}
        button.segment:checked label, .active, .active image, .active label {{ color: {accent}; }}
        entry, searchentry {{ background: {panel}; color: {ink}; border: 1px solid transparent;
            border-radius: 22px; min-height: 24px; padding: 8px 16px; box-shadow: none; }}
        entry:focus, searchentry:focus {{ border-color: alpha({accent},0.45); }}
        entry image {{ color: {muted}; }}
        .playlist-entry {{ background: {raised}; border-radius: 24px; min-height: 34px; font-size: 13pt; }}
        textview, textview text {{ background: {raised}; color: {ink}; }}
        textview {{ border: 1px solid alpha({line},0.7); border-radius: 12px; padding: 12px; }}
        textview:focus {{ border-color: alpha({accent},0.5); }}
        list, list row {{ background: transparent; color: {ink}; }}
        list row {{ border-radius: 10px; margin: 2px 0; padding: 10px 12px; }}
        list row image {{ color: {muted}; }}
        list row:hover {{ background: alpha({muted},0.08); }}
        list row:selected {{ background: alpha({accent},0.1); }}
        list row:selected label, list row:selected image {{ color: {accent}; }}
        list row:selected label {{ font-weight: 600; }}
        treeview {{ background: {bg}; color: {ink}; border: none; -GtkTreeView-vertical-separator: 5; }}
        treeview:selected {{ background: alpha({accent},0.1); color: {ink}; }}
        treeview:hover {{ background: alpha({muted},0.045); }}
        treeview header button {{ background: {bg}; color: {muted}; border: none;
            border-bottom: 1px solid alpha({line},0.6); border-radius: 0; padding: 10px 8px; }}
        treeview header button label {{ color: {muted}; font-size: 9pt; font-weight: 500; }}
        flowboxchild {{ border: none; padding: 0; border-radius: 16px; }}
        .card {{ background: transparent; border-radius: 16px; padding: 10px;
                 border: 1px solid transparent; }}
        .card:hover {{ background: alpha({muted},0.06); }}
        button.collection-button {{ background: transparent; padding: 0; border: none; border-radius: 12px; }}
        button.collection-button:hover {{ background: transparent; }}
        .cover {{ background: {raised}; border-radius: 12px; border: none; }}
        .card-title {{ font-size: 11pt; font-weight: 600; }}
        .card-subtitle {{ color: {muted}; font-size: 9.5pt; }}
        .transport {{ background: {raised}; border: 1px solid alpha({line},0.6); border-radius: 22px;
                      padding: 12px 18px 8px; box-shadow: 0 8px 28px alpha(black,0.12); }}
        .transport button {{ background: transparent; padding: 7px; border-radius: 50%; }}
        .transport button:hover {{ background: alpha({muted},0.1); }}
        .transport button.primary {{ background: {accent}; min-width: 26px; min-height: 26px; }}
        .transport-title {{ font-size: 10.5pt; font-weight: 600; }}
        .transport .music-link {{ font-size: 9.5pt; }}
        .transport .transport-title {{ font-size: 10.5pt; font-weight: 600; }}
        .time {{ font-size: 8.5pt; color: {muted}; }}
        .metadata {{ font-size: 10pt; color: {muted}; }}
        progressbar trough {{ background: {line}; border: none; border-radius: 6px; min-height: 4px; }}
        progressbar progress {{ background: {accent}; border: none; border-radius: 6px; min-height: 4px; }}
        expander title {{ padding: 6px 0; }}
        popover, popover.background, menu {{ background: {raised}; color: {ink}; }}
        popover {{ border: 1px solid {line}; border-radius: 16px;
                   box-shadow: 0 8px 22px alpha(black,0.2); }}
        menu {{ border: 1px solid {line}; padding: 6px; border-radius: 12px; }}
        menuitem {{ background: transparent; padding: 9px 12px; border-radius: 8px; }}
        menuitem:hover {{ background: alpha({accent},0.1); }}
        scale trough {{ background: {line}; min-height: 3px; border: none; border-radius: 6px; }}
        scale highlight {{ background: {accent}; border: none; border-radius: 6px; }}
        scale slider {{ background: {accent}; border: none; min-height: 9px; min-width: 9px; box-shadow: none; }}
        .seek-slider slider {{ opacity: 0; }}
        .seek-slider:hover slider, .seek-slider:focus slider {{ opacity: 1; }}
        notebook, notebook header {{ background: {bg}; color: {ink}; border-color: {line}; }}
        notebook header {{ border-width: 0; }}
        notebook tab {{ padding: 11px 15px; border: none; border-radius: 10px; }}
        notebook tab:hover {{ background: alpha({muted},0.07); }}
        notebook tab:checked {{ background: alpha({accent},0.09); box-shadow: none; }}
        notebook tab:checked label {{ color: {accent}; }}
        .settings-tabs header {{ background: {panel}; padding: 12px 8px; }}
        .settings-tabs tab {{ margin: 3px 0; }}
        switch {{ border-radius: 18px; }}
        switch:checked {{ background: {accent}; border-color: {accent}; }}
        switch slider {{ border-radius: 50%; }}
        separator {{ background: alpha({line},0.5); min-height: 1px; min-width: 1px; }}
        paned > separator {{ background: transparent; min-width: 3px; min-height: 3px; }}
        paned > separator:hover {{ background: alpha({accent},0.2); }}
        .error {{ color: {'#ad263d' if light else '#ff9ba9'}; }}
        .status {{ font-size: 9pt; color: {muted}; }}
        spinner {{ color: {accent}; }}
        scrollbar {{ background: transparent; }}
        scrollbar slider {{ background: alpha({muted},0.25); border-radius: 8px; min-width: 4px; border: none; }}
        scrollbar slider:hover {{ background: alpha({muted},0.5); }}
    """, options)


class Theme:
    def __init__(self, changed):
        self.provider = Gtk.CssProvider()
        self.system_light = False
        self.changed = changed
        self.portal = None
        try:
            # Async portal access keeps startup responsive when a portal is absent.
            Gio.DBusProxy.new_for_bus(Gio.BusType.SESSION, Gio.DBusProxyFlags.DO_NOT_LOAD_PROPERTIES,
                None, "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
                "org.freedesktop.portal.Settings", None, self._portal_ready)
        except GLib.Error:
            pass

    def _portal_ready(self, source, result):
        try:
            self.portal = Gio.DBusProxy.new_for_bus_finish(result)
            self.portal.connect("g-signal", self._signal)
            self.portal.call("Read", GLib.Variant("(ss)", ("org.freedesktop.appearance", "color-scheme")),
                Gio.DBusCallFlags.NONE, 1500, None, self._read)
        except GLib.Error:
            pass

    def _read(self, proxy, result):
        try:
            value = proxy.call_finish(result).unpack()[0]
            while isinstance(value, GLib.Variant):
                value = value.unpack()
            self.system_light = value == 2
            self.changed()
        except GLib.Error:
            pass

    def _signal(self, proxy, sender, signal, parameters):
        if signal == "SettingChanged":
            namespace, key, value = parameters.unpack()
            if namespace == "org.freedesktop.appearance" and key == "color-scheme":
                self.system_light = value == 2
                self.changed()

    def apply(self, options):
        light = options["theme"] == "light" or (options["theme"] == "system" and self.system_light)
        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", not light)
        self.provider.load_from_data(css(options, self.system_light).encode())
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), self.provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
