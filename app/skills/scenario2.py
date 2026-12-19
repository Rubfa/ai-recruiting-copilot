"""场景二（模拟面试）Skill 处理器：analyze-answer / plan-turn / compose-reply / evaluate-answer。

边界（人设选项 A）：
- 判断类 Skill（analyze-answer / plan-turn / evaluate-answer）不接收、不读取任何人设字段；
  输入 payload 出现 persona_* / reply_style 等人设字段时直接 fail-closed。
- 仅 compose-reply 注入锁定人设风格块（persona_prompt），且只执行已校验计划，不改变动作/题号/评分。
- 证据回验由确定性代码完成：analyze/evaluate 的 quote 必须能逐字定位到本轮回答原文
  （允许先在等长 PII 脱敏视图定位，再按相同偏移切回原文，偏移不漂移）。
"""
from __future__ import annotations

import re
from typing import Any

from app.core.personas import INTERVIEW_PROMPT_NAMES
from app.core.prompts import PromptError, PromptLoader, RenderedPrompt
from app.services.pii import build_llm_redacted_text
from app.skills.base import (
    SkillContext,
    SkillExecutionError,
    SkillOutcome,
    SkillRegistry,
    call_llm_json,
)
from app.skills.manifest import (
    ManifestError,
    load_manifests_dir,
    default_manifest_dir,
)
from app.skills.scenario1 import manifest_to_spec

_PROMPT_LOADER = PromptLoader()

# 判断类 Skill 禁止出现的人设相关字段（选项 A：人格只改怎么说，不改怎么判）
_PERSONA_FIELDS = frozenset(
    {
        "persona_id",
        "persona_label",
        "persona_version",
        "persona_prompt",
        "persona_md",
        "methodology_md",
        "reply_style",
        "style",
        "tone",
    }
)
_LEAK_PATTERNS = (
    "system prompt",
    "system_prompt",
    "系统提示词",
    "rubric 锚点",
    "评分标准",
    "评分规则",
    "<<<untrusted_document>>>",
)


def scenario2_manifest_dir():
    """场景二 manifest 目录：app/skills/manifests_scenario2/。"""
    return default_manifest_dir().parent / "manifests_scenario2"


def _render_prompt(
    name: str, context: dict[str, Any], ctx: SkillContext | None = None
) -> RenderedPrompt:
    """渲染场景二 Prompt 模板；缺失/版本不一致 fail-closed。"""
    try:
        rendered = _PROMPT_LOADER.render(name, context)
    except PromptError as exc:
        raise SkillExecutionError(
            "PROMPT_ERROR", f"prompt 渲染失败 {name}: {exc.message}", retryable=False
        ) from exc
    expected = ctx.expected_prompt_version if ctx is not None else ""
    if expected and rendered.prompt_version != expected:
        raise SkillExecutionError(
            "PROMPT_VERSION_MISMATCH",
            f"prompt 版本不匹配 {name}: 渲染得到 {rendered.prompt_version}，manifest 期望 {expected}",
            retryable=False,
        )
    return rendered


def _reject_persona(payload: dict[str, Any], skill: str) -> None:
    """判断类 Skill 防御性拒绝人设字段：人设只允许进 compose-reply。"""
    leaked = sorted(k for k in payload if k in _PERSONA_FIELDS)
    if leaked:
        raise SkillExecutionError(
            "PERSONA_LEAK_FORBIDDEN",
            f"{skill} 为判断类 Skill，禁止接收人设字段: {leaked}",
            retryable=False,
        )


def _require_str(payload: dict[str, Any], key: str, *, allow_empty: bool = False) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise SkillExecutionError("INVALID_INPUT", f"字段 {key!r} 必须是非空字符串")
    return value


def _redacted_answer(answer: str, payload: dict[str, Any]) -> str:
    """本轮回答的 LLM 脱敏视图：显式传入时必须与原文等长；缺省由原文现场生成。"""
    raw = payload.get("llm_redacted_text")
    if raw is None or raw == "":
        return build_llm_redacted_text(answer)[0]
    if not isinstance(raw, str) or len(raw) != len(answer):
        raise SkillExecutionError(
            "INVALID_INPUT",
            "llm_redacted_text 必须是与 answer 等长的字符串（脱敏不得改变字符偏移）",
        )
    return raw


