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
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.core.config import ConfigBundle, load_config
from app.engine.interview_state import InterviewState
from app.engine.state_utils import answered_turn_count
from app.engine.step_recorder import (
    INTERVIEW_GRAPH_ID,
    INTERVIEW_GRAPH_VERSION,
    current_audit_sink,
    current_step_trace_id,
    wrap_node_with_recorder,
)
from app.services.pii import build_llm_redacted_text
from app.skills.base import SkillContext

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
# 运行时装配（M2 切片 D）：SkillRegistry + Provider + 锁角快照 + 配置快照
# runtime=None 时所有节点保持 M0 确定性骨架行为（供冻结契约测试直调）
# ---------------------------------------------------------------------------
class InterviewGraphError(RuntimeError):
    """面试图节点内 Skill 失败的显式结构化错误（不伪装成功）。"""

    def __init__(self, code: str, message: str, *, retryable: bool = False, node: str = "") -> None:
        super().__init__(message)
        self.code = str(code or "INTERVIEW_SKILL_FAILED")
        self.message = str(message or "")
        self.retryable = bool(retryable)
        self.node = str(node or "")


@dataclass
class InterviewRuntime:
    """面试图运行时依赖（service 构建；不含任何跨场会话记忆）。"""

    registry: Any
    provider: Any
    trace_id: str = ""
    memory_scope: str = "session_only"
    persona_snapshot: dict[str, Any] = field(default_factory=dict)
    config_snapshot: dict[str, Any] = field(default_factory=dict)
    persona_prompt: str = ""
    # A3b：非终局轮次后台评估管理器；None 时保持同步评估（可一键回退）
    eval_manager: Any = None


# 题单类别 → 默认考察维度（题单未显式给出 dimension_id 时使用；确定性、风格无关）
_QUESTION_DIMENSION_MAP: dict[str, tuple[str, ...]] = {
    "技术深挖": ("d01", "d02"),
    "项目经历": ("d03", "d04"),
    "场景设计": ("d06", "d01"),
    "行为面": ("d11", "d06"),
    "动机与稳定性": ("d07", "d11"),
}
_DEFAULT_QUESTION_DIMENSIONS: tuple[str, ...] = ("d01",)
_MEMORY_FACTS_LIMIT = 40
_ROLLING_SUMMARY_MAX_CHARS = 1200


def _redact(text: Any) -> str:
    """PII 脱敏（与 LLM 输入口径一致）；非字符串按空串处理。"""
    raw = str(text or "")
    if not raw:
        return ""
    return build_llm_redacted_text(raw)[0]


def _redact_short(text: Any, limit: int = 240) -> str:
    clean = _redact(text)
    return clean if len(clean) <= limit else clean[:limit]


def _rubric_dimensions(bundle: ConfigBundle) -> dict[str, dict[str, Any]]:
    """读取 11 维 rubric 定义（id → 维度定义）；缺失时返回空字典。"""
    raw = getattr(bundle, "rubric", {}) or {}
    dims = raw.get("dimensions") if isinstance(raw, dict) else None
    out: dict[str, dict[str, Any]] = {}
    for item in dims or []:
        if isinstance(item, dict):
            did = str(item.get("id") or "")
            if did:
                out[did] = dict(item)
    return out


def _dimension_ids_for_question(question: dict[str, Any]) -> list[str]:
    """题单显式维度优先，其次按类别映射；保证确定性且风格无关。"""
    explicit = question.get("dimension_id") or question.get("target_dimension") or question.get("dimension")
    if isinstance(explicit, str) and explicit.strip():
        return [explicit.strip()]
    if isinstance(explicit, (list, tuple)):
        vals = [str(x).strip() for x in explicit if str(x).strip()]
        if vals:
            return vals
    category = str(question.get("category") or "").strip()
    return list(_QUESTION_DIMENSION_MAP.get(category, _DEFAULT_QUESTION_DIMENSIONS))


def _all_dimension_ids(bundle: ConfigBundle) -> list[str]:
    """rubric 全部维度 id（按 rubric 顺序），用于报告未覆盖维度清单。"""
    return list(_rubric_dimensions(bundle).keys())


async def _invoke_interview_skill(
    runtime: InterviewRuntime,
    skill_name: str,
    payload: dict[str, Any],
    state: InterviewState,
    bundle: ConfigBundle,
    node: str,
) -> Any:
    """调用场景二 Skill；失败抛出 InterviewGraphError（不返回假数据）。"""
    iid = str(state.get("interview_id") or "")
    trace = current_step_trace_id() or runtime.trace_id or f"interview:{iid}:{node}"
    ctx = SkillContext(
        provider=runtime.provider,
        bundle=bundle,
        trace_id=trace,
        audit_sink=current_audit_sink(),
    )
    res = await runtime.registry.invoke(skill_name, payload, ctx)
    if not res.ok:
        err = res.error
        code = getattr(err, "code", "SKILL_FAILED") if err is not None else "SKILL_FAILED"
        message = getattr(err, "message", "") if err is not None else ""
        retryable = bool(getattr(err, "retryable", False)) if err is not None else False
        raise InterviewGraphError(
            str(code),
            f"{node} 调用 {skill_name} 失败: {message or code}",
            retryable=retryable,
            node=node,
        )
    return res


def _meta_summary(res: Any) -> dict[str, Any]:
    """提取 Skill 结果 meta 的 prompt 元数据（用于报告/审查）。"""
    meta = getattr(res, "meta", None)
    if meta is None:
        return {}
    return {
        "prompt_version": str(getattr(meta, "prompt_version", "") or ""),
        "prompt_hash": str(getattr(meta, "prompt_hash", "") or ""),
        "model": str(getattr(meta, "model", "") or ""),
        "mode": str(getattr(meta, "mode", "") or ""),
        "tokens": int(getattr(meta, "tokens", 0) or 0),
    }


