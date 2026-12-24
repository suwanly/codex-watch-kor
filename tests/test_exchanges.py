"""Verify resolution and pairing of agent-to-agent traffic."""
import unittest

from codex_watch_kor.monitor import Agent
from codex_watch_kor.network import exchanges


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.a = Agent('a', path='/root/one', parent='root')
        self.b = Agent('b', path='/root/two', parent='root')
        self.nodes = [self.a, self.b]

    def test_out_of_order_receipts_match_by_text(self):
        self.a.messages.extend([(1, 'a', '../two', 'message', 'A'), (2, 'a', 'b', 'message', 'B')])
        self.b.messages.extend(
            [(3, '/root/one', 'b', 'message', 'B'), (4, '/root/one', 'b', 'message', 'A')]
        )
        self.assertEqual(
            exchanges(self.nodes), [(1, 'a', 'b', 'message', 'A'), (2, 'a', 'b', 'message', 'B')]
        )

    def test_exact_match_before_unknown_and_preserve_retries(self):
        self.a.messages.extend([(1, 'a', 'b', 'message', ''), (2, 'a', 'b', 'message', 'B')])
        self.b.messages.extend(
            [(3, '/root/one', 'b', 'message', 'B'), (4, '/root/one', 'b', 'message', 'A')]
        )
        self.assertEqual(
            exchanges(self.nodes), [(1, 'a', 'b', 'message', 'A'), (2, 'a', 'b', 'message', 'B')]
        )

    def test_iterator_self_loop_and_missing_path(self):
        self.a.messages.extend(
            [
                (1, 'a', '.', 'message', ''),
                (2, '/root/one', 'a', 'message', 'self'),
                (3, 'a', '/root/missing', 'message', ''),
            ]
        )
        self.assertEqual(
            exchanges(iter(self.nodes)),
            [(1, 'a', 'a', 'message', 'self'), (3, 'a', '?/root/missing', 'message', '')],
        )

    def test_ambiguous_short_name_stays_unresolved(self):
        self.b.task = 'two'
        self.nodes.append(Agent('c', path='/root/team/two', task='two', parent='team'))
        self.a.messages.append((3, 'a', 'two', 'message', ''))
        self.assertEqual(exchanges(self.nodes), [(3, 'a', '?two', 'message', '')])

    def test_delayed_receipt_and_unrelated_later_envelope(self):
        self.a.messages.append((1, 'a', 'b', 'message', ''))
        self.b.messages.extend(
            [(61, '/root/one', 'b', 'message', ''), (63, '/root/one', 'b', 'message', '')]
        )
        self.assertEqual(
            exchanges(self.nodes), [(1, 'a', 'b', 'message', ''), (63, 'a', 'b', 'message', '')]
        )
        self.a.messages.append((75, 'a', 'b', 'message', ''))
        self.b.messages.append((166, '/root/one', 'b', 'message', ''))
        self.assertEqual([e[0] for e in exchanges(self.nodes)], [1, 63, 75, 166])

    def test_failed_send_does_not_create_edge_or_match_retry(self):
        from codex_watch_kor.ui import render

        for i in (1, 2):
            self.a.ingest(
                dict(
                    type='function_call',
                    call_id=str(i),
                    name='send_message',
                    arguments={'target': '/root/two'},
                ),
                i,
            )
        self.a.ingest(
            dict(
                type='function_call_output', call_id='1', output='live agent path `/root/two` not found'
            ),
            3,
        )
        self.b.messages.append((15, '/root/one', 'b', 'message', 'retry'))
        self.assertEqual(
            exchanges(self.nodes), [(1, 'a', 'b', 'failed', ''), (2, 'a', 'b', 'message', 'retry')]
        )
        pair = (Agent('root'), self.nodes)
        self.assertIn('전송 실패', render(pair, 110, 34, view='messages', color=False))
        self.assertEqual(render(pair, 110, 34, view='edges', color=False).count('×1'), 1)

    def test_resumed_thread_receives_new_task_envelope(self):
        master = Agent('root', path='/root')
        for i, tool in enumerate(('spawn_agent', 'followup_task')):
            master.ingest(dict(type='function_call', name=tool, arguments={'target': '/root/one'}), i + 1)
            self.a.ingest(
                dict(type='agent_message', author='/root', message='Message Type: NEW_TASK\nPayload:\n'),
                i + 1.1,
            )
        self.assertEqual([e[3] for e in exchanges([master, self.a])], ['spawn', 'followup'])
