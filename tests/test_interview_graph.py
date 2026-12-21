"""场景二模拟面试图（P0-G3-5）契约测试。

覆盖：
- 节点清单（12 节点 = 11 主链 + fallback_plan）、边与条件边、should_end 不是节点；
- 两处 interrupt（await_answer / hr_decide）；待定循环、淘汰理由必填+审计、通过→END；
- 非法 resume 值不破坏图状态、可再次正确 resume；
- thread_id = interview:{interview_id}；AsyncSqliteSaver 落库后跨连接恢复；
- 人设选项 A：3 种人设同题同答动作序列/评分完全一致，仅表达不同；未知人设拒绝；
  判断类节点源码不读 persona_id。
"""
from __future__ import annotations

import dataclasses
import inspect
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.core.db import connect_sqlite
from app.engine import interview_graph as ig
from app.engine.interview_graph import (
    INTERVIEW_AUX_NODES,
    INTERVIEW_JUDGMENT_NODES,
    INTERVIEW_MAIN_CHAIN,
    INTERVIEW_NODE_NAMES,
    PERSONA_STYLES,
    analyze_answer_node,
    build_interview_graph,
    compose_reply_node,
    evaluate_answer_node,
    fallback_plan_node,
    init_interview_node,
    persona_prompt_hash,
    plan_turn_node,
    route_after_evaluate,
    route_after_validate,
    should_end,
    thread_id_for_interview,
    update_state_node,
    validate_persona,
    validate_turn_plan_node,
)
from app.engine.interview_state import InterviewState

pytestmark = [pytest.mark.m0_contract, pytest.mark.unit]

LONG_ANSWER = (
    "我在上一家公司负责订单服务重构，通过引入异步队列与分库分表，把 P99 延迟从 800ms 降到 120ms，"
    "并补齐了监控与压测流程，连续 6 个月没有出现 P1 故障，团队复用了这套方案。"
)
LONG_ANSWER_2 = (
    "我们团队用 pytest 加 CI 流水线和代码评审卡点来保证质量，覆盖率从 42% 提升到 86%，"
    "线上缺陷率下降了约 35%，每次发布都有灰度与回滚预案，所有指标都能在仪表盘复盘。"
)

QUESTIONS = {
    "questions": [
        {"id": "q1", "question": "介绍一个你解决过的最有挑战的技术问题", "dimension_id": "problem_solving"},
        {"id": "q2", "question": "你如何保证交付质量", "dimension_id": "coding_quality"},
    ]
}


def _init_state(persona: str = "strict_tech_director", interview_id: str = "iv-1") -> dict[str, Any]:
    return {
        "interview_id": interview_id,
        "application_id": "app-1",
        "persona_id": persona,
        "question_set": QUESTIONS,
    }


def _cfg(interview_id: str = "iv-1") -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id_for_interview(interview_id)}}


def _interrupt_value(state: dict[str, Any]) -> dict[str, Any]:
    intr = state.get("__interrupt__")
    assert intr, "expected graph to be interrupted"
    return intr[0].value


async def _run_to_hr_decide(graph, interval_id: str = "iv-1", answers=None, persona: str = "strict_tech_director"):
    """驱动一场面试到 hr_decide interrupt，返回 (final_state, replies, resume_values)。"""
    answers = list(answers or ["我做了3年", LONG_ANSWER, LONG_ANSWER_2])
    cfg = _cfg(interval_id)
    state = await graph.ainvoke(_init_state(persona, interval_id), cfg)
    replies: list[str] = []
    asked: list[str] = []
    idx = 0
    while True:
        val = _interrupt_value(state)
        if val["type"] == "hr_decide":
            return state, replies, asked
        assert val["type"] == "await_answer"
        asked.append(val["question_id"])
        state = await graph.ainvoke(Command(resume=answers[idx]), cfg)
        idx += 1
        if state.get("reply"):
            replies.append(state["reply"])


