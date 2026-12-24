"""Summarize recorded thread counters, account limits and optional local budgets."""
import time
import unicodedata
from decimal import Decimal, InvalidOperation

from .monitor import clean

CYAN, PEACH, GREEN, RED, TEXT, MUTED = 117, 216, 121, 210, 253, 247
KEYS = ('input_tokens', 'cached_input_tokens', 'output_tokens', 'total_tokens')


def _number(value):
    try:
        n = Decimal(str(value))
    except (ValueError, InvalidOperation):
        return None
    return n if n.is_finite() and 0 <= n < Decimal('1e30') else None


def _clock(timestamp):
    if type(timestamp) not in (float, int) or timestamp <= 0:
        return None
    try:
        return time.strftime('%m/%d %H:%M', time.localtime(timestamp))
    except (OverflowError, ValueError, TypeError, OSError):
        return None


def _quota_snapshot(nodes, now):
    snapshots = sorted(
        (a for a in nodes if isinstance(a.limits, dict) and a.limits and _clock(a.limits_at)),
        key=lambda a: a.limits_at,
        reverse=True,
    )
    for a in snapshots:
        limits = a.limits
        rows = []
        for key, label in (('primary', '기본'), ('secondary', '추가')):
            window = limits.get(key)
            if not isinstance(window, dict):
                continue
            used = _number(window.get('used_percent'))
            if used is None or used > 100:
                continue
            minutes = window.get('window_minutes')
            if type(minutes) is int and minutes > 0:
                label = {10080: '주간', 1440: '일일'}.get(minutes, f'{minutes}분')
                if minutes % 60 == 0 and minutes < 1440:
                    label = f'{minutes//60}시간'
            reset = window.get('resets_at')
            stamp = _clock(reset)
            if stamp and reset <= now:
                rows.append((label, None, '갱신 시각 지남 · 새 기록 대기', MUTED))
                continue
            remaining = 100 - used
            color = RED if remaining <= 10 else GREEN
            when = f'{stamp} 갱신' if stamp else '갱신 시각 미기록'
            rows.append((label, remaining, when, color))
        credits = limits.get('credits')
        credit = None
        if isinstance(credits, dict):
            balance = _number(credits.get('balance'))
            if credits.get('unlimited') is True:
                credit = '무제한'
            elif balance is not None:
                credit = f'{balance:g}'
        if rows or credit is not None:
            return _clock(a.limits_at), rows, credit if credit is not None else '미기록'
    return None, [], None


def _quota_rows(nodes, now):
    stamp, windows, credit = _quota_snapshot(nodes, now)
    if not stamp:
        yield ('계정 한도 및 크레딧 기록 없음', MUTED)
        return
    yield (f'계정 한도   ·   {stamp} 기록', CYAN)
    for label, remaining, when, color in windows:
        detail = f'{remaining:g}% 남음   ·   {when}' if remaining is not None else when
        yield (f'{label} 한도   {detail}', color)
    yield (f'잔여 크레딧   {credit}', TEXT)


def _counters(a):
    data = a.usage_data or {}
    values = []
    for key in KEYS:
        value = data.get(key)
        if key == 'total_tokens' and value is None:
            value = a.tokens
        values.append(value if type(value) is int and 0 <= value < 10**20 else None)
    return values


def _cost_rows(counters, budget, rates):
    prices = [_number(price) for price in rates] if rates else []
    if len(prices) != 3 or None in prices:
        yield ('예상 비용 미표시 · --rates 입력,캐시,출력 설정 필요', MUTED)
        return
    cost = Decimal(0)
    for inp, cached, out, total in counters:
        if None in (inp, cached, out) or cached > inp or (total is not None and inp + out != total):
            yield ('비용 및 잔여 예산 계산 보류 · 토큰 세부 기록 부족 또는 불일치', PEACH)
            return
        cost += ((inp - cached) * prices[0] + cached * prices[1] + out * prices[2]) / 1_000_000
    budget = _number(budget)
    text = f'예상 비용 ${cost:,.4f}'
    color = TEXT
    if budget is not None:
        left = budget - cost
        if left < 0:
            text += f'   ·   예산 초과 ${-left:,.4f}'
            color = RED
        else:
            text += f'   ·   잔여 예산 ${left:,.4f} / ${budget:,.2f}'
            color = GREEN
    else:
        text += '   ·   잔여 예산 계산은 --budget 설정 필요'
    yield (text, color)
    yield ('표시된 스레드에 동일 단가 적용 · 실제 청구액과 다를 수 있음', MUTED)


def _name(value):
    result = ''
    space = 14
    for ch in clean(value):
        cells = 2 if unicodedata.east_asian_width(ch) in 'WF' else 1
        if cells > space:
            break
        result += ch
        space -= cells
    return result + ' ' * space


def _columns(name, values):
    return _name(name) + ''.join(f'{n:,}'.rjust(14) if n is not None else '—'.rjust(14) for n in values)


