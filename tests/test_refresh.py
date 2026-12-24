import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from codex_watch_kor.monitor import Monitor
from codex_watch_kor.__main__ import frame_diff


class RefreshTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.day = self.folder / '2026/12/24'
        self.day.mkdir(parents=True)
        self.monitor = Monitor(self.folder)

    def append(self, uid, kind):
        p = self.day / (uid + '.jsonl')
        with p.open('a') as f:
            for record in ([] if f.tell() else [('session_meta', dict(id=uid))]) + [
                ('event_msg', dict(type=kind))
            ]:
                print(
                    json.dumps(dict(timestamp='2026-12-24T12:00:00Z', type=record[0], payload=record[1])),
                    file=f,
                )
        return p

    def test_hot_only_and_discovery(self):
        self.append('hot', 'task_started')
        self.append('cold', 'task_complete')
        self.monitor.scan()
        self.append('cold', 'task_started')
        self.append('new', 'task_started')
        self.append('hot', 'task_complete')
        with patch.object(Path, 'glob', side_effect=AssertionError('discovery on fast poll')):
            agents = self.monitor.scan(discover=False, include_inactive=False)
        self.assertEqual(set(agents), {'hot', 'cold'})
        self.assertEqual(agents['hot'].status, 'done')
        self.assertEqual(agents['cold'].status, 'done')
        agents = self.monitor.scan(include_inactive=False)
        self.assertIn('new', agents)
        self.assertEqual(agents['cold'].status, 'done')
        self.assertEqual(self.monitor.scan()['cold'].status, 'running')

    def test_deleted_and_replaced(self):
        path = self.append('active', 'task_started')
        self.monitor.scan()
        path.unlink()
        self.assertFalse(self.monitor.scan(discover=False, include_inactive=False))
        self.append('active', 'task_started')
        self.assertIn('active', self.monitor.scan(include_inactive=False))
        replacement = self.append('replacement', 'task_complete')
        replacement.replace(path)
        agents = self.monitor.scan(discover=False, include_inactive=False)
        self.assertEqual(list(agents), ['replacement'])

    def test_terminal_delta(self):
        old = ['title', 'worker #1', 'worker #2']
        self.assertEqual(frame_diff(old, old), '')
        self.assertEqual(frame_diff(['title', 'done', 'worker #2'], old), '\033[2;1Hdone\033[K')
        self.assertTrue(frame_diff(['small'], old).endswith('\033[J'))