def _recent_history(state: InterviewState, bundle: ConfigBundle) -> list[dict[str, Any]]:
    """最近 N 轮窗口（仅本场会话 turns，脱敏视图；不读取任何全局/跨场记忆）。"""
    cfg = bundle.interview
    mem_cfg = cfg.get("memory") if isinstance(cfg.get("memory"), dict) else {}
    window = int(mem_cfg.get("recent_turns_window") or 6)
    window = max(1, min(20, window))
    turns = list(state.get("turns") or [])
    out: list[dict[str, Any]] = []
    for turn in turns[-window:]:
        out.append(
            {
                "turn_no": int(turn.get("turn_no") or 0),
                "question_id": str(turn.get("question_id") or ""),
                "action": str(turn.get("action") or ""),
                "answer": _redact_short(turn.get("answer") or "", 400),
            }
        )
    return out


def _build_rolling_summary(state: InterviewState, bundle: ConfigBundle, facts: list[dict[str, Any]]) -> str:
    """有界滚动摘要（仅本场 memory_facts；关闭时留空）。"""
    cfg = bundle.interview
    mem_cfg = cfg.get("memory") if isinstance(cfg.get("memory"), dict) else {}
    if mem_cfg.get("rolling_summary_enabled") is False:
        return ""
    lines: list[str] = []
    for fact in facts[-12:]:
        turn_no = int(fact.get("turn_no") or 0)
        text = _redact_short(fact.get("fact") or fact.get("quote") or "", 120)
        if text:
            lines.append(f"第{turn_no}轮：{text}")
    summary = "；".join(lines)
    if len(summary) > _ROLLING_SUMMARY_MAX_CHARS:
        summary = summary[-_ROLLING_SUMMARY_MAX_CHARS:]
    return summary


def _memory_facts_for_prompt(state: InterviewState, *, exclude_turn: int | None = None) -> list[dict[str, Any]]:
    """传给规划/记忆提示的事实列表：只来自本场状态，已脱敏，可按轮次排除。"""
    out: list[dict[str, Any]] = []
    for fact in state.get("memory_facts") or []:
        if not isinstance(fact, dict):
            continue
        turn_no = int(fact.get("turn_no") or 0)
        if exclude_turn is not None and turn_no == exclude_turn:
            continue
        out.append(
            {
                "fact": _redact_short(fact.get("fact") or "", 160),
                "turn_no": turn_no,
                "quote": _redact_short(fact.get("quote") or "", 160),
            }
        )
    return out[-_MEMORY_FACTS_LIMIT:]


def _coverage_map(state: InterviewState, bundle: ConfigBundle) -> dict[str, Any]:
    """当前维度覆盖情况（仅用于提示上下文，不参与 LLM 求和）。"""
    scored: set[str] = set()
    for rec in state.get("question_scores") or []:
        if isinstance(rec, dict) and rec.get("dimension_id") and isinstance(rec.get("score"), (int, float)):
            scored.add(str(rec.get("dimension_id")))
    return {dim: (dim in scored) for dim in _all_dimension_ids(bundle)}


async def _analyze_with_runtime(
    state: InterviewState, bundle: ConfigBundle, runtime: InterviewRuntime
) -> dict[str, Any]:
    """analyze_answer 的运行时分支：调用 analyze-answer Skill（不读取角色风格）。"""
    answer = str(state.get("answer") or "")
    qid = state.get("answered_question_id") or state.get("current_question_id") or ""
    turn_no = int(state.get("turn_no", 0)) + 1
    question = _question_text(state, qid)
    catalog = _rubric_dimensions(bundle)
    dimensions = [
        {
            "id": dim_id,
            "name": str((catalog.get(dim_id) or {}).get("name") or dim_id),
            "weight": (catalog.get(dim_id) or {}).get("weight", 0),
        }
        for dim_id in _dimension_ids_for_question(_question_by_id(state, qid) or {})
    ]
    payload = {
        "interview_id": str(state.get("interview_id") or ""),
        "turn_no": turn_no,
        "question_id": qid,
        "question": question,
        "answer": answer,
        "dimensions": dimensions,
        "recent_history": _recent_history(state, bundle),
        "rolling_summary": str(state.get("rolling_summary") or ""),
        "llm_redacted_text": _redact(answer),
    }
    res = await _invoke_interview_skill(runtime, "analyze-answer", payload, state, bundle, "analyze_answer")
    data = dict(res.data or {})
    raw_facts = [f for f in (data.get("memory_facts") or []) if isinstance(f, dict)]
    facts: list[dict[str, Any]] = []
    for fact in raw_facts:
        facts.append(
            {
                "fact": _redact_short(fact.get("fact") or "", 160),
                "turn_no": int(fact.get("turn_no") or turn_no),
                "quote": _redact(fact.get("quote") or ""),
                "turn_ref": turn_no,
                "question_id": qid,
            }
        )
    all_facts = (list(state.get("memory_facts") or []) + facts)[-_MEMORY_FACTS_LIMIT:]
    contradictions = [
        {
            "with_turn_no": int(c.get("with_turn_no") or 0),
            "summary": _redact_short(c.get("summary") or "", 160),
            "quote": _redact(c.get("quote") or ""),
        }
        for c in (data.get("contradictions") or [])
        if isinstance(c, dict)
    ]
    # 写入 checkpoint 的分析结果只保留脱敏文本/计数/布尔，避免原文 PII 落状态
    safe_analysis = {
        "question_id": qid,
        "turn_no": turn_no,
        "answer_len": len(answer),
        "has_metric": bool(data.get("metrics")),
        "needs_follow_up": bool(data.get("needs_follow_up")),
        "follow_up_reason": _redact_short(data.get("follow_up_reason") or "", 200),
        "answer_summary": _redact_short(data.get("answer_summary") or "", 200),
        "claims": [_redact_short(c, 120) for c in (data.get("claims") or []) if isinstance(c, str)][:6],
        "metrics": [_redact_short(m, 60) for m in (data.get("metrics") or []) if isinstance(m, str)][:8],
        "evidence_quotes": [
            {"quote": _redact(q.get("quote") or "")}
            for q in (data.get("evidence_quotes") or [])
            if isinstance(q, dict)
        ][:6],
        "contradictions": contradictions,
        "memory_facts": facts,
    }
    summary = _build_rolling_summary(state, bundle, all_facts)
    return {"analysis": safe_analysis, "memory_facts": all_facts, "rolling_summary": summary}


