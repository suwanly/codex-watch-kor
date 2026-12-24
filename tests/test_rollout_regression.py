"""Regression checks for mirrored Desktop events and damaged numeric metadata."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from codex_watch_kor.monitor import Agent, Monitor
from codex_watch_kor.ui import render


class RolloutRegression(unittest.TestCase):
    def setUp(self):
        self.a = Agent('a')
        self.a.ingest(dict(type='task_started', root_turn_id='parent', turn_id='local'), 1)

    def test_late_terminal_cannot_finish_another_turn(self):
        self.a.ingest(dict(type='task_complete', turn_id='old', last_agent_message='old result'), 2)
        self.assertEqual((self.a.status, self.a.last, self.a.final_answer), ('running', 1, ''))
        self.a.ingest(dict(type='task_complete', turn_id='local', last_agent_message='new result'), 3)
        self.assertEqual(
            (self.a.turn, self.a.status, self.a.final_answer), ('parent', 'done', 'new result')
        )

    def test_interleaved_public_mirrors_preserve_latest(self):
        for uid, text in [('first', 'Alpha'), ('second', 'Beta')]:
            item = dict(type='AgentMessage', id=uid, phase='commentary', content=text)
            self.a.ingest(dict(type='item_completed', item=item), 2)
        mirror = dict(type='message', id='first', role='assistant', phase='commentary', content='Alpha')
        self.a.ingest(mirror, 3)
        self.assertEqual(self.a.commentary, 'Beta')
        self.assertEqual(sum(e.kind == 'commentary' for e in self.a.activities), 2)
        self.a.ingest(dict(type='task_started', turn_id='another'), 4)
        self.a.ingest(mirror, 5)
        self.assertEqual(self.a.commentary, 'Alpha')

    def test_wait_return_restores_stall_detection(self):
        self.a.ingest(dict(type='function_call', name='wait_agent', call_id='one'), 2)
        self.assertFalse(self.a.alert(650))
        self.a.ingest(dict(type='function_call_output', call_id='one', output='{}'), 651)
        self.assertIn('정체', self.a.alert(1300))

    def test_invalid_numeric_snapshots_dont_replace_valid_data_or_break_views(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / '2026/12/24/agent.jsonl'
            path.parent.mkdir(parents=True)
            records = [
                ('session_meta', dict(id='root')),
                ('event_msg', dict(type='task_started')),
                ('token_usage_record', dict(thread_token_usage={'total_tokens': 31})),
                ('token_usage_record', dict(thread_token_usage={'total_tokens': 10**400})),
                (
                    'event_msg',
                    dict(
                        type='item_completed',
                        item=dict(type='ContextCompaction'),
                        started_at_ms=1000,
                        completed_at_ms=1e200,
                    ),
                ),
                ('event_msg', dict(type='task_complete', duration_ms=10**400)),
            ]
            path.write_text(
                ''.join(
                    json.dumps(dict(timestamp='2026-12-24T01:02:03Z', type=k, payload=p)) + '\n'
                    for k, p in records
                )
            )
            agent = Monitor(folder).scan()['root']
            self.assertEqual(agent.tokens, 31)
            self.assertIsNone(agent.elapsed_ms)
            self.assertIsNone(agent.compact_duration)
            for view in ('graph', 'inspector', 'tokens'):
                self.assertTrue(render((agent, []), 110, 36, view=view, color=False))
