"""Read-only views derived from the selected Codex rollout group."""
from collections import defaultdict
from pathlib import PurePosixPath
import time

from .monitor import clean

CYAN, PEACH, RED, TEXT, MUTED = 117, 216, 210, 253, 247


EFFORTS = {
    'low': ('▰▱▱▱', '낮음', 121),
    'medium': ('▰▰▱▱', '보통', 117),
    'high': ('▰▰▰▱', '높음', 183),
    'xhigh': ('▰▰▰▰', '매우 높음', 212),
    'minimal': ('MIN', '최소', MUTED),
    'none': ('OFF', '추론 꺼짐', MUTED),
}


def effort_badge(a):
    glyph, label, color = EFFORTS.get(a.effort.lower(), ('—', '미기록' if not a.effort else '기타 설정', MUTED))
    return glyph, label, MUTED if a.status == 'done' else color


def compression_note(a, now):
    if a.compacting(now):
        return f'컨텍스트 압축 중   {duration(now-a.compact_started)} 경과'
    if a.compact_finished:
        elapsed = f'   ·   {a.compact_duration:.1f}초 소요' if a.compact_duration is not None else ''
        return f'컨텍스트 압축 {a.compact_count}회   ·   최근 완료 {clock(a.compact_finished)}{elapsed}'
    return '컨텍스트 압축 기록 없음'


def clock(ts):
    return time.strftime('%H:%M:%S', time.localtime(ts)) if ts else '—'


def duration(seconds):
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return (f'{hours}h ' if hours else '') + f'{minutes:02}m {seconds:02}s'


def elapsed_text(a, now):
    if a.elapsed_ms is not None:
        minutes, rest = divmod(round(a.elapsed_ms / 100), 600)
        return (f'{minutes}m ' if minutes else '') + f'{rest/10:.1f}s'
    return duration((a.ended or now) - a.started) if a.started else '—'


def message_fields(event, agents):
    ts, src, dst, kind, body = event
    if kind == 'failed':
        return '', '', ''
    if body is not None:
        return ('원문', '', body) if body else ('미기록', '', '')
    assigned = kind in ('spawn', 'followup')
    agent = agents.get(dst if assigned else src)
    if agent:
        # Never attach a later turn's assignment to historical messages.
        context = agent.task or agent.role
        if (
            agent.started
            and ts >= agent.started - (2 if assigned else 0)
            and (not agent.ended or ts <= agent.ended)
        ):
            context = agent.assignment or context
        if context:
            return '암호화', '수신 작업' if assigned else '발신 작업', context
    return '암호화', '', ''


def message_description(event, agents):
    status, role, text = message_fields(event, agents)
    if role:
        return f'{status} · {role} {text}'
    return text or status


def inspector_rows(agent, nodes, names, messages, changes, now, status, alert):
    a = agent

    def who(uid):
        return names.get(uid, clean(uid))

    accent = MUTED if a.status == 'done' else CYAN
    children = [who(b.id) for b in nodes if b.parent == a.id]
    linked = [e for e in messages if a.id in e[1:3]]
    badge, level, tone = effort_badge(a)
    rows = [
        (f'{who(a.id)}    {status}    {a.role or ("orchestrator" if not a.parent else "agent")}', accent),
        (f'작업 경로   {a.path or a.task or "—"}', TEXT),
        (f'Backbone    {a.model or "미기록"}', accent),
        (f'추론 설정   {badge}   {a.effort or "—"}  ·  {level}', tone),
        (compression_note(a, now), CYAN if a.compacting(now) else MUTED),
        (f'부모   {who(a.parent) if a.parent else "—"}    ·    자식   {", ".join(children) or "—"}', TEXT),
        (
            f'시작 {clock(a.started)}   마지막 기록 {clock(a.last)}   경과 {elapsed_text(a, now)}',
            MUTED,
        ),
    ]
    if alert:
        rows.append(('! ' + alert, RED))
    public = (clean(a.commentary), clean(a.final_answer))
    if a.assignment and a.assignment != a.summary and a.assignment not in public:
        rows.append(('첫 작업 설명   ' + a.assignment, TEXT))
    if a.summary and a.summary not in public:
        rows.append(('최근 설명   ' + a.summary, TEXT))
    if a.action:
        rows.append(('활동   ' + a.action, PEACH))

    def num(k):
        value = a.usage_data.get(k)
        return f'{value:,}' if value is not None else '—'

    total = f'{a.tokens:,}' if a.tokens is not None else '—'
    rows.extend(
        [
            (f'── TOKENS   {total}', accent),
            (
                f'입력 {num("input_tokens")}   캐시 {num("cached_input_tokens")}   출력 {num("output_tokens")}',
                TEXT,
            ),
            ('── FILES', accent),
        ]
    )
    rows.extend(
        (f'{clock(ts)}   {path}', RED if flag else TEXT) for ts, uid, path, flag in changes if uid == a.id
    )
    if not any(uid == a.id for _, uid, _, _ in changes):
        rows.append(('확인된 변경 없음', MUTED))
    rows.append((f'── MESSAGES   {len(linked)}', accent))
    agents = {node.id: node for node in nodes}
    for event in reversed(linked[-8:]):
        ts, src, dst, kind, _ = event
        body = message_description(event, agents)
        rows.append(
            (
                f'{clock(ts)}   {who(src)} → {who(dst)}   {kind}   {body}',
                RED if kind == 'failed' else TEXT,
            )
        )
    from .inspector import extra_rows

    rows.extend(extra_rows(a))
    return rows


def ownership_rows(nodes, names, changes, accents):
    """Group by normalized path and show observed writers, never claim exclusive ownership."""
    if not changes:
        return [('확인된 파일 변경 없음 · 구조화된 성공 기록만 표시합니다.', MUTED)]
    base = nodes[0].cwd
    writers = defaultdict(list)
    for ts, uid, path, flag in changes:
        writers[path].append((ts, uid, flag))
    rows = [(f'{len(writers)}개 파일   ·   최근 변경자 순   ·   ! 120초 내 중복 변경', CYAN)]
    previous = ()
    for path in sorted(writers):
        p = PurePosixPath(path)
        if base:
            try:
                p = p.relative_to(base)
            except ValueError:
                pass
        parts = p.parts
        if not parts:
            continue
        folders = parts[:-1]
        for depth, folder in enumerate(folders):
            if previous[: depth + 1] != folders[: depth + 1]:
                rows.append(('  ' * min(depth, 8) + '▾ ' + folder.rstrip('/') + '/', CYAN))
        previous = folders
        entries = writers[path]
        shared = any(flag for _, _, flag in entries)
        prefix = '  ' * min(len(folders), 8) + ('! ' if shared else '└ ')
        rows.append((prefix + parts[-1] + '   ' + clock(entries[0][0]), RED if shared else TEXT))
        for stamp, uid, _ in entries:
            rows.append(
                ('  ' * min(len(folders) + 1, 9) + f'↳ {names[uid]}   {clock(stamp)}', accents[uid])
            )
    return rows


def alert_rows(nodes, names, alerts, now, threshold):
    rows = [(f'정체 기준 {threshold}초   ·   120초 내 동일 호출 5회 또는 동일 명령 실패 3회', MUTED)]
    for a in nodes:
        if alerts.get(a.id):
            rows.append((f'! {names[a.id]}   {alerts[a.id]}   마지막 활동 {duration(now-a.last)} 전', RED))
            rows.append((a.action or a.summary or '공개 설명 없음', TEXT))
    if len(rows) == 1:
        rows.append(('현재 감지된 정체·반복 없음', CYAN))
    return rows