async def _plan_with_runtime(
    state: InterviewState, bundle: ConfigBundle, runtime: InterviewRuntime
) -> dict[str, Any]:
    """plan_turn 的运行时分支：调用 plan-turn Skill（不读取角色风格）。"""
    cfg = bundle.interview
    total_max = int(state.get("total_turns_max") or cfg.get("total_turns_max") or 12)
    fu_max = min(2, int(cfg.get("follow_up_per_question_max") or 2))
    allowed = [str(a) for a in (cfg.get("actions") or [])]
    questions = list(state.get("questions") or [])
    q_index = int(state.get("q_index", 0))
    turn_no = int(state.get("turn_no", 0))
    cur_qid = str(state.get("current_question_id") or "")
    if state.get("early_end"):
        plan = {
            "action": "end_interview",
            "question_id": None,
            "rationale": "候选人主动提前结束面试",
            "focus": "提前结束并生成终评报告",
            "fallback_action": "end_interview",
        }
        return {"turn_plan": plan}
    analysis = state.get("analysis") or {}
    current_q = _question_by_id(state, cur_qid) or {}
    remaining = [
        {
            "id": str(q["id"]),
            "question": str(q.get("question") or ""),
            "category": str(q.get("category") or ""),
            "dimensions": _dimension_ids_for_question(q),
        }
        for q in questions[q_index + 1 :]
    ]
    must_have: list[str] = []
    for ref in current_q.get("must_have_refs") or []:
        if isinstance(ref, str) and ref.strip():
            must_have.append(_redact_short(ref, 80))
    for point in current_q.get("assess_points") or []:
        if isinstance(point, str) and point.strip():
            must_have.append(_redact_short(point, 80))
    payload = {
        "interview_id": str(state.get("interview_id") or ""),
        "current_question_id": cur_qid or "q1",
        "current_question": _question_text(state, cur_qid),
        "turn_no": turn_no,
        "question_index": q_index,
        "total_questions": max(1, len(questions)),
        "follow_up_count": int(state.get("follow_up_count", 0)),
        "follow_up_per_question_max": fu_max,
        "total_turns_max": total_max,
        "allowed_actions": allowed,
        "remaining_questions": remaining,
        "analysis": analysis if isinstance(analysis, dict) else {},
        "coverage": _coverage_map(state, bundle),
        "must_have": must_have[:12],
        "memory_facts": _memory_facts_for_prompt(state, exclude_turn=turn_no + 1),
        "llm_redacted_text": _redact(state.get("answer") or ""),
    }
    res = await _invoke_interview_skill(runtime, "plan-turn", payload, state, bundle, "plan_turn")
    data = dict(res.data or {})
    plan = {
        "action": data.get("action"),
        "question_id": data.get("question_id"),
        "rationale": _redact_short(data.get("rationale") or "", 240),
        "focus": _redact_short(data.get("focus") or "", 240),
        "fallback_action": data.get("fallback_action"),
        "target_gap": data.get("target_gap"),
    }
    return {"turn_plan": plan}


def _audit_plan_rejection(state: InterviewState, reasons: list[str]) -> list[dict[str, Any]]:
    """把被 validator 拒绝的计划原因写入本场 audit（脱敏、仅记录动作与原因）。"""
    audit = list(state.get("audit") or [])
    plan = state.get("turn_plan") or {}
    audit.append(
        {
            "action": "plan_rejected",
            "turn_no": int(state.get("turn_no", 0)) + 1,
            "plan_action": str(plan.get("action") or ""),
            "reasons": [_redact_short(r, 200) for r in reasons],
        }
    )
    return audit


