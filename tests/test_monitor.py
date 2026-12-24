"""Exercise live rollout parsing without accessing the user's Codex history."""

import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from codex_watch_kor.monitor import Monitor


def record(kind, **payload):
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    row = {"timestamp": now, "type": kind, "payload": payload}
    return (json.dumps(row, ensure_ascii=False) + "\n").encode()


def event(kind):
    return record("event_msg", type=kind)


def commentary(text):
    return record("response_item", type="message", role="assistant", phase="commentary",
                  content=[{"type": "output_text", "text": text}])


class MonitorTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.day = root / datetime.now(timezone.utc).strftime("%Y/%m/%d")
        self.day.mkdir(parents=True)
        self.monitor = Monitor(root)

    def rollout(self, *rows, desktop=False, **meta):
        uid = str(uuid4())
        now = datetime.now(timezone.utc)
        path = self.day / f"rollout-{now:%Y-%m-%dT%H-%M-%S}-{uid}.jsonl"
        meta.setdefault("source", "vscode" if desktop else "cli")
        header = record("session_meta", id=uid, cwd="/demo", timestamp=now.isoformat(),
                        originator="Codex Desktop" if desktop else "codex_cli_rs", **meta)
        path.write_bytes(header + b"".join(rows))
        return uid, path

    def test_discovers_desktop_child_after_initial_cli_scan(self):
        cli, _ = self.rollout(event("task_started"))
        self.assertEqual(self.monitor.scan()[cli].source, "CLI")
        parent, _ = self.rollout(event("task_started"), desktop=True)
        spawn = {"parent_thread_id": parent, "agent_nickname": "Ada",
                 "agent_path": "/root/search", "agent_role": "executor", "depth": 1}
        child, _ = self.rollout(event("task_started"), commentary("검색 조건 확인"),
                                desktop=True, source={"subagent": {"thread_spawn": spawn}})
        agents = self.monitor.scan()
        self.assertEqual(set(agents), {cli, parent, child})
        self.assertIsNone(agents[parent].parent)
        self.assertEqual(agents[parent].source, "Desktop")
        self.assertEqual(agents[child].parent, parent)
        self.assertEqual(agents[child].name, "Ada")
        self.assertIn("검색 조건", agents[child].summary)

    def test_partial_utf8_record_is_retried_on_next_scan(self):
        uid, path = self.rollout(event("task_started"), commentary("초기 확인"))
        self.assertIn("초기", self.monitor.scan()[uid].summary)
        row = commentary("수정 사항 검토")
        split = row.index("수".encode()) + 1
        with path.open("ab") as stream:
            stream.write(row[:split])
            stream.flush()
            self.assertIn("초기", self.monitor.scan()[uid].summary)
            stream.write(row[split:])
        self.assertIn("수정 사항", self.monitor.scan()[uid].summary)

    def test_completion_restart_and_abort(self):
        uid, path = self.rollout(event("task_started"))
        self.assertEqual(self.monitor.scan()[uid].status, "running")
        for kind, expected in [("task_complete", "done"), ("task_started", "running"),
                               ("turn_aborted", "aborted")]:
            with path.open("ab") as stream:
                stream.write(event(kind))
            self.assertEqual(self.monitor.scan()[uid].status, expected)

    def test_child_does_not_display_inherited_parent_work(self):
        parent, _ = self.rollout(event("task_started"))
        child, _ = self.rollout(event("task_started"), commentary("parent secret"),
                                event("task_complete"), event("task_started"),
                                subagent_history_start_ordinal=4, parent_thread_id=parent,
                                agent_nickname="Curie", agent_path="/root/check")
        agent = self.monitor.scan()[child]
        self.assertNotIn("parent secret", agent.summary)
        self.assertEqual(agent.status, "running")

    def test_replaced_and_removed_rollout(self):
        uid, path = self.rollout(event("task_started"), commentary("initial"))
        self.assertIn(uid, self.monitor.scan())
        replacement, new_path = self.rollout(event("task_started"), event("task_complete"))
        new_path.replace(path)
        agents = self.monitor.scan()
        self.assertNotIn(uid, agents)
        self.assertEqual(agents[replacement].status, "done")
        path.unlink()
        self.assertFalse(self.monitor.scan())

    def test_tool_arguments_and_secrets_stay_out_of_display(self):
        call = record("response_item", type="function_call", name="exec_command",
                      arguments=json.dumps({"cmd": "echo private-command"}))
        uid, _ = self.rollout(event("task_started"), commentary("검토 api_key=private-value"), call)
        agent = self.monitor.scan()[uid]
        displayed = str((agent.summary, agent.action, agent.events))
        self.assertNotIn("private-command", displayed)
        self.assertNotIn("private-value", displayed)

    def test_summary_does_not_emit_terminal_control_codes(self):
        bad = "\x1b[2J검토\x1b]52;c;dGVzdA==\x07\r\n결과"
        uid, _ = self.rollout(event("task_started"), commentary(bad))
        summary = self.monitor.scan()[uid].summary
        self.assertIn("검토", summary)
        self.assertNotRegex(summary, r"[\x00-\x1f\x7f-\x9f]")


if __name__ == "__main__":
    unittest.main()
