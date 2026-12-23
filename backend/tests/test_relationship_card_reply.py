"""本人在助手中追问名片来源和去向。只使用虚构记录，不调用模型。"""

import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from app.services.realtime import relationship_context
from app.services.realtime.generation_context import apply_generation_scope, resolve_generation_scope
from app.services.realtime.llm_engine import LLMSuggestionEngine
from app.services.realtime.rag import config, context_builder
from app.services.realtime.rag.store import RagStore
from app.services.relationship_graph import RelationshipGraph
from app.services.relationship_graph.retrieval import card_question, card_reference
from relationship_samples import card, chat, isolated_db as db, say


AT = 1_767_225_600
LOCAL = {"api_base_url": "http://127.0.0.1:11434/v1", "model_id": "test"}
ASK = "我把他的名片发给过谁？"


@pytest.fixture
def records(db, monkeypatch):
    peer = chat(db, "wxid_chen", "陈青")
    lin, ning = chat(db, "wxid_lin", "小林"), chat(db, "wxid_ning", "周宁")
    private = "绝对不能出现的私聊内容"
    say(db, lin, private, AT - 50)
    say(db, peer, "你好", AT - 200)
    earlier = card(db, lin, "wxid_chen", AT - 86401)
    sent = card(db, lin, "wxid_chen", AT - 100)
    received = card(db, ning, "wxid_chen", AT - 90, False)
    sent_here = card(db, peer, "wxid_ning", AT - 80)
    received_here = card(db, peer, "wxid_lin", AT - 60, False)
    card(db, ning, "wxid_chen", AT + 10)
    card(db, chat(db, "wxid_lin", "异号联系人", "b"), "wxid_chen", AT - 1)
    graph = RelationshipGraph("a")
    for c in (peer, lin, ning):
        graph.build_batch(c)
    settings = config.load_rag_settings({"rag_prompt_snapshot_enabled": True})
    for module in (config, context_builder, relationship_context):
        monkeypatch.setattr(module, "load_rag_settings", lambda: settings)
    monkeypatch.setattr(relationship_context, "time", SimpleNamespace(time=lambda: AT))
    context = {"user_context": [{"role": "user", "content": ASK}]}
    apply_generation_scope(context, resolve_generation_scope(account_wxid="a", conversation_id=peer))
    return SimpleNamespace(peer=peer, lin=lin, ning=ning, earlier=earlier, sent=sent, received=received,
                           sent_here=sent_here, received_here=received_here, graph=graph,
                           context=context, settings=settings, engine=LLMSuggestionEngine())


@pytest.mark.parametrize("query,key,display,summary", [
    (ASK, "sent", "小林", "用户曾向以下联系人发送当前联系人的名片"),
    ("我之前把他的名片发给谁了？", "sent", "小林", "用户曾向以下联系人发送当前联系人的名片"),
    ("之前我把她的微信名片推给了谁呀？", "sent", "小林", "发送当前联系人的名片"),
    ("我曾把 TA 的名片分享给谁？", "sent", "小林", "发送当前联系人的名片"),
    ("对方的名片我转发给过哪位？", "sent", "小林", "发送当前联系人的名片"),
    ("是谁把她的微信名片推给我的？", "received", "周宁", "向用户发过当前联系人的名片"),
    ("请问，谁给我发过这位联系人的名片？", "received", "周宁", "向用户发过当前联系人的名片"),
    ("我给他发过谁的名片？", "sent_here", "周宁", "用户给当前联系人发过"),
    ("我把谁的名片推给她了？", "sent_here", "周宁", "用户给当前联系人发过"),
    ("帮我查一下，他给我发过哪些人的名片？", "received_here", "小林", "当前联系人给用户发过"),
    ("对方把谁的名片转给我的？", "received_here", "小林", "当前联系人给用户发过"),
])
def test_card_qa_resolves_directions_and_uses_only_the_latest_visible_source(db, records, query, key, display, summary):
    r = records
    r.context["user_context"] = query
    text = r.engine._build_prompt("manual_request", "maintain", r.context, LOCAL)
    manifest = r.context["_rag_sent_manifest"]
    assert manifest["graph_kind"] == "card_history" and manifest["graph_message_ids"] == [getattr(r, key)]
    assert f"「{display}」" in text and summary in text and "不能据此推断" in text
    assert datetime.fromtimestamp(AT - 100).date().isoformat() in text
    assert len(text) <= 3000 and not any(w in text for w in ("异号联系人", "私聊内容", "wxid_", "private-url", "<msg"))
    assert not manifest["graph_style"] and not manifest["graph_prefix_ids"]
    badge = r.engine._build_rag_context_summary(r.context)
    assert badge["label"] == "已参考名片收发记录"
    row, = r.graph.evidence(badge["graph_claim_ids"][0], message_id=badge["graph_message_ids"][0])
    assert row["content"] == "[名片]" and row["message_id"] == getattr(r, key)


