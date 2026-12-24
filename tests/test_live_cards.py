"""Exercise the same desktop event sequence in compact and full terminal views."""
import unittest
from codex_watch_kor.monitor import Agent
from codex_watch_kor.network import exchanges
from codex_watch_kor.ui import render, width


class LiveCards(unittest.TestCase):
    def setUp(self):
        self.root = Agent('main', path='/root')
        self.a = Agent('a', parent='main', path='/root/check', name='Ada')
        self.b = Agent('b', parent='main', path='/root/test', name='Grace')
        self.a.ingest({'type': 'task_started'}, 1)

    def screen(self, view='graph', w=114, h=36):
        return render((self.root, [self.a, self.b]), w, h, view=view, color=False, selection=1)

    def test_phase_mirrors_recent_commands_and_final_answer(self):
        a = self.a
        item = dict(
            type='AgentMessage', id='m', phase='commentary', content=[dict(type='Text', text='파일 확인 예정')]
        )
        a.ingest(dict(type='item_completed', item=item), 2)
        a.ingest(dict(item, type='message', role='assistant'), 2.001)
        self.assertEqual(sum(e.kind == 'commentary' for e in a.activities), 1)
        item = dict(type='CommandExecution', command='cat file.ts', exit_code=0)
        a.ingest(dict(type='item_completed', item=item), 3)
        graph = self.screen().partition('── ACTIVITY')[0]
        self.assertIn('완료  CommandExecution', graph)
        self.assertIn('file.ts', graph)
        self.assertNotIn('파일 확인 예정', graph)
        a.ingest(
            dict(type='message', role='assistant', phase='final_answer', content='결과는 **검증 성공**입니다.'), 4
        )
        a.ingest(dict(type='task_complete', duration_ms=138513), 5)
        self.assertIn('2m 18.5s', self.screen())
        self.assertIn('검증 성공', self.screen())
        inspector = self.screen('inspector', h=65)
        for value in ['파일 확인 예정', '결과는 **검증 성공**입니다.', 'cat file.ts', '2m 18.5s']:
            self.assertIn(value, inspector)
        a.ingest(dict(type='turn_started'), 6)
        self.assertFalse(a.commentary or a.final_answer or a.elapsed_ms)
        self.assertNotIn('검증 성공', self.screen('inspector'))

    def test_pair_and_show_actual_direction(self):
        a = self.a
        a.ingest(
            dict(
                type='function_call',
                call_id='call',
                name='send_message',
                arguments=dict(target='../test', message='gAAAAAprivate'),
            ),
            2,
        )
        self.assertIn('→ Grace', self.screen())
        a.ingest(
            dict(
                type='item_completed',
                item=dict(type='SubAgentActivity', id='call', agent_path='/root/test', kind='interacted'),
            ),
            3,
        )
        a.ingest(dict(type='function_call_output', call_id='call', output='private-output'), 4)
        self.assertEqual(len(exchanges([a, self.b])), 1)
        self.assertIn('통신  send_message', self.screen())
        a.ingest(
            dict(
                type='agent_message',
                author='/root/test',
                content='Message Type: MESSAGE\nPayload:\ngAAAAAprivate',
            ),
            5,
        )
        self.assertIn('← Grace', self.screen())
        for view in ('timeline', 'inspector', 'graph'):
            text = self.screen(view)
            self.assertNotIn('private', text)
            self.assertIn('agent_message', text)
        self.assertIn('send_message', self.screen('timeline'))

    def test_terminal_width_and_redaction(self):
        self.a.ingest(
            dict(
                type='message',
                role='assistant',
                phase='commentary',
                content='설명 ' + ('내용' * 300) + ' token=secret \033[31m마지막',
            ),
            2,
        )
        self.assertTrue(self.a.commentary.endswith('마지막'))
        self.assertNotIn('secret', self.a.commentary)
        for view in ('timeline', 'inspector', 'graph'):
            for cols, lines in [(38, 10), (78, 23), (110, 34), (180, 52)]:
                screen = self.screen(view, cols, lines)
                self.assertTrue(all(width(row) <= cols for row in screen.splitlines()))
                self.assertNotIn('secret', screen)
