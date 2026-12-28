"""Contact-scoped recall cards backed by existing memory facts."""

from __future__ import annotations

import json
import logging
from typing import Any

from ...db.connection import get_db
from ...services.wechat.account_settings import save_settings_to_file
from .recall_selection import is_featured_memory

logger = logging.getLogger(__name__)

_SAVED_KEY = "saved_memory_cards"
_HIDDEN_KEY = "hidden_memory_cards"
_PAGE_SIZE = 24
_FEATURE_SCAN_LIMIT = _PAGE_SIZE * 8
_MEMORY_KINDS = {
    "event", "shared_memory", "food_or_place", "hobby_or_game",
    "plan", "plan_or_appointment", "promise", "promise_or_commitment",
    "preference", "preference_like", "preference_dislike", "recurring_habit", "health",
    "boundary", "relationship_boundary", "personal_fact", "personal_profile",
}
_MEMORY_KIND_NAMES = tuple(sorted(_MEMORY_KINDS))
_FACT_SCOPE = """
    account_wxid = ? AND conversation_id = ? AND status = 'active' AND enabled = 1
    AND COALESCE(sensitivity, 'normal') = 'normal'
    AND evidence_message_ids_json IS NOT NULL AND evidence_message_ids_json <> '[]'
"""


def _check_contact(conn, account: str, conversation_id: int) -> bool:
    return bool(account and conn.execute(
        """
        SELECT 1 FROM conversations
        WHERE account_wxid = ? AND id = ? AND is_deleted = 0
          AND COALESCE(conversation_type, 'private') = 'private'
        """,
        (account, conversation_id),
    ).fetchone())


def _fact_exists(conn) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'rag_facts'"
    ).fetchone())


def _scope_key(account: str, conversation_id: int) -> str:
    return json.dumps([account, conversation_id], ensure_ascii=False, separators=(",", ":"))


def _evidence_ids(raw: str) -> list[int]:
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    return list(dict.fromkeys(int(value) for value in parsed if str(value).isdigit() and int(value) > 0))[:10]


def _message_map(conn, conversation_id: int, message_ids: set[int]) -> dict[int, dict[str, Any]]:
    if not message_ids:
        return {}
    markers = ",".join("?" for _ in message_ids)
    rows = conn.execute(
        f"""
        SELECT id, timestamp, is_sender, CAST(content AS BLOB) AS content
        FROM messages
        WHERE conversation_id = ? AND id IN ({markers})
        ORDER BY timestamp, id
        """,
        (conversation_id, *sorted(message_ids)),
    ).fetchall()
    result = {}
    for row in rows:
        raw = row["content"]
        text = (raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw or "")).strip()
        if text:
            result[row["id"]] = {
                "id": row["id"], "is_sender": bool(row["is_sender"]),
                "timestamp": row["timestamp"], "text": text,
            }
    return result


