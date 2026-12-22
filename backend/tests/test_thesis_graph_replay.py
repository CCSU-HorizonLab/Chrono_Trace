"""离线回放在内存中重复执行，不能打开真实聊天库或连接模型。"""

import json
import socket
import sqlite3
from pathlib import Path

import pytest

from backend.scripts import benchmark_thesis_graph, replay_thesis_graph


def test_replay_is_offline_repeatable_and_has_independent_negative_cases(monkeypatch):
    connect = sqlite3.connect

    def memory_only(path, **kwargs):
        if path != ":memory:":
            pytest.fail("回放不应连接磁盘数据库")
        return connect(path, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", memory_only)
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("不应访问网络"))
    result = replay_thesis_graph.run(repeat=2)
    assert result["failures"] == [] and result["model_calls"] == 0
    assert result["groups"]["A"]["evidence_tasks"] == 0
    assert result["groups"]["B"]["style_tasks"] == 0
    assert result["groups"]["C"]["style_tasks"] == 1
    for group in ("B", "C"):
        metrics = result["groups"][group]
        assert metrics["exact_sources"] == metrics["positive_tasks"] == 5
        assert metrics["negative_tasks"] >= 10 and metrics["unexpected_sources"] == 0
        assert metrics["runs"] == 2 * len(replay_thesis_graph.CASES)
    assert result["cross_chat"]["tasks"] == 3
    assert result["cross_chat"]["flat_complete"] >= 1
    assert result["cross_chat"]["graph_complete"] == 3
    serialized = json.dumps(result, ensure_ascii=False)
    assert all(word not in serialized for word in ("小林", "周宁", "私人评价", "这份报告", "谢谢你"))


def test_benchmark_uses_only_its_temporary_database_and_exercises_resume(monkeypatch, tmp_path):
    connect = sqlite3.connect
    paths = []
    monkeypatch.setattr(benchmark_thesis_graph.tempfile, "tempdir", str(tmp_path))

    def temporary_only(path, **kwargs):
        candidate = Path(path).resolve()
        assert candidate.is_relative_to(tmp_path.resolve()) and candidate.name == "bench.db"
        paths.append(candidate)
        return connect(path, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", temporary_only)
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("压测不应访问网络"))
    report = benchmark_thesis_graph.run(chats=6, per_chat=201, repeat=2)
    assert report["messages"] == 1206 and report["integrity"] == "ok"
    assert report["batches"]["samples"] == 12
    assert set(report["queries"]) == {"idle", "overview", "search_miss", "pair_timeline", "behavior"}
    assert all(item["samples"] == 2 for item in report["queries"].values())
    assert len(paths) == 1 and not paths[0].exists()
    with pytest.raises(ValueError):
        benchmark_thesis_graph.run(chats=2)
