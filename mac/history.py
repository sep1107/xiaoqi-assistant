"""Read the paired inbox or a numbered Codex chat without subscribing or taking its writer."""
from collections import OrderedDict
import hashlib
from pathlib import Path
import threading
import time

from codex_session import CodexSession, inbox_fingerprint


_VOICE = ("【小柒助手语音入口，仅本轮】只作文字问答，不调用工具、不执行任务。"
          "需要执行时只输出 转交「项目名」｜简短任务标题（笔记归 Obsidian，录音笔归小柒助手），"
          "目标不明请追问。用户说：\n")
# Keep native pagination cursors off the device. A token survives a TLS reconnect but
# only works after rechecking the same chat and account. No message bodies are cached.
_cursors = OrderedDict()
_cursor_lock = threading.Lock()


def _id(*parts):
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:32]


def _before(thread, cursor):
    if not cursor:
        return ""
    token = _id(thread, cursor)
    with _cursor_lock:
        _cursors[token] = (thread, cursor)
        _cursors.move_to_end(token)
        if len(_cursors) > 512:
            _cursors.popitem(last=False)
    return token


def _messages(thread, turns, inbox):
    messages = []
    for turn in reversed(turns):
        answer = None
        for item in turn["items"]:
            if item["type"] == "userMessage":
                text = "\n".join(c["text"] for c in item["content"] if c.get("type") == "text")
                if inbox:
                    text = text.removeprefix(_VOICE)
                if text.strip():
                    messages.append(dict(id=_id(thread, turn["id"], "user", item["id"]), role="user",
                                         text=text, at=(item.get("startedAtMs") or 0) // 1000
                                         or turn.get("startedAt") or 0))
            elif (item["type"] == "agentMessage" and turn["status"] == "completed"
                  and item.get("phase") in (None, "final_answer") and item.get("text", "").strip()):
                answer = dict(id=_id(thread, turn["id"], "assistant", item["id"]), role="assistant",
                              text=item["text"], at=turn.get("completedAt") or turn.get("startedAt") or 0)
        if answer:
            messages.append(answer)
    # Share a bounded page among long replies while preserving all turn IDs.
    remaining = 50000
    for n, msg in enumerate(sorted(messages, key=lambda m: len(m["text"]))):
        limit = min(8000, remaining // (len(messages) - n))
        if len(msg["text"]) > limit:
            msg["text"] = msg["text"][:max(0, limit - 16)] + "\n…完整内容请在 Mac 查看"
        remaining -= len(msg["text"])
    return messages


class ExpiredCursor(RuntimeError):
    pass


class History:
    """One reader per authenticated connection. The bridge serializes page and close calls."""
    def __init__(self, board):
        self.board = board
        self.reader = None

    def close(self):
        if self.reader is not None:
            self.reader.close()
            self.reader = None

    def _checked_thread(self, reader, number):
        account = reader._rpc("account/read", refreshToken=False)
        if not account.get("account"):
            raise RuntimeError("请先在 Mac 登录 Codex。")
        if number == 0:
            thread = self.board.codex._bound_id
            cwd = self.board.codex.cwd
            grant = Path.home() / "Library/Application Support/S1Voice/inbox-authorization"
            signature = inbox_fingerprint(account, thread, cwd)
            allowed = bool(signature and grant.is_file() and grant.read_text().strip() == signature)
            options = dict(currentAccountOnly=not allowed)
        else:
            with self.board.lock:
                task = self.board.tasks.get(number)
                chat = task.chat if task else None
            if (not chat or chat.agent != "codex" or not chat.thread or not chat.project
                    or (chat.project, chat.path) not in reader._projects().values()):
                raise RuntimeError("原项目不可用，请在 Mac 核对。")
            thread, cwd = chat.thread, chat.folder
            allowed = reader._project_authorized(thread, chat.project, str(chat.path), account)
            options = dict(currentAccountOnly=not allowed, projectId=chat.project)
        rows = reader._rpc("thread/list", includedThreadIds=[thread], cwd=cwd,
                           archived=False, **options)["data"]
        if (len(rows) != 1 or rows[0]["id"] != thread or rows[0]["cwd"] != cwd
                or rows[0].get("originator") != "s1voice" or rows[0].get("ephemeral") is not False
                or number and rows[0].get("projectId") != chat.project):
            raise RuntimeError("找不到原聊天，请在 Mac 核对账号和归档状态。")
        title = rows[0].get("name") or (chat.heading if number else "小柒助手")
        return thread, title[:96]

    def page(self, number, before=""):
        if (not self.board.codex._bound_id or type(number) is not int or number < 0
                or not isinstance(before, str) or len(before) > 32):
            raise RuntimeError("无效的聊天请求。")
        try:
            now = time.monotonic()
            if self.reader is None or now - self.started >= 120:
                self.close()
                self.started = now
                self.reader = CodexSession(self.board.codex.cwd)
                self.reader._on_text = lambda text: None
                self.reader._deadline = now + 15
                self.reader._connect()
            reader = self.reader
            reader._deadline = now + 15
            thread, title = self._checked_thread(reader, number)
            cursor = None
            if before:
                with _cursor_lock:
                    owner, cursor = _cursors.get(before, (None, None))
                if owner != thread:
                    raise ExpiredCursor("分页已过期，请重新打开聊天。")
            page = reader._rpc("thread/turns/list", threadId=thread, limit=10, cursor=cursor,
                               sortDirection="desc", itemsView="summary")
            return dict(number=number, title=title, messages=_messages(thread, page["data"], number == 0),
                        before=_before(thread, page.get("nextCursor")))
        except RuntimeError:
            self.close()
            raise
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            self.close()
            raise RuntimeError("聊天同步暂时不可用，请稍后重试。") from None
