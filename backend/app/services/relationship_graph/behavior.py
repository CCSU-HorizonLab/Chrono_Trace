"""本人在同类对话中的表达和明确表态。仅按需读取有上限的私聊样本，不保存聊天副本。"""

from __future__ import annotations

import re
from collections import Counter
from statistics import fmean

from ..message_kind import KIND_HUMAN_CHAT, classify_message_kind
from ..wechat.contact_filters import is_excluded_contact_username
from .periods import relationship_periods
from .sources import short_text

SCENES = ("general", "planning", "request", "support", "boundary")
WINDOW = 90 * 86400
MIN_TARGET = 5
MIN_OTHER = 3
MIN_PEERS = 2
MAX_PEERS = 16
MESSAGE_CAP = 320
_MARKERS = (
    ("boundary", re.compile(r"不要再|别再|别这样|不想再|不方便说|让我静静|请尊重|越界|吵架|生你的气")),
    ("support", re.compile(r"好难受|很难过|心情不好|心情很差|好烦|压力好大|好崩溃|好焦虑|有点丧|想哭|快撑不住")),
    ("request", re.compile(r"帮我|帮个忙|帮忙|能帮|能不能帮|麻烦你|请你|方便.{0,12}(?:发|给|看|借|改|查|拿)")),
    ("planning", re.compile(r"要不要一起|一起.{0,12}(?:吗|么|不|吧|[?？])|有空吗|约个|几点见|哪天见|去不去")),
)
_QUESTION = re.compile(r"[?？]|[吗么嘛呢]$")
_COURTESY = re.compile(r"谢谢|多谢|辛苦|麻烦|不好意思|抱歉|劳烦|请问|拜托|打扰")
_EMOJI = re.compile(r"[\U0001f300-\U0001faff\u2600-\u27bf]|\[[\u4e00-\u9fff]{1,6}\]")
_CHOICES = (
    ("decline", re.compile(r"(?:抱歉|不好意思)?(?:不行|不方便|不了|不去|算了|不可以|没空|我没空|我不去|我去不了|去不了|帮不了|我帮不了)(?:啦|了|呀|哈)?")),
    ("defer", re.compile(r"(?:我)?(?:看看再说|再看看|再想想|考虑一下|晚点再说|等会再说|回头再说|还不确定)(?:吧|哈)?")),
    ("accept", re.compile(r"(?:可以|行|好的|没问题|好啊|当然可以|我来|我来吧|我去|好呀|好|好哒)(?:啊|呀|啦|的|哈)?")),
)
_METRICS = ("mean_chars", "question_rate", "courtesy_rate", "emoji_rate")


def scene_of(text: str) -> str:
    return next((kind for kind, pattern in _MARKERS if pattern.search(text[:320])), "general")


def _choice(scene: str, text: str) -> str:
    if scene not in ("planning", "request"):
        return "unknown"
    raw = text.strip().rstrip("。！!～~").replace("，", "").replace(",", "")
    return next((name for name, pattern in _CHOICES if pattern.fullmatch(raw)), "unknown")


def _chat_text(row):
    text = short_text(row["content"], 320) if row["message_type"] == 1 else None
    if (not text or text.lstrip().startswith(("<", "[图片]", "[语音]", "[视频]", "[文件]", "[动画表情]"))
            or classify_message_kind({"content": text}) != KIND_HUMAN_CHAT):
        return None
    return text


def _summaries(db, cid, start, stop, scenes):
    """只取对方消息之后紧邻的第一条本人文本。撤回、媒体和长间隔均断开配对。"""
    rows = db.execute(
        """SELECT id,timestamp,message_type,is_sender,
                  CASE WHEN message_type=1 AND length(CAST(content AS BLOB))<=4096 THEN content END AS content
           FROM messages WHERE conversation_id=? AND timestamp>=? AND timestamp<?
           ORDER BY timestamp DESC,id DESC LIMIT ?""",
        (cid, start, stop, MESSAGE_CAP + 1),
    ).fetchall()
    # 入库 ID 无法反映同一秒内的真实发言顺序。多取的一条也参与检查采样边界上的并列。
    counts = Counter(r["timestamp"] for r in rows)
    samples = {scene: [] for scene in scenes}
    for reply, incoming in zip(rows[:MESSAGE_CAP - 1], rows[1:MESSAGE_CAP]):
        if (incoming["is_sender"] != 0 or reply["is_sender"] != 1
                or counts[incoming["timestamp"]] != 1 or counts[reply["timestamp"]] != 1
                or not 0 < reply["timestamp"] - incoming["timestamp"] <= 1800):
            continue
        prompt, answer = _chat_text(incoming), _chat_text(reply)
        if not prompt or not answer:
            continue
        scene = scene_of(prompt)
        if scene not in samples:
            continue
        text = answer.strip()
        samples[scene].append({
            "message_id": reply["id"], "incoming_id": incoming["id"], "timestamp": reply["timestamp"],
            "mean_chars": len(text), "question_rate": bool(_QUESTION.search(text)),
            "courtesy_rate": bool(_COURTESY.search(text)), "emoji_rate": bool(_EMOJI.search(text)),
            "choice": _choice(scene, text),
        })
    return {k: _summary(v) for k, v in samples.items()}, len(rows) > MESSAGE_CAP


