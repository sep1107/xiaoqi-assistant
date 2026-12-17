"""Antigravity Desktop left-sidebar dispatch and S1 approval bridge. Codex stays default."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import threading
import time
import urllib.parse
import uuid

from approvals import ApprovalDenied, ONCE, TIMEOUT
from routing import ALIASES as _ALIASES, address, short_title, sidebar_title

_TIMEOUT = 300
_APPROVAL_PAUSE = 600  # Extra seconds granted while S1 approval cards are pending.
_DENIED = "有操作未获授权，已拒绝。"
_ID_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")
_CONFIG_PROJECTS = Path.home() / ".gemini/config/projects"
_SIDECAR_DATA = Path.home() / ".gemini/antigravity/sidecar_data/s1voice/data"
_BRAIN_DIR = Path.home() / ".gemini/antigravity/brain"


@dataclass(frozen=True)
class Choice:
    project_id: str
    label: str
    path: Path
    title: str
    heading: str


def _folder_from_uri(uri: str) -> Path | None:
    if not isinstance(uri, str) or not uri.startswith("file://"):
        return None
    parsed = urllib.parse.urlparse(uri)
    if parsed.scheme != "file" or parsed.netloc not in ("", "localhost"):
        return None
    raw = urllib.parse.unquote(parsed.path)
    return Path(raw) if raw else None


def antigravity_projects(projects_dir: Path = _CONFIG_PROJECTS) -> dict[str, tuple[str, Path]]:
    """Read interactive left-sidebar projects registered in Antigravity Desktop."""
    projects: dict[str, tuple[str, Path] | None] = {}
    if not projects_dir.is_dir():
        return {}
    for item in sorted(projects_dir.glob("*.json")):
        try:
            data = json.loads(item.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("sidecar"):
            continue
        project_id = str(data.get("id") or "").strip()
        name = str(data.get("name") or "").strip()
        group = data.get("projectResources")
        resources = group.get("resources") if isinstance(group, dict) else None
        if (not project_id or not name or not isinstance(resources, list) or not resources
                or re.search(r"[\r\n「」｜|]", name)):
            continue
        if not all(isinstance(r, dict) for r in resources):
            continue
        try:
            roots = [_folder_from_uri(r.get("folderUri", "")) for r in resources]
        except ValueError:
            continue
        if any(p is None or "\0" in str(p) for p in roots):
            continue
        paths = [p for p in roots if p is not None]
        if any(not p.is_absolute() or p in (Path("/"), Path.home())
               or "90.归档Archive" in p.parts or "99.隐私Privacy" in p.parts for p in paths):
            continue
        primary = paths[0]
        if (not primary.is_dir() or primary.resolve() != primary
                or any(p.exists() or p.is_symlink() for p in paths[1:])):
            continue
        if name not in projects:
            projects[name] = (project_id, primary)
        elif projects[name] and projects[name][1] != primary:
            projects[name] = None
    return {name: target for name, target in projects.items() if target}


def _normalize_codex_projects(projects: dict) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for name, target in (projects or {}).items():
        path = target[1] if isinstance(target, tuple) and len(target) >= 2 else target
        if isinstance(path, (str, Path)):
            out[name] = Path(path)
    return out


def match_antigravity(
    text: str,
    ag_projects: dict[str, tuple[str, Path]],
    codex_projects: dict | None,
    home: Path,
) -> Choice | None:
    """Return an Antigravity Choice when named; None keeps the Codex inbox."""
    try:
        agent, body = address(text)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    if agent != "antigravity":
        return None
    spoken = re.sub(r"[\s.]+", "", body).casefold()

    known: dict[str, Path] = {}
    for name, (_pid, path) in (ag_projects or {}).items():
        known[name] = path.resolve()
    for name, path in _normalize_codex_projects(codex_projects or {}).items():
        resolved = path.resolve()
        if name in known and known[name] != resolved:
            continue
        known.setdefault(name, resolved)

    found: list[tuple[str, Path]] = []
    for name, path in known.items():
        words = (name.casefold(), *(alias.casefold() for alias in _ALIASES.get(name, ())))
        if any(re.sub(r"[\s.]+", "", word) in spoken for word in words):
            found.append((name, path))
    for name in set(_ALIASES) - set(known):
        if any(re.sub(r"[\s.]+", "", word).casefold() in spoken for word in (name, *_ALIASES[name])):
            if found:
                raise RuntimeError("目标项目不明确，请只说一个项目。")
            raise RuntimeError(f"请先在 Antigravity 左栏 Projects 添加「{name}」，再重新发送。")
    if len(found) > 1:
        raise RuntimeError("目标项目不明确，未创建任务。请说一个项目名和完整要求。")

    if found:
        spoken_name, target_path = found[0]
    else:
        # Generic “项目” without a registered name uses the launch folder, whose rules route projects.
        target_path = Path(home).resolve()
        spoken_name = target_path.name

    if any(part in target_path.parts for part in ("90.归档Archive", "99.隐私Privacy")):
        raise RuntimeError("目标项目不明确，未创建任务。请说一个项目名和完整要求。")

    by_path = {path.resolve(): (pid, name) for name, (pid, path) in (ag_projects or {}).items()}
    matched = by_path.get(target_path)
    if not matched:
        raise RuntimeError(f"请先在 Antigravity 左栏 Projects 添加「{spoken_name}」，再重新发送。")

    project_id, ag_name = matched
    short = short_title(text, ag_name)
    return Choice(
        project_id=project_id,
        label=ag_name,
        path=target_path,
        title=short,
        heading=f"【Antigravity · {ag_name}】{short}",
    )


def _unwrap_arg(value) -> str:
    if isinstance(value, str):
        text = value.strip()
        if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
            try:
                parsed = json.loads(text)
                if isinstance(parsed, str):
                    return parsed.strip()
            except ValueError:
                pass
        return text
    return ""


def _atomic_write(path: Path, payload: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


class AntigravityBridge:
    """Create independent left-sidebar chats in Antigravity Desktop and bridge S1 approvals."""

    def __init__(
        self,
        home: Path,
        list_codex_projects,
        *,
        projects_dir: Path = _CONFIG_PROJECTS,
        data_dir: Path = _SIDECAR_DATA,
        brain_dir: Path = _BRAIN_DIR,
    ):
        self.home = Path(home)
        self.list_codex_projects = list_codex_projects
        self.projects_dir = Path(projects_dir)
        self.data_dir = Path(data_dir)
        self.brain_dir = Path(brain_dir)

    def close(self) -> None:
        pass

    def choose(self, text: str) -> Choice | None:
        if address(text)[0] != "antigravity":
            return None
        ag_projects = antigravity_projects(self.projects_dir)
        return match_antigravity(text, ag_projects, {}, self.home)

    def _check_sidecar_alive(self) -> None:
        beat = self.data_dir / "heartbeat.json"
        try:
            info = json.loads(beat.read_text(encoding="utf-8"))
            ts = float(info.get("ts") or 0)
        except (OSError, ValueError, TypeError):
            ts = 0.0
        if not -1.0 <= time.time() - ts <= 10.0:
            raise RuntimeError("Antigravity 桥接未运行，请在 Antigravity 的 Automations 面板启用「小柒助手桥接」。")

        if info.get("protocol") != 2:
            raise RuntimeError("请在 Antigravity 的 Automations 面板重启「小柒助手桥接」。")

    def _sidecar_rpc(self, payload: dict, timeout: float = 15.0) -> dict:
        req_id = str(uuid.uuid4())
        req_file = self.data_dir / "requests" / f"{req_id}.json"
        res_file = self.data_dir / "responses" / f"{req_id}.json"
        _atomic_write(req_file, payload)
        deadline = time.monotonic() + timeout
        try:
            while time.monotonic() < deadline:
                if res_file.is_file():
                    raw = res_file.read_text(encoding="utf-8")
                    res_file.unlink(missing_ok=True)
                    data = json.loads(raw)
                    if not data.get("ok"):
                        raise RuntimeError(str(data.get("error") or "Antigravity 调用失败"))
                    result = data.get("result")
                    return result if isinstance(result, dict) else {}
                time.sleep(0.06)
            raise TimeoutError("Antigravity 桥接响应超时")
        finally:
            req_file.unlink(missing_ok=True)
            res_file.unlink(missing_ok=True)

    def _transcript_path(self, conv_id: str) -> Path | None:
        logs = self.brain_dir / conv_id / ".system_generated" / "logs"
        full = logs / "transcript_full.jsonl"
        if full.is_file():
            return full
        compact = logs / "transcript.jsonl"
        return compact if compact.is_file() else None

    @staticmethod
    def _scan_transcript(path: Path | None, offset: int) -> tuple[int, str | None, str | None, bool]:
        """Read only complete JSONL records appended since the current submission."""
        if path is None:
            return offset, None, None, False
        if path.stat().st_size < offset:
            raise RuntimeError("反重力聊天记录已变化，无法核对本轮回复。")
        hint = reply = None
        complete = False
        with path.open("rb") as stream:
            stream.seek(offset)
            for raw in stream:
                if not raw.endswith(b"\n"):
                    break
                offset += len(raw)
                if not raw.strip():
                    continue
                try:
                    step = json.loads(raw)
                except ValueError as err:
                    raise RuntimeError("无法核对反重力本轮回复。") from err
                if step.get("source") != "MODEL" or step.get("type") != "PLANNER_RESPONSE":
                    continue
                reply = str(step.get("content") or "").strip()
                calls = step.get("tool_calls")
                complete = bool(reply and not calls)
                hint = None
                if not reply and isinstance(calls, list) and calls:
                    hint = "正在调用工具"
                    for call in calls:
                        if not isinstance(call, dict):
                            continue
                        name = call.get("name")
                        args = call.get("args") if isinstance(call.get("args"), dict) else {}
                        if name == "update_focus" and args.get("focus"):
                            hint = "正在执行：" + _unwrap_arg(args["focus"])
                            break
                        if name == "run_command" and args.get("toolSummary"):
                            hint = "正在执行命令：" + _unwrap_arg(args["toolSummary"])
                        elif name:
                            hint = f"正在调用：{name}"
        return offset, hint, reply, complete

    def _poll_approvals(
        self,
        conv_id: str,
        approval,
        deadline: float,
        pending: dict[str, tuple[object, Path]],
        turn: str,
    ) -> bool:
        """Process hook approval requests for conv_id. Returns True if any request was denied."""
        denied_now = False
        approvals_dir = self.data_dir / "approvals"
        if approvals_dir.is_dir():
            for req_file in sorted(approvals_dir.glob("*.req.json")):
                req_id = req_file.name[:-len(".req.json")]
                if req_id in pending or not _ID_RE.fullmatch(req_id):
                    continue
                try:
                    data = json.loads(req_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if data.get("conversationId") != conv_id:
                    continue
                req_file.unlink(missing_ok=True)
                res_file = approvals_dir / f"{req_id}.res.json"
                if data.get("turn") != turn:
                    _atomic_write(res_file, {"allowed": False})
                    continue
                if not approval or data.get("id") != req_id:
                    _atomic_write(res_file, {"allowed": False})
                    denied_now = True
                    continue
                channel, number = approval
                seconds = min(TIMEOUT, int(data.get("seconds") or 0),
                              int(float(data.get("expires") or 0) - time.time()),
                              int(deadline - time.monotonic()) - 1)
                text = str(data.get("text") or "").strip()
                ticket = channel.request(number, text, ONCE, seconds) if seconds >= 1 and text else None
                if not ticket:
                    _atomic_write(res_file, {"allowed": False})
                    denied_now = True
                    continue
                pending[req_id] = (ticket, res_file)

        for req_id, (ticket, res_file) in list(pending.items()):
            if ticket.replied.is_set() or time.monotonic() >= ticket.expires:
                del pending[req_id]
                allowed = approval[0].finish(ticket) if approval else False
                _atomic_write(res_file, {"allowed": bool(allowed), "turn": turn})
                if not allowed:
                    denied_now = True
        return denied_now

    @staticmethod
    def _checked_state(conv, conv_id, project):
        metadata = conv.get("metadata") or {}
        tags = metadata.get("tags")
        if (conv.get("id") != conv_id or metadata.get("projectId") != project
                or not isinstance(tags, list) or "s1voice" not in tags or metadata.get("parentConversationId")
                or (conv.get("annotations") or {}).get("archived")):
            raise RuntimeError("反重力聊天或项目不匹配，请核对原聊天。")
        return (conv.get("state") or {}).get("runState")

    def archive_chat(self, chat, *, missing: bool = False) -> str:
        """Archive an S1-created Antigravity conversation, or drop already-missing records."""
        conv_id = getattr(chat, "thread", "")
        project = getattr(chat, "project", "")
        if not isinstance(conv_id, str) or not _ID_RE.fullmatch(conv_id):
            return "removed"
        try:
            self._check_sidecar_alive()
        except RuntimeError:
            if missing or not self._transcript_path(conv_id):
                return "removed"
            raise
        try:
            conv = self._sidecar_rpc({"action": "get", "conversationId": conv_id})
        except RuntimeError as err:
            if "HTTP 404" in str(err) or missing or not self._transcript_path(conv_id):
                return "removed"
            raise
        metadata = conv.get("metadata") or {}
        tags = metadata.get("tags")
        if (conv.get("id") != conv_id or metadata.get("projectId") != project
                or not isinstance(tags, list) or "s1voice" not in tags
                or metadata.get("parentConversationId")):
            if missing or not self._transcript_path(conv_id):
                return "removed"
            raise RuntimeError("反重力聊天或项目不匹配，未归档。")
        if (conv.get("state") or {}).get("runState") == "RUN_STATE_RUNNING":
            raise RuntimeError("反重力原聊天正在运行，请稍后再归档。")
        if not (conv.get("annotations") or {}).get("archived"):
            self._sidecar_rpc({
                "action": "update",
                "conversationId": conv_id,
                "annotations": {"archived": True},
            })
        return "removed" if missing else "archived"

    def run(self, choice: Choice, text: str, on_text, approval, *, conversation_id=None,
            on_conversation=None, task_number=None) -> str:
        try:
            return self._run(choice, text, on_text, approval, conversation_id, on_conversation, task_number)
        except ApprovalDenied:
            raise
        except RuntimeError as err:
            msg = str(err)
            if not msg.startswith(choice.heading):
                msg = f"{choice.heading}\n{msg}"
            raise RuntimeError(msg) from err

    def _run(self, choice, text, on_text, approval, conversation_id, on_conversation, task_number):
        if not text.strip():
            raise ValueError("不能发送空消息。")
        self._check_sidecar_alive()
        deadline = time.monotonic() + _TIMEOUT
        project = choice.project_id
        if conversation_id is None:
            on_text(choice.heading + "\n正在新建 Antigravity 聊天…")
            conv = self._sidecar_rpc({"action": "create", "projectId": project,
                                      "title": sidebar_title(task_number, choice.title), "model": "pro"})
            conv_id = str(conv.get("id") or "")
        else:
            on_text(choice.heading + "\n正在接回 Antigravity 原聊天…")
            conv_id = conversation_id
        if not isinstance(conv_id, str) or not _ID_RE.fullmatch(conv_id):
            raise RuntimeError("反重力聊天编号无效，未发送。")
        get = {"action": "get", "conversationId": conv_id}
        if conversation_id is not None:
            conv = self._sidecar_rpc(get)
        if self._checked_state(conv, conv_id, project) != "RUN_STATE_IDLE":
            raise RuntimeError("反重力聊天未空闲，未发送。")

        # A resumed chat must have a stable tail before we can distinguish old replies.
        path = self._transcript_path(conv_id)
        if conversation_id is not None and not path:
            raise RuntimeError("无法核对原聊天的回复位置，未发送。")
        offset = path.stat().st_size if path else 0
        if offset:
            with path.open("rb") as stream:
                stream.seek(-1, os.SEEK_END)
                if stream.read(1) != b"\n":
                    raise RuntimeError("反重力仍在写入原聊天，请稍后再试。")
        turn = str(uuid.uuid4())
        active_file = self.data_dir / "active" / f"{conv_id}.json"
        guard = {"conversationId": conv_id, "projectId": project, "cwd": str(choice.path),
                 "expires": time.time() + deadline - time.monotonic(), "turn": turn}
        _atomic_write(active_file, guard)
        pending = {}
        denied = running = idle = False
        idle_since = None
        final = ""
        poll_at = 0.0
        last = time.monotonic()
        paused = 0.0
        try:
            receipt = self._sidecar_rpc({"action": "send", "conversationId": conv_id,
                                         "projectId": project, "turn": turn,
                                         "sendBy": time.time() + 14, "text": text})
            if receipt.get("id") != conv_id or receipt.get("turn") != turn:
                raise RuntimeError("反重力提交回执不匹配，未自动重发。")
            if on_conversation:
                on_conversation(conv_id)
            while True:
                now = time.monotonic()
                # Time spent waiting for S1 approval does not count toward the turn budget.
                if pending and paused < _APPROVAL_PAUSE:
                    step = min(now - last, _APPROVAL_PAUSE - paused)
                    paused += step
                    deadline += step
                    if int(paused) // 5 != int(paused - step) // 5:
                        guard = dict(guard, expires=time.time() + deadline - now)
                        _atomic_write(active_file, guard)
                last = now
                if now >= deadline:
                    raise TimeoutError("Antigravity 响应超时，执行结果未知，未自动重发。")
                if self._poll_approvals(conv_id, approval, deadline, pending, turn):
                    denied = True
                    on_text(choice.heading + "\n" + _DENIED)
                path = path or self._transcript_path(conv_id)
                offset, hint, reply, complete = self._scan_transcript(path, offset)
                if reply or hint:
                    final = reply if complete else ""
                    on_text(choice.heading + "\n" + (reply or hint))

                if now >= poll_at and not pending:
                    state = self._checked_state(self._sidecar_rpc(get), conv_id, project)
                    poll_at = now + 0.6
                    if state == "RUN_STATE_RUNNING":
                        running = True
                        idle_since = None
                    elif state == "RUN_STATE_IDLE":
                        if final:
                            idle = True
                            break
                        # Allow delayed transcript flushes after a state transition.
                        if running or denied:
                            idle_since = idle_since or now
                            if now - idle_since > 3:
                                idle = True
                                break
                    else:
                        raise RuntimeError("反重力已取消或状态异常，请核实原聊天，未自动重发。")
                time.sleep(0.12)
        finally:
            # Unknown outcome: an in-flight turn must not become an unguarded desktop chat.
            if json.loads(active_file.read_text(encoding="utf-8")).get("turn") == turn:
                if idle:
                    active_file.unlink(missing_ok=True)
                else:
                    _atomic_write(active_file, dict(guard, expires=0))
            for ticket, res_file in pending.values():
                if approval:
                    approval[0].finish(ticket, cancelled=True)
                _atomic_write(res_file, {"allowed": False, "turn": turn})
        if denied:
            raise ApprovalDenied(f"{choice.heading}\n{_DENIED}\n{final}".strip())
        if not final:
            raise RuntimeError(f"{choice.heading}\nAntigravity 没有返回完整文字，未自动重发。")
        return f"{choice.heading}\n{final}"
