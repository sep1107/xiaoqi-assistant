"""Authenticated S1 microphone streams and local Codex dispatch."""
import base64
import hmac
import hashlib
import queue
import json
from pathlib import Path
import socket
import socketserver
import ssl
import sys
import threading
import time
import uuid

from antigravity import AntigravityBridge
from approvals import ApprovalChannel
from asr import Recognizer
from codex_session import CodexSession
from tasks import TaskBoard, log_event
from history import ExpiredCursor, History
from updates import Updates
from pair import PRIVATE, PORT, hosts
from network import Remote, route
from version import BRIDGE_VERSION


class Draft:
    """Only the current finalized transcript is eligible for one submission."""
    def __init__(self, recognizer):
        self.recognizer = recognizer
        self.reset()

    def reset(self):
        self.id = self.text = ""
        self.audio = None
        self.size = 0

    def accept(self, kind, value, emit, override=None):
        if kind == "begin":
            self.reset()
            self.id = str(uuid.UUID(value))
            self.audio = self.recognizer.stream()
        elif kind == "pcm" and self.audio is not None:
            data = base64.b64decode(value, validate=True)
            self.size += len(data)
            if self.size > 32000 * 62 or len(data) % 2:
                raise ValueError("Invalid PCM")
            text = self.audio.feed(data).strip()
            if text and text != self.text:
                self.text = text
                emit("partial", self.id, text)
        elif not self.id or value != self.id:
            return
        elif kind == "cancel":
            self.reset()
        elif kind == "end" and self.audio is not None:
            self.text = self.audio.finish().strip()
            self.audio = None
            emit("final", self.id, self.text)
        elif kind == "send" and self.audio is None and self.text:
            if override is not None:
                if not isinstance(override, str) or len(override) > 2000:
                    emit("error", self.id, "修改后的文字过长或格式无效。")
                    return
                candidate = override.strip()
                if not candidate:
                    emit("error", self.id, "文字不能为空，请补充内容或取消。")
                    return
                text = candidate
            else:
                text = self.text
            self.reset()
            return text


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    remote = None
    lan = ()
    retired = False

    def __init__(self, address, handler):
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, handler)

    def server_bind(self):
        if self.address_family == socket.AF_INET6:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        super().server_bind()

    def verify_request(self, request, client_address):
        host = self.server_address[0]
        source = client_address[0]
        kind = route(host)
        if kind == "remote":
            return bool(self.remote and self.remote.mac == host and self.remote.accepts(source))
        return kind in ("usb", "local") and route(source) == kind

    def handle_error(self, request, client_address):
        log_event("peer disconnected")


class HistoryWorker:
    """Keep history I/O off the microphone, heartbeat and approval loop."""
    def __init__(self, board, emit):
        self.board = board
        self.emit = emit
        self.incoming = queue.Queue(maxsize=2)
        self.closed = threading.Event()
        self.thread = None

    def request(self, ident, number, before, known):
        if self.thread is None:
            self.thread = threading.Thread(target=self._serve, daemon=True)
            self.thread.start()
        try:
            self.incoming.put_nowait((ident, number, before, known))
        except queue.Full:
            self.emit("sync_error", ident, "同步忙，稍后重试。", number=number)

    def close(self):
        self.closed.set()
        try:
            self.incoming.put_nowait(None)
        except queue.Full:
            pass

    def _serve(self):
        history = History(self.board)
        try:
            while not self.closed.is_set():
                try:
                    job = self.incoming.get(timeout=25)
                except queue.Empty:
                    history.close()
                    continue
                if job is None:
                    return
                ident, number, before, known = job
                with self.board.lock:
                    task = self.board.tasks.get(number)
                    other = task and task.chat and task.chat.agent == "antigravity"
                try:
                    if other:
                        from ag_history import page
                        data = page(self.board, number, before)
                    else:
                        data = history.page(number, before)
                    tag = hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()[:24]
                    if self.closed.is_set():
                        return
                    if not before and known == tag:
                        self.emit("unchanged", ident, "", number=number)
                    else:
                        self.emit("history", ident, "", tag=tag, **data)
                except ExpiredCursor:
                    if not self.closed.is_set():
                        self.emit("sync_error", ident, "正在重新加载历史…", number=number, expired=True)
                except Exception:
                    if not self.closed.is_set():
                        reason = "请检查反重力连接和原聊天" if other else "请检查 Mac 账号及原聊天"
                        self.emit("sync_error", ident, "暂时无法读取，" + reason, number=number)
        finally:
            history.close()


