"""Verify interactive reports against synthetic sessions only."""
import os
from pathlib import Path
import pty
import select
import subprocess
import sys
import tempfile
import time
import unittest

from codex_watch_kor.demo import populate
from codex_watch_kor.monitor import Monitor, groups
from codex_watch_kor.ui import render


class DashboardTest(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as tmp:
            populate(Path(tmp))
            self.pair = groups(Monitor(tmp).scan())[0]

    def report(self, view, **kwargs):
        return render(self.pair, 115, 36, view=view, color=False, **kwargs)

    def test_inspector_agent_and_identity(self):
        screen = self.report('inspector', selection=1)
        for value in ('Lovelace', '/root/billing', 'demo-small', 'Gauss', 'payment.py', '8,350'):
            self.assertIn(value, screen)
        self.assertIn('번호 범위', self.report('inspector', selection=500))
        self.assertIn('demo-large', self.report('inspector', selection=0))

    def test_ownership_collapse_and_warning(self):
        screen = self.report('ownership')
        self.assertEqual(screen.count('payment.py'), 1)
        self.assertIn('! payment.py', screen)
        self.assertIn('Noether', screen)
        self.assertIn('Lovelace', screen)
        self.assertEqual(screen.count('▾ src/'), 1)

    def test_completed_card_gray_before_resume(self):
        def header():
            line = next(line for line in render(self.pair, 115, 36).splitlines() if 'Gauss' in line)
            return line.split('Gauss')[0].split('\033[')[-1]

        self.assertIn('38;5;247;', header())
        gauss = next(a for a in self.pair[1] if a.name == 'Gauss')
        gauss.ingest({'type': 'task_started'}, time.time())
        self.assertNotIn('38;5;247;', header())

    def test_alert_and_budget(self):
        self.assertIn('실패 반복', self.report('alerts'))
        screen = self.report('tokens', budget=10, rates=(2, 0.5, 8))
        self.assertIn('잔여 예산 $9.8634', screen)
        self.assertIn('58% 남음', screen)
        self.assertIn('잔여 크레딧   12.50', screen)

    def test_terminal_shortcuts(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        env = dict(os.environ, LINES='34', COLUMNS='110', NO_COLOR='1')
        proc = subprocess.Popen(
            [sys.executable, '-m', 'codex_watch_kor', '--demo'],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            env=env,
        )
        try:
            for key, want in [
                (b'', 'GRAPH'),
                (b'1', '/root/billing'),
                (b'\x1b[C', '/root/billing/queue'),
                (b'\x1b', 'GRAPH'),
                (b'u', 'TOKEN ANALYTICS'),
                (b'o', 'FILE OWNERSHIP'),
                (b'd', 'STALL & LOOP'),
                (b'0', 'demo-large'),
                (b'q', '\x1b[?1049l'),
            ]:
                if key:
                    os.write(master, key)
                end = time.monotonic() + 5
                buf = b''
                while want.encode() not in buf and time.monotonic() < end:
                    if select.select([master], [], [], 0.1)[0]:
                        buf += os.read(master, 65536)
                self.assertIn(want.encode(), buf[-100000:])
            self.assertEqual(proc.wait(timeout=3), 0)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=3)
