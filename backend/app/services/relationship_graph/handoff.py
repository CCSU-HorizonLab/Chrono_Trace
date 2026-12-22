"""两段私聊的交接核对。只有双向指认、同一资料、时间相容且一一匹配才能合并。"""

from __future__ import annotations

import json
import re
import sqlite3
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass

from .identity import AliasDirectory, normalize_label

WINDOW = 7 * 86400
_PERSON = r"[\u4e00-\u9fffA-Za-z·]{2,12}?"
_ITEM = r"[\w·]{0,20}?(?:源文件|文件|设计稿|初稿|样稿|文档|合同|方案|稿件|资料|图纸|报告|清单|预算表|排期表|海报|展板|视频|照片|演示稿|表格|PPT)"
_SENT = re.compile(
    rf"(?:我(?:已经|刚刚|刚|已)?)?(?:把|将)?(?P<item>{_ITEM})"
    rf"(?:我)?(?:已经|刚刚|刚|已)?(?:交给|转给|发给)(?:了)?(?P<name>{_PERSON})了?", re.I,
)
_RECEIVED = re.compile(
    rf"(?:我)?(?:已经|刚刚|刚|已)?(?:收到了?|拿到了?)(?P<name>{_PERSON})"
    rf"(?:发来|发给我|交给我|转来)?的(?P<item>{_ITEM})了?"
    r"(?:[,，。]\s*(?:后续)?(?:我(?:来)?负责(?P<do>[\w·]{2,24})|(?P<task>[\w·]{2,24}?)(?:找我|我(?:来)?负责)))?",
    re.I,
)
_GENERIC = {"文件", "源文件", "资料", "表格", "照片", "视频", "文档", "初稿", "样稿", "清单", "稿件"}
DUTIES = ("改稿", "修改", "排版", "更新", "校对", "审核", "修订", "对接", "汇总", "整理", "印刷", "制作", "设计", "维护", "剪辑")


@dataclass(frozen=True)
class Handoff:
    side: str
    counterpart: str
    item: str
    duty: str = ""

    @property
    def role(self):
        if self.side == "sent":
            return "交出"
        return "接收并负责" + self.duty if self.duty else "接收"


def parse_handoff(text: str) -> Handoff | None:
    """拒绝只有泛称的文件。收件人说的职责必须能回指同一件资料。"""
    if not isinstance(text, str) or len(text) > 80:
        return None
    text = text.strip().rstrip("。！!")
    if any(t in text for t in ("不", "没", "听说", "据说", "如果", "假如", "准备", "要把", "打算",
                              "可能", "应该", "要是", "的话", "是否", "吗", "吧", "貌似", "好像",
                              "明天", "到时", "一会", "稍后", "待会", "会把", "计划把", "将会")):
        return None
    if "给" not in text and "收到" not in text and "拿到" not in text:
        return None
    match = _SENT.fullmatch(text)
    if (match and match["item"] not in _GENERIC and not text.startswith(("你", "他", "她", "请", "帮", "把", "将"))
            and not any(w in match["item"] for w in ("把", "我", "请", "转述"))
            and ("已" in text or "了" in text or "刚" in text)):
        return Handoff("sent", match["name"], match["item"])
    match = _RECEIVED.fullmatch(text)
    if not match:
        return None
    item = match["item"]
    task = match["do"] or match["task"] or ""
    duty = next((d for d in DUTIES if task.endswith(d)), "")
    if task and not duty:
        return None
    topic = task[:-len(duty)] if duty else ""
    if item in _GENERIC:
        if len(topic) < 2:
            return None
        item = topic + item
    elif topic and not item.startswith(topic):
        return None
    return Handoff("received", match["name"], item, duty)


@dataclass(frozen=True)
class Pair:
    sender: sqlite3.Row
    recipient: sqlite3.Row


