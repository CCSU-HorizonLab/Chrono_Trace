"""读取时聚合可见事实。原文仅在显式回查时返回，不拼进回复。"""

from __future__ import annotations

import json
import sqlite3
import time

from .handoff import matched_handoffs
from .behavior import compare_behavior, example
from .identity import AliasDirectory
from .periods import relationship_periods


class GraphQueries:
    db: sqlite3.Connection
    account: str

    @staticmethod
    def _limit(value, maximum=100):
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError(f"每批数量应在 1 到 {maximum} 之间")
        return value

    def _visible_node(self, node_id, kind=None):
        row = self.db.execute(
            "SELECT * FROM graph_visible_node WHERE account_wxid=? AND id=?",
            (self.account, node_id),
        ).fetchone()
        if not row or (kind and row["kind"] != kind):
            raise ValueError("节点不存在、类型不匹配或当前不可见")
        return row

    def _event_projection(self, focus: int, at: int, *, overview=False):
        # 投影只改事件 ID，原始两条陈述、各自的证据和纠错版本仍独立保存。
        pairs = matched_handoffs(self.db, self.account, focus, at)
        if not pairs:
            return "projected AS NOT MATERIALIZED (SELECT *, object_id AS shared_id FROM graph_visible_evidence)", {}
        mapping = {p.recipient["object_id"]: p.sender["object_id"] for p in pairs}
        # 映射表只解析一次。相关子查询逐行展开 json_each 在长时间线上会近似立方增长。
        scope = ("e.object_kind<>'person'" if overview else
                 "(e.subject_id IN (:left,:right) OR e.object_id IN (:left,:right))")
        return f"""
            matches AS MATERIALIZED (SELECT cast(key AS INTEGER) AS receipt,value AS event
                                      FROM json_each(:mapping)),
            projected AS MATERIALIZED (
                SELECT e.*,coalesce(m.event,e.object_id) AS shared_id
                FROM graph_visible_evidence e LEFT JOIN matches m ON m.receipt=e.object_id
                WHERE e.account_wxid=:account AND e.state='active' AND {scope}
            )
        """, {"mapping": json.dumps(mapping)}

    def overview(self, focus_id: int, as_of: int | None = None, limit: int = 12, offset: int = 0) -> dict:
        """只展开焦点的一跳及共同事件，不对多人活动做全图两两投影。"""
        focus = self._visible_node(focus_id, "person")
        if type(offset) is not int or offset < 0:
            raise ValueError("分页位置无效")
        when = int(time.time()) if as_of is None else as_of
        args = {"account": self.account, "focus": focus_id, "at": when,
                "count": self._limit(limit) + 1, "offset": offset}
        # 私聊本身只是导航项，不构成朋友关系，不计入额外关系数。
        projection, extra = self._event_projection(focus_id, when, overview=True)
        rows = self.db.execute(
            f"""WITH {projection}, endings AS MATERIALIZED (
                 SELECT e.conversation_id,r.relation,max(e.message_time) AS ended
                 FROM graph_relation_signal r JOIN graph_visible_evidence e
                   ON e.account_wxid=r.account_wxid AND e.claim_id=r.claim_id AND e.message_id=r.message_id
                 WHERE r.account_wxid=:account AND r.action='end' AND e.state='active' AND e.revision=1
                   AND (e.subject_id=:focus OR e.object_id=:focus) AND e.message_time<=:at
                 GROUP BY e.conversation_id,r.relation
               ), links AS (
                 SELECT CASE WHEN e.subject_id=:focus THEN e.object_id ELSE e.subject_id END AS peer,
                        e.predicate AS label, e.message_time AS ts, 2 AS priority
                 FROM graph_visible_evidence e
                 LEFT JOIN graph_relation_signal r ON r.account_wxid=e.account_wxid AND r.claim_id=e.claim_id
                   AND r.message_id=e.message_id AND e.revision=1
                 LEFT JOIN endings x ON x.conversation_id=e.conversation_id AND x.relation=r.relation
                 WHERE e.account_wxid=:account AND e.state='active' AND e.object_kind='person'
                   AND (e.subject_id=:focus OR e.object_id=:focus) AND e.message_time<=:at
                   AND (e.valid_from IS NULL OR e.valid_from<=:at) AND (e.valid_to IS NULL OR e.valid_to>:at)
                   AND (x.ended IS NULL OR e.message_time>x.ended)
                 UNION ALL
                 SELECT b.subject_id, CASE a.object_kind WHEN 'event' THEN '共同参与' ELSE '共同组织' END,
                        max(a.ts,b.message_time), 1
                 FROM (
                     SELECT shared_id,object_kind,max(message_time) AS ts FROM projected
                     WHERE account_wxid=:account AND subject_id=:focus AND state='active'
                       AND object_kind<>'person' AND message_time<=:at
                       AND (valid_from IS NULL OR valid_from<=:at) AND (valid_to IS NULL OR valid_to>:at)
                     GROUP BY shared_id,object_kind
                 ) a JOIN projected b ON b.shared_id=a.shared_id AND b.account_wxid=:account
                 WHERE b.subject_id<>:focus AND b.state='active' AND b.message_time<=:at
                   AND (b.valid_from IS NULL OR b.valid_from<=:at) AND (b.valid_to IS NULL OR b.valid_to>:at)
                 UNION ALL
                 SELECT n.id,'私聊',0,0 FROM graph_visible_node n
                 WHERE n.account_wxid=:account AND n.conversation_id IS NOT NULL AND :self
                   AND EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id=n.conversation_id
                               AND m.timestamp<=:at)
               ), labels AS (
                 SELECT peer,label,priority,max(ts) AS latest FROM links GROUP BY peer,label,priority
               ), ranked AS (
                 SELECT *, row_number() OVER (PARTITION BY peer ORDER BY priority DESC,latest DESC,label) AS pos,
                        sum(priority=2) OVER (PARTITION BY peer) AS kinds FROM labels
               )
               SELECT r.peer AS node_id,n.display_name,r.label,max(0,r.kinds-1) AS additional_types,
                      CASE r.priority WHEN 2 THEN 'direct' WHEN 1 THEN 'shared' ELSE 'conversation' END AS basis
               FROM ranked r JOIN graph_visible_node n ON n.id=r.peer AND n.account_wxid=:account
               WHERE pos=1 ORDER BY r.priority DESC,r.latest DESC,r.peer LIMIT :count OFFSET :offset""",
            {**args, **extra, "self": focus["source_key"] == "self"},
        ).fetchall()
        return {"focus_id": focus_id, "edges": [dict(r) for r in rows[:limit]],
                "next_offset": offset + limit if len(rows) > limit else None}

    def timeline(self, left_id: int, right_id: int | None = None, limit: int = 30,
                 before: tuple[int, int] | None = None, as_of: int | None = None) -> list[dict]:
        """按最后一条可见证据排序，保留实际有效期。双人查询同时返回共同事件双方的角色。"""
        self._visible_node(left_id, "person")
        if right_id is not None:
            self._visible_node(right_id, "person")
            if right_id == left_id:
                raise ValueError("请选择两个不同的人物")
        if before is not None and (not isinstance(before, (tuple, list)) or len(before) != 2
                                   or any(type(i) is not int for i in before)):
            raise ValueError("时间线游标无效")
        ts, key = before or (2**63 - 1, 2**63 - 1)
        when = int(time.time()) if as_of is None else as_of
        projection, extra = self._event_projection(left_id, when)
        return [dict(row) for row in self.db.execute(
            f"""WITH {projection}
               SELECT claim_id,subject_id,subject_name,predicate,shared_id AS object_id,object_name,object_kind,
                      speaker_id,valid_from,valid_to,revision,COUNT(*) AS evidence_count,
                      min(message_time) AS first_seen,max(message_time) AS last_seen
               FROM projected g
               WHERE account_wxid=:account AND state='active' AND message_time<=:at
               AND ((:right IS NULL AND (subject_id=:left OR object_id=:left))
                 OR (subject_id=:left AND object_id=:right) OR (subject_id=:right AND object_id=:left)
                 OR (object_kind<>'person' AND subject_id IN (:left,:right) AND :right IS NOT NULL
                     AND EXISTS (SELECT 1 FROM projected other
                         WHERE other.account_wxid=:account AND other.state='active' AND other.message_time<=:at
                         AND other.shared_id=g.shared_id AND other.subject_id IN (:left,:right)
                         AND other.subject_id<>g.subject_id)))
               GROUP BY claim_id HAVING (max(message_time),claim_id)<(:ts,:key)
               ORDER BY last_seen DESC,claim_id DESC LIMIT :count""",
            {**extra, "account": self.account, "left": left_id, "right": right_id,
             "ts": ts, "key": key, "at": when, "count": self._limit(limit)},
        )]

    def periods(self, conversation_id: int, as_of: int | None = None,
                limit: int = 30, before: list | None = None) -> dict:
        return relationship_periods(self.db, self.account, conversation_id,
                                    int(time.time()) if as_of is None else as_of, self._limit(limit), before)

    def behavior(self, conversation_id: int, scene: str = "general", as_of: int | None = None) -> dict:
        self.db.execute("SAVEPOINT graph_behavior")
        try:
            return compare_behavior(self.db, self.account, conversation_id, scene,
                                    int(time.time()) if as_of is None else as_of)
        finally:
            self.db.execute("RELEASE graph_behavior")

    def behavior_example(self, conversation_id: int, incoming_id: int, message_id: int) -> dict | None:
        return example(self.db, self.account, conversation_id, incoming_id, message_id)

    def evidence(self, claim_id: int, limit: int = 20, before_id: int | None = None,
                 message_id: int | None = None) -> list[dict]:
        return [dict(row) for row in self.db.execute(
            """SELECT e.message_id,e.conversation_id,e.message_time,e.speaker_id,
                      CASE WHEN m.message_type=42 THEN '[名片]' ELSE m.content END AS content
               FROM graph_visible_evidence e JOIN messages m ON m.id=e.message_id
               WHERE e.account_wxid=? AND e.claim_id=? AND (? IS NULL OR e.message_id<?)
                 AND (? IS NULL OR e.message_id=?)
               ORDER BY e.message_id DESC LIMIT ?""",
            (self.account, claim_id, before_id, before_id, message_id, message_id, self._limit(limit)),
        )]

    def pending(self, after_id: int = 0, limit: int = 30) -> list[dict]:
        """只给出可核对的候选。即使只有一个同名联系人，也不擅自绑定。"""
        rows = self.db.execute(
            """SELECT DISTINCT claim_id,revision,subject_id,subject_name,predicate,object_id,object_name
               FROM graph_visible_evidence WHERE account_wxid=? AND state='pending'
               AND claim_id>? ORDER BY claim_id LIMIT ?""",
            (self.account, after_id, self._limit(limit)),
        ).fetchall()
        if not rows:
            return []
        directory = AliasDirectory(self.db, self.account)
        return [{**dict(row), "candidate_ids": [
            node_id for node_id in directory.candidates(row["object_name"]) if node_id != row["subject_id"]
        ]} for row in rows]
