"""图谱测试共用虚构私聊和临时库。"""

import pytest

from app.db.connection import DatabaseConnection


@pytest.fixture
def isolated_db(tmp_path):
    DatabaseConnection.close()
    previous = DatabaseConnection._db_path
    try:
        yield DatabaseConnection.initialize(str(tmp_path / "graph.db"))
    finally:
        DatabaseConnection.close()
        DatabaseConnection._db_path = previous


def chat(db, key, name, account="a", kind="private"):
    return db.execute(
        """INSERT INTO conversations(account_wxid,username,display_name,conversation_type,created_at,updated_at)
           VALUES(?,?,?,?,1,1)""", (account, key, name, kind),
    ).lastrowid


def say(db, cid, text, at=100, mine=False):
    return db.execute(
        """INSERT INTO messages(conversation_id,talker,is_sender,message_type,content,timestamp,created_at)
           SELECT id,username,?,1,?,?,1 FROM conversations WHERE id=?""",
        (int(mine), text, at, cid),
    ).lastrowid


def card(db, cid, target, at, mine=True, nickname="阿青"):
    xml = f'<msg username="{target}" nickname="{nickname}" bigheadimgurl="private-url"/>'
    mid = say(db, cid, xml, at, mine)
    db.execute("UPDATE messages SET message_type=42 WHERE id=?", (mid,))
    return mid
