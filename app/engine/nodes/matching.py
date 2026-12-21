"""场景一筛选图节点：matching（B2 自 graph.py 拆出，行为不变）。"""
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

def make_matching_nodes(deps: EngineDeps):
    store = deps.store
    bundle = deps.bundle
    registry = deps.registry
    rubric = bundle.rubric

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
            # 失败态最小重试审计：仅透传白名单安全字段（计数/错误码/脱敏摘要），不含原文/PII
            fail_meta: dict[str, Any] | None = None
            err_obj = getattr(extract_res, "error", None)
            audit_payload = getattr(err_obj, "audit", None)
            if isinstance(audit_payload, dict) and isinstance(audit_payload.get("resume_evidence_meta"), dict):
                fail_meta = dict(audit_payload["resume_evidence_meta"])
            return {
                "status": RunStatus.ERROR.value,
                "error": err,
                "dimensions": None,
                "terminal_payload": {"error": err},
                "resume_evidence_bundle": None,
                "resume_section_meta": None,
                "resume_evidence_meta": fail_meta,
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
        # 默认同步链路不再调用 evidence-audit（audit-p0 摘出）；
        # 资产保留供离线/显式直调，state 字段保留可选以兼容旁听，默认置 None。
        # 正常路径：写回评分，并初始化“证据修复”计数器与待修清单
        return {
            **extract_state,
            "dimensions": dims,  # 11 维评分（证据还未回验，下一节点查）
            "repair_attempts": 0,  # 证据修复次数从 0 开始（上限由配置控制）
            "repair_misses": [],  # 待修证据清单，初始为空
            "match_prompt_version": res.meta.prompt_version,  # 记录初评用的 prompt 版本（审计）
            "match_prompt_hash": res.meta.prompt_hash,  # 记录初评用的 prompt 模板哈希（真实 sha256）
            "match_model": res.meta.model,  # 记录初评用的模型（审计）
            "evidence_audit": None,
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

    return {
        "match_draft": match_draft,
        "evidence_verify": evidence_verify,
        "repair_evidence": repair_evidence,
        "aggregate_score": aggregate_score,
        "blue_team_reflect": blue_team_reflect,
    }
