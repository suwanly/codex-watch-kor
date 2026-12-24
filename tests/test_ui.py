import tempfile
import time
import unittest
from pathlib import Path

from codex_watch_kor.demo import populate
from codex_watch_kor.monitor import Agent, Monitor, groups
from codex_watch_kor.ui import render, width


class ScreenTests(unittest.TestCase):
    def test_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            populate(Path(tmp))
            pair = groups(Monitor(tmp).scan())[0]
        for w,h in [(39, 12), (79, 24), (110, 34), (160, 45)]:
            screen = render(pair, w, h, color=False)
            self.assertEqual(len(screen.split('\n')), h)
            self.assertTrue(all(width(row) <= w for row in screen.splitlines()))
            self.assertIn('orchestrator', screen)
            if w >= 79:
                for a in pair[1]:
                    self.assertIn(a.name, screen)
                self.assertIn('4/6 진행', screen)
                self.assertIn('ACTIVITY', screen)

    def test_turn_history_and_staleness(self):
        now = time.time()
        a = Agent('a', started=now, status='running', last=now)
        b = Agent('b', parent='a', last=now-300, status='running')
        agents = {'a': a, 'b': b}
        self.assertEqual(b.state(now), 'idle')
        self.assertFalse(groups(agents)[0][1])
        self.assertEqual(groups(agents, True)[0][1], [b])

    def test_nested_and_paged(self):
        a = Agent('a')
        agents = {'a': a}
        for i in range(7):
            agents[str(i)] = Agent(str(i), parent=str(i-1) if i else 'a', name=f'Agent{i}')
        pairs = groups(agents)
        self.assertEqual(len(pairs), 1)
        self.assertIn('Agent6', render(pairs[0], 100, 30, page=1))
        self.assertNotIn('Agent6', render(pairs[0], 100, 30, page=0))
