"""Offline desktop handoff. No Codex installation or account required."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
from approvals import ApprovalChannel
from codex_session import CodexSession


class DesktopQueueTests(unittest.TestCase):
    def setUp(self):
        self.channel = ApprovalChannel(Mock())
        self.addCleanup(self.channel.close)
        self.enterContext(patch("codex_session.shutil.which", return_value=sys.executable))
        self.enterContext(patch("codex_session.subprocess.Popen"))
        self.sleep = self.enterContext(patch("codex_session.time.sleep"))
        self.calls = []
        self.pending = []
        self.client = "unrelated"
        self.statuses = ["completed"]
        self.answer = "收到"
        self.extra = []
        self.conflict = "thread/resume"
        self.progress = []

    def respond(self):
        packet = self.session._send.call_args.kwargs
        name, args = packet["method"], packet["params"]
        self.calls.append(name)
        if name == self.conflict or (name == "thread/resume" and self.conflict == "thread/queue/add"):
            return dict(id=packet["id"], error=dict(code=-32600, message="thread " + self.thread["id"]
                                                      + " already has an active writer"))
        if name == "project/list":
            result = dict(data=[dict(id="p", name="项目甲", roots=[dict(path=self.session.cwd)])])
        elif name == "thread/list":
            self.assertEqual(args["includedThreadIds"], [self.thread["id"]])
            self.assertFalse(args["archived"])
            result = dict(data=[self.thread])
        elif name == "thread/resume":
            result = dict(thread=self.thread, cwd=self.session.cwd, sandbox=dict(type="readOnly"),
                          approvalPolicy="on-request", approvalsReviewer="user")
        elif name == "thread/queue/list":
            result = dict(data=self.pending)
        elif name == "thread/queue/add":
            self.assertEqual(args["threadId"], self.thread["id"])
            self.client = args["clientUserMessageId"]
            self.text = args["input"][0]["text"]
            self.pending = [dict(id="ours", clientUserMessageId=self.client)]
            result = dict(queuedSubmission=self.pending[0])
        elif name == "thread/turns/list":
            status = self.statuses.pop(0)
            rows = [dict(id="other", status="completed", items=[dict(type="userMessage", clientId="other")])]
            if status:
                rows.append(dict(id="new", status=status, completedAt=None,
                                 items=[dict(type="userMessage", clientId=self.client)]))
            result = dict(data=rows)
        elif name == "thread/items/list":
            self.assertEqual(args["turnId"], "new")
            items = [dict(type="userMessage", clientId=self.client, content=[dict(text=self.text)])]
            if args["cursor"]:
                items = [*self.extra, dict(type="agentMessage", phase="final_answer", text=self.answer),
                         dict(type="agentMessage", phase="commentary", text="旁白")]
            result = dict(data=[dict(turnId="new", item=i) for i in items],
                          nextCursor=None if args["cursor"] else "next")
        elif name == "thread/queue/delete":
            self.assertEqual(args["queuedSubmissionId"], "ours")
            result = dict(deleted=True)
        else:
            self.assertIn(name, ("initialize", "account/read"))
            result = {}
        return dict(id=packet["id"], result=result)

    def submit(self, project=False):
        repo = Path(__file__).resolve().parents[1]
        self.session = CodexSession(repo, project_id="p") if project else CodexSession(repo, thread_id="pin")
        if project:
            self.session._resume_id = "original"
        self.addCleanup(self.session.close)
        self.thread = dict(id="original" if project else "pin", cwd=self.session.cwd, originator="s1voice",
                           projectId="p", ephemeral=False, status=dict(type="idle"))
        self.session._send = Mock()
        self.session._read = self.respond
        return self.session.run("原问题", self.progress.append, approval=(self.channel, 1))

    def test_pinned_local_read_can_look_interrupted_until_owner_finishes(self):
        self.statuses = [None, "interrupted", "inProgress", "completed"]
        self.assertEqual(self.submit(), "收到")
        self.assertTrue(self.text.endswith("原问题"))
        self.assertIn("不调用工具", self.text)
        self.assertEqual(self.calls.count("thread/queue/add"), 1)
        self.assertNotIn("turn/start", self.calls)
        self.assertIn("已交给 Mac", self.progress[0])
        self.assertIn("Mac 已接收", self.progress[-1])
        self.assertIsNone(self.session._process)

    def test_numbered_project_uses_exact_text_and_no_extra_confirmation(self):
        self.assertEqual(self.submit(project=True), "收到")
        self.assertEqual(self.text, "原问题")
        self.assertNotIn("thread/start", self.calls)
        self.assertNotIn("thread/name/set", self.calls)
        self.channel.emit.assert_not_called()

    def test_explicit_error_or_conflict_after_turn_start_never_queues(self):
        for method in ("thread/list", "turn/start"):
            self.conflict = method
            with self.assertRaises(RuntimeError):
                self.submit()
            self.assertNotIn("thread/queue/add", self.calls)

    def test_prior_pending_input_is_not_started(self):
        self.pending = [dict(id="existing")]
        with self.assertRaisesRegex(RuntimeError, "待发"):
            self.submit()
        self.assertNotIn("thread/resume", self.calls)
        self.assertNotIn("thread/queue/delete", self.calls)

    def test_disconnect_before_submission(self):
        self.channel.close()
        with self.assertRaisesRegex(RuntimeError, "断开"):
            self.submit(True)
        self.assertNotIn("thread/queue/add", self.calls)

    def test_no_blind_retry_if_receipt_is_lost(self):
        self.conflict = "thread/queue/add"
        with self.assertRaises(ConnectionError):
            self.submit(True)
        self.assertEqual(self.calls.count("thread/queue/add"), 1)
        self.assertNotIn("turn/start", self.calls)

    def test_timeout_removes_only_matching_pending_item(self):
        for owner in ("other", "ours"):
            self.calls.clear()
            self.pending = []
            def exceed_budget(_):
                self.session._deadline = 0
                if owner == "other":
                    self.pending[0]["clientUserMessageId"] = "someone-else"
            self.sleep.side_effect = exceed_budget
            self.statuses = [None]
            with self.assertRaises(TimeoutError):
                self.submit()
            self.assertEqual(self.calls.count("thread/queue/delete"), int(owner == "ours"))
            self.assertEqual(self.calls.count("thread/queue/add"), 1)

    def test_mixed_user_turn_never_returns_another_reply(self):
        self.extra = [dict(type="userMessage", clientId="different", content=[])]
        with self.assertRaises(ConnectionError):
            self.submit(True)
        self.assertNotIn("收到", self.progress)

    def test_tool_use_blocks_duplicate_project_dispatch(self):
        self.extra = [dict(type="commandExecution")]
        self.answer = "转交「项目甲」｜再次执行"
        with self.assertRaisesRegex(RuntimeError, "未创建任务"):
            self.submit()
        self.assertNotIn("thread/start", self.calls)
