"""A3a：题单三批并行、单批重试、无半成品、配额/覆盖/校验与补题契约测试。"""
from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from app.core.config import load_config
from app.domain.models import JobSpec, QuestionSet
from app.providers.llm import LLMResponse, MockProvider
from app.services.validators import compute_question_set_hash, validate_question_set
from app.skills import SkillContext, build_registry
from tests.test_skills import JOB, RESUME_A

pytestmark = [pytest.mark.integration]

REQUIRED_GAPS = ["d06", "d05"]
EV_IDS = ["ev:resume_a:degree_level:0:1"]


def _payload(round_no: int = 0, previous_questions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "job": JOB,
        "parsed_text": RESUME_A,
        "required_gaps": REQUIRED_GAPS,
        "gap_texts": {g: f"需要核实的缺口 {g}" for g in REQUIRED_GAPS},
        "evidence_ids": EV_IDS,
        "question_round": round_no,
        "set_id": "qs:a3a:v1",
        "set_version": 1,
        "config_snapshot": {"versions": {}, "bundle_hash": "h-a3a"},
        "previous_errors": [],
    }
    if round_no > 0:
        data["previous_questions"] = previous_questions or []
    return data


class TrackingProvider(MockProvider):
    """记录 draft_questions 调用并发度；可按批次注入一次 schema 失败/始终失败。"""

    def __init__(self, *, invalid_once_batch: int | None = None, invalid_always_batch: int | None = None) -> None:
        super().__init__()
        self.invalid_once_batch = invalid_once_batch
        self.invalid_always_batch = invalid_always_batch
        self.invalid_done: set[int] = set()
        self.active = 0
        self.max_active = 0
        self.draft_batches: list[int] = []

    async def complete(self, request):
        if request.purpose == "draft_questions" and request.input_data.get("batch_total"):
            idx = int(request.input_data.get("batch_index") or 0)
            self.draft_batches.append(idx)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            try:
                await asyncio.sleep(0.05)
                if idx == self.invalid_always_batch:
                    return LLMResponse(
                        content='{"questions": []}', model=self.model, tokens=3, mode=self.mode
                    )
                if idx == self.invalid_once_batch and idx not in self.invalid_done:
                    self.invalid_done.add(idx)
                    return LLMResponse(
                        content='{"questions": []}', model=self.model, tokens=3, mode=self.mode
                    )
                inp = request.input_data or {}
                quota = dict(inp.get("difficulty_quota") or {})
                job = dict(inp.get("job") or {})
                gaps = list(inp.get("required_gaps") or [])
                ev_ids = list(inp.get("evidence_ids") or [])
                mh = list(job.get("must_have") or [])
                diffs: list[str] = []
                for lv in ("基础", "进阶", "挑战"):
                    diffs.extend([lv] * int(quota.get(lv, 0) or 0))
                qs: list[dict[str, Any]] = []
                templates = [
                    "请描述你在【{topic}】项目中如何定位性能瓶颈，并给出优化前后的量化数据。",
                    "围绕【{topic}】，讲一次你做出的技术选型取舍，以及为什么放弃另一个方案。",
                    "如果线上【{topic}】出现故障，你会按什么顺序排查、止损和复盘？请结合真实经历。",
                    "请复盘一次你在【{topic}】上踩过的坑：根因是什么、你如何验证修复有效？",
                    "在【{topic}】相关工作中，你如何划分个人职责与团队协作边界？举具体例子。",
                    "请用一次实际交付说明你如何为【{topic}】设计监控指标与验收标准。",
                    "当业务需求与【{topic}】的技术约束冲突时，你如何沟通并推动落地？",
                    "请说明你在【{topic}】上的一个长期改进：从发现问题到形成机制的过程。",
                    "请用实际项目数字说明【{topic}】方案的扩展性与成本评估方法。",
                    "未来180天内你准备学习哪些新技能来支撑【{topic}】工作？列出两项具体学习计划。",
                    "如果让你从零搭建【{topic}】相关系统，你会先做哪三件事并如何验证？",
                    "请举例说明你如何向非技术同事解释【{topic}】方案的价值与风险。",
                ]
                for n, lv in enumerate(diffs):
                    topic = (mh[n % len(mh)] if mh else "岗位核心能力") + (
                        f"+{gaps[n % len(gaps)]}" if gaps else ""
                    )
                    tpl = templates[min(len(templates) - 1, (idx - 1) * 4 + n)]
                    qs.append(
                        {
                            "id": f"q{n + 1}",
                            "question": f"{tpl.format(topic=topic)}（第{idx}批第{n + 1}题）",
                            "category": "技术深挖",
                            "why_this_candidate": f"围绕本批次主题 {topic} 核验真实经历。",
                            "assess_points": ["背景与目标", "个人贡献与取舍", "量化结果"],
                            "difficulty": lv,
                            "anchors": {"5": "完整且有量化结果", "3": "说明主要过程", "1": "泛泛而谈"},
                            "follow_ups": ["最大的失败是什么？", "重做会改什么？"],
                            "reference_answer_outline": "背景→方案→职责→结果→复盘",
                            "must_have_refs": [mh[n % len(mh)]] if mh else [],
                            "target_gaps": [gaps[n % len(gaps)]] if gaps else [],
                            "evidence_refs": [ev_ids[n % len(ev_ids)]] if ev_ids else [],
                        }
                    )
                return LLMResponse(
                    content=json.dumps({"questions": qs}, ensure_ascii=False),
                    model=self.model,
                    tokens=11,
                    mode=self.mode,
                )
            finally:
                self.active -= 1
        return await super().complete(request)


