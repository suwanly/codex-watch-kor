"""Deterministic geometry and pagination checks using synthetic agent cycles."""
import unittest
from unittest.mock import patch

from codex_watch_kor.monitor import Agent
from codex_watch_kor.network import routes, slots_for
from codex_watch_kor.ui import render, width


def cycle(count):
    root = Agent('root', last=100)
    members = []
    for i in range(count):
        agent = Agent(
            str(i),
            parent='root' if i < 3 else str(i - 3),
            name=f'W{i:02}',
            summary='한글 요약 ' * 10,
            last=100,
        )
        agent.messages.append((99, agent.id, str((i + 1) % count), 'message', '확인'))
        members.append(agent)
    return root, members


class GraphStress(unittest.TestCase):
    @patch('codex_watch_kor.ui.time.time', return_value=100)
    def test_worker_cycles_and_pages(self, _clock):
        for count in range(1, 16):
            pair = cycle(count)
            for cols, rows in ((78, 23), (79, 24), (110, 34)):
                seen = []
                for page in range((count + 5) // 6):
                    screen = render(pair, cols, rows, page=page, all_links=True, color=False)
                    lines = screen.splitlines()
                    self.assertEqual(len(lines), rows)
                    self.assertTrue(all(width(line) <= cols for line in lines))
                    self.assertIn('q 종료', lines[-1])
                    cards = screen.partition('── ACTIVITY')[0]
                    seen.extend(a.name for a in pair[1] if a.name in cards)
                self.assertCountEqual(seen, [a.name for a in pair[1]])

    def test_complete_graph_preserves_card_interiors(self):
        for count in range(1, 7):
            for cols, box, gap in ((78, 5, 1), (110, 6, 4)):
                slots = slots_for(count, cols, box, gap)
                rects = tuple((i, x, y, n, box) for i, (x, y, n) in enumerate(slots))
                links = tuple((i, j) for i in range(count + 1) for j in range(count + 1))
                paths = routes(rects, links, cols, 33)
                occupied = {(x + i, y + j) for x, y, n in slots for i in range(n) for j in range(box)}
                self.assertEqual(set(paths), set(links))
                for path, _ in paths.values():
                    self.assertTrue(path)
                    self.assertTrue(occupied.isdisjoint(path))
                    self.assertTrue(all(0 <= x < cols and 2 <= y < 33 for x, y in path))

    def test_short_and_narrow(self):
        pair = cycle(15)
        for w, h in ((37, 12), (80, 9)):
            screen = render(pair, w, h, color=False)
            self.assertIn('창을 넓혀', screen)
            self.assertLessEqual(width(screen), w)
        for page in range(15):
            lines = render(pair, 38, 10, color=False, page=page).splitlines()
            self.assertIn(f'W{page:02}', lines[5])
            self.assertTrue(all(width(row) <= 38 for row in lines))
            self.assertIn('q 종료', lines[-1])

    def test_help_pages_are_independent_of_workers(self):
        pair = cycle(15)
        first, second = (render(pair, 38, 10, page=p, color=False, view='help') for p in (0, 1))
        self.assertNotIn('1/15p', first)
        self.assertNotEqual(first.splitlines()[3:-1], second.splitlines()[3:-1])
        self.assertIn('q 종료', second.splitlines()[-1])

    @patch('codex_watch_kor.ui.time.time', return_value=1_800_000_000)
    def test_missing_timestamp_is_not_an_epoch_age(self, _clock):
        root = Agent('root', last=0)
        screen = render((root, []), 38, 10, color=False)
        self.assertIn('—', screen.splitlines()[3])

    def test_cross_page_direction_and_counts(self):
        pair = cycle(7)
        edges = render(pair, 110, 34, view='edges', color=False)
        matrix = render(pair, 110, 34, view='matrix', color=False).splitlines()
        for src, dst in [('W05', 'W06'), ('W06', 'W00')]:
            self.assertRegex(edges, rf'{src} +→ {dst} +×1')
            dest = next(i + 1 for i, line in enumerate(matrix[4:12]) if dst in line)
            row = next(line for line in matrix[4:] if src in line)
            self.assertEqual(row[19 + 4 * (dest - 1)], '●')

    def test_worker_completion_and_resume_keep_the_same_page(self):
        from codex_watch_kor.monitor import groups

        root, workers = cycle(7)
        agents = {a.id: a for a in [root] + workers}
        for i, a in enumerate(workers):
            a.created = i
            a.status = 'running'
        for event in ['task_complete', 'task_started']:
            workers[0].ingest({'type': event}, 200)
            pair = groups(agents)[0]
            self.assertEqual(pair[1][-1].id, '6')
            self.assertIn('W06', render(pair, 110, 34, page=1, color=False).partition('── ACTIVITY')[0])
