"""Extract displayable event metadata without retaining command lines or tool output."""
import json
import re
import shlex
from typing import NamedTuple


class Activity(NamedTuple):
    ts: float
    kind: str
    target: str
    state: str
    detail: str


def _label(value):
    from .monitor import clean

    if not isinstance(value, str) or 'gAAAAA' in value:
        return ''
    return clean(value)


def _files(paths):
    names = {}
    for path in paths:
        safe = _label(path)
        if not safe or '[hidden]' in safe or '://' in safe:
            continue
        name = safe.rstrip('/').rsplit('/', 1)[-1]
        if name and name not in ('.', '..'):
            names.setdefault(name, None)
    labels = list(names)
    target = ' · '.join(labels[:2]) + (f' +{len(labels)-2}' if len(labels) > 2 else '')
    return target, ', '.join(labels)[:300]


# Only display recognized verbs and file operands. Shell arguments may include
# credentials, user prompts, here documents, source code or search patterns.
_COMMANDS = set(
    'cat bat head tail sed less more wc ls rg grep git pytest python python3 node tsc cargo npm pnpm yarn go ruby perl swift sh bash zsh'.split()
)
_FILE = re.compile(r'[\w./@+ -]+\.[A-Za-z][A-Za-z0-9]{0,11}$')


def _operands(command, paths, snippets):
    if isinstance(command, list) and all(isinstance(t, str) for t in command):
        if (
            len(command) >= 3
            and command[0].rsplit('/', 1)[-1] in ('sh', 'bash', 'zsh')
            and command[1] in ('-c', '-lc')
        ):
            command = command[2]
        else:
            command = shlex.join(command)
    if not isinstance(command, str) or 'gAAAAA' in command:
        return
    try:
        lexer = shlex.shlex(command[:4096].split('<<', 1)[0], posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        words = list(lexer)
    except ValueError:
        return
    verb = None
    skip_pattern = False
    for word in words:
        if word in (';', '&&', '||', '|', '&'):
            verb = None
        elif verb is None:
            verb = word.rsplit('/', 1)[-1]
            if verb in _COMMANDS:
                snippets.append([verb])
            skip_pattern = verb in ('rg', 'grep', 'sed')
        elif verb in _COMMANDS:
            if verb in ('sed', 'head', 'tail') and re.fullmatch(r'-(?:n|[0-9]{1,6})', word):
                snippets[-1].append(word)
                continue
            if word.startswith('-'):
                if word in ('-c', '-e', '--token', '--password', '--api-key', '--eval'):
                    break
                continue
            if skip_pattern:
                if verb == 'sed' and re.fullmatch(r'[0-9]{1,6}(?:,[0-9]{1,6})?p', word):
                    snippets[-1].append(word)
                skip_pattern = False
            elif _FILE.fullmatch(word):
                basename, _ = _files([word])
                if basename:
                    paths.append(basename)
                    snippets[-1].append(basename)
            elif verb in ('npm', 'pnpm', 'git', 'go', 'cargo', 'yarn') and word in (
                'test',
                'build',
                'check',
                'diff',
                'status',
                'log',
                'show',
                'run',
                'lint',
            ):
                snippets[-1].append(word)


def _command(item):
    paths, snippets = [], []
    parts = item.get('parsed_cmd')
    if not isinstance(parts, list) or not parts:
        parts = [{'cmd': item.get('command') or item.get('cmd')}]
    for part in parts:
        if not isinstance(part, dict):
            continue
        path = part.get('path') or part.get('name')
        if path:
            paths.append(path)
        _operands(part.get('cmd'), paths, snippets)
    target, files = _files(paths)
    desc = _label(' · '.join(' '.join(bits) for bits in snippets)) or files
    code = item.get('exit_code')
    exit_status = f'exit {code}' if type(code) is int else ''
    return target or desc, '  '.join(x for x in (desc, exit_status) if x)


def _patch(changes):
    if isinstance(changes, dict):
        paths = list(changes)
        changes = list(changes.values())
    else:
        paths = []
    if isinstance(changes, list):
        for change in changes:
            if isinstance(change, dict):
                paths.extend((change.get('path'), change.get('move_path')))
    return _files(paths)


def parse_activity(p, ts):
    """Return an observation for a single rollout payload, ignoring unrelated records."""
    event = p.get('type')
    if event in ('function_call', 'custom_tool_call'):
        name = _label(p.get('name'))
        if not name:
            return None
        raw = p.get('arguments') or p.get('input')
        args = raw
        if isinstance(raw, str) and raw.lstrip().startswith('{'):
            try:
                args = json.loads(raw)
            except (ValueError, RecursionError):
                args = {}
        if not isinstance(args, dict):
            args = {}
        target = detail = ''
        if name in ('exec_command', 'shell', 'shell_command', 'exec'):
            target, detail = _command(args)
        elif name == 'apply_patch' and isinstance(raw, str):
            target, detail = _files(
                re.findall(r'^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$', raw, re.M)
            )
        elif name in (
            'spawn_agent',
            'followup_task',
            'send_message',
            'send_input',
            'interrupt_agent',
            'close_agent',
            'resume_agent',
        ):
            target = _label(args.get('task_name') or args.get('target') or args.get('id'))
            detail = _label(args.get('agent_type'))
        return Activity(ts, name, target, 'called', detail)

    if event in ('item_started', 'item_completed'):
        item = p.get('item')
        if not isinstance(item, dict):
            return None
        kind = item.get('type')
    elif event in ('exec_command_begin', 'exec_command_end', 'patch_apply_begin', 'patch_apply_end'):
        item = p
        kind = 'CommandExecution' if event.startswith('exec') else 'FileChange'
    else:
        return None

    state = 'started' if event.endswith(('started', 'begin')) else 'completed'
    if (
        item.get('status') in ('failed', 'declined', 'cancelled', 'aborted')
        or item.get('success') is False
        or item.get('exit_code') not in (None, 0)
    ):
        state = 'failed'
    if kind == 'CommandExecution':
        target, detail = _command(item)
    elif kind == 'FileChange':
        target, detail = _patch(item.get('changes'))
    elif kind == 'SubAgentActivity':
        target = _label(item.get('agent_path') or item.get('agent_thread_id'))
        detail = _label(item.get('kind'))
        if state == 'completed':
            state = 'observed'
    else:
        return None
    return Activity(ts, kind, target, state, detail)
