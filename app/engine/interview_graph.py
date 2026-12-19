"""场景二模拟面试图（LangGraph）——P0-G3-5 可直接 import/compile 的骨架。

冻结契约：
- 12 节点：init_interview → await_answer → analyze_answer → plan_turn → validate_turn_plan
  → compose_reply → update_state → evaluate_answer → aggregate_dimensions → final_report
  → hr_decide，另加 1 个辅助节点 fallback_plan；
- ``should_end`` 是 evaluate_answer 的条件边（不是节点）：true → aggregate_dimensions，false → await_answer；
- ``await_answer`` 与 ``hr_decide`` 两处 interrupt；hr_decide 终场三选项：
  通过→END、待定→循环 interrupt、淘汰→非空理由+审计→END；
- 一场一线程：``thread_id = interview:{interview_id}``，换角/重开必须新 interview_id；
- 人设选项 A（Q7）：判断类节点（analyze_answer / plan_turn / validate_turn_plan / evaluate_answer）
  不读 persona_id；仅 compose_reply 注入风格块；未知 persona 在 init_interview / compose_reply 拒绝。

M0 骨架阶段的判断/评分逻辑均为确定性代码（无真实 LLM 调用）；节点内部结构
（analyze → plan → validate → fallback → compose → update → evaluate）即为 M1/M2 的接线位。
"""
from __future__ import annotations

import hashlib
import json
import re
from functools import partial
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.core.config import ConfigBundle, load_config
from app.engine.interview_state import InterviewState

# ---------------------------------------------------------------------------
# 冻结节点清单（供契约测试与文档引用）
# ---------------------------------------------------------------------------
INTERVIEW_MAIN_CHAIN: tuple[str, ...] = (
    "init_interview",
    "await_answer",
    "analyze_answer",
    "plan_turn",
    "validate_turn_plan",
    "compose_reply",
    "update_state",
    "evaluate_answer",
    "aggregate_dimensions",
    "final_report",
    "hr_decide",
)
INTERVIEW_AUX_NODES: tuple[str, ...] = ("fallback_plan",)
INTERVIEW_NODE_NAMES: tuple[str, ...] = INTERVIEW_MAIN_CHAIN + INTERVIEW_AUX_NODES
# 判断类节点：禁止读取 persona_id / 人设风格（人设选项 A）
INTERVIEW_JUDGMENT_NODES: tuple[str, ...] = (
    "analyze_answer",
    "plan_turn",
    "validate_turn_plan",
    "evaluate_answer",
)


# ---------------------------------------------------------------------------
# 人设风格块（Q7 已拍板选项 A：只改表达，不改动作与评分）
# ---------------------------------------------------------------------------
PERSONA_STYLES: dict[str, dict[str, str]] = {
    "strict_tech_director": {
        "label": "严格技术总监",
        "opening": "我是本场面试官。请用具体事实和数据回答，不要泛泛而谈。第一题：{question}",
        "ask_new": "下一题，直接讲重点：{question}",
        "follow_up": "这个回答太笼统。就刚才的问题再具体说说：{question}",
        "probe_evidence": "你提到了数字，请说明口径、你的个人贡献和验证方式：{question}",
        "challenge_contradiction": "你的回答存在前后不一致，请解释取舍依据：{question}",
        "transition_phase": "这部分先到这里，进入下一环节：{question}",
        "end_interview": "面试结束。感谢你的时间，后续结论由 HR 通知。",
    },
    "friendly_hr": {
        "label": "亲和 HR",
        "opening": "你好，我是今天的面试官，放轻松，我们像聊天一样开始。第一个问题：{question}",
        "ask_new": "谢谢你刚才的分享，我们来看下一个问题：{question}",
        "follow_up": "谢谢，能再多讲一点点吗？我想更了解：{question}",
        "probe_evidence": "你刚才提到了一些成果，方便举个小例子说明吗？{question}",
        "challenge_contradiction": "我注意到这里和前面说的不太一样，能帮我理一理吗？{question}",
        "transition_phase": "好的，我们轻松进入下一部分：{question}",
        "end_interview": "今天的问题就到这里啦，谢谢你真诚的分享，请等待后续通知。",
    },
    "structured_hiring_manager": {
        "label": "结构化招聘经理",
        "opening": "你好，本场面试按结构化提纲进行，每道题我都会记录要点。第一题：{question}",
        "ask_new": "下一题（请按情境-任务-行动-结果组织回答）：{question}",
        "follow_up": "请按 STAR 结构补充刚才问题的行动与结果：{question}",
        "probe_evidence": "请补充可量化的结果和验证方式：{question}",
        "challenge_contradiction": "请对照之前陈述，解释矛盾点与决策依据：{question}",
        "transition_phase": "切换到下一考察维度：{question}",
        "end_interview": "结构化面试环节结束，感谢配合，评估结论将由 HR 统一反馈。",
    },
}

