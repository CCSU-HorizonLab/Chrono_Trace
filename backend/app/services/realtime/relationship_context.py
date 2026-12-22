"""建议侧的关系资料入口。沿用当前生成范围，按需读取，失败时不影响原有建议。"""

from __future__ import annotations

import logging
import re
import time
from urllib.parse import urlsplit

from ...db.connection import get_db
from ..relationship_graph.retrieval import (
    Reference, handoff_reference, is_handoff_question, relation_reference, relationship_question,
)
from .rag.config import is_remote_llm_model, load_rag_settings
from .task_router import _latest_user_input

logger = logging.getLogger(__name__)
PROMPT_LIMIT = 3000
BLOCK_LIMIT = 220


def _question(context, chats):
    manual = _latest_user_input(context)
    # 仅“怎么回”这类无主题的指令可借用最后一句。换了话题就不沿用旧问题。
    if manual and not re.fullmatch(r"(?:帮我|该|我该)?(?:怎么回|怎么回复|如何回|如何回复|帮我回)[呢啊呀？?。！! ]*", manual):
        return manual
    if chats and chats[-1].get("sender_attr") == "friend":
        return str(chats[-1].get("content") or "").strip()
    return ""


def for_reply(context, chats, model_config, budget: int, *, direct=False) -> tuple[Reference | None, str]:
    """只信任设置中的本机 HTTP 端点。空配置、缺范围及旧版回放均关闭。"""
    if context.get("_legacy_prompt_chain"):
        return None, ""
    try:
        question = _question(context, chats)
        relation = relationship_question(_latest_user_input(context)) if direct else ""
        if not relation and not is_handoff_question(question):
            return None, ""
        account = context.get("account_wxid")
        cid = context.get("conversation_id")
        if (context.get("_generation_scope_missing") or context.get("_generation_scope_status") != "ok"
                or not account or type(cid) is not int or cid <= 0
                or context.get("_rag_conversation_id") not in (None, cid)):
            return None, "missing_scope"
        settings = load_rag_settings()
        if (not settings.get("rag_enabled") or settings.get("relationship_graph_mode") != "graph"
                or (context.get("_rag_debug") or {}).get("rag_enabled") is False):
            return None, "disabled"
        endpoint = urlsplit(str((model_config or {}).get("api_base_url") or ""))
        if (settings.get("rag_privacy_mode") not in ("balanced", "raw_local")
                or endpoint.scheme not in ("http", "https") or not endpoint.hostname
                or endpoint.username is not None or is_remote_llm_model(model_config)):
            return None, "privacy"
        if budget <= 0:
            return None, "prompt_budget"
        db = get_db()
        # 多次 SELECT 共用一个读快照，不等待后台建图，也不提交调用者已有的事务。
        db.execute("SAVEPOINT graph_reply")
        try:
            lookup = relation_reference if relation else handoff_reference
            ref = lookup(db, account, cid, question, int(time.time()))
        finally:
            db.execute("RELEASE graph_reply")
        if not ref:
            return None, "unknown_frequency_cause" if relation == "frequency" else "insufficient_evidence"
        if len(ref.text) > min(budget, BLOCK_LIMIT):
            return None, "prompt_budget"
        return ref, ""
    except Exception as exc:
        logger.debug("跳过本次图谱参考 (%s)", type(exc).__name__)
        return None, "unavailable"
