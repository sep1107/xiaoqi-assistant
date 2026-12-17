"""S1 task history and per-workspace scheduling. Only chat locators survive restart."""
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import queue
import re
import threading
import time

from antigravity import Choice, _ID_RE, antigravity_projects
from approvals import ApprovalDenied
from progress import parse_followup, parse_progress
from routing import address, named_projects


def log_event(*parts):
    """Write timestamped operational events without user transcripts or replies."""
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *parts, flush=True)


def _reason_tag(message):
    text = str(message or "")
    for needle, tag in (
        ("没听清", "unrecognized_agent"),
        ("说出任务要求", "empty_instruction"),
        ("只指定一个助手", "multiple_agents"),
        ("不能切换助手", "agent_conflict"),
        ("左栏 Projects 添加", "unregistered_project"),
        ("目标项目不明确", "ambiguous_project"),
        ("未能确认目标项目", "ambiguous_project"),
        ("未识别反重力项目", "unknown_project"),
        ("未找到反重力目标项目", "unknown_project"),
        ("桥接未运行", "sidecar_offline"),
        ("重启「小柒助手桥接」", "sidecar_outdated"),
        ("未获授权", "approval_denied"),
        ("结果未知", "unknown_outcome"),
        ("超时", "timeout"),
        ("还在处理中", "task_busy"),
        ("12 项未结束", "queue_full"),
        ("没有独立的项目聊天", "no_project_chat"),
        ("没找到该任务", "task_not_found"),
        ("编号", "invalid_number"),
        ("已变动", "workspace_changed"),
        ("未空闲", "chat_busy"),
    ):
        if needle in text:
            return tag
    return "failed"


@dataclass(frozen=True)
class Chat:
    agent: str
    project: str
    folder: str
    thread: str

    @property
    def path(self):
        return Path(self.folder)

    @property
    def heading(self):
        engine = "Codex" if self.agent == "codex" else "Antigravity"
        return f"【{engine} · {self.path.name}】"


@dataclass
class Task:
    number: int
    created: float = field(default_factory=time.monotonic)
    phase: str = "等待分配"
    title: str = ""
    detail: str = ""
    finished: float = 0
    approvals: object = None
    chat: Chat | None = None
    agent: str = ""
    project: str = ""


