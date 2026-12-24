"""Wide terminal layout for a selected agent and its recent activity."""
from itertools import zip_longest

from .details import (
    CYAN,
    MUTED,
    PEACH,
    RED,
    TEXT,
    clock,
    compression_note,
    elapsed_text,
    effort_badge,
    message_description,
)
from .monitor import clean


STATES = {
    'started': '시작',
    'completed': '완료',
    'failed': '실패',
    'called': '호출',
    'observed': '기록',
    'received': '수신',
    'returned': '응답',
    'aborted': '중단',
}


def _details(a):
    """Shared by both layouts. Events refer to observations, not inferred progress."""
    public = (a.commentary, a.final_answer)
    for title, text in zip(('COMMENTARY   ·   최근 공개 설명', 'FINAL ANSWER   ·   최종 응답'), public):
        if text:
            yield '', title, CYAN
            yield '', text, TEXT

    previews = tuple(clean(text) for text in public)
    activities = [item for item in a.activities if item.ts >= a.started]
    recorded = {item.ts for item in activities}
    history = [
        (ts, note, MUTED)
        for ts, note in a.events
        if ts >= a.started and ts not in recorded and not any(text.startswith(note) for text in previews)
    ]
    for item in activities:
        state = STATES.get(item.state, item.state)
        tone = RED if item.state in ('failed', 'aborted') else TEXT
        parts = [state, item.kind]
        if item.target and item.target not in item.detail:
            parts.append(item.target)
        if item.detail and not (
            item.kind in ('commentary', 'final_answer')
            and any(text.startswith(item.detail) for text in previews)
        ):
            parts.append(item.detail)
        history.append((item.ts, '  ·  '.join(parts), tone))

    yield '', 'ACTIVITY   ·   최근 기록순', CYAN
    for ts, note, color in sorted(history, key=lambda event: event[0], reverse=True):
        yield clock(ts), note, color
    if not history:
        yield '', '활동 기록 없음', MUTED


def extra_rows(a):
    rows = []
    for label, text, color in _details(a):
        prefix = '── ' if color == CYAN else label + '   ' if label else ''
        rows.append((prefix + text, color))
    return rows


