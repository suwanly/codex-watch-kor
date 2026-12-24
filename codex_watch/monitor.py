"""Read local Codex rollouts incrementally. Never persist messages or tool output."""
import json
import os
import re
from stat import S_ISREG
import time
import unicodedata
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .activity import Activity, parse_activity

ANSI = re.compile(r'\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*?(?:\x07|\x1b\\))')
SECRET = re.compile(
    r'(?i)\b(?:sk-[\w-]{10,}|gh[pousr]_[\w-]{10,}|github_pat_\w+|bearer\s+\S+|(?:api[_-]?key|password|token)\s*[:=]\s*\S+)'
)


def clean(value):
    s = ANSI.sub('', str(value or '')[:2048])
    s = ' '.join(s.split()).replace('**', '').replace('`', '')
    s = ''.join(c for c in s if unicodedata.category(c)[0] != 'C')
    return SECRET.sub('[hidden]', s)[:300]


def public_text(value):
    """Only retain displayable public messages, never raw tool results."""
    if not isinstance(value, str):
        return ''
    text = ANSI.sub('', value)
    text = ' '.join(text.split())
    text = ''.join(c for c in text if unicodedata.category(c)[0] != 'C')
    return SECRET.sub('[hidden]', re.sub(r'gAAAAA[\w=-]+', '[encrypted]', text))


def thread_id(value):
    return value if isinstance(value, str) and value and clean(value) == value else None


def content(p):
    parts = p.get('content') or []
    if isinstance(parts, str):
        return parts
    return ' '.join(i.get('text') or '' for i in parts if isinstance(i, dict))


OUTBOUND = {
    'spawn_agent': 'spawn',
    'send_message': 'message',
    'send_input': 'message',
    'followup_task': 'followup',
}


def message_body(value, parts=()):
    """None marks encrypted content. An empty string means no text was logged."""
    text = excerpt(value)
    if text:
        return text
    if isinstance(value, str) and value.lstrip().startswith('gAAAAA'):
        return None
    if isinstance(parts, list) and any(
        isinstance(part, dict) and part.get('type') == 'encrypted_content' for part in parts
    ):
        return None
    return ''


def excerpt(value):
    if not isinstance(value, str) or value.lstrip().startswith('gAAAAA'):
        return ''
    return clean(value)[:120]


def file_path(value, cwd):
    if not isinstance(value, str) or not value:
        return ''
    if value.startswith('file://'):
        uri = urlsplit(value)
        if uri.netloc and uri.netloc.lower() != 'localhost':
            return ''
        value = unquote(uri.path)
    absolute = os.path.normpath(os.path.join(cwd, value))
    # Paths are also keys in the ownership map. Shortening or collapsing
    # whitespace before grouping would merge distinct files.
    if not os.path.isabs(absolute) or any(unicodedata.category(c)[0] == 'C' for c in absolute):
        return ''
    return SECRET.sub('[hidden]', absolute)


WAIT_TOOLS = ('wait', 'wait_agent', 'wait_agent_tool')


def activity(name, raw):
    if name in WAIT_TOOLS:
        return '응답 대기'
    if 'web' in name or 'web__run' in raw:
        return '웹 조사'
    if 'apply_patch' in name or 'apply_patch' in raw:
        return '파일 수정'
    if re.search(r'\b(pytest|unittest|cargo test|npm test|node --test)\b', raw):
        return '테스트 실행'
    if name in ('exec', 'exec_command', 'shell', 'shell_command', 'CommandExecution'):
        return '명령 실행'
    return clean(name)[:40]


