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
    audit_thresholds,
    audit_verdict,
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


# --------------------------------------------------------------------------- #
# 节点实现
# --------------------------------------------------------------------------- #
def _make_nodes(deps: EngineDeps):  # noqa: C901 - 节点集中定义便于对照冻结图契约
    store = deps.store  # 业务库（18 张表）：节点落库统一走它
    bundle = deps.bundle  # 冻结配置包：评分权重、修复/补题上限、校验规则等
    registry = deps.registry  # 技能注册表：节点通过它调用 Skill / LLM
    rubric = bundle.rubric  # 评分规则（11 维权重、复评分差阈值等）

    # ---------------- ingest_parse 文档解析入库节点 ----------------
    async def ingest_parse(state: ScreeningState) -> dict[str, Any]:
        # 取本次申请编号（没有则给空串）
        app = state.get("application_id", "")
        # 取运行版本号，默认第 1 版；HR 驳回重跑时会 +1
        ver = int(state.get("run_version", 1))
        # 档案编号：工单已有就用，没有就按 screen:{app}:v{ver} 现场拼一个
        tid = state.get("thread_id") or _thread_id(app, ver)
        # 通用返回栏目：档案编号 + 当前阶段 + 下一动作，后面 return 用 **base 展开
        base = {"thread_id": tid, "phase": "parse", "next_action": "ingest_parse"}
        # HR 驳回时指定的重跑起点（match_draft / extract_profile / None）
        rf = state.get("rerun_from")
        # 快捷通道：驳回重跑且已有解析文本 → 不重新解析，直接沿用旧结果返回
        if rf in ("match_draft", "extract_profile") and (state.get("parsed_text") or "").strip():
            return {
                **base,  # 展开通用栏目
                "parsed": state.get("parsed"),  # 沿用旧解析文档
                "parsed_text": state.get("parsed_text") or "",  # 沿用旧简历原文
                "llm_redacted_text": state.get("llm_redacted_text") or "",  # 沿用旧脱敏文本
                "injection_hits": list(state.get("injection_hits") or []),  # 沿用旧注入标记
                "error": None,  # 无错误
            }
        # 组装给收料 Skill 的“送货单”：文档类型 + 文档 id
        payload: dict[str, Any] = {
            "kind": "resume",  # 文档类型：简历
            "doc_id": state.get("resume_doc_id") or f"resume:{app}",  # 没传文档 id 就按申请编号拼一个
        }
        if state.get("resume_path"):
            # 给了文件路径 → Skill 去读 PDF/DOCX/文本文件
            payload["path"] = state["resume_path"]
        else:
            # 没给路径 → 直接把简历原文文本交给 Skill
            payload["text"] = state.get("resume_text") or ""
        # 调用 ingest-parse 技能执行解析（纯代码不用 LLM），res 是统一结果信封
        res = await registry.invoke("ingest-parse", payload, _ctx(deps, state, "ingest_parse"))
        if not res.ok:
            # Skill 调用失败：填错误状态，后续条件边看到 error 会直接送终点
            err = _skill_error_text(res, "ingest_failed")
            return {
                **base,
                "status": RunStatus.ERROR.value,  # 运行状态置为 error
                "error": err,  # 错误信息（带 ingest_failed 前缀）
                "parsed": None,  # 没有解析产物
                "parsed_text": "",  # 原文置空
                "llm_redacted_text": "",  # 脱敏文本置空
                "terminal_payload": {"error": err},  # 结案载荷：落库用的错误报告
            }
        d = res.data or {}  # 取 Skill 返回的数据（空则给空 dict 防 None）
        # 注入命中片段统一转成字符串列表
        hits = [str(h) for h in (d.get("injection_hits") or [])]
        # 解析出的简历原文（后续证据回验的唯一依据）
        parsed_text = str(d.get("parsed_text") or "")
        # 解析状态不是 parsed，或原文为空白 → 同样算解析失败
        if d.get("status") != ParseStatus.PARSED.value or not parsed_text.strip():
            err = f"简历解析失败: status={d.get('status')}"
            return {
                **base,
                "status": RunStatus.ERROR.value,
                "error": err,
                "parsed": d.get("parsed_document"),  # 保留已解析出的文档结构便于排查
                "parsed_text": parsed_text,  # 保留现有文本（可能为空）
                "llm_redacted_text": str(d.get("llm_redacted_text") or ""),
                "injection_hits": hits,
                "terminal_payload": {"error": err},
            }
        # 正常路径：把解析产物写回工单，下一节点 extract_profile 会取用
        return {
            **base,
            "parsed": d.get("parsed_document"),  # 解析文档（含分页、sha256 指纹等）
            "parsed_text": parsed_text,  # 简历原文
            "llm_redacted_text": str(d.get("llm_redacted_text") or ""),  # 送 LLM 的脱敏文本
            "injection_hits": hits,  # 提示注入命中片段（只标记不评分）
            "error": None,
        }

    # ---------------- extract_profile 候选人画像抽取节点 ----------------
    async def extract_profile(state: ScreeningState) -> dict[str, Any]:
        # 组装给 extract-profile 技能的输入：原文 + 脱敏文本 + 文档 id + 注入标记
        payload = {
            "parsed_text": state.get("parsed_text") or "",  # 简历原文（回验用）
            "llm_redacted_text": state.get("llm_redacted_text") or "",  # 脱敏文本（实际送 LLM）
            "doc_id": state.get("resume_doc_id") or f"resume:{state.get('application_id', 'app')}",  # 文档 id，缺省按申请编号拼
            "injection_hits": list(state.get("injection_hits") or []),  # 收料阶段扫出的注入片段
        }
        # 调 LLM 抽取画像（学历/年限/技能等），Skill 内部会逐条回验 quote，验不过的字段丢弃
        res = await registry.invoke("extract-profile", payload, _ctx(deps, state, "extract_profile"))
        if not res.ok:
            # 抽取失败：置 error，后续条件边直接送终点
            err = _skill_error_text(res, "extract_failed")
            return {
                "status": RunStatus.ERROR.value,
                "error": err,
                "profile": None,  # 没有画像
                "terminal_payload": {"error": err},  # 结案错误报告
                "phase": "extract",
                "next_action": "extract_profile",
            }
        d = res.data or {}  # 取 Skill 返回数据
        # 合并收料与提取两阶段的注入标记，dict.fromkeys 去重且保持顺序
        hits = list(dict.fromkeys([*(state.get("injection_hits") or []), *(d.get("injection_hits") or [])]))
        # 正常路径：画像写回工单，下一步进入硬门槛 hard_filter
        return {
            "profile": d.get("profile"),  # 结构化画像（只含被回验证实的字段）
            "unverified_fields": list(d.get("unverified_fields") or []),  # LLM 说了但没证实的字段清单
            "injection_hits": hits,  # 合并后的注入标记
            "error": None,
            "phase": "extract",
            "next_action": "hard_filter",
        }

    # ---------------- hard_filter（确定性） ----------------
    async def hard_filter_node(state: ScreeningState) -> dict[str, Any]:
        # 把画像和 JD 校验成强类型模型（非法数据会直接抛校验错误，fail-closed）
        profile = CandidateProfile.model_validate(state.get("profile") or {})
        job = JobSpec.model_validate(state.get("job") or {})
        # 纯代码判断学历硬门槛（按 JD 的 min_degree），产出通过/淘汰/转人工三态
        gate = hard_filter(profile, job)
        if gate.status != HardGateStatus.PASSED:
            # 未通过（本科以下淘汰 / 缺学历转人工）：不调用 LLM，不加学历加分，直接去对应辅助节点
            return {
                "hard_gate": gate.model_dump(mode="json"),  # 硬门槛结论（要求/实际/原因）
                "bonus": None,  # 无学历加分
                "phase": "filter",
                "next_action": gate.status.value,  # rejected → 淘汰节点；unknown → 转人工节点
            }
        # 通过：按配置计算学历加分（硕士/博士等，代码另算，不进 11 维）
        bonus = education_bonus(profile, rubric)
        return {
            "hard_gate": gate.model_dump(mode="json"),  # 硬门槛结论：通过
            "bonus": bonus.model_dump(mode="json"),  # 学历加分结果
            "phase": "filter",
            "next_action": "match_draft",  # 下一步进入 LLM 初评
        }

    # ---------------- rejected_hard_gate（辅助：学历硬门槛淘汰结案） ----------------
    async def rejected_hard_gate(state: ScreeningState) -> dict[str, Any]:
        # 取硬门槛结论（没有则给空 dict 防 None）
        gate = state.get("hard_gate") or {}
        # 拼结案报告：哪个阶段、结论、原因、要求的学历、实际的学历
        tp = {
            "stage": "hard_gate",
            "hard_gate": gate,
            "reason": gate.get("reason", ""),
            "required": gate.get("required", ""),
            "actual": gate.get("actual", ""),
        }
        # 填终态并返回；固定边随后送 persist_and_notify 统一落库（本节点不写库）
        return {
            "status": RunStatus.REJECTED_HARD_GATE.value,  # 终态：硬门槛淘汰
            "terminal_payload": tp,  # 结案报告（落库/通知用）
            "phase": "hard_gate",
            "next_action": "persist_and_notify",
        }

    # ---------------- needs_manual_education（辅助：缺学历转人工结案） ----------------
    async def needs_manual_education(state: ScreeningState) -> dict[str, Any]:
        # 取硬门槛结论（缺学历/无法证实的场景）
        gate = state.get("hard_gate") or {}
        # 拼结案报告（与淘汰节点同构，便于 HR 看到要求与实际）
        tp = {
            "stage": "hard_gate",
            "hard_gate": gate,
            "reason": gate.get("reason", ""),
            "required": gate.get("required", ""),
            "actual": gate.get("actual", ""),
        }
        # 终态为“转人工核实学历”：不自动淘汰、不进 LLM 初评，随后统一落库
        return {
            "status": RunStatus.NEEDS_MANUAL_EDUCATION.value,  # 终态：转人工
            "terminal_payload": tp,
            "phase": "hard_gate",
            "next_action": "persist_and_notify",
        }

    def _shared_validate_dimensions(
        dims: list[dict[str, Any]],
        state: ScreeningState,
        *,
        redacted_text: str | None = None,
        allowed_evidence_ids_by_dim: dict[str, set[str]] | None = None,
    ) -> dict[str, Any]:
        """证据 v2 共享校验入口（match_draft/evidence_verify/repair/蓝军复评同一函数）。"""
        ev = state.get("resume_evidence_bundle") or {}
        catalog = [c for c in (ev.get("evidence_catalog") or []) if isinstance(c, dict)]
        try:
            rules = load_dimension_rules(bundle.taxonomy)
        except ValueError:
            rules = {}
        doc_id = str(state.get("resume_doc_id") or f"resume:{state.get('application_id', 'app')}")
        return validate_dimension_evidence(
            dims,
            catalog=catalog,
            rules=rules,
            profile=dict(state.get("profile") or {}),
            doc_id=doc_id,
            parsed_text=state.get("parsed_text") or "",
            llm_redacted_text=redacted_text or None,
            allowed_evidence_ids_by_dim=allowed_evidence_ids_by_dim,
        )

    def _audit_state_from_result(audit_res: Any) -> dict[str, Any]:
        """把 evidence-audit 结果转为 state/step_runs 安全摘要（失败显式未核验）。"""
        meta = getattr(audit_res, "meta", None)
        mode = str(getattr(meta, "mode", "") or deps.provider.mode.value)
        model = str(getattr(meta, "model", "") or "")
        pv = str(getattr(meta, "prompt_version", "") or "")
        ph = str(getattr(meta, "prompt_hash", "") or "")
        data = getattr(audit_res, "data", None)
        if audit_res.ok and isinstance(data, dict) and isinstance(data.get("audit"), dict):
            audit = dict(data["audit"])
            audit.update(
                {
                    "status": "verified",
                    "mode": mode,
                    "model": model,
                    "prompt_version": pv,
                    "prompt_hash": ph,
                    "error_code": "",
                    "error_message": "",
                }
            )
            return audit
        err = _skill_error_text(audit_res, "evidence_audit_failed")
        err_obj = getattr(audit_res, "error", None)
        return {
            "status": "unverified",
            "supported": None,
            "confidence": None,
            "checks": [],
            "reason": "",
            "verdict": "unverified",
            "rubric_version": "evidence-dimensions-v1",
            "threshold_band": "medium",
            "thresholds": audit_thresholds(),
            "heuristic": True,
            "threshold_note": "审计调用失败/超时/非法，按未核验显式记录（不改变任何分数与硬校验）",
            "mode": mode,
            "model": model,
            "prompt_version": pv,
            "prompt_hash": ph,
            "error_code": str(getattr(err_obj, "code", "") or ""),
            "error_message": err[:300],
        }

    # ---------------- match_draft 草拟 11 维匹配评分节点（LLM 初评） ----------------
    async def match_draft(state: ScreeningState) -> dict[str, Any]:
        # S2：先在 match_draft 开头确定性章节切分 + resume-extract（不新增图节点）
        # 输入仅 doc_id + 脱敏章节切片 + 模板 schema + 隔离标记；绝不传整篇原文/job
        app = state.get("application_id", "")
        doc_id = str(state.get("resume_doc_id") or f"resume:{app}")
        extract_payload = {
            "doc_id": doc_id,
            "parsed_text": state.get("parsed_text") or "",
            "llm_redacted_text": state.get("llm_redacted_text") or "",
            "injection_hits": list(state.get("injection_hits") or []),
        }
        extract_res = await registry.invoke(
            "resume-extract", extract_payload, _ctx(deps, state, "match_draft")
        )
        if not extract_res.ok:
            err = _skill_error_text(extract_res, "resume_extract_failed")
            return {
                "status": RunStatus.ERROR.value,
                "error": err,
                "dimensions": None,
                "terminal_payload": {"error": err},
                "resume_evidence_bundle": None,
                "resume_section_meta": None,
                "resume_evidence_meta": None,
                "resume_extract_error": err,
                "phase": "match",
                "next_action": "match_draft",
            }
        extract_data = dict(extract_res.data or {})
        if (
            not isinstance(extract_data.get("bundle"), dict)
            or not isinstance(extract_data.get("evidence_catalog"), list)
            or not isinstance(extract_data.get("evidence_meta"), dict)
        ):
            err = "resume_extract_failed: resume-extract 返回结构不完整"
            return {
                "status": RunStatus.ERROR.value,
                "error": err,
                "dimensions": None,
                "terminal_payload": {"error": err},
                "resume_evidence_bundle": None,
                "resume_section_meta": None,
                "resume_evidence_meta": None,
                "resume_extract_error": err,
                "phase": "match",
                "next_action": "match_draft",
            }
        extract_state: dict[str, Any] = {
            "resume_evidence_bundle": extract_data,
            "resume_section_meta": list(extract_data.get("sections_meta") or []),
            "resume_evidence_meta": dict(extract_data.get("evidence_meta") or {}),
            "resume_extract_error": None,
        }
        # 组装初评输入：JD + 简历原文 + 脱敏文本 + 画像
        payload = {
            "job": state.get("job") or {},  # 职位描述（含 min_degree、must-have 等）
            "parsed_text": state.get("parsed_text") or "",  # 简历原文（回验用，不送 LLM）
            "llm_redacted_text": state.get("llm_redacted_text") or "",  # 脱敏视图（等长）
            "profile": state.get("profile") or {},  # 上一节点产出的结构化画像
            "doc_id": doc_id,
            "resume_evidence_bundle": extract_data,  # 已核验证据目录（match-score@v0.2 输入）
        }
        # 调 match-score@v0.2 技能：LLM 只给维度分与 evidence_ids，quote/span 由代码回填
        res = await registry.invoke("match-score", payload, _ctx(deps, state, "match_draft"))
        if not res.ok:
            # 初评失败：dimensions 置 None，后续条件边看到 error/None 直接送终点
            err = _skill_error_text(res, "match_failed")
            return {
                **extract_state,
                "status": RunStatus.ERROR.value,
                "error": err,
                "dimensions": None,  # 无评分结果
                "terminal_payload": {"error": err},
                "evidence_audit": None,
                "phase": "match",
                "next_action": "match_draft",
            }
        # 取出 11 维评分列表（每维含 id/score/status/evidence_ids；quote/span 为空待回填）
        dims = list((res.data or {}).get("dimensions") or [])
        # 独立 evidence-audit：在 match-score 之后单独调用，只产出固定评分卡，不改分/不推翻硬校验
        audit_payload = {
            "job": state.get("job") or {},
            "parsed_text": state.get("parsed_text") or "",
            "llm_redacted_text": state.get("llm_redacted_text") or "",
            "doc_id": doc_id,
            "dimensions": dims,
            "resume_evidence_bundle": extract_data,
        }
        audit_res = await registry.invoke(
            "evidence-audit", audit_payload, _ctx(deps, state, "match_draft")
        )
        audit_state = _audit_state_from_result(audit_res)
        # 正常路径：写回评分，并初始化“证据修复”计数器与待修清单
        return {
            **extract_state,
            "dimensions": dims,  # 11 维评分（证据还未回验，下一节点查）
            "repair_attempts": 0,  # 证据修复次数从 0 开始（上限由配置控制）
            "repair_misses": [],  # 待修证据清单，初始为空
            "match_prompt_version": res.meta.prompt_version,  # 记录初评用的 prompt 版本（审计）
            "match_prompt_hash": res.meta.prompt_hash,  # 记录初评用的 prompt 模板哈希（真实 sha256）
            "match_model": res.meta.model,  # 记录初评用的模型（审计）
            "evidence_audit": audit_state,
            "error": None,
            "phase": "match",
            "next_action": "evidence_verify",  # 下一步：证据回验
        }

    # ---------------- evidence_verify（确定性回验 + 有界降级，全程不调 LLM） ----------------
    async def evidence_verify(state: ScreeningState) -> dict[str, Any]:
        # 共享校验：章节内双视图回验 + 槽位/字段白名单 + 跨维/同句去重 + 内容约束
        redacted_text = state.get("llm_redacted_text") or ""
        dims = [dict(d) for d in (state.get("dimensions") or [])]
        flags = list(state.get("evidence_flags") or [])
        # P1-1 第三层防御：repair 后按本轮 miss 候选白名单做逐维约束（不传则旧行为不变）
        raw_whitelist = state.get("repair_candidate_whitelist") or {}
        allowed_by_dim: dict[str, set[str]] | None = None
        if isinstance(raw_whitelist, dict) and raw_whitelist:
            allowed_by_dim = {
                str(k): {str(x) for x in (v or []) if isinstance(x, str)}
                for k, v in raw_whitelist.items()
            }
        validation = _shared_validate_dimensions(
            dims,
            state,
            redacted_text=redacted_text or None,
            allowed_evidence_ids_by_dim=allowed_by_dim,
        )
        dims = validation["dimensions"]
        misses = validation["misses"]
        if validation["all_unverified"] and "resume_evidence_all_unverified" not in flags:
            flags.append("resume_evidence_all_unverified")
        if misses:
            attempts = int(state.get("repair_attempts", 0))
            limit = _repair_limit(bundle)  # 修复上限（默认 1 次，由配置决定）
            if attempts < limit:
                # 第一次发现假证据/越权引用 → 交 repair-evidence@v0.2 只重选 evidence_ids
                flags.append(f"evidence_repair_started:{','.join(str(m['id']) for m in misses)}")
                return {
                    "dimensions": dims,
                    "repair_misses": misses,
                    "repair_attempts": attempts + 1,
                    "repair_candidate_whitelist": {},
                    "evidence_flags": flags,
                    "phase": "verify",
                    "next_action": "repair_evidence",
                }
            # 修复上限用尽：共享降级（核心维 insufficient_evidence；可选维 optional_missing/0 分）
            for flag in apply_evidence_downgrades(dims, misses):
                if flag not in flags:
                    flags.append(flag)
            return {
                "dimensions": dims,
                "repair_misses": [],
                "repair_candidate_whitelist": {},
                "evidence_flags": flags,
                "phase": "verify",
                "next_action": "aggregate_score",
            }
        return {
            "dimensions": dims,
            "repair_misses": [],
            "repair_candidate_whitelist": {},
            "evidence_flags": flags,
            "phase": "verify",
            "next_action": "aggregate_score",
        }

    # ---------------- repair_evidence（辅助：打回让 LLM 重找证据） ----------------
    async def repair_evidence(state: ScreeningState) -> dict[str, Any]:
        # 取出回验节点留下的问题清单（哪些维度证据未通过）
        misses = list(state.get("repair_misses") or [])
        dims = [dict(d) for d in (state.get("dimensions") or [])]  # 复制原维度列表
        flags = list(state.get("evidence_flags") or [])
        miss_ids = {str(m.get("id")) for m in misses}  # 允许被替换的维度 id 集合
        # P1-1 第二层防御：调用 repair 前先从当前维度计算他维已占用的 evidence_id
        # 与同句引文（按已核验目录 quote 归一化），通过 payload 传给 handler 做第一层过滤。
        bundle_state = state.get("resume_evidence_bundle") or {}
        catalog_entries = (
            bundle_state.get("evidence_catalog") if isinstance(bundle_state, dict) else None
        )
        quote_by_id: dict[str, str] = {}
        if isinstance(catalog_entries, list):
            for entry in catalog_entries:
                if not isinstance(entry, dict) or not entry.get("evidence_id"):
                    continue
                qk = normalize_quote_key(str(entry.get("quote") or ""))
                if qk:
                    quote_by_id[str(entry["evidence_id"])] = qk
        claimed_ids_global: set[str] = set()
        claimed_quotes_global: set[str] = set()
        for d in dims:
            did = str(d.get("id") or "")
            if did in miss_ids:
                continue
            primary_qk = normalize_quote_key(str(d.get("quote") or ""))
            for eid in d.get("evidence_ids") or []:
                if not isinstance(eid, str) or not eid.strip():
                    continue
                eid = eid.strip()
                claimed_ids_global.add(eid)
                qk = quote_by_id.get(eid) or primary_qk
                if qk:
                    claimed_quotes_global.add(qk)
        # 组装修复输入：JD + 原文 + 脱敏文本 + 画像 + 问题清单
        payload = {
            "job": state.get("job") or {},
            "parsed_text": state.get("parsed_text") or "",
            "llm_redacted_text": state.get("llm_redacted_text") or "",
            "profile": state.get("profile") or {},
            "doc_id": state.get("resume_doc_id") or f"resume:{state.get('application_id', 'app')}",
            "resume_evidence_bundle": state.get("resume_evidence_bundle") or {},
            "misses": misses,  # 只让 LLM 针对这些问题维度从已核验目录重选 evidence_ids
            # 仅用于 handler 代码过滤（不进入 input_data / prompt），防止他维同句异 ID 被抢占
            "claimed_evidence_ids": sorted(claimed_ids_global),
            "claimed_quotes": sorted(claimed_quotes_global),
        }
        # 调 repair-evidence 技能：LLM 对问题维度重新生成评分与证据
        res = await registry.invoke("repair-evidence", payload, _ctx(deps, state, "repair_evidence"))
        if not res.ok:
            # 修复调用失败：记 flag，清空待修清单，仍送回回验（按现有证据走降级流程）
            flags.append(_skill_error_text(res, "repair_failed"))
            return {
                "dimensions": dims,
                "repair_misses": [],
                "repair_candidate_whitelist": {},
                "evidence_flags": flags,
                "phase": "repair",
                "next_action": "evidence_verify",
            }
        by_id = {str(d["id"]): d for d in dims}  # 原维度按 id 摆好，便于替换

        # P1-1 第二层防御：装配前再次按该 miss 的候选白名单 + 他维已占用 ids/quotes 过滤，
        # 即使 handler 被绕过/篡改，候选外/同句异 ID 也不能进入 state / 后续共享校验。
        def _usable(eid: str, used_ids: set[str], used_quotes: set[str]) -> bool:
            if not eid or eid in used_ids:
                return False
            qk = quote_by_id.get(eid, "")
            if qk and qk in used_quotes:
                return False
            return True

        whitelist: dict[str, list[str]] = {}
        allowed_by_id: dict[str, set[str]] = {}
        for m in misses:
            mid = str(m.get("id") or "")
            if not mid:
                continue
            candidates = [
                str(x).strip()
                for x in (m.get("candidate_evidence_ids") or [])
                if isinstance(x, str) and str(x).strip()
            ]
            # 有效候选白名单：本身候选集去掉他维已占用 ids/quotes 后的集合
            effective = [
                eid
                for eid in dict.fromkeys(candidates)
                if _usable(eid, claimed_ids_global, claimed_quotes_global)
            ]
            whitelist[mid] = effective
            allowed_by_id[mid] = set(effective)
        used_ids_now = set(claimed_ids_global)
        used_quotes_now = set(claimed_quotes_global)
        for nd in (res.data or {}).get("dimensions") or []:
            if not isinstance(nd, dict):
                continue
            nid = str(nd.get("id"))
            if nid in by_id and nid in miss_ids:
                allowed = allowed_by_id.get(nid, set())
                filtered: list[str] = []
                raw_eids = nd.get("evidence_ids") or []
                if isinstance(raw_eids, list):
                    for eid in raw_eids:
                        if not isinstance(eid, str):
                            continue
                        eid = eid.strip()
                        if (
                            eid
                            and eid in allowed
                            and eid not in filtered
                            and _usable(eid, used_ids_now, used_quotes_now)
                        ):
                            filtered.append(eid)
                if not filtered:
                    # 无合法候选：保留原 miss 维度（不装配空证据 scored 结果），
                    # 交回共享校验按既有语义降级；绝不借机影响其他维度。
                    continue
                # 多个待修维度按处理顺序累计占用，防止相互抢同一 ID / 同句引文
                for eid in filtered:
                    used_ids_now.add(eid)
                    qk = quote_by_id.get(eid, "")
                    if qk:
                        used_quotes_now.add(qk)
                patched = dict(nd)
                patched["evidence_ids"] = filtered
                # 只替换“被打回修复”的维度，其它维度不许动（防止顺手改坏已验过的证据）
                by_id[nid] = patched
        return {
            # 按原维度顺序拼回列表（替换过的用新值，其余用旧值）
            "dimensions": [by_id[k] for k in [d["id"] for d in dims]],
            "repair_misses": [],  # 清空待修清单
            "repair_candidate_whitelist": whitelist,
            "evidence_flags": flags,
            "phase": "repair",
            "next_action": "evidence_verify",  # 修完必须再次回验（重找的证据也可能是假的）
        }

    # ---------------- aggregate_score 聚合维度得分与分级节点 ----------------
    async def aggregate_score(state: ScreeningState) -> dict[str, Any]:
        # 纯代码按 11 维权重加总（含学历加分、降级处理），产出 match_report 等
        agg = _aggregate_state(deps, state, None, None)
        # 展开聚合结果，并指定下一阶段：蓝军复评
        return {**agg, "phase": "aggregate", "next_action": "blue_team_reflect"}

    # ---------------- blue_team_reflect（蓝军挑刺复核，唯一自带自环的节点，≤1 次） ----------------
    async def blue_team_reflect(state: ScreeningState) -> dict[str, Any]:
        dims = [dict(d) for d in (state.get("dimensions") or [])]  # 复制当前 11 维评分
        flags = list(state.get("evidence_flags") or [])  # 过程标记
        initial = _initial_reflection_scores(dims)  # 初评各维分数（作为“被挑刺”的基准）
        # 组装蓝军复核输入：JD + 原文 + 脱敏文本 + 画像 + 初评分数
        payload = {
            "job": state.get("job") or {},
            "parsed_text": state.get("parsed_text") or "",
            "llm_redacted_text": state.get("llm_redacted_text") or "",
            "profile": state.get("profile") or {},
            "initial": initial,  # 初评分数，蓝军对照它独立再评一次
        }
        # 调 blue-team-review 技能：另一个视角独立评分（不读初评理由，避免被带偏）
        res = await registry.invoke("blue-team-review", payload, _ctx(deps, state, "blue_team_reflect"))
        reeval_done = bool(state.get("reeval_done", False))  # 是否已经全量复评过（自环上限依据）
        if not res.ok:
            # 蓝军调用失败：记 flag。首次失败按旧语义不触发复评；若已经完成全量复评
            # （自环后第二次蓝军复核失败），必须保留 triggered/unresolved 事实，避免报告被误标为已解决。
            flags.append(_skill_error_text(res, "blue_team_failed"))
            if reeval_done and "reflection_unresolved" not in flags:
                # 复评后第二次蓝军失败：证据 flag 与报告 flag 必须同含 reflection_unresolved
                flags.append("reflection_unresolved")
            merged_state = {**state, "evidence_flags": flags}
            if reeval_done:
                rec = ReflectionResult(
                    initial=initial,
                    review={},  # 第二次蓝军复核失败：没有可用的蓝军评分
                    triggered=True,
                    resolved=False,
                    note="蓝军复评调用失败（已复评后第二次蓝军复核失败），保留复评分并标记 reflection_unresolved",
                    mean_gap=None,
                    max_dim_gap=None,
                    re_evaluated=True,
                )
                agg = _aggregate_state(deps, merged_state, dims, rec)
                return {
                    **agg,
                    "reflection": rec.model_dump(mode="json"),
                    "reflection_unresolved": True,
                    "blue_review": None,
                    "blue_note": "",
                    "blue_failed": True,  # 标记蓝军失败（报告可见）
                    "evidence_flags": flags,
                    "route_after_reflection": "hr_gate",  # 条件边：去 HR 门
                    "phase": "reflect",
                    "next_action": "hr_gate",
                }
            rec = ReflectionResult(
                initial=initial,
                review={},  # 没有蓝军评分
                triggered=False,
                resolved=True,
                note="蓝军复评调用失败，未触发分差重评（已记 flag）",
                mean_gap=None,
                max_dim_gap=None,
                re_evaluated=False,
            )
            agg = _aggregate_state(deps, merged_state, dims, rec)  # 按现有评分汇总
            return {
                **agg,
                "reflection": rec.model_dump(mode="json"),
                "reflection_unresolved": False,
                "blue_review": None,
                "blue_note": "",
                "blue_failed": True,  # 标记蓝军失败（报告可见）
                "evidence_flags": flags,
                "route_after_reflection": "hr_gate",  # 条件边：去 HR 门
                "phase": "reflect",
                "next_action": "hr_gate",
            }
        d = res.data or {}
        # 蓝军独立评分（维度id → 分数）
        review = {str(k): (float(v) if v is not None else None) for k, v in (d.get("scores") or {}).items()}
        note = str(d.get("note") or "")  # 蓝军评语
        # 计算初评与蓝军评分分差：超过阈值（>1.5）则 triggered=True，同时给出平均/最大分差
        triggered, mean_gap, max_gap = reflection_trigger(initial, review, rubric)
        if triggered and not reeval_done:
            # 分差超阈值且还没复评过：触发一次全量复评（内部重跑 match-score + 确定性回验，不新增节点）
            res2 = await registry.invoke(
                "match-score",
                {
                    "job": state.get("job") or {},
                    "parsed_text": state.get("parsed_text") or "",
                    "llm_redacted_text": state.get("llm_redacted_text") or "",
                    "profile": state.get("profile") or {},
                    "doc_id": state.get("resume_doc_id") or f"resume:{state.get('application_id', 'app')}",
                    # 蓝军复评复用 state 内已核验 bundle，绝不重抽 resume-extract
                    "resume_evidence_bundle": state.get("resume_evidence_bundle") or {},
                },
                _ctx(deps, state, "blue_team_reflect"),
            )
            if res2.ok:
                # 复评成功：取新评分，并再做一次共享确定性校验/降级（不进入 repair）
                new_dims = [dict(x) for x in (res2.data or {}).get("dimensions") or []]
                doc_id = state.get("resume_doc_id") or f"resume:{state.get('application_id', 'app')}"
                try:
                    _rules = load_dimension_rules(bundle.taxonomy)
                except ValueError:
                    _rules = {}
                new_dims = _verify_and_downgrade(
                    new_dims,
                    state.get("parsed_text") or "",
                    doc_id,
                    flags,
                    redacted_text=state.get("llm_redacted_text") or None,
                    catalog=list((state.get("resume_evidence_bundle") or {}).get("evidence_catalog") or []),
                    rules=_rules,
                    profile=dict(state.get("profile") or {}),
                )
                rec = ReflectionResult(
                    initial=initial,
                    review=review,
                    triggered=True,
                    resolved=False,
                    note=note or "分差超阈值，触发全量复评一次",
                    mean_gap=mean_gap,
                    max_dim_gap=max_gap,
                    re_evaluated=False,
                )
                return {
                    "dimensions": new_dims,  # 用复评后的维度评分替换旧评分
                    "reeval_done": True,  # 标记已复评（下次自环进来不再重跑）
                    "reflection": rec.model_dump(mode="json"),
                    "reflection_unresolved": False,
                    "blue_review": review,
                    "blue_note": note,
                    "blue_failed": False,
                    "evidence_flags": flags,
                    "match_prompt_version": res2.meta.prompt_version or state.get("match_prompt_version", ""),
                    "match_prompt_hash": res2.meta.prompt_hash or state.get("match_prompt_hash", ""),
                    "match_model": res2.meta.model or state.get("match_model", ""),
                    "route_after_reflection": "self",  # 条件边：自环回本节点一次
                    "phase": "reflect",
                    "next_action": "blue_team_reflect",
                }
            # 复评调用失败：保留当前评分，标记未解决，直接去 HR 门
            flags.append(_skill_error_text(res2, "reeval_failed"))
            if "reflection_unresolved" not in flags:
                flags.append("reflection_unresolved")
            rec = ReflectionResult(
                initial=initial,
                review=review,
                triggered=True,
                resolved=False,
                note="触发复评但 match-score 调用失败，保留当前评分并标记 reflection_unresolved",
                mean_gap=mean_gap,
                max_dim_gap=max_gap,
                re_evaluated=True,
            )
            agg = _aggregate_state(deps, {**state, "evidence_flags": flags}, dims, rec)
            return {
                **agg,
                "reflection": rec.model_dump(mode="json"),
                "reflection_unresolved": True,
                "blue_review": review,
                "blue_note": note,
                "blue_failed": False,
                "evidence_flags": flags,
                "route_after_reflection": "hr_gate",
                "phase": "reflect",
                "next_action": "hr_gate",
            }
        # 走到这：要么分差未超阈值，要么已经复评过（自环回来后）
        resolved = not triggered  # 未触发即视为已解决
        if triggered and reeval_done:
            # 复评后分差仍超阈值：不再复评（上限1次），保留复评分并标记未解决
            note = (note + "；" if note else "") + "复评后分差仍超阈值，保留复评分并标记 reflection_unresolved"
            if "reflection_unresolved" not in flags:
                flags.append("reflection_unresolved")
        rec = ReflectionResult(
            initial=initial,
            review=review,
            triggered=triggered,
            resolved=resolved,
            note=note,
            mean_gap=mean_gap,
            max_dim_gap=max_gap,
            re_evaluated=reeval_done,
        )
        agg = _aggregate_state(deps, {**state, "evidence_flags": flags}, dims, rec)  # 按最终评分汇总
        return {
            **agg,
            "reflection": rec.model_dump(mode="json"),
            "reflection_unresolved": bool(triggered and reeval_done),  # 复评后仍超阈值才为 True
            "blue_review": review,
            "blue_note": note,
            "blue_failed": False,
            "evidence_flags": flags,
            "route_after_reflection": "hr_gate",  # 去 HR 门（自环只走一次）
            "phase": "reflect",
            "next_action": "hr_gate",
        }

    # ---------------- hr_gate（HR 决策门：唯一 interrupt 处分发点，interrupt 前零业务库写入） ----------------
    async def hr_gate(state: ScreeningState) -> dict[str, Any]:
        # 申请编号 / 运行版本 / 重跑次数 / 档案编号
        app = state.get("application_id", "")
        ver = int(state.get("run_version", 1))
        rerun = int(state.get("rerun_count", 0))
        tid = state.get("thread_id") or _thread_id(app, ver)
        # 汇总阶段产出的匹配报告（总分、维度、建议等）
        report = state.get("match_report") or {}
        # HR 挂起时展示给 HR 的完整视图（评分摘要 + 可选决策 + 必填说明）
        gate_base = {
            "gate": "hr_gate",  # 门名称
            "application_id": app,
            "run_version": ver,
            "parent_run_id": state.get("parent_run_id", ""),  # 父版本（驳回重跑链）
            "thread_id": tid,
            "rerun_count": rerun,
            "resume_doc_id": state.get("resume_doc_id", ""),
            "job_id": (state.get("job") or {}).get("job_id", ""),
            "total": report.get("total"),  # 总分（核心维证据不足时为 None）
            "base_100": report.get("base_100"),  # 百分制基础分
            "score_status": report.get("score_status"),  # 评分状态（正常/证据不足等）
            "decision_suggestion": report.get("decision_suggestion"),  # 系统建议（仅供 HR 参考）
            "hard_gate": (report.get("hard_gate") or {}).get("status"),  # 硬门槛结论
            "education_bonus": report.get("education_bonus"),  # 学历加分
            "dimensions": [  # 11 维评分明细（HR 可逐维查看证据）
                {
                    "id": d.get("id"),
                    "name": d.get("name"),
                    "weight": d.get("weight"),
                    "score": d.get("score"),
                    "status": d.get("status"),
                    "gap": d.get("gap", ""),
                    "quote": d.get("quote", ""),  # 证据原文
                    "evidence_id": (d.get("span") or {}).get("evidence_id", ""),
                    "core": bool(d.get("core", True)),
                }
                for d in (report.get("dimensions") or [])
            ],
            "flags": list(report.get("flags") or []),  # 修复/降级/注入等标记
            "options": [d.value for d in HRDecision],  # 四个可选决策：通过/待定/驳回/淘汰
            "rerun_from_options": [r.value for r in RerunFrom],  # 驳回时可选的重跑起点
            "reason_required": True,  # 决策理由必填
            "phase": "hr_gate",
            "next_action": "await_hr_decision",
        }
        err: dict[str, Any] | None = None  # 上一次非法 resume 的错误（随视图回显给 HR）
        held_rounds = 0  # 待定挂起轮数
        decision: HRDecision | None = None  # HR 决策
        reason = ""  # 决策理由
        rerun_from: RerunFrom | None = None  # 驳回时的重跑起点
        decision_id = ""  # 决策幂等键
        record: HRDecisionRecord | None = None  # 决策记录（落库用）
        inserted = False  # 决策是否新插入（幂等判断）
        job_id = str((state.get("job") or {}).get("job_id") or "")
        resume_doc_id = str(state.get("resume_doc_id") or "")
        parent_run_id = str(state.get("parent_run_id") or "")
        # S2：仅 state 白名单内的 span（profile.source_spans + dims + gate）幂等落库；
        # catalog-only 证据不落库，不新增表/列（INSERT OR IGNORE 幂等）。
        async def _save_report_evidence() -> None:
            spans = _final_referenced_spans(state, report)
            if spans:
                await store.save_evidence_spans(spans)

        while True:
            # 组装的挂起视图：ok=False 时表示上一次 resume 非法，附带错误与已挂起轮数
            view = {**gate_base, "ok": err is None, "error": err, "pending_rounds": held_rounds}
            # 挂起：进程在此暂停等待 HR 决策；恢复时 raw 就是 HR 提交的决策载荷
            raw = interrupt(view)
            try:
                # 解析并校验决策：非法选项/缺 reason/非法 rerun_from 都会抛 ValueError
                decision, reason, rerun_from, explicit_id, operator = _parse_hr_decision(raw)
            except ValueError as exc:
                # 非法 resume：只回显错误并重新挂起，不写任何业务库（fail-closed）
                err = {
                    "code": "INVALID_RESUME",
                    "message": str(exc),
                    "retryable": False,
                    "ok": False,
                }
                continue
            # 决策幂等键：HR 显式给了就用，否则按申请/版本/决策内容生成
            decision_id = explicit_id or _default_decision_id(app, ver, rerun, decision, reason, rerun_from)
            # 组装决策记录（落库对象）
            record = HRDecisionRecord(
                decision_id=decision_id,
                application_id=app,
                run_version=ver,
                rerun_count=rerun,
                parent_run_id=tid,
                decision=decision,
                reason=reason,
                rerun_from=rerun_from,
                operator=operator,
            )
            if decision == HRDecision.HOLD:
                # 待定：持久化“挂起中”状态（决策 + 报告 + 运行记录 + outbox 通知），然后再次挂起
                inserted = await store.insert_hr_decision(record)  # 幂等插入决策
                await store.save_match_report(
                    app, ver, rerun, report,
                    total=report.get("total"),
                    score_status=str(report.get("score_status") or ""),
                )
                await _save_report_evidence()
                await store.upsert_run(
                    app, ver,
                    status=RunStatus.AWAITING_HR.value,  # 运行状态：等待 HR
                    rerun_count=rerun,
                    total=report.get("total"),
                    decision_suggestion=str(report.get("decision_suggestion") or ""),
                    job_id=job_id,
                    resume_doc_id=resume_doc_id,
                    parent_run_id=parent_run_id,
                    active_run_version=ver,
                )
                await store.insert_outbox(
                    event_id=f"ev:{app}:v{ver}:r{rerun}:hold:{decision_id}",  # 事件幂等键
                    application_id=app,
                    run_version=ver,
                    event_type="awaiting_hr",  # 通知类型：挂起待 HR
                    payload={
                        "decision_id": decision_id,
                        "reason": reason,
                        "status": RunStatus.AWAITING_HR.value,
                        "total": report.get("total"),
                    },
                )
                held_rounds += 1  # 挂起轮数 +1
                err = None  # 清掉旧错误
                continue  # 再次 interrupt 挂起，等 HR 后续决策
            break  # 非待定（通过/驳回/淘汰）→ 跳出循环进入分发

        assert decision is not None
        assert record is not None
        if decision == HRDecision.REJECT:
            # 驳回：旧版本封存只读，按 rerun_from 开启新版本重跑（版本链审计）
            assert rerun_from is not None  # 驳回必须指定重跑起点（解析时已校验）
            new_version = ver + 1  # 新版本号
            parent_tid = tid  # 父版本档案编号
            outbox_event_id = f"ev:{app}:v{ver}:r{rerun}:rerun:{decision_id}"
            outbox_payload = {
                "decision_id": decision_id,
                "reason": reason,
                "rerun_from": rerun_from.value,  # 重跑起点（match_draft/extract_profile）
                "new_run_version": new_version,
                "parent_run_id": parent_tid,
                "new_thread_id": _thread_id(app, new_version),  # 新版本档案编号
            }
            try:
                tp_pre = {
                    "decision_id": decision_id,
                    "decision": decision.value,
                    "reason": reason,
                    "new_run_version": new_version,
                    "parent_run_id": parent_tid,
                    "new_thread_id": outbox_payload["new_thread_id"],
                }
                # 单事务完成：旧版本置只读 + 写决策 + 创建新版本运行记录 + outbox
                tr = await store.transition_reject(
                    record=record,
                    new_version=new_version,
                    parent_thread_id=parent_tid,
                    outbox_event_id=outbox_event_id,
                    outbox_payload=outbox_payload,
                    final_payload=tp_pre,
                    report=report or None,
                    total=report.get("total"),
                    score_status=str(report.get("score_status") or ""),
                    job_id=str((state.get("job") or {}).get("job_id") or ""),
                    resume_doc_id=str(state.get("resume_doc_id") or ""),
                )
                await _save_report_evidence()
            except RunVersionConflictError as exc:
                # 并发驳回导致版本号撞车：拒绝本次操作，保留现场供排查（不会覆盖别人的版本）
                tp = {"error": str(exc), "code": "RUN_VERSION_CONFLICT", "decision_id": decision_id}
                return {
                    "hr_decision": record.model_dump(mode="json"),
                    "hr_decision_inserted": False,
                    "status": RunStatus.REJECTED_BY_HR.value,
                    "route_after_hr": "reject",  # 条件边：reject → END
                    "reject_new_version": new_version,
                    "reject_new_thread_id": _thread_id(app, new_version),
                    "reject_rerun_from": rerun_from.value,
                    "reject_existing": True,
                    "reject_outcome": "conflict",
                    "terminal_payload": tp,
                    "phase": "hr_gate",
                    "next_action": "end",
                }
            # 驳回成功：旧版本写 1 条决策反馈（按 v1 的 decision_id，操作人透传）
            await _record_screening_feedback(
                store, state, record, reason_code="HR_REJECT"
            )
            # 驳回成功：返回版本链信息，旧版本只读封存，流程结束（新版本由服务层另行启动）
            tp = {
                "decision_id": decision_id,
                "decision": decision.value,
                "reason": reason,
                "new_run_version": new_version,
                "parent_run_id": parent_tid,
                "new_thread_id": tr["new_thread_id"],
            }
            return {
                "hr_decision": record.model_dump(mode="json"),
                "hr_decision_inserted": bool(tr.get("inserted_decision")),  # 幂等：重复提交不重复插入
                "report_saved": tr.get("outcome") == "created",
                "status": RunStatus.REJECTED_BY_HR.value,
                "route_after_hr": "reject",  # 条件边：reject → END
                "reject_new_version": new_version,
                "reject_new_thread_id": tr["new_thread_id"],
                "reject_rerun_from": rerun_from.value,
                "reject_existing": tr.get("outcome") == "existing",  # 重复提交时新版本已存在
                "reject_outcome": tr.get("outcome"),
                "terminal_payload": tp,
                "phase": "hr_gate",
                "next_action": "end",
            }

        # 通过 / 淘汰：幂等写决策与报告（同一个 decision_id 重复提交不会产生新记录）
        inserted = await store.insert_hr_decision(record)
        await store.save_match_report(
            app, ver, rerun, report,
            total=report.get("total"),
            score_status=str(report.get("score_status") or ""),
        )
        await _save_report_evidence()
        # 通过 / 淘汰：写决策反馈（待定不写；幂等键由 decision_id 派生）
        await _record_screening_feedback(
            store,
            state,
            record,
            reason_code="HR_PASS" if decision == HRDecision.PASS else "HR_ELIMINATE",
        )
        # 通用返回栏目：决策记录 + 是否新插入 + 报告已保存
        base: dict[str, Any] = {
            "hr_decision": record.model_dump(mode="json"),
            "hr_decision_inserted": inserted,
            "report_saved": True,
        }

        if decision == HRDecision.PASS:
            # 通过：运行状态置为待面试（pending），随后进入出题节点
            await store.upsert_run(
                app, ver,
                status=RunStatus.PENDING.value,
                rerun_count=rerun,
                total=report.get("total"),
                decision_suggestion=str(report.get("decision_suggestion") or ""),
                job_id=job_id,
                resume_doc_id=resume_doc_id,
                parent_run_id=parent_run_id,
                active_run_version=ver,
            )
            return {
                **base,
                "status": RunStatus.PENDING.value,
                "route_after_hr": "question_gen",  # 条件边：去出题
                "phase": "hr_gate",
                "next_action": "question_gen",
            }

        # ELIMINATE：淘汰终态 → persist_and_notify 统一落库通知
        tp = {"decision_id": decision_id, "decision": decision.value, "reason": reason}
        return {
            **base,
            "status": RunStatus.REJECTED_BY_HR.value,  # 终态：HR 淘汰
            "route_after_hr": "persist_and_notify",
            "terminal_payload": tp,
            "phase": "hr_gate",
            "next_action": "persist_and_notify",
        }

    # ---------------- question_gen 生成题单节点（首轮出题 / 补轮补题共用） ----------------
    async def question_gen(state: ScreeningState) -> dict[str, Any]:
        app = state.get("application_id", "")  # 申请编号
        ver = int(state.get("run_version", 1))  # 运行版本
        round_no = int(state.get("question_round", 0))  # 出题轮次：0=首轮，≥1=补题轮
        set_id = f"qs:{app}:v{ver}"  # 题单 id（同一运行版本共用一套题单）
        ref_rag: dict[str, Any] = {}  # 本次参考检索的 RAG 后端/降级状态事实
        try:
            # 从种子题库检索参考题（围绕短板 gap），M0 不接 Milvus 也能用本地题库
            # D-RAG-03：参考检索同时返回后端/degraded 事实，随题单与终态载荷落盘并更新进程状态
            ref_res = reference_search_for_question(
                job=state.get("job") or {},
                required_gaps=list(state.get("required_gaps") or []),  # 必查短板清单
                gap_texts=dict(state.get("gap_texts") or {}),  # 短板描述
                limit=5,  # 最多 5 条参考
            )
            ref_hits = list((ref_res or {}).get("hits") or [])  # 参考题命中（仅安全字段）
            ref_rag = dict((ref_res or {}).get("rag") or {})  # 本次检索的 RAG 状态事实
            if ref_rag:
                record_rag_status(ref_rag)
        except Exception as exc:  # noqa: BLE001 - 参考命中失败不得阻塞出题
            # 题库检索失败只降级为“无参考出题”，不让整个流程崩掉
            logger.warning("question_gen 参考题库命中失败，按无参考出题: %s", redact_text(f"{type(exc).__name__}: {exc}"))
            ref_hits = []
            ref_rag = {
                "built": True,
                "backend": "local_seed",
                "fallback": True,
                "degraded": True,
                "degraded_reason": (
                    "参考检索失败，显式降级为空参考（embedding_backend=hash，reranker_backend=hash）: "
                    f"{type(exc).__name__}: {redact_text(str(exc))[:200]}"
                ),
                "embedding_backend": "hash",
                "reranker_backend": "hash",
                "reference_count": 0,
            }
            record_rag_status(ref_rag)
        # 组装出题输入：JD、原文、短板、证据、轮次、配置快照、上轮错误、参考题
        payload = {
            "job": state.get("job") or {},
            "parsed_text": state.get("parsed_text") or "",
            "llm_redacted_text": state.get("llm_redacted_text") or "",
            "required_gaps": list(state.get("required_gaps") or []),  # 必须覆盖的短板
            "gap_texts": dict(state.get("gap_texts") or {}),  # 短板描述
            "evidence_ids": list(state.get("evidence_ids") or []),  # 可引用的证据 id 白名单
            "question_round": round_no,  # 当前轮次
            "set_id": set_id,  # 题单 id
            "set_version": round_no + 1,  # 题单版本随轮次递增
            "config_snapshot": state.get("config_snapshot") or config_snapshot_dict(bundle),  # 冻结配置快照（可复现）
            "previous_errors": list(state.get("previous_errors") or []),  # 上轮校验错误（补题时要针对性修正）
            "reference_hits": ref_hits,  # 参考题
        }
        # F-07：补题轮必须把上一轮题单（题干等）交给模型，整份重出并避免套内重复；
        # round 0 不携带任何旧题单，避免空/旧上下文污染首轮。
        if round_no > 0:
            previous_qs = dict(state.get("previous_question_set") or {})
            payload["previous_questions"] = [
                {
                    "id": q.get("id"),
                    "question": q.get("question"),
                    "category": q.get("category"),
                    "difficulty": q.get("difficulty"),
                    "target_gaps": list(q.get("target_gaps") or []),
                }
                for q in (previous_qs.get("questions") or [])
                if isinstance(q, dict)
            ]
            payload["previous_question_set"] = {
                "id": previous_qs.get("id") or set_id,
                "version": previous_qs.get("version") or round_no,
                "hash": previous_qs.get("hash") or "",
                "questions": list(previous_qs.get("questions") or []),
            }
        # 首轮用 question-gen 出整套题；补轮用 supplement-questions 针对错误补题
        skill_name = "question-gen" if round_no == 0 else "supplement-questions"
        res = await registry.invoke(skill_name, payload, _ctx(deps, state, "question_gen"))
        if not res.ok:
            # 出题失败：题单置空并记录错误，仍送去校验节点（由它决定补题或终止）
            err = _skill_error_text(res, "question_gen_failed")
            return {
                "question_set": None,
                "rag_status": ref_rag,
                "validation_errors": [err],
                "previous_errors": [err],
                "phase": "question_gen",
                "next_action": "question_validate",
            }
        # 正常路径：题单写回工单，下一步进入题单校验
        return {
            "question_set": (res.data or {}).get("question_set"),  # 生成的题单（≥10 题为目标）
            "rag_status": ref_rag,
            "validation_errors": [],
            "previous_errors": [],
            "error": None,
            "phase": "question_gen",
            "next_action": "question_validate",
        }

    # ---------------- question_validate 校验题单节点（题数/短板覆盖/证据白名单） ----------------
    async def question_validate(state: ScreeningState) -> dict[str, Any]:
        app = state.get("application_id", "")  # 申请编号
        ver = int(state.get("run_version", 1))  # 运行版本
        round_no = int(state.get("question_round", 0))  # 当前轮次
        max_round = int(bundle.questions.get("supplement_rounds_max", 2))  # 补题上限（默认 2 轮）
        qs_raw = state.get("question_set")  # 上一节点生成的题单（可能为 None）
        job = JobSpec.model_validate(state.get("job") or {})  # JD 强类型校验
        if not qs_raw:
            # 题单生成失败（None）：有剩余补题轮次就补，否则按“不合格”终止
            errors = list(state.get("validation_errors") or ["题单生成失败"])
            errors = [redact_text(x) for x in errors]  # 错误信息脱敏（防回显简历/密钥）
            if round_no < max_round:
                # 还有补题机会：去补题节点（保留上一轮题单供整份重出，不因本轮生成失败被清空）
                return {
                    "validation_errors": errors,
                    "question_set": None,
                    "previous_question_set": state.get("previous_question_set"),
                    "route_after_validate": "supplement",
                    "phase": "question_validate",
                    "next_action": "question_supplement",
                }
            # 补题轮次用尽仍无题单：标记不合格，走终态落库
            tp = {
                "question_set_id": f"qs:{app}:v{ver}",
                "question_set_hash": "",
                "question_round": round_no,
                "errors": errors,
                "status": RunStatus.UNQUALIFIED.value,
            }
            return {
                "validation_errors": errors,
                "previous_errors": errors,
                "status": RunStatus.UNQUALIFIED.value,  # 终态：题单不合格
                "terminal_payload": tp,
                "route_after_validate": "persist",
                "phase": "question_validate",
                "next_action": "persist_and_notify",
            }
        # 题单存在：先做强类型校验，再做业务规则校验（题数、must-have 覆盖、证据 id 白名单等）
        qs = QuestionSet.model_validate(qs_raw)
        # D-RAG-03：把本次出题参考检索的 RAG 状态事实带入题单（不参与内容 hash 计算）
        rag_status = dict(state.get("rag_status") or qs.rag_status or {})
        if rag_status:
            qs.rag_status = rag_status
        # F-07 F3：补题轮把上一轮题单题干传给 validator，代码层拦截“原样照抄旧题”；
        # round 0 不传旧题单，首轮不受跨轮判重约束。
        prev_stems: list[str] = []
        if round_no > 0:
            prev_stems = [
                str(q.get("question") or "")
                for q in ((state.get("previous_question_set") or {}).get("questions") or [])
                if isinstance(q, dict) and str(q.get("question") or "").strip()
            ]
        result = validate_question_set(
            qs,
            job,
            _validator_cfg(bundle),  # 校验规则配置（最少题数、覆盖要求等）
            required_gaps=state.get("required_gaps") or [],  # 必须覆盖的短板
            known_evidence_ids=set(state.get("evidence_ids") or []),  # 允许引用的证据 id 白名单
            previous_questions=prev_stems,
        )
        if result.passed:
            # 校验通过：去锁版节点（锁版后题单只读，进入终态）
            return {
                "validation_errors": [],
                "previous_errors": [],
                "question_set": qs.model_dump(mode="json", by_alias=True),
                "route_after_validate": "lock",
                "phase": "question_validate",
                "next_action": "lock_question_set",
            }
        errors = list(result.errors)  # 校验未通过的具体原因
        if round_no < max_round:
            # 还有补题机会：本轮题单保存到 previous_question_set 供整份重出，带错误去补题
            return {
                "validation_errors": errors,
                "question_set": None,
                "previous_question_set": qs.model_dump(mode="json", by_alias=True),
                "route_after_validate": "supplement",
                "phase": "question_validate",
                "next_action": "question_supplement",
            }
        # 补题轮次用尽仍不达标：题单标记不合格、算 hash、落库留存，走终态
        qs.status = QuestionSetStatus.UNQUALIFIED
        qs.hash = compute_question_set_hash(qs)
        dump = qs.model_dump(mode="json", by_alias=True)
        try:
            await store.save_question_set(app, ver, dump)  # 不合格题单也留存（审计）
        except QuestionSetImmutableError as exc:
            errors.append(f"持久化题单失败: {exc}")  # 已锁版题单不可覆盖，记录错误
        tp = {
            "question_set_id": qs.id,
            "question_set_hash": qs.hash,
            "question_round": round_no,
            "errors": errors,
            "status": RunStatus.UNQUALIFIED.value,
        }
        return {
            "validation_errors": errors,
            "previous_errors": errors,
            "question_set": dump,
            "status": RunStatus.UNQUALIFIED.value,
            "terminal_payload": tp,
            "route_after_validate": "persist",
            "phase": "question_validate",
            "next_action": "persist_and_notify",
        }

    # ---------------- question_supplement（辅助：补题轮次 +1，带上轮错误回炉） ----------------
    async def question_supplement(state: ScreeningState) -> dict[str, Any]:
        round_no = int(state.get("question_round", 0))  # 当前轮次
        errors = list(state.get("validation_errors") or [])  # 上轮校验失败原因
        return {
            "question_round": round_no + 1,  # 轮次 +1（补题上限由配置控制）
            "previous_errors": errors,  # 把错误传给下一轮出题，便于针对性修正
            "validation_errors": [],  # 清空当前错误清单
            "question_set": None,  # 清空旧题单，等重新生成
            "phase": "question_supplement",
            "next_action": "question_gen",  # 回到出题节点（这次走 supplement-questions 技能）
        }

    # ---------------- lock_question_set 题单锁版节点（校验通过后锁版，之后只读） ----------------
    async def lock_question_set(state: ScreeningState) -> dict[str, Any]:
        app = state.get("application_id", "")  # 申请编号
        ver = int(state.get("run_version", 1))  # 运行版本
        round_no = int(state.get("question_round", 0))  # 最终出题轮次
        report = state.get("match_report") or {}  # 匹配报告（结案摘要要用）
        qs = QuestionSet.model_validate(state.get("question_set") or {})  # 题单强类型校验
        # D-RAG-03：锁版题单保留并固化 RAG 状态事实
        rag_status = dict(state.get("rag_status") or qs.rag_status or {})
        if rag_status:
            qs.rag_status = rag_status
        qs.status = QuestionSetStatus.LOCKED  # 状态置为已锁版（之后不可再改）
        qs.hash = compute_question_set_hash(qs)  # 计算题单内容 hash（审计/复现用）
        dump = qs.model_dump(mode="json", by_alias=True)  # 序列化为可落库 dict
        try:
            await store.save_question_set(app, ver, dump)  # 题单落库（锁版后重复保存会冲突）
        except QuestionSetImmutableError as exc:
            # 已锁版题单被再次修改/覆盖 → 明确报错，不静默覆盖
            err = f"题单锁版冲突: {exc}"
            return {
                "status": RunStatus.ERROR.value,
                "error": err,
                "terminal_payload": {"error": err},
                "phase": "question_gen",
                "next_action": "persist_and_notify",
            }
        # 组装结案摘要：题单 id/hash/版本 + 评分摘要 + 完成状态
        payload = {
            "question_set_id": qs.id,
            "question_set_hash": qs.hash,
            "version": qs.version,
            "question_round": round_no,
            "total": report.get("total"),
            "score_status": report.get("score_status"),
            "decision_suggestion": report.get("decision_suggestion"),
            "status": RunStatus.COMPLETED.value,
            "rag_status": qs.rag_status,
        }
        # 整条筛选流程完成，去统一终态出口落库通知
        return {
            "status": RunStatus.COMPLETED.value,  # 终态：完成
            "question_set": dump,
            "terminal_payload": payload,
            "phase": "question_gen",
            "next_action": "persist_and_notify",
        }

    # ---------------- persist_and_notify（唯一统一终态出口：所有结束路径都经这里落库） ----------------
    async def persist_and_notify(state: ScreeningState) -> dict[str, Any]:
        app = state.get("application_id", "")  # 申请编号
        ver = int(state.get("run_version", 1))  # 运行版本
        rerun = int(state.get("rerun_count", 0))  # 重跑次数
        # 终态状态（completed/rejected_hard_gate/needs_manual_education/unqualified/error 等）
        status = str(state.get("status") or RunStatus.ERROR.value)
        tp = dict(state.get("terminal_payload") or {})  # 上游节点准备好的结案载荷
        report = state.get("match_report") or {}  # 匹配报告（可能没有，如硬门槛淘汰）
        qs = state.get("question_set") or {}  # 题单（可能没有）
        # D-RAG-03：有 RAG 状态事实时写入终态载荷（结案摘要/审计可复核）
        rag_status = state.get("rag_status") or qs.get("rag_status")
        if rag_status and "rag_status" not in tp:
            tp["rag_status"] = dict(rag_status)
        qs_id = ""
        if status in (RunStatus.COMPLETED.value, RunStatus.UNQUALIFIED.value):
            # 完成/不合格终态需要关联题单 id（其它终态没有题单）
            qs_id = str(qs.get("id") or tp.get("question_set_id") or "")
        # 幂等 upsert 运行记录：终态 + 关联信息 + 结案载荷
        await store.upsert_run(
            app, ver,
            status=status,
            job_id=str((state.get("job") or {}).get("job_id") or ""),
            resume_doc_id=str(state.get("resume_doc_id") or ""),
            parent_run_id=str(state.get("parent_run_id") or ""),
            active_run_version=ver,
            rerun_count=rerun,
            question_round=int(state.get("question_round", 0)),
            current_question_set_id=qs_id if qs_id else None,
            total=report.get("total") if report else None,
            decision_suggestion=str(report.get("decision_suggestion") or "") if report else None,
            final_payload=tp,
        )
        payload = {**tp, "status": status}  # 通知载荷：结案信息 + 终态
        # 写 outbox（事件 id 含终态，天然幂等：同一运行同一终态只会有一条最终通知）
        await store.insert_outbox(
            event_id=f"ev:{app}:v{ver}:r{rerun}:final:{status}",
            application_id=app,
            run_version=ver,
            event_type=f"final_{status}",  # 通知类型：最终结案
            payload=payload,
        )
        # 流程结束（固定边 → END），phase 标记为 done
        return {
            "status": status,
            "terminal_payload": payload,
            "phase": "done",
            "next_action": "persist_and_notify",
        }

    # 节点注册表：图里的工位名 → 上面定义的节点函数
    # build_screening_graph 按 SCENE1_NODE_NAMES 名单，把这里的函数逐个 add_node 钉到图上
    return {
        "ingest_parse": ingest_parse,  # ① 收料：解析简历入库
        "extract_profile": extract_profile,  # ② 提取：LLM 出画像 + 代码回验
        "hard_filter": hard_filter_node,  # ③ 硬门槛：纯代码学历三路判断
        "rejected_hard_gate": rejected_hard_gate,  # 辅助：学历淘汰结案
        "needs_manual_education": needs_manual_education,  # 辅助：缺学历转人工结案
        "match_draft": match_draft,  # ④ 初评：LLM 按 11 维打分附证据
        "evidence_verify": evidence_verify,  # ⑤ 回验：纯代码查证据，必要时修复/降级
        "repair_evidence": repair_evidence,  # 辅助：打回让 LLM 重找证据（≤1 次）
        "aggregate_score": aggregate_score,  # ⑥ 汇总：权重加总得出报告
        "blue_team_reflect": blue_team_reflect,  # ⑦ 蓝军：分差复核，自环 ≤1 次
        "hr_gate": hr_gate,  # ⑧ HR 门：interrupt 挂起，四选项分发
        "question_gen": question_gen,  # ⑨ 出题：首轮出题 / 补轮补题
        "question_validate": question_validate,  # ⑩ 校验：题数/短板覆盖/证据白名单
        "question_supplement": question_supplement,  # 辅助：补题轮次 +1（≤2 轮）
        "lock_question_set": lock_question_set,  # ⑪ 锁版：题单定版只读
        "persist_and_notify": persist_and_notify,  # ⑫ 终态：统一落库 + outbox 通知
    }


