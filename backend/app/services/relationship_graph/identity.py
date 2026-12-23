"""本地身份线索。账号决定身份，姓名只用于召回，重名时必须保留所有候选。"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass

from ..wechat.contact_filters import is_excluded_contact_username
from ..wechat.content_codec import decode_message_content


def normalize_label(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


class AliasDirectory:
    """读当前账号的完整私聊和联系人，避免建图顺序改变重名判断。"""

    def __init__(self, db: sqlite3.Connection, account: str):
        self.matches: dict[str, set[str]] = defaultdict(set)
        self.nodes: dict[str, int] = {}
        for row in db.execute(
            """SELECT c.username,n.id,c.display_name,c.nickname,c.remark
               FROM conversations c LEFT JOIN graph_node n
                 ON n.account_wxid=c.account_wxid AND n.conversation_id=c.id AND n.kind='person'
                 AND n.source_key='wx:' || c.username
               WHERE c.account_wxid=? AND c.platform='wechat' AND c.conversation_type='private'
                 AND c.is_deleted=0
               UNION ALL
               SELECT p.username,NULL,p.alias,p.nickname,p.remark
               FROM contacts p WHERE p.account_wxid=? AND p.is_deleted=0
                 AND p.contact_type IN ('friend','stranger')""",
            (account, account),
        ):
            username, node_id, *labels = row
            if username == account or is_excluded_contact_username(username):
                continue
            if node_id is not None:
                self.nodes[username] = node_id
            for label in labels:
                if label and isinstance(label, str) and label.strip():
                    self.matches[normalize_label(label)].add(username)

    def candidates(self, label: str) -> list[int]:
        return sorted(self.nodes[u] for u in self.matches.get(normalize_label(label), ())
                      if u in self.nodes)

    def unique(self, label: str) -> str | None:
        names = self.matches.get(normalize_label(label), ())
        return next(iter(names)) if len(names) == 1 else None


@dataclass(frozen=True)
class ContactCard:
    username: str
    nickname: str


def contact_card(content: str | bytes) -> ContactCard | None:
    """只读名片根元素的账号与昵称。限制大小并拒绝 DTD、外部实体和嵌套伪装。"""
    if isinstance(content, bytes):
        content = decode_message_content(content, 42, max_output_bytes=65536)
    if not isinstance(content, str) or not 0 < len(content) <= 16384 or "<!" in content:
        return None
    try:
        root = ET.fromstring(content)
    except (ET.ParseError, ValueError, LookupError):
        return None
    if root.tag != "msg" or len(root):
        return None
    username = root.get("username", "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{2,96}", username) or is_excluded_contact_username(username):
        return None
    nickname = " ".join(root.get("nickname", "").split())[:64]
    return ContactCard(username, nickname or "名片联系人")
