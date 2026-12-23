"""全是虚构对话。验证对象差异、阶段变化、样本不足和原文可见性。"""

import json

import pytest

from app.services.relationship_graph import RelationshipGraph
from app.services.relationship_graph.behavior import MESSAGE_CAP, SCENES, WINDOW, scene_of
from app.webview.bridge import Bridge
from relationship_samples import chat, isolated_db as db, say

DAY = 86400
NOW = 200 * DAY
REQUEST = "可以帮我看看这份文件吗？"


def replies(db, cid, texts, *, since=NOW - 7 * DAY, incoming=REQUEST):
    ids = []
    for i, text in enumerate(texts):
        at = since + i * 600 + (i % 2) * DAY
        ids.append((say(db, cid, incoming, at), say(db, cid, text, at + 60, True)))
    return ids


@pytest.mark.parametrize("text,expected", [
    ("要不要一起吃晚饭？", "planning"), ("方便把笔记发我吗？", "request"),
    ("我今天很难过", "support"), ("别再联系我了", "boundary"), ("到家了", "general"),
    ("别再让我帮忙了", "boundary"),
])
def test_coarse_scene(text, expected):
    assert scene_of(text) == expected


def test_equal_weight_baseline_excludes_target_future_hidden_and_other_accounts(db):
    graph = RelationshipGraph("a")
    target = chat(db, "first", "同名")
    short, long = chat(db, "second", "同名"), chat(db, "third", "秘密称呼")
    replies(db, target, ["好"] * 6)
    replies(db, short, ["没问题"] * 30)
    replies(db, long, ["不好意思我帮不了"] * 4)
    replies(db, long, ["不行"] * 8, since=NOW + DAY)
    replies(db, short, ["另一个场景里的说法"] * 8, incoming="明天要不要一起看展？", since=NOW - 20 * DAY)
    hidden = chat(db, "hidden", "隐藏")
    for cid in (hidden, chat(db, "first", "同名", "b"), chat(db, "filehelper", "助手"),
                chat(db, "group", "群组", kind="group")):
        replies(db, cid, ["这条不能污染基线"] * 20)
    replies(db, chat(db, "old", "旧记录"), ["不能污染基线"] * 20, since=NOW - WINDOW - 5 * DAY)
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (hidden,))
    graph.build_batch(target)
    item = graph.behavior(target, "request", NOW)
    assert item["status"] == "ready" and item["current"]["sample_count"] == 6
    assert item["current"]["style"]["mean_chars"] == 1
    assert item["baseline"]["sample_count"] == 34 and item["baseline"]["contact_count"] == 2
    assert item["baseline"]["style"]["mean_chars"] == (3 + len("不好意思我帮不了")) / 2
    assert item["baseline"]["style"]["courtesy_rate"] == .5
    assert item["difference"]["courtesy_rate"] == -.5
    assert item["choice_difference"] == {"accept": .5, "decline": -.5, "defer": 0, "unknown": 0}
    assert item["change"] is None and item["choice_change"] is None
    data = json.dumps(item, ensure_ascii=False)
    assert all(t not in data for t in ("秘密称呼", "同名", "我帮不了", "这份文件", "没问题"))
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (short,))
    single = graph.behavior(target, "request", NOW)
    assert single["status"] == "insufficient_baseline" and not single["baseline"]["style"]
    assert single["choice_difference"] is None and single["difference"] is None


