"""Exercise history dispatch and numbered chat grants without a live account."""
import hashlib
from pathlib import Path
import queue
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
from bridge import HistoryWorker
from history import ExpiredCursor
from codex_session import CodexSession, inbox_fingerprint


class HistoryWorkerTest(unittest.TestCase):
    def setUp(self):
        self.history = self.enterContext(patch("bridge.History")).return_value
        self.board = SimpleNamespace(tasks={}, lock=threading.Lock())
        self.out = queue.Queue()
        self.worker = HistoryWorker(self.board, self.emit)
        self.addCleanup(self.stop)

    def emit(self, kind, ident, text, **fields):
        self.out.put(dict(type=kind, id=ident, text=text, **fields))

    def stop(self):
        self.worker.close()
        if self.worker.thread:
            self.worker.thread.join(timeout=2)
            self.assertFalse(self.worker.thread.is_alive())

    def test_slow_page_does_not_block_requests_or_send_after_close(self):
        entered, resume = threading.Event(), threading.Event()

        def slow_page(number, before):
            entered.set()
            resume.wait(timeout=5)
            return dict(number=number, messages=[])

        self.history.page.side_effect = slow_page
        try:
            self.worker.request("running", 0, "", "")
            self.assertTrue(entered.wait(timeout=2))
            self.assertTrue(self.board.lock.acquire(blocking=False))
            self.board.lock.release()
            for ident in ("pending1", "pending2", "busy"):
                self.worker.request(ident, 1, "", "")
            packet = self.out.get(timeout=2)
            self.assertEqual((packet["type"], packet["id"]), ("sync_error", "busy"))
        finally:
            self.worker.close()
            resume.set()
        self.stop()
        self.history.page.assert_called_once_with(0, "")
        self.history.close.assert_called_once()
        self.assertTrue(self.out.empty())

    def test_known_tag_skips_only_unchanged_latest_page(self):
        self.history.page.return_value = dict(number=1, messages=[dict(text="第一条")])
        self.worker.request("start", 1, "", "")
        first = self.out.get(timeout=2)
        self.assertEqual(first["type"], "history")
        tag = first["tag"]
        self.worker.request("poll", 1, "", tag)
        self.assertEqual(self.out.get(timeout=2), dict(type="unchanged", id="poll", text="", number=1))
        self.worker.request("older", 1, "cursor", tag)
        self.assertEqual(self.out.get(timeout=2)["type"], "history")
        self.history.page.assert_called_with(1, "cursor")
        self.history.page.return_value = dict(number=1, messages=[dict(text="新回复")])
        self.worker.request("new", 1, "", tag)
        latest = self.out.get(timeout=2)
        self.assertNotEqual(latest["tag"], tag)
        self.assertEqual(latest["messages"], [dict(text="新回复")])

    def test_expired_cursor_is_distinct_from_transient_error(self):
        self.history.page.side_effect = [ExpiredCursor(), TimeoutError()]
        for expired in (True, False):
            self.worker.request("older", 0, "token", "")
            response = self.out.get(timeout=2)
            self.assertEqual(response["type"], "sync_error")
            self.assertEqual(response.get("expired", False), expired)

    def test_other_agent_error_is_private_and_next_request_succeeds(self):
        self.board.tasks[2] = SimpleNamespace(chat=SimpleNamespace(agent="antigravity"))
        self.history.page.return_value = dict(number=0, messages=[])
        with patch("ag_history.page", side_effect=RuntimeError("private detail")) as other:
            self.worker.request("bad", 2, "", "")
            error = self.out.get(timeout=2)
            other.assert_called_once_with(self.board, 2, "")
        self.assertEqual((error["type"], error["id"], error["number"]), ("sync_error", "bad", 2))
        self.assertNotIn("private detail", str(error))
        self.worker.request("retry", 0, "", "")
        reply = self.out.get(timeout=2)
        self.assertEqual((reply["type"], reply["id"]), ("history", "retry"))
        self.history.page.assert_called_once_with(0, "")


class ProjectGrantTest(unittest.TestCase):
    def setUp(self):
        self.account = dict(userId="A", workspaceRouting={"chatgptAccountId": "workspace"})
        self.scope = dict(thread="thread-001", project="p", cwd="/work", account=self.account)
        path = self.enterContext(patch("codex_session.Path"))
        self.file = path.home.return_value.__truediv__.return_value
        self.file.is_file.return_value = True
        self.file.is_symlink.return_value = False
        fingerprint = inbox_fingerprint(self.account, "thread-001", "/work")
        self.file.read_text.return_value = hashlib.sha256((fingerprint + "/p").encode()).hexdigest() + "\n"

    def test_grant_is_scoped_to_account_workspace_chat_project_and_directory(self):
        self.assertTrue(CodexSession._project_authorized(**self.scope))
        for change in (
            dict(account={}), dict(account=dict(self.account, userId="B")),
            dict(account=dict(self.account, workspaceRouting={"chatgptAccountId": "other"})),
            dict(thread="thread-002"), dict(project="q"), dict(project=""), dict(cwd="/elsewhere"),
        ):
            with self.subTest(change=change):
                self.assertFalse(CodexSession._project_authorized(**(self.scope | change)))

    def test_missing_or_symlinked_grant_is_not_read(self):
        self.file.is_file.return_value = False
        self.assertFalse(CodexSession._project_authorized(**self.scope))
        self.file.is_file.return_value = True
        self.file.is_symlink.return_value = True
        self.assertFalse(CodexSession._project_authorized(**self.scope))
        self.file.read_text.assert_not_called()


if __name__ == "__main__":
    unittest.main()
