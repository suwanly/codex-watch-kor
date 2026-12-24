"""Verify Finder launcher recovery in a real pseudo-terminal."""
import os
from pathlib import Path
import pty
import select
import subprocess
import tempfile
import time
import unittest


class LauncherTest(unittest.TestCase):
    def test_restart_and_exit(self):
        root = Path(__file__).resolve().parents[1]
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, CODEX_HOME=tmp, COLUMNS='100', LINES='27')
            proc = subprocess.Popen([str(root / 'codex-watch-kor.command')], stdin=slave,
                                    stdout=slave, stderr=slave, cwd=tmp, env=env)

            def wait_for(text):
                target, data = text.encode(), b''
                deadline = time.monotonic() + 5
                while target not in data and time.monotonic() < deadline:
                    if select.select([master], [], [], 0.1)[0]:
                        data += os.read(master, 65536)
                self.assertIn(target, data)

            try:
                for key in (b'\n', b'q\n'):
                    wait_for('CODEX-WATCH-KOR')
                    os.write(master, b'q')
                    wait_for('다시 시작')
                    os.write(master, key)
                self.assertEqual(proc.wait(timeout=3), 0)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=3)
