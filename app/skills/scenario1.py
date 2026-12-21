"""场景一（智能筛选）Skill 实现：只经 SkillRegistry 调用，LLM 仅输出判断/生成物。

确定性边界（R-01 / R-08）：
- extract-profile：LLM 出画像字段 + quote；代码逐条 verify_evidence 回验，未回验字段 fail-closed 丢弃；
- match-score：LLM 出 11 维判断 + quote + status；权重/core 由 rubric 配置权威覆盖；quote 此处不回验，
  由 engine 的 evidence-verify 节点统一回验、走 repair / 降级；
- repair-evidence：定向补证据，只接受 misses 中的维度；
- blue-team-review：LLM 只出分数（用于 reflection_trigger），不参与聚合；
- question-gen：LLM 出题；coverage 与 validator 由代码完成。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
from typing import Any

from app.core.error_summary import sanitize_schema_feedback
from app.core.prompts import PromptLoader, RenderedPrompt
from app.core.prompting import PromptRenderer
from app.domain.enums import (
    DegreeLevel,
    DimensionStatus,
    DocumentKind,
    ParseStatus,
    QuestionDifficulty,
    QuestionSetStatus,
)
from app.domain.models import (
    CandidateProfile,
    EducationItem,
    EvidenceSpan,
    JobSpec,
    Question,
    QuestionSet,
    Skills,
)
from app.domain.resume_evidence import ResumeEvidenceValidationError
from app.services.ingest import parse_file, parse_text_document
from app.services.evidence_validation import (
    AUDIT_THRESHOLD_NOTE,
    DIMENSION_RULE_VERSION,
    EVIDENCE_AUDIT_DEFAULT_BAND,
    audit_thresholds,
    audit_verdict,
    catalog_view_for_llm,
    load_dimension_rules,
    normalize_quote_key,
    public_dimension_rules,
)
from app.services.matching import verify_evidence
from app.services.pii import build_llm_redacted_text
from app.services.resume_evidence import (
    build_resume_extraction_input,
    extract_and_validate,
    load_resume_template,
    split_resume_for_extraction,
)
from app.services.validators import compute_coverage, compute_question_set_hash
from app.skills.base import (
    SkillContext,
    SkillExecutionError,
    SkillOutcome,
    SkillHandler,
    SkillRegistry,
    SkillSpec,
    call_llm_json,
)
from app.skills.manifest import (
    ManifestError,
    SkillManifest,
    default_manifest_dir,
    load_manifests_dir,
)

# --------------------------------------------------------------------------- #
# 公共工具
# --------------------------------------------------------------------------- #
_PROMPT_LOADER = PromptLoader()
logger = logging.getLogger(__name__)
# 证据 v2 抽取器版本（写入 bundle.extractor_version 与审计元数据；模板版本单独记录）
RESUME_EXTRACTOR_VERSION = "resume-extract@1.0.1"


# B1：共享 Prompt 渲染器（保留本模块 loader 缓存与测试 monkeypatch 能力）
_render_prompt = PromptRenderer(lambda: _PROMPT_LOADER)


def _llm_redacted_view(payload: dict[str, Any], parsed_text: str) -> str:
    """取 LLM 脱敏视图：显式传入时必须与原文等长（偏移不漂移），缺省时由原文现场生成。"""
    raw = payload.get("llm_redacted_text")
    if raw is None or raw == "":
        return build_llm_redacted_text(parsed_text)[0]
    if not isinstance(raw, str) or len(raw) != len(parsed_text):
        raise SkillExecutionError(
            "INVALID_INPUT", "llm_redacted_text 必须是与 parsed_text 等长的字符串（脱敏不得改变字符偏移）"
        )
    return raw


def _job_view(job: dict[str, Any]) -> dict[str, Any]:
    """给 LLM 的岗位视图：只含岗位要求字段，不含任何候选人 PII 或内部标识。"""
    return {
        "job_id": job.get("job_id", ""),
        "title": job.get("title", ""),
        "seniority": job.get("seniority", ""),
        "domain": job.get("domain", ""),
        "job_family": job.get("job_family", ""),
        "must_have": job.get("must_have", []),
        "nice_to_have": job.get("nice_to_have", []),
        "years_required": job.get("years_required"),
        "min_degree": job.get("min_degree"),
    }


_DEGREE_ALIASES: dict[str, DegreeLevel] = {
    "unknown": DegreeLevel.UNKNOWN,
    "高中": DegreeLevel.HIGH_SCHOOL,
    "high_school": DegreeLevel.HIGH_SCHOOL,
    "大专": DegreeLevel.ASSOCIATE,
    "专科": DegreeLevel.ASSOCIATE,
    "associate": DegreeLevel.ASSOCIATE,
    "本科": DegreeLevel.BACHELOR,
    "学士": DegreeLevel.BACHELOR,
    "bachelor": DegreeLevel.BACHELOR,
    "硕士": DegreeLevel.MASTER,
    "研究生": DegreeLevel.MASTER,
    "master": DegreeLevel.MASTER,
    "博士": DegreeLevel.DOCTORATE,
    "doctorate": DegreeLevel.DOCTORATE,
}


def rubric_public_dims(bundle: Any) -> list[dict[str, Any]]:
    """给 LLM 的 rubric 公开视图（不含阈值/加分；权重/core 以配置为准，不采信 LLM）。"""
    dims: list[dict[str, Any]] = []
    for d in bundle.rubric["dimensions"]:
        dims.append(
            {
                "id": str(d["id"]),
                "name": str(d["name"]),
                "weight": float(d["weight"]),
                "core": bool(d["core"]),
                "evidence_requirement": str(d.get("evidence_requirement", "")),
                "anchors": {k: str(v) for k, v in (d.get("anchors") or {}).items()},
            }
        )
    return dims


def profile_summary(profile: dict[str, Any]) -> dict[str, Any]:
    """传给评分类 skill 的画像摘要（不含 source_spans 的原文片段，原文以 llm_redacted_text 脱敏视图提供）。"""
    skills = profile.get("skills") or {}
    return {
        "name": profile.get("name", ""),
        "summary": profile.get("summary", ""),
        "degree_level": profile.get("degree_level", "unknown"),
        "major": profile.get("major", ""),
        "years_of_experience": profile.get("years_of_experience"),
        "skills": {
            "hard": list(skills.get("hard") or []),
            "soft": list(skills.get("soft") or []),
        },
        "certificates": list(profile.get("certificates") or []),
        "publications": list(profile.get("publications") or []),
        "patents": list(profile.get("patents") or []),
        "open_source": list(profile.get("open_source") or []),
    }


def _clean_str_list(value: Any, *, limit: int = 20, item_limit: int = 200) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        if item is None:
            continue
        s = str(item).strip()
        if s and s[:item_limit] not in out:
            out.append(s[:item_limit])
        if len(out) >= limit:
            break
    return out


def _clean_str(value: Any, limit: int = 500) -> str:
    if value is None:
        return ""
    return str(value).strip()[:limit]


def _num_score(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if f != f or f < 0.0 or f > 10.0:  # NaN / 越界
        return None
    return round(f, 2)


def _confidence(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if f != f or f < 0.0 or f > 1.0:
        return None
    return round(f, 3)


# --------------------------------------------------------------------------- #
# 1) ingest-parse（确定性）
# --------------------------------------------------------------------------- #
async def _ingest_parse(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
    kind_raw = str(payload.get("kind") or DocumentKind.RESUME.value)
    try:
        kind = DocumentKind(kind_raw)
    except ValueError as exc:
        raise SkillExecutionError("INVALID_INPUT", f"非法文档类型 kind={kind_raw!r}") from exc
    doc_id = _clean_str(payload.get("doc_id"), 80)
    if "path" in payload and payload.get("path"):
        from app.services.ingest import IngestError

        try:
            doc = parse_file(str(payload["path"]), doc_id or "doc", kind)
        except IngestError as exc:
            raise SkillExecutionError(exc.code, exc.message, retryable=False) from exc
    else:
        text = payload.get("text")
        if not isinstance(text, str):
            raise SkillExecutionError("INVALID_INPUT", "ingest-parse 需要 text(str) 或 path")
        doc = parse_text_document(text, doc_id or "doc", kind)
    return SkillOutcome(
        data={
            "parsed_document": doc.model_dump(mode="json"),
            "doc_id": doc.doc_id,
            "parsed_text": doc.markdown,
            "sha256": doc.sha256,
            "status": doc.status.value,
            "injection_hits": list(doc.injection_hits),
            "page_count": len(doc.pages),
            "llm_redacted_text": doc.llm_redacted_text,
            "pii_spans": [s.model_dump() for s in doc.pii_spans],
            "error": doc.error,
        },
        evidence_refs=[],
        prompt_version="deterministic",
    )


# --------------------------------------------------------------------------- #
# 2) extract-profile 档案抽取技能
# --------------------------------------------------------------------------- #
def _normalize_degree(value: Any) -> DegreeLevel:
    key = str(value or "").strip().lower()
    if key in _DEGREE_ALIASES:
        return _DEGREE_ALIASES[key]
    return _DEGREE_ALIASES.get(str(value or "").strip(), DegreeLevel.UNKNOWN)


_DEGREE_KW_RANKS: tuple[tuple[str, int], ...] = (
    ("博士", 5),
    ("硕士", 4),
    ("研究生", 4),
    ("本科", 3),
    ("学士", 3),
    ("大专", 2),
    ("专科", 2),
    ("高中", 1),
)

# 英文/缩写学历关键词：使用 ASCII 字母边界 + 语境约束，避免 "master data"、"associate professor"、
# "database" 等非学历场景误命中；统一大小写不敏感匹配（英文引文不区分大小写）。
_DEGREE_EN_PATTERNS: tuple[tuple[re.Pattern[str], int], ...] = (
    # 博士：doctor/doctorate/doctoral、PhD/Ph.D.、DPhil/D.Phil.、EdD/Ed.D.
    (re.compile(r"(?<![A-Za-z])doctor(?:ate|al)?(?![A-Za-z])", re.IGNORECASE), 5),
    (re.compile(r"(?<![A-Za-z])p\.?\s?h\.?\s?d\.?(?![A-Za-z])", re.IGNORECASE), 5),
    (re.compile(r"(?<![A-Za-z])d\.?\s?phil\.?(?![A-Za-z])", re.IGNORECASE), 5),
    (re.compile(r"(?<![A-Za-z])e\.?\s?d\.?\s?d\.?(?![A-Za-z])", re.IGNORECASE), 5),
    # 硕士：Master 仅在学历语境命中（Master's / Master of/in / Master(s) degree），
    # 排除 "Master data"、"master branch" 等非学历用法；MSc/MSc./MA/MBA/MPhil/MEng 等缩写
    (
        re.compile(
            r"(?<![A-Za-z])master(?:['’]s)?(?:\s+(?:degree|in)\b|\s+of\s+(?:science|arts|engineering|business\s+administration|laws|education|public\s+health|public\s+policy|public\s+administration|finance|accounting|computer\s+science|data\s+science|information\s+systems|information\s+technology|fine\s+arts|music|architecture|nursing|social\s+work|research|philosophy|mathematics|economics|statistics|management|marketing|teaching|computing|cybersecurity|artificial\s+intelligence|data\s+analytics|business\s+analytics)\b|\s*(?:,|，|$))",
            re.IGNORECASE,
        ),
        4,
    ),
    (re.compile(r"(?<![A-Za-z])m\.?\s?sc\.?(?![A-Za-z])", re.IGNORECASE), 4),
    (re.compile(r"(?<![A-Za-z])mba(?![A-Za-z])", re.IGNORECASE), 4),
    (re.compile(r"(?<![A-Za-z])m\.?\s?phil\.?(?![A-Za-z])", re.IGNORECASE), 4),
    (re.compile(r"(?<![A-Za-z])m\.?\s?eng\.?(?![A-Za-z])", re.IGNORECASE), 4),
    (re.compile(r"(?<![A-Za-z])m\.\s?a\.?(?![A-Za-z])", re.IGNORECASE), 4),
    # 裸 "MA" 排除 "Ms." 人名敬称（后面紧跟句点时不命中）；美式州名缩写（如 "Boston, MA"、裸 ", MA"）
    # 在 _degree_quote_matches 中先由 _strip_us_state_ma 剔除，避免把州名误算成硕士、或把本科引文抬成硕士。
    (re.compile(r"(?<![A-Za-z])ma(?![A-Za-z])(?!\.)", re.IGNORECASE), 4),
    # 美式硕士缩写：M.S./M.S/M. S. 必须带 "M" 后的句点（排除无句点的 "MS Office"）；
    # 无句点的 "MS" 仅在学历语境（MS in / MS degree）命中，避免误伤 "MS Office" 等
    (re.compile(r"(?<![A-Za-z])m\.\s?s\.?(?![A-Za-z])", re.IGNORECASE), 4),
    (re.compile(r"(?<![A-Za-z])ms\s+(?:in|degree)\b", re.IGNORECASE), 4),
    # 带句点缩写 "MS."（如 "MS. Computer Science"）：仅当后接学科词时命中，
    # 避免把英文敬称 "Ms. Zhang" / "Ms. Smith" 误判为硕士
    (
        re.compile(
            r"(?<![A-Za-z])ms\.\s+(?:in\s+)?(?:computer|science|engineering|mathematics|statistics|data|information|business|economics|finance|accounting|education|biomedical|electrical|mechanical|civil|chemical|physics|chemistry|biology|psychology|nursing|public|health|law|arts|music|architecture|management|marketing|cybersecurity|artificial|analytics|technology|teaching|computing)\b",
            re.IGNORECASE,
        ),
        4,
    ),
    # 本科：Bachelor/Bachelor's/Bachelors、Baccalaureate、BSc/B.Sc.、BS/B.S.、BA/B.A.、BEng/B.Eng.、BBA
    (re.compile(r"(?<![A-Za-z])bachelor(?:['’]?s)?(?![A-Za-z])", re.IGNORECASE), 3),
    (re.compile(r"(?<![A-Za-z])baccalaureate(?![A-Za-z])", re.IGNORECASE), 3),
    (re.compile(r"(?<![A-Za-z])b\.?\s?sc\.?(?![A-Za-z])", re.IGNORECASE), 3),
    (re.compile(r"(?<![A-Za-z])b\.?\s?eng\.?(?![A-Za-z])", re.IGNORECASE), 3),
    (re.compile(r"(?<![A-Za-z])bba(?![A-Za-z])", re.IGNORECASE), 3),
    (re.compile(r"(?<![A-Za-z])b\.\s?a\.?(?![A-Za-z])", re.IGNORECASE), 3),
    (re.compile(r"(?<![A-Za-z])b\.\s?s\.?(?![A-Za-z])", re.IGNORECASE), 3),
    # 带句点缩写 "BS."（如 "BS. Computer Science"）：仅当后接学科词时命中
    (
        re.compile(
            r"(?<![A-Za-z])bs\.\s+(?:in\s+)?(?:computer|science|engineering|mathematics|statistics|data|information|business|economics|finance|accounting|education|biomedical|electrical|mechanical|civil|chemical|physics|chemistry|biology|psychology|nursing|public|health|law|arts|music|architecture|management|marketing|cybersecurity|artificial|analytics|technology|teaching|computing)\b",
            re.IGNORECASE,
        ),
        3,
    ),
    (re.compile(r"(?<![A-Za-z])(?:bs|ba)(?![A-Za-z])(?!\.)", re.IGNORECASE), 3),
    # 大专：Associate 仅在学历语境命中（Associate('s) degree / Associate of/in），排除 "associate professor"
    (re.compile(r"(?<![A-Za-z])associate(?:['’]?s)?\s+(?:degree|of|in)\b", re.IGNORECASE), 2),
    # 高中：High School / Senior High School
    (re.compile(r"(?<![A-Za-z])high\s+school(?![A-Za-z])", re.IGNORECASE), 1),
)


# 美式简历里州名缩写 MA（马萨诸塞州）不是学位 MA：常见写法包括 "Boston, MA"、"Cambridge, MA 02139"、
# "Boston, ma"、"boston ma"、"Boston,ma"、"Bachelor of Science, MA"、裸 ", MA"；以及分号、斜杠、圆括号、
# 连字符/破折号、冒号、竖线、换行、不换行空格、句点后的 MA（"Bachelor of Science; MA"、
# "Bachelor of Science / MA"、"Bachelor of Science (MA)"、"Bachelor of Science - MA"、
# "Bachelor of Science — MA"、"Bachelor of Science. MA" 等）。大小写不敏感；
# 学位语境（"MA in Economics"、"MA Linguistics"、"I hold MA"、两学位并列 "BA, MA"）不得误剔除。
# 为防继续枚举分隔符造成 fail-open（如 "- MA"、"(Hons) MA"、") MA"、"\nMA"、".MA" 等），
# 改为逐个定位裸 MA 标记，统一用“左邻语境白名单”判断是否保留；其余一律剥离 MA 及其左侧紧邻分隔符。
_US_STATE_MA_TOKEN_RE = re.compile(r"(?<![A-Za-z])ma(?![A-Za-z])(?!\.)", re.IGNORECASE)
# 含 MA 缩写但不含学位语义的常见词/称谓不在此匹配（ASCII 词边界），如 "Master"、"diploma"。
# 前词为这些独立学位缩写且以逗号连接时，`<缩写>, MA` 视为双学位并列（MA 为学位，不按州名剔除）。
_US_STATE_MA_DOUBLE_DEGREE_BEFORE = frozenset(
    {
        "ba", "bs", "bsc", "bba", "beng", "ma", "ms", "msc", "mba", "meng", "mphil", "phd", "dphil",
        "edd", "md", "jd", "llb", "llm",
    }
)
# 显式并列分隔符（仅当左侧紧邻的是已识别学位缩写时才视为双学位；`Bachelor of Science / MA`
# 等完整学位名后接分隔符仍按州名剥离）。
_US_STATE_MA_JOIN_SEPARATORS = frozenset({",", "，", "/", "&", "+", ";", "-", "–", "—", "("})
# `Bachelor of Science/MA` 这类紧贴斜杠且左侧为完整本科学位名的写法；带空格 `/ MA` 仍剥离。
_US_STATE_MA_TIGHT_FULL_DEGREE_RE = re.compile(
    r"(?<![A-Za-z])(?:bachelor|baccalaureate)(?:[ \t]+(?:of|in)[ \t]+[A-Za-z]+)?$",
    re.IGNORECASE,
)
# 年份/日期前缀（`2018. MA Economics`、`2018 / MA Economics`、`2018-2020 MA Economics`、
# `Fall 2018, MA Economics`、`(2018), MA Economics`）：
# 只有这类明确时间前缀允许右侧领域词把 MA 判为学位，防 `Boston, MA Economics` 被抬成硕士。
# 可选的月份/季节词只在完整匹配时间前缀时生效，不会把 `Boston 2018, MA` 误当日期。
_US_STATE_MA_YEAR_PREFIX_RE = re.compile(
    r"[ \t]*[\(\[]?[ \t]*"
    r"(?:(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|spring|summer|fall|autumn|winter)\.?[ \t]+)?"
    r"(?:19|20)\d{2}(?:[ \t]*[-–—][ \t]*(?:19|20)?\d{2})?"
    r"[ \t]*[\)\]]?[ \t]*[./;,:+\-–—|]*[ \t]*",
    re.IGNORECASE,
)
# MA 后紧跟这些词时是学位语境（如 "MA in Economics"、"MA degree"），不按州名剔除。
_US_STATE_MA_AFTER = re.compile(
    r"^[ \t]*(?:in\b|degree\b|of\b|program(?:me)?\b|major\b|thesis\b|dissertation\b|studies\b)",
    re.IGNORECASE,
)
# 新契约（docs/reviews/evidence-v2-real-schema-degree-contract-decision-001.md §3）：
# 裸 MA 仅保留明确学位结构；以下分别匹配人物名词、纯标点尾界、
# 领域词后的单 token 城市地址尾（保留既有 "MA Linguistics, Boston, MA" / "2018-2020 MA Economics, Boston, MA" 正例）。
# 说明：句末 `MA.` 与州名/缩写/句点歧义无法稳定消解（`Boston MA.`、`Bachelor of Science MA.`），
# 按 decision-001 修订不自动判硕士，归 fail-closed 转人工；带句点的 `M.A.` 仍由既有模式识别。
_US_STATE_MA_PERSON_AFTER_RE = re.compile(
    r"^[ \t]*(?:candidate|student|graduate|holder|scholar)s?\b",
    re.IGNORECASE,
)
_US_STATE_MA_TAIL_OK_RE = re.compile(r"^[\s.,;:!?()\[\]{}\"'”’…\-–—/|\\]*$")
_US_STATE_MA_ADDRESS_TAIL_RE = re.compile(
    r"^[ \t]*,[ \t]*[A-Za-z][A-Za-z'-]*,[ \t]*MA\b\.?(?:[ \t]+\d{5})?[ \t]*$",
    re.IGNORECASE,
)
# 引文以 MA 开头的并列学位链（`MA, MA`、`MA/MA`、`MA & MA`、`MA (MA)` 等）；右端必须仅由
# 分隔符+MA 及标点组成，避免把 `MA, Boston, MA`（地址尾由独立规则处理）以外的散文误保留。
_US_STATE_MA_CHAIN_START_RE = re.compile(
    r"^[ \t]*[,，/&+;()\-–—][ \t]*ma\b"
    r"(?:[ \t]*[,，/&+;()\-–—][ \t]*ma\b)*[ \t]*[.,;)]*[ \t]*$",
    re.IGNORECASE,
)
# 以 MA 开头的学位 MA 后接单 token 城市地址尾（保留冻结正例 `MA, Boston, MA`）。
_US_STATE_MA_START_ADDRESS_PAIR_RE = re.compile(
    r"^[ \t]*,[ \t]*[A-Za-z][A-Za-z'-]*,[ \t]*ma\b\.?(?:[ \t]+\d{5})?[ \t]*$",
    re.IGNORECASE,
)
# MA 后直接跟这些学位领域词时视为学位语境（如 "MA Economics"、"2018. MA Linguistics"），
# 用于避免 "2018. MA Economics" 这类年份/分隔符前缀被误当州名；不包含普通英文停用词。
# 注意不覆盖 "Bachelor of Science MA"（Science 不在集合内，且其前为本科词），保持 strict 剥离。
_US_STATE_MA_FIELD_WORDS = frozenset(
    {
        "arts", "science", "sciences", "engineering", "business", "administration",
        "economics", "linguistics", "media", "computer", "computing", "data",
        "mathematics", "statistics", "physics", "chemistry", "biology", "medicine",
        "nursing", "law", "laws", "education", "finance", "accounting", "management",
        "marketing", "psychology", "sociology", "history", "philosophy", "literature",
        "languages", "communication", "journalism", "architecture", "design", "music",
        "technology", "information", "cybersecurity", "intelligence", "analytics",
        "research", "health", "policy", "international", "relations", "digital",
        "studies", "public", "social", "work", "fine", "performing", "visual",
    }
)
# MA 左侧紧邻这些学位语境动词/连接词时保留（如 "I hold MA"、"and MA"）；
# 不含本科/硕士缩写与普通地名，避免 "B.Sc. MA"、"Bachelor of Science MA" 被误保留。
_US_STATE_MA_DEGREE_LEFT_WORDS = frozenset(
    {
        "hold", "holds", "holding", "held", "earned", "earn", "received", "receive",
        "completed", "complete", "obtained", "obtain", "awarded", "award",
        "has", "have", "had", "with", "and", "or", "degree",
        "studied", "graduated", "study", "graduate",
    }
)
# 括号前短语含这些学历词时，括号内 MA 仍按学位缩写处理前的反例（如 "Bachelor of Science (MA)"）。
_US_DEGREE_TITLE_RE = re.compile(
    r"(?<![A-Za-z])(?:"
    r"bachelor|baccalaureate|master|doctor(?:ate|al)?|associate|diploma|"
    r"b\.?\s?a\.?|b\.?\s?s\.?|b\.?\s?sc\.?|b\.?\s?eng\.?|bba|"
    r"m\.?\s?a\.?|m\.?\s?s\.?|m\.?\s?sc\.?|m\.?\s?eng\.?|m\.?\s?phil\.?|mba|"
    r"p\.?\s?h\.?\s?d\.?|d\.?\s?phil\.?|e\.?\s?d\.?\s?d\.?|md|jd|llb|llm"
    r")(?![A-Za-z])",
    re.IGNORECASE,
)


def _normalize_degree_token(token: str | None) -> str:
    """归一前词：去掉缩写中的句点（B.S.→bs）并按小写比较，仅用于双学位判断。"""
    return (token or "").replace(".", "").lower()


def _ma_in_field_parens(left: str, right: str) -> bool:
    """判断 `MA` 是否位于字段词后的括号补充（如 "Economics (MA)"、"Digital Media (MA)"）。

    仅当前置短语末词是学位领域词且短语中不含学历词/缩写时保留；
    "Bachelor of Science (MA)"、"BS Computer Science (MA)"、"Computer Science (MA)" 中前者因含
    Bachelor/BS 被剥离，后者保留（Computer Science 末词 Science 是领域词且无学历词）。
    """
    paren = re.search(r"\([ \t]*$", left)
    if not paren or not re.match(r"^[ \t]*\)", right):
        return False
    # 只取同一括号前最近一段短语（行/逗号/分号等之后），避免整句前文学历词干扰。
    before_paren = left[: paren.start()]
    phrase = re.split(r"[,;:/|\n\r]", before_paren)[-1]
    if _US_DEGREE_TITLE_RE.search(phrase):
        return False
    words = re.findall(r"[A-Za-z][A-Za-z-]*", phrase)
    return bool(words and words[-1].lower() in _US_STATE_MA_FIELD_WORDS)


def _ma_degree_abbrev_token(text: str, *, allow_dotted: bool) -> str:
    """取文本末尾的学位缩写并归一；`allow_dotted=False` 时拒绝带句点缩写。"""
    token = re.search(r"([A-Za-z][A-Za-z.]*)$", text)
    if not token:
        return ""
    raw = token.group(1)
    if not allow_dotted and "." in raw:
        return ""
    return _normalize_degree_token(raw)


def _ma_left_is_address(left: str) -> bool:
    """判断 `MA` 左侧是否处于 `City, MA` / `Bachelor of Science, MA` 这类州名语境。

    年份/日期前缀后的逗号（`2018, MA Economics`、`Fall 2018, MA Economics`、`(2018), MA Economics`）
    不是城市州名，交由时间前缀/学位语境判定；其余逗号前紧邻已知学位缩写（`BA, MA`、`B.A., MA`、
    `MA, MA`）时不按地址处理；城市名、`Science`、`(Hons)`、`B.E.` 等一律视为州名/地址语境，优先剥离。
    """
    stripped = left.rstrip(" \t")
    if not stripped.endswith((",", "，")):
        return False
    # 年份/日期后的逗号（含 `Fall 2018,`、`Sept 2018,`、`(2018),`、`2018-2020,`）优先按时间前缀处理，
    # 防止 `2018, MA Economics` 被误判为城市州名而丢失硕士召回。
    if _US_STATE_MA_YEAR_PREFIX_RE.fullmatch(left):
        return False
    before_comma = stripped[:-1].rstrip(" \t")
    token = re.search(r"([A-Za-z][A-Za-z.]*)$", before_comma)
    if token and _normalize_degree_token(token.group(1)) in _US_STATE_MA_DOUBLE_DEGREE_BEFORE:
        return False
    return True


def _ma_has_double_degree_before(left: str, *, allow_tight_full_degree: bool = True) -> bool:
    """判断 `MA` 左侧是否为并列学位（`BA/MA`、`BA & MA`、`BA (MA)`、`BA，MA`、`BA MA` 等）。

    `allow_tight_full_degree=False` 时禁用紧贴斜杠完整本科学位规则，用于已剥离前置州名 MA 的链
    （`Bachelor of Science, MA/MA` 不得因顺序剥离残留 `Bachelor of Science/` 被抬成硕士）。
    """
    if not left:
        return False
    # 紧贴斜杠的完整本科学位名：`Bachelor of Science/MA`；带空格 `/ MA` 不在此放行。
    if allow_tight_full_degree and left.endswith("/") and not left[:-1].endswith((" ", "\t")):
        if _US_STATE_MA_TIGHT_FULL_DEGREE_RE.search(left[:-1]):
            return True
    stripped = left.rstrip(" \t")
    if stripped and stripped[-1] in _US_STATE_MA_JOIN_SEPARATORS:
        rest = stripped[:-1].rstrip(" \t")
        if _ma_degree_abbrev_token(rest, allow_dotted=True) in _US_STATE_MA_DOUBLE_DEGREE_BEFORE:
            return True
    # 空格并列仅接受无句点学位缩写（`BA MA`、`BS MA`、`BSc MA`）；拒绝 `Science MA`、`B.Sc. MA`。
    if left.endswith(" "):
        if _ma_degree_abbrev_token(stripped, allow_dotted=False) in _US_STATE_MA_DOUBLE_DEGREE_BEFORE:
            return True
    return False


def _ma_left_is_ascii_spaces(left: str) -> bool:
    """前导仅允许纯 ASCII 空格（可为空）；tab/换行/不换行空格一律不放行。"""
    return not left.strip(" ")


def _ma_field_tail_matches(right: str) -> bool:
    """判断裸 `MA <领域词>` 的右邻是否只到领域词尾界。

    允许一个或多个连续学位领域词（如 `MA Computer Science.`）；领域词之后只允许标点/空白，
    或仅一个单 token 城市地址尾（保留既有 `MA Linguistics, Boston, MA` 正例）。
    禁止 `Health Department`、`Arts Council`、`Economics and Finance` 这类普通名词/连接词尾巴。
    """
    first = re.match(r"^[ \t]*([A-Za-z][A-Za-z-]*)(.*)$", right, re.DOTALL)
    if not first or first.group(1).lower() not in _US_STATE_MA_FIELD_WORDS:
        return False
    rest = first.group(2)
    while True:
        nxt = re.match(r"^[ \t]+([A-Za-z][A-Za-z-]*)(.*)$", rest, re.DOTALL)
        if nxt and nxt.group(1).lower() in _US_STATE_MA_FIELD_WORDS:
            rest = nxt.group(2)
            continue
        break
    rest = rest.rstrip(" \t")
    if _US_STATE_MA_TAIL_OK_RE.fullmatch(rest):
        return True
    return bool(_US_STATE_MA_ADDRESS_TAIL_RE.fullmatch(rest))


def _ma_has_left_degree_context(left: str, right: str = "") -> bool:
    """判断 `MA` 左侧是否为冠词/动词引导的学位语境（`I hold an MA`、`studied MA`）。

    新契约删除 `the` 自由白名单：`the MA`、`the MA from MIT`、`the MA Economics` 不再自动放行；
    `the MA in/degree/program...` 由显式续接词覆盖，`the MA candidate` 由人物名词覆盖；
    `the MA.` 按 decision-001 修订不自动判硕士（句点与州名/缩写歧义），fail-closed 转人工。
    `right` 参数仅为调用兼容保留，不参与判断。
    """
    left_word = re.search(r"([A-Za-z]+)[ \t]+$", left)
    if not left_word:
        return False
    word = left_word.group(1).lower()
    if word == "the":
        return False
    if word in {"a", "an"}:
        prev = re.search(r"([A-Za-z]+)[ \t]+$", left[: left_word.start()])
        return bool(prev and prev.group(1).lower() in _US_STATE_MA_DEGREE_LEFT_WORDS)
    return word in _US_STATE_MA_DEGREE_LEFT_WORDS


def _ma_is_degree_context(left: str, right: str, *, allow_tight_full_degree: bool = True) -> bool:
    """基于已剥离前缀 `left` 判断裸 MA 是否处于学位语境（保留而非按州名剥离）。

    新契约只接受明确结构：右邻显式学位续接词、人物名词、并列学位、括号领域补充、
    纯 ASCII 空格前导/年份前缀 + `MA <领域词>` 尾界、左侧冠词/动词语境（不含 `the`），
    以及保留的 `MA, <City>, MA` 冻结正例。其余一律 fail-closed。
    """
    # 地址/州名语境优先：`City, MA <field>`、`Bachelor of Science, Boston, MA <field>` 必须 fail-closed。
    if _ma_left_is_address(left):
        return False
    # 新契约：`\tMA ...` / `\nMA ...` 等含制表符/换行的裸 MA 一律 fail-closed，
    # 即使后续还有 `in/degree` 等显式续接词也不得放行；`M.A.` 等带句点缩写不受此分支影响。
    if any(ch in left for ch in ("\t", "\n", "\r")):
        return False
    # 右侧显式学位续接词："MA in Economics"、"the MA degree"、"the MA program"。
    if _US_STATE_MA_AFTER.match(right):
        return True
    # 明确学位人物名词："MA candidate/student/graduate/holder/scholar"。
    if _US_STATE_MA_PERSON_AFTER_RE.match(right):
        return True
    # 双学位并列：`BA, MA`、`BA/MA`、`BA & MA`、`Bachelor of Science/MA` 等。
    if _ma_has_double_degree_before(left, allow_tight_full_degree=allow_tight_full_degree):
        return True
    # 字段词后的括号补充："Economics (MA)"、"Digital Media (MA)"、"Computer Science (MA)"。
    if right.lstrip(" \t").startswith(")") and _ma_in_field_parens(left, right):
        return True
    # 引文以 MA 开头的并列学位链："MA/MA"、"MA, MA"、"MA & MA" 等；左侧必须是纯 ASCII 空格。
    if _ma_left_is_ascii_spaces(left) and _US_STATE_MA_CHAIN_START_RE.fullmatch(right):
        return True
    # 冻结正例 `MA, Boston, MA`：以 MA 开头的学位 MA 后接单 token 城市地址尾。
    if _ma_left_is_ascii_spaces(left) and _US_STATE_MA_START_ADDRESS_PAIR_RE.fullmatch(right):
        return True
    # 冠词/动词语境后的裸 MA："I hold an MA"、"awarded an MA"、"studied MA"（不含 `the`）。
    if _ma_has_left_degree_context(left):
        return True
    # 裸 `MA <领域词>` 仅允许纯 ASCII 空格/年份前缀左侧，且领域词后到引文结束只剩标点/空白
    # （或保留既有单 token 城市地址尾），禁止 `MA Health Department`、`the MA Economics`。
    if (
        _ma_left_is_ascii_spaces(left) or _US_STATE_MA_YEAR_PREFIX_RE.fullmatch(left)
    ) and _ma_field_tail_matches(right):
        return True
    return False


def _strip_us_state_ma(quote: str) -> str:
    """剔除美式州名缩写 MA（马萨诸塞州）；学位语境下的 MA 保留。

    按顺序维护已经确定保留/剥离的前缀 `out`，每个 MA 的左侧语境都基于 `out + 当前未处理原文`
    判定，因此被剥离的前置 MA 不会残留为后续 MA 的“并列学位前词”。剥离时向左吞掉紧邻的
    非字母数字分隔符（遇到字母数字或右括号 `)]}` 即停），向右吞掉空白与 `)`；其余规则同前。
    若当前 MA 与前一个已剥离 MA 之间只有分隔符（如 `, MA/MA` 链），禁用紧贴斜杠完整本科学位规则，
    防止 `Bachelor of Science, MA/MA` 被顺序剥离后的残留前缀抬成硕士。
    """
    out = ""
    pos = 0
    prev_stripped = False
    for m in _US_STATE_MA_TOKEN_RE.finditer(quote):
        raw_start, raw_end = m.start(), m.end()
        if raw_start < pos:
            continue
        left = out + quote[pos:raw_start]
        right = quote[raw_end:]
        between = quote[pos:raw_start]
        adjacent_to_stripped = prev_stripped and not re.search(r"[A-Za-z0-9]", between)
        if _ma_is_degree_context(left, right, allow_tight_full_degree=not adjacent_to_stripped):
            out = left + quote[raw_start:raw_end]
            pos = raw_end
            prev_stripped = False
            continue
        cut = len(left)
        while cut > 0:
            ch = left[cut - 1]
            if ch.isalnum() or ch in ")]}":
                break
            cut -= 1
        out = left[:cut]
        pos = raw_end
        prev_stripped = True
        j = pos
        while j < len(quote) and quote[j] in " \t":
            j += 1
        if j < len(quote) and quote[j] == ")":
            pos = j + 1
    return out + quote[pos:]


def _degree_quote_matches(degree: DegreeLevel, quote: str) -> bool:
    """学位字段语义绑定：quote 中出现的最高学历关键词必须与 LLM 声称的等级一致（防跨字段引用）。

    支持中文关键词、英文全称及常见缩写；英文按 ASCII 词边界与学历语境匹配，避免子串误命中。
    """
    from app.domain.enums import degree_rank

    expected = degree_rank(degree)
    if expected is None or not isinstance(quote, str) or not quote:
        return False
    ranks = [r for kw, r in _DEGREE_KW_RANKS if kw in quote]
    # 英文引文先剔除美式州名缩写 MA（马萨诸塞州），防止州名被当成 MA（硕士）：
    # 例如 "BS Computer Science, Boston, MA"、"BS Computer Science, Boston MA" 仍按本科判定，
    # 不会被抬成硕士导致等级不匹配；学位语境（"MA in Economics" 等）保留。
    en_quote = _strip_us_state_ma(quote)
    ranks.extend(rank for pattern, rank in _DEGREE_EN_PATTERNS if pattern.search(en_quote))
    # decision-001 修订：句末 `MA.` 不再自动判硕士（`Boston MA.`、`Bachelor of Science MA.` 等
    # 与州名/缩写/句点歧义无法稳定消解），统一 fail-closed 转人工核实；`M.A.` 仍由英文模式识别。
    return bool(ranks) and max(ranks) == expected


# 年限语义绑定：数字（阿拉伯数字或常见中文数字，如 三/十五/二十五/两）必须紧邻“年”，
# 且后接经验/工作等语境词；年份（如 2013年本科、二〇一三年毕业）不算年限。
_YEARS_MENTION_RE = re.compile(
    r"(?<![\d.])((?:\d+(?:\.\d+)?)|[零〇一二两三四五六七八九十]+)\s*年\s*"
    r"(?=(?:以上|及以上|工作经验|工作经历|开发经验|从业经验|实践经验|经验|工作|开发|从业|实践|经历))"
)
_FRESH_GRADUATE_RE = re.compile(r"应届|无工作经验|无经验|零经验")
# 中文数字字符表（仅覆盖年限常见写法：一~九十九 + 两 + 零/〇）
_CN_DIGITS: dict[str, int] = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}


def _parse_cn_number(token: str) -> float | None:
    """解析常见中文数字（一~九十九、两、零）；非法写法返回 None（宁可不命中也不误判）。"""
    text = str(token or "").strip()
    if not text:
        return None
    if "十" in text:
        if text.count("十") != 1:
            return None
        left, right = text.split("十", 1)
        if len(left) > 1 or len(right) > 1:
            return None
        if left and left not in _CN_DIGITS:
            return None
        if right and right not in _CN_DIGITS:
            return None
        tens = _CN_DIGITS[left] if left else 1
        ones = _CN_DIGITS[right] if right else 0
        if tens == 0 or (left and left in ("零", "〇")):
            return None
        return float(tens * 10 + ones)
    if len(text) == 1 and text in _CN_DIGITS:
        # 单字“零/〇”可作为 0 年，但仅在带经验语境（如“零年经验”）时才会被正则捕获
        return float(_CN_DIGITS[text])
    return None


def _years_mentions(quote: str) -> list[float]:
    """从 quote 抽取带经验语境的年限数字（支持阿拉伯数字与常见中文数字，排除毕业年份）。"""
    values: list[float] = []
    for match in _YEARS_MENTION_RE.finditer(str(quote or "")):
        token = str(match.group(1) or "").strip()
        try:
            if any(ch.isdigit() for ch in token):
                values.append(float(token))
            else:
                parsed = _parse_cn_number(token)
                if parsed is not None:
                    values.append(parsed)
        except (TypeError, ValueError):
            continue
    return values


def _years_quote_matches(years: float, quote: str) -> bool:
    """年限字段语义绑定：quote 必须含与 years 语义匹配的年限表达（防跨字段/年份误判）。

    - 0 年：仅「应届/无经验/零经验」或“0年+经验语境”命中；不因 2020 年中的 0 命中；
    - 正数：仅带经验语境且数值相等的“N年”表达命中（阿拉伯数字或中文数字，如 5/五/十五/二十五/两）；
      15年/十五年/10年/2.5年 不误命中 5/1/2。
    """
    text = str(quote or "")
    target = float(years)
    mentions = _years_mentions(text)
    if target == 0:
        if _FRESH_GRADUATE_RE.search(text):
            return True
        return any(abs(v - 0.0) < 1e-6 for v in mentions)
    return any(abs(v - target) <= 0.05 for v in mentions)


def _build_verified_profile(
    raw: dict[str, Any],
    parsed_text: str,
    doc_id: str,
    mode: str,
    injection_hits: list[str] | None = None,
    redacted_text: str | None = None,
) -> tuple[CandidateProfile, list[str], list[str]]:
    """把 LLM 画像字段 + quote 经代码回验后装配为 CandidateProfile（未回验字段 fail-closed）。

    LLM 看的是等长脱敏视图（``redacted_text``），回验时先在该视图定位、再切原文 ``parsed_text``，
    因此带掩码的 quote 也能回验，且 ``char_start/char_end`` 始终对齐原文偏移。
    """
    spans: list[EvidenceSpan] = []
    unverified: list[str] = []
    rejected_quotes: list[dict[str, str]] = []

    def _reject(field: str, quote: str) -> None:
        if field not in unverified:
            unverified.append(field)
        if quote:
            rejected_quotes.append({"field": field, "quote": quote[:120]})

    def _verify(field: str, quote: str) -> EvidenceSpan | None:
        span = verify_evidence(
            parsed_text, quote, doc_id, field=field, redacted_text=redacted_text or None
        )
        if span is not None:
            return span
        if quote:
            _reject(field, quote)
        return None

    # 学历：无回验证据 / 语义不符（跨字段引用）→ unknown（fail-closed，不采信裸字段）
    degree = _normalize_degree(raw.get("degree_level"))
    raw_degree_quote = raw.get("degree_quote")
    raw_degree_quote_text = raw_degree_quote if isinstance(raw_degree_quote, str) else ""
    degree_quote = _clean_str(raw_degree_quote, 200)
    # 新契约：前导仅允许纯 ASCII 空格；`\tMA Economics` / `\nMA ...` 即使回验前 strip 成
    # "MA Economics" 也必须在 profile 层 fail-closed（decision-001 §3/§4）。
    leading_ws = raw_degree_quote_text[
        : len(raw_degree_quote_text) - len(raw_degree_quote_text.lstrip())
    ]
    degree_leading_ok = all(ch == " " for ch in leading_ws)
    degree_span = _verify("degree_level", degree_quote)
    if degree_span is None:
        degree = DegreeLevel.UNKNOWN
    elif (
        not degree_leading_ok
        or degree == DegreeLevel.UNKNOWN
        or not _degree_quote_matches(degree, degree_span.quote)
    ):
        # quote 命中但与学历等级语义不符（或等级未知/前导非法空白）：保持 unknown
        _reject("degree_level", degree_quote)
        degree = DegreeLevel.UNKNOWN
    else:
        spans.append(degree_span)

    # 专业：无回验证据 / quote 与该专业语义不符 → 空
    major = _clean_str(raw.get("major"), 80)
    major_quote = _clean_str(raw.get("major_quote"), 200)
    major_span = _verify("major", major_quote)
    if major_span is None or not major or major not in major_span.quote:
        if major_span is not None:
            _reject("major", major_quote)
        major = ""
    else:
        spans.append(major_span)

    # 技能：无回验证据 / quote 与技能列表语义不符 → 清空（禁止关键词命中即得分）
    skills_raw = raw.get("skills") or {}
    hard = _clean_str_list(skills_raw.get("hard") if isinstance(skills_raw, dict) else [], limit=30, item_limit=60)
    soft = _clean_str_list(skills_raw.get("soft") if isinstance(skills_raw, dict) else [], limit=15, item_limit=40)
    skills_quote = _clean_str(raw.get("skills_quote"), 300)
    skills_span = _verify("skills", skills_quote)
    if skills_span is None or (hard and not any(h in skills_span.quote for h in hard)):
        if skills_span is not None and hard:
            _reject("skills", skills_quote)
        hard, soft = [], []
    else:
        spans.append(skills_span)
        if soft and not any(s in skills_span.quote for s in soft):
            # 软技能不单独冒领 quote：仅当 quote 含任一软技能词时才保留
            soft = []

    # 年限：quote 未回验 / 语义不符 → None
    years: float | None = None
    if raw.get("years_of_experience") is not None and not isinstance(raw.get("years_of_experience"), bool):
        try:
            y = float(raw["years_of_experience"])
            if y == y and 0.0 <= y <= 60.0:
                years = round(y, 1)
        except (TypeError, ValueError):
            years = None
    years_quote = _clean_str(raw.get("years_quote"), 200)
    years_span = _verify("years", years_quote)
    if years_span is None or (years is not None and not _years_quote_matches(years, years_span.quote)):
        if years_span is not None:
            _reject("years", years_quote)
        years = None
    elif years is not None:
        spans.append(years_span)

    education: list[EducationItem] = []
    if degree != DegreeLevel.UNKNOWN and degree_span is not None:
        education.append(
            EducationItem(degree=degree, major=major, raw=degree_span.quote[:300])
        )

    profile = CandidateProfile(
        doc_id=doc_id,
        name=_clean_str(raw.get("name"), 80) or "候选人",
        contact=_clean_str(raw.get("contact"), 160),
        summary=_clean_str(raw.get("summary"), 500),
        education=education,
        skills=Skills(hard=hard, soft=soft),
        certificates=_clean_str_list(raw.get("certificates"), limit=5),
        publications=_clean_str_list(raw.get("publications"), limit=5),
        patents=_clean_str_list(raw.get("patents"), limit=5),
        open_source=_clean_str_list(raw.get("open_source"), limit=5),
        years_of_experience=years,
        degree_level=degree,
        major=major,
        source_spans=spans,
        injection_hits=list(injection_hits or []),
        mode=mode,
    )
    return profile, unverified, rejected_quotes


async def _extract_profile(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
    parsed_text = payload.get("parsed_text")
    doc_id = _clean_str(payload.get("doc_id"), 80)
    if not isinstance(parsed_text, str) or not parsed_text.strip():
        raise SkillExecutionError("INVALID_INPUT", "extract-profile 需要非空 parsed_text")
    if not doc_id:
        raise SkillExecutionError("INVALID_INPUT", "extract-profile 需要 doc_id")
    injection_hits = [str(h) for h in (payload.get("injection_hits") or [])]
    redacted_text = _llm_redacted_view(payload, parsed_text)
    rendered = _render_prompt(
        "extract-profile",
        {
            "doc_id": doc_id,
            "injection_hits": injection_hits,
            "llm_redacted_text": redacted_text,
        },
        ctx,
    )
    input_data = {"doc_id": doc_id, "llm_redacted_text": redacted_text}
    raw, tokens, model = await call_llm_json(
        ctx,
        purpose="extract_profile",
        system_prompt=rendered.system,
        user_prompt=rendered.user,
        input_data=input_data,
    )
    profile, unverified, rejected = _build_verified_profile(
        raw,
        parsed_text,
        doc_id,
        ctx.provider.mode.value,
        injection_hits,
        redacted_text=redacted_text,
    )
    return SkillOutcome(
        data={
            "profile": profile.model_dump(mode="json"),
            "unverified_fields": unverified,
            "rejected_quotes": rejected,
            "injection_hits": injection_hits,
        },
        evidence_refs=[s.evidence_id for s in profile.source_spans],
        tokens=tokens,
        model=model,
        prompt_version=rendered.prompt_version,
        prompt_hash=rendered.prompt_hash,
    )


async def _resume_extract(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
    """证据 v2 简历证据抽取：脱敏章节切片 → LLM 模板 JSON → 确定性回验/目录构建。

    - 失败路径同样保留最小重试审计（retry_count/错误码/脱敏 loc+reason 摘要），
      通过 SkillError.audit 透传给图状态与 step_runs 白名单，不含原文/quote/PII；

    - LLM 输入只有 doc_id + sections（脱敏切片）+ template_schema，不传整篇原文/job/offset；
    - 回验在声明的 section 内双视图定位并映射回原文偏移，禁止全文 find；
    - schema/覆盖错误显式抛 ResumeEvidenceValidationError 对应 SkillExecutionError；
      单条 quote 无法回验由服务层丢弃并计数（不吞结构错误）。
    """
    parsed_text = payload.get("parsed_text")
    doc_id = _clean_str(payload.get("doc_id"), 80)
    if not isinstance(parsed_text, str):
        raise SkillExecutionError("INVALID_INPUT", "resume-extract 需要 parsed_text 字符串")
    if not doc_id:
        raise SkillExecutionError("INVALID_INPUT", "resume-extract 需要 doc_id")
    injection_hits = [str(h) for h in (payload.get("injection_hits") or [])]
    redacted_text = _llm_redacted_view(payload, parsed_text)
    try:
        sections = split_resume_for_extraction(
            parsed_text, redacted_text, taxonomy=ctx.bundle.taxonomy
        )
    except Exception as exc:  # noqa: BLE001 - taxonomy/切分异常 fail-closed
        raise SkillExecutionError(
            "RESUME_SECTION_SPLIT_FAILED", f"章节切分失败: {exc}", retryable=False
        ) from exc
    template = load_resume_template()
    llm_input = build_resume_extraction_input(doc_id, sections, template)
    rendered = _render_prompt(
        "resume-extract",
        {
            "doc_id": doc_id,
            "sections": llm_input["sections"],
            "template_schema": llm_input["template_schema"],
        },
        ctx,
    )
    # 校验失败最多重试 1 次：仅对 RESUME_EVIDENCE_SCHEMA_INVALID 重试（COVERAGE/EXTRA 等业务错误
    # 不重试，立即显式失败）；错误摘要仅 loc+reason 且脱敏，不修改 input_data/template_schema，
    # 不放松校验，不静默降级或 Mock 兜底；重试计数/摘要只落 evidence_meta 运行态审计。
    attempt = 0
    total_tokens = 0
    model = ""
    retry_suffix = ""
    retry_count = 0
    retry_error_code = ""
    retry_error_summary = ""

    def _failure_audit() -> dict[str, Any]:
        """失败态最小重试审计（仅计数/错误码/脱敏摘要，禁止写入原文或 PII）。"""
        return {
            "resume_evidence_meta": {
                "failed": True,
                "retry_count": int(retry_count),
                "retry_error_code": str(retry_error_code or ""),
                "retry_error_summary": str(retry_error_summary or ""),
            }
        }

    while True:
        attempt += 1
        user_prompt = rendered.user + retry_suffix
        try:
            raw, tokens, model = await call_llm_json(
                ctx,
                purpose="resume_extract",
                system_prompt=rendered.system,
                user_prompt=user_prompt,
                input_data=llm_input,
            )
            total_tokens += tokens
        except SkillExecutionError as exc:
            # 前序/本轮已发生的 LLM tokens 如实累加，失败路径审计不得归零
            exc.tokens = total_tokens + int(exc.tokens or 0)
            exc.model = exc.model or model
            exc.prompt_version = exc.prompt_version or rendered.prompt_version
            exc.prompt_hash = exc.prompt_hash or rendered.prompt_hash
            exc.audit = {**exc.audit, **_failure_audit()}
            raise
        try:
            result = extract_and_validate(
                raw,
                doc_id=doc_id,
                parsed_text=parsed_text,
                llm_redacted_text=redacted_text,
                sections=sections,
                extractor_version=RESUME_EXTRACTOR_VERSION,
                # 运行时快照 versions 以配置项逻辑键为键且值为条目版本号；taxonomy 语义版本以 YAML 为准
                taxonomy_version=str((ctx.bundle.taxonomy or {}).get("version", "")),
                taxonomy_hash=str(
                    (ctx.bundle.raw_sha256 or {}).get("rubrics/resume_taxonomy.yaml", "")
                ),
                retry_count=retry_count,
                retry_error_code=retry_error_code,
                retry_error_summary=retry_error_summary,
            )
            break
        except ResumeEvidenceValidationError as exc:
            if exc.code == "RESUME_EVIDENCE_SCHEMA_INVALID" and attempt == 1:
                retry_count = 1
                retry_error_code = exc.code
                # 摘要仅由 loc+reason 构成并再次脱敏（剥引号字面量/PII/截断），不含 exc.message 全文
                summary = sanitize_schema_feedback(exc.loc_reason_summary(), max_len=240)
                retry_error_summary = summary
                retry_suffix = (
                    "\n\n【上一次输出未通过 resume-template-v1 校验，请修正后重新输出完整 JSON】\n"
                    f"错误码：{exc.code}\n"
                    f"错误摘要（仅字段定位与原因，已脱敏）：{summary}\n"
                    "硬性要求：可选 list[str] 字段（education.highlights、"
                    "work_experience.responsibilities/achievements/tech_stack、"
                    "project_experience.responsibilities/achievements/tech_stack/links、"
                    "publications.items[].authors、patents.items[].authors、"
                    "extraction_meta.missing_sections/warnings）无内容时输出 []；"
                    "skills.groups[].items 为必填非空字符串数组（present=true 时至少 1 个非空字符串），"
                    "禁止 null 或空数组；禁止把任何 list[str] 字段输出成对象、数字、布尔或混合数组；"
                    "未知顶层/条目字段禁止输出；只输出一个 JSON 对象。\n"
                )
                continue
            raise SkillExecutionError(
                exc.code,
                exc.message,
                retryable=False,
                tokens=total_tokens,
                model=model,
                prompt_version=rendered.prompt_version,
                prompt_hash=rendered.prompt_hash,
                audit=_failure_audit(),
            ) from exc
    catalog = result["evidence_catalog"]
    return SkillOutcome(
        data=result,
        evidence_refs=[str(item["evidence_id"]) for item in catalog],
        tokens=total_tokens,
        model=model,
        prompt_version=rendered.prompt_version,
        prompt_hash=rendered.prompt_hash,
    )


# --------------------------------------------------------------------------- #
# 3) match-score / repair-evidence 共用：把 LLM 原始维度归一为合法 DimensionScore
# --------------------------------------------------------------------------- #
def _normalize_dimensions_v2(
    raw_items: Any,
    rubric_dims: list[dict[str, Any]],
    *,
    allowed_ids: set[str] | None = None,
    strict_full: bool = True,
    preserve_evidence: bool = False,
) -> list[dict[str, Any]]:
    """证据 v2 维度归一：LLM 只提供 id/score/status/gap/confidence/evidence_ids。

    - 不采信 LLM 输出的 quote/span（一律清空，由确定性校验回填）；
    - ``evidence_ids`` 必须是字符串数组；空数组/非法 id 由共享校验阶段处理；
    - 分值/状态规则与 v0.1 一致（核心维不给 0 分、可选成果维无证据 0 分）。
    """
    if not isinstance(raw_items, list):
        raise SkillExecutionError("LLM_BAD_SCHEMA", "LLM 输出的 dimensions 必须是数组", retryable=True)
    by_cfg = {str(d["id"]): d for d in rubric_dims}
    expected = set(by_cfg) if allowed_ids is None else (allowed_ids & set(by_cfg))
    seen: dict[str, dict[str, Any]] = {}
    for item in raw_items:
        if not isinstance(item, dict):
            raise SkillExecutionError("LLM_BAD_SCHEMA", "dimensions 元素必须是对象", retryable=True)
        dim_id = str(item.get("id") or "").strip()
        if dim_id not in by_cfg:
            if strict_full:
                raise SkillExecutionError("LLM_BAD_SCHEMA", f"未知维度 id: {dim_id!r}", retryable=True)
            continue
        if allowed_ids is not None and dim_id not in allowed_ids:
            continue
        if dim_id in seen:
            raise SkillExecutionError("LLM_BAD_SCHEMA", f"维度重复: {dim_id}", retryable=True)
        cfg = by_cfg[dim_id]
        core = bool(cfg["core"])

        raw_status = str(item.get("status") or "").strip().lower()
        if raw_status not in ("scored", "insufficient_evidence", "optional_missing", ""):
            raise SkillExecutionError("LLM_BAD_SCHEMA", f"{dim_id} 非法 status={raw_status!r}", retryable=True)
        gap = _clean_str(item.get("gap"), 300)
        confidence = _confidence(item.get("confidence"))
        raw_score = item.get("score")
        score = _num_score(raw_score)
        if raw_score is not None and score is None and raw_status == "scored":
            raise SkillExecutionError("LLM_BAD_SCHEMA", f"{dim_id} 分值非法或越界: {raw_score!r}", retryable=True)

        raw_eids = item.get("evidence_ids", [])
        if raw_eids is None:
            raw_eids = []
        if not isinstance(raw_eids, list):
            raise SkillExecutionError("LLM_BAD_SCHEMA", f"{dim_id} evidence_ids 必须是数组", retryable=True)
        evidence_ids: list[str] = []
        for eid in raw_eids:
            if not isinstance(eid, str):
                raise SkillExecutionError("LLM_BAD_SCHEMA", f"{dim_id} evidence_ids 元素必须是字符串", retryable=True)
            eid = eid.strip()
            if eid and eid not in evidence_ids:
                evidence_ids.append(eid)

        if raw_status == "":
            raw_status = "scored" if score is not None else "insufficient_evidence"

        if core:
            if raw_status == "scored":
                if score is None:
                    raise SkillExecutionError("LLM_BAD_SCHEMA", f"核心维 {dim_id} status=scored 但缺分值", retryable=True)
                status = DimensionStatus.SCORED
                filled_score: float | None = score
            else:
                status = DimensionStatus.INSUFFICIENT_EVIDENCE
                filled_score = None
                if not preserve_evidence:
                    evidence_ids = []
                gap = gap or "核心维缺少可回验证据，不按 0 分计"
        else:
            if raw_status in ("scored",) and score is not None:
                status = DimensionStatus.SCORED
                filled_score = score
            else:
                status = DimensionStatus.OPTIONAL_MISSING
                filled_score = 0.0
                if not preserve_evidence:
                    evidence_ids = []
                gap = gap or "可选成果维无证据（按 0 分计）"

        seen[dim_id] = {
            "id": dim_id,
            "name": str(cfg["name"]),
            "weight": float(cfg["weight"]),
            "core": core,
            "score": filled_score,
            "quote": "",
            "span": None,
            "status": status.value,
            "gap": gap,
            "confidence": confidence,
            "evidence_ids": evidence_ids,
        }
    if strict_full and set(seen) != expected:
        missing = sorted(expected - set(seen))
        raise SkillExecutionError("LLM_BAD_SCHEMA", f"缺少维度: {missing}", retryable=True)
    order = [str(d["id"]) for d in rubric_dims]
    return sorted(seen.values(), key=lambda x: order.index(x["id"]))


def _resume_bundle_inputs(
    payload: dict[str, Any], parsed_text: str, ctx: SkillContext
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """返回 (llm 证据目录视图, 规则视图, 规则原文)，缺失/非法一律 fail-closed。"""
    bundle = payload.get("resume_evidence_bundle")
    if not isinstance(bundle, dict):
        raise SkillExecutionError("INVALID_INPUT", "证据 v2 需要 resume_evidence_bundle(dict)")
    catalog = bundle.get("evidence_catalog")
    if not isinstance(catalog, list):
        raise SkillExecutionError("INVALID_INPUT", "resume_evidence_bundle 缺少 evidence_catalog 数组")
    redacted_text = _llm_redacted_view(payload, parsed_text)
    doc_id = str(payload.get("doc_id") or "")
    if not doc_id:
        for entry in catalog:
            if isinstance(entry, dict) and entry.get("doc_id"):
                doc_id = str(entry["doc_id"])
                break
    catalog_view = catalog_view_for_llm(catalog, redacted_text, doc_id=doc_id)
    rubric_dims = rubric_public_dims(ctx.bundle)
    try:
        rules = load_dimension_rules(ctx.bundle.taxonomy)
    except ValueError as exc:
        raise SkillExecutionError("EVIDENCE_RULES_INVALID", str(exc), retryable=False) from exc
    rules_view = public_dimension_rules(rules, rubric_dims)
    return catalog_view, rules_view, rules


async def _match_score(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
    job = payload.get("job")
    parsed_text = payload.get("parsed_text")
    if not isinstance(job, dict) or not isinstance(parsed_text, str):
        raise SkillExecutionError("INVALID_INPUT", "match-score 需要 job(dict)/parsed_text(str)")
    rubric_dims = rubric_public_dims(ctx.bundle)
    catalog_view, rules_view, _rules = _resume_bundle_inputs(payload, parsed_text, ctx)
    job_view = _job_view(job)
    rendered = _render_prompt(
        "match-score",
        {
            "job": job_view,
            "rubric_dims": rubric_dims,
            "dimension_rules": rules_view,
            "evidence_catalog": catalog_view,
        },
        ctx,
    )
    input_data = {
        "job": job_view,
        "rubric_dims": rubric_dims,
        "dimension_rules": rules_view,
        "evidence_catalog": catalog_view,
    }
    raw, tokens, model = await call_llm_json(
        ctx,
        purpose="match_scores",
        system_prompt=rendered.system,
        user_prompt=rendered.user,
        input_data=input_data,
    )
    dims = _normalize_dimensions_v2(raw.get("dimensions"), rubric_dims)
    return SkillOutcome(
        data={"dimensions": dims},
        evidence_refs=[],
        tokens=tokens,
        model=model,
        prompt_version=rendered.prompt_version,
        prompt_hash=rendered.prompt_hash,
    )


async def _repair_evidence(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
    job = payload.get("job")
    parsed_text = payload.get("parsed_text")
    misses = payload.get("misses")
    if not isinstance(job, dict) or not isinstance(parsed_text, str):
        raise SkillExecutionError("INVALID_INPUT", "repair-evidence 需要 job(dict)/parsed_text(str)")
    if not isinstance(misses, list) or not misses:
        raise SkillExecutionError("INVALID_INPUT", "repair-evidence 需要非空 misses 列表")
    miss_rows = [m for m in misses if isinstance(m, dict) and m.get("id")]
    miss_ids = {str(m.get("id")) for m in miss_rows}
    if not miss_ids:
        raise SkillExecutionError("INVALID_INPUT", "misses 缺少 id")
    # P1-1 第一层防御（候选外/他维已占用拦截）：claimed_* 仅用于代码过滤，
    # 不进入 render context / input_data / misses，不暴露给 LLM。
    claimed_evidence_ids: set[str] = set()
    claimed_quotes: set[str] = set()
    for field_name, target, is_quote in (
        ("claimed_evidence_ids", claimed_evidence_ids, False),
        ("claimed_quotes", claimed_quotes, True),
    ):
        raw = payload.get(field_name)
        if raw is None:
            continue
        if not isinstance(raw, list) or any(not isinstance(x, str) for x in raw):
            raise SkillExecutionError("INVALID_INPUT", f"{field_name} 必须是字符串数组")
        for item in raw:
            if is_quote:
                key = normalize_quote_key(item)
                if key:
                    target.add(key)
            else:
                key = item.strip()
                if key:
                    target.add(key)
    rubric_dims = rubric_public_dims(ctx.bundle)
    catalog_view, rules_view, _rules = _resume_bundle_inputs(payload, parsed_text, ctx)
    miss_view = [
        {
            "id": str(m.get("id")),
            "name": str(m.get("name") or ""),
            "core": bool(m.get("core", True)),
            "status": str(m.get("status") or "scored"),
            "score": m.get("score"),
            "confidence": m.get("confidence"),
            "gap": str(m.get("gap") or ""),
            "reason": str(m.get("reason") or ""),
            "detail": str(m.get("detail") or ""),
            "allowed_slots": [str(x) for x in (m.get("allowed_slots") or [])],
            "allowed_fields": [str(x) for x in (m.get("allowed_fields") or [])],
            "candidate_evidence_ids": [str(x) for x in (m.get("candidate_evidence_ids") or [])],
            "invalid_ids": [str(x) for x in (m.get("invalid_ids") or [])],
        }
        for m in miss_rows
    ]
    job_view = _job_view(job)
    rendered = _render_prompt(
        "match-evidence-repair",
        {
            "job": job_view,
            "rubric_dims": rubric_dims,
            "dimension_rules": rules_view,
            "misses": miss_view,
            "evidence_catalog": catalog_view,
        },
        ctx,
    )
    input_data = {
        "job": job_view,
        "rubric_dims": rubric_dims,
        "dimension_rules": rules_view,
        "misses": miss_view,
        "evidence_catalog": catalog_view,
    }
    raw, tokens, model = await call_llm_json(
        ctx,
        purpose="repair_evidence",
        system_prompt=rendered.system,
        user_prompt=rendered.user,
        input_data=input_data,
    )
    dims = _normalize_dimensions_v2(
        raw.get("dimensions"),
        rubric_dims,
        allowed_ids=miss_ids,
        strict_full=False,
        preserve_evidence=True,
    )
    # 修复只允许重选 evidence_ids；原评分/状态/置信度/短板说明由代码保留，防止顺手改分
    by_miss = {str(m.get("id")): m for m in miss_rows}
    # 取已核验目录中每条证据的原文引文，用于同句异 ID 拦截；与共享校验同口径
    bundle_payload = payload.get("resume_evidence_bundle") or {}
    raw_catalog = (
        bundle_payload.get("evidence_catalog") if isinstance(bundle_payload, dict) else None
    )
    catalog_quote_by_id: dict[str, str] = {}
    if isinstance(raw_catalog, list):
        for entry in raw_catalog:
            if not isinstance(entry, dict) or not entry.get("evidence_id"):
                continue
            quote_key = normalize_quote_key(str(entry.get("quote") or ""))
            if quote_key:
                catalog_quote_by_id[str(entry["evidence_id"])] = quote_key
    # P1-1 第一层防御：repair 输出只能引用该 miss 的候选集合，并剔除他维已占用的
    # evidence_id 与同句引文（同句异 ID 也不可用），候选外/占用 id 一律丢弃（保序去重）
    candidates_by_miss = {
        str(m.get("id")): {str(x) for x in (m.get("candidate_evidence_ids") or []) if isinstance(x, str)}
        for m in miss_rows
    }
    for d in dims:
        dim_key = str(d["id"])
        m = by_miss.get(dim_key) or {}
        allowed = candidates_by_miss.get(dim_key, set())
        filtered: list[str] = []
        for eid in d.get("evidence_ids") or []:
            if not isinstance(eid, str):
                continue
            eid = eid.strip()
            if not eid or eid not in allowed or eid in filtered:
                continue
            if eid in claimed_evidence_ids:
                continue
            quote_key = catalog_quote_by_id.get(eid, "")
            if quote_key and quote_key in claimed_quotes:
                continue
            filtered.append(eid)
        d["evidence_ids"] = filtered
        d["score"] = m.get("score")
        d["status"] = "scored"
        d["confidence"] = m.get("confidence")
        d["gap"] = str(m.get("gap") or "")
    return SkillOutcome(
        data={"dimensions": dims, "requested_ids": sorted(miss_ids)},
        evidence_refs=[],
        tokens=tokens,
        model=model,
        prompt_version=rendered.prompt_version,
        prompt_hash=rendered.prompt_hash,
    )


_AUDIT_KEYS = {"supported", "confidence", "checks", "reason", "rubric_version"}


async def _evidence_audit(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
    """独立证据审计：只输出固定 JSON 评分卡，不参与分数计算、不能推翻确定性校验。"""
    job = payload.get("job")
    parsed_text = payload.get("parsed_text")
    dimensions = payload.get("dimensions")
    if not isinstance(job, dict) or not isinstance(parsed_text, str):
        raise SkillExecutionError("INVALID_INPUT", "evidence-audit 需要 job(dict)/parsed_text(str)")
    if not isinstance(dimensions, list):
        raise SkillExecutionError("INVALID_INPUT", "evidence-audit 需要 dimensions 数组")
    rubric_dims = rubric_public_dims(ctx.bundle)
    catalog_view, rules_view, _rules = _resume_bundle_inputs(payload, parsed_text, ctx)
    dims_view = [
        {
            "id": str(d.get("id") or ""),
            "status": str(d.get("status") or ""),
            "score": d.get("score"),
            "confidence": d.get("confidence"),
            "gap": str(d.get("gap") or ""),
            "evidence_ids": [str(x) for x in (d.get("evidence_ids") or [])],
        }
        for d in dimensions
        if isinstance(d, dict)
    ]
    job_view = _job_view(job)
    context = {
        "job": job_view,
        "rubric_dims": rubric_dims,
        "dimension_rules": rules_view,
        "dimensions": dims_view,
        "evidence_catalog": catalog_view,
    }
    rendered = _render_prompt("evidence-audit", context, ctx)
    raw, tokens, model = await call_llm_json(
        ctx,
        purpose="evidence_audit",
        system_prompt=rendered.system,
        user_prompt=rendered.user,
        input_data=context,
    )
    if not isinstance(raw, dict) or set(raw.keys()) != _AUDIT_KEYS:
        raise SkillExecutionError(
            "LLM_BAD_SCHEMA", "evidence-audit 必须只输出 supported/confidence/checks/reason/rubric_version", retryable=True
        )
    supported = raw.get("supported")
    if type(supported) is not bool:
        raise SkillExecutionError("LLM_BAD_SCHEMA", "evidence-audit supported 必须是布尔值", retryable=True)
    confidence = raw.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        raise SkillExecutionError("LLM_BAD_SCHEMA", "evidence-audit confidence 必须是 0..1 数值", retryable=True)
    confidence = float(confidence)
    if not (0.0 <= confidence <= 1.0):
        raise SkillExecutionError("LLM_BAD_SCHEMA", "evidence-audit confidence 越界", retryable=True)
    checks = raw.get("checks")
    if (
        not isinstance(checks, list)
        or not checks
        or any(not isinstance(x, str) or not x.strip() for x in checks)
    ):
        raise SkillExecutionError("LLM_BAD_SCHEMA", "evidence-audit checks 必须是非空字符串数组", retryable=True)
    reason = raw.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise SkillExecutionError("LLM_BAD_SCHEMA", "evidence-audit reason 必须是非空字符串", retryable=True)
    rubric_version = raw.get("rubric_version")
    if rubric_version != DIMENSION_RULE_VERSION:
        raise SkillExecutionError(
            "LLM_BAD_SCHEMA", f"evidence-audit rubric_version 不一致: {rubric_version!r}", retryable=True
        )
    verdict = audit_verdict(supported, confidence, band=EVIDENCE_AUDIT_DEFAULT_BAND)
    audit = {
        "supported": supported,
        "confidence": confidence,
        "checks": [str(x)[:200] for x in checks[:20]],
        "reason": reason[:500],
        "rubric_version": rubric_version,
        "verdict": verdict,
        "threshold_band": EVIDENCE_AUDIT_DEFAULT_BAND,
        "thresholds": audit_thresholds(),
        "heuristic": True,
        "threshold_note": AUDIT_THRESHOLD_NOTE,
    }
    return SkillOutcome(
        data={"audit": audit},
        evidence_refs=[],
        tokens=tokens,
        model=model,
        prompt_version=rendered.prompt_version,
        prompt_hash=rendered.prompt_hash,
    )


# --------------------------------------------------------------------------- #
# 4) blue-team-review（最终分差复盘，只出分数）
# --------------------------------------------------------------------------- #
async def _blue_team_review(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
    job = payload.get("job")
    parsed_text = payload.get("parsed_text")
    profile = payload.get("profile")
    initial = payload.get("initial")
    if not isinstance(job, dict) or not isinstance(parsed_text, str) or not isinstance(profile, dict):
        raise SkillExecutionError("INVALID_INPUT", "blue-team-review 需要 job/parsed_text/profile")
    if not isinstance(initial, dict):
        initial = {}
    rubric_dims = rubric_public_dims(ctx.bundle)
    redacted_text = _llm_redacted_view(payload, parsed_text)
    job_view = _job_view(job)
    profile_view = profile_summary(profile)
    rendered = _render_prompt(
        "blue-team-review",
        {
            "job": job_view,
            "rubric_dims": rubric_dims,
            "profile_summary": profile_view,
            "initial_scores": initial,
            "llm_redacted_text": redacted_text,
        },
        ctx,
    )
    input_data = {
        "job": job_view,
        "llm_redacted_text": redacted_text,
        "profile": profile_view,
        "rubric_dims": rubric_dims,
        "initial": initial,
    }
    raw, tokens, model = await call_llm_json(
        ctx,
        purpose="blue_team_review",
        system_prompt=rendered.system,
        user_prompt=rendered.user,
        input_data=input_data,
    )
    scores_raw = raw.get("scores")
    if not isinstance(scores_raw, dict):
        raise SkillExecutionError("LLM_BAD_SCHEMA", "blue-team-review 输出缺少 scores 对象", retryable=True)
    expected = {str(d["id"]) for d in rubric_dims}
    if set(scores_raw) != expected:
        raise SkillExecutionError(
            "LLM_BAD_SCHEMA",
            f"blue-team-review scores 维度不一致：缺少 {sorted(expected - set(scores_raw))}",
            retryable=True,
        )
    scores: dict[str, float | None] = {}
    for dim_id in [str(d["id"]) for d in rubric_dims]:
        v = scores_raw.get(dim_id)
        if v is None:
            scores[dim_id] = None
            continue
        s = _num_score(v)
        if s is None:
            raise SkillExecutionError("LLM_BAD_SCHEMA", f"blue-team-review {dim_id} 分值非法: {v!r}", retryable=True)
        scores[dim_id] = s
    return SkillOutcome(
        data={"scores": scores, "note": _clean_str(raw.get("note"), 300)},
        evidence_refs=[],
        tokens=tokens,
        model=model,
        prompt_version=rendered.prompt_version,
        prompt_hash=rendered.prompt_hash,
    )


# --------------------------------------------------------------------------- #
# 5) question-gen / supplement-questions 出题与补题技能
# --------------------------------------------------------------------------- #
def _sanitize_question_references(
    questions: list[Question], reference_hits: list[dict[str, Any]]
) -> list[Question]:
    """引用白名单：只保留 reference_hits 中真实出现过的 source_question_id / url（防编造引用）。"""
    by_id: dict[str, dict[str, Any]] = {}
    by_url: dict[str, dict[str, Any]] = {}
    for hit in reference_hits:
        rid = str(hit.get("source_question_id") or "").strip()
        url = str(hit.get("source_question_url") or "").strip()
        if rid:
            by_id[rid] = hit
        if url:
            by_url[url] = hit
    out: list[Question] = []
    for q in questions:
        qid = (q.source_question_id or "").strip()
        url = (q.source_question_url or "").strip()
        matched = by_id.get(qid) if qid else None
        if matched is None and url:
            matched = by_url.get(url)
        if matched is None and qid and url:
            matched = None
        if matched is None:
            if qid or url:
                logger.warning("question-gen 丢弃未在 reference_hits 中出现的引用: id=%r url=%r", qid, url)
            q = q.model_copy(update={"source_question_id": None, "source_question_url": None})
        else:
            hit_id = str(matched.get("source_question_id") or "").strip() or None
            hit_url = str(matched.get("source_question_url") or "").strip() or None
            q = q.model_copy(update={"source_question_id": hit_id, "source_question_url": hit_url})
        out.append(q)
    return out


def _question_gen_batch_count(ctx: SkillContext, round_no: int) -> int:
    """A3a：首轮真实 Provider 默认 3 批并行；Mock 默认 1 批保持契约测试稳定；环境变量可强制 1/2/3。"""
    raw = str(os.environ.get("QUESTION_GEN_BATCHES", "") or "").strip()
    if raw in ("1", "2", "3"):
        count = int(raw)
    elif round_no > 0:
        count = 1  # 补题契约保持整卷重出、单次调用
    else:
        mode = getattr(getattr(ctx.provider, "mode", None), "value", getattr(ctx.provider, "mode", ""))
        count = 1 if str(mode).strip().lower() == "mock" else 3
    return count if 1 <= count <= 3 else 1


def _split_quota(quota: dict[str, Any], count: int) -> list[dict[str, int]]:
    """按难度配额精确拆分到 count 批：各批同难度之和严格等于总配额，且尽量让每批题量均衡。"""
    levels = ("基础", "进阶", "挑战")
    out: list[dict[str, int]] = [{lv: 0 for lv in levels} for _ in range(count)]
    cursor = 0
    for lv in levels:
        n = max(0, int(quota.get(lv, 0) or 0))
        for _ in range(n):
            out[cursor % count][lv] += 1
            cursor += 1
    return out


def _split_items(items: list[str], count: int) -> list[list[str]]:
    """把 must-have / gap 列表尽量均衡分配到各批（保持原顺序，不丢项不重复）。"""
    out: list[list[str]] = [[] for _ in range(count)]
    if not items:
        return out
    base, extra = divmod(len(items), count)
    idx = 0
    for i in range(count):
        size = base + (1 if i < extra else 0)
        out[i] = items[idx : idx + size]
        idx += size
    return out


def _parse_question_items(raw: dict[str, Any], reference_hits: list[dict[str, Any]]) -> list[Question]:
    """把 LLM 返回的 questions 数组解析为 Question 列表；schema 错误统一可重试码。"""
    items = raw.get("questions") if isinstance(raw, dict) else None
    if not isinstance(items, list) or not items:
        raise SkillExecutionError("LLM_BAD_SCHEMA", "question-gen 输出缺少非空 questions 数组", retryable=True)
    questions: list[Question] = []
    try:
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("题目元素必须是对象")
            questions.append(Question.model_validate(item))
    except Exception as exc:  # noqa: BLE001 - Pydantic ValidationError → 可重试 schema 错误
        raise SkillExecutionError("LLM_BAD_SCHEMA", f"题目字段不合法: {str(exc)[:240]}", retryable=True) from exc
    return _sanitize_question_references(questions, reference_hits)


async def _question_gen_one_batch(
    ctx: SkillContext,
    *,
    template_name: str,
    render_ctx: dict[str, Any],
    input_data: dict[str, Any],
    purpose: str,
    reference_hits: list[dict[str, Any]],
    max_attempts: int,
) -> tuple[list[Question], int, str, Any, int]:
    """单批出题：仅对本批 schema 失败做有界重试，返回 (题目, tokens 合计, model, rendered, 调用次数)。"""
    total_tokens = 0
    last_err: SkillExecutionError | None = None
    attempts = 0
    for attempt in range(max_attempts):
        attempts += 1
        attempt_ctx = dict(render_ctx)
        if attempt > 0 and last_err is not None:
            prev = list(attempt_ctx.get("previous_errors") or [])
            prev.append(f"第{attempt}次尝试失败：{last_err.message}")
            attempt_ctx["previous_errors"] = prev[-3:]
        rendered = _render_prompt(template_name, attempt_ctx, ctx)
        raw, tokens, model = await call_llm_json(
            ctx,
            purpose=purpose,
            system_prompt=rendered.system,
            user_prompt=rendered.user,
            input_data=input_data,
        )
        total_tokens += int(tokens or 0)
        try:
            return _parse_question_items(raw, reference_hits), total_tokens, model, rendered, attempts
        except SkillExecutionError as exc:
            last_err = exc
            if exc.code != "LLM_BAD_SCHEMA" or not exc.retryable or attempt + 1 >= max_attempts:
                raise
    raise last_err or SkillExecutionError("LLM_BAD_SCHEMA", "question-gen 单批生成失败", retryable=True)


async def _question_gen_batched(
    ctx: SkillContext,
    *,
    job: dict[str, Any],
    round_no: int,
    set_id: str,
    version: int,
    snapshot: dict[str, Any],
    previous_errors: list[str],
    reference_hits: list[dict[str, Any]],
    redacted_text: str,
    min_questions: int,
    quota: dict[str, Any],
    must_have: list[str],
    required_gaps: list[str],
    gap_texts: dict[str, str],
    evidence_ids: list[str],
    rubric_dims: list[dict[str, Any]],
    batch_count: int,
) -> SkillOutcome:
    """A3a：题量/难度/must-have/gap 切 3 批并行；单批 schema 失败只重试该批；任一批失败不产出半成品。"""
    quotas = _split_quota(quota, batch_count)
    mh_parts = _split_items(must_have, batch_count)
    gap_parts = _split_items(required_gaps, batch_count)
    try:
        max_attempts = max(1, min(3, int(os.environ.get("QUESTION_GEN_BATCH_MAX_ATTEMPTS", "2") or 2)))
    except ValueError:
        max_attempts = 2

    async def run_batch(i: int) -> tuple[list[Question], int, str, Any, int]:
        batch_quota = quotas[i]
        batch_min = max(1, sum(batch_quota.values()))
        batch_gaps = gap_parts[i]
        batch_gap_texts = {k: str(v) for k, v in gap_texts.items() if k in set(batch_gaps)}
        # 传给 LLM 的岗位视图只保留本批次 must-have，避免跨批重复命题；合并后仍按完整岗位校验覆盖
        job_batch = {**job, "must_have": list(mh_parts[i])}
        render_ctx: dict[str, Any] = {
            "job": job_batch,
            "rubric_dims": rubric_dims,
            "min_questions": batch_min,
            "difficulty_quota": batch_quota,
            "must_have": mh_parts[i],
            "required_gaps": batch_gaps,
            "gap_texts": batch_gap_texts,
            "evidence_ids": evidence_ids,
            "question_round": round_no,
            "previous_errors": previous_errors,
            "reference_hits": reference_hits,
            "llm_redacted_text": redacted_text,
            "batch_split": True,
            "batch_index": i + 1,
            "batch_total": batch_count,
        }
        input_data = {
            "job": job_batch,
            "llm_redacted_text": redacted_text,
            "required_gaps": batch_gaps,
            "gap_texts": batch_gap_texts,
            "evidence_ids": evidence_ids,
            "difficulty_quota": batch_quota,
            "round": round_no,
            "reference_hits": reference_hits,
            "batch_index": i + 1,
            "batch_total": batch_count,
        }
        return await _question_gen_one_batch(
            ctx,
            template_name="question-gen",
            render_ctx=render_ctx,
            input_data=input_data,
            purpose="draft_questions",
            reference_hits=reference_hits,
            max_attempts=max_attempts,
        )

    # 并发执行全部批次；gather 默认任一异常即抛出，不构造半成品 QuestionSet
    results = await asyncio.gather(*(run_batch(i) for i in range(batch_count)))
    merged: list[Question] = []
    seen_texts: set[str] = set()
    total_tokens = 0
    model = ""
    first_rendered: Any = None
    total_calls = 0
    for questions, tokens, batch_model, rendered, calls in results:
        total_tokens += int(tokens or 0)
        total_calls += int(calls or 0)
        model = batch_model or model
        first_rendered = first_rendered or rendered
        for q in questions:
            key = re.sub(r"\s+", "", q.question.strip())
            if key in seen_texts:
                continue
            seen_texts.add(key)
            merged.append(q)
    # 跨批题号去重：统一重排 q1..qN（题目内容与覆盖引用不变）
    for idx, q in enumerate(merged, start=1):
        q.id = f"q{idx}"
    if not merged:
        raise SkillExecutionError("LLM_BAD_SCHEMA", "question-gen 合并后题目为空", retryable=True)
    coverage = compute_coverage(merged, JobSpec.model_validate(job), required_gaps)
    qs = QuestionSet(
        id=set_id,
        job_id=str(job.get("job_id") or ""),
        version=version,
        status=QuestionSetStatus.DRAFT,
        questions=merged,
        coverage_json=coverage,
        config_snapshot=snapshot,
        prompt_version=first_rendered.prompt_version if first_rendered is not None else "",
        prompt_hash=first_rendered.prompt_hash if first_rendered is not None else "",
        model=model,
        mode=ctx.provider.mode.value,
    )
    qs.hash = compute_question_set_hash(qs)
    ev_refs: list[str] = []
    for q in qs.questions:
        for e in q.evidence_refs:
            if e not in ev_refs:
                ev_refs.append(e)
    logger.info(
        "question-gen batched: batches=%d calls=%d merged=%d tokens=%d",
        batch_count,
        total_calls,
        len(merged),
        total_tokens,
    )
    return SkillOutcome(
        data={"question_set": qs.model_dump(mode="json", by_alias=True), "coverage": coverage},
        evidence_refs=ev_refs,
        tokens=total_tokens,
        model=model,
        prompt_version=first_rendered.prompt_version if first_rendered is not None else "",
        prompt_hash=first_rendered.prompt_hash if first_rendered is not None else "",
    )


async def _question_gen(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
    job = payload.get("job")
    parsed_text = payload.get("parsed_text")
    if not isinstance(job, dict) or not isinstance(parsed_text, str) or not parsed_text.strip():
        raise SkillExecutionError("INVALID_INPUT", "question-gen 需要 job(dict)/parsed_text(str)")
    round_no = int(payload.get("question_round") or 0)
    if round_no < 0:
        raise SkillExecutionError("INVALID_INPUT", "question_round 不能为负")
    required_gaps = [str(g) for g in (payload.get("required_gaps") or [])]
    gap_texts = {str(k): str(v) for k, v in (payload.get("gap_texts") or {}).items()}
    evidence_ids = [str(e) for e in (payload.get("evidence_ids") or []) if str(e).strip()]
    quota = dict(ctx.bundle.questions.get("difficulty_quota") or {})
    set_id = _clean_str(payload.get("set_id"), 120) or f"qs:{job.get('job_id', 'job')}:v1"
    version = int(payload.get("set_version") or 1)
    snapshot = dict(payload.get("config_snapshot") or {})
    previous_errors = [str(e) for e in (payload.get("previous_errors") or [])]
    reference_hits = [
        dict(r) for r in (payload.get("reference_hits") or []) if isinstance(r, dict)
    ]
    # F-07：补题轮携带上一轮题单题目（整份重出、避免重复）；首轮不携带任何旧题单。
    previous_questions: list[dict[str, Any]] = []
    if round_no > 0:
        previous_questions = [
            {
                "id": q.get("id"),
                "question": q.get("question"),
                "category": q.get("category"),
                "difficulty": q.get("difficulty"),
                "target_gaps": list(q.get("target_gaps") or []),
            }
            for q in (payload.get("previous_questions") or [])
            if isinstance(q, dict) and str(q.get("question") or "").strip()
        ]

    redacted_text = _llm_redacted_view(payload, parsed_text)
    min_questions = int(ctx.bundle.questions.get("min_questions", 10))
    must_have = [str(m) for m in (job.get("must_have") or []) if str(m).strip()]
    batch_count = _question_gen_batch_count(ctx, round_no)
    if batch_count > 1:
        quota_total = sum(max(0, int(quota.get(k, 0) or 0)) for k in ("基础", "进阶", "挑战"))
        if quota_total >= batch_count:
            return await _question_gen_batched(
                ctx,
                job=job,
                round_no=round_no,
                set_id=set_id,
                version=version,
                snapshot=snapshot,
                previous_errors=previous_errors,
                reference_hits=reference_hits,
                redacted_text=redacted_text,
                min_questions=min_questions,
                quota=quota,
                must_have=must_have,
                required_gaps=required_gaps,
                gap_texts=gap_texts,
                evidence_ids=evidence_ids,
                rubric_dims=rubric_public_dims(ctx.bundle),
                batch_count=batch_count,
            )
    template_name = "question-gen" if round_no == 0 else "question-supplement"
    render_ctx: dict[str, Any] = {
        "job": job,
        "rubric_dims": rubric_public_dims(ctx.bundle),
        "min_questions": min_questions,
        "difficulty_quota": quota,
        "must_have": must_have,
        "required_gaps": required_gaps,
        "gap_texts": gap_texts,
        "evidence_ids": evidence_ids,
        "question_round": round_no,
        "previous_errors": previous_errors,
        "reference_hits": reference_hits,
        "llm_redacted_text": redacted_text,
        "batch_split": False,
    }
    if round_no > 0:
        render_ctx["previous_questions"] = previous_questions
    rendered = _render_prompt(template_name, render_ctx, ctx)
    input_data = {
        "job": job,
        "llm_redacted_text": redacted_text,
        "required_gaps": required_gaps,
        "gap_texts": gap_texts,
        "evidence_ids": evidence_ids,
        "difficulty_quota": quota,
        "round": round_no,
        "reference_hits": reference_hits,
    }
    if round_no > 0:
        input_data["previous_questions"] = previous_questions
    purpose = "draft_questions" if round_no == 0 else "supplement_questions"
    raw, tokens, model = await call_llm_json(
        ctx,
        purpose=purpose,
        system_prompt=rendered.system,
        user_prompt=rendered.user,
        input_data=input_data,
    )
    questions = _parse_question_items(raw, reference_hits)
    coverage = compute_coverage(questions, JobSpec.model_validate(job), required_gaps)
    qs = QuestionSet(
        id=set_id,
        job_id=str(job.get("job_id") or ""),
        version=version,
        status=QuestionSetStatus.DRAFT,
        questions=questions,
        coverage_json=coverage,
        config_snapshot=snapshot,
        prompt_version=rendered.prompt_version,
        prompt_hash=rendered.prompt_hash,
        model=model,
        mode=ctx.provider.mode.value,
    )
    qs.hash = compute_question_set_hash(qs)
    ev_refs: list[str] = []
    for q in qs.questions:
        for e in q.evidence_refs:
            if e not in ev_refs:
                ev_refs.append(e)
    return SkillOutcome(
        data={"question_set": qs.model_dump(mode="json", by_alias=True), "coverage": coverage},
        evidence_refs=ev_refs,
        tokens=tokens,
        model=model,
        prompt_version=rendered.prompt_version,
        prompt_hash=rendered.prompt_hash,
    )


# --------------------------------------------------------------------------- #
# 注册
# --------------------------------------------------------------------------- #
def manifest_to_spec(manifest: SkillManifest, handler: SkillHandler) -> SkillSpec:
    """把 manifest.json 转为注册用的 SkillSpec（单一真源：注册字段与 schema 全部来自 manifest）。"""
    return SkillSpec(
        name=manifest.name,
        version=manifest.version,
        description=manifest.description,
        handler=handler,
        prompt_version=manifest.prompt_version,
        deterministic=manifest.deterministic,
        scenario=manifest.scenario,
        input_schema=manifest.input_schema,
        output_schema=manifest.output_schema,
        asset_sha256=manifest.asset_sha256,
        max_tokens=manifest.max_tokens,
    )


def register_scenario1_skills(registry: SkillRegistry, manifests_dir: Any = None) -> SkillRegistry:
    """从 `app/skills/manifests/*/manifest.json` 加载并注册场景一 skill（禁止硬编码第二份注册表）。

    fail-closed：manifest 非法 / 目录名不符 / 重复 name / handler 缺失或不可调用 / scenario 不符 → ManifestError。
    """
    directory = default_manifest_dir() if manifests_dir is None else manifests_dir
    manifests = load_manifests_dir(directory)
    module_globals = globals()
    for manifest in manifests:
        if manifest.scenario != "scenario1":
            raise ManifestError(
                "MANIFEST_SCENARIO_MISMATCH",
                f"{manifest.name}: scenario={manifest.scenario!r} 不属于场景一注册入口",
            )
        handler = module_globals.get(manifest.handler)
        if handler is None or not callable(handler):
            raise ManifestError(
                "MANIFEST_HANDLER_MISSING",
                f"{manifest.name}: handler {manifest.handler!r} 在 scenario1 模块中不存在或不可调用",
            )
        registry.register(manifest_to_spec(manifest, handler))
    return registry