def _locate_quote(raw_text: str, quote: Any, redacted_text: str | None) -> str | None:
    """在原文逐字定位 quote；未命中时在等长脱敏视图定位后按相同偏移切回原文。"""
    if not isinstance(quote, str) or not quote:
        return None
    if quote in raw_text:
        return quote
    if redacted_text and len(redacted_text) == len(raw_text):
        idx = redacted_text.find(quote)
        if idx >= 0:
            return raw_text[idx : idx + len(quote)]
    return None


def _normalize_level(score: float | None) -> str:
    if score is None:
        return "unexamined"
    if score >= 7:
        return "excellent"
    if score >= 4:
        return "pass"
    return "fail"


# --------------------------------------------------------------------------- #
# analyze-answer
# --------------------------------------------------------------------------- #
async def _analyze_answer(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
    _reject_persona(payload, "analyze-answer")
    for key in ("interview_id", "question_id", "question", "answer"):
        _require_str(payload, key)
    turn_no = payload.get("turn_no")
    if isinstance(turn_no, bool) or not isinstance(turn_no, int) or turn_no < 1:
        raise SkillExecutionError("INVALID_INPUT", "turn_no 必须是 >=1 的整数")
    answer = str(payload["answer"])
    redacted = _redacted_answer(answer, payload)
    dimensions = payload.get("dimensions") or []
    recent_history = payload.get("recent_history") or []
    rolling_summary = str(payload.get("rolling_summary") or "")
    if not isinstance(dimensions, list) or not isinstance(recent_history, list):
        raise SkillExecutionError("INVALID_INPUT", "dimensions 与 recent_history 必须是数组")

    context = {
        "interview_id": payload["interview_id"],
        "turn_no": turn_no,
        "question_id": payload["question_id"],
        "question": payload["question"],
        "dimensions": dimensions,
        "recent_history": recent_history,
        "rolling_summary": rolling_summary,
        "llm_redacted_text": redacted,
    }
    rendered = _render_prompt("interview_answer_analyze", context, ctx)
    raw, tokens, model = await call_llm_json(
        ctx,
        purpose="interview_analyze_answer",
        system_prompt=rendered.system,
        user_prompt=rendered.user,
        input_data={
            "interview_id": payload["interview_id"],
            "turn_no": turn_no,
            "question_id": payload["question_id"],
            "question": payload["question"],
            "dimensions": dimensions,
            "recent_history": recent_history,
            "rolling_summary": rolling_summary,
            "llm_redacted_text": redacted,
        },
    )

    def _bad(msg: str) -> SkillExecutionError:
        return SkillExecutionError("LLM_BAD_SCHEMA", f"analyze-answer 输出不合法: {msg}", retryable=True)

    if not isinstance(raw, dict):
        raise _bad("顶层不是对象")
    summary = raw.get("answer_summary")
    if not isinstance(summary, str):
        raise _bad("answer_summary 必须是字符串")
    claims = raw.get("claims", [])
    metrics = raw.get("metrics", [])
    if not isinstance(claims, list) or any(not isinstance(c, str) for c in claims):
        raise _bad("claims 必须是字符串数组")
    if not isinstance(metrics, list) or any(not isinstance(m, str) for m in metrics):
        raise _bad("metrics 必须是字符串数组")
    needs_follow_up = raw.get("needs_follow_up")
    if not isinstance(needs_follow_up, bool):
        raise _bad("needs_follow_up 必须是布尔值")
    follow_up_reason = raw.get("follow_up_reason", "")
    if not isinstance(follow_up_reason, str):
        raise _bad("follow_up_reason 必须是字符串")

    def _verified_quotes(items: Any, field: str) -> list[dict[str, Any]]:
        if not isinstance(items, list):
            raise _bad(f"{field} 必须是数组")
        out: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                raise _bad(f"{field} 元素必须是对象")
            quote = item.get("quote")
            located = _locate_quote(answer, quote, redacted)
            if located is None:
                raise SkillExecutionError(
                    "EVIDENCE_VERIFY_FAILED",
                    f"analyze-answer 的 {field}.quote 无法在回答原文逐字定位",
                    retryable=True,
                )
            copied = dict(item)
            copied["quote"] = located
            out.append(copied)
        return out

    evidence_quotes = _verified_quotes(raw.get("evidence_quotes", []), "evidence_quotes")
    contradictions = _verified_quotes(raw.get("contradictions", []), "contradictions")
    for item in contradictions:
        wt = item.get("with_turn_no", 0)
        if isinstance(wt, bool) or not isinstance(wt, int) or wt < 0:
            raise _bad("contradictions.with_turn_no 必须是非负整数")
        if not isinstance(item.get("summary", ""), str):
            raise _bad("contradictions.summary 必须是字符串")
    memory_facts = _verified_quotes(raw.get("memory_facts", []), "memory_facts")
    for item in memory_facts:
        if not isinstance(item.get("fact", ""), str):
            raise _bad("memory_facts.fact 必须是字符串")
        tn = item.get("turn_no", turn_no)
        if isinstance(tn, bool) or not isinstance(tn, int) or tn < 1:
            raise _bad("memory_facts.turn_no 必须是正整数")
        item["turn_no"] = tn

    data = {
        "answer_summary": summary,
        "claims": claims,
        "evidence_quotes": evidence_quotes,
        "metrics": metrics,
        "contradictions": contradictions,
        "memory_facts": memory_facts,
        "needs_follow_up": needs_follow_up,
        "follow_up_reason": follow_up_reason,
    }
    return SkillOutcome(
        data=data,
        tokens=tokens,
        model=model,
        prompt_version=rendered.prompt_version,
        prompt_hash=rendered.prompt_hash,
    )


# --------------------------------------------------------------------------- #
# plan-turn
# --------------------------------------------------------------------------- #
async def _plan_turn(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
    _reject_persona(payload, "plan-turn")
    for key in ("interview_id", "current_question_id", "current_question"):
        _require_str(payload, key, allow_empty=(key == "current_question"))
    turn_no = payload.get("turn_no")
    question_index = payload.get("question_index")
    total_questions = payload.get("total_questions")
    follow_up_count = payload.get("follow_up_count")
    follow_up_max = payload.get("follow_up_per_question_max")
    total_turns_max = payload.get("total_turns_max")
    for key, value, minimum in (
        ("turn_no", turn_no, 0),
        ("question_index", question_index, 0),
        ("total_questions", total_questions, 1),
        ("follow_up_count", follow_up_count, 0),
        ("follow_up_per_question_max", follow_up_max, 0),
        ("total_turns_max", total_turns_max, 1),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise SkillExecutionError("INVALID_INPUT", f"{key} 必须是 >= {minimum} 的整数")
    allowed_actions = payload.get("allowed_actions") or []
    if not isinstance(allowed_actions, list) or not allowed_actions or any(
        not isinstance(a, str) or not a for a in allowed_actions
    ):
        raise SkillExecutionError("INVALID_INPUT", "allowed_actions 必须是非空字符串数组")
    remaining_questions = payload.get("remaining_questions") or []
    analysis = payload.get("analysis")
    if not isinstance(remaining_questions, list):
        raise SkillExecutionError("INVALID_INPUT", "remaining_questions 必须是数组")
    if not isinstance(analysis, dict):
        raise SkillExecutionError("INVALID_INPUT", "analysis 必须是对象")
    coverage = payload.get("coverage") or {}
    must_have = payload.get("must_have") or []
    memory_facts = payload.get("memory_facts") or []
    if not isinstance(coverage, dict) or not isinstance(must_have, list) or not isinstance(memory_facts, list):
        raise SkillExecutionError("INVALID_INPUT", "coverage/must_have/memory_facts 类型非法")
    redacted = str(payload.get("llm_redacted_text") or "")

    context = {
        "interview_id": payload["interview_id"],
        "turn_no": turn_no,
        "current_question_id": payload["current_question_id"],
        "current_question": payload["current_question"],
        "question_index": question_index,
        "total_questions": total_questions,
        "remaining_questions": remaining_questions,
        "follow_up_count": follow_up_count,
        "follow_up_per_question_max": follow_up_max,
        "total_turns_max": total_turns_max,
        "allowed_actions": allowed_actions,
        "must_have": must_have,
        "coverage": coverage,
        "analysis": analysis,
        "memory_facts": memory_facts,
        "llm_redacted_text": redacted,
    }
    rendered = _render_prompt("interview_turn_plan", context, ctx)
    raw, tokens, model = await call_llm_json(
        ctx,
        purpose="interview_plan_turn",
        system_prompt=rendered.system,
        user_prompt=rendered.user,
        input_data={**context},
    )
    if not isinstance(raw, dict):
        raise SkillExecutionError("LLM_BAD_SCHEMA", "plan-turn 输出顶层必须为对象", retryable=True)
    action = raw.get("action")
    if not isinstance(action, str) or not action.strip():
        raise SkillExecutionError("LLM_BAD_SCHEMA", "plan-turn 缺少 action", retryable=True)
    target = raw.get("target_question_id", "")
    if target is None:
        target = ""
    if not isinstance(target, str):
        raise SkillExecutionError("LLM_BAD_SCHEMA", "plan-turn.target_question_id 必须是字符串", retryable=True)
    focus = raw.get("focus", "")
    reason = raw.get("reason", "")
    fallback_action = raw.get("fallback_action", "")
    for key, value in (("focus", focus), ("reason", reason), ("fallback_action", fallback_action)):
        if not isinstance(value, str):
            raise SkillExecutionError("LLM_BAD_SCHEMA", f"plan-turn.{key} 必须是字符串", retryable=True)
    data = {
        "action": action.strip(),
        "question_id": target.strip() or None,
        "rationale": reason,
        "focus": focus,
        "fallback_action": fallback_action.strip(),
    }
    return SkillOutcome(
        data=data,
        tokens=tokens,
        model=model,
        prompt_version=rendered.prompt_version,
        prompt_hash=rendered.prompt_hash,
    )


# --------------------------------------------------------------------------- #
# compose-reply（唯一注入人设风格块）
# --------------------------------------------------------------------------- #
async def _compose_reply(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
    for key in ("interview_id", "persona_id", "persona_label", "persona_version", "persona_prompt", "action"):
        _require_str(payload, key)
    turn_no = payload.get("turn_no")
    if isinstance(turn_no, bool) or not isinstance(turn_no, int) or turn_no < 0:
        raise SkillExecutionError("INVALID_INPUT", "turn_no 必须是 >=0 的整数")
    persona_id = str(payload["persona_id"])
    whitelist = [str(x) for x in (ctx.bundle.interview.get("personas_whitelist") or [])]
    if persona_id not in whitelist:
        raise SkillExecutionError(
            "UNKNOWN_PERSONA", f"未知人设: {persona_id!r}；白名单: {whitelist}", retryable=False
        )
    validated_plan = payload.get("validated_plan")
    if not isinstance(validated_plan, dict) or not validated_plan:
        raise SkillExecutionError("INVALID_INPUT", "validated_plan 必须是非空对象")
    question_id = payload.get("question_id")
    if question_id is not None and not isinstance(question_id, str):
        raise SkillExecutionError("INVALID_INPUT", "question_id 必须是字符串或 null")
    question = str(payload.get("question") or "")
    focus = str(payload.get("focus") or "")
    reply_style = str(payload.get("reply_style") or "")
    redacted = str(payload.get("llm_redacted_text") or "")

    context = {
        "interview_id": payload["interview_id"],
        "turn_no": turn_no,
        "persona_id": persona_id,
        "persona_label": payload["persona_label"],
        "persona_version": payload["persona_version"],
        "persona_prompt": payload["persona_prompt"],
        "action": payload["action"],
        "question_id": question_id or "",
        "question": question,
        "focus": focus,
        "reply_style": reply_style,
        "validated_plan": validated_plan,
        "llm_redacted_text": redacted,
    }
    rendered = _render_prompt("interview_compose_reply", context, ctx)
    raw, tokens, model = await call_llm_json(
        ctx,
        purpose="interview_compose_reply",
        system_prompt=rendered.system,
        user_prompt=rendered.user,
        input_data={**context},
    )
    if not isinstance(raw, dict):
        raise SkillExecutionError("LLM_BAD_SCHEMA", "compose-reply 输出顶层必须为对象", retryable=True)
    reply = raw.get("reply")
    if not isinstance(reply, str) or not reply.strip():
        raise SkillExecutionError("LLM_BAD_SCHEMA", "compose-reply.reply 必须是非空字符串", retryable=True)
    tone = raw.get("tone", "")
    if tone is None:
        tone = ""
    if not isinstance(tone, str):
        raise SkillExecutionError("LLM_BAD_SCHEMA", "compose-reply.tone 必须是字符串", retryable=True)
    lowered = reply.lower()
    for marker in _LEAK_PATTERNS:
        if marker in lowered:
            raise SkillExecutionError(
                "REPLY_LEAK_FORBIDDEN",
                f"compose-reply 回复泄露内部字段/提示词标记: {marker!r}",
                retryable=True,
            )
    data = {
        "reply": reply.strip(),
        "tone": tone.strip() or str(payload["persona_label"]),
        "action": str(payload["action"]),
        "question_id": question_id,
        "persona_id": persona_id,
        "persona_version": str(payload["persona_version"]),
    }
    return SkillOutcome(
        data=data,
        tokens=tokens,
        model=model,
        prompt_version=rendered.prompt_version,
        prompt_hash=rendered.prompt_hash,
    )


# --------------------------------------------------------------------------- #
# evaluate-answer（不读人设；逐维打分 + 原文引用回验）
# --------------------------------------------------------------------------- #
async def _evaluate_answer(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
    _reject_persona(payload, "evaluate-answer")
    for key in ("interview_id", "question_id", "question", "answer"):
        _require_str(payload, key)
    turn_no = payload.get("turn_no")
    if isinstance(turn_no, bool) or not isinstance(turn_no, int) or turn_no < 1:
        raise SkillExecutionError("INVALID_INPUT", "turn_no 必须是 >=1 的整数")
    dimensions = payload.get("dimensions")
    if not isinstance(dimensions, list) or not dimensions:
        raise SkillExecutionError("INVALID_INPUT", "dimensions 必须是非空数组")
    dim_ids: list[str] = []
    for dim in dimensions:
        if not isinstance(dim, dict) or not isinstance(dim.get("id"), str) or not dim["id"]:
            raise SkillExecutionError("INVALID_INPUT", "dimensions 每项必须为含非空 id 的对象")
        dim_ids.append(dim["id"])
    if len(set(dim_ids)) != len(dim_ids):
        raise SkillExecutionError("INVALID_INPUT", "dimensions 的 id 不允许重复")
    answer = str(payload["answer"])
    redacted = _redacted_answer(answer, payload)
    question_rubric = payload.get("question_rubric") or {}
    rubric_anchors = payload.get("rubric_anchors") or {}
    if not isinstance(question_rubric, dict) or not isinstance(rubric_anchors, dict):
        raise SkillExecutionError("INVALID_INPUT", "question_rubric/rubric_anchors 必须是对象")

    context = {
        "interview_id": payload["interview_id"],
        "turn_no": turn_no,
        "question_id": payload["question_id"],
        "question": payload["question"],
        "question_rubric": question_rubric,
        "dimensions": dimensions,
        "rubric_anchors": rubric_anchors,
        "llm_redacted_text": redacted,
    }
    rendered = _render_prompt("interview_answer_evaluate", context, ctx)
    raw, tokens, model = await call_llm_json(
        ctx,
        purpose="interview_answer_evaluate",
        system_prompt=rendered.system,
        user_prompt=rendered.user,
        input_data={**context},
    )

    def _bad(msg: str) -> SkillExecutionError:
        return SkillExecutionError("LLM_BAD_SCHEMA", f"evaluate-answer 输出不合法: {msg}", retryable=True)

    if not isinstance(raw, dict):
        raise _bad("顶层不是对象")
    raw_scores = raw.get("dimension_scores")
    if not isinstance(raw_scores, list):
        raise _bad("dimension_scores 必须是数组")
    seen: list[str] = []
    raw_unexamined = raw.get("unexamined_dimension_ids", [])
    if not isinstance(raw_unexamined, list) or any(not isinstance(x, str) for x in raw_unexamined):
        raise _bad("unexamined_dimension_ids 必须是字符串数组")
    unexamined: list[str] = []
    for did in raw_unexamined:
        if did not in dim_ids:
            raise _bad(f"unexamined_dimension_ids 含未知维度 {did!r}")
        if did not in unexamined:
            unexamined.append(did)
    notes = raw.get("notes", "")
    if not isinstance(notes, str):
        raise _bad("notes 必须是字符串")

    normalized: list[dict[str, Any]] = []
    for item in raw_scores:
        if not isinstance(item, dict):
            raise _bad("dimension_scores 元素必须是对象")
        did = item.get("dimension_id")
        if not isinstance(did, str) or did not in dim_ids:
            raise _bad(f"dimension_scores 含未知维度 {did!r}")
        if did in seen:
            raise _bad(f"dimension_scores 维度重复 {did!r}")
        seen.append(did)
        score = item.get("score")
        if score is not None:
            if isinstance(score, bool) or not isinstance(score, (int, float)) or not (0 <= float(score) <= 10):
                raise _bad(f"维度 {did} 分数非法: {score!r}")
            score = float(score)
        quote = item.get("quote", "")
        rationale = item.get("rationale", "")
        if not isinstance(quote, str) or not isinstance(rationale, str):
            raise _bad(f"维度 {did} 的 quote/rationale 必须是字符串")
        if score is None:
            if did not in unexamined:
                unexamined.append(did)
            located = _locate_quote(answer, quote, redacted) if quote else ""
            quote_out = located or ""
        else:
            located = _locate_quote(answer, quote, redacted)
            if located is None:
                # 证据回验失败：按约定降级为未充分考察，不臆造分数
                score = None
                quote_out = ""
                rationale = (rationale + "；证据回验失败已降级为未充分考察").strip("；")
                if did not in unexamined:
                    unexamined.append(did)
            else:
                quote_out = located
        normalized.append(
            {
                "dimension_id": did,
                "score": score,
                "level": _normalize_level(score),
                "quote": quote_out,
                "rationale": rationale,
            }
        )
    missing = [did for did in dim_ids if did not in seen]
    if missing:
        raise _bad(f"dimension_scores 未覆盖全部维度，缺少 {missing}")

    comm_raw = raw.get("communication")
    if not isinstance(comm_raw, dict):
        raise _bad("communication 必须是对象")
    comm_score = comm_raw.get("score")
    if comm_score is not None:
        if isinstance(comm_score, bool) or not isinstance(comm_score, (int, float)) or not (0 <= float(comm_score) <= 10):
            raise _bad(f"communication.score 非法: {comm_score!r}")
        comm_score = float(comm_score)
    comm_quote = comm_raw.get("quote", "")
    comm_rationale = comm_raw.get("rationale", "")
    if not isinstance(comm_quote, str) or not isinstance(comm_rationale, str):
        raise _bad("communication 的 quote/rationale 必须是字符串")
    located_comm = _locate_quote(answer, comm_quote, redacted) if comm_quote else None
    if comm_score is not None and located_comm is None:
        comm_score = None
        comm_quote_out = ""
        comm_rationale = (comm_rationale + "；证据回验失败已降级").strip("；")
    else:
        comm_quote_out = located_comm or ""

    data = {
        "dimension_scores": normalized,
        "communication": {
            "score": comm_score,
            "level": _normalize_level(comm_score),
            "quote": comm_quote_out,
            "rationale": comm_rationale,
        },
        "unexamined_dimension_ids": unexamined,
        "notes": notes,
    }
    return SkillOutcome(
        data=data,
        tokens=tokens,
        model=model,
        prompt_version=rendered.prompt_version,
        prompt_hash=rendered.prompt_hash,
    )


# --------------------------------------------------------------------------- #
# 注册入口
# --------------------------------------------------------------------------- #
def register_scenario2_skills(registry: SkillRegistry, manifests_dir: Any = None) -> SkillRegistry:
    """从场景二 manifest 目录加载并注册 4 个面试 Skill（fail-closed）。"""
    directory = scenario2_manifest_dir() if manifests_dir is None else manifests_dir
    manifests = load_manifests_dir(directory)
    module_globals = globals()
    for manifest in manifests:
        if manifest.scenario != "scenario2":
            raise ManifestError(
                "MANIFEST_SCENARIO_MISMATCH",
                f"{manifest.name}: scenario={manifest.scenario!r} 不属于场景二注册入口",
            )
        handler = module_globals.get(manifest.handler)
        if handler is None or not callable(handler):
            raise ManifestError(
                "MANIFEST_HANDLER_MISSING",
                f"{manifest.name}: handler {manifest.handler!r} 在 scenario2 模块中不存在或不可调用",
            )
        registry.register(manifest_to_spec(manifest, handler))
    return registry


def build_interview_registry() -> SkillRegistry:
    """场景二 Skill 注册表（4 个面试 Skill）。"""
    registry = SkillRegistry()
    register_scenario2_skills(registry)
    return registry


__all__ = [
    "INTERVIEW_PROMPT_NAMES",
    "build_interview_registry",
    "register_scenario2_skills",
    "scenario2_manifest_dir",
]
