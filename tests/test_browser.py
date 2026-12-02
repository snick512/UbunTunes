from ubuntunes_player.browser import PageCursor, read_page
from ubuntunes_player.database import Query, Track
from support import Case


class BrowserTests(Case):
    def setUp(self):
        super().setUp()
        self.ids = []
        for index in range(337):
            self.ids.append(self.db.upsert(Track(path=str(self.root / f"track-{index}.flac"),
                title=f"Song {index:04}", artist=f"Artist {index//4:03}", album=f"Album {index//4:03}")))

    def test_continuous_song_and_collection_pages_have_no_missing_or_duplicate_items(self):
        for mode, limit in (("songs", 100), ("artists", 20), ("albums", 20)):
            cursor = PageCursor()
            received = []
            totals = []
            for _ in range(30):
                request = cursor.begin()
                if request is None:
                    break
                page = read_page(self.paths.database, Query(), mode, limit, request.offset,
                                 include_total=request.offset == 0)
                totals.append(page.total)
                received.extend(page.items)
                self.assertTrue(cursor.finish(request, len(page.items), page.has_more))
            self.assertFalse(cursor.has_more)
            self.assertEqual(totals[0], 337)
            self.assertTrue(all(total is None for total in totals[1:]))
            if mode == "songs":
                self.assertEqual([track.id for track in received], self.db.ids(Query()))
            else:
                self.assertEqual(len(received), 85)
                self.assertEqual(len({(item["artist"], item["album"]) for item in received}), 85)

    def test_filtered_queue_keeps_original_positions_across_pages(self):
        queue = [self.ids[1], self.ids[2], self.ids[1], self.ids[40], self.ids[3]]
        self.db.queue_save(queue, 0)
        query = Query("queue", search="Artist 000")
        first = read_page(self.paths.database, query, "songs", 2)
        second = read_page(self.paths.database, query, "songs", 2, 2, False)
        self.assertEqual(first.positions+second.positions, [0, 1, 2, 4])
        self.assertEqual([track.id for track in first.items+second.items], [queue[i] for i in (0, 1, 2, 4)])
        self.assertTrue(first.has_more)
        self.assertFalse(second.has_more)

    def test_navigation_ignores_stale_pages_and_does_not_overlap_rendering(self):
        cursor = PageCursor()
        old = cursor.begin()
        self.assertIsNone(cursor.begin(), "Scrolling while a page renders must not request it twice")
        cursor.reset()
        current = cursor.begin()
        self.assertFalse(cursor.finish(old, 100, True))
        cursor.fail(old)
        self.assertTrue(cursor.busy)
        self.assertEqual(cursor.offset, 0)
        self.assertTrue(cursor.finish(current, 100, True))
        following = cursor.begin()
        self.assertEqual(following.offset, 100)
        self.assertFalse(cursor.finish(current, 100, True), "Duplicate completion must not skip rows")
        self.assertTrue(cursor.finish(following, 20, False))
        self.assertEqual(cursor.offset, 120)
        self.assertIsNone(cursor.begin())

    def test_empty_failed_and_exact_boundary_queries_do_not_loop(self):
        empty = read_page(self.paths.database, Query(search="no matching metadata"), "songs", 100)
        self.assertFalse(empty.has_more)
        self.assertEqual(empty.items, [])
        self.db.queue_save(self.ids[:100], 0)
        exact = read_page(self.paths.database, Query("queue"), "songs", 100)
        self.assertEqual(len(exact.items), 100)
        self.assertFalse(exact.has_more)
        cursor = PageCursor()
        request = cursor.begin()
        cursor.fail(request)
        self.assertIsNone(cursor.begin(), "A failed page must not retry forever on layout events")
        cursor.reset()
        self.assertIsNotNone(cursor.begin())
