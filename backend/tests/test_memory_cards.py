"""The recall prototype lists evidence-backed memories and saves only their IDs."""

import json
from pathlib import Path
import sqlite3
from threading import RLock

import pytest

from app.services.realtime.rag.store import RagStore
from app.webview.api import memories


class MemoryBridge(memories.MemoriesApiMixin):
    def __init__(self, settings_file):
        self.settings_file = settings_file
        self.settings = json.loads(settings_file.read_text(encoding="utf-8")) if settings_file.exists() else {}
        self._settings_lock = RLock()

    def _resolve_account_wxid(self, account_wxid):
        return account_wxid or "account-a"


@pytest.fixture
def memory_workspace(monkeypatch, tmp_path):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    schema = Path(__file__).resolve().parents[1] / "app" / "db" / "schema.sql"
    conn.executescript(schema.read_text(encoding="utf-8"))
    conn.executemany(
        "INSERT INTO conversations(id, account_wxid, username, conversation_type, display_name, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, 'Sample', 100, 100)",
        [(1, "account-a", "friend", "private"), (2, "account-b", "friend", "private"),
         (3, "account-a", "group", "group")],
    )
    conn.executemany(
        "INSERT INTO messages(id, conversation_id, is_sender, timestamp, content, talker, message_type, created_at) "
        "VALUES (?, ?, ?, ?, ?, 'sample', 1, 100)",
        [(10, 1, 1, 110, "那天我们去海边了。"), (11, 1, 0, 111, "我还留着那卷胶片。"),
         (20, 2, 0, 110, "其他账号的对话。")],
    )
    monkeypatch.setattr(memories, "get_db", lambda: conn)
    yield conn, MemoryBridge(tmp_path / "settings.json")
    conn.close()


def add_fact(conn, text, *, evidence=(10, 11), timestamp=110, **overrides):
    return RagStore(conn).upsert_fact(**{
        "account_wxid": "account-a", "conversation_id": 1, "kind": "event",
        "subject": "contact", "content": text, "as_of": timestamp,
        "evidence_message_ids": list(evidence), **overrides,
    })


def test_cards_require_visible_facts_and_same_conversation_evidence(memory_workspace):
    conn, bridge = memory_workspace
    fact_id = add_fact(conn, "海边那卷胶片", evidence=(11, 20, 10))
    add_fact(conn, "已停用", enabled=False)
    add_fact(conn, "敏感内容", sensitivity="sensitive")
    add_fact(conn, "没有本会话证据", evidence=(20,))
    add_fact(conn, "无关内容", kind="purchase")
    add_fact(conn, "另一账号", account_wxid="account-b", conversation_id=2, evidence=(20,))

    result = bridge.list_memory_cards(1)
    assert result["ok"]
    assert [card["id"] for card in result["cards"]] == [fact_id]
    assert [msg["id"] for msg in result["cards"][0]["evidence"]] == [10, 11]
    assert not bridge.list_memory_cards(2)["ok"]
    assert not bridge.list_memory_cards(3)["ok"]


def test_saved_card_survives_reopen_and_respects_visibility(memory_workspace):
    conn, bridge = memory_workspace
    saved = add_fact(conn, "海边那卷胶片")
    add_fact(conn, "一起骑车")
    add_fact(conn, "不允许收藏的事实", sensitivity="sensitive")
    wrong_conversation = add_fact(
        conn, "其他账号", account_wxid="account-b", conversation_id=2, evidence=(20,),
    )

    assert bridge.set_memory_card_saved(1, saved, True)["ok"]
    assert not bridge.set_memory_card_saved(1, wrong_conversation, True)["ok"]
    assert "海边那卷胶片" not in bridge.settings_file.read_text(encoding="utf-8")
    reopened = MemoryBridge(bridge.settings_file)
    assert [(card["id"], card["saved"]) for card in reopened.list_memory_cards(1, saved_only=True)["cards"]] == [(saved, True)]
    assert reopened.set_memory_card_saved(1, saved, False)["ok"]
    assert not MemoryBridge(bridge.settings_file).list_memory_cards(1, saved_only=True)["cards"]

    assert reopened.set_memory_card_saved(1, saved, True)["ok"]
    RagStore(conn).set_fact_enabled(saved, False)
    assert not reopened.list_memory_cards(1, saved_only=True)["cards"]


