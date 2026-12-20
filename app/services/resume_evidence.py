"""证据 v2 · 简历章节双视图回验与证据目录构建（确定性纯代码，不调用 LLM）。

职责边界：
- 只接收已由 ``resume_sections.py`` 切分好的章节与 LLM 返回的模板 JSON；
- 在声明章节内做双视图（原文/等长脱敏视图）空白规范化定位，映射回原文偏移；
- 禁止全文 find：quote 若不在声明 section 内，一律丢弃并计入 unverified；
- 生成标准 catalog ID ``ev:{doc_id}:{slot}.{field}:{start}:{end}``，
  不新增 ID 段格式；section/slot/item 只作为元数据，不写进 ID/DB 列；
- 覆盖守恒：所有 section 要么属于已知槽位类别，要么由后端补进 extra_sections（text 取原文切片）。
"""
from __future__ import annotations

import copy
import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.domain.models import EvidenceSpan
from app.domain.resume_evidence import (
    EXTRACTION_META_LIST_FIELDS,
    NON_EMPTY_LIST_FIELDS,
    SCHEMA_VERSION,
    SLOT_EVIDENCE_FIELDS,
    SLOT_LIST_FIELDS,
    SLOT_NAMES,
    TEMPLATE_VERSION,
    ExtraSection,
    ResumeEvidenceBundle,
    ResumeEvidenceValidationError,
    validate_resume_bundle,
)
from app.services.matching import _is_ascii_word, _normalize_with_map, make_evidence_id
from app.services.resume_sections import split_resume_sections

RESUME_TEMPLATE_PATH = Path(__file__).resolve().parents[1] / "skills" / "assets" / "resume-template-v1.json"

# 模板槽位允许的 section category（与 taxonomy template_slots 对齐）
SLOT_SECTION_CATEGORIES: dict[str, tuple[str, ...]] = {
    "basic_info": ("basic_info",),
    "education": ("education",),
    "work_experience": ("work_experience",),
    "project_experience": ("project_experience",),
    "skills": ("skills",),
    "open_source": ("open_source",),
    "publications": ("publications_patents",),
    "patents": ("publications_patents",),
    "awards": ("awards_certifications",),
    "certifications": ("awards_certifications",),
    "self_evaluation": ("self_evaluation",),
}

_KNOWN_SECTION_CATEGORIES = frozenset(
    cat for cats in SLOT_SECTION_CATEGORIES.values() for cat in cats
)


@lru_cache(maxsize=1)
def _asset_bytes_and_sha() -> tuple[bytes, str]:
    raw = RESUME_TEMPLATE_PATH.read_bytes()
    return raw, hashlib.sha256(raw).hexdigest()


def resume_template_sha256() -> str:
    """冻结模板资产 sha256（写入 manifest/step_runs/报告元数据）。"""
    return _asset_bytes_and_sha()[1]


def load_resume_template() -> dict[str, Any]:
    """加载模板资产（每次返回独立副本，避免调用方修改缓存）。"""
    raw, _sha = _asset_bytes_and_sha()
    return json.loads(raw.decode("utf-8"))


