"""Responsive terminal rendering with no third-party dependencies."""
import time
import re
from collections import Counter
import unicodedata

from .monitor import Agent, clean
from .analytics import analytics_rows, dashboard_rows as token_dashboard
from .inspector import dashboard_rows as agent_dashboard, STATES as EVENT_STATES
from .panels import tree_rows, warning_rows, file_rows
from .details import (
    inspector_rows,
    elapsed_text,
    ownership_rows,
    alert_rows,
    effort_badge,
    EFFORTS,
    message_fields,
)
from .network import resolver, exchanges, ordered, routes, stroke, writes, slots_for, arrange

CYAN, PEACH, GREEN, RED, TEXT, MUTED, EDGE = 117, 216, 121, 210, 253, 247, 242
PALETTE = (216, 183, 151, 211, 111, 222)
BG, PANEL, BAR = 233, 235, 236
STATES = {
    'running': ('진행', GREEN),
    'done': ('✓ 완료', MUTED),
    'aborted': ('■ 중단', RED),
    'error': ('! 오류', RED),
    'idle': ('○ 조용함', MUTED),
}


def _cells(s):
    """Yield display advances at base characters, keeping attached marks on the same line."""
    for i, ch in enumerate(s):
        if ch.isascii():
            cells = 1
        elif (
            unicodedata.category(ch) in ('Mn', 'Me', 'Cf')
            or '\u1160' <= ch <= '\u11ff'  # Medial and trailing Hangul Jamo.
            or '\U0001f3fb' <= ch <= '\U0001f3ff'
        ):
            continue
        else:
            cells = 2 if unicodedata.east_asian_width(ch) in 'WF' else 1
        if i + 1 < len(s) and s[i + 1] == '\ufe0f':
            cells = 2
        yield i, cells


def width(s):
    return len(s) if s.isascii() else sum(cells for _, cells in _cells(s))


def split(s, n):
    if s.isascii():
        return s[: max(0, n)], s[max(0, n) :]
    size = 0
    for i, cells in _cells(s):
        size += cells
        if size > n:
            return s[:i], s[i:]
    return s, ''


def fit(s, n):
    if n <= 0:
        return ''
    if width(s) > n:
        s = split(s, n - 1)[0] + '…'
    return s + ' ' * (n - width(s))


def age(t):
    delta = max(0, int(t))
    return f'{delta}s' if delta < 60 else f'{delta//60}m' if delta < 3600 else f'{delta//3600}h'


HELP = (
    '추론 설정   ·   막대는 작업 진행률이나 사용량과 무관합니다.',
    *(f'{icon}  {name:<7} {label}' for name, (icon, label, _) in EFFORTS.items()),
    '— 미기록 또는 알 수 없는 단계   ·   Inspector에서 원문 확인',
    '압축 중은 시작 신호가 있을 때만 표시합니다. 완료 내역은 i에서 확인하세요.',
    'i 또는 Enter  에이전트 상세   0 메인  1~6 현재 그래프의 카드 번호',
    '상세에서 ← → 에이전트 전환   ↑ ↓ 페이지   Esc 돌아가기',
    'u 토큰·잔여 한도   o 파일별 변경자   d 정체·반복 경고',
    'g  그래프   c  전체 연결 전환   화살표는 메시지 방향',
    't  생성 트리와 스레드 누적 토큰     x  모든 연결과 방향별 기록 수',
    'm  메시지 내역   ? 접두사는 대상 미확인    f  파일 변경',
    'l  작업 구간과 활동 기록   v  진행 설명 상세',
    '카드에는 최근 관측 기록이 표시됩니다. 시작·호출·응답·완료를 구분하세요.',
    '→ 전송 대상  ← 수신 출처  ·  응답은 도구가 반환한 결과입니다.',
    '← →  세션 고정    a  자동 선택    ↑ ↓  페이지 이동',
    'b  전체 방향 행렬    h  이전 작업 포함    q  종료    ?  돌아가기',
    '같은 파일을 120초 안에 여러 에이전트가 변경하면 경고합니다.',
    '기록 없는 토큰은 — 로 표시합니다. 메시지는 송신 시도도 포함합니다.',
)


