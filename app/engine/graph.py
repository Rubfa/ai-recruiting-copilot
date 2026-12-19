"""场景一筛选图（LangGraph StateGraph，可被 AsyncSqliteSaver 持久化）。

编排（LLM 只做判断/生成；分数、门槛、预算、回验、校验、持久化全在确定性代码里）：

    START
      → ingest_parse ─(失败)→ finalize_terminal → END
      → extract_profile ─(失败)→ finalize_terminal → END
      → hard_filter
            ├─ rejected_hard_gate / needs_manual_education → finalize_terminal → END
            └─ passed → match_draft → evidence_verify
                          ├─ 有未回验 quote 且 repair_attempts < 2 → repair_evidence → evidence_verify
                          └─ 全部回验 / 2 次修复仍失败则降级 → blue_team_review → reflection_check
                                ├─ 触发且未复评 → match_draft（只复评一次）
                                └─ aggregate_score → hr_gate（interrupt 前零业务库写入）
                                      ├─ 待定 → 再次 interrupt（保持挂起，可再次 resume）
                                      ├─ 驳回 → rerun_count+1，按 rerun_from 回 extract_profile / match_draft
                                      ├─ 淘汰 → finalize_terminal → END
                                      └─ 通过 → question_gen → question_validate
                                                    ├─ 通过 → persist_lock → END
                                                    ├─ 失败且 round < supplement_rounds_max → question_gen（定向补题）
                                                    └─ 失败且 round >= max → persist_unqualified → END

HR 决策按 decision_id 幂等；通知类副作用走 outbox（先落库后投递），kill→resume 不重复通知。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.core.config import ConfigBundle, config_snapshot_dict
from app.core.db import BusinessStore, QuestionSetImmutableError
from app.domain.enums import (
    DegreeLevel,
    HRDecision,
    HardGateStatus,
    ParseStatus,
    QuestionSetStatus,
    RerunFrom,
    RunStatus,
    ScoreStatus,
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
from app.services.matching import (
    aggregate_scores,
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

REPAIR_ATTEMPTS_MAX = 2  # 证据定向修复最多 2 次，仍失败则降级（有界）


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


def _default_decision_id(app: str, ver: int, rerun: int, decision: HRDecision, reason: str, rerun_from: RerunFrom | None) -> str:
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


# --------------------------------------------------------------------------- #
# 节点实现
# --------------------------------------------------------------------------- #
def _make_nodes(deps: EngineDeps):  # noqa: C901 - 节点集中定义便于对照流程图
    store = deps.store
    bundle = deps.bundle
    registry = deps.registry
    rubric = bundle.rubric

    # ---------------- 1) ingest_parse ----------------
    async def ingest_parse(state: ScreeningState) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "kind": "resume",
            "doc_id": state.get("resume_doc_id") or f"resume:{state.get('application_id', 'app')}",
        }
        if state.get("resume_path"):
            payload["path"] = state["resume_path"]
        else:
            payload["text"] = state.get("resume_text") or ""
        res = await registry.invoke("ingest-parse", payload, _ctx(deps, state, "ingest_parse"))
        if not res.ok:
            return {"status": RunStatus.ERROR.value, "error": _skill_error_text(res, "ingest_failed"), "parsed": None, "parsed_text": ""}
        d = res.data or {}
        hits = [str(h) for h in (d.get("injection_hits") or [])]
        parsed_text = str(d.get("parsed_text") or "")
        if d.get("status") != ParseStatus.PARSED.value or not parsed_text.strip():
            return {
                "status": RunStatus.ERROR.value,
                "error": f"简历解析失败: status={d.get('status')}",
                "parsed": d.get("parsed_document"),
                "parsed_text": parsed_text,
                "injection_hits": hits,
                "terminal_payload": {"error": f"简历解析失败: status={d.get('status')}"},
            }
        return {
            "parsed": d.get("parsed_document"),
            "parsed_text": parsed_text,
            "injection_hits": hits,
            "error": None,
        }

    # ---------------- 2) extract_profile ----------------
    async def extract_profile(state: ScreeningState) -> dict[str, Any]:
        payload = {
            "parsed_text": state.get("parsed_text") or "",
            "doc_id": state.get("resume_doc_id") or f"resume:{state.get('application_id', 'app')}",
            "injection_hits": list(state.get("injection_hits") or []),
        }
        res = await registry.invoke("extract-profile", payload, _ctx(deps, state, "extract_profile"))
        if not res.ok:
            err = _skill_error_text(res, "extract_failed")
            return {"status": RunStatus.ERROR.value, "error": err, "profile": None, "terminal_payload": {"error": err}}
        d = res.data or {}
        hits = list(dict.fromkeys([*(state.get("injection_hits") or []), *(d.get("injection_hits") or [])]))
        return {
            "profile": d.get("profile"),
            "unverified_fields": list(d.get("unverified_fields") or []),
            "injection_hits": hits,
            "deduction_profile": None,
        }

    # ---------------- 3) hard_filter（确定性） ----------------
    async def hard_filter_node(state: ScreeningState) -> dict[str, Any]:
        profile = CandidateProfile.model_validate(state.get("profile") or {})
        job = JobSpec.model_validate(state.get("job") or {})
        gate = hard_filter(profile, job)
        if gate.status != HardGateStatus.PASSED:
            tp = {
                "stage": "hard_gate",
                "hard_gate": gate.model_dump(mode="json"),
                "reason": gate.reason,
                "required": gate.required.value,
                "actual": gate.actual.value,
            }
            return {
                "status": gate.status.value,
                "hard_gate": gate.model_dump(mode="json"),
                "bonus": None,
                "terminal_payload": tp,
            }
        bonus = education_bonus(profile, rubric)
        return {
            "hard_gate": gate.model_dump(mode="json"),
            "bonus": bonus.model_dump(mode="json"),
        }

    # ---------------- 4) match_draft ----------------
    async def match_draft(state: ScreeningState) -> dict[str, Any]:
        payload = {
            "job": state.get("job") or {},
            "parsed_text": state.get("parsed_text") or "",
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
            }
        dims = list((res.data or {}).get("dimensions") or [])
        return {
            "dimensions": dims,
            "repair_attempts": 0,
            "repair_misses": [],
            "match_prompt_version": res.meta.prompt_version,
            "match_model": res.meta.model,
            "error": None,
        }

    # ---------------- 5) evidence_verify（确定性回验 + 有界降级） ----------------
    async def evidence_verify(state: ScreeningState) -> dict[str, Any]:
        parsed_text = state.get("parsed_text") or ""
        doc_id = state.get("resume_doc_id") or f"resume:{state.get('application_id', 'app')}"
        dims = [dict(d) for d in (state.get("dimensions") or [])]
        misses: list[dict[str, Any]] = []
        for d in dims:
            status = d.get("status")
            quote = str(d.get("quote") or "")
            if status == "scored":
                span = verify_evidence(parsed_text, quote, doc_id, field=f"dim:{d['id']}")
                if span is not None:
                    d["span"] = span.model_dump(mode="json")
                else:
                    d["span"] = None
                    misses.append(
                        {
                            "id": d["id"],
                            "score": d.get("score"),
                            "gap": d.get("gap", ""),
                            "reason": "quote 无法在 parsed_text 原文中逐字定位" if quote.strip() else "scored 但 quote 为空",
                        }
                    )
            else:
                # insufficient_evidence / optional_missing 不附证据引用（空引用不得给分）
                d["span"] = None
                d["quote"] = ""
        if misses:
            attempts = int(state.get("repair_attempts", 0))
            if attempts < REPAIR_ATTEMPTS_MAX:
                flags = list(state.get("evidence_flags") or [])
                flags.append(f"evidence_repair_started:{','.join(m['id'] for m in misses)}")
                return {
                    "dimensions": dims,
                    "repair_misses": misses,
                    "repair_attempts": attempts + 1,
                    "evidence_flags": flags,
                }
            # 有界修复用尽 → 按维度 core 属性降级（核心维不给分/总分置 null；可选维强制 0 分）
            flags = list(state.get("evidence_flags") or [])
            miss_ids = {m["id"] for m in misses}
            for d in dims:
                if d["id"] not in miss_ids:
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
            return {"dimensions": dims, "repair_misses": [], "evidence_flags": flags}
        return {"dimensions": dims, "repair_misses": []}

    # ---------------- 6) repair_evidence ----------------
    async def repair_evidence(state: ScreeningState) -> dict[str, Any]:
        misses = list(state.get("repair_misses") or [])
        payload = {
            "job": state.get("job") or {},
            "parsed_text": state.get("parsed_text") or "",
            "profile": state.get("profile") or {},
            "misses": misses,
        }
        res = await registry.invoke("repair-evidence", payload, _ctx(deps, state, "repair_evidence"))
        dims = [dict(d) for d in (state.get("dimensions") or [])]
        flags = list(state.get("evidence_flags") or [])
        if not res.ok:
            flags.append(_skill_error_text(res, "repair_failed"))
            return {"dimensions": dims, "repair_misses": [], "evidence_flags": flags}
        by_id = {str(d["id"]): d for d in dims}
        for nd in (res.data or {}).get("dimensions") or []:
            nid = str(nd.get("id"))
            if nid in by_id and nid in {str(m.get("id")) for m in misses}:
                by_id[nid] = dict(nd)
        return {"dimensions": [by_id[k] for k in [d["id"] for d in dims]], "repair_misses": [], "evidence_flags": flags}

    # ---------------- 7) blue_team_review ----------------
    async def blue_team_review(state: ScreeningState) -> dict[str, Any]:
        dims = list(state.get("dimensions") or [])
        initial = _initial_reflection_scores(dims)
        payload = {
            "job": state.get("job") or {},
            "parsed_text": state.get("parsed_text") or "",
            "profile": state.get("profile") or {},
            "initial": initial,
        }
        res = await registry.invoke("blue-team-review", payload, _ctx(deps, state, "blue_team_review"))
        if not res.ok:
            flags = list(state.get("evidence_flags") or [])
            flags.append(_skill_error_text(res, "blue_team_failed"))
            return {"blue_review": None, "blue_note": "", "blue_failed": True, "evidence_flags": flags}
        d = res.data or {}
        return {
            "blue_review": dict(d.get("scores") or {}),
            "blue_note": str(d.get("note") or ""),
            "blue_failed": False,
        }

    # ---------------- 8) reflection_check（确定性分差判定） ----------------
    async def reflection_check(state: ScreeningState) -> dict[str, Any]:
        dims = list(state.get("dimensions") or [])
        initial = _initial_reflection_scores(dims)
        re_evaluated = bool(state.get("reeval_done", False))
        if state.get("blue_failed"):
            rec = ReflectionResult(
                initial=initial,
                review={},
                triggered=False,
                resolved=True,
                note="蓝军复评调用失败，未触发分差重评（已记 flag）",
                mean_gap=None,
                max_dim_gap=None,
                re_evaluated=re_evaluated,
            )
            return {
                "reflection": rec.model_dump(mode="json"),
                "reflection_unresolved": False,
                "route_after_reflection": "aggregate",
            }
        review = {str(k): (float(v) if v is not None else None) for k, v in (state.get("blue_review") or {}).items()}
        triggered, mean_gap, max_gap = reflection_trigger(initial, review, rubric)
        note = str(state.get("blue_note") or "")
        if triggered and not re_evaluated:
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
                "reeval_done": True,
                "reflection": rec.model_dump(mode="json"),
                "reflection_unresolved": False,
                "route_after_reflection": "reeval",
            }
        resolved = not triggered
        if triggered and re_evaluated:
            note = (note + "；" if note else "") + "复评后分差仍超阈值，保留复评分并标记 reflection_unresolved"
        rec = ReflectionResult(
            initial=initial,
            review=review,
            triggered=triggered,
            resolved=resolved,
            note=note,
            mean_gap=mean_gap,
            max_dim_gap=max_gap,
            re_evaluated=re_evaluated,
        )
        return {
            "reflection": rec.model_dump(mode="json"),
            "reflection_unresolved": bool(triggered and re_evaluated),
            "route_after_reflection": "aggregate",
        }

    # ---------------- 9) aggregate_score（确定性聚合） ----------------
    async def aggregate_score(state: ScreeningState) -> dict[str, Any]:
        dims = [DimensionScore.model_validate(d) for d in (state.get("dimensions") or [])]
        gate = HardGateResult.model_validate(state.get("hard_gate") or {})
        bonus = EducationBonus.model_validate(state.get("bonus") or {})
        reflection = (
            ReflectionResult.model_validate(state["reflection"]) if state.get("reflection") else None
        )
        injection_hits = list(state.get("injection_hits") or [])
        report = build_match_report(
            application_id=state.get("application_id", ""),
            job_id=str((state.get("job") or {}).get("job_id") or ""),
            resume_doc_id=str(state.get("resume_doc_id") or ""),
            hard_gate=gate,
            dimensions=dims,
            rubric=rubric,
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
        if "prompt_injection_detected" in flags:
            report.injection_hits = injection_hits

        return {
            "match_report": report.model_dump(mode="json"),
            "required_gaps": required_gaps,
            "gap_texts": gap_texts,
            "evidence_ids": evidence_ids,
            "report_saved": False,
            "error": None,
        }

    # ---------------- 10) hr_gate（interrupt 前零副作用） ----------------
    async def hr_gate(state: ScreeningState) -> dict[str, Any]:
        app = state.get("application_id", "")
        ver = int(state.get("run_version", 1))
        rerun = int(state.get("rerun_count", 0))
        report = state.get("match_report") or {}
        gate_payload = {
            "gate": "hr_gate",
            "application_id": app,
            "run_version": ver,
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
        }
        # ---- 唯一挂起点：resume 之前不写任何业务库表 ----
        raw = interrupt(gate_payload)
        try:
            decision, reason, rerun_from, explicit_id = _parse_hr_decision(raw)
        except ValueError as exc:
            tp = {"error": f"HR 决策非法: {exc}"}
            return {
                "status": RunStatus.ERROR.value,
                "error": tp["error"],
                "route_after_hr": "finalize_terminal",
                "terminal_payload": tp,
            }
        decision_id = explicit_id or _default_decision_id(app, ver, rerun, decision, reason, rerun_from)
        record = HRDecisionRecord(
            decision_id=decision_id,
            application_id=app,
            run_version=ver,
            rerun_count=rerun,
            decision=decision,
            reason=reason,
            rerun_from=rerun_from,
        )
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

        if decision == HRDecision.HOLD:
            await store.upsert_run(
                app, ver,
                status=RunStatus.AWAITING_HR.value,
                rerun_count=rerun,
                total=report.get("total"),
                decision_suggestion=str(report.get("decision_suggestion") or ""),
                job_id=str((state.get("job") or {}).get("job_id") or ""),
                resume_doc_id=str(state.get("resume_doc_id") or ""),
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
            return {
                **base,
                "status": RunStatus.AWAITING_HR.value,
                "route_after_hr": "hold",
                "terminal_payload": {},
            }

        if decision == HRDecision.PASS:
            await store.upsert_run(
                app, ver,
                status=RunStatus.PENDING.value,
                rerun_count=rerun,
                total=report.get("total"),
                decision_suggestion=str(report.get("decision_suggestion") or ""),
                job_id=str((state.get("job") or {}).get("job_id") or ""),
                resume_doc_id=str(state.get("resume_doc_id") or ""),
            )
            return {
                **base,
                "status": RunStatus.PENDING.value,
                "route_after_hr": "question_gen",
            }

        if decision == HRDecision.REJECT:
            new_rerun = rerun + 1
            assert rerun_from is not None
            await store.upsert_run(
                app, ver,
                status=RunStatus.PENDING.value,
                rerun_count=new_rerun,
                question_round=0,
                current_question_set_id="",
            )
            await store.insert_outbox(
                event_id=f"ev:{app}:v{ver}:r{rerun}:rerun:{decision_id}",
                application_id=app,
                run_version=ver,
                event_type="rerun_requested",
                payload={
                    "decision_id": decision_id,
                    "reason": reason,
                    "rerun_from": rerun_from.value,
                    "rerun_count": new_rerun,
                },
            )
            return {
                **base,
                "status": RunStatus.PENDING.value,
                "rerun_count": new_rerun,
                "route_after_hr": rerun_from.value,
                "dimensions": None,
                "repair_attempts": 0,
                "repair_misses": [],
                "evidence_flags": [],
                "evidence_ids": [],
                "blue_review": None,
                "blue_note": "",
                "blue_failed": False,
                "reeval_done": False,
                "reflection": None,
                "reflection_unresolved": False,
                "match_report": None,
                "report_saved": False,
                "required_gaps": [],
                "gap_texts": {},
                "question_round": 0,
                "question_set": None,
                "validation_errors": [],
                "previous_errors": [],
                "terminal_payload": {},
                "error": None,
            }

        # ELIMINATE：淘汰终态
        tp = {"decision_id": decision_id, "decision": decision.value, "reason": reason}
        await store.upsert_run(
            app, ver,
            status=RunStatus.REJECTED_BY_HR.value,
            rerun_count=rerun,
            total=report.get("total"),
            decision_suggestion=str(report.get("decision_suggestion") or ""),
            final_payload=tp,
        )
        return {
            **base,
            "status": RunStatus.REJECTED_BY_HR.value,
            "route_after_hr": "finalize_terminal",
            "terminal_payload": tp,
        }

    # ---------------- 11) question_gen（LLM 出题；轮次由代码控制） ----------------
    async def question_gen(state: ScreeningState) -> dict[str, Any]:
        app = state.get("application_id", "")
        ver = int(state.get("run_version", 1))
        round_no = int(state.get("question_round", 0))
        set_id = f"qs:{app}:v{ver}"
        payload = {
            "job": state.get("job") or {},
            "parsed_text": state.get("parsed_text") or "",
            "required_gaps": list(state.get("required_gaps") or []),
            "gap_texts": dict(state.get("gap_texts") or {}),
            "evidence_ids": list(state.get("evidence_ids") or []),
            "question_round": round_no,
            "set_id": set_id,
            "set_version": round_no + 1,
            "config_snapshot": state.get("config_snapshot") or config_snapshot_dict(bundle),
            "previous_errors": list(state.get("previous_errors") or []),
        }
        skill_name = "question-gen" if round_no == 0 else "supplement-questions"
        res = await registry.invoke(skill_name, payload, _ctx(deps, state, "question_gen"))
        if not res.ok:
            err = _skill_error_text(res, "question_gen_failed")
            return {"question_set": None, "validation_errors": [err], "previous_errors": [err]}
        return {
            "question_set": (res.data or {}).get("question_set"),
            "validation_errors": [],
            "previous_errors": [],
            "error": None,
        }

    # ---------------- 12) question_validate（确定性校验 + 有界补题） ----------------
    async def question_validate(state: ScreeningState) -> dict[str, Any]:
        round_no = int(state.get("question_round", 0))
        max_round = int(bundle.questions.get("supplement_rounds_max", 2))
        qs_raw = state.get("question_set")
        job = JobSpec.model_validate(state.get("job") or {})
        if not qs_raw:
            errors = list(state.get("validation_errors") or ["题单生成失败"])
            if round_no < max_round:
                return {
                    "validation_errors": errors,
                    "previous_errors": errors,
                    "question_round": round_no + 1,
                    "route_after_validate": "retry",
                }
            return {
                "validation_errors": errors,
                "previous_errors": errors,
                "route_after_validate": "unqualified",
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
            }
        if round_no < max_round:
            return {
                "validation_errors": list(result.errors),
                "previous_errors": list(result.errors),
                "question_round": round_no + 1,
                "question_set": None,
                "route_after_validate": "retry",
            }
        return {
            "validation_errors": list(result.errors),
            "previous_errors": list(result.errors),
            "route_after_validate": "unqualified",
        }

    # ---------------- 13) persist_lock（锁版，不可覆盖） ----------------
    async def persist_lock(state: ScreeningState) -> dict[str, Any]:
        app = state.get("application_id", "")
        ver = int(state.get("run_version", 1))
        rerun = int(state.get("rerun_count", 0))
        round_no = int(state.get("question_round", 0))
        report = state.get("match_report") or {}
        qs = QuestionSet.model_validate(state.get("question_set") or {})
        qs.status = QuestionSetStatus.LOCKED
        qs.hash = compute_question_set_hash(qs)
        dump = qs.model_dump(mode="json", by_alias=True)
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
        try:
            await store.save_question_set(app, ver, dump)
            await store.upsert_run(
                app, ver,
                status=RunStatus.COMPLETED.value,
                rerun_count=rerun,
                question_round=round_no,
                current_question_set_id=qs.id,
                total=report.get("total"),
                decision_suggestion=str(report.get("decision_suggestion") or ""),
                final_payload=payload,
            )
            await store.insert_outbox(
                event_id=f"ev:{app}:v{ver}:r{rerun}:final:completed",
                application_id=app,
                run_version=ver,
                event_type="final_completed",
                payload=payload,
            )
        except QuestionSetImmutableError as exc:
            tp = {"error": f"题单锁版冲突: {exc}"}
            return {"status": RunStatus.ERROR.value, "error": tp["error"], "terminal_payload": tp}
        return {"status": RunStatus.COMPLETED.value, "question_set": dump, "terminal_payload": payload}

    # ---------------- 14) persist_unqualified（2 轮补题仍不过） ----------------
    async def persist_unqualified(state: ScreeningState) -> dict[str, Any]:
        app = state.get("application_id", "")
        ver = int(state.get("run_version", 1))
        rerun = int(state.get("rerun_count", 0))
        round_no = int(state.get("question_round", 0))
        errors = list(state.get("validation_errors") or [])
        qs_raw = state.get("question_set")
        set_id = f"qs:{app}:v{ver}"
        qs_hash = ""
        if qs_raw:
            qs = QuestionSet.model_validate(qs_raw)
            qs.status = QuestionSetStatus.UNQUALIFIED
            qs.hash = compute_question_set_hash(qs)
            dump = qs.model_dump(mode="json", by_alias=True)
            set_id = qs.id
            qs_hash = qs.hash
            try:
                await store.save_question_set(app, ver, dump)
            except QuestionSetImmutableError as exc:
                errors.append(f"持久化题单失败: {exc}")
        payload = {
            "question_set_id": set_id,
            "question_set_hash": qs_hash,
            "question_round": round_no,
            "errors": errors,
            "status": RunStatus.UNQUALIFIED.value,
        }
        await store.upsert_run(
            app, ver,
            status=RunStatus.UNQUALIFIED.value,
            rerun_count=rerun,
            question_round=round_no,
            current_question_set_id=set_id,
            final_payload=payload,
        )
        await store.insert_outbox(
            event_id=f"ev:{app}:v{ver}:r{rerun}:final:unqualified",
            application_id=app,
            run_version=ver,
            event_type="final_unqualified",
            payload=payload,
        )
        return {"status": RunStatus.UNQUALIFIED.value, "terminal_payload": payload}

    # ---------------- 15) finalize_terminal（终态落库 + outbox） ----------------
    async def finalize_terminal(state: ScreeningState) -> dict[str, Any]:
        app = state.get("application_id", "")
        ver = int(state.get("run_version", 1))
        rerun = int(state.get("rerun_count", 0))
        status = str(state.get("status") or RunStatus.ERROR.value)
        tp = dict(state.get("terminal_payload") or {})
        report = state.get("match_report") or {}
        await store.upsert_run(
            app, ver,
            status=status,
            rerun_count=rerun,
            total=report.get("total"),
            decision_suggestion=str(report.get("decision_suggestion") or ""),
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
        return {"status": status, "terminal_payload": payload}

    return {
        "ingest_parse": ingest_parse,
        "extract_profile": extract_profile,
        "hard_filter": hard_filter_node,
        "match_draft": match_draft,
        "evidence_verify": evidence_verify,
        "repair_evidence": repair_evidence,
        "blue_team_review": blue_team_review,
        "reflection_check": reflection_check,
        "aggregate_score": aggregate_score,
        "hr_gate": hr_gate,
        "question_gen": question_gen,
        "question_validate": question_validate,
        "persist_lock": persist_lock,
        "persist_unqualified": persist_unqualified,
        "finalize_terminal": finalize_terminal,
    }


# --------------------------------------------------------------------------- #
# 路由函数（确定性）
# --------------------------------------------------------------------------- #
def _after_ingest(state: ScreeningState) -> str:
    if state.get("status") == RunStatus.ERROR.value or not (state.get("parsed_text") or "").strip():
        return "finalize_terminal"
    return "extract_profile"


def _after_extract(state: ScreeningState) -> str:
    if state.get("status") == RunStatus.ERROR.value or not state.get("profile"):
        return "finalize_terminal"
    return "hard_filter"


def _after_hard_filter(state: ScreeningState) -> str:
    gate = state.get("hard_gate") or {}
    if gate.get("status") == HardGateStatus.PASSED.value:
        return "match_draft"
    return "finalize_terminal"


def _after_match(state: ScreeningState) -> str:
    if state.get("status") == RunStatus.ERROR.value or state.get("dimensions") is None:
        return "finalize_terminal"
    return "evidence_verify"


def _after_evidence_verify(state: ScreeningState) -> str:
    if state.get("repair_misses"):
        return "repair_evidence"
    return "blue_team_review"


def _after_reflection(state: ScreeningState) -> str:
    return "match_draft" if state.get("route_after_reflection") == "reeval" else "aggregate_score"


def _after_hr_gate(state: ScreeningState) -> str:
    route = state.get("route_after_hr") or "finalize_terminal"
    if route in ("hold", "question_gen", "match_draft", "extract_profile", "finalize_terminal"):
        return route
    return "finalize_terminal"


def _after_validate(state: ScreeningState) -> str:
    route = state.get("route_after_validate") or "unqualified"
    if route == "lock":
        return "persist_lock"
    if route == "retry":
        return "question_gen"
    return "persist_unqualified"


# --------------------------------------------------------------------------- #
# 组装 StateGraph
# --------------------------------------------------------------------------- #
def build_screening_graph(deps: EngineDeps):
    """构建编译后的场景一图（不绑定 checkpointer；由 service 传入 AsyncSqliteSaver）。"""
    nodes = _make_nodes(deps)
    builder: StateGraph = StateGraph(ScreeningState)
    for name, fn in nodes.items():
        builder.add_node(name, fn)

    builder.add_edge(START, "ingest_parse")
    builder.add_conditional_edges(
        "ingest_parse", _after_ingest,
        {"extract_profile": "extract_profile", "finalize_terminal": "finalize_terminal"},
    )
    builder.add_conditional_edges(
        "extract_profile", _after_extract,
        {"hard_filter": "hard_filter", "finalize_terminal": "finalize_terminal"},
    )
    builder.add_conditional_edges(
        "hard_filter", _after_hard_filter,
        {"match_draft": "match_draft", "finalize_terminal": "finalize_terminal"},
    )
    builder.add_conditional_edges(
        "match_draft", _after_match,
        {"evidence_verify": "evidence_verify", "finalize_terminal": "finalize_terminal"},
    )
    builder.add_conditional_edges(
        "evidence_verify", _after_evidence_verify,
        {"repair_evidence": "repair_evidence", "blue_team_review": "blue_team_review"},
    )
    builder.add_edge("repair_evidence", "evidence_verify")
    builder.add_edge("blue_team_review", "reflection_check")
    builder.add_conditional_edges(
        "reflection_check", _after_reflection,
        {"match_draft": "match_draft", "aggregate_score": "aggregate_score"},
    )
    builder.add_edge("aggregate_score", "hr_gate")
    builder.add_conditional_edges(
        "hr_gate", _after_hr_gate,
        {
            "hold": "hr_gate",
            "question_gen": "question_gen",
            "match_draft": "match_draft",
            "extract_profile": "extract_profile",
            "finalize_terminal": "finalize_terminal",
        },
    )
    builder.add_edge("question_gen", "question_validate")
    builder.add_conditional_edges(
        "question_validate", _after_validate,
        {
            "persist_lock": "persist_lock",
            "question_gen": "question_gen",
            "persist_unqualified": "persist_unqualified",
        },
    )
    builder.add_edge("persist_lock", END)
    builder.add_edge("persist_unqualified", END)
    builder.add_edge("finalize_terminal", END)
    return builder
