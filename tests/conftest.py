"""pytest 公共配置：内置最小 async 测试运行器 + 单元测试构造辅助函数。"""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import os
from typing import Any

import pytest

# 测试环境显式隔离仓库 .env：默认 Mock LLM、关闭 Redis/MinIO/Milvus 真实依赖。
# load_settings 只补充未设置的键，因此用显式空值挡住 .env 注入；单项测试仍可通过 monkeypatch 覆盖。
_TEST_ENV_DEFAULTS: dict[str, str] = {
    "LLM_MODE": "",
    "LLM_API_KEY": "",
    "LLM_BASE_URL": "",
    "LLM_MODEL": "",
    "LLM_TIMEOUT_SECONDS": "",
    "LLM_MAX_RETRIES": "",
    "LLM_JSON_REPAIR_MAX": "",
    "REDIS_URL": "",
    "MINIO_ENDPOINT": "",
    "MINIO_ACCESS_KEY": "",
    "MINIO_SECRET_KEY": "",
    "MINIO_BUCKET": "",
    "MILVUS_URI": "",
    "MILVUS_COLLECTION": "",
    "MIANSHIYA_ENABLED": "",
    # 测试默认不加载真实 BGE 模型（避免 .env/外壳环境导致慢加载或外部依赖）；真实模型由 smoke 脚本覆盖
    "BGE_M3_MODEL_PATH": "",
    "BGE_RERANKER_PATH": "",
    "EMBEDDING_DEVICE": "",
    # A2：测试默认 inline 任务执行（POST 仍返回 202 + job_id，但提交请求内同步执行完成）
    "SCREENING_JOBS_MODE": "inline",
}
for _key, _value in _TEST_ENV_DEFAULTS.items():
    # D-RAG-06：显式空值覆盖外壳环境，防止已注入的 BGE_M3_MODEL_PATH/BGE_RERANKER_PATH/EMBEDDING_DEVICE
    # 泄漏进测试导致慢加载或外部依赖；单项测试仍可通过 monkeypatch 覆盖。
    os.environ[_key] = _value

from app.domain.enums import (
    DegreeLevel,
    DimensionStatus,
    QuestionCategory,
    QuestionDifficulty,
    QuestionSetStatus,
    QuestionDifficulty as _QD,
)
from app.domain.models import (
    Anchors,
    CandidateProfile,
    DimensionScore,
    EvidenceSpan,
    JobSpec,
    Question,
    QuestionSet,
    Skills,
)
from app.services.validators import compute_coverage, compute_question_set_hash


@pytest.fixture(scope="session")
def bundle():
    """加载仓库默认 config/（只读会话级 fixture）。"""
    from app.core.config import load_config

    return load_config()


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem):  # noqa: ANN001
    """协程测试函数用独立事件循环执行，避免引入额外插件依赖。"""
    func = pyfuncitem.obj
    if not inspect.iscoroutinefunction(func):
        return None
    fixture_names = pyfuncitem._fixtureinfo.argnames  # noqa: SLF001
    kwargs = {name: pyfuncitem.funcargs[name] for name in fixture_names}
    asyncio.run(func(**kwargs))
    return True


# --------------------------------------------------------------------------- #
# 构造辅助（仅供单元测试使用；不替代 fixtures/golden 金标语料）
# --------------------------------------------------------------------------- #
_GOLDEN_STEMS: tuple[str, ...] = (
    "请介绍一次你使用 Python 处理高并发请求的实战经历，说明瓶颈定位与优化效果。",
    "在 FastAPI 项目中，你如何设计依赖注入与异步中间件？请结合具体接口说明。",
    "请写出一段 SQL 解决慢查询的排查思路，并说明索引为什么生效或失效。",
    "请描述一次你在生产环境处理服务雪崩或数据库连接池耗尽的经过。",
    "你在团队协作中如何推动跨职能成员对齐技术方案？请举一个冲突案例。",
    "请解释缓存穿透、击穿与雪崩的区别，并说明你在项目中如何分别应对。",
    "设计一个支持幂等重试的订单创建接口，需要考虑哪些关键点与失败场景？",
    "请谈谈你对可观测性建设的理解，日志、指标与链路追踪分别解决什么问题？",
    "如果系统需要在流量洪峰下保持稳定，你会从哪些层面做容量规划与压测？",
    "请复盘一次你主导的技术重构，目标、风险、回滚方案和最终收益分别是什么？",
)

_GOLDEN_CATEGORIES: tuple[QuestionCategory, ...] = (
    QuestionCategory.TECH_DEEP_DIVE,
    QuestionCategory.PROJECT,
    QuestionCategory.SCENARIO,
    QuestionCategory.BEHAVIORAL,
    QuestionCategory.MOTIVATION,
)


def make_job(**overrides: Any) -> JobSpec:
    data: dict[str, Any] = dict(
        job_id="job-1",
        title="后端开发工程师",
        seniority="mid",
        domain="互联网",
        job_family="技术",
        must_have=["Python", "FastAPI", "SQL"],
        nice_to_have=["Docker", "Kafka"],
        responsibilities=["负责核心服务的设计与开发"],
        soft_skills=["沟通协作"],
        years_required=3.0,
        min_degree=DegreeLevel.BACHELOR,
    )
    data.update(overrides)
    return JobSpec(**data)


