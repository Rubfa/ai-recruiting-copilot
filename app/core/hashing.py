"""共享哈希助手（B1：合并 config_store/personas 重复的 _sha256_text）。"""
from __future__ import annotations

import hashlib


def sha256_text(text: str) -> str:
    """返回 UTF-8 文本的 sha256 十六进制摘要。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()