def matched_handoffs(db, account: str, focus: int, at: int, *, item: str | None = None) -> list[Pair]:
    """只查询焦点人物涉及的资料，用有界时间窗排除重名、多次交接和未来证据。"""
    rows = db.execute(
        """SELECT h.side,h.counterpart,h.item,h.duty,h.claim_id,h.message_id,h.binding_mode,h.bound_username,
                  e.subject_id,e.subject_name,e.object_id,e.object_name,e.message_time,c.username,e.conversation_id
           FROM graph_resolved_handoff h JOIN graph_visible_evidence e
             ON e.account_wxid=h.account_wxid AND e.claim_id=h.claim_id AND e.message_id=h.message_id
           JOIN conversations c ON c.id=e.conversation_id
           WHERE h.account_wxid=:account AND e.state='active' AND e.revision=1
             AND e.message_time<=:at AND (:item IS NULL OR h.item=:item) AND h.item IN (
                SELECT item FROM graph_handoff WHERE account_wxid=:account AND actor_id=:focus)
           ORDER BY e.message_time,h.message_id""",
        {"account": account, "focus": focus, "at": at, "item": item},
    ).fetchall()
    if not rows:
        return []
    directory = AliasDirectory(db, account)
    groups = defaultdict(lambda: ([], []))
    for row in rows:
        other = (row["bound_username"] if row["binding_mode"] == "confirmed"
                 else directory.unique(row["counterpart"]))
        if not other or other == row["username"]:
            continue
        sending = row["side"] == "sent"
        sender, recipient = (row["username"], other) if sending else (other, row["username"])
        groups[row["item"], sender, recipient][0 if sending else 1].append(row)

    result = []
    for sent, received in groups.values():
        if not sent or not received:
            continue
        sent_times = [r["message_time"] for r in sent]
        received_times = [r["message_time"] for r in received]
        for row in sent:
            t = row["message_time"]
            i = bisect_left(received_times, t)
            if bisect_right(received_times, t + WINDOW) - i != 1:
                continue
            other = received[i]
            u = other["message_time"]
            if bisect_right(sent_times, u) - bisect_left(sent_times, u - WINDOW) != 1:
                continue
            if focus in (row["subject_id"], other["subject_id"]):
                result.append(Pair(row, other))
    return result


def handoff_people(db, account, *, after_id=0, limit=30, claim_id=None):
    """默认仅列有歧义或失效的指代。指定主张时可复查已经确认的选择。"""
    if type(after_id) is not int or after_id < 0 or (claim_id is not None and type(claim_id) is not int):
        raise ValueError("交接记录或分页位置无效")
    rows = db.execute(
        """SELECT h.claim_id,h.actor_id,h.message_id,h.counterpart,h.item,h.side,h.binding_mode,
                  h.binding_revision,h.bound_id,e.conversation_id,e.message_time
           FROM graph_resolved_handoff h JOIN graph_visible_evidence e
             ON e.account_wxid=h.account_wxid AND e.claim_id=h.claim_id AND e.message_id=h.message_id
           WHERE h.account_wxid=? AND h.claim_id>? AND (? IS NULL OR h.claim_id=?)
             AND e.state='active' AND e.revision=1 ORDER BY h.claim_id""",
        (account, after_id, claim_id, claim_id),
    )
    directory = AliasDirectory(db, account)
    result = []
    for row in rows:
        label = row["counterpart"]
        if row["binding_mode"] == "confirmed":
            state = "confirmed" if row["bound_id"] is not None else "unavailable"
        elif directory.unique(label):
            state = "unique"
        else:
            state = "ambiguous" if directory.matches.get(normalize_label(label)) else "unmatched"
        if claim_id is None and state not in ("ambiguous", "unavailable"):
            continue
        candidates = [n for n in directory.candidates(label) if n != row["actor_id"]]
        result.append({**dict(row), "resolution": state, "candidate_ids": candidates})
        if len(result) == limit:
            break
    # 显示名相同时仍能按会话打开私聊核对。仅本人查询返回这些定位信息。
    ids = {n for row in result for n in row["candidate_ids"]}
    details = {
        r["node_id"]: dict(r) for r in db.execute(
            """SELECT n.id AS node_id,c.display_name,c.id AS conversation_id
               FROM graph_visible_node n JOIN conversations c ON c.id=n.conversation_id
               WHERE n.account_wxid=? AND n.id IN (SELECT value FROM json_each(?))""",
            (account, json.dumps(sorted(ids))),
        )
    } if ids else {}
    for entry in result:
        entry["candidates"] = [details[n] for n in entry["candidate_ids"] if n in details]
    return result


def save_signal(db, account, claim, msg, actor, signal):
    db.execute(
        """INSERT INTO graph_handoff(account_wxid,claim_id,message_id,actor_id,side,counterpart,item,duty)
           VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
        (account, claim, msg, actor, signal.side, signal.counterpart,
         normalize_label(signal.item), signal.duty),
    )
