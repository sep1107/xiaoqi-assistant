"""Approval decisions stay on the originating TLS connection, task and turn."""
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
from approvals import (ApprovalChannel, TurnReview, COMMAND, PATCH, PERMISSIONS,
                       TURN, ONCE, describe, rejection)
from codex_session import CodexSession
from tasks import Task, TaskBoard


def request(method=COMMAND, rpc_id=11, **params):
    fields = dict(threadId="a", turnId="t", itemId="item", cwd="/work")
    if method == COMMAND:
        fields["command"] = "printf S1"
    return dict(id=rpc_id, method=method, params={**fields, **params})


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        def emit(kind, key, text, **fields):
            self.events.append(dict(type=kind, id=key, text=text, **fields))
            return True
        self.channel = ApprovalChannel(emit)
        self.review = TurnReview((self.channel, 3), "a", "t", "/work")
        self.addCleanup(self.channel.close)

    def start(self, msg):
        self.assertTrue(self.review.begin(msg, time.monotonic() + 180))
        return self.events[-1]

    def test_confirmed_speech_submits_once_and_keeps_real_approval_channel(self):
        import threading
        from unittest.mock import Mock
        codex = Mock()
        codex.run.return_value = "处理完成"
        board = TaskBoard(codex)
        finished = threading.Event()
        def emit(kind, key, text):
            if kind == "done":
                finished.set()
        board.submit("one", "删除这个测试文件", emit, self.channel)
        self.assertTrue(finished.wait(1))
        codex.run.assert_called_once()
        self.assertEqual(codex.run.call_args.kwargs["approval"], (self.channel, 1))
        self.assertEqual(self.events, [])

    def test_confirmed_speech_does_not_grant_permissions(self):
        ticket = self.start(request())
        self.assertEqual(list(self.review.poll()), [])
        self.channel.answer(ticket["id"], False)
        self.assertEqual(list(self.review.poll()), [(11, {"decision": "decline"}, False)])

    def test_dispatched_worker_preserves_denial_after_releasing_writer(self):
        from approvals import ApprovalDenied
        with patch("codex_session.CodexSession") as create:
            worker = create.return_value
            worker._denied = worker._submitted = True
            worker.run.return_value = "授权已拒绝，本轮已停止。"
            with self.assertRaisesRegex(ApprovalDenied, "授权已拒绝"):
                CodexSession._project_turn(Path.cwd(), "project", "验证", "【测试】",
                                           "验证请求", lambda t: None, (self.channel, 3))
            self.assertEqual(worker.run.call_args.kwargs["approval"], (self.channel, 3))
            worker.close.assert_called_once()
            worker._open_chat.assert_not_called()

    def test_isolation_and_no_replay(self):
        a = self.start(request())
        b = self.start(request(rpc_id=12))
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual((a["scope"], a["number"], a["seconds"]), (ONCE, 3, 90))
        self.assertIn("printf S1", a["text"])
        ApprovalChannel(None).answer(a["id"], True)
        self.channel.answer("item", True)
        self.assertEqual(list(self.review.poll()), [])
        self.channel.answer(b["id"], False)
        self.channel.answer(b["id"], True)
        self.assertEqual(list(self.review.poll()), [(12, {"decision": "decline"}, False)])
        self.channel.answer(a["id"], True)
        self.assertEqual(list(self.review.poll()), [(11, {"decision": "accept"}, True)])
        self.channel.answer(a["id"], True)
        self.assertFalse(self.channel.waiting(3))

    def test_duplicate_request_id_withdraws_original_approval(self):
        card = self.start(request())
        self.channel.answer(card["id"], True)
        self.assertFalse(self.review.begin(request(command="other"), time.monotonic() + 90))
        self.assertEqual(list(self.review.poll()), [])
        self.assertFalse(self.channel.waiting(3))

    def test_cancel_only_server_reports_interrupted_turn_as_declined(self):
        self.assertEqual(rejection(COMMAND, {"availableDecisions": ["accept", "cancel"]}),
                         {"decision": "cancel"})
        c = CodexSession(Path(__file__).resolve().parents[1])
        c._thread, c._denied = "a", True
        event = {"method": "turn/completed", "params": {"threadId": "a", "turnId": "t",
                 "turn": {"id": "t", "status": "interrupted"}}}
        with patch.object(c, "_read", return_value=event):
            self.assertIn("授权已拒绝", c._reply("t"))

    def test_timeout_and_disconnect_fail_closed(self):
        for disconnect in (False, True):
            a = self.start(request())
            ticket = self.channel.pending[a["id"]]
            self.channel.answer(a["id"], True)
            if disconnect:
                self.channel.close()
            else:
                ticket.expires = time.monotonic() - 1
            self.assertEqual(list(self.review.poll()), [(11, {"decision": "decline"}, False)])

    def test_withdrawn_request_is_never_sent(self):
        a = self.start(request())
        self.review.observe(dict(method="serverRequest/resolved", params={"threadId":"a","requestId":11}))
        self.channel.answer(a["id"], True)
        self.assertEqual(list(self.review.poll()), [])
        self.assertEqual(self.events[-1]["type"], "approval_end")

    def test_full_scope_only(self):
        for msg in [request(kind="writeStdin"), request(threadId="other"), request(turnId="other"),
                    request(command=""), request(command="x"*13000), request(command="a\u202eb"),
                    request(availableDecisions=["acceptForSession","decline"]), request(PATCH),
                    request(PERMISSIONS, permissions={"root": True}),
                    request(PERMISSIONS, permissions={"fileSystem":{"entries":[
                        {"access":"read","path":{"type":"special","value":"root"}}]}})]:
            self.assertFalse(self.review.begin(msg, time.monotonic() + 90))
        self.assertEqual(self.events, [])

    def test_permissions_turn_only_and_decline(self):
        permissions={"network":{"enabled":True}, "fileSystem":{"write":["/work/tmp"]}}
        card = self.start(request(PERMISSIONS, permissions=permissions))
        self.assertEqual(card["scope"], TURN)
        self.assertIn("不限域名",card["text"])
        self.assertIn("/work/tmp",card["text"])
        self.channel.answer(card["id"], True)
        self.assertEqual(list(self.review.poll()), [(11,{"permissions":permissions,"scope":"turn"},True)])
        self.assertEqual(rejection(PERMISSIONS,{}), {"permissions":{},"scope":"turn"})

    def test_managed_network_is_explicit(self):
        p = dict(networkApprovalContext={"host":"example.org:443","protocol":"https"},
                 availableDecisions=["accept","acceptForSession","decline"])
        body, scope, decision = describe(COMMAND,p,None)
        self.assertIn("example.org:443",body)
        self.assertEqual((scope,decision),(ONCE,{"decision":"accept"}))

    def test_patch_changed_after_prompt_revokes_it(self):
        change = {"path":"/work/a","kind":{"type":"update","move_path":"/work/b"},"diff":"-x\n+y"}
        start = request(PATCH)["params"]
        self.review.observe(dict(method="item/started",params={**start,
            "item":{"type":"fileChange","id":"item","changes":[change]}}))
        self.assertFalse(self.review.begin(request(PATCH,grantRoot="/work"),time.monotonic()+80))
        card = self.start(request(PATCH))
        for value in ("/work/a","/work/b","-x\n+y"):
            self.assertIn(value, card["text"])
        self.channel.answer(card["id"],True)
        self.review.observe(dict(method="item/fileChange/patchUpdated",
                                 params={**start, "changes":[dict(change,diff="+z")]}))
        self.assertEqual(list(self.review.poll()),[(11,{"decision":"decline"},False)])

    def test_progress_waiting(self):
        card=self.start(request())
        self.assertIn("等待授权",TaskBoard._line(Task(3,approvals=self.channel)))
        self.review.close()
        self.assertNotIn("等待授权",TaskBoard._line(Task(3,approvals=self.channel)))

    def test_stdio_server_waits_and_routes_decision(self):
        # A local fixture emulates the server and never executes the displayed command.
        for allow in (True,False):
            script = """import json,sys
def send(**msg): print(json.dumps(msg),flush=True)
for line in sys.stdin:
    msg=json.loads(line)
    if 'method' in msg:
        send(id=msg['id'],result={'turn':{'id':'t'}})
        send(**%r)
    else:
        assert msg['id']==11
        params={'threadId':'a','turnId':'t'}
        send(method='item/completed',params=dict(params,item={'type':'agentMessage','text':msg['result']['decision']}))
        send(method='turn/completed',params=dict(params,turn={'id':'t','status':'completed'}))
""" % request()
            c=CodexSession(Path(__file__).resolve().parents[1])
            c._process=subprocess.Popen([sys.executable,"-B","-u","-c",script],
                                        stdin=subprocess.PIPE,stdout=subprocess.PIPE)
            c._thread="a"
            c._buf=bytearray()
            def emit(kind,key,body,**fields):
                if kind=="approval": channel.answer(key,allow)
                return True
            channel=ApprovalChannel(emit)
            try:
                with patch("codex_session._TIMEOUT",3):
                    result=c.run("验证",lambda t:None,approval=(channel,3))
                self.assertTrue(result.endswith("accept" if allow else "decline"))
            finally:
                c.close()
                channel.close()