class TaskBoard:
    def __init__(self, codex, agents=None, history=None):
        self.codex = codex
        self.agents = agents
        self.history = history
        self.lock = threading.Lock()
        self.tasks = {}
        self.sequence = 0
        self.latest = None
        if history and history.exists():
            data = json.loads(history.read_text())
            self.sequence = int(data["sequence"])
            for key, fields in data["chats"].items():
                n, chat = int(key), Chat(**fields)
                if (not 0 < n <= self.sequence or not chat.thread or not chat.project
                        or chat.agent not in ("codex", "antigravity") or not chat.path.is_absolute()
                        or chat.path in (Path("/"), Path.home()) or ".." in chat.path.parts
                        or set(chat.path.parts) & {"90.归档Archive", "99.隐私Privacy"}):
                    raise ValueError("续聊定位信息无效，未重置任务编号。")
                self.tasks[n] = Task(n, phase="可续聊", title=chat.heading, finished=time.monotonic(),
                                     detail="已恢复原聊天定位，历史结果请在原聊天查看。", chat=chat)
            self.latest = data["latest"]
        self.inbox = queue.Queue()
        self.pending = []
        self.running = set()
        self.archiving = set()
        threading.Thread(target=self._route, daemon=True).start()

    def _save(self):
        if not self.history:
            return
        data = {"sequence": self.sequence, "latest": self.latest,
                "chats": {n: vars(t.chat) for n, t in self.tasks.items() if t.chat}}
        tmp = self.history.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "w") as out:
            json.dump(data, out, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, self.history)

    def busy(self):
        with self.lock:
            return any(not t.finished for t in self.tasks.values())

    def status(self, target="all"):
        with self.lock:
            if not self.tasks:
                return "本次桥接启动后还没有任务。"
            if target == "latest":
                target = self.latest
            if target != "all":
                task = self.tasks.get(target)
                if not task:
                    return f"本次记录中没有任务 {target}。" if target else "请说出任务编号。"
                return self._line(task, self._missing_record(task)) + "\n" + self._result(task)
            recent = list(reversed(self.tasks.values()))
            active = [t for t in recent if not t.finished]
            completed = [t for t in recent if t.finished][:5]
            header = f"进行中 {len(active)} · 最近结束 {len(completed)}"
            lines = [self._line(t, self._missing_record(t)) for t in active + completed]
            return "\n".join([header, *lines, "说「一号任务结果」或「继续一号任务」"])

    @staticmethod
    def _state(task):
        seconds = max(0, int((task.finished or time.monotonic()) - task.created))
        phase = "等待授权" if task.approvals and task.approvals.waiting(task.number) else task.phase
        return phase, seconds

    def _missing_record(self, task):
        chat = task.chat
        return (task.finished and chat and chat.agent == "antigravity" and
                (not self.agents or not _ID_RE.fullmatch(chat.thread)
                 or not self.agents._transcript_path(chat.thread)))

    def center(self):
        """Show active jobs first, without exposing locators or reply bodies."""
        with self.lock:
            recent = list(reversed(self.tasks.values()))
            active = [t for t in recent if not t.finished]
            rows = []
            for task in (active + [t for t in recent if t.finished])[:100]:
                phase, seconds = self._state(task)
                chat = task.chat
                if self._missing_record(task):
                    phase = "记录不可用"
                project = chat.path.name if chat else task.project
                title = re.sub(r"^【[^】]*】", "", task.title).strip()
                if re.search(r"[/\\\r\n]|[0-9a-f]{8}[-0-9a-f]{27}", title, re.I):
                    title = ""
                rows.append(dict(number=task.number, phase=phase, seconds=seconds,
                                 title=title[:48] or ("项目任务" if project else "入口问答"),
                                 agent=chat.agent if chat else task.agent, project=project,
                                 chat=bool(chat) and phase != "记录不可用", finished=bool(task.finished)))
            return {"tasks": rows, "active": len(active)}

    def detail(self, number):
        with self.lock:
            task = self.tasks.get(number) if type(number) is int else None
            if not task:
                raise RuntimeError("未找到任务，请刷新任务列表。")
            return {"number": number, "text": self._result(task)}

    def archive(self, number):
        if type(number) is not int or number <= 0:
            raise RuntimeError("置顶总入口不能归档。")
        with self.lock:
            if number in self.archiving:
                raise RuntimeError("该任务正在归档，请稍候。")
            task = self.tasks.get(number)
            if not task:
                raise RuntimeError("未找到该任务，请刷新任务列表。")
            if not task.finished:
                raise RuntimeError(f"任务 {number} 还在处理中，请结束后再操作。")
            chat = task.chat
            missing = self._missing_record(task)
            engine = (chat.agent if chat else task.agent) or "codex"
            self.archiving.add(number)
        try:
            if chat is None:
                mode = "removed"
            elif chat.agent == "antigravity":
                if not self.agents:
                    mode = "removed" if missing else None
                    if mode is None:
                        raise RuntimeError("反重力桥接未配置，无法归档原聊天。")
                else:
                    mode = self.agents.archive_chat(chat, missing=missing)
            else:
                mode = self.codex.archive_chat(chat)
            with self.lock:
                cur = self.tasks.get(number)
                if cur and not cur.finished:
                    raise RuntimeError(f"任务 {number} 已开始新对话，请结束后再操作。")
                removed = self.tasks.pop(number, None)
                prev_latest = self.latest
                if self.latest == number:
                    self.latest = max(self.tasks, default=None)
                try:
                    self._save()
                except OSError as err:
                    if removed is not None:
                        self.tasks[number] = removed
                    self.latest = prev_latest
                    raise RuntimeError("无法更新本地任务记录，请检查 Mac 存储。") from err
            log_event(f"archive={number}", f"agent={engine}", f"mode={mode}")
            return f"已归档任务 {number}。" if mode == "archived" else f"已移除任务 {number} 记录。"
        finally:
            with self.lock:
                self.archiving.discard(number)

    def _result(self, task):
        text = task.detail or self._state(task)[0]
        if self._missing_record(task):
            reason = "Mac 上找不到这条反重力聊天的本地记录。请在反重力中核对原聊天，恢复后可按原编号继续。"
            text = reason if task.phase == "可续聊" else reason + "\n\n" + text
        return text

    @staticmethod
    def _line(task, missing=False):
        if missing:
            return f"{task.number}号 · 记录不可用 {task.title}".rstrip()
        phase, seconds = TaskBoard._state(task)
        duration = "" if phase == "可续聊" else f" · {seconds}秒"
        return f"{task.number}号 · {phase}{duration} {task.title}".rstrip()

    def _reserve(self, follow, agent, approvals):
        if follow:
            number, extra = follow
            if number == "latest":
                number = self.latest
            prev = self.tasks.get(number)
            if not prev:
                raise ValueError("没找到该任务，请先查进度，再说原任务编号。")
            if number in self.archiving:
                raise ValueError(f"任务 {number} 正在归档，请稍后再试。")
            if not prev.finished:
                raise ValueError(f"任务 {number} 还在处理中，请结束后再继续。")
            if not prev.chat:
                raise ValueError(f"任务 {number} 没有独立的项目聊天，未创建新任务。")
            extra_agent = address(extra)[0] if extra else None
            if any(a and a != prev.chat.agent for a in (agent, extra_agent)):
                raise ValueError(f"任务 {number} 属于{prev.chat.heading}，不能切换助手续聊。")
            if prev.phase == "结果未知" and not extra:
                raise ValueError("上一轮结果未知，请核对后带上具体要求，避免重复执行。")
            task = Task(number, approvals=approvals, chat=prev.chat, title=prev.title)
        else:
            task = Task(self.sequence + 1, approvals=approvals)
        if sum(not t.finished for t in self.tasks.values()) >= 12:
            raise ValueError("已有 12 项未结束的任务，请稍后再发送。")
        old = self.tasks.pop(task.number, None)
        last, seq = self.latest, self.sequence
        self.tasks[task.number] = task
        self.latest = task.number
        self.sequence = max(self.sequence, task.number)
        try:
            self._save()
        except OSError:
            self.latest, self.sequence = last, seq
            self.tasks.pop(task.number)
            if old:
                self.tasks[old.number] = old
            raise ValueError("无法保存任务编号，未提交。请检查 Mac 存储。")
        return task

    def submit(self, ident, text, emit, approvals=None, *, target=0):
        try:
            if type(target) is not int or target < 0 or not text.strip():
                raise ValueError("请核对所选任务和语音内容。")
            agent, body = address(text)
            query = parse_progress(body)
            if query is not None:
                emit("done", ident, self.status(query))
                return
            if target and body.strip(" ，。！？,.!?") in ("继续", "接着"):
                follow = (target, "")
            else:
                follow = parse_followup(body)
            if target and not follow:
                # A numbered address without “继续” must agree with the selected chat too.
                if re.match(r"(?:任务(?:编号|第)?|第?)\s*[\d零〇一二两三四五六七八九十]", body.strip()):
                    follow = parse_followup("继续" + body)
                follow = follow or (target, body)
            with self.lock:
                if target and (self.latest if follow[0] == "latest" else follow[0]) != target:
                    raise ValueError("语音编号与所选任务不符，请核对后重说。")
                task = self._reserve(follow, agent, approvals)
        except ValueError as err:
            log_event("rejected", f"reason={_reason_tag(err)}")
            emit("error", ident, str(err))
            return
        if follow:
            text = follow[1] or ("请接着本任务尚未完成的部分继续。若已完成，请简述结果并等我补充要求。"
                                 "不要重复已完成的操作，不要将这句话当作对敏感操作的授权。")
        label = "继续 " + task.title if follow else "已受理"
        emit("accepted", ident, f"任务 {task.number} {label}，可继续说话或查进度。")
        def send(kind, msg):
            emit(kind, ident, f"任务 {task.number} · {msg}")
        self._schedule(task, text, send)

    def _remember(self, task, agent, project, path, thread):
        with self.lock:
            task.chat = Chat(agent, project, str(path), thread)
            self._save()

    def _schedule(self, task, text, send):
        if task.chat:
            self._enqueue(task, send, task.chat.path, task.title,
                          lambda show: self._continue(task, text, show))
        elif self.agents and address(text)[0] == "antigravity":
            with self.lock:
                task.agent = "antigravity"
            # Never queue an explicitly named agent behind an unrelated inbox turn.
            def select(update):
                choice = self.agents.choose(text)
                if choice is None:
                    raise RuntimeError("未找到反重力目标项目，未转交其他助手。")
                def work(show):
                    return self.agents.run(choice, text, show, self._approval(task), task_number=task.number,
                        on_conversation=lambda tid: self._remember(
                            task, "antigravity", choice.project_id, choice.path, tid))
                self._enqueue(task, send, choice.path, choice.heading, work, agent="antigravity")
            self._execute(task, send, select)
        else:
            self.inbox.put((task, text, send))

    @staticmethod
    def _approval(task):
        return (task.approvals, task.number) if task.approvals else None

    def _continue(self, task, text, show):
        chat = task.chat
        path = chat.path
        if not path.is_dir() or path.resolve() != path:
            raise RuntimeError("原项目目录已变动，未续聊。")
        if chat.agent == "codex":
            return self.codex._project_turn(path, chat.project, "", task.title + "\n", text,
                                            show, self._approval(task), resume_id=chat.thread)
        projects = antigravity_projects(self.agents.projects_dir)
        if (chat.project, path) not in projects.values() or any(
                projects[n][1] != path for n in named_projects(text, projects)):
            raise RuntimeError("原反重力项目已变动或与指令不符，未续聊。")
        choice = Choice(chat.project, path.name, path, "", task.title)
        return self.agents.run(choice, text, show, self._approval(task), conversation_id=chat.thread)

    def _route(self):
        while True:
            task, text, send = self.inbox.get()
            with self.lock:
                task.phase = "识别项目"
            self._execute(task, send, lambda update: self._begin(task, text, send, update))

    def _begin(self, task, text, send, update):
        return self.codex.run(text, update, task_number=task.number,
                              defer=lambda *job: self._enqueue(task, send, *job),
                              approval=self._approval(task), on_chat=lambda *args: self._remember(task, *args))

    def _enqueue(self, task, send, path, title, action, *, agent="codex"):
        with self.lock:
            task.title, task.phase, task.detail = title, "排队中", ""
            task.agent, task.project = agent, path.name
            self.pending.append((path, task, send, action))
            self._start_ready()

    def _start_ready(self):
        # Called with the lock held. Overlapping workspaces never run together.
        for job in self.pending[:]:
            if len(self.running) >= 3:
                return
            path, task, send, action = job
            if any(path == r or path in r.parents or r in path.parents for r in self.running):
                continue
            self.pending.remove(job)
            self.running.add(path)
            task.phase = "执行中"
            threading.Thread(target=self._work, args=job, daemon=True).start()

    def _work(self, path, task, send, action):
        try:
            self._execute(task, send, action)
        finally:
            with self.lock:
                self.running.remove(path)
                self._start_ready()

    def _execute(self, task, send, action):
        last = 0
        def update(answer):
            nonlocal last
            now = time.monotonic()
            with self.lock:
                task.detail = answer[:24000]
            if now - last >= 0.1:
                last = now
                send("delta", answer)
        try:
            result = action(update)
            if result is None:  # Transferred to an independent project worker.
                return
            phase, kind = "已完成", "done"
        except (ConnectionError, TimeoutError, OSError):
            phase, kind = "结果未知", "error"
            result = "结果未知，消息可能仍在排队或执行。请在 Mac 核对原聊天，未自动重发。"
        except ApprovalDenied as err:
            phase, kind, result = "授权被拒", "error", str(err)
        except RuntimeError as err:
            phase, kind, result = "未完成", "error", str(err)
        except Exception:
            phase, kind, result = "未完成", "error", "任务异常，请在 Mac 核实，未自动重发。"
        with self.lock:
            task.phase, task.detail, task.finished = phase, result[:24000], time.monotonic()
            task.approvals = None
            engine = (task.chat.agent if task.chat else task.agent) or "codex"
            scope = (task.chat.path.name if task.chat else task.project) or "inbox"
            finished = [n for n, t in self.tasks.items() if t.finished]
            for n in finished[:-20]:
                if self.tasks[n].chat:
                    self.tasks[n].detail = "更早的结果请在原聊天查看。"
                else:
                    del self.tasks[n]
        if kind == "done":
            log_event(f"task={task.number}", f"agent={engine}", f"project={scope}", f"phase={phase}")
        else:
            log_event(f"task={task.number}", f"agent={engine}", f"project={scope}",
                      f"phase={phase}", f"reason={_reason_tag(result)}")
        send(kind, result)
