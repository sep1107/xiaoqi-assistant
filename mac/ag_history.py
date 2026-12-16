"""Read the visible messages of a task's original Antigravity conversation."""
from hashlib import sha256
import json
import re

from antigravity import _ID_RE, antigravity_projects


def _message(raw):
    step = json.loads(raw)
    if not isinstance(step, dict) or step.get("tool_calls"):
        return None
    content = step.get("content")
    if not isinstance(content, str) or not content.strip():
        return None
    if step.get("source") == "MODEL" and step.get("type") == "PLANNER_RESPONSE":
        role = "assistant"
    elif step.get("source") in ("USER", "USER_EXPLICIT") and step.get("type") == "USER_INPUT":
        role = "user"
        # Do not expose context appended by the desktop client.
        if content.strip().startswith("<USER_REQUEST>"):
            content, end, _ = content.strip().removeprefix("<USER_REQUEST>").partition("</USER_REQUEST>")
            if not end or not content.strip():
                return None
        elif "<ADDITIONAL_METADATA>" in content:
            return None
    else:
        return None
    at = step.get("timestamp")
    return dict(role=role, text=content.strip(), at=at if type(at) is int and 0 < at < 10**10 else 0)


def _records(stream, end):
    """Walk full JSONL rows backwards without loading a long tool transcript."""
    tail = None  # Discard an unfinished write at the end.
    while end > 0:
        start = max(0, end - 65536)
        stream.seek(start)
        block = stream.read(end - start)
        if len(block) != end - start:
            raise RuntimeError("反重力聊天记录已变化，请刷新。")
        for piece in reversed(block.split(b"\n")):
            end -= len(piece)
            if tail is not None:
                tail = piece + tail if len(piece) + len(tail) <= 1024 * 1024 else None
            if end == start and start:
                break
            if tail:
                yield end, tail
            end -= 1
            tail = b""


def _page(board, number, before):
    bridge = board.agents
    with board.lock:
        task = board.tasks.get(number)
        chat = task.chat if task else None
    if (not bridge or not chat or chat.agent != "antigravity" or not _ID_RE.fullmatch(chat.thread)
            or (chat.project, chat.path) not in antigravity_projects(bridge.projects_dir).values()):
        raise RuntimeError("未找到原反重力聊天，请核对项目和编号。")

    bridge._check_sidecar_alive()
    conv = bridge._sidecar_rpc({"action": "get", "conversationId": chat.thread}, timeout=5)
    bridge._checked_state(conv, chat.thread, chat.project)
    path = bridge._transcript_path(chat.thread)
    if (not path or path.parent != bridge.brain_dir / chat.thread / ".system_generated" / "logs"
            or path.resolve() != path or not path.is_file()):
        raise RuntimeError("暂时无法读取反重力聊天。")
    title = f"{number:03d}·{chat.path.name}"
    messages = []
    cursor = ""
    first = 0
    with path.open("rb") as stream:
        end = stream.seek(0, 2)
        if before:
            if not re.fullmatch(r"[1-9][0-9]{0,17}", before) or int(before) > end:
                raise ValueError
            end = int(before)
            stream.seek(end - 1)
            if stream.read(1) != b"\n":
                raise ValueError
        for offset, raw in _records(stream, end):
            item = _message(raw)
            if item is None:
                continue
            if len(messages) == 20:
                cursor = str(first)
                break
            first = offset
            item["id"] = sha256(f"{chat.thread}:{offset}:{item['role']}".encode()).hexdigest()[:32]
            messages.append(item)
    with board.lock:
        if not board.tasks.get(number) or board.tasks[number].chat != chat:
            raise RuntimeError("反重力任务已变化，请刷新。")
    remaining = 50000
    for i, item in enumerate(sorted(messages, key=lambda x: len(x["text"]))):
        limit = min(8000, remaining // (len(messages) - i))
        if len(item["text"]) > limit:
            item["text"] = item["text"][:limit-1] + "…"
        remaining -= len(item["text"])
    return dict(number=number, messages=messages[::-1], before=cursor, title=title)


def page(board, number: int, before: str = "") -> dict:
    if type(number) is not int or number <= 0 or not isinstance(before, str):
        raise RuntimeError("反重力任务编号或分页参数无效。")
    try:
        return _page(board, number, before)
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
        raise RuntimeError("无法核对原反重力聊天，请检查项目和桥接状态。") from None
