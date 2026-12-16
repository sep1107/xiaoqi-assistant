"""Exercise S1 history with an in-memory, read-only Codex server."""
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
from history import History, _VOICE, inbox_fingerprint
from tasks import Chat, Task


def turn(n, question="问题", answer="回答", status="completed"):
    return dict(id=str(n), status=status, startedAt=n, completedAt=n + 1, items=[
        dict(type="userMessage", id="q", content=[dict(type="text", text=question)]),
        dict(type="agentMessage", id="a", phase="final_answer", text=answer),
    ])


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.board = SimpleNamespace(
            codex=SimpleNamespace(_bound_id="pin", cwd="/vault"), lock=threading.Lock(),
            tasks={1: Task(1, chat=Chat("codex", "p", "/work", "project-thread"))})
        self.account = dict(account={"type": "chatgpt"}, userId="A",
                            workspaceRouting={"chatgptAccountId": "workspace"})
        self.reader = self.enterContext(patch("history.CodexSession")).return_value
        self.reader._projects.return_value = {"Project": ("p", Path("/work"))}
        self.reader._project_authorized.return_value = False
        self.reader._rpc.side_effect = self.rpc
        self.enterContext(patch.object(Path, "is_file", return_value=True))
        self.grant = self.enterContext(patch.object(Path, "read_text", return_value="not authorized"))
        self.history = History(self.board)
        self.addCleanup(self.history.close)
        self.filters, self.reads = [], []
        self.rows = {}
        self.turns = [turn(12), turn(10)]
        self.invisible = False

    def rpc(self, method, **args):
        if method == "account/read":
            return self.account
        if method == "thread/list":
            self.filters.append(args)
            self.assertFalse(args["archived"])
            tid, = args["includedThreadIds"]
            row = dict(id=tid, cwd=args["cwd"], projectId=args.get("projectId"),
                       originator="s1voice", ephemeral=False)
            row.update(self.rows)
            return dict(data=[] if self.invisible and args["currentAccountOnly"] else [row])
        if method == "thread/turns/list":
            self.reads.append(args)
            self.assertEqual((args["sortDirection"], args["limit"], args["itemsView"]),
                             ("desc", 10, "summary"))
            if args["cursor"]:
                self.assertEqual(args["cursor"], "native cursor")
                return dict(data=[turn(3)])
            return dict(data=self.turns, nextCursor="native cursor")
        self.fail(f"Unexpected RPC {method}")

    def test_pagination_order_and_ids_survive_reconnect(self):
        first = self.history.page(0)
        self.assertEqual([x["at"] for x in first["messages"]], [10, 11, 12, 13])
        self.assertNotIn("native cursor", str(first))
        self.history.close()
        self.assertEqual(self.history.page(0), first)
        older = self.history.page(0, first["before"])
        self.assertEqual(older["before"], "")
        ids = [row["id"] for row in older["messages"] + first["messages"]]
        self.assertEqual(len(set(ids)), 6)
        self.turns = [turn(14)] + self.turns
        self.assertEqual(self.history.page(0)["messages"][:-2], first["messages"])

    def test_reject_foreign_and_forged_cursors_before_fetching_turns(self):
        cursor = self.history.page(0)["before"]
        for number, token in [(1, cursor), (0, "native cursor"), (0, "f" * 32)]:
            with self.assertRaises(RuntimeError):
                self.history.page(number, token)
        self.assertEqual(len(self.reads), 1)

    def test_inbox_grant_does_not_follow_an_account_change_or_grant_a_project(self):
        self.invisible = True
        self.grant.return_value = inbox_fingerprint(self.account, "pin", "/vault")
        cursor = self.history.page(0)["before"]
        self.assertFalse(self.filters[-1]["currentAccountOnly"])
        with self.assertRaises(RuntimeError):
            self.history.page(1)
        self.assertTrue(self.filters[-1]["currentAccountOnly"])
        self.account["userId"] = "B"
        with self.assertRaises(RuntimeError):
            self.history.page(0, cursor)
        self.assertTrue(self.filters[-1]["currentAccountOnly"])
        self.assertEqual(len(self.reads), 1)

    def test_project_grant_is_scoped_and_thread_metadata_is_still_checked(self):
        self.reader._project_authorized.return_value = True
        self.invisible = True
        self.history.page(1)
        self.reader._project_authorized.assert_called_once_with("project-thread", "p", "/work", self.account)
        self.assertFalse(self.filters[-1]["currentAccountOnly"])
        self.assertEqual(self.filters[-1]["projectId"], "p")
        for self.rows in ({"id": "other"}, {"projectId": "other"}, {"originator": "other"},
                          {"ephemeral": True}, {"cwd": "/other"}):
            with self.subTest(row=self.rows), self.assertRaises(RuntimeError):
                self.history.page(1)
        self.assertEqual(len(self.reads), 1)

    def test_missing_login_or_project_cannot_fetch_messages(self):
        self.reader._projects.return_value = {}
        for number in (True, -1, 1, 999):
            with self.assertRaises(RuntimeError):
                self.history.page(number)
        self.account = {}
        with self.assertRaises(RuntimeError):
            self.history.page(0)
        self.assertFalse(self.reads)

    def test_exclude_non_chat_content_and_unfinished_answers(self):
        row = turn(1, _VOICE + "提问")
        row["items"][0]["content"].append(dict(type="image", text="private"))
        row["items"].extend([dict(type=t, text="private") for t in
                             ("functionCallOutput", "commandExecution", "reasoning", "mcpToolCall")])
        row["items"].append(dict(type="agentMessage", phase="commentary", id="other", text="private"))
        self.turns = [turn(3, "最新", "private", "interrupted"), row]
        rows = self.history.page(0)["messages"]
        self.assertEqual([(x["role"], x["text"]) for x in rows],
                         [("user", "提问"), ("assistant", "回答"), ("user", "最新")])
        self.assertTrue(all(set(x) == {"role", "id", "text", "at"} for x in rows))
        self.assertEqual(self.history.page(1)["messages"][0]["text"], _VOICE + "提问")

    def test_long_rows_share_a_bounded_page(self):
        self.turns = [turn(i, answer="长" * 26000) for i in reversed(range(10))]
        rows = self.history.page(0)["messages"]
        self.assertEqual(len(rows), 20)
        self.assertLessEqual(sum(len(x["text"]) for x in rows), 50000)
        self.assertTrue(all(len(x["text"]) <= 8000 for x in rows))
        self.assertEqual(rows[0]["text"], "问题")
        self.assertIn("Mac", rows[-1]["text"])