@dataclass
class Agent:
    id: str
    parent: str = None
    name: str = 'Codex'
    source: str = 'CLI'
    project: str = ''
    task: str = ''
    role: str = ''
    summary: str = ''
    action: str = ''
    status: str = 'idle'
    last: float = 0
    started: float = 0
    turn: str = ''
    events: deque = field(default_factory=lambda: deque(maxlen=32))

    path: str = ''
    cwd: str = ''
    tokens: int = None
    files: dict = field(default_factory=dict)
    messages: deque = field(default_factory=lambda: deque(maxlen=256))
    _thread_usage: bool = False
    created: float = 0
    _pending: dict = field(default_factory=dict)
    _assigned: bool = False
    model: str = ''
    effort: str = ''
    compact_started: float = 0
    compact_finished: float = 0
    compact_duration: float = None
    compact_count: int = 0
    assignment: str = ''
    commentary: str = field(default='', repr=False)
    final_answer: str = field(default='', repr=False)
    elapsed_ms: int = None
    activities: deque = field(default_factory=lambda: deque(maxlen=256), repr=False)
    _calls_by_id: dict = field(default_factory=dict, repr=False)
    _public_ids: deque = field(default_factory=lambda: deque(maxlen=256), repr=False)
    _local_turn: str = ''
    attached_to: str = None
    ended: float = 0
    usage_data: dict = field(default_factory=dict)
    limits: dict = field(default_factory=dict)
    limits_at: float = 0
    _calls: deque = field(default_factory=lambda: deque(maxlen=5), repr=False)
    _failures: deque = field(default_factory=lambda: deque(maxlen=3), repr=False)

    def compacting(self, now):
        return (
            self.status in ('running', 'idle')
            and self.compact_started > max(self.compact_finished, self.ended)
            and 0 <= now - self.compact_started < 600
        )

    def finish_compaction(self, p, ts):
        # A single compression can emit compacted, context_compacted and item_completed.
        active = self.compact_started > self.compact_finished
        paired = self.compact_count and not active and abs(ts - self.compact_finished) <= 2
        if not paired:
            self.compact_count += 1
            if not active:
                self.compact_started = 0
            self.compact_duration = ts - self.compact_started if active else None
            self.compact_finished = ts
        start, end = p.get('started_at_ms'), p.get('completed_at_ms')
        # Reject non-finite values and dates beyond the supported calendar.
        if (
            type(start) in (int, float)
            and type(end) in (int, float)
            and 0 < start <= end < 253_402_300_800_000
        ):
            self.compact_started = start / 1000
            self.compact_finished = end / 1000
            self.compact_duration = (end - start) / 1000
        return '' if paired else '컨텍스트 압축 완료'

    def alert(self, now, stall_seconds=600):
        """Surface recent evidence only. A quiet thread may still be working."""
        if self.status != 'running' or self.action == '응답 대기' or self.compacting(now):
            return ''
        if self.last and now - self.last >= stall_seconds:
            return '정체 의심'
        for samples, label in ((self._failures, '실패'), (self._calls, '호출')):
            if len(samples) == samples.maxlen and now - samples[0][0] <= 120:
                return f'{label} 반복 ×{len(samples)}'
        return ''

    def reset_repetitions(self):
        self._calls.clear()
        self._failures.clear()

    def record_call(self, name, raw, ts):
        if name in OUTBOUND or name in WAIT_TOOLS or name == 'write_stdin':
            self.reset_repetitions()
            return
        # A process-local fingerprint is enough. Never retain command strings.
        if isinstance(raw, dict):
            raw = json.dumps(raw, sort_keys=True)
        key = hash((name, str(raw)))
        if self._calls and self._calls[-1][1] != key:
            self.reset_repetitions()
        self._calls.append((ts, key))

    def record_exit(self, item, ts):
        failed = item.get('exit_code') not in (None, 0) or item.get('status') == 'failed'
        command = item.get('command')
        key = hash(str(command)) if command else (self._calls[-1][1] if self._calls else None)
        if not failed or (self._failures and self._failures[-1][1] != key):
            self._failures.clear()
        if failed and key is not None:
            self._failures.append((ts, key))
        return failed

    def usage(self, usage, thread=False):
        # Desktop also emits token_count, sometimes with a different scope.
        # Keep its fallback only until an explicit per-thread snapshot arrives.
        if self._thread_usage and not thread:
            return
        if not isinstance(usage, dict):
            return
        snapshot = {}
        for key in ('input_tokens', 'cached_input_tokens', 'output_tokens', 'total_tokens'):
            value = usage.get(key)
            if type(value) is int and 0 <= value < 2**64:
                snapshot[key] = value
        if 'cached_input_tokens' not in snapshot:
            cached = usage.get('cached_tokens')
            if type(cached) is int and 0 <= cached < 2**64:
                snapshot['cached_input_tokens'] = cached
        if 'total_tokens' not in snapshot and 'input_tokens' in snapshot and 'output_tokens' in snapshot:
            snapshot['total_tokens'] = snapshot['input_tokens'] + snapshot['output_tokens']
        total = snapshot.get('total_tokens')
        if total is not None:
            self.usage_data = snapshot
            self.tokens = total
            self._thread_usage = thread

    def writes(self, event, ts):
        changes = event.get('changes') or {}
        if isinstance(changes, list):
            changes = {entry.get('path'): entry for entry in changes if isinstance(entry, dict)}
        for name, detail in changes.items():
            move = detail.get('move_path') if isinstance(detail, dict) else None
            for value in (name, move):
                path = file_path(value, self.cwd)
                if path:
                    self.files[path] = max(ts, self.files.get(path, 0))

    def outgoing(self, name, raw, ts, call_id=None):
        args = json.loads(raw) if isinstance(raw, str) else raw
        dest = clean(args.get('task_name') or args.get('target') or args.get('id'))
        if dest:
            body = message_body(args.get('message'))
            event = (ts, self.id, dest, OUTBOUND[name], body)
            self.messages.append(event)
            if call_id:
                self._pending[call_id] = event
                if len(self._pending) > self.messages.maxlen:
                    self._pending.pop(next(iter(self._pending)))
        return '→ ' + (dest or 'agent') + (' · 작업 배정' if name == 'spawn_agent' else ' · 메시지')

    def state(self, now):
        if self.compacting(now):
            return 'running'
        if self.status == 'running' and now - self.last > 180:
            return 'idle'
        return self.status

    def observe(self, p, ts):
        """Pair native communication receipts with their originating call IDs."""
        item = p.get('item') or {}
        t = p.get('type')
        event = parse_activity(p, ts)
        if not event:
            return
        if event.kind == 'SubAgentActivity':
            call = self._calls_by_id.get(item.get('id'))
            if call and call.kind in OUTBOUND:
                # Enrich one observed call. The raw envelope is not a second message.
                event = event._replace(
                    kind=call.kind,
                    target=event.target or call.target,
                    detail='SubAgentActivity · ' + event.detail,
                )
                self._calls_by_id[item['id']] = event
        elif t in ('function_call', 'custom_tool_call') and p.get('call_id'):
            self._calls_by_id[p['call_id']] = event
            if len(self._calls_by_id) > 256:
                self._calls_by_id.pop(next(iter(self._calls_by_id)))
        self.activities.append(event)

    def ingest(self, p, ts):
        t = p.get('type')
        # A child's grouping turn may be its parent's. Only local IDs identify late completions.
        is_terminal = t in ('task_complete', 'turn_completed', 'turn_aborted', 'error', 'task_failed')
        if is_terminal and self._local_turn and p.get('turn_id') and p['turn_id'] != self._local_turn:
            return
        self.last = max(self.last, ts)
        note = ''
        self.observe(p, ts)
        item_kind = (p.get('item') or {}).get('type') if t in ('item_started', 'item_completed') else None
        compact_item = item_kind in ('ContextCompaction', 'context_compaction')
        resumed = (t == 'message' and p.get('role') == 'assistant') or t in (
            'task_started',
            'turn_started',
            'task_complete',
            'turn_completed',
            'turn_aborted',
            'error',
            'task_failed',
            'function_call',
            'custom_tool_call',
            'reasoning',
        )
        if resumed and self.compact_started > self.compact_finished:
            self.compact_started = 0
        if t in ('context_compaction_started', 'compaction_started') or (
            compact_item and t == 'item_started'
        ):
            self.compact_started = ts
            self.compact_duration = None
            note = '컨텍스트 압축 중'
            self.activities.append(Activity(ts, 'ContextCompaction', '', 'started', ''))
        elif t in (
            'compacted',
            'context_compacted',
            'context_compaction_completed',
            'compaction_completed',
        ) or (compact_item and t == 'item_completed'):
            note = self.finish_compaction(p, ts)
            if note:
                self.activities.append(Activity(ts, 'ContextCompaction', '', 'completed', ''))
        elif t in ('function_call_output', 'custom_tool_call_output'):
            call = self._calls_by_id.pop(p.get('call_id'), None)
            if call and call.kind in WAIT_TOOLS and self.action == '응답 대기':
                if not any(other.kind in WAIT_TOOLS for other in self._calls_by_id.values()):
                    self.action = ''
            failed = p.get('is_error') or p.get('status') == 'failed'
            event = self._pending.pop(p.get('call_id'), None)
            if event:
                output = p.get('output')
                rejected = isinstance(output, str) and re.match(
                    r'^(?:live agent (?:path|id) .+ not found|agent .+ not found|error:|failed to send)',
                    output.strip(),
                    re.I,
                )
                if rejected or failed:
                    failed = True
                    for i, pending in enumerate(self.messages):
                        if pending is event:
                            self.messages[i] = (*event[:3], 'failed', '')
                            break
                    self.action = note = '전송 실패 → ' + event[2]
            if call and (
                failed
                or (
                    call.state == 'called'
                    and (call.kind in OUTBOUND or call.kind == 'list_agents' or call.kind in WAIT_TOOLS)
                )
            ):
                self.activities.append(call._replace(ts=ts, state='failed' if failed else 'returned'))
        elif t == 'token_count':
            limits = p.get('rate_limits')
            if isinstance(limits, dict) and limits and ts >= self.limits_at:
                self.limits, self.limits_at = limits, ts
            self.usage((p.get('info') or {}).get('total_token_usage'))
        elif t == 'exec_command_end':
            if self.record_exit(p, ts):
                self.action = note = '명령 실패'
        elif t == 'patch_apply_end' and p.get('success') is True:
            self.reset_repetitions()
            self.writes(p, ts)
            self.action = note = '파일 수정'
        elif t in ('task_started', 'turn_started'):
            if self.started or self.ended:
                self.effort = ''
            self.started, self.ended, self.assignment = ts, 0, ''
            self.reset_repetitions()
            self._local_turn = thread_id(p.get('turn_id')) or ''
            self.turn = p.get('root_turn_id') or self._local_turn
            self.status, self.summary, self.action = 'running', '', ''
            self.commentary = self.final_answer = ''
            self._public_ids.clear()
            self.elapsed_ms = None
            self._calls_by_id.clear()
            self._pending.clear()
            self.activities.append(Activity(ts, 'task_started', '', 'started', ''))
            note = '작업 시작'
        elif is_terminal:
            self.ended = ts
            self.reset_repetitions()
            self.status, note = {
                'turn_aborted': ('aborted', '중단'),
                'error': ('error', '오류'),
                'task_failed': ('error', '실패'),
            }.get(t, ('done', '완료'))
            self.action = ''
            if type(p.get('duration_ms')) is int and 0 <= p['duration_ms'] < 2**64:
                self.elapsed_ms = p['duration_ms']
            if not self.final_answer and p.get('last_agent_message'):
                self.final_answer = public_text(p['last_agent_message'])
            if self.final_answer:
                self.summary = clean(self.final_answer)
            terminal = {'done': 'completed', 'aborted': 'aborted'}.get(self.status, 'failed')
            self.activities.append(Activity(ts, t, '', terminal, ''))
        elif t == 'agent_message' and p.get('author'):
            sender = clean(p['author'])
            text = content(p) or p.get('message') or ''
            header, marker, payload = text.partition('Payload:')
            kind = {'NEW_TASK': 'spawn', 'FINAL_ANSWER': 'result', 'FOLLOWUP_TASK': 'followup'}.get(
                header.partition('Message Type:')[2].strip().split('\n')[0], 'message'
            )
            # A resumed Desktop thread receives a second NEW_TASK envelope.
            if kind == 'spawn':
                if self._assigned:
                    kind = 'followup'
                self._assigned = True
            body = message_body(payload if marker else text, p.get('content'))
            if kind in ('spawn', 'followup') and body:
                self.assignment = body
            self.messages.append((ts, sender, self.id, kind, body))
            self.activities.append(Activity(ts, 'agent_message', sender, 'received', kind))
            note = '← ' + sender.split('/')[-1] + ' · ' + (body[:90] if body else '메시지 수신')
            if body and not self.summary and self.parent:
                self.summary = clean(body)
        elif (
            (t == 'message' and p.get('role') == 'assistant')
            or t == 'agent_message'
            or (t == 'item_completed' and item_kind == 'AgentMessage')
        ):
            item = p.get('item') or p
            raw = p.get('message') or content(item)
            if not isinstance(raw, str) or raw.lstrip().startswith('gAAAAA'):
                return
            phase = item.get('phase') or p.get('phase') or 'commentary'
            if phase not in ('commentary', 'final_answer'):
                return
            uid = thread_id(item.get('id'))
            if uid and uid in self._public_ids:
                return
            if uid and raw:
                self._public_ids.append(uid)
            text = public_text(raw)
            if text and (
                text != getattr(self, phase) or not self.activities or self.activities[-1].kind != phase
            ):
                setattr(self, phase, text)
                self.activities.append(Activity(ts, phase, '', 'observed', clean(text)[:100]))
            s = clean(text)
            s = re.sub(r'(?:[\w.-]+/)+([\w.-]+\.[a-zA-Z0-9]+)', r'\1', s)
            if s and not self.assignment:
                self.assignment = s
            if s and s != self.summary:
                self.reset_repetitions()
                self.summary, note, self.action = s, s, ''
        elif t in ('function_call', 'custom_tool_call', 'exec_command_begin', 'patch_apply_begin'):
            raw = p.get('arguments') or p.get('input') or '{}'
            name = p.get('name') or ('apply_patch' if t == 'patch_apply_begin' else 'exec')
            if t in ('function_call', 'custom_tool_call'):
                self.record_call(name, raw, ts)
            if name in OUTBOUND:
                self.action = note = self.outgoing(name, raw, ts, p.get("call_id"))
            else:
                self.action = note = activity(name, str(raw)[:1500])
        elif t == 'item_completed':
            item = p.get('item') or {}
            kind = item.get('type')
            if kind == 'CommandExecution' and self.record_exit(item, ts):
                self.action = note = '명령 실패'
            elif kind == 'FileChange' and item.get('status') == 'completed':
                self.reset_repetitions()
                self.writes(item, ts)
                self.action = note = '파일 수정'
        if note:
            if self.events and self.events[-1][1] == note:
                self.events.pop()
            self.events.append((ts, note))


