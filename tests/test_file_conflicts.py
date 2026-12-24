import unittest

from codex_watch_kor.monitor import Agent, file_path
from codex_watch_kor.network import writes


class FileConflictTests(unittest.TestCase):
    def flags(self, one, two, second=99, cwd='/work'):
        agents = [Agent(uid, cwd=cwd) for uid in ('a', 'b')]
        for a, ts, path in zip(agents, (98, second), (one, two)):
            a.writes({'changes': {path: {}}}, ts)
        return sum(flag for _, _, _, flag in writes(agents, 100))

    def test_distinct_paths_keep_their_identity(self):
        self.assertEqual(self.flags('a.py', 'b.py', cwd='/src/' + 'folder/' * 50), 0)
        self.assertEqual(self.flags('a b.py', 'a  b.py'), 0)
        self.assertEqual(self.flags('a.py', '`a`.py'), 0)
        self.assertEqual(self.flags('a.py', 'file://another-host/work/a.py'), 0)

    def test_same_file_within_recent_window(self):
        self.assertEqual(self.flags('src/../a b.py', 'file:///work/a%20b.py'), 2)
        self.assertEqual(self.flags('a.py', 'a.py', second=9000), 0)

    def test_sensitive_paths_remain_filtered(self):
        self.assertNotIn('private', file_path('api_key=private', '/work'))
        self.assertNotIn('\033', file_path('a\033[31m.txt', '/work'))