def test_page_cursor_and_bookmarks_beyond_first_page(memory_workspace):
    conn, bridge = memory_workspace
    oldest = add_fact(conn, "第一条", timestamp=100)
    for i in range(memories._PAGE_SIZE):
        add_fact(conn, f"较新回忆 {i}", timestamp=200 + i)

    page = bridge.list_memory_cards(1)
    assert len(page["cards"]) == memories._PAGE_SIZE
    assert [card["id"] for card in bridge.list_memory_cards(1, offset=page["next_offset"])["cards"]] == [oldest]
    assert bridge.set_memory_card_saved(1, oldest, True)["ok"]
    assert [card["id"] for card in bridge.list_memory_cards(1, saved_only=True)["cards"]] == [oldest]



def test_expanded_context_is_bounded_to_evidence_and_contact(memory_workspace):
    conn, bridge = memory_workspace
    conn.executemany(
        "INSERT INTO messages(id, conversation_id, is_sender, timestamp, content, talker, message_type, created_at) "
        "VALUES (?, ?, 1, ?, ?, 'sample', 1, 100)",
        [
            (8, 1, 100, "第一段的前文"),
            (12, 1, 115, "第一段的后文"),
            (15, 1, 3600, "两段之间的无关对话"),
            (17, 1, 85900, "第二段的前文"),
            (18, 1, 86000, "第二段的证据"),
            (19, 1, 86100, "第二段的后文"),
            (21, 2, 109, "其他账号的相邻消息"),
        ],
    )
    fact_id = add_fact(conn, "海边那卷胶片", evidence=(10, 18, 21))
    result = bridge.get_memory_card_context(1, fact_id)
    assert result["ok"]
    assert [msg["id"] for msg in result["messages"]] == [8, 10, 11, 12, 17, 18, 19]
    assert not bridge.get_memory_card_context(2, fact_id, "account-b")["ok"]
    RagStore(conn).set_fact_enabled(fact_id, False)
    assert not bridge.get_memory_card_context(1, fact_id)["ok"]




def test_featured_page_skips_noise_and_keeps_existing_bookmarks(memory_workspace, monkeypatch):
    conn, bridge = memory_workspace
    genuine = add_fact(conn, "海边那卷胶片", timestamp=100)
    conn.execute(
        "INSERT INTO messages(id, conversation_id, is_sender, timestamp, content, talker, message_type, created_at) "
        "VALUES (30, 1, 1, 130, '我还以为你要去看展才让我改安排，我这才说去南门吧。', 'sample', 1, 100)"
    )
    hidden = add_fact(conn, "我还以为你要去看展才让我改安排", timestamp=300, kind="plan", evidence=(30,))
    for i in range(4):
        add_fact(conn, f"我猜他们临时改了安排 {i}", timestamp=200+i, kind="plan", evidence=(30,))
    monkeypatch.setattr(memories, "_FEATURE_SCAN_LIMIT", 3)

    first = bridge.list_memory_cards(1)
    assert first["cards"] == [] and first["next_offset"] == 3
    second = bridge.list_memory_cards(1, offset=first["next_offset"])
    assert [card["id"] for card in second["cards"]] == [genuine]
    assert second["next_offset"] is None

    assert bridge.set_memory_card_saved(1, hidden, True)["ok"]
    assert [card["id"] for card in bridge.list_memory_cards(1, saved_only=True)["cards"]] == [hidden]

def test_hidden_card_and_duplicates_stay_off_recall_after_reopen(memory_workspace):
    conn, bridge = memory_workspace
    main = add_fact(conn, "海边那卷胶片")
    duplicate = add_fact(conn, "海边的胶片冲洗出来了")
    other = add_fact(conn, "另一账号", account_wxid="account-b", conversation_id=2, evidence=(20,))

    assert bridge.set_memory_card_saved(1, main, True)["ok"]
    assert bridge.set_memory_card_saved(1, duplicate, True)["ok"]
    assert not bridge.set_memory_card_hidden(1, other, True)["ok"]
    assert bridge.set_memory_card_hidden(1, main, True)["ok"]

    reopened = MemoryBridge(bridge.settings_file)
    assert not reopened.list_memory_cards(1)["cards"]
    assert not reopened.list_memory_cards(1, saved_only=True)["cards"]
    assert [card["id"] for card in reopened.list_memory_cards(1, hidden_only=True)["cards"]] == [main]
    assert reopened.get_memory_card_context(1, main)["ok"]
    assert not reopened.list_memory_cards(2, "account-b", hidden_only=True)["cards"]
    assert reopened.set_memory_card_hidden(1, main, False)["ok"]
    assert {card["id"] for card in reopened.list_memory_cards(1, saved_only=True)["cards"]} == {main, duplicate}