def help_rows(n):
    for message in HELP:
        while message:
            line, message = split(message, n)
            yield line
            message = message.lstrip()


def card_height(rows, count):
    """Use the same height for all visible nodes, reserving room for routes and activity."""
    if count <= 2:
        return 8
    if count == 3:
        return 8 if rows >= 26 else 7
    if rows >= 36:
        return 8
    if rows >= 31:
        return 7
    return 6 if rows >= 28 else 5


def worker_limit(w, h, view):
    """Keep the displayed page and keyboard selection on the same worker range."""
    h = min(h, 70)
    if view == 'graph' and w >= 78 and h >= 23:
        return 6
    stride = 4 if view == 'list' and h >= 15 else 2
    return max(1, (h - 5) // stride - 1)


def render(
    pair,
    w,
    h,
    label='',
    page=0,
    simple=False,
    color=True,
    warning='',
    view='graph',
    history=False,
    all_links=False,
    selection=0,
    budget=None,
    rates=None,
    stall_seconds=600,
    displayed=None,
):
    now = time.time()
    pulse = '⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'[int(now * 10) % 10]
    w, h = min(180, w), min(70, h)
    if w < 38 or h < 10:
        return fit('창을 넓혀 주세요 · 38 × 10', w)
    rows = [[] for _ in range(h)]

    panels = [[] for _ in rows]
    backgrounds = {0: BAR, h - 1: BAR}

    def put(y, x, s, c=TEXT, bold=False):
        if 0 <= y < h and 0 <= x < w and s:
            rows[y].append((x, split(s, w - x)[0], c, bold))

    def status(a):
        if a.compacting(now):
            return pulse + ' 압축 중', 183
        if alerts.get(a.id):
            return '! ' + alerts[a.id], RED
        state = a.state(now)
        title, col = STATES[state]
        return (pulse + ' ' if state == 'running' else '') + title, col

    def token(a):
        if a.tokens is None:
            return '—'
        return (
            f'{a.tokens/1000000:.1f}M'
            if a.tokens >= 1000000
            else (f'{a.tokens/1000:.1f}k' if a.tokens >= 1000 else str(a.tokens))
        )

    def target_name(a, event):
        target = event.target
        if target and event.kind in (
            'agent_message',
            'SubAgentActivity',
            'send_message',
            'send_input',
            'spawn_agent',
            'followup_task',
            'interrupt_agent',
            'close_agent',
            'resume_agent',
        ):
            target = names.get(resolve(target, a), target)
            return ('← ' if event.kind == 'agent_message' else '→ ') + target
        return target

    def visible_event(a):
        if displayed and a.id in displayed:
            return displayed[a.id]
        return a.activities[-1] if a.activities else None

    def card_activity(a):
        if a.compacting(now):
            return '시작  ContextCompaction', a.summary or '컨텍스트 압축 중'
        if a.status == 'done':
            match = re.search(r'\*\*([^*]+)\*\*', a.final_answer)
            return '', clean(match[1] if match else a.final_answer or a.summary) or '작업 완료'
        event = visible_event(a)
        if event and event.kind == 'commentary' and event is not a.activities[-1]:
            return '', event.detail or '진행 설명 대기 중'
        if event and event.kind not in ('commentary', 'final_answer', 'task_started'):
            state = EVENT_STATES.get(event.state, event.state)
            if event.kind == 'ContextCompaction' and event.state == 'started':
                return '', a.summary or '압축 종료 기록 대기'
            if event.kind in ('task_failed', 'error', 'turn_aborted'):
                return '', a.summary or state
            if event.state == 'observed' and event.detail.startswith('SubAgentActivity'):
                state = '통신'
            return f'{state}  {event.kind}', target_name(a, event) or event.detail
        return '', a.summary or a.action or '진행 설명 대기 중'

    def card(a, x, y, n, main=False):
        title, col = status(a)
        done = a.status == 'done'
        accent = accents[a.id]
        border = 239 if done else CYAN if main else EDGE
        body = MUTED if done else TEXT
        for r in range(y, y + box):
            panels[r].append((x, x + n, 234 if done else PANEL))
        name = '◆ orchestrator' if main else f'{index[a.id]+1:02}  ' + names[a.id]
        name = fit(name, n - 6).rstrip()
        put(y, x, '╭─', border)
        put(y, x + 2, ' ' + name + ' ', accent, True)
        put(y, x + 4 + width(name), '─' * (n - 5 - width(name)) + '╮', border)
        for i in range(1, box - 1):
            put(y + i, x, '│', border)
            put(y + i, x + n - 1, '│', border)
        title = fit(title, n - 4).rstrip()
        put(y + 1, x + 2, title, col)
        tag = f'{len(members)} agents' if main else (a.task or a.role)
        if done and (a.elapsed_ms is not None or (a.started and a.ended)):
            tag = elapsed_text(a, now)
        elif a.compacting(now):
            tag = age(now - a.compact_started)
        elif a.compact_finished and 0 <= now - a.compact_finished < 12 and not done:
            tag = '압축 완료'
        tag = fit(tag, max(0, n - 5 - width(title))).rstrip()
        if tag:
            put(y + 1, x + n - 2 - width(tag), tag, MUTED if done else accent)
        label, target = card_activity(a)
        if label:
            if box == 5 and target:
                state, _, tool = label.partition('  ')
                short = {
                    'CommandExecution': '명령',
                    'FileChange': '파일',
                    'send_message': '전송',
                    'agent_message': '메시지',
                    'SubAgentActivity': '통신',
                }.get(tool, tool)
                label = f'{state} {short} {target}'
        # Keep the status and model anchored. Long text can use the breathing room.
        capacity = box - 4
        lines = []
        if label:
            lines.append((fit(label, n - 4), RED if label.startswith('실패') else body))
        while target and len(lines) < capacity:
            if len(lines) + 1 == capacity:
                line, target = fit(target, n - 4), ''
            else:
                line, target = split(target, n - 4)
                target = target.lstrip()
            lines.append((line, accent if label else body))
        top = y + 2 + (capacity - len(lines)) // 2
        for offset, (line, shade) in enumerate(lines):
            put(top + offset, x + 2, line, shade)
        observed_at = visible_event(a).ts if a.activities and not done else a.last
        stamp = age(now - observed_at) if observed_at else '—'
        info = a.model or (a.source if main else a.role) or '—'
        badge, _, tone = effort_badge(a)
        available = n - 4 - width(badge) - 1
        if a.tokens is not None and width(info) + width(token(a)) + width(stamp) + 2 <= available:
            stamp = token(a) + ' ' + stamp
        if width(info) + width(stamp) + 1 > available:
            stamp = ''
        info_width = available - (width(stamp) + 1 if stamp else 0)
        info = fit(info, info_width).rstrip()
        put(y + box - 2, x + 2, info, MUTED)
        put(y + box - 2, x + 3 + width(info), badge, tone, not done)
        put(y + box - 2, x + n - 2 - width(stamp), stamp, MUTED)
        put(y + box - 1, x, '╰' + '─' * (n - 2) + '╯', border)

    brand = ' CODEX-WATCH-KOR '
    panels[0].append((0, width(brand), CYAN))
    put(0, 0, brand, BG, True)
    view_x = width(brand) + 2
    if simple:
        view = 'list'
    view_name = fit(view.upper(), w - view_x - 10).rstrip()
    put(0, view_x, view_name, TEXT, True)
    label_x = view_x + width(view_name) + 2
    if label and w > label_x + 13:
        put(0, label_x, fit('·  ' + label, w - label_x - 10), MUTED)
    put(0, w - 9, time.strftime('%H:%M:%S'), MUTED)
    helptext = ' i 상세  u 토큰  o 파일맵  d 경고  g 그래프  t 트리  m 메시지  ←→ 세션  ↑↓ 페이지  ? 도움말  q 종료'
    if view == 'inspector':
        helptext = ' ← → 에이전트   ↑ ↓ 페이지   Esc 돌아가기   ? 도움말   q 종료'
    if w < width(helptext):
        helptext = ' i u o d g t m   ↑↓   ? 도움말  q 종료' if w >= 40 else ' i u o d   ? 도움말   q 종료'
    if warning:
        put(h - 1, 0, fit(warning, w), RED)
    else:
        pos = 0
        for word in helptext.split(' '):
            key = word.isascii() or word in ('←→', '↑↓', '←', '→', '↑', '↓', '?')
            put(h - 1, pos, word, CYAN if key else 250, key)
            pos += width(word) + 1
    if view == 'help' and not pair:
        pair = (Agent('help'), [])
    if not pair:
        put(3, 1, '최근 세션을 기다리는 중…', MUTED)
    else:
        root, members = pair
        tree = list(ordered(root, members))
        nodes = [a for a, _ in tree]
        accents = {
            a.id: PALETTE[i % len(PALETTE)] for i, a in enumerate(sorted(members, key=lambda a: a.id))
        }
        accents[root.id] = CYAN
        for a in nodes:
            if a.status == 'done':
                accents[a.id] = MUTED
        alerts = {a.id: msg for a in nodes if (msg := a.alert(now, stall_seconds))}
        names = {a.id: (a.name if a != root else 'main') for a in nodes}
        duplicates = Counter(names.values())
        for i, a in enumerate(nodes):
            if duplicates[names[a.id]] > 1:
                names[a.id] += f'#{i}'
        since = 0 if history else root.started
        resolve = resolver(nodes)
        messages = exchanges(nodes, since, resolve)
        agents = {a.id: a for a in nodes}
        changes = writes(nodes, now, since)
        collisions = {path for _, _, path, flag in changes if flag}
        latest, counts = {}, {}
        for ts, src, dst, kind, text in messages:
            if kind == 'failed':
                continue
            latest[src, dst] = ts
            counts[src, dst] = counts.get((src, dst), 0) + 1
        ownership = {(a.parent, a.id) for a in members if a.parent in names}
        links = ownership | set(latest)
        running = sum(a.state(now) == 'running' for a in members)
        graph = view == 'graph' and w >= 78 and h >= 23 and members
        stride = 4 if view == 'list' and h >= 15 else 2
        limit = worker_limit(w, h, view)
        kinds = {'spawn': '배정', 'message': '메시지', 'result': '결과', 'followup': '후속', 'failed': '전송 실패'}
        data = {
            'tree': tree,
            'messages': messages[::-1],
            'files': changes,
            'timeline': sorted(nodes, key=lambda a: a.started),
            'edges': sorted(links, key=lambda e: (-latest.get(e, 0), e)),
        }
        if view == 'timeline':
            history_rows = [(a, e) for a in nodes for e in a.activities if e.ts >= since]
            if history_rows:
                data['timeline'].append(None)
                data['timeline'].extend(sorted(history_rows, key=lambda row: row[1].ts, reverse=True))
        reports = {
            'inspector': 'AGENT INSPECTOR',
            'tokens': 'TOKEN ANALYTICS',
            'ownership': 'FILE OWNERSHIP  /  기록된 변경자',
            'alerts': 'STALL & LOOP DETECTION',
        }
        wide = w >= 78
        if wide:
            reports['tree'] = 'AGENT TREE    생성 관계  /  스레드 누적 토큰'
        if view in reports:
            report = None
            if view == 'inspector' and not 0 <= selection < len(nodes):
                report = [(f'이 세션의 번호 범위는 0~{len(nodes)-1}입니다. ← → 로 이동하세요.', PEACH)]
            elif view == 'inspector':
                selected = [root, *members][selection]
                reports[view] += f'    #{selection}   ← →'
                args = (
                    selected,
                    nodes,
                    names,
                    messages,
                    changes,
                    now,
                    status(selected)[0],
                    alerts.get(selected.id),
                )
                if wide:
                    data[view] = agent_dashboard(*args, w, accents)
                else:
                    report = inspector_rows(*args)
            elif view == 'tree':
                data[view] = tree_rows(tree, names, accents, status, now, w, 2 * len(tree) + 1 <= h - 5)
            elif view == 'ownership':
                if wide:
                    data[view] = file_rows(nodes, names, changes, accents, w)
                else:
                    report = ownership_rows(nodes, names, changes, accents)
            elif view == 'alerts':
                if wide:
                    data[view] = warning_rows(nodes, names, alerts, now, stall_seconds, w, accents)
                else:
                    report = alert_rows(nodes, names, alerts, now, stall_seconds)
            elif wide:
                data[view] = token_dashboard(nodes, names, now, budget, rates, w, accents)
            else:
                report = analytics_rows(nodes, names, now, budget, rates, compact=w < 74)
            if report is not None:
                data[view] = []
                for text, shade in report:
                    while text:
                        line, text = split(text, w - 3)
                        data[view].append([(1, line, shade, False)])
        if view == 'help':
            data['help'] = list(help_rows(w - 2))
        tree_header = None
        if view in data:
            limit = h - 5
            if wide and view == 'tree':
                tree_header = data[view].pop(0)
                limit -= 1
        size = len(data.get(view, members))
        pages = max(1, (size + limit - 1) // limit)
        if view == 'matrix':
            matrix_ids = [a.id for a in nodes] + sorted({uid for e in links for uid in e} - set(names))
            cols, lines_per_page = (w - 20) // 4, h - 6
            col_pages = (len(matrix_ids) + cols - 1) // cols
            pages = col_pages * ((len(matrix_ids) + lines_per_page - 1) // lines_per_page)
        page %= pages
        start = page * limit
        visible = members[start : start + limit]
        count = f'{running}/{len(members)} 진행' + (f'  {page+1}/{pages}p' if pages > 1 else '')
        if alerts:
            count = f'! 경고 {len(alerts)}  ' + count
        if collisions:
            count = f'! 파일 중복 {len(collisions)}  ' + count
        if width(count) > w - 12:
            count = f'경고{len(alerts)} 파일{len(collisions)} {running}/{len(members)} {page+1}/{pages}p'
        if view == 'help':
            count = f'{page+1}/{pages}p'
        put(
            1, 1, fit(f'{root.source}  /  {root.project}  ·  {clean(root.id)[-6:]}', w - width(count) - 3)
        )
        offset = w - width(count) - 1
        for field in count.split('  '):
            tone = RED if field.startswith('!') else GREEN if running and '진행' in field else MUTED
            put(1, offset, field, tone)
            offset += width(field) + 2

        def endpoint(uid):
            return names.get(uid, clean(uid))

        name_width = max([6] + [width(name) for name in names.values()])
        column_width = min(19, max(3, (w - 44) // 2), name_width)
        remaining = w - 16 - 2 * column_width

        def message_row(y, event):
            if y % 2:
                backgrounds[y] = 234
            n = column_width
            ts, src, dst, kind, text = event
            put(y, 1, time.strftime('%H:%M:%S', time.localtime(ts)), MUTED)
            put(y, 11, fit(endpoint(src), n), accents.get(src, MUTED))
            put(y, 11 + n, ' → ', 109)
            put(y, 14 + n, fit(endpoint(dst), n), accents.get(dst, MUTED))
            x = 15 + 2 * n
            if kind == 'failed':
                put(y, x, kinds[kind], RED)
                return
            status, role, body = message_fields(event, agents)
            # Reserve the same display cells across rows, including plaintext results.
            tone = {'spawn': PEACH, 'followup': 183, 'result': GREEN}.get(kind, 250)
            put(y, x, kinds.get(kind, kind), tone)
            if remaining >= 34:
                put(y, x + 8, status, MUTED)
                if role:
                    put(y, x + 15, '· ' + role, MUTED)
                offset = 28
            elif remaining >= 24:
                put(y, x + 7, status, MUTED)
                put(y, x + 14, role[:2], MUTED)
                offset = 19
            else:
                put(y, x + 7, status, MUTED)
                offset = 14
            if body and remaining > offset:
                put(y, x + offset, fit(body, remaining - offset), TEXT)

        if view == 'help':
            put(2, 1, fit('HELP    ↑ ↓ 페이지', w - 2), CYAN, True)
            for i, line in enumerate(data['help'][start : start + limit]):
                put(3 + i, 1, line, TEXT)
        elif view in reports:
            put(2, 1, fit(reports[view], w - 2), CYAN, True)
            visible_rows = data[view][start : start + limit]
            if tree_header:
                visible_rows.insert(0, tree_header)
            for i, cells in enumerate(visible_rows):
                y = 3 + i
                if cells and cells[0][1].startswith('── '):
                    backgrounds[y] = BAR
                elif cells and i % 2 == 0:
                    backgrounds[y] = 234
                for x, text, shade, bold in cells:
                    put(y, x, text, shade, bold)
        elif view == 'matrix':
            first_row, first_col = divmod(page, col_pages)
            first_row *= lines_per_page
            first_col *= cols
            put(2, 1, fit('행 → 열    + 생성    ● 통신    ◆ 둘 다    · 없음', w - 2), CYAN)
            put(3, 1, 'FROM  /  TO', MUTED)
            targets = matrix_ids[first_col : first_col + cols]
            for j, dst in enumerate(targets):
                put(3, 19 + 4 * j, fit(str(first_col + j + 1), 4), accents.get(dst, MUTED))
            for i, src in enumerate(matrix_ids[first_row : first_row + lines_per_page]):
                put(4 + i, 1, fit(f'{first_row+i+1:>2} {endpoint(src)}', 17), accents.get(src, MUTED))
                for j, dst in enumerate(targets):
                    e = (src, dst)
                    glyph = ('·', '+', '●', '◆')[int(e in ownership) + 2 * int(e in latest)]
                    col = (
                        GREEN
                        if e in latest and now - latest[e] < 3
                        else (accents.get(src, PEACH) if e in links else EDGE)
                    )
                    put(4 + i, 19 + 4 * j, glyph, col)
        elif view in data:
            headings = {
                'tree': 'AGENT TREE    생성 관계  /  스레드 누적 토큰',
                'edges': 'DIRECTED EDGES    출발 → 도착   /   생성 · 통신 횟수',
                'messages': 'MESSAGE BUS    최신순  /  송신 시도 포함',
                'files': 'FILE ACTIVITY    마지막 변경  /  ! 120초 내 복수 작성자',
                'timeline': 'LIVE TIMELINE    최근 작업 시작 ─ 마지막 기록',
            }
            put(2, 1, fit(headings[view], w - 2), CYAN, True)
            if not size:
                put(4, 1, '아직 관측된 기록이 없습니다.', MUTED)
            earliest = min((a.started or a.last for a in nodes if a.started or a.last), default=now)
            span = max(1, now - earliest)
            for i, row in enumerate(data[view][start : start + limit]):
                y = 3 + i
                if view == 'messages':
                    message_row(y, row)
                elif view == 'edges':
                    src, dst = row
                    n = min(26, (w - 15) // 2)
                    put(y, 1, fit(endpoint(src), n), accents.get(src, MUTED))
                    put(y, n + 1, ' → ', CYAN)
                    put(y, n + 4, fit(endpoint(dst), n), accents.get(dst, MUTED))
                    relation = '생성 ' if row in ownership else ''
                    if row in counts:
                        relation += f'×{counts[row]}  {age(now-latest[row])}'
                    put(y, n * 2 + 5, fit(relation, w - n * 2 - 6), PEACH)
                elif view == 'tree':
                    a, depth = row
                    title, col = status(a)
                    indent = '  ' * min(depth, max(0, (w - 40) // 3), 12)
                    prefix = '└ ' if depth else '◆ '
                    parent = ' ← ' + endpoint(a.parent) if a.parent else ''
                    badge, _, tone = effort_badge(a)
                    put(y, 1, fit(indent + prefix + names[a.id] + parent, w - 30), accents[a.id])
                    put(y, w - 29, badge, tone)
                    put(y, w - 23, fit(title, 10), col)
                    put(y, w - 12, fit(f'{a.tokens:,}' if a.tokens is not None else '—', 12))
                elif view == 'files':
                    ts, who, path, flag = row
                    put(y, 1, '!' if flag else '·', RED if flag else MUTED)
                    put(y, 3, time.strftime('%H:%M:%S', time.localtime(ts)), MUTED)
                    put(y, 12, fit(endpoint(who), 12), accents[who])
                    shown = clean(path)
                    if width(shown) > w - 26:
                        shown = '…' + split(shown[::-1], w - 27)[0][::-1]
                    put(y, 25, shown, RED if flag else TEXT)
                elif view == 'timeline':
                    if row is None:
                        backgrounds[y] = BAR
                        put(y, 1, '── EVENTS   최근 기록순', CYAN, True)
                        continue
                    if isinstance(row, tuple):
                        a, event = row
                        put(y, 1, time.strftime('%H:%M:%S', time.localtime(event.ts)), MUTED)
                        name_w = min(17, (w - 20) // 3)
                        put(y, 11, fit(names[a.id], name_w), accents[a.id])
                        put(
                            y,
                            12 + name_w,
                            EVENT_STATES.get(event.state, event.state),
                            RED if event.state == 'failed' else MUTED,
                        )
                        target = target_name(a, event) or event.detail
                        info = event.kind + ('  ' + target if target else '')
                        put(y, 18 + name_w, fit(info, w - 19 - name_w), TEXT)
                        continue
                    a = row
                    put(y, 1, fit(names[a.id], 12), accents[a.id])
                    put(
                        y,
                        14,
                        time.strftime('%H:%M:%S', time.localtime(a.started)) if a.started else '—',
                        MUTED,
                    )
                    status_width = 16 if w >= 65 else 10
                    n = w - 24 - status_width
                    lo = max(0, min(n - 1, int(((a.started or a.last) - earliest) / span * n)))
                    hi = max(lo, min(n - 1, int((a.last - earliest) / span * n)))
                    title, col = status(a)
                    if a.last:
                        put(y, 23 + lo, '━' * (hi - lo) + '●', accents[a.id])
                    put(y, w - status_width, fit(title, status_width), col)
        elif graph:
            box = card_height(h, len(visible))
            gap = min(4, max(2 if h >= 24 else 1, (h - 3 * box - 8) // 2))
            center, *slots = slots_for(len(visible), w, box, gap, top=2 if h == 24 else 3)
            index = {a.id: i for i, a in enumerate(visible)}
            index[root.id] = -1
            relations = tuple(
                sorted(
                    (index[u], index[v], 5 if (u, v) in ownership else 1)
                    for u, v in links
                    if u in index and v in index
                )
            )
            order = arrange(tuple(slots), relations, center, box)
            rects = []
            for a, (x, top, n) in zip([root] + visible, [center] + [slots[i] for i in order]):
                card(a, x, top, n, a is root)
                rects.append((a.id, x, top, n, box))
            end = max(r[2] + box for r in rects) + (2 if len(visible) <= 3 else 0)
            shown = {rect[0] for rect in rects}
            local = {e for e in links if e[0] in shown and e[1] in shown}
            family = ownership | {(v, u) for u, v in ownership}
            peers = local - family
            if not all_links and peers:
                src, dst = max(peers, key=lambda e: (latest.get(e, 0), e))
                local &= family | {(src, dst), (dst, src)}
            local_links = tuple(sorted(local))
            paths = routes(tuple(rects), local_links, w, end)
            ink = {}
            lights, heads = {}, {}
            for edge in sorted(paths, key=lambda e: latest.get(e, 0)):
                path, arrow = paths[edge]
                recent = edge in latest and now - latest[edge] < 3
                shade = accents.get(edge[0], PEACH) if recent else (109 if edge in peers else 244)
                if any(accents.get(uid) == MUTED for uid in edge):
                    shade = 242
                for i, point in enumerate(path):
                    glyph = stroke(path, i)
                    old = ink.get(point, ('',))[0]
                    if {old, glyph} == {'─', '│'}:
                        glyph = '┼'
                    elif {old, glyph} == {'╱', '╲'}:
                        glyph = '╳'
                    ink[point] = (glyph, shade)
                if edge in latest:
                    if len(path) == 1 and path[-1] in heads:
                        arrow = '↕' if arrow in ('▲', '▼') else '↔'
                    heads[path[-1]] = (arrow, shade)
                    elapsed = now - latest[edge]
                    if 0 <= elapsed < 3:
                        lights[path[int(elapsed * len(path) / 3)]] = ('●', GREEN)
            ink.update(lights)
            for point, (arrow, shade) in heads.items():
                ink[point] = (arrow, GREEN if point in lights else shade)
            for (x, r), (glyph, c) in ink.items():
                put(r, x, glyph, c, c == GREEN)
        else:
            for i, a in enumerate([root] + visible):
                y = 3 + stride * i
                title, col = status(a)
                name = '◆ orchestrator' if not i else '✳ ' + names[a.id] + ' · ' + a.task
                if a.model:
                    name += '  ' + a.model
                if a.tokens is not None:
                    name += '  ' + token(a) + ' tok'
                badge, _, tone = effort_badge(a)
                if not i and w < 42:
                    name = '◆ orchestrator' if w >= 39 else 'orchestrator'
                put(y, 1, fit(name, w - 25), accents[a.id], True)
                put(y, w - 24, badge, tone)
                if width(title) > 11:
                    title = title.removeprefix('! ').replace(' ×', '×')
                put(y, w - 18, fit(title, 11), col)
                stamp = a.compact_started if a.compacting(now) else a.last
                put(y, w - 6, age(now - stamp) if stamp else '—', MUTED)
                label, target = card_activity(a)
                text = '  '.join(part for part in (label, target) if part)
                if label and a.summary and a.summary != target:
                    text += '  ·  ' + a.summary
                for j in range(1, stride):
                    line, text = split(text, w - 4) if j < stride - 1 else (fit(text, w - 4), '')
                    put(y + j, 3, line, MUTED if a.status == "done" else TEXT)
            end = 3 + stride * (1 + len(visible))
        if view in ('graph', 'list'):
            heading = '── ACTIVITY   '
            if messages:
                heading += f'MESSAGE BUS ×{len(messages)}   '
            if links:
                heading += f'x 연결 {len(links)}   ' + ('c 간결하게' if all_links else 'c 전체 보기')
            backgrounds[end] = BAR
            put(end, 0, fit(heading, w), CYAN, True)
            room = max(0, h - end - 2)
            if messages:
                for i, event in enumerate(messages[-room:] if room else []):
                    message_row(end + 1 + i, event)
            else:
                events = sorted((ts, a.id, note) for a in nodes for ts, note in a.events if ts >= since)
                for i, (ts, who, note) in enumerate(events[-room:] if room else []):
                    put(end + 1 + i, 1, time.strftime('%H:%M:%S', time.localtime(ts)), MUTED)
                    put(end + 1 + i, 11, fit(names[who], 11), accents[who])
                    put(end + 1 + i, 23, fit(note, w - 24))
    lines = []
    for y, row in enumerate(rows):
        x, line = 0, ''
        base = backgrounds.get(y, BG)

        def paint(start, s, fg, bold=False):
            if not color or not s:
                return s
            bg = next((shade for l, r, shade in panels[y] if l <= start < r), base)
            return f'\033[{1 if bold else 22};38;5;{fg};48;5;{bg}m{s}'

        for pos, s, c, bold in sorted(row):
            if pos < x:
                continue
            line += paint(x, ' ' * (pos - x), TEXT)
            line += paint(pos, s, c, bold)
            x = pos + width(s)
        lines.append(line + paint(x, ' ' * (w - x), TEXT) + '\033[0m' if color else line.rstrip())
    return '\n'.join(lines)
