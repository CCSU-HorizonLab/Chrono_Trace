"""使用虚构的两段私聊，经过真实范围解析、建议装配、解析和发送清单。"""

import hashlib
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from app.services.realtime import relationship_context
from app.services.realtime.generation_context import apply_generation_scope, resolve_generation_scope
from app.services.realtime.llm_engine import LLMSuggestionEngine
from app.services.realtime.rag import config, context_builder
from app.services.realtime.rag.store import RagStore
from app.services.relationship_graph import RelationshipGraph
from app.services.relationship_graph.retrieval import FRESH_SECONDS, handoff_reference
from app.webview.bridge import Bridge
from relationship_samples import chat, isolated_db as db, say

LOCAL = {"api_base_url": "http://127.0.0.1:11434/v1", "model_id": "test"}
ASK = "展板标题错了，找谁改？"


@pytest.fixture
def case(db, monkeypatch):
    now = int(time.time())
    a, b = chat(db, "lin", "小林"), chat(db, "ning", "私人备注不应出现")
    db.execute("UPDATE conversations SET nickname='周宁' WHERE id=?", (b,))
    first = say(db, a, "展板源文件我交给周宁了。", now - 200)
    second = say(db, b, "收到小林的源文件了，展板改稿找我。", now - 100)
    say(db, b, "这句话是私人评价，不要告诉别人", now - 50)
    graph = RelationshipGraph("a")
    for cid in (a, b):
        graph.build_batch(cid)
    settings = config.load_rag_settings({"rag_prompt_snapshot_enabled": True})
    for module in (config, context_builder, relationship_context):
        monkeypatch.setattr(module, "load_rag_settings", lambda: settings)
    context = {"user_context": [{"role": "user", "content": ASK}]}
    apply_generation_scope(context, resolve_generation_scope(account_wxid="a", conversation_id=a))
    return SimpleNamespace(a=a, b=b, graph=graph, at=now, ids=[first, second], settings=settings,
                           context=context, engine=LLMSuggestionEngine())


def prompt(case, model=LOCAL):
    return case.engine._build_prompt("manual_request", "maintain", case.context, model)


def test_generate_and_audit_without_embedding_or_real_model(db, case, monkeypatch):
    indexer = SimpleNamespace(ensure_contact_index=lambda **kw: {"status": "pending"})
    builder = context_builder.RagContextBuilder(store=RagStore(db), indexer=indexer)
    monkeypatch.setattr(context_builder, "get_context_builder", lambda: builder)
    monkeypatch.setattr(case.engine, "_get_active_model", lambda: LOCAL)
    sent = []

    def reply(model, text, **kw):
        sent.append(text)
        return json.dumps({"reply": "可以先找周宁确认改稿安排。", "summary": "", "speeches": []})

    monkeypatch.setattr(case.engine, "_call_api", reply)
    result = case.engine.generate("manual_request", "maintain", case.context)
    text, = sent
    assert "「周宁」" in text and "改稿" in text and "核实" in text
    assert all(t not in text for t in ("私人备注", "私人评价", "收到小林", "wxid", "graph_claim"))
    assert len(text) <= 3000 and result.reply == "可以先找周宁确认改稿安排。"
    badge = result.rag_context
    assert badge["state"] == "relationship_graph" and badge["graph_message_ids"] == case.ids
    assert [case.graph.evidence(k)[0]["message_id"] for k in badge["graph_claim_ids"]] == case.ids
    row = db.execute("SELECT * FROM rag_retrieval_logs WHERE id=?", (badge["log_id"],)).fetchone()
    assert row["final_prompt_snapshot"] is None and "周宁" not in row["sent_manifest_json"]
    assert row["final_prompt_hash"] == hashlib.sha256(text.encode()).hexdigest()
    assert json.loads(row["sent_manifest_json"])["graph_claim_ids"] == badge["graph_claim_ids"]


