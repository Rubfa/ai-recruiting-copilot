"""场景一筛选图节点：questions（B2 自 graph.py 拆出，行为不变）。"""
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

def make_questions_nodes(deps: EngineDeps):
    store = deps.store
    bundle = deps.bundle
    registry = deps.registry
    rubric = bundle.rubric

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

    return {
        "question_gen": question_gen,
        "question_validate": question_validate,
        "question_supplement": question_supplement,
        "lock_question_set": lock_question_set,
        "persist_and_notify": persist_and_notify,
    }
