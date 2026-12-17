"""Offline end-to-end routing, persistence and resume policy tests."""
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
from antigravity import AntigravityBridge, Choice
from approvals import ApprovalChannel
from codex_session import CodexSession
from routing import address, direct_project
from tasks import TaskBoard


class ContinueTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.history = self.root / "mapping.json"
        self.cx = Mock()
        self.ag = Mock()
        self.ag.choose.return_value = None
        self.cx._project_turn.return_value = "已续聊"
        def run(text, show, *, defer, approval, on_chat, task_number):
            if text == "你好":
                return "你好"
            def work(update):
                on_chat("codex", "p", self.root, "thread-first")
                return "仅留在内存的结果"
            defer(self.root, "仅留在内存的标题", work)
        self.cx.run.side_effect = run
        self.board = TaskBoard(self.cx, self.ag, self.history)

    def send(self, prompt, channel=None):
        messages = []
        end = threading.Event()
        def emit(kind, key, text):
            messages.append((kind,text))
            if kind in ("done","error"):
                end.set()
        self.board.submit("id", prompt, emit, channel)
        self.assertTrue(end.wait(3))
        return messages[-1]

    def test_exact_thread_survives_restart_without_storing_dialogue(self):
        self.send("测试要求")
        self.assertEqual(self.cx.run.call_args.kwargs["task_number"], 1)
        data = self.history.read_text()
        self.assertNotIn("测试要求", data)
        self.assertNotIn("仅留在内存", data)
        self.assertEqual(self.history.stat().st_mode & 0o777, 0o600)
        self.board = TaskBoard(self.cx, self.ag, self.history)
        self.assertIn("可续聊", self.board.status("latest"))
        self.assertEqual(self.send("继续一号任务，补充两点")[0], "done")
        args, kwargs = self.cx._project_turn.call_args
        self.assertEqual((args[0],args[1],args[4],kwargs["resume_id"]),
                         (self.root,"p","补充两点","thread-first"))
        self.assertEqual(self.cx.run.call_count, 1)
        self.assertEqual(self.board.sequence, 1)
        self.send("新要求")
        self.assertEqual(self.board.sequence, 2)
        self.send("继续一号任务")
        self.assertIn("不要重复", self.cx._project_turn.call_args.args[4])
        self.assertIn("1号", self.board.status("latest"))
        self.assertEqual(self.send("查进度")[0], "done")
        self.assertEqual(self.cx._project_turn.call_count, 2)

    def test_ineligible_targets_never_create_a_chat(self):
        self.send("你好")
        for text in ["继续一号任务","继续任务1.5","继续二号任务","继续上一个任务"]:
            self.assertEqual(self.send(text)[0],"error")
        self.assertEqual(self.cx.run.call_count,1)
        self.cx._project_turn.assert_not_called()
        self.assertEqual(self.board.sequence,1)

    def test_reject_conflicts_and_busy_tasks_without_reconfirming_followup(self):
        self.send("任务甲")
        self.assertEqual(self.send("反重力，继续一号任务")[0], "error")
        self.assertEqual(self.send("继续一号任务，交给谷歌助手重做")[0], "error")
        t = self.board.tasks[1]
        finished, t.finished = t.finished, 0
        self.assertEqual(self.send("继续一号任务")[0], "error")
        t.finished = finished
        channel = ApprovalChannel(Mock())
        self.assertEqual(self.send("继续一号任务，删除报告",channel)[0],"done")
        channel.emit.assert_not_called()
        self.cx._project_turn.assert_called_once()
        self.assertEqual(self.cx._project_turn.call_args.args[6],(channel,1))
        channel.close()
        self.assertEqual(self.send("继续一号任务，解释原因")[0],"done")

    def test_agent_resume_never_uses_codex_or_a_new_conversation(self):
        choice = Choice("ag","Obsidian",self.root,"题目","反重力")
        self.ag.choose.return_value = choice
        def run(chosen, text, show, approval, **kw):
            if "on_conversation" in kw:
                kw["on_conversation"]("chat-original")
            return "已回复"
        self.ag.run.side_effect = run
        self.send("反重力，整理笔记")
        self.assertEqual(self.ag.run.call_args.kwargs["task_number"], 1)
        self.board = TaskBoard(self.cx, self.ag, self.history)
        with patch("tasks.antigravity_projects",return_value={"Obsidian":("ag",self.root)}):
            self.assertEqual(self.send("继续上一个任务，列出三点")[0],"done")
        self.assertEqual(self.ag.run.call_args.kwargs, {"conversation_id":"chat-original"})
        self.assertEqual(self.ag.run.call_args.args[1],"列出三点")
        self.ag.choose.assert_called_once()
        self.cx.run.assert_not_called()
        with patch("tasks.antigravity_projects",return_value={}):
            self.assertEqual(self.send("继续一号任务")[0],"error")
        self.assertEqual(self.ag.run.call_count,2)

    def test_named_agent_does_not_wait_for_busy_codex_inbox(self):
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def busy(*args, **kw):
            started.set()
            release.wait(5)
            return "已完成"
        self.cx.run.side_effect = busy
        self.board.submit("a","你好",Mock())
        self.assertTrue(started.wait(1))
        self.ag.choose.return_value = Choice("ag","Obsidian",self.root,"题目","反重力")
        self.ag.run.return_value = "已完成"
        self.assertEqual(self.send("谷歌助手，检查笔记")[0],"done")
        self.assertEqual(self.cx.run.call_count,1)
        self.ag.run.assert_called_once()

    def test_numbered_titles_use_original_number_only_once(self):
        from routing import short_title, sidebar_title
        for n, label in ((1,"001"),(10,"010"),(999,"999"),(1000,"1000")):
            self.assertEqual(sidebar_title(n,"整理收集箱"), label+"·整理收集箱")
        self.assertEqual(sidebar_title(9,"S1 · 009·检查代码"),"009·检查代码")
        self.assertEqual(short_title("小柒助手项目检查代码","小柒助手"), "检查代码")
        self.assertEqual(short_title("谷歌助手，打开 Obsidian 密码文件","Obsidian"), "语音任务")

    def test_local_rules(self):
        projects = ["小柒助手","Obsidian"]
        self.assertEqual(direct_project("小柒助手项目检查目录",projects),"小柒助手")
        self.assertEqual(direct_project("小柒项目检查目录",projects),"小柒助手")
        self.assertEqual(direct_project("小柒助手，查看黑曜石笔记",projects),"Obsidian")
        self.assertEqual(direct_project("嗯，小柒助手，查看黑曜石笔记",projects),"Obsidian")
        self.assertEqual(direct_project("小奇助手，查看黑曜石笔记",projects),"Obsidian")
        self.assertIsNone(direct_project("小柒助手，今天天气怎样",projects))
        self.assertIsNone(address("介绍一下反重力能做什么")[0])
        self.assertIsNone(address("请帮我介绍一下谷歌助手是什么")[0])
        self.assertIsNone(address("问一下谷歌助手是什么")[0])
        self.assertIsNone(address("问一下反重力能做什么")[0])
        self.assertEqual(address("小七助手，交给反重力查笔记")[0],"antigravity")
        self.assertEqual(address("小柒助手，问谷歌助手我的项目有哪些"),
                         ("antigravity","我的项目有哪些"))
        self.assertEqual(address("嗯谷歌助手整理一下我的收集箱里小红书的内容"),
                         ("antigravity","整理一下我的收集箱里小红书的内容"))
        self.assertEqual(address("呃，请帮我用 Google 助手整理收集箱"),
                         ("antigravity","整理收集箱"))
        self.assertEqual(address("小柒，麻烦你帮我交给反重力助手查笔记"),
                         ("antigravity","查笔记"))
        self.assertEqual(address("用 Codex 看收集箱")[0],"codex")
        self.assertEqual(address("交给谷歌助手，继续二号任务"),("antigravity","继续二号任务"))
        self.assertEqual(address("谷歌助手，继续"),("antigravity","继续"))
        self.assertEqual(address("谷歌助手，查进度"),("antigravity","查进度"))
        for bad in ("范仲立茶看收集箱","让反正你帮我总结笔记","交给反众力继续二号任","好杰克查看收集箱",
                    "反正力听得到我说话吗","嗯，用反正立查看笔记","交给古歌助手整理收集箱","谷歌驻守检查代码",
                    "反重立看看我的项目","问一下反重利我的项目","谷歌主手查一下项目",
                    "谷歌助手，问一下","反重力，看看","谷歌助手，帮我查一下","反重力，嗯"):
            with self.assertRaises(ValueError, msg=bad):
                address(bad)
        bridge = AntigravityBridge(self.root, Mock(side_effect=AssertionError),projects_dir=self.root)
        self.assertIsNone(bridge.choose("讨论反重力有哪些功能"))
        with self.assertRaises(RuntimeError):
            bridge.choose("用反重力打开未知项目")
        bridge.list_codex_projects.assert_not_called()

    def test_resume_validates_thread_identity_permissions_and_idle_state(self):
        session=CodexSession(self.root,project_id="p")
        session._resume_id="thread-first"
        thread=dict(id="thread-first",projectId="p",cwd=str(self.root),ephemeral=False,
                    status={"type":"idle"},originator="s1voice",canAcceptDirectInput=True)
        for override in [{"projectId":"other"},{"id":"other"},{"originator":"unknown"},
                         {"cwd":"/other"},{"ephemeral":True},{"status":{"type":"active"}},
                         {"canAcceptDirectInput":False},{}]:
            with self.subTest(override=override), patch("codex_session.subprocess.Popen"), \
                 patch.object(session,"_projects",return_value={"P":("p",self.root)}), \
                 patch.object(session,"_rpc") as rpc, patch.object(session,"_turn",return_value="收到") as turn:
                rpc.side_effect=[{}, {}, {"data":[thread]}, {"thread":dict(thread,**override),
                    "cwd":str(self.root),"sandbox":{"type":"workspaceWrite"},
                    "approvalPolicy":"on-request","approvalsReviewer":"user"}]
                if override:
                    with self.assertRaises(RuntimeError):
                        session.run("追加",Mock())
                    turn.assert_not_called()
                else:
                    self.assertEqual(session.run("追加",Mock()),"收到")
                self.assertTrue(rpc.call_args_list[2].kwargs["currentAccountOnly"])
                self.assertEqual(rpc.call_args_list[3].args[0],"thread/resume")
                self.assertNotIn("projectId",rpc.call_args_list[3].kwargs)
                session.close()