def test_prompt_reconciles_no_hit_then_revokes_without_cache(case):
    case.context["retrieval_context"] = {"no_hit_guard": True, "query": ASK}
    case.context["_rag_debug"] = {"rag_enabled": True, "rag_no_hit_guard": True}
    text = prompt(case)
    assert "普通记忆未命中" in text and "没查到就说没查到" not in text
    manifest = case.context["_rag_sent_manifest"]
    case.graph.correct(manifest["graph_claim_ids"][1], 1, reject=True)
    assert "没查到就说没查到" in prompt(case)
    assert case.context["_rag_sent_manifest"]["graph_claim_ids"] == []
    assert case.engine._build_rag_context_summary(case.context)["state"] == "no_hit"


def test_split_receipt_shows_its_prefix_in_local_audit_only(db, case):
    db.execute("DELETE FROM messages WHERE id=?", (case.ids[1],))
    head = say(db, case.b, "收到小林的源文件了。", case.at - 90)
    tail = say(db, case.b, "展板改稿找我", case.at - 80)
    case.graph.build_batch(case.b)
    text = prompt(case)
    assert "「周宁」" in text and "收到小林" not in text and "展板改稿找我" not in text
    summary = case.engine._build_rag_context_summary(case.context)
    assert summary["graph_prefix_ids"] == [None, head]
    assert summary["graph_message_ids"] == [case.ids[0], tail]
    store = RagStore(db)
    log = store.insert_retrieval_log(account_wxid="a", conversation_id=case.a)
    case.context["_rag_log_id"] = log
    case.engine._persist_sent_manifest(case.context)
    row = db.execute("SELECT sent_manifest_json,final_prompt_snapshot FROM rag_retrieval_logs WHERE id=?", (log,)).fetchone()
    assert json.loads(row[0])["graph_prefix_ids"] == [None, head] and row[1] is None
    say(db, case.b, "另一件事", case.at - 85, True)
    assert "周宁" not in prompt(case)
    assert not case.context["_rag_sent_manifest"]["graph_prefix_ids"]
    case.graph.build_batch(case.b)
    assert "周宁" not in prompt(case)


@pytest.mark.parametrize("model,settings,ctx", [
    (None, {}, {}), ({"provider": "local"}, {}, {}),
    ({"api_base_url": "https://example.invalid/v1"}, {"rag_remote_context_redaction": False}, {}),
    ({"api_base_url": "http://localhost.example.invalid"}, {}, {}),
    (LOCAL, {"rag_privacy_mode": "strict"}, {}), (LOCAL, {"rag_enabled": False}, {}),
    (LOCAL, {"relationship_graph_mode": "off"}, {}), (LOCAL, {}, {"_legacy_prompt_chain": True}),
    (LOCAL, {}, {"_generation_scope_status": "ambiguous_contact"}),
    (LOCAL, {}, {"_generation_scope_missing": True}), (LOCAL, {}, {"_rag_conversation_id": 9999}),
    (LOCAL, {}, {"account_wxid": "b"}), (LOCAL, {}, {"conversation_id": 2}),
])
def test_privacy_scope_and_baseline_gates(case, model, settings, ctx):
    case.settings.update(settings)
    case.context.update(ctx)
    assert "周宁" not in prompt(case, model)
    assert not case.context["_rag_sent_manifest"]["graph_claim_ids"]


@pytest.mark.parametrize("question", [
    "晚饭找谁一起吃？", "展板应该找谁印刷？", "展板找谁付款？", "展板很好看", "不想找谁改展板了",
    "毕业报告找谁改？", "文件找谁改？", "帮我润色一下",
])
def test_does_not_carry_forward_old_query_or_wrong_duty(case, question):
    case.context["recent_messages"] = [{"sender_attr": "friend", "content": ASK, "timestamp": case.at}]
    case.context["user_context"] = question
    assert "周宁" not in prompt(case)