def analytics_rows(nodes, names, now, budget=None, rates=None, compact=False):
    """Build rows for selected agents only. Cached tokens are a subset of input."""
    nodes = list(nodes)
    rows = list(_quota_rows(nodes, now))
    if not nodes:
        return rows + [('표시할 스레드가 없습니다.', MUTED)]
    values = [_counters(a) for a in nodes]
    rows.extend(_cost_rows(values, budget, rates))
    rows.append(('스레드 누적   ·   캐시는 입력에 포함', CYAN))
    totals = [None if None in col else sum(col) for col in zip(*values)]
    if not compact:
        rows.append(('에이전트               입력      캐시 입력          출력          합계', MUTED))
    entries = [('합계', totals, CYAN)] + [
        (names.get(a.id, a.id), counters, MUTED if a.status == 'done' else TEXT)
        for a, counters in zip(nodes, values)
    ]
    for name, counters, color in entries:
        if compact:
            inp, cached, out, total = [f'{n:,}' if n is not None else '—' for n in counters]
            rows.extend(
                [(f'{name}   합계 {total}', color), (f'  입력 {inp}   캐시 {cached}   출력 {out}', MUTED)]
            )
        else:
            rows.append((_columns(name, counters), color))
    if None in totals:
        rows.append(('— 미기록 항목은 합계도 생략합니다.', MUTED))
    return rows


def dashboard_rows(nodes, names, now, budget, rates, w, accents):
    """Wide token dashboard. Coordinates are terminal cells, including both margins."""
    from .ui import fit, split, width

    nodes = list(nodes)
    rows = []

    def note(text, color):
        while text:
            line, text = split(text, w - 5)
            rows.append([(3, line, color, False)])

    def heading(title):
        rows.append([(1, '── ' + title, CYAN, True)])

    def bar(x, size, ratio, tone):
        filled = round(size * ratio)
        return [(x, '━' * filled, tone, False), (x + filled, '─' * (size - filled), 240, False)]

    stamp, windows, credit = _quota_snapshot(nodes, now)
    heading('계정 한도' + (f'   ·   {stamp} 기록' if stamp else ''))
    if not stamp:
        note('계정 한도 및 크레딧 기록 없음', MUTED)
    for label, remaining, when, color in windows:
        if remaining is None:
            note(f'{label} 한도   {when}', color)
            continue
        pct = f'{remaining:g}% 남음'
        if width(pct) > 16 or width(label) > 10:
            note(f'{label} 한도   {pct}   ·   {when}', color)
            continue
        rows.append(
            [
                (3, label + ' 한도', TEXT, False),
                *bar(19, w - 68, float(remaining / 100), color),
                (w - 46, pct, color, True),
                (w - 28, when, MUTED, False),
            ]
        )
    if credit is not None:
        note(f'잔여 크레딧   {credit}', TEXT)
    if not nodes:
        note('표시할 스레드가 없습니다.', MUTED)
        return rows

    values = [_counters(a) for a in nodes]
    totals = [None if None in col else sum(col) for col in zip(*values)]
    rows.append([])
    heading('스레드 누적   ·   캐시는 입력에 포함')
    labels = ['입력', '캐시 입력', '출력', '합계']
    stride = 13 if w >= 90 else 11
    ends = [w - 2 - i * stride for i in (3, 2, 1, 0)]
    bar_x = 20 if w >= 90 else 16
    bar_size = w - 4 * stride - bar_x - 10
    rows.append(
        [(3, '에이전트', MUTED, False), (bar_x, '사용 비중', MUTED, False)]
        + [(end - width(label), label, MUTED, False) for end, label in zip(ends, labels)]
    )

    def entry(name, counters, color, bold=False):
        nums = [f'{value:,}' if value is not None else '—' for value in counters]
        if any(len(n) >= stride for n in nums):
            note(name + '   ' + '   '.join(f'{k} {n}' for k, n in zip(labels, nums)), color)
            return
        row = [(3, fit(name, bar_x - 5), color, bold)]
        if totals[3] and counters[3] is not None:
            ratio = counters[3] / totals[3]
            row.extend(bar(bar_x, bar_size, ratio, color))
            row.append((bar_x + 1 + bar_size, f'{ratio:6.1%}', color, bold))
        else:
            row.append((bar_x, '—', MUTED, False))
        row.extend(
            (end - len(n), n, color if bold or i == 3 else 250, bold or i == 3)
            for i, (end, n) in enumerate(zip(ends, nums))
        )
        rows.append(row)

    entry('합계', totals, CYAN, True)
    for a, counters in zip(nodes, values):
        entry(names.get(a.id, a.id), counters, accents.get(a.id, TEXT))
    if None in totals:
        note('— 미기록 항목은 합계도 생략합니다.', MUTED)
    rows.append([])
    heading('비용 및 예산')
    for text, color in _cost_rows(values, budget, rates):
        note(text, color)
    return rows
