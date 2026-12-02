"""MPRIS 2 desktop media controls using the existing GLib session bus."""
from pathlib import Path

from .gtk import Gio, GLib
from . import APP_ID, APP_NAME

PATH = "/org/mpris/MediaPlayer2"
ROOT = "org.mpris.MediaPlayer2"
PLAYER = ROOT+".Player"
XML = """<node>
<interface name="org.mpris.MediaPlayer2">
 <method name="Raise"/><method name="Quit"/>
 <property name="CanQuit" type="b" access="read"/>
 <property name="CanRaise" type="b" access="read"/>
 <property name="HasTrackList" type="b" access="read"/>
 <property name="Identity" type="s" access="read"/>
 <property name="DesktopEntry" type="s" access="read"/>
 <property name="SupportedUriSchemes" type="as" access="read"/>
 <property name="SupportedMimeTypes" type="as" access="read"/>
</interface>
<interface name="org.mpris.MediaPlayer2.Player">
 <method name="Next"/><method name="Previous"/><method name="Pause"/>
 <method name="PlayPause"/><method name="Stop"/><method name="Play"/>
 <method name="Seek"><arg name="Offset" type="x" direction="in"/></method>
 <method name="SetPosition"><arg name="TrackId" type="o" direction="in"/>
 <arg name="Position" type="x" direction="in"/></method>
 <method name="OpenUri"><arg name="Uri" type="s" direction="in"/></method>
 <signal name="Seeked"><arg name="Position" type="x"/></signal>
 <property name="PlaybackStatus" type="s" access="read"/>
 <property name="LoopStatus" type="s" access="readwrite"/>
 <property name="Rate" type="d" access="readwrite"/>
 <property name="Shuffle" type="b" access="readwrite"/>
 <property name="Metadata" type="a{sv}" access="read"/>
 <property name="Volume" type="d" access="readwrite"/>
 <property name="Position" type="x" access="read"/>
 <property name="MinimumRate" type="d" access="read"/>
 <property name="MaximumRate" type="d" access="read"/>
 <property name="CanGoNext" type="b" access="read"/>
 <property name="CanGoPrevious" type="b" access="read"/>
 <property name="CanPlay" type="b" access="read"/>
 <property name="CanPause" type="b" access="read"/>
 <property name="CanSeek" type="b" access="read"/>
 <property name="CanControl" type="b" access="read"/>
</interface></node>"""


