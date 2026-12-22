"""只使用虚构私聊验证同一人的分条陈述、回溯和依赖失效。"""

import sqlite3

import pytest

from app.services.relationship_graph import RelationshipGraph
from app.services.relationship_graph.retrieval import handoff_reference, relation_reference
from app.webview.bridge import Bridge
from relationship_samples import chat, isolated_db as db, say


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("mine", [False, True])
def test_fragments_keep_completion_time_and_both_sources_across_batches(db, reverse, mine):
    g = RelationshipGraph("a")
    c = chat(db, "lin", "林夏")
    parts = [("咱俩", 10), ("刚开始合租了", 30)]
    ids = {}
    for text, at in reversed(parts) if reverse else parts:
        ids[at] = say(db, c, text, at, mine)
        result = g.build_batch(c, 1)
    while g.build_batch(c, 1)["has_more"]:
        pass
    assert not g.periods(c, 29)["periods"]
    only, = g.periods(c, 30)["periods"]
    assert only["explicit_start"] and only["relation"] == "合租"
    point = only["first"]
    assert point["message_time"] == 30 and point["message_id"] == ids[30]
    assert point["speaker_id"] == result["owner_id" if mine else "peer_id"]
    claim = point["claim_id"]
    assert not g.evidence(claim, as_of=29)
    entry, = g.evidence(claim, message_id=ids[30], as_of=30)
    assert entry["prefix"] == {"message_id": ids[10], "message_time": 10, "content": "咱俩"}
    assert entry["content"] == "刚开始合租了"
    assert not relation_reference(db, "a", c, "我们现在什么关系？", 29)
    assert relation_reference(db, "a", c, "我们现在什么关系？", 30).claim_ids == (claim,)
    db.execute("DELETE FROM graph_checkpoint")
    g.build_batch(c)
    assert g.periods(c)["periods"] == [only]
    assert db.execute("SELECT count(*) FROM graph_statement_context").fetchone()[0] == 1
    assert not db.execute("PRAGMA foreign_key_check").fetchall()


@pytest.mark.parametrize("before,after,seconds,second_sender", [
    ("咱俩", "是朋友", 0, False), ("咱俩", "是朋友", 121, False),
    ("咱俩", "是朋友", 1, True), ("咱俩", "是朋友吗？", 1, False),
    ("我和小林", "是朋友吧", 2, False), ("我们俩？", "是同事", 2, False),
    ("有人说我们俩", "是同事", 2, False), ("他们", "是室友", 2, False),
    ("咱俩", "不是同事", 3, False), ("我准备把活动预算表", "交给周宁了", 3, False),
    ("收到小林的展板源文件了", "海报改稿找我", 3, False),
])
def test_nearby_but_unsupported_utterances_do_not_join(db, before, after, seconds, second_sender):
    c = chat(db, "lin", "林夏")
    say(db, c, before, 10)
    say(db, c, after, 10 + seconds, second_sender)
    g = RelationshipGraph("a")
    g.build_batch(c)
    assert not g.pending() and not g.periods(c)["periods"]
    assert not db.execute("SELECT * FROM graph_statement_context").fetchall()


@pytest.mark.parametrize("at", [10, 20, 30])
@pytest.mark.parametrize("before_build", [True, False])
def test_media_or_tied_message_blocks_split_even_when_backfilled_and_deleted(db, at, before_build):
    g = RelationshipGraph("a")
    c = chat(db, "lin", "林夏")
    say(db, c, "咱俩", 10)
    say(db, c, "是朋友", 30)
    if not before_build:
        g.build_batch(c)
        assert g.periods(c)["periods"]
    mid = say(db, c, "[图片]", at, True)
    db.execute("UPDATE messages SET message_type=3 WHERE id=?", (mid,))
    if not before_build:
        assert not g.periods(c)["periods"]
    g.build_batch(c)
    assert not g.periods(c)["periods"]
    db.execute("DELETE FROM messages WHERE id=?", (mid,))
    assert g.pending_conversations() == [c]
    g.build_batch(c)
    assert g.periods(c)["periods"][0]["relation"] == "朋友"


