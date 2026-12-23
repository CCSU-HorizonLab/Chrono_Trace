"""只认短句中明确的自述。无法确定的姓名交给本人核实。"""

import re
from dataclasses import dataclass

from .handoff import parse_duty_end
from .identity import normalize_label

VERSION = 7
_RELATIONS = "朋友|同事|同学|室友|同桌|队友|合伙人|合作搭档|邻居"
_BOTH = r"(?:咱俩|咱们俩|我俩|我们俩|我和你|你和我)"
_PAIR = re.compile(rf"{_BOTH}(?:现在)?是({_RELATIONS})")
_START = re.compile(rf"{_BOTH}(?:刚|现在|又|重新)?(?:成了|成为了|又是)({_RELATIONS})了?")
_END = re.compile(rf"{_BOTH}(?:现在|已经)?不再是({_RELATIONS})了?")
_RENT = re.compile(rf"{_BOTH}(?:已经|刚刚|刚|现在)?(开始|重新开始|又开始|结束|不再)(合租|同住)了")
_NAME = r"[\u4e00-\u9fffA-Za-z·]{2,12}"
_NAMED = re.compile(
    rf"(?:我(?:和|跟)(?P<name>{_NAME})是|(?P<other>{_NAME})是我(?:的)?)(?P<role>{_RELATIONS})"
)
_TASK = re.compile(r"我负责([\w·]{2,24})")
_TEAM = re.compile(r"我加入了([\w·]{2,24}(?:公司|社团|协会|工作室|项目组))")


@dataclass(frozen=True)
class Statement:
    predicate: str
    kind: str
    label: str = ""
    change: str = ""


def extract(content: str) -> Statement | None:
    """只处理完整陈述。明确的结束语单独匹配，普通否定不推断过去存在。"""
    if not isinstance(content, str) or len(content) > 80:
        return None
    text = content.strip().rstrip("。！!")
    if match := _END.fullmatch(text):
        return Statement(match[1], "person", change="end")
    if match := _RENT.fullmatch(text):
        return Statement(match[2], "person", change="end" if match[1] in ("结束", "不再") else "start")
    if ending := parse_duty_end(text):
        return Statement(ending[0], "event", ending[1])
    uncertain = ("不", "没", "如果", "听说", "以前", "曾经", "打算", "可能", "应该",
                 "好像", "假如", "吗", "是否", "的话", "别再", "要是", "怎么", "什么", "谁")
    if text.endswith(("吧", "呢", "嘛", "么")) or any(word in text for word in uncertain):
        return None
    if match := _PAIR.fullmatch(text):
        return Statement(match[1], "person", change="seen")
    if match := _START.fullmatch(text):
        return Statement(match[1], "person", change="start")
    if match := _NAMED.fullmatch(text):
        name = match["name"] or match["other"]
        if normalize_label(name) not in {"他们", "她们", "我们", "大家", "你们", "咱们", "这位", "那位", "你俩"}:
            return Statement(match["role"], "person", name)
    if match := _TEAM.fullmatch(text):
        return Statement("加入", "organization", match[1])
    if match := _TASK.fullmatch(text):
        return Statement("负责", "event", match[1])
    return None
