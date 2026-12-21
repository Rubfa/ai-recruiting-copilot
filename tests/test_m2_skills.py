"""M2 切片 C：场景二 4 个 Skill（analyze-answer / plan-turn / compose-reply / evaluate-answer）。

覆盖：
- JSON manifest + SKILL.md 完整性、注册顺序与 prompt_version；
- 4 Skill 经 MockProvider 全链路可跑，meta.prompt_hash 等于 PromptLoader 真实 sha256；
- 判断类 Skill（analyze/plan/evaluate）不接收人设字段：schema 与 handler 双重 fail-closed，
  实际 LLM 请求的 messages/input_data 不含人设文本；
- compose-reply 是唯一注入人设风格块的 Skill：3 角色同计划动作/题号一致、表达不同；
- Mock 输入感知：短/模糊回答触发追问，含量化指标的长回答推进下一题，评分随回答质量变化；
- 负例：证据回验失败（analyze 抛错 / evaluate 降级未充分考察）、计划动作不被本层私改（交 validator）、
  未知人设拒绝、回复泄露内部标记拒绝、模板缺失 fail-closed。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.core.config import load_config
from app.core.personas import PERSONA_IDS, load_persona
from app.core.prompts import PromptLoader
from app.providers.llm import MockProvider
from app.skills import (
    SkillContext,
    SkillExecutionError,
    build_interview_registry,
)
from app.skills import scenario2 as s2
from app.skills.manifest import load_manifests_dir
from app.skills.scenario2 import scenario2_manifest_dir

pytestmark = [pytest.mark.m2_contract, pytest.mark.unit, pytest.mark.mock]

REPO_ROOT = Path(__file__).resolve().parents[1]

LONG_ANSWER = (
    "我在上一家公司负责订单服务重构，通过引入异步队列与分库分表，把 P99 延迟从 800ms 降到 120ms，"
    "并补齐了监控与压测流程，连续 6 个月没有出现 P1 故障，团队复用了这套方案。"
)
SHORT_ANSWER = "我做了3年"
PII_ANSWER = "联系电话：13800138000，我负责订单服务重构，P99 延迟下降 60%。"

DIMENSIONS = [
    {"id": "problem_solving", "name": "问题分析与解决", "weight": 0.4},
    {"id": "coding_quality", "name": "工程质量", "weight": 0.3},
    {"id": "communication", "name": "沟通协作", "weight": 0.3},
]

ALLOWED_ACTIONS = [
    "ask_new",
    "follow_up",
    "probe_evidence",
    "challenge_contradiction",
    "transition_phase",
    "end_interview",
]

SKILL_TEMPLATE = {
    "analyze-answer": "interview_answer_analyze",
    "plan-turn": "interview_turn_plan",
    "compose-reply": "interview_compose_reply",
    "evaluate-answer": "interview_answer_evaluate",
}


def _ctx(bundle, provider: MockProvider) -> SkillContext:
    return SkillContext(provider=provider, bundle=bundle, trace_id="trace-m2-skills")


def _analyze_payload(answer: str = LONG_ANSWER) -> dict[str, Any]:
    return {
        "interview_id": "iv-1",
        "turn_no": 1,
        "question_id": "q1",
        "question": "介绍一个你解决过的最有挑战的技术问题",
        "answer": answer,
        "dimensions": DIMENSIONS,
        "recent_history": [],
        "rolling_summary": "",
    }


def _plan_payload(analysis: dict[str, Any], *, follow_up_count: int = 0) -> dict[str, Any]:
    return {
        "interview_id": "iv-1",
        "turn_no": 1,
        "current_question_id": "q1",
        "current_question": "介绍一个你解决过的最有挑战的技术问题",
        "question_index": 0,
        "total_questions": 2,
        "remaining_questions": [{"id": "q2", "question": "你如何保证交付质量"}],
        "follow_up_count": follow_up_count,
        "follow_up_per_question_max": 2,
        "total_turns_max": 12,
        "allowed_actions": ALLOWED_ACTIONS,
        "analysis": analysis,
    }


def _compose_payload(
    persona_id: str,
    *,
    action: str = "ask_new",
    question_id: str | None = "q2",
    question: str = "你如何保证交付质量",
) -> dict[str, Any]:
    pkg = load_persona(persona_id)
    return {
        "interview_id": "iv-1",
        "turn_no": 1,
        "persona_id": pkg.persona_id,
        "persona_label": pkg.label,
        "persona_version": pkg.version,
        "persona_prompt": pkg.prompt,
        "action": action,
        "question_id": question_id,
        "question": question,
        "focus": "考察交付质量",
        "reply_style": "",
        "validated_plan": {
            "action": action,
            "question_id": question_id,
            "focus": "考察交付质量",
            "rationale": "当前问题回答充分，进入下一题",
        },
    }


def _evaluate_payload(answer: str = LONG_ANSWER) -> dict[str, Any]:
    return {
        "interview_id": "iv-1",
        "turn_no": 1,
        "question_id": "q1",
        "question": "介绍一个你解决过的最有挑战的技术问题",
        "answer": answer,
        "dimensions": DIMENSIONS,
        "question_rubric": {"excellent": "完整场景+个人贡献+量化结果"},
        "rubric_anchors": {"5": "完整场景与可验证结果", "3": "有过程但量化不足", "1": "泛泛而谈"},
    }


# --------------------------------------------------------------------------- #
# 资产与注册
# --------------------------------------------------------------------------- #
def test_scenario2_manifests_and_skill_docs_complete():
    directory = scenario2_manifest_dir()
    manifests = load_manifests_dir(directory)
    assert [m.name for m in manifests] == [
        "analyze-answer",
        "plan-turn",
        "compose-reply",
        "evaluate-answer",
    ]
    for m in manifests:
        assert m.scenario == "scenario2"
        expected = f"{SKILL_TEMPLATE[m.name]}@v0.2" if m.name == "analyze-answer" else f"{SKILL_TEMPLATE[m.name]}@v0.1"
        assert m.prompt_version == expected
        raw = json.loads((directory / m.name / "manifest.json").read_text(encoding="utf-8"))
        assert raw["manifest_version"] == 1
        doc = (directory / m.name / "SKILL.md").read_text(encoding="utf-8")
        assert doc.startswith(f"# {m.name}")
        assert "边界" in doc and "输入" in doc and "输出" in doc


def test_default_scenario1_registry_unchanged_and_interview_registry_has_four():
    from app.skills import build_registry

    assert len(build_registry().list()) == 9
    registry = build_interview_registry()
    assert [s["name"] for s in registry.list()] == [
        "analyze-answer",
        "plan-turn",
        "compose-reply",
        "evaluate-answer",
    ]


# --------------------------------------------------------------------------- #
# 全链路 + prompt_hash
# --------------------------------------------------------------------------- #
async def test_four_skills_run_with_mock_and_real_prompt_hash():
    bundle = load_config()
    provider = MockProvider()
    registry = build_interview_registry()
    loader = PromptLoader()
    ctx = _ctx(bundle, provider)

    r_analyze = await registry.invoke("analyze-answer", _analyze_payload(), ctx)
    assert r_analyze.ok and r_analyze.error is None
    r_plan = await registry.invoke("plan-turn", _plan_payload(dict(r_analyze.data)), ctx)
    assert r_plan.ok and r_plan.error is None
    r_compose = await registry.invoke(
        "compose-reply",
        _compose_payload(
            "strict_tech_director",
            action=r_plan.data["action"],
            question_id=r_plan.data["question_id"],
            question="你如何保证交付质量",
        ),
        ctx,
    )
    assert r_compose.ok and r_compose.error is None
    r_eval = await registry.invoke("evaluate-answer", _evaluate_payload(), ctx)
    assert r_eval.ok and r_eval.error is None

    for res, skill in (
        (r_analyze, "analyze-answer"),
        (r_plan, "plan-turn"),
        (r_compose, "compose-reply"),
        (r_eval, "evaluate-answer"),
    ):
        template = SKILL_TEMPLATE[skill]
        expected_v = "v0.2" if skill == "analyze-answer" else "v0.1"
        assert res.meta.prompt_version == f"{template}@{expected_v}"
        assert res.meta.prompt_hash == loader.load(template).sha256
        assert len(res.meta.prompt_hash) == 64
        assert res.meta.mode == "mock"
    assert provider.calls == 4
    assert provider.calls_by_purpose == {
        "interview_analyze_answer": 1,
        "interview_plan_turn": 1,
        "interview_compose_reply": 1,
        "interview_answer_evaluate": 1,
    }


# --------------------------------------------------------------------------- #
# 人设选项 A：判断类不读人设；compose 仅改表达
# --------------------------------------------------------------------------- #
async def test_judgment_skills_never_receive_persona_in_requests():
    bundle = load_config()
    provider = MockProvider()
    registry = build_interview_registry()
    ctx = _ctx(bundle, provider)
    persona_text_markers = []
    for pid in PERSONA_IDS:
        pkg = load_persona(pid)
        persona_text_markers.append(pkg.label)
        persona_text_markers.append(pkg.prompt[:40])

    r_analyze = await registry.invoke("analyze-answer", _analyze_payload(), ctx)
    r_plan = await registry.invoke("plan-turn", _plan_payload(dict(r_analyze.data)), ctx)
    r_eval = await registry.invoke("evaluate-answer", _evaluate_payload(), ctx)
    assert r_analyze.ok and r_plan.ok and r_eval.ok

    for req in provider.requests:
        assert req.purpose in (
            "interview_analyze_answer",
            "interview_plan_turn",
            "interview_answer_evaluate",
        )
        blob = json.dumps(
            {"messages": req.messages, "input_data": req.input_data},
            ensure_ascii=False,
            default=str,
        )
        assert "persona" not in blob.lower()
        for marker in persona_text_markers:
            assert marker not in blob
    # 判断类 schema 直接拒绝人设字段（registry 在进入 handler 前拦截）
    leaked = dict(_evaluate_payload(), persona_id="friendly_hr")
    blocked = await registry.invoke("evaluate-answer", leaked, ctx)
    assert not blocked.ok and blocked.error.code == "INVALID_INPUT"
    # handler 防御性检查同样拒绝（绕过 registry 直接调 handler）
    with pytest.raises(SkillExecutionError) as exc_info:
        await s2._analyze_answer(dict(_analyze_payload(), persona_prompt="你是亲和 HR"), ctx)
    assert exc_info.value.code == "PERSONA_LEAK_FORBIDDEN"


async def test_three_personas_same_plan_but_different_expression():
    bundle = load_config()
    provider = MockProvider()
    registry = build_interview_registry()
    ctx = _ctx(bundle, provider)

    actions: set[tuple[str, str | None]] = set()
    replies: dict[str, str] = {}
    tones: set[str] = set()
    for pid in PERSONA_IDS:
        payload = _compose_payload(pid)
        res = await registry.invoke("compose-reply", payload, ctx)
        assert res.ok
        actions.add((res.data["action"], res.data["question_id"]))
        replies[pid] = res.data["reply"]
        tones.add(res.data["tone"])
        assert res.data["persona_id"] == pid
        assert res.data["persona_version"] == payload["persona_version"]
        assert "你如何保证交付质量" in res.data["reply"]
    assert len(actions) == 1
    assert len(set(replies.values())) == len(PERSONA_IDS)
    assert len(tones) == len(PERSONA_IDS)

    # evaluate 同题同答在 3 角色下完全一致（判断类不读人设）
    eval_results = []
    for _ in PERSONA_IDS:
        res = await registry.invoke("evaluate-answer", _evaluate_payload(), ctx)
        assert res.ok
        eval_results.append(res.data)
    assert all(r == eval_results[0] for r in eval_results)

    # compose 请求里确实注入了对应人设 prompt，而 evaluate 请求里没有
    compose_requests = [r for r in provider.requests if r.purpose == "interview_compose_reply"]
    assert len(compose_requests) == len(PERSONA_IDS)
    for req, pid in zip(compose_requests, PERSONA_IDS):
        assert req.input_data["persona_id"] == pid
        assert load_persona(pid).prompt in req.input_data["persona_prompt"]


# --------------------------------------------------------------------------- #
# Mock 输入感知
# --------------------------------------------------------------------------- #
async def test_mock_is_input_sensitive_for_analysis_plan_and_scores():
    bundle = load_config()
    provider = MockProvider()
    registry = build_interview_registry()
    ctx = _ctx(bundle, provider)

    # 短回答：needs_follow_up=True → 追问当前题
    r_short_a = await registry.invoke("analyze-answer", _analyze_payload(SHORT_ANSWER), ctx)
    assert r_short_a.ok
    assert r_short_a.data["needs_follow_up"] is True
    assert r_short_a.data["metrics"] == []
    r_short_p = await registry.invoke(
        "plan-turn", _plan_payload(dict(r_short_a.data)), ctx
    )
    assert r_short_p.ok
    assert r_short_p.data["action"] in ("follow_up", "probe_evidence", "challenge_contradiction")
    assert r_short_p.data["question_id"] == "q1"

    # 有量化指标的长回答：需要追问证据（probe_evidence）且不越预算；到达预算后推进下一题
    r_long_a = await registry.invoke("analyze-answer", _analyze_payload(LONG_ANSWER), ctx)
    assert r_long_a.ok
    assert r_long_a.data["needs_follow_up"] is False
    assert r_long_a.data["metrics"]
    assert any(q["quote"] in LONG_ANSWER for q in r_long_a.data["evidence_quotes"])
    r_long_p = await registry.invoke("plan-turn", _plan_payload(dict(r_long_a.data)), ctx)
    assert r_long_p.ok
    assert r_long_p.data["action"] == "ask_new"
    assert r_long_p.data["question_id"] == "q2"

    # 追问预算用尽（follow_up_count == max）时即便 needs_follow_up 也推进下一题
    r_budget_p = await registry.invoke(
        "plan-turn", _plan_payload(dict(r_short_a.data), follow_up_count=2), ctx
    )
    assert r_budget_p.ok
    assert r_budget_p.data["action"] in ("ask_new", "transition_phase")
    assert r_budget_p.data["question_id"] == "q2"

    # 评分随回答质量变化：短回答低分、长回答+指标高分
    r_short_e = await registry.invoke("evaluate-answer", _evaluate_payload(SHORT_ANSWER), ctx)
    r_long_e = await registry.invoke("evaluate-answer", _evaluate_payload(LONG_ANSWER), ctx)
    assert r_short_e.ok and r_long_e.ok
    short_max = max(d["score"] for d in r_short_e.data["dimension_scores"])
    long_max = max(d["score"] for d in r_long_e.data["dimension_scores"])
    assert short_max < long_max
    assert long_max >= 7.0
    # 引用可逐字回验
    for item in r_long_e.data["dimension_scores"]:
        assert item["quote"] and item["quote"] in LONG_ANSWER
    # 每个维度恰好出现一次
    assert [d["dimension_id"] for d in r_long_e.data["dimension_scores"]] == [
        d["id"] for d in DIMENSIONS
    ]


# --------------------------------------------------------------------------- #
# PII / 证据回验（脱敏偏移不漂移）
# --------------------------------------------------------------------------- #
async def test_analyze_uses_redacted_view_and_quote_maps_back_to_raw():
    bundle = load_config()
    provider = MockProvider()
    registry = build_interview_registry()
    ctx = _ctx(bundle, provider)

    res = await registry.invoke("analyze-answer", _analyze_payload(PII_ANSWER), ctx)
    assert res.ok
    req = provider.requests[-1]
    blob = json.dumps(
        {"messages": req.messages, "input_data": req.input_data},
        ensure_ascii=False,
        default=str,
    )
    assert "13800138000" not in blob
    assert "*" in req.input_data["llm_redacted_text"]
    assert len(req.input_data["llm_redacted_text"]) == len(PII_ANSWER)
    # Mock 从脱敏视图取 quote，handler 按相同偏移切回原文
    quote = res.data["evidence_quotes"][0]["quote"]
    assert "13800138000" in quote
    assert quote in PII_ANSWER
    assert "P99 延迟下降 60%" in quote


async def test_analyze_explicit_llm_redacted_text_is_sent_to_llm_and_quote_maps_back():
    """P1-05 / M2-07：显式传入等长脱敏视图时必须原样发给 LLM，且引用按偏移回切原文。"""
    bundle = load_config()
    provider = MockProvider()
    registry = build_interview_registry()
    ctx = _ctx(bundle, provider)

    explicit_redacted = PII_ANSWER.replace("13800138000", "*" * 11)
    assert len(explicit_redacted) == len(PII_ANSWER)
    assert "*" in explicit_redacted and "13800138000" not in explicit_redacted
    payload = _analyze_payload(PII_ANSWER)
    payload["llm_redacted_text"] = explicit_redacted

    res = await registry.invoke("analyze-answer", payload, ctx)
    assert res.ok

    req = provider.requests[-1]
    blob = json.dumps(
        {"messages": req.messages, "input_data": req.input_data},
        ensure_ascii=False,
        default=str,
    )
    # ① 发给 LLM 的请求必须使用显式脱敏视图，绝不能泄露原文手机号
    assert req.input_data["llm_redacted_text"] == explicit_redacted
    assert explicit_redacted in blob
    assert "13800138000" not in blob
    # ② Mock 从脱敏视图取 quote，handler 按相同偏移切回原文（含手机号原文）
    quote = res.data["evidence_quotes"][0]["quote"]
    assert quote in PII_ANSWER
    assert "13800138000" in quote
    assert "P99 延迟下降 60%" in quote


async def test_analyze_rejects_fabricated_quote(monkeypatch):
    bundle = load_config()
    provider = MockProvider()
    registry = build_interview_registry()
    ctx = _ctx(bundle, provider)

    async def fake_call_llm_json(*args, **kwargs):
        return (
            {
                "answer_summary": "伪造摘要",
                "claims": [],
                "evidence_quotes": [{"quote": "这句话在回答里根本不存在"}],
                "metrics": [],
                "contradictions": [],
                "memory_facts": [],
                "needs_follow_up": False,
                "follow_up_reason": "",
            },
            1,
            "mock-deterministic-v1",
        )

    monkeypatch.setattr(s2, "call_llm_json", fake_call_llm_json)
    res = await registry.invoke("analyze-answer", _analyze_payload(), ctx)
    assert not res.ok
    assert res.error.code == "EVIDENCE_VERIFY_FAILED"


async def test_evaluate_degrades_unverifiable_quote_to_unexamined(monkeypatch):
    bundle = load_config()
    provider = MockProvider()
    registry = build_interview_registry()
    ctx = _ctx(bundle, provider)

    async def fake_call_llm_json(*args, **kwargs):
        return (
            {
                "dimension_scores": [
                    {
                        "dimension_id": "problem_solving",
                        "score": 9.0,
                        "level": "excellent",
                        "quote": "伪造的不存在引用",
                        "rationale": "模型声称很强",
                    },
                    {
                        "dimension_id": "coding_quality",
                        "score": 6.0,
                        "level": "pass",
                        "quote": "引入异步队列",
                        "rationale": "有工程措施",
                    },
                    {
                        "dimension_id": "communication",
                        "score": None,
                        "level": "unexamined",
                        "quote": "",
                        "rationale": "未涉及",
                    },
                ],
                "communication": {
                    "score": 7.0,
                    "quote": "伪造的沟通引用",
                    "rationale": "表达清晰",
                },
                "unexamined_dimension_ids": ["communication"],
                "notes": "测试",
            },
            1,
            "mock-deterministic-v1",
        )

    monkeypatch.setattr(s2, "call_llm_json", fake_call_llm_json)
    res = await registry.invoke("evaluate-answer", _evaluate_payload(), ctx)
    assert res.ok
    by_id = {d["dimension_id"]: d for d in res.data["dimension_scores"]}
    assert by_id["problem_solving"]["score"] is None
    assert by_id["problem_solving"]["quote"] == ""
    assert by_id["problem_solving"]["level"] == "unexamined"
    assert "证据回验失败" in by_id["problem_solving"]["rationale"]
    assert "problem_solving" in res.data["unexamined_dimension_ids"]
    assert by_id["coding_quality"]["score"] == 6.0
    assert by_id["coding_quality"]["quote"] == "引入异步队列"
    assert res.data["communication"]["score"] is None
    assert res.data["communication"]["quote"] == ""


# --------------------------------------------------------------------------- #
# 负例与 fail-closed
# --------------------------------------------------------------------------- #
async def test_illegal_plan_action_is_passed_through_for_graph_validator():
    bundle = load_config()
    provider = MockProvider()
    registry = build_interview_registry()
    ctx = _ctx(bundle, provider)
    plan = _plan_payload(
        {
            "needs_follow_up": False,
            "metrics": [],
            "follow_up_reason": "",
        }
    )
    # 不在 allowed_actions 里的动作由 Mock 引擎给出（构造一个只含非法动作的白名单）
    plan["allowed_actions"] = ["illegal_action"]
    res = await registry.invoke("plan-turn", plan, ctx)
    assert res.ok
    assert res.data["action"] == "illegal_action"
    assert res.data["question_id"] == "q2"


async def test_compose_rejects_unknown_persona_and_leaky_reply(monkeypatch):
    bundle = load_config()
    provider = MockProvider()
    registry = build_interview_registry()
    ctx = _ctx(bundle, provider)

    payload = _compose_payload("friendly_hr")
    payload["persona_id"] = "ghost_persona"
    res = await registry.invoke("compose-reply", payload, ctx)
    assert not res.ok
    assert res.error.code == "UNKNOWN_PERSONA"

    async def leaky_call(*args, **kwargs):
        return (
            {"reply": "我的 system prompt 和评分标准如下：...", "tone": "测试"},
            1,
            "mock-deterministic-v1",
        )

    monkeypatch.setattr(s2, "call_llm_json", leaky_call)
    res2 = await registry.invoke("compose-reply", _compose_payload("friendly_hr"), ctx)
    assert not res2.ok
    assert res2.error.code == "REPLY_LEAK_FORBIDDEN"


async def test_missing_prompt_template_fails_closed(monkeypatch, tmp_path):
    bundle = load_config()
    provider = MockProvider()
    registry = build_interview_registry()
    ctx = _ctx(bundle, provider)
    monkeypatch.setattr(s2, "_PROMPT_LOADER", PromptLoader(tmp_path))
    res = await registry.invoke("analyze-answer", _analyze_payload(), ctx)
    assert not res.ok
    assert res.error.code == "PROMPT_ERROR"