def test_latest_incoming_message_only_and_budget(case, monkeypatch):
    case.context["user_context"] = "怎么回？"
    case.context["recent_messages"] = [{"sender_attr": "friend", "content": ASK, "timestamp": case.at}]
    assert "「周宁」" in prompt(case)
    case.context["recent_messages"].append({"sender_attr": "self", "content": "先等下", "timestamp": case.at + 1})
    assert "周宁" not in prompt(case)
    case.context["user_context"] = ASK
    complete = prompt(case)
    assert "「周宁」" in complete
    monkeypatch.setattr(relationship_context, "PROMPT_LIMIT", len(complete))
    assert prompt(case) == complete
    monkeypatch.setattr(relationship_context, "PROMPT_LIMIT", len(complete) - 1)
    short = prompt(case)
    assert "周宁" not in short and "【关系图谱参考】" not in short and ASK in short
    assert {"kind": "relationship_graph", "reason": "prompt_budget"} in case.context["_rag_sent_manifest"]["excluded"]


def test_late_import_ambiguity_and_deleted_source(db, case):
    assert not handoff_reference(db, "a", case.a, ASK, case.at - 110)
    assert not handoff_reference(db, "a", case.a, ASK, case.at + FRESH_SECONDS)
    assert "周宁" in prompt(case)
    say(db, case.b, "没问题", case.at - 10)
    assert "周宁" not in prompt(case)  # 一端还未完成这一批
    case.graph.build_batch(case.b)
    assert "周宁" in prompt(case)
    duplicate = chat(db, "other", "周宁")
    assert "周宁" not in prompt(case)
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (duplicate,))
    assert "周宁" in prompt(case)
    m = say(db, case.a, "展板源文件我交给陈青了。", case.at - 5)
    case.graph.build_batch(case.a)
    assert "周宁" not in prompt(case)
    db.execute("DELETE FROM messages WHERE id=?", (m,))
    assert "周宁" in prompt(case)
    db.execute("DELETE FROM messages WHERE id=?", (case.ids[1],))
    assert "周宁" not in prompt(case)


def test_incomplete_receipt_and_different_topic(db, case):
    db.execute("UPDATE messages SET content='收到小林的展板源文件了' WHERE id=?", (case.ids[1],))
    case.graph.build_batch(case.b)
    assert "周宁" not in prompt(case)
    say(db, case.a, "我把活动预算表交给了周宁。", case.at - 50)
    say(db, case.b, "我收到了小林发来的活动预算表，后续我负责审核", case.at - 25)
    for cid in (case.a, case.b):
        case.graph.build_batch(cid)
    case.context["user_context"] = "活动预算表找谁审核？"
    assert "涉及审核" in prompt(case)


def test_duty_end_stops_the_suggestion_without_disclosing_the_change(db, case):
    assert "「周宁」" in prompt(case)
    case.context["user_context"] = "周宁已经不负责展板改稿了，找谁改？"
    assert "【关系图谱参考】" not in prompt(case)
    case.context["user_context"] = ASK
    say(db, case.b, "我不再负责展板改稿了", case.at - 10)
    case.graph.build_batch(case.b)
    text = prompt(case)
    assert all(token not in text for token in ("周宁", "不再负责", "【关系图谱参考】"))
    manifest = case.context["_rag_sent_manifest"]
    assert not manifest["graph_claim_ids"] and not manifest["graph_message_ids"]
    assert {"kind": "relationship_graph", "reason": "insufficient_evidence"} in manifest["excluded"]


def test_unrelated_question_skips_database_and_lookup_fault_degrades(case, monkeypatch):
    calls = []

    def fail():
        calls.append(1)
        raise sqlite3.OperationalError("unavailable")

    monkeypatch.setattr(relationship_context, "get_db", fail)
    case.context["user_context"] = "今天天气怎么样？"
    assert "周宁" not in prompt(case) and not calls
    case.context["user_context"] = ASK
    assert "周宁" not in prompt(case) and len(calls) == 1
    assert {"kind": "relationship_graph", "reason": "unavailable"} in case.context["_rag_sent_manifest"]["excluded"]


