import unittest
from codex_watch_kor.details import message_description
from codex_watch_kor.monitor import Agent
from codex_watch_kor.network import exchanges
from codex_watch_kor.ui import render, width


class MessageDisplayTests(unittest.TestCase):
    def setUp(self):
        self.root = Agent('r', path='/root', started=1)
        self.worker = Agent('w', parent='r', path='/root/check', task='check', started=3)
        self.nodes = [self.root, self.worker]
        self.root.outgoing('spawn_agent', dict(task_name='check', message='gAAAAAsecret'), 2)
        self.worker.ingest(
            dict(
                type='agent_message',
                author='/root',
                content=[
                    dict(type='input_text', text='Message Type: NEW_TASK\nPayload:\n'),
                    dict(type='encrypted_content', encrypted_content='private'),
                ],
            ),
            3,
        )
        self.worker.ingest(dict(type='agent_message', message='회귀 테스트 확인'), 4)

    def test_encrypted_label_and_public_context(self):
        self.assertEqual(exchanges(self.nodes), [(2, 'r', 'w', 'spawn', None)])
        for view in ('graph', 'messages', 'inspector'):
            screen = render((self.root, [self.worker]), 120, 42, color=False, view=view)
            self.assertIn('암호화 · 수신 작업 회귀 테스트 확인', ' '.join(screen.split()))
            self.assertNotIn('private', screen)
            self.assertNotIn('gAAAAA', screen)
        self.worker.ingest(dict(type='turn_started'), 30)
        self.worker.ingest(dict(type='agent_message', message='다른 업무'), 31)
        self.assertEqual(
            message_description(exchanges(self.nodes)[0], {'w': self.worker}), '암호화 · 수신 작업 check'
        )

    def test_plaintext_wins_and_missing_is_distinct(self):
        self.worker.messages.clear()
        self.worker.messages.append((3, '/root', 'w', 'spawn', '확인 요청'))
        self.assertEqual(exchanges(self.nodes), [(2, 'r', 'w', 'spawn', '확인 요청')])
        self.assertIn('미기록', message_description((5, 'r', 'w', 'message', ''), {}))
        self.assertIn(
            '발신 작업 회귀 테스트 확인', message_description((5, 'w', 'r', 'message', None), {'w': self.worker})
        )

    def test_columns_align_in_terminal_cells(self):
        self.worker.name = '검토자'
        self.worker.messages.extend([(5, 'w', 'r', 'message', None), (6, 'w', 'r', 'result', '결론 확인')])
        for view in ('graph', 'messages'):
            for columns in (60, 80, 110, 145):
                screen = render((self.root, [self.worker]), columns, 42, color=False, view=view)
                rows = [
                    line
                    for line in screen.splitlines()
                    if ' → ' in line and ('암호화' in line or '원문' in line)
                ]
                self.assertEqual(len(rows), 3)
                for options in [('→',), ('배정', '메시지', '결과'), ('암호화', '원문'), ('회귀', '결론')]:
                    positions = {
                        width(row[: next(row.index(s) for s in options if s in row)]) for row in rows
                    }
                    self.assertEqual(len(positions), 1, rows)
                self.assertTrue(all(width(row) <= columns for row in rows))