async def _evaluate_with_runtime(
    state: InterviewState, bundle: ConfigBundle, runtime: InterviewRuntime
) -> dict[str, Any]:
    """evaluate_answer 的运行时分支：调用 evaluate-answer Skill 并记录逐维证据。"""
    answer = str(state.get("answer") or "")
    qid = state.get("answered_question_id") or state.get("current_question_id") or ""
    turn_no = int(state.get("turn_no", 0)) or 1
    question_obj = _question_by_id(state, qid) or {}
    question = _question_text(state, qid)
    catalog = _rubric_dimensions(bundle)
    dim_ids = _dimension_ids_for_question(question_obj)
    dimensions = [
        {
            "id": dim_id,
            "name": str((catalog.get(dim_id) or {}).get("name") or dim_id),
            "weight": (catalog.get(dim_id) or {}).get("weight", 0),
            "evidence_requirement": _redact_short((catalog.get(dim_id) or {}).get("evidence_requirement") or "", 160),
        }
        for dim_id in dim_ids
    ]
    anchors = {dim_id: dict((catalog.get(dim_id) or {}).get("anchors") or {}) for dim_id in dim_ids}
    question_rubric = {
        "question_id": qid,
        "category": str(question_obj.get("category") or ""),
        "difficulty": str(question_obj.get("difficulty") or ""),
        "assess_points": [str(p) for p in (question_obj.get("assess_points") or []) if isinstance(p, str)],
        "anchors": dict(question_obj.get("anchors") or {}),
    }
    payload = {
        "interview_id": str(state.get("interview_id") or ""),
        "turn_no": turn_no,
        "question_id": qid,
        "question": question,
        "answer": answer,
        "dimensions": dimensions,
        "question_rubric": question_rubric,
        "rubric_anchors": anchors,
        "llm_redacted_text": _redact(answer),
    }
    res = await _invoke_interview_skill(runtime, "evaluate-answer", payload, state, bundle, "evaluate_answer")
    data = dict(res.data or {})
    name_by_id = {d["id"]: d["name"] for d in dimensions}
    records: list[dict[str, Any]] = []
    for item in data.get("dimension_scores") or []:
        if not isinstance(item, dict):
            continue
        did = str(item.get("dimension_id") or "")
        if did not in name_by_id:
            continue
        score = item.get("score")
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            score = None
        else:
            score = float(score)
        anchor = "" if score is None else ("5" if score >= 7 else "3" if score >= 4 else "1")
        quote = str(item.get("quote") or "")
        ref = f"turn:{turn_no}:{qid}:{did}" if quote and score is not None else ""
        records.append(
            {
                "question_id": qid,
                "turn_no": turn_no,
                "dimension_id": did,
                "dimension_name": name_by_id.get(did, did),
                "score": score,
                "level": str(item.get("level") or ("unexamined" if score is None else "")),
                "quote": quote,
                "rationale": _redact_short(item.get("rationale") or "", 240),
                "anchor": anchor,
                "evidence_ref": ref,
                "evidence_refs": [ref] if ref else [],
            }
        )
    comm = data.get("communication") if isinstance(data.get("communication"), dict) else {}
    comm_score = comm.get("score")
    if isinstance(comm_score, bool) or not isinstance(comm_score, (int, float)):
        comm_score = None
    else:
        comm_score = float(comm_score)
    communication = {
        "score": comm_score,
        "level": str(comm.get("level") or ("unexamined" if comm_score is None else "")),
        "quote": str(comm.get("quote") or ""),
        "rationale": _redact_short(comm.get("rationale") or "", 240),
    }
    unexamined_ids = [str(x) for x in (data.get("unexamined_dimension_ids") or []) if isinstance(x, str)]
    for rec in records:
        if rec["score"] is None and rec["dimension_id"] not in unexamined_ids:
            unexamined_ids.append(rec["dimension_id"])
    question_scores = list(state.get("question_scores") or []) + records
    turn_evaluations = list(state.get("turn_evaluations") or []) + [
        {
            "turn_no": turn_no,
            "question_id": qid,
            "question": question,
            "dimension_scores": records,
            "communication": communication,
            "unexamined_dimension_ids": unexamined_ids,
            "notes": _redact_short(data.get("notes") or "", 240),
        }
    ]
    evidence_refs = list(state.get("evidence_refs") or [])
    for rec in records:
        for ref in rec.get("evidence_refs") or []:
            if ref not in evidence_refs:
                evidence_refs.append(ref)
    turns = list(state.get("turns") or [])
    if turns:
        last = dict(turns[-1])
        last["evaluation"] = {
            "dimension_scores": [
                {
                    "dimension_id": r["dimension_id"],
                    "score": r["score"],
                    "level": r["level"],
                }
                for r in records
            ],
            "communication_score": comm_score,
            "communication_level": communication["level"],
            "unexamined_dimension_ids": unexamined_ids,
        }
        turns[-1] = last
    return {
        "question_scores": question_scores,
        "scores": list(question_scores),
        "turn_evaluations": turn_evaluations,
        "evidence_refs": evidence_refs,
        "turns": turns,
        "evaluate_meta": _meta_summary(res),
    }


# ---------------------------------------------------------------------------
# 节点实现（统一签名 (state, bundle)，返回局部状态字典）
# ---------------------------------------------------------------------------
async def init_interview_node(
    state: InterviewState, bundle: ConfigBundle, *, engine_rt: InterviewRuntime | None = None
) -> dict[str, Any]:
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
    # 允许调用方按场收紧总轮次上限（只能收紧，不能突破配置硬上限）
    requested = state.get("total_turns_max")
    if isinstance(requested, int) and not isinstance(requested, bool):
        if 1 <= requested <= total_max:
            total_max = requested
    out: dict[str, Any] = {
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
        "early_end": False,
        "skip_evaluation": False,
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
        "turn_evaluations": [],
        "evidence_refs": [],
        "evaluate_meta": {},
        "pending_evaluation": None,
        "compose_meta": {},
    }
    if engine_rt is not None:
        out.update(
            {
                "job_id": str(state.get("job_id") or ""),
                "persona_snapshot": dict(engine_rt.persona_snapshot or {}),
                "config_snapshot": dict(engine_rt.config_snapshot or {}),
                "memory_scope": str(engine_rt.memory_scope or "session_only"),
                "memory_facts": [],
                "rolling_summary": "",
                "recent_history": [],
            }
        )
    return out


async def await_answer_node(
    state: InterviewState, bundle: ConfigBundle, *, engine_rt: InterviewRuntime | None = None
) -> dict[str, Any]:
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
            early = bool(isinstance(value, dict) and (value.get("end_interview") or value.get("early_end")))
            skip_eval = bool(isinstance(value, dict) and value.get("skip_evaluation"))
            return {
                "answer": text,
                "answered_question_id": state.get("current_question_id", ""),
                "early_end": early,
                "skip_evaluation": skip_eval,
                "error": None,
            }
        payload = {**payload, "error": err}


async def analyze_answer_node(
    state: InterviewState, bundle: ConfigBundle, *, engine_rt: InterviewRuntime | None = None
) -> dict[str, Any]:
    """判断类节点：仅基于答案文本做确定性分析，不读取会话风格配置。"""
    if engine_rt is not None:
        return await _analyze_with_runtime(state, bundle, engine_rt)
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


