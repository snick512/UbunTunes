import unittest

from ubuntunes_player.database import Query
from ubuntunes_player.navigation import History, Location


class NavigationTests(unittest.TestCase):
    def test_back_and_forward_distinguish_editions_of_the_same_named_album(self):
        clean = Location(Query("album", artist="Band", album="Album", album_key="clean", edition="Clean"), "songs")
        explicit = Location(Query("album", artist="Band", album="Album", album_key="explicit", edition="Explicit"), "songs")
        history = History(clean)
        history.visit(explicit)
        self.assertEqual(history.step(-1), clean)
        self.assertEqual(history.step(1), explicit)

    def test_back_forward_restore_filters_collection_and_layout(self):
        library = Location(Query("library", search="rock"), "artists")
        artist = Location(Query("artist", artist="Band & friends"), "albums")
        album = Location(Query("album", artist="Band & friends", album="Debut"), "songs")
        history = History(library)
        history.visit(artist)
        history.visit(album)
        self.assertTrue(history.can_back)
        self.assertFalse(history.can_forward)
        self.assertEqual(history.step(-1), artist)
        self.assertEqual(history.step(-1), library)
        self.assertIsNone(history.step(-1))
        self.assertEqual(history.step(1), artist)
        self.assertEqual(history.step(1), album)
        self.assertIsNone(history.step(1))

    def test_search_updates_do_not_fill_history_and_new_branch_clears_forward(self):
        history = History()
        history.visit(Location(Query("library"), "songs"))
        for search in ("a", "ar", "artist"):
            history.update(Location(Query("library", search=search), "songs"))
        history.visit(Location(Query("album", search="band album", artist="Band", album="Album"), "songs"))
        self.assertEqual(len(history.entries), 3)
        self.assertEqual(history.step(-1).query.search, "artist")
        playlist = Location(Query("playlist", playlist=42), "songs")
        history.visit(playlist)
        self.assertFalse(history.can_forward)
        history.visit(playlist)
        self.assertEqual(len(history.entries), 3)
        self.assertEqual(history.step(-1).query.search, "artist")

    def test_history_is_bounded_and_invalid_moves_leave_it_intact(self):
        history = History(limit=4)
        for index in range(10):
            history.visit(Location(Query("playlist", playlist=index), "songs"))
        self.assertEqual(len(history.entries), 4)
        self.assertEqual(history.position, 3)
        self.assertIsNone(history.step(-2))
        self.assertEqual(history.position, 3)
        for index in (8, 7, 6):
            self.assertEqual(history.step(-1).query.playlist, index)
        self.assertFalse(history.can_back)
