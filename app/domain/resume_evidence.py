"""证据 v2 · 简历证据抽取领域模型（冻结模板 resume-template-v1）。

设计约束（plan-002 §4）：
- 严格校验：``extra="forbid"`` + ``strict=True``，未知键、非法类型、越界一律显式失败；
- 槽位统一 ``present: true|false``；``present:false`` 时内容与证据必须为空，
  ``present:true`` 时至少有一条内容；空简历/缺章节合法（present:false），不伪造内容；
- ``extraction_meta`` 仅审计，不能作为评分证据；
- ``extra_sections`` 只由后端补齐（LLM 输出非空在服务层拒绝）；
- 证据字段枚举与模板资产 ``resume-template-v1.json`` 保持一致。
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

SCHEMA_VERSION = "resume-evidence-v1"
TEMPLATE_VERSION = "resume-template-v1"

# 模板各槽位允许的证据 field 枚举（与 resume-template-v1.json 对齐）
SLOT_EVIDENCE_FIELDS: dict[str, tuple[str, ...]] = {
    "basic_info": (),
    "education": ("school", "major", "degree", "start", "end", "highlights"),
    "work_experience": ("company", "role", "start", "end", "responsibilities", "achievements", "tech_stack"),
    "project_experience": (
        "name",
        "role",
        "start",
        "end",
        "background",
        "responsibilities",
        "achievements",
        "tech_stack",
        "links",
    ),
    "skills": ("category", "items"),
    "open_source": ("name", "url", "description"),
    "publications": ("title", "venue", "authors", "year"),
    "patents": ("title", "venue", "authors", "year"),
    "awards": ("name", "issuer", "year"),
    "certifications": ("name", "issuer", "year"),
    "self_evaluation": ("text",),
}

SLOT_NAMES: tuple[str, ...] = (
    "basic_info",
    "education",
    "work_experience",
    "project_experience",
    "skills",
    "open_source",
    "publications",
    "patents",
    "awards",
    "certifications",
    "self_evaluation",
)

# 各槽位条目/分组中类型为 list[str] 的字段（字段类型声明由 resume-extract Prompt 与代码侧
# SLOT_LIST_FIELDS/NON_EMPTY_LIST_FIELDS 承载，冻结模板资产不写入类型规则；代码侧清单与 Prompt 声明保持一致）。
# 服务端仅对这些字段做确定性无损归一：单字符串→单元素数组、可选字段 null→[]；
# 对象/数字/混合数组原样交给 Pydantic strict 校验显式失败，绝不静默丢弃。
SLOT_LIST_FIELDS: dict[str, tuple[str, ...]] = {
    "education": ("highlights",),
    "work_experience": ("responsibilities", "achievements", "tech_stack"),
    "project_experience": ("responsibilities", "achievements", "tech_stack", "links"),
    "skills": ("items",),
    "publications": ("authors",),
    "patents": ("authors",),
}

# 审计元数据中允许为空的 list[str] 字段（null 归一为 []）。
EXTRACTION_META_LIST_FIELDS: tuple[str, ...] = ("missing_sections", "warnings")

# list[str] 字段中明确要求非空（不允许 null→[] 降级）的字段：skills.groups[].items。
NON_EMPTY_LIST_FIELDS: frozenset[tuple[str, str]] = frozenset({("skills", "items")})

class ResumeEvidenceValidationError(Exception):
    """简历证据领域模型/校验失败（结构化错误码，供 Skill 映射）。

    ``issues`` 仅保存脱敏后的字段定位与安全原因（loc/reason），不得包含模型输出原文或 PII，
    供重试反馈与审计摘要复用。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        issues: list[dict[str, str]] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.issues = list(issues or [])

    def loc_reason_summary(self, max_len: int = 600) -> str:
        """返回仅含 loc+reason 的脱敏错误摘要；无具体 issue 时用固定兜底。"""
        parts = [
            f"{str(item.get('loc') or '<root>')}: {str(item.get('reason') or 'invalid')}".strip()
            for item in self.issues[:8]
        ]
        if not parts:
            parts = ["<root>: schema 校验未通过"]
        return "; ".join(parts)[:max_len]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class EvidenceQuote(_StrictModel):
    """基本信息证据：只记录引文与章节 ID（不绑定字段枚举）。"""

    quote: str = Field(min_length=1)
    section_id: str = Field(min_length=1)


