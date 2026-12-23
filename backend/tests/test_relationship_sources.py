"""历史导入的二进制消息与明文使用相同规则。所有数据均为虚构。"""

import json

import pytest

from app.services.relationship_graph import RelationshipGraph, extract
from app.services.relationship_graph.retrieval import handoff_reference
from app.services.wechat import content_codec
from app.webview.bridge import Bridge
from relationship_samples import chat, isolated_db as db, say


def compressed(text, *, size=True):
    zstd = pytest.importorskip("zstandard")
    return zstd.ZstdCompressor(write_content_size=size).compress(text.encode())


@pytest.mark.parametrize("encoding", ["utf8", "zstd", "unknown_size"])
def test_old_card_checkpoint_rescans_and_keeps_exact_id_and_privacy(db, encoding):
    g = RelationshipGraph("a")
    c, target = chat(db, "lin", "小林"), chat(db, "wxid_chen", "陈青")
    other = chat(db, "wxid_chen", "别的账号", account="b")
    xml = '<msg username="wxid_chen" nickname="重名" bigheadimgurl="secret-url"/>'
    raw = xml.encode() if encoding == "utf8" else compressed(xml, size=encoding == "zstd")
    mid = say(db, c, raw, mine=True)
    db.execute("UPDATE messages SET message_type=42 WHERE id=?", (mid,))
    db.execute("INSERT INTO graph_checkpoint VALUES (?,?,?,?)", (c, "a", mid, extract.VERSION - 1))
    assert g.pending_conversations() == [c]
    result = g.build_next()
    assert result["processed"] == result["matched"] == 1
    lin = result["peer_id"]
    card, = g.timeline(lin)
    assert card["predicate"] == "收到名片" and card["object_name"] == "陈青"
    assert card["object_id"] == g.build_batch(target)["peer_id"]
    assert card["object_id"] != RelationshipGraph("b").build_batch(other)["peer_id"]
    evidence, = g.evidence(card["claim_id"])
    assert evidence["content"] == "[名片]" and evidence["message_id"] == mid
    assert "secret-url" not in json.dumps([card, evidence])
    assert db.execute("SELECT content FROM messages WHERE id=?", (mid,)).fetchone()[0] == raw
    g.correct(card["claim_id"], 1, reject=True)
    db.execute("DELETE FROM graph_checkpoint")
    g.build_batch(c)
    assert not g.timeline(lin) and not g.evidence(card["claim_id"])


def test_binary_fragments_handoff_and_evidence_round_trip(db):
    g = RelationshipGraph("a")
    c, other = chat(db, "lin", "小林"), chat(db, "zhou", "周宁")
    first = say(db, c, compressed("我把展板源文件"), 10)
    second = say(db, c, compressed("交给周宁了"), 15)
    third = say(db, other, compressed("收到小林的源文件了，展板改稿找我"), 16)
    say(db, c, "咱俩是同学".encode(), 20)
    assert g.build_batch(c)["matched"] == 2
    assert g.build_batch(other)["matched"] == 1
    assert g.periods(c, 20)["periods"][0]["relation"] == "同学"
    ref = handoff_reference(db, "a", c, "展板标题错了找谁改？", 16)
    assert ref.message_ids == (second, third) and ref.prefix_ids == (first, None)
    bridge = Bridge.__new__(Bridge)
    bridge._get_active_wechat_account_wxid = lambda: "a"
    answer = bridge.get_relationship_evidence(ref.claim_ids[0], message_id=second, as_of=15)
    assert "我把展板源文件" in json.dumps(answer, ensure_ascii=False)
    assert answer["data"][0]["content"] == "交给周宁了"
    assert not g.evidence(ref.claim_ids[0], as_of=14)
    db.execute("DELETE FROM messages WHERE id=?", (first,))
    assert not g.evidence(ref.claim_ids[0])


def test_behavior_and_example_decode_full_content_before_applying_character_limits(db):
    g = RelationshipGraph("a")
    c = chat(db, "lin", "小林")
    # 纯 UTF-8 二进制超过 321 字节，但内容不到 320 个字符。
    question = "能帮忙看一下吗？" + "稿" * 120
    incoming = say(db, c, question.encode(), 10)
    reply = say(db, c, compressed("可以"), 20, True)
    for i, bad in enumerate((compressed("好" + " " * 319 + "像不行"), compressed("好")[:-1],
                             b"\xff", "[压缩消息]", "好\x00像不行", compressed("好") + compressed("像不行"))):
        say(db, c, question, 30 + i * 10)
        say(db, c, bad, 31 + i * 10, True)
    g.build_batch(c)
    item = g.behavior(c, "request", 100)["current"]
    assert item["sample_count"] == item["choices"]["accept"] == 1
    assert g.behavior_overview(c, 100)["scenes"]["request"]["current_count"] == 1
    pair = g.behavior_example(c, incoming, reply, as_of=100)
    assert pair["incoming"]["content"] == question and pair["reply"]["content"] == "可以"
    json.dumps(pair)


@pytest.mark.parametrize("size", [False, True])
def test_bounded_binary_decoder_refuses_oversize_invalid_or_trailing_data(db, size):
    raw = compressed("咱俩是室友", size=size)
    decode = content_codec.decode_message_content
    assert decode(raw, 1, max_output_bytes=15) == "咱俩是室友"
    assert decode(raw, 1, max_output_bytes=14) == "[压缩消息]"
    assert decode(raw + b"more", 1, max_output_bytes=15) == "[压缩消息]"
    assert decode(b"ab", 1, max_output_bytes=1) == "[压缩消息]"
    assert decode(raw, 1) == "咱俩是室友"
    g = RelationshipGraph("a")
    c = chat(db, "lin", "小林")
    for value in ("咱俩是同学" + " " * 76, "咱俩是同事" + " " * 100000, "咱俩是朋友\x00假的"):
        say(db, c, compressed(value, size=size))
    for value in ('<msg username="wxid_ok" nickname="' + 'x' * 66000 + '"/>',
                  '<!DOCTYPE msg><msg username="wxid_ok"/>', '<msg username="gh_other"/>'):
        mid = say(db, c, compressed(value, size=size))
        db.execute("UPDATE messages SET message_type=42 WHERE id=?", (mid,))
    assert not g.build_batch(c)["matched"]
    assert not g.pending_conversations()


def test_missing_decoder_keeps_plain_messages_and_ignores_unreadable_cards(db, monkeypatch):
    g = RelationshipGraph("a")
    c = chat(db, "lin", "小林")
    mid = say(db, c, compressed('<msg username="wxid_ok"/>'))
    db.execute("UPDATE messages SET message_type=42 WHERE id=?", (mid,))
    say(db, c, compressed("咱俩是朋友"), 101)
    say(db, c, "咱俩是同学", 102)
    monkeypatch.setattr(content_codec, "_zstd", None)
    assert g.build_batch(c)["matched"] == 1
    assert [p["relation"] for p in g.periods(c)["periods"]] == ["同学"]