def _ctx(provider: MockProvider):
    from app.core.config import load_config as _load

    return SkillContext(provider=provider, bundle=_load(), trace_id="t-a3a")


def test_three_batches_parallel_merge_validate_and_tokens(monkeypatch):
    monkeypatch.setenv("QUESTION_GEN_BATCHES", "3")

    async def run() -> None:
        bundle = load_config()
        registry = build_registry()
        provider = TrackingProvider()
        res = await registry.invoke("question-gen", _payload(0), _ctx(provider))
        assert res.ok, res.error
        # 3 批都执行且真正并发
        assert sorted(provider.draft_batches) == [1, 2, 3]
        assert provider.max_active == 3
        assert res.meta.tokens == 33  # 3 次成功调用，每次 11 tokens 求和
        qs_dict = res.data["question_set"]
        qs = QuestionSet.model_validate(qs_dict)
        assert res.meta.prompt_version == "question-gen@v0.2"
        assert len(qs.questions) == 10
        assert [q.id for q in qs.questions] == [f"q{i}" for i in range(1, 11)]
        counts = {
            lv: sum(
                1
                for q in qs.questions
                if str(getattr(q.difficulty, "value", q.difficulty)) == lv
            )
            for lv in ("基础", "进阶", "挑战")
        }
        assert counts == dict(bundle.questions["difficulty_quota"])
        validation = validate_question_set(
            qs,
            JobSpec.model_validate(JOB),
            dict(bundle.questions),
            required_gaps=REQUIRED_GAPS,
            known_evidence_ids=set(EV_IDS),
        )
        assert validation.passed, validation.errors
        # 合并后覆盖完整 must-have / gaps，hash 与统一重算一致
        for mh in JOB["must_have"]:
            assert any(mh in q.must_have_refs for q in qs.questions)
        for gap in REQUIRED_GAPS:
            assert any(gap in (q.target_gaps or []) for q in qs.questions)
        assert qs.hash == compute_question_set_hash(qs)

    asyncio.run(run())


def test_single_batch_schema_failure_retries_only_that_batch(monkeypatch):
    monkeypatch.setenv("QUESTION_GEN_BATCHES", "3")
    monkeypatch.setenv("QUESTION_GEN_BATCH_MAX_ATTEMPTS", "2")

    async def run() -> None:
        registry = build_registry()
        provider = TrackingProvider(invalid_once_batch=2)
        res = await registry.invoke("question-gen", _payload(0), _ctx(provider))
        assert res.ok, res.error
        # 初始 3 次 + 第 2 批重试 1 次 = 4 次；其余批次不重试
        assert sorted(provider.draft_batches) == [1, 2, 2, 3]
        # tokens：成功批 11+11+11，第 2 批失败尝试 3、重试 11 → 36
        assert res.meta.tokens == 36
        qs = QuestionSet.model_validate(res.data["question_set"])
        assert len(qs.questions) == 10

    asyncio.run(run())


def test_batch_final_failure_returns_error_without_partial_question_set(monkeypatch):
    monkeypatch.setenv("QUESTION_GEN_BATCHES", "3")
    monkeypatch.setenv("QUESTION_GEN_BATCH_MAX_ATTEMPTS", "2")

    async def run() -> None:
        registry = build_registry()
        provider = TrackingProvider(invalid_always_batch=3)
        res = await registry.invoke("question-gen", _payload(0), _ctx(provider))
        assert res.ok is False
        assert res.error.code == "LLM_BAD_SCHEMA"
        assert res.data in (None, {})
        assert sorted(provider.draft_batches) == [1, 2, 3, 3]

    asyncio.run(run())


def test_supplement_round_keeps_single_whole_regeneration_contract(monkeypatch):
    monkeypatch.setenv("QUESTION_GEN_BATCHES", "3")  # 即便环境要求 3 批，补题轮仍整卷单次重出

    async def run() -> None:
        registry = build_registry()
        provider = MockProvider()
        prev = [
            {
                "id": "q1",
                "question": "请说明你在 Python 项目中的具体贡献。",
                "category": "项目经历",
                "difficulty": "基础",
                "target_gaps": [],
            }
        ]
        res = await registry.invoke(
            "supplement-questions",
            _payload(1, previous_questions=prev),
            SkillContext(provider=provider, bundle=load_config(), trace_id="t-sup"),
        )
        assert res.ok, res.error
        assert res.meta.prompt_version == "question-supplement@v0.2"
        sup_reqs = [r for r in provider.requests if r.purpose == "supplement_questions"]
        assert len(sup_reqs) == 1
        assert sup_reqs[0].input_data.get("previous_questions") == prev
        draft_reqs = [r for r in provider.requests if r.purpose == "draft_questions"]
        assert draft_reqs == []