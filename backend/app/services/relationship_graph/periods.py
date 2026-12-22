"""按同一私聊、同类关系、消息时间分段。统计频率不参与判断。"""

from __future__ import annotations

from heapq import nlargest

from .progress import caught_up


def _point(row):
    return {key: row[key] for key in ("claim_id", "message_id", "message_time", "speaker_id")}


def _fold(rows):
    # 只保留每种关系的当前段。连续重复的结束陈述不能创造多段新关系。
    latest = {}
    for row in rows:
        relation = row["relation"]
        ending = row["action"] == "end"
        period = latest.get(relation)
        if period and period["end"] and not ending:
            yield period
            period = None
        if period is None:
            period = latest[relation] = {
                "relation": relation, "status": "observed",
                "first": None, "last_confirmation": None, "end": None,
                "explicit_start": False, "evidence_count": 0,
            }
        period["evidence_count"] += 1
        if ending:
            if not period["end"]:
                period["end"] = _point(row)
            last = period["last_confirmation"]
            period["status"] = ("conflict" if last and last["message_time"] == period["end"]["message_time"]
                                else "ended")
        else:
            if not period["first"]:
                period["first"] = _point(row)
            if row["action"] == "start" and period["first"]["message_time"] == row["message_time"]:
                period["explicit_start"] = True
            period["last_confirmation"] = _point(row)
        period["cursor"] = [row["message_time"], row["message_id"]]
    yield from latest.values()


def relationship_periods(db, account, cid, at, limit, before):
    if (type(at) is not int or type(cid) is not int or cid <= 0
            or (before is not None and (not isinstance(before, (tuple, list)) or len(before) != 2
                                        or any(type(v) is not int for v in before)))):
        raise ValueError("会话、时间或分页位置无效")
    if not db.execute(
        """SELECT 1 FROM graph_visible_node WHERE account_wxid=? AND conversation_id=? AND kind='person'""",
        (account, cid),
    ).fetchone():
        raise ValueError("私聊尚未建图或不可用")
    complete = caught_up(db, account, cid, at)
    # 同一秒的正反陈述显式标为冲突，不依赖导入先后猜测对错。
    rows = db.execute(
        """SELECT r.action,r.relation,e.claim_id,e.message_id,e.message_time,e.speaker_id
           FROM graph_visible_evidence e JOIN graph_relation_signal r
             ON e.account_wxid=r.account_wxid AND e.claim_id=r.claim_id AND e.message_id=r.message_id
           WHERE e.account_wxid=? AND e.conversation_id=? AND e.message_time<=?
             AND e.state='active' AND e.revision=1
           ORDER BY e.message_time,r.action='end',e.message_id""",
        (account, cid, at),
    )
    periods = (p for p in _fold(rows) if before is None or p["cursor"] < list(before))
    page = nlargest(limit + 1, periods, key=lambda p: p["cursor"])
    return {"complete": complete, "periods": page[:limit],
            "next_before": page[limit - 1]["cursor"] if len(page) > limit else None}