# --------------------------------------------------------------------------- #
# 路由函数（确定性）
# --------------------------------------------------------------------------- #
def _after_ingest(state: ScreeningState) -> str:
    if state.get("rerun_from") == "match_draft" and (state.get("parsed_text") or "").strip():
        return "match_draft"
    if state.get("status") == RunStatus.ERROR.value or not (state.get("parsed_text") or "").strip():
        return "persist_and_notify"
    return "extract_profile"


def _after_extract(state: ScreeningState) -> str:
    if state.get("status") == RunStatus.ERROR.value or not state.get("profile"):
        return "persist_and_notify"
    return "hard_filter"


def _after_hard_filter(state: ScreeningState) -> str:
    gate = state.get("hard_gate") or {}
    status = gate.get("status")
    if status == HardGateStatus.PASSED.value:
        return "match_draft"
    if status == HardGateStatus.REJECTED.value:
        return "rejected_hard_gate"
    return "needs_manual_education"


def _after_match(state: ScreeningState) -> str:
    if state.get("status") == RunStatus.ERROR.value or state.get("dimensions") is None:
        return "persist_and_notify"
    return "evidence_verify"


def _after_evidence_verify(state: ScreeningState) -> str:
    if state.get("repair_misses"):
        return "repair_evidence"
    return "aggregate_score"


