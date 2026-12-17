"""Local spoken selectors. Only a direct address changes the target agent."""
import re

ALIASES = {
    "小柒助手": ("小七助手", "小奇助手", "小齐助手", "小旗助手", "小琪助手",
               "小柒项目", "小七项目", "小柒工程", "小七工程", "s1voice"),
    "Obsidian": ("黑曜石笔记", "黑曜石"),
}
_FILLER = r"(?:[嗯呃啊哦噢诶唉哎喂嘿嗨]+[，,。！!\s]*|(?:那个|那什么)[，,。！!\s]*)*"
_WAKE = rf"^{_FILLER}(?:你好[，,。！!\s]*)?(?:小[柒七奇齐旗琪](?:助手)?[，,。！!\s]*)?{_FILLER}"
_AGENT = r"(?:反\s*重\s*力(?:\s*助手)?|anti\s*gravity|(?:谷歌|google)\s*助手|codex)"
_POLITE = r"(?:(?:请你?|麻烦你?|你|帮我|给我|替我|先|现在)[，,。！!\s]*){0,3}"
_VERB = (rf"(?:(?:去)?(?:用|使用|让|交给|转交(?:给)?|找|叫|请|派给|切到|切换到|"
         rf"换(?:成|用)?|改用|问(?:一下|问)?)[，,。！!\s]*{_FILLER})?")
_CALL = _WAKE + _POLITE + _VERB
_ADDRESS = re.compile(_CALL + rf"(?P<name>{_AGENT})(?P<rest>.*)$", re.I | re.S)
# Ambiguous Zipformer transcriptions must not select a provider.
_UNCLEAR = re.compile(
    _CALL + r"(?:范仲[立礼利力]|反仲[立礼利力]|反众[力立利]|反动[力立]|反正[力立利](?:驻守|住手|助手)?|反正你帮我|"
    r"反中[力立利]|反重[立利礼理里]|返重[力立利]|防重[力立利]|(?:古歌|谷哥|骨歌)\s*(?:助手|驻守|住手)|"
    r"谷歌\s*(?:驻守|住手|主手)|好杰克)",
    re.I,
)
_EMPTY_REST = re.compile(
    rf"^{_FILLER}(?:(?:请你?|麻烦你?|你|帮我|给我|替我|先|现在)[，,。！!\s]*)*"
    r"(?:(?:去)?(?:问|询问|看|查|检查|查询|查看|说|讲|聊|处理|执行|搞|弄|做)"
    r"(?:一下|下|一?[看查问说聊])?)?"
    rf"{_FILLER}[，,。！？!?:：;；~～\s]*$"
)


def address(text):
    """Return (explicit engine or None, text without the address)."""
    match = _ADDRESS.match(text.strip())
    if not match:
        if _UNCLEAR.match(text.strip()):
            raise ValueError("助手名字没听清。反重力可以说「谷歌助手」，默认使用 Codex。")
        return None, text
    rest = match["rest"].lstrip(" ，,。！!：:")
    if re.match(rf"^(?:和|与|还有|加上|以及|或|、|再让|再用)?\s*{_AGENT}", rest, re.I):
        raise ValueError("请只指定一个助手，再说完整要求。")
    if re.match(r"^(?:是什么|怎么样|是啥|怎么用|有什么区别|的用法|能做什么|有哪些功能)", rest):
        return None, text
    if not rest or _EMPTY_REST.fullmatch(rest):
        raise ValueError("请在助手名字后说出任务要求。")
    return ("codex" if match["name"].strip().casefold() == "codex" else "antigravity"), rest


def short_title(text, project):
    """Keep local task titles short without another model call."""
    s = re.sub(r"\s+", " ", address(text)[1]).strip()
    s = re.sub(
        rf"^{_FILLER}(?:你好[，,。！! ]*)?(?:小[柒七奇齐旗琪](?:助手)?[，,。！! ]+)?{_FILLER}"
        r"(?:(?:请你?|麻烦你?|帮我|给我|替我)\s*){0,2}",
        "",
        s,
    )
    for word in (project, *ALIASES.get(project, ())):
        s = re.sub(rf"^(?:在|去)?(查看|检查|整理|分析|看一下|看)?\s*{re.escape(word)}"
                   r"\s*(?:项目|工程)?(?:里面|里|中|下)?的?[，,。：: ]*", r"\1", s, flags=re.I)
    s = re.sub(r"[\r\n「」｜|]", " ", s).strip(" ，,。！？!?:：;；、~～")
    if not s or re.search(r"密码|口令|密钥|令牌|验证码|token|password|https?://|/Users/|@\w", s, re.I):
        return "语音任务"
    return s[:22].rstrip()


def sidebar_title(number, title):
    title = re.sub(r"^(?:S1\s*·\s*|\d{3,}\s*·\s*)+", "", title.strip(), flags=re.I)
    title = title.strip() or "语音任务"
    return f"{number:03d}·{title}" if number is not None else title


def named_projects(text, projects):
    s = re.sub(r"[\s.]+", "", text).casefold()
    # A leading wake word is not a request to edit the assistant project.
    s = re.sub(
        r"^(?:[嗯呃啊哦噢诶唉哎喂嘿嗨，,。！!]|那个|那什么)*(?:你好[，,。！!]*)?"
        r"小[柒七奇齐旗琪](?:助手|(?!助手))(?!项目|工程|目录|的)[，,。！!]*",
        "",
        s,
    )
    return {name for name in projects if any(
        re.sub(r"[\s.]+", "", word).casefold() in s for word in (name, *ALIASES.get(name, ())))}


def direct_project(text, projects):
    names = named_projects(text, projects)
    if len(names) > 1:
        raise RuntimeError("目标项目不明确，请一次只说一个项目。")
    if not names:
        return None
    name = next(iter(names))
    # General questions about a product still belong in the read-only inbox.
    if re.search(r"是什么|有什么区别|怎么安装|是什么意思|如何使用|怎么用|只想讨论|不要创建任务", text):
        return None
    return name