async def plan_turn_node(
    state: InterviewState, bundle: ConfigBundle, *, engine_rt: InterviewRuntime | None = None
) -> dict[str, Any]:
    """判断类节点：按题单/答案/预算产出 TurnPlan 提案（风格无关）。"""
    if engine_rt is not None:
        return await _plan_with_runtime(state, bundle, engine_rt)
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
    if next_turn >= total_max or q_index + 1 >= len(questions) or state.get("early_end"):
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

    if turn_no + 1 >= total_max and action != "end_interview":
        reasons.append(f"已达总轮次上限 {total_max}，必须 end_interview，不能执行 {action}")
        return reasons
    if state.get("early_end") and action != "end_interview":
        reasons.append("候选人已提前结束面试，必须 end_interview")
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
        if turn_no + 1 < total_max and q_index + 1 < len(questions) and not state.get("early_end"):
            reasons.append("尚有剩余题且未达总轮次上限，不能 end_interview")
    return reasons


async def validate_turn_plan_node(
    state: InterviewState, bundle: ConfigBundle, *, engine_rt: InterviewRuntime | None = None
) -> dict[str, Any]:
    """判断类节点：白名单/追问预算/题序/结束条件校验（风格无关）。"""
    reasons = _validate_plan_reasons(state, bundle)
    if reasons:
        out: dict[str, Any] = {
            "plan_valid": False,
            "plan_reasons": reasons,
            "validated_plan": None,
            "fallback_plan": _fallback_plan_for(state, bundle),
            "plan_source": "fallback_plan",
        }
        if engine_rt is not None:
            out["audit"] = _audit_plan_rejection(state, reasons)
        return out
    return {
        "plan_valid": True,
        "plan_reasons": [],
        "validated_plan": dict(state.get("turn_plan") or {}),
        "fallback_plan": None,
        "plan_source": "plan_turn",
    }


async def fallback_plan_node(
    state: InterviewState, bundle: ConfigBundle, *, engine_rt: InterviewRuntime | None = None
) -> dict[str, Any]:
    """兜底节点：校验失败后产出确定性合法计划。"""
    plan = state.get("fallback_plan") or _fallback_plan_for(state, bundle)
    return {"validated_plan": dict(plan), "plan_source": "fallback_plan", "plan_valid": False}


async def _compose_with_runtime(
    state: InterviewState, bundle: ConfigBundle, runtime: InterviewRuntime
) -> dict[str, Any]:
    """compose_reply 的运行时分支：唯一注入锁角 prompt 的节点（只改表达）。"""
    persona_id = validate_persona(bundle, state.get("persona_id"))
    plan = state.get("validated_plan") or {}
    action = str(plan.get("action") or "end_interview")
    qid = plan.get("question_id")
    qtext = _question_text(state, qid)
    snap = state.get("persona_snapshot") if isinstance(state.get("persona_snapshot"), dict) else {}
    snap = snap or dict(runtime.persona_snapshot or {})
    style = PERSONA_STYLES[persona_id]
    label = str(snap.get("label") or style["label"])
    version = str(snap.get("persona_version") or snap.get("version") or "")
    pprompt = str(runtime.persona_prompt or snap.get("prompt") or "")
    if not pprompt.strip():
        raise InterviewGraphError("PERSONA_PROMPT_MISSING", "锁角人设 prompt 缺失，拒绝生成面试官回复")
    answer = str(state.get("answer") or "")
    current_question = qtext or _question_text(state, state.get("current_question_id"))
    redacted_text = _redact(f"当前问题：{current_question}\n候选人回答：{answer}")
    payload = {
        "interview_id": str(state.get("interview_id") or ""),
        "turn_no": int(state.get("turn_no", 0)),
        "persona_id": persona_id,
        "persona_label": label,
        "persona_version": version,
        "persona_prompt": pprompt,
        "action": action,
        "question_id": qid if isinstance(qid, str) and qid else None,
        "question": qtext,
        "focus": str(plan.get("focus") or ""),
        "reply_style": str(style.get("label") or label),
        "validated_plan": dict(plan),
        "llm_redacted_text": redacted_text,
    }
    res = await _invoke_interview_skill(runtime, "compose-reply", payload, state, bundle, "compose_reply")
    data = dict(res.data or {})
    reply = str(data.get("reply") or "").strip()
    if not reply:
        raise InterviewGraphError("EMPTY_REPLY", "compose-reply 返回空回复")
    return {
        "reply": reply,
        "reply_style": {
            "persona_id": persona_id,
            "style_tag": str(data.get("tone") or style["label"]),
            "action": action,
        },
        "pending_action": action,
        "pending_question_id": qid,
        "compose_meta": _meta_summary(res),
    }


async def compose_reply_node(
    state: InterviewState, bundle: ConfigBundle, *, engine_rt: InterviewRuntime | None = None
) -> dict[str, Any]:
    """唯一注入人设风格块的节点：只改表达，不改 action / 题号 / 评分。"""
    if engine_rt is not None:
        return await _compose_with_runtime(state, bundle, engine_rt)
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