def _expanded_messages(
    conn, conversation_id: int, evidence: dict[int, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Read nearby turns per evidence anchor without filling gaps between dates."""
    message_ids = set(evidence)
    for anchor in evidence.values():
        timestamp, message_id = anchor["timestamp"], anchor["id"]
        for before in (True, False):
            operator, direction = ("<", "DESC") if before else (">", "ASC")
            rows = conn.execute(
                f"""
                SELECT id FROM messages
                WHERE conversation_id = ? AND timestamp BETWEEN ? AND ?
                  AND (timestamp, id) {operator} (?, ?)
                  AND content IS NOT NULL AND length(trim(content)) > 0
                ORDER BY timestamp {direction}, id {direction}
                LIMIT 2
                """,
                (conversation_id, timestamp - 1200, timestamp + 1200, timestamp, message_id),
            )
            message_ids.update(row["id"] for row in rows)
    messages = _message_map(conn, conversation_id, message_ids)
    return sorted(messages.values(), key=lambda message: (message["timestamp"], message["id"]))


def _visible_evidence(conn, account: str, conversation_id: int, fact_id: int) -> dict[int, dict[str, Any]]:
    row = conn.execute(
        f"SELECT kind, evidence_message_ids_json FROM rag_facts WHERE {_FACT_SCOPE} AND id = ?",
        (account, conversation_id, fact_id),
    ).fetchone()
    if not row or row["kind"] not in _MEMORY_KINDS:
        return {}
    return _message_map(conn, conversation_id, set(_evidence_ids(row["evidence_message_ids_json"])))


def _matches_hidden_evidence(evidence: list[dict[str, Any]], hidden_groups: list[set[int]]) -> bool:
    message_ids = {message["id"] for message in evidence}
    for group in hidden_groups:
        overlap = len(message_ids & group)
        if message_ids == group or (overlap >= 2 and overlap * 3 >= max(len(message_ids), len(group)) * 2):
            return True
    return False


def _memory_page(
    conn, account: str, conversation_id: int, saved: set[int], saved_only: bool, offset: int,
    *, hidden: dict[str, list[int]] | None = None, hidden_only: bool = False,
) -> dict[str, Any]:
    hidden = hidden or {}
    selected_ids = [int(fact_id) for fact_id in hidden] if hidden_only else sorted(saved)
    if not _fact_exists(conn) or ((hidden_only or saved_only) and not selected_ids):
        return {"ok": True, "cards": [], "next_offset": None}

    kinds = ",".join("?" for _ in _MEMORY_KIND_NAMES)
    filter_ids = hidden_only or saved_only
    id_clause = "AND id IN (SELECT value FROM json_each(?))" if filter_ids else ""
    id_args = (json.dumps(selected_ids),) if filter_ids else ()
    scan_limit = _PAGE_SIZE if filter_ids else _FEATURE_SCAN_LIMIT
    hidden_groups = [set(group) for group in hidden.values()] if not hidden_only else []
    rows = conn.execute(
        f"""
        SELECT id, kind, content, as_of, evidence_message_ids_json
        FROM rag_facts
        WHERE {_FACT_SCOPE} AND kind IN ({kinds}) {id_clause}
        ORDER BY as_of DESC, id DESC
        LIMIT ? OFFSET ?
        """,
        (account, conversation_id, *_MEMORY_KIND_NAMES, *id_args, scan_limit + 1, offset),
    ).fetchall()

    cards = []
    consumed = 0
    candidates = rows[:scan_limit]
    for start in range(0, len(candidates), _PAGE_SIZE):
        batch = [(row, _evidence_ids(row["evidence_message_ids_json"])) for row in candidates[start:start + _PAGE_SIZE]]
        messages = _message_map(conn, conversation_id, {i for _, ids in batch for i in ids})
        for row, evidence_ids in batch:
            consumed += 1
            evidence = sorted(
                (messages[message_id] for message_id in evidence_ids if message_id in messages),
                key=lambda msg: (msg["timestamp"], msg["id"]),
            )
            content = str(row["content"] or "").strip()
            if not content or not evidence:
                continue
            is_saved = row["id"] in saved
            if not hidden_only:
                if str(row["id"]) in hidden or _matches_hidden_evidence(evidence, hidden_groups):
                    continue
                if not is_saved and not is_featured_memory(row["kind"], content, evidence):
                    continue
            cards.append({
                "id": row["id"], "kind": row["kind"], "content": content,
                "timestamp": row["as_of"] or evidence[-1]["timestamp"],
                "evidence": evidence, "saved": is_saved,
            })
            if len(cards) == _PAGE_SIZE:
                break
        if len(cards) == _PAGE_SIZE:
            break

    next_offset = offset + consumed if consumed < len(rows) else None
    return {"ok": True, "cards": cards, "next_offset": next_offset}


class MemoriesApiMixin:
    """Read existing memories and persist recall preferences."""

    def list_memory_cards(
        self, conversation_id: int, account_wxid: str = "", saved_only: bool = False, offset: int = 0,
        hidden_only: bool = False,
    ) -> dict[str, Any]:
        try:
            account = self._resolve_account_wxid(account_wxid)
            conv_id = int(conversation_id)
            conn = get_db()
            if not _check_contact(conn, account, conv_id):
                return {"ok": False, "error": "找不到当前账号下的联系人。"}
            with self._settings_lock:
                key = _scope_key(account, conv_id)
                saved = set(self.settings.get(_SAVED_KEY, {}).get(key, []))
                hidden = dict(self.settings.get(_HIDDEN_KEY, {}).get(key, {}))
            return _memory_page(
                conn, account, conv_id, saved, saved_only, max(0, int(offset)),
                hidden=hidden, hidden_only=hidden_only,
            )
        except Exception:
            logger.exception("读取联系人回忆卡失败")
            return {"ok": False, "error": "读取回忆失败，请重试。"}

    def get_memory_card_context(
        self, conversation_id: int, fact_id: int, account_wxid: str = "",
    ) -> dict[str, Any]:
        try:
            account = self._resolve_account_wxid(account_wxid)
            conv_id, fact_id = int(conversation_id), int(fact_id)
            conn = get_db()
            if not _check_contact(conn, account, conv_id) or not _fact_exists(conn):
                return {"ok": False, "error": "找不到当前账号下的回忆。"}
            evidence = _visible_evidence(conn, account, conv_id, fact_id)
            if not evidence:
                return {"ok": False, "error": "这段回忆已不可用，请刷新列表。"}
            return {"ok": True, "messages": _expanded_messages(conn, conv_id, evidence)}
        except Exception:
            logger.exception("读取回忆上下文失败")
            return {"ok": False, "error": "读取前后对话失败，请重试。"}

    def set_memory_card_saved(
        self, conversation_id: int, fact_id: int, saved: bool, account_wxid: str = "",
    ) -> dict[str, Any]:
        try:
            account = self._resolve_account_wxid(account_wxid)
            conv_id, fact_id = int(conversation_id), int(fact_id)
            conn = get_db()
            if not _check_contact(conn, account, conv_id) or not _fact_exists(conn):
                return {"ok": False, "error": "找不到当前账号下的回忆。"}
            if not _visible_evidence(conn, account, conv_id, fact_id):
                return {"ok": False, "error": "这条回忆已不可用，请刷新列表。"}
            key = _scope_key(account, conv_id)
            with self._settings_lock:
                bookmarks = dict(self.settings.get(_SAVED_KEY, {}))
                ids = set(bookmarks.get(key, []))
                if saved:
                    ids.add(fact_id)
                else:
                    ids.discard(fact_id)
                if ids:
                    bookmarks[key] = sorted(ids)
                else:
                    bookmarks.pop(key, None)
                save_settings_to_file({**self.settings, _SAVED_KEY: bookmarks}, self.settings_file)
                self.settings[_SAVED_KEY] = bookmarks
            return {"ok": True, "saved": bool(saved)}
        except Exception:
            logger.exception("保存回忆收藏失败")
            return {"ok": False, "error": "收藏保存失败，请重试。"}

    def set_memory_card_hidden(
        self, conversation_id: int, fact_id: int, hidden: bool, account_wxid: str = "",
    ) -> dict[str, Any]:
        try:
            account = self._resolve_account_wxid(account_wxid)
            conv_id, fact_id = int(conversation_id), int(fact_id)
            conn = get_db()
            if not _check_contact(conn, account, conv_id):
                return {"ok": False, "error": "找不到当前账号下的联系人。"}
            evidence = _visible_evidence(conn, account, conv_id, fact_id) if hidden and _fact_exists(conn) else {}
            if hidden and not evidence:
                return {"ok": False, "error": "这条回忆已不可用，请刷新列表。"}
            key = _scope_key(account, conv_id)
            with self._settings_lock:
                hidden_by_contact = dict(self.settings.get(_HIDDEN_KEY, {}))
                hidden_cards = dict(hidden_by_contact.get(key, {}))
                if hidden:
                    hidden_cards[str(fact_id)] = sorted(evidence)
                else:
                    hidden_cards.pop(str(fact_id), None)
                if hidden_cards:
                    hidden_by_contact[key] = hidden_cards
                else:
                    hidden_by_contact.pop(key, None)
                save_settings_to_file({**self.settings, _HIDDEN_KEY: hidden_by_contact}, self.settings_file)
                self.settings[_HIDDEN_KEY] = hidden_by_contact
            return {"ok": True, "hidden": bool(hidden)}
        except Exception:
            logger.exception("修改回忆隐藏状态失败")
            return {"ok": False, "error": "更新回忆失败，请重试。"}
