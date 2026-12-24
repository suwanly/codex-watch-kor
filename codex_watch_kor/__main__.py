import argparse
from decimal import Decimal, InvalidOperation
import os
import select
import shutil
import sys
import tempfile
import termios
import time
import tty
from pathlib import Path

from .monitor import Monitor, groups
from .compaction import StartSignals
from .ui import render, worker_limit
from .playback import CardPlayback


VIEWS = (
    'graph',
    'tree',
    'edges',
    'messages',
    'files',
    'timeline',
    'list',
    'matrix',
    'inspector',
    'tokens',
    'ownership',
    'alerts',
)


FRAME_NS = 100_000_000


def frame_diff(screen, previous):
    """Update only changed terminal rows. Repaint in full after a resize."""
    if previous is None or len(previous) != len(screen):
        return '\033[H' + '\033[K\r\n'.join(screen) + '\033[K\033[J'
    return ''.join(
        f'\033[{i};1H{line}\033[K' for i, line in enumerate(screen, 1) if line != previous[i - 1]
    )


def run(args, folder):
    monitor = Monitor(folder, args.hours)
    signals = None if args.demo or args.sessions or args.jsonl_only else StartSignals(folder.parent)
    live = sys.stdin.isatty() and sys.stdout.isatty() and not args.once
    pinned, page, history = None, 0, False
    view = 'list' if args.list else args.view
    shortcuts = dict(zip('gtxmflvbiuod', VIEWS))
    selection = args.agent
    focused_id = None
    return_page = 0
    return_view = 'graph'
    pending_key = None
    help_open = False
    help_page = 0
    all_links = False
    next_demo, demo_step = time.monotonic() + 3, 0
    previous = last_lines = last_size = None
    playback = CardPlayback()
    start_ns = time.monotonic_ns()
    last_tick = -1
    if live:
        old = termios.tcgetattr(0)
    try:
        if live:
            tty.setcbreak(0)
            print('\033[?1049h\033[?25l', end='', flush=True)
        while True:
            # Fixed time slots avoid adding parsing or rendering time to every interval.
            # Skip missed slots after a long read instead of replaying overdue polls.
            tick_no = (time.monotonic_ns() - start_ns) // FRAME_NS
            if tick_no // 2 != last_tick // 2:
                discover = tick_no // 10 != last_tick // 10
                cold = tick_no // 50 != last_tick // 50
                if args.demo and time.monotonic() >= next_demo:
                    from .demo import tick

                    tick(folder, demo_step)
                    demo_step += 1
                    next_demo = time.monotonic() + 3
                agents = monitor.scan(discover=discover, include_inactive=cold)
                if signals and discover:
                    signals.update(agents, time.time())
            last_tick = tick_no
            pairs = groups(agents, history)
            ids = [r.id for r, _ in pairs]
            if pinned not in ids:
                pinned = None
            idx = ids.index(pinned) if pinned else 0
            pair = pairs[idx] if pairs else None
            if previous != (ids[idx] if ids else None):
                page = return_page = 0
                selection = args.agent
                focused_id = None
                previous = ids[idx] if ids else None
            if view == 'inspector' and pair:
                # Discovery can insert an older sibling ahead of the open card.
                workers = [pair[0].id, *(a.id for a in pair[1])]
                if focused_id is not None:
                    if focused_id in workers:
                        selection = workers.index(focused_id)
                    else:
                        selection = page = 0
                focused_id = workers[selection] if selection < len(workers) else None
            else:
                focused_id = None
            w, h = shutil.get_terminal_size((110, 34))
            label = ('DEMO ' if args.demo else '') + ('PIN' if pinned else 'AUTO')
            label += f'  {idx+1 if ids else 0}/{len(ids)}' + ('  HISTORY' if history else '')
            warn = (
                '로그 경로 없음 · q 종료'
                if not folder.is_dir()
                else (f'읽기 오류 {monitor.errors}건 · q 종료' if monitor.errors else '')
            )
            graph_live = live and view == 'graph' and not help_open and w >= 79 and h >= 23
            displayed = playback.update(pair if graph_live else None, time.monotonic())
            screen = render(
                pair,
                w - 1,
                h,
                label,
                help_page if help_open else page,
                warning=warn,
                history=history,
                selection=selection,
                budget=args.budget,
                rates=args.rates,
                stall_seconds=args.stall_seconds,
                displayed=displayed,
                all_links=all_links,
                view='help' if help_open else view,
                color=args.color or (sys.stdout.isatty() and 'NO_COLOR' not in os.environ),
            )
            if not live:
                print(screen.rstrip())
                return
            lines = screen.split('\n')
            delta = frame_diff(lines, last_lines if last_size == (w, h) else None)
            if delta:
                print(delta, end='', flush=True)
            last_lines, last_size = lines, (w, h)
            deadline = start_ns + (tick_no + 1) * FRAME_NS
            timeout = max(0, (deadline - time.monotonic_ns()) / 1e9)
            if pending_key is None:
                if not select.select([0], [], [], timeout)[0]:
                    continue
                key = os.read(0, 1)
            else:
                key, pending_key = pending_key, None
            if key == b'\x1b' and select.select([0], [], [], 0.04)[0]:
                prefix = os.read(0, 1)
                if prefix in (b'[', b'O'):
                    if select.select([0], [], [], 0.04)[0]:
                        key += b'[' + os.read(0, 1)
                else:
                    # Esc immediately followed by a shortcut is two independent keys.
                    pending_key = prefix
            if key in (b'q', b'Q', b'\x04', b''):
                return
            if key == b'\x1b' and help_open:
                help_open = False
            elif view == 'inspector' and key in (b'\x1b', b'i', b'\n', b'\r'):
                view, page, help_open = return_view, return_page, False
            elif view == 'inspector' and key in (b'\x1b[D', b'\x1b[C', b'[', b']') and pair:
                selection = (selection + (-1 if key in (b'\x1b[D', b'[') else 1)) % (len(pair[1]) + 1)
                focused_id = workers[selection]
                page = 0
            elif pair and (key in (b'i', b'\n', b'\r') or key in b'0123456'):
                if view != 'inspector':
                    return_view, return_page = view, page
                count = len(pair[1])
                limit, chunk = 6, 0
                if return_view in ('graph', 'list'):
                    limit = worker_limit(w - 1, h, return_view)
                    chunk = return_page % max(1, (count + limit - 1) // limit)
                number = int(key) if key.isdigit() else (1 if count else 0)
                target = limit * chunk + number if number else 0
                if number <= limit and target <= count:
                    focused_id = pair[1][target - 1].id if target else pair[0].id
                    view, selection, page, help_open = 'inspector', target, 0, False
                    pinned = ids[idx]
            elif key in (b'\x1b[D', b'\x1b[C', b'n', b'p', b'\t') and ids:
                pinned = ids[(idx + (-1 if key in (b'\x1b[D', b'p') else 1)) % len(ids)]
            elif key == b'\x1b':
                view, page = 'graph', 0
            elif key == b'a':
                pinned = None
            elif key == b'?':
                help_open = not help_open
                help_page = 0
            elif key.decode(errors='ignore') in shortcuts:
                chosen = shortcuts[key.decode()]
                view = 'graph' if chosen == view else chosen
                page, help_open = 0, False
            elif key == b'c':
                all_links = not all_links
            elif key == b'h':
                history = not history
            elif key in (b'\x1b[A', b'\x1b[B'):
                step = 1 if key.endswith(b'B') else -1
                if help_open:
                    help_page += step
                else:
                    page += step
    except KeyboardInterrupt:
        pass
    finally:
        if live:
            termios.tcsetattr(0, termios.TCSADRAIN, old)
            print('\033[0m\033[?25h\033[?1049l', end='', flush=True)


def amount(value):
    try:
        number = Decimal(value)
        if number.is_finite() and 0 <= number < Decimal('1e30'):
            return number
    except InvalidOperation:
        pass
    raise argparse.ArgumentTypeError('0 이상의 유한한 금액을 입력하세요.')


def prices(value):
    parts = value.split(',')
    if len(parts) != 3:
        raise argparse.ArgumentTypeError('단가 세 개를 입력,캐시,출력 순서로 지정하세요.')
    return tuple(map(amount, parts))


def main():
    parser = argparse.ArgumentParser(prog='codex-watch-kor', description='Codex CLI · Desktop 로컬 세션 모니터')
    parser.add_argument('--color', action='store_true', help='256색 테마 강제 적용')
    parser.add_argument('--agent', type=int, default=0, help='Inspector 번호 (0 메인, 1부터 생성 순서)')
    parser.add_argument(
        '--budget', type=amount, default=os.getenv('CODEX_WATCH_KOR_BUDGET', os.getenv('CODEX_WATCH_BUDGET')), help='표시 스레드 예산 USD'
    )
    parser.add_argument(
        '--rates', type=prices, default=os.getenv('CODEX_WATCH_KOR_RATES', os.getenv('CODEX_WATCH_RATES')), help='백만 토큰당 USD 단가 (입력,캐시,출력)'
    )
    parser.add_argument('--stall-seconds', type=int, default=600, help='정체 경고까지 무활동 초 (기본 600)')
    parser.add_argument('--jsonl-only', action='store_true', help='세션 JSONL만 읽고 진단 DB의 압축 신호 생략')
    parser.add_argument('--demo', action='store_true', help='가상 에이전트 6명으로 미리 보기')
    parser.add_argument('--once', action='store_true', help='한 화면 출력 후 종료')
    parser.add_argument('--view', choices=VIEWS, default='graph', help='시작 화면')
    parser.add_argument('--version', action='version', version='%(prog)s 0.4.6')
    parser.add_argument('--list', action='store_true', help='목록으로 시작')
    parser.add_argument('--hours', type=int, default=24, help='최근 로그 검색 범위 (기본 24시간)')
    parser.add_argument('--sessions', type=Path, help='sessions 디렉터리 지정')
    args = parser.parse_args()
    if args.stall_seconds < 1 or args.agent < 0:
        parser.error('정체 기준은 양수, 에이전트 번호는 0 이상이어야 합니다.')
    if args.hours < 1:
        parser.error('--hours must be positive')
    if args.demo:
        from .demo import populate

        with tempfile.TemporaryDirectory() as tmp:
            populate(Path(tmp))
            run(args, Path(tmp))
    else:
        run(args, args.sessions or Path(os.getenv('CODEX_HOME', '~/.codex')).expanduser() / 'sessions')


if __name__ == '__main__':
    main()