class Rollout:
    def __init__(self, stat):
        self.inode = stat.st_ino
        self.pos = self.line = self.skip = 0
        self.agent = None
        self.modified = 0
        self.size = -1
        self.checkpoint = None

    def _checkpoint(self, f):
        # Sample the header and last committed bytes. A truncate and rewrite
        # between polls can keep the inode and grow beyond the previous offset.
        head = os.pread(f.fileno(), min(self.pos, 256), 0)
        tail = os.pread(f.fileno(), 256, self.pos - 256) if self.pos > 256 else b''
        return hash((head, tail))

    def read(self, path, stat):
        if self.size == stat.st_size and self.modified == stat.st_mtime_ns:
            return
        with path.open('rb') as f:
            if self.pos and self._checkpoint(f) != self.checkpoint:
                self.__init__(stat)
            f.seek(self.pos)
            for line in f:
                if not line.endswith(b'\n'):
                    break
                ordinal = self.line
                self.line += 1
                self.pos += len(line)
                if ordinal < self.skip:
                    continue
                try:
                    record = json.loads(line)
                    p = record['payload']
                    ts = datetime.fromisoformat(record['timestamp'].replace('Z', '+00:00')).timestamp()
                    if record['type'] == 'session_meta' and self.agent is None:
                        uid = thread_id(p.get('id'))
                        if not uid:
                            continue
                        src = p.get('source')
                        spawn = (
                            ((src.get('subagent') or {}).get('thread_spawn') or {})
                            if isinstance(src, dict)
                            else {}
                        )
                        parent = thread_id(p.get('parent_thread_id')) or thread_id(
                            spawn.get('parent_thread_id')
                        )
                        agent_path = clean(p.get('agent_path') or spawn.get('agent_path'))
                        task = agent_path.split('/')[-1]
                        name = clean(
                            p.get('agent_nickname') or spawn.get('agent_nickname') or task or 'Codex'
                        )
                        desktop = src == 'vscode' or 'desktop' in str(p.get('originator')).lower()
                        self.agent = Agent(
                            uid,
                            parent,
                            name,
                            'Desktop' if desktop else 'CLI',
                            clean(Path(p.get('cwd') or '.').name),
                            task,
                            clean(p.get('agent_role') or spawn.get('agent_role')),
                            last=ts,
                            created=ts,
                            model=clean(p.get('model')),
                            path=agent_path or ('' if parent else '/root'),
                            cwd=file_path(p.get('cwd'), ''),
                            attached_to=thread_id(p.get('forked_from_id'))
                            if p.get('attached_thread') is True
                            else None,
                        )
                        self.skip = int(p.get('subagent_history_start_ordinal') or 0)
                    elif self.agent and record['type'] in ('token_usage_record', 'turn_context'):
                        if p.get('thread_id') in (None, self.agent.id):
                            self.agent.model = clean(p.get('model')) or self.agent.model
                            if record['type'] == 'turn_context':
                                self.agent.effort = clean(p.get('effort')) or self.agent.effort
                            if record['type'] == 'token_usage_record':
                                self.agent.usage(p.get('thread_token_usage'), thread=True)
                    elif self.agent and record['type'] == 'compacted':
                        if p.get('thread_id') in (None, self.agent.id):
                            self.agent.ingest({'type': 'compacted'}, ts)
                    elif self.agent and record['type'] in ('event_msg', 'response_item'):
                        if p.get('thread_id') in (None, self.agent.id):
                            self.agent.ingest(p, ts)
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                    continue
            self.checkpoint = self._checkpoint(f)
        self.modified = stat.st_mtime_ns
        self.size = stat.st_size


