"""Exercise keyboard input and resizing against the real CLI in a pseudo-terminal."""
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import pty
import select
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest


class TerminalNavigation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        day = Path(temp.name) / '2026/12/24'
        day.mkdir(parents=True)
        self.day = day
        stamp = datetime.now(timezone.utc).isoformat()
        for i in range(10):
            uid = f'worker{i}'
            payload = dict(id=uid, agent_nickname=f'Agent{i}', agent_path=f'/root/{uid}')
            if i:
                payload['parent_thread_id'] = 'worker0'
            else:
                payload['agent_path'] = '/root'
            with (day / f'{uid}.jsonl').open('w') as f:
                for kind, data in [('session_meta', payload), ('event_msg', {'type': 'task_started'})]:
                    print(json.dumps(dict(timestamp=stamp, type=kind, payload=data)), file=f)

        self.master, self.slave = pty.openpty()
        self.addCleanup(os.close, self.master)
        self.addCleanup(os.close, self.slave)
        self.resize(110, 34)
        self.initial_termios = termios.tcgetattr(self.slave)
        env = dict(os.environ, NO_COLOR='1')
        for var in ('COLUMNS', 'LINES'):
            env.pop(var, None)
        self.proc = subprocess.Popen(
            [sys.executable, '-m', 'codex_watch_kor', '--sessions', temp.name],
            stdin=self.slave,
            stdout=self.slave,
            stderr=self.slave,
            env=env,
        )
        self.addCleanup(self.stop)
        self.expect('Agent6')

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=3)

    def resize(self, width, height):
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack('HHHH', height, width, 0, 0))

    def expect(self, text, keys=b''):
        if keys:
            os.write(self.master, keys)
        deadline = time.monotonic() + 2
        data = b''
        while text.encode() not in data and time.monotonic() < deadline:
            if select.select([self.master], [], [], 0.1)[0]:
                data += os.read(self.master, 65536)
        self.assertIn(text.encode(), data, data[-300:])

    def test_fast_escape_preserves_shortcut_and_quit(self):
        self.expect('/root/worker1', b'1')
        self.expect('TOKEN ANALYTICS', b'\x1bu')
        self.expect('/root/worker2', b'2')
        self.expect('\x1b[?1049l', b'\x1bq')
        self.assertEqual(self.proc.wait(timeout=2), 0)
        input_flags = termios.ICANON | termios.ECHO | termios.ISIG
        self.assertEqual(
            termios.tcgetattr(self.slave)[3] & input_flags, self.initial_termios[3] & input_flags
        )

    def test_page_selection_follows_visible_items_after_resize(self):
        self.expect('Agent7', b'\x1b[B')
        self.expect('/root/worker7', b'1')
        self.expect('/root/worker8', b'\x1b[C')
        self.expect('/root/worker7', b'\x1bOD')
        self.expect('GRAPH', b'\x1b')
        self.resize(60, 14)
        self.expect('2/3p')
        self.expect('/root/worker4', b'1')
        self.expect('GRAPH', b'\x1b')
        self.expect('LIST', b'v')
        self.expect('Agent4', b'\x1b[B')
        self.expect('/root/worker4', b'i')
        self.expect('\x1b[?1049l', b'q')
        self.assertEqual(self.proc.wait(timeout=2), 0)

    def test_late_discovery_keeps_the_inspected_worker(self):
        self.expect('/root/worker1', b'1')
        # Simulate an earlier sibling arriving during a rescan.
        data = (
            (self.day / 'worker1.jsonl')
            .read_text()
            .replace('worker1', 'worker00')
            .replace('Agent1', 'Early')
        )
        (self.day / 'earlier.jsonl').write_text(data)
        self.expect('AGENT INSPECTOR    #2')
        self.expect('/root/worker2', b'\x1b[C')
        self.expect('\x1b[?1049l', b'q')
        self.assertEqual(self.proc.wait(timeout=2), 0)
