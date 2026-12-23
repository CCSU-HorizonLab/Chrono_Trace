"""只拼接私聊中同一人紧邻发出的两个不完整短句。时间相近本身不构成证据。"""

from __future__ import annotations

import re

from .extract import Statement, _RELATIONS, extract
from .handoff import DUTIES, parse_handoff
from .sources import short_text

_ROLE_TAIL = re.compile(
    rf"(?:(?:是|现在是|成为了|成了|不再是|已经不再是)(?:{_RELATIONS})了?"
    r"|(?:刚开始|开始|重新开始|结束|不再)(?:合租|同住)了)"
)
_ROLE_HEAD = re.compile(r"咱俩|咱们俩|我俩|我们俩|我和你|你和我|我(?:和|跟)[\u4e00-\u9fffA-Za-z·]{2,12}")
_SEND_TAIL = re.compile(r"(?:我)?(?:已经|刚刚|刚|已)?(?:交给|发给|转给)了?[\u4e00-\u9fffA-Za-z·]{2,12}了?")
_DUTY_TAIL = re.compile(r"[\w·]{2,20}(?:" + "|".join(DUTIES) + r")(?:找我|我负责|我来负责)")


def join_fragments(db, cid, row, text):
    """一次有索引的回看。遇到同秒并列、媒体、别人插话或完整陈述时不补全。"""
    tail = text.strip().rstrip("。！!")
    role = _ROLE_TAIL.fullmatch(tail)
    sent = not role and not row["is_sender"] and _SEND_TAIL.fullmatch(tail)
    if not (role or sent or (not row["is_sender"] and _DUTY_TAIL.fullmatch(tail))):
        return None
    db.execute(
        "INSERT OR IGNORE INTO graph_phrase_tail(message_id,conversation_id,message_time) VALUES (?,?,?)",
        (row["id"], cid, row["timestamp"]),
    )
    # 时间窗内取最近一条和它之前的一条，检查两端是否有同秒歧义。中间任何内容均能打断。
    previous = db.execute(
        """SELECT id,is_sender,message_type,timestamp,
                  CASE WHEN message_type=1 AND length(CAST(content AS BLOB))<=4096 THEN content END AS content
           FROM messages WHERE conversation_id=? AND timestamp BETWEEN ?-120 AND ? AND id<>?
           ORDER BY timestamp DESC LIMIT 2""", (cid, row["timestamp"], row["timestamp"], row["id"]),
    ).fetchall()
    if not previous:
        return None
    first = previous[0]
    if (first["timestamp"] >= row["timestamp"] or first["message_type"] != 1
            or first["is_sender"] != row["is_sender"]
            or len(previous) > 1 and previous[1]["timestamp"] == first["timestamp"]):
        return None
    prefix = short_text(first["content"])
    if not prefix:
        return None
    head = prefix.strip().rstrip("，,")
    if role:
        if not _ROLE_HEAD.fullmatch(head):
            return None
        fact = extract(head + tail)
        if fact and fact.kind == "person":
            return first["id"], fact, None
        return None
    # 首句已经是完整交接时保留原结论，不用相邻的另一项工作覆盖它。
    head = head.rstrip("。！!")
    if extract(head) or parse_handoff(head):
        return None
    signal = parse_handoff(head + ("" if sent else "，") + tail)
    if not signal or signal.side != ("sent" if sent else "received"):
        return None
    if sent and not (head.startswith(("我把", "我已把", "我已经把")) or tail.startswith("我")):
        return None
    return first["id"], Statement(signal.role, "event", signal.item), signal
