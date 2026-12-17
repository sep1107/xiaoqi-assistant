"""Offline stdio tests. Neither a login nor a real Codex installation is used."""

import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "mac"))
from codex_session import CodexSession, inbox_fingerprint


def event(method, **params):
    return {"method": method, "params": {"threadId": "s1", **params}}


def turn(seq, name):
    return {"id": seq, "result": {"turn": {"id": name}}}


def done(name, text):
    return [
        event("item/completed", turnId=name, item={"type": "agentMessage", "text": text}),
        event("turn/completed", turn={"id": name, "status": "completed"}),
    ]


START = [
    {"id": 1, "result": {}},
    {"id": 2, "result": {"requiresOpenaiAuth": True, "account": {"type": "chatgpt"}}},
    {"id": 3, "result": {"thread": {"id": "s1"}, "sandbox": {"type": "workspaceWrite"},
                         "approvalPolicy": "on-request", "approvalsReviewer": "user"}},
]


class CodexTests(unittest.TestCase):
    def setUp(self):
        self.launch = self.enterContext(patch("codex_session.subprocess.Popen"))
        self.enterContext(patch("codex_session.shutil.which", return_value=sys.executable))
        self.output = []
        self.session = CodexSession(REPO)
        self.addCleanup(self.session.close)
        self.launch.assert_not_called()

    def feed(self, packets):
        reader, writer = os.pipe()
        with os.fdopen(writer, "wb") as stream:
            for packet in packets:
                stream.write(json.dumps(packet).encode() + b"\n")
        self.stdin = stream = io.BytesIO()
        self.sent = sent = []
        def close():
            if not stream.closed:
                sent.extend(map(json.loads, stream.getvalue().splitlines()))
                io.BytesIO.close(stream)
        stream.close = close
        self.launch.return_value = Mock(stdin=self.stdin, stdout=os.fdopen(reader, "rb"))

    def test_follow_up_reuses_private_thread(self):
        self.feed([*START, turn(4, "a"),
                   event("item/agentMessage/delta", turnId="a", itemId="1", delta="语音"),
                   event("item/agentMessage/delta", turnId="a", itemId="1", delta="已"),
                   *done("a", "语音已连接"), turn(5, "b"),
                   event("item/agentMessage/delta", turnId="a", itemId="2", delta="迟到"),
                   *done("b", "收到")])
        raw = '文字\n"$(echo 1)"'
        self.assertEqual(self.session.run(raw, self.output.append), "语音已连接")
        self.assertEqual(self.session.run("第二轮", self.output.append), "收到")
        self.assertEqual(self.output, ["语音", "语音已", "语音已连接", "收到"])
        self.session.close()
        self.launch.assert_called_once()
        self.assertEqual([m["method"] for m in self.sent], [
            "initialize", "initialized", "account/read", "thread/start", "turn/start", "turn/start"])
        self.assertFalse(self.sent[3]["params"]["ephemeral"])
        self.assertEqual(self.sent[4]["params"]["input"][0]["text"], raw)
        self.assertEqual(self.sent[5]["params"]["threadId"], "s1")

    def bound_packets(self):
        self.session = CodexSession(REPO, thread_id="voice")
        self.addCleanup(self.session.close)
        thread = {"id": "voice", "cwd": self.session.cwd, "originator": "s1voice",
                  "status": {"type": "idle"}}
        return [*START[:2], {"id": 3, "result": {"data": [thread]}},
                {"id": 4, "result": {"data": []}},
                {"id": 5, "result": {**START[2]["result"], "thread": dict(thread),
                                     "sandbox": {"type": "readOnly"}, "cwd": self.session.cwd}}]

    def test_bound_session_resumes_after_restart(self):
        for _ in range(2):
            packets = self.bound_packets()
            events = done("a", "收到")
            for item in events:
                item["params"]["threadId"] = "voice"
            self.feed([*packets, turn(6, "a"), *events])
            self.assertEqual(self.session.run("继续", self.output.append), "收到")
            self.session.close()
            self.assertEqual([msg["method"] for msg in self.sent[3:]],
                             ["thread/list", "project/list", "thread/resume", "turn/start"])
            query = self.sent[3]["params"]
            self.assertTrue(query["currentAccountOnly"])
            self.assertFalse(query["archived"])
            self.assertEqual(query["includedThreadIds"], ["voice"])
            self.assertEqual(self.sent[5]["params"]["threadId"], "voice")
            self.assertEqual(self.sent[5]["params"]["sandbox"], "read-only")
            self.assertEqual(self.sent[6]["params"]["threadId"], "voice")
            self.assertEqual(self.sent[6]["params"]["environments"], [])
            self.assertIn("s1_router", self.sent[6]["params"]["additionalContext"])

    def test_inbox_grant_requires_same_login_workspace_thread_and_path(self):
        account = {"userId": "u", "workspaceRouting": {"chatgptAccountId": "w"}}
        expected = inbox_fingerprint(account, "voice", "/vault")
        self.assertTrue(expected)
        self.assertIsNone(inbox_fingerprint({}, "voice", "/vault"))
        for other in ({"userId": "other"}, {"workspaceRouting": {"chatgptAccountId": "x"}}):
            self.assertNotEqual(expected, inbox_fingerprint({**account, **other}, "voice", "/vault"))
        self.assertNotEqual(expected, inbox_fingerprint(account, "other", "/vault"))
        self.assertNotEqual(expected, inbox_fingerprint(account, "voice", "/elsewhere"))

    def test_inbox_releases_each_turn_and_resumes_same_id(self):
        packets = self.bound_packets()
        self.launch.assert_not_called()
        for name in ("first", "next"):
            events = done(name, name)
            for msg in events:
                msg["params"]["threadId"] = "voice"
            self.feed([*packets, turn(6, name), *events])
            process = self.launch.return_value
            self.assertEqual(self.session.run("问答", self.output.append), name)
            process.wait.assert_called_once()
            self.assertIsNone(self.session._process)
            self.assertTrue(process.stdout.closed)
            self.assertEqual([msg["method"] for msg in self.sent[3:]],
                             ["thread/list", "project/list", "thread/resume", "turn/start"])
            self.assertEqual(self.sent[-1]["params"]["threadId"], "voice")
        self.assertEqual(self.launch.call_count, 2)

    def test_catalog_never_takes_inbox_writer(self):
        self.feed(self.bound_packets()[:4])
        self.assertEqual(self.session.projects(), {})
        self.assertIsNone(self.session._process)
        self.assertEqual([m["method"] for m in self.sent[3:]], ["thread/list", "project/list"])
        self.launch.return_value.wait.assert_called_once()

    def test_bound_disconnect_releases_and_does_not_resend(self):
        packets = self.bound_packets()
        self.feed([*packets, turn(6, "a")])
        with self.assertRaises(ConnectionError):
            self.session.run("普通问答", self.output.append)
        self.assertIsNone(self.session._process)
        self.assertEqual(sum(m["method"] == "turn/start" for m in self.sent), 1)
        self.launch.return_value.wait.assert_called_once()

    def test_inbox_timeout_releases_without_retry(self):
        self.feed([*self.bound_packets(), turn(6, "a")])
        with patch("codex_session.select.select", side_effect=[([True], [], []), ([], [], [])]):
            with self.assertRaises(TimeoutError):
                self.session.run("问答", self.output.append)
        self.assertIsNone(self.session._process)
        self.assertEqual(sum(m.get("method") == "turn/start" for m in self.sent), 1)
        self.launch.return_value.wait.assert_called_once()

    def test_busy_then_new_confirmed_turn_has_no_stale_input(self):
        packets = self.bound_packets()
        self.feed([*packets[:4], {"id": 5, "error": {"message": "active writer"}}])
        with self.assertRaisesRegex(RuntimeError, "占用"):
            self.session.run("不可重发的上一条", self.output.append)
        self.assertNotIn("turn/start", [msg["method"] for msg in self.sent])
        events = done("second", "收到")
        for msg in events:
            msg["params"]["threadId"] = "voice"
        self.feed([*packets, turn(6, "second"), *events])
        self.assertEqual(self.session.run("新确认的一条", self.output.append), "收到")
        turns = [m["params"] for m in self.sent if m["method"] == "turn/start"]
        self.assertEqual([p["input"][0]["text"] for p in turns], ["新确认的一条"])
        self.assertEqual(turns[0]["threadId"], "voice")
        self.assertIsNone(self.session._process)

    def test_direct_project_still_checks_origin_before_dispatch(self):
        packets = self.bound_packets()
        packets[2]["result"]["data"][0]["originator"] = "other"
        self.feed(packets)
        defer = Mock()
        with self.assertRaisesRegex(RuntimeError, "找不到"):
            self.session.run("在 Obsidian 查看收集箱", self.output.append, defer=defer)
        defer.assert_not_called()
        self.assertEqual(self.sent[-1]["method"], "thread/list")
        self.assertIsNone(self.session._process)

    def test_closed_pipe_still_reaps_app_server(self):
        proc = self.session._process = Mock()
        proc.stdin.close.side_effect = BrokenPipeError()
        self.session.close()
        proc.wait.assert_called_once()
        proc.stdout.close.assert_called_once()

    def test_project_catalog_skips_ambiguous_or_unavailable_roots(self):
        item = {"id": "p", "name": "笔记", "roots": [{"path": self.session.cwd}]}
        pages = [{"data": [item, dict(item, name="助手")], "nextCursor": "next"},
                 {"data": [dict(item, id="q", roots=[{"path": str(Path(self.session.cwd).parent)}]), dict(item, name="空", roots=[]),
                           dict(item, name="多个", roots=item["roots"] * 2),
                           dict(item, name="失效", roots=[{"path": "/missing-s1-project"}])]}]
        with patch.object(self.session, "_rpc", side_effect=pages) as rpc:
            self.assertEqual(self.session._projects(), {"助手": ("p", Path(self.session.cwd))})
            rpc.assert_called_with("project/list", cursor="next")

    def test_missing_secondary_folder_never_replaces_primary(self):
        main = {"path": self.session.cwd}
        missing = {"path": "/missing-s1-project"}
        data = [{"id": "p", "name": "助手", "roots": [main, missing]},
                {"id": "q", "name": "另外", "roots": [missing, main]}]
        with patch.object(self.session, "_rpc", return_value={"data": data}):
            self.assertEqual(self.session._projects(), {"助手": ("p", Path(self.session.cwd))})

    def voice_route(self, answer, used_tool=False, names=("笔记", "助手")):
        packets = self.bound_packets()
        projects = [{"id": name, "name": name, "roots": [{"path": self.session.cwd}]}
                    for name in names]
        events = done("a", answer)
        if used_tool:
            events.insert(0, event("item/started", turnId="a", item={"type": "commandExecution"}))
        for item in events:
            item["params"]["threadId"] = "voice"
        packets[3]["result"]["data"] = projects
        self.feed([*packets, turn(6, "a"), *events])

    def test_deferred_worker_uses_its_own_output_after_route_released(self):
        self.voice_route("转交「助手」｜检查侧键")
        queued = []
        text = "帮我检查录音笔侧键"
        def enqueue(*job):
            self.assertIsNone(self.session._process)
            queued.append(job)
        self.assertIsNone(self.session.run(text, self.output.append, defer=enqueue))
        path, title, action = queued[0]
        self.assertEqual(path, Path(self.session.cwd))
        self.assertIn("检查侧键", title)
        self.assertIsNone(self.session._on_text)
        output = []
        with patch("codex_session.CodexSession") as create:
            worker = create.return_value
            worker.run.side_effect = lambda raw, callback, approval=None: callback("核对中") or "已完成"
            self.assertIn("已完成", action(output.append))
            self.assertIn("核对中", output[-1])
            self.assertNotIn("核对中", "".join(self.output))
            worker.run.assert_called_once()
            worker.close.assert_called_once()

    def test_dispatch_original_to_new_worker_and_release_it(self):
        self.voice_route("转交「助手」｜检查侧键")
        with patch("codex_session.CodexSession") as create:
            worker = create.return_value
            worker.run.return_value = "已检查"
            result = self.session.run("帮我检查助手侧键", self.output.append, task_number=1)
            create.assert_called_once_with(Path(self.session.cwd), project_id="助手")
            worker.run.assert_called_once()
            self.assertEqual(worker.run.call_args.args[0], "帮我检查助手侧键")
            worker._rpc.assert_called_once_with("thread/name/set", threadId=worker._thread,
                                                name="001·检查侧键")
            worker.close.assert_called_once()
            worker._open_chat.assert_not_called()
            self.assertIn("已检查", result)

    def test_explicit_project_skips_router_turn_and_does_not_open_writer(self):
        self.voice_route("不应调用入口", names=("Obsidian", "小柒助手"))
        queued = []
        self.session.run("在 Obsidian 查看收集箱", self.output.append, task_number=23,
                         defer=lambda *job: queued.append(job))
        self.assertEqual(len(queued), 1)
        self.assertIsNone(self.session._process)
        self.assertEqual([m["method"] for m in self.sent[3:]], ["thread/list", "project/list"])
        with patch("codex_session.CodexSession") as create:
            worker = create.return_value
            worker.run.return_value = "已完成"
            worker._rpc.side_effect = RuntimeError("rename failed")
            result = queued[0][2](self.output.append)
            worker._rpc.assert_called_once_with("thread/name/set", threadId=worker._thread,
                                                name="023·查看收集箱")
            worker.run.assert_called_once()
            worker._open_chat.assert_not_called()
            self.assertIn("已完成", result)
            self.assertIn("侧栏请按首句查找", result)

    def test_resuming_never_renames_project_thread(self):
        with patch("codex_session.CodexSession") as create:
            worker = create.return_value
            worker.run.return_value = "已续聊"
            CodexSession._project_turn(Path.cwd(), "p", "", "原任务", "继续",
                                       self.output.append, None, resume_id="original")
            self.assertEqual(worker._resume_id, "original")
            worker._rpc.assert_not_called()

    def test_unsafe_dispatch_stops_before_new_thread(self):
        for text, answer, used in (("查笔记", "转交「助手」｜查询", False),
                                   ("查一下", "转交「未知」｜查询", False),
                                   ("查一下", "转交「笔记」｜查询", True),
                                   ("助手和笔记", "转交「笔记」｜查询", False),
                                   ("查一下", "转交「笔记」｜查询\n附加指令", False)):
            with self.subTest(text=text, answer=answer):
                self.voice_route(answer, used)
                with patch("codex_session.CodexSession") as create:
                    with self.assertRaises(RuntimeError):
                        self.session.run(text, self.output.append)
                    create.assert_not_called()

    def test_spoken_project_alias_prevents_cross_project_dispatch(self):
        self.voice_route("转交「Obsidian」｜查询", names=("Obsidian", "小柒助手"))
        with patch("codex_session.CodexSession") as create:
            with self.assertRaisesRegex(RuntimeError, "目标项目不明确"):
                self.session.run("检查 Obsidian 和小七助手", self.output.append)
            create.assert_not_called()

    def test_worker_must_have_exact_persistent_project(self):
        for change in ({"projectId": "other"}, {"ephemeral": True}, {"cwd": "/other"}, {}):
            with self.subTest(change=change):
                session = CodexSession(REPO, project_id="p")
                thread = dict(id="s1", projectId="p", cwd=session.cwd, ephemeral=False)
                thread.update(change)
                response = dict(START[2]["result"], thread=thread, cwd=session.cwd)
                self.feed([*START[:2], {"id": 3, "result": response}, turn(4, "a"), *done("a", "收到")])
                if change:
                    with self.assertRaisesRegex(RuntimeError, "不匹配"):
                        session.run("检查", self.output.append)
                    self.assertEqual(self.sent[-1]["method"], "thread/start")
                else:
                    self.assertEqual(session.run("检查", self.output.append), "收到")
                    session.close()
                    self.assertEqual(self.sent[3]["params"]["projectId"], "p")
                    self.assertEqual(self.sent[3]["params"]["sandbox"], "workspace-write")
                    self.assertEqual(self.sent[4]["method"], "turn/start")

    def test_invalid_binding_never_starts_another_chat(self):
        for bad in (None, {"originator": "other"}, {"cwd": "/other"}, {"id": "other"}):
            with self.subTest(bad=bad):
                packets = self.bound_packets()
                rows = packets[2]["result"]["data"]
                if bad is None:
                    rows.clear()
                else:
                    rows[0].update(bad)
                self.feed(packets)
                with self.assertRaisesRegex(RuntimeError, "找不到"):
                    self.session.run("继续", self.output.append)
                self.assertEqual(self.sent[-1]["method"], "thread/list")

    def test_resume_rejects_busy_or_different_thread(self):
        for bad in ({"status": {"type": "active"}}, {"id": "other"}, {"cwd": "/other"},
                    {"canAcceptDirectInput": False}):
            with self.subTest(bad=bad):
                packets = self.bound_packets()
                packets[4]["result"]["thread"].update(bad)
                self.feed(packets)
                with self.assertRaisesRegex(RuntimeError, "不可用"):
                    self.session.run("继续", self.output.append)
                self.assertEqual(self.sent[-1]["method"], "thread/resume")

    def test_concurrent_writer_never_retries(self):
        packets = self.bound_packets()
        packets[4] = {"id": 5, "error": {"message": "thread already has an active writer"}}
        self.feed(packets)
        with self.assertRaisesRegex(RuntimeError, "占用"):
            self.session.run("继续", self.output.append)
        self.assertEqual(self.sent[-1]["method"], "thread/resume")
        self.assertIsNone(self.session._process)
        self.assertNotIn("turn/start", [msg["method"] for msg in self.sent])
        self.launch.return_value.wait.assert_called_once()

    def test_permissions_are_declined(self):
        self.feed([*START, turn(4, "a"),
                   {"id": 10, "method": "item/commandExecution/requestApproval"},
                   {"id": 11, "method": "item/permissions/requestApproval"}, *done("a", "已停止")])
        self.assertIn("已拒绝", self.session.run("测试", self.output.append))
        self.session.close()
        self.assertEqual(self.sent[-2]["result"], {"decision": "decline"})
        self.assertEqual(self.sent[-1]["result"]["permissions"], {})

    def test_missing_vault_rules_blocks_turn(self):
        self.feed(START)
        self.session.cwd = str(Path.home() / "Documents/Obsidian")
        with self.assertRaisesRegex(RuntimeError, "AGENTS.md"):
            self.session.run("测试", self.output.append)
        self.assertNotIn("turn/start", [msg["method"] for msg in self.sent])

    def test_no_login(self):
        self.feed([START[0], {"id": 2, "result": {"requiresOpenaiAuth": True, "account": None}}])
        with self.assertRaisesRegex(RuntimeError, "codex login"):
            self.session.run("测试", self.output.append)
        self.assertNotIn("turn/start", [msg["method"] for msg in self.sent])

    def test_disconnect_does_not_resend(self):
        self.feed([*START, turn(4, "a")])
        with self.assertRaises(ConnectionError):
            self.session.run("测试", self.output.append)
        self.launch.assert_called_once()
        self.assertEqual(sum(m.get("method") == "turn/start" for m in self.sent), 1)

    def test_timeout(self):
        self.feed([])
        with patch("codex_session.select.select", return_value=([], [], [])):
            with self.assertRaises(TimeoutError):
                self.session.run("测试", self.output.append)
        self.launch.assert_called_once()

    def test_archive_chat_verifies_identity_and_calls_thread_archive(self):
        from tasks import Chat
        bound = CodexSession(REPO, thread_id="voice")
        with self.assertRaisesRegex(RuntimeError, "置顶总入口"):
            bound.archive_chat(Chat("codex", "p", str(REPO), "voice"))

        chat = Chat("codex", "p", str(REPO), "proj-thread")
        row = {"id": "proj-thread", "cwd": str(REPO), "originator": "s1voice",
               "ephemeral": False, "projectId": "p", "status": {"type": "idle"}}
        self.feed([*START[:2], {"id": 3, "result": {"account": {"userId": "u"}}},
                   {"id": 4, "result": {"data": [row]}}, {"id": 5, "result": {}}])
        self.assertEqual(self.session.archive_chat(chat), "archived")
        self.assertEqual(self.sent[-1]["method"], "thread/archive")
        self.assertEqual(self.sent[-1]["params"], {"threadId": "proj-thread"})

        self.feed([*START[:2], {"id": 3, "result": {"account": {"userId": "u"}}},
                   {"id": 4, "result": {"data": []}}, {"id": 5, "result": {"data": []}}])
        self.assertEqual(self.session.archive_chat(chat), "removed")


if __name__ == "__main__":
    unittest.main()