def test_message_frequency_is_not_evidence_of_closeness_or_offline_life(db, case):
    case.context["user_context"] = "最近聊天变少了，是不是疏远了？"
    case.context["retrieval_context"] = {"no_hit_guard": True}
    text = prompt(case)
    assert "原因未知" in text and "合租" not in text and "同住" not in text
    assert not case.context["_rag_sent_manifest"]["graph_claim_ids"]
    say(db, case.a, "咱俩是室友", case.at - 40)
    mid = say(db, case.a, "咱俩开始合租了", case.at - 20)
    case.graph.build_batch(case.a)
    text = prompt(case)
    assert "「合租」" in text and "只是可能性" in text and "核实分工" not in text
    badge = case.engine._build_rag_context_summary(case.context)
    assert badge["label"] == "已参考双方关系记录" and badge["graph_message_ids"] == [mid]
    assert "合租" not in prompt(case, {"api_base_url": "https://example.invalid"})
    say(db, case.a, "咱俩结束合租了", case.at - 1, True)
    case.graph.build_batch(case.a)
    text = prompt(case)
    assert "原因未知" in text and "室友" not in text and "合租" not in text


def test_relation_only_uses_direct_current_statements_in_this_chat(db, case):
    say(db, case.a, "咱俩是朋友", case.at - 50)
    say(db, case.a, "咱俩是同学", case.at - 40, True)
    say(db, case.a, "咱俩是同事", case.at + 3600)
    say(db, case.b, "咱俩是邻居", case.at - 30)
    for c in (case.a, case.b):
        case.graph.build_batch(c)
    case.context["user_context"] = "我们现在什么关系？"
    text = prompt(case)
    assert "「同学、朋友」" in text and "同事" not in text and "邻居" not in text and "周宁" not in text
    assert len(case.context["_rag_sent_manifest"]["graph_claim_ids"]) == 2
    case.context["user_context"] = "我和他还是同学吗？"
    assert "「同学」" in prompt(case)
    say(db, case.a, "我和你不再是同学了", case.at - 40)
    case.graph.build_batch(case.a)
    assert "图谱参考" not in prompt(case)


@pytest.mark.parametrize("question", [
    "他们联系少了，是不是疏远了？", "我想润色一下这句，最近聊天少了", "群里消息少了，怎么回事？",
    "我们俩是室友，怎么回复她？", "今天吃什么？",
])
def test_no_private_living_context_for_third_parties_or_sendable_speeches(db, case, question):
    say(db, case.a, "我俩开始合租了", case.at - 20)
    case.graph.build_batch(case.a)
    case.context["user_context"] = question
    assert "图谱参考" not in prompt(case)


@pytest.fixture
def style_case(db, case):
    request = "可以帮我看看这份报告吗？"
    for cid in (case.a, case.b, chat(db, "cc", "第三位")):
        for i in range(8):
            at = case.at - 10 * 86400 + i * 86400
            say(db, cid, request, at)
            say(db, cid, "不了" if cid == case.a else "没问题啊，收到啦谢谢你", at + 10, True)
        case.graph.build_batch(cid)
    case.context["recent_messages"] = [{"sender_attr": "friend", "content": request, "timestamp": case.at}]
    case.context["user_context"] = "按我的语气帮我回"
    case.settings["relationship_graph_mode"] = "personalized"
    return case