def test_explicit_stage_bounds_and_prior_choices_survive_late_import(db):
    g = RelationshipGraph("a")
    target = chat(db, "person", "林同学")
    replies(db, target, ["我没空"] * 6, since=NOW - 30 * DAY)
    replies(db, target, ["再看看"] * 6)
    g.build_batch(target)
    assert g.behavior(target, "request", NOW)["current"]["sample_count"] == 12
    mid = say(db, target, "咱俩开始合租了", NOW - 10 * DAY)
    g.build_batch(target)
    item = g.behavior(target, "request", NOW)
    assert item["window"]["boundary"] == "statement" and item["window"]["from"] == NOW - 10 * DAY
    assert item["current"]["choices"]["defer"] == item["prior"]["choices"]["decline"] == 6
    assert item["choice_change"]["decline"] == -1 and item["choice_change"]["defer"] == 1
    assert item["change"]["mean_chars"] == 0 and item["difference"] is None
    assert g.behavior(target, "request", NOW - 11 * DAY)["current"]["sample_count"] == 6
    db.execute("DELETE FROM messages WHERE id=?", (mid,))
    item = g.behavior(target, "request", NOW)
    assert item["window"]["boundary"] == "sampling_window" and item["change"] is None


def test_adjacent_first_reply_only_and_unknown_is_not_decline(db):
    g = RelationshipGraph("a")
    c = chat(db, "peer", "林同学")
    for n, answer in enumerate(("可以，但是明天要上课", "好？", "这是什么意思", "我再想想", "不去", "没问题")):
        at = NOW - 3600 + 300 * n
        say(db, c, REQUEST, at)
        say(db, c, answer, at + 30, True)
        say(db, c, "可以", at + 32, True)
    say(db, c, REQUEST, NOW - 50)
    say(db, c, "[转账]已收款", NOW - 49, True)
    say(db, c, "行", NOW - 48, True)
    say(db, c, REQUEST, NOW - 30)
    say(db, c, "行", NOW - 30, True)
    say(db, c, REQUEST, NOW - 2 * DAY)
    say(db, c, "行", NOW - 2 * DAY + 2000, True)
    g.build_batch(c)
    result = g.behavior(c, "request", NOW)
    assert result["current"]["choices"] == {"accept": 1, "decline": 1, "defer": 1, "unknown": 3}
    assert result["current"]["sample_count"] == 6 and result["current"]["active_days"] == 1
    assert result["status"] == "insufficient_target" and result["choice_difference"] is None


def test_private_example_checks_both_messages_on_every_read(db):
    bridge = Bridge.__new__(Bridge)
    bridge._get_active_wechat_account_wxid = lambda: "a"
    c, other = chat(db, "one", "甲"), chat(db, "two", "乙")
    ids = replies(db, c, ["可以"] * 8)
    outsider, = replies(db, other, ["好"])
    for cid in (c, other):
        bridge.build_relationship_graph(cid)
    data = bridge.get_relationship_behavior(c, "request", NOW)["data"]
    point = data["current"]["examples"][0]
    example = bridge.get_relationship_behavior_example
    pair = point["incoming_id"], point["message_id"]
    assert pair in ids and example(c, *pair)["data"]["reply"]["content"] == "可以"
    assert not example(c, *outsider)["data"] and not example(c, pair[0], outsider[1])["data"]
    say(db, c, "新的上下文", point["timestamp"] - 10)
    assert not example(c, *pair)["data"]
    assert bridge.get_relationship_behavior(c, "request", NOW)["data"]["current"]["sample_count"] == 7
    assert not bridge.get_relationship_behavior(c, "unknown", NOW)["ok"]
    assert not bridge.get_relationship_behavior(c, "request", -1)["ok"]
    bridge._get_active_wechat_account_wxid = lambda: "b"
    assert not bridge.get_relationship_behavior(c, "request", NOW)["ok"] and not example(c, *ids[0])["data"]


