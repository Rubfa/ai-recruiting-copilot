"""场景一筛选图节点：ingestion（B2 自 graph.py 拆出，行为不变）。"""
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

def make_ingestion_nodes(deps: EngineDeps):
    store = deps.store
    bundle = deps.bundle
    registry = deps.registry
    rubric = bundle.rubric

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

    return {
        "ingest_parse": ingest_parse,
        "extract_profile": extract_profile,
        "hard_filter": hard_filter_node,
        "rejected_hard_gate": rejected_hard_gate,
        "needs_manual_education": needs_manual_education,
    }
