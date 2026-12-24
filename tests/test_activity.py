import unittest
from codex_watch_kor.activity import Activity, parse_activity


class ActivityTests(unittest.TestCase):
    def test_multiple_files(self):
        cmd = "cd work; cat defense.ts |head -110; sed -n '144,170p' hiring.ts; head -15 playtests/calibration.md; sed -n '198,225p' graduate.ts"
        item = {
            'type': 'CommandExecution',
            'exit_code': 0,
            'parsed_cmd': [{'type': 'unknown', 'cmd': cmd}],
        }
        a = parse_activity({'type': 'item_completed', 'item': item}, 7)
        self.assertEqual(
            (a.kind, a.target, a.state), ('CommandExecution', 'defense.ts · hiring.ts +2', 'completed')
        )
        self.assertIn('sed -n 144,170p hiring.ts', a.detail)
        self.assertIn('cat defense.ts', a.detail)
        self.assertIn('graduate.ts', a.detail)
        self.assertIn('exit 0', a.detail)

    def test_command_lifecycle(self):
        item = {'type': 'CommandExecution', 'parsed_cmd': [dict(type='read', path='/home/user/a.py')]}
        self.assertEqual(parse_activity(dict(type='item_started', item=item), 1).state, 'started')
        self.assertEqual(
            parse_activity(dict(type='item_completed', item=dict(item, exit_code=1)), 2).state, 'failed'
        )
        a = parse_activity(
            dict(type='exec_command_begin', command=['/bin/zsh', '-lc', 'cat src/item.py']), 1
        )
        self.assertEqual((a.target, a.state), ('item.py', 'started'))
        self.assertEqual(parse_activity(dict(type='exec_command_end', exit_code=7), 3).state, 'failed')

    def test_communication(self):
        p = dict(
            type='function_call',
            name='send_message',
            arguments='{"target":"/root/tail","message":"gAAAAAprivate"}',
            status='completed',
        )
        self.assertEqual(parse_activity(p, 3), Activity(3, 'send_message', '/root/tail', 'called', ''))
        item = dict(type='SubAgentActivity', kind='interacted', agent_path='/root/tail')
        self.assertEqual(
            parse_activity(dict(type='item_completed', item=item), 5),
            Activity(5, 'SubAgentActivity', '/root/tail', 'observed', 'interacted'),
        )

    def test_file_change(self):
        p = dict(
            type='custom_tool_call',
            name='apply_patch',
            input='*** Begin Patch\n*** Update File: src/test.py\n+private\n*** End Patch',
        )
        self.assertEqual(parse_activity(p, 1).target, 'test.py')
        self.assertEqual(
            parse_activity(
                dict(type='patch_apply_end', success=False, changes={'src/a.py': {}}), 2
            ).state,
            'failed',
        )
        item = dict(
            type='FileChange', status='completed', changes=[dict(path='prev.txt', move_path='new.txt')]
        )
        self.assertEqual(
            parse_activity(dict(type='item_completed', item=item), 3).target, 'prev.txt · new.txt'
        )

    def test_private_and_malformed_events(self):
        self.assertIsNone(parse_activity(dict(type='item_completed', item=dict(type='Reasoning')), 1))
        self.assertIsNone(parse_activity(dict(type='item_completed', item='invalid'), 1))
        for raw in (
            'gAAAAAprivate',
            '{invalid',
            dict(cmd='echo private; cat src/file.py --token private.json'),
            dict(cmd='python -c "private.env"'),
        ):
            a = parse_activity(
                dict(type='custom_tool_call', name='exec', input=raw, aggregated_output='private'), 1
            )
            self.assertNotIn('private', str(a))
            self.assertNotIn('gAAAAA', str(a))
