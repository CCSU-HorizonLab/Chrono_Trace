"""建议侧的关系资料入口。沿用当前生成范围，按需读取，失败时不影响原有建议。"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from ...db.connection import get_db
from ..relationship_graph import RelationshipGraph
from ..relationship_graph.behavior import scene_of
from ..relationship_graph.retrieval import (
    Reference, card_question, card_reference, handoff_reference, is_handoff_question, relation_reference,
    relationship_question,
)
from .rag.config import is_remote_llm_model, load_rag_settings
from .task_router import _latest_user_input

logger = logging.getLogger(__name__)
PROMPT_LIMIT = 3000
BLOCK_LIMIT = 220
STYLE_HEADING = "\n【本人对当前对象的表达习惯】"


def _access(context, model_config, *, personalized=False):
    account = context.get("account_wxid")
    cid = context.get("conversation_id")
    if (context.get("_generation_scope_missing") or context.get("_generation_scope_status") != "ok"
            or not account or type(cid) is not int or cid <= 0
            or context.get("_rag_conversation_id") not in (None, cid)):
        return "missing_scope"
    settings = load_rag_settings()
    modes = ("personalized",) if personalized else ("graph", "personalized")
    if (not settings.get("rag_enabled") or settings.get("relationship_graph_mode") not in modes
            or (personalized and settings.get("rag_cross_contact_style_enabled", True) is not True)
            or (context.get("_rag_debug") or {}).get("rag_enabled") is False):
        return "disabled"
    endpoint = urlsplit(str((model_config or {}).get("api_base_url") or ""))
    if (settings.get("rag_privacy_mode") not in ("balanced", "raw_local")
            or endpoint.scheme not in ("http", "https") or not endpoint.hostname
            or endpoint.username is not None or is_remote_llm_model(model_config)):
        return "privacy"
    return ""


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
        manual = _latest_user_input(context) if direct else ""
        cards = card_question(manual)
        relation = relationship_question(manual)
        if cards:
            lookup = card_reference
        elif relation:
            lookup = relation_reference
        elif is_handoff_question(question):
            lookup = handoff_reference
        else:
            return None, ""
        reason = _access(context, model_config)
        if reason:
            return None, reason
        if budget <= 0:
            return None, "prompt_budget"
        db = get_db()
        # 多次 SELECT 共用一个读快照，不等待后台建图，也不提交调用者已有的事务。
        db.execute("SAVEPOINT graph_reply")
        try:
            ref = lookup(db, context["account_wxid"], context["conversation_id"], question, int(time.time()))
        finally:
            db.execute("RELEASE graph_reply")
        if not ref:
            if cards:
                return None, "unverified_card_history"
            return None, "unknown_frequency_cause" if relation == "frequency" else "insufficient_evidence"
        if len(ref.text) > min(budget, BLOCK_LIMIT):
            return None, "prompt_budget"
        return ref, ""
    except Exception as exc:
        logger.debug("跳过本次图谱参考 (%s)", type(exc).__name__)
        return None, "unavailable"


@dataclass(frozen=True)
class StyleHint:
    text: str
    audit: dict


def _phrasing(delta):
    """只描述有一定幅度的措辞差异，不传递选择、原文、姓名或关系判断。"""
    if not delta:
        return []
    changes = []
    if abs(delta["mean_chars"]) >= 3:
        changes.append("首句更短" if delta["mean_chars"] < 0 else "首句稍长")
    if abs(delta["courtesy_rate"]) >= 0.25:
        changes.append("较少用客套词" if delta["courtesy_rate"] < 0 else "更常用礼貌词")
    if abs(delta["question_rate"]) >= 0.25:
        changes.append("较少用问句" if delta["question_rate"] < 0 else "更常用问句")
    return changes


def for_style(context, chats, model_config, budget: int) -> tuple[StyleHint | None, str]:
    """只有需要可发送话术且有眼前的对方发言时才考虑同场景的表达差异。"""
    if context.get("_legacy_prompt_chain") or not chats or chats[-1].get("sender_attr") != "friend":
        return None, ""
    try:
        manual = _latest_user_input(context)
        if manual and not re.fullmatch(
            r"(?:按我的(?:语气|风格)|用我的(?:语气|风格)|模仿我说话)?[，, ]*"
            r"(?:帮我回(?:复)?|怎么回(?:复)?|如何回(?:复)?|给我建议|生成回复)?[他她呢啊呀？?。！! ]*", manual
        ):
            return None, ""
        reason = _access(context, model_config, personalized=True)
        if reason:
            return None, "" if reason == "disabled" else reason
        if budget <= len(STYLE_HEADING):
            return None, "prompt_budget"
        scene = scene_of(str(chats[-1].get("content") or ""))
        data = RelationshipGraph(context["account_wxid"], get_db()).behavior(
            context["conversation_id"], scene, as_of=int(time.time()),
        )
        if data["status"] != "ready":
            return None, data["status"]
        changes = _phrasing(data["difference"])
        if not changes:
            return None, "no_material_difference"
        text = "同场景下，相比对其他人的回复，用户对当前对象" + "、".join(changes[:2]) + "。"
        recent = _phrasing(data["change"])
        if recent:
            text += "相比本人对该对象的前期回复，最近" + recent[0] + "。"
        text += "只作措辞参考，服从当前要求和字数限制，不替用户做决定或承诺，不提及统计。"
        if len(STYLE_HEADING + text) > min(budget, BLOCK_LIMIT):
            return None, "prompt_budget"
        return StyleHint(STYLE_HEADING + text, {
            "scene": scene, "as_of": data["as_of"], "sample_count": data["current"]["sample_count"],
            "baseline_peers": data["baseline"]["contact_count"],
            "examples": [[e["incoming_id"], e["message_id"]] for e in data["current"]["examples"]],
        }), ""
    except Exception as exc:
        logger.debug("跳过对象表达差异 (%s)", type(exc).__name__)
        return None, "unavailable"
