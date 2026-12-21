"""领域契约（Pydantic v2）。

字段对齐 MODULE_DESIGN §5 跨模块数据契约与 Mod-04 / Mod-05 / Mod-06 产物定义。
约束：LLM 只做判断与生成；分数、门槛、预算、校验、总分由代码计算。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.enums import (
    DecisionSuggestion,
    DegreeLevel,
    DimensionStatus,
    DocumentKind,
    HardGateStatus,
    HRDecision,
    InterviewPhase,
    ParseStatus,
    QuestionCategory,
    QuestionDifficulty,
    QuestionSetStatus,
    Recommendation,
    RerunFrom,
    RunStatus,
    ScoreStatus,
    TurnAction,
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# 证据与解析产物
# --------------------------------------------------------------------------- #
class EvidenceSpan(BaseModel):
    """不可变证据跨度：quote 必须是 parsed_text 原文（回验基准是原文而非脱敏视图）。"""

    model_config = ConfigDict(frozen=True)

    evidence_id: str
    doc_id: str
    field: str
    quote: str
    char_start: int
    char_end: int
    sha256: str

    @field_validator("evidence_id", "doc_id")
    @classmethod
    def _non_empty_ids(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("evidence_id/doc_id 不能为空")
        return value

    @field_validator("quote")
    @classmethod
    def _quote_non_empty(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("quote 不能为空（证据必须引用原文片段）")
        return value

    @model_validator(mode="after")
    def _half_open_range(self) -> "EvidenceSpan":
        # 区间口径冻结为半开 [char_start, char_end)：0 <= start < end，长度等于 quote 的码点数
        if self.char_start < 0:
            raise ValueError("char_start 不能为负（半开区间 [start, end)）")
        if self.char_end <= self.char_start:
            raise ValueError("char_end 必须大于 char_start（半开区间 [start, end)，禁止空/反向区间）")
        if self.char_end - self.char_start != len(self.quote):
            raise ValueError("char_end - char_start 必须等于 len(quote)（半开区间 [start, end)）")
        return self


class ParsedPage(BaseModel):
    page_no: int = Field(ge=1)
    text: str = ""


class PiiSpan(BaseModel):
    """PII 掩码区间：offset 基于原文 parsed_text，脱敏视图等长映射不漂移。"""

    kind: str
    start: int = Field(ge=0)
    end: int = Field(ge=0)


class ParsedDocument(BaseModel):
    doc_id: str
    kind: DocumentKind
    markdown: str
    pages: list[ParsedPage] = Field(default_factory=list)
    sha256: str
    parser: str
    status: ParseStatus = ParseStatus.PARSED
    injection_hits: list[str] = Field(default_factory=list)
    # LLM 评分/抽取视图：与 markdown 等长，PII 区域替换为 '*'（偏移一一对应，回验仍用 markdown）
    llm_redacted_text: str = ""
    pii_spans: list[PiiSpan] = Field(default_factory=list)
    error: str = ""


# --------------------------------------------------------------------------- #
# 简历画像（ResumeProfile）
# --------------------------------------------------------------------------- #
class EducationItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    school: str = ""
    degree: DegreeLevel = DegreeLevel.UNKNOWN
    major: str = ""
    start: str = ""
    end: str = ""
    raw: str = ""


class ExperienceItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    company: str = ""
    title: str = ""
    start: str = ""
    end: str = ""
    highlights: list[str] = Field(default_factory=list)


class ProjectItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = ""
    role: str = ""
    description: str = ""
    highlights: list[str] = Field(default_factory=list)
    technologies: list[str] = Field(default_factory=list)


class Skills(BaseModel):
    model_config = ConfigDict(extra="ignore")

    hard: list[str] = Field(default_factory=list)
    soft: list[str] = Field(default_factory=list)


class CandidateProfile(BaseModel):
    """ResumeProfile：简历结构化画像（doc_id 标识来源文档）。"""

    model_config = ConfigDict(extra="ignore")

    doc_id: str = ""
    name: str = ""
    contact: str = ""
    summary: str = ""
    education: list[EducationItem] = Field(default_factory=list)
    experience: list[ExperienceItem] = Field(default_factory=list)
    projects: list[ProjectItem] = Field(default_factory=list)
    skills: Skills = Field(default_factory=Skills)
    certificates: list[str] = Field(default_factory=list)
    publications: list[str] = Field(default_factory=list)
    patents: list[str] = Field(default_factory=list)
    open_source: list[str] = Field(default_factory=list)
    years_of_experience: float | None = None
    degree_level: DegreeLevel = DegreeLevel.UNKNOWN
    major: str = ""
    source_spans: list[EvidenceSpan] = Field(default_factory=list)
    injection_hits: list[str] = Field(default_factory=list)
    mode: str = "mock"


# --------------------------------------------------------------------------- #
# 岗位（JobSpec，单一事实源）
# --------------------------------------------------------------------------- #
class JobSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    job_id: str = ""
    title: str
    seniority: str = ""
    domain: str = ""
    job_family: str = ""
    must_have: list[str] = Field(default_factory=list)
    nice_to_have: list[str] = Field(default_factory=list)
    responsibilities: list[str] = Field(default_factory=list)
    soft_skills: list[str] = Field(default_factory=list)
    disqualifiers: list[str] = Field(default_factory=list)
    years_required: float | None = None
    min_degree: DegreeLevel = DegreeLevel.BACHELOR  # R-01：硬门槛由 JD.min_degree 驱动


# --------------------------------------------------------------------------- #
# 匹配评分（MatchReport）
# --------------------------------------------------------------------------- #
class HardGateResult(BaseModel):
    status: HardGateStatus
    passed: bool | None
    required: DegreeLevel
    actual: DegreeLevel
    reason: str = ""
    span: EvidenceSpan | None = None

    @property
    def blocks_scoring(self) -> bool:
        return self.status in (HardGateStatus.REJECTED, HardGateStatus.NEEDS_MANUAL)


class EducationBonus(BaseModel):
    level: DegreeLevel = DegreeLevel.UNKNOWN
    points: float = 0.0
    evidence: str = ""


class DimensionScore(BaseModel):
    id: str
    name: str
    weight: float
    score: float | None = Field(default=None, ge=0, le=10)
    quote: str = ""
    span: EvidenceSpan | None = None
    status: DimensionStatus = DimensionStatus.SCORED
    gap: str = ""
    confidence: float | None = Field(default=None, ge=0, le=1)
    core: bool = True
    # 证据 v2（S3）加法元数据：该维全部有效 catalog evidence_id（主引用的 section/slot/field 见报告映射）
    evidence_ids: list[str] = Field(default_factory=list)


class ReflectionResult(BaseModel):
    initial: dict[str, float | None] = Field(default_factory=dict)
    review: dict[str, float | None] = Field(default_factory=dict)
    triggered: bool = False
    resolved: bool = True
    note: str = ""
    mean_gap: float | None = None
    max_dim_gap: float | None = None
    re_evaluated: bool = False


class MatchReport(BaseModel):
    application_id: str
    job_id: str
    resume_doc_id: str
    hard_gate: HardGateResult
    dimensions: list[DimensionScore] = Field(default_factory=list)
    base_100: float | None = None
    education_bonus: EducationBonus = Field(default_factory=EducationBonus)
    total: float | None = None
    score_status: ScoreStatus = ScoreStatus.SCORED
    decision_suggestion: DecisionSuggestion = DecisionSuggestion.PENDING_MANUAL
    reflection: ReflectionResult = Field(default_factory=ReflectionResult)
    flags: list[str] = Field(default_factory=list)
    injection_hits: list[str] = Field(default_factory=list)
    prompt_version: str = ""
    prompt_hash: str = ""
    model: str = ""
    mode: str = "mock"
    config_snapshot: dict[str, Any] = Field(default_factory=dict)
    evidence_refs: list[str] = Field(default_factory=list)
    # 证据 v2（S2）加法元数据：均有默认值，旧报告/旧断言保持兼容
    resume_schema_version: str = ""
    resume_template_version: str = ""
    resume_extractor_version: str = ""
    resume_taxonomy_version: str = ""
    resume_taxonomy_hash: str = ""
    resume_template_hash: str = ""
    section_coverage: dict[str, Any] = Field(default_factory=dict)
    evidence_verified_count: int = 0
    evidence_unverified_count: int = 0
    dimension_evidence_ids: dict[str, list[str]] = Field(default_factory=dict)
    dimension_catalog_evidence_ids: dict[str, list[str]] = Field(default_factory=dict)
    evidence_map: dict[str, dict[str, Any]] = Field(default_factory=dict)
    catalog_dimension_map: list[dict[str, Any]] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now_iso)

    @field_validator("total")
    @classmethod
    def _total_bounds(cls, v: float | None) -> float | None:
        if v is not None and not (0 <= v <= 100):
            raise ValueError("total 必须在 0–100 之间")
        return v


# --------------------------------------------------------------------------- #
# 试题与题单（QuestionSet）
# --------------------------------------------------------------------------- #
class Anchors(BaseModel):
    """三档锚点 5 / 3 / 1（JSON 键为 "5" / "3" / "1"）。"""

    model_config = ConfigDict(populate_by_name=True)

    excellent: str = Field(alias="5")
    qualified: str = Field(alias="3")
    unqualified: str = Field(alias="1")


class Question(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    id: str
    question: str
    category: QuestionCategory | str
    why_this_candidate: str = ""
    assess_points: list[str] = Field(default_factory=list)
    difficulty: QuestionDifficulty | str
    anchors: Anchors
    follow_ups: list[str] = Field(default_factory=list)
    reference_answer_outline: str = ""
    must_have_refs: list[str] = Field(default_factory=list)
    target_gaps: list[str] = Field(default_factory=list)  # 对应 MatchReport 维度 gap（用于 coverage_json.gaps 覆盖）
    resume_refs: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    source_question_id: str | None = None
    source_question_url: str | None = None


class QuestionSet(BaseModel):
    id: str
    job_id: str
    version: int = 1
    status: QuestionSetStatus = QuestionSetStatus.DRAFT
    questions: list[Question] = Field(default_factory=list)
    coverage_json: dict[str, Any] = Field(default_factory=dict)
    config_snapshot: dict[str, Any] = Field(default_factory=dict)
    hash: str = ""
    prompt_version: str = ""
    prompt_hash: str = ""
    model: str = ""
    mode: str = "mock"
    # D-RAG-03：出题参考检索的 RAG 后端/降级状态事实（随题集落盘，不参与内容 hash 计算）
    rag_status: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# 场景二：TurnPlan / 会话 / 终评
# --------------------------------------------------------------------------- #
class TurnPlan(BaseModel):
    action: TurnAction
    question_id: str | None = None
    rationale: str = ""
    target_gap: str | None = None


class TurnPlanValidation(BaseModel):
    accepted: bool
    reasons: list[str] = Field(default_factory=list)
    fallback: TurnPlan | None = None
    validated: TurnPlan


class PersonaSnapshot(BaseModel):
    persona_id: str
    persona_version: str = ""
    prompt_hash: str = ""


class InterviewSession(BaseModel):
    interview_id: str
    application_id: str
    persona_id: str
    persona_version: str = ""
    prompt_hash: str = ""
    persona_locked: bool = True
    status: str = "created"
    phase: InterviewPhase = InterviewPhase.OPENING
    state_json: dict[str, Any] = Field(default_factory=dict)
    turn_count: int = 0
    started_at: str = ""
    ended_at: str = ""


class InterviewMessage(BaseModel):
    id: str = ""
    interview_id: str
    turn_no: int = Field(ge=0)
    role: Literal["interviewer", "candidate", "system"]
    content: str = ""
    analysis_json: dict[str, Any] = Field(default_factory=dict)
    plan_json: dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""


class QuestionScore(BaseModel):
    question_id: str
    score: float | None = Field(default=None, ge=0, le=10)
    quote: str = ""
    anchor: str = ""
    note: str = ""


class FinalReport(BaseModel):
    interview_id: str
    persona_snapshot: PersonaSnapshot
    question_scores: list[QuestionScore] = Field(default_factory=list)
    dimension_scores: dict[str, float | None] = Field(default_factory=dict)
    communication: str = ""
    strengths: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    next_round_suggestions: list[str] = Field(default_factory=list)
    recommendation: Recommendation | str = Recommendation.HOLD
    evidence_refs: list[str] = Field(default_factory=list)
    unexamined_items: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# HR 决策与运行
# --------------------------------------------------------------------------- #
class HRDecisionRecord(BaseModel):
    decision_id: str
    application_id: str
    run_version: int = 1
    rerun_count: int = 0
    parent_run_id: str = ""
    decision: HRDecision
    reason: str = Field(min_length=1)
    rerun_from: RerunFrom | None = None
    operator: str = "hr"
    created_at: str = Field(default_factory=utc_now_iso)

    @field_validator("reason")
    @classmethod
    def _reason_non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("reason 必填非空")
        return v.strip()


# --------------------------------------------------------------------------- #
# Skill 统一返回协议
# --------------------------------------------------------------------------- #
class SkillError(BaseModel):
    code: str
    message: str
    retryable: bool = False
    # 服务端审计附加数据（如失败路径重试计数/脱敏摘要）；只允许安全计数、错误码与脱敏 loc+reason，
    # 禁止写入原文/quote/PII；默认空字典保持既有错误信封兼容。
    audit: dict[str, Any] = Field(default_factory=dict)


class SkillMeta(BaseModel):
    skill: str = ""
    skill_version: str = ""
    prompt_version: str = ""
    prompt_hash: str = ""
    model: str = "mock"
    mode: str = "mock"
    latency_ms: float = 0.0
    tokens: int = 0
    # 证据 v2：代码资产（如简历模板 JSON）的 sha256，空表示该 skill 不使用代码资产
    asset_sha256: str = ""
    # A1：LLM 预算与 usage 明细（无 usage 时写 null，不伪造 0）
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    max_tokens: int | None = None
    finish_reason: str = ""
    truncated: bool = False


class SkillResult(BaseModel):
    ok: bool
    data: Any = None
    error: SkillError | None = None
    evidence_refs: list[str] = Field(default_factory=list)
    meta: SkillMeta = Field(default_factory=SkillMeta)
    trace_id: str = ""


# --------------------------------------------------------------------------- #
# 配置快照
# --------------------------------------------------------------------------- #
class ConfigSnapshot(BaseModel):
    """运行开始冻结的配置快照（versions + bundle_hash），只读。

    versions / items_hash 递归冻结为 FrozenDict：赋值抛 TypeError，模型字段赋值抛
    ValidationError；保持 dict 形态以便 JSON 序列化回放（P0-G2-2 / CFG-15）。
    """

    model_config = ConfigDict(frozen=True)

    versions: dict[str, str] = Field(default_factory=dict)
    bundle_hash: str = ""
    items_hash: dict[str, str] = Field(default_factory=dict)

    @field_validator("versions", "items_hash", mode="after")
    @classmethod
    def _freeze_mappings(cls, value: dict[str, str]) -> dict[str, str]:
        from app.core.immutable import deep_freeze

        return deep_freeze(dict(value))


# --------------------------------------------------------------------------- #
# 运行状态枚举再导出（供 engine 使用）
# --------------------------------------------------------------------------- #
__all__ = [
    "Anchors",
    "CandidateProfile",
    "ConfigSnapshot",
    "DimensionScore",
    "EducationBonus",
    "EducationItem",
    "EvidenceSpan",
    "ExperienceItem",
    "FinalReport",
    "HRDecisionRecord",
    "HardGateResult",
    "InterviewMessage",
    "InterviewSession",
    "JobSpec",
    "MatchReport",
    "ParsedDocument",
    "ParsedPage",
    "PersonaSnapshot",
    "ProjectItem",
    "Question",
    "QuestionScore",
    "QuestionSet",
    "ReflectionResult",
    "SkillError",
    "SkillMeta",
    "SkillResult",
    "Skills",
    "TurnPlan",
    "TurnPlanValidation",
    "RunStatus",
    "RerunFrom",
    "utc_now_iso",
]
