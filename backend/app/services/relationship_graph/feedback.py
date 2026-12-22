"""按实际送入提示的材料汇总已有建议观察。反馈不反写关系，不复制用户发言。"""

import json

from .behavior import SCENES


def _group(raw):
    try:
        manifest = json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(manifest, dict) or manifest.get("output") not in ("suggestion_card", "answer_with_speeches"):
        return None
    # 旧日志只有候选命中数，不能可靠判定实际使用了什么。
    blocks = manifest.get("blocks")
    claims = manifest.get("graph_claim_ids")
    style = manifest.get("graph_style")
    if (not isinstance(blocks, list) or not isinstance(claims, list) or "graph_style" not in manifest
            or any(type(i) is not int or i <= 0 for i in claims)
            or bool(claims) != ("relationship_graph" in blocks)
            or (style is not None) != ("graph_style" in blocks)
            or (style is not None and (not isinstance(style, dict) or style.get("scene") not in SCENES))):
        return None
    if claims:
        return "both" if style else "graph_only"
    return "style_only" if style else "no_graph"


def feedback_summary(db, account, cid, at, limit):
    if type(cid) is not int or not 0 < cid < 2**63 or not db.execute(
        """SELECT 1 FROM graph_visible_node WHERE account_wxid=? AND conversation_id=? AND kind='person'""",
        (account, cid),
    ).fetchone():
        raise ValueError("私聊尚未建图或不可用")
    groups = {key: dict.fromkeys(("total", "adopted", "rewritten", "dismissed", "unobserved", "conflict"), 0)
              for key in ("no_graph", "graph_only", "style_only", "both")}
    result = {"conversation_id": cid, "as_of": at, "reviewed": 0, "included": 0,
              "clipped": False, "groups": groups}
    # RAG 首次启用时才补充日志列。仅打开统计不应创建表、执行迁移或初始化模型。
    columns = {r["name"] for r in db.execute("PRAGMA table_info(rag_retrieval_logs)")}
    if not {"sent_manifest_json", "run_provenance"} <= columns:
        return result
    rows = db.execute(
        """SELECT l.sent_manifest_json,
                  (SELECT group_concat(o.event_type) FROM suggestion_observations o
                   WHERE o.suggestion_id=s.id AND o.account_wxid=s.account_wxid AND o.batch_id=s.batch_id
                     AND o.created_at BETWEEN shown.created_at AND :at
                     AND o.event_type IN ('adopted','rewritten','dismissed')) AS outcomes
           FROM rag_retrieval_logs l
           JOIN realtime_suggestions s ON s.id=l.suggestion_id AND s.account_wxid=l.account_wxid
           JOIN suggestion_observations shown ON shown.suggestion_id=s.id AND shown.event_type='shown'
             AND shown.account_wxid=s.account_wxid AND shown.batch_id=s.batch_id
           WHERE l.account_wxid=:account AND l.conversation_id=:cid AND l.run_provenance='production'
             AND l.created_at<=:at AND shown.created_at BETWEEN s.created_at AND :at
             AND NOT EXISTS (SELECT 1 FROM rag_retrieval_logs other
                             WHERE other.suggestion_id=s.id AND other.id<>l.id AND other.created_at<=:at)
             AND CASE WHEN json_valid(s.speeches) THEN json_type(s.speeches)='array'
                  AND EXISTS (SELECT 1 FROM json_each(s.speeches) WHERE type='text' AND trim(value)<>'') END
           ORDER BY l.created_at DESC,l.id DESC LIMIT :size""",
        {"account": account, "cid": cid, "at": at, "size": limit + 1},
    ).fetchall()
    result["clipped"] = len(rows) > limit
    result["reviewed"] = min(len(rows), limit)
    for row in rows[:limit]:
        key = _group(row["sent_manifest_json"])
        if key is None:
            continue
        outcomes = (row["outcomes"] or "unobserved").split(",")
        outcome = outcomes[0] if len(outcomes) == 1 else "conflict"
        groups[key][outcome] += 1
        groups[key]["total"] += 1
        result["included"] += 1
    return result
