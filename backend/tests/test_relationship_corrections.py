"""恢复历史选择时，账号、证据、人物、阶段与建议仍以当前可见性为准。"""

import sqlite3

import pytest

from app.db.connection import DatabaseConnection
from app.services.relationship_graph import RelationshipGraph
from app.services.relationship_graph.retrieval import handoff_reference, relation_reference
from app.webview.bridge import Bridge
from relationship_samples import chat, isolated_db as db, say


def test_restore_mention_between_confirmed_pending_and_rejected_without_rewinding_revision(db):
    graph = RelationshipGraph("a")
    cid = chat(db, "lin", "林夏")
    mid = say(db, cid, "我和周宁是同事")
    lin = graph.build_batch(cid)["peer_id"]
    a, b = [graph.build_batch(chat(db, key, "周宁"))["peer_id"] for key in ("p1", "p2")]
    pending, = graph.pending()
    key = pending["claim_id"]
    graph.correct(key, 1, object_id=a)
    graph.correct(key, 2, object_id=b)
    graph.correct(key, 3, reject=True)
    assert not graph.timeline(lin) and not graph.evidence(key)
    db.execute("UPDATE graph_revision SET recorded_at=100")
    # 同秒多次更正，翻页不漏版本。历史列表只给摘要，不开放被否认的原文。
    page = graph.corrections(limit=2)
    next_page = graph.corrections(limit=2, before=page["next_before"])
    assert not next_page["next_before"]
    records = page["corrections"] + next_page["corrections"]
    assert [r["target_revision"] for r in records] == [3, 2, 1]
    assert [r["target_id"] for r in records] == [b, a, pending["object_id"]]
    assert all(r["revision"] == 4 and r["state"] == "rejected" and "content" not in r for r in records)
    assert graph.restore(key, 4, 2) == {"claim_id": key, "revision": 5, "state": "active"}
    assert graph.timeline(lin, a)[0]["revision"] == 5 and not graph.timeline(lin, b)
    assert graph.evidence(key)[0]["message_id"] == mid
    with pytest.raises(ValueError):
        graph.restore(key, 4, 3)
    # 恢复为相同状态不产生空修订，历史版本仍可恢复。
    assert graph.restore(key, 5, 2)["revision"] == 5
    assert graph.restore(key, 5, 1)["state"] == "pending"
    assert graph.pending() == [{**pending, "revision": 6}] and not graph.timeline(lin)
    assert graph.restore(key, 6, 4)["state"] == "rejected"
    db.execute("DELETE FROM graph_checkpoint")
    graph.build_batch(cid)
    assert not graph.pending() and not graph.timeline(lin)
    assert len(graph.corrections(claim_id=key)["corrections"]) == 6
    assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_restored_ending_and_observation_apply_to_overview_periods_and_reply(db):
    g = RelationshipGraph("a")
    c = chat(db, "lin", "林夏")
    say(db, c, "我俩是室友", 10)
    say(db, c, "我俩", 15)
    say(db, c, "不再是室友了", 20)
    p = g.build_batch(c)["peer_id"]
    period, = g.periods(c)["periods"]
    first, end = [period[k]["claim_id"] for k in ("first", "end")]

    def ask(at):
        return relation_reference(db, "a", c, "我们俩还是室友吗？", at)

    assert ask(19) and not ask(20)
    g.correct(end, 1, reject=True)
    assert g.overview(p)["edges"][0]["label"] == "室友" and ask(20)
    g.restore(end, 2, 1)
    assert not g.overview(p)["edges"] and not ask(20)
    assert g.periods(c)["periods"] == [period]
    assert g.evidence(end)[0]["prefix"]["content"] == "我俩"
    g.correct(first, 1, reject=True)
    assert not g.periods(c)["periods"][0]["first"] and not ask(19)
    g.restore(first, 2, 1)
    assert g.periods(c)["periods"] == [period] and ask(19) and not ask(20)
    with pytest.raises(ValueError):
        g.correct(end, 3, object_id=g.build_batch(chat(db, "other", "其他人"))["peer_id"])


