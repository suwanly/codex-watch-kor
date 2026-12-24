"""Monitoring signals use synthetic public event metadata only."""
import json
import tempfile
import unittest
from pathlib import Path

from codex_watch_kor.monitor import Agent, Monitor


class Signals(unittest.TestCase):
    def setUp(self):
        self.agent = Agent('a')
        self.agent.ingest({'type': 'task_started'}, 10)

    def test_stall_does_not_mutate_state_or_warn_on_wait(self):
        a = self.agent
        self.assertEqual(a.alert(609), '')
        self.assertIn('정체', a.alert(610))
        self.assertEqual(a.state(610), 'idle')
        self.assertEqual(a.status, 'running')
        self.assertIn('정체', a.alert(45, 30))
        for i in range(8):
            a.ingest({'type': 'function_call', 'name': 'wait_agent'}, 620 + i)
        self.assertEqual(a.alert(630), '')
        self.assertEqual(a.alert(2000), '')

    def test_repeated_call_with_time_and_activity_boundaries(self):
        a = self.agent
        call = {'type': 'custom_tool_call', 'name': 'exec', 'input': 'repeat-private-marker'}
        for i in range(4):
            a.ingest(call, 15 + i)
        self.assertFalse(a.alert(19))
        a.ingest(call, 20)
        self.assertIn('호출 반복', a.alert(20))
        self.assertNotIn('repeat-private-marker', str(vars(a)))
        self.assertFalse(a.alert(136))
        a.ingest(dict(call, input='changed'), 137)
        self.assertFalse(a.alert(138))

    def test_three_identical_failures_and_completion(self):
        a = self.agent
        failure = {'type': 'CommandExecution', 'command': ['npm', 'test'], 'exit_code': 1}
        for i in range(3):
            a.ingest({'type': 'item_completed', 'item': failure}, 15 + i)
        self.assertIn('실패 반복', a.alert(18))
        a.ingest(dict(failure, type='exec_command_end', exit_code=0), 19)
        self.assertFalse(a.alert(20))
        for i in range(3):
            a.ingest(dict(failure, type='exec_command_end'), 21 + i)
        self.assertIn('실패 반복', a.alert(24))
        a.ingest({'type': 'task_complete'}, 25)
        self.assertEqual(a.ended, 25)
        self.assertFalse(a.alert(26))
        a.ingest({'type': 'task_started'}, 27)
        self.assertEqual(a.ended, 0)
        self.assertFalse(a.alert(28))

    def test_assignment_and_public_fallback(self):
        a = self.agent
        a.ingest(
            {
                'type': 'agent_message',
                'author': '/root',
                'message': 'Message Type: NEW_TASK\nPayload:\n작업 token=example',
            },
            11,
        )
        a.ingest({'type': 'agent_message', 'message': '작업 중'}, 12)
        self.assertEqual(a.assignment, '작업 [hidden]')
        a.ingest({'type': 'task_started'}, 14)
        a.ingest(
            {
                'type': 'agent_message',
                'author': '/root',
                'message': 'Message Type: NEW_TASK\nPayload:\ngAAAAAopaque',
            },
            15,
        )
        self.assertFalse(a.assignment)
        a.ingest({'type': 'agent_message', 'message': '공개 진행 설명'}, 16)
        a.ingest({'type': 'agent_message', 'message': '수정 완료'}, 17)
        self.assertEqual(a.assignment, '공개 진행 설명')
        self.assertEqual(a.summary, '수정 완료')

    def test_usage_normalization_and_distinct_limit_timestamps(self):
        a = self.agent
        a.usage({'cached_tokens': 5, 'input_tokens': 17, 'output_tokens': 3})
        self.assertEqual(a.tokens, 20)
        self.assertEqual(a.usage_data['cached_input_tokens'], 5)
        a.usage(
            {'total_tokens': 130, 'input_tokens': 100, 'output_tokens': 30, 'cached_input_tokens': 25},
            True,
        )
        limits = {'primary': {'used_percent': 19}, 'credits': {'balance': '5'}}
        a.ingest(
            {
                'type': 'token_count',
                'rate_limits': limits,
                'info': {'total_token_usage': {'total_tokens': 51}},
            },
            22,
        )
        a.ingest({'type': 'token_count', 'rate_limits': None}, 23)
        self.assertEqual(a.limits, limits)
        self.assertEqual(a.limits_at, 22)
        self.assertEqual(a.usage_data['cached_input_tokens'], 25)
        self.assertEqual(a.tokens, 130)

    def test_rollout_backbone_metadata(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / '2026/12/01/test.jsonl'
            path.parent.mkdir(parents=True)
            rows = [
                ('session_meta', {'id': 'root'}),
                ('turn_context', {'model': 'configured', 'effort': 'high'}),
                (
                    'token_usage_record',
                    {
                        'thread_id': 'root',
                        'model': 'observed',
                        'thread_token_usage': {'total_tokens': 100},
                    },
                ),
                ('token_usage_record', {'thread_id': 'other', 'model': 'foreign'}),
            ]
            path.write_text(
                ''.join(
                    json.dumps({'timestamp': '2026-12-01T00:00:00Z', 'type': kind, 'payload': data})
                    + '\n'
                    for kind, data in rows
                )
            )
            a = Monitor(d).scan()['root']
            self.assertEqual((a.model, a.effort, a.tokens), ('observed', 'high', 100))