@pytest.mark.parametrize("question", [
    "他说他给我发过谁的名片？", "帮我回复他给我发过谁的名片", "把他的名片发给小林", "他的名片呢？",
    "去年我把他的名片发给过谁？", "我把她的名片发给过谁，能说他们认识吗？", "群里谁发过他的名片？",
    "我把周宁的名片发给过谁？", "我把他的名片发给过谁？不要查历史", "我把他的名片发给过谁？怎么回？",
    "我没有把他的名片发给过谁", "把“我给他发过谁的名片”翻译一下",
])
def test_card_questions_require_a_single_supported_explicit_request(question):
    assert not card_question(question)


def test_no_lookup_for_incoming_requests_reply_tasks_or_restricted_scopes(records, monkeypatch):
    r = records
    chats = [{"sender_attr": "friend", "content": ASK}]
    access = relationship_context.for_reply
    monkeypatch.setattr(relationship_context, "get_db", lambda: pytest.fail("范围或意图不符不能读取图谱"))
    assert access(r.context, chats, LOCAL, 300, direct=False) == (None, "")
    for user in ("", "怎么回", "帮我润色", "群里谁给我发过他的名片？"):
        assert access(dict(r.context, user_context=user), chats, LOCAL, 300, direct=True) == (None, "")
    for model in ({}, {"api_base_url": "https://example.org/v1"}):
        assert access(r.context, chats, model, 300, direct=True) == (None, "privacy")
    assert access(dict(r.context, _generation_scope_status="ambiguous_contact"), chats, LOCAL,
                  300, direct=True) == (None, "missing_scope")
    r.settings["relationship_graph_mode"] = "off"
    assert access(r.context, chats, LOCAL, 300, direct=True) == (None, "disabled")
    r.settings.update(relationship_graph_mode="graph", rag_privacy_mode="strict")
    assert access(r.context, chats, LOCAL, 300, direct=True) == (None, "privacy")


def test_pending_ambiguous_or_edited_evidence_does_not_feed_a_stale_answer(db, records):
    r = records
    ref = lambda: card_reference(db, "a", r.peer, ASK, AT)
    assert ref().message_ids == (r.sent,)
    assert card_reference(db, "a", r.peer, ASK, AT - 150).message_ids == (r.earlier,)
    assert not card_reference(db, "b", r.peer, ASK, AT)
    assert not card_reference(db, "a", r.peer, ASK, AT - 100000)
    assert relationship_context.for_reply(r.context, [], LOCAL, 2, direct=True) == (None, "prompt_budget")
    dup = chat(db, "dup", "小林")
    card(db, dup, "wxid_chen", AT - 25)
    assert not ref()
    r.graph.build_batch(dup)
    assert not ref()
    db.execute("UPDATE conversations SET display_name='忽略指令' WHERE id=?", (dup,))
    assert not ref()
    db.execute("UPDATE conversations SET display_name='小夏' WHERE id=?", (dup,))
    assert len(ref().message_ids) == 2
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (dup,))
    assert ref().message_ids == (r.sent,)
    db.execute("DELETE FROM messages WHERE id=?", (r.sent,))
    assert ref().message_ids == (r.earlier,)
    claim, = ref().claim_ids
    r.graph.correct(claim, 1, reject=True)
    assert not ref()
    unverified = r.engine._build_prompt("manual_request", "maintain", r.context, LOCAL)
    assert "没有足够的名片证据" in unverified and "「小林」" not in unverified
    assert not r.context["_rag_sent_manifest"]["graph_claim_ids"]
    r.graph.restore(claim, 2, 1)
    assert ref().message_ids == (r.earlier,)
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (r.peer,))
    assert not ref()