def make_span(quote: str = "某大学 计算机科学 本科", **overrides: Any) -> EvidenceSpan:
    field = str(overrides.pop("field", "education"))
    doc_id = str(overrides.pop("doc_id", "doc-1"))
    digest = hashlib.sha256(quote.encode("utf-8")).hexdigest()[:10]
    data: dict[str, Any] = dict(
        evidence_id=f"ev:{doc_id}:{field}:{digest}",
        doc_id=doc_id,
        field=field,
        quote=quote,
        char_start=0,
        char_end=len(quote),
        sha256=hashlib.sha256(quote.encode("utf-8")).hexdigest(),
    )
    data.update(overrides)
    return EvidenceSpan(**data)


def make_profile(**overrides: Any) -> CandidateProfile:
    data: dict[str, Any] = dict(
        doc_id="doc-1",
        name="测试候选人",
        degree_level=DegreeLevel.BACHELOR,
        years_of_experience=5.0,
        major="计算机科学与技术",
        skills=Skills(hard=["Python", "FastAPI", "SQL"]),
        source_spans=[],
    )
    data.update(overrides)
    return CandidateProfile(**data)


def make_dimensions(
    rubric: dict[str, Any],
    score: float = 8.0,
    **overrides: tuple[float | None, DimensionStatus],
) -> list[DimensionScore]:
    """按 rubric 构造 11 维分数；overrides: d01=(score, status)。"""
    dims: list[DimensionScore] = []
    for spec in rubric["dimensions"]:
        did = str(spec["id"])
        value: float | None = score
        status = DimensionStatus.SCORED
        if did in overrides:
            value, status = overrides[did]
        dims.append(
            DimensionScore(
                id=did,
                name=str(spec["name"]),
                weight=float(spec["weight"]),
                score=value,
                status=status,
                core=bool(spec.get("core", True)),
            )
        )
    return dims


def make_question(job: JobSpec | None = None, index: int = 0, **overrides: Any) -> Question:
    job = job or make_job()
    questions = make_golden_questions(job, n=max(index + 1, 10))
    q = questions[index]
    if overrides:
        q = q.model_copy(update=overrides)
    return q


def make_golden_questions(job: JobSpec | None = None, n: int = 10) -> list[Question]:
    """构造 n 道可通过 validator 的题（前 10 题 4 基础 / 4 进阶 / 2 挑战）。"""
    job = job or make_job()
    out: list[Question] = []
    for i in range(n):
        qid = f"q-{i + 1:02d}"
        stem = _GOLDEN_STEMS[i] if i < len(_GOLDEN_STEMS) else f"{_GOLDEN_STEMS[i % len(_GOLDEN_STEMS)]}（第 {i + 1} 题）"
        pos = i % 10
        if pos < 4:
            difficulty = QuestionDifficulty.BASIC
        elif pos < 8:
            difficulty = QuestionDifficulty.INTERMEDIATE
        else:
            difficulty = QuestionDifficulty.CHALLENGING
        ref = job.must_have[i % len(job.must_have)] if job.must_have else ""
        out.append(
            Question(
                id=qid,
                question=stem,
                category=_GOLDEN_CATEGORIES[i % len(_GOLDEN_CATEGORIES)],
                why_this_candidate=f"考察候选人对 {ref or '岗位要求'} 的实战掌握程度（第 {i + 1} 题）",
                assess_points=["能说清场景与取舍", "有可验证的结果或量化指标"],
                difficulty=difficulty,
                anchors=Anchors(
                    excellent=f"5 档：完整说明 {ref} 的场景、取舍与量化结果",
                    qualified=f"3 档：能说明 {ref} 的基本用法与项目角色",
                    unqualified=f"1 档：仅停留在名词层面，无实际证据",
                ),
                follow_ups=[f"追问一：具体你负责哪一部分（{i + 1}）？", f"追问二：当时还有什么备选方案？"],
                reference_answer_outline="结合 STAR 结构作答，给出取舍与结果。",
                must_have_refs=[ref] if ref else [],
                target_gaps=[],
                resume_refs=[f"resume:{i + 1}"],
                evidence_refs=[f"ev:golden:{i + 1}"],
            )
        )
    return out


def make_question_set(
    questions: list[Question],
    job: JobSpec | None = None,
    *,
    gaps: list[str] | None = None,
    id: str = "qs-1",
    version: int = 1,
    status: QuestionSetStatus = QuestionSetStatus.DRAFT,
    **overrides: Any,
) -> QuestionSet:
    job = job or make_job()
    coverage = compute_coverage(questions, job, required_gaps=gaps or [])
    qs = QuestionSet(
        id=id,
        job_id=job.job_id,
        version=version,
        status=status,
        questions=list(questions),
        coverage_json=coverage,
        config_snapshot={},
        hash="",
        **overrides,
    )
    qs.hash = compute_question_set_hash(qs)
    return qs
