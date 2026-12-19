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
from app.providers.llm import LLMProvider
from app.services.knowledge import reference_hits_for_question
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


def _parse_hr_decision(raw: Any) -> tuple[HRDecision, str, RerunFrom | None, str | None]:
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
    return decision, reason, rerun_from, decision_id


def _verify_and_downgrade(
    dims: list[dict[str, Any]],
    parsed_text: str,
    doc_id: str,
    flags: list[str],
    redacted_text: str | None = None,
) -> list[dict[str, Any]]:
    """把未命中/空 quote 的维度按 core 属性降级（核心维不给分，可选维强制 0 分空引用）。

    ``redacted_text`` 为等长脱敏视图：LLM 引用的带掩码片段先在该视图定位、再切回原文。
    """
    for d in dims:
        status = d.get("status")
        quote = str(d.get("quote") or "")
        if status == "scored":
            span = (
                verify_evidence(
                    parsed_text, quote, doc_id, field=f"dim:{d['id']}", redacted_text=redacted_text
                )
                if quote.strip()
                else None
            )
            if span is not None:
                d["span"] = span.model_dump(mode="json")
                d["quote"] = span.quote
            else:
                if bool(d.get("core", True)):
                    d["status"] = "insufficient_evidence"
                    d["score"] = None
                    d["quote"] = ""
                    d["gap"] = d.get("gap") or "证据回验未通过：原文无法逐字定位，核心维不按 0 分计"
                else:
                    d["status"] = "optional_missing"
                    d["score"] = 0.0
                    d["quote"] = ""
                    d["gap"] = ""
                d["span"] = None
                flags.append(f"evidence_downgraded:{d['id']}")
        else:
            d["span"] = None
            d["quote"] = ""
    return dims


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
    store = deps.store
    bundle = deps.bundle
    registry = deps.registry
    rubric = bundle.rubric

    # ---------------- ingest_parse 文档解析入库节点 ----------------
    async def ingest_parse(state: ScreeningState) -> dict[str, Any]:
        app = state.get("application_id", "")
        ver = int(state.get("run_version", 1))
        tid = state.get("thread_id") or _thread_id(app, ver)
        base = {"thread_id": tid, "phase": "parse", "next_action": "ingest_parse"}
        rf = state.get("rerun_from")
        if rf in ("match_draft", "extract_profile") and (state.get("parsed_text") or "").strip():
            return {
                **base,
                "parsed": state.get("parsed"),
                "parsed_text": state.get("parsed_text") or "",
                "llm_redacted_text": state.get("llm_redacted_text") or "",
                "injection_hits": list(state.get("injection_hits") or []),
                "error": None,
            }
        payload: dict[str, Any] = {
            "kind": "resume",
            "doc_id": state.get("resume_doc_id") or f"resume:{app}",
        }
        if state.get("resume_path"):
            payload["path"] = state["resume_path"]
        else:
            payload["text"] = state.get("resume_text") or ""
        res = await registry.invoke("ingest-parse", payload, _ctx(deps, state, "ingest_parse"))
        if not res.ok:
            err = _skill_error_text(res, "ingest_failed")
            return {
                **base,
                "status": RunStatus.ERROR.value,
                "error": err,
                "parsed": None,
                "parsed_text": "",
                "llm_redacted_text": "",
                "terminal_payload": {"error": err},
            }
        d = res.data or {}
        hits = [str(h) for h in (d.get("injection_hits") or [])]
        parsed_text = str(d.get("parsed_text") or "")
        if d.get("status") != ParseStatus.PARSED.value or not parsed_text.strip():
            err = f"简历解析失败: status={d.get('status')}"
            return {
                **base,
                "status": RunStatus.ERROR.value,
                "error": err,
                "parsed": d.get("parsed_document"),
                "parsed_text": parsed_text,
                "llm_redacted_text": str(d.get("llm_redacted_text") or ""),
                "injection_hits": hits,
                "terminal_payload": {"error": err},
            }
        return {
            **base,
            "parsed": d.get("parsed_document"),
            "parsed_text": parsed_text,
            "llm_redacted_text": str(d.get("llm_redacted_text") or ""),
            "injection_hits": hits,
            "error": None,
        }

    # ---------------- extract_profile 候选人画像抽取节点 ----------------
    async def extract_profile(state: ScreeningState) -> dict[str, Any]:
        payload = {
            "parsed_text": state.get("parsed_text") or "",
            "llm_redacted_text": state.get("llm_redacted_text") or "",
            "doc_id": state.get("resume_doc_id") or f"resume:{state.get('application_id', 'app')}",
            "injection_hits": list(state.get("injection_hits") or []),
        }
        res = await registry.invoke("extract-profile", payload, _ctx(deps, state, "extract_profile"))
        if not res.ok:
            err = _skill_error_text(res, "extract_failed")
            return {
                "status": RunStatus.ERROR.value,
                "error": err,
                "profile": None,
                "terminal_payload": {"error": err},
                "phase": "extract",
                "next_action": "extract_profile",
            }
        d = res.data or {}
        hits = list(dict.fromkeys([*(state.get("injection_hits") or []), *(d.get("injection_hits") or [])]))
        return {
            "profile": d.get("profile"),
            "unverified_fields": list(d.get("unverified_fields") or []),
            "injection_hits": hits,
            "error": None,
            "phase": "extract",
            "next_action": "hard_filter",
        }

    # ---------------- hard_filter（确定性） ----------------
    async def hard_filter_node(state: ScreeningState) -> dict[str, Any]:
        profile = CandidateProfile.model_validate(state.get("profile") or {})
        job = JobSpec.model_validate(state.get("job") or {})
        gate = hard_filter(profile, job)
        if gate.status != HardGateStatus.PASSED:
            return {
                "hard_gate": gate.model_dump(mode="json"),
                "bonus": None,
                "phase": "filter",
                "next_action": gate.status.value,
            }
        bonus = education_bonus(profile, rubric)
        return {
            "hard_gate": gate.model_dump(mode="json"),
            "bonus": bonus.model_dump(mode="json"),
            "phase": "filter",
            "next_action": "match_draft",
        }

    # ---------------- rejected_hard_gate（辅助） ----------------
    async def rejected_hard_gate(state: ScreeningState) -> dict[str, Any]:
        gate = state.get("hard_gate") or {}
        tp = {
            "stage": "hard_gate",
            "hard_gate": gate,
            "reason": gate.get("reason", ""),
            "required": gate.get("required", ""),
            "actual": gate.get("actual", ""),
        }
        return {
            "status": RunStatus.REJECTED_HARD_GATE.value,
            "terminal_payload": tp,
            "phase": "hard_gate",
            "next_action": "persist_and_notify",
        }

    # ---------------- needs_manual_education（辅助） ----------------
    async def needs_manual_education(state: ScreeningState) -> dict[str, Any]:
        gate = state.get("hard_gate") or {}
        tp = {
            "stage": "hard_gate",
            "hard_gate": gate,
            "reason": gate.get("reason", ""),
            "required": gate.get("required", ""),
            "actual": gate.get("actual", ""),
        }
        return {
            "status": RunStatus.NEEDS_MANUAL_EDUCATION.value,
            "terminal_payload": tp,
            "phase": "hard_gate",
            "next_action": "persist_and_notify",
        }

    # ---------------- match_draft 草拟 11 维匹配评分节点 ----------------
    async def match_draft(state: ScreeningState) -> dict[str, Any]:
        payload = {
            "job": state.get("job") or {},
            "parsed_text": state.get("parsed_text") or "",
            "llm_redacted_text": state.get("llm_redacted_text") or "",
            "profile": state.get("profile") or {},
        }
        res = await registry.invoke("match-score", payload, _ctx(deps, state, "match_draft"))
        if not res.ok:
            err = _skill_error_text(res, "match_failed")
            return {
                "status": RunStatus.ERROR.value,
                "error": err,
                "dimensions": None,
                "terminal_payload": {"error": err},
                "phase": "match",
                "next_action": "match_draft",
            }
        dims = list((res.data or {}).get("dimensions") or [])
        return {
            "dimensions": dims,
            "repair_attempts": 0,
            "repair_misses": [],
            "match_prompt_version": res.meta.prompt_version,
            "match_model": res.meta.model,
            "error": None,
            "phase": "match",
            "next_action": "evidence_verify",
        }

    # ---------------- evidence_verify（确定性回验 + 有界降级） ----------------
    async def evidence_verify(state: ScreeningState) -> dict[str, Any]:
        parsed_text = state.get("parsed_text") or ""
        redacted_text = state.get("llm_redacted_text") or ""
        doc_id = state.get("resume_doc_id") or f"resume:{state.get('application_id', 'app')}"
        dims = [dict(d) for d in (state.get("dimensions") or [])]
        flags = list(state.get("evidence_flags") or [])
        misses: list[dict[str, Any]] = []
        for d in dims:
            status = d.get("status")
            quote = str(d.get("quote") or "")
            if status == "scored":
                span = (
                    verify_evidence(
                        parsed_text,
                        quote,
                        doc_id,
                        field=f"dim:{d['id']}",
                        redacted_text=redacted_text or None,
                    )
                    if quote.strip()
                    else None
                )
                if span is not None:
                    d["span"] = span.model_dump(mode="json")
                    d["quote"] = span.quote
                else:
                    d["span"] = None
                    misses.append(
                        {
                            "id": d["id"],
                            "score": d.get("score"),
                            "gap": d.get("gap", ""),
                            "reason": "quote 无法在 parsed_text 原文中逐字定位"
                            if quote.strip()
                            else "scored 但 quote 为空",
                        }
                    )
            else:
                # insufficient_evidence / optional_missing 不附证据引用（空引用不得给分）
                d["span"] = None
                d["quote"] = ""
        if misses:
            attempts = int(state.get("repair_attempts", 0))
            limit = _repair_limit(bundle)
            if attempts < limit:
                flags.append(f"evidence_repair_started:{','.join(str(m['id']) for m in misses)}")
                return {
                    "dimensions": dims,
                    "repair_misses": misses,
                    "repair_attempts": attempts + 1,
                    "evidence_flags": flags,
                    "phase": "verify",
                    "next_action": "repair_evidence",
                }
            # 修复上限用尽（或配置为 0）→ 按 core 属性降级：核心维不给分；可选维强制 0 分
            miss_ids = {str(m["id"]) for m in misses}
            for d in dims:
                if str(d["id"]) not in miss_ids:
                    continue
                if bool(d.get("core", True)):
                    d["status"] = "insufficient_evidence"
                    d["score"] = None
                    d["quote"] = ""
                    d["gap"] = d.get("gap") or "证据回验未通过：原文无法逐字定位，核心维不按 0 分计"
                else:
                    d["status"] = "optional_missing"
                    d["score"] = 0.0
                    d["quote"] = ""
                    d["gap"] = ""
                d["span"] = None
                flags.append(f"evidence_downgraded:{d['id']}")
            return {
                "dimensions": dims,
                "repair_misses": [],
                "evidence_flags": flags,
                "phase": "verify",
                "next_action": "aggregate_score",
            }
        return {
            "dimensions": dims,
            "repair_misses": [],
            "evidence_flags": flags,
            "phase": "verify",
            "next_action": "aggregate_score",
        }

    # ---------------- repair_evidence（辅助） ----------------
    async def repair_evidence(state: ScreeningState) -> dict[str, Any]:
        misses = list(state.get("repair_misses") or [])
        payload = {
            "job": state.get("job") or {},
            "parsed_text": state.get("parsed_text") or "",
            "llm_redacted_text": state.get("llm_redacted_text") or "",
            "profile": state.get("profile") or {},
            "misses": misses,
        }
        res = await registry.invoke("repair-evidence", payload, _ctx(deps, state, "repair_evidence"))
        dims = [dict(d) for d in (state.get("dimensions") or [])]
        flags = list(state.get("evidence_flags") or [])
        if not res.ok:
            flags.append(_skill_error_text(res, "repair_failed"))
            return {
                "dimensions": dims,
                "repair_misses": [],
                "evidence_flags": flags,
                "phase": "repair",
                "next_action": "evidence_verify",
            }
        by_id = {str(d["id"]): d for d in dims}
        miss_ids = {str(m.get("id")) for m in misses}
        for nd in (res.data or {}).get("dimensions") or []:
            nid = str(nd.get("id"))
            if nid in by_id and nid in miss_ids:
                by_id[nid] = dict(nd)
        return {
            "dimensions": [by_id[k] for k in [d["id"] for d in dims]],
            "repair_misses": [],
            "evidence_flags": flags,
            "phase": "repair",
            "next_action": "evidence_verify",
        }

    # ---------------- aggregate_score 聚合维度得分与分级节点 ----------------
    async def aggregate_score(state: ScreeningState) -> dict[str, Any]:
        agg = _aggregate_state(deps, state, None, None)
        return {**agg, "phase": "aggregate", "next_action": "blue_team_reflect"}

    # ---------------- blue_team_reflect（唯一自带自环的节点，≤1 次） ----------------
    async def blue_team_reflect(state: ScreeningState) -> dict[str, Any]:
        dims = [dict(d) for d in (state.get("dimensions") or [])]
        flags = list(state.get("evidence_flags") or [])
        initial = _initial_reflection_scores(dims)
        payload = {
            "job": state.get("job") or {},
            "parsed_text": state.get("parsed_text") or "",
            "llm_redacted_text": state.get("llm_redacted_text") or "",
            "profile": state.get("profile") or {},
            "initial": initial,
        }
        res = await registry.invoke("blue-team-review", payload, _ctx(deps, state, "blue_team_reflect"))
        reeval_done = bool(state.get("reeval_done", False))
        if not res.ok:
            flags.append(_skill_error_text(res, "blue_team_failed"))
            rec = ReflectionResult(
                initial=initial,
                review={},
                triggered=False,
                resolved=True,
                note="蓝军复评调用失败，未触发分差重评（已记 flag）",
                mean_gap=None,
                max_dim_gap=None,
                re_evaluated=reeval_done,
            )
            agg = _aggregate_state(deps, state, dims, rec)
            return {
                **agg,
                "reflection": rec.model_dump(mode="json"),
                "reflection_unresolved": False,
                "blue_review": None,
                "blue_note": "",
                "blue_failed": True,
                "evidence_flags": flags,
                "route_after_reflection": "hr_gate",
                "phase": "reflect",
                "next_action": "hr_gate",
            }
        d = res.data or {}
        review = {str(k): (float(v) if v is not None else None) for k, v in (d.get("scores") or {}).items()}
        note = str(d.get("note") or "")
        triggered, mean_gap, max_gap = reflection_trigger(initial, review, rubric)
        if triggered and not reeval_done:
            # 触发一次全量复评：内部重跑 match-score + 确定性回验降级（不新增节点），然后自环一次
            res2 = await registry.invoke(
                "match-score",
                {
                    "job": state.get("job") or {},
                    "parsed_text": state.get("parsed_text") or "",
                    "llm_redacted_text": state.get("llm_redacted_text") or "",
                    "profile": state.get("profile") or {},
                },
                _ctx(deps, state, "blue_team_reflect"),
            )
            if res2.ok:
                new_dims = [dict(x) for x in (res2.data or {}).get("dimensions") or []]
                doc_id = state.get("resume_doc_id") or f"resume:{state.get('application_id', 'app')}"
                new_dims = _verify_and_downgrade(
                    new_dims,
                    state.get("parsed_text") or "",
                    doc_id,
                    flags,
                    redacted_text=state.get("llm_redacted_text") or None,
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
                    "dimensions": new_dims,
                    "reeval_done": True,
                    "reflection": rec.model_dump(mode="json"),
                    "reflection_unresolved": False,
                    "blue_review": review,
                    "blue_note": note,
                    "blue_failed": False,
                    "evidence_flags": flags,
                    "match_prompt_version": res2.meta.prompt_version or state.get("match_prompt_version", ""),
                    "match_model": res2.meta.model or state.get("match_model", ""),
                    "route_after_reflection": "self",
                    "phase": "reflect",
                    "next_action": "blue_team_reflect",
                }
            flags.append(_skill_error_text(res2, "reeval_failed"))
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
            agg = _aggregate_state(deps, state, dims, rec)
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
        resolved = not triggered
        if triggered and reeval_done:
            note = (note + "；" if note else "") + "复评后分差仍超阈值，保留复评分并标记 reflection_unresolved"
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
        agg = _aggregate_state(deps, state, dims, rec)
        return {
            **agg,
            "reflection": rec.model_dump(mode="json"),
            "reflection_unresolved": bool(triggered and reeval_done),
            "blue_review": review,
            "blue_note": note,
            "blue_failed": False,
            "evidence_flags": flags,
            "route_after_reflection": "hr_gate",
            "phase": "reflect",
            "next_action": "hr_gate",
        }

    # ---------------- hr_gate（唯一 interrupt 处分发点，interrupt 前零业务库写入） ----------------
    async def hr_gate(state: ScreeningState) -> dict[str, Any]:
        app = state.get("application_id", "")
        ver = int(state.get("run_version", 1))
        rerun = int(state.get("rerun_count", 0))
        tid = state.get("thread_id") or _thread_id(app, ver)
        report = state.get("match_report") or {}
        gate_base = {
            "gate": "hr_gate",
            "application_id": app,
            "run_version": ver,
            "parent_run_id": state.get("parent_run_id", ""),
            "thread_id": tid,
            "rerun_count": rerun,
            "resume_doc_id": state.get("resume_doc_id", ""),
            "job_id": (state.get("job") or {}).get("job_id", ""),
            "total": report.get("total"),
            "base_100": report.get("base_100"),
            "score_status": report.get("score_status"),
            "decision_suggestion": report.get("decision_suggestion"),
            "hard_gate": (report.get("hard_gate") or {}).get("status"),
            "education_bonus": report.get("education_bonus"),
            "dimensions": [
                {
                    "id": d.get("id"),
                    "name": d.get("name"),
                    "weight": d.get("weight"),
                    "score": d.get("score"),
                    "status": d.get("status"),
                    "gap": d.get("gap", ""),
                    "quote": d.get("quote", ""),
                    "evidence_id": (d.get("span") or {}).get("evidence_id", ""),
                    "core": bool(d.get("core", True)),
                }
                for d in (report.get("dimensions") or [])
            ],
            "flags": list(report.get("flags") or []),
            "options": [d.value for d in HRDecision],
            "rerun_from_options": [r.value for r in RerunFrom],
            "reason_required": True,
            "phase": "hr_gate",
            "next_action": "await_hr_decision",
        }
        err: dict[str, Any] | None = None
        held_rounds = 0
        decision: HRDecision | None = None
        reason = ""
        rerun_from: RerunFrom | None = None
        decision_id = ""
        record: HRDecisionRecord | None = None
        inserted = False
        job_id = str((state.get("job") or {}).get("job_id") or "")
        resume_doc_id = str(state.get("resume_doc_id") or "")
        parent_run_id = str(state.get("parent_run_id") or "")
        while True:
            view = {**gate_base, "ok": err is None, "error": err, "pending_rounds": held_rounds}
            raw = interrupt(view)
            try:
                decision, reason, rerun_from, explicit_id = _parse_hr_decision(raw)
            except ValueError as exc:
                err = {
                    "code": "INVALID_RESUME",
                    "message": str(exc),
                    "retryable": False,
                    "ok": False,
                }
                continue
            decision_id = explicit_id or _default_decision_id(app, ver, rerun, decision, reason, rerun_from)
            record = HRDecisionRecord(
                decision_id=decision_id,
                application_id=app,
                run_version=ver,
                rerun_count=rerun,
                parent_run_id=tid,
                decision=decision,
                reason=reason,
                rerun_from=rerun_from,
            )
            if decision == HRDecision.HOLD:
                inserted = await store.insert_hr_decision(record)
                await store.save_match_report(
                    app, ver, rerun, report,
                    total=report.get("total"),
                    score_status=str(report.get("score_status") or ""),
                )
                await store.upsert_run(
                    app, ver,
                    status=RunStatus.AWAITING_HR.value,
                    rerun_count=rerun,
                    total=report.get("total"),
                    decision_suggestion=str(report.get("decision_suggestion") or ""),
                    job_id=job_id,
                    resume_doc_id=resume_doc_id,
                    parent_run_id=parent_run_id,
                    active_run_version=ver,
                )
                await store.insert_outbox(
                    event_id=f"ev:{app}:v{ver}:r{rerun}:hold:{decision_id}",
                    application_id=app,
                    run_version=ver,
                    event_type="awaiting_hr",
                    payload={
                        "decision_id": decision_id,
                        "reason": reason,
                        "status": RunStatus.AWAITING_HR.value,
                        "total": report.get("total"),
                    },
                )
                held_rounds += 1
                err = None
                continue
            break

        assert decision is not None
        assert record is not None
        if decision == HRDecision.REJECT:
            assert rerun_from is not None
            new_version = ver + 1
            parent_tid = tid
            outbox_event_id = f"ev:{app}:v{ver}:r{rerun}:rerun:{decision_id}"
            outbox_payload = {
                "decision_id": decision_id,
                "reason": reason,
                "rerun_from": rerun_from.value,
                "new_run_version": new_version,
                "parent_run_id": parent_tid,
                "new_thread_id": _thread_id(app, new_version),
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
            except RunVersionConflictError as exc:
                tp = {"error": str(exc), "code": "RUN_VERSION_CONFLICT", "decision_id": decision_id}
                return {
                    "hr_decision": record.model_dump(mode="json"),
                    "hr_decision_inserted": False,
                    "status": RunStatus.REJECTED_BY_HR.value,
                    "route_after_hr": "reject",
                    "reject_new_version": new_version,
                    "reject_new_thread_id": _thread_id(app, new_version),
                    "reject_rerun_from": rerun_from.value,
                    "reject_existing": True,
                    "reject_outcome": "conflict",
                    "terminal_payload": tp,
                    "phase": "hr_gate",
                    "next_action": "end",
                }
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
                "hr_decision_inserted": bool(tr.get("inserted_decision")),
                "report_saved": tr.get("outcome") == "created",
                "status": RunStatus.REJECTED_BY_HR.value,
                "route_after_hr": "reject",
                "reject_new_version": new_version,
                "reject_new_thread_id": tr["new_thread_id"],
                "reject_rerun_from": rerun_from.value,
                "reject_existing": tr.get("outcome") == "existing",
                "reject_outcome": tr.get("outcome"),
                "terminal_payload": tp,
                "phase": "hr_gate",
                "next_action": "end",
            }

        # 通过 / 淘汰：幂等写决策与报告
        inserted = await store.insert_hr_decision(record)
        await store.save_match_report(
            app, ver, rerun, report,
            total=report.get("total"),
            score_status=str(report.get("score_status") or ""),
        )
        base: dict[str, Any] = {
            "hr_decision": record.model_dump(mode="json"),
            "hr_decision_inserted": inserted,
            "report_saved": True,
        }

        if decision == HRDecision.PASS:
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
                "route_after_hr": "question_gen",
                "phase": "hr_gate",
                "next_action": "question_gen",
            }

        # ELIMINATE：淘汰终态 → persist_and_notify
        tp = {"decision_id": decision_id, "decision": decision.value, "reason": reason}
        return {
            **base,
            "status": RunStatus.REJECTED_BY_HR.value,
            "route_after_hr": "persist_and_notify",
            "terminal_payload": tp,
            "phase": "hr_gate",
            "next_action": "persist_and_notify",
        }

    # ---------------- question_gen 生成题单节点 ----------------
    async def question_gen(state: ScreeningState) -> dict[str, Any]:
        app = state.get("application_id", "")
        ver = int(state.get("run_version", 1))
        round_no = int(state.get("question_round", 0))
        set_id = f"qs:{app}:v{ver}"
        try:
            ref_hits = reference_hits_for_question(
                job=state.get("job") or {},
                required_gaps=list(state.get("required_gaps") or []),
                gap_texts=dict(state.get("gap_texts") or {}),
                limit=5,
            )
        except Exception as exc:  # noqa: BLE001 - 参考命中失败不得阻塞出题
            logger.warning("question_gen 参考题库命中失败，按无参考出题: %s", redact_text(f"{type(exc).__name__}: {exc}"))
            ref_hits = []
        payload = {
            "job": state.get("job") or {},
            "parsed_text": state.get("parsed_text") or "",
            "llm_redacted_text": state.get("llm_redacted_text") or "",
            "required_gaps": list(state.get("required_gaps") or []),
            "gap_texts": dict(state.get("gap_texts") or {}),
            "evidence_ids": list(state.get("evidence_ids") or []),
            "question_round": round_no,
            "set_id": set_id,
            "set_version": round_no + 1,
            "config_snapshot": state.get("config_snapshot") or config_snapshot_dict(bundle),
            "previous_errors": list(state.get("previous_errors") or []),
            "reference_hits": ref_hits,
        }
        skill_name = "question-gen" if round_no == 0 else "supplement-questions"
        res = await registry.invoke(skill_name, payload, _ctx(deps, state, "question_gen"))
        if not res.ok:
            err = _skill_error_text(res, "question_gen_failed")
            return {
                "question_set": None,
                "validation_errors": [err],
                "previous_errors": [err],
                "phase": "question_gen",
                "next_action": "question_validate",
            }
        return {
            "question_set": (res.data or {}).get("question_set"),
            "validation_errors": [],
            "previous_errors": [],
            "error": None,
            "phase": "question_gen",
            "next_action": "question_validate",
        }

    # ---------------- question_validate 校验题单节点 ----------------
    async def question_validate(state: ScreeningState) -> dict[str, Any]:
        app = state.get("application_id", "")
        ver = int(state.get("run_version", 1))
        round_no = int(state.get("question_round", 0))
        max_round = int(bundle.questions.get("supplement_rounds_max", 2))
        qs_raw = state.get("question_set")
        job = JobSpec.model_validate(state.get("job") or {})
        if not qs_raw:
            errors = list(state.get("validation_errors") or ["题单生成失败"])
            errors = [redact_text(x) for x in errors]
            if round_no < max_round:
                return {
                    "validation_errors": errors,
                    "question_set": None,
                    "route_after_validate": "supplement",
                    "phase": "question_validate",
                    "next_action": "question_supplement",
                }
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
                "status": RunStatus.UNQUALIFIED.value,
                "terminal_payload": tp,
                "route_after_validate": "persist",
                "phase": "question_validate",
                "next_action": "persist_and_notify",
            }
        qs = QuestionSet.model_validate(qs_raw)
        result = validate_question_set(
            qs,
            job,
            _validator_cfg(bundle),
            required_gaps=state.get("required_gaps") or [],
            known_evidence_ids=set(state.get("evidence_ids") or []),
        )
        if result.passed:
            return {
                "validation_errors": [],
                "previous_errors": [],
                "question_set": qs.model_dump(mode="json", by_alias=True),
                "route_after_validate": "lock",
                "phase": "question_validate",
                "next_action": "lock_question_set",
            }
        errors = list(result.errors)
        if round_no < max_round:
            return {
                "validation_errors": errors,
                "question_set": None,
                "route_after_validate": "supplement",
                "phase": "question_validate",
                "next_action": "question_supplement",
            }
        qs.status = QuestionSetStatus.UNQUALIFIED
        qs.hash = compute_question_set_hash(qs)
        dump = qs.model_dump(mode="json", by_alias=True)
        try:
            await store.save_question_set(app, ver, dump)
        except QuestionSetImmutableError as exc:
            errors.append(f"持久化题单失败: {exc}")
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

    # ---------------- question_supplement（辅助） ----------------
    async def question_supplement(state: ScreeningState) -> dict[str, Any]:
        round_no = int(state.get("question_round", 0))
        errors = list(state.get("validation_errors") or [])
        return {
            "question_round": round_no + 1,
            "previous_errors": errors,
            "validation_errors": [],
            "question_set": None,
            "phase": "question_supplement",
            "next_action": "question_gen",
        }

    # ---------------- lock_question_set 题单锁版节点 ----------------
    async def lock_question_set(state: ScreeningState) -> dict[str, Any]:
        app = state.get("application_id", "")
        ver = int(state.get("run_version", 1))
        round_no = int(state.get("question_round", 0))
        report = state.get("match_report") or {}
        qs = QuestionSet.model_validate(state.get("question_set") or {})
        qs.status = QuestionSetStatus.LOCKED
        qs.hash = compute_question_set_hash(qs)
        dump = qs.model_dump(mode="json", by_alias=True)
        try:
            await store.save_question_set(app, ver, dump)
        except QuestionSetImmutableError as exc:
            err = f"题单锁版冲突: {exc}"
            return {
                "status": RunStatus.ERROR.value,
                "error": err,
                "terminal_payload": {"error": err},
                "phase": "question_gen",
                "next_action": "persist_and_notify",
            }
        payload = {
            "question_set_id": qs.id,
            "question_set_hash": qs.hash,
            "version": qs.version,
            "question_round": round_no,
            "total": report.get("total"),
            "score_status": report.get("score_status"),
            "decision_suggestion": report.get("decision_suggestion"),
            "status": RunStatus.COMPLETED.value,
        }
        return {
            "status": RunStatus.COMPLETED.value,
            "question_set": dump,
            "terminal_payload": payload,
            "phase": "question_gen",
            "next_action": "persist_and_notify",
        }

    # ---------------- persist_and_notify（唯一统一终态出口） ----------------
    async def persist_and_notify(state: ScreeningState) -> dict[str, Any]:
        app = state.get("application_id", "")
        ver = int(state.get("run_version", 1))
        rerun = int(state.get("rerun_count", 0))
        status = str(state.get("status") or RunStatus.ERROR.value)
        tp = dict(state.get("terminal_payload") or {})
        report = state.get("match_report") or {}
        qs = state.get("question_set") or {}
        qs_id = ""
        if status in (RunStatus.COMPLETED.value, RunStatus.UNQUALIFIED.value):
            qs_id = str(qs.get("id") or tp.get("question_set_id") or "")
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
        payload = {**tp, "status": status}
        await store.insert_outbox(
            event_id=f"ev:{app}:v{ver}:r{rerun}:final:{status}",
            application_id=app,
            run_version=ver,
            event_type=f"final_{status}",
            payload=payload,
        )
        return {
            "status": status,
            "terminal_payload": payload,
            "phase": "done",
            "next_action": "persist_and_notify",
        }

    return {
        "ingest_parse": ingest_parse,
        "extract_profile": extract_profile,
        "hard_filter": hard_filter_node,
        "rejected_hard_gate": rejected_hard_gate,
        "needs_manual_education": needs_manual_education,
        "match_draft": match_draft,
        "evidence_verify": evidence_verify,
        "repair_evidence": repair_evidence,
        "aggregate_score": aggregate_score,
        "blue_team_reflect": blue_team_reflect,
        "hr_gate": hr_gate,
        "question_gen": question_gen,
        "question_validate": question_validate,
        "question_supplement": question_supplement,
        "lock_question_set": lock_question_set,
        "persist_and_notify": persist_and_notify,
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
    for name in SCENE1_NODE_NAMES:
        builder.add_node(name, nodes[name])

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
