"""Geometry checks for the live graph, independent of color and animation."""
import unittest

from codex_watch_kor.monitor import Agent
from codex_watch_kor.network import routes
from codex_watch_kor.ui import render, width


class StraightLines(unittest.TestCase):
    def test_clear_paths_are_straight_and_reversible(self):
        start = ('a', 12, 3, 12, 4)
        for x, y, step, arrows in (
            (30, 3, (1, 0), '▶◀'),
            (12, 12, (0, 1), '▼▲'),
            (19, 12, (1, 1), '↘↖'),
            (5, 12, (-1, 1), '↙↗'),
        ):
            with self.subTest(step=step):
                rects = (start, ('b', x, y, 12, 4))
                paths = routes(rects, (('a', 'b'), ('b', 'a')), 45, 18)
                forward, head = paths['a', 'b']
                back, tail = paths['b', 'a']
                self.assertEqual(forward, back[::-1])
                self.assertEqual(head + tail, arrows)
                steps = {(u - i, v - j) for (i, j), (u, v) in zip(forward, forward[1:])}
                self.assertEqual(steps, {step})

    def test_obstructed_path_avoids_all_cards(self):
        boxes = (('a', 1, 3, 8, 5), ('hub', 15, 3, 8, 5), ('b', 29, 3, 8, 5))
        path, _ = routes(boxes, (('a', 'b'),), 40, 14)['a', 'b']
        self.assertTrue(path)
        for x, y in path:
            self.assertFalse(any(i <= x < i + w and j <= y < j + h for _, i, j, w, h in boxes))

    def test_three_workers_center_the_single_top_card(self):
        workers = [Agent(name, parent='root', name=name) for name in ('A', 'B', 'C')]
        for cols, rows in ((79, 24), (110, 34), (145, 42)):
            with self.subTest(cols=cols):
                screen = render((Agent('root'), workers), cols, rows, color=False)
                top = next(row for row in screen.splitlines() if '╭' in row)
                self.assertEqual(top.count('╭'), 1)
                left = width(top.partition('╭')[0])
                right = cols - width(top.rpartition('╮')[0]) - 1
                self.assertLessEqual(abs(left - right), 1)

    def test_uniform_cards_across_worker_counts(self):
        from codex_watch_kor.network import slots_for

        for cols, rows, heights in (
            (79, 24, (8, 7, 5)), (110, 28, (8, 8, 6)),
            (110, 34, (8, 8, 7)), (110, 36, (8, 8, 8)), (145, 42, (8, 8, 8))
        ):
            expected = (cols - 14) // 3
            for count in range(1, 7):
                with self.subTest(cols=cols, workers=count):
                    box = heights[0 if count <= 2 else 1 if count == 3 else 2]
                    slots = slots_for(count, cols, box, 2)
                    self.assertEqual(len(slots), count + 1)
                    for x, y, size in slots:
                        self.assertEqual(size, expected)
                        self.assertTrue(any(r == y and abs(x + u + size - cols) <= 1
                                            for u, r, _ in slots))
                    agents = [Agent(str(i), parent='root', name=str(i)) for i in range(count)]
                    screen = render((Agent('root'), agents), cols, rows, color=False)
                    lines = screen.splitlines()
                    for i, line in enumerate(lines):
                        if '╭─ ' not in line:
                            continue
                        for part in line.split('╭─ ')[1:]:
                            self.assertEqual(width(part.partition('╮')[0]) + 4, expected)
                        self.assertIn('╰─', lines[i + box - 1])

    def test_tall_cards_wrap_without_displacing_footer(self):
        workers = [Agent(str(i), parent='root', name=f'W{i}') for i in range(6)]
        root = Agent('root', summary='가' * 42 + '본문 끝', model='demo-large')
        screen = render((root, workers), 110, 36, color=False)
        self.assertIn('본문 끝', screen)
        self.assertIn('demo-large', screen)
        self.assertIn('── ACTIVITY', screen.splitlines()[-5])
        self.assertIn('q 종료', screen.splitlines()[-1])
        self.assertTrue(all(width(row) <= 110 for row in screen.splitlines()))

    def test_diagonal_dots_are_mirrored_and_reversible(self):
        from codex_watch_kor.network import stroke
        boxes = (('top', 20, 3, 26, 5), ('left', 4, 12, 26, 5), ('right', 36, 12, 26, 5))
        edges = (('top', 'left'), ('left', 'top'), ('top', 'right'), ('right', 'top'))
        paths = routes(boxes, edges, 66, 20)
        for dst, expected in [('left', '⡠⠊'), ('right', '⠑⢄')]:
            line, _ = paths['top', dst]
            back, _ = paths[dst, 'top']
            self.assertEqual(line, back[::-1])
            self.assertEqual(len(line), 8)
            self.assertEqual([stroke(line, i) for i in range(8)],
                             [stroke(back, i) for i in reversed(range(8))])
            for row in range(8, 12):
                cells = sorted((x, stroke(line, i)) for i, (x, y) in enumerate(line) if y == row)
                self.assertEqual(''.join(c for _, c in cells), expected)
