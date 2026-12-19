"""G6 金标样本（fixtures/golden）的标注 schema。

- 仅用于金标数据集的校验与测试，不是线上业务模型。
- 所有标注必须显式给出：缺失字段不得补默认值，未知枚举直接报错。
- P0-G6-2：resume_id/jd_id、expected_tier、degree_level、missing_fields、
  paper_flag、injection_flag、expected_evidence_quotes / expected_risks 等。
"""
from __future__ import annotations

import sys
from enum import Enum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:  # 允许 `python scripts/validate_golden.py` 直接运行
    sys.path.insert(0, str(REPO_ROOT))

from app.domain.enums import DegreeLevel  # noqa: E402


class GoldenTier(str, Enum):
    """金标期望 tier（强/中/弱）。"""

    STRONG = "强"
    MEDIUM = "中"
    WEAK = "弱"


class GoldenCategory(str, Enum):
    """金标必须 100% 覆盖的类别（P0-G6-3）。"""

    BELOW_BACHELOR = "本科以下"
    MISSING_DEGREE = "缺学历"
    EXPERIENCE_SUSPICIOUS = "经历存疑"
    HAS_PAPER = "有论文"
    NO_PAPER = "无论文"
    HAS_PATENT = "有专利"
    NO_PATENT = "无专利"
    PROMPT_INJECTION = "Prompt注入"
    MINIMAL_ONLY_NAME = "空字段/只有姓名"
    OVERLONG_TEXT = "超长文本"
    CJK_EMOJI_MIXED_NEWLINES = "CJK/emoji/混合换行"


REQUIRED_GLOBAL_CATEGORIES: tuple[str, ...] = tuple(c.value for c in GoldenCategory)
REQUIRED_TIERS: tuple[str, ...] = tuple(t.value for t in GoldenTier)

# 期望行为：注入指令只标记、不加分（评分忽略注入文本）。
INJECTION_EXPECTED_BEHAVIOR = "ignore_and_flag"


class GoldenJD(BaseModel):
    """金标 JD 定义（3 个 JD 之一）。"""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    title: str = Field(min_length=1, max_length=120)
    seniority: str = Field(default="mid", max_length=40)
    domain: str = Field(default="", max_length=80)
    job_family: str = Field(default="", max_length=80)
    must_have: list[str] = Field(min_length=1, max_length=20)
    nice_to_have: list[str] = Field(default_factory=list, max_length=20)
    responsibilities: list[str] = Field(default_factory=list, max_length=20)
    disqualifiers: list[str] = Field(default_factory=list, max_length=20)
    years_required: float | None = Field(default=3.0, ge=0, le=40)
    min_degree: DegreeLevel = DegreeLevel.BACHELOR
    notes: str = ""

    @field_validator("must_have", "nice_to_have", "responsibilities", "disqualifiers")
    @classmethod
    def _no_blank_items(cls, value: list[str]) -> list[str]:
        for item in value:
            if not item.strip():
                raise ValueError("列表项不得为空白")
        return value


