"""Synthetic Codex rollouts for the local terminal demo."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

# Canonical paths encode both generations of the example.
JOBS = (
    ("/root", "", "결제 화면 개편 조율 중", "git diff --stat", 18420),
    ("/root/billing", "Lovelace", "중복 결제 방지 로직 수정 중", "rg payment_id billing.py", 8350),
    ("/root/billing/queue", "Gauss", "재시도 순서 테스트 통과", "pytest tests/test_queue.py", 3910),
    ("/root/ledger", "Noether", "정산 금액과 환불 내역 대조 중", "cat ledger.py", 7210),
    ("/root/notify", "Hopper", "영수증 알림 문구 검토 중", "git diff notify.py", 4860),
    ("/root/ledger/db", "Turing", "주문 인덱스 추가 완료", "pytest tests/test_index.py", 5170),
    ("/root/search", "Curie", "날짜 필터 오류 재현 중", "pytest tests/test_search.py", 2680),
)
PATHS = {path.rsplit("/", 1)[-1]: path for path, *_ in JOBS}
WRITES = {
    "billing": "src/payment.py",
    "ledger": "src/payment.py",
    "notify": "src/receipt.py",
    "db": "migrations/order_index.sql",
}
MESSAGES = (
    ("billing", "ledger", "중복 결제 건을 정산에서 제외해 주세요."),
    ("ledger", "notify", "환불 금액이 반영된 영수증을 확인해 주세요."),
    ("notify", "billing", "영수증에 결제 번호도 표시할까요?"),
    ("billing", "notify", "결제 번호 마지막 네 자리만 표시해 주세요."),
    ("notify", "search", "영수증 조회 시 날짜 필터를 확인해 주세요."),
    ("search", "ledger", "자정 직전 환불 건이 다음 날로 표시돼요."),
    ("ledger", "billing", "결제 시각을 기준으로 정산을 맞췄어요."),
)


def _uid(key):
    return str(uuid5(NAMESPACE_URL, "https://example.invalid/demo/" + key))


def _file(folder, path):
    return folder / "2026/12/24" / f"rollout-2026-12-24T00-00-00-{_uid(path)}.jsonl"


def _stamp(when):
    return when.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _message(sender, recipient, text, kind="MESSAGE"):
    src, dst = PATHS[sender], PATHS[recipient]
    body = f"Message Type: {kind}\nTask name: {dst}\nSender: {src}\nPayload:\n{text}"
    return dict(
        type="agent_message", author=src, recipient=dst, content=[dict(type="input_text", text=body)]
    )


def _write(stream, when, kind, payload):
    record = dict(timestamp=_stamp(when), type=kind, payload=payload)
    print(json.dumps(record, ensure_ascii=False), file=stream)


def populate(folder: Path) -> None:
    """Create a tree with six workers, peer cycles and overlapping file edits."""
    now = datetime.now(timezone.utc)
    for i, (path, nickname, summary, command, total) in enumerate(JOBS):
        parent, name = path.rsplit("/", 1)
        start = 100 - 3 * i
        meta = dict(
            id=_uid(path),
            timestamp=_stamp(now - timedelta(seconds=start)),
            cwd="/demo/checkout",
            originator="codex_cli_rs",
            model="demo-large" if not parent else "demo-small",
            source="cli",
        )
        if parent:
            info = dict(
                parent_thread_id=_uid(parent),
                agent_path=path,
                agent_nickname=nickname,
                agent_role="executor",
                depth=path.count("/") - 1,
            )
            meta.update(info, source={"subagent": {"thread_spawn": info}})
        turn = dict(turn_id=_uid(path + "-turn"), root_turn_id=_uid("/root-turn"))
        age = 40 - 4 * i
        events = [
            (start, "session_meta", meta),
            (start - 1, "event_msg", dict(type="task_started", **turn)),
            (
                start - 1,
                "turn_context",
                dict(effort=("high", "medium", "low", "xhigh", "low", "medium", "high")[i]),
            ),
            (
                age,
                "response_item",
                dict(
                    type="function_call",
                    name="exec_command",
                    arguments=json.dumps({"cmd": command}),
                    call_id=_uid(path + "-cmd"),
                ),
            ),
            (
                age - 1,
                "response_item",
                dict(type="function_call_output", output="exit code 0", call_id=_uid(path + "-cmd")),
            ),
            (
                age - 3,
                "response_item",
                dict(
                    type="message",
                    role="assistant",
                    phase="commentary",
                    content=[dict(type="output_text", text=summary)],
                ),
            ),
            (
                age - 4,
                "event_msg",
                dict(
                    type="token_count",
                    info={
                        "total_token_usage": {
                            "total_tokens": total,
                            "input_tokens": total - total // 5,
                            "cached_input_tokens": total // 3,
                            "output_tokens": total // 5,
                        }
                    },
                    rate_limits={
                        "primary": {
                            "window_minutes": 300,
                            "used_percent": 30,
                            "resets_at": int(now.timestamp()) + 3600,
                        },
                        "secondary": {
                            "window_minutes": 10080,
                            "used_percent": 42,
                            "resets_at": int(now.timestamp()) + 240000,
                        },
                        "credits": {"balance": "12.50"},
                    },
                ),
            ),
        ]
        if parent:
            assignment = _message(parent.rsplit("/", 1)[-1], name, summary, "NEW_TASK")
            events.append((start - 2, "event_msg", assignment))
        if name in WRITES:
            events.append(
                (
                    age - 2,
                    "event_msg",
                    dict(
                        type="patch_apply_end", success=True, changes={WRITES[name]: {"type": "update"}}
                    ),
                )
            )
        if name == 'ledger':
            events.append(
                (
                    1,
                    'event_msg',
                    dict(
                        type='item_completed',
                        item=dict(
                            type='CommandExecution',
                            status='completed',
                            command='cat ledger.py',
                            exit_code=0,
                        ),
                    ),
                )
            )
        if name == 'notify':
            events.append(
                (
                    1,
                    'event_msg',
                    dict(
                        type='item_completed',
                        item=dict(
                            type='FileChange', status='completed', changes=[dict(path=WRITES[name])]
                        ),
                    ),
                )
            )
        if name == "search":
            for retry in range(3):
                events.append(
                    (3 - retry, "event_msg", dict(type="exec_command_end", command=command, exit_code=1))
                )
        if name in ("queue", "db"):
            events.append(
                (age - 5, "event_msg", dict(type="task_complete", last_agent_message=summary, **turn))
            )
        for j, (sender, recipient, text) in enumerate(MESSAGES):
            if recipient == name:
                events.append((len(MESSAGES) - j, "event_msg", _message(sender, recipient, text)))
        if not parent:
            events.append(
                (2, "event_msg", dict(type="item_started", item={"type": "ContextCompaction", "id": "0"}))
            )
        target = _file(folder, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8") as stream:
            for seconds, kind, payload in sorted(events, key=lambda event: -event[0]):
                _write(stream, now - timedelta(seconds=seconds), kind, payload)


def tick(folder: Path, index: int) -> None:
    """Append one peer delivery to the demo, cycling through the live workers."""
    if index % 6 in (1, 5):
        kind = "item_completed" if index % 6 == 1 else "item_started"
        with _file(folder, "/root").open("a", encoding="utf-8") as stream:
            _write(
                stream,
                datetime.now(timezone.utc),
                "event_msg",
                dict(type=kind, item={"type": "ContextCompaction", "id": str((index + 1) // 6)}),
            )
    sender, recipient, text = MESSAGES[index % len(MESSAGES)]
    with _file(folder, PATHS[recipient]).open("a", encoding="utf-8") as stream:
        _write(stream, datetime.now(timezone.utc), "event_msg", _message(sender, recipient, text))