# --------------------------------------------------------------------------- #
# 1. 静态契约：节点 / 边 / 条件边 / should_end
# --------------------------------------------------------------------------- #
def test_graph_contract_nodes_edges(bundle):
    graph = build_interview_graph(bundle, checkpointer=InMemorySaver())
    gg = graph.get_graph()
    nodes = {n for n in gg.nodes if not n.startswith("__")}
    assert nodes == set(INTERVIEW_NODE_NAMES)
    assert len(nodes) == 12
    assert len(INTERVIEW_MAIN_CHAIN) == 11
    assert INTERVIEW_AUX_NODES == ("fallback_plan",)
    assert "should_end" not in nodes  # should_end 是条件边判定，不是节点
    assert "init_interview" not in nodes - set(INTERVIEW_NODE_NAMES)

    cond = {(e.source, e.target) for e in gg.edges if getattr(e, "conditional", False)}
    assert cond == {
        ("evaluate_answer", "aggregate_dimensions"),
        ("evaluate_answer", "await_answer"),
        ("validate_turn_plan", "compose_reply"),
        ("validate_turn_plan", "fallback_plan"),
    }
    static = {(e.source, e.target) for e in gg.edges if not getattr(e, "conditional", False)}
    for pair in [
        ("__start__", "init_interview"),
        ("init_interview", "await_answer"),
        ("await_answer", "analyze_answer"),
        ("analyze_answer", "plan_turn"),
        ("plan_turn", "validate_turn_plan"),
        ("fallback_plan", "compose_reply"),
        ("compose_reply", "update_state"),
        ("update_state", "evaluate_answer"),
        ("aggregate_dimensions", "final_report"),
        ("final_report", "hr_decide"),
        ("hr_decide", "__end__"),
    ]:
        assert pair in static, pair
    assert callable(should_end)
    assert not inspect.iscoroutinefunction(should_end)
    assert ig.thread_id_for_interview("abc") == "interview:abc"


def test_two_interrupt_sites_present(bundle):
    """await_answer 与 hr_decide 两处 interrupt 是冻结口径。"""
    import app.engine.interview_graph as mod

    src = inspect.getsource(mod)
    assert "def await_answer_node" in src
    assert "def hr_decide_node" in src
    await_src = inspect.getsource(ig.await_answer_node)
    hr_src = inspect.getsource(ig.hr_decide_node)
    assert "interrupt(" in await_src
    assert "interrupt(" in hr_src
    # 其余节点不得调用 interrupt
    for name in INTERVIEW_NODE_NAMES:
        if name in ("await_answer", "hr_decide"):
            continue
        assert "interrupt(" not in inspect.getsource(getattr(mod, f"{name}_node")), name


# --------------------------------------------------------------------------- #
# 2. thread_id / persona / 初始化校验
# --------------------------------------------------------------------------- #
async def test_init_sets_thread_id_and_validates(bundle):
    st = await init_interview_node(_init_state(), bundle)  # type: ignore[arg-type]
    assert st["thread_id"] == "interview:iv-1"
    assert st["turn_no"] == 0
    assert st["total_turns_max"] == 12
    assert st["current_question_id"] == "q1"

    bad_thread = _init_state()
    bad_thread["thread_id"] = "interview:someone-else"
    with pytest.raises(ValueError, match="thread_id"):
        await init_interview_node(bad_thread, bundle)  # type: ignore[arg-type]

    empty_id = _init_state(interview_id="")
    with pytest.raises(ValueError, match="interview_id"):
        await init_interview_node(empty_id, bundle)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="未知人设"):
        await init_interview_node(_init_state(persona="ghost"), bundle)  # type: ignore[arg-type]

    no_q = {"interview_id": "iv-2", "persona_id": "strict_tech_director", "question_set": {"questions": []}}
    with pytest.raises(ValueError, match="question_set"):
        await init_interview_node(no_q, bundle)  # type: ignore[arg-type]


def test_validate_persona_whitelist(bundle):
    for pid in PERSONA_STYLES:
        assert validate_persona(bundle, pid) == pid
    with pytest.raises(ValueError):
        validate_persona(bundle, "unknown")
    with pytest.raises(ValueError):
        validate_persona(bundle, None)


async def test_unknown_persona_rejected_by_graph(bundle):
    graph = build_interview_graph(bundle, checkpointer=InMemorySaver())
    with pytest.raises(ValueError, match="未知人设"):
        await graph.ainvoke(_init_state(persona="ghost"), _cfg())


