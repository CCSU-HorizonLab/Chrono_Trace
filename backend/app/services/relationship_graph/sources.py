"""图谱只用完整的短文本。SQL 先限制原始字节数，解码后再检查字符数。"""

from ..wechat.content_codec import COMPRESSED_TEXT_PLACEHOLDER, decode_message_content


def short_text(raw, limit: int = 80) -> str | None:
    if isinstance(raw, bytes):
        raw = decode_message_content(raw, 1, max_output_bytes=limit * 4)
    if not isinstance(raw, str) or len(raw) > limit or "\x00" in raw or raw.strip() == COMPRESSED_TEXT_PLACEHOLDER:
        return None
    return raw
