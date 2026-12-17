"""Run independent workspaces in parallel without sending anything to Codex."""
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
from tasks import TaskBoard


class TasksTest(unittest.TestCase):
    def setUp(self):
        self.board = TaskBoard(SimpleNamespace(run=self.route))
        self.paths, self.started, self.release, self.done = {}, {}, {}, {}
        self.replies, self.calls = {}, []
        self.addCleanup(self.unblock)

    def unblock(self):
        for event in self.release.values():
            event.set()

    def route(self, text, update, *, defer, approval=None, on_chat=None, task_number=None):
        self.calls.append(text)
        if text == "闲聊":
            return "你好"
        def work(show):
            show(text + " 正在核验")
            self.started[text].set()
            self.release[text].wait(4)
            if text == "断线":
                raise ConnectionError
            return text + " 结果"
        defer(Path(self.paths[text]), text, work)

    def submit(self, text, path="/a"):
        self.paths[text] = path
        self.started[text] = threading.Event()
        self.release[text] = threading.Event()
        self.done[text] = threading.Event()
        self.replies[text] = []
        def emit(kind, ident, result):
            self.replies[ident].append((kind, result))
            if kind in ("done", "error"):
                self.done[ident].set()
        self.board.submit(text, text, emit)

    def test_independent_projects_overlap_and_updates_stay_isolated(self):
        self.submit("任务甲")
        self.submit("任务乙", "/b")
        for text in ("任务甲", "任务乙"):
            self.assertTrue(self.started[text].wait(1))
            self.assertEqual(self.replies[text][0][0], "accepted")
        self.submit("查进度")
        self.assertIn("进行中 2", self.replies["查进度"][0][1])
        self.assertIn("任务甲 正在核验", self.board.status(1))
        self.release["任务乙"].set()
        self.assertTrue(self.done["任务乙"].wait(1))
        self.assertFalse(self.done["任务甲"].is_set())
        self.submit("查询二号任务结果")
        self.assertIn("任务乙 结果", self.replies["查询二号任务结果"][0][1])
        self.assertEqual(self.calls, ["任务甲", "任务乙"])
        self.release["任务甲"].set()
        self.assertTrue(self.done["任务甲"].wait(1))
        self.assertIn("任务乙 结果", self.board.status("latest"))
        self.assertNotIn("任务乙", str(self.replies["任务甲"]))

    def test_same_or_nested_workspace_waits_without_blocking_others(self):
        self.submit("甲")
        self.submit("乙", "/a/child")
        self.submit("丙")
        self.submit("丁", "/b")
        self.assertTrue(self.started["丁"].wait(1))
        self.assertIn("排队中", self.board.status(2))
        self.assertIn("排队中", self.board.status(3))
        self.release["甲"].set()
        self.assertTrue(self.started["乙"].wait(1))
        self.assertFalse(self.started["丙"].is_set())
        self.release["乙"].set()
        self.assertTrue(self.started["丙"].wait(1))

    def test_unknown_outcome_no_retry_and_queue_recovers(self):
        self.submit("断线")
        self.submit("下一项")
        self.release["断线"].set()
        self.assertTrue(self.started["下一项"].wait(1))
        self.assertIn("结果未知", self.board.status(1))
        self.assertEqual(self.calls.count("断线"), 1)
        self.assertEqual(self.replies["断线"][-1][0], "error")

    def test_limit_and_immediate_read(self):
        for i in range(13):
            self.submit("并发" + str(i), "/p" + str(i))
        self.assertTrue(self.started["并发2"].wait(1))
        self.assertFalse(self.started["并发3"].is_set())
        self.assertEqual(self.replies["并发12"][0][0], "error")
        self.submit("任务进度")
        self.assertIn("进行中 12", self.replies["任务进度"][0][1])

    def test_chat_and_expiry(self):
        self.assertIn("还没有任务", self.board.status())
        for _ in range(21):
            self.submit("闲聊")
            self.assertTrue(self.done["闲聊"].wait(1))
        self.assertIn("没有任务 1", self.board.status(1))
        self.assertIn("你好", self.board.status(21))

    def test_logs_timestamps_and_reason_tags_without_user_transcripts(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.board.submit("bad", "谷歌助手，问一下", lambda *_a: True)
            self.submit("闲聊")
            self.assertTrue(self.done["闲聊"].wait(1))
        out = buf.getvalue()
        self.assertRegex(out, r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} rejected reason=empty_instruction")
        self.assertRegex(out, r"task=1 agent=codex project=inbox phase=已完成")
        self.assertNotIn("闲聊", out)
        self.assertNotIn("你好", out)
        self.assertNotIn("问一下", out)
