"""场景一筛选图节点：hr（B2 自 graph.py 拆出，行为不变）。"""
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

from app.engine.nodes.common import (
    EngineDeps,
    _thread_id,
    _repair_limit,
    _validator_cfg,
    _ctx,
    _skill_error_text,
    _initial_reflection_scores,
    _default_decision_id,
    _parse_hr_decision,
    _record_screening_feedback,
    _verify_and_downgrade,
    _catalog_match_for_span,
    _resume_report_metadata,
    _final_referenced_spans,
    _aggregate_state,
)

def make_hr_nodes(deps: EngineDeps):
    store = deps.store
    bundle = deps.bundle
    registry = deps.registry
    rubric = bundle.rubric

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

    return {
        "hr_gate": hr_gate,
    }