def test_should_end_condition():
    assert should_end({"ending": True}) is True
    assert should_end({"next_action": "end_interview"}) is True
    assert should_end({"total_turns_max": 4, "turn_no": 4}) is True
    assert should_end({"total_turns_max": 4, "turn_no": 3, "next_action": "ask_new"}) is False
    assert route_after_evaluate({"ending": True}) == "aggregate_dimensions"
    assert route_after_evaluate({"ending": False, "next_action": "ask_new", "total_turns_max": 4, "turn_no": 1}) == "await_answer"


# --------------------------------------------------------------------------- #
# 3. 全流程：await_answer → ... → hr_decide；待定循环 / 淘汰理由 / 通过
# --------------------------------------------------------------------------- #
async def test_end_to_end_pending_loop_reject_reason_and_audit(bundle):
    graph = build_interview_graph(bundle, checkpointer=InMemorySaver())
    state, replies, asked = await _run_to_hr_decide(graph)
    assert state["thread_id"] == "interview:iv-1"
    assert asked == ["q1", "q1", "q2"]  # q1 被追问 1 次后进入 q2
    assert state["action_history"] == ["probe_evidence", "ask_new", "end_interview"]
    assert state["final_report"] is not None
    assert state["final_report"]["interview_id"] == "iv-1"
    assert state["final_report"]["persona_snapshot"]["persona_id"] == "strict_tech_director"
    assert state["dimensions"] == {"problem_solving": state["dimensions"]["problem_solving"], "coding_quality": state["dimensions"]["coding_quality"]}
    assert state["dimensions"]["problem_solving"] is not None
    assert state["dimensions"]["coding_quality"] is not None

    # 待定 → 循环 interrupt，不结束
    state = await graph.ainvoke(Command(resume={"decision": "待定", "reason": "需要再对比"}), _cfg())
    val = _interrupt_value(state)
    assert val["type"] == "hr_decide"
    assert val["pending_rounds"] == 1

    # 淘汰但理由为空/空白 → 拒绝并重新 interrupt，不结束
    state = await graph.ainvoke(Command(resume={"decision": "淘汰", "reason": "   "}), _cfg())
    val = _interrupt_value(state)
    assert val["type"] == "hr_decide"
    assert "淘汰必须填写非空理由" in (val.get("error") or "")
    assert not state.get("hr_decision")

    # 非法 decision → 同样拒绝
    state = await graph.ainvoke(Command(resume={"decision": "录用", "reason": "x"}), _cfg())
    val = _interrupt_value(state)
    assert "decision" in (val.get("error") or "")

    # 合法淘汰 → 非空理由 + 审计 → END
    state = await graph.ainvoke(Command(resume={"decision": "淘汰", "reason": "证据不足，稳定性存疑"}), _cfg())
    assert not state.get("__interrupt__")
    assert state["hr_decision"]["decision"] == "淘汰"
    assert state["hr_decision"]["final"] is True
    audit = state["audit"]
    assert audit == [
        {"action": "hr_decide_pending", "decision": "待定", "reason": "需要再对比", "pending_rounds": 1},
        {"action": "hr_decide_final", "decision": "淘汰", "reason": "证据不足，稳定性存疑"},
    ]
    snapshot = await graph.aget_state(_cfg())
    assert snapshot.next == ()


async def test_end_to_end_pass_after_two_pending(bundle):
    graph = build_interview_graph(bundle, checkpointer=InMemorySaver())
    await _run_to_hr_decide(graph, "iv-pass")
    state = await graph.ainvoke(Command(resume={"decision": "待定"}), _cfg("iv-pass"))
    state = await graph.ainvoke(Command(resume={"decision": "待定", "reason": "等复试"}), _cfg("iv-pass"))
    val = _interrupt_value(state)
    assert val["pending_rounds"] == 2
    state = await graph.ainvoke(Command(resume={"decision": "通过", "reason": "综合达标"}), _cfg("iv-pass"))
    assert not state.get("__interrupt__")
    assert state["hr_decision"] == {
        "decision": "通过",
        "reason": "综合达标",
        "final": True,
        "pending_rounds": 2,
    }
    final_audit = state["audit"][-1]
    assert final_audit == {"action": "hr_decide_final", "decision": "通过", "reason": "综合达标"}


