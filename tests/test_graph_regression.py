"""Graph regressions for paged layouts and terminal cell boundaries."""
import unittest
from unittest.mock import patch

from codex_watch_kor.monitor import Agent
from codex_watch_kor.network import routes, slots_for
from codex_watch_kor.ui import render, split, width, worker_limit


class GraphRegression(unittest.TestCase):
    def test_tall_and_compact_routes_avoid_every_card_and_footer(self):
        for cols, height, gap, top in [(78, 5, 1, 3), (79, 5, 2, 2), (110, 7, 2, 3), (120, 8, 4, 3)]:
            for count in range(1, 7):
                slots = slots_for(count, cols, height, gap, top)
                rects = tuple((i, *slot, height) for i, slot in enumerate(slots))
                end = max(y + height for _, y, _ in slots) + (2 if count <= 3 else 0)
                links = tuple((i, j) for i in range(count + 1) for j in range(count + 1))
                paths = routes(rects, links, cols, end)
                self.assertEqual(set(paths), set(links))
                for path, _ in paths.values():
                    self.assertTrue(path)
                    for x, y in path:
                        self.assertTrue(0 <= x < cols and 2 <= y < end)
                        self.assertFalse(any(u <= x < u + n and v <= y < v + height for u, v, n in slots))

    def test_last_page_uses_space_for_the_visible_workers(self):
        members = [Agent(str(i), parent='root', name=f'worker{i}') for i in range(7)]
        pair = Agent('root'), members
        for page, height in [(0, 5), (1, 8)]:
            screen = render(pair, 78, 23, color=False, page=page)
            rows = screen.splitlines()
            top = next(i for i, line in enumerate(rows) if '╭─ ' in line)
            self.assertIn('╰─', rows[top + height - 1])
            self.assertIn('── ACTIVITY', screen)
            self.assertIn('q 종료', rows[-1])

    def test_worker_limit_matches_rows_and_page_selection(self):
        pair = Agent('root'), [Agent(str(i), parent='root', name=f'W{i:02}') for i in range(40)]
        for view, cols, rows in [
            ('graph', 60, 14),
            ('list', 80, 19),
            ('graph', 110, 36),
            ('list', 90, 100),
        ]:
            limit = worker_limit(cols, rows, view)
            screen = render(pair, cols, rows, color=False, page=1, view=view)
            self.assertIn(f'W{limit:02}', screen)
            self.assertNotIn(f'W{limit-1:02}', screen)

    def test_minimum_width_root_and_alert_timestamp(self):
        a = Agent('a', parent='root', name='worker', status='running')
        for t in [95, 96, 97]:
            a.ingest(dict(type='exec_command_end', command='pytest', exit_code=1), t)
        with patch('codex_watch_kor.ui.time.time', return_value=100):
            for cols in (38, 39, 60):
                rows = render((Agent('r'), [a]), cols, 12, color=False).splitlines()
                self.assertIn('orchestrator', rows[3])
                self.assertIn('실패', rows[5])
                self.assertIn('×3', rows[5])
                self.assertIn('3s', rows[5])

    def test_clusters_keep_their_terminal_boundaries(self):
        for cluster, cells in [('⭐️', 2), ('⚙️', 2), ('👍🏼', 2), ('갑', 2), ('e\u0301', 1)]:
            with self.subTest(cluster=cluster):
                self.assertEqual(width(cluster), cells)
                self.assertEqual(split(cluster + '!', cells), (cluster, '!'))
                self.assertEqual(split('a' + cluster, cells), ('a', cluster))