class Peer(socketserver.BaseRequestHandler):
    def handle(self):
        app = self.server.app
        self.request.settimeout(5)
        with app.context.wrap_socket(self.request, server_side=True) as conn, conn.makefile("rb") as rd:
            msg = json.loads(rd.readline(512))
            if not hmac.compare_digest(app.token, msg.get("token", "")):
                return
            conn.settimeout(18)
            lock = threading.Lock()

            def emit(kind, ident, text, **fields):
                packet = {"type": kind, "id": ident, "text": text[:24000], **fields}
                try:
                    with lock:
                        conn.sendall(json.dumps(packet, ensure_ascii=False).encode() + b"\n")
                    return True
                except OSError:
                    return False

            draft = Draft(app.recognizer)
            kind = route(self.server.server_address[0])
            emit("ready", "", app.label, route=kind, lan=self.server.lan, sync=1, updates=1,
                 archive=1, edit=1, inbox=bool(app.codex._bound_id))
            log_event("connected", kind)
            approvals = ApprovalChannel(emit)
            history = HistoryWorker(app.tasks, emit)
            updates = Updates(emit)
            archive_gate = threading.Semaphore(1)
            try:
                while raw := rd.readline(16384):
                    if self.server.retired:
                        break
                    packet = json.loads(raw)
                    kind, value = packet["type"], packet.get("value", "")
                    if kind in ("approve_once", "deny"):
                        approvals.answer(value, kind == "approve_once")
                        continue
                    if kind == "ping":
                        emit("pong", "", "", busy=app.tasks.busy(), lan=self.server.lan)
                        continue
                    if kind in ("update_check", "update_download"):
                        ident = str(uuid.UUID(value))
                        if draft.id or app.tasks.busy():
                            emit("update_error", ident, "请等录音和任务结束后再更新。")
                        else:
                            updates.request(kind, ident)
                        continue
                    if kind == "status":
                        emit("done", str(uuid.UUID(value)), app.tasks.status())
                        continue
                    number = packet.get("number", 0)
                    if kind in ("history", "center", "detail", "archive", "send"):
                        ident = str(uuid.UUID(value))
                        if type(number) is not int or not 0 <= number <= 999999999:
                            emit("error", ident, "任务编号无效。")
                            continue
                        if kind == "center":
                            emit("center", ident, "", **app.tasks.center())
                            continue
                        if kind == "detail":
                            try:
                                emit("detail", ident, **app.tasks.detail(number))
                            except RuntimeError as err:
                                emit("detail", ident, str(err), number=number)
                            continue
                        if kind == "archive":
                            if not archive_gate.acquire(blocking=False):
                                emit("archive_error", ident, "上一项归档尚未完成，请稍候。", number=number)
                                continue
                            def run_archive(req_id=ident, target_num=number):
                                try:
                                    emit("archived", req_id, app.tasks.archive(target_num), number=target_num)
                                except RuntimeError as err:
                                    emit("archive_error", req_id, str(err), number=target_num)
                                except Exception:
                                    emit("archive_error", req_id, "归档失败，请在 Mac 核对。", number=target_num)
                                finally:
                                    archive_gate.release()
                            threading.Thread(target=run_archive, daemon=True).start()
                            continue
                        if kind == "history":
                            before = packet.get("before", "")
                            if not isinstance(before, str) or len(before) > 160:
                                emit("sync_error", ident, "分页无效。", number=number)
                            else:
                                history.request(ident, number, before, packet.get("known", ""))
                            continue
                    override = packet.get("text") if kind == "send" and "text" in packet else None
                    before_send = draft.text if kind == "send" else ""
                    text = draft.accept(kind, value, emit, override=override)
                    if kind in {"begin", "end", "cancel"}:
                        log_event(kind, "bytes", draft.size, "chars", len(draft.text))
                    if text:
                        if override is not None and text != before_send:
                            log_event("edited", "chars", len(text))
                        if number:
                            app.tasks.submit(value, text, emit, approvals, target=number)
                        else:
                            app.tasks.submit(value, text, emit, approvals)
            finally:
                updates.close()
                approvals.close()
                history.close()


class Bridge:
    def __init__(self, project):
        thread_id = None
        if project == Path.home() / "Documents/Obsidian":
            try:
                binding = PRIVATE / "obsidian-thread-id"
                thread_id = str(uuid.UUID(binding.read_text().strip()))
            except (OSError, ValueError) as err:
                raise RuntimeError("未找到有效的小柒助手置顶聊天绑定，已停止启动。") from err
        self.token = (PRIVATE / "device.token").read_text().strip()
        if len(self.token) != 64:
            raise RuntimeError("请重新进行 USB 配对")
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.context.load_cert_chain(PRIVATE / "server.pem", PRIVATE / "server.key")
        self.recognizer = Recognizer()
        self.label = "小柒助手" if thread_id else project.name
        self.codex = CodexSession(project, thread_id=thread_id)
        self.tasks = TaskBoard(self.codex, AntigravityBridge(project, self.codex.projects),
                               PRIVATE / "task-chats.json" if thread_id else None)


def refresh(bridge, listeners):
    # Wi-Fi and Tailscale may come up after login or change while running.
    wanted = dict.fromkeys(hosts())
    remote = Remote.active(PRIVATE / "remote.json")
    if remote:
        wanted[remote.mac] = remote
    for host in list(listeners):
        if host not in wanted or listeners[host].remote != wanted[host]:
            old = listeners.pop(host)
            old.retired = True
            old.shutdown()
            old.server_close()
    for host, policy in wanted.items():
        if host in listeners:
            continue
        try:
            server = Server((host, PORT), Peer)
        except OSError:
            if route(host) == "usb":
                raise
            log_event("listener unavailable", route(host))
            continue
        server.app = bridge
        server.remote = policy
        listeners[host] = server
        threading.Thread(target=server.serve_forever, daemon=True).start()
        log_event("listening", route(host))
    lan = [ip for ip in listeners if route(ip) == "local"]
    for server in listeners.values():
        server.lan = lan


if __name__ == "__main__":
    project = Path(sys.argv[1]).resolve(strict=True)
    if not project.is_dir():
        raise SystemExit("需要一个本地项目目录")
    bridge = Bridge(project)
    log_event(f"bridge={BRIDGE_VERSION}", f"home={project.name}")
    listeners = {}
    try:
        while True:
            refresh(bridge, listeners)
            time.sleep(10)
    finally:
        for server in listeners.values():
            server.shutdown()
            server.server_close()
        bridge.codex.close()
        bridge.tasks.agents.close()
