import unittest

from codex_watch_kor.activity import Activity
from codex_watch_kor.monitor import Agent
from codex_watch_kor.playback import CardPlayback


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.play = CardPlayback()
        self.agent = Agent('a', status='running')
        self.pair = self.agent, []
        self.add('old')
        self.add('initial')
        self.assertEqual(self.target(0), 'initial')

    def add(self, target, state='called'):
        self.agent.activities.append(Activity(10, 'exec', target, state, ''))

    def target(self, now):
        return self.play.update(self.pair, now)['a'].target

    def test_burst_bound_and_history_unchanged(self):
        for n in range(8):
            self.add(str(n))
        original = tuple(self.agent.activities)
        self.assertEqual(self.target(0.1), '0')
        self.assertEqual(self.target(0.6), '0')
        self.assertEqual(self.target(0.71), '6')
        self.assertEqual(self.target(1.32), '7')
        self.assertEqual(tuple(self.agent.activities), original)

    def test_failures_preempt_and_terminal_state_clears_queue(self):
        self.add('one')
        self.add('two')
        self.assertEqual(self.target(0.1), 'one')
        self.add('failed', 'failed')
        self.add('after')
        self.assertEqual(self.target(0.2), 'failed')
        self.agent.ingest({'type': 'task_complete'}, 11)
        self.assertEqual(self.play.update(self.pair, 0.3)['a'].kind, 'task_complete')
        self.agent.ingest({'type': 'task_started'}, 12)
        self.assertEqual(self.play.update(self.pair, 0.4)['a'].kind, 'task_started')
        self.assertEqual(self.target(1), '')

    def test_compaction_and_abort_are_immediate(self):
        self.add('one')
        self.add('two')
        self.target(0.1)
        self.agent.ingest({'type': 'compaction_started'}, 11)
        self.assertEqual(self.play.update(self.pair, 0.2)['a'].kind, 'ContextCompaction')
        self.agent.ingest({'type': 'turn_aborted'}, 12)
        self.assertEqual(self.play.update(self.pair, 0.3)['a'].state, 'aborted')

    def test_switch_resume_and_rotation(self):
        self.add('one')
        self.add('two')
        self.assertEqual(self.target(0.1), 'one')
        self.assertEqual(self.play.update((Agent('b'), []), 0.2), {})
        self.assertEqual(self.target(0.3), 'two')
        self.add('three')
        self.add('four')
        self.target(0.4)
        self.assertEqual(self.target(3), 'four')
        self.agent.activities.clear()
        self.add('five')
        self.add('six')
        self.assertEqual(self.target(3.1), 'six')
        self.assertEqual(self.play.update(None, 3.2), {})
