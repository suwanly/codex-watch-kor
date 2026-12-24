import tempfile
import unittest
from pathlib import Path

from codex_watch_kor.demo import populate, tick
from codex_watch_kor.monitor import Agent, Monitor, groups
from codex_watch_kor.network import exchanges, routes, writes
from codex_watch_kor.ui import render, width
from codex_watch_kor.__main__ import VIEWS


class NetworkTests(unittest.TestCase):
    def test_reciprocal_messages_and_receipts(self):
        a = Agent('a', path='/root')
        b = Agent('b', parent='a', path='/root/worker')
        a.messages.extend(
            [
                (1, 'a', 'worker', 'spawn', ''),
                (3, 'a', 'b', 'message', ''),
                (4, 'a', 'b', 'message', ''),
                (5, '/root/worker', 'a', 'result', 'OK'),
            ]
        )
        b.messages.extend([(2, '/root', 'b', 'spawn', 'task'), (4, '/root', 'b', 'message', 'yes')])
        self.assertEqual(
            exchanges([a, b]),
            [
                (1, 'a', 'b', 'spawn', 'task'),
                (3, 'a', 'b', 'message', 'yes'),
                (4, 'a', 'b', 'message', ''),
                (5, 'b', 'a', 'result', 'OK'),
            ],
        )

    def test_idle_supervisor_is_retained(self):
        root = Agent('r', started=50)
        lead = Agent('lead', parent='r', last=10)
        child = Agent('child', parent='lead', last=60)
        pair = groups({a.id: a for a in (root, lead, child)})[0]
        self.assertEqual({a.id for a in pair[1]}, {'lead', 'child'})

    def test_writes_expire_and_ignore_different_roots(self):
        a = Agent('a', files={'/project/a': 90})
        b = Agent('b', files={'/other/a': 108, '/project/a': 110})
        self.assertEqual(sum(e[-1] for e in writes([a, b], 115)), 2)
        self.assertFalse(any(e[-1] for e in writes([a, b], 211)))

    def test_routes_for_complete_directed_graph_with_self_loops(self):
        rects = tuple((str(i), 2 + 12 * (i % 4), 3 + 7 * (i // 4), 8, 4) for i in range(8))
        edges = tuple((a[0], b[0]) for a in rects for b in rects)
        output = routes(rects, edges, 50, 18)
        self.assertEqual(set(output), set(edges))
        for path, _ in output.values():
            for x, y in path:
                self.assertFalse(any(u <= x < u + w and v <= y < v + h for _, u, v, w, h in rects))

    def test_matrix_represents_every_edge_across_pages(self):
        nodes = [Agent(str(i), name=f'A{i}') for i in range(10)]
        for a in nodes:
            for b in nodes:
                a.messages.append((1, a.id, b.id, 'message', ''))
        screens = [
            render((nodes[0], nodes[1:]), 39, 12, view='matrix', color=False, page=p) for p in range(6)
        ]
        self.assertEqual(sum(s.count('●') - 1 for s in screens), 100)

    def test_all_views_resize_and_live_demo(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            populate(folder)
            monitor = Monitor(folder)
            agents = monitor.scan()
            initial = len(exchanges(agents.values()))
            tick(folder, 0)
            pair = groups(monitor.scan())[0]
            self.assertEqual(len(exchanges(agents.values())), initial + 1)
            for view in VIEWS:
                for w, h in [(38, 10), (60, 17), (79, 24), (106, 31), (140, 40)]:
                    screen = render(pair, w, h, view=view, color=False)
                    self.assertTrue(all(width(row) <= w for row in screen.splitlines()))
                    self.assertEqual(len(screen.splitlines()), h)
            self.assertIn('payment.py', render(pair, 100, 31, view='files'))
            self.assertIn('파일 중복', render(pair, 100, 31))
