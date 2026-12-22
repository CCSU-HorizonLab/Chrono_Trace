"""识别标准聊天消息、转账气泡和系统通知。供图谱与实时窗口共用，无模型依赖。"""

from __future__ import annotations

import re
from typing import Any

KIND_HUMAN_CHAT = "human_chat"
KIND_TRANSFER_EVENT = "transfer_event"
KIND_SYSTEM_NOTICE = "system_notice"
KIND_UNPARSEABLE = "unparseable"

# 资金事件:只匹配事件性文本,正常文字提及转账("我昨天给你转了钱记得收")
# 不含下列强模式,不会被误伤。真实缓冲区样例:"￥40.00 已收款 微信转账"、
# "￥42.50 已被接收 微信转账"(后者曾被上游标成 friend 普通消息)。
TRANSFER_TEXT_PATTERNS = (
    "[转账]",
    "[收款]",
    "[红包]",
    "向你转账",
    "给你转账",
    "已收款",
    "已收钱",
    "已被接收",
    "收到转账",
    "朋友转账",
    "微信转账",
    "转账给你",
    "退还转账",
    "已退还",
    "已存入零钱",
    "领取了红包",
    "发出红包",
    "微信支付收款",
    "收款到账",
)

SYSTEM_NOTICE_PATTERNS = (
    "撤回了一条消息",
    "撤回了一条新消息",
    "拍了拍",
    "以下为新消息",
    "以下是新消息",
    "以上是打招呼的内容",
    "你已添加了",
    "对方开启了朋友验证",
    "开启了朋友验证",
    "请先发送朋友验证请求",
    "对方开启了免打扰",
    "以上的消息",
    " invited ",  # 群邀请
    "加入了群聊",
    "修改群名为",
    "你被移出群聊",
)

UNPARSEABLE_PATTERNS = (
    "[不支持的消息类型]",
    "[未知消息]",
    "[Invalid message]",
)

# 审核返工 3:资金/通知事件的文本判定必须"长得像事件气泡",不能只凭
# 包含关键词——"我明天给你转账"是承诺、"你收到转账了吗"是追问、
# "别再给我拍了拍了"是边界表达,都是生成建议需要的正常聊天。
_TRANSFER_EXACT_PHRASES = frozenset(
    (
        "已收款", "已收钱", "已被接收", "收到转账", "微信转账", "已存入零钱",
        "收款到账", "退还转账", "已退还", "领取了红包", "发出红包", "朋友转账",
    )
)
_SYSTEM_TEXT_HEADS = "对你以已请加"

_SYSTEM_NOTICE_RE = re.compile("|".join(re.escape(pattern) for pattern in SYSTEM_NOTICE_PATTERNS))
_TRANSFER_RE = re.compile("|".join(re.escape(pattern) for pattern in TRANSFER_TEXT_PATTERNS))
_UNPARSEABLE_RE = re.compile("|".join(re.escape(pattern) for pattern in UNPARSEABLE_PATTERNS))
# 金额引导的资金事件(￥/$/¥ + 数字,后接转账/收款措辞),兜底覆盖措辞变体。
_TRANSFER_AMOUNT_RE = re.compile(r"^[￥$¥]\s*\d+(?:\.\d+)?(?:\s*元)?.{0,20}(?:转账|收款|红包|接收|存入)")


def _looks_like_transfer_bubble(content: str) -> bool:
    text = content.strip()
    if not text:
        return False
    if _TRANSFER_AMOUNT_RE.match(text):
        return True
    if text.startswith("[") and any(token in text for token in ("[转账]", "[收款]", "[红包]")):
        return True
    if text in _TRANSFER_EXACT_PHRASES:
        return True
    # "向你转账100元"这类带金额的短事件措辞;无金额一律视为人工聊天。
    if (
        any(token in text for token in ("向你转账", "给你转账", "转账给你"))
        and re.search(r"\d+(?:\.\d+)?", text)
        and len(text) <= 30
    ):
        return True
    return False


def _looks_like_system_notice_text(content: str) -> bool:
    text = content.strip()
    # 系统通知开头主语固定(对方/你/以下/已/请/加入…);"别再给我拍了拍了"
    # 这类以"别"开头的边界表达不是通知。
    return bool(text) and len(text) <= 40 and text[0] in _SYSTEM_TEXT_HEADS and bool(_SYSTEM_NOTICE_RE.search(text))


def classify_message_kind(message: dict[str, Any] | None) -> str:
    """把单条消息分类为 human_chat / transfer_event / system_notice / unparseable。

    判定优先级:消息类型/发送者标记(结构性证据)> 严格事件气泡文本。
    正常文字里"提到"转账/撤回/拍了拍的一律保留为人工聊天。
    """
    if not isinstance(message, dict):
        return KIND_UNPARSEABLE

    sender_attr = str(message.get("sender_attr") or "").strip().lower()
    message_type = str(message.get("message_type") or message.get("type") or "").strip().lower()

    if sender_attr == "system" or message_type in {"system", "notice"}:
        return KIND_SYSTEM_NOTICE
    if message_type in {"transfer", "red_packet", "payment", "wallet"}:
        return KIND_TRANSFER_EVENT

    content = str(message.get("content") or "").strip()
    if not content:
        return KIND_UNPARSEABLE
    if _UNPARSEABLE_RE.search(content):
        return KIND_UNPARSEABLE
    if _looks_like_transfer_bubble(content):
        return KIND_TRANSFER_EVENT
    if _looks_like_system_notice_text(content):
        return KIND_SYSTEM_NOTICE
    return KIND_HUMAN_CHAT
