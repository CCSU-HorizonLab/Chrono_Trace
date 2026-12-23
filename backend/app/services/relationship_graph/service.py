"""以当前账号和可见私聊为边界的图谱写入、纠错与分批构建。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

from ...db.connection import get_db, write_transaction
from ..wechat.contact_filters import is_excluded_contact_username
from . import extract
from .fragments import join_fragments
from .handoff import parse_handoff, save_signal
from .identity import contact_card
from .queries import GraphQueries
from .sources import short_text


class RelationshipGraph(GraphQueries):
    def __init__(self, account_wxid: str, db: sqlite3.Connection | None = None):
        self.account = (account_wxid or "").strip()
        if not self.account:
            raise ValueError("请先选择微信账号")
        self.db = db if db is not None else get_db()

    def _node(self, kind, key, name, conversation_id=None):
        if kind not in {"person", "event", "organization"} or not key or not name.strip():
            raise ValueError("无效的图谱实体")
        # 避免无新消息的轮询也因 INSERT 冲突推进 sqlite_sequence、触发磁盘写入。
        existing = self.db.execute(
            "SELECT id,display_name,conversation_id FROM graph_node WHERE account_wxid=? AND kind=? AND source_key=?",
            (self.account, kind, key),
        ).fetchone()
        if existing:
            if conversation_id is not None and (existing["display_name"] != name.strip()
                                                or existing["conversation_id"] != conversation_id):
                self.db.execute(
                    "UPDATE graph_node SET display_name=?,conversation_id=? WHERE id=? AND account_wxid=?",
                    (name.strip(), conversation_id, existing["id"], self.account),
                )
            return existing["id"]
        return self.db.execute(
            """INSERT INTO graph_node(account_wxid,kind,source_key,display_name,conversation_id)
               VALUES (?,?,?,?,?)""", (self.account, kind, key, name.strip(), conversation_id),
        ).lastrowid

    def _participants(self, conversation_id):
        row = self.db.execute(
            """SELECT username,display_name FROM conversations
               WHERE account_wxid=? AND id=? AND platform='wechat'
                 AND conversation_type='private' AND is_deleted=0""",
            (self.account, conversation_id),
        ).fetchone()
        if not row or is_excluded_contact_username(row["username"]) or row["username"] == self.account:
            raise ValueError("请指定当前账号下的有效私聊")
        owner = self._node("person", "self", "我")
        peer = self._node("person", "wx:" + row["username"], row["display_name"] or row["username"], conversation_id)
        return owner, peer

    def _record_card(self, row, owner, peer) -> bool:
        card = contact_card(row["content"])
        if not card or card.username == self.account:
            return False
        conversation = self.db.execute(
            """SELECT id,is_deleted,conversation_type FROM conversations
               WHERE account_wxid=? AND username=? AND platform='wechat'""",
            (self.account, card.username),
        ).fetchone()
        if conversation:
            if conversation["is_deleted"] or conversation["conversation_type"] != "private":
                return False
            _, target = self._participants(conversation["id"])
        else:
            target = self._node("person", "wx:" + card.username, card.nickname)
        if peer == target:
            return False
        # 只描述名片流转。它不能证明两人已添加好友或线下见面。
        self._write(row["id"], peer, "收到名片" if row["is_sender"] else "转发名片",
                    target, owner if row["is_sender"] else peer, None, None, False)
        return True

    def _write(self, message_id, subject, predicate, target, speaker, start, end, pending, *,
               transition=False, prefix_id=None):
        # 原始稳定键不随用户纠错变化。相同来源重跑既不会复活否认项，也不会撤销改绑。
        identity = [subject, predicate, target, speaker, start, end]
        if transition:
            identity.append(message_id)  # 重新开始和再次结束可独立纠错
        key = json.dumps(identity, ensure_ascii=False)
        self.db.execute(
            """INSERT INTO graph_claim(account_wxid,identity_key,subject_id,predicate,object_id,
                       speaker_id,valid_from,valid_to,state) VALUES (?,?,?,?,?,?,?,?,?)
               ON CONFLICT(account_wxid,identity_key) DO NOTHING""",
            (self.account, key, subject, predicate, target, speaker, start, end,
             "pending" if pending else "active"),
        )
        claim = self.db.execute(
            "SELECT id FROM graph_claim WHERE account_wxid=? AND identity_key=?",
            (self.account, key),
        ).fetchone()[0]
        self.db.execute(
            """INSERT INTO graph_evidence(account_wxid,claim_id,message_id) VALUES (?,?,?)
               ON CONFLICT DO NOTHING""",
            (self.account, claim, message_id),
        )
        if prefix_id is not None:
            self.db.execute(
                """INSERT INTO graph_statement_context(account_wxid,claim_id,message_id,prefix_id)
                   VALUES (?,?,?,?) ON CONFLICT DO NOTHING""", (self.account, claim, message_id, prefix_id),
            )
        return claim

    def record(self, message_id: int, predicate: str, *, subject_id: int | None = None,
               object_id: int | None = None, kind: str = "person", key: str = "",
               name: str = "", valid_from: int | None = None, valid_to: int | None = None) -> int:
        """受信抽取器入口。相同事件由调用方提供稳定键；仅同名不能共用一个键。"""
        if not predicate.strip() or (valid_from is not None and valid_to is not None and valid_from >= valid_to):
            raise ValueError("关系名称或有效区间无效")
        with write_transaction(self.db):
            source = self.db.execute(
                """SELECT m.conversation_id,m.is_sender FROM messages m JOIN conversations c
                   ON c.id=m.conversation_id WHERE m.id=? AND c.account_wxid=?""",
                (message_id, self.account),
            ).fetchone()
            if not source:
                raise ValueError("来源消息不可用")
            owner, peer = self._participants(source["conversation_id"])
            speaker = owner if source["is_sender"] else peer
            subject = speaker if subject_id is None else self._visible_node(subject_id, "person")["id"]
            if object_id is None:
                if not key.strip():
                    raise ValueError("缺少实体来源标识")
                target = self._node(kind, "external:" + key.strip(), name)
            else:
                target = self._visible_node(object_id)["id"]
            if subject == target:
                raise ValueError("关系两端不能是同一节点")
            return self._write(message_id, subject, predicate.strip(), target, speaker,
                               valid_from, valid_to, False)

    def pending_conversations(self) -> list[int]:
        """一次查询取待处理私聊，避免后台每处理一批就重新遍历所有联系人。"""
        candidates = self.db.execute(
            """SELECT c.id,c.username FROM conversations c
               LEFT JOIN graph_checkpoint p ON p.conversation_id=c.id
                   AND p.account_wxid=c.account_wxid AND p.version=?
               WHERE c.account_wxid=? AND c.is_deleted=0 AND c.platform='wechat'
                   AND c.conversation_type='private' AND c.username<>c.account_wxid
                   AND EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id=c.id
                               AND m.id>coalesce(p.last_message_id,0) AND m.message_type IN (1,42))
               ORDER BY c.updated_at DESC,c.id""",
            (extract.VERSION, self.account),
        )
        with closing(candidates):
            return [r["id"] for r in candidates if not is_excluded_contact_username(r["username"])]

    def build_next(self, limit: int = 200) -> dict:
        """账号级调度入口。调用一次最多做一批，由调用方决定何时让出资源或继续。"""
        self._limit(limit, 500)
        conversations = self.pending_conversations()
        if not conversations:
            return {"idle": True, "processed": 0}
        cid = conversations[0]
        return {"idle": False, "conversation_id": cid, **self.build_batch(cid, limit)}

    def build_batch(self, conversation_id: int, limit: int = 200) -> dict:
        """单次只处理一批，进度与结果原子提交。按入库 ID 扫描，兼容补导早期消息。"""
        limit = self._limit(limit, 500)
        with write_transaction(self.db):
            owner, peer = self._participants(conversation_id)
            checkpoint = self.db.execute(
                """SELECT last_message_id FROM graph_checkpoint
                   WHERE conversation_id=? AND account_wxid=? AND version=?""",
                (conversation_id, self.account, extract.VERSION),
            ).fetchone()
            cursor = checkpoint[0] if checkpoint else 0
            rows = self.db.execute(
                """SELECT id,is_sender,message_type,timestamp,
                          CASE WHEN length(CAST(content AS BLOB)) <=
                                    CASE message_type WHEN 42 THEN 65536 ELSE 4096 END
                               THEN content END AS content
                   FROM messages WHERE conversation_id=? AND id>? AND message_type IN (1,42)
                   ORDER BY id LIMIT ?""",
                (conversation_id, cursor, limit + 1),
            ).fetchall()
            matched = 0
            for row in rows[:limit]:
                cursor = row["id"]
                if row["message_type"] == 42:
                    matched += self._record_card(row, owner, peer)
                    continue
                # 本轮只在私聊对方的第一人称自述间核对交接，不能把本人的转述当成对方确认。
                text = short_text(row["content"])
                if not text:
                    continue
                signal = None if row["is_sender"] else parse_handoff(text)
                fact = (extract.Statement(signal.role, "event", signal.item)
                        if signal else extract.extract(text))
                prefix = None
                if fact is None:
                    parts = join_fragments(self.db, conversation_id, row, text)
                    if not parts:
                        continue
                    prefix, fact, signal = parts
                speaker, other = (owner, peer) if row["is_sender"] else (peer, owner)
                # 没有跨消息身份依据时，每次提及独立建节点。重名人物不自动合并。
                source = f"{prefix}+{cursor}" if prefix is not None else str(cursor)
                target = (self._node(fact.kind, f"source:{source}:{fact.label}", fact.label)
                          if fact.label else other)
                predicate = "结束" + fact.predicate if fact.change == "end" else fact.predicate
                claim = self._write(cursor, speaker, predicate, target, speaker, None, None,
                                    pending=fact.kind == "person" and bool(fact.label),
                                    transition=fact.change in ("start", "end"), prefix_id=prefix)
                if fact.change:
                    self.db.execute(
                        """INSERT INTO graph_relation_signal(account_wxid,claim_id,message_id,relation,action)
                           VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING""",
                        (self.account, claim, cursor, fact.predicate, fact.change),
                    )
                if signal:
                    save_signal(self.db, self.account, claim, cursor, speaker, signal)
                matched += 1
            if rows or not checkpoint:
                self.db.execute(
                    """INSERT INTO graph_checkpoint(conversation_id,account_wxid,last_message_id,version)
                       VALUES (?,?,?,?) ON CONFLICT(conversation_id) DO UPDATE SET
                       last_message_id=excluded.last_message_id, version=excluded.version,
                       account_wxid=excluded.account_wxid""",
                    (conversation_id, self.account, cursor, extract.VERSION),
                )
            return {"owner_id": owner, "peer_id": peer, "processed": min(limit, len(rows)),
                    "matched": matched, "has_more": len(rows) > limit, "last_message_id": cursor}

    def correct(self, claim_id: int, expected_revision: int, *, object_id: int | None = None,
                reject: bool = False) -> dict:
        """确认原指向、改绑或否认。修改的是一条主张，不全局合并同名人物。"""
        if (type(reject) is not bool or (reject and object_id is not None)
                or any(type(i) is not int or not 0 < i < 2**63 for i in (claim_id, expected_revision))):
            raise ValueError("纠错参数冲突")
        with write_transaction(self.db):
            row = self.db.execute(
                """SELECT claim_id,subject_id,object_id,object_kind,revision,state FROM graph_visible_evidence
                   WHERE account_wxid=? AND claim_id=? LIMIT 1""",
                (self.account, claim_id),
            ).fetchone()
            if not row or row["revision"] != expected_revision:
                raise ValueError("关系已变化或不可用，请刷新")
            target = row["object_id"] if object_id is None else self._visible_node(object_id, row["object_kind"])["id"]
            return self._revise(row, target, "rejected" if reject else "active")

    def restore(self, claim_id: int, expected_revision: int, target_revision: int) -> dict:
        """恢复指定版本的状态和指向。保留后续修订，旧客户端不能用旧版本覆盖新选择。"""
        if (any(type(i) is not int or not 0 < i < 2**63 for i in (claim_id, expected_revision, target_revision))
                or target_revision >= expected_revision):
            raise ValueError("恢复版本无效")
        with write_transaction(self.db):
            row = self.db.execute(
                """SELECT * FROM graph_restorable_revision
                   WHERE account_wxid=? AND claim_id=? AND revision=? AND target_revision=?""",
                (self.account, claim_id, expected_revision, target_revision),
            ).fetchone()
            if not row:
                raise ValueError("关系已变化或不可用，请刷新")
            return self._revise(row, row["target_id"], row["target_state"])

    def _revise(self, row, target, state):
        claim_id, revision = row["claim_id"], row["revision"]
        if target != row["object_id"] and self.db.execute(
            "SELECT 1 FROM graph_relation_signal WHERE account_wxid=? AND claim_id=? LIMIT 1",
            (self.account, claim_id),
        ).fetchone():
            raise ValueError("双方直接陈述不能改指第三人，可否认这条记录")
        if row["subject_id"] == target:
            raise ValueError("关系两端不能是同一节点")
        if (target, state) != (row["object_id"], row["state"]):
            self.db.execute(
                """INSERT INTO graph_revision(account_wxid,claim_id,revision,previous_object_id,previous_state)
                   VALUES (?,?,?,?,?)""",
                (self.account, claim_id, revision, row["object_id"], row["state"]),
            )
            self.db.execute(
                """UPDATE graph_claim SET object_id=?,state=?,revision=revision+1
                   WHERE account_wxid=? AND id=?""", (target, state, self.account, claim_id),
            )
            revision += 1
        return {"claim_id": claim_id, "revision": revision, "state": state}

    def resolve_handoff(self, claim_id: int, expected_revision: int, person_id: int | None = None) -> dict:
        """只确认这一条交接中提及的对象。传空表示撤销人工绑定，恢复自动判断。"""
        if (type(claim_id) is not int or type(expected_revision) is not int or expected_revision < 0
                or (person_id is not None and type(person_id) is not int)):
            raise ValueError("交接纠错参数无效")
        with write_transaction(self.db):
            people = self.handoff_people(claim_id=claim_id)
            if not people or people[0]["binding_revision"] != expected_revision:
                raise ValueError("交接记录已变化或不可用，请刷新")
            row = people[0]
            if person_id is not None and person_id not in row["candidate_ids"]:
                raise ValueError("请选择当前账号下与原文称呼匹配的私聊人物")
            mode = "auto" if person_id is None else "confirmed"
            revision = expected_revision
            if (mode, person_id) != (row["binding_mode"], row["bound_id"]):
                revision += 1
                self.db.execute(
                    """INSERT INTO graph_handoff_resolution(account_wxid,claim_id,revision,mode,person_id)
                       VALUES (?,?,?,?,?)""", (self.account, claim_id, revision, mode, person_id),
                )
            return {"claim_id": claim_id, "binding_revision": revision, "binding_mode": mode, "bound_id": person_id}