class FieldEvidence(EvidenceQuote):
    """带字段绑定证据：field 必须在槽位允许枚举内（模型后校验）。"""

    field: str = Field(min_length=1)


def _validate_evidence_fields(evidence: list[FieldEvidence], allowed: tuple[str, ...], owner: str) -> None:
    for idx, ev in enumerate(evidence):
        if ev.field not in allowed:
            # 安全原因：只报定位与原因，不回显模型输出值（避免 PII/原文进入错误摘要与重试提示）
            raise ValueError(f"{owner}.evidence[{idx}].field 不在允许枚举内")


def _validate_present_items(present: bool, items: list[Any], owner: str) -> None:
    if not present and items:
        raise ValueError(f"{owner}: present=false 时内容必须为空")
    if present and not items:
        raise ValueError(f"{owner}: present=true 时至少需要一条内容")


# --------------------------------------------------------------------------- #
# 各槽位条目
# --------------------------------------------------------------------------- #
class BasicInfoItem(_StrictModel):
    # basic_info.{field} 作为 catalog evidence_id 的字段段，禁止 '.'、':' 与换行，避免
    # 分隔歧义（P2-3）；枚举不限制，与模板 field_constraints 保持一致。
    field: str = Field(min_length=1, max_length=64, pattern=r"^[^.:\r\n]+$")
    value: str = Field(min_length=1)
    evidence: list[EvidenceQuote] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "BasicInfoItem":
        # 基本信息证据不带 field；条目值不能为空
        return self


