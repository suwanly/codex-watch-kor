"""Optional, local-only compaction start signals for Desktop rollouts."""
from contextlib import closing
import sqlite3

# Retrieve only thread IDs and timestamps, not diagnostic body text.
QUERY = """
SELECT thread_id, MAX(ts + ts_nanos / 1000000000.0)
FROM logs
WHERE ts >= ? AND thread_id IS NOT NULL
  AND target = 'codex_core::compact_remote_v2::attempt'
  AND instr(feedback_log_body, 'before remote compaction v2') > 0
GROUP BY thread_id
"""


class StartSignals:
    def __init__(self, folder):
        self.folder = folder
        self.checked = None

    def update(self, agents, now):
        since = max(now - 600, (self.checked or 0) - 5)
        try:
            files = [p for p in self.folder.glob('logs_*.sqlite') if not p.is_symlink()]
            if not files:
                return
            path = max(files, key=lambda p: p.stat().st_mtime_ns)
            with closing(
                sqlite3.connect(path.absolute().as_uri() + '?mode=ro', uri=True, timeout=0.02)
            ) as db:
                db.execute('PRAGMA query_only = ON')
                rows = db.execute(QUERY, (int(since),)).fetchall()
        except (OSError, sqlite3.Error):
            return
        self.checked = now
        for uid, started in rows:
            a = agents.get(uid)
            if not a or a.status != 'running' or not isinstance(started, (float, int)):
                continue
            # A later rollout event can already have ended this attempt.
            if (
                now - 600 < started <= now
                and started >= max(a.started, a.last)
                and started > max(a.compact_started, a.compact_finished, a.ended)
            ):
                a.compact_started = started
