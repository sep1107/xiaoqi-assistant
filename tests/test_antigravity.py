"""Offline routing, Antigravity Desktop sidecar IPC, transcript tailing, and S1 PreToolUse gate tests."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
from antigravity import AntigravityBridge, Choice, antigravity_projects, match_antigravity
from approvals import ApprovalChannel, ApprovalDenied
from tasks import TaskBoard

SIDECAR_DIR = Path.home() / ".gemini/config/sidecars/s1voice"
PLUGIN_DIR = Path.home() / ".gemini/config/plugins/s1voice"


def _project_json(pid: str, name: str, paths: list[Path], *, sidecar: str = "") -> dict:
    uris = [{"folderUri": "file://" + urllib.parse.quote(str(p))} for p in paths]
    obj = {
        "id": pid,
        "name": name,
        "projectResources": {"resources": uris},
    }
    if sidecar:
        obj["sidecar"] = {"sidecarId": sidecar}
    return obj


class ProjectAndRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.vault = self.root / "Obsidian"
        self.voice = self.root / "小柒助手"
        self.work = self.vault / "Projects" / "Work"
        self.privacy = self.vault / "90.归档Archive" / "99.隐私Privacy"
        for folder in (self.vault, self.voice, self.work, self.privacy):
            folder.mkdir(parents=True)

        self.pdir = self.root / "projects"
        self.pdir.mkdir()
        (self.pdir / "obsidian.json").write_text(
            json.dumps(_project_json("ag-obs", "Obsidian", [self.vault])), encoding="utf-8"
        )
        (self.pdir / "work.json").write_text(
            json.dumps(_project_json("ag-work", "Work", [self.work])), encoding="utf-8"
        )
        # Sidecar internal project sharing the same folder must be ignored.
        (self.pdir / "sidecar.json").write_text(
            json.dumps(_project_json("ag-sc", "weekly-seo", [self.vault], sidecar="weekly-seo")),
            encoding="utf-8",
        )
        # Privacy project must never be exposed.
        (self.pdir / "priv.json").write_text(
            json.dumps(_project_json("ag-priv", "隐私", [self.privacy])), encoding="utf-8"
        )

    def test_discovers_user_projects_and_skips_sidecars_and_privacy(self):
        catalog = antigravity_projects(self.pdir)
        self.assertEqual(catalog, {
            "Obsidian": ("ag-obs", self.vault),
            "Work": ("ag-work", self.work),
        })

    def test_invalid_folder_resources_are_skipped(self):
        for raw in (1, [1], {"resources": [None]}, {"resources": [{"folderUri": "file://["}]}):
            (self.pdir / "bad.json").write_text(json.dumps({"id": "bad", "name": "bad",
                                                            "projectResources": raw}))
            self.assertNotIn("bad", antigravity_projects(self.pdir))

    def test_unnamed_and_grok_phrases_stay_with_codex(self):
        ag = antigravity_projects(self.pdir)
        codex = {"Obsidian": ("cx-1", self.vault), "小柒助手": ("cx-2", self.voice)}
        for phrase in ("整理收集箱", "用 Codex 看笔记", "交给你看看今天的笔记", "用 Grok 检查代码"):
            self.assertIsNone(match_antigravity(phrase, ag, codex, self.vault), phrase)

    def test_routes_named_antigravity_with_codex_tuple_projects_and_title(self):
        ag = antigravity_projects(self.pdir)
        codex = {"Obsidian": ("cx-1", self.vault), "小柒助手": ("cx-2", self.voice)}
        choice = match_antigravity("小柒助手，交给反重力查看黑曜石笔记里的收集箱规则。", ag, codex, self.vault)
        self.assertIsNotNone(choice)
        self.assertEqual(choice.project_id, "ag-obs")
        self.assertEqual(choice.path, self.vault)
        self.assertIn("收集箱规则", choice.title)
        self.assertTrue(choice.heading.startswith("【Antigravity · Obsidian】"))

        # Default launch folder when no project name is spoken.
        default_choice = match_antigravity("用 Antigravity 总结今天待办", ag, codex, self.vault)
        self.assertEqual((default_choice.project_id, default_choice.path), ("ag-obs", self.vault))
        for phrase in ("谷歌助手问一下我的项目进展", "嗯，谷歌助手看看个站项目", "反重力检查这个工程",
                       "小柒助手，问谷歌助手快乐8项目部署在哪", "反重力查看所有项目"):
            generic = match_antigravity(phrase, ag, codex, self.vault)
            self.assertEqual((generic.project_id, generic.path), ("ag-obs", self.vault), phrase)

        ag_both = dict(ag, **{"小柒助手": ("ag-voice", self.voice)})
        for phrase in ("谷歌助手检查小柒项目的路由", "小奇助手，让反重力查看小奇助手侧键"):
            voice_choice = match_antigravity(phrase, ag_both, codex, self.vault)
            self.assertEqual((voice_choice.project_id, voice_choice.path), ("ag-voice", self.voice), phrase)

    def test_rejects_conflicting_agents_or_projects_or_unregistered_folder(self):
        ag = antigravity_projects(self.pdir)
        codex = {"Obsidian": ("cx-1", self.vault), "小柒助手": ("cx-2", self.voice)}
        with self.assertRaisesRegex(RuntimeError, "一个助手"):
            match_antigravity("让 Codex 和反重力一起看 Obsidian", ag, codex, self.vault)
        with self.assertRaisesRegex(RuntimeError, "目标项目不明确"):
            match_antigravity("反重力同时看 Obsidian 和小柒助手", ag, codex, self.vault)
        with self.assertRaisesRegex(RuntimeError, "请先在 Antigravity 左栏 Projects 添加「小柒助手」"):
            match_antigravity("交给反重力检查小七助手侧键", ag, codex, self.vault)


class BridgeAndHookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.vault = self.root / "Obsidian"
        self.vault.mkdir()
        self.pdir = self.root / "projects"
        self.pdir.mkdir()
        (self.pdir / "obs.json").write_text(
            json.dumps(_project_json("ag-obs", "Obsidian", [self.vault])), encoding="utf-8"
        )
        self.data_dir = self.root / "sidecar_data"
        for sub in ("requests", "responses", "active", "approvals"):
            (self.data_dir / sub).mkdir(parents=True)
        self.brain_dir = self.root / "brain"
        self.brain_dir.mkdir()
        self.bridge = AntigravityBridge(
            self.vault,
            lambda: {"Obsidian": ("cx-1", self.vault)},
            projects_dir=self.pdir,
            data_dir=self.data_dir,
            brain_dir=self.brain_dir,
        )

    def _beat(self, age: float = 0.0):
        (self.data_dir / "heartbeat.json").write_text(
            json.dumps({"ts": time.time() - age, "pid": os.getpid(), "protocol": 2}), encoding="utf-8"
        )

    def test_requires_live_sidecar_heartbeat(self):
        choice = self.bridge.choose("反重力查看收集箱")
        with self.assertRaisesRegex(RuntimeError, "Automations 面板启用「小柒助手桥接」"):
            self.bridge.run(choice, "反重力查看收集箱", lambda _t: None, None)

    def test_creates_sidebar_chat_streams_focus_and_returns_full_reply(self):
        self._beat()
        conv_id = "11111111-2222-3333-4444-555555555555"
        logs = self.brain_dir / conv_id / ".system_generated" / "logs"
        logs.mkdir(parents=True)
        transcript = logs / "transcript_full.jsonl"
        created_requests = []
        polls = 0
        stop_worker = threading.Event()

        def fake_sidecar():
            nonlocal polls
            while not stop_worker.is_set():
                for req_file in sorted((self.data_dir / "requests").glob("*.json")):
                    if req_file.name.startswith("."):
                        continue
                    req_id = req_file.stem
                    req = json.loads(req_file.read_text(encoding="utf-8"))
                    req_file.unlink(missing_ok=True)
                    if req["action"] == "create":
                        created_requests.append(req)
                        res = self._conversation()
                    elif req["action"] == "send":
                        created_requests.append(req)
                        transcript.write_text(
                            json.dumps({
                                "step_index": 1,
                                "source": "MODEL",
                                "type": "PLANNER_RESPONSE",
                                "tool_calls": [{"name": "update_focus", "args": {"focus": "\"查阅收集箱索引\""}}],
                            }, ensure_ascii=False) + "\n",
                            encoding="utf-8",
                        )
                        res = {"id": conv_id, "turn": req["turn"]}
                    else:
                        polls += 1
                        if polls >= 2:
                            with transcript.open("a", encoding="utf-8") as fp:
                                fp.write(json.dumps({
                                    "step_index": 2,
                                    "source": "MODEL",
                                    "type": "PLANNER_RESPONSE",
                                    "content": "收集箱目前共 3 条待确认笔记。",
                                }, ensure_ascii=False) + "\n")
                            state = "RUN_STATE_IDLE"
                        else:
                            state = "RUN_STATE_RUNNING"
                        res = self._conversation(state={"runState": state})
                    (self.data_dir / "responses" / f"{req_id}.json").write_text(
                        json.dumps({"ok": True, "result": res}), encoding="utf-8"
                    )
                time.sleep(0.03)

        worker = threading.Thread(target=fake_sidecar, daemon=True)
        worker.start()
        self.addCleanup(stop_worker.set)

        updates = []
        choice = self.bridge.choose("交给反重力查看收集箱")
        callback = Mock()
        answer = self.bridge.run(choice, "交给反重力查看收集箱", updates.append, None, on_conversation=callback, task_number=2)
        callback.assert_called_once_with(conv_id)
        self.assertNotIn("text", created_requests[0])
        self.assertEqual(created_requests[1]["text"], "交给反重力查看收集箱")
        self.assertEqual(created_requests[0]["projectId"], "ag-obs")
        self.assertEqual(created_requests[0]["title"], "002·查看收集箱")
        self.assertTrue(any("查阅收集箱索引" in u for u in updates))
        self.assertTrue(answer.endswith("收集箱目前共 3 条待确认笔记。"))
        self.assertFalse((self.data_dir / "active" / f"{conv_id}.json").exists())

    def _conversation(self, **changes):
        return {"id": "11111111-2222-3333-4444-555555555555",
                "metadata": {"projectId": "ag-obs", "tags": ["s1voice"]},
                "state": {"runState": "RUN_STATE_IDLE"}, **changes}

    def test_legacy_sidecar_prompts_reload_instead_of_sending(self):
        (self.data_dir / "heartbeat.json").write_text(json.dumps({"ts": time.time()}))
        self.bridge._sidecar_rpc = Mock()
        with self.assertRaisesRegex(RuntimeError, "重启"):
            self.bridge.run(self.bridge.choose("反重力查看收集箱"), "验证", Mock(), None)
        self.bridge._sidecar_rpc.assert_not_called()

    def test_cancelled_turn_cannot_report_success_or_release_guard(self):
        self._beat()
        conv = self._conversation()
        def rpc(req):
            if req["action"] == "create":
                return conv
            if req["action"] == "send":
                return {"id": conv["id"], "turn": req["turn"]}
            return self._conversation(state={"runState": "RUN_STATE_CANCELLING"})
        self.bridge._sidecar_rpc = rpc
        callback = Mock()
        with self.assertRaisesRegex(RuntimeError, "已取消"):
            self.bridge.run(self.bridge.choose("反重力查看收集箱"), "验证", Mock(), None,
                            on_conversation=callback)
        callback.assert_called_once_with(conv["id"])
        active = self.data_dir / "active" / (conv["id"] + ".json")
        self.assertEqual(json.loads(active.read_text())["expires"], 0)

    @unittest.skipUnless((PLUGIN_DIR / "gate.py").is_file(), "Optional Antigravity gate not installed")
    def test_guard_rejects_late_allow_after_active_turn_changes(self):
        conv_id = self._conversation()["id"]
        active = self.data_dir / "active" / (conv_id + ".json")
        meta = {"conversationId": conv_id, "cwd": str(self.vault),
                "expires": time.time() + 60, "turn": "aabbccdd"}
        active.write_text(json.dumps(meta))
        responses = []
        def check_guard():
            responses.append(self._run_gate({"conversationId": conv_id, "toolCall": {
                "name": "run_command", "args": {"BypassSandbox": True, "CommandLine": "printf test"}}}))
        worker = threading.Thread(target=check_guard, daemon=True)
        worker.start()
        folder = self.data_dir / "approvals"
        for _ in range(80):
            request = next(folder.glob("*.req.json"), None)
            if request:
                break
            time.sleep(.025)
        self.assertIsNotNone(request)
        active.write_text(json.dumps(dict(meta, turn="ddccbbaa")))
        response = request.with_name(request.name.replace(".req.json", ".res.json"))
        response.write_text(json.dumps({"allowed": True, "turn": "aabbccdd"}))
        worker.join(2)
        self.assertEqual(responses[0]["decision"], "deny")

    def test_followup_reads_only_new_messages_and_keeps_same_id(self):
        self._beat()
        conv = self._conversation()
        conv_id = conv["id"]
        path = self.brain_dir / conv_id / ".system_generated/logs/transcript_full.jsonl"
        path.parent.mkdir(parents=True)
        def append(content, calls=None):
            with path.open("a", encoding="utf-8") as fp:
                fp.write(json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE",
                                     "content": content, "tool_calls": calls}) + "\n")
        append("第一轮回复")
        steps = []
        def rpc(req):
            self.assertEqual(req["conversationId"], conv_id)
            steps.append(req["action"])
            if req["action"] == "send":
                active = json.loads((self.data_dir / "active" / f"{conv_id}.json").read_text())
                self.assertEqual(active["turn"], req["turn"])
                self.assertEqual(req["text"], "接着上一轮")
                append("阶段性进度", [{"name": "update_focus"}])
                return {"id": conv_id, "turn": req["turn"]}
            if len(steps) == 3:
                append("第二轮回复")
            return conv
        self.bridge._sidecar_rpc = rpc
        chosen = self.bridge.choose("反重力查看收集箱")
        updates, handed_off = [], []
        result = self.bridge.run(chosen, "接着上一轮", updates.append, None,
                                 conversation_id=conv_id, on_conversation=handed_off.append)
        self.assertEqual(handed_off, [conv_id])
        self.assertEqual(steps, ["get", "send", "get", "get"])
        self.assertNotIn("第一轮回复", str(updates))
        self.assertTrue(result.endswith("第二轮回复"))

    def test_invalid_followup_never_creates_or_submits(self):
        self._beat()
        choice = self.bridge.choose("反重力查看收集箱")
        for changed in ({"id": "deadbeef"}, {"metadata": {"projectId": "ag-obs"}},
                        {"metadata": {"projectId": "other", "tags": ["s1voice"]}},
                        {"annotations": {"archived": True}},
                        {"state": {"runState": "RUN_STATE_RUNNING"}}, {}):
            with self.subTest(changed=changed):
                self.bridge._sidecar_rpc = Mock(return_value=self._conversation(**changed))
                on_conversation = Mock()
                conv_id = self._conversation()["id"]
                with self.assertRaises(RuntimeError):
                    self.bridge.run(choice, "继续", Mock(), None, conversation_id=conv_id,
                                    on_conversation=on_conversation)
                self.bridge._sidecar_rpc.assert_called_once_with({"action": "get", "conversationId": conv_id})
                on_conversation.assert_not_called()

    def test_failed_or_uncertain_send_does_not_retry_or_disable_guard(self):
        self._beat()
        choice = self.bridge.choose("反重力查看收集箱")
        conv = self._conversation()
        self.bridge._sidecar_rpc = Mock(side_effect=[conv, TimeoutError()])
        callback = Mock()
        with self.assertRaises(TimeoutError):
            self.bridge.run(choice, "检查", Mock(), None, on_conversation=callback)
        self.assertEqual([call.args[0]["action"] for call in self.bridge._sidecar_rpc.call_args_list],
                         ["create", "send"])
        callback.assert_not_called()
        if (PLUGIN_DIR / "gate.py").is_file():
            self.assertEqual(self._run_gate({"conversationId": conv["id"], "toolCall": {
                "name": "update_focus", "args": {}}})["decision"], "deny")

    def test_stale_ticket_cannot_be_approved_in_another_turn(self):
        for turn, expiry in (("badcafe0", time.time() + 60), ("deadbeef", time.time() - 10)):
            req = self.data_dir / "approvals/11111111.req.json"
            req.write_text(json.dumps({"id": "11111111", "conversationId": "22222222",
                                       "expires": expiry, "seconds": 60, "text": "old", "turn": turn}))
            channel = Mock()
            self.bridge._poll_approvals("22222222", (channel, 1), time.monotonic() + 60, {}, "deadbeef")
            channel.request.assert_not_called()
            self.assertFalse(json.loads((req.parent / "11111111.res.json").read_text())["allowed"])

    @unittest.skipUnless((SIDECAR_DIR / "daemon.py").is_file(), "Optional Antigravity sidecar not installed")
    def test_sidecar_creates_empty_then_checks_guard_before_single_message(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("s1_daemon", SIDECAR_DIR / "daemon.py")
        daemon = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(daemon)
        daemon._data_dir = lambda: self.data_dir
        conv = self._conversation()
        guard = self.data_dir / "active" / (conv["id"] + ".json")
        guard.write_text(json.dumps({"conversationId": conv["id"], "projectId": "ag-obs",
                                     "turn": "aabbccdd", "expires": time.time() + 60}))
        daemon._rpc = Mock(side_effect=[{"conversation": conv}, conv, conv])
        daemon.subprocess = Mock()
        daemon._handle("", "", {"action": "create", "projectId": "ag-obs"})
        self.assertNotIn("prompt", daemon._rpc.call_args.args[3])
        req = {"action": "send", "projectId": "ag-obs", "conversationId": conv["id"],
               "turn": "aabbccdd", "text": "验证", "sendBy": time.time() + 10}
        self.assertEqual(daemon._handle("", "", req), {"id": conv["id"], "turn": req["turn"]})
        daemon.subprocess.run.assert_called_once()
        self.assertEqual(daemon.subprocess.run.call_args.args[0][1:],
                         ["send-message", "--as-user", "--model=pro", "--", conv["id"], "验证"])
        with self.assertRaises(RuntimeError):
            daemon._handle("", "", dict(req, turn="12345678"))
        self.assertEqual(daemon._rpc.call_args.args[2], "GetConversation")

    def _run_gate(self, payload: dict, *, extra_roots=()) -> dict:
        roots = ", ".join(f"pathlib.Path({str(p)!r})" for p in extra_roots)
        patch_roots = f"gate._READ_ROOTS = gate._READ_ROOTS + ({roots},); " if roots else ""
        code = (
            "import sys, pathlib; "
            f"sys.path.insert(0, {str(PLUGIN_DIR)!r}); "
            "import gate; "
            f"gate._DATA = pathlib.Path({str(self.data_dir)!r}); "
            f"gate._BRAIN = pathlib.Path({str(self.brain_dir)!r}); "
            + patch_roots +
            "raise SystemExit(gate.main())"
        )
        proc = subprocess.run(
            ["/usr/bin/python3", "-u", "-B", "-c", code],
            input=json.dumps(payload, ensure_ascii=False),
            text=True,
            capture_output=True,
            timeout=5,
            check=True,
        )
        return json.loads(proc.stdout.strip())

    @unittest.skipUnless((PLUGIN_DIR / "gate.py").is_file(), "Optional Antigravity gate not installed")
    def test_gate_ignores_normal_chats_and_blocks_privacy_and_routes_s1_approval(self):
        conv_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        outside = self.root / "outside.txt"
        # 1. Normal desktop chat (not in active/): passes through immediately.
        normal = self._run_gate({
            "conversationId": conv_id,
            "cwd": str(self.vault),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "rm -rf /tmp/x", "BypassSandbox": True}},
        })
        self.assertEqual(normal, {"decision": "allow"})

        # Register as active S1 conversation.
        active = self.data_dir / "active" / f"{conv_id}.json"
        active.write_text(json.dumps({
            "conversationId": conv_id,
            "cwd": str(self.vault),
            "expires": time.time() + 120,
            "turn": "deadbeef",
        }), encoding="utf-8")

        # 2. Privacy path is unconditionally denied without asking S1.
        priv = self._run_gate({
            "conversationId": conv_id,
            "cwd": str(self.vault),
            "toolCall": {"name": "read_file", "args": {"Path": str(self.vault / "90.归档Archive/99.隐私Privacy/a.md")}},
        })
        self.assertEqual(priv["decision"], "deny")

        # 3. Workspace and external Developer source reads pass through; secrets and writes do not.
        inside = self._run_gate({
            "conversationId": conv_id,
            "cwd": str(self.vault),
            "toolCall": {"name": "read_file", "args": {"Path": str(self.vault / "index.md")}},
        })
        self.assertEqual(inside, {"decision": "allow"})

        ext_dev = self.root / "ext_developer"
        (ext_dev / "KO1").mkdir(parents=True)
        src_file = ext_dev / "KO1" / "main.kt"
        src_file.write_text("fun main() {}", encoding="utf-8")
        env_file = ext_dev / "KO1" / ".env"
        env_file.write_text("SECRET=1", encoding="utf-8")
        ext_read = self._run_gate({
            "conversationId": conv_id,
            "cwd": str(self.vault),
            "toolCall": {"name": "read_file", "args": {"Path": str(src_file)}},
        }, extra_roots=(ext_dev,))
        self.assertEqual(ext_read, {"decision": "allow"})

        short_active = self.data_dir / "active" / f"{conv_id}.json"
        short_active.write_text(json.dumps({
            "conversationId": conv_id,
            "cwd": str(self.vault),
            "expires": time.time() + 1.2,
            "turn": "deadbeef",
        }), encoding="utf-8")
        for blocked_call in (
            {"name": "read_file", "args": {"Path": str(env_file)}},
            {"name": "write_file", "args": {"Path": str(src_file), "Content": "x"}},
        ):
            res = self._run_gate({"conversationId": conv_id, "cwd": str(self.vault), "toolCall": blocked_call},
                                 extra_roots=(ext_dev,))
            self.assertEqual(res["decision"], "deny")
        active.write_text(json.dumps({
            "conversationId": conv_id,
            "cwd": str(self.vault),
            "expires": time.time() + 120,
            "turn": "deadbeef",
        }), encoding="utf-8")

        for name, args in (("run_command", {"CommandLine": "x" * 13000, "BypassSandbox": True}),
                           ("read_file", {}), ("write_file", {}), ("run_command", {})):
            self.assertEqual(self._run_gate({"conversationId": conv_id, "cwd": str(self.vault),
                             "toolCall": {"name": name, "args": args}})["decision"], "deny")

        # 4. Out-of-sandbox command pauses for S1 approval card (test both Allow and Deny).
        for allow in (True, False):
            cards = []

            def emit(kind, key, text, **fields):
                if kind == "approval":
                    cards.append((key, text))
                    chan.answer(key, allow)
                return True

            chan = ApprovalChannel(emit)
            holder = {}

            def call_gate():
                holder["out"] = self._run_gate({
                    "conversationId": conv_id,
                    "cwd": str(self.vault),
                    "toolCall": {
                        "name": "run_command",
                        "args": {"CommandLine": "/usr/bin/printf S1_OK", "BypassSandbox": True},
                    },
                })

            t = threading.Thread(target=call_gate, daemon=True)
            t.start()
            pending = {}
            denied = False
            deadline = time.monotonic() + 3
            while t.is_alive() and time.monotonic() < deadline:
                if self.bridge._poll_approvals(conv_id, (chan, 1), time.monotonic() + 60, pending, "deadbeef"):
                    denied = True
                time.sleep(0.03)
            t.join(2)
            chan.close()

            self.assertEqual(len(cards), 1)
            self.assertIn("/usr/bin/printf S1_OK", cards[0][1])
            if allow:
                self.assertFalse(denied)
                self.assertEqual(holder["out"]["decision"], "allow")
                self.assertNotIn("permissionOverrides", holder["out"])
            else:
                self.assertTrue(denied)
                self.assertEqual(holder["out"]["decision"], "deny")

    @unittest.skipUnless((PLUGIN_DIR / "gate.py").is_file(), "Optional Antigravity gate not installed")
    def test_expired_guard_blocks_inflight_turn_but_releases_after_desktop_reply(self):
        conv_id = self._conversation()["id"]
        active = self.data_dir / "active" / (conv_id + ".json")
        active.write_text(json.dumps({"conversationId": conv_id, "cwd": str(self.vault),
                                      "expires": 0, "turn": "aabbccdd"}))
        logs = self.brain_dir / conv_id / ".system_generated/logs"
        logs.mkdir(parents=True)
        stamp = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
        transcript = logs / "transcript.jsonl"
        transcript.write_text(json.dumps({"type": "USER_INPUT", "created_at": stamp(time.time() - 60)}) + "\n")
        call = {"conversationId": conv_id, "toolCall": {"name": "update_focus", "args": {}}}
        self.assertEqual(self._run_gate(call)["decision"], "deny")
        self.assertTrue(active.exists())
        os.utime(active, (time.time() - 30, time.time() - 30))
        with transcript.open("a") as fp:
            fp.write(json.dumps({"type": "USER_INPUT", "created_at": stamp(time.time())}) + "\n")
        self.assertEqual(self._run_gate(call), {"decision": "allow"})
        self.assertFalse(active.exists())

    def test_pending_s1_approval_does_not_consume_turn_budget(self):
        import antigravity
        self._beat()
        conv = self._conversation()
        path = self.brain_dir / conv["id"] / ".system_generated/logs/transcript_full.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text("")
        start = time.monotonic()
        def rpc(req):
            if req["action"] == "create":
                return conv
            if req["action"] == "send":
                return {"id": conv["id"], "turn": req["turn"]}
            if time.monotonic() - start > 1.25:
                with path.open("a") as fp:
                    fp.write(json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "完成"}) + "\n")
                return conv
            return self._conversation(state={"runState": "RUN_STATE_RUNNING"})
        def approvals(_c, _a, _d, pending, _t):
            if time.monotonic() - start < 1.2:
                pending["x"] = None
            else:
                pending.clear()
            return False
        self.bridge._sidecar_rpc = rpc
        self.bridge._poll_approvals = approvals
        old = antigravity._TIMEOUT
        antigravity._TIMEOUT = 1.6
        try:
            out = self.bridge.run(self.bridge.choose("反重力查看收集箱"), "验证", Mock(), None)
        finally:
            antigravity._TIMEOUT = old
        self.assertTrue(out.endswith("完成"))

    def test_taskboard_dispatches_antigravity_without_calling_codex_and_tracks_denial(self):
        choice = Choice("ag-obs", "Obsidian", self.vault, "检查测试", "【Antigravity · Obsidian】检查测试")

        class StubBridge:
            def choose(self, text):
                return None if "未知" in text else choice

            def run(self, chosen, text, on_text, approval, *, on_conversation=None, task_number=None):
                if "拒绝" in text:
                    raise ApprovalDenied(chosen.heading + "\n有操作未获授权，已拒绝。")
                return chosen.heading + "\n处理完毕"

        codex = Mock()
        board = TaskBoard(codex, StubBridge())
        for ident, prompt, expected_kind, expected_phase in (
            ("1", "交给反重力检查笔记", "done", "已完成"),
            ("2", "交给反重力执行被拒绝操作", "error", "授权被拒"),
        ):
            done = threading.Event()
            events = []

            def emit(kind, req_id, msg, done=done, events=events):
                events.append((kind, msg))
                if kind in ("done", "error"):
                    done.set()
                return True

            board.submit(ident, prompt, emit)
            self.assertTrue(done.wait(2))
            self.assertEqual(events[-1][0], expected_kind)
            self.assertIn(expected_phase, board.status("latest"))
        done1 = threading.Event()
        events1 = []
        board.submit("3", "嗯谷歌助手检查笔记",
                     lambda k, _i, m: (events1.append((k, m)), done1.set() if k in ("done", "error") else None) or True)
        self.assertTrue(done1.wait(2))
        self.assertEqual(events1[-1][0], "done")
        self.assertEqual(board.center()["tasks"][0]["agent"], "antigravity")

        done2 = threading.Event()
        board.submit("4", "嗯谷歌助手打开未知项目", lambda k, _i, _m: done2.set() if k in ("done", "error") else True)
        self.assertTrue(done2.wait(2))
        self.assertEqual(board.center()["tasks"][0]["agent"], "antigravity")
        codex.run.assert_not_called()

    def test_archive_chat_updates_live_and_drops_deleted_records(self):
        from tasks import Chat
        conv = self._conversation()
        chat = Chat("antigravity", "ag-obs", str(self.vault), conv["id"])
        # Stale record without sidecar heartbeat still cleans up when missing=True.
        self.assertEqual(self.bridge.archive_chat(chat, missing=True), "removed")

        self._beat()
        calls = []
        def rpc(req):
            calls.append(req)
            if req["action"] == "get":
                return current
            return dict(current, annotations={"archived": True})

        self.bridge._sidecar_rpc = rpc
        current = self._conversation(state={"runState": "RUN_STATE_RUNNING"})
        with self.assertRaisesRegex(RuntimeError, "正在运行"):
            self.bridge.archive_chat(chat, missing=False)

        current = conv
        self.assertEqual(self.bridge.archive_chat(chat, missing=False), "archived")
        self.assertEqual(calls[-1], {"action": "update", "conversationId": conv["id"],
                                     "annotations": {"archived": True}})


if __name__ == "__main__":
    unittest.main()