@pytest.mark.parametrize("at", [10, 20])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("media", [False, True])
def test_ties_at_either_end_are_not_decision_evidence_in_any_import_order(db, at, reverse, media):
    g = RelationshipGraph("a")
    c = chat(db, "lin", "林夏")
    lines = [(REQUEST, 10, False), ("好", 20, True), ("有空吗？" if at == 10 else "不行", at, at == 20)]
    order = reversed(lines) if reverse else lines
    ids = {text: say(db, c, text, ts, mine) for text, ts, mine in order}
    other = ids[lines[-1][0]]
    if media:
        db.execute("UPDATE messages SET message_type=3 WHERE id=?", (other,))
    g.build_batch(c)
    for scene in ("request", "planning", "general"):
        assert g.behavior(c, scene, 20)["current"]["sample_count"] == 0
    assert not g.behavior_example(c, ids[REQUEST], ids["好"])
    db.execute("DELETE FROM messages WHERE id=?", (other,))
    assert g.behavior(c, "request", 20)["current"]["choices"]["accept"] == 1
    assert g.behavior_example(c, ids[REQUEST], ids["好"], 20)


def test_clip_boundary_and_long_truncated_reply_do_not_manufacture_acceptance(db):
    g = RelationshipGraph("a")
    c = chat(db, "lin", "林夏")
    extra = say(db, c, "有空吗？", 10)
    incoming = say(db, c, REQUEST, 10)
    reply = say(db, c, "好", 20, True)
    for i in range(MESSAGE_CAP - 2):
        say(db, c, "补充", 30 + i, True)
    g.build_batch(c)
    data = g.behavior(c, "request", 500)
    assert data["limits"]["current_clipped"] and data["current"]["sample_count"] == 0
    db.execute("DELETE FROM messages WHERE id=?", (extra,))
    assert g.behavior(c, "request", 500)["current"]["sample_count"] == 1
    db.execute("UPDATE messages SET content=? WHERE id=?", ("好" + " " * 320 + "像不行", reply))
    g.build_batch(c)
    assert not g.behavior(c, "request", 500)["current"]["sample_count"]
    assert not g.behavior_example(c, incoming, reply)


def test_example_bridge_honors_cutoff_and_rejects_invalid_ids(db):
    bridge = Bridge.__new__(Bridge)
    bridge._get_active_wechat_account_wxid = lambda: "a"
    c = chat(db, "lin", "林夏")
    first, last = say(db, c, REQUEST, 10), say(db, c, "我来", 15, True)
    bridge.build_relationship_graph(c)
    read = bridge.get_relationship_behavior_example
    assert read(c, first, last, as_of=14) == {"ok": True, "data": None}
    assert read(c, first, last, as_of=15)["data"]["reply"]["content"] == "我来"
    assert not read(c, first, last, as_of=True)["ok"]
    for invalid in (True, -1, 2**64, "1"):
        assert not read(c, invalid, last)["ok"]


def test_sample_budget_and_no_side_effects_in_callers_transaction(db):
    g = RelationshipGraph("a")
    c = chat(db, "peer", "林同学")
    replies(db, c, ["谢谢你"] * MESSAGE_CAP, since=NOW - 20 * DAY)
    g.build_batch(c)
    db.execute("BEGIN")
    changes = db.total_changes
    try:
        result = g.behavior(c, "request", NOW)
        assert result["limits"]["current_clipped"] and result["current"]["sample_count"] <= MESSAGE_CAP // 2
        assert db.in_transaction and db.total_changes == changes
    finally:
        db.rollback()


