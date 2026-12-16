"""Bind a new, empty Codex inbox once. Never submit a turn or replace a binding."""
from contextlib import closing
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import time
import uuid

from codex_session import CodexSession
from pair import PRIVATE


def initialize():
    target = PRIVATE / "obsidian-thread-id"
    if target.is_symlink() or target.exists():
        raise FileExistsError("已有入口绑定，未创建或覆盖。")
    root = Path.home() / "Documents/Obsidian"
    rules = root / "AGENTS.md"
    if root.resolve() != root or not rules.is_file() or not rules.stat().st_size:
        raise RuntimeError("请先在本机 ~/Documents/Obsidian 建立工作目录和非空的 AGENTS.md。")
    PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = PRIVATE.lstat()
    if PRIVATE.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise PermissionError("请核对小柒助手配置目录的归属和权限。")

    with closing(CodexSession(root)) as session:
        session._deadline = time.monotonic() + 45
        session._on_text = lambda text: None
        session._connect()
        if not session._rpc("account/read", refreshToken=False).get("account"):
            raise RuntimeError("请先登录 Codex。")
        result = session._rpc("thread/start", cwd=str(root), ephemeral=False, sandbox="read-only",
                              approvalPolicy="on-request", approvalsReviewer="user")
        thread = result["thread"]
        if (result["cwd"] != str(root) or thread["cwd"] != str(root)
                or thread["ephemeral"] is not False or result["sandbox"]["type"] != "readOnly"
                or result["approvalPolicy"] != "on-request" or result["approvalsReviewer"] != "user"
                or str(rules) not in result.get("instructionSources", [])):
            raise RuntimeError("原目录、规则或只读权限不匹配，未写入绑定。")
        ident = str(uuid.UUID(thread["id"]))
        session._rpc("thread/name/set", threadId=ident, name="小柒助手")
        # A CLI may defer saving an empty conversation. Verify it from a new process.
        session.close()
        session._connect()
        rows = session._rpc("thread/list", includedThreadIds=[ident], currentAccountOnly=True,
                            cwd=str(root), archived=False)["data"]
        if (len(rows) != 1 or rows[0]["id"] != ident or rows[0]["cwd"] != str(root)
                or rows[0].get("originator") != "s1voice" or rows[0].get("ephemeral") is not False):
            raise RuntimeError("当前账号未能重新查询到空聊天，未写入绑定。请核对 Codex 版本和登录状态。")

    # Publish only a complete file and fail if another setup won the race.
    with NamedTemporaryFile(dir=PRIVATE) as pending:
        pending.write((ident + "\n").encode())
        pending.flush()
        os.link(pending.name, target)


if __name__ == "__main__":
    try:
        initialize()
    except (OSError, RuntimeError) as error:
        raise SystemExit(str(error)) from None
    except (AttributeError, KeyError, TypeError, ValueError):
        raise SystemExit("Codex 响应格式异常，未写入绑定。") from None
    print("入口已绑定。请在 Mac 的 Codex 左侧栏手动置顶「小柒助手」。")
