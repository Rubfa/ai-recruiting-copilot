"""证据 v2（S3）评分证据共享校验：match-score@v0.2 / repair-evidence@v0.2 / evidence_verify / 蓝军复评共用。

确定性边界（绝不采信 LLM 自报引用）：
- LLM 只输出 ``evidence_ids``（resume-extract 已验证目录中的 ID），不输出 quote/总分；
- 本模块逐维检查：ID 存在、跨维去重（同句不重复）、槽位/字段白名单、已核验目录、
  d04 量化约束、d10 仅 education.major 且不含院校/学历层级词；
- 主引用（第一条有效 ID）通过标准 ``verify_evidence`` 回填 ``DimensionScore.quote/span``，
  span 的 ``field`` 固定为 ``dim:<id>``，证据 ID 仍为 ``ev:{doc_id}:dim:{id}:{start}:{end}``；
- 失败维度生成结构化 misses（含候选取证列表），交 graph 的 repair ≤1 次；全部不可回验
  时返回 ``all_unverified`` 供 graph 挂 flag。
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from app.services.matching import _normalize_with_map, verify_evidence

DIMENSION_RULE_VERSION = "evidence-dimensions-v1"

# 量化影响识别（d04 约束）：百分比/倍数/人数/性能单位，或“下降/提升/降低/优化 + 数字”
QUANT_RE = re.compile(
    r"(?:\d+(?:\.\d+)?\s*(?:%|％|倍|万|亿|ms|qps|tps|人|次|小时|天|个百分点|项|版|套|条|个))"
    r"|(?:(?:提升|降低|下降|减少|增加|缩短|节省|优化)\s*了?\s*\d+(?:\.\d+)?)",
    re.IGNORECASE,
)

DEGREE_OR_SCHOOL_WORDS = (
    "博士",
    "硕士",
    "研究生",
    "本科",
    "学士",
    "大专",
    "专科",
    "高中",
    "Bachelor",
    "Master",
    "PhD",
    "Doctor",
    "Associate",
    "大学",
    "学院",
    "学校",
    "University",
    "College",
)

# 证据审计阈值（低/中/高三档启发式；尚未经真实数据验收，见 tests/test_match_score_v2.py）
EVIDENCE_AUDIT_THRESHOLDS: dict[str, float] = {"low": 0.6, "medium": 0.75, "high": 0.9}
EVIDENCE_AUDIT_DEFAULT_BAND = "medium"
AUDIT_THRESHOLD_NOTE = "启发式阈值，尚未经真实简历验收"


def load_dimension_rules(taxonomy: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """从 taxonomy 读取 11 维证据规则；缺失/非法 fail-closed。"""
    if not isinstance(taxonomy, dict):
        raise ValueError("evidence_validation 需要 taxonomy mapping（evidence_dimensions）")
    rules = taxonomy.get("evidence_dimensions")
    if not isinstance(rules, dict) or not rules:
        raise ValueError("taxonomy 缺少 evidence_dimensions（fail-closed）")
    return rules


def public_dimension_rules(
    rules: dict[str, dict[str, Any]], rubric_dims: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """给 LLM / 审计的规则视图：只含维度 id、允许槽位/字段与约束，不含权重阈值。"""
    out: list[dict[str, Any]] = []
    for d in rubric_dims:
        dim_id = str(d.get("id") or "")
        rule = rules.get(dim_id) or {}
        slots = {
            str(slot): [str(f) for f in fields]
            for slot, fields in (rule.get("slots") or {}).items()
        }
        out.append(
            {
                "id": dim_id,
                "allowed_slots": slots,
                "constraints": [str(c) for c in (rule.get("constraints") or [])],
            }
        )
    return out


def catalog_view_for_llm(
    catalog: list[dict[str, Any]],
    redacted_text: str,
    *,
    doc_id: str = "",
) -> list[dict[str, Any]]:
    """把已核验 catalog 转为 LLM 可见视图：只含脱敏 quote 与来源标签（无原文/PII/偏移）。

    ``evidence_id`` 属于模型可见的选择凭据；原文偏移与未脱敏 quote 不进入 LLM 输入。
    """
    out: list[dict[str, Any]] = []
    text = redacted_text or ""
    text_len = len(text)
    for entry in catalog or []:
        if not isinstance(entry, dict):
            continue
        if doc_id and str(entry.get("doc_id") or "") != doc_id:
            continue
        try:
            start = int(entry.get("char_start"))
            end = int(entry.get("char_end"))
        except (TypeError, ValueError):
            continue
        if not (0 <= start < end <= text_len):
            continue
        quote_redacted = text[start:end]
        if not quote_redacted.strip():
            continue
        out.append(
            {
                "evidence_id": str(entry.get("evidence_id") or ""),
                "slot": str(entry.get("slot") or ""),
                "field": str(entry.get("field_in_item") or ""),
                "section_label": str(entry.get("section_label") or ""),
                "quote": quote_redacted,
            }
        )
    return out


def normalize_quote_key(quote: str) -> str:
    """公共同句归一化口径：空白折叠（共享校验与 repair 装配共用，避免三套口径漂移）。"""
    return " ".join(str(quote or "").split())


def _norm_quote(quote: str) -> str:
    return normalize_quote_key(quote)


def _rule_allows(rule: dict[str, Any], entry: dict[str, Any]) -> bool:
    slot = str(entry.get("slot") or "")
    field = str(entry.get("field_in_item") or "")
    fields = (rule.get("slots") or {}).get(slot)
    # 运行时配置为不可变快照，列表会冻结成 tuple；两者都视为字段白名单。
    return isinstance(fields, (list, tuple)) and field in fields


def _content_violation(
    rule: dict[str, Any],
    entry: dict[str, Any],
    profile: dict[str, Any],
) -> str | None:
    """检查内容约束；合法返回 None，否则返回结构化原因码。"""
    constraints = [str(c) for c in (rule.get("constraints") or [])]
    quote = str(entry.get("quote") or "")
    if "quantified" in constraints:
        norm, _, _ = _normalize_with_map(quote)
        if not QUANT_RE.search(norm or quote):
            return "not_quantified"
    if "major_only" in constraints:
        if entry.get("slot") != "education" or str(entry.get("field_in_item") or "") != "major":
            return "major_only_violation"
    if "no_degree_or_school" in constraints:
        lowered = quote.casefold()
        if any(w.casefold() in lowered for w in DEGREE_OR_SCHOOL_WORDS):
            return "degree_or_school_in_quote"
        major = str((profile or {}).get("major") or "").strip()
        if major:
            major_norm, _, _ = _normalize_with_map(major)
            quote_norm, _, _ = _normalize_with_map(quote)
            if major_norm and major_norm.casefold() not in quote_norm.casefold():
                return "major_not_in_quote"
    return None


def _downgrade_one(dim: dict[str, Any]) -> None:
    if bool(dim.get("core", True)):
        dim["status"] = "insufficient_evidence"
        dim["score"] = None
        dim["quote"] = ""
        dim["gap"] = dim.get("gap") or "证据回验未通过：可回验证据不足，核心维不按 0 分计"
    else:
        dim["status"] = "optional_missing"
        dim["score"] = 0.0
        dim["quote"] = ""
        dim["gap"] = ""
    dim["span"] = None
    dim["evidence_ids"] = []
    dim["primary_catalog_evidence_id"] = ""
    dim["evidence_meta"] = {}


def apply_evidence_downgrades(
    dims: list[dict[str, Any]], misses: list[dict[str, Any]]
) -> list[str]:
    """对 misses 中维度执行降级（核心维不给分、可选维 0 分空引用），返回降级 flag 名。"""
    miss_ids = {str(m.get("id")) for m in misses if isinstance(m, dict)}
    downgraded: list[str] = []
    for d in dims:
        dim_id = str(d.get("id") or "")
        if dim_id in miss_ids:
            _downgrade_one(d)
            downgraded.append(f"evidence_downgraded:{dim_id}")
    return downgraded


def _rule_fields(rule: dict[str, Any]) -> tuple[list[str], list[str]]:
    slots = sorted((rule.get("slots") or {}).keys())
    fields = sorted({str(f) for values in (rule.get("slots") or {}).values() for f in values})
    return slots, fields


def validate_dimension_evidence(
    dims: list[dict[str, Any]],
    *,
    catalog: list[dict[str, Any]],
    rules: dict[str, dict[str, Any]],
    profile: dict[str, Any],
    doc_id: str,
    parsed_text: str,
    llm_redacted_text: str | None = None,
    allowed_evidence_ids_by_dim: Mapping[str, set[str]] | None = None,
) -> dict[str, Any]:
    """校验全部维度 evidence_ids 并回填主引用 quote/span。

    ``allowed_evidence_ids_by_dim``（可选）：repair 后按 miss 候选集合给出的逐维白名单；
    指定维的 evidence_ids 只能来自该集合，候选外 id 一律拒绝（记 not_in_candidate_set），
    不传时保持旧行为。该约束与槽位/内容/跨维去重独立生效，形成装配后第二层拦截。

    返回：
      dimensions: 清理后的维度列表（scored 且有效 → quote/span/evidence_ids 回填；
                  scored 但无有效证据 → quote=""、span=None、evidence_ids=[]，等 repair/降级）；
      misses: 结构化问题清单（含候选取证列表，供 repair-evidence@v0.2 重选）；
      used_evidence_ids: 被最终维度占用的全部 catalog evidence_id（跨维去重）；
      invalid_evidence_ids: 被拒绝的 evidence_id → 原因；
      all_unverified: 原本存在 scored 维度但没有任何一条有效证据。
    """
    by_id: dict[str, dict[str, Any]] = {}
    for entry in catalog or []:
        if isinstance(entry, dict) and entry.get("evidence_id"):
            by_id[str(entry["evidence_id"])] = entry

    claimed_ids: dict[str, str] = {}
    claimed_quotes: dict[str, str] = {}
    invalid_evidence_ids: dict[str, str] = {}
    misses: list[dict[str, Any]] = []
    had_scored = False
    any_valid = False

    cleaned_by_index: dict[int, dict[str, Any]] = {}
    # 传入 repair 候补白名单时，先校验未受白名单约束的维度（通常是已通过校验的维度），
    # 再校验被 repair 重选的维度：这样 repair 维度不能抢先占用其他维度已经合法的
    # evidence_id / 同句引文，避免后处理维度被 same_sentence_duplicate 误降级。
    ordered_indices = list(range(len(dims)))
    if allowed_evidence_ids_by_dim:
        restricted_dims = {str(k) for k in allowed_evidence_ids_by_dim}
        ordered_indices.sort(
            key=lambda i: 1 if str(dims[i].get("id") or "") in restricted_dims else 0
        )
    for dim_idx in ordered_indices:
        raw = dims[dim_idx]
        d = dict(raw)
        dim_id = str(d.get("id") or "")
        rule = rules.get(dim_id) or {}
        d["evidence_ids"] = [str(x) for x in (d.get("evidence_ids") or []) if isinstance(x, str)]
        d["primary_catalog_evidence_id"] = ""
        d["evidence_meta"] = {}
        if d.get("status") != "scored":
            d["span"] = None
            d["quote"] = ""
            d["evidence_ids"] = []
            cleaned_by_index[dim_idx] = d
            continue
        had_scored = True
        seen: set[str] = set()
        valid_entries: list[dict[str, Any]] = []
        invalid_reasons: list[str] = []
        invalid_ids: list[str] = []
        # repair 候选白名单：仅对白名单中显式列出的维度生效；未列出/不传时保持旧行为
        allowed_ids = (
            set(allowed_evidence_ids_by_dim.get(dim_id, set()))
            if allowed_evidence_ids_by_dim is not None and dim_id in allowed_evidence_ids_by_dim
            else None
        )
        for eid in d["evidence_ids"]:
            if not eid or eid in seen:
                continue
            seen.add(eid)
            if allowed_ids is not None and eid not in allowed_ids:
                invalid_evidence_ids[eid] = "not_in_candidate_set"
                invalid_ids.append(eid)
                invalid_reasons.append("not_in_candidate_set")
                continue
            entry = by_id.get(eid)
            if entry is None:
                invalid_evidence_ids[eid] = "not_in_catalog"
                invalid_ids.append(eid)
                invalid_reasons.append("not_in_catalog")
                continue
            if eid in claimed_ids and claimed_ids[eid] != dim_id:
                invalid_evidence_ids[eid] = "cross_dimension_duplicate"
                invalid_ids.append(eid)
                invalid_reasons.append("cross_dimension_duplicate")
                continue
            quote_key = _norm_quote(str(entry.get("quote") or ""))
            if quote_key and quote_key in claimed_quotes and claimed_quotes[quote_key] != dim_id:
                invalid_evidence_ids[eid] = "same_sentence_duplicate"
                invalid_ids.append(eid)
                invalid_reasons.append("same_sentence_duplicate")
                continue
            if not rule or not _rule_allows(rule, entry):
                invalid_evidence_ids[eid] = "slot_field_not_allowed"
                invalid_ids.append(eid)
                invalid_reasons.append("slot_field_not_allowed")
                continue
            violation = _content_violation(rule, entry, profile or {})
            if violation:
                invalid_evidence_ids[eid] = violation
                invalid_ids.append(eid)
                invalid_reasons.append(violation)
                continue
            valid_entries.append(entry)

        if not valid_entries:
            d["quote"] = ""
            d["span"] = None
            d["evidence_ids"] = []
            d["evidence_meta"] = {}
            allowed_slots, allowed_fields = _rule_fields(rule)
            # 候选 = 当前未被任何维度占用且通过规则/内容/同句检查的 catalog 条目
            candidates: list[str] = []
            for eid2, entry2 in by_id.items():
                if allowed_ids is not None and eid2 not in allowed_ids:
                    continue
                if eid2 in claimed_ids:
                    continue
                if not rule or not _rule_allows(rule, entry2):
                    continue
                if _content_violation(rule, entry2, profile or {}) is not None:
                    continue
                qk = _norm_quote(str(entry2.get("quote") or ""))
                if qk and qk in claimed_quotes:
                    continue
                candidates.append(eid2)
            reason = (
                "scored_without_evidence"
                if not d.get("evidence_ids") and not invalid_ids
                else "evidence_validation_failed"
            )
            detail = ",".join(dict.fromkeys(invalid_reasons)) if invalid_reasons else reason
            misses.append(
                {
                    "_dim_index": dim_idx,
                    "id": dim_id,
                    "name": d.get("name", ""),
                    "core": bool(d.get("core", True)),
                    "status": "scored",
                    "score": d.get("score"),
                    "confidence": d.get("confidence"),
                    "gap": str(d.get("gap") or ""),
                    "reason": reason,
                    "detail": detail,
                    "invalid_ids": list(dict.fromkeys(invalid_ids)),
                    "allowed_slots": allowed_slots,
                    "allowed_fields": allowed_fields,
                    "candidate_evidence_ids": candidates,
                }
            )
            cleaned_by_index[dim_idx] = d
            continue

        primary_entry = valid_entries[0]
        primary_eid = str(primary_entry["evidence_id"])
        span = verify_evidence(
            parsed_text,
            str(primary_entry.get("quote") or ""),
            doc_id,
            field=f"dim:{dim_id}",
            redacted_text=llm_redacted_text,
        )
        if span is None:
            # 目录条目必然经过章节内双视图回验；此处失败属内部不一致，按未回验处理
            d["quote"] = ""
            d["span"] = None
            d["evidence_ids"] = []
            d["evidence_meta"] = {}
            invalid_evidence_ids[primary_eid] = "primary_reverify_failed"
            allowed_slots, allowed_fields = _rule_fields(rule)
            misses.append(
                {
                    "_dim_index": dim_idx,
                    "id": dim_id,
                    "name": d.get("name", ""),
                    "core": bool(d.get("core", True)),
                    "status": "scored",
                    "score": d.get("score"),
                    "confidence": d.get("confidence"),
                    "gap": str(d.get("gap") or ""),
                    "reason": "evidence_validation_failed",
                    "detail": "primary_reverify_failed",
                    "invalid_ids": [primary_eid],
                    "allowed_slots": allowed_slots,
                    "allowed_fields": allowed_fields,
                    "candidate_evidence_ids": [
                        str(e["evidence_id"]) for e in valid_entries[1:]
                    ],
                }
            )
            cleaned_by_index[dim_idx] = d
            continue

        valid_ids = [str(e["evidence_id"]) for e in valid_entries]
        for eid in valid_ids:
            claimed_ids[eid] = dim_id
        for e in valid_entries:
            qk = _norm_quote(str(e.get("quote") or ""))
            if qk:
                claimed_quotes[qk] = dim_id
        any_valid = True
        d["quote"] = span.quote
        d["span"] = span.model_dump(mode="json")
        d["evidence_ids"] = valid_ids
        d["primary_catalog_evidence_id"] = primary_eid
        d["evidence_meta"] = {
            "section_id": str(primary_entry.get("section_id") or ""),
            "section_label": str(primary_entry.get("section_label") or ""),
            "slot": str(primary_entry.get("slot") or ""),
            "field": str(primary_entry.get("field_in_item") or primary_entry.get("field") or ""),
            "primary_evidence_id": primary_eid,
        }
        cleaned_by_index[dim_idx] = d

    # 按原维度顺序还原输出（后置校验不改变报告维度/问题清单顺序）
    cleaned = [cleaned_by_index[i] for i in range(len(dims))]
    misses.sort(key=lambda m: int(m.get("_dim_index", 0)))
    # 候选取证在最终 claimed 集合确定后再过滤一次：同 ID 与同句异 ID 都不得进入候选；
    # 空 quote 不参与同句比较（与跨维去重口径一致）。
    for miss in misses:
        miss.pop("_dim_index", None)
        kept: list[str] = []
        for eid in miss.get("candidate_evidence_ids", []):
            if not isinstance(eid, str) or eid in claimed_ids:
                continue
            entry2 = by_id.get(eid)
            if entry2 is None:
                continue
            qk = normalize_quote_key(str(entry2.get("quote") or ""))
            if qk and qk in claimed_quotes:
                continue
            kept.append(eid)
        miss["candidate_evidence_ids"] = kept

    return {
        "dimensions": cleaned,
        "misses": misses,
        "used_evidence_ids": sorted(claimed_ids),
        "invalid_evidence_ids": invalid_evidence_ids,
        "all_unverified": bool(had_scored and not any_valid),
    }


def audit_thresholds() -> dict[str, float]:
    return dict(EVIDENCE_AUDIT_THRESHOLDS)


def audit_verdict(
    supported: bool,
    confidence: float,
    *,
    band: str = EVIDENCE_AUDIT_DEFAULT_BAND,
) -> str:
    """按启发式阈值给出 pass/reject/manual（不改变任何分值与总分）。"""
    threshold = EVIDENCE_AUDIT_THRESHOLDS.get(
        band, EVIDENCE_AUDIT_THRESHOLDS[EVIDENCE_AUDIT_DEFAULT_BAND]
    )
    if not supported:
        return "reject"
    if confidence < EVIDENCE_AUDIT_THRESHOLDS["low"]:
        return "manual"
    if confidence >= threshold:
        return "pass"
    return "manual"