def dashboard_rows(agent, nodes, names, messages, changes, now, status, alert, w, accents):
    from .ui import fit, split, width

    a = agent
    rows = []
    mid = w // 2
    accent = accents[a.id]
    agents = {node.id: node for node in nodes}
    children = [names[node.id] for node in nodes if node.parent == a.id]
    linked = [event for event in messages if a.id in event[1:3]]
    files = [(ts, path, flag) for ts, uid, path, flag in changes if uid == a.id]

    def who(uid):
        return names.get(uid, clean(uid))

    def wrap(text, size):
        while text:
            line, text = split(text, size)
            yield line
            text = text.lstrip()

    def section(label):
        rows.append([(1, '── ' + label, CYAN, True)])

    def detail(label, text, color=TEXT):
        for i, line in enumerate(wrap(text, w - 18)):
            rows.append([(3, label if not i else '', MUTED, False), (16, line, color, False)])

    def field(column, key, value, color=TEXT):
        x = mid + 3 if column else 3
        stop = w - 2 if column else mid - 2
        for i, line in enumerate(wrap(value, stop - x - 12)):
            yield [(x, key if not i else '', MUTED, False), (x + 12, line, color, False)]

    def number(value):
        return f'{value:,}' if value is not None else '—'

    badge, level, tone = effort_badge(a)
    elapsed = elapsed_text(a, now)
    role = a.role or ('orchestrator' if not a.parent else 'agent')
    rows.append([(1, '── PROFILE', CYAN, True), (mid + 1, '── RUNTIME', CYAN, True)])
    left = [
        ('에이전트', who(a.id), accent),
        ('역할', role),
        ('작업 경로', a.path or a.task or '—'),
        ('부모', who(a.parent) if a.parent else '—'),
        ('자식', ', '.join(children) or '—'),
    ]
    right = [
        ('상태', status, RED if alert else accent),
        ('Backbone', a.model or '미기록', accent),
        ('추론 설정', f'{badge}  {a.effort or "—"}  ·  {level}', tone),
        ('시작 / 최근', f'{clock(a.started)}  →  {clock(a.last)}'),
        ('경과', elapsed),
    ]
    for lhs, rhs in zip(left, right):
        for first, second in zip_longest(field(0, *lhs), field(1, *rhs), fillvalue=[]):
            rows.append(first + [(mid, '│', 241, False)] + second)

    section('TASK')
    if alert and alert not in status:
        detail('경고', alert, RED)
    public = (clean(a.commentary), clean(a.final_answer))
    latest = a.activities[-1] if a.activities else None
    if latest and latest.ts >= a.started:
        state = STATES.get(latest.state, latest.state)
        note = '  ·  '.join(part for part in (state, latest.kind, latest.target) if part)
        detail('최근 활동', fit(note, w - 18).rstrip(), RED if latest.state == 'failed' else PEACH)
    elif a.action:
        detail('활동', a.action, PEACH)
    if a.summary and not any(text.startswith(a.summary) for text in public):
        detail('최근 설명', fit(a.summary, w - 18).rstrip())
    if (
        a.assignment
        and a.assignment != a.summary
        and not any(text.startswith(a.assignment) for text in public)
    ):
        detail('첫 설명', fit(a.assignment, w - 18).rstrip())
    if not a.summary and not any(public):
        detail('최근 설명', '진행 설명 미기록', MUTED)
    detail('컨텍스트', compression_note(a, now).removeprefix('컨텍스트 '), CYAN if a.compacting(now) else MUTED)

    section('TOKENS   ·   캐시 입력은 입력에 포함')
    stats = [
        ('합계', a.tokens, accent),
        ('입력', a.usage_data.get('input_tokens'), TEXT),
        ('캐시 입력', a.usage_data.get('cached_input_tokens'), TEXT),
        ('출력', a.usage_data.get('output_tokens'), TEXT),
    ]
    step = (w - 4) // 4
    rows.append([(3 + i * step, key, MUTED, False) for i, (key, _, _) in enumerate(stats)])
    rows.append(
        [
            (3 + i * step, fit(number(value), step - 1).rstrip(), color, True)
            for i, (_, value, color) in enumerate(stats)
        ]
    )

    section(f'FILES   {len(files)}')
    for ts, path, flag in files:
        detail(clock(ts), ('! ' if flag else '') + path, RED if flag else TEXT)
    if not files:
        rows.append([(3, '확인된 변경 없음', MUTED, False)])

    section(f'MESSAGES   {len(linked)}' + ('   ·   최근 8건' if len(linked) > 8 else ''))
    kinds = {'spawn': '배정', 'message': '메시지', 'followup': '후속', 'result': '결과', 'failed': '전송 실패'}
    n = min(18, (w - 58) // 2, max([6] + [width(name) for name in names.values()]))
    start = 28 + 2 * n
    for event in reversed(linked[-8:]):
        ts, src, dst, kind, _ = event
        body = message_description(event, agents)
        row = [
            (3, clock(ts), MUTED, False),
            (13, fit(who(src), n), accents.get(src, MUTED), False),
            (13 + n, ' → ', CYAN, False),
            (16 + n, fit(who(dst), n), accents.get(dst, MUTED), False),
            (17 + 2 * n, kinds.get(kind, kind), RED if kind == 'failed' else MUTED, False),
        ]
        for line in wrap(body, w - start - 2):
            rows.append(row + [(start, line, TEXT, False)])
            row = []
        if row:
            rows.append(row)
    if not linked:
        rows.append([(3, '메시지 기록 없음', MUTED, False)])

    for label, text, color in _details(a):
        if color == CYAN:
            section(text)
        elif label:
            detail(label, text, color)
        else:
            for line in wrap(text, w - 5):
                rows.append([(3, line, color, False)])
    return rows