def test_personalized_hint_uses_only_wording_not_decision_or_other_chat(db, style_case):
    case = style_case
    text = prompt(case)
    assert "本人对当前对象的表达习惯" in text and "首句更短" in text and "较少用客套词" in text
    added = text.split("【本人对当前对象的表达习惯】", 1)[1].splitlines()[0]
    assert all(w not in added for w in ("拒绝", "不了", "收到啦谢谢你", "第三位", "周宁", "100%"))
    assert all(w not in text for w in ("收到啦谢谢你", "第三位", "周宁"))
    manifest = case.context["_rag_sent_manifest"]
    assert "graph_style" in manifest["blocks"] and not manifest["graph_claim_ids"]
    badge = case.engine._build_rag_context_summary(case.context)
    assert badge["referenced_count"] == 1
    audit = badge["graph_style"]
    assert (audit["scene"], audit["sample_count"], audit["baseline_peers"]) == ("request", 8, 2)
    for pair in audit["examples"]:
        assert case.graph.behavior_example(case.a, *pair)["reply"]["content"] == "不了"
    store = RagStore(db)
    log = store.insert_retrieval_log(account_wxid="a", conversation_id=case.a, query_text="q")
    case.context["_rag_log_id"] = log
    case.engine._persist_sent_manifest(case.context)
    row = db.execute("SELECT sent_manifest_json,final_prompt_snapshot FROM rag_retrieval_logs WHERE id=?", (log,)).fetchone()
    assert json.loads(row[0])["graph_style"] == audit and row[1] is None
    assert "不了" not in row[0] and "谢谢你" not in row[0]


def test_generated_style_manifest_and_observation_reach_feedback_stats(db, style_case, monkeypatch):
    from app.services.realtime.suggestion_observer import record_observation

    case = style_case
    indexer = SimpleNamespace(ensure_contact_index=lambda **kw: {"status": "pending"})
    builder = context_builder.RagContextBuilder(store=RagStore(db), indexer=indexer)
    monkeypatch.setattr(context_builder, "get_context_builder", lambda: builder)
    monkeypatch.setattr(case.engine, "_get_active_model", lambda: LOCAL)

    def reply(model, text, **kw):
        assert "首句更短" in text
        return json.dumps({"reply": "", "summary": "简短回复", "speeches": ["发我看看", "我先看看"]})

    monkeypatch.setattr(case.engine, "_call_api", reply)
    result = case.engine.generate("manual_request", "maintain", case.context)
    assert result.rag_context["graph_style"]["scene"] == "request"
    sid = db.execute(
        """INSERT INTO realtime_suggestions(account_wxid,batch_id,trigger_type,intent,summary,speeches,created_at)
           VALUES('a','test','manual_request','maintain',?,?,?)""",
        (result.summary, json.dumps(result.speeches), case.at),
    ).lastrowid
    builder.attach_log_to_suggestion(result.rag_log_id, sid)
    for event in ("shown", "rewritten"):
        record_observation(db, suggestion_id=sid, event_type=event, account_wxid="a")
    report = case.graph.feedback(case.a)
    assert report["included"] == 1 and report["groups"]["style_only"]["rewritten"] == 1
    assert case.graph.feedback(case.b)["reviewed"] == 0


@pytest.mark.parametrize("setting,value", [
    ("relationship_graph_mode", "graph"), ("relationship_graph_mode", "off"),
    ("rag_enabled", False), ("rag_privacy_mode", "strict"), ("rag_cross_contact_style_enabled", False),
])
def test_style_switches_and_privacy_prevent_reading_chats(style_case, monkeypatch, setting, value):
    style_case.settings[setting] = value
    monkeypatch.setattr(relationship_context, "get_db", lambda: pytest.fail("不应读取其他会话"))
    assert "本人对当前对象" not in prompt(style_case)
    assert not style_case.context["_rag_sent_manifest"]["graph_style"]


def test_style_obeys_current_intent_scope_and_prompt_budget(style_case, monkeypatch):
    case = style_case
    assert "本人对当前对象" not in prompt(case, {"api_base_url": "https://example.invalid"})
    case.context["user_context"] = "这次说得委婉一点，帮我回复"
    assert "本人对当前对象" not in prompt(case)
    case.context["user_context"] = "我们是什么关系？"
    assert "本人对当前对象" not in prompt(case)
    case.context["user_context"] = "怎么回？"
    full = prompt(case)
    assert "本人对当前对象" in full
    monkeypatch.setattr(relationship_context, "PROMPT_LIMIT", len(full) - 1)
    assert "本人对当前对象" not in prompt(case)
    assert {"kind": "graph_style", "reason": "prompt_budget"} in case.context["_rag_sent_manifest"]["excluded"]
    assert config.apply_rag_defaults({"relationship_graph_mode": "unknown"})["relationship_graph_mode"] == "off"


