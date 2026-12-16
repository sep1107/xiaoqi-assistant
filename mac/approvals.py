"""Per-connection approval tickets and exact, limited Codex responses."""
from dataclasses import dataclass, field
import threading
import time
import unicodedata
import uuid


COMMAND = "item/commandExecution/requestApproval"
PATCH = "item/fileChange/requestApproval"
PERMISSIONS = "item/permissions/requestApproval"
METHODS = (COMMAND, PATCH, PERMISSIONS)
ONCE = "仅本次操作"
TURN = "本轮任务"
TIMEOUT = 90


class ApprovalDenied(RuntimeError):
    """The task was stopped or finished with one or more declined requests."""


@dataclass
class Ticket:
    number: int
    expires: float
    key: str = field(default_factory=lambda: str(uuid.uuid4()))
    replied: threading.Event = field(default_factory=threading.Event)
    allowed: bool = False


class ApprovalChannel:
    """Only the authenticated connection that submitted a task can authorize it."""
    def __init__(self, emit):
        self.emit = emit
        self.lock = threading.Lock()
        self.pending = {}
        self.closed = False

    def request(self, number, text, scope=ONCE, seconds=TIMEOUT):
        if (seconds < 1 or len(text) > 12000 or not text.strip()
                or any(unicodedata.category(c) in ("Cf", "Cc", "Cs") and c not in "\n\t" for c in text)):
            return None
        ticket = Ticket(number, time.monotonic() + seconds)
        with self.lock:
            if self.closed:
                return None
            self.pending[ticket.key] = ticket
        if not self.emit("approval", ticket.key, text, number=number, scope=scope, seconds=seconds):
            self.close()
        return ticket

    def answer(self, key, allow):
        with self.lock:
            ticket = self.pending.get(key) if isinstance(key, str) else None
            if (not ticket or ticket.replied.is_set() or self.closed
                    or time.monotonic() >= ticket.expires):
                return
            ticket.allowed = allow is True
            ticket.replied.set()

    def waiting(self, number):
        with self.lock:
            return any(t.number == number for t in self.pending.values())

    def finish(self, ticket, *, cancelled=False):
        with self.lock:
            if self.pending.pop(ticket.key, None) is not ticket or self.closed:
                return False
            expired = time.monotonic() >= ticket.expires
            allow = ticket.allowed and not expired and not cancelled
        label = ("请求已撤回" if cancelled else "超时已拒绝" if expired
                 else "已确认" if allow else "已拒绝")
        self.emit("approval_end", ticket.key, label)
        return allow

    def close(self):
        with self.lock:
            self.closed = True
            for ticket in self.pending.values():
                ticket.replied.set()
            self.pending.clear()


def rejection(method, params):
    if method == PERMISSIONS:
        return {"permissions": {}, "scope": "turn"}
    options = params.get("availableDecisions")
    if isinstance(options, list) and "decline" not in options and "cancel" in options:
        return {"decision": "cancel"}
    return {"decision": "decline"}


def _text(s):
    if not isinstance(s, str) or not s.strip():
        raise ValueError("Missing approval details")
    return s


def _profile(profile):
    if not isinstance(profile, dict) or set(profile) - {"network", "fileSystem"}:
        raise ValueError("Unknown permission")
    lines = []
    if profile.get("network") is not None:
        if profile["network"] != {"enabled": True}:
            raise ValueError("Unknown network scope")
        lines.append("允许网络访问（不限域名）")
    fs = profile.get("fileSystem")
    if fs is not None:
        if not isinstance(fs, dict) or set(fs) - {"read", "write", "entries", "globScanMaxDepth"}:
            raise ValueError("Unknown file scope")
        labels = {"read": "读取", "write": "写入", "deny": "禁止"}
        for mode in ("read", "write"):
            paths = fs.get(mode)
            if paths is not None:
                if not isinstance(paths, list):
                    raise ValueError("Unknown paths")
                lines.extend(labels[mode] + "  " + _text(path) for path in paths)
        for entry in fs.get("entries") or []:
            path = entry["path"]
            if path["type"] != "path" or set(entry) != {"access", "path"}:
                raise ValueError("Unknown path type")
            lines.append(labels[entry["access"]] + "  " + _text(path["path"]))
    if not lines:
        raise ValueError("Empty approval")
    return "\n".join(lines)


