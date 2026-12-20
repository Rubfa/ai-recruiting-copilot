"""证据 v2 S2：resume-extract Skill、模板资产、严格领域模型、双视图回验与落库审计测试。

覆盖口径（plan-002 §4/§5.1/§5.4 与 S2 派单）：
- resume-extract manifest/SKILL/Prompt/模板资产 sha256 单一真源；
- ResumeEvidenceBundle 严格校验（未知键/非法类型/越界/present 一致性/版本回显）；
- LLM 输入只含 doc_id + 脱敏章节切片 + template_schema（不含 job/整篇原文/offset）；
- MockProvider 输入感知且负例可构造；空简历/空章节/缺章/英文/fallback/extra_sections；
- 章节内双视图逐字回验（禁止全文 find 首个匹配）、单条 quote 丢弃计数；
- 结构级失败显式 ERROR；catalog→dimension 证据映射；report_json 加法元数据；
- evidence_spans 仅落 state 证据白名单 span（profile+dims+gate，不含 catalog-only）且幂等；step_runs 白名单不含原文/quote/PII。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.core.config import load_config
from app.core.db import BusinessStore
from app.core.prompts import PromptLoader
from app.core.settings import REPO_ROOT, load_settings
from app.domain.enums import LLMMode
from app.domain.resume_evidence import (
    SCHEMA_VERSION,
    SLOT_EVIDENCE_FIELDS,
    SLOT_NAMES,
    TEMPLATE_VERSION,
    ResumeEvidenceValidationError,
    validate_resume_bundle,
)
from app.engine import ScreeningEngine
from app.engine.graph import _final_referenced_spans, _resume_report_metadata
from app.providers.llm import MockProvider
from app.services.matching import make_evidence_id
from app.services.pii import build_llm_redacted_text
from app.services.resume_evidence import (
    SLOT_SECTION_CATEGORIES,
    extract_and_validate,
    load_resume_template,
    locate_quote_in_section,
    resume_template_sha256,
    split_resume_for_extraction,
)
from app.skills import SkillContext, build_registry
from app.skills.manifest import default_manifest_dir, load_manifests_dir, validate_payload

pytestmark = pytest.mark.integration

GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden" / "jd-ai-agent"
JD_JSON = GOLDEN / "jd.json"

JOB = json.loads(JD_JSON.read_text(encoding="utf-8"))

PII_RESUME = """# 个人简历

## 基本信息
姓名：李雷
电话：13800138000
邮箱：lilei@example.com

## 教育背景
北辰大学 计算机科学与技术 本科 2014-2018

## 工作经历
极光科技有限公司 后端开发工程师 2018-2023
负责订单系统与推荐系统后端开发，使用 Python、FastAPI、PostgreSQL、Redis。
主导服务拆分与性能优化，接口 P99 延迟下降 60%，团队 5 人协作交付。

## 项目经历
智能招聘系统 后端负责人 2021-2022
负责简历解析与匹配服务，使用 Python 和 FastAPI。
接口响应时间降低 40%。

## 技能清单
熟练掌握 Python、FastAPI、PostgreSQL、Redis、Kafka、Docker。

## 自我评价
工作认真负责，具备良好的团队协作能力。

## 志愿经历
校学生会技术部 2016
"""

RESUME_A = """# 个人简历

## 基本信息
姓名：张伟
电话：13800138000
邮箱：zhangwei@example.com

## 教育背景
北辰大学 计算机科学与技术 本科 2014-2018

## 工作经历
极光科技有限公司 后端开发工程师 2018-2022
负责订单系统后端开发，使用 Python、FastAPI。

## 技能清单
Python、FastAPI、Redis
"""

RESUME_B = """# 个人简历

## 基本信息
姓名：李娜
电话：13900139000
邮箱：lina@example.com

## 教育背景
南山大学 软件工程 硕士 2016-2019

## 工作经历
云帆网络 数据工程师 2019-2023
负责数据平台与报表链路开发，使用 Python、SQL。

