"""Offline checks for first-time setup. Never start the real CLI."""
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import call, patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
from init_inbox import initialize


class InitInboxTest(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(Path, "home", return_value=home))
        self.private = home / "config"
        self.enterContext(patch("init_inbox.PRIVATE", self.private))
        self.binding = self.private / "obsidian-thread-id"
        self.root = home / "Documents/Obsidian"
        self.root.mkdir(parents=True)
        self.rules = self.root / "AGENTS.md"
        self.rules.write_text("Test")
        self.factory = self.enterContext(patch("init_inbox.CodexSession"))
        self.session = self.factory.return_value
        self.ident = str(uuid.uuid4())
        self.thread = dict(id=self.ident, cwd=str(self.root), ephemeral=False, originator="s1voice")
        self.result = dict(thread=self.thread, cwd=str(self.root), sandbox={"type": "readOnly"},
                           approvalPolicy="on-request", approvalsReviewer="user",
                           instructionSources=[str(self.rules)])
        self.rows = [self.thread]
        self.account = {"account": {"type": "chatgpt"}}
        self.session._rpc.side_effect = self.rpc

    def rpc(self, method, **params):
        return {"account/read": self.account, "thread/start": self.result,
                "thread/name/set": {}, "thread/list": {"data": self.rows}}[method]

    def test_create_verify_after_close_then_publish_once(self):
        initialize()
        self.assertEqual(self.session.method_calls, [
            call._connect(), call._rpc("account/read", refreshToken=False),
            call._rpc("thread/start", cwd=str(self.root), ephemeral=False, sandbox="read-only",
                      approvalPolicy="on-request", approvalsReviewer="user"),
            call._rpc("thread/name/set", threadId=self.ident, name="小柒助手"),
            call.close(), call._connect(),
            call._rpc("thread/list", includedThreadIds=[self.ident], currentAccountOnly=True,
                      cwd=str(self.root), archived=False), call.close()])
        self.assertEqual(self.binding.read_text().strip(), self.ident)
        self.assertEqual(stat.S_IMODE(self.binding.stat().st_mode), 0o600)
        self.assertEqual(list(self.private.iterdir()), [self.binding])
        with self.assertRaises(FileExistsError):
            initialize()
        self.factory.assert_called_once_with(self.root)
        self.assertEqual(self.binding.read_text().strip(), self.ident)

    def test_empty_rules_and_dangling_link_block_creation(self):
        self.rules.write_text("")
        with self.assertRaises(RuntimeError):
            initialize()
        self.private.mkdir()
        self.binding.symlink_to(self.private / "missing")
        with self.assertRaises(FileExistsError):
            initialize()
        self.factory.assert_not_called()

    def test_login_and_policy_required(self):
        self.account = {}
        with self.assertRaises(RuntimeError):
            initialize()
        self.session._rpc.assert_called_once_with("account/read", refreshToken=False)
        self.account = {"account": {"type": "chatgpt"}}
        for field, value in (("instructionSources", []), ("sandbox", {"type": "workspaceWrite"}),
                             ("approvalsReviewer", "other"), ("cwd", "/wrong")):
            with self.subTest(field=field), patch.dict(self.result, {field: value}):
                with self.assertRaises(RuntimeError):
                    initialize()
                self.assertFalse(self.binding.exists())

    def test_reject_undiscoverable_or_mismatched_metadata(self):
        for self.rows in ([], [dict(self.thread, originator="other")], [dict(self.thread, id="other")],
                          [dict(self.thread, ephemeral=True)], [dict(self.thread, cwd="/wrong")]):
            with self.assertRaises(RuntimeError):
                initialize()
            self.assertFalse(self.binding.exists())

    def test_concurrent_binding_preserved(self):
        def race(method, **params):
            if method == "thread/list":
                self.binding.write_text("existing")
            return self.rpc(method, **params)
        self.session._rpc.side_effect = race
        with self.assertRaises(FileExistsError):
            initialize()
        self.assertEqual(self.binding.read_text(), "existing")


if __name__ == "__main__":
    unittest.main()