_FOLLOW_UP_FALLBACK = ("follow_up", "probe_evidence", "challenge_contradiction")
_NEW_QUESTION_ACTIONS = ("ask_new", "transition_phase")


def thread_id_for_interview(interview_id: str) -> str:
    """一场一线程：thread_id = interview:{interview_id}。"""
    if not isinstance(interview_id, str) or not interview_id.strip():
        raise ValueError("interview_id 不能为空")
    return f"interview:{interview_id}"


def validate_persona(bundle: ConfigBundle, persona_id: Any) -> str:
    """校验人设白名单；未知人设直接拒绝。"""
    whitelist = list(bundle.interview.get("personas_whitelist") or [])
    if not isinstance(persona_id, str) or persona_id not in whitelist or persona_id not in PERSONA_STYLES:
        raise ValueError(f"未知人设: {persona_id!r}；可选: {whitelist}")
    return persona_id


def persona_prompt_hash(persona_id: str) -> str:
    """返回真实装配 prompt 的 sha256（来自 config/personas 资产，可复现）。

    角色包缺失/被篡改时由 app.core.personas 抛 PersonaError（fail-closed）。
    """
    from app.core.personas import persona_prompt_hash as _asset_prompt_hash

    return _asset_prompt_hash(persona_id)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _normalize_questions(state: InterviewState) -> list[dict[str, Any]]:
    raw = state.get("questions")
    if not raw:
        qset = state.get("question_set") or {}
        raw = qset.get("questions") if isinstance(qset, dict) else None
    if not isinstance(raw, list) or not raw:
        raise ValueError("question_set 不能为空：至少需要 1 道题")
    out: list[dict[str, Any]] = []
    for i, item in enumerate(raw):
        if isinstance(item, str):
            if not item.strip():
                raise ValueError("question 文本不能为空")
            out.append({"id": f"q{i + 1}", "question": item.strip()})
        elif isinstance(item, dict):
            qid = str(item.get("id") or f"q{i + 1}")
            text = str(item.get("question") or "").strip()
            if not text:
                raise ValueError(f"题目 {qid} 缺少 question 文本")
            q = dict(item)
            q["id"] = qid
            q["question"] = text
            out.append(q)
        else:
            raise ValueError(f"非法题目条目: {item!r}")
    return out


def _question_by_id(state: InterviewState, qid: str | None) -> dict[str, Any] | None:
    for q in state.get("questions") or []:
        if q.get("id") == qid:
            return q
    return None


def _question_text(state: InterviewState, qid: str | None) -> str:
    q = _question_by_id(state, qid)
    return str(q.get("question", "")) if q else ""


def _follow_up_actions(bundle: ConfigBundle) -> list[str]:
    raw = bundle.interview.get("follow_up_actions") or list(_FOLLOW_UP_FALLBACK)
    return [a for a in raw if isinstance(a, str)]


def _parse_answer(value: Any) -> tuple[str | None, str | None]:
    if isinstance(value, str) and value.strip():
        return value.strip(), None
    if isinstance(value, dict):
        ans = value.get("answer")
        if isinstance(ans, str) and ans.strip():
            return ans.strip(), None
    return None, "答案必须是非空字符串（或 {'answer': '...'} 对象）"


def _parse_hr_decision(value: Any, options: list[str]) -> tuple[str | None, str, str | None]:
    if not isinstance(value, dict):
        return None, "", f"hr_decide 需要对象 {{'decision': 通过|待定|淘汰, 'reason': '...'}}，收到 {type(value).__name__}"
    decision = value.get("decision")
    reason = value.get("reason")
    reason = reason.strip() if isinstance(reason, str) else ""
    if decision not in options:
        return None, reason, f"decision 必须取 {options} 之一，收到 {decision!r}"
    if decision == "淘汰" and not reason:
        return None, reason, "淘汰必须填写非空理由"
    return str(decision), reason, None