def test_missing_samples_and_unrelated_scene_keep_original_style_hint(style_case):
    case = style_case
    case.context["self_profile"] = {"typing_style": "偏好短句"}
    case.context["recent_messages"][-1]["content"] = "今天压力好大"
    text = prompt(case)
    assert "偏好短句" in text and "本人对当前对象" not in text
    assert {"kind": "graph_style", "reason": "insufficient_target"} in case.context["_rag_sent_manifest"]["excluded"]


def test_backfilled_ties_drop_unreliable_style_samples_and_stop_personalization(db, style_case):
    case = style_case
    assert "首句更短" in prompt(case)
    for i in range(4):
        say(db, case.a, "有空吗？", case.at - (10 - i) * 86400)
    case.graph.build_batch(case.a)
    assert case.graph.behavior(case.a, "request", case.at)["current"]["sample_count"] == 4
    assert "本人对当前对象" not in prompt(case)
    assert case.context["_rag_sent_manifest"]["graph_style"] is None


def test_style_waits_for_backfilled_phase_and_recomputes_after_edit(db, style_case, monkeypatch):
    from app.services.relationship_graph import behavior

    case = style_case
    g, cid = case.graph, case.a
    say(db, cid, "我俩结束合租了", case.at + 3600)
    assert g.periods(cid, case.at)["complete"]
    assert "首句更短" in prompt(case)  # 未处理的未来消息不影响当前时点
    mid = say(db, cid, "咱俩开始合租了", case.at - 4 * 86400 - 1)
    assert not g.periods(cid, case.at)["complete"]
    with monkeypatch.context() as pending:
        pending.setattr(behavior, "_peers", lambda *a: pytest.fail("阶段未确定，不应搜索其他人的聊天"))
        preview = g.behavior(cid, "request", case.at)
        assert preview["status"] == "graph_pending" and preview["current"]["sample_count"] == 8
        assert not any(preview[k] for k in ("change", "difference", "choice_change", "choice_difference"))
        assert "本人对当前对象" not in prompt(case)
        manifest = case.context["_rag_sent_manifest"]
        assert {"kind": "graph_style", "reason": "graph_pending"} in manifest["excluded"]
        assert not manifest["graph_style"]
    assert g.build_batch(cid, 1)["has_more"] and not g.periods(cid, case.at)["complete"]
    g.build_batch(cid)
    assert g.periods(cid, case.at)["complete"]
    assert g.behavior(cid, "request", case.at)["current"]["sample_count"] == 2
    assert "本人对当前对象" not in prompt(case)
    db.execute("UPDATE messages SET content='你们开始合租了吗？' WHERE id=?", (mid,))
    assert not g.periods(cid, case.at)["complete"] and "本人对当前对象" not in prompt(case)
    g.build_batch(cid)
    assert "首句更短" in prompt(case)


