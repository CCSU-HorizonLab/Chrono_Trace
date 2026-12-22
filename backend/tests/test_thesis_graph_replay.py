"""离线回放在内存中重复执行，不能打开真实聊天库或连接模型。"""

import json
import socket
import sqlite3

import pytest

from backend.scripts import replay_thesis_graph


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
