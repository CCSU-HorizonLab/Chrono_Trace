"""关系图谱的本地调用入口。账号从当前设置获取，不接受前端指定归属。"""

from __future__ import annotations

import logging

from ...services.relationship_graph import RelationshipGraph

logger = logging.getLogger(__name__)


class RelationshipGraphApiMixin:
    def _start_graph_worker(self):
        from ...services.relationship_graph.worker import GraphWorker

        with self._settings_lock:
            if getattr(self, "_graph_worker", None) is None:
                worker = GraphWorker()
                worker.start(self._get_active_wechat_account_wxid())
                self._graph_worker = worker

    def _stop_graph_worker(self):
        worker = getattr(self, "_graph_worker", None)
        if worker is not None:
            self._graph_worker = None
            worker.close()

    def get_relationship_build_status(self):
        worker = getattr(self, "_graph_worker", None)
        if worker is None:
            return {"ok": True, "data": {"state": "stopped"}}
        return {"ok": True, "data": worker.status(self._get_active_wechat_account_wxid())}

    def set_relationship_build_paused(self, paused: bool):
        worker = getattr(self, "_graph_worker", None)
        if worker is None:
            return {"ok": False, "error": "后台建图尚未启动"}
        try:
            worker.pause(self._get_active_wechat_account_wxid(), paused)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        return self.get_relationship_build_status()

    def _graph_call(self, operation, *args, **kwargs):
        try:
            account = self._get_active_wechat_account_wxid()
            value = operation(RelationshipGraph(account), *args, **kwargs)
            if account != self._get_active_wechat_account_wxid():
                return {"ok": False, "error": "当前账号已变化，请刷新"}
            return {"ok": True, "data": value}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception:
            logger.exception("关系图谱操作失败，方法 %s", operation.__name__)
            return {"ok": False, "error": "图谱操作失败，请重试"}

    def build_relationship_graph(self, conversation_id: int | None = None, limit: int = 200):
        if conversation_id is None:
            return self._graph_call(RelationshipGraph.build_next, limit)
        return self._graph_call(RelationshipGraph.build_batch, conversation_id, limit)

    def get_relationship_people(self, query: str = "", after_id: int = 0, limit: int = 30,
                                as_of: int | None = None):
        return self._graph_call(RelationshipGraph.people, query, after_id, limit, as_of)

    def get_relationship_overview(self, focus_id: int | None = None, as_of: int | None = None,
                                  limit: int = 12, offset: int = 0):
        return self._graph_call(RelationshipGraph.overview, focus_id, as_of, limit, offset)

    def get_relationship_timeline(self, left_id: int, right_id: int | None = None,
                                  limit: int = 30, before: list | None = None, as_of: int | None = None):
        return self._graph_call(RelationshipGraph.timeline, left_id, right_id, limit, before, as_of)

    def get_relationship_card_history(self, person_id: int, role: str = "card", direction: str = "all",
                                      as_of: int | None = None, limit: int = 30, before: list | None = None):
        return self._graph_call(RelationshipGraph.card_history, person_id, role, direction, as_of, limit, before)

    def get_relationship_periods(self, conversation_id: int, as_of: int | None = None,
                                 limit: int = 30, before: list | None = None):
        return self._graph_call(RelationshipGraph.periods, conversation_id, as_of, limit, before)

    def get_relationship_behavior_overview(self, conversation_id: int, as_of: int | None = None):
        return self._graph_call(RelationshipGraph.behavior_overview, conversation_id, as_of)

    def get_relationship_behavior(self, conversation_id: int, scene: str = "general", as_of: int | None = None):
        return self._graph_call(RelationshipGraph.behavior, conversation_id, scene, as_of)

    def get_relationship_behavior_example(self, conversation_id: int, incoming_id: int, message_id: int,
                                          as_of: int | None = None):
        return self._graph_call(RelationshipGraph.behavior_example, conversation_id, incoming_id, message_id, as_of)

    def get_relationship_feedback(self, conversation_id: int, as_of: int | None = None, limit: int = 100):
        return self._graph_call(RelationshipGraph.feedback, conversation_id, as_of, limit)

    def get_relationship_evidence(self, claim_id: int, limit: int = 20, before_id: int | None = None,
                                  message_id: int | None = None, as_of: int | None = None):
        return self._graph_call(RelationshipGraph.evidence, claim_id, limit, before_id, message_id, as_of)

    def get_pending_relationships(self, after_id: int = 0, limit: int = 30):
        return self._graph_call(RelationshipGraph.pending, after_id, limit)

    def get_relationship_corrections(self, limit: int = 30, before: list | None = None, claim_id: int | None = None):
        return self._graph_call(RelationshipGraph.corrections, limit, before, claim_id)

    def restore_relationship(self, claim_id: int, expected_revision: int, target_revision: int):
        return self._graph_call(RelationshipGraph.restore, claim_id, expected_revision, target_revision)

    def get_relationship_handoff_people(self, after_id: int = 0, limit: int = 30, claim_id: int | None = None):
        return self._graph_call(RelationshipGraph.handoff_people, after_id, limit, claim_id)

    def resolve_relationship_handoff(self, claim_id: int, expected_revision: int, person_id: int | None = None):
        return self._graph_call(RelationshipGraph.resolve_handoff, claim_id, expected_revision, person_id)

    def correct_relationship(self, claim_id: int, expected_revision: int,
                             object_id: int | None = None, reject: bool = False):
        return self._graph_call(RelationshipGraph.correct, claim_id, expected_revision,
                                object_id=object_id, reject=reject)
