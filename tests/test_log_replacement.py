"""Regression coverage for session files changing under a live reader."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from codex_watch_kor.monitor import Monitor


def row(kind, **payload):
    data = dict(timestamp='2026-12-24T00:00:00Z', type=kind, payload=payload)
    return (json.dumps(data) + '\n').encode()


class ReplacementTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.monitor = Monitor(folder.name)
        self.path = Path(folder.name) / '2026/12/24/session.jsonl'
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(row('session_meta', id='old') + row('event_msg', type='task_started'))

    def test_in_place_rewrite_growing_past_cursor(self):
        self.monitor.scan()
        self.path.write_bytes(
            row('session_meta', id='new-longer') + row('event_msg', type='task_complete')
        )
        fresh = self.monitor.scan(discover=False, include_inactive=False)
        self.assertEqual(list(fresh), ['new-longer'])
        self.assertEqual(fresh['new-longer'].status, 'done')

    def test_unchanged_partial_record_not_reopened(self):
        end = row('event_msg', type='task_complete')
        with self.path.open('ab') as f:
            f.write(end[:-2])
        first = self.monitor.scan()['old']
        with patch.object(Path, 'open', side_effect=AssertionError('re-read unchanged partial line')):
            self.monitor.scan(discover=False, include_inactive=False)
        with self.path.open('ab') as f:
            f.write(end[-2:])
        self.assertIs(self.monitor.scan()['old'], first)
        self.assertEqual(first.status, 'done')
        self.assertEqual(len(first.activities), 2)

    def test_append_past_long_line_no_duplicate(self):
        with self.path.open('ab') as f:
            f.write(row('event_msg', type='agent_message', message='ok' * 5000))
        first = self.monitor.scan()['old']
        with self.path.open('ab') as f:
            f.write(row('event_msg', type='task_complete'))
        self.assertIs(self.monitor.scan()['old'], first)
        self.assertEqual(len(first.activities), 3)