def describe(method, p, changes):
    """Return display text, lifetime and the sole response permitted on approval."""
    answer, scope = {"decision": "accept"}, ONCE
    if method == COMMAND:
        options = p.get("availableDecisions")
        if options is not None and (not isinstance(options, list) or "accept" not in options):
            raise ValueError("No one-shot decision")
        if p.get("kind", "command") not in ("command", "humanCommand"):
            raise ValueError("Missing terminal input")
        if p.get("networkApprovalContext") is not None:
            network = p["networkApprovalContext"]
            lines = ["网络访问", _text(network["protocol"]) + "  " + _text(network["host"]),
                     "同一目标的在途请求可能一并获准"]
            if p.get("command"):
                lines.append(_text(p["command"]))
        else:
            lines = ["执行命令 · 可能超出沙盒", _text(p.get("command"))]
        if p.get("cwd") or not p.get("networkApprovalContext"):
            lines.extend(["工作目录", _text(p.get("cwd"))])
        if p.get("additionalPermissions") is not None:
            lines.extend(["附加权限", _profile(p["additionalPermissions"])])
    elif method == PATCH:
        if p.get("grantRoot") is not None or not changes:
            raise ValueError("Persistent or unclear file access")
        lines = ["文件变更"]
        for change in changes:
            kind = change["kind"]
            action = {"add": "新增", "delete": "删除", "update": "修改"}[kind["type"]]
            lines.append(action + "  " + _text(change["path"]))
            if kind.get("move_path") is not None:
                lines.append("移至  " + _text(kind["move_path"]))
            lines.append(_text(change["diff"]))
    elif method == PERMISSIONS:
        profile = p["permissions"]
        lines = ["授予权限 · 本轮内可多次使用", _profile(profile), "工作目录", _text(p.get("cwd"))]
        scope = TURN
        answer = {"permissions": {k: v for k, v in profile.items() if v is not None}, "scope": "turn"}
    else:
        raise ValueError("Unsupported approval")
    if p.get("reason"):
        lines.extend(["申请理由（由任务提供）", _text(p["reason"])])
    return "\n\n".join(lines), scope, answer


class TurnReview:
    """Track server callbacks for one active turn while its event stream stays live."""
    def __init__(self, approval, thread_id, turn_id, cwd):
        self.channel, self.number = approval
        self.thread = thread_id
        self.turn = turn_id
        self.cwd = cwd
        self.pending = {}
        self.changes = {}

    def begin(self, msg, deadline):
        p, method, rpc_id = msg.get("params") or {}, msg["method"], msg["id"]
        item_id = p.get("itemId")
        if rpc_id in self.pending:
            self.cancel(rpc_id)
            return False
        if p.get("threadId") != self.thread or p.get("turnId") != self.turn or not item_id:
            return False
        try:
            body, scope, response = describe(method, p, self.changes.get(item_id))
            text = self.cwd + "\n\n" + body
            seconds = min(TIMEOUT, int(deadline - time.monotonic()) - 1)
            ticket = self.channel.request(self.number, text, scope, seconds)
        except (ValueError, KeyError, TypeError, AttributeError):
            return False
        if not ticket:
            return False
        self.pending[rpc_id] = (ticket, response, rejection(method, p), item_id)
        return True

    def observe(self, msg):
        method, p = msg.get("method"), msg.get("params") or {}
        if p.get("threadId") != self.thread:
            return
        if method == "serverRequest/resolved":
            self.cancel(p.get("requestId"))
            return
        if p.get("turnId") != self.turn:
            return
        item = p.get("item") or {}
        if method == "item/started" and item.get("type") == "fileChange":
            self.changes[item["id"]] = item.get("changes")
        elif method == "item/fileChange/patchUpdated":
            key = p.get("itemId")
            if self.changes.get(key) != p.get("changes"):
                self.changes[key] = p.get("changes")
                for ticket, _, _, item_id in self.pending.values():
                    if item_id == key:
                        self.channel.finish(ticket, cancelled=True)
                        ticket.replied.set()
        elif method == "item/completed":
            self.changes.pop(item.get("id"), None)
            for rpc_id, (_, _, _, key) in list(self.pending.items()):
                if key == item.get("id"):
                    self.cancel(rpc_id)

    def poll(self):
        for rpc_id, (ticket, yes, no, _) in list(self.pending.items()):
            if ticket.replied.is_set() or time.monotonic() >= ticket.expires:
                del self.pending[rpc_id]
                allowed = self.channel.finish(ticket)
                yield rpc_id, yes if allowed else no, allowed

    def cancel(self, rpc_id):
        entry = self.pending.pop(rpc_id, None)
        if entry:
            self.channel.finish(entry[0], cancelled=True)

    def close(self):
        for rpc_id in list(self.pending):
            self.cancel(rpc_id)