class EducationItem(_StrictModel):
    school: str = ""
    major: str = ""
    degree: str = ""
    start: str = ""
    end: str = ""
    highlights: list[str] = Field(default_factory=list)
    evidence: list[FieldEvidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "EducationItem":
        _validate_evidence_fields(self.evidence, SLOT_EVIDENCE_FIELDS["education"], "education")
        if not (self.school or self.major or self.degree or self.start or self.end or self.highlights):
            raise ValueError("education item 至少一个字段非空")
        return self


class WorkExperienceItem(_StrictModel):
    company: str = ""
    role: str = ""
    start: str = ""
    end: str = ""
    responsibilities: list[str] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)
    tech_stack: list[str] = Field(default_factory=list)
    evidence: list[FieldEvidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "WorkExperienceItem":
        _validate_evidence_fields(self.evidence, SLOT_EVIDENCE_FIELDS["work_experience"], "work_experience")
        if not (
            self.company
            or self.role
            or self.start
            or self.end
            or self.responsibilities
            or self.achievements
            or self.tech_stack
        ):
            raise ValueError("work_experience item 至少一个字段非空")
        return self


class ProjectExperienceItem(_StrictModel):
    name: str = ""
    role: str = ""
    start: str = ""
    end: str = ""
    background: str = ""
    responsibilities: list[str] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)
    tech_stack: list[str] = Field(default_factory=list)
    links: list[str] = Field(default_factory=list)
    evidence: list[FieldEvidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "ProjectExperienceItem":
        _validate_evidence_fields(
            self.evidence, SLOT_EVIDENCE_FIELDS["project_experience"], "project_experience"
        )
        if not (
            self.name
            or self.role
            or self.start
            or self.end
            or self.background
            or self.responsibilities
            or self.achievements
            or self.tech_stack
            or self.links
        ):
            raise ValueError("project_experience item 至少一个字段非空")
        return self


class SkillGroup(_StrictModel):
    category: str = Field(min_length=1)
    items: list[str] = Field(min_length=1)
    evidence: list[FieldEvidence] = Field(default_factory=list)

    @field_validator("items")
    @classmethod
    def _check_items(cls, v: list[str]) -> list[str]:
        if any(not isinstance(item, str) or not item.strip() for item in v):
            raise ValueError("skills.items 必须是非空字符串数组")
        return v

    @model_validator(mode="after")
    def _check(self) -> "SkillGroup":
        _validate_evidence_fields(self.evidence, SLOT_EVIDENCE_FIELDS["skills"], "skills")
        return self


class OpenSourceItem(_StrictModel):
    name: str = ""
    url: str = ""
    description: str = ""
    evidence: list[FieldEvidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "OpenSourceItem":
        _validate_evidence_fields(self.evidence, SLOT_EVIDENCE_FIELDS["open_source"], "open_source")
        if not (self.name or self.url or self.description):
            raise ValueError("open_source item 至少一个字段非空")
        return self


class PublicationItem(_StrictModel):
    title: str = ""
    venue: str = ""
    authors: list[str] = Field(default_factory=list)
    year: str = ""
    evidence: list[FieldEvidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "PublicationItem":
        _validate_evidence_fields(self.evidence, SLOT_EVIDENCE_FIELDS["publications"], "publications")
        if not (self.title or self.venue or self.authors or self.year):
            raise ValueError("publications item 至少一个字段非空")
        return self


class PatentItem(_StrictModel):
    title: str = ""
    venue: str = ""
    authors: list[str] = Field(default_factory=list)
    year: str = ""
    evidence: list[FieldEvidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "PatentItem":
        _validate_evidence_fields(self.evidence, SLOT_EVIDENCE_FIELDS["patents"], "patents")
        if not (self.title or self.venue or self.authors or self.year):
            raise ValueError("patents item 至少一个字段非空")
        return self


class AwardItem(_StrictModel):
    name: str = ""
    issuer: str = ""
    year: str = ""
    evidence: list[FieldEvidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "AwardItem":
        _validate_evidence_fields(self.evidence, SLOT_EVIDENCE_FIELDS["awards"], "awards")
        if not (self.name or self.issuer or self.year):
            raise ValueError("awards item 至少一个字段非空")
        return self


class CertificationItem(_StrictModel):
    name: str = ""
    issuer: str = ""
    year: str = ""
    evidence: list[FieldEvidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "CertificationItem":
        _validate_evidence_fields(self.evidence, SLOT_EVIDENCE_FIELDS["certifications"], "certifications")
        if not (self.name or self.issuer or self.year):
            raise ValueError("certifications item 至少一个字段非空")
        return self


# --------------------------------------------------------------------------- #
# 各槽位（present + items/groups/text）
# --------------------------------------------------------------------------- #
class BasicInfoSlot(_StrictModel):
    present: bool = False
    items: list[BasicInfoItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "BasicInfoSlot":
        _validate_present_items(self.present, self.items, "basic_info")
        return self


class EducationSlot(_StrictModel):
    present: bool = False
    items: list[EducationItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "EducationSlot":
        _validate_present_items(self.present, self.items, "education")
        return self


class WorkExperienceSlot(_StrictModel):
    present: bool = False
    items: list[WorkExperienceItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "WorkExperienceSlot":
        _validate_present_items(self.present, self.items, "work_experience")
        return self


class ProjectExperienceSlot(_StrictModel):
    present: bool = False
    items: list[ProjectExperienceItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "ProjectExperienceSlot":
        _validate_present_items(self.present, self.items, "project_experience")
        return self


class SkillsSlot(_StrictModel):
    present: bool = False
    groups: list[SkillGroup] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "SkillsSlot":
        _validate_present_items(self.present, self.groups, "skills")
        return self


class OpenSourceSlot(_StrictModel):
    present: bool = False
    items: list[OpenSourceItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "OpenSourceSlot":
        _validate_present_items(self.present, self.items, "open_source")
        return self


class PublicationsSlot(_StrictModel):
    present: bool = False
    items: list[PublicationItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "PublicationsSlot":
        _validate_present_items(self.present, self.items, "publications")
        return self


class PatentsSlot(_StrictModel):
    present: bool = False
    items: list[PatentItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "PatentsSlot":
        _validate_present_items(self.present, self.items, "patents")
        return self


class AwardsSlot(_StrictModel):
    present: bool = False
    items: list[AwardItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "AwardsSlot":
        _validate_present_items(self.present, self.items, "awards")
        return self


class CertificationsSlot(_StrictModel):
    present: bool = False
    items: list[CertificationItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "CertificationsSlot":
        _validate_present_items(self.present, self.items, "certifications")
        return self


class SelfEvaluationSlot(_StrictModel):
    present: bool = False
    text: str = ""
    evidence: list[FieldEvidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "SelfEvaluationSlot":
        _validate_evidence_fields(self.evidence, SLOT_EVIDENCE_FIELDS["self_evaluation"], "self_evaluation")
        if not self.present and (self.text or self.evidence):
            raise ValueError("self_evaluation: present=false 时 text/evidence 必须为空")
        if self.present and not self.text.strip():
            raise ValueError("self_evaluation: present=true 时 text 必须非空")
        return self


# --------------------------------------------------------------------------- #
# 审计/兜底结构
# --------------------------------------------------------------------------- #
class ExtractionMeta(_StrictModel):
    """仅审计与排错，不能作为评分证据。"""

    language: str = ""
    missing_sections: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)

    @field_validator("confidence", mode="before")
    @classmethod
    def _check_confidence_type(cls, v: Any) -> Any:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("extraction_meta.confidence 必须是 0..1 数值")
        return float(v)


class ExtraSection(_StrictModel):
    """未归类章节的原文兜底（只由后端补齐，LLM 自造文本会被拒绝）。"""

    label: str
    text: str
    section_id: str


# --------------------------------------------------------------------------- #
# 顶层 Bundle（冻结模板 resume-template-v1）
# --------------------------------------------------------------------------- #
class ResumeEvidenceBundle(_StrictModel):
    schema_version: str = ""
    template_version: str = ""
    basic_info: BasicInfoSlot
    education: EducationSlot
    work_experience: WorkExperienceSlot
    project_experience: ProjectExperienceSlot
    skills: SkillsSlot
    open_source: OpenSourceSlot
    publications: PublicationsSlot
    patents: PatentsSlot
    awards: AwardsSlot
    certifications: CertificationsSlot
    self_evaluation: SelfEvaluationSlot
    extra_sections: list[ExtraSection] = Field(default_factory=list)
    extraction_meta: ExtractionMeta = Field(default_factory=ExtractionMeta)
    # 由后端/服务覆盖写入，不信任 LLM 值
    extractor_version: str = ""

    @model_validator(mode="after")
    def _check_versions(self) -> "ResumeEvidenceBundle":
        if self.schema_version and self.schema_version != SCHEMA_VERSION:
            raise ValueError("schema_version 回显不一致")
        if self.template_version and self.template_version != TEMPLATE_VERSION:
            raise ValueError("template_version 回显不一致")
        return self


def validate_resume_bundle(raw: Any) -> ResumeEvidenceBundle:
    """将 LLM 原始 JSON 严格校验为 ResumeEvidenceBundle（失败抛结构化错误）。"""
    if not isinstance(raw, dict):
        raise ResumeEvidenceValidationError(
            "RESUME_EVIDENCE_SCHEMA_INVALID",
            "简历证据输出顶层必须是对象",
            issues=[{"loc": "<root>", "reason": "顶层必须是对象"}],
        )
    try:
        return ResumeEvidenceBundle.model_validate(raw)
    except ValidationError as exc:
        issues: list[dict[str, str]] = []
        for err in exc.errors()[:8]:
            loc = ".".join(str(x) for x in err.get("loc", ())) or "<root>"
            issues.append({"loc": loc, "reason": str(err.get("msg", "invalid"))})
        details = [f"{item['loc']}: {item['reason']}" for item in issues]
        raise ResumeEvidenceValidationError(
            "RESUME_EVIDENCE_SCHEMA_INVALID",
            "简历证据输出不符合 resume-template-v1: " + "; ".join(details)[:600],
            issues=issues,
        ) from exc
