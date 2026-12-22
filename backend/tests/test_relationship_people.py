"""人物导航只读当前账号仍可见的来源，不用先触发建图。"""

import pytest

from app.services.relationship_graph import RelationshipGraph
from app.webview.bridge import Bridge
from relationship_samples import chat, isolated_db as db, say


def test_open_before_or_after_background_build_is_read_only(db):
    bridge = Bridge.__new__(Bridge)
    bridge._get_active_wechat_account_wxid = lambda: "a"
    cid = chat(db, "lin", "旧称呼")
    say(db, cid, "咱俩是同事")
    previous = db.total_changes
    assert bridge.get_relationship_overview()["data"] == {"focus_id": None, "edges": [], "next_offset": None}
    assert bridge.get_relationship_people()["data"] == {"people": [], "next_after_id": None}
    assert db.total_changes == previous
    built = bridge.build_relationship_graph()["data"]
    assert bridge.build_relationship_graph()["data"]["idle"]
    db.execute("UPDATE conversations SET display_name='林先生' WHERE id=?", (cid,))
    previous = db.total_changes
    home = bridge.get_relationship_overview()["data"]
    assert home["focus_id"] == built["owner_id"]
    me, peer = bridge.get_relationship_people()["data"]["people"]
    assert me["identity_kind"] == "self" and me["can_analyze"] and me["node_id"] == home["focus_id"]
    assert peer == {"identity_kind": "private", "can_analyze": True, "conversation_id": cid,
                    "node_id": built["peer_id"], "display_name": "林先生"}
    edge, = home["edges"]
    assert all(edge[k] == value for k, value in peer.items())
    assert not bridge.get_relationship_people("旧称呼")["data"]["people"]
    assert bridge.get_relationship_overview(peer["node_id"])["data"]["edges"][0]["identity_kind"] == "self"
    assert db.total_changes == previous
    bridge._get_active_wechat_account_wxid = lambda: "b"
    assert not bridge.get_relationship_people()["data"]["people"]
    assert not bridge.get_relationship_overview(peer["node_id"])["ok"]
    assert not bridge.get_relationship_overview()["data"]["edges"]


def test_search_aliases_and_page_through_identical_names(db):
    graph = RelationshipGraph("a")
    ids = []
    for key, name in (("u1", "小王"), ("u2", "王明"), ("u3", "小王")):
        cid = chat(db, key, name)
        say(db, cid, "你好")
        ids.append(graph.build_batch(cid)["peer_id"])
    db.execute("UPDATE conversations SET nickname='ＡＬＩＣＥ  同学',remark='同桌' WHERE username='u2'")
    db.executemany(
        """INSERT INTO contacts(account_wxid,username,nickname,alias,remark,is_deleted)
           VALUES (?,?,'朋友',?,?,?)""",
        [("a", "u1", "Girl101", "王同学", 0), ("a", "u3", "Hidden", "不可见", 1),
         ("b", "u1", "Other", "另一账号", 0)],
    )
    page = graph.people("小王", limit=1)
    assert page["next_after_id"] == ids[0]
    second = graph.people("小王", after_id=page["next_after_id"], limit=1)
    assert second["people"][0]["node_id"] == ids[2] and second["next_after_id"] is None
    for term in ("girl", "朋友", "同学"):
        assert graph.people(term)["people"][0]["node_id"] == ids[0]
    for term in ("Alice 同学", "同桌"):
        assert graph.people(term)["people"][0]["node_id"] == ids[1]
    for term in ("另一账号", "不可见", "Hidden", "%", "_"):
        assert not graph.people(term)["people"]
    assert [p["node_id"] for p in graph.people("同学")["people"]] == ids[:2]


def test_navigation_requires_current_evidence_and_private_interaction(db):
    g = RelationshipGraph("a")
    cid = chat(db, "lin", "林夏")
    source = say(db, cid, "周宁是我的室友", 100)
    card = say(db, cid, '<msg username="wxid_y" nickname="阿青"/>', 105)
    db.execute("UPDATE messages SET message_type=42 WHERE id=?", (card,))
    lin = g.build_batch(cid)["peer_id"]
    assert not g.people("周宁")["people"]
    pending, = g.pending()
    g.correct(pending["claim_id"], 1)
    mention, = g.people("周宁")["people"]
    assert mention["identity_kind"] == "mention" and not mention["can_analyze"]
    assert not g.people("阿青", as_of=104)["people"]
    target, = g.people("阿青", as_of=105)["people"]
    assert target["identity_kind"] == "card" and not target["can_analyze"]
    assert all(not e["can_analyze"] for e in g.overview(lin)["edges"])
    c2 = chat(db, "wxid_y", "陈青")
    assert g.build_batch(c2)["peer_id"] == target["node_id"]
    assert not g.people("陈青")["people"][0]["can_analyze"]
    photo = say(db, c2, "[图片]", 150)
    db.execute("UPDATE messages SET message_type=3 WHERE id=?", (photo,))
    assert g.people("陈青")["people"][0]["can_analyze"]
    assert not g.people("陈青", as_of=149)["people"][0]["can_analyze"]
    g.correct(pending["claim_id"], 2, object_id=target["node_id"])
    assert not g.people("周宁")["people"]
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (c2,))
    assert not g.people("陈青")["people"]
    assert not g.overview(lin)["edges"]
    db.execute("DELETE FROM messages WHERE id IN (?,?)", (source, card))
    assert [p["identity_kind"] for p in g.people()["people"]] == ["self"]


def test_deleted_hidden_and_denied_sources_never_resurface_in_search(db):
    g = RelationshipGraph("a")
    cid = chat(db, "test", "测试")
    source = say(db, cid, "朋友提到了某人")
    claim = g.record(source, "认识", key="p", name="提及者")
    assert g.people("提及者")["people"]
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (cid,))
    assert not g.people("提及者")["people"]
    db.execute("UPDATE conversations SET is_deleted=0 WHERE id=?", (cid,))
    g.correct(claim, 1, reject=True)
    assert not g.people("提及者")["people"]
    g.record(source, "认识", key="q", name="另一位")
    db.execute("DELETE FROM messages WHERE id=?", (source,))
    assert not g.people("另一位")["people"]


def test_search_miss_does_not_scan_every_claim_for_every_mention(db):
    g = RelationshipGraph("a")
    cid = chat(db, "lin", "林夏")
    for i in range(400):
        say(db, cid, "周宁是我的室友", i)
    assert g.build_batch(cid, 500)["matched"] == 400
    db.execute("UPDATE graph_claim SET state='active' WHERE id%2=1")
    remaining = 300

    def progress():
        nonlocal remaining
        remaining -= 1
        return remaining < 0

    db.set_progress_handler(progress, 1000)
    try:
        assert not g.people("没有这个人")["people"]
        assert len(g.people("周宁", limit=100)["people"]) == 100
    finally:
        db.set_progress_handler(None, 0)


@pytest.mark.parametrize("bad", [True, -1, 2**63, "100", 0.5])
def test_invalid_time_and_pagination_are_rejected_even_before_build(db, bad):
    g = RelationshipGraph("a")
    for action in (lambda: g.overview(as_of=bad), lambda: g.people(as_of=bad),
                   lambda: g.people(after_id=bad), lambda: g.overview(offset=bad),
                   lambda: g.people(limit=bad), lambda: g.people(query="x" * 101)):
        with pytest.raises(ValueError):
            action()
