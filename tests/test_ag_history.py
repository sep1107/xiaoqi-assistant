"""Only the numbered conversation's visible Antigravity messages may leave the Mac."""
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
from ag_history import page
from antigravity import AntigravityBridge
from tasks import Chat, Task


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.bridge = AntigravityBridge(home, Mock(), projects_dir=home, brain_dir=home)
        self.bridge._check_sidecar_alive = Mock()
        self.chat = Chat("antigravity", "p", str(home), "abcde123")
        self.board = SimpleNamespace(agents=self.bridge, lock=threading.Lock(),
                                     tasks={2: Task(2, chat=self.chat)})
        self.catalog = self.enterContext(patch("ag_history.antigravity_projects",
                                              return_value={"Test": ("p", home)}))
        self.conv = {"id": self.chat.thread, "metadata": {"projectId": "p", "tags": ["s1voice"]}}
        self.bridge._sidecar_rpc = Mock(return_value=self.conv)
        self.log = home / self.chat.thread / ".system_generated/logs/transcript_full.jsonl"
        self.log.parent.mkdir(parents=True)
        self.log.touch()

    def append(self, text, source="MODEL", kind="PLANNER_RESPONSE", **extra):
        with self.log.open("a") as out:
            out.write(json.dumps(dict(content=text, source=source, type=kind, **extra)) + "\n")

    def test_only_visible_messages_and_get_call(self):
        self.append("<USER_REQUEST>您好</USER_REQUEST><ADDITIONAL_METADATA>context", "USER_EXPLICIT", "USER_INPUT")
        self.append("system context", "SYSTEM", "USER_INPUT")
        self.append("hidden command", tool_calls=[{"name":"run_command"}])
        self.append("hidden output", "TOOL", "TOOL_RESULT")
        self.append("reply", timestamp=123)
        with self.log.open("ab") as out:
            out.write(b'{"content":"unfinished')
        result = page(self.board, 2)
        self.assertEqual([(i["role"], i["text"], i["at"]) for i in result["messages"]],
                         [("user", "您好", 0), ("assistant", "reply", 123)])
        self.assertEqual(result["before"], "")
        self.bridge._sidecar_rpc.assert_called_once_with({"action": "get", "conversationId": "abcde123"},
                                                        timeout=5)

    def test_paged_history_is_stable_across_append_and_size_bounded(self):
        for i in range(23):
            self.append(f"reply {i} " + "x" * 10000)
        newest = page(self.board, 2)
        self.assertEqual(len(newest["messages"]), 20)
        self.assertLessEqual(sum(len(m["text"]) for m in newest["messages"]), 50000)
        self.assertLessEqual(max(len(m["text"]) for m in newest["messages"]), 8000)
        self.append("new")
        older = page(self.board, 2, newest["before"])
        self.assertEqual(len(older["messages"]), 3)
        self.assertTrue(older["messages"][0]["text"].startswith("reply 0 "))
        self.assertEqual(older["before"], "")
        self.assertEqual(page(self.board, 2)["messages"][-2]["id"], newest["messages"][-1]["id"])

    def test_project_mapping_and_thread_validation(self):
        for number in (True, 1, 0, -1):
            with self.assertRaises(RuntimeError):
                page(self.board, number)
        self.catalog.return_value = {}
        with self.assertRaises(RuntimeError):
            page(self.board, 2)
        self.bridge._sidecar_rpc.assert_not_called()

    def test_refuse_other_chat_or_unverifiable_tags(self):
        for changes in ({"id": "wrong"}, {"metadata": {"projectId":"p"}}, {"annotations":{"archived":True}}):
            self.bridge._sidecar_rpc.return_value = dict(self.conv, **changes)
            with self.assertRaises(RuntimeError):
                page(self.board, 2)

    def test_missing_log_and_malformed_cursor(self):
        for before in ("-1", "99", "abc", []):
            with self.assertRaises(RuntimeError):
                page(self.board, 2, before)
        self.bridge._transcript_path = Mock(return_value=None)
        with self.assertRaises(RuntimeError):
            page(self.board, 2)
