"""阶段按双方直接陈述划分，独立于消息密度和入库顺序。"""

import pytest

from app.services.relationship_graph import RelationshipGraph
from app.services.relationship_graph.extract import VERSION, extract
from app.webview.bridge import Bridge
from relationship_samples import chat, isolated_db as db, say


def labels(graph, focus, at):
    return [(e["label"], e["additional_types"]) for e in graph.overview(focus, as_of=at)["edges"]]


def test_lease_restarts_with_two_roles_and_quiet_interval(db):
    g = RelationshipGraph("a")
    c = chat(db, "peer", "林同学")
    say(db, c, "咱俩是同学", 10)
    start = say(db, c, "咱俩开始合租了。", 20)
    say(db, c, "今天回家吃饭吗", 25)
    end = say(db, c, "我和你结束合租了", 9000000, True)
    restart = say(db, c, "我俩重新开始合租了", 9900000)
    built = g.build_batch(c)
    for focus in (built["owner_id"], built["peer_id"]):
        assert labels(g, focus, 19) == [("同学", 0)]
        assert labels(g, focus, 20) == labels(g, focus, 8999999) == [("合租", 1)]
        assert labels(g, focus, 9000000) == [("同学", 0)]
        assert labels(g, focus, 9900000) == [("合租", 1)]
    periods = g.periods(c)["periods"]
    latest, past, student = periods
    assert latest["first"]["message_id"] == restart and latest["status"] == "observed"
    assert past["first"]["message_id"] == start and past["end"]["message_id"] == end
    assert past["explicit_start"] and past["status"] == "ended" and past["evidence_count"] == 2
    assert student["relation"] == "同学" and not student["explicit_start"] and not student["end"]
    assert past["end"]["speaker_id"] == built["owner_id"]
    assert not g.periods(c, as_of=8999999)["periods"][0]["end"]
    history = g.timeline(built["owner_id"], built["peer_id"], as_of=9000000)
    assert [r["predicate"] for r in history] == ["结束合租", "合租", "同学"]
    assert g.periods(c, limit=1, before=g.periods(c, limit=1)["next_before"])["periods"] == [past]


def test_late_closure_splits_repeated_claim_and_deletion_rejoins(db):
    g = RelationshipGraph("a")
    c = chat(db, "peer", "同事")
    m1 = say(db, c, "咱俩是同事", 10)
    m2 = say(db, c, "我们俩是同事", 30)
    peer = g.build_batch(c)["peer_id"]
    only, = g.periods(c)["periods"]
    assert only["evidence_count"] == 2 and only["first"]["message_id"] == m1
    assert only["last_confirmation"]["message_id"] == m2 and not only["explicit_start"]
    close = say(db, c, "咱俩已经不再是同事了", 20, True)
    g.build_batch(c)
    latest, previous = g.periods(c)["periods"]
    assert latest["first"]["message_id"] == m2 and previous["end"]["message_id"] == close
    assert not labels(g, peer, 20) and labels(g, peer, 30) == [("同事", 0)]
    assert g.evidence(previous["first"]["claim_id"], message_id=m2)[0]["message_id"] == m2
    assert not g.evidence(previous["end"]["claim_id"], message_id=m1)
    db.execute("DELETE FROM graph_checkpoint")
    g.build_batch(c)
    assert g.periods(c)["periods"] == [latest, previous]
    db.execute("DELETE FROM messages WHERE id=?", (close,))
    assert g.periods(c)["periods"] == [only] and labels(g, peer, 20) == [("同事", 0)]
    assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_evidence_keeps_timeline_cutoff_through_pagination_and_late_import(db):
    bridge = Bridge.__new__(Bridge)
    bridge._get_active_wechat_account_wxid = lambda: "a"
    cid = chat(db, "lin", "林夏")
    first = say(db, cid, "我俩是同学", 10)
    future = say(db, cid, "咱俩是同学", 40)
    late = say(db, cid, "我们俩是同学", 20)
    peer = bridge.build_relationship_graph(cid)["data"]["peer_id"]
    entry, = bridge.get_relationship_timeline(peer, as_of=20)["data"]
    assert entry["evidence_count"] == 2
    key = entry["claim_id"]
    read = bridge.get_relationship_evidence
    page, = read(key, limit=1, as_of=20)["data"]
    assert page["message_id"] == late
    last, = read(key, before_id=late, as_of=20)["data"]
    assert last["message_id"] == first
    assert not read(key, message_id=future, as_of=20)["data"]
    assert read(key, message_id=future, as_of=40)["data"][0]["message_id"] == future
    assert not read(key, as_of="20")["ok"]