async def update_state_node(
    state: InterviewState, bundle: ConfigBundle, *, engine_rt: InterviewRuntime | None = None
) -> dict[str, Any]:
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
            "skip_evaluation": bool(state.get("skip_evaluation")),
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
    out: dict[str, Any] = {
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
    if engine_rt is not None:
        # 运行时把本轮问题文本/计划/脱敏分析写入 turn 记录，供消息落库与审计摘要使用
        turns[-1] = {
            **turns[-1],
            "question": _question_text(state, answered_qid),
            "plan": {
                "action": action,
                "question_id": qid,
                "focus": _redact_short(plan.get("focus") or "", 160),
                "rationale": _redact_short(plan.get("rationale") or "", 160),
            },
            "plan_source": state.get("plan_source"),
            "analysis": state.get("analysis"),
        }
        out["turns"] = turns
        out["recent_history"] = _recent_history({"turns": turns}, bundle)
    return out


async def evaluate_answer_node(
    state: InterviewState, bundle: ConfigBundle, *, engine_rt: InterviewRuntime | None = None
) -> dict[str, Any]:
    """判断类节点：对本轮答案评分（风格无关）。

    A3b：配置了后台评估管理器且本轮非终局时，仅登记 pending 并立即返回，
    让下一句回复先送达；下一轮/终局前由 InterviewEvalManager 等待并注入结果。
    """
    if bool(state.get("skip_evaluation")):
        # 仅提前结束/收尾轮（无新回答）不评分，避免把“候选人主动提前结束”当成答案计入维度分。
        return {}
    if engine_rt is not None:
        manager = getattr(engine_rt, "eval_manager", None)
        if manager is not None and not _evaluation_is_final_turn(state):
            trace = current_step_trace_id() or engine_rt.trace_id or f"interview:{state.get('interview_id') or ''}:evaluate_answer"
            return await manager.schedule(state, trace_id=trace)
        return await _evaluate_with_runtime(state, bundle, engine_rt)
    answer = str(state.get("answer") or "")
    qid = state.get("answered_question_id") or state.get("current_question_id") or ""
    score = _score_answer(answer)
    record = {"question_id": qid, "score": score, "answer": answer}
    question_scores = list(state.get("question_scores") or []) + [record]
    return {"question_scores": question_scores, "scores": list(question_scores)}


def _evaluation_is_final_turn(state: InterviewState) -> bool:
    """与 should_end 同口径：终局/提前结束/达到总轮次上限时必须同步评估。"""
    total_max = int(state.get("total_turns_max") or 0)
    turn_no = int(state.get("turn_no") or 0)
    return bool(
        state.get("ending")
        or state.get("early_end")
        or state.get("next_action") == "end_interview"
        or (total_max > 0 and turn_no >= total_max)
    )


async def evaluate_state_for_background(
    state: InterviewState, bundle: ConfigBundle, runtime: InterviewRuntime
) -> dict[str, Any]:
    """后台评估入口：复用同一 evaluate-answer Skill 与证据回验逻辑（无独立副本）。"""
    return await _evaluate_with_runtime(state, bundle, runtime)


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


def _aggregate_with_runtime(state: InterviewState, bundle: ConfigBundle) -> dict[str, Any]:
    """代码聚合维度分（LLM 不求和）：维度分 = 该维度有证据题目的均值；未覆盖置 None。"""
    label = str(bundle.interview.get("uncovered_dimension_label") or "未充分考察")
    questions = state.get("questions") or []
    all_dims = _all_dimension_ids(bundle)
    for q in questions:
        for dim in _dimension_ids_for_question(q):
            if dim not in all_dims:
                all_dims.append(dim)
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for rec in state.get("question_scores") or []:
        if not isinstance(rec, dict):
            continue
        dim = rec.get("dimension_id")
        score = rec.get("score")
        if not dim or isinstance(score, bool) or not isinstance(score, (int, float)):
            continue
        dim = str(dim)
        if dim not in all_dims:
            all_dims.append(dim)
        sums[dim] = sums.get(dim, 0.0) + float(score)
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


async def aggregate_dimensions_node(
    state: InterviewState, bundle: ConfigBundle, *, engine_rt: InterviewRuntime | None = None
) -> dict[str, Any]:
    """按题单维度聚合；未覆盖维度显式置 None 并标「未充分考察」，不臆造分数。"""
    if engine_rt is not None:
        return _aggregate_with_runtime(state, bundle)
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


def _provider_mode_value(engine_rt: InterviewRuntime | None) -> str:
    """取运行时 provider 的模式字符串（mock/real）；无运行时返回空串。"""
    provider = getattr(engine_rt, "provider", None)
    raw = getattr(provider, "mode", "")
    return str(getattr(raw, "value", raw) or "").strip().lower()


def _score_coverage_gate(
    dimensions: dict[str, Any],
    bundle: ConfigBundle,
    *,
    avg: float | None,
    early_end: bool,
    strong_threshold: float | None,
    recommend_threshold: float,
    pending_threshold: float,
    has_high_risk: bool = False,
) -> dict[str, Any]:
    """终评推荐门控：均分只聚合已得分维度，但覆盖不足/提前结束时不得给推荐。

    不补造未考察维度分数，也不把未考察维度按 0 分计入；改为显式输出覆盖率、
    置信度与“待定（证据不足）”结论，避免只答一题就按首题分数给出推荐。
    """
    total = len(dimensions)
    scored = sum(1 for v in dimensions.values() if isinstance(v, (int, float)) and not isinstance(v, bool))
    ratio = round(scored / total, 4) if total else 0.0
    try:
        min_ratio = float(bundle.interview.get("min_dimension_coverage_for_recommendation", 0.5))
    except (TypeError, ValueError):
        min_ratio = 0.5
    min_ratio = max(0.0, min(1.0, min_ratio))
    full_coverage = bool(total > 0 and scored == total)
    if scored == 0 or avg is None:
        status = "no_scores"
        sufficient = False
        confidence = "low"
    elif early_end:
        status = "early_end"
        sufficient = False
        confidence = "low"
    elif ratio < min_ratio:
        status = "insufficient_coverage"
        sufficient = False
        confidence = "low"
    else:
        status = "ok"
        sufficient = True
        confidence = "high" if full_coverage else "medium"

    if avg is None or not sufficient:
        recommendation = "待定"
    elif strong_threshold is not None and avg >= strong_threshold:
        recommendation = "强烈推荐" if (full_coverage and not has_high_risk) else "推荐"
    elif avg >= recommend_threshold:
        recommendation = "推荐"
    elif avg >= pending_threshold:
        recommendation = "待定"
    else:
        recommendation = "不推荐"

    pct = f"{ratio * 100:.1f}%"
    min_pct = f"{min_ratio * 100:.0f}%"
    if status == "no_scores":
        reason = "无有效维度评分，结论记为待定"
    elif status == "early_end":
        reason = (
            f"候选人提前结束面试，已考察维度均分 {avg}（{scored}/{total} 维，覆盖 {pct}）；"
            "证据不足，结论记为待定"
        )
    elif status == "insufficient_coverage":
        reason = (
            f"有效覆盖不足：仅 {scored}/{total} 维有有效评分（覆盖 {pct}，低于推荐门槛 {min_pct}）；"
            f"已考察维度均分 {avg}，不据此给出推荐，结论记为待定"
        )
    else:
        reason = f"已考察维度均分 {avg}（{scored}/{total} 维，覆盖 {pct}），按阈值规则给出 {recommendation}"
        if strong_threshold is not None and avg >= strong_threshold and recommendation != "强烈推荐":
            reason += "；因未覆盖全部维度或存在高危风险，未给出强烈推荐"

    return {
        "recommendation": recommendation,
        "recommendation_reason": reason,
        "average_score_label": "维度均分" if full_coverage else "已考察维度均分",
        "score_status": status,
        "score_confidence": confidence,
        "score_coverage": {
            "scored_dimensions": scored,
            "total_dimensions": total,
            "coverage_ratio": ratio,
            "min_coverage_ratio": min_ratio,
            "full_coverage": full_coverage,
            "sufficient_for_recommendation": sufficient,
            "status": status,
            "confidence": confidence,
        },
    }


def _final_report_with_runtime(
    state: InterviewState, bundle: ConfigBundle, engine_rt: InterviewRuntime | None = None
) -> dict[str, Any]:
    """运行时终评报告：全部字段来自代码聚合/会话语料，不臆造分数与引文。"""
    dimensions = state.get("dimensions") or {}
    scores = list(state.get("question_scores") or [])
    evaluations = list(state.get("turn_evaluations") or [])
    vals = [float(v) for v in dimensions.values() if isinstance(v, (int, float))]
    avg = round(sum(vals) / len(vals), 2) if vals else None
    persona_id = str(state.get("persona_id") or "")
    stored = state.get("persona_snapshot") if isinstance(state.get("persona_snapshot"), dict) else {}
    config_snapshot = state.get("config_snapshot") if isinstance(state.get("config_snapshot"), dict) else {}
    if stored:
        snapshot = {
            "persona_id": str(stored.get("persona_id") or persona_id),
            "label": str(stored.get("label") or ""),
            "persona_version": str(stored.get("persona_version") or stored.get("version") or ""),
            "prompt_hash": str(stored.get("prompt_hash") or ""),
            "persona_locked": bool(stored.get("persona_locked", True)),
            "core_version": str(stored.get("core_version") or ""),
            "style_scope": str(bundle.interview.get("persona_scope") or "compose_reply_only"),
            "config_snapshot_hash": str(config_snapshot.get("bundle_hash") or ""),
        }
    else:
        snapshot = {
            "persona_id": persona_id,
            "persona_version": str(bundle.interview.get("version", "")),
            "prompt_hash": persona_prompt_hash(persona_id) if persona_id in PERSONA_STYLES else "",
            "style_scope": str(bundle.interview.get("persona_scope", "compose_reply_only")),
        }
    catalog = _rubric_dimensions(bundle)
    dim_names = {did: str(d.get("name") or did) for did, d in catalog.items()}
    strengths: list[str] = []
    risks: list[str] = []
    comm_scores: list[float] = []
    comm_quotes: list[str] = []
    for ev in evaluations:
        if not isinstance(ev, dict):
            continue
        turn_no = int(ev.get("turn_no") or 0)
        qid = str(ev.get("question_id") or "")
        for rec in ev.get("dimension_scores") or []:
            if not isinstance(rec, dict):
                continue
            score = rec.get("score")
            if isinstance(score, bool) or not isinstance(score, (int, float)):
                continue
            score = float(score)
            did = str(rec.get("dimension_id") or "")
            dname = str(rec.get("dimension_name") or dim_names.get(did) or did)
            quote = str(rec.get("quote") or "").strip()
            rationale = str(rec.get("rationale") or "").strip()
            if score >= 7.0:
                text = f"第{turn_no}轮 {qid} {dname}（{score}分）"
                if quote:
                    text += f"：{quote[:80]}"
                strengths.append(text)
            elif score < 4.0:
                severity = "高" if score < 3.0 else "中"
                text = f"[严重度:{severity}] 第{turn_no}轮 {qid} {dname}（{score}分）"
                if rationale:
                    text += f"：{rationale[:100]}"
                elif quote:
                    text += f"：{quote[:80]}"
                risks.append(text)
        comm = ev.get("communication") if isinstance(ev.get("communication"), dict) else {}
        cscore = comm.get("score")
        if not isinstance(cscore, bool) and isinstance(cscore, (int, float)):
            comm_scores.append(float(cscore))
            cquote = str(comm.get("quote") or "").strip()
            if cquote:
                comm_quotes.append(f"第{turn_no}轮「{cquote[:60]}」")
    comm_avg = round(sum(comm_scores) / len(comm_scores), 2) if comm_scores else None
    if comm_avg is None:
        communication = "沟通表达：未充分考察（无有效证据）"
        comm_level = "unexamined"
    else:
        comm_level = "excellent" if comm_avg >= 7 else "pass" if comm_avg >= 4 else "fail"
        communication = f"沟通表达平均 {comm_avg:.1f}/10（{len(comm_scores)} 轮有证据，{comm_level}）"
        if comm_quotes:
            communication += "；代表引述：" + "；".join(comm_quotes[:3])
    unexamined = list(state.get("unexamined_items") or [])
    next_round: list[str] = []
    for item in unexamined:
        dim = str(item).split(":", 1)[0]
        next_round.append(f"下一轮重点考察 {dim_names.get(dim, dim)}（本轮未充分考察）")
    for dim, val in dimensions.items():
        if isinstance(val, (int, float)) and float(val) < 4.5:
            next_round.append(f"围绕 {dim_names.get(dim, dim)} 设计深挖题（本轮均分 {float(val):.1f}）")
    if not next_round:
        next_round = ["当前维度均有证据覆盖，建议下一轮加入更高难度场景题与交叉验证"]
    evidence_refs = list(state.get("evidence_refs") or [])
    for rec in scores:
        ref = rec.get("evidence_ref") if isinstance(rec, dict) else ""
        if isinstance(ref, str) and ref and ref not in evidence_refs:
            evidence_refs.append(ref)
    evaluate_meta = state.get("evaluate_meta") if isinstance(state.get("evaluate_meta"), dict) else {}
    compose_meta = state.get("compose_meta") if isinstance(state.get("compose_meta"), dict) else {}
    has_high_risk = any("[严重度:高]" in r for r in risks)
    score_gate = _score_coverage_gate(
        dimensions,
        bundle,
        avg=avg,
        early_end=bool(state.get("early_end")),
        strong_threshold=8.0,
        recommend_threshold=6.5,
        pending_threshold=4.5,
        has_high_risk=has_high_risk,
    )
    report = {
        "report_type": "interview",
        "interview_id": state.get("interview_id"),
        "application_id": state.get("application_id"),
        "job_id": str(state.get("job_id") or ""),
        "thread_id": state.get("thread_id"),
        "persona_snapshot": snapshot,
        "question_scores": scores,
        "dimension_scores": dimensions,
        "dimension_labels": {dim: dim_names.get(dim, dim) for dim in dimensions},
        "communication": communication,
        "communication_detail": {
            "score": comm_avg,
            "level": comm_level,
            "quote": comm_quotes[0] if comm_quotes else "",
        },
        "strengths": strengths,
        "risks": risks,
        "next_round_suggestions": next_round,
        "recommendation": score_gate["recommendation"],
        "recommendation_reason": score_gate["recommendation_reason"],
        "average_score": avg,
        "average_score_label": score_gate["average_score_label"],
        "score_status": score_gate["score_status"],
        "score_confidence": score_gate["score_confidence"],
        "score_coverage": score_gate["score_coverage"],
        "turn_count": answered_turn_count(state),
        "action_history": list(state.get("action_history") or []),
        "evidence_refs": evidence_refs,
        "unexamined_items": unexamined,
        "prompt_meta": {
            "persona": {
                "persona_id": snapshot.get("persona_id", ""),
                "persona_version": snapshot.get("persona_version", ""),
                "prompt_hash": snapshot.get("prompt_hash", ""),
            },
            "evaluate": evaluate_meta,
            "compose": compose_meta,
        },
        "config_snapshot": config_snapshot,
        "mode": str(
            evaluate_meta.get("mode")
            or compose_meta.get("mode")
            or _provider_mode_value(engine_rt)
            or "mock"
        ),
    }
    return {"final_report": report, "next_action": "final_report"}


async def final_report_node(
    state: InterviewState, bundle: ConfigBundle, *, engine_rt: InterviewRuntime | None = None
) -> dict[str, Any]:
    """生成 FinalReport 字典（确定性；不含真实 LLM 文本）。"""
    if engine_rt is not None:
        return _final_report_with_runtime(state, bundle, engine_rt)
    dimensions = state.get("dimensions") or {}
    scores = list(state.get("question_scores") or [])
    vals = [float(v) for v in dimensions.values() if isinstance(v, (int, float))]
    avg = round(sum(vals) / len(vals), 2) if vals else None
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
    score_gate = _score_coverage_gate(
        dimensions,
        bundle,
        avg=avg,
        early_end=bool(state.get("early_end")),
        strong_threshold=None,
        recommend_threshold=7.0,
        pending_threshold=5.0,
    )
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
        "recommendation": score_gate["recommendation"],
        "recommendation_reason": score_gate["recommendation_reason"],
        "average_score": avg,
        "average_score_label": score_gate["average_score_label"],
        "score_status": score_gate["score_status"],
        "score_confidence": score_gate["score_confidence"],
        "score_coverage": score_gate["score_coverage"],
        "turn_count": answered_turn_count(state),
        "action_history": list(state.get("action_history") or []),
        "evidence_refs": [],
        "unexamined_items": unexamined,
        "mode": "mock",
    }
    return {"final_report": report, "next_action": "final_report"}


async def hr_decide_node(
    state: InterviewState, bundle: ConfigBundle, *, engine_rt: InterviewRuntime | None = None
) -> dict[str, Any]:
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
def build_interview_graph(
    bundle: ConfigBundle | None = None,
    checkpointer: Any = None,
    *,
    runtime: InterviewRuntime | None = None,
    store: Any = None,
):
    """构建并编译模拟面试图。返回编译后的 CompiledStateGraph。

    契约：12 主节点 + fallback_plan；should_end 作为 evaluate_answer 条件边；
    await_answer / hr_decide 两处 interrupt。
    runtime/store 非空时为每个节点包装 step_runs 审计记录（graph_id=scene2:InterviewGraph）。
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
    provider_mode = _provider_mode_value(runtime)
    for name, fn in nodes.items():
        bound = partial(fn, bundle=cfg, engine_rt=runtime)
        if runtime is not None and store is not None:
            builder.add_node(
                name,
                wrap_node_with_recorder(
                    name,
                    bound,
                    store=store,
                    graph_id=INTERVIEW_GRAPH_ID,
                    graph_version=INTERVIEW_GRAPH_VERSION,
                    default_mode=provider_mode or None,
                ),
            )
        else:
            builder.add_node(name, bound)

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