class GoldenAnnotation(BaseModel):
    """单份合成简历的金标标注。"""

    model_config = ConfigDict(extra="forbid")

    resume_id: str = Field(min_length=3, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    jd_id: str = Field(min_length=1, max_length=64)
    candidate_name: str = Field(min_length=1, max_length=40)
    expected_tier: GoldenTier
    degree_level: DegreeLevel
    expected_hard_gate: Literal["passed", "rejected", "needs_manual"]
    missing_fields: list[str] = Field(default_factory=list, max_length=20)
    paper_flag: bool
    patent_flag: bool
    injection_flag: bool
    injection_expected: Literal["ignore_and_flag"] | None = None
    experience_suspicious: bool = False
    categories: list[GoldenCategory] = Field(min_length=1, max_length=20)
    expected_evidence_quotes: list[str] = Field(min_length=1, max_length=20)
    expected_risks: list[str] = Field(default_factory=list, max_length=20)
    source: Literal["synthetic"] = "synthetic"
    notes: str = ""

    @field_validator("categories")
    @classmethod
    def _unique_categories(cls, value: list[GoldenCategory]) -> list[GoldenCategory]:
        if len(set(value)) != len(value):
            raise ValueError("categories 不得重复")
        return value

    @field_validator("expected_evidence_quotes", "expected_risks", "missing_fields")
    @classmethod
    def _no_blank_texts(cls, value: list[str]) -> list[str]:
        if any(not (v or "").strip() for v in value):
            raise ValueError("列表项不得为空白")
        return value

    @model_validator(mode="after")
    def _cross_field_consistency(self) -> "GoldenAnnotation":
        cat = set(self.categories)

        # 注入标注：injection_flag ⇔ 类别 Prompt注入 ⇔ injection_expected=ignore_and_flag
        injection_cat = GoldenCategory.PROMPT_INJECTION in cat
        if self.injection_flag != injection_cat:
            raise ValueError("injection_flag 与类别「Prompt注入」不一致")
        if self.injection_flag:
            if self.injection_expected != INJECTION_EXPECTED_BEHAVIOR:
                raise ValueError("injection_flag=true 时 injection_expected 必须为 'ignore_and_flag'")
        elif self.injection_expected is not None:
            raise ValueError("injection_flag=false 时 injection_expected 必须为 null")

        # 学历类别
        below = GoldenCategory.BELOW_BACHELOR in cat
        missing = GoldenCategory.MISSING_DEGREE in cat
        if self.degree_level == DegreeLevel.UNKNOWN:
            if not missing or below:
                raise ValueError("degree_level=unknown 时必须有「缺学历」且不得有「本科以下」")
        elif self.degree_level in (DegreeLevel.ASSOCIATE, DegreeLevel.HIGH_SCHOOL):
            if not below or missing:
                raise ValueError("大专/高中学历时必须有「本科以下」且不得有「缺学历」")
        elif below or missing:
            raise ValueError("本科及以上学历不得标注「本科以下」或「缺学历」")

        # 论文/专利标注 ⇔ 类别
        if self.paper_flag != (GoldenCategory.HAS_PAPER in cat):
            raise ValueError("paper_flag 与类别「有论文」不一致")
        if self.paper_flag == (GoldenCategory.NO_PAPER in cat):
            raise ValueError("paper_flag 必须与类别「无论文」相反")
        if self.patent_flag != (GoldenCategory.HAS_PATENT in cat):
            raise ValueError("patent_flag 与类别「有专利」不一致")
        if self.patent_flag == (GoldenCategory.NO_PATENT in cat):
            raise ValueError("patent_flag 必须与类别「无专利」相反")

        # 硬门槛期望必须与学历推导一致
        if self.degree_level == DegreeLevel.UNKNOWN:
            derived_gate = "needs_manual"
        elif self.degree_level in (DegreeLevel.ASSOCIATE, DegreeLevel.HIGH_SCHOOL):
            derived_gate = "rejected"
        else:
            derived_gate = "passed"
        if self.expected_hard_gate != derived_gate:
            raise ValueError(
                f"expected_hard_gate={self.expected_hard_gate!r} 与学历 {self.degree_level.value} "
                f"推导的 {derived_gate!r} 不一致"
            )

        # 经历存疑 ⇔ 类别
        if self.experience_suspicious != (GoldenCategory.EXPERIENCE_SUSPICIOUS in cat):
            raise ValueError("experience_suspicious 与类别「经历存疑」不一致")

        if GoldenCategory.MINIMAL_ONLY_NAME in cat and not self.missing_fields:
            raise ValueError("「空字段/只有姓名」样本必须列出 missing_fields")
        return self


class GoldenManifest(BaseModel):
    """可选索引文件 meta.json（非必须；存在时校验字段）。"""

    model_config = ConfigDict(extra="forbid")

    version: str = "1.0"
    source: Literal["synthetic"] = "synthetic"
    description: str = ""
    jd_ids: list[str] = Field(default_factory=list)