def _after_blue_team_reflect(state: ScreeningState) -> str:
    return "blue_team_reflect" if state.get("route_after_reflection") == "self" else "hr_gate"


def _after_hr_gate(state: ScreeningState) -> str:
    route = state.get("route_after_hr") or "persist_and_notify"
    if route in ("hold", "question_gen", "persist_and_notify", "reject"):
        return route
    return "persist_and_notify"


def _after_validate(state: ScreeningState) -> str:
    route = state.get("route_after_validate") or "persist"
    if route == "lock":
        return "lock_question_set"
    if route == "supplement":
        return "question_supplement"
    return "persist_and_notify"


# --------------------------------------------------------------------------- #
# 组装 StateGraph
# --------------------------------------------------------------------------- #
def build_screening_graph(deps: EngineDeps):
    """构建场景一图（16 节点 + 冻结条件边；checkpointer 由 service 注入 AsyncSqliteSaver）。"""
    nodes = _make_nodes(deps)
    builder: StateGraph = StateGraph(ScreeningState)
    provider_mode = str(getattr(deps.provider.mode, "value", deps.provider.mode) or "")
    for name in SCENE1_NODE_NAMES:
        # 每个节点统一包一层 step_runs 审计记录器（幂等 upsert，异常如实记录后继续抛出）；
        # H2：确定性节点默认沿用当前 provider 模式，真实模式不混入 mock。
        builder.add_node(
            name,
            wrap_node_with_recorder(
                name, nodes[name], store=deps.store, default_mode=provider_mode
            ),
        )

    builder.add_edge(START, "ingest_parse")
    builder.add_conditional_edges(
        "ingest_parse", _after_ingest,
        {
            "extract_profile": "extract_profile",
            "match_draft": "match_draft",
            "persist_and_notify": "persist_and_notify",
        },
    )
    builder.add_conditional_edges(
        "extract_profile", _after_extract,
        {"hard_filter": "hard_filter", "persist_and_notify": "persist_and_notify"},
    )
    builder.add_conditional_edges(
        "hard_filter", _after_hard_filter,
        {
            "match_draft": "match_draft",
            "rejected_hard_gate": "rejected_hard_gate",
            "needs_manual_education": "needs_manual_education",
        },
    )
    builder.add_edge("rejected_hard_gate", "persist_and_notify")
    builder.add_edge("needs_manual_education", "persist_and_notify")
    builder.add_conditional_edges(
        "match_draft", _after_match,
        {"evidence_verify": "evidence_verify", "persist_and_notify": "persist_and_notify"},
    )
    builder.add_conditional_edges(
        "evidence_verify", _after_evidence_verify,
        {"repair_evidence": "repair_evidence", "aggregate_score": "aggregate_score"},
    )
    builder.add_edge("repair_evidence", "evidence_verify")
    builder.add_edge("aggregate_score", "blue_team_reflect")
    builder.add_conditional_edges(
        "blue_team_reflect", _after_blue_team_reflect,
        {"blue_team_reflect": "blue_team_reflect", "hr_gate": "hr_gate"},
    )
    builder.add_conditional_edges(
        "hr_gate", _after_hr_gate,
        {
            "hold": "hr_gate",
            "question_gen": "question_gen",
            "persist_and_notify": "persist_and_notify",
            "reject": END,
        },
    )
    builder.add_edge("question_gen", "question_validate")
    builder.add_conditional_edges(
        "question_validate", _after_validate,
        {
            "lock_question_set": "lock_question_set",
            "question_supplement": "question_supplement",
            "persist_and_notify": "persist_and_notify",
        },
    )
    builder.add_edge("question_supplement", "question_gen")
    builder.add_edge("lock_question_set", "persist_and_notify")
    builder.add_edge("persist_and_notify", END)
    return builder
