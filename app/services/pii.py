"""PII 脱敏视图：生成长度与偏移完全一致的 llm_redacted_text。

设计红线（R-08 / Mod-02）：
- 评分/抽取 LLM 只看到 ``llm_redacted_text``（姓名/电话/邮箱/身份证/性别/年龄/照片被掩码）；
- 证据回验仍以原文 ``parsed_text`` 的 ``char_start/char_end/quote`` 为准；
- 脱敏采用**等长掩码**（逐字符替换为 ``*``，不增删字符、不动换行），
  因此任意子串在原文与脱敏文本中的 ``[start, end)`` 完全一致，偏移不会漂移；
- 业务原始文本 ``parsed_text`` 不被修改，供证据 sha256 与 HR 展示视图使用。
"""
from __future__ import annotations

import re

from app.domain.models import PiiSpan

MASK_CHAR = "*"


# 直接命中型 PII（整体掩码，保留长度）
_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_ID18_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_ID15_RE = re.compile(r"(?<!\d)\d{15}(?!\d)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

# 「标签: 值」型 PII：只掩码值部分，保留标签与分隔符，LLM 仍能理解版面
_LABELED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("name", re.compile(r"(?:姓名|名字|Name|NAME|name)[ \t]*[:：][ \t]*([^\n|]{1,40})")),
    ("gender", re.compile(r"(?:性别|Gender|GENDER|gender)[ \t]*[:：][ \t]*([^\n|]{1,12})")),
    ("age", re.compile(r"(?:年龄|Age|AGE|age)[ \t]*[:：][ \t]*([0-9]{1,3}(?:[ \t]*岁)?)")),
    ("birth", re.compile(r"(?:出生年月|出生日期|生日|Birthday|Birth|birth)[ \t]*[:：][ \t]*([^\n|]{1,24})")),
    ("photo", re.compile(r"(?:照片|相片|证件照|Photo|photo)[ \t]*[:：][ \t]*([^\n|]{1,80})")),
)


def _mask_value(value: str) -> str:
    """把值字符串逐字符替换为 ``*``，空白字符保持不变（等长）。"""
    return "".join(ch if ch.isspace() else MASK_CHAR for ch in value)


def _trim_span(text: str, start: int, end: int) -> tuple[int, int]:
    """去掉值首尾空白，避免把换行/空格算作 PII 区间。"""
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def build_llm_redacted_text(text: str) -> tuple[str, list[PiiSpan]]:
    """返回 (等长脱敏文本, 掩码区间列表)。

    - 输入为空/非字符串时原样返回空串；
    - 所有命中区间合并后统一掩码，保证 ``len(redacted) == len(text)``；
    - 区间列表按 start 升序、不重叠。
    """
    if not isinstance(text, str) or not text:
        return (text if isinstance(text, str) else ""), []
    raw_spans: list[tuple[int, int, str]] = []

    for kind, pat in (("phone", _PHONE_RE), ("id_card", _ID18_RE), ("id_card", _ID15_RE), ("email", _EMAIL_RE)):
        for m in pat.finditer(text):
            # 邮箱可能被标签正则再次命中，统一去重合并
            raw_spans.append((m.start(), m.end(), kind))

    for kind, pat in _LABELED_PATTERNS:
        for m in pat.finditer(text):
            vs, ve = m.span(1)
            s, e = _trim_span(text, vs, ve)
            if s < e:
                raw_spans.append((s, e, kind))

    if not raw_spans:
        return text, []

    raw_spans.sort(key=lambda x: (x[0], -x[1]))
    merged: list[tuple[int, int, str]] = []
    for s, e, kind in raw_spans:
        if merged and s <= merged[-1][1]:
            ps, pe, pk = merged[-1]
            merged[-1] = (ps, max(pe, e), pk)
        else:
            merged.append((s, e, kind))

    chars = list(text)
    spans: list[PiiSpan] = []
    for s, e, kind in merged:
        for i in range(s, e):
            if chars[i] not in ("\n", "\r"):
                chars[i] = MASK_CHAR
        spans.append(PiiSpan(kind=kind, start=s, end=e))
    return "".join(chars), spans


def redact_for_llm(text: str) -> str:
    """仅返回等长脱敏文本（LLM 评分/抽取视图）。"""
    return build_llm_redacted_text(text)[0]
