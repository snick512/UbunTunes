import random
import unittest

from ubuntunes_player.shuffle import HISTORY_LIMIT, RealShuffle


class RealShuffleTests(unittest.TestCase):
    def test_custom_recent_memory_and_live_resize_keep_full_round_exclusions(self):
        shuffle = RealShuffle(range(20), rng=random.Random(4), history_limit=7)
        self.assertEqual(list(shuffle.recent), list(range(13, 20)))
        for identity in range(50):
            shuffle.note_play(identity)
        played = set(shuffle.played)
        shuffle.set_history_limit(3)
        self.assertEqual(list(shuffle.recent), [47, 48, 49])
        self.assertEqual(shuffle.played, played)
        self.assertEqual(shuffle.order(range(51)), [50])
        shuffle.set_history_limit(250)
        self.assertEqual(list(shuffle.recent), [47, 48, 49])
        self.assertEqual(shuffle.recent.maxlen, 250)
        self.assertEqual(shuffle.played, played)

    def test_full_round_larger_than_recent_history_never_repeats(self):
        tracks = list(range(1, 1201))
        shuffle = RealShuffle(rng=random.Random(17))
        heard = []
        for _ in tracks:
            ordered = shuffle.order(tracks)
            self.assertTrue(ordered)
            track = ordered[0]
            self.assertNotIn(track, heard)
            heard.append(track)
            shuffle.note_play(track)
        self.assertEqual(set(heard), set(tracks))
        self.assertEqual(len(shuffle.played), len(tracks))
        self.assertEqual(list(shuffle.recent), heard[-HISTORY_LIMIT:])
        self.assertEqual(shuffle.order(tracks), [])

    def test_recent_100_are_deferred_until_fresh_songs_are_used(self):
        shuffle = RealShuffle(range(1, 101), rng=random.Random(2))
        tracks = list(range(1, 121))
        order = shuffle.order(tracks)
        self.assertEqual(set(order[:20]), set(range(101, 121)))
        self.assertEqual(set(order[20:]), set(range(1, 101)))
        small = RealShuffle([1, 2, 3, 1, 2])
        self.assertEqual(set(small.order([1, 2, 3])), {1, 2, 3})

    def test_duplicates_queue_changes_and_subsets_keep_song_exclusions(self):
        shuffle = RealShuffle(rng=random.Random(3))
        shuffle.note_play(10)
        shuffle.note_play(20)
        self.assertEqual(shuffle.order([20, 10, 30, 30]), [30])
        self.assertEqual(shuffle.order([10, 20]), [])
        self.assertEqual(shuffle.order([40, 20, 40]), [40])

    def test_new_round_waits_for_exhaustion_and_avoids_immediate_repeat(self):
        shuffle = RealShuffle(rng=random.Random(1))
        for track in (1, 2, 3, 999):
            shuffle.note_play(track)
        self.assertEqual(shuffle.order([1, 2, 3]), [])
        order = shuffle.order([1, 2, 3], restart=True, current=3)
        self.assertEqual(set(order), {1, 2, 3})
        self.assertEqual(order[-1], 3)
        self.assertEqual(shuffle.played, {999})
        shuffle.note_play(1)
        self.assertNotIn(1, shuffle.order([1, 2, 3], restart=True))

    def test_small_queue_fallback_is_random_and_favors_older_plays(self):
        shuffle = RealShuffle(range(1, 101), rng=random.Random(9))
        draws = [shuffle.order(range(1, 101))[0] for _ in range(1000)]
        self.assertGreater(len(set(draws)), 20)
        self.assertGreater(sum(track <= 25 for track in draws), sum(track > 75 for track in draws))

    def test_clear_drops_history_but_retains_current_song(self):
        shuffle = RealShuffle([3, 2, 1])
        shuffle.note_play(8)
        shuffle.clear(current=8)
        self.assertEqual(list(shuffle.recent), [])
        self.assertEqual(shuffle.played, {8})
        self.assertEqual(set(shuffle.order([1, 2, 8])), {1, 2})
