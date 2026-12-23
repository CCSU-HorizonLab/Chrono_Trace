"""读取时聚合可见事实。原文仅在显式回查时返回，不拼进回复。"""

from __future__ import annotations

import json
import sqlite3
import time
from functools import wraps

from ..wechat.content_codec import decode_message_content
from .behavior import behavior_overview, compare_behavior, example
from .cards import card_history
from .feedback import feedback_summary
from .handoff import duty_ends, handoff_people, matched_handoffs
from .identity import AliasDirectory, normalize_label
from .periods import relationship_periods


_PERSON_FIELDS = """
    n.id AS node_id,coalesce(nullif(trim(c.display_name),''),n.display_name) AS display_name,
    n.source_key,n.conversation_id,
    EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id=n.conversation_id
            AND m.timestamp<=:at) AS has_chat
"""


def _read_snapshot(operation):
    """同一次查询中的身份、配对和证据共用读快照。嵌套时保留调用方事务。"""
    @wraps(operation)
    def read(self, *args, **kwargs):
        self.db.execute("SAVEPOINT graph_read")
        try:
            return operation(self, *args, **kwargs)
        finally:
            self.db.execute("RELEASE graph_read")
    return read


def _person(row):
    # 只有本人或有私聊记录的人能进入独立分析。账号键和用于搜索的别名不返回前端。
    if row["source_key"] == "self":
        kind = "self"
    elif row["conversation_id"] is not None:
        kind = "private"
    else:
        kind = "card" if row["source_key"].startswith("wx:") else "mention"
    return {"node_id": row["node_id"], "display_name": row["display_name"],
            "identity_kind": kind, "conversation_id": row["conversation_id"],
            "can_analyze": kind == "self" or bool(row["has_chat"])}


