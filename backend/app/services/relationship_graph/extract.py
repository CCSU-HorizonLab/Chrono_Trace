"""只认短句中明确的自述。无法确定的姓名交给本人核实。"""

import re
from dataclasses import dataclass

from .identity import normalize_label

VERSION = 3
_RELATIONS = "朋友|同事|同学|室友|同桌|队友|合伙人|合作搭档|邻居"
_PAIR = re.compile(rf"(?:咱俩|我们俩|我和你|你和我)(?:现在)?是({_RELATIONS})")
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


def extract(content: str) -> Statement | None:
    """只处理完整陈述，问句、引语、否定、转述和不确定表达不落事实。"""
    if not isinstance(content, str) or len(content) > 80:
        return None
    text = content.strip().rstrip("。！!")
    uncertain = ("不", "没", "如果", "听说", "以前", "曾经", "打算", "可能", "应该",
                 "好像", "假如", "吗", "是否", "的话", "别再", "要是", "怎么", "什么", "谁")
    if text.endswith(("吧", "呢", "嘛", "么")) or any(word in text for word in uncertain):
        return None
    if match := _PAIR.fullmatch(text):
        return Statement(match[1], "person")
    if match := _NAMED.fullmatch(text):
        name = match["name"] or match["other"]
        if normalize_label(name) not in {"他们", "她们", "我们", "大家", "你们", "咱们", "这位", "那位", "你俩"}:
            return Statement(match["role"], "person", name)
    if match := _TEAM.fullmatch(text):
        return Statement("加入", "organization", match[1])
    if match := _TASK.fullmatch(text):
        return Statement("负责", "event", match[1])
    return None
