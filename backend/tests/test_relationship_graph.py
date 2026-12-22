"""用隔离的 SQLite 库验证图谱写入、时间语义、来源与桥接。"""

import sqlite3

import pytest

from app.db.connection import DatabaseConnection
from app.services.relationship_graph import RelationshipGraph
from app.services.relationship_graph.extract import extract
from app.webview.bridge import Bridge
from relationship_samples import chat, isolated_db as db, say


def test_batch_resume_multiedge_and_replay(db):
    cid = chat(db, "lin", "林夏")
    m1 = say(db, cid, "咱俩是同学。")
    say(db, cid, "我们俩是同学！", 101)
    say(db, cid, "你和我是朋友", 102, True)
    graph = RelationshipGraph("a")
    chunk = graph.build_batch(cid, 2)
    assert chunk["has_more"] and chunk["processed"] == 2
    me, lin = chunk["owner_id"], chunk["peer_id"]
    assert graph.overview(me)["edges"][0]["additional_types"] == 0
    assert not graph.build_batch(cid)["has_more"]
    assert graph.build_batch(cid)["processed"] == 0
    for focus in (me, lin):
        edges = graph.overview(focus)["edges"]
        assert len(edges) == 1 and edges[0]["additional_types"] == 1 and edges[0]["label"] == "朋友"
    first = graph.timeline(me, lin, limit=1)[0]
    second = graph.timeline(me, lin, before=[first["last_seen"], first["claim_id"]])[0]
    assert first["subject_id"] == me and second["subject_id"] == lin
    assert second["evidence_count"] == 2 and "content" not in second
    assert graph.evidence(second["claim_id"], before_id=m1 + 1)[0]["message_id"] == m1
    # 补导消息的发生时间早于已处理的消息。
    say(db, cid, "我们俩是室友", 10)
    assert graph.build_batch(cid)["matched"] == 1
    db.execute("DELETE FROM graph_checkpoint")
    graph.build_batch(cid)
    assert len(graph.timeline(me, lin)) == 3
    assert db.execute("SELECT COUNT(*) FROM graph_evidence").fetchone()[0] == 4


def test_ambiguous_mention_correction_and_denial_survive_rebuild(db):
    graph = RelationshipGraph("a")
    a = chat(db, "lin", "小林")
    mid = say(db, a, "我和周宁是同事")
    lin = graph.build_batch(a)["peer_id"]
    z1, z2 = [graph.build_batch(chat(db, key, "周宁"))["peer_id"] for key in ("z1", "z2")]
    pending, = graph.pending()
    assert pending["candidate_ids"] == [z1, z2]
    assert graph.timeline(lin) == []
    claim = pending["claim_id"]
    graph.correct(claim, 1, object_id=z1)
    assert graph.timeline(lin, z1)[0]["revision"] == 2
    graph.correct(claim, 2, object_id=z2)
    with pytest.raises(ValueError):
        graph.correct(claim, 2, object_id=z1)
    db.execute("DELETE FROM graph_checkpoint")
    graph.build_batch(a)
    assert not graph.timeline(lin, z1)
    assert graph.timeline(lin, z2)[0]["claim_id"] == claim
    assert graph.evidence(claim)[0]["message_id"] == mid
    graph.correct(claim, 3, reject=True)
    db.execute("DELETE FROM graph_checkpoint")
    graph.build_batch(a)
    assert graph.timeline(lin) == graph.pending() == graph.evidence(claim) == []
    assert db.execute("SELECT count(*) FROM graph_revision").fetchone()[0] == 3


