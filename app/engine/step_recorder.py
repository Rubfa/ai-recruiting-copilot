"""场景一图节点级审计记录器（F-P0-01）。

职责：
- 为每个图节点包一层包装器，把节点执行结果写入业务库 ``step_runs``；
- 记录真实 prompt 元数据（``prompt_version`` / ``prompt_hash`` 来源 PromptLoader 模板 sha256），
  禁止硬编码假哈希；
- PII 边界：``input_hash`` 只对状态摘要做 sha256，``output_json`` 只放白名单摘要字段，
  绝不写入简历原文/脱敏原文/画像原文/岗位原文，字符串统一过 ``redact_text``；
- 幂等：``step_run_id`` 由 ``thread_id|node|attempt_key`` 确定性派生，重放/resume 时
  ``ON CONFLICT DO UPDATE`` 覆盖同一行，不随重试膨胀；新节点/新轮次自然生成新行；
- 异常路径（含 ``GraphInterrupt``）同样记录 ``error`` 与耗时，不吞异常。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Iterator

from app.core.redaction import redact_text
from app.core.stage_tracker import node_stage_name, report_stage
from app.domain.models import utc_now_iso
from app.core.error_summary import sanitize_schema_feedback

logger = logging.getLogger(__name__)

# 图标识与版本：写入 output_json，便于后续审计区分不同图结构
GRAPH_ID = "scene1:ScreeningGraph"
GRAPH_VERSION = "m1-v1"
# 场景二模拟面试图标识与版本（M2）
INTERVIEW_GRAPH_ID = "scene2:InterviewGraph"
INTERVIEW_GRAPH_VERSION = "m2-v1"

# 当前请求的 trace_id（由 API 层经 engine.start/resume 写入，step_runs.trace_id 与之对齐）
_current_trace_id: ContextVar[str] = ContextVar("step_current_trace_id", default="")
# 当前节点执行期间的 Skill 调用审计收集列表（由节点包装器创建，_ctx 注入 SkillContext.audit_sink）
_current_audit_sink: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "step_current_audit_sink", default=None
)


def current_step_trace_id() -> str:
    """取当前上下文里的请求 trace_id（没有则返回空串）。"""
    return _current_trace_id.get() or ""


@contextmanager
def step_trace_scope(trace_id: str) -> Iterator[None]:
    """在上下文内绑定请求 trace_id；退出时恢复上一层值。"""
    token = _current_trace_id.set(trace_id or "")
    try:
        yield
    finally:
        _current_trace_id.reset(token)


def current_audit_sink() -> list[dict[str, Any]] | None:
    """取当前节点包装器创建的审计收集列表（供 _ctx 注入 SkillContext）。"""
    return _current_audit_sink.get()


def _attempt_key(state: dict[str, Any], node: str) -> str:
    """确定性 attempt 键：同一轮次/同一次修复重放命中同一行，补题轮/复评轮区分开。"""
    if str(state.get("interview_id") or ""):
        # 场景二：按已答轮次 + 是否结束 + HR 待定轮次区分，同一轮重放覆盖同一行
        return (
            f"turn:{int(state.get('turn_no', 0) or 0)}"
            f"|ending:{int(bool(state.get('ending')))}"
            f"|hp:{int(state.get('hr_pending_rounds', 0) or 0)}"
        )
    round_no = int(state.get("question_round", 0) or 0)
    repair = int(state.get("repair_attempts", 0) or 0)
    reeval = 1 if state.get("reeval_done") else 0
    rerun = int(state.get("rerun_count", 0) or 0)
    if node in ("question_gen", "question_validate", "question_supplement", "lock_question_set"):
        return f"round:{round_no}"
    if node == "repair_evidence":
        return f"repair:{repair}"
    if node == "blue_team_reflect":
        return f"reeval:{reeval}"
    return f"round:{round_no}|repair:{repair}|reeval:{reeval}|rerun:{rerun}"


def _safe_digest(payload: Any) -> str:
    """对白名单摘要做 canonical JSON sha256（不含 PII 原文）。"""
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _state_digest(state: dict[str, Any], node: str) -> str:
    """输入状态摘要哈希：只含计数/存在性/标识，不落原文。"""
    if str(state.get("interview_id") or ""):
        # 场景二摘要：仅计数/标识/布尔，不包含回答原文、引用原文或人设正文
        return _safe_digest(
            {
                "node": node,
                "interview_id": str(state.get("interview_id") or ""),
                "application_id": str(state.get("application_id") or ""),
                "run_version": int(state.get("run_version", 1) or 1),
                "thread_id": str(state.get("thread_id") or ""),
                "turn_no": int(state.get("turn_no", 0) or 0),
                "q_index": int(state.get("q_index", 0) or 0),
                "current_question_id": str(state.get("current_question_id") or ""),
                "answered_question_id": str(state.get("answered_question_id") or ""),
                "follow_up_count": int(state.get("follow_up_count", 0) or 0),
                "follow_up_total": int(state.get("follow_up_total", 0) or 0),
                "plan_valid": state.get("plan_valid"),
                "plan_source": str(state.get("plan_source") or ""),
                "ending": bool(state.get("ending")),
                "early_end": bool(state.get("early_end")),
                "answer_chars": len(str(state.get("answer") or "")),
                "turns_count": len(state.get("turns") or []),
                "memory_facts_count": len(state.get("memory_facts") or []),
                "hr_pending_rounds": int(state.get("hr_pending_rounds", 0) or 0),
            }
        )
    dims = state.get("dimensions") or []
    profile = state.get("profile") or {}
    qset = state.get("question_set") or {}
    return _safe_digest(
        {
            "node": node,
            "application_id": state.get("application_id", ""),
            "run_version": int(state.get("run_version", 1) or 1),
            "thread_id": state.get("thread_id", ""),
            "question_round": int(state.get("question_round", 0) or 0),
            "repair_attempts": int(state.get("repair_attempts", 0) or 0),
            "rerun_count": int(state.get("rerun_count", 0) or 0),
            "reeval_done": bool(state.get("reeval_done")),
            "phase": state.get("phase", ""),
            "next_action": state.get("next_action", ""),
            "parsed_chars": len(str(state.get("parsed_text") or "")),
            "redacted_chars": len(str(state.get("llm_redacted_text") or "")),
            "injection_hits": len(state.get("injection_hits") or []),
            "profile_present": bool(profile),
            "profile_spans": len(profile.get("source_spans") or []) if isinstance(profile, dict) else 0,
            "dimensions_count": len(dims),
            "validation_errors": len(state.get("validation_errors") or []),
            "question_set_id": qset.get("id", "") if isinstance(qset, dict) else "",
        }
    )


def _redact_short(value: Any, max_len: int = 240) -> str:
    """统一脱敏截断，避免任何错误文本泄露敏感串。"""
    return redact_text(str(value), max_len=max_len)


def _summarize_interview_result(result: dict[str, Any]) -> dict[str, Any]:
    """场景二节点结果摘要：只保留动作/计数/分数/哈希等安全字段，绝不含回答原文或引用原文。"""
    keys = (
        "interview_id",
        "turn_no",
        "q_index",
        "current_question_id",
        "answered_question_id",
        "ending",
        "early_end",
        "next_action",
        "follow_up_count",
        "follow_up_total",
        "plan_valid",
        "plan_source",
        "hr_pending_rounds",
    )
    if not any(k in result for k in keys) and not isinstance(result.get("final_report"), dict):
        return {}
    summary: dict[str, Any] = {}
    for key in keys:
        if key in result:
            value = result[key]
            summary[key] = value if isinstance(value, (int, float, bool, type(None))) else _redact_short(value)
    if result.get("plan_reasons"):
        summary["plan_reasons"] = [_redact_short(r, 160) for r in list(result["plan_reasons"])[:6]]
    if result.get("error"):
        summary["error"] = _redact_short(result["error"], 400)
    if isinstance(result.get("reply"), str):
        summary["reply"] = _redact_short(result["reply"], 240)
    if isinstance(result.get("reply_style"), dict):
        rs = result["reply_style"]
        summary["reply_style"] = {
            "persona_id": str(rs.get("persona_id") or ""),
            "style_tag": _redact_short(rs.get("style_tag") or "", 60),
            "action": str(rs.get("action") or ""),
        }
    for plan_key in ("turn_plan", "validated_plan", "fallback_plan"):
        plan = result.get(plan_key)
        if isinstance(plan, dict):
            summary[plan_key] = {
                "action": str(plan.get("action") or ""),
                "question_id": plan.get("question_id"),
                "focus": _redact_short(plan.get("focus") or "", 160),
                "rationale": _redact_short(plan.get("rationale") or "", 160),
            }
    analysis = result.get("analysis")
    if isinstance(analysis, dict):
        summary["analysis"] = {
            "question_id": str(analysis.get("question_id") or ""),
            "answer_len": int(analysis.get("answer_len") or 0),
            "has_metric": bool(analysis.get("has_metric")),
            "needs_follow_up": bool(analysis.get("needs_follow_up")),
            "claims_count": len(analysis.get("claims") or []),
            "metrics_count": len(analysis.get("metrics") or []),
            "quotes_count": len(analysis.get("evidence_quotes") or []),
            "contradictions_count": len(analysis.get("contradictions") or []),
            "memory_facts_count": len(analysis.get("memory_facts") or []),
        }
    qscores = result.get("question_scores")
    if isinstance(qscores, list) and qscores:
        summary["question_scores"] = [
            {
                "question_id": str(s.get("question_id") or ""),
                "dimension_id": str(s.get("dimension_id") or ""),
                "score": s.get("score"),
                "anchor": str(s.get("anchor") or ""),
                "turn_no": s.get("turn_no"),
                "quote_present": bool(s.get("quote")),
                "quote_chars": len(str(s.get("quote") or "")),
            }
            for s in qscores[-6:]
            if isinstance(s, dict)
        ]
    dims = result.get("dimensions")
    if isinstance(dims, dict):
        summary["dimensions"] = {
            str(k): (round(float(v), 2) if isinstance(v, (int, float)) and not isinstance(v, bool) else None)
            for k, v in dims.items()
        }
    if result.get("unexamined_items"):
        summary["unexamined_items"] = [_redact_short(x, 80) for x in list(result["unexamined_items"])[:12]]
    if isinstance(result.get("hr_decision"), dict):
        hd = result["hr_decision"]
        summary["hr_decision"] = {
            "decision": str(hd.get("decision") or ""),
            "final": bool(hd.get("final")),
            "pending_rounds": int(hd.get("pending_rounds") or 0),
        }
    if isinstance(result.get("audit"), list) and result["audit"]:
        summary["audit"] = [
            {
                "action": str(a.get("action") or ""),
                "decision": str(a.get("decision") or ""),
                "pending_rounds": a.get("pending_rounds"),
            }
            for a in result["audit"][-6:]
            if isinstance(a, dict)
        ]
    if isinstance(result.get("persona_snapshot"), dict):
        ps = result["persona_snapshot"]
        summary["persona_snapshot"] = {
            "persona_id": str(ps.get("persona_id") or ""),
            "persona_version": str(ps.get("persona_version") or ""),
            "label": str(ps.get("label") or ""),
        }
    report = result.get("final_report")
    if isinstance(report, dict) and report.get("report_type") == "interview":
        report_persona = report.get("persona_snapshot") if isinstance(report.get("persona_snapshot"), dict) else {}
        dim_scores = report.get("dimension_scores") if isinstance(report.get("dimension_scores"), dict) else {}
        summary["final_report"] = {
            "interview_id": str(report.get("interview_id") or ""),
            "recommendation": str(report.get("recommendation") or ""),
            "average_score": report.get("average_score"),
            "turn_count": int(report.get("turn_count") or 0),
            "persona_snapshot": {
                "persona_id": str(report_persona.get("persona_id") or ""),
                "persona_version": str(report_persona.get("persona_version") or ""),
                "prompt_hash": str(report_persona.get("prompt_hash") or ""),
            },
            "dimension_keys": sorted(dim_scores.keys())[:16],
            "dimension_scored_count": sum(
                1 for v in dim_scores.values() if isinstance(v, (int, float)) and not isinstance(v, bool)
            ),
            "question_scores_count": len(report.get("question_scores") or []),
            "strengths_count": len(report.get("strengths") or []),
            "risks_count": len(report.get("risks") or []),
            "evidence_refs_count": len(report.get("evidence_refs") or []),
            "unexamined_items_count": len(report.get("unexamined_items") or []),
            "mode": str(report.get("mode") or ""),
        }
    return summary


def _summarize_result(result: Any) -> dict[str, Any]:
    """从节点返回 dict 中抽取白名单摘要字段（不包含任何原文/画像/岗位正文）。"""
    if not isinstance(result, dict):
        return {}
    summary: dict[str, Any] = {}
    summary.update(_summarize_interview_result(result))
    for key in (
        "thread_id",
        "phase",
        "next_action",
        "status",
        "route_after_reflection",
        "route_after_hr",
        "route_after_validate",
        "question_round",
        "repair_attempts",
        "rerun_count",
        "report_saved",
        "reject_new_version",
        "reject_existing",
        "reject_outcome",
    ):
        if key in result:
            value = result[key]
            summary[key] = value if isinstance(value, (int, float, bool, type(None))) else _redact_short(value)
    err = result.get("error")
    if err:
        summary["error"] = _redact_short(err, 400)
    verrs = result.get("validation_errors")
    if verrs:
        summary["validation_errors"] = [_redact_short(v, 200) for v in list(verrs)[:6]]
    report = result.get("match_report")
    if isinstance(report, dict):
        coverage = report.get("section_coverage") if isinstance(report.get("section_coverage"), dict) else {}
        summary["match_report"] = {
            "total": report.get("total"),
            "base_100": report.get("base_100"),
            "score_status": report.get("score_status"),
            "decision_suggestion": report.get("decision_suggestion"),
            "prompt_version": report.get("prompt_version", ""),
            "prompt_hash": report.get("prompt_hash", ""),
            "model": report.get("model", ""),
            "mode": str(report.get("mode") or ""),
            "dimensions_count": len(report.get("dimensions") or []),
            # 证据 v2 白名单元数据：仅版本/哈希/计数，不含 items/quote/原文/PII
            "resume_schema_version": str(report.get("resume_schema_version") or ""),
            "resume_template_version": str(report.get("resume_template_version") or ""),
            "resume_extractor_version": str(report.get("resume_extractor_version") or ""),
            "resume_taxonomy_version": str(report.get("resume_taxonomy_version") or ""),
            "resume_taxonomy_hash": str(report.get("resume_taxonomy_hash") or ""),
            "resume_template_hash": str(report.get("resume_template_hash") or ""),
            "section_count": int(coverage.get("section_count") or 0),
            "extra_section_count": int(coverage.get("extra_section_count") or 0),
            "evidence_verified_count": int(report.get("evidence_verified_count") or 0),
            "evidence_unverified_count": int(report.get("evidence_unverified_count") or 0),
            "repair_attempts": int(result.get("repair_attempts", report.get("repair_attempts") or 0) or 0),
        }
    ev_meta = result.get("resume_evidence_meta")
    if isinstance(ev_meta, dict):
        unverified = ev_meta.get("unverified_by_reason") if isinstance(ev_meta.get("unverified_by_reason"), dict) else {}
        summary["resume_evidence"] = {
            "schema_version": str(ev_meta.get("schema_version") or ""),
            "template_version": str(ev_meta.get("template_version") or ""),
            "extractor_version": str(ev_meta.get("extractor_version") or ""),
            "taxonomy_version": str(ev_meta.get("taxonomy_version") or ""),
            "taxonomy_hash": str(ev_meta.get("taxonomy_hash") or ""),
            "template_sha256": str(ev_meta.get("template_sha256") or ""),
            "section_count": int(ev_meta.get("section_count") or 0),
            "extra_section_count": int(ev_meta.get("extra_section_count") or 0),
            "evidence_verified_count": int(ev_meta.get("evidence_verified_count") or 0),
            "evidence_unverified_count": int(ev_meta.get("evidence_unverified_count") or 0),
            "unverified_by_reason": {str(k): int(v) for k, v in unverified.items()},
            "coverage_ok": bool(ev_meta.get("coverage_ok")),
            "coverage_gap_count": int(ev_meta.get("coverage_gap_count") or 0),
            "total_chars": int(ev_meta.get("total_chars") or 0),
            "covered_chars": int(ev_meta.get("covered_chars") or 0),
            # 重试审计白名单：只保留计数/错误码/脱敏 loc+reason 摘要，不含原文/quote/PII
            "retry_count": int(ev_meta.get("retry_count") or 0),
            "retry_error_code": _redact_short(ev_meta.get("retry_error_code") or "", 80),
            "retry_error_summary": sanitize_schema_feedback(ev_meta.get("retry_error_summary") or "", max_len=240),
        }
    audit = result.get("evidence_audit")
    if isinstance(audit, dict):
        checks = audit.get("checks")
        summary["evidence_audit"] = {
            "status": str(audit.get("status") or ""),
            "supported": audit.get("supported") if isinstance(audit.get("supported"), bool) else None,
            "confidence": audit.get("confidence")
            if isinstance(audit.get("confidence"), (int, float)) and not isinstance(audit.get("confidence"), bool)
            else None,
            "verdict": str(audit.get("verdict") or ""),
            "rubric_version": str(audit.get("rubric_version") or ""),
            "threshold_band": str(audit.get("threshold_band") or ""),
            "heuristic": bool(audit.get("heuristic")),
            "checks_count": len(checks) if isinstance(checks, list) else 0,
            "prompt_version": str(audit.get("prompt_version") or ""),
            "prompt_hash": str(audit.get("prompt_hash") or ""),
            "model": str(audit.get("model") or ""),
            "mode": str(audit.get("mode") or ""),
            "error_code": str(audit.get("error_code") or ""),
            "error_message": _redact_short(audit.get("error_message") or "", 200),
        }
    qs = result.get("question_set")
    if isinstance(qs, dict):
        summary["question_set"] = {
            "id": qs.get("id", ""),
            "status": qs.get("status"),
            "version": qs.get("version"),
            "hash": qs.get("hash", ""),
            "count": len(qs.get("questions") or []),
            "prompt_version": qs.get("prompt_version", ""),
            "prompt_hash": qs.get("prompt_hash", ""),
            "model": qs.get("model", ""),
            "mode": qs.get("mode", ""),
        }
    return summary


def _summarize_skills(audit: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """把 Skill 调用审计记录裁剪为安全摘要（meta 内仅含版本/哈希/模式/耗时）。"""
    out: list[dict[str, Any]] = []
    for item in audit or []:
        meta = item.get("meta") or {}
        err = item.get("error") or {}
        out.append(
            {
                "skill": str(item.get("skill") or ""),
                "ok": bool(item.get("ok")),
                "error_code": str(err.get("code") or "") if isinstance(err, dict) else "",
                "error_message": _redact_short(err.get("message") or "", 200) if isinstance(err, dict) else "",
                "prompt_version": str(meta.get("prompt_version") or ""),
                "prompt_hash": str(meta.get("prompt_hash") or ""),
                "model": str(meta.get("model") or ""),
                "mode": str(meta.get("mode") or ""),
                "tokens": int(meta.get("tokens") or 0),
                "latency_ms": float(meta.get("latency_ms") or 0.0),
                "asset_sha256": str(meta.get("asset_sha256") or ""),
                # A1：LLM 预算与 usage 明细（无 usage 时为 null / 空串，保留旧 run 兼容）
                "prompt_tokens": meta.get("prompt_tokens"),
                "completion_tokens": meta.get("completion_tokens"),
                "max_tokens": meta.get("max_tokens"),
                "finish_reason": str(meta.get("finish_reason") or ""),
                "truncated": bool(meta.get("truncated") or False),
            }
        )
    return out


def _derive_primary_meta(
    audit: list[dict[str, Any]] | None, node_name: str = ""
) -> dict[str, Any]:
    """选主 Skill 元数据：优先带真实 prompt_hash 的 LLM 调用，其次最后一个调用。

    默认 match_draft 节点内依次调用 resume-extract / match-score（audit-p0 已摘出同步
    evidence-audit 调用，资产保留为离线/显式直调）；节点主 prompt 元数据仍归属
    match-score（报告 prompt_version/hash 口径不变）。
    """
    entries = list(audit or [])
    if not entries:
        return {}
    with_hash = [e for e in entries if str((e.get("meta") or {}).get("prompt_hash") or "")]
    # 节点内可能包含复评/审计等附加调用；节点主 prompt 归属该节点的主评测 Skill。
    primary_skill = {
        "match_draft": "match-score",
        "blue_team_reflect": "blue-team-review",
    }.get(node_name)
    if primary_skill:
        for e in with_hash:
            if str(e.get("skill") or "") == primary_skill:
                return e
    chosen = with_hash[-1] if with_hash else entries[-1]
    return chosen


def step_run_id_for(thread_id: str, node: str, attempt_key: str) -> str:
    """确定性 step_run_id（同一 run+node+attempt 恒定）。"""
    raw = f"{thread_id}|{node}|{attempt_key}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def wrap_node_with_recorder(
    node_name: str,
    node_fn: Callable[[dict[str, Any]], Any],
    *,
    store: Any,
    graph_id: str = GRAPH_ID,
    graph_version: str = GRAPH_VERSION,
    default_mode: str | None = None,
) -> Callable[[dict[str, Any]], Any]:
    """包装图节点：执行前后采集元数据并写 step_runs，异常/中断如实记录后继续抛出。

    H2：确定性节点或未调用 LLM 的节点没有 skill meta.mode，此时必须透传当前
    provider 的模式（``default_mode``），真实模式下不得回落为 ``mock``。
    """

    async def wrapped(state: dict[str, Any]) -> Any:
        from langgraph.errors import GraphInterrupt

        from app.services.job_cancel import ScreeningJobCancelled, check_job_cancelled

        app = str(state.get("application_id") or "")
        ver = int(state.get("run_version", 1) or 1)
        interview_id = str(state.get("interview_id") or "")
        if interview_id:
            thread_id = str(state.get("thread_id") or f"interview:{interview_id}")
            trace_id = current_step_trace_id() or f"interview:{interview_id}:{node_name}"
        else:
            thread_id = str(state.get("thread_id") or f"screen:{app}:v{ver}")
            rerun = int(state.get("rerun_count", 0) or 0)
            # 请求 trace_id 优先；无请求上下文（纯引擎/CLI 调用）时退回运行级 trace 标识
            trace_id = current_step_trace_id() or f"{app}:v{ver}:r{rerun}:{node_name}"
        attempt_key = _attempt_key(state, node_name)
        input_hash = _state_digest(state, node_name)
        sink: list[dict[str, Any]] = []
        token = _current_audit_sink.set(sink)
        started = time.perf_counter()
        result: Any = None
        error_text = ""
        interrupted = False
        cancelled = False
        stage = node_stage_name(node_name)
        report_stage(stage, phase="start")
        try:
            check_job_cancelled()
            result = await node_fn(state)
            check_job_cancelled()
        except GraphInterrupt:
            # interrupt 是 LangGraph 控制流异常：记录后原样抛出，不算业务失败
            interrupted = True
            error_text = "interrupted"
            raise
        except ScreeningJobCancelled:
            cancelled = True
            error_text = "cancelled"
            raise
        except asyncio.CancelledError:
            cancelled = True
            error_text = "cancelled"
            raise
        except Exception as exc:  # noqa: BLE001 - 记录后原样抛出，不吞异常
            error_text = _redact_short(f"{type(exc).__name__}: {exc}", 500)
            raise
        finally:
            _current_audit_sink.reset(token)
            latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
            audit_snapshot = list(sink)
            primary = _derive_primary_meta(audit_snapshot, node_name)
            meta = primary.get("meta") or {}
            skills = _summarize_skills(audit_snapshot)
            output = {
                "graph_id": graph_id,
                "graph_version": graph_version,
                "interrupted": interrupted,
                "result": _summarize_result(result),
                "skills": skills,
            }
            if interview_id:
                # 面试图：附带锁角快照摘要（不含人设正文/回答原文）与配置快照哈希
                persona_snapshot = state.get("persona_snapshot") if isinstance(state.get("persona_snapshot"), dict) else {}
                config_snapshot = state.get("config_snapshot") if isinstance(state.get("config_snapshot"), dict) else {}
                output["persona_snapshot"] = {
                    "persona_id": str(persona_snapshot.get("persona_id") or ""),
                    "persona_version": str(persona_snapshot.get("persona_version") or ""),
                    "prompt_hash": str(persona_snapshot.get("prompt_hash") or ""),
                }
                output["config_snapshot_hash"] = str(config_snapshot.get("bundle_hash") or "")
                # 初始化/未调 Skill 的节点不伪造模板哈希；init_interview 记录真实锁角 hash
                if not str(meta.get("prompt_hash") or "") and node_name == "init_interview" and persona_snapshot:
                    meta = {
                        **meta,
                        "prompt_version": (
                            f"persona:{persona_snapshot.get('persona_id', '')}@{persona_snapshot.get('persona_version', '')}"
                        ),
                        "prompt_hash": str(persona_snapshot.get("prompt_hash") or ""),
                        "mode": str(meta.get("mode") or default_mode or "mock"),
                    }
            # 错误优先级：节点抛异常 > 节点返回 error > Skill 失败 > 校验错误（仅记摘要）
            if not error_text and isinstance(result, dict):
                if result.get("error"):
                    error_text = _redact_short(result.get("error"), 500)
                else:
                    failed = [s for s in skills if not s["ok"]]
                    if failed:
                        first = failed[0]
                        error_text = _redact_short(
                            f"{first['skill']}:{first['error_code']}:{first['error_message']}", 500
                        )
                    elif result.get("validation_errors"):
                        first_err = list(result.get("validation_errors") or [])[0]
                        error_text = _redact_short(first_err, 500)
            record = {
                "step_run_id": step_run_id_for(thread_id, node_name, attempt_key),
                "application_id": app,
                "run_version": ver,
                "interview_id": interview_id,
                "thread_id": thread_id,
                "node": node_name,
                "skill": ",".join(s["skill"] for s in skills) if skills else "",
                "input_hash": input_hash,
                "output_json": json.dumps(output, ensure_ascii=False, sort_keys=True),
                "error": error_text,
                "latency_ms": latency_ms,
                "tokens": sum(int(s["tokens"] or 0) for s in skills),
                "cost": 0.0,
                "trace_id": trace_id,
                "prompt_version": str(meta.get("prompt_version") or ""),
                "prompt_hash": str(meta.get("prompt_hash") or ""),
                "mode": str(meta.get("mode") or default_mode or "mock"),
                "created_at": utc_now_iso(),
            }
            # A1：节点终态同步到内存阶段跟踪器（等待 HR 用 interrupt；取消/异常不伪装成完成）
            if interrupted:
                stage_phase = "interrupt"
            elif cancelled:
                stage_phase = "cancelled"
            elif error_text:
                stage_phase = "error"
            else:
                stage_phase = "end"
            report_stage(stage, phase=stage_phase)
            # 记录失败不得覆盖/吞掉节点原始异常：仅告警（脱敏）
            if store is not None:
                try:
                    await store.record_step_run(record)
                except Exception as rec_exc:  # noqa: BLE001
                    logger.warning(
                        "step_runs 记录失败 node=%s: %s",
                        node_name,
                        _redact_short(f"{type(rec_exc).__name__}: {rec_exc}", 200),
                    )
        return result

    return wrapped
