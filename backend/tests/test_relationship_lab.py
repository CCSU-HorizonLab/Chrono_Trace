"""图谱验收台用真实图谱服务、虚构数据，不打开应用主库。"""

import json
import sqlite3
import threading
from contextlib import closing
from http.client import HTTPConnection

import pytest

from app.db.connection import DatabaseConnection
from app.services.relationship_graph import RelationshipGraph
from backend.scripts.graph_lab.model import Lab
from backend.scripts.graph_lab.server import LabServer
from relationship_samples import card, chat, say


@pytest.fixture
def lab():
    sample = Lab()
    with closing(sample.db):
        yield sample


def person(lab, name):
    match, = lab.call("people", {"query": name, "only": False})["people"]
    return match["node_id"]


def test_handoff_preview_pair_evidence_reject_restore_and_stale_revision(lab):
    left, right = person(lab, "林夏"), person(lab, "周宁")
    question = {"person": left, "question": "展板标题错了，找谁改？"}
    answer = lab.call("preview", question)
    assert "周宁" in answer["text"]
    a, b = answer["sources"]
    assert (a["speaker"], b["speaker"]) == ("林夏", "周宁")
    pair = lab.call("view", {"person": left, "pair": right})
    assert {r["claim_id"] for r in pair["timeline"]} == {a["claim_id"], b["claim_id"]}
    assert lab.call("evidence", {"claim": b["claim_id"]})[0]["content"] == b["content"]
    change = {"claim": b["claim_id"], "revision": b["revision"]}
    lab.call("reject", change)
    assert lab.call("preview", question) == {"state": "unverified"}
    assert lab.call("evidence", change) == []
    assert not lab.call("view", {"person": left, "pair": right})["timeline"]
    with pytest.raises(ValueError):
        lab.call("reject", change)
    version, = lab.call("history", {})["corrections"]
    lab.call("restore", {"claim": version["claim_id"], "revision": version["revision"],
                         "target": version["target_revision"]})
    assert lab.call("preview", question)["sources"][1]["message_id"] == b["message_id"]


@pytest.mark.parametrize("q,answer", [
    ("我把她的名片发给过谁？", "陈青"), ("谁给我发过她的名片？", "苏禾"),
    ("我给她发过谁的名片？", "江屿"), ("她给我发过谁的名片？", "唐棠"),
])
def test_card_preview_direction_and_redaction(lab, q, answer):
    result = lab.call("preview", {"person": person(lab, "林夏"), "question": q})
    assert answer in result["text"]
    assert result["sources"][0]["content"] == "[名片]"
    assert "demo_" not in json.dumps(result)


def test_message_is_extracted_by_service_and_questions_do_not_create_facts(lab):
    who = person(lab, "苏禾")
    assert not lab.call("add", {"person": who, "text": "我们俩是合作搭档吗？"})["matched"]
    result = lab.call("add", {"person": who, "text": "我们俩是合作搭档。"})
    preview = lab.call("preview", {"person": who, "question": "我们现在是什么关系？"})
    assert result["matched"] and "合作搭档" in preview["text"]
    assert preview["sources"][0]["message_id"] == result["id"]
    assert lab.call("preview", {"person": who, "question": "帮我写诗"}) == {"state": "unsupported"}


def test_rebind_card_updates_reference_and_rejects_non_card_edits(lab):
    who = person(lab, "林夏")
    query = {"person": who, "question": "我给对方发过谁的名片？"}
    previous = lab.call("preview", query)
    source, = previous["sources"]
    edit = {"claim": source["claim_id"], "target": person(lab, "许言"), "revision": 1}
    with pytest.raises(ValueError):
        lab.call("rebind", dict(edit, target=who))
    relation = lab.call("preview", {"person": who, "question": "我们是什么关系？"})
    with pytest.raises(ValueError):
        lab.call("rebind", dict(edit, claim=relation["sources"][0]["claim_id"]))
    lab.call("rebind", edit)
    changed = lab.call("preview", query)
    assert "许言" in changed["text"] and "江屿" not in changed["text"]
    assert changed["sources"][0]["message_id"] == source["message_id"]
    lab.call("restore", dict(edit, revision=2, target=1))
    assert lab.call("preview", query)["text"] == previous["text"]


