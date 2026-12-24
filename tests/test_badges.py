import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from codex_watch_kor.compaction import StartSignals
from codex_watch_kor.details import MUTED, effort_badge, compression_note
from codex_watch_kor.monitor import Agent
from codex_watch_kor.ui import HELP


class BadgeTests(unittest.TestCase):
    def test_scale_and_legend(self):
        for count, name in enumerate(('low', 'medium', 'high', 'xhigh'), 1):
            a = Agent('a', effort=name, status='running')
            icon, label, tone = effort_badge(a)
            self.assertEqual(icon, '▰' * count + '▱' * (4 - count))
            self.assertTrue(any(icon in row and name in row and label in row for row in HELP))
            self.assertNotEqual(tone, MUTED)
            a.status = 'done'
            self.assertEqual(effort_badge(a)[2], MUTED)
        for level, icon in [('none', 'OFF'), ('minimal', 'MIN'), ('', '—'), ('future', '—')]:
            self.assertEqual(effort_badge(Agent('a', effort=level))[0], icon)

    def test_thread_matching_and_completion(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            signals = StartSignals(folder)
            agents = {uid: Agent(uid, status='running') for uid in ('a', 'b')}
            a, b = agents.values()
            signals.update(agents, 1000)
            with closing(sqlite3.connect(folder / 'logs_2.sqlite')) as db:
                db.execute('create table logs(thread_id,ts,ts_nanos,target,feedback_log_body)')
                signals.update(agents, 1000)
                db.executemany(
                    'insert into logs values(?,?,?, ?,?)',
                    [
                        (
                            uid,
                            ts,
                            500000000,
                            'codex_core::compact_remote_v2::attempt',
                            'before remote compaction v2',
                        )
                        for uid, ts in [('a', 998), ('b', 100)]
                    ],
                )
                db.commit()
            signals.update(agents, 1000)
            self.assertTrue(a.compacting(1000))
            self.assertFalse(b.compacting(1000))
            self.assertIn('압축 중', compression_note(a, 1000))
            a.ingest({'type': 'context_compacted'}, 1001)
            signals.update(agents, 1002)
            self.assertFalse(a.compacting(1002))
            self.assertIn('2.5초', compression_note(a, 1002))
