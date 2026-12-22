"""用实际日志和观察事件验证建议统计，所有记录仅写入隔离库。"""

import json

import pytest

from app.services.realtime.rag.store import RagStore
from app.services.realtime.suggestion_observer import record_observation
from app.services.relationship_graph import RelationshipGraph
from app.webview.bridge import Bridge
from relationship_samples import chat, isolated_db as db, say


def _conversation(db, username="lin", account="a"):
    cid = chat(db, username, "同名联系人", account)
    say(db, cid, "我俩是同学", 5)
    RelationshipGraph(account).build_batch(cid)
    return cid


def _suggestion(db, cid, at, *, graph=False, style=False, account="a", output="suggestion_card",
                speeches='["某条私人建议"]', shown=True, provenance="production"):
    store = RagStore(db)
    log = store.insert_retrieval_log(account_wxid=account, conversation_id=cid, run_provenance=provenance,
                                     rag_hit_count=20, query_text="隐私问题")
    db.execute("UPDATE rag_retrieval_logs SET created_at=? WHERE id=?", (at, log))
    sid = db.execute(
        """INSERT INTO realtime_suggestions(account_wxid,batch_id,trigger_type,intent,summary,speeches,created_at)
           VALUES(?,'batch','manual_request','maintain','秘密摘要',?,?)""",
        (account, speeches, at),
    ).lastrowid
    blocks = (["relationship_graph"] if graph else []) + (["graph_style"] if style else [])
    store.update_retrieval_log_sent_manifest(log, {
        "blocks": blocks, "output": output, "graph_claim_ids": [1] if graph else [],
        "graph_style": {"scene": "request"} if style else None,
        "graph_kind": "handoff" if graph else None,
    })
    store.attach_log_to_suggestion(log, sid)
    if shown:
        _observe(db, sid, "shown", at)
    return sid, log


def _observe(db, sid, event, at, **kwargs):
    record_observation(db, suggestion_id=sid, event_type=event, created_at=at,
                       actual_message="不能出现在反馈统计的原文", **kwargs)


def test_feedback_counts_delivered_suggestions_without_learning_from_outcomes(db):
    cid = _conversation(db)
    g = RelationshipGraph("a")
    initial = g.periods(cid)
    one, _ = _suggestion(db, cid, 10, graph=True)
    two, _ = _suggestion(db, cid, 20, style=True)
    three, _ = _suggestion(db, cid, 30, graph=True, style=True, output="answer_with_speeches")
    four, _ = _suggestion(db, cid, 40)
    _observe(db, one, "adopted", 12)
    _observe(db, one, "adopted", 13)
    _observe(db, two, "rewritten", 28)
    _observe(db, three, "dismissed", 53)
    _observe(db, four, "viewed", 41)
    previous = db.total_changes
    assert g.feedback(cid, 11)["groups"]["graph_only"]["unobserved"] == 1
    report = g.feedback(cid, 60)
    assert report["reviewed"] == report["included"] == 4 and not report["clipped"]
    buckets = report["groups"]
    assert all(b["total"] == 1 for b in buckets.values())
    assert buckets["graph_only"]["adopted"] == buckets["style_only"]["rewritten"] == 1
    assert buckets["both"]["dismissed"] == buckets["no_graph"]["unobserved"] == 1
    assert g.feedback(cid, 60, 2)["clipped"] and g.feedback(cid, 60, 2)["included"] == 2
    assert all(s not in json.dumps(report, ensure_ascii=False)
               for s in ("隐私", "秘密", "原文", "私人", "同名联系人", "graph_claim_ids"))
    assert previous == db.total_changes and g.periods(cid) == initial
    _observe(db, two, "adopted", 70)
    assert g.feedback(cid, 80)["groups"]["style_only"]["conflict"] == 1
    assert g.feedback(cid, 80)["groups"]["style_only"]["adopted"] == 0


def test_feedback_excludes_wrong_scope_unshown_replay_empty_and_corrupt_data(db):
    cid, other = _conversation(db), _conversation(db, "other")
    outsider = _conversation(db, account="b")
    for foreign, key in ((other, "a"), (outsider, "b")):
        _suggestion(db, foreign, 10, account=key, style=True)
    _suggestion(db, cid, 20, graph=True, shown=False)
    _suggestion(db, cid, 21, output="direct_answer")
    _suggestion(db, cid, 22, provenance="replay")
    _suggestion(db, cid, 23, speeches="[]")
    _suggestion(db, cid, 24, speeches="not json")
    _suggestion(db, cid, 25, speeches='["  "]')
    wrong, _ = _suggestion(db, cid, 26, graph=True)
    db.execute("UPDATE realtime_suggestions SET account_wxid='b' WHERE id=?", (wrong,))
    duplicate, _ = _suggestion(db, cid, 27, graph=True)
    RagStore(db).insert_retrieval_log(account_wxid="a", conversation_id=other, suggestion_id=duplicate)
    db.execute("UPDATE rag_retrieval_logs SET created_at=27 WHERE suggestion_id=?", (duplicate,))
    for raw in ("not json", "[]", '{"blocks":[]}', '{"graph_claim_ids":[1],"blocks":[],'
                                         '"graph_style":null,"output":"suggestion_card"}'):
        _, log = _suggestion(db, cid, 28)
        db.execute("UPDATE rag_retrieval_logs SET sent_manifest_json=? WHERE id=?", (raw, log))
    sid, _ = _suggestion(db, cid, 30, graph=True)
    _observe(db, sid, "rewritten", 31, account_wxid="b")
    _observe(db, sid, "adopted", 32, batch_id="other")
    _suggestion(db, cid, 50)
    bridge = Bridge.__new__(Bridge)
    bridge._get_active_wechat_account_wxid = lambda: "a"
    report = bridge.get_relationship_feedback(cid, 40)["data"]
    assert report["included"] == 1 and report["groups"]["graph_only"]["unobserved"] == 1
    assert not bridge.get_relationship_feedback(outsider)["ok"]
    db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (cid,))
    assert not bridge.get_relationship_feedback(cid)["ok"]


def test_feedback_read_on_fresh_database_never_triggers_rag_migration(db):
    g = RelationshipGraph("a")
    cid = _conversation(db)
    previous = db.execute("PRAGMA schema_version").fetchone()[0]
    assert not g.feedback(cid)["reviewed"]
    assert db.execute("PRAGMA schema_version").fetchone()[0] == previous
    for bad in (False, -1, 501, "1"):
        with pytest.raises(ValueError):
            g.feedback(cid, limit=bad)