def _score_answer(answer: str) -> int:
    """确定性占位评分（M1 接入 LLM 判分前的契约占位，0–10）。"""
    text = (answer or "").strip()
    if not text:
        return 0
    n = len(text)
    base = 2 if n < 20 else 4 if n < 60 else 6 if n < 120 else 8
    if re.search(r"\d", text):
        base += 1
    return max(0, min(10, base))


# ---------------------------------------------------------------------------
# 节点实现（统一签名 (state, bundle)，返回局部状态字典）
# ---------------------------------------------------------------------------
async def init_interview_node(state: InterviewState, bundle: ConfigBundle) -> dict[str, Any]:
    """初始化：校验 interview_id/persona/题单，冻结 thread_id 与预算。"""
    interview_id = state.get("interview_id")
    tid = thread_id_for_interview(str(interview_id or ""))
    if state.get("thread_id") and state.get("thread_id") != tid:
        raise ValueError(f"thread_id 必须等于 interview:{{interview_id}}（期望 {tid}，收到 {state.get('thread_id')}）")
    persona_id = validate_persona(bundle, state.get("persona_id"))
    questions = _normalize_questions(state)
    phases = list(bundle.interview.get("phases") or ["开场"])
    cfg = bundle.interview
    total_max = int(cfg.get("total_turns_max") or 12)
    if total_max < 1:
        raise ValueError("total_turns_max 必须 >= 1")
    return {
        "thread_id": tid,
        "persona_id": persona_id,
        "questions": questions,
        "q_index": 0,
        "current_question_id": questions[0]["id"],
        "answered_question_id": "",
        "turn_no": 0,
        "follow_up_count": 0,
        "follow_up_total": 0,
        "ending": False,
        "total_turns_max": total_max,
        "phase": phases[0],
        "phase_index": 0,
        "next_action": "await_answer",
        "answer": "",
        "analysis": None,
        "turn_plan": None,
        "validated_plan": None,
        "fallback_plan": None,
        "plan_valid": None,
        "plan_reasons": [],
        "plan_source": "plan_turn",
        "reply": "",
        "reply_style": None,
        "pending_action": "",
        "pending_question_id": None,
        "action_history": [],
        "answers": [],
        "turns": [],
        "question_scores": [],
        "scores": [],
        "dimensions": {},
        "unexamined_items": [],
        "final_report": None,
        "hr_decision": None,
        "hr_pending_rounds": 0,
        "audit": [],
        "error": None,
    }


async def await_answer_node(state: InterviewState, bundle: ConfigBundle) -> dict[str, Any]:
    """interrupt #1：等待候选人回答；非法 resume 值不中断图，带 error 重新挂起。"""
    payload: dict[str, Any] = {
        "type": "await_answer",
        "interview_id": state.get("interview_id"),
        "thread_id": state.get("thread_id"),
        "question_id": state.get("current_question_id"),
        "question": _question_text(state, state.get("current_question_id")),
        "turn_no": int(state.get("turn_no", 0)) + 1,
        "error": None,
    }
    while True:
        value = interrupt(payload)
        text, err = _parse_answer(value)
        if err is None and text is not None:
            return {"answer": text, "answered_question_id": state.get("current_question_id", ""), "error": None}
        payload = {**payload, "error": err}


async def analyze_answer_node(state: InterviewState, bundle: ConfigBundle) -> dict[str, Any]:
    """判断类节点：仅基于答案文本做确定性分析，不读取会话风格配置。"""
    answer = str(state.get("answer") or "")
    qid = state.get("answered_question_id") or state.get("current_question_id") or ""
    analysis = {
        "question_id": qid,
        "answer": answer,
        "answer_len": len(answer),
        "has_metric": bool(re.search(r"\d", answer)),
        "needs_follow_up": len(answer) < 80,
    }
    return {"analysis": analysis}


