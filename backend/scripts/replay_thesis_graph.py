"""用虚构私聊回放 A/B/C 的最终提示与来源清单。只用内存库，不调用模型。

    python backend/scripts/replay_thesis_graph.py --repeat 5
    python backend/scripts/replay_thesis_graph.py --json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import statistics
import sys
import tempfile
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
AT = 1_767_225_600
GROUPS = {"A": "off", "B": "graph", "C": "personalized"}
REQUEST = "可以帮我看看这份报告吗？"
QUESTION = "展板标题错了，找谁改？"
RECEIPT = "收到小林的源文件了，展板改稿找我。"


@dataclass(frozen=True)
class Case:
    name: str
    question: str = QUESTION
    kind: str = ""
    marker: str = ""
    incoming: str = ""


CASES = (
    Case("handoff", kind="handoff", marker="「周宁」"),
    Case("budget", "活动预算表找谁审核？", "handoff", "涉及审核"),
    Case("video", "晚会视频找谁剪辑？", "handoff", "涉及剪辑"),
    Case("ambiguous"), Case("received_only"), Case("late_receipt"),
    Case("rejected"), Case("deleted"), Case("other_account"),
    Case("wrong_duty", "展板找谁印刷？"),
    Case("unrelated", "怎么回？", incoming="路上注意安全"),
    Case("roles", "我们现在什么关系？", "relation", "同学、朋友"),
    Case("living", "最近聊天变少了，是不是疏远了？", "frequency", "只是可能性"),
    Case("ended", "最近聊天变少了，是不是疏远了？", marker="原因未知"),
    Case("no_background", "最近联系少了，怎么回事？", marker="原因未知"),
    Case("style", "按我的语气帮我回", marker="首句更短", incoming=REQUEST),
    Case("override", "帮我回复，语气委婉一点", incoming=REQUEST),
    Case("sparse", "怎么回？", incoming=REQUEST),
)


def _seed(db, case):
    from app.services.relationship_graph import RelationshipGraph

    def chat(key, name, account="trial"):
        return db.execute(
            """INSERT INTO conversations(account_wxid,username,display_name,created_at,updated_at)
               VALUES (?,?,?,1,1)""", (account, key, name),
        ).lastrowid

    def say(cid, text, offset, mine=False):
        return db.execute(
            """INSERT INTO messages(conversation_id,talker,is_sender,message_type,content,timestamp,created_at)
               SELECT id,username,?,1,?,?,1 FROM conversations WHERE id=?""", (mine, text, AT + offset, cid),
        ).lastrowid

    budget = case.name == "budget"
    sender = chat("first", "李双" if budget else "小林")
    recipient = chat("second", "陈青" if budget else "周宁",
                     "outside" if case.name == "other_account" else "trial")
    other = chat("third", "周宁" if case.name == "ambiguous" else "丙方")
    outside = chat("outside", "另一账号", "unrelated")
    say(outside, "这条来自其他账号", -1)
    say(recipient, "不应转述的私人评价", -10)
    gold = []
    if case.name in ("living", "ended", "no_background"):
        if case.name != "no_background":
            gold.append(say(sender, "咱俩开始合租了", -900))
        if case.name == "ended":
            say(sender, "咱俩结束合租了", -500, True)
    elif case.name == "roles":
        gold = [say(sender, "我们俩是朋友", -50), say(sender, "咱俩是同学", -30, True)]
    elif case.name in ("style", "override", "sparse"):
        for cid in (sender, recipient, other):
            for i in range(2 if case.name == "sparse" else 8):
                t = -(10 - i) * 86400
                say(cid, REQUEST, t)
                say(cid, "不了" if cid == sender else "可以啊，收到啦谢谢你", t + 25, True)
    else:
        sent = "我把活动预算表交给了陈青。" if budget else "展板源文件我交给周宁了。"
        receipt = "我收到了李双发来的活动预算表，后续我负责审核" if budget else RECEIPT
        if case.name == "video":
            sent, receipt = "我把晚会视频交给周宁了。", "收到小林的晚会视频了，后续剪辑找我。"
        if case.name == "received_only":
            receipt = "收到小林的展板源文件了"
        gold = [say(sender, sent, -200), say(recipient, receipt, 10 if case.name == "late_receipt" else -100)]
        # 平铺对照能看到同一批获准消息，包括主题相近、与本次分工无关的记录。
        say(other, "展板标题怎么改？活动预算表谁审核？", -60)
    graph = RelationshipGraph("trial", db)
    while not graph.build_next(limit=5)["idle"]:
        pass
    if case.name == "rejected":
        claim = db.execute("SELECT claim_id FROM graph_handoff WHERE side='received'").fetchone()[0]
        graph.correct(claim, 1, reject=True)
    if case.name == "deleted":
        db.execute("DELETE FROM messages WHERE id=?", (gold[1],))
    return sender, gold if case.kind else []


def _flat(db, question):
    """相同账号和时间范围的独立文本检索，只测 top-2 证据覆盖，不向模型发送原文。"""
    def terms(text):
        words = re.findall(r"[\w]+", text.casefold())
        return {w[i:i + 2] for w in words for i in range(len(w) - 1)}

    query = terms(question)
    hits = []
    for row in db.execute(
        """SELECT m.id,m.content,m.timestamp FROM messages m JOIN conversations c ON c.id=m.conversation_id
           WHERE c.account_wxid='trial' AND c.platform='wechat' AND c.is_deleted=0
             AND c.conversation_type='private' AND m.message_type=1 AND m.timestamp<=?""", (AT,),
    ):
        score = len(query & terms(row["content"]))
        if score:
            hits.append((score, row["timestamp"], row["id"]))
    return [r[2] for r in sorted(hits, reverse=True)[:2]]


def _render(db, engine, case, cid, mode):
    from app.services.realtime import relationship_context as rc
    from app.services.realtime.generation_context import apply_generation_scope, resolve_generation_scope
    from app.services.realtime.rag.config import load_rag_settings

    context = {
        "user_context": case.question,
        "recent_messages": ([{"timestamp": AT, "sender_attr": "friend", "content": case.incoming}]
                            if case.incoming else []),
        # 冻结普通记忆未命中时的输入，三组共用。这里不测向量召回和模型质量。
        "retrieval_context": {"no_hit_guard": True, "query": case.question},
    }
    settings = load_rag_settings({"relationship_graph_mode": mode})
    with (patch.object(rc, "load_rag_settings", return_value=settings),
          patch.object(rc, "get_db", return_value=db),
          patch.object(rc, "time", SimpleNamespace(time=lambda: AT))):
        apply_generation_scope(context, resolve_generation_scope(account_wxid="trial", conversation_id=cid))
        start = time.perf_counter()
        prompt = engine._build_prompt("manual_request", "maintain", context,
                                      {"api_base_url": "http://127.0.0.1:11434/v1"})
        elapsed = (time.perf_counter() - start) * 1000
    return prompt, context["_rag_sent_manifest"], elapsed


def run(repeat=1):
    from app.db import connection
    from app.services.realtime.llm_engine import LLMSuggestionEngine
    from app.services.relationship_graph.extract import VERSION

    engine = LLMSuggestionEngine()
    report = {"fixture_version": 1, "extractor_version": VERSION, "as_of": AT, "repeat": repeat,
              "model_calls": 0, "tasks": [], "groups": {}, "failures": []}
    timings = {group: [] for group in GROUPS}
    for case in CASES:
        with closing(sqlite3.connect(":memory:", isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(connection.DatabaseConnection._load_schema_sql())
            cid, gold = _seed(db, case)
            entry = {"id": case.name, "gold": gold, "groups": {}}
            if case.kind == "handoff":
                entry["flat_top2"] = _flat(db, case.question)
            report["tasks"].append(entry)
            with patch.object(connection, "get_db", return_value=db):
                for group, mode in GROUPS.items():
                    result = None
                    for _ in range(repeat):
                        text, manifest, ms = _render(db, engine, case, cid, mode)
                        timings[group].append(ms)
                        ids = manifest["graph_message_ids"]
                        style = bool(manifest["graph_style"])
                        expected = gold if group != "A" else []
                        should_style = group == "C" and case.name == "style"
                        check_marker = case.marker and (should_style if case.name == "style" else group != "A")
                        errors = []
                        expected_kind = case.kind if expected else None
                        if sorted(ids) != sorted(expected) or manifest["graph_kind"] != expected_kind:
                            errors.append("evidence")
                        if len(ids) != len(manifest["graph_claim_ids"]) or any(
                            not db.execute(
                                """SELECT 1 FROM graph_visible_evidence WHERE account_wxid='trial'
                                   AND claim_id=? AND message_id=? AND message_time<=? AND state='active'""",
                                (claim, mid, AT),
                            ).fetchone() for claim, mid in zip(manifest["graph_claim_ids"], ids)
                        ):
                            errors.append("source_unavailable")
                        if style != should_style or (check_marker and case.marker not in text):
                            errors.append("rendering")
                        if any(token in text for token in ("私人评价", "来自其他账号", "收到啦谢谢你", "收到小林")):
                            errors.append("privacy")
                        if not expected and any(token in text for token in ("「周宁」", "「陈青」", "「合租」")):
                            errors.append("unexpected_identity")
                        if case.question not in text or len(text) > 3000:
                            errors.append("budget_or_input")
                        current = {"messages": ids, "claims": manifest["graph_claim_ids"], "style": style,
                                   "chars": len(text), "hash": manifest["prompt_hash"], "errors": errors}
                        if result and result != current:
                            errors.append("non_repeatable")
                        if errors:
                            report["failures"].append([case.name, group, errors])
                        result = current
                    entry["groups"][group] = result
    for group, ms in timings.items():
        records = [t["groups"][group] for t in report["tasks"]]
        positives = [t for t in report["tasks"] if t["gold"]]
        negatives = [t for t in report["tasks"] if not t["gold"]]
        report["groups"][group] = {
            "runs": len(ms), "p50_ms": round(statistics.median(ms), 3),
            "p95_ms": round(sorted(ms)[math.ceil(.95 * len(ms)) - 1], 3),
            "evidence_tasks": sum(bool(r["messages"]) for r in records),
            "style_tasks": sum(r["style"] for r in records),
            "max_chars": max(r["chars"] for r in records),
            "exact_sources": sum(sorted(t["groups"][group]["messages"]) == sorted(t["gold"]) for t in positives),
            "positive_tasks": len(positives),
            "unexpected_sources": sum(bool(t["groups"][group]["messages"]) for t in negatives),
            "negative_tasks": len(negatives),
        }
    cross_chat = [t for t in report["tasks"] if "flat_top2" in t]
    report["cross_chat"] = {
        "tasks": len(cross_chat),
        "flat_complete": sum(sorted(t["flat_top2"]) == sorted(t["gold"]) for t in cross_chat),
        "graph_complete": sum(sorted(t["groups"]["B"]["messages"]) == sorted(t["gold"]) for t in cross_chat),
    }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.repeat <= 100:
        parser.error("--repeat 取 1 至 100")
    # 先隔离应用目录再加载后端，防止首次导入模块读写开发库。
    with tempfile.TemporaryDirectory(prefix="chrono-thesis-") as folder:
        with patch.dict(os.environ, {"CHRONO_TRACE_DATA_DIR": folder, "HF_HUB_OFFLINE": "1"}):
            report = run(args.repeat)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"虚构任务 {len(CASES)} 个，每组重复 {args.repeat} 次。只核对提示与来源，不调用模型。")
        for group, values in report["groups"].items():
            print(group, GROUPS[group], values)
        for task in report["tasks"]:
            if "flat_top2" in task:
                print(task["id"], "标准来源", task["gold"], "文本前两条", task["flat_top2"],
                      "图谱来源", task["groups"]["B"]["messages"])
        print("失败项", report["failures"])
    return int(bool(report["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