@pytest.mark.parametrize("side", ["sent", "received"])
def test_handoff_restores_original_event_only_and_keeps_person_binding_separate(db, side):
    g = RelationshipGraph("a")
    a, b, other = chat(db, "lin", "小林"), chat(db, "zhou", "周宁"), chat(db, "dup", "周宁")
    say(db, a, "我把展板源文件交给周宁了", 10)
    say(db, b, "收到小林的源文件了，展板改稿找我", 20)
    say(db, other, "我负责活动摄影", 15)
    left, right, third = [g.build_batch(c)["peer_id"] for c in (a, b, other)]
    binding = g.handoff_people()[0]["claim_id"]
    g.resolve_handoff(binding, 0, right)
    key = db.execute("SELECT claim_id FROM graph_handoff WHERE side=?", (side,)).fetchone()[0]

    def ask():
        return handoff_reference(db, "a", a, "展板找谁改？", 30)

    assert ask() and len(g.timeline(left, right)) == 2
    g.correct(key, 1, object_id=g.timeline(third)[0]["object_id"])
    assert not ask() and not g.timeline(left, right) and not g.handoff_people(claim_id=key)
    g.correct(key, 2, reject=True)
    g.restore(key, 3, 2)
    assert not ask() and not g.timeline(left, right)
    g.restore(key, 4, 1)
    assert ask() and len(g.timeline(left, right)) == 2
    assert g.handoff_people(claim_id=binding)[0]["binding_revision"] == 1
    g.resolve_handoff(binding, 1)
    assert not ask() and not g.timeline(left, right)


@pytest.mark.parametrize("action", ["hide", "delete", "edit", "interrupt", "hide_target", "delete_target"])
def test_restoration_rechecks_both_parts_and_historical_target_even_after_listing(db, action):
    g = RelationshipGraph("a")
    cid, target = chat(db, "lin", "小林"), chat(db, "zhou", "周宁")
    head = say(db, cid, "我跟周宁", 10)
    say(db, cid, "是同事", 20)
    g.build_batch(cid)
    person = g.build_batch(target)["peer_id"]
    key = g.pending()[0]["claim_id"]
    g.correct(key, 1, object_id=person)
    g.restore(key, 2, 1)
    assert g.corrections()["corrections"][0]["target_id"] == person
    if action == "hide":
        db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (cid,))
    elif action == "hide_target":
        db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (target,))
    elif action == "delete_target":
        db.execute("DELETE FROM conversations WHERE id=?", (target,))
    elif action == "delete":
        db.execute("DELETE FROM messages WHERE id=?", (head,))
    elif action == "edit":
        db.execute("UPDATE messages SET content='我跟陈青' WHERE id=?", (head,))
    else:
        say(db, cid, "等一下", 15)
    assert not any(r["target_revision"] == 2 for r in g.corrections()["corrections"])
    with pytest.raises(ValueError):
        g.restore(key, 3, 2)
    assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_correction_bridge_scope_guards_upgrade_and_transaction_rollback(db):
    c = chat(db, "lin", "小林")
    say(db, c, "我俩是朋友")
    bridge = Bridge.__new__(Bridge)
    bridge._get_active_wechat_account_wxid = lambda: "a"
    peer = bridge.build_relationship_graph(c)["data"]["peer_id"]
    key = bridge.get_relationship_timeline(peer)["data"][0]["claim_id"]
    assert bridge.correct_relationship(key, 1, reject=True)["ok"]
    db.executescript(DatabaseConnection._load_schema_sql())
    history = bridge.get_relationship_corrections
    restore = bridge.restore_relationship
    assert history(claim_id=key)["data"]["corrections"][0]["target_state"] == "active"
    assert not history(claim_id=key + 1)["data"]["corrections"]
    for bad in (False, -1, 2**64, "1", None, 2):
        assert not restore(key, 2, bad)["ok"]
    assert not history(limit=0)["ok"] and not history(before=[1, 2])["ok"]
    assert not history(before=[1, 2, True])["ok"]
    bridge._get_active_wechat_account_wxid = lambda: "b"
    assert history(claim_id=key)["data"]["corrections"] == []
    assert not restore(key, 2, 1)["ok"]
    bridge._get_active_wechat_account_wxid = lambda: "a"
    db.execute("""CREATE TRIGGER abort_restore BEFORE UPDATE ON graph_claim
                  BEGIN SELECT RAISE(ABORT,'stop'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        RelationshipGraph("a").restore(key, 2, 1)
    assert not db.in_transaction and db.execute("SELECT count(*) FROM graph_revision").fetchone()[0] == 1
    db.execute("DROP TRIGGER abort_restore")
    assert restore(key, 2, 1)["data"]["revision"] == 3
    assert bridge.get_relationship_timeline(peer)["data"][0]["predicate"] == "朋友"