async def plan_turn_node(state: InterviewState, bundle: ConfigBundle) -> dict[str, Any]:
    """判断类节点：按题单/答案/预算产出 TurnPlan 提案（风格无关）。"""
    cfg = bundle.interview
    total_max = int(state.get("total_turns_max") or cfg.get("total_turns_max") or 12)
    fu_max = min(2, int(cfg.get("follow_up_per_question_max") or 2))
    allowed = list(cfg.get("actions") or [])
    fu_actions = _follow_up_actions(bundle)
    questions = state.get("questions") or []
    q_index = int(state.get("q_index", 0))
    turn_no = int(state.get("turn_no", 0))
    fu_count = int(state.get("follow_up_count", 0))
    analysis = state.get("analysis") or {}
    cur_qid = state.get("current_question_id")
    next_turn = turn_no + 1

    if next_turn >= total_max:
        action, qid, rationale = "end_interview", None, "达到总轮次上限，结束面试"
    elif bool(analysis.get("needs_follow_up")) and fu_count < fu_max:
        # 有量化信息用 probe_evidence，否则 follow_up；均不在白名单则回退 follow_up
        preferred = "probe_evidence" if analysis.get("has_metric") else "follow_up"
        candidates = [preferred, "follow_up", *fu_actions]
        action = next((a for a in candidates if a in allowed and a in fu_actions), "follow_up")
        qid, rationale = cur_qid, "答案过短或证据不足，在追问预算内追问"
    elif q_index + 1 < len(questions):
        action = "ask_new" if "ask_new" in allowed else (allowed[0] if allowed else "ask_new")
        qid, rationale = questions[q_index + 1]["id"], "当前题完成，进入下一题"
    else:
        action, qid, rationale = "end_interview", None, "题单已问完，结束面试"

    plan = {"action": action, "question_id": qid, "rationale": rationale, "target_gap": None}
    return {"turn_plan": plan}


def _fallback_plan_for(state: InterviewState, bundle: ConfigBundle) -> dict[str, Any]:
    """校验失败或计划缺失时的确定性兜底计划。"""
    cfg = bundle.interview
    total_max = int(state.get("total_turns_max") or cfg.get("total_turns_max") or 12)
    questions = state.get("questions") or []
    q_index = int(state.get("q_index", 0))
    next_turn = int(state.get("turn_no", 0)) + 1
    if next_turn >= total_max or q_index + 1 >= len(questions):
        return {"action": "end_interview", "question_id": None, "rationale": "兜底：结束面试", "target_gap": None}
    return {
        "action": "ask_new",
        "question_id": questions[q_index + 1]["id"],
        "rationale": "兜底：进入下一题",
        "target_gap": None,
    }


def _validate_plan_reasons(state: InterviewState, bundle: ConfigBundle) -> list[str]:
    cfg = bundle.interview
    plan = state.get("turn_plan") or {}
    reasons: list[str] = []
    if not isinstance(plan, dict) or not plan:
        return ["缺少 turn_plan"]
    action = plan.get("action")
    qid = plan.get("question_id")
    allowed = list(cfg.get("actions") or [])
    fu_actions = _follow_up_actions(bundle)
    fu_max = min(2, int(cfg.get("follow_up_per_question_max") or 2))
    questions = state.get("questions") or []
    q_index = int(state.get("q_index", 0))
    turn_no = int(state.get("turn_no", 0))
    fu_count = int(state.get("follow_up_count", 0))
    total_max = int(state.get("total_turns_max") or cfg.get("total_turns_max") or 12)
    cur_qid = state.get("current_question_id")

    if action not in allowed:
        reasons.append(f"动作 {action!r} 不在白名单 {allowed}")
        return reasons

    if action in fu_actions:
        if qid != cur_qid:
            reasons.append(f"追问必须针对当前题 {cur_qid!r}，收到 {qid!r}")
        if fu_count + 1 > fu_max:
            reasons.append(f"超出单题追问预算 {fu_max}（已追问 {fu_count} 次）")
    elif action in _NEW_QUESTION_ACTIONS:
        nxt = questions[q_index + 1]["id"] if q_index + 1 < len(questions) else None
        if nxt is None:
            reasons.append("没有下一题却发起 ask_new/transition_phase")
        elif qid != nxt:
            reasons.append(f"{action} 必须指向下一题 {nxt!r}，收到 {qid!r}")
    elif action == "end_interview":
        if turn_no + 1 < total_max and q_index + 1 < len(questions):
            reasons.append("尚有剩余题且未达总轮次上限，不能 end_interview")
    return reasons


async def validate_turn_plan_node(state: InterviewState, bundle: ConfigBundle) -> dict[str, Any]:
    """判断类节点：白名单/追问预算/题序/结束条件校验（风格无关）。"""
    reasons = _validate_plan_reasons(state, bundle)
    if reasons:
        return {
            "plan_valid": False,
            "plan_reasons": reasons,
            "validated_plan": None,
            "fallback_plan": _fallback_plan_for(state, bundle),
            "plan_source": "fallback_plan",
        }
    return {
        "plan_valid": True,
        "plan_reasons": [],
        "validated_plan": dict(state.get("turn_plan") or {}),
        "fallback_plan": None,
        "plan_source": "plan_turn",
    }