async def test_empty_answer_resume_reinterrupts_then_recovers(bundle):
    graph = build_interview_graph(bundle, checkpointer=InMemorySaver())
    cfg = _cfg("iv-bad")
    state = await graph.ainvoke(_init_state(interview_id="iv-bad"), cfg)
    val = _interrupt_value(state)
    assert val["type"] == "await_answer"
    assert val["turn_no"] == 1

    for bad in ("", "   ", {"answer": ""}, 123):
        state = await graph.ainvoke(Command(resume=bad), cfg)
        val = _interrupt_value(state)
        assert val["type"] == "await_answer"
        assert val["error"]
        assert state.get("turn_no", 0) == 0
        assert state.get("answers", []) == []

    # resume=None 在 LangGraph 1.3.5 由框架层直接拒绝（不会到达节点），且不破坏已保存状态
    with pytest.raises(Exception):
        await graph.ainvoke(Command(resume=None), cfg)
    state = await graph.aget_state(cfg)
    assert state.values["turn_no"] == 0

    state = await graph.ainvoke(Command(resume="我做了3年"), cfg)
    val = _interrupt_value(state)
    assert val["type"] == "await_answer"
    assert val["error"] is None
    assert state["turn_no"] == 1
    assert state["answers"] == [{"turn_no": 1, "question_id": "q1", "answer": "我做了3年"}]


# --------------------------------------------------------------------------- #
# 4. AsyncSqliteSaver 落库 + 跨连接恢复（模拟进程重启）
# --------------------------------------------------------------------------- #
@pytest.mark.integration
async def test_sqlite_checkpointer_persists_and_resumes(tmp_path, bundle):
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    db_path = tmp_path / "checkpoints.sqlite"
    conn = await connect_sqlite(db_path, 5000)
    saver = AsyncSqliteSaver(conn)
    await saver.setup()
    graph = build_interview_graph(bundle, checkpointer=saver)
    await _run_to_hr_decide(graph, "iv-sqlite", ["我做了3年", LONG_ANSWER, LONG_ANSWER_2])
    await conn.close()

    # 重新打开连接与图（模拟进程重启），同一 thread_id 恢复
    conn2 = await connect_sqlite(db_path, 5000)
    saver2 = AsyncSqliteSaver(conn2)
    await saver2.setup()
    graph2 = build_interview_graph(bundle, checkpointer=saver2)
    cfg = _cfg("iv-sqlite")
    snap = await graph2.aget_state(cfg)
    assert snap.values["interview_id"] == "iv-sqlite"
    assert snap.values["thread_id"] == "interview:iv-sqlite"
    assert snap.values["final_report"] is not None

    state = await graph2.ainvoke(Command(resume={"decision": "待定", "reason": "复核"}), cfg)
    val = _interrupt_value(state)
    assert val["type"] == "hr_decide"
    assert val["pending_rounds"] == 1

    state = await graph2.ainvoke(Command(resume={"decision": "通过", "reason": "通过复核"}), cfg)
    assert not state.get("__interrupt__")
    assert state["hr_decision"]["decision"] == "通过"
    await conn2.close()

    # checkpointer 数据确实落盘
    import sqlite3

    raw = sqlite3.connect(str(db_path))
    try:
        tables = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "checkpoints" in tables
        cnt = raw.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0]
        assert cnt > 0
    finally:
        raw.close()


@pytest.mark.integration
async def test_two_threads_isolated(tmp_path, bundle):
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    conn = await connect_sqlite(tmp_path / "cp.sqlite", 5000)
    saver = AsyncSqliteSaver(conn)
    await saver.setup()
    graph = build_interview_graph(bundle, checkpointer=saver)
    await _run_to_hr_decide(graph, "iv-A", ["我做了3年", LONG_ANSWER, LONG_ANSWER_2])
    await _run_to_hr_decide(graph, "iv-B", [LONG_ANSWER, LONG_ANSWER_2], persona="friendly_hr")
    snap_a = await graph.aget_state(_cfg("iv-A"))
    snap_b = await graph.aget_state(_cfg("iv-B"))
    assert snap_a.values["interview_id"] == "iv-A"
    assert snap_b.values["interview_id"] == "iv-B"
    assert snap_a.values["persona_id"] == "strict_tech_director"
    assert snap_b.values["persona_id"] == "friendly_hr"
    assert snap_a.values["action_history"] != snap_b.values["action_history"]
    await conn.close()


