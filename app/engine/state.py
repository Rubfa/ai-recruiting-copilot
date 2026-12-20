"""场景一筛选图的 State 定义（TypedDict，全部字段 JSON 可序列化，便于 AsyncSqliteSaver 持久化）。"""
from __future__ import annotations

from typing import Any, TypedDict


class ScreeningState(TypedDict, total=False):
    # ---- 冻结头 ----
    thread_id: str
    parent_run_id: str
    persona_id: str | None
    phase: str
    next_action: str

    # ---- 输入（运行开始冻结） ----
    application_id: str
    run_version: int
    job: dict[str, Any]            # JobSpec.model_dump(mode="json") 序列化结果
    resume_doc_id: str
    resume_text: str               # 直接文本输入（与 resume_path 二选一）
    resume_path: str               # 文件路径输入（txt/md/docx/pdf）
    config_snapshot: dict[str, Any]
    rerun_from: str | None         # 驳回新版本：match_draft | extract_profile

    # ---- ingest_parse 文档解析入库 ----
    parsed: dict[str, Any] | None
    parsed_text: str
    llm_redacted_text: str        # 与 parsed_text 等长的 PII 脱敏视图（仅作 LLM 输入）
    injection_hits: list[str]

    # ---- extract_profile 候选人画像抽取 ----
    profile: dict[str, Any] | None
    unverified_fields: list[str]

    # ---- hard_filter 学历硬门槛筛选 ----
    hard_gate: dict[str, Any] | None
    bonus: dict[str, Any] | None

    # ---- match / evidence 匹配评分与证据回验 ----
    dimensions: list[dict[str, Any]] | None
    repair_attempts: int
    repair_misses: list[dict[str, Any]]
    # S3 P1-1：repair 本轮逐维候选白名单（dim_id -> 候选 evidence_id 列表），
    # 供 repair 装配后/evidence_verify 二次拦截，防止跨维盗取证据
    repair_candidate_whitelist: dict[str, list[str]] | None
    evidence_flags: list[str]
    evidence_ids: list[str]
    match_prompt_version: str
    match_prompt_hash: str
    match_model: str
    # 证据 v2（S2）：resume-extract 的结构化证据包、章节元数据与白名单审计元数据
    resume_evidence_bundle: dict[str, Any] | None
    resume_section_meta: list[dict[str, Any]] | None
    resume_evidence_meta: dict[str, Any] | None
    resume_extract_error: str | None
    evidence_audit: dict[str, Any] | None

    # ---- blue team / reflection 蓝军复核与反思触发 ----
    blue_review: dict[str, float | None] | None
    blue_note: str
    blue_failed: bool
    reeval_done: bool
    reflection: dict[str, Any] | None
    reflection_unresolved: bool
    route_after_reflection: str

    # ---- aggregate 聚合得分与准备题单 ----
    match_report: dict[str, Any] | None
    report_saved: bool
    required_gaps: list[str]
    gap_texts: dict[str, str]

    # ---- HR 人工门 ----
    rerun_count: int
    route_after_hr: str
    hr_decision: dict[str, Any] | None
    hr_decision_inserted: bool
    reject_new_version: int | None
    reject_new_thread_id: str | None
    reject_rerun_from: str | None
    reject_existing: bool
    reject_outcome: str | None
    terminal_payload: dict[str, Any]

    # ---- 题单 ----
    question_round: int
    question_set: dict[str, Any] | None
    # F-07：上一轮生成的题单（补题轮整份重出时作为 previous_questions 传给模型；round 0 为空）
    previous_question_set: dict[str, Any] | None
    # D-RAG-03：出题参考检索的 RAG 后端/降级状态事实（随题集落盘并供 health/报告透传）
    rag_status: dict[str, Any] | None
    validation_errors: list[str]
    previous_errors: list[str]
    route_after_validate: str

    # ---- 运行状态 ----
    status: str
    error: str | None