def test_scene_overview_reads_each_window_once_and_agrees_with_details(db):
    g = RelationshipGraph("a")
    target = chat(db, "one", "林夏")
    other = [chat(db, key, "对照联系人") for key in ("two", "three")]
    for cid in (target, *other):
        replies(db, cid, ["好"] * 6 if cid == target else ["不好意思我没空"] * 6)
        replies(db, cid, ["再看看"] * 6, since=NOW - 6 * DAY + 90, incoming="明天有空吗？")
        replies(db, cid, ["慢慢来"] * (2 if cid == target else 6), since=NOW - 5 * DAY + 180,
                incoming="最近压力好大")
    replies(db, target, ["我没空"] * 6, since=NOW - 25 * DAY)
    replies(db, target, ["好呀"] * 6, since=NOW - 9 * DAY, incoming="我到家了")
    say(db, target, "咱俩开始合租了", NOW - 10 * DAY)
    g.build_batch(target)
    calls = []
    db.set_trace_callback(calls.append)
    try:
        overview = g.behavior_overview(target, NOW)
    finally:
        db.set_trace_callback(None)
    windows = [sql for sql in calls if "FROM messages WHERE conversation_id=" in sql
               and f"ORDER BY timestamp DESC,id DESC LIMIT {MESSAGE_CAP + 1}" in sql]
    assert len(windows) == 4
    assert [sum(f"conversation_id={cid} " in sql for sql in windows) for cid in (target, *other)] == [2, 1, 1]
    assert overview["window"]["boundary"] == "statement"
    scenes = overview["scenes"]
    assert tuple(scenes) == SCENES
    assert scenes["request"]["choice_change"]["accept"] == 1
    assert scenes["request"]["choice_difference"]["decline"] == -1
    assert scenes["planning"]["choice_difference"]["defer"] == 0
    assert scenes["general"]["status"] == "insufficient_baseline"
    assert scenes["support"]["status"] == "insufficient_target" and scenes["support"]["current_count"] == 2
    assert scenes["boundary"]["current_count"] == 0 and scenes["boundary"]["difference"] is None
    for scene, row in scenes.items():
        detail = g.behavior(target, scene, NOW)
        assert all(overview[k] == detail[k] for k in ("window", "limits", "as_of", "conversation_id"))
        for k in ("status", "difference", "change", "choice_difference", "choice_change"):
            assert row[k] == detail[k]
        for k in ("current", "prior", "baseline"):
            assert row[k + "_count"] == detail[k]["sample_count"]
        assert row["baseline_peers"] == detail["baseline"]["contact_count"]
    data = json.dumps(overview, ensure_ascii=False)
    assert all(w not in data for w in ("examples", "message_id", "对照联系人", "我没空", "林夏", "压力好大"))


def test_scene_overview_respects_pending_history_restore_and_account_boundaries(db, monkeypatch):
    from app.services.relationship_graph import behavior

    bridge = Bridge.__new__(Bridge)
    bridge._get_active_wechat_account_wxid = lambda: "a"
    target = chat(db, "one", "小林")
    replies(db, target, ["好"] * 6)
    replies(db, target, ["不行"] * 6, since=NOW - 30 * DAY)
    bridge.build_relationship_graph(target)
    read = bridge.get_relationship_behavior_overview
    before = read(target, NOW)["data"]
    assert before["scenes"]["request"]["current_count"] == 12
    say(db, target, "我们俩开始合租了", NOW - 12 * DAY)
    with monkeypatch.context() as patch:
        patch.setattr(behavior, "_peers", lambda *args: pytest.fail("补导时不能读取对照私聊"))
        preview = read(target, NOW)["data"]
        for row in preview["scenes"].values():
            assert row["status"] == "graph_pending" and row["baseline_count"] == 0
            assert not any(row[k] for k in ("difference", "change", "choice_difference", "choice_change"))
    bridge.build_relationship_graph(target)
    after = read(target, NOW)["data"]
    assert after["scenes"]["request"]["choice_change"]["accept"] == 1
    assert read(target, NOW - 14 * DAY)["data"]["scenes"]["request"]["current_count"] == 6
    key = bridge.get_relationship_periods(target, NOW)["data"]["periods"][0]["first"]["claim_id"]
    bridge.correct_relationship(key, 1, reject=True)
    assert read(target, NOW)["data"] == before
    bridge.restore_relationship(key, 2, 1)
    assert read(target, NOW)["data"] == after
    assert not read(target, -1)["ok"] and not read(target, True)["ok"]
    bridge._get_active_wechat_account_wxid = lambda: "b"
    assert not read(target, NOW)["ok"]
    bridge._get_active_wechat_account_wxid = lambda: "a"
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (target,))
    assert not read(target, NOW)["ok"]