# --------------------------------------------------------------------------- #
# 5. 人设选项 A：动作/评分一致，仅表达不同；判断节点不读 persona
# --------------------------------------------------------------------------- #
async def test_personas_change_style_only(bundle):
    results: dict[str, dict[str, Any]] = {}
    answers = ["我做了3年", LONG_ANSWER, LONG_ANSWER_2]
    for persona in PERSONA_STYLES:
        graph = build_interview_graph(bundle, checkpointer=InMemorySaver())
        state, replies, asked = await _run_to_hr_decide(graph, f"iv-{persona}", answers, persona=persona)
        results[persona] = {
            "action_history": state["action_history"],
            "asked": asked,
            "scores": [(s["question_id"], s["score"]) for s in state["question_scores"]],
            "dimensions": state["dimensions"],
            "recommendation": state["final_report"]["recommendation"],
            "replies": replies,
        }
    base = results["strict_tech_director"]
    for persona, res in results.items():
        assert res["action_history"] == base["action_history"], persona
        assert res["asked"] == base["asked"], persona
        assert res["scores"] == base["scores"], persona
        assert res["dimensions"] == base["dimensions"], persona
        assert res["recommendation"] == base["recommendation"], persona
        assert res["replies"] != base["replies"] or persona == "strict_tech_director"
    # 三种人设表达互不相同
    first_replies = {p: tuple(r["replies"]) for p, r in results.items()}
    assert len(set(first_replies.values())) == len(PERSONA_STYLES)
    # prompt_hash 可复现且互不相同
    hashes = {p: persona_prompt_hash(p) for p in PERSONA_STYLES}
    assert len(set(hashes.values())) == len(PERSONA_STYLES)
    assert hashes["friendly_hr"] == persona_prompt_hash("friendly_hr")


def test_judgment_nodes_do_not_read_persona():
    for name in INTERVIEW_JUDGMENT_NODES:
        fn = getattr(ig, f"{name}_node")
        src = inspect.getsource(fn).lower()
        assert "persona" not in src, f"{name} 不得读取 persona"
        assert "reply_style" not in src, f"{name} 不得注入风格"
        assert "人设" not in inspect.getsource(fn), f"{name} 不得注入人设"
    compose_src = inspect.getsource(compose_reply_node)
    assert "persona" in compose_src
    assert "PERSONA_STYLES" in compose_src


# --------------------------------------------------------------------------- #
# 6. fallback_plan：非法计划被拦下并产出兜底计划
# --------------------------------------------------------------------------- #
async def test_validate_plan_rejects_and_fallback(bundle):
    questions = QUESTIONS["questions"]
    base_state: InterviewState = {
        "interview_id": "iv-fb",
        "thread_id": "interview:iv-fb",
        "persona_id": "strict_tech_director",
        "questions": questions,
        "current_question_id": "q1",
        "answered_question_id": "q1",
        "q_index": 0,
        "turn_no": 1,
        "follow_up_count": 2,  # 已用满单题追问预算
        "total_turns_max": 12,
        "action_history": [],
        "answers": [],
        "turns": [],
        "question_scores": [],
        "audit": [],
    }
    # 1) 超追问预算的 follow_up 被拒
    bad = {**base_state, "turn_plan": {"action": "follow_up", "question_id": "q1", "rationale": "x"}}
    res = await validate_turn_plan_node(bad, bundle)  # type: ignore[arg-type]
    assert res["plan_valid"] is False
    assert any("追问预算" in r for r in res["plan_reasons"])
    assert res["fallback_plan"]["action"] == "ask_new"
    assert res["fallback_plan"]["question_id"] == "q2"
    assert route_after_validate({**bad, **res}) == "fallback_plan"
    fb = await fallback_plan_node({**bad, **res}, bundle)  # type: ignore[arg-type]
    assert fb["validated_plan"]["action"] == "ask_new"
    assert fb["plan_source"] == "fallback_plan"

    # 2) 不在白名单的动作被拒
    bad2 = {**base_state, "follow_up_count": 0, "turn_plan": {"action": "hack_score", "question_id": "q1"}}
    res2 = await validate_turn_plan_node(bad2, bundle)  # type: ignore[arg-type]
    assert res2["plan_valid"] is False
    assert any("白名单" in r for r in res2["plan_reasons"])

    # 3) ask_new 指向错误题号被拒
    bad3 = {**base_state, "follow_up_count": 0, "turn_plan": {"action": "ask_new", "question_id": "q1"}}
    res3 = await validate_turn_plan_node(bad3, bundle)  # type: ignore[arg-type]
    assert res3["plan_valid"] is False
    assert any("下一题" in r for r in res3["plan_reasons"])

    # 4) 有剩余题且未到总轮次上限时 end_interview 被拒
    bad4 = {**base_state, "follow_up_count": 0, "turn_plan": {"action": "end_interview", "question_id": None}}
    res4 = await validate_turn_plan_node(bad4, bundle)  # type: ignore[arg-type]
    assert res4["plan_valid"] is False
    assert any("end_interview" in r for r in res4["plan_reasons"])

    # 5) 合法计划直接通过
    good = {**base_state, "follow_up_count": 0, "turn_plan": {"action": "ask_new", "question_id": "q2"}}
    res5 = await validate_turn_plan_node(good, bundle)  # type: ignore[arg-type]
    assert res5["plan_valid"] is True
    assert res5["validated_plan"]["action"] == "ask_new"
    assert route_after_validate({**good, **res5}) == "compose_reply"