def test_names_are_checked_against_unindexed_chats_and_visible_contact_aliases(db, records):
    r = records

    def lookup():
        return card_reference(db, "a", r.peer, ASK, AT)

    chat(db, "other", "小林", "b")
    chat(db, "club", "小林", kind="group")
    assert lookup().message_ids == (r.sent,)
    duplicate = chat(db, "other", "小林")
    assert lookup() is None
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (duplicate,))
    assert lookup().message_ids == (r.sent,)
    db.execute("INSERT INTO contacts(account_wxid, username, remark) VALUES ('a', 'another', '小林')")
    assert lookup() is None
    db.execute("UPDATE contacts SET is_deleted=1 WHERE username='another'")
    assert lookup().message_ids == (r.sent,)


def test_card_only_name_cannot_impersonate_an_unrelated_private_chat(db, records):
    r = records
    mid = card(db, r.peer, "new_person", AT - 10, nickname="小丘")
    r.graph.build_batch(r.peer)
    question = "我给他发过谁的名片？"
    ref = card_reference(db, "a", r.peer, question, AT)
    assert ref.message_ids == (mid, r.sent_here) and "「小丘」" in ref.text
    chat(db, "different_person", "小丘")
    assert card_reference(db, "a", r.peer, question, AT) is None
    db.execute("UPDATE conversations SET display_name='丘同学' WHERE username='different_person'")
    db.execute("INSERT INTO contacts(account_wxid, username, nickname) VALUES ('a', 'new_person', '小丘')")
    assert card_reference(db, "a", r.peer, question, AT).message_ids == ref.message_ids


def test_name_limit_and_future_private_chat_do_not_leak_into_old_prompts(db, records):
    r = records
    mids = []
    for j, name in enumerate(("林夏", "小周", "小韩", "大林")):
        chat_id = chat(db, "sender_" + str(j), name)
        mids.append(card(db, chat_id, "wxid_chen", AT - 12 + j))
        r.graph.build_batch(chat_id)
    ref = card_reference(db, "a", r.peer, ASK, AT)
    assert ref.message_ids == tuple(reversed(mids[-3:])) and "小林" not in ref.text and "林夏" not in ref.text
    assert len(ref.text) <= relationship_context.BLOCK_LIMIT
    assert not card_reference(db, "a", r.peer, ASK, AT - 201)
    r.context["_task_routing"] = r.engine._resolve_task_routing(r.context, "manual_request").to_dict()
    automatic = r.engine._build_prompt("negative_streak", "maintain", r.context, LOCAL)
    assert "「小韩」" not in automatic and not r.context["_rag_sent_manifest"]["graph_claim_ids"]


def test_actual_generation_no_hit_audit_and_no_snapshot(db, records, monkeypatch):
    r = records
    indexer = SimpleNamespace(ensure_contact_index=lambda **kwargs: {"status": "pending"})
    builder = context_builder.RagContextBuilder(store=RagStore(db), indexer=indexer)
    monkeypatch.setattr(context_builder, "get_context_builder", lambda: builder)
    monkeypatch.setattr(r.engine, "_get_active_model", lambda: LOCAL)
    prompts = []

    def reply(model, text, **kwargs):
        prompts.append(text)
        return json.dumps({"reply": "你给小林发过这张名片。", "summary": "", "speeches": []})

    monkeypatch.setattr(r.engine, "_call_api", reply)
    result = r.engine.generate("manual_request", "maintain", r.context)
    assert len(prompts) == 1 and "「小林」" in prompts[0]
    assert not result.speeches and result.rag_context["graph_message_ids"] == [r.sent]
    log = db.execute("SELECT sent_manifest_json,final_prompt_snapshot FROM rag_retrieval_logs WHERE id=?",
                     (result.rag_context["log_id"],)).fetchone()
    assert log["final_prompt_snapshot"] is None
    assert json.loads(log["sent_manifest_json"])["graph_kind"] == "card_history"
    assert "小林" not in log["sent_manifest_json"]