def _summary(samples):
    choices = Counter(s["choice"] for s in samples)
    return {
        "sample_count": len(samples),
        "active_days": len({s["timestamp"] // 86400 for s in samples}),
        "style": {key: round(fmean(s[key] for s in samples), 3) for key in _METRICS} if samples else {},
        "choices": {key: choices[key] for key in ("accept", "decline", "defer", "unknown")},
        "examples": [{key: s[key] for key in ("message_id", "incoming_id", "timestamp", "choice")}
                     for s in samples[:3]],
    }


def _sufficient(summary, minimum):
    return summary["sample_count"] >= minimum and summary["active_days"] >= 2


def _delta(left, right):
    return {key: round(left[key] - right[key], 3) for key in _METRICS}


def _choice_delta(summary, rates):
    # “之后做了什么”不可由首句答复得出。明确表态过少时只返回次数。
    if not rates or summary["sample_count"] - summary["choices"]["unknown"] < MIN_TARGET:
        return None
    return {k: round(v / summary["sample_count"] - rates[k], 3) for k, v in summary["choices"].items()}


def _peers(db, account, cid, start, stop):
    # 按截至该时点的近期活动挑选对照，不能使用 conversations.updated_at 引入未来信息。
    rows = db.execute(
        """SELECT c.id,c.username,
                  (SELECT max(m.timestamp) FROM messages m WHERE m.conversation_id=c.id
                     AND m.timestamp>=? AND m.timestamp<?) AS latest
           FROM conversations c WHERE c.account_wxid=? AND c.id<>? AND c.platform='wechat'
             AND c.is_deleted=0 AND c.conversation_type='private' AND c.username<>c.account_wxid
           ORDER BY latest DESC,c.id""",
        (start, stop, account, cid),
    )
    peers = []
    for row in rows:
        if row["latest"] is None or len(peers) == MAX_PEERS:
            break
        if not is_excluded_contact_username(row["username"]):
            peers.append(row["id"])
    return peers


def _intervals(db, account, cid, at):
    # 时间窗仅限制取样量。最近明确开始或结束会截断当前样本，普通“是朋友”不构成变点。
    history = relationship_periods(db, account, cid, at, 100, None)
    milestones = set()
    for p in history["periods"]:
        if p["status"] == "conflict":
            continue
        if p["explicit_start"]:
            milestones.add(p["first"]["message_time"])
        if p["end"]:
            milestones.add(p["end"]["message_time"])
    stop = at + 1
    start = max(0, stop - WINDOW, max(milestones, default=0))
    previous = max(0, start - WINDOW, max((t for t in milestones if t < start), default=0))
    boundary = "statement" if start in milestones else "sampling_window"
    return previous, start, stop, boundary, history["complete"]


def _compare(db, account, cid, scenes, at):
    """一次选取时间窗和对照联系人。每段私聊只取一批消息，各场景分别判断样本量。"""
    previous, start, stop, boundary, complete = _intervals(db, account, cid, at)
    current, partial = _summaries(db, cid, start, stop, scenes)
    prior, prior_partial = _summaries(db, cid, previous, start, scenes)
    # 补导中仍可查看本人样例。阶段边界未确定时不读取其他私聊，不给出跨对象或跨阶段差异。
    peers = {scene: [] for scene in scenes}
    other_partial = False
    for other in _peers(db, account, cid, start, stop) if complete else ():
        summaries, clipped = _summaries(db, other, start, stop, scenes)
        other_partial |= clipped
        for scene, summary in summaries.items():
            if _sufficient(summary, MIN_OTHER):
                peers[scene].append(summary)
    context = {
        "conversation_id": cid, "as_of": at,
        "window": {"from": start, "to_exclusive": stop, "boundary": boundary, "prior_from": previous},
        "limits": {"messages_per_chat": MESSAGE_CAP, "max_peers": MAX_PEERS,
                   "current_clipped": partial, "prior_clipped": prior_partial, "others_clipped": other_partial},
    }
    return context, {s: _compare_scene(s, current[s], prior[s], peers[s], complete) for s in scenes}


def _compare_scene(scene, current, prior, peers, complete):
    usable = complete and _sufficient(current, MIN_TARGET)
    # 联系人等权，避免消息最多的一个人决定“我平常怎样回复”。不返回其他人的身份或原文。
    baseline = {
        "contact_count": len(peers), "sample_count": sum(p["sample_count"] for p in peers),
        "style": {}, "choice_rates": {},
    }
    if len(peers) >= MIN_PEERS:
        baseline["style"] = {k: round(fmean(p["style"][k] for p in peers), 3) for k in _METRICS}
        if (scene in ("planning", "request")
                and sum(p["sample_count"] - p["choices"]["unknown"] for p in peers) >= MIN_TARGET):
            baseline["choice_rates"] = {
                k: round(fmean(p["choices"][k] / p["sample_count"] for p in peers), 3)
                for k in current["choices"]
            }
    comparable = usable and _sufficient(prior, MIN_TARGET)
    past_rates = ({k: v / prior["sample_count"] for k, v in prior["choices"].items()}
                  if comparable and prior["sample_count"] - prior["choices"]["unknown"] >= MIN_TARGET else {})
    status = "ready" if baseline["style"] else "insufficient_baseline"
    if not usable:
        status = "insufficient_target" if complete else "graph_pending"
    return {
        "current": current, "prior": prior, "baseline": baseline,
        "difference": _delta(current["style"], baseline["style"]) if usable and baseline["style"] else None,
        "change": _delta(current["style"], prior["style"]) if comparable else None,
        "choice_difference": _choice_delta(current, baseline["choice_rates"]) if usable else None,
        "choice_change": _choice_delta(current, past_rates) if usable else None,
        "status": status,
    }


def compare_behavior(db, account, cid, scene, at):
    if scene not in SCENES or type(at) is not int or not 0 <= at < 2 ** 63 - 1:
        raise ValueError("场景或截止时间无效")
    context, items = _compare(db, account, cid, (scene,), at)
    return {**context, "scene": scene, **items[scene]}


def behavior_overview(db, account, cid, at):
    """本人浏览用的五类场景摘要。详细指标、表态次数和原文位置只在单场景中返回。"""
    context, items = _compare(db, account, cid, SCENES, at)
    scenes = {}
    for scene, item in items.items():
        scenes[scene] = {
            "status": item["status"],
            "current_count": item["current"]["sample_count"],
            "prior_count": item["prior"]["sample_count"],
            "baseline_count": item["baseline"]["sample_count"],
            "baseline_peers": item["baseline"]["contact_count"],
            "difference": item["difference"], "change": item["change"],
            "choice_difference": item["choice_difference"], "choice_change": item["choice_change"],
        }
    return {**context, "scenes": scenes}


def example(db, account, cid, incoming_id, message_id, at):
    """仅返回当前账号真实私聊的一对相邻消息，重新核对原文和上下文是否仍可见。"""
    if any(type(i) is not int or not 0 < i < 2**63 for i in (cid, incoming_id, message_id)):
        raise ValueError("会话或样例编号无效")
    rows = db.execute(
        """SELECT m.id,m.is_sender,m.message_type,m.timestamp,
                  CASE WHEN m.message_type=1 AND length(CAST(m.content AS BLOB))<=4096 THEN m.content END AS content
           FROM graph_visible_node n JOIN messages m ON m.conversation_id=n.conversation_id
           WHERE n.account_wxid=? AND n.conversation_id=? AND n.kind='person' AND m.id IN (?,?)
             AND m.timestamp<=?
           ORDER BY m.timestamp,m.id""",
        (account, cid, incoming_id, message_id, at),
    ).fetchall()
    if len(rows) != 2:
        return None
    incoming, reply = rows
    if (incoming["id"] != incoming_id or reply["id"] != message_id
            or incoming["is_sender"] != 0 or reply["is_sender"] != 1
            or not 0 < reply["timestamp"] - incoming["timestamp"] <= 1800):
        return None
    prompt, answer = _chat_text(incoming), _chat_text(reply)
    if not prompt or not answer:
        return None
    if db.execute(
        """SELECT 1 FROM messages WHERE conversation_id=? AND timestamp BETWEEN ? AND ?
             AND id NOT IN (?,?) LIMIT 1""",
        (cid, incoming["timestamp"], reply["timestamp"], incoming_id, message_id),
    ).fetchone():
        return None
    return {"incoming": {**incoming, "content": prompt}, "reply": {**reply, "content": answer}}