def test_withheld_name_never_becomes_assistant_content(lab):
    who = person(lab, "林夏")
    query = {"person": who, "question": "我给对方发过谁的名片？"}
    original, = lab.call("preview", query)["sources"]
    lab.db.execute("UPDATE conversations SET display_name='wxid_private' WHERE display_name='江屿'")
    result = lab.call("preview", query)
    assert result == {"state": "withheld", "claim": original["claim_id"], "mid": original["message_id"]}
    record, = lab.call("evidence", result)
    assert record["content"] == "[名片]" and record["message_id"] == result["mid"]
    lab.call("reject", {"claim": result["claim"], "revision": original["revision"]})
    assert lab.call("preview", query) == {"state": "unverified"}
    assert not lab.call("evidence", result)


@pytest.fixture
def source(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps({
        "wechat_accounts": [{"wxid": "a"}, {"wxid": "b"}], "wechat_active_account_wxid": "a",
    }), encoding="utf-8")
    with closing(sqlite3.connect(tmp_path / "chrono_trace.db", isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.executescript(DatabaseConnection._load_schema_sql())
        for i in range(104):
            say(db, chat(db, f"empty{i}", f"路人{i}"), "你好", 50)
        hidden = chat(db, "hidden", "已隐藏")
        say(db, hidden, "我们俩是同学", 5)
        db.execute("UPDATE conversations SET is_deleted=1 WHERE id=?", (hidden,))
        say(db, chat(db, "group", "群名", kind="group"), "我们俩是朋友", 4)
        say(db, chat(db, "alice", "别的账号", "b"), "我们俩是室友", 10)
        cid = chat(db, "alice", "小兰")
        card(db, cid, "hidden", 20, nickname="已隐藏")
        say(db, cid, "我们俩是同学", 30)
        say(db, cid, "我们俩是朋友", 40)
        g = RelationshipGraph("a", db)
        who = g.build_batch(cid)["peer_id"]
        g.correct(g.timeline(who)[0]["claim_id"], 1, reject=True)
    return tmp_path


def test_current_account_only_filter_across_pages_and_no_writeback(source):
    path = source / "chrono_trace.db"
    original = path.read_bytes()
    session = Lab(source)
    with closing(session.db):
        filtered = session.call("people", {"account": "b"})
        assert filtered["only"] and {p["display_name"] for p in filtered["people"]} == {"我", "小兰"}
        assert session.call("people", {"only": False})["next_after_id"]
        who = person(session, "小兰")
        fact, = session.call("view", {"person": who})["timeline"]
        assert fact["predicate"] == "同学"
        for name in ("群名", "别的账号", "已隐藏"):
            assert not session.call("people", {"only": False, "query": name})["people"]
        with pytest.raises(ValueError):
            session.call("add", {"person": who, "text": "我们俩是同事"})
        session.call("reject", {"claim": fact["claim_id"], "revision": 1})
        assert not session.call("view", {"person": who})["timeline"]
    assert path.read_bytes() == original


def test_no_implicit_account_switch_when_multiple_accounts_exist(source):
    settings = source / "settings.json"
    data = json.loads(settings.read_text(encoding="utf-8"))
    data.pop("wechat_active_account_wxid")
    settings.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="选择微信账号"):
        Lab(source)


def test_local_http_rejects_wrong_host_origin_key_or_unknown_asset(source):
    session = Lab(source)
    with closing(session.db), LabServer(session) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            headers = {"Origin": server.origin, "Content-Type": "application/json", "X-Lab-Key": server.key}
            for override, expected in [({}, 200), ({"Host": "other.invalid"}, 403),
                                       ({"Origin": "https://other.invalid"}, 403),
                                       ({"X-Lab-Key": "demo"}, 403), ({"Content-Type": "text/plain"}, 403)]:
                with closing(HTTPConnection(server.host, timeout=3)) as conn:
                    conn.request("POST", "/api", '{"action":"people"}', headers | override)
                    resp = conn.getresponse()
                    assert resp.status == expected and resp.getheader("Cache-Control") == "no-store"
                    assert ("小兰" in resp.read().decode()) == (expected == 200)
            for path, status in [("/", 200), ("/app.js", 200), ("/style.css", 200),
                                 ("/../model.py", 404), ("/settings.json", 404)]:
                with closing(HTTPConnection(server.host, timeout=3)) as conn:
                    conn.request("GET", path)
                    resp = conn.getresponse()
                    assert resp.status == status and server.key.encode() not in resp.read()
        finally:
            server.shutdown()
            worker.join(timeout=3)
