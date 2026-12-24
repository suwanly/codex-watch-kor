"""Incomplete and malformed rollouts must not break live session selection."""
import json
import tempfile
import unittest
from pathlib import Path

from codex_watch_kor.monitor import Agent, Monitor, groups


def record(kind, **payload):
    return (
        json.dumps({'timestamp': '2026-12-24T01:00:00Z', 'type': kind, 'payload': payload}) + '\n'
    ).encode()


class SessionEdges(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.monitor = Monitor(Path(tmp.name))
        self.day = Path(tmp.name) / '2026/12/24'
        self.day.mkdir(parents=True)

    def test_invalid_metadata_cannot_break_other_threads(self):
        for i, uid in enumerate((None, '', {}, ['bad'], 'bad\x1b[31m')):
            (self.day / f'{i}.jsonl').write_bytes(record('session_meta', id=uid))
        (self.day / 'valid.jsonl').write_bytes(
            record('session_meta', id='ok', parent_thread_id=['broken'])
            + record('event_msg', type='task_started')
        )
        agents = self.monitor.scan()
        self.assertEqual(set(agents), {'ok'})
        self.assertIsNone(agents['ok'].parent)
        self.assertEqual(groups(agents)[0][0].status, 'running')

    def test_cyclic_parent_graph_has_one_stable_root(self):
        for order in ('abc', 'cab', 'bac'):
            agents = {uid: Agent(uid, parent={'a': 'b', 'b': 'a', 'c': 'b'}[uid]) for uid in order}
            pairs = groups(agents)
            self.assertEqual(len(pairs), 1)
            root, members = pairs[0]
            self.assertEqual(root.id, 'a')
            self.assertIsNone(root.parent)
            self.assertEqual(sorted(a.id for a in members), ['b', 'c'])
            self.assertEqual(agents['a'].parent, 'b')

    def test_missing_parent_groups_siblings_and_recovers_when_log_arrives(self):
        agents = {uid: Agent(uid, parent='root') for uid in ['a', 'b']}
        agents['grandchild'] = Agent('grandchild', parent='a')
        pairs = groups(agents)
        self.assertEqual(len(pairs), 1)
        root, members = pairs[0]
        self.assertEqual(root.id, 'root')
        self.assertIn('로그 없음', root.summary)
        self.assertEqual({a.id for a in members}, set(agents))
        agents['root'] = Agent('root')
        self.assertIs(groups(agents)[0][0], agents['root'])

    def test_broken_rows_and_partial_json_recover_without_replaying_events(self):
        path = self.day / 'data.jsonl'
        finished = record('event_msg', type='task_complete')
        path.write_bytes(
            record('session_meta', id='ok')
            + record('event_msg', type='task_started')
            + b'bad json\n'
            + b'[' * 1500
            + b']' * 1500
            + b'\n'
            + finished[:-3]
        )
        self.assertEqual(self.monitor.scan()['ok'].status, 'running')
        with path.open('ab') as stream:
            stream.write(finished[-3:])
        agent = self.monitor.scan()['ok']
        self.assertEqual(agent.status, 'done')
        self.assertEqual(len(agent.events), 2)