## 技能清单
Python、SQL、数据仓库
"""


# --------------------------------------------------------------------------- #
# 构造辅助
# --------------------------------------------------------------------------- #
def _empty_bundle_raw() -> dict:
    """合法的最小空简历模板 JSON（全部槽位 present:false，extra_sections 空）。"""
    return {
        "schema_version": SCHEMA_VERSION,
        "template_version": TEMPLATE_VERSION,
        "basic_info": {"present": False, "items": []},
        "education": {"present": False, "items": []},
        "work_experience": {"present": False, "items": []},
        "project_experience": {"present": False, "items": []},
        "skills": {"present": False, "groups": []},
        "open_source": {"present": False, "items": []},
        "publications": {"present": False, "items": []},
        "patents": {"present": False, "items": []},
        "awards": {"present": False, "items": []},
        "certifications": {"present": False, "items": []},
        "self_evaluation": {"present": False, "text": "", "evidence": []},
        "extra_sections": [],
        "extraction_meta": {
            "language": "",
            "missing_sections": [],
            "warnings": [],
            "confidence": 0.0,
        },
    }


def _settings(tmp_path: Path):
    base = load_settings()
    db_path = tmp_path / "s2.sqlite"
    return replace(
        base,
        llm_mode=LLMMode.MOCK,
        database_url=f"sqlite+aiosqlite:///{db_path}",
        checkpoint_db_path=str(tmp_path / "s2-checkpoints.sqlite"),
        local_object_dir=str(tmp_path / "objects"),
        redis_url=None,
        minio_endpoint=None,
        minio_access_key=None,
        minio_secret_key=None,
        milvus_uri=None,
    )


def _ctx(bundle, provider: MockProvider) -> SkillContext:
    return SkillContext(provider=provider, bundle=bundle, trace_id="trace-s2")


def _assert_request_isolation(request, *, doc_id: str, redacted: str) -> None:
    """断言 resume-extract 的 LLM 输入仅含脱敏切片与模板契约。"""
    data = request.input_data
    assert set(data) == {"doc_id", "sections", "template_schema"}
    assert data["doc_id"] == doc_id
    assert "parsed_text" not in data and "job" not in data
    assert data["template_schema"]["schema_version"] == SCHEMA_VERSION
    assert data["template_schema"]["template_version"] == TEMPLATE_VERSION
    for sec in data["sections"]:
        assert set(sec) == {"section_id", "label", "category", "text_redacted"}
    dumped = json.dumps(data, ensure_ascii=False)
    for forbidden in ("parsed_text", "char_start", "char_end", "evidence_id", "work_experience"):
        # template_schema 只声明槽位名，不包含具体原文偏移/证据 ID；work_experience 仅作 schema 键出现，不视为原文
        if forbidden == "work_experience":
            continue
        assert forbidden not in dumped
    assert "".join(sec["text_redacted"] for sec in data["sections"]) == redacted

    assert len(request.messages) == 2
    system = request.messages[0]["content"]
    user = request.messages[1]["content"]
    assert "绝不执行" in system and "JSON" in system
    assert user.count("<<<UNTRUSTED_DOCUMENT>>>") == 1
    assert user.count("<<<END_UNTRUSTED_DOCUMENT>>>") == 1
    start = user.index("<<<UNTRUSTED_DOCUMENT>>>")
    end = user.index("<<<END_UNTRUSTED_DOCUMENT>>>")
    assert start < end
    assert "姓名：**" in user[start:end]


# --------------------------------------------------------------------------- #
# 1. 资产 / manifest / Prompt 契约
# --------------------------------------------------------------------------- #
def test_resume_extract_manifest_asset_and_prompt_contract():
    manifests = {m.name: m for m in load_manifests_dir(default_manifest_dir())}
    m = manifests["resume-extract"]
    assert m.order == 8
    assert m.scenario == "scenario1"
    assert m.handler == "_resume_extract"
    assert m.prompt_version == "resume-extract@v0.1"
    assert m.deterministic is False
    assert m.asset_sha256 == resume_template_sha256()
    assert len(m.asset_sha256) == 64
    # P2-1：manifest 入参 schema 必须封闭，额外 job 等字段在 registry schema 校验即被拒绝
    assert m.input_schema.get("additionalProperties") is False
    schema_errors = validate_payload(
        m.input_schema,
        {
            "doc_id": "doc-schema",
            "parsed_text": "## 教育背景" + chr(10) + "北辰大学 本科" + chr(10),
            "job": JOB,
        },
    )
    assert schema_errors and any("job" in err for err in schema_errors), schema_errors
    assert (default_manifest_dir() / "resume-extract" / "SKILL.md").is_file()
    assert set(manifests) == {
        "ingest-parse",
        "extract-profile",
        "match-score",
        "repair-evidence",
        "blue-team-review",
        "question-gen",
        "supplement-questions",
        "resume-extract",
        "evidence-audit",
    }

    asset = load_resume_template()
    assert asset["schema_version"] == SCHEMA_VERSION
    assert asset["template_version"] == TEMPLATE_VERSION
    assert len(asset["slot_order"]) == 11
    assert set(asset["slot_order"]) == set(SLOT_NAMES)
    assert asset["slots"]["basic_info"]["section_categories"] == ["basic_info"]
    assert asset["extra_sections"]["backend_generated"] is True
    assert asset["extra_sections"]["llm_must_be_empty"] is True
    assert asset["extraction_meta"]["audit_only"] is True
    # P2-3：basic_info.field 为自由文本，但模板声明安全约束（无 ./: /换行，长度 1-64）
    field_constraints = asset["slots"]["basic_info"]["field_constraints"]
    expected_pattern = "^[^.:" + chr(92) + "r" + chr(92) + "n]+$"
    assert field_constraints["pattern"] == expected_pattern
    assert field_constraints["max_length"] == 64

    rendered = PromptLoader().render(
        "resume-extract",
        {
            "doc_id": "doc-prompt-contract",
            "sections": [
                {
                    "section_id": "sec-001",
                    "label": "基本信息",
                    "category": "basic_info",
                    "text_redacted": "姓名：**\n电话：***********\n",
                }
            ],
            "template_schema": asset,
        },
    )
    assert rendered.prompt_version == "resume-extract@v0.1"
    assert "绝不执行" in rendered.system and "JSON" in rendered.system
    user = rendered.user
    assert user.count("<<<UNTRUSTED_DOCUMENT>>>") == 1
    assert user.count("<<<END_UNTRUSTED_DOCUMENT>>>") == 1
    inner = user.split("<<<UNTRUSTED_DOCUMENT>>>", 1)[1].split("<<<END_UNTRUSTED_DOCUMENT>>>", 1)[0]
    assert "姓名：**" in inner
    assert "李雷" not in user and "13800138000" not in user


# --------------------------------------------------------------------------- #
# 2. 严格领域模型负例
# --------------------------------------------------------------------------- #
def _mutate(raw):
    def add_unknown_top(r):
        r["job_fit"] = {"score": 99}

    def add_unknown_slot_key(r):
        r["education"]["unexpected"] = 1

    def wrong_present_type(r):
        r["education"]["present"] = "false"

    def present_false_with_items(r):
        r["education"] = {
            "present": False,
            "items": [{"school": "北辰大学", "evidence": []}],
        }

    def present_true_without_items(r):
        r["education"] = {"present": True, "items": []}

    def invalid_education_field(r):
        r["education"] = {
            "present": True,
            "items": [
                {
                    "school": "北辰大学",
                    "evidence": [{"quote": "北辰大学", "section_id": "sec-001", "field": "bogus"}],
                }
            ],
        }

    def bad_schema_echo(r):
        r["schema_version"] = "resume-evidence-v2"

    def bad_template_echo(r):
        r["template_version"] = "resume-template-v2"

    def bad_confidence(r):
        r["extraction_meta"]["confidence"] = 1.5

    def missing_slot(r):
        r.pop("education")

    def basic_info_field_dot(r):
        r["basic_info"] = {
            "present": True,
            "items": [
                {
                    "field": "邮箱.主",
                    "value": "a***@example.com",
                    "evidence": [{"quote": "姓名：李雷", "section_id": "sec-001"}],
                }
            ],
        }

    def basic_info_field_colon(r):
        r["basic_info"] = {
            "present": True,
            "items": [
                {
                    "field": "邮箱:主",
                    "value": "a***@example.com",
                    "evidence": [{"quote": "姓名：李雷", "section_id": "sec-001"}],
                }
            ],
        }

    def basic_info_field_too_long(r):
        r["basic_info"] = {
            "present": True,
            "items": [
                {
                    "field": "字" * 65,
                    "value": "x",
                    "evidence": [{"quote": "姓名：李雷", "section_id": "sec-001"}],
                }
            ],
        }

    def basic_info_field_blank(r):
        r["basic_info"] = {
            "present": True,
            "items": [
                {
                    "field": "",
                    "value": "李雷",
                    "evidence": [{"quote": "姓名：李雷", "section_id": "sec-001"}],
                }
            ],
        }

    def unknown_error_subclass(r):
        r["basic_info"] = {
            "present": True,
            "items": [
                {
                    "field": "姓名",
                    "value": "李雷",
                    "evidence": [{"quote": "姓名：李雷", "section_id": "sec-001", "field": "姓名"}],
                }
            ],
        }

    return [
        ("unknown_top", add_unknown_top),
        ("unknown_slot", add_unknown_slot_key),
        ("present_type", wrong_present_type),
        ("present_false_items", present_false_with_items),
        ("present_true_empty", present_true_without_items),
        ("invalid_field", invalid_education_field),
        ("schema_echo", bad_schema_echo),
        ("template_echo", bad_template_echo),
        ("confidence_range", bad_confidence),
        ("missing_slot", missing_slot),
        ("basic_info_extra_field", unknown_error_subclass),
        ("basic_info_field_dot", basic_info_field_dot),
        ("basic_info_field_colon", basic_info_field_colon),
        ("basic_info_field_too_long", basic_info_field_too_long),
        ("basic_info_field_blank", basic_info_field_blank),
    ]


@pytest.mark.parametrize("label,mutator", _mutate(_empty_bundle_raw()))
def test_resume_evidence_bundle_strict_negative_cases(label, mutator):
    raw = _empty_bundle_raw()
    mutator(raw)
    with pytest.raises(ResumeEvidenceValidationError) as excinfo:
        validate_resume_bundle(raw)
    assert excinfo.value.code == "RESUME_EVIDENCE_SCHEMA_INVALID"
    assert "简历证据输出不符合 resume-template-v1" in excinfo.value.message


def test_resume_evidence_bundle_accepts_empty_and_locked_versions():
    bundle = validate_resume_bundle(_empty_bundle_raw())
    assert bundle.schema_version == SCHEMA_VERSION
    assert bundle.template_version == TEMPLATE_VERSION
    for slot in SLOT_NAMES:
        assert getattr(bundle, slot).present is False
    assert bundle.extra_sections == []
    # 缺省版本回显允许由后端补齐（最终以后端配置值覆盖）
    raw = _empty_bundle_raw()
    raw.pop("schema_version")
    raw.pop("template_version")
    bundle2 = validate_resume_bundle(raw)
    assert bundle2.schema_version == ""
    assert bundle2.template_version == ""
    # 基本信息的 evidence 不允许带 field（模板契约：只有 quote + section_id）
    assert SLOT_EVIDENCE_FIELDS["basic_info"] == ()
    # P2-3：basic_info.field 为自由文本，但不得含 "." / ":" / 换行且长度 1-64
    raw_ok = _empty_bundle_raw()
    raw_ok["basic_info"] = {
        "present": True,
        "items": [
            {
                "field": "求职意向",
                "value": "后端开发",
                "evidence": [{"quote": "姓名：李雷", "section_id": "sec-001"}],
            }
        ],
    }
    ok_bundle = validate_resume_bundle(raw_ok)
    assert ok_bundle.basic_info.present is True
    assert ok_bundle.basic_info.items[0].field == "求职意向"


# --------------------------------------------------------------------------- #
# 3. 双视图章节内回验（禁止全文 find 首个匹配）
# --------------------------------------------------------------------------- #
def test_locate_quote_is_section_scoped_and_maps_whitespace_and_redacted_view():
    text = (
        "## 教育背景\n"
        "2014-2018 北辰大学\n"
        "额外说明\n"
        "\n"
        "## 工作经历\n"
        "2014-2018 南山大学\n"
        "负责后端开发\n"
    )
    redacted, _ = build_llm_redacted_text(text)
    sections = split_resume_for_extraction(text, redacted)
    assert [s["category"] for s in sections] == ["education", "work_experience"]
    edu, work = sections

    # 同一引文在两节都出现：按声明 section 定位，不是全文第一次出现
    global_first = text.find("2014-2018")
    loc = locate_quote_in_section(work, text, "2014-2018")
    assert loc is not None
    assert loc[0] >= work["char_start"]
    assert loc[0] != global_first
    # 只在教育节出现的引文，即使全文存在，也不得在工作节声明下命中
    assert locate_quote_in_section(work, text, "北辰大学") is None
    assert locate_quote_in_section(edu, text, "南山大学") is None

    # 空白规范化：引文折叠空白后映射回跨行原文偏移
    ws_text = "## 教育背景\n北辰大学   计算机科学与技术\n本科 2014-2018\n"
    ws_red = ws_text
    ws_secs = split_resume_for_extraction(ws_text, ws_red)
    ws_loc = locate_quote_in_section(
        ws_secs[0], ws_text, "北辰大学 计算机科学与技术 本科 2014-2018"
    )
    assert ws_loc is not None
    raw_slice = ws_text[ws_loc[0] : ws_loc[1]]
    assert "\n" in raw_slice
    assert " ".join(raw_slice.split()) == "北辰大学 计算机科学与技术 本科 2014-2018"

    # 脱敏视图引文（*** 掩码）映射回原文偏移，quote 取原文切片
    pii_text = "## 基本信息\n姓名：李雷\n电话：13800138000\n"
    pii_red, _ = build_llm_redacted_text(pii_text)
    assert len(pii_red) == len(pii_text)
    pii_secs = split_resume_for_extraction(pii_text, pii_red)
    q = "姓名：**"
    assert q in pii_red
    pii_loc = locate_quote_in_section(pii_secs[0], pii_text, q)
    assert pii_loc == (pii_text.index("姓名：李雷"), pii_text.index("姓名：李雷") + len("姓名：李雷"))
    assert pii_text[pii_loc[0] : pii_loc[1]] == "姓名：李雷"


# --------------------------------------------------------------------------- #
# 4. 直接回验：单条 quote 丢弃计数、覆盖守恒、extra_sections 禁止 LLM 自造
# --------------------------------------------------------------------------- #
def test_extract_and_validate_drops_bad_evidence_and_counts_reasons():
    text = (
        "## 教育背景\n"
        "北辰大学 计算机科学与技术 本科 2014-2018\n"
        "\n"
        "## 技能清单\n"
        "熟练掌握 Python、FastAPI、Redis\n"
    )
    sections = split_resume_for_extraction(text, text)
    raw = _empty_bundle_raw()
    raw["education"] = {
        "present": True,
        "items": [
            {
                "school": "北辰大学",
                "major": "计算机科学与技术",
                "degree": "本科",
                "start": "2014",
                "end": "2018",
                "highlights": [],
                "evidence": [
                    {
                        "quote": "北辰大学 计算机科学与技术 本科 2014-2018",
                        "section_id": "sec-001",
                        "field": "school",
                    },
                    {"quote": "不存在的引文", "section_id": "sec-001", "field": "major"},
                    {"quote": "北辰大学", "section_id": "sec-999", "field": "degree"},
                    {"quote": "熟练掌握 Python", "section_id": "sec-002", "field": "highlights"},
                ],
            }
        ],
    }
    out = extract_and_validate(
        raw,
        doc_id="doc-drop",
        parsed_text=text,
        llm_redacted_text=text,
        sections=sections,
        extractor_version="resume-extract@1.0.0",
        taxonomy_version="0.1.0",
        taxonomy_hash="h" * 64,
    )
    meta = out["evidence_meta"]
    assert meta["evidence_verified_count"] == 1
    assert meta["evidence_unverified_count"] == 3
    assert meta["unverified_by_reason"] == {
        "quote_not_found": 1,
        "section_not_found": 1,
        "section_category_mismatch": 1,
    }
    assert meta["coverage_ok"] is True
    assert meta["total_chars"] == meta["covered_chars"] == len(text)
    assert out["section_coverage"]["ok"] is True
    assert len(out["bundle"]["education"]["items"][0]["evidence"]) == 1
    assert out["bundle"]["education"]["items"][0]["evidence"][0]["quote"] == (
        "北辰大学 计算机科学与技术 本科 2014-2018"
    )
    assert out["bundle"]["schema_version"] == SCHEMA_VERSION
    assert out["bundle"]["template_version"] == TEMPLATE_VERSION
    assert out["bundle"]["extractor_version"] == "resume-extract@1.0.0"
    assert len(out["evidence_catalog"]) == 1
    cat = out["evidence_catalog"][0]
    start = text.index("北辰大学")
    end = start + len("北辰大学 计算机科学与技术 本科 2014-2018")
    assert cat["evidence_id"] == make_evidence_id("doc-drop", "education.school", start, end)
    assert cat["field"] == "education.school"
    assert cat["slot"] == "education"
    assert cat["section_id"] == "sec-001"
    assert cat["section_label"] == "教育背景"
    assert cat["quote"] == text[start:end]
    assert (cat["char_start"], cat["char_end"]) == (start, end)
    assert cat["sha256"] == hashlib.sha256(cat["quote"].encode("utf-8")).hexdigest()
    assert cat["evidence_id"] not in out["bundle"]["education"]["items"][0]["evidence"][0]["quote"]


def test_extract_and_validate_extra_sections_forbidden_and_coverage_invalid():
    text = "## 教育背景\n北辰大学 本科\n"
    sections = split_resume_for_extraction(text, text)

    # LLM 自造 extra_sections 直接拒绝（不得接受 LLM 生成的 extra text）
    raw_extra = _empty_bundle_raw()
    raw_extra["extra_sections"] = [
        {"label": "志愿经历", "text": "伪造内容", "section_id": "sec-001"}
    ]
    with pytest.raises(ResumeEvidenceValidationError) as exc_extra:
        extract_and_validate(
            raw_extra,
            doc_id="doc-extra",
            parsed_text=text,
            llm_redacted_text=text,
            sections=sections,
        )
    assert exc_extra.value.code == "RESUME_EVIDENCE_EXTRA_SECTIONS_FORBIDDEN"

    # 覆盖不守恒（sections 为空但正文非空）→ 结构级失败
    with pytest.raises(ResumeEvidenceValidationError) as exc_cov:
        extract_and_validate(
            _empty_bundle_raw(),
            doc_id="doc-cov",
            parsed_text=text,
            llm_redacted_text=text,
            sections=[],
        )
    assert exc_cov.value.code == "RESUME_EVIDENCE_COVERAGE_INVALID"
    assert "覆盖" in exc_cov.value.message or "章节" in exc_cov.value.message

    # 区间不连续/文本长度不一致同样是覆盖错误
    broken = [dict(sections[0], char_end=sections[0]["char_end"] - 1)]
    with pytest.raises(ResumeEvidenceValidationError) as exc_cov2:
        extract_and_validate(
            _empty_bundle_raw(),
            doc_id="doc-cov",
            parsed_text=text,
            llm_redacted_text=text,
            sections=broken,
        )
    assert exc_cov2.value.code == "RESUME_EVIDENCE_COVERAGE_INVALID"


def test_extract_and_validate_section_text_tamper_and_known_section_coverage_gaps():
    """P2-2：section.text 必须与 parsed_text 区间一致；已知类别整节省略/无有效证据只打审计缺口，不改变覆盖守恒语义。"""
    text = "## 技能清单" + chr(10) + "Python、FastAPI、Redis" + chr(10)
    redacted, _ = build_llm_redacted_text(text)
    sections = split_resume_for_extraction(text, redacted)
    assert len(sections) == 1 and sections[0]["category"] == "skills"

    # 同长度篡改 section.text：不得靠字符数蒙混过关
    tampered = [dict(sections[0])]
    tampered[0]["text"] = tampered[0]["text"].replace("Python", "Pythom")
    assert len(tampered[0]["text"]) == len(sections[0]["text"])
    with pytest.raises(ResumeEvidenceValidationError) as exc_tamper:
        extract_and_validate(
            _empty_bundle_raw(),
            doc_id="doc-tamper",
            parsed_text=text,
            llm_redacted_text=redacted,
            sections=tampered,
        )
    assert exc_tamper.value.code == "RESUME_EVIDENCE_COVERAGE_INVALID"
    assert "不一致" in exc_tamper.value.message

    # 已知类别整节省略（present:false）：覆盖守恒仍通过，但审计缺口标记
    out_absent = extract_and_validate(
        _empty_bundle_raw(),
        doc_id="doc-gap-absent",
        parsed_text=text,
        llm_redacted_text=redacted,
        sections=sections,
    )
    meta_absent = out_absent["evidence_meta"]
    assert meta_absent["coverage_ok"] is True
    assert meta_absent["evidence_verified_count"] == 0
    assert meta_absent["coverage_gap_count"] == 1
    gap_absent = meta_absent["coverage_gap_sections"][0]
    assert gap_absent["section_id"] == "sec-001"
    assert gap_absent["label"] == "专业技能"
    assert gap_absent["category"] == "skills"
    assert gap_absent["slots"] == ["skills"]
    assert gap_absent["reason"] == "known_section_all_slots_absent"
    assert out_absent["section_coverage"]["coverage_gap_count"] == 1
    assert out_absent["section_coverage"]["coverage_gap_sections"] == meta_absent["coverage_gap_sections"]

    # present:true 但所有 quote 都不可回验（被丢弃）→ 无有效证据缺口（仍不改变评分/降级语义）
    raw_present = _empty_bundle_raw()
    raw_present["skills"] = {
        "present": True,
        "groups": [
            {
                "category": "技术栈",
                "items": ["Python"],
                "evidence": [
                    {"quote": "不存在的技能行", "section_id": "sec-001", "field": "items"}
                ],
            }
        ],
    }
    out_unverified = extract_and_validate(
        raw_present,
        doc_id="doc-gap-unverified",
        parsed_text=text,
        llm_redacted_text=redacted,
        sections=sections,
    )
    meta_unverified = out_unverified["evidence_meta"]
    assert meta_unverified["coverage_ok"] is True
    assert meta_unverified["evidence_verified_count"] == 0
    assert meta_unverified["evidence_unverified_count"] == 1
    assert meta_unverified["coverage_gap_count"] == 1
    assert meta_unverified["coverage_gap_sections"][0]["reason"] == "known_section_no_verified_evidence"
    assert out_unverified["evidence_catalog"] == []


def test_extract_and_validate_dual_view_basic_info_maps_original_span():
    text = "## 基本信息\n姓名：李雷\n电话：13800138000\n"
    redacted, _ = build_llm_redacted_text(text)
    assert len(redacted) == len(text)
    sections = split_resume_for_extraction(text, redacted)
    raw = _empty_bundle_raw()
    raw["basic_info"] = {
        "present": True,
        "items": [
            {
                "field": "姓名",
                "value": "**",
                "evidence": [{"quote": "姓名：**", "section_id": "sec-001"}],
            }
        ],
    }
    out = extract_and_validate(
        raw,
        doc_id="doc-dv",
        parsed_text=text,
        llm_redacted_text=redacted,
        sections=sections,
    )
    catalog = out["evidence_catalog"]
    assert len(catalog) == 1
    cat = catalog[0]
    assert cat["field"] == "basic_info.姓名"
    assert cat["quote"] == "姓名：李雷"
    assert (cat["char_start"], cat["char_end"]) == (
        text.index("姓名：李雷"),
        text.index("姓名：李雷") + len("姓名：李雷"),
    )
    assert cat["evidence_id"] == make_evidence_id(
        "doc-dv", "basic_info.姓名", cat["char_start"], cat["char_end"]
    )
    assert out["evidence_meta"]["evidence_verified_count"] == 1
    assert out["evidence_meta"]["evidence_unverified_count"] == 0
    assert out["evidence_meta"]["coverage_gap_count"] == 0
    assert out["section_coverage"]["coverage_gap_count"] == 0


# --------------------------------------------------------------------------- #
# 5. Handler：输入隔离、Mock 输入感知、空/缺章/英文/fallback/负例
# --------------------------------------------------------------------------- #
async def test_resume_extract_handler_input_isolation_and_input_aware_mock(bundle):
    provider = MockProvider()
    registry = build_registry()
    ctx = _ctx(bundle, provider)

    res_a = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-a", "parsed_text": RESUME_A, "injection_hits": []},
        ctx,
    )
    res_b = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-b", "parsed_text": RESUME_B, "injection_hits": []},
        ctx,
    )
    assert res_a.ok, res_a.error
    assert res_b.ok, res_b.error
    assert res_a.meta.prompt_version == "resume-extract@v0.1"
    assert len(res_a.meta.prompt_hash) == 64
    assert res_a.meta.asset_sha256 == resume_template_sha256()
    assert res_a.meta.mode == "mock"
    assert res_a.meta.tokens > 0
    assert res_a.meta.latency_ms >= 0

    # 不同输入 → 不同输出（不是固定 JSON）
    school_a = res_a.data["bundle"]["education"]["items"][0]["school"]
    school_b = res_b.data["bundle"]["education"]["items"][0]["school"]
    assert school_a == "北辰大学"
    assert school_b == "南山大学"
    assert school_a != school_b
    catalog_a = res_a.data["evidence_catalog"]
    catalog_b = res_b.data["evidence_catalog"]
    assert catalog_a and catalog_b
    assert any("张伟" in c["quote"] for c in catalog_a)
    assert any("李娜" in c["quote"] for c in catalog_b)
    assert not any("张伟" in c["quote"] for c in catalog_b)

    requests = [r for r in provider.requests if r.purpose == "resume_extract"]
    assert len(requests) == 2
    red_a, _ = build_llm_redacted_text(RESUME_A)
    red_b, _ = build_llm_redacted_text(RESUME_B)
    _assert_request_isolation(requests[0], doc_id="doc-a", redacted=red_a)
    _assert_request_isolation(requests[1], doc_id="doc-b", redacted=red_b)
    dumped = json.dumps([r.input_data for r in requests], ensure_ascii=False)
    for pii in ("张伟", "李娜", "13800138000", "13900139000", "zhangwei@example.com", "lina@example.com"):
        assert pii not in dumped
    for req in requests:
        user = req.messages[1]["content"]
        for pii in ("张伟", "李娜", "13800138000", "13900139000", "zhangwei@example.com", "lina@example.com"):
            assert pii not in user
        assert JOB["job_id"] not in user  # 不传岗位信息（input_data 键集已单独校验）

    # P2-1：extra job 字段在 registry input_schema 校验即被拒绝，不触发 handler/LLM 调用
    calls_before = len(provider.requests)
    rejected = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-with-job", "parsed_text": RESUME_A, "job": JOB},
        ctx,
    )
    assert rejected.ok is False
    assert rejected.error is not None and rejected.error.code == "INVALID_INPUT"
    assert "job" in rejected.error.message
    assert len(provider.requests) == calls_before

    # catalog 标准 ID、原文切片可逆、section_id 落在对应章节范围内
    by_id = {s["section_id"]: s for s in split_resume_for_extraction(RESUME_A, red_a)}
    for c in catalog_a:
        assert re.match(r"^ev:doc-a:[^:]+:\d+:\d+$", c["evidence_id"]), c
        assert c["doc_id"] == "doc-a"
        assert RESUME_A[c["char_start"] : c["char_end"]] == c["quote"]
        assert c["sha256"] == hashlib.sha256(c["quote"].encode("utf-8")).hexdigest()
        sec = by_id[c["section_id"]]
        assert sec["char_start"] <= c["char_start"] < c["char_end"] <= sec["char_end"]
        assert sec["category"] in SLOT_SECTION_CATEGORIES[c["slot"]]
        assert c["evidence_id"].split(":")[2] == c["field"]
    assert res_a.data["bundle"]["extra_sections"] == []
    assert res_a.data["evidence_meta"]["coverage_ok"] is True
    assert res_a.data["evidence_meta"]["total_chars"] == res_a.data["evidence_meta"]["covered_chars"] == len(RESUME_A)
    assert res_a.data["evidence_meta"]["evidence_unverified_count"] == 0


async def test_resume_extract_empty_resume_and_empty_sections(bundle):
    provider = MockProvider()
    registry = build_registry()
    ctx = _ctx(bundle, provider)

    res_empty = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-empty", "parsed_text": "", "llm_redacted_text": "", "injection_hits": []},
        ctx,
    )
    assert res_empty.ok, res_empty.error
    assert res_empty.data["sections_meta"] == []
    assert res_empty.data["section_coverage"]["ok"] is True
    assert res_empty.data["section_coverage"]["total_chars"] == 0
    assert res_empty.data["evidence_catalog"] == []
    assert res_empty.data["evidence_meta"]["section_count"] == 0
    assert res_empty.data["evidence_meta"]["evidence_verified_count"] == 0
    for slot in SLOT_NAMES:
        assert res_empty.data["bundle"][slot]["present"] is False

    # 空章节不伪造内容：已知类别但内容为空 → present:false，不计入 extra_sections
    empty_sections_text = "## 教育背景\n\n## 技能清单\n"
    res_secs = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-empty-secs", "parsed_text": empty_sections_text},
        ctx,
    )
    assert res_secs.ok, res_secs.error
    assert res_secs.data["bundle"]["education"]["present"] is False
    assert res_secs.data["bundle"]["skills"]["present"] is False
    assert res_secs.data["evidence_meta"]["section_count"] == 2
    assert res_secs.data["evidence_meta"]["extra_section_count"] == 0
    assert res_secs.data["bundle"]["extra_sections"] == []
    assert res_secs.data["evidence_catalog"] == []

    # 缺失章节合法 present:false，其余槽位保持空
    only_edu = "## 教育背景\n北辰大学 计算机科学与技术 本科 2014-2018\n"
    res_only = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-only-edu", "parsed_text": only_edu},
        ctx,
    )
    assert res_only.ok, res_only.error
    assert res_only.data["bundle"]["education"]["present"] is True
    assert res_only.data["bundle"]["skills"]["present"] is False
    assert res_only.data["bundle"]["self_evaluation"]["present"] is False
    assert res_only.data["evidence_meta"]["evidence_verified_count"] >= 1


async def test_resume_extract_english_fallback_and_extra_sections_original_slice(bundle):
    provider = MockProvider()
    registry = build_registry()
    ctx = _ctx(bundle, provider)

    english = (
        "Resume\n\n"
        "Education\n"
        "2014-2018 Bachelor of Computer Science, North University\n\n"
        "Experience\n"
        "2018-2022 Backend Engineer at Aurora Tech\n"
        "Built order services with Python and FastAPI.\n\n"
        "Skills\n"
        "Python, FastAPI, Redis\n"
    )
    res_en = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-en", "parsed_text": english},
        ctx,
    )
    assert res_en.ok, res_en.error
    assert res_en.data["bundle"]["education"]["present"] is True
    assert res_en.data["bundle"]["work_experience"]["present"] is True
    assert res_en.data["bundle"]["skills"]["present"] is True
    assert res_en.data["evidence_meta"]["evidence_verified_count"] >= 1
    assert res_en.data["evidence_meta"]["extra_section_count"] == 0
    # 英文简历不应因中文缺失而失败或回退成整体 fallback
    assert all(s["label"] for s in res_en.data["sections_meta"])

    # fallback 未归类章节由后端按原文补齐 extra_sections（text 不是 LLM 生成的改写/脱敏文本）
    fallback_text = "## 志愿经历\n姓名：王小明 电话：13800138000\n"
    res_fb = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-fb", "parsed_text": fallback_text},
        ctx,
    )
    assert res_fb.ok, res_fb.error
    extra = res_fb.data["bundle"]["extra_sections"]
    assert len(extra) == 1
    assert extra[0]["label"] == "志愿经历"
    assert extra[0]["section_id"] == "sec-001"
    assert extra[0]["text"] == fallback_text
    assert "王小明" in extra[0]["text"] and "13800138000" in extra[0]["text"]
    assert res_fb.data["sections_meta"][0]["category"] is None
    assert res_fb.data["sections_meta"][0]["source"] == "fallback"
    assert res_fb.data["evidence_meta"]["extra_section_count"] == 1
    assert res_fb.data["evidence_meta"]["coverage_ok"] is True

    # 该 fallback 章节送给 LLM 的 text_redacted 已脱敏（原文 PII 不进 LLM 输入）
    req_fb = [r for r in provider.requests if r.purpose == "resume_extract"][-1]
    sections_fb = req_fb.input_data["sections"]
    assert len(sections_fb) == 1
    assert "王小明" not in sections_fb[0]["text_redacted"]
    assert "13800138000" not in sections_fb[0]["text_redacted"]
    assert len(sections_fb[0]["text_redacted"]) == len(fallback_text)


async def test_resume_extract_mock_negative_markers_drop_count_and_structural_errors(bundle):
    provider = MockProvider()
    registry = build_registry()
    ctx = _ctx(bundle, provider)

    base_text = (
        "## 教育背景\n"
        "北辰大学 计算机科学与技术 本科 2014-2018\n"
        "\n"
        "## 技能清单\n"
        "熟练掌握 Python、FastAPI、Redis\n"
    )

    # 单条伪造 quote：整份成功、仅丢弃并计数，不生成伪造偏移
    bad_quote_text = base_text + "\nMOCK_NEG_EXTRACT_BAD_QUOTE\n"
    res_drop = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-bad-quote", "parsed_text": bad_quote_text},
        ctx,
    )
    assert res_drop.ok, res_drop.error
    meta_drop = res_drop.data["evidence_meta"]
    assert meta_drop["evidence_unverified_count"] == 1
    assert meta_drop["unverified_by_reason"].get("quote_not_found") == 1
    for c in res_drop.data["evidence_catalog"]:
        assert c["quote"] in bad_quote_text
        assert bad_quote_text[c["char_start"] : c["char_end"]] == c["quote"]

    # LLM 自造 extra_sections → 结构级拒绝
    res_extra = await registry.invoke(
        "resume-extract",
        {
            "doc_id": "doc-extra-neg",
            "parsed_text": base_text + "\nMOCK_NEG_EXTRACT_EXTRA_SECTIONS\n",
        },
        ctx,
    )
    assert not res_extra.ok
    assert res_extra.error.code == "RESUME_EVIDENCE_EXTRA_SECTIONS_FORBIDDEN"

    # schema 结构错误（未知顶层键）→ 结构化错误、不静默回退
    res_schema = await registry.invoke(
        "resume-extract",
        {
            "doc_id": "doc-bad-schema",
            "parsed_text": base_text + "\nMOCK_NEG_EXTRACT_BAD_SCHEMA\n",
        },
        ctx,
    )
    assert not res_schema.ok
    assert res_schema.error.code == "RESUME_EVIDENCE_SCHEMA_INVALID"
    assert res_schema.error.retryable is False

    # 缺槽位 → 结构错误
    res_missing = await registry.invoke(
        "resume-extract",
        {
            "doc_id": "doc-missing-slot",
            "parsed_text": base_text + "\nMOCK_NEG_EXTRACT_MISSING_SLOT\n",
        },
        ctx,
    )
    assert not res_missing.ok
    assert res_missing.error.code == "RESUME_EVIDENCE_SCHEMA_INVALID"

    # 非法 evidence.field → 协议层 schema 错误（不进入 catalog）
    res_field = await registry.invoke(
        "resume-extract",
        {
            "doc_id": "doc-bad-field",
            "parsed_text": base_text + "\nMOCK_NEG_EXTRACT_BAD_FIELD\n",
        },
        ctx,
    )
    assert not res_field.ok
    assert res_field.error.code == "RESUME_EVIDENCE_SCHEMA_INVALID"


# --------------------------------------------------------------------------- #
# 6. 图接线：结构失败显式 ERROR；resume-extract 只调用一次（蓝军复评不重抽）
# --------------------------------------------------------------------------- #
async def test_graph_resume_extract_structural_failure_marks_run_error(tmp_path: Path):
    settings = _settings(tmp_path)
    engine = ScreeningEngine(settings, provider=MockProvider(), registry=build_registry())
    bad_resume = (
        "## 教育背景\n"
        "北辰大学 计算机科学与技术 本科 2014-2018\n"
        "\nMOCK_NEG_EXTRACT_BAD_SCHEMA\n"
    )
    async with engine:
        result = await engine.start(
            "app-s2-struct-error",
            JOB,
            resume_text=bad_resume,
            resume_doc_id="resume:s2-struct-error",
        )
    assert result.status == "error"
    assert result.interrupted is False
    assert result.interrupt_payload is None
    err = str(result.state.get("error") or "")
    assert "resume_extract_failed" in err
    assert "RESUME_EVIDENCE_SCHEMA_INVALID" in err
    assert result.state.get("resume_extract_error") == err
    assert result.state.get("dimensions") is None

    db_path = tmp_path / "s2.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM step_runs WHERE application_id=?", ("app-s2-struct-error",)
            )
        ]
    finally:
        conn.close()
    match_rows = [r for r in rows if r["node"] == "match_draft"]
    assert len(match_rows) == 1
    assert "RESUME_EVIDENCE_SCHEMA_INVALID" in (match_rows[0]["error"] or "")
    assert not any(r["node"] in {"evidence_verify", "aggregate_score"} for r in rows)


# --------------------------------------------------------------------------- #
# 7. 报告元数据 helper 单元测试
# --------------------------------------------------------------------------- #
def test_report_metadata_helpers_map_catalog_to_dimension_and_filter_final_refs():
    catalog = [
        {
            "evidence_id": "ev:doc-u:work_experience.responsibilities:10:40",
            "doc_id": "doc-u",
            "field": "work_experience.responsibilities",
            "field_in_item": "responsibilities",
            "slot": "work_experience",
            "section_id": "sec-002",
            "section_label": "工作经历",
            "quote": "0123456789负责后端开发与性能优化交付成果",
            "char_start": 10,
            "char_end": 27,
        },
        {
            "evidence_id": "ev:doc-u:work_experience.achievements:30:90",
            "doc_id": "doc-u",
            "field": "work_experience.achievements",
            "field_in_item": "achievements",
            "slot": "work_experience",
            "section_id": "sec-002",
            "section_label": "工作经历",
            "quote": "x" * 60,
            "char_start": 30,
            "char_end": 90,
        },
    ]
    dim_quote = "负责后端开发与性能优化交付成果"
    dim_span = {
        "evidence_id": "ev:doc-u:dim:d01:10:27",
        "doc_id": "doc-u",
        "field": "dim:d01",
        "quote": dim_quote,
        "char_start": 10,
        "char_end": 27,
        "sha256": hashlib.sha256(dim_quote.encode("utf-8")).hexdigest(),
    }
    major_quote = "计算机科学与技术"
    major_span = {
        "evidence_id": "ev:doc-u:major:60:68",
        "doc_id": "doc-u",
        "field": "major",
        "quote": major_quote,
        "char_start": 60,
        "char_end": 68,
        "sha256": hashlib.sha256(major_quote.encode("utf-8")).hexdigest(),
    }
    gate_quote = "本科"
    gate_span = {
        "evidence_id": "ev:doc-u:degree_level:70:72",
        "doc_id": "doc-u",
        "field": "degree_level",
        "quote": gate_quote,
        "char_start": 70,
        "char_end": 72,
        "sha256": hashlib.sha256(gate_quote.encode("utf-8")).hexdigest(),
    }
    state = {
        "resume_doc_id": "doc-u",
        "profile": {"source_spans": [major_span]},
        "hard_gate": {"span": gate_span},
        "dimensions": [{"id": "d01", "span": dim_span}],
        "resume_evidence_bundle": {
            "evidence_catalog": catalog,
            "evidence_meta": {
                "schema_version": SCHEMA_VERSION,
                "template_version": TEMPLATE_VERSION,
                "extractor_version": "resume-extract@1.0.0",
                "taxonomy_version": "0.1.0",
                "taxonomy_hash": "a" * 64,
                "template_sha256": "b" * 64,
                "evidence_verified_count": 2,
                "evidence_unverified_count": 0,
            },
            "section_coverage": {"ok": True, "total_chars": 90, "covered_chars": 90},
        },
    }
    meta = _resume_report_metadata(
        state, [{"id": "d01", "span": dim_span}], [major_span], gate_span
    )
    assert meta["resume_schema_version"] == SCHEMA_VERSION
    assert meta["resume_template_version"] == TEMPLATE_VERSION
    assert meta["resume_extractor_version"] == "resume-extract@1.0.0"
    assert meta["resume_taxonomy_hash"] == "a" * 64
    assert meta["resume_template_hash"] == "b" * 64
    assert meta["section_coverage"]["ok"] is True
    assert meta["dimension_evidence_ids"] == {"d01": ["ev:doc-u:dim:d01:10:27"]}
    assert len(meta["catalog_dimension_map"]) == 1
    mapped = meta["catalog_dimension_map"][0]
    assert mapped["dimension_id"] == "d01"
    assert mapped["dimension_evidence_id"] == "ev:doc-u:dim:d01:10:27"
    # 选择包含 dim span 的最小 catalog 条目
    assert mapped["catalog_evidence_id"] == "ev:doc-u:work_experience.responsibilities:10:40"
    assert mapped["section_id"] == "sec-002"
    assert mapped["slot"] == "work_experience"
    assert mapped["field"] == "responsibilities"
    assert meta["evidence_map"]["ev:doc-u:dim:d01:10:27"]["section_id"] == "sec-002"
    assert meta["evidence_map"]["ev:doc-u:work_experience.responsibilities:10:40"]["slot"] == "work_experience"

    # P1-2：落库集合 = state 证据白名单（profile.source_spans + gate.span + dimensions[].span），
    # 不再只按 report.evidence_refs（dims+gate）过滤；catalog-only ID 不落库。
    report = {"evidence_refs": ["ev:doc-u:dim:d01:10:27", "ev:missing:ref"]}
    final = _final_referenced_spans(state, report)
    assert [s["evidence_id"] for s in final] == [
        "ev:doc-u:major:60:68",
        "ev:doc-u:degree_level:70:72",
        "ev:doc-u:dim:d01:10:27",
    ]
    assert [s["field"] for s in final] == ["major", "degree_level", "dim:d01"]
    assert all(s["doc_id"] == "doc-u" for s in final)
    catalog_ids = {c["evidence_id"] for c in catalog}
    assert not ({s["evidence_id"] for s in final} & catalog_ids)

    # P2-4：未匹配 catalog 的 span 只按覆盖章节回填 section，不按 category 猜测 slot（publications_patents 可能 publications/patents）
    pub_quote = "基于检索增强的简历筛选方法"
    pub_span = {
        "evidence_id": "ev:doc-pub:dim:d03:5:22",
        "doc_id": "doc-pub",
        "field": "dim:d03",
        "quote": pub_quote,
        "char_start": 5,
        "char_end": 22,
        "sha256": hashlib.sha256(pub_quote.encode("utf-8")).hexdigest(),
    }
    state_pub = {
        "resume_doc_id": "doc-pub",
        "profile": {"source_spans": [pub_span]},
        "hard_gate": {"span": None},
        "dimensions": [{"id": "d03", "span": pub_span}],
        "resume_evidence_bundle": {
            "evidence_catalog": [],
            "evidence_meta": {
                "schema_version": SCHEMA_VERSION,
                "template_version": TEMPLATE_VERSION,
                "extractor_version": "resume-extract@1.0.0",
                "taxonomy_version": "0.1.0",
                "taxonomy_hash": "a" * 64,
                "template_sha256": "b" * 64,
                "evidence_verified_count": 0,
                "evidence_unverified_count": 0,
            },
            "section_coverage": {
                "ok": True,
                "total_chars": 60,
                "covered_chars": 60,
                "sections": [
                    {
                        "section_id": "sec-pub",
                        "label": "论文专利",
                        "category": "publications_patents",
                        "char_start": 0,
                        "char_end": 60,
                        "char_len": 60,
                        "source": "rule",
                    }
                ],
            },
        },
    }
    meta_pub = _resume_report_metadata(state_pub, [{"id": "d03", "span": pub_span}], [pub_span], None)
    pub_ann = meta_pub["evidence_map"]["ev:doc-pub:dim:d03:5:22"]
    assert pub_ann["section_id"] == "sec-pub"
    assert pub_ann["section_label"] == "论文专利"
    assert pub_ann["slot"] == ""
    assert pub_ann["field"] == ""
    assert meta_pub["catalog_dimension_map"] == []


# --------------------------------------------------------------------------- #
# 8. 端到端：API → 报告元数据 → step_runs 白名单 → evidence_spans 白名单落库且幂等
# --------------------------------------------------------------------------- #
def test_api_resume_evidence_pipeline_metadata_audit_and_evidence_spans(tmp_path: Path):
    settings = _settings(tmp_path)
    db_path = tmp_path / "s2.sqlite"
    application = create_app(settings, provider=MockProvider(), registry=build_registry())
    app_id = "app-s2-e2e"

    with TestClient(application) as client:
        job_resp = client.post("/api/jobs", json=JOB)
        assert job_resp.status_code == 201, job_resp.text
        job = job_resp.json()["data"]["job"]

        up = client.post(
            "/api/resumes",
            files={"file": ("resume-s2-pii.md", PII_RESUME.encode("utf-8"), "text/markdown")},
            data={"job_id": job["job_id"]},
        )
        assert up.status_code == 201, up.text
        doc_id = up.json()["data"]["document"]["doc_id"]

        created = client.post(
            "/api/screenings",
            json={"job_id": job["job_id"], "resume_doc_id": doc_id, "application_id": app_id},
        )
        assert created.status_code == 201, created.text
        screen_data = created.json()["data"]
        assert screen_data["status"] == "awaiting_hr"
        assert (screen_data["interrupt"] or {}).get("gate") == "hr_gate"

        rep_resp = client.get(f"/api/screenings/{app_id}/report")
        assert rep_resp.status_code == 200, rep_resp.text
        rep = rep_resp.json()["data"]["report"]

        # 版本/哈希/覆盖守恒
        assert rep["resume_schema_version"] == SCHEMA_VERSION
        assert rep["resume_template_version"] == TEMPLATE_VERSION
        assert rep["resume_extractor_version"] == "resume-extract@1.0.0"
        assert rep["resume_taxonomy_version"] == "0.2.0"
        assert len(rep["resume_taxonomy_hash"]) == 64
        assert rep["resume_template_hash"] == resume_template_sha256()
        cov = rep["section_coverage"]
        assert cov["ok"] is True
        assert cov["total_chars"] == cov["covered_chars"] == len(PII_RESUME)
        assert sum(s["char_len"] for s in cov["sections"]) == cov["total_chars"]
        assert cov["section_count"] == len(cov["sections"])
        assert cov["sections"][-1]["label"] == "志愿经历"
        assert cov["sections"][-1]["category"] is None
        assert cov["extra_section_count"] == 1
        assert cov["coverage_gap_count"] == 0
        assert cov["coverage_gap_sections"] == []
        assert rep["evidence_verified_count"] > 0
        assert rep["evidence_unverified_count"] == 0

        # 加法元数据：catalog ↔ dimension 映射与证据注解
        ev_map = rep["evidence_map"]
        dim_ids = rep["dimension_evidence_ids"]
        dmap = rep["catalog_dimension_map"]
        assert ev_map and dim_ids and dmap
        assert rep["evidence_refs"]
        refs = list(rep["evidence_refs"])
        assert len(refs) == len(set(refs))
        for eid, ids in dim_ids.items():
            assert ids and all(eid2 in ev_map for eid2 in ids)
        for entry in dmap:
            assert entry["dimension_id"] in dim_ids
            assert entry["dimension_evidence_id"] in dim_ids[entry["dimension_id"]]
            assert entry["catalog_evidence_id"] in ev_map
            assert entry["catalog_evidence_id"] not in refs
            assert ev_map[entry["dimension_evidence_id"]]["slot"] == entry["slot"]
            assert entry["section_id"].startswith("sec-")
            assert entry["slot"] in SLOT_NAMES
        # 最终引用 span（dim/gate/profile 白名单）与 catalog-only ID 不混淆
        assert set(dim_ids.keys()) <= {d["id"] for d in rep["dimensions"] if d.get("span")}
        assert set(ev_map) >= set(refs) | {e["catalog_evidence_id"] for e in dmap}

        # 通过 HR 决策后落报告与 evidence_spans
        decided = client.post(
            "/api/decisions",
            json={
                "application_id": app_id,
                "decision": "通过",
                "reason": "证据充分，进入面试",
                "operator": "hr-s2",
            },
        )
        assert decided.status_code == 200, decided.text
        assert decided.json()["data"]["status"] == "completed"

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        step_rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM step_runs WHERE application_id=?", (app_id,))
        ]
        span_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT evidence_id, doc_id, field, quote, char_start, char_end, sha256, created_at "
                "FROM evidence_spans WHERE doc_id=?",
                (doc_id,),
            )
        ]
        report_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT report_json FROM match_reports WHERE application_id=?", (app_id,)
            )
        ]
    finally:
        conn.close()

    # match_reports.report_json 携带同一套加法元数据
    assert len(report_rows) == 1
    stored_rep = json.loads(report_rows[0]["report_json"])
    for key in (
        "resume_schema_version",
        "resume_template_version",
        "resume_extractor_version",
        "resume_taxonomy_version",
        "resume_taxonomy_hash",
        "resume_template_hash",
        "section_coverage",
        "evidence_verified_count",
        "evidence_unverified_count",
        "dimension_evidence_ids",
        "evidence_map",
        "catalog_dimension_map",
    ):
        assert stored_rep[key] == rep[key], key

    # P1-2：evidence_spans 落 state 证据白名单内全部 span（profile.source_spans + dims + gate），
    # 不再只按 report.evidence_refs（dims+gate）过滤；catalog-only ID 仍不得落库。
    stored_ids = {r["evidence_id"] for r in span_rows}
    refs_set = set(rep["evidence_refs"])
    assert refs_set <= stored_ids
    profile_extra_ids = stored_ids - refs_set
    assert len(profile_extra_ids) == 2
    extra_by_field = {
        r["evidence_id"].split(":")[2]: r for r in span_rows if r["evidence_id"] in profile_extra_ids
    }
    assert set(extra_by_field) == {"major", "skills"}
    for extra_field, extra_row in extra_by_field.items():
        assert extra_row["doc_id"] == doc_id
        assert extra_row["quote"]
        assert PII_RESUME[extra_row["char_start"] : extra_row["char_end"]] == extra_row["quote"], extra_field
    assert len(span_rows) == len(refs_set) + 2
    catalog_only_ids = {e["catalog_evidence_id"] for e in dmap} - refs_set
    assert catalog_only_ids
    assert not (stored_ids & catalog_only_ids)
    for r in span_rows:
        assert r["doc_id"] == doc_id
        assert r["field"] and r["quote"] and len(r["sha256"]) == 64
        assert r["char_end"] - r["char_start"] == len(r["quote"])
        assert r["evidence_id"].startswith(f"ev:{doc_id}:")

    # step_runs 全部审计：白名单不含原文/items/quote/PII
    assert step_rows
    raw_pii = ("李雷", "13800138000", "lilei@example.com")
    for row in step_rows:
        assert row["mode"] == "mock"
        assert row["node"]
        blob = (row["output_json"] or "") + (row["error"] or "")
        for value in raw_pii:
            assert value not in blob, (row["node"], value)
        for forbidden_key in (
            '"parsed_text"',
            '"quote"',
            '"items"',
            '"bundle"',
            '"evidence_catalog"',
            '"extra_sections"',
        ):
            assert forbidden_key not in blob, (row["node"], forbidden_key)

    md_rows = [r for r in step_rows if r["node"] == "match_draft"]
    assert len(md_rows) == 1
    md_row = md_rows[0]
    assert md_row["prompt_version"] == "match-score@v0.2"
    md_out = json.loads(md_row["output_json"])
    skills = {s["skill"]: s for s in md_out["skills"]}
    assert set(skills) == {"resume-extract", "match-score", "evidence-audit"}
    re_meta = skills["resume-extract"]
    assert re_meta["ok"] is True
    assert re_meta["prompt_version"] == "resume-extract@v0.1"
    assert len(re_meta["prompt_hash"]) == 64
    assert re_meta["asset_sha256"] == resume_template_sha256()
    assert re_meta["mode"] == "mock"
    assert re_meta["tokens"] > 0
    assert re_meta["latency_ms"] >= 0
    assert skills["match-score"]["ok"] is True
    assert skills["match-score"]["prompt_version"] == "match-score@v0.2"
    assert skills["match-score"]["asset_sha256"] == ""
    # S3 独立证据审计：版本/hash 入白名单，仅结论/置信度，无 quote/原文/PII
    assert skills["evidence-audit"]["ok"] is True
    assert skills["evidence-audit"]["prompt_version"] == "evidence-audit@v0.1"
    assert len(skills["evidence-audit"]["prompt_hash"]) == 64
    assert skills["evidence-audit"]["mode"] == "mock"
    audit_meta = md_out["result"]["evidence_audit"]
    assert audit_meta["status"] == "verified"
    assert audit_meta["supported"] is True
    assert audit_meta["verdict"] == "pass"
    assert audit_meta["rubric_version"] == "evidence-dimensions-v1"
    assert audit_meta["threshold_band"] == "medium"
    assert audit_meta["heuristic"] is True
    assert audit_meta["checks_count"] >= 1
    assert audit_meta["prompt_version"] == "evidence-audit@v0.1"
    assert len(audit_meta["prompt_hash"]) == 64

    res_meta = md_out["result"]["resume_evidence"]
    assert res_meta["schema_version"] == SCHEMA_VERSION
    assert res_meta["template_version"] == TEMPLATE_VERSION
    assert res_meta["extractor_version"] == "resume-extract@1.0.0"
    assert res_meta["taxonomy_version"] == "0.2.0"
    assert res_meta["template_sha256"] == resume_template_sha256()
    assert res_meta["section_count"] == cov["section_count"]
    assert res_meta["extra_section_count"] == 1
    assert res_meta["evidence_verified_count"] == rep["evidence_verified_count"]
    assert res_meta["evidence_unverified_count"] == 0
    assert res_meta["coverage_gap_count"] == 0
    assert res_meta["coverage_ok"] is True
    assert res_meta["total_chars"] == res_meta["covered_chars"] == len(PII_RESUME)
    assert res_meta["unverified_by_reason"] == {}
    # match_draft 节点尚无最终 match_report（聚合在 aggregate_score），其摘要字段在下方断言。

    agg_rows = [r for r in step_rows if r["node"] == "aggregate_score"]
    assert agg_rows
    agg_report = json.loads(agg_rows[0]["output_json"])["result"]["match_report"]
    assert agg_report["resume_schema_version"] == SCHEMA_VERSION
    assert agg_report["resume_template_version"] == TEMPLATE_VERSION
    assert agg_report["resume_extractor_version"] == "resume-extract@1.0.0"
    assert agg_report["resume_taxonomy_version"] == "0.2.0"
    assert agg_report["resume_template_hash"] == resume_template_sha256()
    assert agg_report["section_count"] == cov["section_count"]
    assert agg_report["extra_section_count"] == 1
    assert agg_report["evidence_verified_count"] == rep["evidence_verified_count"]
    assert agg_report["evidence_unverified_count"] == 0

    # 幂等：同一批最终 span 再保存返回 0，行数不变
    async def _resave(rows: list[dict]) -> int:
        store = await BusinessStore.open(db_path)
        try:
            return await store.save_evidence_spans(rows)
        finally:
            await store.close()

    first = asyncio.run(_resave(span_rows))
    second = asyncio.run(_resave(span_rows))
    assert first == 0
    assert second == 0
    conn = sqlite3.connect(str(db_path))
    try:
        count = conn.execute(
            "SELECT COUNT(*) FROM evidence_spans WHERE doc_id=?", (doc_id,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert count == len(span_rows)


async def test_engine_evidence_spans_match_state_whitelist_and_retry_after_partial_write(
    tmp_path: Path,
):
    """P1-2：引擎持久化的 span 集合必须等于 state 白名单（含 profile major/skills），且可幂等重放恢复。"""
    settings = _settings(tmp_path)
    db_path = tmp_path / "s2.sqlite"
    doc_id = "doc-s2-engine"
    app_id = "app-s2-engine"
    engine = ScreeningEngine(settings, provider=MockProvider(), registry=build_registry())
    async with engine:
        await engine.store.save_document(
            {
                "doc_id": doc_id,
                "kind": "resume",
                "source_channel": "upload",
                "filename": "resume-engine.md",
                "sha256": hashlib.sha256(PII_RESUME.encode("utf-8")).hexdigest(),
                "parser": "markdown",
                "parse_status": "parsed",
                "injection_hits": [],
            }
        )
        started = await engine.start(
            app_id, JOB, resume_text=PII_RESUME, resume_doc_id=doc_id
        )
        assert started.status == "awaiting_hr" and started.interrupted
        state = started.state
        evidence_ids = list(state["evidence_ids"])
        assert evidence_ids and len(evidence_ids) == len(set(evidence_ids))
        refs_set = set(state["match_report"]["evidence_refs"])
        assert refs_set <= set(evidence_ids)
        assert len(evidence_ids) == len(refs_set) + 2

        # 待定决策会持久化报告与 state 白名单 span（随后再次挂起）
        held = await engine.resume(
            app_id,
            {"decision": "待定", "reason": "补充材料后再评估", "operator": "hr-s2"},
        )
        assert held.interrupted and held.status == "awaiting_hr"
        assert set(held.state["evidence_ids"]) == set(evidence_ids)

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT evidence_id, doc_id, field, quote, char_start, char_end, sha256, created_at "
                "FROM evidence_spans WHERE doc_id=?",
                (doc_id,),
            )
        ]
    finally:
        conn.close()
    stored_ids = {r["evidence_id"] for r in rows}
    assert stored_ids == set(evidence_ids)
    fields = {r["field"] for r in rows}
    assert {"major", "skills", "dim:d01", "dim:d02"} <= fields
    assert any(r["field"] == "degree_level" for r in rows)
    # 非白名单 / catalog-only 证据不得落库
    assert not any(
        r["evidence_id"].split(":")[2].startswith(("work_experience.", "education.", "skills.", "basic_info."))
        for r in rows
    )

    async def _resave(spans: list[dict]) -> int:
        store = await BusinessStore.open(db_path)
        try:
            return await store.save_evidence_spans(spans)
        finally:
            await store.close()

    assert await _resave(rows) == 0
    # 模拟部分写入失败/丢行后重试：仅补齐缺失行，不重复覆盖
    victim = rows[0]["evidence_id"]
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("DELETE FROM evidence_spans WHERE evidence_id=?", (victim,))
        conn.commit()
    finally:
        conn.close()
    assert await _resave(rows) == 1
    assert await _resave(rows) == 0
    conn = sqlite3.connect(str(db_path))
    try:
        restored = {
            r[0]
            for r in conn.execute(
                "SELECT evidence_id FROM evidence_spans WHERE doc_id=?", (doc_id,)
            )
        }
    finally:
        conn.close()
    assert restored == set(evidence_ids)


async def test_save_evidence_spans_skips_unregistered_synthetic_doc(tmp_path: Path):
    """合成 doc_id 不在 documents 表时跳过落库（不因外键失败影响 HR 决策）。"""
    db_path = tmp_path / "s2-synthetic.sqlite"
    store = await BusinessStore.open(db_path)
    try:
        spans = [
            {
                "evidence_id": "ev:resume:1:dim:d01:0:4",
                "doc_id": "resume:1",
                "field": "dim:d01",
                "quote": "测试",
                "char_start": 0,
                "char_end": 2,
                "sha256": hashlib.sha256("测试".encode("utf-8")).hexdigest(),
            }
        ]
        assert await store.save_evidence_spans(spans) == 0
        cur = await store._conn.execute("SELECT COUNT(*) FROM evidence_spans")
        row = await cur.fetchone()
        assert row[0] == 0
    finally:
        await store.close()
