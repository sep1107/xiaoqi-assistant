"""Recognize S1 progress queries and numbered follow-up instructions locally."""
import re


_PREFIX = (r"^(?:你好)?(?:小[柒七](?:助手)?)?(?:请问|请你?)?(?:帮我|给我|替我)?"
           r"(?:(?:查询|查看|查查|看看|查|看|显示|告诉我|汇报)(?:一下|下)?)?")
_STATE = (r"(?:的)?(?:现在|目前)?(?:进度|进展|状态|情况|结果|回复|执行情况|执行结果)?"
          r"(?:怎么样了?|如何|到哪(?:里|儿)?了|做到哪一步了|好了吗|"
          r"(?:执行完|结束|完成|做好|做完|跑完|成功)了?(?:吗|没|没有)|还在(?:运行|执行|跑)吗)?")
_NUM = r"([1-9]\d{0,8}|[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])"
_RUNNING = r"(?:正?在|还在)?(?:执行|运行|进行|跑)(?:中)?"


_LATEST = r"(?:上一?个|上次|刚才(?:那一?个)?|刚刚|最新|最近|最后一个)的?任务"
_NUMBERED = rf"(?:任务(?:编号|第)?{_NUM}号?|第?{_NUM}(?:号|项|个)任务)"
_TARGET = rf"(?:{_LATEST}|{_NUMBERED})"
_FOLLOWUP = re.compile(
    r"^(?:你好[，,。!！]*)?(?:小[柒七](?:助手)?[，,。!！]*)?(?:请你?|麻烦你?)?(?:帮我|给我|替我)?"
    r"(?:继续|接着)(?:做|坐|执行|处理|聊|一下)?[，,：:]*"
)
_DIGIT = r"[0-9零〇一二两三四五六七八九十百千万]"


def parse_progress(text):
    if re.search(r"\d\s*[,，、.。]\s*\d", text):
        return None
    s = re.sub(r"[\s，。！？、：；,.!?:;~～]", "", text)
    s = re.sub(_PREFIX, "", s).rstrip("呀啊吧呢嘛")
    # The S1 Mandarin model can transcribe the isolated command 查进度 this way.
    if s == "差劲度":
        return "all"
    if (re.fullmatch(r"(?:现在|当前|目前)?(?:(?:所有|全部|各个|各项)的?任务|任务(?=.+))" + _STATE, s)
            or re.fullmatch(r"(?:现在|当前|目前)?(?:进度|进展|任务列表|有哪些任务)(?:怎么样了?|如何)?", s)
            or re.fullmatch(rf"(?:现在|当前|目前)?都?(?:{_RUNNING}着?(?:哪些|什么|几个)任务|"
                            rf"有?(?:哪些|什么|几个)任务{_RUNNING}|{_RUNNING}的任务(?:进度|列表)?)", s)):
        return "all"
    if re.fullmatch(_LATEST + _STATE, s):
        return "latest"
    match = re.fullmatch(_NUMBERED + _STATE, s)
    if not match:
        return None
    return _number(match[1] or match[2])


def _number(raw):
    number = raw.translate(str.maketrans("一二两三四五六七八九", "1223456789"))
    if "十" not in number:
        return int(number)
    tens, units = number.split("十")
    return int(tens or 1) * 10 + int(units or 0)


def parse_followup(text):
    """Match the spoken selector, keeping the original instruction verbatim."""
    offsets = [i for i, char in enumerate(text) if not char.isspace()]
    compact = "".join(text[i] for i in offsets)
    prefix = _FOLLOWUP.match(compact)
    if not prefix:
        return None
    body = compact[prefix.end():]
    match = re.match(_TARGET, body)
    if not match:
        if (not body.strip("。！？.!?") or re.match(r"任务|.{1,12}?(?:号|项|个)任务", body)
                or re.match(rf"第?{_DIGIT}.{{0,10}}?任务", body)):
            raise ValueError("请说一个有效的任务编号，例如「继续一号任务」。")
        return None
    rest = body[match.end():]
    end = prefix.end() + match.end()
    if (re.search(r"\d\s+\d", text[:offsets[end - 1] + 1])
            or re.search(_TARGET, rest)
            or re.match(rf"(?:和|与|或|以及|还有|到|至|[、/]){_DIGIT}", rest)
            or (match[1] and re.match(rf"{_DIGIT}|[点.。,，]{_DIGIT}", rest))):
        raise ValueError("任务编号不明确，请一次只继续一个任务。")
    extra = text[offsets[end - 1] + 1:].lstrip(" \t\r\n，。！？、：；,!?:;")
    if extra in (".", "~", "～"):
        extra = ""
    number = match[1] or match[2]
    return (_number(number) if number else "latest", extra)
