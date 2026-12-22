"""窗口生命周期内的本地增量建图。没有窗口就不创建线程或打开数据库。"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections import deque

from ...db.connection import DatabaseConnection, get_db
from .service import RelationshipGraph

logger = logging.getLogger(__name__)


class GraphWorker:
    """每次在独立连接处理一个短事务，暂停、切号和退出只等当前批次。"""

    def __init__(self, *, batch_size=200, yield_seconds=0.04, poll_seconds=5.0):
        self._size = batch_size
        self._delay = yield_seconds
        self._poll = poll_seconds
        self._lock = threading.Condition()
        self._closed = False
        self._paused = False
        self._account = ""
        self._epoch = 0
        self._state = "idle"
        self._processed = self._matched = self._remaining = self._failed = 0
        self._thread = threading.Thread(target=self._run, name="RelationshipGraph", daemon=True)

    def start(self, account: str):
        self.activate(account)
        self._thread.start()

    def activate(self, account: str):
        account = (account or "").strip()
        with self._lock:
            if self._closed or self._account == account:
                return
            self._account = account
            self._processed = self._matched = self._remaining = self._failed = 0
            self._paused = False
            self._restart()

    def _restart(self):
        self._epoch += 1
        self._state = "paused" if self._paused else ("pending" if self._account else "idle")
        self._lock.notify_all()

    def refresh(self):
        with self._lock:
            if not self._closed:
                self._restart()

    def pause(self, account: str, paused: bool):
        with self._lock:
            if self._closed or not account or self._account != account or type(paused) is not bool:
                raise ValueError("当前账号或暂停参数无效")
            if self._paused != paused:
                self._paused = paused
                self._restart()

    def status(self, account: str):
        with self._lock:
            if not account or self._account != account:
                return {"state": "idle"}
            return {"state": self._state, "processed": self._processed, "matched": self._matched,
                    "queued_conversations": self._remaining, "failed_conversations": self._failed}

    def close(self):
        with self._lock:
            self._closed = True
            self._epoch += 1
            self._state = "stopped"
            self._lock.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout=2)

    def _wait(self, epoch, seconds):
        with self._lock:
            return self._lock.wait_for(lambda: self._epoch != epoch, timeout=seconds)

    def _run(self):
        try:
            while True:
                with self._lock:
                    self._lock.wait_for(lambda: self._closed or (self._account and not self._paused))
                    if self._closed:
                        return
                    account, epoch = self._account, self._epoch
                try:
                    db = get_db()
                    # 保持交互线程原有的超时。后台写锁竞争时主动退让，下一轮重试。
                    db.execute("PRAGMA busy_timeout=200")
                    self._drain(RelationshipGraph(account, db), epoch)
                except Exception:
                    logger.exception("图谱增量构建中断，稍后重试")
                    with self._lock:
                        if epoch == self._epoch:
                            self._state = "retrying"
                    self._wait(epoch, self._poll)
        finally:
            DatabaseConnection.close()

    def _drain(self, graph, epoch):
        # 先取版本再扫队列。扫描期间有新写入也会在下一轮被发现。
        version = graph.db.execute("PRAGMA data_version").fetchone()[0]
        queue = deque(graph.pending_conversations())
        failures = 0
        with self._lock:
            if epoch != self._epoch:
                return
            self._remaining = len(queue)
            self._failed = 0
        while queue:
            with self._lock:
                if epoch != self._epoch:
                    return
                self._state = "building"
            cid = queue.popleft()
            try:
                result = graph.build_batch(cid, self._size)
            except sqlite3.OperationalError as exc:
                if getattr(exc, "sqlite_errorcode", None) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise
                failures += 1
            except ValueError:
                # 排队期间私聊可能被隐藏或移除，不能让它卡住其余联系人。
                failures += 1
            else:
                if result["has_more"]:
                    queue.append(cid)
                with self._lock:
                    if graph.account == self._account:
                        self._processed += result["processed"]
                        self._matched += result["matched"]
            with self._lock:
                if epoch != self._epoch:
                    return
                self._remaining = len(queue)
                self._failed = failures
            if queue and self._wait(epoch, self._delay):
                return
        with self._lock:
            if epoch != self._epoch:
                return
            self._state = "retrying" if failures else "idle"
        # 只在其他连接提交后检查消息游标。空闲时不反复扫描聊天库。
        while not self._wait(epoch, self._poll):
            if failures or graph.db.execute("PRAGMA data_version").fetchone()[0] != version:
                return