def build_resume_extraction_input(
    doc_id: str,
    sections: list[dict[str, Any]],
    template: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造 LLM 输入：仅 doc_id + 脱敏章节切片 + 模板摘要；绝不包含整篇原文/job/offset。

    冻结模板资产原字节不改、不注入额外键；list[str] 字段声明与归一规则由代码侧
    ``SLOT_LIST_FIELDS``/``EXTRACTION_META_LIST_FIELDS`` 与 Prompt 规则 11 共同承载。
    """
    schema = copy.deepcopy(template if template is not None else load_resume_template())
    return {
        "doc_id": doc_id,
        "sections": [
            {
                "section_id": str(s["section_id"]),
                "label": str(s["label"]),
                "category": s.get("category"),
                "text_redacted": str(s["text_redacted"]),
            }
            for s in sections
        ],
        "template_schema": schema,
    }


def _locate_quote_local(text: str, quote: str) -> tuple[int, int] | None:
    """在单个 section 切片内定位 quote（空白规范化，ASCII 词边界保护），返回局部偏移。"""
    if not quote or not quote.strip():
        return None
    norm_text, starts, ends = _normalize_with_map(text)
    norm_quote = " ".join(quote.split())
    if not norm_quote:
        return None
    search_from = 0
    while True:
        idx = norm_text.find(norm_quote, search_from)
        if idx < 0:
            return None
        end_idx = idx + len(norm_quote) - 1
        left_ok = True
        right_ok = True
        first, last = norm_quote[0], norm_quote[-1]
        if _is_ascii_word(first) and idx > 0 and _is_ascii_word(norm_text[idx - 1]):
            left_ok = False
        if _is_ascii_word(last) and end_idx + 1 < len(norm_text) and _is_ascii_word(norm_text[end_idx + 1]):
            right_ok = False
        if left_ok and right_ok:
            return starts[idx], ends[end_idx]
        search_from = idx + 1


def locate_quote_in_section(
    section: dict[str, Any], parsed_text: str, quote: str
) -> tuple[int, int] | None:
    """章节内双视图回验：原文切片优先，未命中再在等长脱敏切片定位（offset 对齐回原文）。"""
    section_start = int(section["char_start"])
    section_end = int(section["char_end"])
    orig_slice = parsed_text[section_start:section_end]
    redacted_slice = str(section.get("text_redacted") or orig_slice)
    if len(redacted_slice) != len(orig_slice):
        # 理论上 resume_sections 已保证等长；异常时 fail-closed，不猜偏移
        return None
    for view in (orig_slice, redacted_slice):
        located = _locate_quote_local(view, quote)
        if located is not None:
            local_start, local_end = located
            abs_start = section_start + local_start
            abs_end = section_start + local_end
            if 0 <= abs_start < abs_end <= len(parsed_text):
                return abs_start, abs_end
            return None
    return None


def _evidence_field_for(slot: str, item: Any, ev: Any) -> tuple[str, str] | None:
    """返回 (模板 evidence.field, catalog field)；不合法返回 None。"""
    if slot == "basic_info":
        return "", f"basic_info.{item.field}"
    field = str(ev.field)
    if field not in SLOT_EVIDENCE_FIELDS[slot]:
        return None
    return field, f"{slot}.{field}"


def _empty_bundle_json() -> dict[str, Any]:
    """仅用于文档/测试说明的空槽位骨架；不参与校验。"""
    return {slot: {"present": False} for slot in SLOT_NAMES}


def validate_section_coverage(
    parsed_text: str, sections: list[dict[str, Any]]
) -> tuple[bool, str, int, int, list[dict[str, Any]], list[dict[str, Any]]]:
    """校验覆盖守恒并生成 sections_meta 与 extra_sections。

    返回：(ok, reason, total_chars, covered_chars, sections_meta, backend_extra_sections)
    """
    total = len(parsed_text)
    sections_meta: list[dict[str, Any]] = []
    extra_sections: list[dict[str, Any]] = []
    covered = 0
    prev_end = 0
    for idx, sec in enumerate(sections):
        start = int(sec["char_start"])
        end = int(sec["char_end"])
        if start != prev_end or end < start or end > total:
            return (
                False,
                f"章节区间不连续/越界：第 {idx + 1} 节 [{start},{end})，期望起点 {prev_end}，总长 {total}",
                total,
                covered,
                [],
                [],
            )
        section_text = str(sec["text"])
        if end - start != len(section_text) or parsed_text[start:end] != section_text:
            # 不只校对长度，还必须与原文区间逐字一致，防止篡改/错位章节文本绕过切分
            return (
                False,
                f"章节 {sec.get('section_id')} 文本与原文区间不一致",
                total,
                covered,
                [],
                [],
            )
        covered += end - start
        prev_end = end
        meta = {
            "section_id": str(sec["section_id"]),
            "label": str(sec["label"]),
            "category": sec.get("category"),
            "char_start": start,
            "char_end": end,
            "source": str(sec.get("source") or "rule"),
            "char_len": end - start,
        }
        sections_meta.append(meta)
        if sec.get("category") not in _KNOWN_SECTION_CATEGORIES:
            extra_sections.append(
                {
                    "label": str(sec["label"]),
                    "text": str(sec["text"]),
                    "section_id": str(sec["section_id"]),
                }
            )
    if prev_end != total or covered != total:
        return (
            False,
            f"章节未覆盖全文：covered={covered} total={total} last_end={prev_end}",
            total,
            covered,
            sections_meta,
            extra_sections,
        )
    return True, "", total, covered, sections_meta, extra_sections


def _coverage_gaps(
    sections_meta: list[dict[str, Any]],
    final_bundle: ResumeEvidenceBundle,
    catalog: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """检测已知类别章节被 LLM 整节省略/未消费的审计缺口（只标记，不改评分语义）。

    ``coverage_ok`` 只表示章节分区守恒（全部 section 被已知槽位或 extra_sections 覆盖）；
    本函数额外回答“已知类别章节是否真的被对应槽位和有效证据消费”：
    - ``known_section_all_slots_absent``：该类别对应的槽位全部 present=false；
    - ``known_section_no_verified_evidence``：有槽位 present=true，但没有一条通过回验的
      evidence 来自该 section（引用被丢弃/指向别处）。
    结果只写入 evidence_meta / section_coverage 审计字段，不改变 present/评分/降级语义。
    """
    verified_section_ids = {
        str(c.get("section_id") or "") for c in catalog if isinstance(c, dict)
    }
    gaps: list[dict[str, Any]] = []
    for sec in sections_meta:
        category = sec.get("category")
        if category not in _KNOWN_SECTION_CATEGORIES:
            continue
        slots = [
            slot
            for slot, cats in SLOT_SECTION_CATEGORIES.items()
            if category in cats
        ]
        any_present = any(bool(getattr(final_bundle, slot).present) for slot in slots)
        section_id = str(sec.get("section_id") or "")
        if not any_present:
            reason = "known_section_all_slots_absent"
        elif section_id not in verified_section_ids:
            reason = "known_section_no_verified_evidence"
        else:
            continue
        gaps.append(
            {
                "section_id": section_id,
                "label": str(sec.get("label") or ""),
                "category": str(category),
                "slots": slots,
                "reason": reason,
            }
        )
    return gaps


def _rebuild_slots(
    bundle: ResumeEvidenceBundle,
    *,
    parsed_text: str,
    sections_by_id: dict[str, dict[str, Any]],
    doc_id: str,
    parsed_sections: list[dict[str, Any]],
) -> tuple[ResumeEvidenceBundle, list[dict[str, Any]], dict[str, int], set[str]]:
    """逐槽位/条目/证据回验，剔除不可回验证据，生成 catalog 与计数。"""
    catalog: list[dict[str, Any]] = []
    catalog_seen: set[str] = set()
    unverified_by_reason: dict[str, int] = {}
    valid_evidence: dict[tuple[str, int, int], Any] = {}
    valid_basic_ev: dict[tuple[str, int, int], Any] = {}
    used_sections: set[str] = set()

    def _record_unverified(reason: str) -> None:
        unverified_by_reason[reason] = unverified_by_reason.get(reason, 0) + 1

    def _verify_entries(
        *, slot: str, item_index: int, item: Any, entries: list[Any], is_basic: bool
    ) -> list[Any]:
        kept: list[Any] = []
        for ev in entries:
            field_pair = _evidence_field_for(slot, item, ev) if not is_basic else ("", f"basic_info.{item.field}")
            if field_pair is None:
                _record_unverified("field_not_allowed")
                continue
            ev_field, catalog_field = field_pair
            sec = sections_by_id.get(ev.section_id)
            if sec is None:
                _record_unverified("section_not_found")
                continue
            if sec.get("category") not in SLOT_SECTION_CATEGORIES.get(slot, ()):
                _record_unverified("section_category_mismatch")
                continue
            located = locate_quote_in_section(sec, parsed_text, ev.quote)
            if located is None:
                _record_unverified("quote_not_found")
                continue
            abs_start, abs_end = located
            original_quote = parsed_text[abs_start:abs_end]
            evidence_id = make_evidence_id(doc_id, catalog_field, abs_start, abs_end)
            try:
                span = EvidenceSpan(
                    evidence_id=evidence_id,
                    doc_id=doc_id,
                    field=catalog_field,
                    quote=original_quote,
                    char_start=abs_start,
                    char_end=abs_end,
                    sha256=hashlib.sha256(original_quote.encode("utf-8")).hexdigest(),
                )
            except Exception:  # noqa: BLE001 - 非法区间/空引文按失败证据丢弃
                _record_unverified("quote_not_found")
                continue
            if evidence_id not in catalog_seen:
                catalog_seen.add(evidence_id)
                catalog.append(
                    {
                        "evidence_id": span.evidence_id,
                        "doc_id": span.doc_id,
                        "field": catalog_field,
                        "slot": slot,
                        "item_index": item_index,
                        "field_in_item": ev_field or None,
                        "section_id": str(sec["section_id"]),
                        "section_label": str(sec["label"]),
                        "quote": span.quote,
                        "char_start": span.char_start,
                        "char_end": span.char_end,
                        "sha256": span.sha256,
                    }
                )
            used_sections.add(str(sec["section_id"]))
            kept.append(ev)
        return kept

    updates: dict[str, Any] = {}
    for slot in SLOT_NAMES:
        slot_obj = getattr(bundle, slot)
        if slot == "self_evaluation":
            kept = _verify_entries(
                slot=slot,
                item_index=0,
                item=None,
                entries=list(slot_obj.evidence),
                is_basic=False,
            )
            updates[slot] = slot_obj.model_copy(update={"evidence": kept})
            continue
        if slot == "skills":
            new_groups = []
            for idx, group in enumerate(slot_obj.groups):
                kept = _verify_entries(
                    slot=slot, item_index=idx, item=group, entries=list(group.evidence), is_basic=False
                )
                new_groups.append(group.model_copy(update={"evidence": kept}))
            updates[slot] = slot_obj.model_copy(update={"groups": new_groups})
            continue
        # 其余均为 items 槽位
        new_items = []
        is_basic = slot == "basic_info"
        for idx, item in enumerate(slot_obj.items):
            kept = _verify_entries(
                slot=slot,
                item_index=idx,
                item=item,
                entries=list(item.evidence),
                is_basic=is_basic,
            )
            new_items.append(item.model_copy(update={"evidence": kept}))
        updates[slot] = slot_obj.model_copy(update={"items": new_items})

    assert set(updates) == set(SLOT_NAMES), "槽位更新集合必须覆盖全部模板槽位"
    # 未使用的 parsed_sections 参数保留给调用方审计扩展（当前类别映射已在覆盖校验完成）
    _ = parsed_sections
    return bundle.model_copy(update=updates), catalog, unverified_by_reason, used_sections


def _normalize_list_field(
    slot: str,
    field: str,
    value: Any,
) -> Any:
    """对单个 list[str] 字段做确定性无损归一。

    - 单字符串 → 单元素字符串数组（不切分、不编造；例如 "Python, FastAPI" 仍是一个元素）；
    - None → []（仅允许空数组的可选字段；skills.items 为必填非空字段，保留 None 让 strict 校验显式失败）；
    - 数组/对象/数字等一律原样返回，由 Pydantic strict 校验决定是否显式失败（对象/数字/混合数组 fail-closed）。
    """
    # 必填非空字段（skills.groups[].items）不做任何归一：None/空串/单字符串均交给 strict 显式失败。
    if (slot, field) in NON_EMPTY_LIST_FIELDS:
        return value
    if isinstance(value, str):
        # 空串/纯空白→[]；非空字符串→单元素数组（不切分、不编造）
        return [value] if value.strip() else []
    if value is None:
        return []
    return value


def normalize_resume_bundle_lists(raw: dict[str, Any]) -> dict[str, Any]:
    """对 LLM 输出的 list[str] 字段做确定性无损归一（输入不修改，返回独立副本）。

    只处理已声明为 list[str] 的字段：
    - education.items[].highlights
    - work_experience.items[].responsibilities/achievements/tech_stack
    - project_experience.items[].responsibilities/achievements/tech_stack/links
    - skills.groups[].items（必填非空，null 不归一为 []）
    - publications.items[].authors、patents.items[].authors
    - extraction_meta.missing_sections/warnings

    任何非 list[str] 字段、对象/数字/混合数组元素均不做转换或丢弃；后续严格校验仍会显式失败。
    """
    if not isinstance(raw, dict):
        return raw  # 顶层非对象交给 extract_and_validate 显式报错
    out: dict[str, Any] = copy.deepcopy(raw)
    for slot, fields in SLOT_LIST_FIELDS.items():
        slot_value = out.get(slot)
        if not isinstance(slot_value, dict):
            continue
        collection_key = "groups" if slot == "skills" else "items"
        entries = slot_value.get(collection_key)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            for field in fields:
                if field in entry:
                    entry[field] = _normalize_list_field(slot, field, entry[field])
    meta = out.get("extraction_meta")
    if isinstance(meta, dict):
        for field in EXTRACTION_META_LIST_FIELDS:
            if field in meta:
                meta[field] = _normalize_list_field("extraction_meta", field, meta[field])
    return out


def extract_and_validate(
    raw: dict[str, Any],
    *,
    doc_id: str,
    parsed_text: str,
    llm_redacted_text: str,
    sections: list[dict[str, Any]],
    extractor_version: str = "",
    taxonomy_version: str = "",
    taxonomy_hash: str = "",
    retry_count: int = 0,
    retry_error_code: str = "",
    retry_error_summary: str = "",
) -> dict[str, Any]:
    """校验 LLM 输出、章节内回验、覆盖守恒与 extra_sections 兜底。

    任何结构/覆盖错误抛 ``ResumeEvidenceValidationError``（不会静默吞掉）；
    单条 quote 不可回验只丢弃该证据并计入 unverified。
    list[str] 字段先做确定性无损归一（单字符串→单元素数组、可选 null→[]），再做严格校验。
    ``retry_count``/``retry_error_code``/``retry_error_summary`` 为服务端运行态重试审计，
    只落 evidence_meta（不改 strict/frozen 的 bundle.extraction_meta），摘要仅 loc+reason 且已脱敏。
    """
    if not isinstance(raw, dict):
        raise ResumeEvidenceValidationError(
            "RESUME_EVIDENCE_SCHEMA_INVALID",
            "简历证据输出顶层必须是对象",
            issues=[{"loc": "<root>", "reason": "顶层必须是对象"}],
        )
    if raw.get("extra_sections") not in (None, []):
        raise ResumeEvidenceValidationError(
            "RESUME_EVIDENCE_EXTRA_SECTIONS_FORBIDDEN",
            "extra_sections 只允许后端按章节原文补齐，LLM 不得自造",
            issues=[{"loc": "extra_sections", "reason": "必须为空数组，由后端按章节原文补齐"}],
        )
    bundle = validate_resume_bundle(normalize_resume_bundle_lists(raw))

    ok, reason, total_chars, covered_chars, sections_meta, backend_extra = validate_section_coverage(
        parsed_text, sections
    )
    if not ok:
        raise ResumeEvidenceValidationError("RESUME_EVIDENCE_COVERAGE_INVALID", reason)

    sections_by_id = {str(s["section_id"]): s for s in sections}
    rebuilt, catalog, unverified_by_reason, _used_sections = _rebuild_slots(
        bundle,
        parsed_text=parsed_text,
        sections_by_id=sections_by_id,
        doc_id=doc_id,
        parsed_sections=sections,
    )

    # 后端权威填写版本与 extra_sections（LLM 回显已在模型层校验一致）
    final_bundle = rebuilt.model_copy(
        update={
            "schema_version": SCHEMA_VERSION,
            "template_version": TEMPLATE_VERSION,
            "extractor_version": extractor_version,
            "extra_sections": [ExtraSection(**item) for item in backend_extra],
        }
    )
    # 二次严格校验最终结果（防止后端补齐产生非法结构）
    final_bundle = validate_resume_bundle(final_bundle.model_dump(mode="json"))

    # 已知类别章节被整节省略/未消费的审计缺口（不改评分/降级语义，不放宽覆盖守恒）
    coverage_gaps = _coverage_gaps(sections_meta, final_bundle, catalog)
    unverified_count = sum(unverified_by_reason.values())
    meta = {
        "schema_version": SCHEMA_VERSION,
        "template_version": TEMPLATE_VERSION,
        "extractor_version": extractor_version,
        "taxonomy_version": taxonomy_version,
        "taxonomy_hash": taxonomy_hash,
        "template_sha256": resume_template_sha256(),
        "section_count": len(sections),
        "extra_section_count": len(backend_extra),
        "evidence_verified_count": len(catalog),
        "evidence_unverified_count": unverified_count,
        "unverified_by_reason": unverified_by_reason,
        "coverage_ok": True,
        "coverage_gap_count": len(coverage_gaps),
        "coverage_gap_sections": coverage_gaps,
        "total_chars": total_chars,
        "covered_chars": covered_chars,
        # 重试审计：只落 evidence_meta（不改 strict/frozen 的 bundle.extraction_meta），
        # 仅计数/错误码/脱敏 loc+reason 摘要（无原文/PII）
        "retry_count": int(retry_count),
        "retry_error_code": str(retry_error_code),
        "retry_error_summary": str(retry_error_summary),
    }
    coverage = {
        "ok": True,
        "total_chars": total_chars,
        "covered_chars": covered_chars,
        "section_count": len(sections),
        "extra_section_count": len(backend_extra),
        "sections": sections_meta,
        "coverage_gap_count": len(coverage_gaps),
        "coverage_gap_sections": coverage_gaps,
    }
    return {
        "bundle": final_bundle.model_dump(mode="json"),
        "evidence_catalog": catalog,
        "sections_meta": sections_meta,
        "evidence_meta": meta,
        "section_coverage": coverage,
    }


def split_resume_for_extraction(
    parsed_text: str,
    llm_redacted_text: str,
    *,
    taxonomy: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """供 handler/图节点复用：确定性章节切分（taxonomy 缺省时从配置加载）。"""
    return split_resume_sections(parsed_text, llm_redacted_text, taxonomy=taxonomy)