class Monitor:
    def __init__(self, folder, hours=24):
        self.folder, self.hours = Path(folder), hours
        self.files = {}
        self.errors = 0
        self._known = set()
        self._unreadable = set()

    def scan(self, *, discover=True, include_inactive=True):
        """Full snapshot by default. Fast polls touch only live or incomplete rollouts."""
        cutoff = time.time() - self.hours * 3600
        if include_inactive:
            paths = set(self.files)
        else:
            paths = {
                path
                for path, log in self.files.items()
                if not log.agent
                or log.agent.status == 'running'
                or (not log.agent.started and not log.agent.ended)
            }
        if discover:
            listed = set(self.folder.glob('*/*/*/*.jsonl'))
            paths.update(listed if include_inactive else listed - self._known)
            for path in self.files.keys() - listed:
                del self.files[path]
            self._known = listed
            self._unreadable.intersection_update(listed)
            paths.intersection_update(listed)
        for path in paths:
            try:
                stat = path.lstat()
                self._unreadable.discard(path)
                if stat.st_mtime < cutoff or not S_ISREG(stat.st_mode):
                    self.files.pop(path, None)
                    continue
                log = self.files.get(path)
                if (
                    not log
                    or log.inode != stat.st_ino
                    or stat.st_size < log.pos
                    or (log.pos == stat.st_size and stat.st_mtime_ns != log.modified)
                ):
                    log = Rollout(stat)
                log.read(path, stat)
                self.files[path] = log
            except FileNotFoundError:
                self.files.pop(path, None)
                self._known.discard(path)
                self._unreadable.discard(path)
            except OSError:
                self._unreadable.add(path)
        self.errors = len(self._unreadable)
        return {
            f.agent.id: f.agent for f in sorted(self.files.values(), key=lambda f: f.modified) if f.agent
        }


