"""确定性纯函数单元测试：配置校验 / 硬门槛 / 证据回验 / 聚合 / 蓝军触发 / 断崖 / RRF / 题单与轮次 validator。"""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

from app.core.config import ConfigError, load_config
from app.domain.enums import (
    DecisionSuggestion,
    DegreeLevel,
    DimensionStatus,
    HardGateStatus,
    QuestionDifficulty,
    ScoreStatus,
    TurnAction,
)
from app.domain.models import DimensionScore, EducationBonus, JobSpec, QuestionSet, TurnPlan
from app.services.matching import (
    aggregate_scores,
    build_match_report,
    decide_suggestion,
    education_bonus,
    hard_filter,
    reflection_trigger,
    verify_evidence,
)
from app.services.retrieval import cliff_cutoff, rrf_merge
from app.services.validators import (
    TurnValidationContext,
    compute_question_set_hash,
    jaccard_similarity,
    make_fallback_plan,
    validate_question_set,
    validate_turn_plan,
)
from tests.conftest import (
    make_dimensions,
    make_golden_questions,
    make_job,
    make_profile,
    make_question,
    make_question_set,
    make_span,
)

pytestmark = [pytest.mark.m0_contract, pytest.mark.unit]


# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #
def test_config_loads_and_freezes_snapshot(bundle):
    assert len(bundle.rubric["dimensions"]) == 11
    assert abs(sum(d["weight"] for d in bundle.rubric["dimensions"]) - 100) < 1e-9
    assert bundle.snapshot.bundle_hash
    assert set(bundle.snapshot.versions) == {
        "settings.yaml",
        "rubrics/match_11d.yaml",
        "questions.yaml",
        "interview.yaml",
        "rubrics/resume_taxonomy.yaml",
    }
    # 两次加载同一目录快照稳定
    again = load_config(bundle.root)
    assert again.snapshot.bundle_hash == bundle.snapshot.bundle_hash


def test_config_rejects_bad_weights(tmp_path, bundle):
    cfg_dir = tmp_path / "config"
    shutil.copytree(bundle.root, cfg_dir)
    p = cfg_dir / "rubrics" / "match_11d.yaml"
    text = p.read_text(encoding="utf-8")
    p.write_text(text.replace("weight: 18", "weight: 10", 1), encoding="utf-8")
    with pytest.raises(ConfigError, match="权重合计必须为 100"):
        load_config(cfg_dir)


# --------------------------------------------------------------------------- #
# R-01 硬门槛
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "actual,expected_status,expected_passed",
    [
        (DegreeLevel.BACHELOR, HardGateStatus.PASSED, True),
        (DegreeLevel.MASTER, HardGateStatus.PASSED, True),
        (DegreeLevel.DOCTORATE, HardGateStatus.PASSED, True),
        (DegreeLevel.ASSOCIATE, HardGateStatus.REJECTED, False),
        (DegreeLevel.HIGH_SCHOOL, HardGateStatus.REJECTED, False),
        (DegreeLevel.UNKNOWN, HardGateStatus.NEEDS_MANUAL, None),
    ],
)
def test_hard_filter_three_way(actual, expected_status, expected_passed):
    job = make_job(min_degree=DegreeLevel.BACHELOR)
    profile = make_profile(degree_level=actual, source_spans=[make_span(quote="本科")])
    res = hard_filter(profile, job)
    assert res.status == expected_status
    assert res.passed is expected_passed
    assert res.required == DegreeLevel.BACHELOR
    assert res.actual == actual


def test_hard_filter_master_job_rejects_bachelor():
    job = make_job(min_degree=DegreeLevel.MASTER)
    res = hard_filter(make_profile(degree_level=DegreeLevel.BACHELOR), job)
    assert res.status == HardGateStatus.REJECTED
    assert "bachelor" in res.reason and "master" in res.reason


def test_hard_filter_unknown_never_auto_rejects():
    res = hard_filter(make_profile(degree_level=DegreeLevel.UNKNOWN, source_spans=[]), make_job())
    assert res.status == HardGateStatus.NEEDS_MANUAL
    assert res.passed is None
    assert "不自动淘汰" in res.reason
    assert res.blocks_scoring