async def test_plan_turn_is_pure_and_budget_aware(bundle):
    state: InterviewState = {
        "questions": QUESTIONS["questions"],
        "q_index": 0,
        "current_question_id": "q1",
        "turn_no": 0,
        "follow_up_count": 0,
        "total_turns_max": 12,
        "analysis": {"needs_follow_up": True, "has_metric": False},
    }
    plan1 = await plan_turn_node(state, bundle)  # type: ignore[arg-type]
    assert plan1["turn_plan"]["action"] == "follow_up"
    assert plan1["turn_plan"]["question_id"] == "q1"

    state2 = {**state, "analysis": {"needs_follow_up": True, "has_metric": True}}
    plan2 = await plan_turn_node(state2, bundle)  # type: ignore[arg-type]
    assert plan2["turn_plan"]["action"] == "probe_evidence"

    state3 = {**state, "analysis": {"needs_follow_up": False, "has_metric": True}}
    plan3 = await plan_turn_node(state3, bundle)  # type: ignore[arg-type]
    assert plan3["turn_plan"]["action"] == "ask_new"
    assert plan3["turn_plan"]["question_id"] == "q2"

    state4 = {**state, "q_index": 1, "current_question_id": "q2", "analysis": {"needs_follow_up": False}}
    plan4 = await plan_turn_node(state4, bundle)  # type: ignore[arg-type]
    assert plan4["turn_plan"]["action"] == "end_interview"

    state5 = {**state, "turn_no": 11, "total_turns_max": 12, "analysis": {"needs_follow_up": False}}
    plan5 = await plan_turn_node(state5, bundle)  # type: ignore[arg-type]
    assert plan5["turn_plan"]["action"] == "end_interview"


# --------------------------------------------------------------------------- #
# 7. 未考察维度：不臆造分数，显式标「未充分考察」
# --------------------------------------------------------------------------- #
async def test_uncovered_dimension_labeled_not_fabricated(bundle):
    cfg_interview = dict(bundle.interview)
    cfg_interview["total_turns_max"] = 2
    bundle2 = dataclasses.replace(bundle, interview=cfg_interview)
    graph = build_interview_graph(bundle2, checkpointer=InMemorySaver())
    cfg = _cfg("iv-uncovered")
    state = await graph.ainvoke(_init_state(interview_id="iv-uncovered"), cfg)
    assert _interrupt_value(state)["type"] == "await_answer"
    state = await graph.ainvoke(Command(resume="我做了3年"), cfg)
    assert _interrupt_value(state)["type"] == "await_answer"
    state = await graph.ainvoke(Command(resume="我还是只做了3年"), cfg)
    val = _interrupt_value(state)
    assert val["type"] == "hr_decide"
    assert state["dimensions"]["problem_solving"] is not None
    assert state["dimensions"]["coding_quality"] is None
    assert state["unexamined_items"] == ["coding_quality:未充分考察"]
    report = state["final_report"]
    assert report["dimension_scores"]["coding_quality"] is None
    assert "coding_quality:未充分考察" in report["unexamined_items"]


