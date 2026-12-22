"""真实线程与独立磁盘库验证后台建图，不访问正式数据目录。"""

import threading
import time

import pytest

from app.db.connection import DatabaseConnection
from app.services.relationship_graph import RelationshipGraph
from app.services.relationship_graph.worker import GraphWorker
from app.webview.bridge import Bridge


@pytest.fixture
def chats(tmp_path):
    DatabaseConnection.close()
    previous = DatabaseConnection._db_path
    db = DatabaseConnection.initialize(str(tmp_path / "background.db"))
    try:
        for i, account in enumerate(("a", "a", "b"), 1):
            db.execute(
                """INSERT INTO conversations(account_wxid,username,display_name,created_at,updated_at)
                   VALUES (?,?,?,1,?)""", (account, f"user{i}", f"联系人{i}", i),
            )
        yield db
    finally:
        DatabaseConnection.close()
        DatabaseConnection._db_path = previous


def add(db, cid, count=1):
    db.executemany(
        """INSERT INTO messages(conversation_id,talker,is_sender,message_type,content,timestamp,created_at)
           VALUES (?,'peer',0,1,'咱俩是同事',100,1)""", [(cid,)] * count,
    )


def wait_for(predicate, timeout=5):
    until = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= until:
            pytest.fail("后台建图超时")
        time.sleep(0.01)


def test_worker_detects_other_connection_and_switches_accounts(chats):
    add(chats, 1, 4)
    add(chats, 3, 2)
    worker = GraphWorker(batch_size=2, yield_seconds=0.01, poll_seconds=0.02)
    worker.start("a")
    try:
        wait_for(lambda: worker.status("a")["state"] == "idle")
        assert worker.status("a")["processed"] == 4
        assert worker.status("b") == {"state": "idle"}
        assert chats.execute("SELECT count(*) FROM graph_node WHERE account_wxid='b'").fetchone()[0] == 0
        add(chats, 1)
        wait_for(lambda: worker.status("a")["processed"] == 5)
        worker.activate("b")
        wait_for(lambda: worker.status("b")["state"] == "idle")
        assert worker.status("b")["processed"] == 2
        assert worker.status("a") == {"state": "idle"}
        worker.activate("")
        assert worker.status("")["state"] == "idle"
    finally:
        worker.close()
    assert not worker._thread.is_alive()


def test_pause_resume_and_restart_use_committed_checkpoint(chats):
    add(chats, 1, 8)
    worker = GraphWorker(batch_size=1, yield_seconds=0.1, poll_seconds=0.05)
    worker.start("a")
    try:
        wait_for(lambda: worker.status("a")["processed"] >= 1)
        worker.pause("a", True)
        worker.refresh()
        assert worker.status("a")["state"] == "paused"
        with pytest.raises(ValueError):
            worker.pause("b", False)
    finally:
        worker.close()
    done = chats.execute("SELECT count(*) FROM graph_evidence").fetchone()[0]
    assert 0 < done < 8
    second = GraphWorker(batch_size=2, yield_seconds=0.01, poll_seconds=0.02)
    second.start("a")
    try:
        wait_for(lambda: second.status("a")["state"] == "idle")
        assert second.status("a")["processed"] == 8 - done
        assert chats.execute("SELECT count(*) FROM graph_evidence").fetchone()[0] == 8
        second.pause("a", True)
        add(chats, 1)
        second.pause("a", False)
        wait_for(lambda: second.status("a")["processed"] == 9 - done)
    finally:
        second.close()


def test_busy_writer_retries_without_advancing(chats):
    add(chats, 1)
    chats.execute("BEGIN IMMEDIATE")
    worker = GraphWorker(poll_seconds=0.1)
    worker.start("a")
    try:
        wait_for(lambda: worker.status("a")["failed_conversations"] > 0)
        assert not chats.execute("SELECT * FROM graph_checkpoint").fetchall()
        assert chats.execute("PRAGMA busy_timeout").fetchone()[0] == 30000
        chats.execute("COMMIT")
        wait_for(lambda: worker.status("a")["processed"] == 1)
    finally:
        chats.rollback()
        worker.close()


def test_newest_first_then_rotate_without_starving_small_chats(chats, monkeypatch):
    add(chats, 1)
    add(chats, 2, 3)
    seen = []
    original = RelationshipGraph.build_batch

    def track(graph, cid, limit):
        seen.append(cid)
        return original(graph, cid, limit)

    monkeypatch.setattr(RelationshipGraph, "build_batch", track)
    worker = GraphWorker(batch_size=1, yield_seconds=0.001)
    worker.start("a")
    try:
        wait_for(lambda: worker.status("a")["state"] == "idle")
        assert seen == [2, 1, 2, 2]
    finally:
        worker.close()


def test_bridge_lifecycle_is_idempotent(chats):
    bridge = Bridge.__new__(Bridge)
    bridge._settings_lock = threading.RLock()
    bridge._get_active_wechat_account_wxid = lambda: "a"
    assert bridge.get_relationship_build_status()["data"]["state"] == "stopped"
    add(chats, 1)
    bridge._start_graph_worker()
    worker = bridge._graph_worker
    try:
        bridge._start_graph_worker()
        assert worker is bridge._graph_worker
        wait_for(lambda: bridge.get_relationship_build_status()["data"]["state"] == "idle")
        assert bridge.set_relationship_build_paused(True)["data"]["state"] == "paused"
        assert not bridge.set_relationship_build_paused("false")["ok"]
        assert bridge.set_relationship_build_paused(False)["ok"]
    finally:
        bridge._stop_graph_worker()
        bridge._stop_graph_worker()
    assert bridge.get_relationship_build_status()["data"]["state"] == "stopped"
    assert not worker._thread.is_alive()