# --------------------------------------------------------------------------- #
# 证据回验（R-08 / D-M0-03）
# --------------------------------------------------------------------------- #
def test_verify_evidence_normalizes_whitespace_and_offsets_raw():
    raw = "教育背景\n  某大学\n计算机科学   本科\n技能：Python、FastAPI"
    quote = "某大学 计算机科学 本科"  # 与原文空白不一致，但规范化后命中
    span = verify_evidence(raw, quote, "doc-1", "education")
    assert span is not None
    assert raw[span.char_start : span.char_end] == span.quote
    assert span.sha256 == hashlib.sha256(span.quote.encode("utf-8")).hexdigest()
    assert "\n" in raw[span.char_start : span.char_end]  # 指向原文（含换行），不是规范化文本
    assert span.evidence_id == f"ev:doc-1:education:{span.char_start}:{span.char_end}"


def test_verify_evidence_negative_not_in_text():
    raw = "教育背景：某大学 计算机科学 本科。"
    # 负例：quote 不存在于当次 parsed_text（编造证据）→ 必须返回 None
    assert verify_evidence(raw, "5 年后端经验并主导亿级流量系统", "doc-1", "summary") is None
    assert verify_evidence(raw, "   ", "doc-1", "summary") is None
    assert verify_evidence(raw, "", "doc-1", "summary") is None


def test_verify_evidence_ascii_word_boundary():
    raw = "Skills: Python3 and FastAPI."
    assert verify_evidence(raw, "Python", "doc-1", "skills") is None  # 不得把 Python3 当 Python
    span = verify_evidence(raw, "FastAPI", "doc-1", "skills")
    assert span is not None and span.quote == "FastAPI"


# --------------------------------------------------------------------------- #
# 聚合与建议
# --------------------------------------------------------------------------- #
def test_aggregate_all_eight(bundle):
    rubric = bundle.rubric
    dims = make_dimensions(rubric, score=8.0)
    gate = hard_filter(make_profile(), make_job())
    bonus = education_bonus(make_profile(), rubric)
    agg = aggregate_scores(dims, rubric, bonus, gate)
    assert agg.base_100 == 80.0
    assert agg.total == 80.0
    assert agg.score_status == ScoreStatus.SCORED
    assert agg.decision_suggestion == DecisionSuggestion.STRONG_RECOMMEND


def test_aggregate_education_bonus_master_and_doctorate(bundle):
    rubric = bundle.rubric
    gate = hard_filter(make_profile(degree_level=DegreeLevel.MASTER), make_job())
    for level, points in ((DegreeLevel.MASTER, 2.0), (DegreeLevel.DOCTORATE, 5.0)):
        prof = make_profile(degree_level=level)
        bonus = education_bonus(prof, rubric)
        assert bonus.points == points
        agg = aggregate_scores(make_dimensions(rubric, 7.9), rubric, bonus, gate)
        assert agg.base_100 == 79.0
        assert agg.total == min(100.0, round(79.0 + points, 1))


def test_aggregate_caps_at_100(bundle):
    rubric = bundle.rubric
    bonus = EducationBonus(level=DegreeLevel.DOCTORATE, points=5.0)
    gate = hard_filter(make_profile(degree_level=DegreeLevel.DOCTORATE), make_job())
    agg = aggregate_scores(make_dimensions(rubric, 10.0), rubric, bonus, gate)
    assert agg.base_100 == 100.0
    assert agg.total == 100.0


def test_aggregate_core_insufficient_sets_total_null(bundle):
    rubric = bundle.rubric
    dims = make_dimensions(rubric, 8.0, d01=(None, DimensionStatus.INSUFFICIENT_EVIDENCE))
    gate = hard_filter(make_profile(), make_job())
    agg = aggregate_scores(dims, rubric, EducationBonus(points=2.0), gate)
    assert agg.base_100 is None and agg.total is None
    assert agg.score_status == ScoreStatus.INSUFFICIENT_EVIDENCE
    assert agg.decision_suggestion == DecisionSuggestion.PENDING_MANUAL
    assert any(f.startswith("insufficient_core:d01") for f in agg.flags)


def test_aggregate_optional_missing_forces_zero(bundle):
    rubric = bundle.rubric
    dims = make_dimensions(
        rubric,
        8.0,
        d08=(0.0, DimensionStatus.OPTIONAL_MISSING),
        d09=(0.0, DimensionStatus.OPTIONAL_MISSING),
    )
    gate = hard_filter(make_profile(), make_job())
    agg = aggregate_scores(dims, rubric, EducationBonus(points=0.0), gate)
    # d08 权重 5 + d09 权重 3 被强制 0 分：80 - 0.8*8 = 73.6
    assert agg.base_100 == 73.6
    assert agg.total == 73.6
    assert any(f.startswith("optional_dim_zeroed:d08") for f in agg.flags)
    assert any(f.startswith("optional_dim_zeroed:d09") for f in agg.flags)