class MPRIS:
    def __init__(self, app):
        self.app = app
        self.connection = None
        self.registrations = []
        self.info = Gio.DBusNodeInfo.new_for_xml(XML)
        self.owner = Gio.bus_own_name(Gio.BusType.SESSION, ROOT+".ubuntunes", Gio.BusNameOwnerFlags.NONE,
                                      self._acquired, None, None)

    def _acquired(self, connection, name):
        if self.app.closing:
            return
        self.connection = connection
        for interface in self.info.interfaces:
            self.registrations.append(connection.register_object(PATH, interface, self._call, self._get, self._set))

    def track_path(self):
        track = self.app.player.current
        return f"{PATH}/track/{track.id}" if track else "/org/mpris/MediaPlayer2/TrackList/NoTrack"

    def metadata(self):
        track = self.app.player.current
        if track is None:
            return {}
        result = {"mpris:trackid": GLib.Variant("o", self.track_path()),
            "mpris:length": GLib.Variant("x", self.app.player.duration_ms*1000),
            "xesam:title": GLib.Variant("s", track.title),
            "xesam:artist": GLib.Variant("as", [track.artist]),
            "xesam:albumArtist": GLib.Variant("as", [track.album_artist]),
            "xesam:album": GLib.Variant("s", track.album),
            "xesam:url": GLib.Variant("s", Path(track.path).as_uri()),
            "xesam:trackNumber": GLib.Variant("i", track.track_no),
            "xesam:discNumber": GLib.Variant("i", track.disc_no)}
        if track.art_path and Path(track.art_path).is_file():
            result["mpris:artUrl"] = GLib.Variant("s", Path(track.art_path).as_uri())
        return result

    def properties(self, interface):
        if interface == ROOT:
            return {"CanQuit": GLib.Variant("b", True), "CanRaise": GLib.Variant("b", True),
                "HasTrackList": GLib.Variant("b", False), "Identity": GLib.Variant("s", APP_NAME),
                "DesktopEntry": GLib.Variant("s", APP_ID),
                "SupportedUriSchemes": GLib.Variant("as", []), "SupportedMimeTypes": GLib.Variant("as", [])}
        player = self.app.player
        options = self.app.settings.data
        can_next = bool(player.ids) and (player.index < len(player.ids)-1 or options["repeat"] == "all" or options["shuffle"])
        return {"PlaybackStatus": GLib.Variant("s", player.state),
            "LoopStatus": GLib.Variant("s", {"off": "None", "all": "Playlist", "one": "Track"}[options["repeat"]]),
            "Rate": GLib.Variant("d", 1.0), "Shuffle": GLib.Variant("b", options["shuffle"]),
            "Metadata": GLib.Variant("a{sv}", self.metadata()), "Volume": GLib.Variant("d", float(options["volume"])),
            "Position": GLib.Variant("x", player.position_ms*1000),
            "MinimumRate": GLib.Variant("d", 1.0), "MaximumRate": GLib.Variant("d", 1.0),
            "CanGoNext": GLib.Variant("b", can_next), "CanGoPrevious": GLib.Variant("b", player.can_previous),
            "CanPlay": GLib.Variant("b", bool(player.ids)), "CanPause": GLib.Variant("b", player.loaded),
            "CanSeek": GLib.Variant("b", player.loaded and player.duration_ms > 0), "CanControl": GLib.Variant("b", True)}

    def _get(self, connection, sender, path, interface, name):
        return self.properties(interface).get(name)

    def _set(self, connection, sender, path, interface, name, value):
        player = self.app.player
        value = value.unpack()
        if name == "Volume":
            player.volume(value)
        elif name == "Shuffle":
            player.shuffle(value)
        elif name == "LoopStatus" and value in ("None", "Playlist", "Track"):
            player.repeat({"None": "off", "Playlist": "all", "Track": "one"}[value])
        elif name == "Rate":
            return value == 1.0
        else:
            return False
        return True

    def _skip(self, forward):
        player = self.app.player
        state = player.state
        (player.next if forward else player.previous)()
        if state == "Paused":
            player.backend.pause()
        elif state == "Stopped":
            player.stop()

    def _call(self, connection, sender, path, interface, method, parameters, invocation):
        player = self.app.player
        values = parameters.unpack()
        if method == "OpenUri":
            invocation.return_dbus_error("org.mpris.MediaPlayer2.Error.NotSupported", "Open music folders in Settings and scan explicitly.")
            return
        if method == "SetPosition":
            track_id, position = values
            if player.loaded and track_id == self.track_path() and 0 <= position <= player.duration_ms*1000:
                player.seek(position//1000)
        elif method == "Seek":
            target = player.position_ms+values[0]//1000
            if target > player.duration_ms:
                self._skip(True)
            else:
                player.seek(target)
        else:
            callbacks = {"Raise": self.app.activate, "Quit": self.app.quit,
                "Next": lambda: self._skip(True), "Previous": lambda: self._skip(False), "Pause": player.pause,
                "PlayPause": player.toggle, "Stop": player.stop, "Play": player.play}
            callback = callbacks.get(method)
            if callback:
                callback()
        invocation.return_value(None)

    def changed(self, kind=None, value=None):
        if self.connection:
            if kind == "seeked":
                self.connection.emit_signal(None, PATH, PLAYER, "Seeked", GLib.Variant("(x)", (int(value)*1000,)))
            changed = self.properties(PLAYER)
            changed.pop("Position")  # MPRIS forbids PropertiesChanged for Position.
            self.connection.emit_signal(None, PATH, "org.freedesktop.DBus.Properties", "PropertiesChanged",
                                        GLib.Variant("(sa{sv}as)", (PLAYER, changed, [])))

    def close(self):
        if self.connection:
            for registration in self.registrations:
                self.connection.unregister_object(registration)
        Gio.bus_unown_name(self.owner)
        self.connection = None