def groups(agents, history=False):
    now = time.time()
    result = {}
    roots = {}
    for a in agents.values():
        current, chain = a, {}
        while current.id not in roots:
            if current.id in chain:
                # Break damaged ownership cycles consistently without changing log data.
                cycle = list(chain)[chain[current.id] :]
                root = replace(agents[min(cycle)], parent=None)
                break
            chain[current.id] = len(chain)
            if not current.parent:
                root = current
                break
            if current.parent not in agents:
                # A parent may be outside the time window or still being written.
                root = Agent(
                    current.parent,
                    source=current.source,
                    project=current.project,
                    summary='상위 로그 없음',
                    last=current.last,
                )
                break
            current = agents[current.parent]
        else:
            root = roots[current.id]
        for uid in chain:
            roots[uid] = root
        members = result.setdefault(root.id, (root, []))[1]
        if a.id != root.id and (
            history
            or not root.started
            or a.last >= root.started - 1
            or (root.turn and a.turn == root.turn)
            or a.state(now) == 'running'
        ):
            members.append(a)
    for root, members in result.values():
        # A previously idle supervisor still connects its active descendants.
        present = {root.id, *(a.id for a in members)}
        for a in members:
            while a.parent in agents and a.parent not in present:
                a = agents[a.parent]
                present.add(a.id)
                members.append(a)
        members.sort(key=lambda a: (a.created, a.id))

    def rank(pair):
        root, members = pair
        all_agents = [root] + members
        return (
            any(a.state(now) == 'running' for a in members),
            root.state(now) == 'running',
            bool(members),
            max(a.last for a in all_agents),
        )

    def empty_attachment(pair):
        # Desktop may leave a settings-only fork and a mirrored abort.
        # Keep it in the reader so independent work can appear on a later poll.
        root, members = pair
        return (
            root.attached_to in agents
            and root.attached_to != root.id
            and not members
            and not root.started
            and root.status in ('idle', 'aborted')
            and not (root.messages or root.files or root.summary or root.tokens)
            and all(event.kind == 'turn_aborted' for event in root.activities)
        )

    return sorted(
        (pair for pair in result.values() if not empty_attachment(pair)), key=rank, reverse=True
    )
