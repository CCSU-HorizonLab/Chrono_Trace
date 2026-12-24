"""独立验收会话。只把必要的私聊字段读入内存，图谱和更正从不写回应用。"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from app.db.connection import DatabaseConnection, write_transaction
from app.services.relationship_graph import RelationshipGraph
from app.services.relationship_graph.retrieval import (
    card_question, card_reference, handoff_reference, is_handoff_question, relation_reference,
    relationship_question,
)
from app.services.wechat.account_settings import get_active_wechat_account_wxid
from app.services.wechat.contact_filters import is_excluded_contact_username


def _sample(db, at):
    # 只造输入消息。关系、交接、名片方向和回答来源全部交给正式服务计算。
    names = ("林夏", "周宁", "陈青", "苏禾", "江屿", "许言", "唐棠")
    db.executemany(
        """INSERT INTO conversations(id,account_wxid,username,display_name,created_at,updated_at)
           VALUES (?,'demo',?,?,1,?)""",
        [(i, f"demo_{i}", name, at-i) for i, name in enumerate(names, 1)],
    )
    events = [
        (1, 85, "我们俩是同学。"), (2, 77, "咱俩是同事。"), (3, 71, "咱俩开始合租了。"),
        (4, 68, "咱俩是朋友。"), (5, 65, "我们俩是队友。"), (6, 60, "我加入了摄影社团。"),
        (7, 55, "咱俩是邻居。"), (1, 47, "我们俩是朋友。"), (3, 36, "咱俩结束合租了。"),
        (1, 30, "我加入了山海工作室。"), (5, 28, "我负责毕业展布置。"),
        (2, 22, "我负责海报设计。"), (1, 18, "我负责毕业展策划。"),
        (4, 16, "我负责活动摄影。"), (7, 13, "我们俩是朋友。"),
        (3, 10, "我们俩是朋友。"), (6, 8, "咱俩是同学。"),
        (1, 3, "展板源文件我交给周宁了。"), (2, 2, "收到林夏的源文件了，展板改稿找我。"),
    ]
    for cid, days, text in events:
        _insert(db, cid, False, at-days*86400, text)
    for cid, target, mine, days in [(3, 1, True, 11), (4, 1, False, 9), (1, 5, True, 6), (1, 7, False, 5)]:
        xml = f'<msg username="demo_{target}" nickname="{names[target-1]}"/>'
        _insert(db, cid, mine, at-days*86400, xml.encode(), 42)
    return "demo"


def _insert(db, cid, mine, ts, content, kind=1):
    return db.execute(
        """INSERT INTO messages(conversation_id,talker,is_sender,message_type,content,timestamp,created_at)
           SELECT id,username,?,?,?,?,1 FROM conversations WHERE id=?""",
        (mine, kind, content, ts, cid),
    ).lastrowid


def _copy_private(db, directory):
    settings = json.loads((directory / "settings.json").read_text(encoding="utf-8-sig"))
    selected = str(settings.get("wechat_active_account_wxid") or settings.get("wechat_user_wxid") or "").strip()
    account = get_active_wechat_account_wxid(settings)
    if not account or (selected and selected != account) or (
            not selected and len(settings.get("wechat_accounts", [])) > 1):
        raise ValueError("请先在应用中选择微信账号")
    uri = (directory / "chrono_trace.db").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as src:
        src.execute("PRAGMA query_only=ON")
        src.execute("BEGIN")
        # 仅保留隐藏会话的身份占位，防止其他私聊中的名片把隐藏人物重新引入。
        db.executemany(
            """INSERT INTO conversations(id,account_wxid,username,display_name,is_deleted,created_at,updated_at)
               VALUES (?,?,?,'',1,1,1)""",
            src.execute("""SELECT id,account_wxid,username FROM conversations WHERE account_wxid=?
                           AND platform='wechat' AND (is_deleted<>0 OR conversation_type<>'private')""",
                        (account,)),
        )
        chats = src.execute(
            """SELECT id,account_wxid,username,display_name,remark,nickname,created_at,updated_at
               FROM conversations WHERE account_wxid=? AND platform='wechat' AND conversation_type='private'
               AND is_deleted=0 AND username<>account_wxid ORDER BY updated_at DESC""", (account,),
        )
        for row in chats:
            if is_excluded_contact_username(row[2]):
                continue
            db.execute("""INSERT INTO conversations
                (id,account_wxid,username,display_name,remark,nickname,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?)""", row)
            # 留下非文本的时间与类型，避免跨媒体错误拼接。媒体本体及路径不进入副本。
            db.executemany(
                """INSERT INTO messages(id,conversation_id,talker,is_sender,message_type,content,timestamp,created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                src.execute("""SELECT id,conversation_id,talker,is_sender,message_type,
                    CASE WHEN message_type IN (1,42) AND length(CAST(content AS BLOB))<=65536
                         THEN content END,timestamp,created_at FROM messages WHERE conversation_id=?""", (row[0],)),
            )
        db.executemany(
            "INSERT INTO contacts(account_wxid,username,nickname,remark,alias,contact_type) VALUES (?,?,?,?,?,?)",
            src.execute("""SELECT account_wxid,username,nickname,remark,alias,contact_type FROM contacts
                           WHERE account_wxid=? AND is_deleted=0 AND contact_type IN ('friend','stranger')""",
                        (account,)),
        )
        # 旧数据库可能尚无图谱表。已被否认或人工改绑的记录不能按原指向重新推断。
        if src.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='graph_claim'").fetchone():
            suppressed = src.execute(
                """SELECT e.message_id FROM graph_evidence e JOIN graph_claim g
                   ON g.id=e.claim_id AND g.account_wxid=e.account_wxid
                   LEFT JOIN graph_revision r ON r.account_wxid=g.account_wxid AND r.claim_id=g.id AND r.revision=1
                   WHERE g.account_wxid=? AND (g.state='rejected' OR r.previous_object_id<>g.object_id)""", (account,),
            )
            db.executemany("UPDATE messages SET content=NULL WHERE id=?", suppressed)
    return account


