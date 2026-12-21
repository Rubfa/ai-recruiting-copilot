"""场景一筛选图（LangGraph StateGraph，可被 AsyncSqliteSaver 持久化）。

冻结图契约（D-M0-05 / F-P0-02，16 节点）：

    主链路 12 节点:
      ingest_parse → extract_profile → hard_filter → match_draft → evidence_verify
      → aggregate_score → blue_team_reflect → hr_gate → question_gen → question_validate
      → lock_question_set → persist_and_notify

    辅助 4 节点:
      repair_evidence / question_supplement / rejected_hard_gate / needs_manual_education

边（全部条件边只出现在下列节点）：
    START → ingest_parse
    ingest_parse ──(rerun_from=match_draft)→ match_draft
                 ──(失败)→ persist_and_notify
                 └─(默认)→ extract_profile
    extract_profile ──(失败)→ persist_and_notify / (默认) → hard_filter
    hard_filter ──passed→ match_draft  ──rejected→ rejected_hard_gate ──→ persist_and_notify
                ──unknown→ needs_manual_education ──→ persist_and_notify
    match_draft ──(失败)→ persist_and_notify / (默认) → evidence_verify
    evidence_verify ──有未回验 quote 且 repair_attempts < 配置上限→ repair_evidence → evidence_verify
                    └─(降级用尽 / 全部回验)→ aggregate_score
    aggregate_score → blue_team_reflect
    blue_team_reflect ──(触发分差且未复评)→ self（内部重跑 match-score + 回验降级，≤1 次）
                      └─(默认)→ hr_gate
    hr_gate（唯一 interrupt 处分发点）:
        待定 → 写 awaiting_hr + outbox，回到 hr_gate 再次 interrupt（保持挂起）
        通过 → question_gen → question_validate
                 ├─通过→ lock_question_set → persist_and_notify → END
                 ├─失败且 round < supplement_rounds_max → question_supplement → question_gen
                 └─末轮仍失败 → persist_and_notify（unqualified）
        驳回 → 原子事务：旧 run rejected_by_hr 只读终态 + 新 run_version →
               service 启动新 thread `screen:{application_id}:v{run_version+1}`；旧 thread END
        淘汰 → persist_and_notify（rejected_by_hr）→ END
        非法 resume → 不写库，重新 interrupt 并携带 ok=false/error.code=INVALID_RESUME
    persist_and_notify → END

LLM 只做判断/生成；分数、门槛、预算、回验、校验、持久化全在确定性代码里；
interrupt 之前零业务库写入；通知走 outbox（幂等键），重复 resume 不重复通知。
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.core.config import ConfigBundle, config_snapshot_dict
from app.core.db import BusinessStore, QuestionSetImmutableError, RunVersionConflictError
from app.core.redaction import redact_text
from app.domain.enums import (
    HRDecision,
    HardGateStatus,
    ParseStatus,
    QuestionSetStatus,
    RerunFrom,
    RunStatus,
)
from app.domain.models import (
    CandidateProfile,
    DimensionScore,
    EducationBonus,
    HardGateResult,
    HRDecisionRecord,
    JobSpec,
    QuestionSet,
    ReflectionResult,
)
from app.engine.state import ScreeningState
from app.engine.step_recorder import current_audit_sink, wrap_node_with_recorder
from app.providers.llm import LLMProvider
from app.services.knowledge import record_rag_status, reference_search_for_question
from app.services.evidence_validation import (
    apply_evidence_downgrades,
    load_dimension_rules,
    normalize_quote_key,
    validate_dimension_evidence,
)
from app.services.matching import (
    build_match_report,
    education_bonus,
    hard_filter,
    reflection_trigger,
    verify_evidence,
)
from app.services.validators import (
    compute_question_set_hash,
    validate_question_set,
)
from app.skills.base import SkillContext, SkillRegistry

logger = logging.getLogger(__name__)

# 16 节点冻结清单（顺序与文档一致）
SCENE1_MAIN_NODES: tuple[str, ...] = (
    "ingest_parse",
    "extract_profile",
    "hard_filter",
    "match_draft",
    "evidence_verify",
    "aggregate_score",
    "blue_team_reflect",
    "hr_gate",
    "question_gen",
    "question_validate",
    "lock_question_set",
    "persist_and_notify",
)
SCENE1_AUX_NODES: tuple[str, ...] = (
    "repair_evidence",
    "question_supplement",
    "rejected_hard_gate",
    "needs_manual_education",
)
SCENE1_NODE_NAMES: tuple[str, ...] = SCENE1_MAIN_NODES + SCENE1_AUX_NODES


@dataclass
class EngineDeps:
    """图节点的共享依赖（无状态，仅供闭包引用）。"""

    bundle: ConfigBundle
    provider: LLMProvider
    registry: SkillRegistry
    store: BusinessStore


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def _thread_id(app: str, ver: int) -> str:
    return f"screen:{app}:v{int(ver)}"


def _repair_limit(bundle: ConfigBundle) -> int:
    """证据修复次数上限来自配置（evidence.repair_attempts，M0=1），不硬编码。"""
    evidence = bundle.rubric.get("evidence") or {}
    raw = evidence.get("repair_attempts", 1)
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 1


def _validator_cfg(bundle: ConfigBundle) -> dict[str, Any]:
    """把 questions.yaml 的平铺 follow_ups_min/max 适配为 validator 需要的 follow_ups:{min,max}。"""
    cfg = dict(bundle.questions)
    cfg["follow_ups"] = {
        "min": int(cfg.get("follow_ups_min", 2)),
        "max": int(cfg.get("follow_ups_max", 3)),
    }
    return cfg


def _ctx(deps: EngineDeps, state: ScreeningState, node: str) -> SkillContext:
    app = state.get("application_id", "")
    ver = int(state.get("run_version", 1))
    rerun = int(state.get("rerun_count", 0))
    return SkillContext(
        provider=deps.provider,
        bundle=deps.bundle,
        trace_id=f"{app}:v{ver}:r{rerun}:{node}",
        audit_sink=current_audit_sink(),
    )


def _skill_error_text(res: Any, prefix: str) -> str:
    err = getattr(res, "error", None)
    code = getattr(err, "code", "UNKNOWN")
    msg = getattr(err, "message", "")
    return f"{prefix}:{code}:{msg}"


def _initial_reflection_scores(dimensions: list[dict[str, Any]]) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for d in dimensions:
        if d.get("status") == "scored" and d.get("score") is not None:
            out[str(d["id"])] = float(d["score"])
        else:
            out[str(d["id"])] = None
    return out


def _default_decision_id(
    app: str, ver: int, rerun: int, decision: HRDecision, reason: str, rerun_from: RerunFrom | None
) -> str:
    raw = json.dumps(
        {"decision": decision.value, "reason": reason, "rerun_from": rerun_from.value if rerun_from else None},
        ensure_ascii=False,
        sort_keys=True,
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    return f"hr:{app}:v{ver}:r{rerun}:{digest}"


def _parse_hr_decision(raw: Any) -> tuple[HRDecision, str, RerunFrom | None, str | None, str]:
    if not isinstance(raw, dict):
        raise ValueError("HR 决策必须为对象 {decision, reason, rerun_from?}")
    try:
        decision = HRDecision(str(raw.get("decision")))
    except ValueError as exc:
        raise ValueError(f"非法 HR 决策: {raw.get('decision')!r}") from exc
    reason = str(raw.get("reason") or "").strip()
    if not reason:
        raise ValueError("reason 必填非空")
    rf_raw = raw.get("rerun_from")
    rerun_from: RerunFrom | None = None
    if rf_raw not in (None, ""):
        try:
            rerun_from = RerunFrom(str(rf_raw))
        except ValueError as exc:
            raise ValueError(f"非法 rerun_from: {rf_raw!r}") from exc
    if decision == HRDecision.REJECT:
        if rerun_from is None:
            rerun_from = RerunFrom.MATCH_DRAFT
    elif rerun_from is not None:
        raise ValueError("仅「驳回」可指定 rerun_from")
    explicit_id = raw.get("decision_id")
    decision_id = str(explicit_id).strip() if explicit_id else None
    # 操作人透传到 hr_decisions 与 decision_feedback（缺省保持 "hr"）。
    operator = str(raw.get("operator") or "hr").strip() or "hr"
    return decision, reason, rerun_from, decision_id, operator


async def _record_screening_feedback(
    store: BusinessStore,
    state: dict[str, Any],
    record: HRDecisionRecord,
    *,
    reason_code: str,
) -> None:
    """写筛选场景 HR 决策反馈（decision_feedback，幂等）。

    - 待定不写；通过 / 驳回 / 淘汰各写 1 行，decision_id 与 hr_decisions 一致；
    - feedback_id 由 申请/版本/决策幂等键 确定性派生，重放同一决策不新增行。
    """
    snap = state.get("config_snapshot") or {}
    config_hash = str(snap.get("bundle_hash") or snap.get("config_snapshot_hash") or "")
    feedback_id = (
        "sfb:"
        + hashlib.sha256(
            f"{record.application_id}:{record.run_version}:{record.decision_id}".encode("utf-8")
        ).hexdigest()[:24]
    )
    await store.record_decision_feedback(
        {
            "feedback_id": feedback_id,
            "decision_id": record.decision_id,
            "application_id": record.application_id,
            "run_version": record.run_version,
            "decision": record.decision.value,
            "reason_code": reason_code,
            "reason_text": record.reason,
            "operator": record.operator,
            "prompt_version": "",
            "config_snapshot_hash": config_hash,
            "created_at": record.created_at,
        }
    )


def _verify_and_downgrade(
    dims: list[dict[str, Any]],
    parsed_text: str,
    doc_id: str,
    flags: list[str],
    redacted_text: str | None = None,
    *,
    catalog: list[dict[str, Any]] | None = None,
    rules: dict[str, dict[str, Any]] | None = None,
    profile: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """蓝军复评后的共享证据校验与降级（与 evidence_verify 共用同一函数）。

    校验失败的维度不再进入 repair（复评只做一次），直接按 core/可选维降级：
    核心维 ``insufficient_evidence``（不给 0 分），可选维 ``optional_missing``（0 分空引用）。
    """
    result = validate_dimension_evidence(
        dims,
        catalog=list(catalog or []),
        rules=dict(rules or {}),
        profile=dict(profile or {}),
        doc_id=doc_id,
        parsed_text=parsed_text,
        llm_redacted_text=redacted_text or None,
    )
    cleaned = result["dimensions"]
    if result["misses"]:
        for flag in apply_evidence_downgrades(cleaned, result["misses"]):
            if flag not in flags:
                flags.append(flag)
    if result["all_unverified"] and "resume_evidence_all_unverified" not in flags:
        flags.append("resume_evidence_all_unverified")
    return cleaned


def _catalog_match_for_span(span: dict[str, Any], catalog: list[dict[str, Any]]) -> dict[str, Any] | None:
    """为最终回验 span 找包含它的最小 catalog 条目（区间在原文/脱敏等长视图下一致）。"""
    try:
        start = int(span.get("char_start"))
        end = int(span.get("char_end"))
    except (TypeError, ValueError):
        return None
    best: dict[str, Any] | None = None
    best_len = 1 << 60
    for c in catalog:
        try:
            cs, ce = int(c.get("char_start")), int(c.get("char_end"))
        except (TypeError, ValueError):
            continue
        if cs <= start and end <= ce and (ce - cs) < best_len:
            best, best_len = c, ce - cs
    return best


def _resume_report_metadata(
    state: ScreeningState,
    dims_raw: list[dict[str, Any]],
    profile_spans: list[dict[str, Any]],
    gate_span: dict[str, Any] | None,
) -> dict[str, Any]:
    """构造证据 v2 的 MatchReport 加法元数据（不改变既有字段语义）。"""
    ev = state.get("resume_evidence_bundle") or {}
    meta = state.get("resume_evidence_meta") or ev.get("evidence_meta") or {}
    coverage = ev.get("section_coverage") or {}
    catalog = [c for c in (ev.get("evidence_catalog") or []) if isinstance(c, dict)]

    evidence_map: dict[str, dict[str, Any]] = {}
    for c in catalog:
        eid = str(c.get("evidence_id") or "")
        if not eid:
            continue
        evidence_map[eid] = {
            "section_id": str(c.get("section_id") or ""),
            "section_label": str(c.get("section_label") or ""),
            "slot": str(c.get("slot") or ""),
            "field": str(c.get("field_in_item") or c.get("field") or ""),
        }

    dimension_evidence_ids: dict[str, list[str]] = {}
    dimension_catalog_evidence_ids: dict[str, list[str]] = {}
    catalog_dimension_map: list[dict[str, Any]] = []
    catalog_by_id = {
        str(c.get("evidence_id") or ""): c for c in catalog if str(c.get("evidence_id") or "")
    }
    mapped_pairs: set[tuple[str, str]] = set()
    dim_spans: list[tuple[str, dict[str, Any]]] = []
    coverage_sections = [
        s for s in (coverage.get("sections") or []) if isinstance(s, dict)
    ]

    def _fallback_annotation(span: dict[str, Any]) -> dict[str, Any]:
        """未落入某个 catalog 证据条目的最终 span：按覆盖章节范围补最小来源注解。

        典型场景：评分维度引用了章节标题或摘要行，它不是任何槽位字段证据，但仍是
        最终白名单内的有效引用；evidence_map 仍为其提供 section 定位，slot/field
        一律留空，不按 category 猜测槽位（例如 publications_patents 可能对应
        publications 或 patents，无法仅凭 section 判定），以免伪造槽位字段来源。
        """
        try:
            start = int(span.get("char_start"))
            end = int(span.get("char_end"))
        except (TypeError, ValueError):
            return {"section_id": "", "section_label": "", "slot": "", "field": ""}
        best: dict[str, Any] | None = None
        best_len = 1 << 60
        for sec in coverage_sections:
            try:
                cs, ce = int(sec.get("char_start")), int(sec.get("char_end"))
            except (TypeError, ValueError):
                continue
            if cs <= start and end <= ce and (ce - cs) < best_len:
                best, best_len = sec, ce - cs
        if best is None:
            return {"section_id": "", "section_label": "", "slot": "", "field": ""}
        return {
            "section_id": str(best.get("section_id") or ""),
            "section_label": str(best.get("label") or ""),
            "slot": "",
            "field": "",
        }

    for d in dims_raw or []:
        dim_id = str(d.get("id") or "")
        span = d.get("span") if isinstance(d.get("span"), dict) else None
        if not dim_id or not span:
            continue
        eid = str(span.get("evidence_id") or "")
        if not eid:
            continue
        dimension_evidence_ids[dim_id] = [eid]
        dim_spans.append((dim_id, span))
        valid_cat_ids = [str(x) for x in (d.get("evidence_ids") or []) if str(x)]
        if valid_cat_ids:
            dimension_catalog_evidence_ids[dim_id] = list(dict.fromkeys(valid_cat_ids))
        c = _catalog_match_for_span(span, catalog)
        if c is not None:
            annotation = {
                "section_id": str(c.get("section_id") or ""),
                "section_label": str(c.get("section_label") or ""),
                "slot": str(c.get("slot") or ""),
                "field": str(c.get("field_in_item") or c.get("field") or ""),
            }
            evidence_map.setdefault(eid, annotation)
            cid = str(c.get("evidence_id") or "")
            catalog_dimension_map.append(
                {
                    "dimension_id": dim_id,
                    "dimension_evidence_id": eid,
                    "catalog_evidence_id": cid,
                    **annotation,
                }
            )
            if cid:
                mapped_pairs.add((dim_id, cid))
        else:
            # 未匹配到槽位证据条目的最终引用（例如引用章节标题）也写入 evidence_map，
            # 保证 report.evidence_refs 中每个最终 evidence_id 都有来源定位（slot/field 可为空）。
            evidence_map.setdefault(eid, _fallback_annotation(span))
        # S3：全部有效 catalog evidence_id（含非主引用）都记录到 catalog↔dimension 映射
        for cid in valid_cat_ids:
            if (dim_id, cid) in mapped_pairs:
                continue
            entry = catalog_by_id.get(cid)
            if entry is None:
                continue
            annotation = {
                "section_id": str(entry.get("section_id") or ""),
                "section_label": str(entry.get("section_label") or ""),
                "slot": str(entry.get("slot") or ""),
                "field": str(entry.get("field_in_item") or entry.get("field") or ""),
            }
            catalog_dimension_map.append(
                {
                    "dimension_id": dim_id,
                    "dimension_evidence_id": eid,
                    "catalog_evidence_id": cid,
                    **annotation,
                }
            )
            mapped_pairs.add((dim_id, cid))

    # 画像/学历门槛最终引用 span 若落在某个 catalog 条目内，也补上来源标注（仅报告元数据）
    for span in [*(profile_spans or []), *([gate_span] if gate_span else [])]:
        if not isinstance(span, dict):
            continue
        eid = str(span.get("evidence_id") or "")
        if not eid or eid in evidence_map:
            continue
        c = _catalog_match_for_span(span, catalog)
        if c is not None:
            evidence_map[eid] = {
                "section_id": str(c.get("section_id") or ""),
                "section_label": str(c.get("section_label") or ""),
                "slot": str(c.get("slot") or ""),
                "field": str(c.get("field_in_item") or c.get("field") or ""),
            }
        else:
            evidence_map[eid] = _fallback_annotation(span)

    return {
        "resume_schema_version": str(meta.get("schema_version") or ""),
        "resume_template_version": str(meta.get("template_version") or ""),
        "resume_extractor_version": str(meta.get("extractor_version") or ""),
        "resume_taxonomy_version": str(meta.get("taxonomy_version") or ""),
        "resume_taxonomy_hash": str(meta.get("taxonomy_hash") or ""),
        "resume_template_hash": str(meta.get("template_sha256") or ""),
        "section_coverage": dict(coverage) if isinstance(coverage, dict) else {},
        "evidence_verified_count": int(meta.get("evidence_verified_count") or 0),
        "evidence_unverified_count": int(meta.get("evidence_unverified_count") or 0),
        "dimension_evidence_ids": dimension_evidence_ids,
        "dimension_catalog_evidence_ids": dimension_catalog_evidence_ids,
        "evidence_map": evidence_map,
        "catalog_dimension_map": catalog_dimension_map,
    }


def _final_referenced_spans(
    state: ScreeningState, report: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """返回 state 证据白名单内的全部 span（profile.source_spans + gate + dims 去重）。

    落库集合与 ``state.evidence_ids`` 白名单一致（profile.source_spans 中仍被白名单
    引用的 major/skills 等 span 不能因未进 report.evidence_refs 而漏落库）；
    ``report.evidence_refs`` 仍保持既有 dims+gate 口径不变。仅存在于 catalog、
    未被最终报告/白名单引用的证据不在此集合内，不落库。``report`` 参数保留以兼容
    既有调用方。
    """
    _ = report  # report.evidence_refs 口径保持不变；落库以 state 白名单为准
    doc_id = str(state.get("resume_doc_id") or f"resume:{state.get('application_id', 'app')}")
    spans_by_id: dict[str, dict[str, Any]] = {}

    def _add(span: Any) -> None:
        if not isinstance(span, dict):
            return
        eid = str(span.get("evidence_id") or "")
        if not eid or eid in spans_by_id:
            return
        item = dict(span)
        item["doc_id"] = str(item.get("doc_id") or doc_id)
        item["field"] = str(item.get("field") or "resume")
        spans_by_id[eid] = item

    for sp in (state.get("profile") or {}).get("source_spans") or []:
        _add(sp)
    gate_span = (state.get("hard_gate") or {}).get("span")
    if isinstance(gate_span, dict):
        _add(gate_span)
    for d in state.get("dimensions") or []:
        if isinstance(d, dict) and isinstance(d.get("span"), dict):
            _add(d["span"])
    return list(spans_by_id.values())


def _aggregate_state(
    deps: EngineDeps,
    state: ScreeningState,
    dims_raw: list[dict[str, Any]] | None,
    reflection: ReflectionResult | None,
) -> dict[str, Any]:
    """确定性聚合：生成 MatchReport、required_gaps、证据 id 集合（不写库）。"""
    bundle = deps.bundle
    raw_dims = dims_raw if dims_raw is not None else (state.get("dimensions") or [])
    dims = [DimensionScore.model_validate(d) for d in raw_dims]
    gate = HardGateResult.model_validate(state.get("hard_gate") or {})
    bonus = EducationBonus.model_validate(state.get("bonus") or {})
    injection_hits = list(state.get("injection_hits") or [])
    report = build_match_report(
        application_id=state.get("application_id", ""),
        job_id=str((state.get("job") or {}).get("job_id") or ""),
        resume_doc_id=str(state.get("resume_doc_id") or ""),
        hard_gate=gate,
        dimensions=dims,
        rubric=bundle.rubric,
        bonus=bonus,
        reflection=reflection,
        injection_hits=injection_hits,
        config_snapshot=state.get("config_snapshot") or config_snapshot_dict(bundle),
        prompt_version=str(state.get("match_prompt_version") or ""),
        prompt_hash=str(state.get("match_prompt_hash") or ""),
        model=str(state.get("match_model") or ""),
        mode=deps.provider.mode.value,
    )
    flags: list[str] = list(report.flags)
    if reflection is not None and reflection.triggered and not reflection.resolved:
        if "reflection_unresolved" not in flags:
            flags.append("reflection_unresolved")
    for f in state.get("evidence_flags") or []:
        if f not in flags:
            flags.append(f)
    if injection_hits and "prompt_injection_detected" not in flags:
        flags.append("prompt_injection_detected")
    report.flags = flags
    if "prompt_injection_detected" in flags:
        report.injection_hits = injection_hits
    # 证据 v2 加法元数据（catalog↔dim 映射、章节覆盖、版本/哈希）；旧报告字段不动
    profile_spans = list((state.get("profile") or {}).get("source_spans") or [])
    resume_meta = _resume_report_metadata(
        state,
        raw_dims,
        profile_spans,
        gate.span.model_dump(mode="json") if gate.span is not None else None,
    )
    for _k, _v in resume_meta.items():
        setattr(report, _k, _v)

    required_gaps: list[str] = []
    gap_texts: dict[str, str] = {}
    for d in dims:
        if d.status.value == "insufficient_evidence" or (
            d.status.value == "scored" and d.score is not None and float(d.score) < 6.0
        ):
            required_gaps.append(d.id)
            gap_texts[d.id] = d.gap or d.name
    evidence_ids: list[str] = []
    for sid in (state.get("profile") or {}).get("source_spans") or []:
        ev = str(sid.get("evidence_id") or "")
        if ev and ev not in evidence_ids:
            evidence_ids.append(ev)
    if gate.span is not None and gate.span.evidence_id not in evidence_ids:
        evidence_ids.append(gate.span.evidence_id)
    for d in dims:
        if d.span is not None and d.span.evidence_id not in evidence_ids:
            evidence_ids.append(d.span.evidence_id)
    return {
        "match_report": report.model_dump(mode="json"),
        "required_gaps": required_gaps,
        "gap_texts": gap_texts,
        "evidence_ids": evidence_ids,
        "report_saved": False,
        "error": None,
    }
