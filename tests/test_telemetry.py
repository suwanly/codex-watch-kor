"""Synthetic rollouts only. No user data or external commands."""
import json
import tempfile
import unittest
from pathlib import Path

from codex_watch_kor.monitor import Agent, Monitor


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.monitor = Monitor(Path(tmp.name))
        self.log = Path(tmp.name) / '2026/12/24/rollout-demo.jsonl'
        self.log.parent.mkdir(parents=True)
        self.add(
            'session_meta',
            id='child',
            cwd='/demo',
            source={
                'subagent': {
                    'thread_spawn': {'agent_path': '/root/frontend/ui', 'parent_thread_id': 'frontend'}
                }
            },
        )

    def add(self, record, **payload):
        with self.log.open('a') as stream:
            print(
                json.dumps({'timestamp': '2026-12-24T01:02:03Z', 'type': record, 'payload': payload}),
                file=stream,
            )

    def test_thread_snapshots_override_cli_fallback_without_summing(self):
        self.assertIsNone(self.monitor.scan()['child'].tokens)
        for _ in range(2):
            self.add('event_msg', type='token_count', info={'total_token_usage': {'total_tokens': 495}})
        self.assertEqual(self.monitor.scan()['child'].tokens, 495)
        self.add('token_usage_record', thread_id='child', thread_token_usage={'total_tokens': 510})
        self.add('token_usage_record', thread_id='frontend', thread_token_usage={'total_tokens': 800})
        self.add('event_msg', type='token_count', info={'total_token_usage': {'total_tokens': 700}})
        self.assertEqual(self.monitor.scan()['child'].tokens, 510)

    def test_messages_preserve_ids_paths_and_kinds_without_encrypted_text(self):
        self.add(
            'response_item',
            type='function_call',
            name='spawn_agent',
            arguments=json.dumps({'task_name': 'test', 'message': 'gAAAAA' + 'x' * 2000}),
        )
        self.add(
            'response_item',
            type='function_call',
            name='send_input',
            arguments=json.dumps({'id': 'peer', 'message': '검토 api_key=private'}),
        )
        self.add(
            'response_item',
            type='function_call',
            name='followup_task',
            arguments=json.dumps({'target': '/root/frontend', 'message': '계속'}),
        )
        self.add(
            'event_msg',
            type='agent_message',
            author='/root/backend',
            content=[
                {'type': 'input_text', 'text': 'Message Type: MESSAGE\nPayload:\n'},
                {'type': 'encrypted_content', 'encrypted_content': 'private'},
            ],
        )
        self.add(
            'event_msg',
            type='agent_message',
            author='/root/frontend/ui/test',
            content='Message Type: FINAL_ANSWER\nPayload:\n테스트 통과',
        )
        a = self.monitor.scan()['child']
        self.assertEqual(a.path, '/root/frontend/ui')
        self.assertEqual(a.cwd, '/demo')
        self.assertEqual(
            [m[1:] for m in a.messages],
            [
                ('child', 'test', 'spawn', None),
                ('child', 'peer', 'message', '검토 [hidden]'),
                ('child', '/root/frontend', 'followup', '계속'),
                ('/root/backend', 'child', 'message', None),
                ('/root/frontend/ui/test', 'child', 'result', '테스트 통과'),
            ],
        )
        self.assertEqual(len(self.monitor.scan()['child'].messages), 5)

    def test_confirmed_write_paths_only(self):
        a = Agent('a', cwd='/demo')
        a.ingest({'type': 'patch_apply_begin', 'changes': {'ignored': {}}}, 10)
        a.ingest({'type': 'patch_apply_end', 'success': False, 'changes': {'failed': {}}}, 11)
        a.ingest(
            {
                'type': 'patch_apply_end',
                'success': True,
                'changes': {'src/../a.py': {'move_path': 'new.py'}},
            },
            12,
        )
        a.ingest(
            {
                'type': 'item_completed',
                'item': {
                    'type': 'FileChange',
                    'status': 'completed',
                    'changes': {'file:///demo/new.py': {'type': 'update'}},
                },
            },
            13,
        )
        a.ingest(
            {
                'type': 'item_completed',
                'item': {
                    'type': 'FileChange',
                    'status': 'failed',
                    'changes': {'file:///demo/bad.py': {'type': 'update'}},
                },
            },
            14,
        )
        self.assertEqual(a.files, {'/demo/a.py': 12, '/demo/new.py': 13})

    def test_repeated_messages_remain_distinct_but_bounded(self):
        a = Agent('a')
        for t in range(300):
            a.ingest({'type': 'agent_message', 'author': '/root', 'message': 'hello'}, t)
        self.assertEqual(len(a.messages), 256)
        self.assertEqual(a.messages[-1], (299, '/root', 'a', 'message', 'hello'))