def test_confirm_wrong_twin_then_rebind_and_undo_updates_every_read(db, case):
    graph = case.graph
    twin = chat(db, "twin", "周宁")
    wrong = graph.build_batch(twin)["peer_id"]
    right = graph.build_batch(case.b)["peer_id"]
    sender = graph.build_batch(case.a)["peer_id"]
    bridge = Bridge.__new__(Bridge)
    bridge._get_active_wechat_account_wxid = lambda: "a"
    get_people = bridge.get_relationship_handoff_people
    resolve = bridge.resolve_relationship_handoff
    row, = get_people()["data"]
    key = row["claim_id"]
    assert row["resolution"] == "ambiguous" and set(row["candidate_ids"]) == {wrong, right}
    assert {item["conversation_id"] for item in row["candidates"]} == {twin, case.b}
    assert row["binding_revision"] == 0 and "周宁" not in prompt(case)
    assert resolve(key, 0, wrong)["data"]["binding_revision"] == 1
    assert not get_people()["data"] and not graph.timeline(sender, wrong)
    assert "周宁" not in prompt(case)  # 人工确认一个名字仍不能替代另一方回执
    assert not resolve(key, 0, right)["ok"]
    assert resolve(key, 1, right)["data"]["binding_revision"] == 2
    assert resolve(key, 2, right)["data"]["binding_revision"] == 2
    assert get_people(claim_id=key)["data"][0]["bound_id"] == right
    assert graph.overview(sender)["edges"][0]["node_id"] == right
    assert len(graph.timeline(sender, right)) == 2 and not graph.timeline(sender, wrong)
    assert "「周宁」" in prompt(case) and case.context["_rag_sent_manifest"]["graph_message_ids"] == case.ids
    db.execute("DELETE FROM graph_checkpoint")
    for c in (case.a, case.b):
        graph.build_batch(c)
    assert "「周宁」" in prompt(case)
    assert resolve(key, 2)["data"]["binding_mode"] == "auto"
    assert get_people()["data"][0]["binding_revision"] == 3
    assert not graph.timeline(sender, right) and "周宁" not in prompt(case)
    assert not resolve(key, 3, sender)["ok"]
    bridge._get_active_wechat_account_wxid = lambda: "b"
    assert not get_people(claim_id=key)["data"] and not resolve(key, 3, right)["ok"]


def test_hidden_or_removed_binding_never_falls_back_to_another_same_named_contact(db, case):
    g = case.graph
    cid = chat(db, "other", "周宁")
    duplicate = g.build_batch(cid)["peer_id"]
    key = g.handoff_people()[0]["claim_id"]
    g.resolve_handoff(key, 0, duplicate)
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (cid,))
    assert g.handoff_people()[0]["resolution"] == "unavailable" and "周宁" not in prompt(case)
    db.execute("DELETE FROM conversations WHERE id=?", (cid,))
    assert g.handoff_people()[0]["resolution"] == "unavailable" and "周宁" not in prompt(case)
    assert not db.execute("PRAGMA foreign_key_check").fetchall()
    g.resolve_handoff(key, 1)
    assert "「周宁」" in prompt(case)
    db.execute("UPDATE messages SET content='发错了' WHERE id=?", (case.ids[0],))
    assert not g.handoff_people(claim_id=key)
    assert db.execute("SELECT count(*) FROM graph_handoff_resolution").fetchone()[0] == 0


def test_manual_choice_is_per_mention_and_excludes_other_account(db, case):
    g = case.graph
    twin = g.build_batch(chat(db, "twin", "周宁"))["peer_id"]
    outsider = RelationshipGraph("b").build_batch(chat(db, "out", "周宁", "b"))["peer_id"]
    say(db, case.a, "我把活动预算表交给了周宁。", case.at - 3)
    g.build_batch(case.a)
    one, two = g.handoff_people()
    assert g.handoff_people(limit=1) == [one]
    assert g.handoff_people(after_id=one["claim_id"]) == [two]
    with pytest.raises(ValueError):
        g.resolve_handoff(one["claim_id"], 0, outsider)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("""INSERT INTO graph_handoff_resolution(account_wxid,claim_id,revision,mode,person_id)
                      VALUES ('a',?,1,'confirmed',?)""", (one["claim_id"], outsider))
    g.resolve_handoff(one["claim_id"], 0, twin)
    assert g.handoff_people() == [two]
    g.correct(two["claim_id"], 1, reject=True)
    assert not g.handoff_people()
    with pytest.raises(ValueError):
        g.resolve_handoff(two["claim_id"], 0, twin)