async def fallback_plan_node(state: InterviewState, bundle: ConfigBundle) -> dict[str, Any]:
    """兜底节点：校验失败后产出确定性合法计划。"""
    plan = state.get("fallback_plan") or _fallback_plan_for(state, bundle)
    return {"validated_plan": dict(plan), "plan_source": "fallback_plan", "plan_valid": False}


async def compose_reply_node(state: InterviewState, bundle: ConfigBundle) -> dict[str, Any]:
    """唯一注入人设风格块的节点：只改表达，不改 action / 题号 / 评分。"""
    persona_id = validate_persona(bundle, state.get("persona_id"))
    style = PERSONA_STYLES[persona_id]
    plan = state.get("validated_plan") or {}
    action = str(plan.get("action") or "end_interview")
    qid = plan.get("question_id")
    qtext = _question_text(state, qid)
    fu_actions = _follow_up_actions(bundle)

    if action == "end_interview":
        reply = style["end_interview"]
    elif action in _NEW_QUESTION_ACTIONS:
        template = style["opening"] if int(state.get("turn_no", 0)) == 0 else style[action]
        reply = template.format(question=qtext)
    elif action in fu_actions or action in _FOLLOW_UP_FALLBACK:
        template = style.get(action) or style["follow_up"]
        reply = template.format(question=qtext)
    else:
        reply = style["ask_new"].format(question=qtext)

    return {
        "reply": reply,
        "reply_style": {"persona_id": persona_id, "style_tag": style["label"], "action": action},
        "pending_action": action,
        "pending_question_id": qid,
    }


async def update_state_node(state: InterviewState, bundle: ConfigBundle) -> dict[str, Any]:
    """落账：轮次 +1、更新题号/追问计数/阶段、记录 action_history 与 turns。"""
    cfg = bundle.interview
    fu_actions = _follow_up_actions(bundle)
    phases = list(cfg.get("phases") or state.get("phase") and [state["phase"]] or ["开场"])
    plan = state.get("validated_plan") or {}
    action = str(plan.get("action") or "end_interview")
    qid = plan.get("question_id")
    turn_no = int(state.get("turn_no", 0)) + 1
    answered_qid = state.get("answered_question_id") or state.get("current_question_id") or ""
    answer = str(state.get("answer") or "")

    answers = list(state.get("answers") or []) + [
        {"turn_no": turn_no, "question_id": answered_qid, "answer": answer}
    ]
    turns = list(state.get("turns") or []) + [
        {
            "turn_no": turn_no,
            "question_id": answered_qid,
            "answered_question_id": answered_qid,
            "action": action,
            "answer": answer,
            "reply": state.get("reply", ""),
        }
    ]
    action_history = list(state.get("action_history") or []) + [action]
    q_index = int(state.get("q_index", 0))
    fu_count = int(state.get("follow_up_count", 0))
    fu_total = int(state.get("follow_up_total", 0))
    cur_qid = state.get("current_question_id")
    phase_index = int(state.get("phase_index", 0))
    ending = False

    if action in fu_actions or action in _FOLLOW_UP_FALLBACK:
        fu_count += 1
        fu_total += 1
    elif action in _NEW_QUESTION_ACTIONS:
        q_index += 1
        fu_count = 0
        cur_qid = qid
        if action == "transition_phase" and phases:
            phase_index = min(phase_index + 1, len(phases) - 1)
    elif action == "end_interview":
        ending = True

    phase = phases[min(phase_index, len(phases) - 1)] if phases else state.get("phase", "")
    return {
        "turn_no": turn_no,
        "q_index": q_index,
        "current_question_id": cur_qid,
        "follow_up_count": fu_count,
        "follow_up_total": fu_total,
        "ending": ending,
        "phase_index": phase_index,
        "phase": phase,
        "next_action": action,
        "answers": answers,
        "turns": turns,
        "action_history": action_history,
    }


