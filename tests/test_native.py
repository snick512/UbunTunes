from types import SimpleNamespace
import ast
import inspect
from unittest.mock import patch

from ubuntunes_player.config import normalize
from ubuntunes_player.gtk import Gdk, Gio, GLib, Gtk
from ubuntunes_player.mpris import MPRIS, PLAYER, ROOT, XML
from ubuntunes_player.player import Player
from ubuntunes_player.shortcuts import from_event, parse
from ubuntunes_player.theme import css
from ubuntunes_player.ui import Window
from ubuntunes_player.database import Query
from support import Case
from test_player import FakeBackend


class NativeContractTests(Case):
    def test_liking_and_starring_wake_catalog_sync_after_saving_the_mark(self):
        song = self.track()
        seen = []
        def sync():
            saved = self.db.track(song.id)
            seen.append((saved.liked, saved.starred))
        app = SimpleNamespace(db=self.db, player=SimpleNamespace(current=None), relay=SimpleNamespace(sync=sync))
        owner = SimpleNamespace(app=app, refresh=lambda: None)
        for field in ("liked", "starred", "liked"):
            Window.flag(owner, song.id, field)
        self.assertEqual(seen, [(1, 0), (1, 1), (0, 1)])
        self.assertIsNone(app.player.current)
    def test_song_context_menu_queues_the_selection_for_remote_sync_without_playback(self):
        songs = [self.track("remote"+str(index)) for index in range(2)]
        queued, statuses, errors, actions = [], [], [], {}
        relay = SimpleNamespace(queue_tracks=lambda ids: (queued.append(ids) or len(ids)))
        app = SimpleNamespace(db=self.db, settings=SimpleNamespace(data={"relay_enabled": True}), relay=relay)
        owner = SimpleNamespace(app=app, query=Query("library"),
            _selected=lambda: [(song.id, index) for index, song in enumerate(songs)],
            menu_item=lambda menu, label, callback: actions.update({label: callback}),
            popup=lambda *args: None, status=statuses.append, error=errors.append)
        owner.sync_remote_tracks = lambda ids: Window.sync_remote_tracks(owner, ids)
        class Menu:
            def append(self, item):
                pass
        fake_gtk = SimpleNamespace(Menu=Menu, SeparatorMenuItem=lambda: None,
            MenuItem=lambda **kwargs: SimpleNamespace(set_submenu=lambda menu: None))
        with patch("ubuntunes_player.ui.Gtk", fake_gtk):
            self.assertTrue(Window._track_context(owner, None, None))
        actions["Sync to remote server"]()
        self.assertEqual(queued, [[song.id for song in songs]])
        self.assertEqual(errors, [])
        self.assertIn("2 songs", statuses[-1])

    def test_manual_sync_opens_remote_settings_when_not_enabled(self):
        opened, statuses = [], []
        owner = SimpleNamespace(app=SimpleNamespace(relay=None, settings=SimpleNamespace(data={"relay_enabled": False})),
            open_settings=opened.append, status=statuses.append)
        Window.sync_remote_tracks(owner, [1])
        self.assertEqual(opened, ["Remote"])
        self.assertIn("Enable remote library sync", statuses[0])

    def test_relay_player_opens_its_own_server_including_a_url_prefix(self):
        from ubuntunes_player.preferences import Preferences
        opened = []
        owner = SimpleNamespace(app=SimpleNamespace(settings=SimpleNamespace(data={
            "relay_url": "https://music.example.test/ubuntunes", "relay_web_url": "https://old-player.example.test"})),
            apply=lambda: True, player_window=SimpleNamespace(open_uri=opened.append))
        Preferences.open_relay_web(owner)
        self.assertEqual(opened, ["https://music.example.test/ubuntunes/"])

    def test_playing_links_open_the_artist_and_exact_album_without_changing_playback(self):
        track = self.track("Title <& friends>", artist="Guest artist", album_artist="Album artist", album="Album")
        opened = []
        player = SimpleNamespace(current=track, ids=[track.id], state="Paused")
        owner = SimpleNamespace(app=SimpleNamespace(player=player),
            _open_collection=lambda *args, **kwargs: opened.append((args, kwargs)))
        owner.open_track_collection = lambda song, kind: Window.open_track_collection(owner, song, kind)
        self.assertTrue(Window._now_playing_link(owner, None, "ubuntunes:artist", "artist"))
        self.assertEqual(opened[-1], (("artist", track.artist), {}))
        self.assertTrue(Window._now_playing_link(owner, None, "ubuntunes:album", "album"))
        self.assertEqual(opened[-1][0], ("album", "Album artist", track.album))
        self.assertEqual(opened[-1][1]["album_key"], Query.for_album(track).album_key)
        self.assertEqual((player.ids, player.state), ([track.id], "Paused"))
        owner.app.player.current = None
        Window._now_playing_link(owner, None, "ubuntunes:album", "album")
        self.assertEqual(len(opened), 2)

    def test_floating_title_markup_is_plain_escaped_and_names_its_album_destination(self):
        markup = []
        label = SimpleNamespace(set_markup=markup.append)
        with patch("ubuntunes_player.ui.accessible") as accessible:
            Window._set_music_link(label, "album", 'Song <& "friends">', destination="Exact album")
        self.assertIn('href="ubuntunes:album"', markup[0])
        self.assertIn('underline="none"', markup[0])
        self.assertIn("Song &lt;&amp; &quot;friends&quot;&gt;", markup[0])
        accessible.assert_called_once_with(label, "Go to album: Exact album")

    def test_dialog_state_does_not_overwrite_native_gtk_fields(self):
        from ubuntunes_player.preferences import Preferences
        from ubuntunes_player.help import Help
        from ubuntunes_player.metadata_ui import MetadataEditor
        # This catches Gtk.Dialog.window collisions even without display access.
        native_fields = set()
        for base in Gtk.Dialog.__mro__:
            info = getattr(base, "__info__", None)
            if info and hasattr(info, "get_fields"):
                native_fields.update(field.get_name() for field in info.get_fields())
        self.assertIn("window", native_fields)
        for dialog in (Preferences, Help, MetadataEditor):
            tree = ast.parse(inspect.getsource(dialog))
            assigned = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
                and isinstance(node.ctx, ast.Store) and isinstance(node.value, ast.Name)
                and node.value.id == "self"}
            self.assertFalse(assigned & native_fields, f"{dialog.__name__} overwrites GTK fields: {assigned & native_fields}")

    def test_all_styles_parse_without_a_display(self):
        for theme in ("dark", "light"):
            for accent in ("green", "purple", "blue", "pink", "red", "orange"):
                provider = Gtk.CssProvider()
                provider.load_from_data(css(normalize({"theme": theme, "accent": accent})).encode())

    def test_translated_shortcuts_preserve_shift_letters_and_question(self):
        event = lambda key, state=0: SimpleNamespace(keyval=key, state=state)
        self.assertEqual(from_event(event(Gdk.KEY_question, Gdk.ModifierType.SHIFT_MASK)), parse("<Shift>question"))
        self.assertEqual(from_event(event(Gdk.KEY_slash, Gdk.ModifierType.SHIFT_MASK)), parse("<Shift>question"))
        mods = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
        self.assertEqual(from_event(event(Gdk.KEY_R, mods)), parse("<Control><Shift>r"))
        self.assertIsNone(from_event(event(Gdk.KEY_Shift_L)))

    def test_mpris_metadata_signatures_and_stale_set_position(self):
        node = Gio.DBusNodeInfo.new_for_xml(XML)
        self.assertEqual([i.name for i in node.interfaces], [ROOT, PLAYER])
        song = self.track(artist="Artist", album="Album")
        player = Player(self.db, self.settings, FakeBackend())
        self.addCleanup(player.close)
        player.play_collection([song.id])
        mpris = object.__new__(MPRIS)
        mpris.app = SimpleNamespace(player=player, settings=self.settings)
        metadata = mpris.metadata()
        self.assertEqual(metadata["xesam:title"].unpack(), song.title)
        self.assertEqual(metadata["mpris:length"].unpack(), 1000000)
        info = node.interfaces[1]
        properties = mpris.properties(PLAYER)
        self.assertEqual(mpris.properties(ROOT)["Identity"].unpack(), "UbunTunes")
        self.assertEqual(mpris.properties(ROOT)["DesktopEntry"].unpack(), "io.github.ubuntunes.Player")
        for prop in info.properties:
            self.assertEqual(properties[prop.name].get_type_string(), prop.signature)
        invocation = SimpleNamespace(return_value=lambda value: None)
        mpris._call(None, None, None, PLAYER, "SetPosition",
            GLib.Variant("(ox)", ("/stale/track", 500000)), invocation)
        self.assertEqual(player.position_ms, 0)
        mpris._call(None, None, None, PLAYER, "SetPosition",
            GLib.Variant("(ox)", (mpris.track_path(), 500000)), invocation)
        self.assertEqual(player.position_ms, 500)

    def test_mpris_previous_uses_shuffle_playback_order_even_at_queue_row_zero(self):
        songs = [self.track(str(index)) for index in range(2)]
        player = Player(self.db, self.settings, FakeBackend())
        self.addCleanup(player.close)
        player.shuffle(True)
        player.play_collection([song.id for song in songs], 1)
        mpris = object.__new__(MPRIS)
        mpris.app = SimpleNamespace(player=player, settings=self.settings, activate=lambda: None, quit=lambda: None)
        self.assertFalse(mpris.properties(PLAYER)["CanGoPrevious"].unpack())
        player.next()
        self.assertEqual(player.index, 0)
        self.assertTrue(mpris.properties(PLAYER)["CanGoPrevious"].unpack())
        player.pause()
        invocation = SimpleNamespace(return_value=lambda value: None)
        mpris._call(None, None, None, PLAYER, "Previous", GLib.Variant("()", ()), invocation)
        self.assertEqual(player.current.id, songs[1].id)
        self.assertEqual(player.state, "Paused")
        mpris._call(None, None, None, PLAYER, "Next", GLib.Variant("()", ()), invocation)
        self.assertEqual(player.current.id, songs[0].id)
        self.assertEqual(player.state, "Paused")
