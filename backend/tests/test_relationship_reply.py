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