def test_same_event_multiple_roles_and_distinct_occurrences(db):
    graph = RelationshipGraph("a")
    c1, c2 = chat(db, "lin", "小林"), chat(db, "zhou", "周宁")
    # 单测受信抽取器的显式事件键，和自动交接核对使用不同的原文。
    m1 = say(db, c1, "一号展板的资料包已经放到周宁桌上了。", 100)
    m2 = say(db, c2, "已签收，后期修改归我。", 110)
    a, b = [graph.build_batch(c)["peer_id"] for c in (c1, c2)]
    kwargs = dict(kind="event", key="exhibition-1", name="展板改稿")
    first = graph.record(m1, "交接", **kwargs)
    assert graph.record(m1, "交接", **kwargs) == first
    assert not graph.timeline(a, b)
    second = graph.record(m2, "负责", **kwargs)
    assert [(r["claim_id"], r["predicate"]) for r in graph.timeline(a, b)] == [(second, "负责"), (first, "交接")]
    assert graph.evidence(second)[0]["conversation_id"] == c2
    assert graph.overview(a)["edges"][0]["basis"] == "shared"
    assert not graph.overview(a, as_of=105)["edges"]
    m3 = say(db, c1, "今年又是展板改稿", 120)
    graph.record(m3, "参与", kind="event", key="exhibition-2", name="展板改稿")
    assert len(graph.timeline(a)) == 2 and len(graph.timeline(a, b)) == 2
    db.execute("DELETE FROM messages WHERE id=?", (m2,))
    assert not graph.timeline(a, b) and not graph.evidence(second)


def test_validity_direction_pagination_and_organization(db):
    graph = RelationshipGraph("a")
    c1 = chat(db, "one", "甲")
    c2 = chat(db, "two", "乙")
    m = say(db, c1, "项目到月底结束", 10)
    say(db, c1, "我加入了晨光工作室", 40)
    say(db, c2, "我加入了晨光工作室", 42)
    a, b = [graph.build_batch(cid) for cid in (c1, c2)]
    graph.record(m, "搭档", object_id=b["peer_id"], valid_from=15, valid_to=30)
    assert not graph.overview(a["peer_id"], as_of=14)["edges"]
    assert graph.overview(a["peer_id"], as_of=15)["edges"][0]["label"] == "搭档"
    assert not graph.overview(a["peer_id"], as_of=30)["edges"]
    assert not graph.overview(a["peer_id"])["edges"]  # 同名组织不强行合并
    page = graph.overview(a["owner_id"], limit=1)
    assert page["next_offset"] == 1
    assert graph.overview(a["owner_id"], offset=1)["edges"][0] != page["edges"][0]
    roles = graph.timeline(a["peer_id"])
    assert roles[0]["object_kind"] == "organization"
    assert roles[1]["valid_to"] == 30


def test_scoped_nodes_source_guard_and_deletion(db):
    g1, g2 = RelationshipGraph("a"), RelationshipGraph("b")
    c1, c2 = chat(db, "p", "同名"), chat(db, "p", "同名", "b")
    m1, m2 = say(db, c1, "咱俩是朋友"), say(db, c2, "咱俩是同事")
    a, b = g1.build_batch(c1), g2.build_batch(c2)
    claim = g1.timeline(a["peer_id"])[0]["claim_id"]
    assert g2.evidence(claim) == []
    for action in (lambda: g2.build_batch(c1), lambda: g1.overview(b["owner_id"]),
                   lambda: g1.correct(claim, 1, object_id=b["peer_id"]),
                   lambda: g1.record(m2, "好友", object_id=a["owner_id"]),
                   lambda: g2.correct(claim, 1, reject=True)):
        with pytest.raises(ValueError):
            action()
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO graph_evidence VALUES ('a',?,?)", (claim, m2))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE graph_claim SET object_id=? WHERE id=?", (b["peer_id"], claim))
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (c1,))
    assert not g1.evidence(claim) and not g1.overview(a["owner_id"])["edges"]
    db.execute("UPDATE conversations SET is_deleted=0 WHERE id=?", (c1,))
    db.execute("UPDATE messages SET content='我们俩是朋友吗？' WHERE id=?", (m1,))
    assert g1.build_batch(c1)["processed"] == 1 and not g1.evidence(claim)
    assert not g1.timeline(a["peer_id"])
    db.execute("DELETE FROM conversations WHERE id=?", (c1,))
    assert not db.execute("PRAGMA foreign_key_check").fetchall()
    assert len(g2.timeline(b["peer_id"])) == 1


