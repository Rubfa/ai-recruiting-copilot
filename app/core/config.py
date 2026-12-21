"""配置资产加载与校验（YAML 仅作配置资产，不描述流程；ADR-001）。

Q1–Q5 未拍板项集中在 config/ 下的 YAML，标注「待拍板默认值」；
运行开始冻结 ConfigSnapshot（versions + bundle_hash），只读。

P0-G2 口径：
- 缺失必需配置 → ConfigNotFound（fail-closed，不取默认值）；
- 非法 YAML（语法错/重复 key/空文件/仅注释/null）→ ConfigError，含文件名/key；
- schema 校验覆盖：权重 Decimal 精确合计 100（拒绝字符串/负权重/非有限值）、
  阈值严格递减、追问硬上限 ≤2、persona_scope=compose_reply_only、内部引用完整；
- settings 及任何配置夹带密钥类字段 → 拒绝且不回显原值；
- 读到的配置对象递归只读（FrozenDict / tuple / frozen dataclass）。
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

from app.core.immutable import deep_freeze
from app.core.llm_budget import LLMConfigError, load_manifest_max_tokens, validate_llm_purposes
from app.core.redaction import find_secret_fields, redact_text
from app.domain.models import ConfigSnapshot

DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"

CONFIG_FILES = (
    "settings.yaml",
    "rubrics/match_11d.yaml",
    "questions.yaml",
    "interview.yaml",
    # 简历证据 v2：taxonomy 作为配置第 5 项进入配置真源/冻结快照/bundle_hash
    "rubrics/resume_taxonomy.yaml",
)

EXPECTED_DIMENSION_COUNT = 11
EXPECTED_WEIGHT_TOTAL = Decimal(100)
MAX_FOLLOW_UP_PER_QUESTION = 2
MAX_SUPPLEMENT_ROUNDS = 2

# 简历 taxonomy 冻结契约（与 config/rubrics/resume_taxonomy.yaml / plan-002 §3.2、§4 对齐）
RESUME_TAXONOMY_SCHEMA_VERSION = "resume-taxonomy-v1"
EXPECTED_RESUME_CATEGORY_IDS = (
    "basic_info",
    "education",
    "work_experience",
    "project_experience",
    "skills",
    "open_source",
    "publications_patents",
    "awards_certifications",
    "self_evaluation",
)
EXPECTED_RESUME_TEMPLATE_SLOTS = (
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
    "extra_sections",
)
# 标题前导编号归一化规则（仅在 taxonomy 的 strip_leading_numbering=true 时启用）：
# 覆盖「一、」「（一）」「1.」「01 」「第 2 章」等常见简历标题编号。
_RESUME_TITLE_NUMBER_PREFIXES = (
    re.compile(r"^[（(]\s*(?:\d+(?:\.\d+)*|[一二三四五六七八九十百零〇]+)\s*[)）]\s*"),
    re.compile(r"^第\s*(?:\d+(?:\.\d+)*|[一二三四五六七八九十百零〇]+)\s*[章节部分篇]\s*[、.．:：-]?\s*"),
    re.compile(r"^(?:\d+(?:\.\d+)*|[一二三四五六七八九十百零〇]+)\s*[、.．:：)）]\s*"),
    re.compile(r"^[一二三四五六七八九十百零〇]+\s+"),
    re.compile(r"^\d{1,3}\s+"),
)


class ConfigError(ValueError):
    """配置缺失 / schema 非法 / 权重合计不为 100 / 含密钥字段。"""


class ConfigNotFound(ConfigError):
    """必需配置缺失：fail-closed，不取默认值，不返回空对象。"""


@dataclass(frozen=True)
class ConfigBundle:
    root: Path
    settings: dict[str, Any]
    rubric: dict[str, Any]
    questions: dict[str, Any]
    interview: dict[str, Any]
    raw_sha256: dict[str, str]
    snapshot: ConfigSnapshot
    # 简历证据 v2：章节 taxonomy（配置第 5 项）
    taxonomy: dict[str, Any] = None  # type: ignore[assignment]

    def version_of(self, name: str) -> str:
        return str(self.snapshot.versions.get(name, ""))


# --------------------------------------------------------------------------- #
# 严格 YAML 解析
# --------------------------------------------------------------------------- #
class _StrictLoader(yaml.SafeLoader):
    """SafeLoader + 重复 key 检测。只允许 YAML 核心 tag。"""


def _construct_mapping(loader: _StrictLoader, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
    loader.flatten_mapping(node)
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ConfigError(f"YAML 重复 key: {key!r}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_StrictLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping
)


def _parse_yaml(text: str, rel: str) -> dict[str, Any]:
    if not text.strip():
        raise ConfigError(f"{rel} 不能为空文件")
    try:
        obj = yaml.load(text, Loader=_StrictLoader)  # noqa: S506 - SafeLoader 子类
    except ConfigError as exc:
        raise ConfigError(f"{rel} {exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"{rel} YAML 解析失败: {redact_text(str(exc), 300)}") from exc
    if obj is None:
        raise ConfigError(f"{rel} 解析为空（空文件 / 仅注释 / 仅 null 不允许）")
    if not isinstance(obj, dict):
        raise ConfigError(f"{rel} 顶层必须是 mapping")
    return obj


# --------------------------------------------------------------------------- #
# 数值校验工具
# --------------------------------------------------------------------------- #
def _require_version(rel: str, cfg: dict[str, Any]) -> None:
    version = cfg.get("version")
    if not isinstance(version, str) or not version.strip():
        raise ConfigError(f"{rel} 缺少必填字段 version")


def _decimal(value: Any, field: str) -> Decimal:
    """严格数值：拒绝 bool / str / None / NaN / Infinity。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{field} 必须为数值（当前类型 {type(value).__name__}）")
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ConfigError(f"{field} 不是合法数值") from exc
    if not dec.is_finite():
        raise ConfigError(f"{field} 必须为有限数值")
    return dec


