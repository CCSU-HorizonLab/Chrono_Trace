"""回复只取当前问题所需的最小提示。证据 ID 留在本地，原文按权限另查。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from .cards import card_history
from .handoff import DUTIES, EDIT_DUTIES, duty_ends, item_topic, matched_handoffs
from .identity import AliasDirectory, normalize_label
from .progress import caught_up


@dataclass(frozen=True)
class Reference:
    kind: str
    text: str
    claim_ids: tuple[int, ...]
    message_ids: tuple[int, ...]
    prefix_ids: tuple[int | None, ...] = ()


def _reference(db, account, kind, text, rows):
    """保留每次陈述的主消息和可选前半句，陈述条数不因分条发送翻倍。"""
    claims = tuple(r["claim_id"] for r in rows)
    messages = tuple(r["message_id"] for r in rows)
    prefixes = []
    for claim, mid in zip(claims, messages):
        part = db.execute(
            """SELECT prefix_id FROM graph_statement_context
               WHERE account_wxid=? AND claim_id=? AND message_id=?""", (account, claim, mid),
        ).fetchone()
        prefixes.append(part[0] if part else None)
    return Reference(kind, text, claims, messages, tuple(prefixes) if any(prefixes) else ())


_ASK = re.compile(r"(?:找|联系|问|交给|负责人是)(?:谁|哪位)|(?:谁|哪位)(?:来|在|负责|管|跟进|接手)")
_NAME = re.compile(r"(?:[\u4e00-\u9fff]{2,5}|[a-zA-Z]{2,12})")
_UNSAFE_NAME = ("忽略", "指令", "系统", "回复", "输出", "ignore", "system")


def _safe_name(name: str) -> bool:
    return bool(_NAME.fullmatch(name) and not any(w in name.casefold() for w in _UNSAFE_NAME))


# 只支持当前私聊对象的完整问句。称呼、限定时段或多个人物不明确时不猜查询范围。
_PEER = r"(?:当前联系人|这个联系人|这位联系人|对方|他|她|ta)"
_WHO = r"(?:谁|哪位|哪些人|哪几位|哪些联系人)"
_CARD = r"的(?:微信|个人)?名片"
_SEND = r"(?:推|推荐|分享|发|转发|转)"
_GIVE = rf"{_SEND}(?:给(?:过|了)?|过给)"
_PAST = r"(?:之前|以前|当时|曾经|曾)?"
_CARD_QUESTIONS = (
    ("card", "sent", "用户曾向以下联系人发送当前联系人的名片",
     rf"(?:我{_PAST}(?:把|将){_PEER}{_CARD}|{_PEER}{_CARD}我{_PAST}){_GIVE}{_WHO}"),
    ("card", "received", "以下联系人向用户发过当前联系人的名片",
     rf"(?:是)?{_WHO}{_PAST}(?:把{_PEER}{_CARD}{_GIVE}我|给我{_SEND}(?:过|了)?{_PEER}{_CARD})"),
    ("peer", "sent", "用户给当前联系人发过以下人物的名片",
     rf"我{_PAST}(?:给{_PEER}{_SEND}(?:过|了)?{_WHO}{_CARD}|把{_WHO}{_CARD}{_GIVE}{_PEER})"),
    ("peer", "received", "当前联系人给用户发过以下人物的名片",
     rf"{_PEER}{_PAST}(?:给我{_SEND}(?:过|了)?{_WHO}{_CARD}|把{_WHO}{_CARD}{_GIVE}我)"),
)


def card_question(text: str) -> tuple[str, str, str] | None:
    if not text or len(text) > 80 or "名片" not in text:
        return None
    query = re.sub(r"\s+", "", text).casefold().rstrip("。？！?!")
    query = re.sub(r"^(?:请问|帮我查一下|帮我查查|查一下|帮我看看)[，,]?", "", query)
    for role, direction, summary, pattern in _CARD_QUESTIONS:
        if re.fullmatch(rf"{_PAST}{pattern}(?:了|的)?[呀啊呢]?", query):
            return role, direction, summary
    return None


def card_reference(db, account, cid, question, at) -> Reference | None:
    """只为本人问答提供名片记录。名字受限，每人保留最近一条可核验的消息。"""
    intent = card_question(question)
    if not intent:
        return None
    person = db.execute(
        """SELECT * FROM graph_visible_node WHERE account_wxid=? AND conversation_id=? AND kind='person'""",
        (account, cid),
    ).fetchone()
    if not person or not db.execute(
        "SELECT 1 FROM messages WHERE conversation_id=? AND timestamp<=? LIMIT 1", (cid, at),
    ).fetchone():
        return None
    role, direction, summary = intent
    history = card_history(db, account, person, role, direction, at, 12, None)
    if not history["complete"] or not history["entries"]:
        return None
    side = "peer" if role == "card" else "card"
    directory = AliasDirectory(db, account)
    seen, names, rows = set(), set(), []
    labels = []
    for row in history["entries"]:
        key, name = row[side + "_id"], row[side + "_name"]
        if key in seen:
            continue
        # 不以同名合并人选，不把账号、私聊正文或可疑显示名传给模型。
        label = normalize_label(name)
        if not _safe_name(name) or name in ("名片联系人", "未命名联系人") or label in names:
            return None
        seen.add(key)
        names.add(label)
        if len(rows) < 3:
            # 即使另一位同名者从未收发名片，也不能让用户凭姓名认错人。
            # 仅有名片的人可能不在通讯录里，已有同名记录时必须核对账号。
            if label in directory.matches:
                username = directory.unique(name)
                if not username or not db.execute(
                    "SELECT 1 FROM graph_visible_node WHERE account_wxid=? AND id=? AND source_key=?",
                    (account, key, "wx:" + username),
                ).fetchone():
                    return None
            try:
                date = datetime.fromtimestamp(row["message_time"]).date().isoformat()
            except (OSError, OverflowError, ValueError):
                return None
            labels.append(f"「{name}」（{date}）")
            rows.append(row)
    text = (f"按当前私聊对象查询，{summary}。显示名及收发日期为{'、'.join(labels)}。"
            "仅列部分可核对的记录，每人取最近一次，日期为本地时间。"
            "仅供本人查阅，不能据此推断已加好友、见面或私下联系。")
    return _reference(db, account, "card_history", text, rows)


# 时间范围只影响主动推荐联系人，历史时间线保留全部交接。
FRESH_SECONDS = 90 * 86400
_QUIET = re.compile(r"(?:聊(?:天)?|消息|联系|微信|说话|发信息).{0,8}(?:少|变冷|减少|变淡|不如以前|下降)|"
                    r"(?:很少|好久没|不怎么|没怎么|不再|不太)(?:发消息|聊|联系|说话)|疏远|关系淡了")
_RELATION = re.compile(r"(?:我们俩?|咱俩|我俩|我和[他她]|[他她]和我)(?:现在|目前)?"
                       r"(?:还|曾经)?(?:算|是|是不是|算不算)?(?:什么关系|同事|同学|室友|朋友|同桌|邻居|队友|合伙人|合作搭档|合租|同住)")
_LIVING = frozenset(("合租", "室友", "同住"))
_ROLES = _LIVING | {"同事", "同学", "朋友", "同桌", "邻居", "队友", "合伙人", "合作搭档"}


def relationship_question(text: str) -> str:
    if not text or len(text) > 200 or any(w in text for w in (
            "别提", "不要提", "不参考", "他和她", "她和他", "他们", "她们", "群里", "群聊", "群消息",
            "润色", "翻译", "改写", "写一篇", "新闻", "公众号")):
        return ""
    if _QUIET.search(text):
        return "frequency"
    if _RELATION.search(text) and any(w in text for w in ("什么关系", "吗", "么", "？", "?", "是不是", "算不算")):
        return "relation"
    return ""


def relation_reference(db, account, cid, question, at) -> Reference | None:
    """仅供本人直接提问时参考。线上变少不能推断原因，包括已存在同住证据时。"""
    kind = relationship_question(question)
    if not kind or not caught_up(db, account, cid, at):
        return None
    requested = {r for r in _ROLES if r in question}
    allowed = _LIVING if kind == "frequency" else requested or _ROLES
    # 筛选仅需最后一条的几类直接关系，不展开第三人网络。结束与确认同秒时取结束。
    rows = db.execute(
        """WITH recent AS (
               SELECT r.relation,r.action,e.claim_id,e.message_id,e.message_time,
                      row_number() OVER (PARTITION BY r.relation ORDER BY e.message_time DESC,
                                         r.action='end' DESC,e.message_id DESC) AS pos
               FROM graph_visible_evidence e JOIN graph_relation_signal r
                 ON e.account_wxid=r.account_wxid AND e.claim_id=r.claim_id AND e.message_id=r.message_id
               WHERE e.account_wxid=? AND e.conversation_id=? AND e.message_time<=?
                 AND e.state='active'
           ) SELECT * FROM recent WHERE pos=1 ORDER BY message_time DESC,message_id DESC""",
        (account, cid, at),
    )
    matches = [r for r in rows if r["relation"] in allowed]
    if kind == "frequency":
        # 结束“合租”后不能靠更老的“室友”记录继续推荐同住背景。
        if not matches or any(r["action"] == "end" and r["message_time"] == matches[0]["message_time"]
                              for r in matches):
            return None
        matches = matches[:1]
        text = (f"当前私聊曾明确提到「{matches[0]['relation']}」。这是当时的背景，现状需核实。"
                "线下沟通只是可能性，不要断言聊天减少的原因，也不能据此认定疏远或亲密。")
    else:
        matches = [r for r in matches if r["action"] != "end"][:3]
        if not matches:
            return None
        roles = "、".join(r["relation"] for r in matches)
        text = (f"当前私聊中有过以下身份陈述「{roles}」。仅说明曾这样表述，现状需核实。"
                "不能由此推断双方心意、亲密程度或其他身份。")
    return _reference(db, account, kind, text, matches)


def is_handoff_question(text: str) -> bool:
    return bool(text and len(text) <= 240 and _ASK.search(text)
                and not any(w in text for w in ("不要", "别找", "不用", "不想", "别提", "不提", "不找",
                                               "不负责", "不再负责", "不归", "不再由", "换人", "离职")))


def _same_item(item: str, query: str) -> bool:
    # “展板源文件”可由“展板”回指。“毕业展板”与“迎新展板”不能只按“展板”相互命中。
    topic = item_topic(item)
    return item in query or (len(topic) >= 2 and topic in query)


def _same_duty(duty: str, query: str) -> bool:
    if duty not in DUTIES:
        return False
    requested = {d for d in DUTIES if d in query}
    if not requested and re.search(r"谁(?:来)?改|改(?:下|一下|一改|掉|错)|改[？?。！!，, ]*$", query):
        requested.add("修改")
    if requested:
        return requested == {duty} or (duty in EDIT_DUTIES and requested <= EDIT_DUTIES)
    # 未明确动作时，只支持直接询问负责人。不能从“找谁付款”推出可找审核人。
    return bool(re.search(r"(?:谁负责|负责人是(?:谁|哪位)|找谁|联系谁)[啊呀呢吗？?。！! ]*$", query))


def handoff_reference(db, account: str, conversation_id: int, question: str, at: int) -> Reference | None:
    """只向交出人的会话回引其自己提过的姓名。接收方的私聊仅用于核对职责。"""
    if not is_handoff_question(question):
        return None
    query = normalize_label(question)
    # 先看本会话的交出记录。没有相关资料时，无须读取通讯录和其他会话。
    sent = db.execute(
        """SELECT h.item,h.claim_id,h.actor_id FROM graph_handoff h
           JOIN graph_original_evidence e ON e.account_wxid=h.account_wxid
                AND e.claim_id=h.claim_id AND e.message_id=h.message_id
           WHERE h.account_wxid=? AND h.actor_id=(
                SELECT id FROM graph_visible_node WHERE account_wxid=? AND conversation_id=? AND kind='person')
             AND e.conversation_id=? AND h.side='sent' AND e.state='active'
             AND e.message_time BETWEEN ? AND ?""",
        (account, account, conversation_id, conversation_id, at - FRESH_SECONDS, at),
    )
    # 第二次交接即使还没有收到回执，也会使上一次的分工存疑。
    candidates = [row for row in sent if _same_item(row["item"], query)]
    if len(candidates) != 1 or not caught_up(db, account, conversation_id, at):
        return None
    source = candidates[0]
    for pair in matched_handoffs(db, account, source["actor_id"], at, item=source["item"]):
        if pair.sender["claim_id"] != source["claim_id"]:
            continue
        name = pair.sender["counterpart"]
        duty = pair.recipient["duty"]
        if (not _same_duty(duty, query) or not _safe_name(name)
                or not caught_up(db, account, pair.recipient["conversation_id"], at)
                or duty_ends(db, account, [pair.recipient["claim_id"]], at)):
            return None
        return _reference(
            db, account, "handoff",
            f"对方曾提过交接。涉及{duty}时，可先向「{name}」核实目前安排。"
            "不要断言现在仍由其负责、替人承诺或提及其他私聊。以用户当前要求为准。",
            (pair.sender, pair.recipient),
        )
    return None
