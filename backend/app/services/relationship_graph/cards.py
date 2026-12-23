"""名片流转记录。按名片上的人或收发名片的私聊查找，不推断两人已添加好友。"""

from __future__ import annotations

from ..wechat.contact_filters import is_excluded_contact_username
from .extract import VERSION


def _cards_scanned(db, account, at, cid):
    """查某人的名片可能跨私聊。只检查待处理的名片，不让无关文本阻塞查询。"""
    # 只从名片类型索引取候选，避免在尚未运行 ANALYZE 的库上逐人遍历所有消息。
    pending = db.execute(
        """SELECT DISTINCT c.username FROM messages m INDEXED BY idx_messages_type
           JOIN conversations c ON c.id=m.conversation_id
           LEFT JOIN graph_checkpoint p ON p.account_wxid=c.account_wxid
                AND p.conversation_id=c.id AND p.version=?
           WHERE m.message_type=42 AND m.timestamp<=? AND m.id>coalesce(p.last_message_id,0)
             AND c.account_wxid=? AND c.platform='wechat' AND c.conversation_type='private'
             AND c.is_deleted=0 AND c.username<>c.account_wxid AND (? IS NULL OR c.id=?)""",
        (VERSION, at, account, cid, cid),
    )
    return not any(not is_excluded_contact_username(row[0]) for row in pending)


def card_history(db, account, person, role, direction, at, limit, before):
    """每行对应一次实际收发。同一主张反复出现时按消息时间和消息编号翻页。"""
    if role not in ("card", "peer") or direction not in ("all", "sent", "received"):
        raise ValueError("名片查询角色或收发方向无效")
    if person["source_key"] == "self" or (role == "peer" and person["conversation_id"] is None):
        raise ValueError("请选择名片上的人物或有私聊的联系人")
    if before is not None and (not isinstance(before, (tuple, list)) or len(before) != 2
                               or any(type(v) is not int or not 0 <= v < 2**63 for v in before)
                               or not before[1]):
        raise ValueError("名片分页位置无效")
    timestamp, message_id = before or (2**63 - 1, 2**63 - 1)
    # 先用主语或宾语索引取主张，再展开名片证据。若先连会话，可能为每条主张扫一遍私聊。
    focus = "subject_id" if role == "peer" else "object_id"
    sent = {"all": None, "sent": 1, "received": 0}[direction]
    rows = db.execute(
        f"""WITH candidates AS MATERIALIZED (
                SELECT * FROM graph_visible_evidence
                WHERE account_wxid=:account AND object_kind='person'
                  AND claim_id IN (SELECT id FROM graph_claim WHERE account_wxid=:account AND {focus}=:person
                      AND state='active' AND predicate IN ('收到名片','转发名片'))
                  AND message_time<=:at AND (message_time,message_id)<(:ts,:mid)
            )
            SELECT e.claim_id,e.revision,e.message_id,e.message_time,e.conversation_id,
                   e.subject_id AS peer_id,e.object_id AS card_id,
                   coalesce(nullif(nullif(trim(c.display_name),''),c.username),'未命名联系人') AS peer_name,
                   CASE WHEN t.id IS NOT NULL
                          THEN coalesce(nullif(nullif(trim(t.display_name),''),t.username),'名片联系人')
                        WHEN n.source_key='wx:'||e.object_name THEN '名片联系人'
                        ELSE e.object_name END AS card_name,
                   CASE m.is_sender WHEN 1 THEN 'sent' ELSE 'received' END AS direction
            FROM candidates e
            JOIN messages m ON m.id=e.message_id AND m.message_type=42
            JOIN conversations c ON c.id=e.conversation_id AND c.account_wxid=e.account_wxid
            JOIN graph_node p ON p.account_wxid=e.account_wxid AND p.id=e.subject_id
                 AND p.conversation_id=c.id
            JOIN graph_node n ON n.account_wxid=e.account_wxid AND n.id=e.object_id AND n.source_key<>'self'
            LEFT JOIN conversations t ON t.account_wxid=e.account_wxid AND t.platform='wechat'
                 AND n.source_key GLOB 'wx:*' AND t.username=substr(n.source_key,4)
            WHERE (:sent IS NULL OR m.is_sender=:sent)
              AND (t.id IS NULL OR (t.is_deleted=0 AND t.conversation_type='private'))
              AND ((m.is_sender=1 AND e.predicate='收到名片' AND e.speaker_id=(
                       SELECT id FROM graph_node WHERE account_wxid=:account AND kind='person' AND source_key='self'))
                   OR (m.is_sender=0 AND e.predicate='转发名片' AND e.speaker_id=e.subject_id))
            ORDER BY e.message_time DESC,e.message_id DESC LIMIT :count""",
        {"account": account, "person": person["id"], "at": at, "ts": timestamp,
         "mid": message_id, "sent": sent, "count": limit + 1},
    ).fetchall()
    entries = [dict(row) for row in rows[:limit]]
    cursor = [entries[-1]["message_time"], entries[-1]["message_id"]] if len(rows) > limit else None
    cid = person["conversation_id"] if role == "peer" else None
    return {"person_id": person["id"], "role": role, "direction": direction, "as_of": at,
            "complete": _cards_scanned(db, account, at, cid), "entries": entries, "next_before": cursor}