def test_aggregate_optional_missing_nonzero_rejected(bundle):
    rubric = bundle.rubric
    dims = make_dimensions(rubric, 8.0, d08=(3.0, DimensionStatus.OPTIONAL_MISSING))
    gate = hard_filter(make_profile(), make_job())
    with pytest.raises(ValueError, match="空引用禁止给分"):
        aggregate_scores(dims, rubric, EducationBonus(), gate)


def test_aggregate_blocks_when_gate_failed(bundle):
    gate = hard_filter(make_profile(degree_level=DegreeLevel.ASSOCIATE), make_job())
    with pytest.raises(ValueError, match="hard_gate 未通过"):
        aggregate_scores(make_dimensions(bundle.rubric, 8.0), bundle.rubric, EducationBonus(), gate)


def test_aggregate_rejects_tampered_weight_or_core(bundle):
    rubric = bundle.rubric
    gate = hard_filter(make_profile(), make_job())
    dims = make_dimensions(rubric, 8.0)
    dims[0].weight = 99.0
    with pytest.raises(ValueError, match="权重"):
        aggregate_scores(dims, rubric, EducationBonus(), gate)
    dims = make_dimensions(rubric, 8.0)
    dims[7].core = True  # d08 在配置中为可选维，上游不得改写
    with pytest.raises(ValueError, match="core 标记"):
        aggregate_scores(dims, rubric, EducationBonus(), gate)


@pytest.mark.parametrize(
    "total,expected",
    [
        (75.0, DecisionSuggestion.STRONG_RECOMMEND),
        (74.9, DecisionSuggestion.RECOMMEND),
        (60.0, DecisionSuggestion.RECOMMEND),
        (59.9, DecisionSuggestion.HOLD),
        (45.0, DecisionSuggestion.HOLD),
        (44.9, DecisionSuggestion.NOT_RECOMMEND),
    ],
)
def test_decision_thresholds(bundle, total, expected):
    assert decide_suggestion(total, bundle.rubric) == expected


def test_reflection_trigger(bundle):
    rubric = bundle.rubric
    trig, mean_gap, max_gap = reflection_trigger({"d01": 8.0, "d02": 7.0}, {"d01": 8.0, "d02": 7.0}, rubric)
    assert (trig, mean_gap, max_gap) == (False, 0.0, 0.0)
    trig, _, max_gap = reflection_trigger({"d01": 8.0, "d02": 7.0}, {"d01": 6.0, "d02": 6.5}, rubric)
    assert trig is True and max_gap == 2.0
    trig, mean_gap, _ = reflection_trigger(
        {"d01": 8.0, "d02": 8.0, "d03": 8.0}, {"d01": 6.4, "d02": 6.4, "d03": 6.4}, rubric
    )
    assert mean_gap == 1.6 and trig is True


def test_build_match_report_flags_and_evidence(bundle):
    job = make_job()
    prof = make_profile(source_spans=[make_span(quote="某大学 计算机科学 本科")])
    gate = hard_filter(prof, job)
    span = make_span(quote="本科")
    dims = make_dimensions(bundle.rubric, 8.0)
    for d in dims:
        d.span = span
    report = build_match_report(
        application_id="app-1",
        job_id=job.job_id,
        resume_doc_id=prof.doc_id,
        hard_gate=gate,
        dimensions=dims,
        rubric=bundle.rubric,
        bonus=education_bonus(prof, bundle.rubric),
        config_snapshot={"bundle_hash": "x"},
        mode="mock",
    )
    assert report.total == 80.0
    assert span.evidence_id in report.evidence_refs
    assert gate.span is not None and gate.span.evidence_id in report.evidence_refs
    assert len(report.evidence_refs) == 2
    assert report.mode == "mock"
    assert report.config_snapshot == {"bundle_hash": "x"}


# --------------------------------------------------------------------------- #
# 断崖截断（D-M0-03）
# --------------------------------------------------------------------------- #
def _docs(scores: list[float]) -> list[dict]:
    return [{"id": f"d{i}", "score": s, "content": f"c{i}"} for i, s in enumerate(scores)]