async def evaluate_answer_node(state: InterviewState, bundle: ConfigBundle) -> dict[str, Any]:
    """判断类节点：对本轮答案确定性评分（风格无关）。"""
    answer = str(state.get("answer") or "")
    qid = state.get("answered_question_id") or state.get("current_question_id") or ""
    score = _score_answer(answer)
    record = {"question_id": qid, "score": score, "answer": answer}
    question_scores = list(state.get("question_scores") or []) + [record]
    return {"question_scores": question_scores, "scores": list(question_scores)}


def should_end(state: InterviewState) -> bool:
    """evaluate_answer 的条件边判定（不是节点）：是否结束问答进入聚合。"""
    total_max = int(state.get("total_turns_max") or 0)
    turn_no = int(state.get("turn_no", 0))
    return bool(
        state.get("ending")
        or state.get("next_action") == "end_interview"
        or (total_max > 0 and turn_no >= total_max)
    )


def route_after_evaluate(state: InterviewState) -> str:
    return "aggregate_dimensions" if should_end(state) else "await_answer"


def route_after_validate(state: InterviewState) -> str:
    return "compose_reply" if state.get("plan_valid") is True else "fallback_plan"


async def aggregate_dimensions_node(state: InterviewState, bundle: ConfigBundle) -> dict[str, Any]:
    """按题单维度聚合；未覆盖维度显式置 None 并标「未充分考察」，不臆造分数。"""
    questions = state.get("questions") or []
    by_id = {q["id"]: q for q in questions}
    label = str(bundle.interview.get("uncovered_dimension_label") or "未充分考察")
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    all_dims: list[str] = []
    for q in questions:
        dim = str(q.get("dimension_id") or q.get("target_dimension") or q.get("dimension") or "general")
        if dim not in all_dims:
            all_dims.append(dim)
    for rec in state.get("question_scores") or []:
        q = by_id.get(rec.get("question_id")) or {}
        dim = str(q.get("dimension_id") or q.get("target_dimension") or q.get("dimension") or "general")
        sums[dim] = sums.get(dim, 0.0) + float(rec.get("score", 0))
        counts[dim] = counts.get(dim, 0) + 1
    dimensions: dict[str, float | None] = {}
    unexamined: list[str] = []
    for dim in all_dims:
        if counts.get(dim):
            dimensions[dim] = round(sums[dim] / counts[dim], 2)
        else:
            dimensions[dim] = None
            unexamined.append(f"{dim}:{label}")
    return {"dimensions": dimensions, "unexamined_items": unexamined}


async def final_report_node(state: InterviewState, bundle: ConfigBundle) -> dict[str, Any]:
    """生成 FinalReport 字典（确定性；不含真实 LLM 文本）。"""
    dimensions = state.get("dimensions") or {}
    scores = list(state.get("question_scores") or [])
    vals = [float(v) for v in dimensions.values() if isinstance(v, (int, float))]
    avg = round(sum(vals) / len(vals), 2) if vals else None
    if avg is None:
        recommendation = "待定"
    elif avg >= 7.0:
        recommendation = "推荐"
    elif avg >= 5.0:
        recommendation = "待定"
    else:
        recommendation = "不推荐"
    persona_id = state.get("persona_id", "")
    snapshot = {
        "persona_id": persona_id,
        "persona_version": str(bundle.interview.get("version", "")),
        "prompt_hash": persona_prompt_hash(persona_id) if persona_id in PERSONA_STYLES else "",
        "style_scope": str(bundle.interview.get("persona_scope", "compose_reply_only")),
    }
    strengths = [f"{r['question_id']}:{r['score']}分" for r in scores if float(r.get("score", 0)) >= 6]
    risks = [f"{r['question_id']}:{r['score']}分" for r in scores if float(r.get("score", 0)) < 6]
    unexamined = list(state.get("unexamined_items") or [])
    report = {
        "report_type": "interview",
        "interview_id": state.get("interview_id"),
        "application_id": state.get("application_id"),
        "thread_id": state.get("thread_id"),
        "persona_snapshot": snapshot,
        "question_scores": scores,
        "dimension_scores": dimensions,
        "communication": None,
        "strengths": strengths,
        "risks": risks,
        "next_round_suggestions": ["对低分维度安排下一轮深挖"],
        "recommendation": recommendation,
        "average_score": avg,
        "turn_count": int(state.get("turn_no", 0)),
        "action_history": list(state.get("action_history") or []),
        "evidence_refs": [],
        "unexamined_items": unexamined,
        "mode": "mock",
    }
    return {"final_report": report, "next_action": "final_report"}


