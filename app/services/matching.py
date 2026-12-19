"""Mod-04 匹配评分 · 确定性纯函数（LLM 只出维度判断与 quote，分数/门槛/聚合/加分由代码算）。

口径：R-01（JD.min_degree 硬门槛）、D-M0-03（聚合）、MODULE_DESIGN Mod-04。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Iterable

from app.domain.enums import (
    DecisionSuggestion,
    DegreeLevel,
    DimensionStatus,
    HardGateStatus,
    ScoreStatus,
    degree_rank,
)
from app.domain.models import (
    CandidateProfile,
    DimensionScore,
    EducationBonus,
    EvidenceSpan,
    HardGateResult,
    JobSpec,
    MatchReport,
    ReflectionResult,
)


# --------------------------------------------------------------------------- #
# R-01：硬门槛（代码硬判，唯一自动淘汰例外）
# --------------------------------------------------------------------------- #
def _pick_span(profile: CandidateProfile, fields: Iterable[str]) -> EvidenceSpan | None:
    wanted = set(fields)
    for span in profile.source_spans:
        if span.field in wanted:
            return span
    return None


def hard_filter(profile: CandidateProfile, job: JobSpec) -> HardGateResult:
    """按 JD.min_degree 做三路硬门槛：通过 / 低于门槛直接淘汰 / 学历未知转人工。

    - degree_rank(actual) >= degree_rank(min_degree) → passed=True（继续匹配评分）
    - degree_rank(actual) <  degree_rank(min_degree) → rejected_hard_gate（终态，不评分）
    - unknown（缺失/无法判定）→ needs_manual_education（终态，不自动淘汰，不评分）
    """
    required = job.min_degree
    actual = profile.degree_level
    r_req = degree_rank(required)
    r_act = degree_rank(actual)
    if r_req is None:
        raise ValueError(f"JobSpec.min_degree 非法：{required!r}")
    span = _pick_span(profile, ("degree_level", "education"))
    if r_act is None:
        return HardGateResult(
            status=HardGateStatus.NEEDS_MANUAL,
            passed=None,
            required=required,
            actual=actual,
            reason="学历缺失或无法判定，转人工核实，不自动淘汰",
            span=span,
        )
    if r_act < r_req:
        return HardGateResult(
            status=HardGateStatus.REJECTED,
            passed=False,
            required=required,
            actual=actual,
            reason=f"学历等级 {actual.value}({r_act}) 低于岗位最低要求 {required.value}({r_req})",
            span=span,
        )
    return HardGateResult(
        status=HardGateStatus.PASSED,
        passed=True,
        required=required,
        actual=actual,
        reason=f"学历等级 {actual.value}({r_act}) ≥ 岗位最低要求 {required.value}({r_req})",
        span=span,
    )


# --------------------------------------------------------------------------- #
# 学历加分（硕士 +2 / 博士 +5，不进 11 维）
# --------------------------------------------------------------------------- #
def education_bonus(profile: CandidateProfile, rubric: dict[str, Any]) -> EducationBonus:
    cfg = rubric.get("education_bonus") or {}
    level = profile.degree_level
    if level == DegreeLevel.MASTER:
        points = float(cfg.get("master", 2))
    elif level == DegreeLevel.DOCTORATE:
        points = float(cfg.get("doctorate", 5))
    else:
        points = 0.0
    span = _pick_span(profile, ("degree_level", "education"))
    return EducationBonus(level=level, points=points, evidence=span.quote if span else "")


# --------------------------------------------------------------------------- #
# 证据回验：quote 规范化空白后在原文 parsed_text 中匹配，offset/hash 指向原文
# --------------------------------------------------------------------------- #
def _is_ascii_word(ch: str) -> bool:
    return ch.isascii() and (ch.isalnum() or ch == "_")


def _normalize_with_map(text: str) -> tuple[str, list[int], list[int]]:
    """空白折叠为单空格，并记录每个规范化字符对应的原文 [start, end) 区间。"""
    out: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            j = i
            while j < n and text[j].isspace():
                j += 1
            out.append(" ")
            starts.append(i)
            ends.append(j)
            i = j
        else:
            out.append(ch)
            starts.append(i)
            ends.append(i + 1)
            i += 1
    return "".join(out), starts, ends


def make_evidence_id(doc_id: str, field: str, start: int, end: int) -> str:
    return f"ev:{doc_id}:{field}:{start}:{end}"


def _locate_quote(text: str, quote: str) -> tuple[int, int] | None:
    """在 text 中定位 quote（空白规范化匹配），返回原文 [start, end) 区间或 None。"""
    norm_text, starts, ends = _normalize_with_map(text)
    norm_quote = " ".join(quote.split())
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


def verify_evidence(
    parsed_text: str,
    quote: str,
    doc_id: str,
    field: str = "",
    evidence_id: str | None = None,
    *,
    redacted_text: str | None = None,
) -> EvidenceSpan | None:
    """回验 quote。命中返回 EvidenceSpan（char_start/char_end/sha256 指向原文），否则 None。

    - quote 为空 / 规范化后为空 → None
    - 先在原文 parsed_text 中做子串匹配；未命中且提供等长 redacted_text（LLM 视图）时，
      在 redacted_text 中定位同一 quote，再用**相同 offset** 切原文 parsed_text。
      因为脱敏视图等长（app.services.pii），偏移不会漂移；EvidenceSpan.quote 始终是原文切片。
    - 规范化空白后做子串匹配；ASCII 词边界做左右保护，CJK 不做词边界限制
    - EvidenceSpan.quote 为原文切片（verbatim），不是规范化后的文本
    """
    if not quote or not quote.strip():
        return None
    located = _locate_quote(parsed_text, quote)
    if located is None:
        if redacted_text and len(redacted_text) == len(parsed_text):
            located = _locate_quote(redacted_text, quote)
        if located is None:
            return None
    orig_start, orig_end = located
    raw = parsed_text[orig_start:orig_end]
    return EvidenceSpan(
        evidence_id=evidence_id or make_evidence_id(doc_id, field, orig_start, orig_end),
        doc_id=doc_id,
        field=field,
        quote=raw,
        char_start=orig_start,
        char_end=orig_end,
        sha256=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
    )


# --------------------------------------------------------------------------- #
# 蓝军复评触发
# --------------------------------------------------------------------------- #
def reflection_trigger(
    initial: dict[str, float | None],
    review: dict[str, float | None],
    rubric: dict[str, Any],
) -> tuple[bool, float | None, float | None]:
    """均分差 > mean_gap_trigger(1.5) 或任一维差 >= dim_gap_trigger(2) → 需复评。"""
    cfg = rubric.get("reflection") or {}
    mean_trigger = float(cfg.get("mean_gap_trigger", 1.5))
    dim_trigger = float(cfg.get("dim_gap_trigger", 2.0))
    gaps = [
        abs(float(initial[k]) - float(review[k]))
        for k in initial
        if k in review and initial[k] is not None and review[k] is not None
    ]
    if not gaps:
        return False, None, None
    mean_gap = round(sum(gaps) / len(gaps), 3)
    max_gap = round(max(gaps), 3)
    triggered = mean_gap > mean_trigger or max_gap >= dim_trigger
    return triggered, mean_gap, max_gap


# --------------------------------------------------------------------------- #
# 总分聚合与建议
# --------------------------------------------------------------------------- #
def decide_suggestion(total: float, rubric: dict[str, Any]) -> DecisionSuggestion:
    th = rubric["thresholds"]
    if total >= float(th["strong_recommend"]):
        return DecisionSuggestion.STRONG_RECOMMEND
    if total >= float(th["recommend"]):
        return DecisionSuggestion.RECOMMEND
    if total >= float(th["hold"]):
        return DecisionSuggestion.HOLD
    return DecisionSuggestion.NOT_RECOMMEND


@dataclass(frozen=True)
class AggregationResult:
    base_100: float | None
    total: float | None
    score_status: ScoreStatus
    decision_suggestion: DecisionSuggestion
    flags: list[str] = field(default_factory=list)


def aggregate_scores(
    dimensions: list[DimensionScore],
    rubric: dict[str, Any],
    bonus: EducationBonus,
    hard_gate: HardGateResult,
) -> AggregationResult:
    """确定性聚合：base_100 = Σ(score_i × weight_i) / 10；total = min(100, round(base_100 + bonus, 1))。

    - 硬门槛未通过 → 拒绝聚合（不产生分数）
    - 维度集合/权重/core 标记与配置不一致 → 抛 ValueError（防 LLM 降级核心维/改权重）
    - 核心维 insufficient_evidence 或 score 为 None → total=None、score_status=insufficient_evidence、
      decision_suggestion=待人工核实
    - 可选维无证据 → 强制按 0 分计入、记 flag（禁止空引用给分）
    """
    if hard_gate.status != HardGateStatus.PASSED:
        raise ValueError("hard_gate 未通过：不得聚合评分（终态不评分）")
    cfg = {str(d["id"]): d for d in rubric["dimensions"]}
    by_id: dict[str, DimensionScore] = {}
    for d in dimensions:
        if d.id in by_id:
            raise ValueError(f"维度重复：{d.id}")
        by_id[d.id] = d
    if set(by_id) != set(cfg) or len(dimensions) != len(cfg):
        raise ValueError(f"维度集合与评分标准不一致：缺少 {sorted(set(cfg) - set(by_id))}，多余 {sorted(set(by_id) - set(cfg))}")

    flags: list[str] = []
    insufficient_core: list[str] = []
    effective: dict[str, float] = {}
    for dim_id, c in cfg.items():
        d = by_id[dim_id]
        if abs(float(d.weight) - float(c["weight"])) > 1e-9:
            raise ValueError(f"维度 {dim_id} 权重 {d.weight} 与评分标准 {c['weight']} 不一致")
        if bool(d.core) != bool(c["core"]):
            raise ValueError(f"维度 {dim_id} core 标记与评分标准不一致（核心/可选不可被上游改写）")
        if d.status == DimensionStatus.INSUFFICIENT_EVIDENCE or d.score is None:
            if d.core:
                insufficient_core.append(dim_id)
            else:
                effective[dim_id] = 0.0
                flags.append(f"optional_dim_zeroed:{dim_id}")
            continue
        if d.status == DimensionStatus.OPTIONAL_MISSING:
            if float(d.score) != 0.0:
                raise ValueError(f"可选维 {dim_id} 无证据时必须 0 分（空引用禁止给分）")
            effective[dim_id] = 0.0
            flags.append(f"optional_dim_zeroed:{dim_id}")
            continue
        if not (0.0 <= float(d.score) <= 10.0):
            raise ValueError(f"维度 {dim_id} 分值 {d.score} 越界（0–10）")
        effective[dim_id] = float(d.score)

    if insufficient_core:
        flags.extend(f"insufficient_core:{i}" for i in sorted(insufficient_core))
        return AggregationResult(
            base_100=None,
            total=None,
            score_status=ScoreStatus.INSUFFICIENT_EVIDENCE,
            decision_suggestion=DecisionSuggestion.PENDING_MANUAL,
            flags=flags,
        )

    raw = sum(effective[i] * float(cfg[i]["weight"]) for i in cfg) / 10.0
    base_100 = round(raw, 2)
    points = float(bonus.points)
    if abs(points) > 1e-12:
        flags.append(f"education_bonus:{bonus.level.value}:{points:+g}")
    total = round(min(100.0, base_100 + points), 1)
    return AggregationResult(
        base_100=base_100,
        total=total,
        score_status=ScoreStatus.SCORED,
        decision_suggestion=decide_suggestion(total, rubric),
        flags=flags,
    )


def build_match_report(
    *,
    application_id: str,
    job_id: str,
    resume_doc_id: str,
    hard_gate: HardGateResult,
    dimensions: list[DimensionScore],
    rubric: dict[str, Any],
    bonus: EducationBonus,
    reflection: ReflectionResult | None = None,
    injection_hits: list[str] | None = None,
    config_snapshot: dict[str, Any] | None = None,
    prompt_version: str = "",
    prompt_hash: str = "",
    model: str = "mock",
    mode: str = "mock",
) -> MatchReport:
    """把确定性聚合结果装配为 MatchReport（不产生任何分数自由裁量）。"""
    agg = aggregate_scores(dimensions, rubric, bonus, hard_gate)
    flags = list(agg.flags)
    if reflection is not None and reflection.triggered:
        flags.append("reflection_triggered")
    evidence_refs: list[str] = []
    for d in dimensions:
        if d.span is not None and d.span.evidence_id not in evidence_refs:
            evidence_refs.append(d.span.evidence_id)
    if hard_gate.span is not None and hard_gate.span.evidence_id not in evidence_refs:
        evidence_refs.append(hard_gate.span.evidence_id)
    return MatchReport(
        application_id=application_id,
        job_id=job_id,
        resume_doc_id=resume_doc_id,
        hard_gate=hard_gate,
        dimensions=list(dimensions),
        base_100=agg.base_100,
        education_bonus=bonus,
        total=agg.total,
        score_status=agg.score_status,
        decision_suggestion=agg.decision_suggestion,
        reflection=reflection or ReflectionResult(),
        flags=flags,
        injection_hits=list(injection_hits or []),
        prompt_version=prompt_version,
        prompt_hash=prompt_hash,
        model=model,
        mode=mode,
        config_snapshot=dict(config_snapshot or {}),
        evidence_refs=evidence_refs,
    )
