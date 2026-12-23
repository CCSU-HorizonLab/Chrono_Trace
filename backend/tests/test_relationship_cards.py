"""名片按实际消息回查。收发方向均以当前账号为基准。"""

import json

from app.services.relationship_graph import RelationshipGraph
from app.webview.bridge import Bridge
from relationship_samples import chat, isolated_db as db, say


def card(db, cid, target, at, mine=True, nickname="阿青"):
    xml = f'<msg username="{target}" nickname="{nickname}" bigheadimgurl="private-url"/>'
    mid = say(db, cid, xml, at, mine)
    db.execute("UPDATE messages SET message_type=42 WHERE id=?", (mid,))
    return mid


def test_distinguishes_the_person_on_the_card_from_the_chat_peer_and_preserves_each_send(db):
    g = RelationshipGraph("a")
    c1, c2, c3 = (chat(db, key, label) for key, label in
                  [("lin", "小林"), ("lin2", "小林"), ("wxid_chen", "陈青")])
    one = card(db, c1, "wxid_chen", 100)
    two = card(db, c1, "wxid_chen", 100)
    other = card(db, c2, "wxid_chen", 95)
    incoming = card(db, c1, "wxid_chen", 105, False)
    unrelated = card(db, c1, "wxid_different", 110)
    p, q, who = (g.build_batch(c)["peer_id"] for c in (c1, c2, c3))
    start = db.total_changes
    all_cards = g.card_history(who, as_of=105)
    assert all_cards["complete"] and all_cards["next_before"] is None
    assert [x["message_id"] for x in all_cards["entries"]] == [incoming, two, one, other]
    assert [x["direction"] for x in all_cards["entries"]] == ["received", "sent", "sent", "sent"]
    assert {x["peer_id"] for x in all_cards["entries"]} == {p, q}
    assert {x["peer_name"] for x in all_cards["entries"]} == {"小林"}
    assert {x["card_name"] for x in all_cards["entries"]} == {"陈青"}
    assert not g.card_history(who, role="peer")["entries"]
    assert not g.card_history(p, role="card")["entries"]
    page = g.card_history(who, direction="sent", limit=1, as_of=100)
    assert page["next_before"] == [100, two]
    rest = g.card_history(who, direction="sent", as_of=page["as_of"], before=page["next_before"])
    assert [x["message_id"] for x in rest["entries"]] == [one, other]
    assert page["entries"][0]["claim_id"] == rest["entries"][0]["claim_id"]
    assert not g.card_history(who, direction="received", as_of=104)["entries"]
    peer = g.card_history(p, role="peer", direction="sent")
    assert [x["message_id"] for x in peer["entries"]] == [unrelated, two, one]
    for item in all_cards["entries"]:
        evidence, = g.evidence(item["claim_id"], message_id=item["message_id"], as_of=105)
        assert evidence["content"] == "[名片]" and evidence["conversation_id"] == item["conversation_id"]
    assert not any(t in json.dumps([all_cards, peer], ensure_ascii=False)
                   for t in ("wxid_", "private-url", "<msg", "加好友", "认识", "见面"))
    assert db.total_changes == start


def test_recheck_after_late_import_rename_hide_edit_delete_and_undo(db):
    g = RelationshipGraph("a")
    c = chat(db, "lin", "小林")
    mid = card(db, c, "wxid_chen", 100)
    peer = g.build_batch(c)["peer_id"]
    item, = g.card_history(peer, role="peer")["entries"]
    who = item["card_id"]
    assert item["card_name"] == "阿青"
    assert not g.people("阿青")["people"][0]["can_analyze"]
    assert g.card_history(who)["entries"] == [item]
    target = chat(db, "wxid_chen", "陈青")
    assert g.build_batch(target)["peer_id"] == who
    db.execute("UPDATE conversations SET display_name='林同学' WHERE id=?", (c,))
    renamed, = g.card_history(who)["entries"]
    assert renamed["peer_name"] == "林同学" and renamed["card_name"] == "陈青"
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (c,))
    assert not g.card_history(who)["entries"]
    db.execute("UPDATE conversations SET is_deleted=0 WHERE id=?", (c,))
    claim = item["claim_id"]
    g.correct(claim, 1, reject=True)
    assert not g.card_history(who)["entries"]
    g.restore(claim, 2, 1)
    assert g.card_history(who)["entries"][0]["revision"] == 3
    replacement = g.build_batch(chat(db, "other", "陈同学"))["peer_id"]
    g.correct(claim, 3, object_id=replacement)
    assert not g.card_history(who)["entries"]
    assert g.card_history(replacement)["entries"][0]["card_name"] == "陈同学"
    g.restore(claim, 4, 3)
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (target,))
    assert not g.card_history(peer, role="peer")["entries"]
    db.execute("UPDATE conversations SET is_deleted=0 WHERE id=?", (target,))
    db.execute("UPDATE messages SET is_sender=0 WHERE id=?", (mid,))
    assert not g.card_history(who)["entries"] and not g.card_history(who)["complete"]
    g.build_batch(c)
    assert g.card_history(who)["entries"][0]["direction"] == "received"
    db.execute("DELETE FROM messages WHERE id=?", (mid,))
    assert not g.card_history(who)["entries"]