async def hr_decide_node(state: InterviewState, bundle: ConfigBundle) -> dict[str, Any]:
    """interrupt #2：HR 终场决策。

    - 通过 → END；
    - 待定 → 记录待定轮次后循环 interrupt（一场一线程，同 thread 继续挂起）；
    - 淘汰 → 必须提供非空 reason，写审计后 → END；
    - 非法值 → 带 error 重新 interrupt，不落审计。
    """
    options = list(bundle.interview.get("hr_decide_options") or ["通过", "待定", "淘汰"])
    audit = list(state.get("audit") or [])
    pending_rounds = int(state.get("hr_pending_rounds", 0))
    payload: dict[str, Any] = {
        "type": "hr_decide",
        "interview_id": state.get("interview_id"),
        "thread_id": state.get("thread_id"),
        "options": options,
        "pending_rounds": pending_rounds,
        "error": None,
    }
    while True:
        value = interrupt(payload)
        decision, reason, err = _parse_hr_decision(value, options)
        if err is not None or decision is None:
            payload = {**payload, "error": err}
            continue
        if decision == "待定":
            pending_rounds += 1
            audit.append(
                {
                    "action": "hr_decide_pending",
                    "decision": "待定",
                    "reason": reason,
                    "pending_rounds": pending_rounds,
                }
            )
            payload = {**payload, "error": None, "pending_rounds": pending_rounds}
            continue
        audit.append({"action": "hr_decide_final", "decision": decision, "reason": reason})
        return {
            "hr_decision": {
                "decision": decision,
                "reason": reason,
                "final": True,
                "pending_rounds": pending_rounds,
            },
            "audit": audit,
            "hr_pending_rounds": pending_rounds,
        }


# ---------------------------------------------------------------------------
# 图构建
# ---------------------------------------------------------------------------
def build_interview_graph(bundle: ConfigBundle | None = None, checkpointer: Any = None):
    """构建并编译模拟面试图。返回编译后的 CompiledStateGraph。

    契约：12 主节点 + fallback_plan；should_end 作为 evaluate_answer 条件边；
    await_answer / hr_decide 两处 interrupt。
    """
    cfg = bundle or load_config()
    builder: StateGraph = StateGraph(InterviewState)
    nodes = {
        "init_interview": init_interview_node,
        "await_answer": await_answer_node,
        "analyze_answer": analyze_answer_node,
        "plan_turn": plan_turn_node,
        "validate_turn_plan": validate_turn_plan_node,
        "compose_reply": compose_reply_node,
        "update_state": update_state_node,
        "evaluate_answer": evaluate_answer_node,
        "aggregate_dimensions": aggregate_dimensions_node,
        "final_report": final_report_node,
        "hr_decide": hr_decide_node,
        "fallback_plan": fallback_plan_node,
    }
    for name, fn in nodes.items():
        builder.add_node(name, partial(fn, bundle=cfg))

    builder.add_edge(START, "init_interview")
    builder.add_edge("init_interview", "await_answer")
    builder.add_edge("await_answer", "analyze_answer")
    builder.add_edge("analyze_answer", "plan_turn")
    builder.add_edge("plan_turn", "validate_turn_plan")
    builder.add_conditional_edges(
        "validate_turn_plan",
        route_after_validate,
        {"compose_reply": "compose_reply", "fallback_plan": "fallback_plan"},
    )
    builder.add_edge("fallback_plan", "compose_reply")
    builder.add_edge("compose_reply", "update_state")
    builder.add_edge("update_state", "evaluate_answer")
    builder.add_conditional_edges(
        "evaluate_answer",
        route_after_evaluate,
        {"aggregate_dimensions": "aggregate_dimensions", "await_answer": "await_answer"},
    )
    builder.add_edge("aggregate_dimensions", "final_report")
    builder.add_edge("final_report", "hr_decide")
    builder.add_edge("hr_decide", END)
    return builder.compile(checkpointer=checkpointer)


__all__ = [
    "INTERVIEW_MAIN_CHAIN",
    "INTERVIEW_AUX_NODES",
    "INTERVIEW_NODE_NAMES",
    "INTERVIEW_JUDGMENT_NODES",
    "PERSONA_STYLES",
    "thread_id_for_interview",
    "validate_persona",
    "persona_prompt_hash",
    "should_end",
    "route_after_evaluate",
    "route_after_validate",
    "build_interview_graph",
]