class GraphQueries:
    db: sqlite3.Connection
    account: str

    @staticmethod
    def _limit(value, maximum=100):
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError(f"每批数量应在 1 到 {maximum} 之间")
        return value

    @staticmethod
    def _time(as_of):
        if as_of is None:
            return int(time.time())
        if type(as_of) is not int or not 0 <= as_of < 2**63 - 1:
            raise ValueError("截止时间无效")
        return as_of

    def _visible_node(self, node_id, kind=None):
        if type(node_id) is not int or not 0 < node_id < 2**63:
            raise ValueError("节点编号无效")
        row = self.db.execute(
            "SELECT * FROM graph_visible_node WHERE account_wxid=? AND id=?",
            (self.account, node_id),
        ).fetchone()
        if not row or (kind and row["kind"] != kind):
            raise ValueError("节点不存在、类型不匹配或当前不可见")
        return row

    def people(self, query: str = "", after_id: int = 0, limit: int = 30, as_of: int | None = None) -> dict:
        """按节点 ID 逐页返回有来源的人物。只待确认的提及留在待确认列表。"""
        if not isinstance(query, str) or len(query) > 100:
            raise ValueError("搜索词应为不超过 100 字的文本")
        if type(after_id) is not int or not 0 <= after_id < 2**63:
            raise ValueError("人物列表游标无效")
        self._limit(limit)
        needle = normalize_label(query)
        # 先按主语、宾语索引取主张，再核对可见性。直接关联视图会为每个提及重扫全账号证据。
        rows = self.db.execute(
            f"""SELECT {_PERSON_FIELDS},c.nickname,c.remark,p.alias,
                       p.nickname AS contact_nickname,p.remark AS contact_remark
                FROM graph_visible_node n
                LEFT JOIN conversations c ON c.id=n.conversation_id AND c.account_wxid=n.account_wxid
                LEFT JOIN contacts p ON p.account_wxid=c.account_wxid AND p.username=c.username
                    AND p.is_deleted=0 AND p.contact_type IN ('friend','stranger')
                WHERE n.account_wxid=:account AND n.kind='person' AND n.id>:after
                  AND (n.source_key='self' OR has_chat
                    OR EXISTS (SELECT 1 FROM (
                                  SELECT id FROM graph_claim WHERE account_wxid=:account
                                    AND subject_id=n.id AND state='active'
                                  UNION ALL
                                  SELECT id FROM graph_claim WHERE account_wxid=:account
                                    AND object_id=n.id AND state='active'
                               ) g WHERE EXISTS (SELECT 1 FROM graph_visible_evidence e
                                  WHERE e.account_wxid=:account AND e.claim_id=g.id AND e.message_time<=:at)))
                ORDER BY n.id""",
            {"account": self.account, "after": after_id, "at": self._time(as_of)},
        )
        page = []
        labels = ("display_name", "nickname", "remark", "alias", "contact_nickname", "contact_remark")
        for row in rows:
            if needle and not any(needle in normalize_label(row[k]) for k in labels if isinstance(row[k], str)):
                continue
            if len(page) == limit:
                return {"people": page, "next_after_id": page[-1]["node_id"]}
            page.append(_person(row))
        return {"people": page, "next_after_id": None}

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

    @_read_snapshot
    def overview(self, focus_id: int | None = None, as_of: int | None = None,
                 limit: int = 12, offset: int = 0) -> dict:
        """只展开焦点的一跳及共同事件，不对多人活动做全图两两投影。"""
        if type(offset) is not int or not 0 <= offset < 2**63:
            raise ValueError("分页位置无效")
        when = self._time(as_of)
        self._limit(limit)
        if focus_id is None:
            focus = self.db.execute(
                """SELECT id,source_key FROM graph_visible_node
                   WHERE account_wxid=? AND kind='person' AND source_key='self'""", (self.account,),
            ).fetchone()
            if not focus:
                return {"focus_id": None, "edges": [], "next_offset": None}
            focus_id = focus["id"]
        else:
            focus = self._visible_node(focus_id, "person")
        args = {"account": self.account, "focus": focus_id, "at": when,
                "count": limit + 1, "offset": offset}
        # 私聊本身只是导航项，不构成朋友关系，不计入额外关系数。
        projection, extra = self._event_projection(focus_id, when, overview=True)
        rows = self.db.execute(
            f"""WITH {projection}, endings AS MATERIALIZED (
                 SELECT e.conversation_id,r.relation,max(e.message_time) AS ended
                 FROM graph_relation_signal r JOIN graph_visible_evidence e
                   ON e.account_wxid=r.account_wxid AND e.claim_id=r.claim_id AND e.message_id=r.message_id
                 WHERE r.account_wxid=:account AND r.action='end' AND e.state='active'
                   AND (e.subject_id=:focus OR e.object_id=:focus) AND e.message_time<=:at
                 GROUP BY e.conversation_id,r.relation
               ), links AS (
                 SELECT CASE WHEN e.subject_id=:focus THEN e.object_id ELSE e.subject_id END AS peer,
                        e.predicate AS label, e.message_time AS ts, 2 AS priority
                 FROM graph_visible_evidence e
                 LEFT JOIN graph_relation_signal r ON r.account_wxid=e.account_wxid AND r.claim_id=e.claim_id
                   AND r.message_id=e.message_id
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
               SELECT {_PERSON_FIELDS},r.label,max(0,r.kinds-1) AS additional_types,
                      CASE r.priority WHEN 2 THEN 'direct' WHEN 1 THEN 'shared' ELSE 'conversation' END AS basis
               FROM ranked r JOIN graph_visible_node n ON n.id=r.peer AND n.account_wxid=:account
               LEFT JOIN conversations c ON c.id=n.conversation_id AND c.account_wxid=n.account_wxid
               WHERE pos=1 ORDER BY r.priority DESC,r.latest DESC,r.peer LIMIT :count OFFSET :offset""",
            {**args, **extra, "self": focus["source_key"] == "self"},
        ).fetchall()
        edges = [{**_person(r), "label": r["label"], "additional_types": r["additional_types"],
                  "basis": r["basis"]} for r in rows[:limit]]
        return {"focus_id": focus_id, "edges": edges,
                "next_offset": offset + limit if len(rows) > limit else None}

    @_read_snapshot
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
        when = self._time(as_of)
        projection, extra = self._event_projection(left_id, when)
        # 两人各有上千件独立事件时，逐条回查另一方会反复扫描。先一次性求出共同事件集合。
        rows = [dict(row) for row in self.db.execute(
            f"""WITH {projection}, shared AS (
                   SELECT shared_id FROM projected
                   WHERE :right IS NOT NULL AND account_wxid=:account AND state='active'
                     AND message_time<=:at AND object_kind<>'person' AND subject_id IN (:left,:right)
                   GROUP BY shared_id HAVING min(subject_id)<>max(subject_id)
               )
               SELECT claim_id,subject_id,subject_name,predicate,shared_id AS object_id,object_name,object_kind,
                      speaker_id,valid_from,valid_to,revision,COUNT(*) AS evidence_count,
                      min(message_time) AS first_seen,max(message_time) AS last_seen
               FROM projected g
               WHERE account_wxid=:account AND state='active' AND message_time<=:at
               AND ((:right IS NULL AND (subject_id=:left OR object_id=:left))
                 OR (subject_id=:left AND object_id=:right) OR (subject_id=:right AND object_id=:left)
                 OR (object_kind<>'person' AND subject_id IN (:left,:right) AND :right IS NOT NULL
                     AND shared_id IN (SELECT shared_id FROM shared)))
               GROUP BY claim_id HAVING (max(message_time),claim_id)<(:ts,:key)
               ORDER BY last_seen DESC,claim_id DESC LIMIT :count""",
            {**extra, "account": self.account, "left": left_id, "right": right_id,
             "ts": ts, "key": key, "at": when, "count": self._limit(limit)},
        )]
        receipts = [r["claim_id"] for r in rows if r["predicate"].startswith("接收并负责")]
        endings = duty_ends(self.db, self.account, receipts, when)
        for row in rows:
            if row["claim_id"] in endings:
                row["duty_end"] = endings[row["claim_id"]]
        return rows

    @_read_snapshot
    def card_history(self, person_id: int, role: str = "card", direction: str = "all",
                     as_of: int | None = None, limit: int = 30, before: list | None = None) -> dict:
        person = self._visible_node(person_id, "person")
        return card_history(self.db, self.account, person, role, direction, self._time(as_of),
                            self._limit(limit), before)

    @_read_snapshot
    def periods(self, conversation_id: int, as_of: int | None = None,
                limit: int = 30, before: list | None = None) -> dict:
        return relationship_periods(self.db, self.account, conversation_id, self._time(as_of),
                                    self._limit(limit), before)

    @_read_snapshot
    def behavior_overview(self, conversation_id: int, as_of: int | None = None) -> dict:
        return behavior_overview(self.db, self.account, conversation_id, self._time(as_of))

    @_read_snapshot
    def behavior(self, conversation_id: int, scene: str = "general", as_of: int | None = None) -> dict:
        return compare_behavior(self.db, self.account, conversation_id, scene, self._time(as_of))

    @_read_snapshot
    def behavior_example(self, conversation_id: int, incoming_id: int, message_id: int,
                         as_of: int | None = None) -> dict | None:
        return example(self.db, self.account, conversation_id, incoming_id, message_id, self._time(as_of))

    @_read_snapshot
    def feedback(self, conversation_id: int, as_of: int | None = None, limit: int = 100) -> dict:
        return feedback_summary(self.db, self.account, conversation_id, self._time(as_of), self._limit(limit, 500))

    def corrections(self, limit: int = 30, before: list | None = None, claim_id: int | None = None) -> dict:
        """仅返回本人可恢复的修订摘要。否认项仍不开放原文和普通查询。"""
        self._limit(limit)
        if ((claim_id is not None and (type(claim_id) is not int or not 0 < claim_id < 2**63))
                or (before is not None and (not isinstance(before, (tuple, list)) or len(before) != 3
                    or any(type(i) is not int or not 0 <= i < 2**63 for i in before)))):
            raise ValueError("纠错记录或分页位置无效")
        recorded_at, key, version = before or (2**63 - 1,) * 3
        rows = self.db.execute(
            """SELECT claim_id,recorded_at,subject_id,subject_name,predicate,object_kind,
                      revision,state,object_id,object_name,target_revision,target_state,target_id,target_name
               FROM graph_restorable_revision
               WHERE account_wxid=? AND (? IS NULL OR claim_id=?)
                 AND (recorded_at,claim_id,target_revision)<(?,?,?)
               ORDER BY recorded_at DESC,claim_id DESC,target_revision DESC LIMIT ?""",
            (self.account, claim_id, claim_id, recorded_at, key, version, limit + 1),
        ).fetchall()
        items = [dict(r) for r in rows[:limit]]
        next_before = ([items[-1][k] for k in ("recorded_at", "claim_id", "target_revision")]
                       if len(rows) > limit else None)
        return {"corrections": items, "next_before": next_before}

    def evidence(self, claim_id: int, limit: int = 20, before_id: int | None = None,
                 message_id: int | None = None, as_of: int | None = None) -> list[dict]:
        rows = self.db.execute(
            """SELECT e.message_id,e.conversation_id,e.message_time,e.speaker_id,
                      CASE WHEN m.message_type=42 THEN '[名片]' ELSE m.content END AS content,
                      a.id AS prefix_id,a.timestamp AS prefix_time,a.content AS prefix_content
               FROM graph_visible_evidence e JOIN messages m ON m.id=e.message_id
               LEFT JOIN graph_statement_context f ON f.account_wxid=e.account_wxid
                    AND f.claim_id=e.claim_id AND f.message_id=e.message_id
               LEFT JOIN messages a ON a.id=f.prefix_id AND a.conversation_id=e.conversation_id
               WHERE e.account_wxid=? AND e.claim_id=? AND (? IS NULL OR e.message_id<?)
                 AND (? IS NULL OR e.message_id=?) AND e.message_time<=?
               ORDER BY e.message_id DESC LIMIT ?""",
            (self.account, claim_id, before_id, before_id, message_id, message_id, self._time(as_of), self._limit(limit)),
        )
        items = []
        for row in rows:
            item = {k: row[k] for k in ("message_id", "conversation_id", "message_time", "speaker_id")}
            item["content"] = decode_message_content(row["content"], 1, max_output_bytes=65536)
            if row["prefix_id"] is not None:
                item["prefix"] = {"message_id": row["prefix_id"], "message_time": row["prefix_time"],
                                  "content": decode_message_content(row["prefix_content"], 1, max_output_bytes=320)}
            items.append(item)
        return items

    @_read_snapshot
    def handoff_people(self, after_id: int = 0, limit: int = 30, claim_id: int | None = None) -> list[dict]:
        return handoff_people(self.db, self.account, after_id=after_id, limit=self._limit(limit), claim_id=claim_id)

    @_read_snapshot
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