# --------------------------------------------------------------------------- #
# 8. compose_reply 只改表达：校验失败时不改动作（独立调用）
# --------------------------------------------------------------------------- #
async def test_compose_reply_does_not_change_action(bundle):
    state: InterviewState = {
        "persona_id": "friendly_hr",
        "questions": QUESTIONS["questions"],
        "current_question_id": "q1",
        "turn_no": 0,
        "validated_plan": {"action": "ask_new", "question_id": "q1", "rationale": "r"},
    }
    out = await compose_reply_node(state, bundle)  # type: ignore[arg-type]
    assert out["pending_action"] == "ask_new"
    assert out["pending_question_id"] == "q1"
    assert out["reply_style"]["persona_id"] == "friendly_hr"
    assert QUESTIONS["questions"][0]["question"] in out["reply"]

    state_bad: InterviewState = {**state, "persona_id": "ghost"}
    with pytest.raises(ValueError, match="未知人设"):
        await compose_reply_node(state_bad, bundle)  # type: ignore[arg-type]


async def test_update_state_and_evaluate_follow_plan(bundle):
    state: InterviewState = {
        "questions": QUESTIONS["questions"],
        "q_index": 0,
        "current_question_id": "q1",
        "answered_question_id": "q1",
        "turn_no": 0,
        "follow_up_count": 0,
        "follow_up_total": 0,
        "total_turns_max": 12,
        "answer": "我做了3年",
        "reply": "请补充",
        "validated_plan": {"action": "probe_evidence", "question_id": "q1"},
        "answers": [],
        "turns": [],
        "action_history": [],
        "question_scores": [],
        "audit": [],
    }
    upd = await update_state_node(state, bundle)  # type: ignore[arg-type]
    assert upd["turn_no"] == 1
    assert upd["follow_up_count"] == 1
    assert upd["follow_up_total"] == 1
    assert upd["q_index"] == 0
    assert upd["current_question_id"] == "q1"
    assert upd["next_action"] == "probe_evidence"
    assert upd["action_history"] == ["probe_evidence"]
    assert upd["answers"][0]["answer"] == "我做了3年"
    assert upd["turns"][0]["action"] == "probe_evidence"

    ev = await evaluate_answer_node({**state, **upd}, bundle)  # type: ignore[arg-type]
    assert ev["question_scores"][0]["question_id"] == "q1"
    assert 0 <= ev["question_scores"][0]["score"] <= 10
    assert should_end({**state, **upd, **ev}) is False

    # ask_new 推进题号并重置单题追问计数
    upd2 = await update_state_node(
        {**state, "validated_plan": {"action": "ask_new", "question_id": "q2"}, "follow_up_count": 2}, bundle  # type: ignore[arg-type]
    )
    assert upd2["q_index"] == 1
    assert upd2["current_question_id"] == "q2"
    assert upd2["follow_up_count"] == 0
    assert upd2["next_action"] == "ask_new"
    assert should_end({**state, **upd2}) is False

    # end_interview 置 ending/next_action → should_end 为真
    upd3 = await update_state_node(
        {**state, "validated_plan": {"action": "end_interview", "question_id": None}}, bundle  # type: ignore[arg-type]
    )
    assert upd3["ending"] is True
    assert upd3["next_action"] == "end_interview"
    assert should_end({**state, **upd3}) is True

