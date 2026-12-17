"""Read-only task snapshots and selected conversation routing without real model calls."""
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
from tasks import Chat, Task, TaskBoard


class TaskCenterTests(unittest.TestCase):
    def setUp(self):
        self.codex = Mock()
        self.codex._project_turn.return_value = "已续聊"
        self.agents = Mock()
        self.agents.run.return_value = "已收到"
        self.board = TaskBoard(self.codex, self.agents)
        self.root = Path.cwd().resolve()
        self.chat = Chat("codex", "private-project-id", str(self.root), "private-thread-id")
        self.board.tasks[1] = Task(1, phase="已完成", finished=time.monotonic(),
                                   title="【项目甲】检查", chat=self.chat, detail="仅在详情显示")
        self.board.tasks[2] = Task(2, phase="已完成", finished=time.monotonic(), detail="普通答复")
        self.board.sequence = self.board.latest = 2

    def send(self, text, target=1, channel=None):
        messages = []
        done = threading.Event()
        def emit(kind, key, body):
            messages.append((kind, key, body))
            if kind in ("done", "error"):
                done.set()
        self.board.submit("id", text, emit, channel, target=target)
        self.assertTrue(done.wait(2))
        return messages

    def test_group_order_metadata_and_explicit_detail_only(self):
        channel = Mock()
        channel.waiting.return_value = True
        self.board.tasks[3] = Task(3, phase="执行中", approvals=channel, title="/private/path")
        self.board.tasks[4] = Task(4, phase="排队中", agent="codex", project="项目甲")
        snapshot = self.board.center()
        self.assertEqual(snapshot["active"], 2)
        jobs = snapshot["tasks"]
        self.assertEqual([j["number"] for j in jobs], [4, 3, 2, 1])
        self.assertEqual(jobs[1]["phase"], "等待授权")
        self.assertEqual(jobs[3]["title"], "检查")
        self.assertEqual(jobs[3]["agent"], "codex")
        self.assertEqual(jobs[3]["project"], self.root.name)
        self.assertTrue(jobs[3]["chat"] and jobs[3]["finished"])
        self.assertFalse(jobs[2]["chat"])
        for word in ("仅在详情显示", "普通答复", "/private", "private-project-id", "private-thread-id"):
            self.assertNotIn(word, str(snapshot))
        self.assertEqual(self.board.detail(1), {"number": 1, "text": "仅在详情显示"})
        self.assertEqual(self.board.detail(3)["text"], "等待授权")
        for number in (True, 0, 100, "1"):
            with self.assertRaises(RuntimeError):
                self.board.detail(number)

    def test_missing_antigravity_record_keeps_number_and_links_to_explanation(self):
        job = self.board.tasks[1]
        job.chat = Chat("antigravity", "ag", str(self.root), "abcde123")
        job.phase = "可续聊"
        self.agents._transcript_path.return_value = None
        row = self.board.center()["tasks"][1]
        self.assertEqual((row["number"], row["phase"], row["chat"]), (1, "记录不可用", False))
        self.assertIn("反重力", self.board.detail(1)["text"])
        self.assertIn("记录不可用", self.board.status())
        self.assertIn("反重力", self.board.status(1))
        self.agents._transcript_path.return_value = Path("transcript.jsonl")
        self.assertTrue(self.board.center()["tasks"][1]["chat"])
        self.agents.run.assert_not_called()

    def test_selected_project_reuses_number_and_channel(self):
        channel = Mock()
        channel.waiting.return_value = False
        msgs = self.send("请补充三点", channel=channel)
        self.assertEqual([m[0] for m in msgs], ["accepted", "done"])
        self.assertIn("任务 1 ", msgs[0][-1])
        args, kwargs = self.codex._project_turn.call_args
        self.assertEqual((args[4], args[6], kwargs["resume_id"]),
                         ("请补充三点", (channel, 1), self.chat.thread))
        self.assertEqual(self.board.sequence, 2)
        self.assertEqual(self.board.center()["tasks"][0]["number"], 1)
        self.assertEqual(self.board.detail(1)["text"], "已续聊")
        self.codex.run.assert_not_called()

    def test_selected_number_and_latest_match(self):
        for prompt in ("继续一号任务，解释一下", "一号任务，解释一下", "接着上一个任务，解释一下"):
            self.assertEqual(self.send(prompt)[-1][0], "done")
            self.assertEqual(self.codex._project_turn.call_args.args[4], "解释一下")
        self.assertEqual(self.send("继续")[-1][0], "done")
        self.assertIn("不要重复", self.codex._project_turn.call_args.args[4])

    def test_missing_busy_mismatched_target_never_falls_back_to_new_chat(self):
        for number in (True, -1, "1", 2, 42):
            self.assertEqual(self.send("补充一点", number)[0][0], "error")
        for text in ("继续二号任务，继续看看", "二号任务，继续看看", "继续上一个任务",
                     "反重力，补充两点", "继续一号任务，谷歌助手，处理一下", "继续任务1.5"):
            self.assertEqual(self.send(text)[0][0], "error", text)
        self.board.tasks[1].finished = 0
        self.assertEqual(self.send("再讲一次")[0][0], "error")
        self.assertEqual(self.board.sequence, 2)
        self.assertFalse(self.codex.mock_calls or self.agents.mock_calls)

    def test_query_is_local_and_no_retarget(self):
        result = self.send("二号任务结果")
        self.assertIn("普通答复", result[-1][-1])
        self.assertEqual(self.board.latest, 2)
        self.assertFalse(self.codex.mock_calls or self.agents.mock_calls)

    def test_selected_antigravity_chat_uses_existing_conversation(self):
        self.board.tasks[1].chat = Chat("antigravity", "ag", str(self.root), "ag-chat")
        with patch("tasks.antigravity_projects", return_value={"反重力项目": ("ag", self.root)}):
            self.assertEqual(self.send("用两句话概括")[-1][0], "done")
        self.assertEqual(self.agents.run.call_args.kwargs, {"conversation_id": "ag-chat"})
        self.assertEqual(self.agents.run.call_args.args[1], "用两句话概括")
        self.assertFalse(self.codex.mock_calls)

    def test_archive_removes_stale_or_archives_live_chats_preserving_sequence(self):
        import json, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "task-chats.json"
            self.board.history = store
            self.board.tasks[3] = Task(3, phase="可续聊", finished=time.monotonic(),
                                       chat=Chat("antigravity", "ag", str(self.root), "abcde123"))
            self.board.tasks[4] = Task(4, phase="执行中", finished=0)
            self.board.sequence = self.board.latest = 4
            self.agents._transcript_path.return_value = None
            self.agents.archive_chat.return_value = "removed"
            self.codex.archive_chat.return_value = "archived"

            for bad in (0, -1, 99, 4):
                with self.assertRaises(RuntimeError):
                    self.board.archive(bad)

            self.assertIn("已移除", self.board.archive(2))
            self.assertNotIn(2, self.board.tasks)
            self.assertIn("已移除", self.board.archive(3))
            self.agents.archive_chat.assert_called_once()
            self.assertTrue(self.agents.archive_chat.call_args.kwargs["missing"])
            self.assertIn("已归档", self.board.archive(1))
            self.codex.archive_chat.assert_called_once_with(self.chat)

            self.board.tasks[4].finished = time.monotonic()
            self.board.archive(4)
            self.assertEqual(self.board.tasks, {})
            self.assertIsNone(self.board.latest)
            self.assertEqual(self.board.sequence, 4)
            saved = json.loads(store.read_text(encoding="utf-8"))
            self.assertEqual((saved["sequence"], saved["latest"], saved["chats"]), (4, None, {}))
