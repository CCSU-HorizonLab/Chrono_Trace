"""按查询时点核对私聊的抽取进度，兼容按入库顺序补导的早期消息。"""

from .extract import VERSION


def caught_up(db, account, cid, at) -> bool:
    return db.execute(
        """SELECT 1 FROM graph_checkpoint p
           JOIN graph_visible_node n ON n.account_wxid=p.account_wxid AND n.conversation_id=p.conversation_id
           WHERE p.account_wxid=? AND p.conversation_id=? AND p.version=? AND n.kind='person'
             AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id=p.conversation_id
                 AND m.id>p.last_message_id AND m.message_type IN (1,42) AND m.timestamp<=?)""",
        (account, cid, VERSION, at),
    ).fetchone() is not None
