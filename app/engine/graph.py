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

from typing import Any

from langgraph.graph import END, START, StateGraph

from app.domain.enums import HardGateStatus, RunStatus
from app.engine.nodes.common import (
    EngineDeps,
    SCENE1_AUX_NODES,
    SCENE1_MAIN_NODES,
    SCENE1_NODE_NAMES,
    _ctx,
    _default_decision_id,
    _final_referenced_spans,
    _parse_hr_decision,
    _record_screening_feedback,
    _resume_report_metadata,
    _thread_id,
    _validator_cfg,
)
from app.engine.nodes.hr import make_hr_nodes
from app.engine.nodes.ingestion import make_ingestion_nodes
from app.engine.nodes.matching import make_matching_nodes
from app.engine.nodes.questions import make_questions_nodes
from app.engine.state import ScreeningState
from app.engine.step_recorder import wrap_node_with_recorder

__all__ = [
    "EngineDeps", "SCENE1_MAIN_NODES", "SCENE1_AUX_NODES", "SCENE1_NODE_NAMES",
    "build_screening_graph", "_make_nodes", "_after_ingest", "_after_extract",
    "_after_hard_filter", "_after_match", "_after_evidence_verify",
    "_after_blue_team_reflect", "_after_hr_gate", "_after_validate",
]


def _make_nodes(deps: EngineDeps):
    """聚合各节点组工厂（B2 拆分后仅做装配）。"""
    nodes = {}
    for factory in (make_ingestion_nodes, make_matching_nodes, make_hr_nodes, make_questions_nodes):
        nodes.update(factory(deps))
    return nodes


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