def test_scan_progress_uses_eligible_cards_at_cutoff_and_never_blocks_on_plain_text(db):
    g = RelationshipGraph("a")
    c = chat(db, "lin", "小林")
    card(db, c, "wxid_chen", 90)
    peer = g.build_batch(c)["peer_id"]
    who = g.card_history(peer, "peer")["entries"][0]["card_id"]
    hidden = chat(db, "hidden", "隐藏")
    for cid in (chat(db, "lin", "小林", "b"), chat(db, "group", "群", kind="group"),
                chat(db, "filehelper", "助手"), hidden):
        card(db, cid, "wxid_chen", 80)
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (hidden,))
    say(db, c, "待建图文本", 91)
    assert g.card_history(who, as_of=95)["complete"]
    pending = chat(db, "other", "小周")
    mid = card(db, pending, "wxid_chen", 101)
    assert g.card_history(who, as_of=100)["complete"]
    assert g.card_history(peer, role="peer", as_of=101)["complete"]
    assert not g.card_history(who, as_of=101)["complete"]
    g.build_batch(pending)
    assert g.card_history(who, as_of=101)["complete"]
    assert [x["message_id"] for x in g.card_history(who)["entries"]][0] == mid
    card(db, pending, "wxid_chen", 10)
    assert not g.card_history(who, as_of=95)["complete"]
    g.build_batch(pending)
    assert len(g.card_history(who, as_of=95)["entries"]) == 2


def test_bridge_validates_scope_paging_and_input_types(db):
    bridge = Bridge.__new__(Bridge)
    bridge._get_active_wechat_account_wxid = lambda: "a"
    c = chat(db, "lin", "小林")
    card(db, c, "wxid_chen", 100)
    result = bridge.build_relationship_graph(c)["data"]
    read = bridge.get_relationship_card_history
    peer = result["peer_id"]
    target = read(peer, "peer")["data"]["entries"][0]["card_id"]
    assert read(target, direction="sent")["ok"]
    for v in [True, 0, -1, 2**63, "9", result["owner_id"]]:
        assert not read(v)["ok"]
    for kwargs in ({"role": "peer"}, {"role": "unknown"}, {"direction": 0}, {"as_of": False},
                   {"limit": 0}, {"limit": 101}, {"before": [10]}, {"before": [-1, 1]},
                   {"before": [10, 0]}, {"before": [10, True]}, {"before": [2**63, 1]}):
        assert not read(target, **kwargs)["ok"]
    bridge._get_active_wechat_account_wxid = lambda: "b"
    assert not read(target)["ok"] and not read(peer, "peer")["ok"]
    accounts = iter(("a", "b"))
    bridge._get_active_wechat_account_wxid = lambda: next(accounts)
    assert not read(target)["ok"]


def test_ordinary_text_with_a_similar_predicate_is_not_a_card(db):
    g = RelationshipGraph("a")
    c, t = chat(db, "lin", "小林"), chat(db, "zhou", "周宁")
    mid = say(db, c, "我上次给你发过名片", mine=True)
    peer = g.build_batch(c)["peer_id"]
    target = g.build_batch(t)["peer_id"]
    g.record(mid, "收到名片", subject_id=peer, object_id=target)
    assert not g.card_history(target)["entries"]
    assert not g.card_history(peer, role="peer")["entries"]


def test_no_username_fallback_or_stale_card_before_later_chat_finishes_building(db):
    g = RelationshipGraph("a")
    c = chat(db, "wxid_lin", "wxid_lin")
    card(db, c, "wxid_chen", 100, nickname="wxid_chen")
    peer = g.build_batch(c)["peer_id"]
    item, = g.card_history(peer, "peer")["entries"]
    assert "wxid_" not in json.dumps(item)
    target = chat(db, "wxid_chen", "陈青")
    assert g.card_history(peer, "peer")["entries"][0]["card_name"] == "陈青"
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (target,))
    assert not g.card_history(peer, "peer")["entries"]


def test_card_lookup_does_not_scan_unrelated_messages(db):
    g = RelationshipGraph("a")
    c = chat(db, "lin", "小林")
    card(db, c, "wxid_chen", 50)
    peer = g.build_batch(c)["peer_id"]
    who = g.card_history(peer, "peer")["entries"][0]["card_id"]
    db.execute(
        """WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<40000)
           INSERT INTO messages(conversation_id,talker,is_sender,message_type,content,timestamp,created_at)
           SELECT ?,'lin',i%2,1,'问候',i,1 FROM n""", (c,),
    )
    # 每千条虚拟机指令检查一次。两次查询合计不应随普通文本量线性增长。
    remaining = 50

    def progress():
        nonlocal remaining
        remaining -= 1
        return remaining < 0

    db.set_progress_handler(progress, 1000)
    try:
        assert g.card_history(who)["complete"]
        assert len(g.card_history(peer, "peer")["entries"]) == 1
    finally:
        db.set_progress_handler(None, 0)
