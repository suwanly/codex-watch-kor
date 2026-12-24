"""Resolve observed messages separately from the agent ownership tree."""
from collections import defaultdict, deque
from functools import lru_cache
import posixpath
from itertools import combinations, permutations

from .monitor import clean


def resolver(nodes):
    ids = {a.id: a for a in nodes}
    paths, aliases = defaultdict(set), defaultdict(set)
    for a in ids.values():
        if a.path:
            paths[a.path].add(a.id)
        if not a.parent:
            paths['/root'].add(a.id)
        for key in (a.name, a.task):
            if key:
                aliases[key].add(a.id)

    def resolve(value, owner):
        if value in ids:
            return value
        if not value:
            return '?'
        if not value.startswith('/') and owner.path:
            relative = posixpath.normpath(posixpath.join(owner.path, value))
            if len(paths.get(relative, ())) == 1:
                return next(iter(paths[relative]))
        candidates = paths.get(value) or aliases.get(value) or ()
        return next(iter(candidates)) if len(candidates) == 1 else '?' + clean(value)

    return resolve


def exchanges(nodes, since=0, resolve=None):
    ids = {a.id: a for a in nodes}
    resolve = resolve or resolver(ids.values())
    observed = []
    for a in ids.values():
        for ts, src, dst, kind, text in a.messages:
            if ts >= since:
                observed.append((ts, resolve(src, a), resolve(dst, a), kind, text, src == a.id))
    # Match one outgoing call to at most one incoming envelope. Keep retries.
    events, pending = [], defaultdict(deque)
    for ts, src, dst, kind, text, sent in sorted(observed, key=lambda e: e[0]):
        key = (src, dst, kind, not sent)
        queue = pending[key]
        # A busy recipient can log delivery well after the send. In the
        # reverse direction only allow a small timestamp skew.
        window = 8 if sent else 90
        while queue and ts - events[queue[0]][0] > window:
            queue.popleft()
        # Receipts can arrive out of order. Prefer matching plaintext to
        # opaque envelopes, keeping FIFO order among equivalent candidates.
        match = None
        for i in queue:
            old = events[i][4]
            if not text or old == text:
                match = i
                break
            if not old and match is None:
                match = i
        if match is not None:
            queue.remove(match)
            stamp, _, _, _, old = events[match]
            body = old or text
            if not body and (old is None or text is None):
                body = None
            events[match] = (stamp, src, dst, kind, body)
        else:
            pending[src, dst, kind, sent].append(len(events))
            events.append((ts, src, dst, kind, text))
    return events


def ordered(root, members):
    """Iterative pre-order, retaining orphans and tolerating damaged parent links."""
    children = defaultdict(list)
    for a in sorted(members, key=lambda a: (a.created, a.id)):
        children[a.parent].append(a)
    seen = set()
    for top in [root] + members:
        stack = [(top, 0)]
        while stack:
            a, depth = stack.pop()
            if a.id in seen:
                continue
            seen.add(a.id)
            yield a, depth
            stack.extend((child, depth + 1) for child in reversed(children[a.id]))


def writes(nodes, now, since=0):
    by_path = defaultdict(list)
    for a in nodes:
        for path, ts in a.files.items():
            if ts >= since:
                by_path[path].append((ts, a.id))
    changes = []
    for path, entries in by_path.items():
        conflict = sum(0 <= now - ts <= 120 for ts, _ in entries) > 1
        for ts, who in entries:
            changes.append((ts, who, path, conflict and 0 <= now - ts <= 120))
    return sorted(changes, reverse=True)


@lru_cache(maxsize=24)
def _geometry(slots, center, box):
    """Measure each possible card-to-card route once per terminal layout."""
    rects = tuple((i, *slot, box) for i, slot in enumerate(slots)) + ((-1, *center, box),)
    width = max(x + n for _, x, _, n, _ in rects) + 1
    height = max(y + box for _, _, y, _, _ in rects) + (2 if len(slots) <= 3 else 0)
    pairs = tuple(combinations(range(-1, len(slots)), 2))
    paths = routes(rects, pairs, width, height)
    costs, footprints = {}, {}
    for edge in pairs:
        path, arrow = paths.get(edge, ([], ''))
        # Sample segment midpoints too, so crossing diagonals between two
        # terminal cells are detected even when the endpoints don't overlap.
        cells = {(2 * x, 2 * y) for x, y in path}
        cells.update((x + u, y + v) for (x, y), (u, v) in zip(path, path[1:]))
        footprints[edge] = cells
        a, b = (center if i == -1 else slots[i] for i in edge)
        dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
        detour = (not dy and arrow in ('▲', '▼')) or (dy and arrow in ('◀', '▶'))
        costs[edge] = (dx + 2 * dy + 3 * len(path) + (width if detour else 0)) if path else 10 * width

    # Both directions share one visual lane. Store only overlapping lanes.
    crossings = []
    for a, b in combinations(pairs, 2):
        overlap = len(footprints[a] & footprints[b])
        if overlap:
            crossings.append((a, b, width + 4 * overlap))
    return costs, crossings


