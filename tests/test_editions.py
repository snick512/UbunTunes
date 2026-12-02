from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from ubuntunes_player.browser import PageCursor, read_page
from ubuntunes_player.database import Database, Query, Track
from ubuntunes_player.editions import album_folder, disc_number
from support import Case


class AlbumEditionTests(Case):
    def release(self, folder, count=11, album="City of Evil", artist="Avenged Sevenfold", **metadata):
        tracks = []
        for number in range(1, count+1):
            values = dict(path=str(self.root / "music" / folder / f"{number:02}.flac"),
                title=f"Song {number:02}", artist=artist, album_artist=artist, album=album,
                track_no=number, year=2005, filetype="FLAC")
            values.update(metadata)
            tracks.append(self.db.track(self.db.upsert(Track(**values))))
        return tracks

    def test_clean_and_explicit_albums_with_identical_tags_open_separately(self):
        clean = self.release("(2005) Avenged Sevenfold - City of Evil (Non-PA Version) [16Bit-44.1kHz]")
        explicit = self.release("(2005) Avenged Sevenfold - City of Evil (PA Version) [16Bit-44.1kHz]")
        albums = self.db.collections(False, "avenged sevenfold")
        self.assertEqual(len(albums), 2)
        self.assertEqual([album["count"] for album in albums], [11, 11])
        self.assertEqual(len({album["album_key"] for album in albums}), 2)
        self.assertTrue(any("Non-PA Version" in album["edition"] for album in albums))
        self.assertTrue(any(album["edition"].startswith("PA Version") for album in albums))
        for tracks in (clean, explicit):
            query = Query.for_album(tracks[0])
            self.assertEqual(self.db.ids(query), [track.id for track in tracks])
            self.assertEqual(self.db.count(query), 11)
            self.assertIn(query.album_key, {album["album_key"] for album in albums})

    def test_deluxe_album_and_search_results_keep_the_entire_selected_edition(self):
        standard = self.release("The Stage", 11, album="The Stage")
        deluxe = self.release("The Stage (Deluxe Edition)", 22, album="The Stage")
        unique = replace(deluxe[0], title="Exclusive bonus performance")
        self.db.upsert(unique)
        albums = self.db.collections(False, search="Exclusive bonus")
        self.assertEqual(len(albums), 1)
        self.assertEqual(albums[0]["count"], 22)
        self.assertIn("Deluxe Edition", albums[0]["edition"])
        self.assertEqual(set(self.db.ids(Query.for_album(unique))), {track.id for track in deluxe})
        self.assertEqual(len(self.db.ids(Query.for_album(standard[0]))), 11)

    def test_release_ids_group_discs_and_distinguish_other_releases(self):
        release_id = "00000000-1111-2222-3333-444444444444"
        first = self.release("First source", 2, mbid=release_id)
        second = self.release("Other source", 3, mbid=release_id, disc_no=2)
        other = self.release("Other pressing", 2, mbid="00000001-1111-2222-3333-444444444444")
        albums = self.db.collections(False)
        self.assertEqual(sorted(album["count"] for album in albums), [2, 5])
        self.assertEqual(self.db.ids(Query.for_album(first[0])), [t.id for t in first+second])
        self.assertNotEqual(Query.for_album(first[0]).album_key, Query.for_album(other[0]).album_key)

    def test_disc_folders_stay_one_edition_and_sort_in_disc_order_without_tags(self):
        first = self.release("City of Evil/Disc 1", 2)
        second = self.release("City of Evil/CD02", 2)
        self.assertEqual(album_folder(first[0].path), album_folder(second[0].path))
        self.assertEqual(disc_number(second[0].path, 0), 2)
        self.assertEqual(disc_number(second[0].path, 3), 3)
        self.assertEqual(len(self.db.collections(False)), 1)
        self.assertEqual(self.db.ids(Query.for_album(second[0])), [t.id for t in first+second])
        self.assertEqual(Query.for_album(first[0]).album_key, Query.for_album(second[0]).album_key)

    def test_album_artist_groups_guest_performers_and_case_variations(self):
        one = self.release("Compilation", 1, album="Shared Album", artist="Guest One", album_artist="Björk")[0]
        two = self.release("Compilation", 1, album=" shared album ", artist="Guest Two", album_artist="BJÖRK",
                           path=str(self.root / "music/Compilation/02.flac"), track_no=2)[0]
        unrelated = self.release("Compilation", 1, album="Shared Album", artist="Other band",
                                 path=str(self.root / "music/Compilation/other.flac"))[0]
        albums = self.db.collections(False, artist="Guest One")
        self.assertEqual(len(albums), 1)
        self.assertEqual(albums[0]["count"], 2)
        self.assertEqual(albums[0]["artist"], "Björk")
        self.assertEqual(self.db.ids(Query.for_album(one)), [one.id, two.id])
        self.assertEqual(self.db.ids(Query("artist", artist="björk")), [one.id, two.id])
        self.assertNotEqual(Query.for_album(one).album_key, Query.for_album(unrelated).album_key)

    def test_cover_updates_do_not_leak_into_another_edition(self):
        clean = self.release("City of Evil (Clean)", 2)
        explicit = self.release("City of Evil (Explicit)", 2)
        self.assertEqual(self.db.set_art(clean[0], "/clean-cover.png"), 2)
        self.assertTrue(all(self.db.track(t.id).art_path == "/clean-cover.png" for t in clean))
        self.assertTrue(all(self.db.track(t.id).art_path == "" for t in explicit))
        self.assertEqual(self.db.set_art(explicit[0], "/explicit-cover.png"), 2)

    def test_edition_identity_needs_no_rescan_or_mounted_music_drive(self):
        tracks = self.release("Disconnected drive/City of Evil (Explicit)", 2)
        self.assertFalse(Path(tracks[0].path).exists())
        original = Query.for_album(tracks[0])
        with patch.object(Path, "stat", side_effect=AssertionError("Album browsing must not probe music disks")):
            with Database(self.paths.database) as reopened:
                self.assertEqual(Query.for_album(reopened.track(tracks[0].id)), original)
                self.assertEqual(reopened.ids(original), [track.id for track in tracks])
                self.assertEqual(reopened.collections(False)[0]["album_key"], original.album_key)

    def test_metadata_updates_regroup_without_changing_ids_favorites_or_queue(self):
        tracks = self.release("City of Evil", 2)
        self.db.flag(tracks[0].id, "liked")
        self.db.queue_save([track.id for track in tracks], 0)
        self.db.shuffle_played(tracks[0].id)
        changed = replace(tracks[0], album="Different album")
        self.assertEqual(self.db.upsert(changed), tracks[0].id)
        self.assertEqual(self.db.track(changed.id).liked, 1)
        self.assertEqual(self.db.queue(), [track.id for track in tracks])
        self.assertEqual(self.db.shuffle_history()[0]["track_id"], changed.id)
        self.assertEqual(len(self.db.collections(False)), 2)
        self.assertEqual(self.db.ids(Query.for_album(changed)), [changed.id])
        self.assertEqual(self.db.ids(Query.for_album(tracks[1])), [tracks[1].id])

    def test_edition_pagination_and_card_queries_do_not_duplicate_or_mix_releases(self):
        for index in range(55):
            self.release(f"City of Evil (Edition {index:02})", 2)
        cursor = PageCursor()
        albums = []
        while request := cursor.begin():
            page = read_page(self.paths.database, Query("artist", artist="Avenged Sevenfold"), "albums",
                             20, request.offset, include_total=request.offset == 0)
            albums.extend(page.items)
            cursor.finish(request, len(page.items), page.has_more)
        self.assertEqual(len(albums), 55)
        self.assertEqual(len({album["album_key"] for album in albums}), 55)
        for album in albums:
            query = Query.for_album(self.db.track(album["track_id"]))
            self.assertEqual(query.album_key, album["album_key"])
            self.assertEqual(self.db.count(query), album["count"])
