"""Aborting an attached Desktop thread must not add a second session to PIN."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from codex_watch_kor.monitor import Monitor, groups


class AttachedSessionTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.day = Path(folder.name) / '2026/12/24'
        self.day.mkdir(parents=True)
        self.monitor = Monitor(folder.name)
        for uid in ('main', 'other'):
            self.append(uid, 'session_meta', id=uid, source='vscode', cwd='/work/new-chat')
            self.append(uid, 'event_msg', type='task_started')

    def append(self, uid, kind, **payload):
        with (self.day / (uid + '.jsonl')).open('a') as stream:
            row = dict(timestamp='2026-12-24T05:00:00Z', type=kind, payload=payload)
            print(json.dumps(row), file=stream)

    def attach(self, uid):
        self.append(
            uid,
            'session_meta',
            id=uid,
            source='vscode',
            cwd='/work/new-chat',
            attached_thread=True,
            forked_from_id='main',
        )
        self.append(uid, 'event_msg', type='thread_settings_applied')

    def roots(self, history=False):
        return sorted(root.id for root, _ in groups(self.monitor.scan(), history))

    def test_repeated_interruptions_do_not_add_pins(self):
        for uid in ('copy1', 'copy2'):
            self.attach(uid)
            self.assertEqual(self.roots(), ['main', 'other'])
            self.append(uid, 'event_msg', type='turn_aborted')
            self.append(uid, 'response_item', type='message', role='user', content='interrupted')
            self.assertEqual(self.roots(), ['main', 'other'])
            self.assertEqual(self.roots(True), ['main', 'other'])
        self.assertEqual(len(self.monitor.scan()), 4)

    def test_real_forks_and_interrupted_work_remain_visible(self):
        self.attach('copy')
        self.append('copy', 'event_msg', type='turn_aborted')
        self.append('branch', 'session_meta', id='branch', forked_from_id='main')
        self.append('branch', 'event_msg', type='turn_aborted')
        self.assertEqual(self.roots(), ['branch', 'main', 'other'])
        self.append('copy', 'event_msg', type='task_started')
        self.assertEqual(self.roots(), ['branch', 'copy', 'main', 'other'])
        self.append('copy', 'event_msg', type='turn_aborted')
        self.assertEqual(self.roots(), ['branch', 'copy', 'main', 'other'])

    def test_attachments_with_tools_or_children_are_kept(self):
        self.attach('copy')
        self.append('copy', 'response_item', type='function_call', name='list_agents', arguments='{}')
        self.attach('supervisor')
        self.append('child', 'session_meta', id='child', parent_thread_id='supervisor')
        self.assertEqual(self.roots(), ['copy', 'main', 'other', 'supervisor'])