def test_batch_rollback_and_original_schema_upgrade(db):
    cid = chat(db, "p", "甲")
    say(db, cid, "咱俩是朋友")
    db.executescript(DatabaseConnection._load_schema_sql())
    db.execute("""CREATE TRIGGER test_abort BEFORE INSERT ON graph_evidence
                  BEGIN SELECT RAISE(ABORT,'stop'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        RelationshipGraph("a").build_batch(cid)
    for table in ("graph_checkpoint", "graph_node", "graph_claim"):
        assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 1


@pytest.mark.parametrize("text", ["咱俩是同学吗？", "咱俩不是同学", "我和你以前是同事", "他说我们俩是同事",
                                  "消息少了", "听说周宁是我的朋友", "我可能负责展板", "“我负责展板”"])
def test_ignore_unreliable_statements(text):
    assert extract(text) is None


def test_bridge_uses_active_account_only(db):
    bridge = Bridge.__new__(Bridge)
    bridge._get_active_wechat_account_wxid = lambda: "a"
    for cid in (chat(db, "other", "乙", "b"), chat(db, "group", "群", kind="group"),
                chat(db, "filehelper", "文件助手")):
        assert not bridge.build_relationship_graph(cid)["ok"]
    cid = chat(db, "lin", "小林")
    say(db, cid, "小周是我的室友")
    assert not bridge.build_relationship_graph(cid, 501)["ok"]
    result = bridge.build_relationship_graph(cid)
    assert result["ok"]
    pending, = bridge.get_pending_relationships()["data"]
    assert not pending["candidate_ids"]
    assert bridge.correct_relationship(pending["claim_id"], 1)["ok"]
    assert bridge.get_relationship_timeline(result["data"]["peer_id"])["data"][0]["object_name"] == "小周"
    bridge._get_active_wechat_account_wxid = lambda: ""
    assert not bridge.get_relationship_evidence(pending["claim_id"])["ok"]


def test_scheduling_advances_one_batch_and_skips_irrelevant_accounts(db):
    bridge = Bridge.__new__(Bridge)
    bridge._get_active_wechat_account_wxid = lambda: "a"
    for cid in (chat(db, "wxid_other", "他人", "b"), chat(db, "filehelper", "文件助手"),
                chat(db, "team@chatroom", "群聊", kind="group")):
        say(db, cid, "我负责展板")
    c1, c2 = chat(db, "lin", "林夏"), chat(db, "zhou", "周宁")
    say(db, c1, "咱俩是同事")
    say(db, c1, "我负责展板改稿")
    say(db, c2, "咱俩是朋友")
    db.execute("UPDATE conversations SET updated_at=200 WHERE id=?", (c2,))
    batches = [bridge.build_relationship_graph(limit=1)["data"] for _ in range(3)]
    assert [b["conversation_id"] for b in batches] == [c2, c1, c1]
    assert [b["has_more"] for b in batches] == [False, True, False]
    previous = db.total_changes
    assert bridge.build_relationship_graph()["data"]["idle"]
    assert not bridge.build_relationship_graph(c1)["data"]["processed"]
    assert db.total_changes == previous
    events = bridge.get_relationship_timeline(batches[-1]["peer_id"])["data"]
    assert any(e["object_kind"] == "event" and e["object_name"] == "展板改稿" for e in events)
    say(db, c2, "我和林夏是朋友", at=2)
    assert bridge.build_relationship_graph()["data"]["processed"] == 1
    assert bridge.get_pending_relationships()["data"][0]["candidate_ids"] == [batches[-1]["peer_id"]]


def test_edited_mention_cannot_inherit_a_previous_confirmation(db):
    graph = RelationshipGraph("a")
    cid = chat(db, "lin", "林夏")
    source = say(db, cid, "小王是我的同事")
    lin = graph.build_batch(cid)["peer_id"]
    wang = graph.build_batch(chat(db, "wang", "小王"))["peer_id"]
    graph.correct(graph.pending()[0]["claim_id"], 1, object_id=wang)
    db.execute("UPDATE messages SET content='小张是我的同事' WHERE id=?", (source,))
    graph.build_batch(cid)
    assert not graph.timeline(lin, wang)
    assert graph.pending()[0]["object_name"] == "小张"


def test_contact_card_exact_id_survives_later_private_import(db):
    graph = RelationshipGraph("a")
    c1 = chat(db, "wxid_friend", "李双")
    m = say(db, c1, '<msg username="wxid_target" nickname="阿青" bigheadimgurl="secret-url"/>', mine=True)
    db.execute("UPDATE messages SET message_type=42 WHERE id=?", (m,))
    result = graph.build_next()
    card, = graph.timeline(result["peer_id"])
    assert card["object_name"] == "阿青" and card["predicate"] == "收到名片"
    assert card["speaker_id"] == result["owner_id"]
    assert graph.evidence(card["claim_id"])[0]["content"] == "[名片]"
    c2 = chat(db, "wxid_target", "陈青")
    actual = graph.build_batch(c2)
    assert actual["peer_id"] == card["object_id"]
    updated, = graph.timeline(result["peer_id"], actual["peer_id"])
    assert updated["object_name"] == "陈青"
    assert not graph.pending()
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (c2,))
    assert not graph.evidence(card["claim_id"])


@pytest.mark.parametrize("bad", [
    "[名片]", "<msg />", '<msg username="wxid_friend"/>', '<msg username="filehelper"/>',
    '<msg username="gh_abcd"/>', '<msg username="name@chatroom"/>',
    '<!DOCTYPE msg [<!ENTITY n "not-trusted">]><msg username="&n;"/>',
    '<msg username="wxid_someone">' + ("z" * 17000) + "</msg>",
])
def test_card_placeholders_and_unusable_identities_are_ignored(db, bad):
    graph = RelationshipGraph("a")
    cid = chat(db, "wxid_friend", "小李")
    m = say(db, cid, bad)
    db.execute("UPDATE messages SET message_type=42 WHERE id=?", (m,))
    assert graph.build_batch(cid)["matched"] == 0
    assert not graph.build_batch(cid)["processed"]


def test_alias_index_checks_unbuilt_contacts_and_account_scope(db):
    from app.services.relationship_graph.identity import AliasDirectory

    g = RelationshipGraph("a")
    c = chat(db, "wxid_y", "小林")
    say(db, c, "我跟Alice是朋友")
    g.build_batch(c)
    first = chat(db, "wxid_a", "Ａｌｉｃｅ")
    other = chat(db, "wxid_b", "ALICE", "b")
    RelationshipGraph("b").build_batch(other)
    assert AliasDirectory(db, "a").unique("Alice") == "wxid_a"
    p = g.build_batch(first)["peer_id"]
    db.execute("""INSERT INTO contacts(account_wxid,username,nickname,created_at,updated_at)
                  VALUES ('a','wxid_dup','alice',1,1)""")
    assert AliasDirectory(db, "a").unique("Alice") is None
    assert g.pending()[0]["candidate_ids"] == [p]
    assert g.timeline(p) == []


@pytest.mark.parametrize("first_sender", [True, False])
@pytest.mark.parametrize("names,messages,duty", [
    (("小林", "周宁"), ("展板源文件我交给周宁了。", "收到小林的源文件了，展板改稿找我。"), "改稿"),
    (("李双", "陈青"), ("我把活动预算表交给了陈青。", "我收到了李双发来的活动预算表，后续我负责审核"), "审核"),
])
def test_automatic_cross_chat_handoff_in_either_order(db, first_sender, names, messages, duty):
    graph = RelationshipGraph("a")
    left, right = [chat(db, k, n) for k, n in zip(("from", "to"), names)]
    m1 = say(db, left, messages[0], 100)
    m2 = say(db, right, messages[1], 110)
    one, two = (left, right) if first_sender else (right, left)
    p = graph.build_batch(one)["peer_id"]
    assert not graph.overview(p)["edges"]
    q = graph.build_batch(two)["peer_id"]
    for a, b in [(p, q), (q, p)]:
        assert not graph.overview(a, as_of=105)["edges"]
        edge, = graph.overview(a)["edges"]
        assert (edge["basis"], edge["node_id"]) == ("shared", b)
        received, sent = graph.timeline(a, b)
        assert received["object_id"] == sent["object_id"]
        assert received["predicate"] == "接收并负责" + duty and sent["predicate"] == "交出"
        assert graph.evidence(sent["claim_id"])[0]["message_id"] == m1
        assert graph.evidence(received["claim_id"])[0]["message_id"] == m2
    # 用户否认一条后立即断开，另一方自述仍可回查，重放不会复活。
    graph.correct(received["claim_id"], 1, reject=True)
    db.execute("DELETE FROM graph_checkpoint")
    graph.build_batch(right)
    assert not graph.timeline(p, q) and not graph.overview(q)["edges"]
    assert graph.evidence(sent["claim_id"])


def test_cross_chat_alias_conflict_and_late_duplicate_break_projection(db):
    g = RelationshipGraph("a")
    left = chat(db, "a1", "小林")
    right = chat(db, "a2", "陈青")
    db.execute("UPDATE conversations SET remark='阿青' WHERE id=?", (right,))
    say(db, left, "我已经把宣传海报发给阿青了", 100)
    m = say(db, right, "我收到小林的宣传海报，后续排版找我", 110)
    a, b = (g.build_batch(cid)["peer_id"] for cid in (left, right))
    assert len(g.timeline(a, b)) == 2
    # 其他账号的同名记录无影响，当前账号新增未处理的重名私聊必须使关联失效。
    chat(db, "n1", "阿青", "b")
    assert len(g.timeline(a, b)) == 2
    duplicate = chat(db, "n2", "阿青")
    assert not g.timeline(a, b)
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (duplicate,))
    assert len(g.timeline(a, b)) == 2
    repeated = say(db, left, "我把宣传海报发给阿青了", 105)
    g.build_batch(left)
    assert not g.timeline(a, b)
    db.execute("DELETE FROM messages WHERE id=?", (repeated,))
    assert len(g.timeline(a, b)) == 2
    db.execute("UPDATE messages SET content='需要等通知' WHERE id=?", (m,))
    assert not g.timeline(a, b) and not g.overview(a)["edges"]
    assert db.execute("SELECT COUNT(*) FROM graph_handoff").fetchone()[0] == 1


@pytest.mark.parametrize("receipt,at,mine", [
    ("收到小林的源文件了，海报改稿找我", 200, False),
    ("收到小林的展板源文件了，海报改稿找我", 200, False),
    ("收到小张的展板源文件了，展板改稿找我", 200, False),
    ("收到小林的源文件了，展板改稿找我", 90, False),
    ("收到小林的源文件了，展板改稿找我", 86400 * 8, False),
    ("收到小林的源文件了，展板改稿找我", 200, True),
    ("我没收到小林的展板源文件", 200, False),
])
def test_handoff_requires_mutual_identification_and_same_item(db, receipt, at, mine):
    graph = RelationshipGraph("a")
    left, right = chat(db, "a1", "小林"), chat(db, "a2", "周宁")
    say(db, left, "展板源文件我交给周宁了", 100)
    say(db, right, receipt, at, mine)
    one, two = (graph.build_batch(cid) for cid in (left, right))
    assert not graph.timeline(one["peer_id"], two["peer_id"])


@pytest.mark.parametrize("text", [
    "你把展板源文件发给小周了", "他把展板源文件发给小周了", "我打算把展板源文件发给小周",
    "明天我把展板源文件发给小周", "我把文件发给小周了", "展板源文件我发给小周了吗？",
])
def test_handoff_ignores_requests_and_ambiguous_sources(text):
    from app.services.relationship_graph.handoff import parse_handoff

    assert parse_handoff(text) is None


def test_dense_handoff_history_uses_bounded_projection(db):
    """用 SQLite 操作步数而非机器耗时约束交接投影，防止逐行重复解析。"""
    graph = RelationshipGraph("a")
    a, b = chat(db, "from", "小林"), chat(db, "to", "小周")
    for i in range(125):
        say(db, a, f"我把第{i}期活动预算表交给小周了", i * 10 + 1)
        say(db, b, f"收到小林的第{i}期活动预算表了，我负责审核", i * 10 + 2)
    left, right = [graph.build_batch(c)["peer_id"] for c in (a, b)]
    remaining = 5000

    def limit_steps():
        nonlocal remaining
        remaining -= 1
        return remaining < 0

    db.set_progress_handler(limit_steps, 1000)
    try:
        assert len(graph.overview(left)["edges"]) == 1
        result = graph.timeline(left, right, limit=30)
        assert len(result) == 30 and len({r["object_id"] for r in result}) == 15
    finally:
        db.set_progress_handler(None, 0)


def test_pair_timeline_checks_independent_events_once_and_keeps_shared_roles(db):
    """同名但不同来源的独立事件很多时，不能为每条事件重新扫描另一人的全部证据。"""
    graph = RelationshipGraph("a")
    left, right = chat(db, "lin", "林夏"), chat(db, "ning", "周宁")
    people = []
    for cid in (left, right):
        for i in range(400):
            say(db, cid, f"我负责第{i}场展板改稿", i + 10)
        batch = graph.build_batch(cid, 500)
        assert batch["matched"] == 400
        people.append(batch["peer_id"])
    shared = {"kind": "event", "key": "meeting-1", "name": "联合展览"}
    first = graph.record(say(db, left, "筹备", 500), "筹备", **shared)
    second = graph.record(say(db, right, "主持", 501), "主持", **shared)
    graph.record(say(db, left, "补充筹备记录", 502), "筹备", **shared)
    outsider = chat(db, "other", "旁人")
    graph.record(say(db, outsider, "签到", 503), "签到", **shared)
    remaining = 1500

    def progress():
        nonlocal remaining
        remaining -= 1
        return remaining < 0

    db.set_progress_handler(progress, 1000)
    try:
        assert not graph.timeline(*people, as_of=500)
        rows = graph.timeline(*people)
        assert [(r["claim_id"], r["evidence_count"]) for r in rows] == [(first, 2), (second, 1)]
        next_cursor = [rows[0]["last_seen"], first]
        assert graph.timeline(*reversed(people), before=next_cursor) == rows[1:]
    finally:
        db.set_progress_handler(None, 0)


def test_concurrent_retraction_is_visible_on_next_read_without_mixing_snapshots(db, monkeypatch):
    g = RelationshipGraph("a")
    left, right = chat(db, "lin", "小林"), chat(db, "ning", "周宁")
    say(db, left, "展板源文件我交给周宁了", 10)
    mid = say(db, right, "收到小林的源文件了，展板改稿找我", 20)
    pair = [g.build_batch(cid)["peer_id"] for cid in (left, right)]
    project = g._event_projection
    path = db.execute("PRAGMA database_list").fetchone()["file"]

    def retract_before_read(*args, **kwargs):
        projection = project(*args, **kwargs)
        writer = sqlite3.connect(path, isolation_level=None, timeout=.5)
        try:
            writer.execute("PRAGMA foreign_keys=ON")
            writer.execute("DELETE FROM messages WHERE id=?", (mid,))
        finally:
            writer.close()
        return projection

    with monkeypatch.context() as patch:
        patch.setattr(g, "_event_projection", retract_before_read)
        assert len(g.timeline(*pair)) == 2
    assert not db.in_transaction and not g.timeline(*pair)
    db.execute("BEGIN")
    try:
        with pytest.raises(ValueError):
            g.overview(-1)
        assert db.in_transaction
    finally:
        db.rollback()


def test_idle_checks_and_small_backfill_seek_directly_to_each_cursor(db):
    """未 ANALYZE 的分组导入库也只能按每个会话的游标查找，避免每轮扫描其他人的历史。"""
    from app.services.relationship_graph.extract import VERSION

    g = RelationshipGraph("a")
    for i in range(80):
        chat(db, f"user{i}", f"联系人{i}")
    db.execute(
        """WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<32000)
           INSERT INTO messages(conversation_id,talker,is_sender,message_type,content,timestamp,created_at)
           SELECT 1+(i-1)/400,'other',i%2,1,'问候',i,1 FROM n"""
    )
    db.execute("INSERT INTO graph_checkpoint SELECT id,'a',id*400,? FROM conversations", (VERSION,))
    # 每千条 SQLite 虚拟机指令回调一次。限额对正常索引查找宽松，对错误的全量扫描敏感。
    remaining = 100

    def progress():
        nonlocal remaining
        remaining -= 1
        return remaining < 0

    db.set_progress_handler(progress, 1000)
    try:
        assert not g.pending_conversations()
        assert g.build_batch(1)["processed"] == 0
        say(db, 45, "咱俩是同学", 12)
        assert g.pending_conversations() == [45]
        assert g.build_batch(45)["processed"] == 1
        assert not g.pending_conversations()
    finally:
        db.set_progress_handler(None, 0)
