"""交接后明确的职责变更只影响相应人选，不抹去历史事实。"""

import pytest

from app.services.relationship_graph import RelationshipGraph
from app.services.relationship_graph.extract import extract
from app.services.relationship_graph.handoff import duty_ends
from app.services.relationship_graph.retrieval import handoff_reference
from relationship_samples import chat, isolated_db as db, say

ASK = "展板标题错了，找谁改？"
END = "我已经不再负责展板改稿了。"


@pytest.fixture
def transfer(db):
    graph = RelationshipGraph("a")
    a, b = chat(db, "lin", "小林"), chat(db, "zhou", "周宁")
    say(db, a, "我把展板源文件交给周宁了", 10)
    say(db, b, "收到小林的源文件了", 15)
    say(db, b, "展板改稿找我", 20)
    people = [graph.build_batch(cid)["peer_id"] for cid in (a, b)]
    return graph, a, b, people


@pytest.mark.parametrize("text", [
    END, "我不再负责展板修改", "我现在不负责展板的修订了", "展板改稿不再由我负责了",
    "展板的改稿现在不归我管了", "我不再负责展板了", "展板源文件已不由我负责了",
])
def test_end_preserves_shared_event_and_has_its_own_evidence_and_cutoff(db, transfer, text):
    g, a, b, people = transfer
    original = g.timeline(*people)
    assert len(original) == 2 and original[0]["object_id"] == original[1]["object_id"]
    mid = say(db, b, text, 30)
    # 截止点前的旧交接仍可用，尚未处理变更的后续请求先停用。
    assert handoff_reference(db, "a", a, ASK, 29)
    assert not handoff_reference(db, "a", a, ASK, 30)
    assert g.build_batch(b)["matched"] == 1
    assert handoff_reference(db, "a", a, ASK, 29) and not handoff_reference(db, "a", a, ASK, 30)
    assert g.timeline(*people, as_of=29) == original
    received, sent = g.timeline(*people, as_of=30)
    end = received.pop("duty_end")
    assert [received, sent] == original
    assert end["message_time"] == 30 and end["message_id"] == mid
    assert not g.evidence(end["claim_id"], as_of=29)
    assert g.evidence(end["claim_id"], as_of=30)[0]["content"] == text
    assert g.timeline(*reversed(people), limit=1)[0]["duty_end"] == end
    assert g.timeline(people[1])[1]["duty_end"] == end
    assert g.overview(people[0])["edges"][0]["basis"] == "shared"


@pytest.mark.parametrize("text,at,mine", [
    (END, 14, False), (END, 25, True), ("我不再负责毕业展板改稿了", 25, False),
    ("我不再负责展板文档改稿了", 25, False), ("我不再负责展板印刷了", 25, False),
    ("我不再负责展板设计了", 25, False), ("我不再负责海报了", 25, False),
    ("如果我不再负责展板改稿了", 25, False), ("我不再负责展板改稿了吗？", 25, False),
    ("听说展板改稿不再由我负责了", 25, False), ("我不再负责文件了", 25, False),
])
def test_same_speaker_item_and_duty_are_required(db, transfer, text, at, mine):
    g, a, b, people = transfer
    say(db, b, text, at, mine)
    for other in [a, chat(db, "other", "孙青"), chat(db, "zhou", "周宁", "b")]:
        say(db, other, END, 25)
    for graph in (g, RelationshipGraph("b")):
        while not graph.build_next()["idle"]:
            pass
    assert handoff_reference(db, "a", a, ASK, 30)
    assert all("duty_end" not in row for row in g.timeline(*people))


def test_backfill_equal_second_deny_restore_edit_and_delete_recheck_at_read_time(db, transfer):
    g, a, b, people = transfer
    # 同秒冲突用完整回执。分条发送遇到同秒消息时，原组合本身就不再成立。
    db.execute("DELETE FROM messages WHERE conversation_id=?", (b,))
    say(db, b, "收到小林的源文件了，展板改稿找我", 20)
    late = say(db, b, END, 40)
    g.build_batch(b)
    assert g.timeline(*people)[0]["duty_end"]["message_id"] == late
    tied = say(db, b, END, 20)
    g.build_batch(b)
    change = g.timeline(*people)[0]["duty_end"]
    assert change["message_id"] == tied and not handoff_reference(db, "a", a, ASK, 20)
    key = change["claim_id"]
    g.correct(key, 1, reject=True)
    assert g.timeline(*people)[0]["duty_end"]["message_id"] == late
    assert handoff_reference(db, "a", a, ASK, 30) and not handoff_reference(db, "a", a, ASK, 40)
    g.restore(key, 2, 1)
    assert not handoff_reference(db, "a", a, ASK, 30)
    db.execute("UPDATE messages SET content='最近在忙' WHERE id=?", (tied,))
    db.execute("DELETE FROM messages WHERE id=?", (late,))
    assert "duty_end" not in g.timeline(*people)[0]
    g.build_batch(b)
    assert handoff_reference(db, "a", a, ASK, 40)
    assert not db.execute("PRAGMA foreign_key_check").fetchall()


@pytest.mark.parametrize("at", [19, 20])
def test_backfill_inside_a_split_receipt_invalidates_the_receipt_itself(db, transfer, at):
    g, a, b, people = transfer
    say(db, b, END, at)
    assert not g.timeline(*people)
    g.build_batch(b)
    assert not g.timeline(*people) and not handoff_reference(db, "a", a, ASK, 30)


def test_new_receipt_after_an_end_does_not_inherit_the_old_change(db, transfer):
    g, a, b, people = transfer
    later = 100 * 86400
    say(db, b, END, 40)
    say(db, a, "我把展板源文件交给周宁了", later)
    say(db, b, "收到小林的源文件了，展板改稿找我", later + 1)
    for cid in (a, b):
        g.build_batch(cid)
    items = [r for r in g.timeline(*people) if r["predicate"].startswith("接收")]
    assert len(items) == 2 and "duty_end" not in items[0] and "duty_end" in items[1]
    assert handoff_reference(db, "a", a, ASK, later + 1).claim_ids[1] == items[0]["claim_id"]


@pytest.mark.parametrize("text", [
    "我没说不再负责展板改稿了", "他不再负责展板改稿了", "展板改稿可能不再由我负责了",
    "我不再负责改稿了", "我不再负责文件了", "我不再负责展板改稿了吧", "我不再负责展板改稿了吗",
    "如果展板改稿不再由我负责了", "明天展板改稿不再由我负责了", "“展板改稿不归我管了”",
])
def test_ignore_hearsay_questions_and_vague_endings(text):
    assert extract(text) is None


def test_large_receipt_page_checks_the_speakers_role_changes_once(db):
    g = RelationshipGraph("a")
    b = chat(db, "zhou", "周宁")
    for i in range(100):
        say(db, b, f"收到小林的第{i}期活动预算表了，我负责审核", 10 + i)
    for i in range(1000):
        say(db, b, f"我不再负责第{i}期活动预算表审核了", 2000 + i)
    while g.build_batch(b, 500)["has_more"]:
        pass
    claims = [r[0] for r in db.execute("SELECT claim_id FROM graph_handoff ORDER BY message_id")]
    remaining = 600

    def limit_steps():
        nonlocal remaining
        remaining -= 1
        return remaining < 0

    db.set_progress_handler(limit_steps, 1000)
    try:
        changes = duty_ends(db, "a", claims, 4000)
        assert len(changes) == 100
        assert [changes[key]["message_time"] for key in claims] == list(range(2000, 2100))
    finally:
        db.set_progress_handler(None, 0)
