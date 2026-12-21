"""场景二模拟面试图 State 定义（A-04 / P0-G3-5 冻结契约）。

冻结口径（与 docs 冻结图一致）：
- 12 节点：init_interview → await_answer → analyze_answer → plan_turn → validate_turn_plan
  → compose_reply → update_state → evaluate_answer → aggregate_dimensions → final_report
  → hr_decide，另加 1 个辅助节点 fallback_plan；
- ``should_end`` 是 evaluate_answer 的条件边判定（不是节点）；
- ``await_answer`` 与 ``hr_decide`` 两处 interrupt；
- 一场一线程：``thread_id = interview:{interview_id}``，换角/重开必须新 interview_id；
- 人设选项 A：判断类节点（analyze_answer/plan_turn/validate_turn_plan/evaluate_answer）不读 persona_id，
  仅 compose_reply 注入风格块；init_interview 仅校验白名单。
全部字段 JSON 可序列化，便于 AsyncSqliteSaver 持久化。
"""
from __future__ import annotations

from typing import Any, TypedDict


class InterviewState(TypedDict, total=False):
    # ---- 冻结契约头字段（P0-G3-1 / G3-5） ----
    thread_id: str
    application_id: str
    run_version: int
    parent_run_id: str | None
    interview_id: str
    persona_id: str
    phase: str
    phase_index: int
    next_action: str
    hr_decision: dict[str, Any] | None

    # ---- 输入/冻结快照（运行开始冻结，锁角后不随配置变更） ----
    question_set: dict[str, Any] | None   # QuestionSet.model_dump(mode="json") 序列化结果
    questions: list[dict[str, Any]]       # 归一化题单（[{id, question, dimension_id, ...}]）
    job_id: str
    persona_snapshot: dict[str, Any] | None  # 锁角快照（含 prompt_hash 与完整人设装配文本）
    config_snapshot: dict[str, Any]          # 运行开始冻结的配置快照（bundle_hash/versions）
    memory_scope: str                         # 记忆作用域：默认 session_only（不跨场继承）

    # ---- 运行态 ----
    turn_no: int                          # 已完成的问答轮数（1 起）
    q_index: int                          # 当前题在 questions 中的下标
    current_question_id: str              # 当前正在问的题
    answered_question_id: str             # 本轮刚回答的题
    answer: str                           # 本轮候选人答案（await_answer resume 值）
    follow_up_count: int                  # 当前题已追问次数
    follow_up_total: int                  # 全程追问总次数
    ending: bool
    total_turns_max: int                  # 总轮次硬上限（init_interview 从配置冻结）

    # ---- analyze_answer 分析回答 / 会话记忆（按 interview_id 隔离，仅本会话状态） ----
    analysis: dict[str, Any] | None
    memory_facts: list[dict[str, Any]]     # 结构化事实：[{fact, turn_no, quote}]
    rolling_summary: str                   # 有界滚动摘要（最近 N 条事实）
    recent_history: list[dict[str, Any]]   # 最近窗口（脱敏视图）：[{turn_no, question_id, action, answer}]
    early_end: bool                        # 候选人主动提前结束标记
    skip_evaluation: bool                  # 仅提前结束、未附带真实回答的收尾轮不评分

    # ---- plan_turn / validate_turn_plan / fallback_plan 回合规划、校验与兜底 ----
    turn_plan: dict[str, Any] | None       # plan_turn 原始提案
    validated_plan: dict[str, Any] | None  # validate 通过的计划或 fallback 计划
    plan_valid: bool | None
    plan_reasons: list[str]
    plan_source: str                       # 计划来源："plan_turn"（原计划）或 "fallback_plan"（兜底计划）

    # ---- compose_reply（唯一注入人设风格的位置） ----
    reply: str
    reply_style: dict[str, Any] | None

    # ---- update_state / 历史 ----
    pending_action: str
    pending_question_id: str | None
    action_history: list[str]             # 每轮生效动作序列（人设无关）
    answers: list[dict[str, Any]]         # 回答列表：[{turn_no, question_id, answer}]
    turns: list[dict[str, Any]]           # 回合列表：[{turn_no, question_id, action, answer, reply}]

    # ---- evaluate_answer / aggregate_dimensions 逐题评分与维度聚合 ----
    question_scores: list[dict[str, Any]]  # 逐题评分（含 quote/anchor/维度分，供报告与聚合）
    turn_evaluations: list[dict[str, Any]]  # 每轮评估明细（quote 原文回验后结果）
    evidence_refs: list[str]               # 报告证据引用（与逐题评分一致）
    evaluate_meta: dict[str, Any]          # 最近一次 evaluate Skill 的 prompt 元数据
    pending_evaluation: dict[str, Any] | None  # A3b：非终局轮次后台评估占位标记（完成后清空）
    compose_meta: dict[str, Any]           # 最近一次 compose Skill 的 prompt 元数据
    dimensions: dict[str, float | None]
    unexamined_items: list[str]
    scores: list[dict[str, Any]]           # 兼容别名：同 question_scores

    # ---- final_report 终评报告 ----
    final_report: dict[str, Any] | None

    # ---- hr_decide HR 终场决策 ----
    hr_pending_rounds: int
    audit: list[dict[str, Any]]

    # ---- 错误 ----
    error: str | None