def test_cliff_no_cliff_keeps_all_within_max():
    docs = _docs([0.9, 0.85, 0.8, 0.78, 0.75])
    res = cliff_cutoff(docs)
    assert [d["id"] for d in res.kept] == ["d0", "d1", "d2", "d3", "d4"]
    assert res.cutoff_at is None
    assert "无断崖" in res.reason


def test_cliff_abs_gap_triggers_after_min_topk_only():
    # 第 3→4 名 gap 0.6 ≥ 0.5 → 保留前 3
    docs = _docs([0.95, 0.9, 0.85, 0.25, 0.2])
    res = cliff_cutoff(docs)
    assert res.cutoff_at == 3
    assert [d["id"] for d in res.kept] == ["d0", "d1", "d2"]


def test_cliff_rel_gap_triggers_when_abs_below_threshold():
    # gap=0.2 < 0.5，但 rel = 0.2/0.8 = 25% ≥ 25% → 截断
    docs = _docs([0.8, 0.8, 0.8, 0.6, 0.55])
    res = cliff_cutoff(docs)
    assert res.cutoff_at == 3
    # 略低于阈值：gap=0.19, rel=23.75% → 不触发
    docs = _docs([0.8, 0.8, 0.8, 0.61, 0.6])
    res = cliff_cutoff(docs)
    assert res.cutoff_at is None


def test_cliff_gap_inside_first_min_topk_does_not_cut_below_floor():
    docs = _docs([0.95, 0.2, 0.18, 0.17, 0.16])
    res = cliff_cutoff(docs)
    # d0→d1 断崖但会截到 1 条（低于下限 3）：不从该处截；d1→d2 差 0.02 不触发 → 保留全部
    assert res.cutoff_at is None
    assert len(res.kept) == 5


def test_cliff_caps_at_max_topk_when_no_cliff():
    docs = _docs([0.9] * 15)
    res = cliff_cutoff(docs)
    assert len(res.kept) == 10
    assert res.cutoff_at == 10
    assert "上限" in res.reason


def test_cliff_less_than_floor_keeps_all():
    docs = _docs([0.9, 0.1])
    res = cliff_cutoff(docs)
    assert len(res.kept) == 2 and res.cutoff_at is None


def test_cliff_unsorted_input_is_sorted_and_original_not_mutated():
    docs = _docs([0.2, 0.95, 0.9, 0.85, 0.25])
    ids_before = [d["id"] for d in docs]
    res = cliff_cutoff(docs)
    assert [d["id"] for d in docs] == ids_before
    assert [d["id"] for d in res.kept] == ["d1", "d2", "d3"]


def test_cliff_invalid_config():
    with pytest.raises(ValueError):
        cliff_cutoff(_docs([0.9]), {"min_top_k": 5, "max_top_k": 3})


# --------------------------------------------------------------------------- #
# RRF 融合函数测试
# --------------------------------------------------------------------------- #
def test_rrf_merge_formula_and_dedupe():
    a = [{"id": "x"}, {"id": "y"}]
    b = [{"id": "y"}, {"id": "z"}]
    merged = rrf_merge([a, b], [0.5, 1.0], rrf_k=60, max_results=10)
    by_id = {d["id"]: d for d in merged}
    assert by_id["y"]["rrf_score"] == round(0.5 / 62 + 1.0 / 61, 8)
    assert by_id["x"]["rrf_score"] == round(0.5 / 61, 8)
    assert by_id["z"]["rrf_score"] == round(1.0 / 62, 8)
    assert [d["id"] for d in merged] == ["y", "z", "x"]
    assert by_id["y"]["rrf_hits"] == [2, 1]


def test_rrf_merge_truncates_and_validates():
    merged = rrf_merge([[{"id": str(i)} for i in range(5)]], [1.0], max_results=2)
    assert [d["id"] for d in merged] == ["0", "1"]
    with pytest.raises(ValueError):
        rrf_merge([[{"id": "a"}]], [1.0, 2.0])


# --------------------------------------------------------------------------- #
# 题单 validator
# --------------------------------------------------------------------------- #
def test_question_set_validator_passes_golden(bundle):
    job = make_job()
    qs = make_question_set(make_golden_questions(job), job)
    res = validate_question_set(qs, job, bundle.questions, required_gaps=[])
    assert res.passed, res.errors
    assert res.difficulty_counts == {"基础": 4, "进阶": 4, "挑战": 2}