# --------------------------------------------------------------------------- #
# 9. 终评覆盖门控：只答一题/提前结束不得按首题均分给推荐
# --------------------------------------------------------------------------- #
def test_score_coverage_gate_blocks_sparse_or_early_end_recommendation(bundle):
    assert bundle.interview["min_dimension_coverage_for_recommendation"] == 0.5
    sparse = {f"d{i:02d}": (8.0 if i <= 2 else None) for i in range(1, 12)}
    gate = ig._score_coverage_gate(
        sparse,
        bundle,
        avg=8.0,
        early_end=False,
        strong_threshold=8.0,
        recommend_threshold=6.5,
        pending_threshold=4.5,
    )
    assert gate["recommendation"] == "待定"
    assert gate["score_status"] == "insufficient_coverage"
    assert gate["score_confidence"] == "low"
    assert gate["average_score_label"] == "已考察维度均分"
    assert gate["score_coverage"]["scored_dimensions"] == 2
    assert gate["score_coverage"]["total_dimensions"] == 11
    assert gate["score_coverage"]["sufficient_for_recommendation"] is False

    early = ig._score_coverage_gate(
        {f"d{i:02d}": 9.0 for i in range(1, 12)},
        bundle,
        avg=9.0,
        early_end=True,
        strong_threshold=8.0,
        recommend_threshold=6.5,
        pending_threshold=4.5,
    )
    assert early["recommendation"] == "待定"
    assert early["score_status"] == "early_end"
    assert early["score_coverage"]["sufficient_for_recommendation"] is False

    partial_high = ig._score_coverage_gate(
        {f"d{i:02d}": (9.0 if i <= 6 else None) for i in range(1, 12)},
        bundle,
        avg=9.0,
        early_end=False,
        strong_threshold=8.0,
        recommend_threshold=6.5,
        pending_threshold=4.5,
    )
    assert partial_high["recommendation"] == "推荐"
    assert partial_high["score_status"] == "ok"
    assert partial_high["score_confidence"] == "medium"

    # 阈值来自 config/interview.yaml：提高到 0.75 后同一 6/11 覆盖应被门控为待定
    strict_bundle = dataclasses.replace(
        bundle, interview={**bundle.interview, "min_dimension_coverage_for_recommendation": 0.75}
    )
    strict = ig._score_coverage_gate(
        {f"d{i:02d}": (9.0 if i <= 6 else None) for i in range(1, 12)},
        strict_bundle,
        avg=9.0,
        early_end=False,
        strong_threshold=8.0,
        recommend_threshold=6.5,
        pending_threshold=4.5,
    )
    assert strict["recommendation"] == "待定"
    assert strict["score_status"] == "insufficient_coverage"
    assert strict["score_coverage"]["min_coverage_ratio"] == 0.75

    full = {f"d{i:02d}": 9.0 for i in range(1, 12)}
    strong = ig._score_coverage_gate(
        full,
        bundle,
        avg=9.0,
        early_end=False,
        strong_threshold=8.0,
        recommend_threshold=6.5,
        pending_threshold=4.5,
    )
    assert strong["recommendation"] == "强烈推荐"
    assert strong["score_confidence"] == "high"
    risky = ig._score_coverage_gate(
        full,
        bundle,
        avg=9.0,
        early_end=False,
        strong_threshold=8.0,
        recommend_threshold=6.5,
        pending_threshold=4.5,
        has_high_risk=True,
    )
    assert risky["recommendation"] == "推荐"


async def test_early_end_notice_skips_evaluation_and_reports_insufficient(bundle):
    graph = build_interview_graph(bundle, checkpointer=InMemorySaver())
    cfg = _cfg("iv-early-notice")
    state = await graph.ainvoke(_init_state(interview_id="iv-early-notice"), cfg)
    assert _interrupt_value(state)["type"] == "await_answer"
    state = await graph.ainvoke(Command(resume=LONG_ANSWER), cfg)
    assert len(state.get("question_scores") or []) == 1
    state = await graph.ainvoke(
        Command(
            resume={
                "answer": "候选人主动提前结束面试",
                "early_end": True,
                "skip_evaluation": True,
            }
        ),
        cfg,
    )
    val = _interrupt_value(state)
    assert val["type"] == "hr_decide"
    assert len(state.get("question_scores") or []) == 1, "结束提示语不得被当成答案评分"
    report = state["final_report"]
    assert report["recommendation"] == "待定"
    assert report["score_status"] == "early_end"
    assert report["turn_count"] == 1, "报告轮次只计真实回答，不计收尾提示"
    assert report["score_coverage"]["scored_dimensions"] == 1
    assert report["score_coverage"]["total_dimensions"] == 2
    assert report["score_coverage"]["sufficient_for_recommendation"] is False
    assert "提前结束" in report["recommendation_reason"]
