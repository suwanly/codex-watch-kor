import json
import tempfile
import unittest
from pathlib import Path

from codex_watch_kor.monitor import Agent, Monitor


class CompactionTests(unittest.TestCase):
    def test_live_item_then_completion(self):
        agent = Agent('worker', status='running')
        item = {'type': 'ContextCompaction'}
        agent.ingest({'type': 'item_started', 'item': item}, 100)
        self.assertTrue(agent.compacting(310))
        self.assertEqual(agent.state(310), 'running')
        self.assertFalse(agent.alert(310, 60))
        self.assertFalse(agent.compacting(701))
        self.assertTrue(agent.alert(701, 60))
        agent.ingest({'type': 'item_completed', 'item': item}, 320)
        self.assertFalse(agent.compacting(320))
        self.assertEqual((agent.compact_duration, agent.compact_count), (220, 1))

    def test_interruption_and_progress_clear_pending_start(self):
        for event in ('turn_aborted', 'task_complete', 'error', 'turn_started', 'function_call'):
            with self.subTest(event=event):
                agent = Agent('root', status='running')
                agent.ingest({'type': 'context_compaction_started'}, 100)
                agent.ingest({'type': event}, 101)
                self.assertFalse(agent.compacting(102))
                self.assertEqual(agent.compact_count, 0)

    def test_second_start_counts_even_inside_pair_window(self):
        agent = Agent('root')
        agent.ingest({'type': 'context_compacted'}, 100)
        self.assertIsNone(agent.compact_duration)
        agent.ingest({'type': 'context_compaction_started'}, 101)
        agent.ingest({'type': 'context_compaction_completed'}, 102)
        self.assertEqual((agent.compact_count, agent.compact_duration), (2, 1))

    def test_incremental_rollout_with_duplicate_markers_and_missing_effort(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / '2026/12/01/test.jsonl'
            path.parent.mkdir(parents=True)
            monitor = Monitor(d)

            def append(kind, **payload):
                row = {'timestamp': '2026-12-01T00:00:00Z', 'type': kind, 'payload': payload}
                with path.open('a') as f:
                    f.write(json.dumps(row) + '\n')

            append('session_meta', id='root')
            append('event_msg', type='task_started')
            append('turn_context', effort='high')
            append('compacted', replacement_history=['hidden'])
            append('turn_context', model='example')
            agent = monitor.scan()['root']
            self.assertEqual(agent.effort, 'high')
            self.assertEqual(agent.compact_count, 1)
            self.assertIsNone(agent.compact_duration)
            end = int(agent.compact_finished * 1000)
            append(
                'event_msg',
                type='item_completed',
                item={'type': 'ContextCompaction'},
                started_at_ms=end - 4250,
                completed_at_ms=end,
            )
            append('event_msg', type='context_compacted')
            append('event_msg', type='context_compaction_started', thread_id='other')
            agent = monitor.scan()['root']
            self.assertEqual((agent.compact_count, agent.compact_duration), (1, 4.25))
            self.assertFalse(agent.compacting(end / 1000))
            self.assertNotIn('hidden', repr(agent.events))
            append('event_msg', type='turn_started')
            self.assertEqual(monitor.scan()['root'].effort, '')