def test_closure_rejection_replay_and_edit(db):
    g = RelationshipGraph("a")
    c = chat(db, "one", "林同学")
    say(db, c, "我俩成了室友", 10)
    close = say(db, c, "我们俩不再是室友了", 20)
    peer = g.build_batch(c)["peer_id"]
    other = g.build_batch(chat(db, "two", "其他人"))["peer_id"]
    key = g.periods(c)["periods"][0]["end"]["claim_id"]
    with pytest.raises(ValueError):
        g.correct(key, 1, object_id=other)
    g.correct(key, 1, reject=True)
    db.execute("UPDATE graph_checkpoint SET version=?", (VERSION - 1,))
    g.build_batch(c)
    assert labels(g, peer, 30) == [("室友", 0)] and not g.periods(c)["periods"][0]["end"]
    db.execute("UPDATE messages SET content='我俩开始同住了' WHERE id=?", (close,))
    g.build_batch(c)
    assert labels(g, peer, 30) == [("同住", 1)] and not g.evidence(key)


@pytest.mark.parametrize("reverse", [False, True])
def test_equal_second_conflict_does_not_pick_import_order(db, reverse):
    c = chat(db, "peer", "林同学")
    values = ["我们俩开始合租了", "我们俩结束合租了"]
    for i, text in enumerate(reversed(values) if reverse else values):
        say(db, c, text, 100, bool(i))
    graph = RelationshipGraph("a")
    peer = graph.build_batch(c)["peer_id"]
    assert graph.periods(c)["periods"][0]["status"] == "conflict"
    assert not labels(graph, peer, 100)
    say(db, c, "咱俩又开始合租了", 101)
    graph.build_batch(c)
    assert labels(graph, peer, 101) == [("合租", 0)]


def test_end_without_beginning_and_bridge_isolation(db):
    c = chat(db, "peer", "林同学")
    end = say(db, c, "我们俩不再是室友了", 40)
    say(db, c, "咱俩不再是室友了", 41)
    bridge = Bridge.__new__(Bridge)
    bridge._get_active_wechat_account_wxid = lambda: "a"
    peer = bridge.build_relationship_graph(c)["data"]["peer_id"]
    period, = bridge.get_relationship_periods(c)["data"]["periods"]
    assert not period["first"] and period["end"]["message_id"] == end and period["evidence_count"] == 2
    assert not bridge.get_relationship_timeline(peer, as_of=39)["data"]
    assert not bridge.get_relationship_periods(c, before="10")["ok"]
    assert not bridge.get_relationship_periods(c, limit=0)["ok"]
    assert bridge.get_relationship_evidence(period["end"]["claim_id"], message_id=end)["data"]
    bridge._get_active_wechat_account_wxid = lambda: "b"
    assert not bridge.get_relationship_periods(c)["ok"]
    assert bridge.get_relationship_evidence(period["end"]["claim_id"], message_id=end)["data"] == []


@pytest.mark.parametrize("text", [
    "咱俩不是同事", "我们俩开始合租了吗", "我们俩要不要合租", "我打算和你合租",
    "他说咱俩结束合租了", "我们俩可能不再是室友了", "咱俩开始合租了吧", "我们俩好久没发消息了",
])
def test_no_timeline_change_from_uncertain_messages(text):
    assert extract(text) is None
