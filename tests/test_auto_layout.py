"""The layout optimizer must improve routing without disturbing repeated frames."""
import unittest

from codex_watch_kor.network import arrange, routes, slots_for


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.center, *slots = slots_for(6, 110, 6, 4)
        self.slots = tuple(slots)

    def paths(self, order, links):
        rects = ((-1, *self.center, 6),) + tuple(
            (i, *self.slots[slot], 6) for i, slot in enumerate(order)
        )
        return [set(path) for path, _ in routes(rects, links, 110, 29).values()]

    def test_root_crossing_is_avoided(self):
        edges = ((-1, 0), (2, 4))
        before = self.paths(range(6), edges)
        self.assertTrue(before[0] & before[1])
        order = arrange(self.slots, tuple((*edge, 5) for edge in edges), self.center, 6)
        after = self.paths(order, edges)
        self.assertFalse(after[0] & after[1])

    def test_peer_pair_moves_off_obstructed_center_row(self):
        links = ((0, 1),)
        before = self.paths(range(6), links)
        order = arrange(self.slots, ((0, 1, 1),), self.center, 6)
        self.assertLess(len(self.paths(order, links)[0]), len(before[0]))

    def test_heavy_parent_edge_gets_short_lane(self):
        edges = tuple((0, i) for i in range(1, 6))
        relations = tuple((i, j, 5 if j == 1 else 1) for i, j in edges)
        order = arrange(self.slots, relations, self.center, 6)
        paths = self.paths(order, edges)
        self.assertEqual(len(paths[0]), min(map(len, paths)))

    def test_repeated_traffic_does_not_reorder_cards(self):
        edges = tuple((i, (i + 1) % 6, 1) for i in range(6))
        order = arrange(self.slots, edges, self.center, 6)
        self.assertEqual(sorted(order), list(range(6)))
        repeated = edges[::-1] + ((1, 0, 1), (3, 4, 1), (4, 4, 1))
        self.assertEqual(order, arrange(self.slots, repeated, self.center, 6))
        self.assertIs(order, arrange(self.slots, edges, self.center, 6))
