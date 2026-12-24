import unittest

from codex_watch_kor.activity import Activity
from codex_watch_kor.details import RED, clock
from codex_watch_kor.inspector import dashboard_rows, extra_rows
from codex_watch_kor.monitor import Agent
from codex_watch_kor.ui import width


class InspectorLogTests(unittest.TestCase):
    def setUp(self):
        self.agent = a = Agent('a', started=10)
        a.commentary = '검토 예정 ' + '테스트' * 110 + ' 공개 설명 끝'
        a.final_answer = '검토 완료 ' + '통과' * 180 + ' 최종 응답 끝'
        a.summary = a.final_answer[:100]
        a.assignment = a.commentary[:100]
        a.events.extend([(9, 'previous task'), (12, a.commentary[:100]), (15, '압축 완료'), (18, '명령 실행')])
        a.activities = [
            Activity(ts=7, kind='old command', state='started', target='', detail=''),
            Activity(ts=11, kind='send_message', state='returned', target='/root/b', detail=''),
            Activity(
                ts=18, kind='CommandExecution', state='failed', target='abc.ts', detail='cat abc.ts'
            ),
        ]

    def test_shared_log_filters_old_and_duplicate_notes(self):
        rows = extra_rows(self.agent)
        text = '\n'.join(line for line, _ in rows)
        self.assertNotIn('old command', text)
        self.assertNotIn('previous task', text)
        self.assertNotIn('명령 실행', text)
        self.assertEqual(text.count('검토 예정'), 1)
        self.assertIn(self.agent.final_answer, text)
        self.assertIn('응답  ·  send_message', text)
        self.assertLess(text.index(clock(18)), text.index(clock(15)))
        self.assertLess(text.index(clock(15)), text.index(clock(11)))
        self.assertTrue(any('cat abc.ts' in line and color == RED for line, color in rows))

    def test_wide_log_wraps_without_duplicating_summary(self):
        a = self.agent
        for w in (78, 110, 180):
            rows = dashboard_rows(a, [a], {'a': 'main'}, [], [], 20, '진행', '', w, {'a': 117})
            self.assertTrue(all(x + width(body) <= w for row in rows for x, body, _, _ in row))
            text = ''.join(body for row in rows for _, body, _, _ in row)
            for phrase in ('검토 예정', '검토 완료', '공개 설명 끝', '최종 응답 끝', 'cat abc.ts'):
                self.assertEqual(text.count(phrase), 1)