def test_question_set_validator_catches_missing_must_have_and_count(bundle):
    job = make_job()
    qs = make_question_set(make_golden_questions(job, n=9), job)
    res = validate_question_set(qs, job, bundle.questions)
    assert not res.passed
    assert any("题量不足" in e for e in res.errors)
    # 去掉 SQL 的覆盖
    qs2 = make_question_set(
        [q.model_copy(update={"must_have_refs": ["Python"]}) for q in make_golden_questions(job)],
        job,
    )
    res2 = validate_question_set(qs2, job, bundle.questions)
    assert "FastAPI" in res2.must_have_missing and "SQL" in res2.must_have_missing


def test_question_set_validator_catches_duplicate_and_missing_gap(bundle):
    job = make_job()
    qs = make_question_set(make_golden_questions(job), job)
    dup = qs.questions[1].model_copy(update={"question": qs.questions[0].question})
    dup.id = "q-99"
    qs2 = make_question_set(qs.questions + [dup], job)
    res = validate_question_set(qs2, job, bundle.questions, required_gaps=["d03"])
    assert not res.passed
    assert res.duplicate_pairs
    assert res.gap_missing == ["d03"]
    assert jaccard_similarity(qs.questions[0].question, dup.question) == 1.0


def test_question_set_validator_catches_missing_anchor_and_follow_ups(bundle):
    job = make_job()
    qs = make_question_set(make_golden_questions(job), job)
    bad = qs.questions[0].model_copy(
        update={
            "follow_ups": ["只有一个追问？"],
            "anchors": qs.questions[0].anchors.model_copy(update={"excellent": "  "}),
            "assess_points": [],
        }
    )
    bad.id = "q-bad"
    qs2 = make_question_set([bad] + qs.questions[1:], job)
    res = validate_question_set(qs2, job, bundle.questions)
    assert not res.passed
    joined = " | ".join(res.errors)
    assert "追问数" in joined and "锚点" in joined and "assess_points" in joined


def test_question_set_validator_catches_discrimination_and_unknown_evidence(bundle):
    job = make_job()
    qs = make_question_set(make_golden_questions(job), job)
    bad = qs.questions[0].model_copy(
        update={"question": "请说明你的年龄和婚育计划，以及如何平衡工作与家庭？"}
    )
    qs2 = make_question_set([bad] + qs.questions[1:], job)
    res = validate_question_set(qs2, job, bundle.questions)
    assert any("歧视/越界" in e for e in res.errors)
    qs3 = make_question_set(make_golden_questions(job), job)
    res3 = validate_question_set(qs3, job, bundle.questions, known_evidence_ids={"ev:other"})
    assert any("引用不存在" in e for e in res3.errors)


def test_question_set_validator_gap_coverage_ok(bundle):
    job = make_job()
    qs_list = make_golden_questions(job)
    qs_list[0].target_gaps = ["d03"]
    qs = make_question_set(qs_list, job, gaps=["d03"])
    res = validate_question_set(qs, job, bundle.questions, required_gaps=["d03"])
    assert res.passed, res.errors


def test_question_set_hash_is_deterministic_and_sensitive():
    job = make_job()
    qs = make_question_set(make_golden_questions(job), job)
    h1 = compute_question_set_hash(qs)
    assert h1 == compute_question_set_hash(qs)
    changed = qs.model_copy(deep=True)
    changed.questions[0].question = changed.questions[0].question + "（改写）"
    assert compute_question_set_hash(changed) != h1


# --------------------------------------------------------------------------- #
# TurnPlan 校验器（Mod-06）
# --------------------------------------------------------------------------- #
def _ctx(**kw) -> TurnValidationContext:
    base = dict(
        current_question_id="q-01",
        follow_up_count=0,
        turn_count=1,
        asked_question_ids=("q-01",),
        answered_question_ids=(),
        uncovered_must_haves=("FastAPI", "SQL"),
    )
    base.update(kw)
    return TurnValidationContext(**base)


def test_turn_plan_accepts_valid_ask_new_and_prioritizes_uncovered_gap(bundle):
    job = make_job()
    qs = make_question_set(make_golden_questions(job), job)
    cfg = bundle.interview
    plan = TurnPlan(action=TurnAction.ASK_NEW, question_id="q-02", rationale="下一题")
    res = validate_turn_plan(plan, qs, _ctx(), cfg)
    assert res.accepted and res.fallback is None and res.validated == plan
    # fallback 优先覆盖 uncovered must_have：FastAPI 是 q-02 的 must_have_ref（golden: i%3）
    fb = make_fallback_plan(qs, _ctx(uncovered_must_haves=("SQL",)), cfg)
    assert fb.action == TurnAction.ASK_NEW and fb.question_id == "q-03" and fb.target_gap == "SQL"