def _require_int(value: Any, field: str, *, minimum: int | None = None, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{field} 必须为整数")
    if minimum is not None and value < minimum:
        raise ConfigError(f"{field} 必须 >= {minimum}（当前 {value}）")
    if maximum is not None and value > maximum:
        raise ConfigError(f"{field} 必须 <= {maximum}（当前 {value}）")
    return value


def _require_mapping(cfg: dict[str, Any], key: str, rel: str) -> dict[str, Any]:
    value = cfg.get(key)
    if not isinstance(value, dict):
        raise ConfigError(f"{rel} 缺少必填 mapping 字段 {key}")
    return value


def _check_unique_str_list(value: Any, field: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise ConfigError(f"{field} 必须为非空字符串数组")
    if any(not isinstance(v, str) or not v.strip() for v in value):
        raise ConfigError(f"{field} 每项必须为非空字符串")
    if len(value) != len(set(value)):
        raise ConfigError(f"{field} 不能有重复项")
    return value


# --------------------------------------------------------------------------- #
# 密钥字段检查（P0-G2-5 / CFG-10）
# --------------------------------------------------------------------------- #
def validate_no_secret_fields(cfg: dict[str, Any], source: str) -> None:
    """配置资产禁止任何密钥类字段（大小写混合、嵌套 dict 同样命中）。"""
    paths = find_secret_fields(cfg)
    if paths:
        joined = ", ".join(paths[:8])
        raise ConfigError(
            f"{source} 含密钥类字段 {joined}：密钥只允许来自 .env，配置资产禁止落库/入快照"
        )


# --------------------------------------------------------------------------- #
# 各配置 schema 校验
# --------------------------------------------------------------------------- #
def validate_rubric(rubric: dict[str, Any]) -> None:
    _require_version("rubrics/match_11d.yaml", rubric)
    dims = rubric.get("dimensions")
    if not isinstance(dims, list) or not dims:
        raise ConfigError("match_11d.yaml 缺少 dimensions")
    if len(dims) != EXPECTED_DIMENSION_COUNT:
        raise ConfigError(
            f"match_11d.yaml dimensions 必须为 {EXPECTED_DIMENSION_COUNT} 维，当前为 {len(dims)}"
        )
    ids: list[str] = []
    for d in dims:
        if not isinstance(d, dict):
            raise ConfigError("dimensions 每项必须为 mapping")
        for key in ("id", "name", "weight", "core", "anchors"):
            if key not in d:
                raise ConfigError(f"dimension {d.get('id')} 缺少字段 {key}")
        dim_id = d["id"]
        if not isinstance(dim_id, str) or not dim_id.strip():
            raise ConfigError("dimension id 必须为非空字符串")
        ids.append(dim_id)
        if not isinstance(d["name"], str) or not d["name"].strip():
            raise ConfigError(f"dimension {dim_id} name 必须为非空字符串")
        if not isinstance(d["core"], bool):
            raise ConfigError(f"dimension {dim_id} core 必须为布尔值")
        weight = _decimal(d["weight"], f"dimension {dim_id} weight")
        if weight < 0:
            raise ConfigError(f"dimension {dim_id} weight 不能为负（当前 {d['weight']}）")
        if weight > EXPECTED_WEIGHT_TOTAL:
            raise ConfigError(
                f"dimension {dim_id} weight 不能超过 {EXPECTED_WEIGHT_TOTAL}（当前 {d['weight']}）"
            )
        anchors = d.get("anchors") or {}
        if not isinstance(anchors, dict):
            raise ConfigError(f"dimension {dim_id} anchors 必须为 mapping")
        if not all(str(k) in anchors and str(anchors[str(k)]).strip() for k in ("5", "3", "1")):
            raise ConfigError(f"dimension {dim_id} 缺少 5/3/1 锚点")
    if len(ids) != len(set(ids)):
        raise ConfigError("dimensions id 重复")
    # Decimal 精确求和：99.999 / 100.001 / 浮点误差一律拒绝
    total = sum((_decimal(d["weight"], f"dimension {d['id']} weight") for d in dims), Decimal(0))
    if total != EXPECTED_WEIGHT_TOTAL:
        raise ConfigError(f"11 维权重合计必须为 100，当前为 {total}")

    scale = rubric.get("scale")
    if scale is not None:
        if not isinstance(scale, dict):
            raise ConfigError("match_11d.yaml scale 必须为 mapping")
        lo = _decimal(scale.get("min", 0), "scale.min")
        hi = _decimal(scale.get("max", 10), "scale.max")
        if not (lo < hi):
            raise ConfigError("scale.min 必须小于 scale.max")

    thresholds = rubric.get("thresholds") or {}
    if not isinstance(thresholds, dict):
        raise ConfigError("thresholds 必须为 mapping")
    for key in ("strong_recommend", "recommend", "hold"):
        if key not in thresholds:
            raise ConfigError(f"thresholds 缺少 {key}")
    strong = _decimal(thresholds["strong_recommend"], "thresholds.strong_recommend")
    rec = _decimal(thresholds["recommend"], "thresholds.recommend")
    hold = _decimal(thresholds["hold"], "thresholds.hold")
    if not (strong > rec > hold > 0):
        raise ConfigError("thresholds 必须严格递减且为正")
    if strong > EXPECTED_WEIGHT_TOTAL:
        raise ConfigError("thresholds.strong_recommend 不能超过 100")

    edu = rubric.get("education_bonus") or {}
    if not isinstance(edu, dict):
        raise ConfigError("education_bonus 必须为 mapping")
    for key in ("master", "doctorate"):
        if key not in edu:
            raise ConfigError(f"education_bonus 缺少 {key}")
        bonus = _decimal(edu[key], f"education_bonus.{key}")
        if bonus < 0:
            raise ConfigError(f"education_bonus.{key} 不能为负")

    reflection = rubric.get("reflection")
    if reflection is not None:
        if not isinstance(reflection, dict):
            raise ConfigError("match_11d.yaml reflection 必须为 mapping")
        mean_trigger = _decimal(
            reflection.get("mean_gap_trigger", 1.5), "reflection.mean_gap_trigger"
        )
        dim_trigger = _decimal(
            reflection.get("dim_gap_trigger", 2), "reflection.dim_gap_trigger"
        )
        if mean_trigger <= 0 or dim_trigger <= 0:
            raise ConfigError("reflection 触发阈值必须为正")
        _require_int(
            reflection.get("max_visits", 1), "reflection.max_visits", minimum=0
        )
    evidence_cfg = rubric.get("evidence")
    if evidence_cfg is not None:
        if not isinstance(evidence_cfg, dict):
            raise ConfigError("match_11d.yaml evidence 必须为 mapping")
        _require_int(
            evidence_cfg.get("repair_attempts", 1),
            "evidence.repair_attempts",
            minimum=0,
            maximum=2,
        )
        if "optional_missing_score" in evidence_cfg:
            score = _decimal(evidence_cfg["optional_missing_score"], "evidence.optional_missing_score")
            if score != 0:
                raise ConfigError("evidence.optional_missing_score 必须为 0（可选维无证据只能 0 分）")


def validate_questions_config(
    cfg: dict[str, Any], rubric: dict[str, Any] | None = None
) -> None:
    _require_version("questions.yaml", cfg)
    min_questions = _require_int(cfg.get("min_questions"), "questions.min_questions", minimum=1)
    quota = cfg.get("difficulty_quota") or {}
    if not isinstance(quota, dict):
        raise ConfigError("questions.yaml difficulty_quota 必须为 mapping")
    quota_total = 0
    for k in ("基础", "进阶", "挑战"):
        if k not in quota:
            raise ConfigError(f"difficulty_quota 缺少 {k}")
        quota_total += _require_int(quota[k], f"difficulty_quota.{k}", minimum=0)
    if quota_total < min_questions:
        raise ConfigError("difficulty_quota 合计小于 min_questions")
    if "require_all_difficulties" in cfg and not isinstance(cfg["require_all_difficulties"], bool):
        raise ConfigError("questions.require_all_difficulties 必须为布尔值")
    rounds_max = _require_int(
        cfg.get("supplement_rounds_max", 0),
        "questions.supplement_rounds_max",
        minimum=0,
    )
    if rounds_max > MAX_SUPPLEMENT_ROUNDS:
        raise ConfigError("supplement_rounds_max 不得超过 2（有界回退）")
    dedupe = cfg.get("dedupe") or {}
    if not isinstance(dedupe, dict):
        raise ConfigError("questions.yaml dedupe 必须为 mapping")
    jaccard = _decimal(dedupe.get("jaccard_threshold", 0), "dedupe.jaccard_threshold")
    if jaccard <= 0 or jaccard > 1:
        raise ConfigError("dedupe.jaccard_threshold 必须 > 0 且 <= 1")
    if "reference_similarity_threshold" in dedupe:
        ref = _decimal(
            dedupe["reference_similarity_threshold"], "dedupe.reference_similarity_threshold"
        )
        if ref <= 0 or ref > 1:
            raise ConfigError("dedupe.reference_similarity_threshold 必须 > 0 且 <= 1")
    fu_min = _require_int(cfg.get("follow_ups_min", 1), "questions.follow_ups_min", minimum=1)
    fu_max = _require_int(cfg.get("follow_ups_max", fu_min), "questions.follow_ups_max", minimum=1)
    if fu_min > fu_max:
        raise ConfigError("questions.follow_ups_min 不能大于 follow_ups_max")
    versioning = cfg.get("versioning")
    if versioning is not None:
        if not isinstance(versioning, dict):
            raise ConfigError("questions.yaml versioning 必须为 mapping")
        _require_int(versioning.get("initial", 1), "versioning.initial", minimum=1)
        if "immutable_after_lock" in versioning and not isinstance(
            versioning["immutable_after_lock"], bool
        ):
            raise ConfigError("versioning.immutable_after_lock 必须为布尔值")
    if "optional_dimensions" in cfg:
        raw = cfg["optional_dimensions"]
        if not isinstance(raw, list) or any(not isinstance(v, str) or not v.strip() for v in raw):
            raise ConfigError("questions.optional_dimensions 必须为字符串数组")
        if len(raw) != len(set(raw)):
            raise ConfigError("questions.optional_dimensions 不能有重复项")
        if rubric is not None:
            non_core = {
                d["id"]
                for d in rubric.get("dimensions", [])
                if isinstance(d, dict) and d.get("core") is False
            }
            unknown = [v for v in raw if v not in non_core]
            if unknown:
                raise ConfigError(
                    f"questions.optional_dimensions 引用了非可选维度: {', '.join(unknown)}"
                )


def validate_interview_config(cfg: dict[str, Any]) -> None:
    _require_version("interview.yaml", cfg)
    actions = cfg.get("actions") or []
    if not isinstance(actions, list) or not actions:
        raise ConfigError("interview.yaml actions 不能为空")
    if any(not isinstance(a, str) or not a.strip() for a in actions):
        raise ConfigError("interview.yaml actions 每项必须为非空字符串")
    if len(actions) != len(set(actions)):
        raise ConfigError("interview.yaml actions 不能有重复项")
    hard_cap = MAX_FOLLOW_UP_PER_QUESTION  # 代码硬上限：单题追问默认 <=2，可由配置在 1–2 内收紧
    fu = _require_int(
        cfg.get("follow_up_per_question_max", hard_cap),
        "interview.follow_up_per_question_max",
        minimum=0,
    )
    if fu > hard_cap:
        raise ConfigError(f"follow_up_per_question_max 必须在 0–{hard_cap} 内（代码硬上限）")
    _require_int(cfg.get("total_turns_max", 0), "interview.total_turns_max", minimum=1)
    if cfg.get("persona_scope") != "compose_reply_only":
        raise ConfigError("persona_scope 必须为 compose_reply_only（人设选项 A）")
    if "follow_up_actions" in cfg:
        fu_actions = cfg["follow_up_actions"]
        if not isinstance(fu_actions, list) or not fu_actions:
            raise ConfigError("interview.follow_up_actions 必须为非空字符串数组")
        unknown = [a for a in fu_actions if a not in actions]
        if unknown:
            raise ConfigError(
                f"interview.follow_up_actions 引用了未在 actions 白名单中的动作: {', '.join(map(str, unknown))}"
            )
        if len(fu_actions) != len(set(fu_actions)):
            raise ConfigError("interview.follow_up_actions 不能有重复项")
    if "personas_whitelist" in cfg:
        _check_unique_str_list(cfg["personas_whitelist"], "interview.personas_whitelist")
    if "phases" in cfg:
        _check_unique_str_list(cfg["phases"], "interview.phases")
    if "hr_decide_options" in cfg:
        opts = _check_unique_str_list(cfg["hr_decide_options"], "interview.hr_decide_options")
        if len(opts) != 3:
            raise ConfigError("interview.hr_decide_options 必须恰为 3 个选项（通过/待定/淘汰）")
    if "uncovered_dimension_label" in cfg and (
        not isinstance(cfg["uncovered_dimension_label"], str)
        or not cfg["uncovered_dimension_label"].strip()
    ):
        raise ConfigError("interview.uncovered_dimension_label 必须为非空字符串")
    memory = cfg.get("memory")
    if memory is not None:
        if not isinstance(memory, dict):
            raise ConfigError("interview.yaml memory 必须为 mapping")
        _require_int(
            memory.get("recent_turns_window", 6),
            "memory.recent_turns_window",
            minimum=1,
        )
        if "rolling_summary_enabled" in memory and not isinstance(
            memory["rolling_summary_enabled"], bool
        ):
            raise ConfigError("memory.rolling_summary_enabled 必须为布尔值")


def validate_settings_config(cfg: dict[str, Any]) -> None:
    _require_version("settings.yaml", cfg)
    llm = _require_mapping(cfg, "llm", "settings.yaml")
    mode = llm.get("mode")
    if mode not in ("mock", "real"):
        raise ConfigError("settings.llm.mode 必须为 mock 或 real")
    timeout = _decimal(llm.get("timeout_seconds", 60), "llm.timeout_seconds")
    if timeout <= 0:
        raise ConfigError("llm.timeout_seconds 必须 > 0")
    _require_int(llm.get("max_retries", 0), "llm.max_retries", minimum=0)
    _require_int(
        llm.get("json_repair_max", 0), "llm.json_repair_max", minimum=0, maximum=2
    )
    # A1：per-purpose 预算配置（非密钥）；显式 max_tokens 超过 manifest 上限时 fail-closed
    try:
        validate_llm_purposes(
            llm.get("purposes"),
            manifest_limits=load_manifest_max_tokens(),
            prefix="llm.purposes",
        )
    except LLMConfigError as exc:
        raise ConfigError(str(exc)) from exc
    storage = _require_mapping(cfg, "storage", "settings.yaml")
    for key in ("business_db", "checkpoints_db", "local_objects"):
        val = storage.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ConfigError(f"storage.{key} 必须为非空字符串")
    _require_int(
        storage.get("sqlite_busy_timeout_ms", 5000),
        "storage.sqlite_busy_timeout_ms",
        minimum=1,
    )
    if "wal" in storage and not isinstance(storage["wal"], bool):
        raise ConfigError("storage.wal 必须为布尔值")
    cache = _require_mapping(cfg, "cache", "settings.yaml")
    _require_int(cache.get("l1_max_items", 2048), "cache.l1_max_items", minimum=1)
    l2 = cache.get("l2")
    if not isinstance(l2, dict):
        raise ConfigError("settings.yaml 缺少必填 mapping 字段 cache.l2")
    backend = l2.get("backend")
    if backend not in ("null", "redis"):
        raise ConfigError("cache.l2.backend 必须为 null 或 redis")
    if not isinstance(l2.get("enabled", False), bool):
        raise ConfigError("cache.l2.enabled 必须为布尔值")
    if l2.get("enabled") and backend != "redis":
        raise ConfigError("cache.l2.enabled=true 时 cache.l2.backend 必须为 redis")
    l3 = cache.get("l3")
    if not isinstance(l3, dict) or l3.get("backend") != "sqlite":
        raise ConfigError("cache.l3.backend 必须为 sqlite（L3 唯一权威）")
    mock = _require_mapping(cfg, "mock", "settings.yaml")
    if mock.get("allow_real_fallback") is not False:
        raise ConfigError("mock.allow_real_fallback 必须为 false（无 Key 不得回退真实 LLM）")
    if "skills" in cfg:
        skills = cfg["skills"]
        if not isinstance(skills, dict):
            raise ConfigError("settings.skills 必须为 mapping")
        for group, names in skills.items():
            if not isinstance(names, list) or any(
                not isinstance(n, str) or not n.strip() for n in names
            ):
                raise ConfigError(f"skills.{group} 必须为非空字符串数组")
    rag = cfg.get("rag")
    if rag is not None:
        if not isinstance(rag, dict):
            raise ConfigError("settings.rag 必须为 mapping")
        weights = rag.get("weights")
        if not isinstance(weights, dict):
            raise ConfigError("settings.yaml 缺少必填 mapping 字段 rag.weights")
        dense = _decimal(weights.get("dense", 0.5), "rag.weights.dense")
        sparse = _decimal(weights.get("sparse", 0.5), "rag.weights.sparse")
        if dense < 0 or sparse < 0 or dense > 1 or sparse > 1:
            raise ConfigError("rag.weights 每项必须在 0–1 内")
        if dense + sparse <= 0:
            raise ConfigError("rag.weights 合计必须 > 0")
        cliff = rag.get("cliff")
        if not isinstance(cliff, dict):
            raise ConfigError("settings.yaml 缺少必填 mapping 字段 rag.cliff")
        abs_gap = _decimal(cliff.get("abs_gap", 0.5), "rag.cliff.abs_gap")
        rel_gap = _decimal(cliff.get("rel_gap", 0.25), "rag.cliff.rel_gap")
        if abs_gap <= 0 or rel_gap <= 0 or rel_gap > 1:
            raise ConfigError("rag.cliff.abs_gap 必须 > 0 且 rel_gap 在 (0, 1] 内")
        min_k = _require_int(cliff.get("min_top_k", 3), "rag.cliff.min_top_k", minimum=1)
        max_k = _require_int(cliff.get("max_top_k", 10), "rag.cliff.max_top_k", minimum=1)
        if max_k < min_k:
            raise ConfigError("rag.cliff.max_top_k 不能小于 min_top_k")
        _require_int(rag.get("rrf_k", 60), "rag.rrf_k", minimum=1)


# --------------------------------------------------------------------------- #
# 简历 taxonomy 校验与标题归一化（配置第 5 项，plan-002 §3.2 / §4）
# --------------------------------------------------------------------------- #
_RESUME_VALID_UNICODE_FORMS = frozenset({"NFC", "NFKC", "NFD", "NFKD"})
# taxonomy 顶层字段白名单：拼错的字段（如 section_rule/title_normalisation）不得静默忽略
_RESUME_TAXONOMY_TOP_KEYS = frozenset(
    {
        "version",
        "schema_version",
        "section_rules",
        "title_normalization",
        "extra_sections",
        "slot_fields",
        "categories",
        "evidence_dimensions",
    }
)


def normalize_resume_title(title: str, taxonomy: dict[str, Any]) -> str:
    """按 taxonomy.title_normalization 归一化简历章节标题（单一真源规则）。

    归一化仅用于标题匹配/别名冲突校验，不改动原文；原文切片始终按原始偏移。
    """
    if not isinstance(title, str):
        raise ConfigError("简历章节标题必须为字符串")
    if not isinstance(taxonomy, dict):
        raise ConfigError("resume_taxonomy.yaml 必须为 mapping")
    rules = taxonomy.get("title_normalization")
    if not isinstance(rules, dict):
        raise ConfigError("resume_taxonomy.yaml 缺少 title_normalization")
    form = rules.get("unicode_form")
    if not isinstance(form, str) or form not in _RESUME_VALID_UNICODE_FORMS:
        raise ConfigError(f"resume_taxonomy.yaml title_normalization.unicode_form 非法: {form!r}")
    text = unicodedata.normalize(form, title).strip()
    if rules.get("strip_leading_numbering", True) is True:
        # 循环剥离可叠加的编号前缀（如「一、」「（1）」「第1章」相邻出现时逐层处理）
        changed = True
        while changed:
            changed = False
            for pattern in _RESUME_TITLE_NUMBER_PREFIXES:
                new_text = pattern.sub("", text, count=1).strip()
                if new_text != text:
                    text = new_text
                    changed = True
                    break
    trim_chars = str(rules.get("trim_chars") or "")
    if trim_chars:
        text = text.strip(trim_chars).strip()
    if rules.get("lowercase", True) is True:
        text = text.casefold()
    if rules.get("remove_whitespace", True) is True:
        text = re.sub(r"\s+", "", text)
    return text


def _resume_levels(value: Any, field: str) -> list[int]:
    if not isinstance(value, list) or not value:
        raise ConfigError(f"{field} 必须为非空整数数组")
    levels: list[int] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int) or item < 1 or item > 6:
            raise ConfigError(f"{field} 每项必须为 1..6 的整数（当前 {item!r}）")
        levels.append(item)
    if len(levels) != len(set(levels)):
        raise ConfigError(f"{field} 不能有重复项")
    return levels


def _resume_optional_str_list(value: Any, field: str) -> list[str]:
    if not isinstance(value, list):
        raise ConfigError(f"{field} 必须为字符串数组")
    if any(not isinstance(v, str) or not v.strip() for v in value):
        raise ConfigError(f"{field} 每项必须为非空字符串")
    if len(value) != len(set(value)):
        raise ConfigError(f"{field} 不能有重复项")
    return value


def validate_resume_taxonomy(
    cfg: dict[str, Any], *, rel: str = "rubrics/resume_taxonomy.yaml"
) -> None:
    """校验简历 taxonomy（缺键/类型错误/别名冲突/槽位缺失均 fail-closed）。"""
    if not isinstance(cfg, dict):
        raise ConfigError(f"{rel} 必须为 mapping")
    unknown_top_keys = sorted(set(cfg) - _RESUME_TAXONOMY_TOP_KEYS)
    if unknown_top_keys:
        raise ConfigError(f"{rel} 存在未知顶层字段（fail-closed）: {unknown_top_keys}")
    _require_version(rel, cfg)
    if cfg.get("schema_version") != RESUME_TAXONOMY_SCHEMA_VERSION:
        raise ConfigError(
            f"{rel} schema_version 必须为 {RESUME_TAXONOMY_SCHEMA_VERSION!r}（当前 {cfg.get('schema_version')!r}）"
        )

    section_rules = _require_mapping(cfg, "section_rules", rel)
    heading_levels = _resume_levels(
        section_rules.get("heading_levels"), f"{rel} section_rules.heading_levels"
    )
    subheading_levels = _resume_levels(
        section_rules.get("subheading_levels"), f"{rel} section_rules.subheading_levels"
    )
    if set(heading_levels) & set(subheading_levels):
        raise ConfigError(f"{rel} section_rules.heading_levels 与 subheading_levels 不能重叠")
    _check_unique_str_list(
        section_rules.get("ignore_titles"), f"{rel} section_rules.ignore_titles"
    )
    fallback_label = section_rules.get("fallback_label")
    if not isinstance(fallback_label, str) or not fallback_label.strip():
        raise ConfigError(f"{rel} section_rules.fallback_label 必须为非空字符串")
    if "fallback_category" not in section_rules or section_rules.get("fallback_category") is not None:
        raise ConfigError(f"{rel} section_rules.fallback_category 必须显式为 null")

    title_norm = _require_mapping(cfg, "title_normalization", rel)
    unicode_form = title_norm.get("unicode_form")
    if not isinstance(unicode_form, str) or unicode_form not in _RESUME_VALID_UNICODE_FORMS:
        raise ConfigError(f"{rel} title_normalization.unicode_form 非法: {unicode_form!r}")
    for bool_key in ("strip_leading_numbering", "lowercase", "remove_whitespace"):
        if not isinstance(title_norm.get(bool_key), bool):
            raise ConfigError(f"{rel} title_normalization.{bool_key} 必须为布尔值")
    if not isinstance(title_norm.get("trim_chars"), str):
        raise ConfigError(f"{rel} title_normalization.trim_chars 必须为字符串")

    extra = _require_mapping(cfg, "extra_sections", rel)
    if extra.get("slot") != "extra_sections":
        raise ConfigError(f"{rel} extra_sections.slot 必须为 'extra_sections'")
    if extra.get("text_source") != "original_slice":
        raise ConfigError(f"{rel} extra_sections.text_source 必须为 'original_slice'")
    if extra.get("drop_unmatched") is not False:
        raise ConfigError(f"{rel} extra_sections.drop_unmatched 必须为 false（未匹配内容不得丢弃）")

    slot_fields = _require_mapping(cfg, "slot_fields", rel)
    expected_slots = set(EXPECTED_RESUME_TEMPLATE_SLOTS)
    if set(slot_fields) != expected_slots:
        raise ConfigError(
            f"{rel} slot_fields 槽位必须恰为 {sorted(expected_slots)}（当前 {sorted(slot_fields)}）"
        )
    for slot, fields in slot_fields.items():
        if not isinstance(fields, dict):
            raise ConfigError(f"{rel} slot_fields.{slot} 必须为 mapping")
        _check_unique_str_list(fields.get("item_fields"), f"{rel} slot_fields.{slot}.item_fields")
        evidence_fields = _resume_optional_str_list(
            fields.get("evidence_fields"), f"{rel} slot_fields.{slot}.evidence_fields"
        )
        # basic_info 证据按 plan-002 §4 只带 {quote, section_id}，extra_sections 无独立证据字段枚举
        if slot not in {"basic_info", "extra_sections"} and not evidence_fields:
            raise ConfigError(f"{rel} slot_fields.{slot}.evidence_fields 不能为空")

    categories = cfg.get("categories")
    if not isinstance(categories, list) or len(categories) != len(EXPECTED_RESUME_CATEGORY_IDS):
        raise ConfigError(
            f"{rel} categories 必须包含 {len(EXPECTED_RESUME_CATEGORY_IDS)} 个类别"
        )
    seen_ids: set[str] = set()
    slot_owner: dict[str, str] = {}
    alias_registry: dict[str, str] = {}
    required_slots = expected_slots - {"extra_sections"}
    for index, cat in enumerate(categories):
        if not isinstance(cat, dict):
            raise ConfigError(f"{rel} categories[{index}] 必须为 mapping")
        cat_id = cat.get("id")
        if not isinstance(cat_id, str) or cat_id not in EXPECTED_RESUME_CATEGORY_IDS:
            raise ConfigError(f"{rel} categories[{index}].id 非法: {cat_id!r}")
        if cat_id in seen_ids:
            raise ConfigError(f"{rel} categories 中 id 重复: {cat_id}")
        seen_ids.add(cat_id)
        label = cat.get("label")
        if not isinstance(label, str) or not label.strip():
            raise ConfigError(f"{rel} categories[{cat_id}].label 必须为非空字符串")
        aliases = _check_unique_str_list(
            cat.get("aliases"), f"{rel} categories[{cat_id}].aliases"
        )
        # 同一类别内 aliases 归一化后也不得重复（如「技能清单」与「技能 清单」）
        seen_alias_keys: dict[str, str] = {}
        for raw_alias in aliases:
            alias_key = normalize_resume_title(raw_alias, cfg)
            if not alias_key:
                raise ConfigError(
                    f"{rel} categories[{cat_id}].aliases 存在归一化为空的别名: {raw_alias!r}"
                )
            if alias_key in seen_alias_keys:
                raise ConfigError(
                    f"{rel} categories[{cat_id}].aliases 归一化后重复: "
                    f"{raw_alias!r} / {seen_alias_keys[alias_key]!r}（归一化 {alias_key!r}）"
                )
            seen_alias_keys[alias_key] = raw_alias
        template_slots = _check_unique_str_list(
            cat.get("template_slots"), f"{rel} categories[{cat_id}].template_slots"
        )
        for slot in template_slots:
            if slot not in required_slots:
                raise ConfigError(f"{rel} categories[{cat_id}].template_slots 含非法槽位 {slot!r}")
            if slot in slot_owner:
                raise ConfigError(
                    f"{rel} 槽位 {slot} 被多个类别映射: {slot_owner[slot]} / {cat_id}"
                )
            slot_owner[slot] = cat_id
        # id/label/aliases 都参与标题匹配；归一化后不得出现跨类别冲突或空别名
        probe_titles = [cat_id, label, *aliases]
        for raw_title in probe_titles:
            key = normalize_resume_title(raw_title, cfg)
            if not key:
                raise ConfigError(f"{rel} categories[{cat_id}] 存在归一化为空的标题别名: {raw_title!r}")
            owner = alias_registry.get(key)
            if owner is not None and owner != cat_id:
                raise ConfigError(
                    f"{rel} 标题别名冲突: {raw_title!r}（归一化 {key!r}）同时属于 {owner} 与 {cat_id}"
                )
            alias_registry[key] = cat_id

    if seen_ids != set(EXPECTED_RESUME_CATEGORY_IDS):
        missing_ids = sorted(set(EXPECTED_RESUME_CATEGORY_IDS) - seen_ids)
        raise ConfigError(f"{rel} categories 缺少类别: {missing_ids}")
    missing_slots = sorted(required_slots - set(slot_owner))
    if missing_slots:
        raise ConfigError(f"{rel} categories 未映射模板槽位: {missing_slots}")

    # 忽略标题（文档标题）归一化后不得重复，也不得与业务章节别名冲突
    ignore_seen: dict[str, str] = {}
    for raw_ignore in section_rules["ignore_titles"]:
        key = normalize_resume_title(raw_ignore, cfg)
        if not key:
            raise ConfigError(f"{rel} section_rules.ignore_titles 存在归一化为空的标题: {raw_ignore!r}")
        if key in ignore_seen:
            raise ConfigError(
                f"{rel} section_rules.ignore_titles 归一化后重复: {raw_ignore!r} / {ignore_seen[key]!r}"
            )
        if key in alias_registry:
            raise ConfigError(
                f"{rel} 忽略文档标题 {raw_ignore!r} 与业务章节别名冲突（类别 {alias_registry[key]}）"
            )
        ignore_seen[key] = raw_ignore

    # S3：11 维证据规则（维度 → 槽位/字段白名单 + 内容约束）；必须覆盖 rubric 11 维。
    evidence_dims = _require_mapping(cfg, "evidence_dimensions", rel)
    expected_dim_ids = {f"d{i:02d}" for i in range(1, EXPECTED_DIMENSION_COUNT + 1)}
    if set(evidence_dims) != expected_dim_ids:
        raise ConfigError(
            f"{rel} evidence_dimensions 必须恰覆盖 {sorted(expected_dim_ids)}（当前 {sorted(evidence_dims)}）"
        )
    allowed_constraints = {"quantified", "major_only", "no_degree_or_school"}
    for dim_id, rule in evidence_dims.items():
        if not isinstance(rule, dict):
            raise ConfigError(f"{rel} evidence_dimensions.{dim_id} 必须为 mapping")
        rule_slots = _require_mapping(rule, "slots", f"{rel} evidence_dimensions.{dim_id}")
        if not rule_slots:
            raise ConfigError(f"{rel} evidence_dimensions.{dim_id}.slots 不能为空")
        for slot, fields in rule_slots.items():
            if slot not in expected_slots or slot == "extra_sections":
                raise ConfigError(
                    f"{rel} evidence_dimensions.{dim_id}.slots 含未知槽位 {slot!r}"
                )
            fields = _check_unique_str_list(
                fields, f"{rel} evidence_dimensions.{dim_id}.slots.{slot}"
            )
            allowed_fields = set(slot_fields[slot]["evidence_fields"])
            bad = [f for f in fields if f not in allowed_fields]
            if bad:
                raise ConfigError(
                    f"{rel} evidence_dimensions.{dim_id}.slots.{slot} 含槽位未声明字段: {bad}"
                )
        constraints = _resume_optional_str_list(
            rule.get("constraints", []), f"{rel} evidence_dimensions.{dim_id}.constraints"
        )
        bad_constraints = [c for c in constraints if c not in allowed_constraints]
        if bad_constraints:
            raise ConfigError(
                f"{rel} evidence_dimensions.{dim_id}.constraints 非法: {bad_constraints}"
            )
    dim10 = evidence_dims["d10"]["slots"]
    if set(dim10) != {"education"} or list(dim10["education"]) != ["major"]:
        raise ConfigError(f"{rel} evidence_dimensions.d10 必须仅允许 education.major")


# --------------------------------------------------------------------------- #
# 加载入口
# --------------------------------------------------------------------------- #
def load_config(root: str | Path | None = None) -> ConfigBundle:
    """加载并校验 config/ 全量资产；任何非法即抛 ConfigError / ConfigNotFound（快速失败）。"""
    base = Path(root) if root is not None else DEFAULT_CONFIG_DIR
    raw_sha: dict[str, str] = {}
    parsed: dict[str, dict[str, Any]] = {}
    for rel in CONFIG_FILES:
        path = base / rel
        if not path.is_file():
            raise ConfigNotFound(f"缺少必需配置文件: {rel}（fail-closed，不取默认值）")
        data = path.read_bytes()
        raw_sha[rel] = _sha256_bytes(data)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ConfigError(f"{rel} 不是合法 UTF-8 文本") from exc
        obj = _parse_yaml(text, rel)
        validate_no_secret_fields(obj, rel)
        parsed[rel] = obj

    validate_settings_config(parsed["settings.yaml"])
    validate_rubric(parsed["rubrics/match_11d.yaml"])
    validate_questions_config(parsed["questions.yaml"], rubric=parsed["rubrics/match_11d.yaml"])
    validate_interview_config(parsed["interview.yaml"])
    validate_resume_taxonomy(parsed["rubrics/resume_taxonomy.yaml"])

    versions = {rel: str(parsed[rel].get("version", "0")) for rel in CONFIG_FILES}
    bundle_hash = _sha256_bytes(
        _canonical_json({rel: raw_sha[rel] for rel in CONFIG_FILES}).encode("utf-8")
    )
    snapshot = ConfigSnapshot(
        versions=versions,
        bundle_hash=bundle_hash,
        items_hash=dict(raw_sha),
    )
    return ConfigBundle(
        root=base,
        settings=deep_freeze(parsed["settings.yaml"]),
        rubric=deep_freeze(parsed["rubrics/match_11d.yaml"]),
        questions=deep_freeze(parsed["questions.yaml"]),
        interview=deep_freeze(parsed["interview.yaml"]),
        raw_sha256=dict(raw_sha),
        snapshot=snapshot,
        taxonomy=deep_freeze(parsed["rubrics/resume_taxonomy.yaml"]),
    )


def config_snapshot_dict(bundle: ConfigBundle) -> dict[str, Any]:
    """写入报告 / 题单的 config_snapshot 字段（只读冻结快照的 JSON 形态）。"""
    return {
        "versions": dict(bundle.snapshot.versions),
        "bundle_hash": bundle.snapshot.bundle_hash,
    }


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


__all__ = [
    "CONFIG_FILES",
    "ConfigBundle",
    "ConfigError",
    "ConfigNotFound",
    "DEFAULT_CONFIG_DIR",
    "EXPECTED_RESUME_CATEGORY_IDS",
    "EXPECTED_RESUME_TEMPLATE_SLOTS",
    "RESUME_TAXONOMY_SCHEMA_VERSION",
    "config_snapshot_dict",
    "load_config",
    "normalize_resume_title",
    "validate_interview_config",
    "validate_no_secret_fields",
    "validate_questions_config",
    "validate_resume_taxonomy",
    "validate_rubric",
    "validate_settings_config",
]