@pytest.mark.parametrize("prefix", [False, True])
@pytest.mark.parametrize("delete", [False, True])
def test_removing_or_editing_either_half_hides_the_whole_fact_immediately(db, prefix, delete):
    g = RelationshipGraph("a")
    c = chat(db, "lin", "林夏")
    a, b = say(db, c, "我和周宁", 10), say(db, c, "是同学", 11)
    peer = g.build_batch(c)["peer_id"]
    key = g.pending()[0]["claim_id"]
    g.correct(key, 1)
    assert g.timeline(peer)[0]["object_name"] == "周宁"
    mid = a if prefix else b
    if delete:
        db.execute("DELETE FROM messages WHERE id=?", (mid,))
    else:
        content = "我和李双" if prefix else "是同事"
        db.execute("UPDATE messages SET content=? WHERE id=?", (content, mid))
    assert not g.evidence(key) and not g.timeline(peer) and not g.people("周宁")["people"]
    g.build_batch(c)
    assert not g.timeline(peer)
    if delete:
        assert not g.pending()
    else:
        candidate, = g.pending()
        assert candidate["revision"] == 1 and candidate["claim_id"] != key
    assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_backfilled_text_breaks_a_confirmed_mention_before_background_resumes(db):
    g = RelationshipGraph("a")
    c = chat(db, "lin", "林夏")
    say(db, c, "我和周宁", 10)
    say(db, c, "是同学", 40)
    g.build_batch(c)
    key = g.pending()[0]["claim_id"]
    g.correct(key, 1)
    say(db, c, "我和陈青", 25)
    assert not g.evidence(key) and not g.people("周宁")["people"]
    g.build_batch(c)
    other, = g.pending()
    assert other["object_name"] == "陈青" and other["claim_id"] != key
    g.correct(other["claim_id"], 1, reject=True)
    db.execute("DELETE FROM graph_checkpoint")
    g.build_batch(c)
    assert not g.pending() and not g.evidence(other["claim_id"])


def test_split_handoff_requires_both_complete_statements_and_preserves_all_four_sources(db):
    c1, c2 = chat(db, "lin", "小林"), chat(db, "zhou", "周宁")
    a = say(db, c1, "我把展板源文件", 100)
    b = say(db, c1, "交给周宁了", 101)
    c = say(db, c2, "收到小林的源文件了", 110)
    d = say(db, c2, "展板改稿找我", 115)
    bridge = Bridge.__new__(Bridge)
    bridge._get_active_wechat_account_wxid = lambda: "a"
    first, second = (bridge.build_relationship_graph(cid)["data"]["peer_id"] for cid in (c1, c2))
    assert not bridge.get_relationship_timeline(first, second, as_of=114)["data"]
    rows = bridge.get_relationship_timeline(first, second, as_of=115)["data"]
    assert [r["predicate"] for r in rows] == ["接收并负责改稿", "交出"]
    for row, (head, tail) in zip(rows, [(c, d), (a, b)]):
        item, = bridge.get_relationship_evidence(row["claim_id"])["data"]
        assert (item["prefix"]["message_id"], item["message_id"]) == (head, tail)
    ask = "展板标题错了找谁改？"
    ref = handoff_reference(db, "a", c1, ask, 115)
    assert ref and ref.message_ids == (b, d) and ref.prefix_ids == (a, c) and "周宁" in ref.text
    db.execute("DELETE FROM messages WHERE id=?", (c,))
    assert not handoff_reference(db, "a", c1, ask, 115)
    assert not bridge.get_relationship_timeline(first, second)["data"]


def test_context_foreign_account_and_different_speaker_are_rejected(db):
    c, other = chat(db, "one", "同名"), chat(db, "one", "同名", "b")
    first = say(db, other, "我俩", 10)
    mine = say(db, c, "我俩", 12, True)
    second = say(db, c, "我俩是室友", 15)
    g = RelationshipGraph("a")
    g.build_batch(c)
    key = g.periods(c)["periods"][0]["first"]["claim_id"]
    for mid in (first, mine, second):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO graph_statement_context VALUES ('a',?,?,?)", (key, second, mid))
    assert len(g.evidence(key)) == 1


def test_repeated_split_and_single_observations_count_once_per_utterance(db):
    c = chat(db, "lin", "林夏")
    g = RelationshipGraph("a")
    say(db, c, "我俩是同事", 2)
    start = say(db, c, "我俩", 5)
    end = say(db, c, "是同事", 10)
    peer = g.build_batch(c)["peer_id"]
    row, = g.timeline(peer)
    assert row["evidence_count"] == 2
    assert g.periods(c)["periods"][0]["evidence_count"] == 2
    ref = relation_reference(db, "a", c, "我和她是同事吗？", 10)
    assert ref.prefix_ids == (start,) and ref.message_ids == (end,)
    db.execute("DELETE FROM messages WHERE id=?", (start,))
    only, = g.evidence(row["claim_id"])
    assert "prefix" not in only and only["message_time"] == 2