def test_turn_plan_rejects_repeat_question_and_missing_id(bundle):
    qs = make_question_set(make_golden_questions(make_job()), make_job())
    cfg = bundle.interview
    res = validate_turn_plan(TurnPlan(action=TurnAction.ASK_NEW, question_id="q-01"), qs, _ctx(), cfg)
    assert not res.accepted and "重复提问" in res.reasons[0]
    assert res.fallback is not None and res.validated == res.fallback
    assert res.fallback.question_id == "q-02"
    res2 = validate_turn_plan(TurnPlan(action=TurnAction.ASK_NEW), qs, _ctx(), cfg)
    assert not res2.accepted and res2.validated.action == TurnAction.ASK_NEW


def test_turn_plan_follow_up_budget_hard_cap(bundle):
    qs = make_question_set(make_golden_questions(make_job()), make_job())
    cfg = bundle.interview
    ok = validate_turn_plan(TurnPlan(action=TurnAction.PROBE_EVIDENCE, question_id="q-01"), qs, _ctx(follow_up_count=1), cfg)
    assert ok.accepted
    over = validate_turn_plan(TurnPlan(action=TurnAction.FOLLOW_UP, question_id="q-01"), qs, _ctx(follow_up_count=2), cfg)
    assert not over.accepted and "追问超额" in over.reasons[0]
    assert over.validated.action == TurnAction.ASK_NEW and over.validated.question_id == "q-02"
    # 追问不得指向非当前题
    wrong = validate_turn_plan(TurnPlan(action=TurnAction.FOLLOW_UP, question_id="q-02"), qs, _ctx(), cfg)
    assert not wrong.accepted
    # 无当前题上下文不得追问
    no_cur = validate_turn_plan(TurnPlan(action=TurnAction.FOLLOW_UP), qs, _ctx(current_question_id=None), cfg)
    assert not no_cur.accepted


def test_turn_plan_unknown_action_in_config_rejected(bundle):
    qs = make_question_set(make_golden_questions(make_job()), make_job())
    cfg = dict(bundle.interview)
    cfg["actions"] = ["ask_new", "end_interview"]
    res = validate_turn_plan(TurnPlan(action=TurnAction.FOLLOW_UP, question_id="q-01"), qs, _ctx(), cfg)
    assert not res.accepted and "白名单" in res.reasons[0]


def test_turn_plan_end_interview_rules(bundle):
    job = make_job()
    qs = make_question_set(make_golden_questions(job), job)
    cfg = bundle.interview
    # 还有题未问、未到轮次、无请求 → 不得提前结束
    early = validate_turn_plan(TurnPlan(action=TurnAction.END_INTERVIEW), qs, _ctx(turn_count=3), cfg)
    assert not early.accepted and early.validated.action == TurnAction.ASK_NEW
    # 候选人/HR 请求 → 允许
    req = validate_turn_plan(
        TurnPlan(action=TurnAction.END_INTERVIEW), qs, _ctx(turn_count=3, end_requested=True), cfg
    )
    assert req.accepted
    # 轮次用尽 → 任何非收尾计划被拒，且 fallback=END
    maxed = validate_turn_plan(
        TurnPlan(action=TurnAction.ASK_NEW, question_id="q-02"), qs, _ctx(turn_count=12), cfg
    )
    assert not maxed.accepted and maxed.validated.action == TurnAction.END_INTERVIEW
    # 全部题目已问完 → 计划 ask_new 被拒，fallback=END
    all_asked = tuple(q.id for q in qs.questions)
    done = validate_turn_plan(
        TurnPlan(action=TurnAction.ASK_NEW, question_id="q-02"), qs, _ctx(asked_question_ids=all_asked, turn_count=11), cfg
    )
    assert not done.accepted and done.validated.action == TurnAction.END_INTERVIEW


def test_turn_plan_transition_phase(bundle):
    qs = make_question_set(make_golden_questions(make_job()), make_job())
    cfg = bundle.interview
    ok = validate_turn_plan(TurnPlan(action=TurnAction.TRANSITION_PHASE, rationale="进入技术深挖"), qs, _ctx(), cfg)
    assert ok.accepted
    bad = validate_turn_plan(
        TurnPlan(action=TurnAction.TRANSITION_PHASE, question_id="q-05"), qs, _ctx(), cfg
    )
    assert not bad.accepted
