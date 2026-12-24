"""Terminal cells for the live tree, warning details and file map."""
from collections import defaultdict
from pathlib import PurePosixPath

from .details import clock, duration, effort_badge

CYAN, GREEN, RED, TEXT, MUTED, PEACH = 117, 121, 210, 253, 247, 216


def section(title):
    return [(1, '── ' + title, CYAN, True)]


def tree_rows(tree, names, accents, status, now, w, expanded):
    from .ui import fit, age

    last = {a.parent: a.id for a, _ in tree}
    guides = []
    rows = []
    name_end = min(w // 3, w - 58)
    model = w - 44
    rows.append(
        [
            (1, '── AGENT', CYAN, True),
            (name_end, 'BACKBONE', MUTED, True),
            (model, '추론', MUTED, False),
            (model + 7, '상태', MUTED, False),
            (w - 13, '토큰', MUTED, False),
            (w - 7, '최근', MUTED, False),
        ]
    )
    for a, depth in tree:
        guides = guides[: max(0, depth - 1)]
        tail = last.get(a.parent) == a.id
        prefix = ''.join(guides) + ('└─ ' if tail else '├─ ') if depth else '◆ '
        if depth:
            guides.append('   ' if tail else '│  ')
        cap = max(3, (name_end - 12) // 3 * 3)
        if len(prefix) > cap:
            prefix = '…  ' + prefix[-(cap - 3) :]
        badge, _, tone = effort_badge(a)
        title, col = status(a)
        value = f'{a.tokens:,}' if a.tokens is not None else '—'
        stamp = age(now - a.last) if a.last else '—'
        rows.append(
            [
                (1, prefix, 244 if depth else CYAN, False),
                (1 + len(prefix), fit(names[a.id], name_end - 2 - len(prefix)), accents[a.id], True),
                (
                    name_end,
                    fit(a.model or '—', model - name_end - 1),
                    MUTED if a.status == 'done' else TEXT,
                    False,
                ),
                (model, badge, tone, True),
                (model + 7, fit(title, 15), col, False),
                (w - 21, fit(value, 12).rstrip().rjust(12), MUTED if a.status == 'done' else TEXT, False),
                (w - 7, fit(stamp, 6), MUTED, False),
            ]
        )
        if expanded:
            stem = ''.join(guides) if depth else '  '
            stem = stem[-len(prefix) :]
            context = '  ·  '.join(t for t in (a.task, a.summary or a.action) if t)
            rows.append(
                [
                    (1, stem, 242, False),
                    (1 + len(prefix), fit(context or '—', w - len(prefix) - 3), MUTED, False),
                ]
            )
    return rows


def warning_rows(nodes, names, alerts, now, threshold, w, accents):
    from .ui import fit, split

    rules = [('정체', f'{threshold}초 이상 무활동'), ('호출', '120초 내 동일 호출 5회'), ('실패', '동일 명령 3회 / 120초')]
    counts, labels = [], []
    for i, (key, rule) in enumerate(rules):
        n = sum(v.startswith(key) for v in alerts.values())
        x = 2 + i * ((w - 2) // 3)
        counts.append(
            (x, f'{"!" if n else "○"}  {key}{" 의심" if not i else " 반복"}   {n}', RED if n else MUTED, True)
        )
        labels.append((x, fit(rule, (w - 2) // 3 - 1), MUTED, False))
    rows = [[], counts, labels, [], section(f'경고   {len(alerts)}')]
    if not alerts:
        rows.append([(2, '✓  현재 감지된 정체·반복 없음', GREEN, True)])
    for a in nodes:
        if a.id not in alerts:
            continue
        rows.append(
            [
                (2, '!', RED, True),
                (5, fit(names[a.id], 21), accents[a.id], True),
                (27, alerts[a.id], RED, True),
                (w - 29, f'마지막 활동  {duration(now-a.last)} 전', MUTED, False),
            ]
        )
        for label, text in [('현재 활동', a.action), ('최근 설명', a.summary or '공개 설명 없음')]:
            first = True
            while text:
                line, text = split(text, w - 18)
                rows.append([(5, label if first else '', MUTED, False), (16, line, TEXT, False)])
                first = False
        rows.append([])
    rows.append(section('에이전트별 최근 활동'))
    for a in nodes:
        label = alerts.get(a.id) or ('압축 중' if a.compacting(now) else a.action or '—')
        rows.append(
            [
                (2, fit(names[a.id], 20), accents[a.id], True),
                (24, clock(a.last), MUTED, False),
                (35, fit(label, 19), RED if a.id in alerts else MUTED, False),
                (
                    56,
                    fit(a.summary or a.task or '—', w - 58),
                    MUTED if a.status == 'done' else TEXT,
                    False,
                ),
            ]
        )
    return rows


def file_rows(nodes, names, changes, accents, w):
    from .ui import fit, split

    files = defaultdict(list)
    for stamp, uid, path, flag in changes:
        files[path].append((stamp, uid, flag))
    shared = sum(any(v[2] for v in entries) for entries in files.values())
    rows = [
        [
            (2, f'파일  {len(files)}', TEXT, True),
            (21, f'변경자  {len({v[1] for v in changes})}', TEXT, True),
            (42, f'120초 내 중복 변경  {shared}', RED if shared else MUTED, True),
        ],
        [],
    ]
    if not files:
        return rows + [[(2, '확인된 파일 변경 없음 · 구조화된 성공 기록만 표시합니다.', MUTED, False)]]
    mid = w // 2
    rows.append(
        [
            (1, '── 파일 경로', CYAN, True),
            (mid, '변경자', MUTED, True),
            (w - 24, '변경 시각', MUTED, True),
            (w - 11, '중복', MUTED, True),
        ]
    )
    previous = None
    for path, entries in sorted(files.items()):
        p = PurePosixPath(path)
        if nodes[0].cwd and p.is_relative_to(nodes[0].cwd):
            p = p.relative_to(nodes[0].cwd)
        if p.parent != previous:
            folder = '▾ ' + str(p.parent).rstrip('/') + '/'
            while folder:
                line, folder = split(folder, w - 4)
                rows.append([(2, line, CYAN, True)])
            previous = p.parent
        duplicate = any(flag for _, _, flag in entries)
        label = ('! ' if duplicate else '└ ') + p.name
        for stamp, uid, flag in entries:
            line, label = split(label, mid - 6)
            rows.append(
                [
                    (4, line, RED if duplicate else TEXT, False),
                    (mid, fit(names[uid], w - mid - 25), accents[uid], True),
                    (w - 24, clock(stamp), MUTED, False),
                    (w - 11, '! 중복' if flag else '—', RED if flag else MUTED, False),
                ]
            )
        while label:
            line, label = split(label, mid - 6)
            rows.append([(4, line, TEXT, False)])
    return rows