class Lab:
    def __init__(self, directory: Path | None = None):
        self.local = directory is not None
        self.db = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA temp_store=MEMORY")
        self.db.executescript(DatabaseConnection._load_schema_sql())
        self.at = int(time.time())
        with write_transaction(self.db):
            account = _copy_private(self.db, directory) if self.local else _sample(self.db, self.at)
        self.graph = RelationshipGraph(account, self.db)
        for cid in self.graph.pending_conversations():
            while self.graph.build_batch(cid, 500)["has_more"]:
                pass
        if self.local and not self.graph.people(limit=1)["people"]:
            self.db.close()
            raise ValueError("当前账号没有可建图的私聊")

    def _chat(self, person):
        row = self.graph._visible_node(person, "person")
        if not row["conversation_id"]:
            raise ValueError("请选择有私聊的联系人")
        return row["conversation_id"]

    def _people(self, data):
        # 先对全部有效证据按人物统计，再分页。不能只在第一页里寻找命中者。
        counts = dict(self.db.execute(
            """WITH visible AS (
                 SELECT subject_id,object_id,object_kind,claim_id FROM graph_visible_evidence
                 WHERE account_wxid=? AND state='active' AND message_time<=?
               ), participants AS (
                 SELECT subject_id AS person,claim_id FROM visible UNION
                 SELECT object_id,claim_id FROM visible WHERE object_kind='person'
               ) SELECT person,count(*) FROM participants GROUP BY person""",
            (self.graph.account, self.at),
        ))
        only = data.get("only")
        if only is None:
            only = self.local and bool(counts)
        after = data.get("after", 0)
        people = []
        while True:
            page = self.graph.people(data.get("query", ""), after, 100, self.at)
            for p in page["people"]:
                count = counts.get(p["node_id"], 0)
                if count or not only:
                    people.append(dict(p, claims=count))
            after = page["next_after_id"]
            if not after or len(people) > 50:
                break
        return {"people": people[:50], "next_after_id": people[49]["node_id"] if len(people) > 50 else None,
                "local": self.local, "at": self.at, "only": only}

    def _evidence(self, claim, mid=None, before=None):
        if any(v is not None and (type(v) is not int or not 0 < v < 2**63) for v in (mid, before)):
            raise ValueError("消息编号无效")
        records = self.graph.evidence(claim, message_id=mid, before_id=before, limit=10, as_of=self.at)
        for row in records:
            name = self.db.execute("SELECT display_name FROM conversations WHERE id=?",
                                   (row["conversation_id"],)).fetchone()[0]
            row["chat"] = name
            row["speaker"] = self.graph._visible_node(row["speaker_id"])["display_name"]
        return records

    def _preview(self, person, question):
        cid = self._chat(person)
        if not isinstance(question, str) or not 0 < len(question.strip()) <= 200:
            raise ValueError("请输入 1 到 200 字的问题")
        intent = card_question(question)
        if intent:
            lookup = card_reference
        elif relationship_question(question):
            lookup = relation_reference
        elif is_handoff_question(question):
            lookup = handoff_reference
        else:
            return {"state": "unsupported"}
        ref = lookup(self.db, self.graph.account, cid, question, self.at)
        if not ref:
            if intent:
                role, direction, _ = intent
                history = self.graph.card_history(person, role, direction, as_of=self.at, limit=1)
                if history["complete"] and history["entries"]:
                    # 本机验收只给回查位置。不能将未通过检查的人名重新拼入候选参考。
                    item = history["entries"][0]
                    return {"state": "withheld", "claim": item["claim_id"], "mid": item["message_id"]}
            return {"state": "unverified"}
        sources = []
        for claim, mid in zip(ref.claim_ids, ref.message_ids):
            evidence = self._evidence(claim, mid)
            if not evidence:
                return {"state": "unverified"}
            revision = self.db.execute("SELECT revision FROM graph_claim WHERE account_wxid=? AND id=?",
                                       (self.graph.account, claim)).fetchone()[0]
            sources.append(dict(claim_id=claim, revision=revision, **evidence[0]))
        return {"state": "found", "text": ref.text, "kind": ref.kind, "sources": sources}

    def call(self, action, data):
        g = self.graph
        if action == "people":
            return self._people(data)
        if action == "view":
            person = data["person"]
            overview = g.overview(person, self.at, 6, data.get("offset", 0))
            timeline = g.timeline(person, data.get("pair"), limit=21, before=data.get("before"), as_of=self.at)
            last = timeline[19] if len(timeline) > 20 else None
            return dict(overview, timeline=timeline[:20],
                        next_before=[last["last_seen"], last["claim_id"]] if last else None)
        if action == "evidence":
            return self._evidence(data["claim"], mid=data.get("mid"), before=data.get("before"))
        if action == "preview":
            return self._preview(data["person"], data["question"])
        if action == "reject":
            return g.correct(data["claim"], data["revision"], reject=True)
        if action == "rebind":
            claim, target = data["claim"], data["target"]
            self._chat(target)
            row = self.db.execute(
                """SELECT subject_id,object_id FROM graph_visible_evidence
                   WHERE account_wxid=? AND claim_id=? AND state='active'
                     AND predicate IN ('收到名片','转发名片') AND object_kind='person' LIMIT 1""",
                (g.account, claim),
            ).fetchone()
            if not row or target in tuple(row):
                raise ValueError("请选择另一位名片人物")
            return g.correct(claim, data["revision"], object_id=target)
        if action == "history":
            return g.corrections(before=data.get("before"))
        if action == "restore":
            return g.restore(data["claim"], data["revision"], data["target"])
        if action == "add" and not self.local:
            text = data["text"]
            if not isinstance(text, str) or not 0 < len(text.strip()) <= 200:
                raise ValueError("请输入 1 到 200 字的测试消息")
            cid = self._chat(data["person"])
            at = max(self.at + 1, int(time.time()))
            with write_transaction(self.db):
                mid = _insert(self.db, cid, False, at, text.strip())
                batch = g.build_batch(cid)
            self.at = at
            return {"id": mid, "matched": batch["matched"]}
        raise ValueError("此操作不可用")
