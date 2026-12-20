"""简历确定性章节切分（证据 v2 / plan-002 §3.1）。

职责边界：
- 纯函数、零 LLM、零网络/外部依赖；只做 Markdown 标题边界识别与 taxonomy 别名归类；
- 不提取字段、不改写原文、不生成证据；切片区间严格基于原文偏移；
- taxonomy 唯一真源为 ``config/rubrics/resume_taxonomy.yaml``（经 ``load_config`` 加载/校验），
  本模块不硬编码第二份别名表；
- 双视图（``parsed_text`` 原文与 ``llm_redacted_text`` 脱敏视图）必须等长，切片偏移一致；
- 覆盖守恒：非空文本的所有 section 区间互斥且恰好覆盖 ``[0, len(parsed_text))``，
  区间长度之和等于原文长度；空文本返回空列表；未匹配/无标题内容进 fallback/extra，不丢字。

语义约定：
- 支持两类标题边界：
  1) Markdown ATX 标题：仅 taxonomy ``section_rules.heading_levels``（默认 1/2，即 ``#``/``##``）
     是章节边界；``###`` 及更深层级保留在父章节内；
  2) 纯文本独立标题行（真实上传的 PDF/DOCX/TXT 解析产物没有 Markdown 前缀）：整行
     （去除换行与首尾空白、仅首行允许 BOM）按 taxonomy 归一化后必须精确命中类别
     id/label/alias，才作为章节边界；正文语句（如「教育背景要求：本科」）因整行
     归一化后不等于任何别名而不会被误切，未命中的纯文本行永不单独成节（不丢字，
     归入当前章节）。列表符号行与 4 空格/Tab 缩进代码行不按纯文本标题识别；
- 代码围栏内不识别标题；闭合围栏仅允许与开启围栏同字符且长度不短于开启围栏的
  marker 后跟空白（`````python```` 之类的 info string 不能提前闭合围栏）；
- 归一化后命中 ``ignore_titles`` 的文档标题（如「个人简历」「Resume」）不作为章节边界；
- 标题命中类别 id/label → ``source="rule"``；命中 aliases → ``source="alias"``；
- 未匹配标题仍切分为独立 section，``category=None``、``source="fallback"``、``label`` 取原标题，
  供后端进入 ``extra_sections``（text 取原文切片，不允许 LLM 改写）；
- 全文无有效标题时返回单个 fallback section（label 取 ``fallback_label``，category=None）；
- 注意「其他」：显式标题「## 其他」按 taxonomy 归类为 ``self_evaluation``（source=alias）；
  仅无标题/未匹配时的兜底 section 才使用 ``fallback_label``「其他」（category=None，source=fallback）。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping

from app.core.config import (
    ConfigError,
    load_config,
    normalize_resume_title,
    validate_resume_taxonomy,
)
from app.core.immutable import thaw


class ResumeSectionError(ValueError):
    """章节切分输入/配置错误（fail-closed）。"""


# Markdown ATX 标题：最多 3 个前导空格 + 1..6 个 # + 标题文本（容忍 # 后无空格）
_HEADING_RE = re.compile(r"^(?P<indent> {0,3})(?P<hashes>#{1,6})[ \t]*(?P<title>.*?)[ \t]*\r?\n?$")
# 代码围栏：围栏内的 # 行不视为标题边界（避免误切代码样例）
_FENCE_RE = re.compile(r"^ {0,3}(?P<fence>`{3,}|~{3,})")
# 标题尾部可选的闭合 # 串（CommonMark ATX 标题语法）
_TRAILING_HASHES_RE = re.compile(r"[ \t]+#+[ \t]*$")
# 纯文本标题行：整行必须是一个独立标题（拒绝列表项/引用/缩进代码块，避免把正文列表误切）
_PLAIN_BULLET_RE = re.compile(r"^(?:[-+•·]\s+|\*\s+|>\s*)")
_PLAIN_INDENTED_CODE_RE = re.compile(r"^(?: {4,}|\t)")
_PLAIN_TITLE_MAX_RAW_CHARS = 64
# 闭合围栏只允许 marker 后接空白（CommonMark：闭合围栏不得带 info string）
_FENCE_CLOSE_RE = re.compile(r"^ {0,3}(?P<fence>`{3,}|~{3,})[ \t]*\r?\n?$")


def load_taxonomy(root: str | Path | None = None) -> dict[str, Any]:
    """从配置真源加载并校验简历 taxonomy（返回可变 dict 副本）。"""
    bundle = load_config(root)
    taxonomy = thaw(bundle.taxonomy)
    if not isinstance(taxonomy, dict):
        raise ResumeSectionError("resume_taxonomy.yaml 必须为 mapping")
    return taxonomy


def _resolve_taxonomy(
    taxonomy: Mapping[str, Any] | None, root: str | Path | None
) -> dict[str, Any]:
    if taxonomy is None:
        return load_taxonomy(root)
    plain = thaw(taxonomy)
    if not isinstance(plain, dict):
        raise ResumeSectionError("taxonomy 必须为 mapping")
    try:
        validate_resume_taxonomy(plain)
    except ConfigError as exc:
        raise ResumeSectionError(f"taxonomy 校验失败: {exc}") from exc
    return plain


def _build_alias_index(taxonomy: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """构造 归一化标题 → (category_id, source) 映射。

    id/label 属于规则名（source=rule），aliases 属于别名（source=alias）；
    同类别内 alias 与 label 归一化相同（如「基本信息」）时保留 rule。
    """
    index: dict[str, tuple[str, str]] = {}
    categories = taxonomy["categories"]
    for cat in categories:
        for raw_title in (cat["id"], cat["label"]):
            key = normalize_resume_title(raw_title, taxonomy)
            index[key] = (cat["id"], "rule")
    for cat in categories:
        for raw_title in cat["aliases"]:
            key = normalize_resume_title(raw_title, taxonomy)
            index.setdefault(key, (cat["id"], "alias"))
    return index


def _iter_heading_candidates(
    text: str,
    taxonomy: dict[str, Any],
    alias_index: Mapping[str, tuple[str, str]],
) -> list[tuple[int, int, str]]:
    """扫描所有作为章节边界的标题行，返回 (char_start, level, title)。

    支持 Markdown ATX 标题与纯文本独立标题行（整行归一化后精确命中 taxonomy 别名）：
    - ATX 仅保留 heading_levels 中的层级；``###`` 等子标题留在父章节；
    - 纯文本标题必须是独立行且命中已知别名，正文语句/列表项/缩进代码不会被误切；
    - 代码围栏内标题不切；忽略空标题、ignore_titles 与文档首行 BOM（保留原偏移）。
    """
    rules = taxonomy["section_rules"]
    heading_levels = {int(level) for level in rules["heading_levels"]}
    ignore_keys = {
        normalize_resume_title(raw, taxonomy) for raw in rules["ignore_titles"]
    }
    candidates: list[tuple[int, int, str]] = []
    offset = 0
    fence_char = ""
    fence_len = 0
    for line_no, line in enumerate(text.splitlines(keepends=True)):
        line_start = offset
        offset += len(line)
        # P2-2：只剥除文档首行行首 BOM，仅用于识别，不改变 line_start/offset 与原文切片
        scan_line = line.lstrip("\ufeff") if line_no == 0 else line
        if fence_char:
            close_match = _FENCE_CLOSE_RE.match(scan_line)
            if close_match:
                marker = close_match.group("fence")
                if marker[0] == fence_char and len(marker) >= fence_len:
                    fence_char, fence_len = "", 0
            # 围栏内任何行（包括带 info string 的伪闭合行）都不是标题边界
            continue
        fence_match = _FENCE_RE.match(scan_line)
        if fence_match:
            marker = fence_match.group("fence")
            fence_char, fence_len = marker[0], len(marker)
            continue
        match = _HEADING_RE.match(scan_line)
        if match:
            level = len(match.group("hashes"))
            if level not in heading_levels:
                continue
            raw_title = match.group("title") or ""
            # 去除 BOM 与尾部闭合 #，再按 taxonomy 规则归一化
            title = _TRAILING_HASHES_RE.sub("", raw_title).strip().lstrip("\ufeff").strip()
            if not title:
                continue
            key = normalize_resume_title(title, taxonomy)
            if not key or key in ignore_keys:
                continue
            candidates.append((line_start, level, title))
            continue
        # 纯文本独立标题行：真实 PDF/DOCX/TXT 解析结果没有 Markdown 前缀
        stripped = scan_line.strip()
        if not stripped or len(stripped) > _PLAIN_TITLE_MAX_RAW_CHARS:
            continue
        if _PLAIN_BULLET_RE.match(stripped) or _PLAIN_INDENTED_CODE_RE.match(scan_line):
            continue
        key = normalize_resume_title(stripped, taxonomy)
        if not key or key in ignore_keys:
            continue
        # 只有命中 taxonomy 已知别名的独立行才算章节边界；未命中的纯文本行不切节
        if key not in alias_index:
            continue
        candidates.append((line_start, 2, stripped))
    return candidates


def split_resume_sections(
    parsed_text: str,
    llm_redacted_text: str | None = None,
    *,
    taxonomy: Mapping[str, Any] | None = None,
    root: str | Path | None = None,
) -> list[dict[str, Any]]:
    """把简历原文按确定性规则切分为章节列表（覆盖守恒、区间互斥）。

    参数：
    - ``parsed_text``：解析后的简历正文（原文视图）；
    - ``llm_redacted_text``：等长脱敏视图（缺省等于 parsed_text）；长度不一致 fail-closed；
    - ``taxonomy``：taxonomy mapping（缺省经 ``load_taxonomy(root)`` 从配置真源加载并校验）；
    - ``root``：配置根目录（仅 taxonomy 缺省时使用）。

    返回：按原文顺序排列的 section dict 列表，每项包含
    ``section_id`` / ``label`` / ``category`` / ``char_start`` / ``char_end`` /
    ``source`` / ``text`` / ``text_redacted``。
    """
    if not isinstance(parsed_text, str):
        raise ResumeSectionError(f"parsed_text 必须为字符串（当前 {type(parsed_text).__name__}）")
    if llm_redacted_text is None:
        redacted_text = parsed_text
    else:
        if not isinstance(llm_redacted_text, str):
            raise ResumeSectionError(
                f"llm_redacted_text 必须为字符串（当前 {type(llm_redacted_text).__name__}）"
            )
        if len(llm_redacted_text) != len(parsed_text):
            raise ResumeSectionError(
                "llm_redacted_text 必须与 parsed_text 等长："
                f"parsed={len(parsed_text)} redacted={len(llm_redacted_text)}"
            )
        redacted_text = llm_redacted_text

    taxonomy_doc = _resolve_taxonomy(taxonomy, root)
    total_len = len(parsed_text)
    if total_len == 0:
        return []

    rules = taxonomy_doc["section_rules"]
    fallback_label = str(rules["fallback_label"])
    alias_index = _build_alias_index(taxonomy_doc)
    category_labels = {cat["id"]: str(cat["label"]) for cat in taxonomy_doc["categories"]}
    candidates = _iter_heading_candidates(parsed_text, taxonomy_doc, alias_index)

    if not candidates:
        # 无有效标题/空章节/全 ignored 标题：整体进 fallback「其他」，不丢字
        return [
            {
                "section_id": "sec-001",
                "label": fallback_label,
                "category": None,
                "char_start": 0,
                "char_end": total_len,
                "source": "fallback",
                "text": parsed_text,
                "text_redacted": redacted_text,
            }
        ]

    sections: list[dict[str, Any]] = []
    for idx, (heading_start, _level, title) in enumerate(candidates):
        char_start = 0 if idx == 0 else heading_start
        char_end = candidates[idx + 1][0] if idx + 1 < len(candidates) else total_len
        key = normalize_resume_title(title, taxonomy_doc)
        hit = alias_index.get(key)
        if hit is not None:
            category, source = hit
            label = category_labels[category]
        else:
            category = None
            source = "fallback"
            label = title
        sections.append(
            {
                "section_id": f"sec-{idx + 1:03d}",
                "label": label,
                "category": category,
                "char_start": char_start,
                "char_end": char_end,
                "source": source,
                "text": parsed_text[char_start:char_end],
                "text_redacted": redacted_text[char_start:char_end],
            }
        )

    # 覆盖守恒与互斥不变量（内部防御：任何偏差都 fail-closed，不输出坏切片）
    cursor = 0
    covered = 0
    for section in sections:
        start, end = section["char_start"], section["char_end"]
        if start != cursor or end <= start:
            raise ResumeSectionError(
                f"章节区间不连续/重叠：{section['section_id']} [{start},{end}) 期望起点 {cursor}"
            )
        if end > total_len:
            raise ResumeSectionError(f"章节区间越界：{section['section_id']} end={end} > {total_len}")
        cursor = end
        covered += end - start
    if cursor != total_len or covered != total_len:
        raise ResumeSectionError(
            f"章节覆盖不守恒：cursor={cursor} covered={covered} total={total_len}"
        )
    return sections


__all__ = [
    "ResumeSectionError",
    "load_taxonomy",
    "split_resume_sections",
]