@lru_cache(maxsize=32)
def arrange(slots, relations, center=None, box=6):
    """Choose the least cluttered assignment of up to six workers to fixed slots.

    Root is -1. Traffic frequency and direction never reshuffle cards.
    """
    identity = tuple(range(len(slots)))
    if len(slots) < 3 or not relations:
        return identity
    if center is None:
        xs, ys, widths = zip(*slots)
        center = (
            (min(xs) + max(xs)) // 2,
            sorted(ys)[len(ys) // 2] if len(slots) != 4 else (min(ys) + max(ys)) // 2,
            widths[0],
        )
    weights = {}
    for src, dst, weight in relations:
        if src != dst:
            edge = (min(src, dst), max(src, dst))
            weights[edge] = max(weights.get(edge, 0), weight)
    costs, crossings = _geometry(slots, center, box)

    def score(order):
        positions = order + (-1,)
        active = {}
        total = 0
        for (i, j), weight in weights.items():
            u, v = positions[i], positions[j]
            edge = (u, v) if u < v else (v, u)
            active[edge] = weight
            total += costs[edge] * weight
        for left, right, penalty in crossings:
            if left in active and right in active:
                total += penalty * max(active[left], active[right])
        return total, sum(i != j for i, j in enumerate(order))

    return min(permutations(identity), key=score)


def slots_for(count, w, box, gap, top=3):
    """Root first, then mirror paired cards around its center line."""
    n = (w - 14) // 3
    mid = (w - n) // 2
    y = top + box + gap if count >= 3 else 4
    low = y + box + gap
    if count == 1:
        left = (w - 2 * n - 7) // 2
        return [(left, y, n), (w - n - left, y, n)]
    center = (mid, y, n)
    sides = [(1, y, n), (w - n - 1, y, n)]

    def pair(row):
        return [(w // 6, row, n), (w - w // 6 - n, row, n)]

    if count == 2:
        return [center, *sides]
    if count == 3:
        return [center, *sides, (mid, top, n)]
    if count == 4:
        return [center, *pair(top), *pair(low)]
    if count == 5:
        return [center, *sides, *pair(top), (mid, low, n)]
    return [center, *sides, *pair(top), *pair(low)]


def straight(a, b, free):
    """Use facing card borders so reverse traffic follows the same line."""
    x, y, w, h = a
    u, v, n, m = b
    if y == v and x != u:
        right = x < u
        first, last = (x + w, u) if right else (x - 1, u + n - 1)
        step = 1 if right else -1
        # A third card in the same row can block the center line. In that
        # case put one straight bridge just outside the row, with short tips.
        for row in (y + h // 2, y + h + 1, y + h, y - 2, y - 1):
            path = [(col, row) for col in range(first, last, step)]
            if row != y + h // 2:
                path = [(first - step, row), *path, (last, row)]
            if path and all(map(free, path)):
                if row == y + h // 2:
                    return path, '▶' if right else '◀'
                return path, '▲' if row > y else '▼'
    if y + h <= v or v + m <= y:
        down = y < v
        top, bottom = (a, b) if down else (b, a)
        tx, ty, tw, th = top
        bx, by, bw, _ = bottom
        gap = by - ty - th
        if gap <= 0:
            return None
        dx = (bx + bw // 2) - (tx + tw // 2)
        slope = (1 if dx > 0 else -1) if dx and gap > 1 else 0
        # Most terminal cells are twice as tall as they are wide. Rasterize
        # two columns per row when there is enough horizontal clearance.
        stride = 2 if slope and abs(dx) >= 2 * gap - 1 else 1
        for step, cells in dict.fromkeys(((slope, stride), (slope, 1), (0, 1))):
            delta = step * (gap * cells - 1)
            left = max(tx, bx - delta)
            right = min(tx + tw, bx + bw - delta)
            mid = (left + right - 1 + int(dx < 0)) // 2
            for start in sorted(range(left, right), key=lambda i: abs(i - mid)):
                path = [(start + i * step, ty + th + i // cells) for i in range(gap * cells)]
                if all(map(free, path)):
                    if down:
                        return path, {-1: '↙', 0: '▼', 1: '↘'}[step]
                    return path[::-1], {-1: '↗', 0: '▲', 1: '↖'}[step]
        # Span separated corners directly, even at shallow angles.
        start, finish = (tx + tw - 1, bx) if dx > 0 else (tx, bx + bw - 1)
        steps = abs(finish - start)
        if steps >= gap and gap >= 2:
            sign = 1 if finish > start else -1
            path = [(start + i * sign, ty + th + round((gap - 1) * i / steps)) for i in range(steps + 1)]
            if all(map(free, path)):
                if down:
                    return path, '↘' if sign > 0 else '↙'
                return path[::-1], '↖' if sign > 0 else '↗'
    return None


def stroke(path, index):
    """Choose the line glyph at a point, including fallback route corners."""
    if len(path) < 2:
        return '·'
    x, y = path[index]
    dx = path[-1][0] - path[0][0]
    dy = path[-1][1] - path[0][1]
    if dy and abs(dx) == len(path) - 1 == 2 * abs(dy) + 1:
        # Mirror paired dots around the vertical axis, independent of travel.
        pair = '⠑⢄' if dx * dy > 0 else '⡠⠊'
        return pair[(x - min(path[0][0], path[-1][0])) % 2]
    if 0 < abs(dy) < abs(dx) == len(path) - 1:
        # Two by four dots per character keep a shallow line visually straight.
        dots = 0
        for column, bits in enumerate(((1, 2, 4, 64), (8, 16, 32, 128))):
            offset = (x - path[0][0] + (column - 0.5) / 2) * dy / dx
            subrow = round((path[0][1] - y + offset) * 4 + 1.5)
            dots |= bits[min(3, max(0, subrow))]
        return chr(0x2800 + dots)
    before = path[max(0, index - 1)]
    after = path[min(len(path) - 1, index + 1)]
    if before[1] == after[1]:
        return '─'
    if before[0] == after[0]:
        return '│'
    if index and index + 1 < len(path) and (before[0] == x or before[1] == y):
        return {(True, True): '╭', (True, False): '╰', (False, True): '╮', (False, False): '╯'}[
            (max(before[0], after[0]) > x, max(before[1], after[1]) > y)
        ]
    return '╲' if (after[0] - before[0]) * (after[1] - before[1]) > 0 else '╱'


@lru_cache(maxsize=24)
def routes(rects, links, w, h):
    """Route edges through empty character cells, never through a card."""
    boxes = {r[0]: r[1:] for r in rects}
    blocked, ports = set(), {}
    for key, x, y, n, height in rects:
        blocked.update((i, j) for i in range(x, x + n) for j in range(y, y + height))
        ports[key] = {
            (x - 1, y + height // 2): '▶',
            (x + n, y + height // 2): '◀',
            (x + n // 2, y - 1): '▼',
            (x + n // 2, y + height): '▲',
        }

    def free(p):
        return 0 <= p[0] < w and 2 <= p[1] < h and p not in blocked

    paths = {}
    for src, dst in links:
        if src not in ports or dst not in ports:
            continue
        if src == dst:
            p = next((p for p in ports[src] if free(p)), None)
            if p:
                paths[src, dst] = ([p], '↻')
            continue
        direct = straight(boxes[src], boxes[dst], free)
        if direct:
            paths[src, dst] = direct
            continue
        origins = [p for p in ports[src] if free(p)]
        queue = deque(origins)
        prev = dict.fromkeys(origins)
        while queue:
            p = queue.popleft()
            if p in ports[dst]:
                path = [p]
                while prev[path[-1]] is not None:
                    path.append(prev[path[-1]])
                paths[src, dst] = (path[::-1], ports[dst][p])
                break
            x, y = p
            for q in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if free(q) and q not in prev:
                    queue.append(q)
                    prev[q] = p
    return paths
