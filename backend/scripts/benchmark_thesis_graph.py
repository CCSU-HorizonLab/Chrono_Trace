"""在全新临时库中测量私聊建图、空闲检查和图谱查询，全程使用虚构消息。"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import sqlite3
import statistics
import sys
import tempfile
import time
from collections import deque
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
AT = 1_767_225_600
BATCH = 200


def _messages(chats, per_chat):
    for cid in range(1, chats + 1):
        for i in range(per_chat):
            # 前两人各自负责一批同名但无联系的事件，用于检查双人时间线误合并和最坏耗时。
            mine = cid > 2 and i % 2
            if cid <= 2:
                text = f"我负责第{i}次展板改稿"
            elif i % 20 == 0:
                text = "我俩是同学"
            elif i % 20 == 10:
                text = "周宁是我的室友"
            elif mine:
                text = "好" if cid == 3 else "可以啊，谢谢你"
            else:
                text = "可以帮我看看这份报告吗？"
            yield cid, f"peer{cid}", int(mine), text, AT - (per_chat - i) * 600


def _seed(db, chats, per_chat):
    from app.db.connection import DatabaseConnection

    db.row_factory = sqlite3.Row
    db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=NORMAL;
        PRAGMA foreign_keys=ON;
        PRAGMA temp_store=MEMORY;
        PRAGMA cache_size=-65536;
    """)
    db.executescript(DatabaseConnection._load_schema_sql())
    db.execute("BEGIN")
    db.executemany(
        """INSERT INTO conversations(account_wxid,username,display_name,created_at,updated_at)
           VALUES ('trial',?,?,1,1)""",
        ((f"peer{i}", f"虚构人物{i}") for i in range(1, chats + 1)),
    )
    db.executemany(
        """INSERT INTO messages(conversation_id,talker,is_sender,message_type,content,timestamp,created_at)
           VALUES (?,?,?,1,?,?,1)""", _messages(chats, per_chat),
    )
    db.commit()


def _elapsed(start):
    return (time.perf_counter() - start) * 1000


def _stats(values):
    return {"samples": len(values), "p50_ms": round(statistics.median(values), 3),
            "p95_ms": round(sorted(values)[math.ceil(len(values) * .95) - 1], 3)}


def _measure(db, chats, per_chat, repeat):
    from app.services.relationship_graph import RelationshipGraph
    from app.services.relationship_graph.extract import VERSION

    graph = RelationshipGraph("trial", db)
    start = time.perf_counter()
    queue = deque(graph.pending_conversations())
    processed, batches, peers = 0, [], {}
    while queue:
        cid = queue.popleft()
        tick = time.perf_counter()
        result = graph.build_batch(cid, BATCH)
        batches.append(_elapsed(tick))
        processed += result["processed"]
        peers[cid] = result["peer_id"]
        if result["has_more"]:
            queue.append(cid)
    total = _elapsed(start)
    if processed != chats * per_chat or len(peers) != chats or graph.pending_conversations():
        raise RuntimeError("建图进度与虚构消息数不一致")
    report = {
        "fixture_version": 2, "extractor_version": VERSION, "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version, "platform": sys.platform, "chats": chats,
        "messages": processed, "batch_size": BATCH, "build_ms": round(total, 3),
        "batches": _stats(batches), "queries": {},
    }
    checks = {
        "idle": (graph.pending_conversations, lambda result: result == []),
        "overview": (lambda: graph.overview(as_of=AT), lambda result: len(result["edges"]) == min(chats, 12)),
        "pair_timeline": (lambda: graph.timeline(peers[1], peers[2], as_of=AT), lambda result: result == []),
        "search_miss": (lambda: graph.people("不存在的人名", as_of=AT), lambda result: not result["people"]),
        "behavior": (lambda: graph.behavior(3, "request", AT), lambda result: result["current"]["sample_count"] > 0),
        "behavior_overview": (lambda: graph.behavior_overview(3, AT),
                              lambda result: len(result["scenes"]) == 5
                              and result["scenes"]["request"]["current_count"] > 0),
    }
    for name, (query, correct) in checks.items():
        durations = []
        for _ in range(repeat + 1):
            tick = time.perf_counter()
            value = query()
            durations.append(_elapsed(tick))
            if not correct(value):
                raise RuntimeError(f"基准查询结果异常：{name}")
        report["queries"][name] = {"first_ms": round(durations[0], 3), **_stats(durations[1:])}
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
        raise RuntimeError("临时库完整性或外键检查未通过")
    report["integrity"] = "ok"
    return report


def run(chats=60, per_chat=1000, repeat=20):
    if chats < 3 or per_chat < 20 or repeat < 1:
        raise ValueError("至少需要 3 个私聊、每人 20 条消息和 1 次重复查询")
    with tempfile.TemporaryDirectory(prefix="chrono-graph-bench-") as folder:
        with (patch.dict(os.environ, {"CHRONO_TRACE_DATA_DIR": folder, "HF_HUB_OFFLINE": "1"}),
              closing(sqlite3.connect(Path(folder) / "bench.db", isolation_level=None)) as db):
            _seed(db, chats, per_chat)
            return _measure(db, chats, per_chat, repeat)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chats", type=int, default=60)
    parser.add_argument("--per-chat", type=int, default=1000)
    parser.add_argument("--repeat", type=int, default=20)
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.chats, args.per_chat, args.repeat), indent=2))
    except ValueError as exc:
        parser.error(str(exc))
