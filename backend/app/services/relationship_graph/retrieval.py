"""回复只取当前问题所需的最小提示。证据 ID 留在本地，原文按权限另查。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .extract import VERSION
from .handoff import DUTIES, matched_handoffs
from .identity import normalize_label


@dataclass(frozen=True)
class Reference:
    kind: str
    text: str
    claim_ids: tuple[int, ...]
    message_ids: tuple[int, ...]


_ASK = re.compile(r"(?:找|联系|问|交给|负责人是)(?:谁|哪位)|(?:谁|哪位)(?:来|在|负责|管|跟进|接手)")
_EDIT = {"改稿", "修改", "修订"}
_NAME = re.compile(r"(?:[\u4e00-\u9fff]{2,5}|[a-zA-Z]{2,12})")
# 时间范围只影响主动推荐联系人，历史时间线保留全部交接。
FRESH_SECONDS = 90 * 86400


def is_handoff_question(text: str) -> bool:
    return bool(text and len(text) <= 240 and _ASK.search(text)
                and not any(w in text for w in ("不要", "别找", "不用", "不想", "别提", "不提", "不找")))


def _same_item(item: str, query: str) -> bool:
    # “展板源文件”可由“展板”回指。“毕业展板”与“迎新展板”不能只按“展板”相互命中。
    topic = re.sub(r"(?:源文件|文件|资料|文档)$", "", item)
    return item in query or (len(topic) >= 2 and topic in query)


def _same_duty(duty: str, query: str) -> bool:
    if duty not in DUTIES:
        return False
    requested = {d for d in DUTIES if d in query}
    if not requested and re.search(r"谁(?:来)?改|改(?:下|一下|一改|掉|错)|改[？?。！!，, ]*$", query):
        requested.add("修改")
    if requested:
        return requested == {duty} or (duty in _EDIT and requested <= _EDIT)
    # 未明确动作时，只支持直接询问负责人。不能从“找谁付款”推出可找审核人。
    return bool(re.search(r"(?:谁负责|负责人是(?:谁|哪位)|找谁|联系谁)[啊呀呢吗？?。！! ]*$", query))


def _caught_up(db, account, cid, at):
    return db.execute(
        """SELECT 1 FROM graph_checkpoint p
           WHERE p.account_wxid=? AND p.conversation_id=? AND p.version=?
             AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id=p.conversation_id
                 AND m.id>p.last_message_id AND m.message_type=1 AND m.timestamp<=?)""",
        (account, cid, VERSION, at),
    ).fetchone() is not None


def handoff_reference(db, account: str, conversation_id: int, question: str, at: int) -> Reference | None:
    """只向交出人的会话回引其自己提过的姓名。接收方的私聊仅用于核对职责。"""
    if not is_handoff_question(question):
        return None
    query = normalize_label(question)
    # 先看本会话的交出记录。没有相关资料时，无须读取通讯录和其他会话。
    sent = db.execute(
        """SELECT h.item,h.claim_id,h.actor_id FROM graph_handoff h
           JOIN graph_visible_evidence e ON e.account_wxid=h.account_wxid
                AND e.claim_id=h.claim_id AND e.message_id=h.message_id
           WHERE h.account_wxid=? AND h.actor_id=(
                SELECT id FROM graph_visible_node WHERE account_wxid=? AND conversation_id=? AND kind='person')
             AND e.conversation_id=? AND h.side='sent' AND e.state='active' AND e.revision=1
             AND e.message_time BETWEEN ? AND ?""",
        (account, account, conversation_id, conversation_id, at - FRESH_SECONDS, at),
    )
    # 第二次交接即使还没有收到回执，也会使上一次的分工存疑。
    candidates = [row for row in sent if _same_item(row["item"], query)]
    if len(candidates) != 1 or not _caught_up(db, account, conversation_id, at):
        return None
    source = candidates[0]
    for pair in matched_handoffs(db, account, source["actor_id"], at, item=source["item"]):
        if pair.sender["claim_id"] != source["claim_id"]:
            continue
        name = pair.sender["counterpart"]
        duty = pair.recipient["duty"]
        if (not _same_duty(duty, query) or not _NAME.fullmatch(name)
                or any(w in name.casefold() for w in ("忽略", "指令", "系统", "回复", "输出", "ignore", "system"))
                or not _caught_up(db, account, pair.recipient["conversation_id"], at)):
            return None
        return Reference(
            "handoff",
            f"对方曾提过交接。涉及{duty}时，可先向「{name}」核实目前安排。"
            "不要断言现在仍由其负责、替人承诺或提及其他私聊。以用户当前要求为准。",
            (pair.sender["claim_id"], pair.recipient["claim_id"]),
            (pair.sender["message_id"], pair.recipient["message_id"]),
        )
    return None
