"""证据 v2 · P0 真实模式简历抽取 schema 修复回归测试。

覆盖：
- Prompt v0.2 / 冻结模板原字节 / manifest 版本与 hash 契约（list[str] 字段显式声明）；
- 可选 list[str] 字段确定性无损归一：单字符串→单元素数组、null→[]、返回副本不修改输入；
- 对象/数字/浮点/布尔/混合数组/必填非空字段 skills.items 一律显式失败（不静默降级）；
- handler 校验失败最多重试 1 次（仅 RESUME_EVIDENCE_SCHEMA_INVALID），错误摘要仅 loc+reason 且脱敏，
  tokens 累加、重试计数入 evidence_meta 与 step_runs 白名单；
- 运行错误脱敏摘要（后端 API/读取模型）与前端展示契约（只展示错误码+固定短中文提示）。
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest

from app.api.app import _decode_run_row, _screening_view
from app.core.error_summary import ERROR_HINTS, sanitize_schema_feedback, summarize_run_error
from app.domain.enums import DegreeLevel, LLMMode
from app.skills.scenario1 import _degree_quote_matches
from app.domain.resume_evidence import (
    EXTRACTION_META_LIST_FIELDS,
    NON_EMPTY_LIST_FIELDS,
    SCHEMA_VERSION,
    SLOT_LIST_FIELDS,
    TEMPLATE_VERSION,
    ResumeEvidenceValidationError,
    validate_resume_bundle,
)
from app.engine.service import EngineResult
from app.engine.step_recorder import _summarize_result
from app.providers.llm import LLMRequest, LLMResponse
from app.services.pii import build_llm_redacted_text
from app.services.resume_evidence import (
    build_resume_extraction_input,
    extract_and_validate,
    load_resume_template,
    normalize_resume_bundle_lists,
    resume_template_sha256,
    split_resume_for_extraction,
)
from app.skills import SkillContext, build_registry
from app.skills.manifest import default_manifest_dir, load_manifests_dir

REPO_ROOT = Path(__file__).resolve().parent.parent
FROZEN_TEMPLATE_SHA256 = "559f489624ea992e4fbf671d5949e9812ae77858819b46e1b2a9d4d9d7585b80"
RESUME_P0 = (
    "## 教育背景\n"
    "北辰大学 计算机科学与技术 本科 2014-2018\n"
    "\n## 工作经历\n"
    "极光科技有限公司 后端开发工程师 2018-2022\n"
    "负责订单系统开发，使用 Python。\n"
)


# --------------------------------------------------------------------------- #
# 构造辅助
# --------------------------------------------------------------------------- #
def _fixture_text() -> tuple[str, str, list[dict[str, Any]]]:
    redacted, _ = build_llm_redacted_text(RESUME_P0)
    sections = split_resume_for_extraction(RESUME_P0, redacted)
    return RESUME_P0, redacted, sections


def _base_raw() -> dict[str, Any]:
    """含一段教育+工作经历的合法简历证据输出（工作经历三个数组字段按真实模型常见错误给出）。"""
    return {
        "schema_version": SCHEMA_VERSION,
        "template_version": TEMPLATE_VERSION,
        "basic_info": {"present": False, "items": []},
        "education": {
            "present": True,
            "items": [
                {
                    "school": "北辰大学",
                    "major": "计算机科学与技术",
                    "degree": "本科",
                    "start": "2014",
                    "end": "2018",
                    "highlights": "主修数据结构与算法",  # 单字符串：应归一为单元素数组
                    "evidence": [
                        {"quote": "北辰大学", "section_id": "sec-001", "field": "school"},
                    ],
                }
            ],
        },
        "work_experience": {
            "present": True,
            "items": [
                {
                    "company": "极光科技有限公司",
                    "role": "后端开发工程师",
                    "start": "2018",
                    "end": "2022",
                    "responsibilities": "负责订单系统开发",  # 单字符串：应归一为单元素数组，不切分
                    "achievements": None,  # 可选字段 null：应归一为 []
                    "tech_stack": "Python, FastAPI",  # 单字符串：不切分，保持一个元素
                    "evidence": [
                        {"quote": "极光科技有限公司", "section_id": "sec-002", "field": "company"},
                    ],
                }
            ],
        },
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
            "language": "zh",
            "missing_sections": [],
            "warnings": [],
            "confidence": 0.8,
        },
    }


def _run_extract(raw: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    text, redacted, sections = _fixture_text()
    return extract_and_validate(
        raw,
        doc_id="doc-p0",
        parsed_text=text,
        llm_redacted_text=redacted,
        sections=sections,
        extractor_version="resume-extract@1.0.1",
        **kwargs,
    )


def _assert_schema_invalid(raw: dict[str, Any]) -> ResumeEvidenceValidationError:
    with pytest.raises(ResumeEvidenceValidationError) as exc_info:
        _run_extract(raw)
    exc = exc_info.value
    assert exc.code == "RESUME_EVIDENCE_SCHEMA_INVALID"
    return exc


class ScriptedProvider:
    """按脚本依次返回简历抽取响应（仅用于验证重试/tokens 等自动化契约）。"""

    mode = LLMMode.MOCK

    def __init__(self, responses: list[tuple[Any, int]]):
        self.responses = list(responses)
        self.model = "scripted-p0"
        self.requests: list[LLMRequest] = []

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        idx = min(len(self.requests) - 1, len(self.responses) - 1)
        payload, tokens = self.responses[idx]
        content = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        return LLMResponse(content=content, model=self.model, tokens=tokens, mode=self.mode)


def _ctx(bundle: Any, provider: ScriptedProvider) -> SkillContext:
    return SkillContext(provider=provider, bundle=bundle, trace_id="trace-p0")


# --------------------------------------------------------------------------- #
# 1. 冻结模板 / manifest / Prompt v0.2 契约
# --------------------------------------------------------------------------- #
def test_frozen_template_bytes_and_list_field_declarations_in_prompt():
    asset_path = REPO_ROOT / "app" / "skills" / "assets" / "resume-template-v1.json"
    import hashlib

    digest = hashlib.sha256(asset_path.read_bytes()).hexdigest()
    assert digest == FROZEN_TEMPLATE_SHA256
    assert resume_template_sha256() == FROZEN_TEMPLATE_SHA256
    asset = load_resume_template()
    assert asset["schema_version"] == SCHEMA_VERSION
    assert asset["template_version"] == TEMPLATE_VERSION
    # 冻结模板资产不得被注入数组类型扩展键（字段类型规则由代码侧 + Prompt 承载）
    assert "field_types" not in asset
    assert "array_field_rules" not in asset

    manifests = {m.name: m for m in load_manifests_dir(default_manifest_dir())}
    m = manifests["resume-extract"]
    assert m.version == "1.0.1"
    assert m.prompt_version == "resume-extract@v0.3"
    assert m.asset_sha256 == FROZEN_TEMPLATE_SHA256

    prompt_path = REPO_ROOT / "prompts" / "resume-extract.jinja2"
    prompt = prompt_path.read_text(encoding="utf-8")
    assert 'version: "v0.3"' in prompt
    assert "resume-extract@v0.1" not in prompt
    assert "field_types" not in prompt and "array_field_rules" not in prompt
    assert "list[str]" in prompt
    assert "字符串数组" in prompt
    assert "空数组" in prompt and "[]" in prompt
    # 每个 list[str] 字段路径必须在 Prompt 中显式声明
    for slot, fields in SLOT_LIST_FIELDS.items():
        collection = "groups" if slot == "skills" else "items"
        for field in fields:
            assert f"{slot}.{collection}[].{field}" in prompt, f"缺少字段声明: {slot}.{collection}[].{field}"
    for field in EXTRACTION_META_LIST_FIELDS:
        assert f"extraction_meta.{field}" in prompt
    assert NON_EMPTY_LIST_FIELDS == frozenset({("skills", "items")})
    assert "必填非空数组字段" in prompt and "skills.groups[].items" in prompt
    # 禁止类型声明齐全
    for forbidden_desc in ("单个字符串", "对象", "数字", "布尔", "null", "混合类型数组"):
        assert forbidden_desc in prompt, f"Prompt 缺少禁止类型声明: {forbidden_desc}"

    # 构造给 LLM 的输入仍只含 doc_id/sections/template_schema，模板为原样副本
    _text, _redacted, sections = _fixture_text()
    llm_input = build_resume_extraction_input("doc-p0", sections, load_resume_template())
    assert set(llm_input) == {"doc_id", "sections", "template_schema"}
    assert llm_input["template_schema"] == asset
    assert "field_types" not in llm_input["template_schema"]
    assert "array_field_rules" not in llm_input["template_schema"]


# --------------------------------------------------------------------------- #
# 2. 确定性无损归一：单字符串→单元素数组、null→[]、返回副本
# --------------------------------------------------------------------------- #
def test_normalize_single_string_and_null_returns_independent_copy():
    raw = _base_raw()
    raw["extraction_meta"]["missing_sections"] = None
    raw["extraction_meta"]["warnings"] = "模型提示：学历时间完整"  # 单字符串→单元素数组
    raw["project_experience"] = {
        "present": True,
        "items": [
            {
                "name": "订单平台",
                "background": "订单系统重构",
                "responsibilities": "负责核心链路",
                "achievements": None,
                "tech_stack": "Python, Redis",
                "links": None,
                "evidence": [{"quote": "负责订单系统开发", "section_id": "sec-002", "field": "responsibilities"}],
            }
        ],
    }
    raw["publications"] = {
        "present": True,
        "items": [
            {
                "title": "论文",
                "authors": "张三、李四",
                "evidence": [{"quote": "极光科技有限公司", "section_id": "sec-002", "field": "title"}],
            }
        ],
    }
    raw["patents"] = {
        "present": True,
        "items": [
            {
                "title": "专利",
                "authors": None,
                "evidence": [{"quote": "极光科技有限公司", "section_id": "sec-002", "field": "title"}],
            }
        ],
    }
    snapshot = copy.deepcopy(raw)

    out = normalize_resume_bundle_lists(raw)
    # 输入不被修改且输出为独立副本
    assert raw == snapshot
    assert out is not raw
    edu = out["education"]["items"][0]
    assert edu["highlights"] == ["主修数据结构与算法"]
    work = out["work_experience"]["items"][0]
    assert work["responsibilities"] == ["负责订单系统开发"]
    assert work["achievements"] == []
    # 不切分："Python, FastAPI" 仍为单个元素
    assert work["tech_stack"] == ["Python, FastAPI"]
    proj = out["project_experience"]["items"][0]
    assert proj["responsibilities"] == ["负责核心链路"]
    assert proj["achievements"] == []
    assert proj["tech_stack"] == ["Python, Redis"]
    assert proj["links"] == []
    pub = out["publications"]["items"][0]
    assert pub["authors"] == ["张三、李四"]
    assert out["patents"]["items"][0]["authors"] == []
    assert out["extraction_meta"]["missing_sections"] == []
    assert out["extraction_meta"]["warnings"] == ["模型提示：学历时间完整"]
    # 修改副本不影响原输入
    out["work_experience"]["items"][0]["responsibilities"].append("额外")
    assert raw["work_experience"]["items"][0]["responsibilities"] == "负责订单系统开发"


def test_normalize_then_extract_and_validate_success_preserves_evidence_and_frozen_meta():
    raw = _base_raw()
    raw["education"]["items"][0]["highlights"] = None
    raw["extraction_meta"]["warnings"] = None
    raw["extraction_meta"]["missing_sections"] = None
    snapshot = copy.deepcopy(raw)

    res = _run_extract(raw, retry_count=0)
    # 输入对象未被原地改写
    assert raw == snapshot
    bundle = res["bundle"]
    edu = bundle["education"]["items"][0]
    assert edu["highlights"] == []
    work = bundle["work_experience"]["items"][0]
    assert work["responsibilities"] == ["负责订单系统开发"]
    assert work["achievements"] == []
    assert work["tech_stack"] == ["Python, FastAPI"]
    assert bundle["extraction_meta"] == {
        "language": "zh",
        "missing_sections": [],
        "warnings": [],
        "confidence": 0.8,
    }
    # 运行态重试审计只落 evidence_meta，不污染冻结的 LLM extraction_meta
    assert "retry_count" not in bundle["extraction_meta"]
    assert res["evidence_meta"]["retry_count"] == 0
    assert res["evidence_meta"]["retry_error_code"] == ""
    assert res["evidence_meta"]["retry_error_summary"] == ""
    assert res["evidence_meta"]["coverage_ok"] is True
    # 证据回验仍生效：catalog 含按原文回验后的教育/工作证据
    assert res["evidence_catalog"]
    assert any(c["slot"] == "work_experience" for c in res["evidence_catalog"])


# --------------------------------------------------------------------------- #
# 3. 非法类型严格失败（对象/数字/浮点/布尔/混合数组/必填非空）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r["education"]["items"][0].__setitem__("highlights", {"text": "对象"}),
        lambda r: r["education"]["items"][0].__setitem__("highlights", 7),
        lambda r: r["education"]["items"][0].__setitem__("highlights", True),
        lambda r: r["education"]["items"][0].__setitem__("highlights", ["合法", 3]),
        lambda r: r["education"]["items"][0].__setitem__("highlights", [None]),
        lambda r: r["work_experience"]["items"][0].__setitem__("responsibilities", {"a": "b"}),
        lambda r: r["work_experience"]["items"][0].__setitem__("achievements", 123),
        lambda r: r["work_experience"]["items"][0].__setitem__("tech_stack", 1.5),
        lambda r: r["work_experience"]["items"][0].__setitem__("tech_stack", ["Python", {"k": "v"}]),
        lambda r: r["work_experience"]["items"][0].__setitem__("responsibilities", [1, 2]),
    ],
)
def test_optional_list_fields_reject_object_number_bool_mixed(mutate):
    raw = _base_raw()
    mutate(raw)
    _assert_schema_invalid(raw)


def test_skills_items_required_non_empty_no_normalization():
    """必填非空字段 skills.groups[].items：单字符串/null/空数组/空白元素均显式失败。"""
    cases: list[Any] = ["Python", None, [], "", [""], ["Python", 1], {"lang": "Python"}, 3]
    for bad_items in cases:
        raw = _base_raw()
        raw["skills"] = {
            "present": True,
            "groups": [
                {
                    "category": "后端",
                    "items": bad_items,
                    "evidence": [{"quote": "Python", "section_id": "sec-002", "field": "items"}],
                }
            ],
        }
        exc = _assert_schema_invalid(raw)
        # 重试反馈中不得回显原始值
        assert "Python" not in exc.loc_reason_summary() or bad_items in (["Python", 1],)
    # 合法非空字符串数组可通过
    raw = _base_raw()
    raw["skills"] = {
        "present": True,
        "groups": [
            {
                "category": "后端",
                "items": ["Python", "FastAPI"],
                "evidence": [{"quote": "Python", "section_id": "sec-002", "field": "items"}],
            }
        ],
    }
    res = _run_extract(raw)
    assert res["bundle"]["skills"]["groups"][0]["items"] == ["Python", "FastAPI"]


def test_extraction_meta_list_fields_reject_non_string_and_mixed():
    for field in EXTRACTION_META_LIST_FIELDS:
        for bad in ({"x": 1}, 12, [1], ["ok", {"x": "y"}]):
            raw = _base_raw()
            raw["extraction_meta"][field] = bad
            _assert_schema_invalid(raw)
        # 单字符串可无损归一
        raw = _base_raw()
        raw["extraction_meta"][field] = "单条提示"
        res = _run_extract(raw)
        assert res["bundle"]["extraction_meta"][field] == ["单条提示"]


def test_invalid_enum_field_value_not_echoed_in_validation_error():
    raw = _base_raw()
    raw["work_experience"]["items"][0]["evidence"][0]["field"] = "13800138000 敏感字段"
    exc = _assert_schema_invalid(raw)
    assert "13800138000" not in exc.message
    assert "13800138000" not in exc.loc_reason_summary()
    assert "敏感字段" not in exc.loc_reason_summary()
    assert "work_experience" in exc.loc_reason_summary()


# --------------------------------------------------------------------------- #
# 4. Handler：失败最多重试 1 次、错误摘要脱敏、tokens 累加、审计落盘
# --------------------------------------------------------------------------- #
async def test_handler_retry_once_on_schema_invalid_then_success(bundle):
    bad = _base_raw()
    bad["work_experience"]["items"][0]["responsibilities"] = {"违规": "13800138000"}
    good = _base_raw()
    provider = ScriptedProvider([(bad, 111), (good, 222)])
    registry = build_registry()
    res = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-p0-real", "parsed_text": RESUME_P0, "injection_hits": []},
        _ctx(bundle, provider),
    )
    assert res.ok, res.error
    assert len(provider.requests) == 2
    # tokens 跨两次调用累加，模型/Prompt 版本如实记录
    assert res.meta.tokens == 333
    assert res.meta.model == "scripted-p0"
    assert res.meta.prompt_version == "resume-extract@v0.3"
    assert len(res.meta.prompt_hash) == 64
    # 归一化后的字段正确
    work = res.data["bundle"]["work_experience"]["items"][0]
    assert work["responsibilities"] == ["负责订单系统开发"]
    assert work["achievements"] == []
    assert work["tech_stack"] == ["Python, FastAPI"]
    # 重试审计：仅计数/错误码/脱敏 loc+reason 摘要
    meta = res.data["evidence_meta"]
    assert meta["retry_count"] == 1
    assert meta["retry_error_code"] == "RESUME_EVIDENCE_SCHEMA_INVALID"
    summary = meta["retry_error_summary"]
    assert "responsibilities" in summary
    assert "13800138000" not in summary and "违规" not in summary
    assert "retry_count" not in res.data["bundle"]["extraction_meta"]
    # 第二次请求仍走完整校验：input_data 不变，仅在 user prompt 末尾追加脱敏重试提示
    first, second = provider.requests
    assert first.input_data == second.input_data
    assert first.messages[0] == second.messages[0]
    assert first.messages[1]["content"] == second.messages[1]["content"].split(
        "\n\n【上一次输出未通过 resume-template-v1 校验"
    )[0]
    extra = second.messages[1]["content"][len(first.messages[1]["content"]) :]
    assert "RESUME_EVIDENCE_SCHEMA_INVALID" in extra
    assert "错误摘要" in extra and summary in extra
    assert "skills.groups[].items" in extra and "[]" in extra
    assert "13800138000" not in second.messages[1]["content"]
    assert "违规" not in second.messages[1]["content"]


async def test_handler_second_schema_failure_raises_with_accumulated_tokens(bundle):
    bad1 = _base_raw()
    bad1["work_experience"]["items"][0]["responsibilities"] = {"a": 1}
    bad2 = _base_raw()
    bad2["education"]["items"][0]["highlights"] = 123
    provider = ScriptedProvider([(bad1, 111), (bad2, 222)])
    registry = build_registry()
    res = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-p0-fail", "parsed_text": RESUME_P0, "injection_hits": []},
        _ctx(bundle, provider),
    )
    assert res.ok is False
    assert res.error is not None and res.error.code == "RESUME_EVIDENCE_SCHEMA_INVALID"
    assert res.error.message.startswith("简历证据输出不符合 resume-template-v1:")
    # 重试上限为 1：总共只调用 2 次
    assert len(provider.requests) == 2
    assert res.meta.tokens == 333
    assert res.meta.model == "scripted-p0"
    assert res.meta.prompt_version == "resume-extract@v0.3"
    assert len(res.meta.prompt_hash) == 64
    # 第二次错误摘要包含第二轮的 loc+reason，且不包含第一轮对象值/PII
    second_user = provider.requests[1].messages[1]["content"]
    assert "highlights" in second_user
    assert "111" not in second_user and "333" not in second_user


async def test_handler_second_schema_failure_carries_failure_retry_audit(bundle):
    """P2-3：二次 schema 失败也必须保留失败态最小重试审计（计数/错误码/脱敏 loc+reason）。"""
    bad1 = _base_raw()
    bad1["work_experience"]["items"][0]["responsibilities"] = {"secret": "13800138000"}
    bad2 = _base_raw()
    bad2["education"]["items"][0]["highlights"] = 123
    provider = ScriptedProvider([(bad1, 111), (bad2, 222)])
    registry = build_registry()
    res = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-p0-fail-audit", "parsed_text": RESUME_P0, "injection_hits": []},
        _ctx(bundle, provider),
    )
    assert res.ok is False
    assert res.error is not None and res.error.code == "RESUME_EVIDENCE_SCHEMA_INVALID"
    assert len(provider.requests) == 2
    assert res.meta.tokens == 333
    audit = res.error.audit["resume_evidence_meta"]
    assert audit["failed"] is True
    assert audit["retry_count"] == 1
    assert audit["retry_error_code"] == "RESUME_EVIDENCE_SCHEMA_INVALID"
    summary = audit["retry_error_summary"]
    assert "responsibilities" in summary
    assert "13800138000" not in summary and "secret" not in summary
    # 错误信封序列化保留 audit 字段，但不含原文/PII
    dumped = json.dumps(res.error.model_dump(mode="json"), ensure_ascii=False)
    assert "13800138000" not in dumped and "secret" not in dumped
    # step_runs 白名单只收计数/错误码/脱敏摘要，失败态字段不泄漏到摘要
    step = _summarize_result({"resume_evidence_meta": audit, "thread_id": "t-p0-fail"})
    ev = step["resume_evidence"]
    assert ev["retry_count"] == 1
    assert ev["retry_error_code"] == "RESUME_EVIDENCE_SCHEMA_INVALID"
    assert "13800138000" not in json.dumps(step, ensure_ascii=False)
    assert "failed" not in ev


async def test_handler_retry_only_for_schema_invalid_and_capped_once(bundle):
    registry = build_registry()
    # 1) 首次 extra_sections 属于业务拒绝，不重试
    bad_extra = _base_raw()
    bad_extra["extra_sections"] = [{"title": "自造", "text": "123"}]
    provider = ScriptedProvider([(bad_extra, 111), (_base_raw(), 222)])
    res = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-p0-extra", "parsed_text": RESUME_P0, "injection_hits": []},
        _ctx(bundle, provider),
    )
    assert res.ok is False
    assert res.error.code == "RESUME_EVIDENCE_EXTRA_SECTIONS_FORBIDDEN"
    assert len(provider.requests) == 1
    assert res.meta.tokens == 111

    # 2) 首次 LLM 输出非法 JSON：不重试（只走 handler 内部 1 次调用）
    provider = ScriptedProvider([("这不是 JSON 13800138000", 120), (_base_raw(), 222)])
    res = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-p0-json", "parsed_text": RESUME_P0, "injection_hits": []},
        _ctx(bundle, provider),
    )
    assert res.ok is False
    assert res.error.code == "LLM_BAD_JSON"
    assert len(provider.requests) == 1
    assert res.meta.tokens == 120

    # 3) 首次 schema 失败重试一次后，第二次 extra_sections 显式失败（不无限重试）
    bad_schema = _base_raw()
    bad_schema["work_experience"]["items"][0]["responsibilities"] = {"a": 1}
    second_extra = _base_raw()
    second_extra["extra_sections"] = [{"title": "自造", "text": "123"}]
    provider = ScriptedProvider([(bad_schema, 100), (second_extra, 200), (_base_raw(), 300)])
    res = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-p0-mixed", "parsed_text": RESUME_P0, "injection_hits": []},
        _ctx(bundle, provider),
    )
    assert res.ok is False
    assert res.error.code == "RESUME_EVIDENCE_EXTRA_SECTIONS_FORBIDDEN"
    assert len(provider.requests) == 2
    assert res.meta.tokens == 300


# --------------------------------------------------------------------------- #
# 5. step_runs 审计白名单与运行错误脱敏摘要
# --------------------------------------------------------------------------- #
def test_step_recorder_resume_evidence_whitelist_and_redaction():
    ev_meta = {
        "schema_version": SCHEMA_VERSION,
        "template_version": TEMPLATE_VERSION,
        "extractor_version": "resume-extract@1.0.1",
        "taxonomy_version": "v1",
        "taxonomy_hash": "a" * 64,
        "template_sha256": FROZEN_TEMPLATE_SHA256,
        "section_count": 2,
        "extra_section_count": 0,
        "evidence_verified_count": 3,
        "evidence_unverified_count": 1,
        "unverified_by_reason": {"not_found": 1},
        "coverage_ok": True,
        "coverage_gap_count": 0,
        "total_chars": 100,
        "covered_chars": 100,
        "retry_count": 1,
        "retry_error_code": "RESUME_EVIDENCE_SCHEMA_INVALID",
        "retry_error_summary": "work_experience.items.0.responsibilities: 输入非法 13800138000 zhangwei@example.com",
        # 以下为越权字段，绝不允许进入 step_runs 摘要
        "quote": "负责订单系统开发 13800138000",
        "raw_text": "PII 原文 张三 13800138000",
        "bundle": {"education": "不应出现"},
    }
    summary = _summarize_result({"resume_evidence_meta": ev_meta, "thread_id": "t-p0"})
    ev = summary["resume_evidence"]
    assert ev["retry_count"] == 1
    assert ev["retry_error_code"] == "RESUME_EVIDENCE_SCHEMA_INVALID"
    assert "responsibilities" in ev["retry_error_summary"]
    dumped = json.dumps(summary, ensure_ascii=False)
    assert "13800138000" not in dumped
    assert "zhangwei@example.com" not in dumped
    assert "PII 原文" not in dumped
    assert "quote" not in ev and "raw_text" not in ev and "bundle" not in ev


def test_summarize_run_error_only_outputs_code_and_fixed_hint():
    assert summarize_run_error(None) is None
    assert summarize_run_error("") is None
    assert summarize_run_error("   ") is None

    raw = (
        "resume_extract_failed:RESUME_EVIDENCE_SCHEMA_INVALID:简历证据输出不符合 resume-template-v1: "
        "work_experience.items.0.responsibilities: 13800138000 张三 zhangsan@example.com Traceback ..."
    )
    out = summarize_run_error(raw)
    assert out == (
        "resume_extract_failed:RESUME_EVIDENCE_SCHEMA_INVALID:"
        + ERROR_HINTS["RESUME_EVIDENCE_SCHEMA_INVALID"]
    )
    for secret in ("13800138000", "张三", "zhangsan@example.com", "Traceback", "resume-template-v1"):
        assert secret not in out

    # 仅 CODE:detail 形态
    assert summarize_run_error("LLM_BAD_JSON:13800138000 张三 secret") == (
        "LLM_BAD_JSON:" + ERROR_HINTS["LLM_BAD_JSON"]
    )
    # 未登记错误码一律收敛 RUN_FAILED，不透出内部标识
    unknown = summarize_run_error("resume_extract_failed:MY_INTERNAL_SECRET:13800138000")
    assert unknown == "resume_extract_failed:RUN_FAILED:" + ERROR_HINTS["RUN_FAILED"]
    assert "MY_INTERNAL_SECRET" not in unknown
    # 纯文本/堆栈：不落任何原文
    plain = summarize_run_error("ValueError: 13800138000 张三 Traceback ...")
    assert plain == "RUN_FAILED:" + ERROR_HINTS["RUN_FAILED"]
    # prefix:detail 形态：前缀允许，detail 丢弃
    prefix_only = summarize_run_error("resume_extract_failed: 13800138000 张三")
    assert prefix_only == (
        "resume_extract_failed:RESUME_EXTRACT_FAILED:" + ERROR_HINTS["RESUME_EXTRACT_FAILED"]
    )
    assert "13800138000" not in prefix_only
    # P2-1：任意小写前缀一律不接受（仅白名单前缀可透出），未知前缀整体收敛 RUN_FAILED
    for crafted in (
        "foo:RESUME_EVIDENCE_SCHEMA_INVALID:13800138000 张三",
        "arbitrary_prefix:LLM_BAD_JSON:secret",
        "resume_extract_failed_extra:RESUME_EXTRACT_FAILED:secret",
        "master:13800138000",
    ):
        out = summarize_run_error(crafted)
        assert out == "RUN_FAILED:" + ERROR_HINTS["RUN_FAILED"]
        assert "13800138000" not in out and "secret" not in out and "张三" not in out
        assert not out.startswith(crafted.split(":", 1)[0] + ":")


def test_degree_quote_matches_english_abbreviations_and_rejects_false_positives():
    """P1-1：英文/缩写学历引文与 LLM 等级语义绑定；大小写不敏感、误匹配拒绝。"""
    cases = [
        (DegreeLevel.BACHELOR, "Bachelor of Science in Computer Science", True),
        (DegreeLevel.BACHELOR, "BSc Computer Science, University of Glasgow", True),
        (DegreeLevel.BACHELOR, "B.Sc. (Hons) Software Engineering", True),
        (DegreeLevel.BACHELOR, "BS in Mathematics", True),
        (DegreeLevel.BACHELOR, "BA English Literature", True),
        (DegreeLevel.BACHELOR, "bachelor's degree", True),
        (DegreeLevel.BACHELOR, "BS Computer Science, Boston, MA", True),
        (DegreeLevel.BACHELOR, "Bachelor of Science, Cambridge, MA 02139", True),
        (DegreeLevel.MASTER, "Master of Science in Data Science", True),
        (DegreeLevel.MASTER, "MSc Computer Science", True),
        (DegreeLevel.MASTER, "M.Sc. Artificial Intelligence", True),
        (DegreeLevel.MASTER, "MA Digital Media", True),
        (DegreeLevel.MASTER, "MS in Computer Science", True),
        (DegreeLevel.MASTER, "M.S. Computer Science", True),
        (DegreeLevel.MASTER, "2018-2020 MA Economics, Boston, MA", True),
        (DegreeLevel.MASTER, "MBA", True),
        (DegreeLevel.MASTER, "master's degree in Finance", True),
        (DegreeLevel.DOCTORATE, "PhD in Computer Science", True),
        (DegreeLevel.DOCTORATE, "Ph.D. Economics", True),
        (DegreeLevel.DOCTORATE, "Doctor of Philosophy", True),
        (DegreeLevel.DOCTORATE, "Doctorate in Engineering", True),
        # 等级不匹配必须拒绝
        (DegreeLevel.MASTER, "Bachelor of Science", False),
        (DegreeLevel.BACHELOR, "MSc Computer Science", False),
        (DegreeLevel.DOCTORATE, "MSc Computer Science", False),
        # 非学历语境不得误命中
        (DegreeLevel.MASTER, "Master data management and ETL pipelines", False),
        (DegreeLevel.MASTER, "master branch ownership", False),
        (DegreeLevel.MASTER, "Master of Ceremonies for campus event", False),
        (DegreeLevel.BACHELOR, "associate professor at university", False),
        (DegreeLevel.DOCTORATE, "postdoctoral researcher", False),
        (DegreeLevel.BACHELOR, "database administration", False),
        (DegreeLevel.BACHELOR, "Ms. Zhang's contact", False),
        (DegreeLevel.MASTER, "Responsible for master data governance", False),
        # 美式州名缩写 ", MA" 不是学位 MA：本科引文不得被抬成硕士，硕士声称也不得靠州名过关
        (DegreeLevel.MASTER, "Bachelor of Science, Boston, MA", False),
        (DegreeLevel.MASTER, "MS Office specialist", False),
    ]
    for degree, quote, expected in cases:
        assert _degree_quote_matches(degree, quote) is expected, (degree, quote)


def test_degree_quote_matches_us_state_ma_boundaries_and_extra_recall():
    """P2 州名 MA 边界（大小写/无逗号形式）与 P3 英语学历召回缺口回归。"""
    cases = [
        # 州名 MA：本科引文必须按本科判定，不得被抬成硕士或降为 unknown
        (DegreeLevel.BACHELOR, "BS in Computer Science, Boston MA", True),
        (DegreeLevel.MASTER, "BS in Computer Science, Boston MA", False),
        (DegreeLevel.BACHELOR, "BS in Computer Science, Boston, ma", True),
        (DegreeLevel.MASTER, "BS in Computer Science, Boston, ma", False),
        (DegreeLevel.BACHELOR, "BS in Computer Science, boston ma", True),
        (DegreeLevel.MASTER, "BS in Computer Science, boston ma", False),
        (DegreeLevel.BACHELOR, "BS in Computer Science, Boston,ma", True),
        (DegreeLevel.MASTER, "BS in Computer Science, Boston,ma", False),
        (DegreeLevel.BACHELOR, "BS Computer Science, boston, ma 02139", True),
        (DegreeLevel.MASTER, "BS Computer Science, boston, ma 02139", False),
        (DegreeLevel.MASTER, "MS in Computer Science, Boston, MA", True),
        (DegreeLevel.BACHELOR, "MS in Computer Science, Boston, MA", False),
        # 学位语境下的 MA 不得被当作州名剔除
        (DegreeLevel.MASTER, "MA in Economics", True),
        (DegreeLevel.BACHELOR, "MA in Economics", False),
        (DegreeLevel.MASTER, "I hold MA in Economics", True),
        (DegreeLevel.BACHELOR, "I hold MA in Economics", False),
        (DegreeLevel.MASTER, "BA, MA", True),
        (DegreeLevel.BACHELOR, "BA, MA", False),
        # 额外英语专业名称/带点缩写召回（P3 召回缺口）
        (DegreeLevel.MASTER, "Master of Teaching", True),
        (DegreeLevel.BACHELOR, "Master of Teaching", False),
        (DegreeLevel.MASTER, "Master of Computing", True),
        (DegreeLevel.MASTER, "Master of Information Systems", True),
        (DegreeLevel.MASTER, "Master of Cybersecurity", True),
        (DegreeLevel.MASTER, "Master of Artificial Intelligence", True),
        (DegreeLevel.MASTER, "MS. Computer Science", True),
        (DegreeLevel.BACHELOR, "MS. Computer Science", False),
        (DegreeLevel.BACHELOR, "BS. Computer Science", True),
        (DegreeLevel.MASTER, "BS. Computer Science", False),
        # 敬称/非学历语境仍不得误命中
        (DegreeLevel.MASTER, "Ms. Zhang's contact", False),
        (DegreeLevel.MASTER, "MS Office specialist", False),
    ]
    for degree, quote, expected in cases:
        assert _degree_quote_matches(degree, quote) is expected, (degree, quote)


def test_degree_quote_matches_cityless_state_ma_and_degree_context():
    """review-003 P2：无城市/字段词后的 `, MA` 按州名剥离；学位语境 MA 保持命中。"""
    cases = [
        # 无城市/字段词邻接的 `, MA` 均按州名剥离：本科引文仍按本科判定，硕士声称必须 fail-closed
        (DegreeLevel.BACHELOR, "Bachelor of Science, MA", True),
        (DegreeLevel.MASTER, "Bachelor of Science, MA", False),
        (DegreeLevel.BACHELOR, "Bachelor of Science , MA", True),
        (DegreeLevel.MASTER, "Bachelor of Science , MA", False),
        (DegreeLevel.BACHELOR, "Bachelor of Science, , MA", True),
        (DegreeLevel.MASTER, "Bachelor of Science, , MA", False),
        (DegreeLevel.BACHELOR, "BS Computer Science, MA", True),
        (DegreeLevel.MASTER, "BS Computer Science, MA", False),
        (DegreeLevel.BACHELOR, "BS Computer Science, , MA", True),
        (DegreeLevel.MASTER, "BS Computer Science, , MA", False),
        # 裸 `, MA` 没有学历语义：任何等级都不得命中
        (DegreeLevel.BACHELOR, ", MA", False),
        (DegreeLevel.MASTER, ", MA", False),
        (DegreeLevel.DOCTORATE, ", MA", False),
        # 学位语境中的 MA 必须保留（Lead 裁决：MA Linguistics 是硕士正例，不得为拒绝它加规则）
        (DegreeLevel.MASTER, "MA Linguistics", True),
        (DegreeLevel.BACHELOR, "MA Linguistics", False),
        (DegreeLevel.MASTER, "MA in Economics", True),
        (DegreeLevel.MASTER, "MA Digital Media", True),
        (DegreeLevel.MASTER, "MA Linguistics, Boston, MA", True),
        (DegreeLevel.MASTER, "B.A., MA", True),
        (DegreeLevel.BACHELOR, "BA, MA", False),
    ]
    for degree, quote, expected in cases:
        assert _degree_quote_matches(degree, quote) is expected, (degree, quote)


def _raw_degree_profile(claimed: str, quote: str) -> dict[str, Any]:
    return {
        "name": "候选人",
        "degree_level": claimed,
        "degree_quote": quote,
        "major": "",
        "major_quote": "",
        "years_of_experience": None,
        "years_quote": "",
        "skills": {"hard": [], "soft": []},
        "skills_quote": "",
        "certificates": [],
        "publications": [],
        "patents": [],
        "open_source": [],
    }


@pytest.mark.parametrize(
    ("claimed", "quote", "expected_degree", "expected_unverified"),
    [
        ("本科", "BS Computer Science, Boston MA", DegreeLevel.BACHELOR, []),
        ("硕士", "BS Computer Science, Boston MA", DegreeLevel.UNKNOWN, ["degree_level"]),
        ("本科", "BS Computer Science, Boston, ma", DegreeLevel.BACHELOR, []),
        ("硕士", "BS Computer Science, Boston, ma", DegreeLevel.UNKNOWN, ["degree_level"]),
        ("本科", "BS Computer Science, boston, ma", DegreeLevel.BACHELOR, []),
        ("硕士", "BS Computer Science, boston, ma", DegreeLevel.UNKNOWN, ["degree_level"]),
        ("硕士", "MA in Economics", DegreeLevel.MASTER, []),
        ("本科", "MA in Economics", DegreeLevel.UNKNOWN, ["degree_level"]),
        # review-003 P2：无城市/字段词邻接的 `, MA` 在 profile 级必须 fail-closed，不得被抬成硕士
        ("本科", "Bachelor of Science, MA", DegreeLevel.BACHELOR, []),
        ("硕士", "Bachelor of Science, MA", DegreeLevel.UNKNOWN, ["degree_level"]),
        ("本科", "Bachelor of Science, , MA", DegreeLevel.BACHELOR, []),
        ("硕士", "Bachelor of Science, , MA", DegreeLevel.UNKNOWN, ["degree_level"]),
        ("本科", "BS Computer Science, MA", DegreeLevel.BACHELOR, []),
        ("硕士", "BS Computer Science, MA", DegreeLevel.UNKNOWN, ["degree_level"]),
        ("硕士", ", MA", DegreeLevel.UNKNOWN, ["degree_level"]),
        # 学位语境正例与双学位并列不得被误删/误判
        ("硕士", "MA Linguistics", DegreeLevel.MASTER, []),
        ("本科", "MA Linguistics", DegreeLevel.UNKNOWN, ["degree_level"]),
        ("硕士", "MA Digital Media", DegreeLevel.MASTER, []),
        ("硕士", "BA, MA", DegreeLevel.MASTER, []),
        ("本科", "BA, MA", DegreeLevel.UNKNOWN, ["degree_level"]),
    ],
)
def test_build_verified_profile_us_state_ma_never_fail_open(
    claimed: str,
    quote: str,
    expected_degree: DegreeLevel,
    expected_unverified: list[str],
) -> None:
    """profile 级一致性：州名 MA 不得把本科引文降 unknown，也不得让硕士声称 fail-open。"""
    from app.skills import scenario1 as s1

    text = f"教育背景\n{quote}\n"
    profile, unverified, rejected = s1._build_verified_profile(
        _raw_degree_profile(claimed, quote), text, "doc-us-state-ma", "mock", []
    )
    assert profile.degree_level == expected_degree
    assert unverified == expected_unverified
    assert bool(profile.education) is (expected_degree != DegreeLevel.UNKNOWN)


_BACHELOR_MA_SEPARATOR_QUOTES = (
    "Bachelor of Science; MA",
    "Bachelor of Science / MA",
    "Bachelor of Science (MA)",
    "Bachelor of Science - MA",
    "Bachelor of Science — MA",
    "Bachelor of Science. MA",
    "BS Computer Science (MA)",
)


def test_degree_quote_matches_generic_separator_state_ma():
    """候选-5：分号/斜杠/圆括号/连字符/破折号/句点后的州名 MA 统一按州名剥离，不得 fail-open。"""
    for quote in _BACHELOR_MA_SEPARATOR_QUOTES:
        assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is True, quote
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is False, quote
    # 学位语境与双学位并列仍保留 MA 的硕士语义，不回归
    for quote in (
        "MA Linguistics",
        "MA in Economics",
        "MA Digital Media",
        "BA, MA",
        "MA, Boston, MA",
    ):
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is True, quote
    assert _degree_quote_matches(DegreeLevel.BACHELOR, "BA, MA") is False


@pytest.mark.parametrize("quote", _BACHELOR_MA_SEPARATOR_QUOTES)
def test_build_verified_profile_generic_separator_state_ma(quote: str) -> None:
    """候选-5 profile 级：通用分隔符州名 MA 在硕士声称下必须 fail-closed，本科声称保持命中。"""
    from app.skills import scenario1 as s1

    text = f"教育背景\n{quote}\n"
    profile, unverified, _rejected = s1._build_verified_profile(
        _raw_degree_profile("本科", quote), text, "doc-us-state-ma-sep", "mock", []
    )
    assert profile.degree_level == DegreeLevel.BACHELOR
    assert unverified == []
    assert bool(profile.education) is True
    profile, unverified, _rejected = s1._build_verified_profile(
        _raw_degree_profile("硕士", quote), text, "doc-us-state-ma-sep", "mock", []
    )
    assert profile.degree_level == DegreeLevel.UNKNOWN
    assert unverified == ["degree_level"]
    assert bool(profile.education) is False


async def test_extract_profile_accepts_english_msc_degree_quote(bundle):
    """P1-1：LLM 输出 degree_level=硕士 + 英文 MSc 引文时不被强制降为 unknown。"""
    resume_text = (
        "## 教育背景\n"
        "2018-2020 MSc Computer Science, University of Glasgow\n"
        "\n## 工作经历\n"
        "Software Engineer, Python backend, 2020-2024\n"
    )
    raw_profile = {
        "name": "",
        "contact": "",
        "summary": "",
        "degree_level": "硕士",
        "degree_quote": "2018-2020 MSc Computer Science, University of Glasgow",
        "major": "Computer Science",
        "major_quote": "MSc Computer Science, University of Glasgow",
        "years_of_experience": None,
        "years_quote": "",
        "skills": {"hard": ["Python"], "soft": []},
        "skills_quote": "Software Engineer, Python backend, 2020-2024",
        "certificates": [],
        "publications": [],
        "patents": [],
        "open_source": [],
    }
    provider = ScriptedProvider([(raw_profile, 77)])
    registry = build_registry()
    res = await registry.invoke(
        "extract-profile",
        {"doc_id": "doc-degree-en", "parsed_text": resume_text, "injection_hits": []},
        _ctx(bundle, provider),
    )
    assert res.ok, res.error
    assert res.data["profile"]["degree_level"] == "master"
    assert "degree_level" not in res.data["unverified_fields"]
    assert any(s["field"] == "degree_level" for s in res.data["profile"]["source_spans"])
    # 中文硕士引文同样保持命中（不回归）
    assert _degree_quote_matches(DegreeLevel.MASTER, "硕士研究生") is True


# --------------------------------------------------------------------------- #
# 候选-6：无城市/无逗号残余 MA 州名 fail-open 收口 + P2-01 年份/括号语境召回
# --------------------------------------------------------------------------- #
_BACHELOR_MA_RESIDUAL_QUOTES = (
    "Bachelor of Science- MA",
    "Bachelor of Science– MA",
    "Bachelor of Science— MA",
    "Bachelor of Science-MA",
    "Bachelor of Science–MA",
    "Bachelor of Science—MA",
    "Bachelor of Science: MA",
    "Bachelor of Science | MA",
    "Bachelor of Science (Hons) MA",
    "Bachelor of Science) MA",
    "Bachelor of Science\nMA",
    "Bachelor of Science\xa0MA",
    "Bachelor of Science , MA",
    "Bachelor of Science ,, MA",
    "BS Computer Science: MA",
    "BS Computer Science.MA",
    "BS Computer Science | MA",
    "BS Computer Science (Hons) MA",
    "BS Computer Science) MA",
    "BS Computer Science\nMA",
    "BS Computer Science\tMA",
    "B.Sc. MA",
)

_BARE_RESIDUAL_MA_QUOTES = (
    ": MA",
    "| MA",
    "(Hons) MA",
    ") MA",
    "\nMA",
    "\tMA",
    ".MA",
    ", MA",
    "Science\xa0MA",
)

# profile 校验会先 strip quote：仅前导空白+MA 的裸引文会收敛成学位标题 "MA"，
# 这属于合法硕士标题，不在 profile 级要求拒绝（直接匹配仍由上方用例覆盖）。
_BARE_RESIDUAL_MA_PROFILE_QUOTES = tuple(
    q for q in _BARE_RESIDUAL_MA_QUOTES if q.strip() != "MA"
)

_FROZEN_MA_POSITIVE_QUOTES = (
    "MA Linguistics",
    "MA in Economics",
    "MA Digital Media",
    "BA, MA",
    "MA, Boston, MA",
)

_FROZEN_MA_NEGATIVE_MASTER_QUOTES = (
    "BA (Hons), MA",
    "B.A. (Hons), MA",
    "B.E., MA",
)

_P2_01_RECALL_MA_QUOTES = (
    "2018. MA Economics",
    "2018 / MA Economics",
    "2018; MA Economics",
    "Economics (MA)",
    "Digital Media (MA)",
    "Computer Science (MA)",
)


def test_candidate6_residual_ma_never_fail_open_direct_matches():
    """候选-6：残余分隔符/换行/不换行空格后的 MA 统一剥离；冻结正例与 P2-01 召回不回归。"""
    for quote in _BACHELOR_MA_RESIDUAL_QUOTES:
        assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is True, quote
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is False, quote
        assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote
    # 没有本科关键词的裸残余 MA：任何等级都不得命中
    for quote in _BARE_RESIDUAL_MA_QUOTES:
        for degree in (DegreeLevel.BACHELOR, DegreeLevel.MASTER, DegreeLevel.DOCTORATE):
            assert _degree_quote_matches(degree, quote) is False, (degree, quote)
    # 冻结正例：学位语境/双学位并列保持硕士命中，本科声称不得误命中
    for quote in _FROZEN_MA_POSITIVE_QUOTES:
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is True, quote
        assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is False, quote
    # 冻结负例：硕士声称保持 fail-closed，不得为提召回重新引入 fail-open
    for quote in _FROZEN_MA_NEGATIVE_MASTER_QUOTES:
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is False, quote
        assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote
    assert _degree_quote_matches(DegreeLevel.BACHELOR, "BA (Hons), MA") is True
    assert _degree_quote_matches(DegreeLevel.BACHELOR, "B.A. (Hons), MA") is True
    assert _degree_quote_matches(DegreeLevel.BACHELOR, "B.E., MA") is False
    # P2-01 保守误伤：年份/分隔符前缀 + 学位词语境恢复硕士命中，不得把本科声称抬成硕士
    for quote in _P2_01_RECALL_MA_QUOTES:
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is True, quote
        assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is False, quote
        assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote


@pytest.mark.parametrize(
    ("claimed", "quotes", "expected_degree", "expected_unverified"),
    [
        ("硕士", _BACHELOR_MA_RESIDUAL_QUOTES + _BARE_RESIDUAL_MA_PROFILE_QUOTES + _FROZEN_MA_NEGATIVE_MASTER_QUOTES, DegreeLevel.UNKNOWN, ["degree_level"]),
        ("本科", _BACHELOR_MA_RESIDUAL_QUOTES, DegreeLevel.BACHELOR, []),
        ("硕士", _FROZEN_MA_POSITIVE_QUOTES + _P2_01_RECALL_MA_QUOTES, DegreeLevel.MASTER, []),
        ("本科", _FROZEN_MA_POSITIVE_QUOTES + _P2_01_RECALL_MA_QUOTES, DegreeLevel.UNKNOWN, ["degree_level"]),
    ],
)
def test_build_verified_profile_candidate6_residual_ma_fail_closed(
    claimed: str,
    quotes: tuple[str, ...],
    expected_degree: DegreeLevel,
    expected_unverified: list[str],
) -> None:
    """profile 级：残余 MA 在硕士声称下必须降 unknown；本科声称保持命中；P2-01 正例恢复硕士。"""
    from app.skills import scenario1 as s1

    for quote in quotes:
        text = f"教育背景\n{quote}\n"
        profile, unverified, _rejected = s1._build_verified_profile(
            _raw_degree_profile(claimed, quote), text, "doc-candidate6-ma", "mock", []
        )
        assert profile.degree_level == expected_degree, (claimed, quote, profile.degree_level)
        assert unverified == expected_unverified, (claimed, quote, unverified)
        assert bool(profile.education) is (expected_degree != DegreeLevel.UNKNOWN), (claimed, quote)


# --------------------------------------------------------------------------- #
# 候选-7：review-005 P0-1 地址语境优先 / P1-1 并列学位 / P1-2 冠词动词语境 / P1-3 多 MA 链
# --------------------------------------------------------------------------- #
_CANDIDATE7_ADDRESS_BACHELOR_QUOTES = (
    "Bachelor of Science, Boston, MA Arts and Sciences",
    "Bachelor of Science, Boston, MA Economics",
    "Bachelor of Science, Boston, MA Arts",
    "BS, Boston, MA Economics",
    "BS Computer Science, Boston, MA Data Science",
    "BS Computer Science, Boston, MA",
)

_CANDIDATE7_ADDRESS_PURE_QUOTES = (
    "Boston, MA Economics",
    "Boston, MA Arts",
    "Boston, MA History",
    "Boston, MA Health",
    "Boston, MA Science",
    "Cambridge, MA Computer Science",
)

_CANDIDATE7_DOUBLE_DEGREE_QUOTES = (
    "BA/MA",
    "BS/MA",
    "BSc/MA",
    "BA / MA",
    "BA & MA",
    "BA + MA",
    "BA; MA",
    "BA - MA",
    "BA-MA",
    "BA (MA)",
    "BA，MA",
    "BA MA",
    "BS MA",
    "BSc MA",
    "Bachelor of Science/MA",
)

_CANDIDATE7_FROZEN_BACHELOR_QUOTES = _BACHELOR_MA_RESIDUAL_QUOTES + (
    "Bachelor of Science MA",
    "Bachelor of Science / MA",
    "Bachelor of Science; MA",
    "Bachelor of Science (MA)",
    "Bachelor of Science - MA",
    "Bachelor of Science — MA",
    "Bachelor of Science. MA",
    "BS Computer Science (MA)",
)

# 候选-9 契约重置（docs/reviews/evidence-v2-real-schema-degree-contract-decision-001.md §4）：
# `the MA` 不再作为冻结正例，已移入 _CANDIDATE9_FAIL_CLOSED_MA_QUOTES；
# 其余未受影响的冠词/动词正例继续保留断言。
_CANDIDATE7_ARTICLE_VERB_QUOTES = (
    "I hold an MA",
    "I earned an MA",
    "awarded an MA",
    "with an MA",
    "has an MA",
    "completed an MA",
    "received an MA",
    "obtained an MA",
    "studied MA",
    "graduated MA",
    "graduated with an MA",
    "and an MA",
    "or an MA",
)

_CANDIDATE7_MULTI_MA_BACHELOR_QUOTES = (
    "BS Computer Science, MA, MA",
    "Bachelor of Science, Boston, MA, MA",
    "Bachelor of Science, MA, MA",
)

_CANDIDATE7_MULTI_MA_PURE_QUOTES = (
    "Boston, MA, MA",
    "Cambridge, MA, MA 02139",
)

_CANDIDATE7_MULTI_MA_MASTER_QUOTES = (
    "MA, MA",
    "MA/MA",
    "MA; MA",
    "MA & MA",
    "M.A. MA",
)

_CANDIDATE7_P2_01_EXTRA_QUOTES = (
    "2018. MA Linguistics",
    "2018. MA History",
    "2018-2020 MA Economics, Boston, MA",
)


def test_candidate7_address_context_priority_direct_and_profile():
    """P0-1：`City, MA <field>` 地址语境必须优先 fail-closed，不得被右邻领域词抬成硕士。"""
    from app.skills import scenario1 as s1

    # 本科/地址混合引文：本科声明保持命中，硕士声明降 unknown。
    for quote in _CANDIDATE7_ADDRESS_BACHELOR_QUOTES:
        assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is True, quote
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is False, quote
        assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote
        # profile 级双声称路径：硕士不得 fail-open，本科不得误降 unknown。
        for claimed, expected_degree, expected_unverified in (
            ("本科", DegreeLevel.BACHELOR, []),
            ("硕士", DegreeLevel.UNKNOWN, ["degree_level"]),
        ):
            text = f"教育背景\n{quote}\n"
            profile, unverified, _rejected = s1._build_verified_profile(
                _raw_degree_profile(claimed, quote), text, "doc-c7-address", "mock", []
            )
            assert profile.degree_level == expected_degree, (claimed, quote, profile.degree_level)
            assert unverified == expected_unverified, (claimed, quote, unverified)
    # 纯地址（无任何学历词）：所有等级都不得命中。
    for quote in _CANDIDATE7_ADDRESS_PURE_QUOTES:
        for degree in (DegreeLevel.BACHELOR, DegreeLevel.MASTER, DegreeLevel.DOCTORATE):
            assert _degree_quote_matches(degree, quote) is False, (degree, quote)
        for claimed in ("本科", "硕士"):
            text = f"教育背景\n{quote}\n"
            profile, unverified, _rejected = s1._build_verified_profile(
                _raw_degree_profile(claimed, quote), text, "doc-c7-address-pure", "mock", []
            )
            assert profile.degree_level == DegreeLevel.UNKNOWN, (claimed, quote)
            assert unverified == ["degree_level"], (claimed, quote, unverified)
    # 保留 P2-01 的年份/领域词前缀召回（左侧不是地址语境）。
    for quote in _CANDIDATE7_P2_01_EXTRA_QUOTES:
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is True, quote
        assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is False, quote
        for claimed, expected_degree, expected_unverified in (
            ("硕士", DegreeLevel.MASTER, []),
            ("本科", DegreeLevel.UNKNOWN, ["degree_level"]),
        ):
            text = f"教育背景\n{quote}\n"
            profile, unverified, _rejected = s1._build_verified_profile(
                _raw_degree_profile(claimed, quote), text, "doc-c7-p201", "mock", []
            )
            assert profile.degree_level == expected_degree, (claimed, quote)
            assert unverified == expected_unverified, (claimed, quote, unverified)


def test_candidate7_non_comma_double_degree_direct_and_profile():
    """P1-1：非逗号并列学位恢复硕士命中；冻结负例/残余州名变体继续 fail-closed。"""
    from app.skills import scenario1 as s1

    for quote in _CANDIDATE7_DOUBLE_DEGREE_QUOTES:
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is True, quote
        assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is False, quote
        assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote
        for claimed, expected_degree, expected_unverified in (
            ("硕士", DegreeLevel.MASTER, []),
            ("本科", DegreeLevel.UNKNOWN, ["degree_level"]),
        ):
            text = f"教育背景\n{quote}\n"
            profile, unverified, _rejected = s1._build_verified_profile(
                _raw_degree_profile(claimed, quote), text, "doc-c7-double", "mock", []
            )
            assert profile.degree_level == expected_degree, (claimed, quote, profile.degree_level)
            assert unverified == expected_unverified, (claimed, quote, unverified)
    # 冻结边界：本科/州名类引文必须保持本科=True、硕士=False，不得为提召回重新引入 fail-open。
    for quote in _CANDIDATE7_FROZEN_BACHELOR_QUOTES:
        assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is True, quote
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is False, quote
        assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote
        for claimed, expected_degree, expected_unverified in (
            ("本科", DegreeLevel.BACHELOR, []),
            ("硕士", DegreeLevel.UNKNOWN, ["degree_level"]),
        ):
            text = f"教育背景\n{quote}\n"
            profile, unverified, _rejected = s1._build_verified_profile(
                _raw_degree_profile(claimed, quote), text, "doc-c7-frozen", "mock", []
            )
            assert profile.degree_level == expected_degree, (claimed, quote, profile.degree_level)
            assert unverified == expected_unverified, (claimed, quote, unverified)
    for quote in ("BA (Hons), MA", "B.A. (Hons), MA"):
        assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is True, quote
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is False, quote
        for claimed, expected_degree, expected_unverified in (
            ("本科", DegreeLevel.BACHELOR, []),
            ("硕士", DegreeLevel.UNKNOWN, ["degree_level"]),
        ):
            text = f"教育背景\n{quote}\n"
            profile, unverified, _rejected = s1._build_verified_profile(
                _raw_degree_profile(claimed, quote), text, "doc-c7-frozen", "mock", []
            )
            assert profile.degree_level == expected_degree, (claimed, quote)
            assert unverified == expected_unverified, (claimed, quote, unverified)
    assert _degree_quote_matches(DegreeLevel.BACHELOR, "B.E., MA") is False
    assert _degree_quote_matches(DegreeLevel.MASTER, "B.E., MA") is False
    text = "教育背景\nB.E., MA\n"
    profile, unverified, _rejected = s1._build_verified_profile(
        _raw_degree_profile("硕士", "B.E., MA"), text, "doc-c7-frozen", "mock", []
    )
    assert profile.degree_level == DegreeLevel.UNKNOWN
    assert unverified == ["degree_level"]


def test_candidate7_article_and_verb_ma_context_direct_and_profile():
    """P1-2：冠词/动词后的学位 MA 恢复硕士命中；地址语境不得被误保留。"""
    from app.skills import scenario1 as s1

    for quote in _CANDIDATE7_ARTICLE_VERB_QUOTES:
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is True, quote
        assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is False, quote
        assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote
        for claimed, expected_degree, expected_unverified in (
            ("硕士", DegreeLevel.MASTER, []),
            ("本科", DegreeLevel.UNKNOWN, ["degree_level"]),
        ):
            text = f"教育背景\n{quote}\n"
            profile, unverified, _rejected = s1._build_verified_profile(
                _raw_degree_profile(claimed, quote), text, "doc-c7-article", "mock", []
            )
            assert profile.degree_level == expected_degree, (claimed, quote, profile.degree_level)
            assert unverified == expected_unverified, (claimed, quote, unverified)
    for quote in ("Boston, MA", "Cambridge, MA 02139"):
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is False, quote
        assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is False, quote
        profile, unverified, _rejected = s1._build_verified_profile(
            _raw_degree_profile("硕士", quote), f"教育背景\n{quote}\n", "doc-c7-article-addr", "mock", []
        )
        assert profile.degree_level == DegreeLevel.UNKNOWN
        assert unverified == ["degree_level"]


def test_candidate7_multi_ma_chain_direct_and_profile():
    """P1-3：多 MA 链按剥离后顺序语境判定，地址/本科链不得 fail-open；纯多 MA 学位保持硕士。"""
    from app.skills import scenario1 as s1

    for quote in _CANDIDATE7_MULTI_MA_BACHELOR_QUOTES:
        assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is True, quote
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is False, quote
        assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote
        for claimed, expected_degree, expected_unverified in (
            ("本科", DegreeLevel.BACHELOR, []),
            ("硕士", DegreeLevel.UNKNOWN, ["degree_level"]),
        ):
            text = f"教育背景\n{quote}\n"
            profile, unverified, _rejected = s1._build_verified_profile(
                _raw_degree_profile(claimed, quote), text, "doc-c7-multi", "mock", []
            )
            assert profile.degree_level == expected_degree, (claimed, quote, profile.degree_level)
            assert unverified == expected_unverified, (claimed, quote, unverified)
    for quote in _CANDIDATE7_MULTI_MA_PURE_QUOTES:
        for degree in (DegreeLevel.BACHELOR, DegreeLevel.MASTER, DegreeLevel.DOCTORATE):
            assert _degree_quote_matches(degree, quote) is False, (degree, quote)
        for claimed in ("本科", "硕士"):
            text = f"教育背景\n{quote}\n"
            profile, unverified, _rejected = s1._build_verified_profile(
                _raw_degree_profile(claimed, quote), text, "doc-c7-multi-pure", "mock", []
            )
            assert profile.degree_level == DegreeLevel.UNKNOWN, (claimed, quote)
            assert unverified == ["degree_level"], (claimed, quote, unverified)
    for quote in _CANDIDATE7_MULTI_MA_MASTER_QUOTES:
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is True, quote
        assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is False, quote
        assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote
        text = f"教育背景\n{quote}\n"
        profile, unverified, _rejected = s1._build_verified_profile(
            _raw_degree_profile("硕士", quote), text, "doc-c7-multi-master", "mock", []
        )
        assert profile.degree_level == DegreeLevel.MASTER, quote
        assert unverified == [], (quote, unverified)


# --------------------------------------------------------------------------- #
# 候选-8：review-006 P1-A 年份/日期逗号 MA 召回 / P2-1 多 MA 链 / P2-2 the MA 组织语境 / P2-3 前导空格
# --------------------------------------------------------------------------- #
_CANDIDATE8_YEAR_COMMA_MA_QUOTES = (
    "2018, MA Economics",
    "2018, MA in Economics",
    "2018, MA Linguistics",
    "2018, MA Digital Media",
    "2018, MA Computer Science",
    "2018, MA Arts",
    "2018 , MA Economics",
    "2017 , MA Economics",
    "Fall 2018, MA Economics",
    "Sept 2018, MA Economics",
    "2018-2020, MA Economics",
    "(2018), MA Economics",
)

_CANDIDATE8_ADDRESS_FAIL_CLOSED_QUOTES = (
    ("Boston, MA Economics", False),
    ("Economics, MA", False),
    ("Bachelor of Science, Boston, MA Arts and Sciences", True),
    ("BS Computer Science, MA, MA", True),
)

_CANDIDATE8_P2_01_QUOTES = (
    "2018. MA Economics",
    "2018 / MA Economics",
    "2018; MA Economics",
    "Economics (MA)",
    "Digital Media (MA)",
    "Computer Science (MA)",
)

_CANDIDATE8_MULTI_MA_BACHELOR_QUOTES = (
    "Bachelor of Science, MA/MA",
    "Bachelor of Arts, MA/MA",
)

_CANDIDATE8_THE_MA_ORG_QUOTES = (
    "the MA Department of Health",
    "the MA Department of Revenue",
    "the MA Office of the Attorney General",
    "the MA Registry of Motor Vehicles",
    "the MA Supreme Judicial Court",
    "the MA Bay Transportation Authority",
    "the MA Turnpike",
)

# 候选-9 契约重置（decision-001 §4）：取消 `the MA` / `the MA <领域词>` 冻结正例；
# 仅保留由显式续接词或人物名词/动词覆盖的写法，`the MA`、`the MA Economics` 已移入 fail-closed 列表。
_CANDIDATE8_THE_MA_POSITIVE_QUOTES = (
    "the MA in Economics",
    "the MA degree",
    "the MA program",
    "I hold an MA",
    "awarded an MA",
)


@pytest.mark.parametrize("quote", _CANDIDATE8_YEAR_COMMA_MA_QUOTES)
def test_candidate8_year_date_comma_ma_direct_and_profile(quote: str) -> None:
    """P1-A：年份/日期逗号后的 MA 恢复硕士命中，直接匹配与 profile 两级一致。"""
    from app.skills import scenario1 as s1

    assert _degree_quote_matches(DegreeLevel.MASTER, quote) is True, quote
    assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is False, quote
    assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote
    for claimed, expected_degree, expected_unverified in (
        ("硕士", DegreeLevel.MASTER, []),
        ("本科", DegreeLevel.UNKNOWN, ["degree_level"]),
    ):
        text = f"教育背景\n{quote}\n"
        profile, unverified, _rejected = s1._build_verified_profile(
            _raw_degree_profile(claimed, quote), text, "doc-c8-year-comma", "mock", []
        )
        assert profile.degree_level == expected_degree, (claimed, quote, profile.degree_level)
        assert unverified == expected_unverified, (claimed, quote, unverified)
        assert bool(profile.education) is (expected_degree != DegreeLevel.UNKNOWN)


@pytest.mark.parametrize(("quote", "bachelor_expected"), _CANDIDATE8_ADDRESS_FAIL_CLOSED_QUOTES)
def test_candidate8_year_comma_ma_keeps_address_fail_closed(quote: str, bachelor_expected: bool) -> None:
    """P1-A 防回归：年份/日期修复不得重新打开城市州名/地址/多 MA 链 fail-open。"""
    from app.skills import scenario1 as s1

    assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is bachelor_expected, quote
    assert _degree_quote_matches(DegreeLevel.MASTER, quote) is False, quote
    assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote
    for claimed, expected_degree, expected_unverified in (
        ("硕士", DegreeLevel.UNKNOWN, ["degree_level"]),
        ("本科", DegreeLevel.BACHELOR if bachelor_expected else DegreeLevel.UNKNOWN, [] if bachelor_expected else ["degree_level"]),
    ):
        text = f"教育背景\n{quote}\n"
        profile, unverified, _rejected = s1._build_verified_profile(
            _raw_degree_profile(claimed, quote), text, "doc-c8-address", "mock", []
        )
        assert profile.degree_level == expected_degree, (claimed, quote, profile.degree_level)
        assert unverified == expected_unverified, (claimed, quote, unverified)


@pytest.mark.parametrize("quote", _CANDIDATE8_P2_01_QUOTES)
def test_candidate8_p201_recall_remains_master(quote: str) -> None:
    """P1-A 联动：既有 P2-01 年份/分隔符/括号召回正例不得回退。"""
    from app.skills import scenario1 as s1

    assert _degree_quote_matches(DegreeLevel.MASTER, quote) is True, quote
    assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is False, quote
    profile, unverified, _rejected = s1._build_verified_profile(
        _raw_degree_profile("硕士", quote), f"教育背景\n{quote}\n", "doc-c8-p201", "mock", []
    )
    assert profile.degree_level == DegreeLevel.MASTER, quote
    assert unverified == [], (quote, unverified)


@pytest.mark.parametrize("quote", _CANDIDATE8_MULTI_MA_BACHELOR_QUOTES)
def test_candidate8_multi_ma_chain_after_bachelor_only_bachelor(quote: str) -> None:
    """P2-1：本科后的 `, MA/MA` 链剥离前置州名 MA 后不得被残留斜杠前缀抬成硕士。"""
    from app.skills import scenario1 as s1

    assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is True, quote
    assert _degree_quote_matches(DegreeLevel.MASTER, quote) is False, quote
    assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote
    for claimed, expected_degree, expected_unverified in (
        ("本科", DegreeLevel.BACHELOR, []),
        ("硕士", DegreeLevel.UNKNOWN, ["degree_level"]),
    ):
        text = f"教育背景\n{quote}\n"
        profile, unverified, _rejected = s1._build_verified_profile(
            _raw_degree_profile(claimed, quote), text, "doc-c8-chain", "mock", []
        )
        assert profile.degree_level == expected_degree, (claimed, quote, profile.degree_level)
        assert unverified == expected_unverified, (claimed, quote, unverified)
    # 非链式紧贴斜杠本科双学位仍保持硕士命中（P1-1 正例不回归）。
    assert _degree_quote_matches(DegreeLevel.MASTER, "Bachelor of Science/MA") is True
    assert _degree_quote_matches(DegreeLevel.BACHELOR, "Bachelor of Science/MA") is False


@pytest.mark.parametrize("quote", _CANDIDATE8_THE_MA_ORG_QUOTES)
def test_candidate8_the_ma_org_context_fails_closed(quote: str) -> None:
    """P2-2：`the MA <组织/机构词>` 属州政府语境，直接匹配与 profile 均 fail-closed。"""
    from app.skills import scenario1 as s1

    for degree in (DegreeLevel.BACHELOR, DegreeLevel.MASTER, DegreeLevel.DOCTORATE):
        assert _degree_quote_matches(degree, quote) is False, (degree, quote)
    profile, unverified, _rejected = s1._build_verified_profile(
        _raw_degree_profile("硕士", quote), f"教育背景\n{quote}\n", "doc-c8-org", "mock", []
    )
    assert profile.degree_level == DegreeLevel.UNKNOWN, quote
    assert unverified == ["degree_level"], (quote, unverified)


@pytest.mark.parametrize("quote", _CANDIDATE8_THE_MA_POSITIVE_QUOTES)
def test_candidate8_the_ma_degree_context_remains_master(quote: str) -> None:
    """P2-2 防误伤（按候选-9契约收敛）：`the MA in/degree/program`、`I hold an MA` 保持硕士。"""
    from app.skills import scenario1 as s1

    assert _degree_quote_matches(DegreeLevel.MASTER, quote) is True, quote
    assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is False, quote
    assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote
    for claimed, expected_degree, expected_unverified in (
        ("硕士", DegreeLevel.MASTER, []),
        ("本科", DegreeLevel.UNKNOWN, ["degree_level"]),
    ):
        text = f"教育背景\n{quote}\n"
        profile, unverified, _rejected = s1._build_verified_profile(
            _raw_degree_profile(claimed, quote), text, "doc-c8-the-good", "mock", []
        )
        assert profile.degree_level == expected_degree, (claimed, quote, profile.degree_level)
        assert unverified == expected_unverified, (claimed, quote, unverified)


def test_candidate8_p2c_leading_space_ma_economics_consistent() -> None:
    """P2-3：纯空格前导 + 领域词的 ` MA Economics` 直接匹配与 profile 均统一为硕士。"""
    from app.skills import scenario1 as s1

    quote = " MA Economics"
    assert _degree_quote_matches(DegreeLevel.MASTER, quote) is True, quote
    assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is False, quote
    assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote
    profile, unverified, _rejected = s1._build_verified_profile(
        _raw_degree_profile("硕士", quote), f"教育背景\n{quote}\n", "doc-c8-p2c", "mock", []
    )
    assert profile.degree_level == DegreeLevel.MASTER, quote
    assert unverified == [], (quote, unverified)
    # 冻结边界不回退：换行/制表符前导仍不放行。
    assert _degree_quote_matches(DegreeLevel.MASTER, "\nMA") is False
    assert _degree_quote_matches(DegreeLevel.MASTER, "\tMA") is False


# --------------------------------------------------------------------------- #
# 候选-9：学历证据校验契约重置（docs/reviews/evidence-v2-real-schema-degree-contract-decision-001.md §3/§4）
# 取消裸 `the MA` / `the MA <领域词>` 的冻结正例，裸 MA 仅限显式学位结构、人物名词、
# 纯 ASCII 空格/年份前缀 + 领域词尾界、并列学位、括号领域补充与句末大写 `MA.`；其余 fail-closed。
# --------------------------------------------------------------------------- #
_CANDIDATE9_FAIL_CLOSED_MA_QUOTES = (
    "the MA",
    "the MA from MIT",
    "the MA at Harvard",
    "the MA with distinction",
    "the MA is in Economics",
    "the MA Economics",
    "the MA 2020",
    "the MA - Economics",
    "the MA Health Department",
    "the MA Arts Council",
    "the MA Science Center",
    "the MA Public Health Department",
    "the MA Law School",
    "2018, MA Health Department",
    "MA Health Department",
    "\tMA Economics",
    " \tMA Economics",
    "\nMA Economics",
    "\nMA in Economics",
    "MA Economics and Finance",
    "MA.",
    "the MA.",
    "the MA. ",
    " MA.",
    "Boston MA.",
    "Boston, MA.",
)

_CANDIDATE9_EXPLICIT_MA_POSITIVE_QUOTES = (
    "BA/MA Economics",
    "the MA in Economics",
    "the MA degree",
    "the MA program",
    "the MA candidate",
    "the MA student",
    "the MA graduate",
    "the MA holder",
    "the MA scholar",
    "MA candidate",
    "MA student",
    "MA graduate",
    "MA holder",
    "MA scholar",
    "MA Economics",
    "MA Computer Science.",
    " MA Economics",
    "2018, MA Economics",
    "2018. MA Economics",
    "2018 / MA Economics",
    "2018; MA Economics",
    "Economics (MA)",
    "Digital Media (MA)",
    "Computer Science (MA)",
    "MA, Boston, MA",
    "MA Linguistics, Boston, MA",
    "2018-2020 MA Economics, Boston, MA",
)


@pytest.mark.parametrize("quote", _CANDIDATE9_FAIL_CLOSED_MA_QUOTES)
def test_candidate9_naked_ma_fail_closed_direct_and_profile(quote: str) -> None:
    """decision-001 §3/§4：裸 MA 不满足显式学位结构时直接匹配与 profile 均 fail-closed。"""
    from app.skills import scenario1 as s1

    for degree in (DegreeLevel.BACHELOR, DegreeLevel.MASTER, DegreeLevel.DOCTORATE):
        assert _degree_quote_matches(degree, quote) is False, (degree, quote)
    text = f"教育背景\n{quote}\n"
    profile, unverified, rejected = s1._build_verified_profile(
        _raw_degree_profile("硕士", quote), text, "doc-c9-fail-closed", "mock", []
    )
    assert profile.degree_level == DegreeLevel.UNKNOWN, quote
    assert unverified == ["degree_level"], (quote, unverified)
    assert any(item.get("field") == "degree_level" for item in rejected), (quote, rejected)


@pytest.mark.parametrize("quote", _CANDIDATE9_EXPLICIT_MA_POSITIVE_QUOTES)
def test_candidate9_explicit_ma_structures_direct_and_profile(quote: str) -> None:
    """decision-001 §3/§4：显式学位结构、人物名词、领域词尾界与并列学位保持硕士命中；句末 `MA.` 不再自动判硕士。"""
    from app.skills import scenario1 as s1

    assert _degree_quote_matches(DegreeLevel.MASTER, quote) is True, quote
    assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is False, quote
    assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote
    for claimed, expected_degree, expected_unverified in (
        ("硕士", DegreeLevel.MASTER, []),
        ("本科", DegreeLevel.UNKNOWN, ["degree_level"]),
    ):
        text = f"教育背景\n{quote}\n"
        profile, unverified, _rejected = s1._build_verified_profile(
            _raw_degree_profile(claimed, quote), text, "doc-c9-explicit", "mock", []
        )
        assert profile.degree_level == expected_degree, (claimed, quote, profile.degree_level)
        assert unverified == expected_unverified, (claimed, quote, unverified)


def test_candidate10_terminal_period_ma_fails_closed() -> None:
    """decision-001 修订：句末 `MA.` 与州名/缩写歧义，直接与 profile 均 fail-closed 转人工。

    覆盖 review-008 P0-1 `Boston MA.`、P0-2 `Bachelor of Science MA.` 及 `the MA.` 等；
    `Bachelor of Science MA.` / `Bachelor of Science, MA.` 仅保留本科命中，`BA/MA Economics`
    属于明确并列学位仍判硕士。
    """
    from app.skills import scenario1 as s1

    for quote in ("MA.", "the MA.", "the MA. ", " MA.", "Boston MA.", "Boston, MA.",
                  "MA. Economics", "the ma.", "ma."):
        for degree in (DegreeLevel.BACHELOR, DegreeLevel.MASTER, DegreeLevel.DOCTORATE):
            assert _degree_quote_matches(degree, quote) is False, (degree, quote)
        profile, unverified, _rejected = s1._build_verified_profile(
            _raw_degree_profile("硕士", quote), f"教育背景\n{quote}\n", "doc-c10-period", "mock", []
        )
        assert profile.degree_level == DegreeLevel.UNKNOWN, quote
        assert unverified == ["degree_level"], (quote, unverified)

    for quote in ("Bachelor of Science MA.", "Bachelor of Science, MA."):
        assert _degree_quote_matches(DegreeLevel.MASTER, quote) is False, quote
        assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is True, quote
        assert _degree_quote_matches(DegreeLevel.DOCTORATE, quote) is False, quote
        profile, unverified, _rejected = s1._build_verified_profile(
            _raw_degree_profile("本科", quote), f"教育背景\n{quote}\n", "doc-c10-bachelor", "mock", []
        )
        assert profile.degree_level == DegreeLevel.BACHELOR, quote
        assert unverified == [], (quote, unverified)
        profile_m, unverified_m, _rejected_m = s1._build_verified_profile(
            _raw_degree_profile("硕士", quote), f"教育背景\n{quote}\n", "doc-c10-master", "mock", []
        )
        assert profile_m.degree_level == DegreeLevel.UNKNOWN, quote
        assert unverified_m == ["degree_level"], (quote, unverified_m)

    # `BA/MA Economics` 属明确的 BA/MA 并列学位，不是裸 MA 歧义，保留硕士命中。
    quote = "BA/MA Economics"
    assert _degree_quote_matches(DegreeLevel.MASTER, quote) is True
    assert _degree_quote_matches(DegreeLevel.BACHELOR, quote) is False
    profile, unverified, _rejected = s1._build_verified_profile(
        _raw_degree_profile("硕士", quote), f"教育背景\n{quote}\n", "doc-c10-dual", "mock", []
    )
    assert profile.degree_level == DegreeLevel.MASTER
    assert unverified == []


def test_candidate9_bare_ma_domain_phrase_with_extra_ordinary_words_fails_closed() -> None:
    """decision-001 §3/§4 尾界规则：`MA Economics and Finance` 领域词后仍有普通名词，直接/ profile 均拒绝。"""
    from app.skills import scenario1 as s1

    quote = "MA Economics and Finance"
    for degree in (DegreeLevel.BACHELOR, DegreeLevel.MASTER, DegreeLevel.DOCTORATE):
        assert _degree_quote_matches(degree, quote) is False, degree
    profile, unverified, _rejected = s1._build_verified_profile(
        _raw_degree_profile("硕士", quote), f"教育背景\n{quote}\n", "doc-c9-tail", "mock", []
    )
    assert profile.degree_level == DegreeLevel.UNKNOWN
    assert unverified == ["degree_level"]
    # 明确的 `MA in Economics` / `MA degree` 由显式续接词覆盖，不受尾界拒绝影响。
    assert _degree_quote_matches(DegreeLevel.MASTER, "MA in Economics") is True
    assert _degree_quote_matches(DegreeLevel.MASTER, "MA degree") is True


def test_sanitize_schema_feedback_strips_quoted_values_pii_and_truncates():
    raw = (
        "work_experience.items.0.responsibilities: Input should be a valid list "
        "'负责订单系统 13800138000' 13800138000 zhangwei@example.com " + "x" * 500
    )
    out = sanitize_schema_feedback(raw, max_len=120)
    assert len(out) <= 120
    assert out.endswith("…[truncated]")
    assert "work_experience.items.0.responsibilities" in out
    assert "负责订单系统" not in out
    assert "13800138000" not in out
    assert "zhangwei@example.com" not in out
    # 短摘要不截断且保留 loc+reason
    short = sanitize_schema_feedback("education.items.0.highlights: Input should be a valid list")
    assert short == "education.items.0.highlights: Input should be a valid list"


def test_api_run_error_summary_masks_raw_error_without_pii():
    raw = (
        "resume_extract_failed:RESUME_EVIDENCE_SCHEMA_INVALID:简历证据输出不符合 resume-template-v1: "
        "work_experience.items.0.responsibilities: Input should be a valid list 13800138000 张三"
    )
    expected = (
        "resume_extract_failed:RESUME_EVIDENCE_SCHEMA_INVALID:"
        + ERROR_HINTS["RESUME_EVIDENCE_SCHEMA_INVALID"]
    )

    row = _decode_run_row(
        {
            "application_id": "app-p0",
            "run_version": 1,
            "status": "error",
            "final_payload_json": json.dumps({"error": raw, "application_id": "app-p0"}, ensure_ascii=False),
        }
    )
    assert row is not None
    assert row["final_payload"]["error"] == expected
    dumped_row = json.dumps(row, ensure_ascii=False)
    assert "13800138000" not in dumped_row and "张三" not in dumped_row
    assert "Input should be a valid list" not in dumped_row

    result = EngineResult(
        thread_id="thread-p0",
        interrupted=False,
        interrupt_payload=None,
        status="error",
        state={
            "application_id": "app-p0",
            "run_version": 1,
            "error": raw,
            "rag_status": {},
        },
    )
    view = _screening_view(result)
    assert view["error"] == expected
    dumped_view = json.dumps(view, ensure_ascii=False)
    assert "13800138000" not in dumped_view and "张三" not in dumped_view
    assert "Input should be a valid list" not in dumped_view


# --------------------------------------------------------------------------- #
# 6. 前端 error 态展示契约（静态一致性 + 关键分支）
# --------------------------------------------------------------------------- #
def _parse_frontend_error_hints() -> dict[str, str]:
    src = (REPO_ROOT / "web" / "src" / "utils" / "screeningError.ts").read_text(encoding="utf-8")
    block = src[src.index("const ERROR_HINTS") : src.index("}", src.index("const ERROR_HINTS")) + 1]
    pairs = re.findall(r"^\s*([A-Z][A-Z0-9_]+):\s*'([^']*)',?\s*$", block, flags=re.MULTILINE)
    return dict(pairs)


def test_frontend_error_hints_match_backend_and_views_use_sanitized_error():
    hints = _parse_frontend_error_hints()
    assert hints == ERROR_HINTS
    util = (REPO_ROOT / "web" / "src" / "utils" / "screeningError.ts").read_text(encoding="utf-8")
    assert "export function formatScreeningError" in util
    assert "export function rowErrorText" in util
    assert "错误码 ${code}：" in util
    assert "return ERROR_HINTS.RUN_FAILED" in util

    types = (REPO_ROOT / "web" / "src" / "api" / "types.ts").read_text(encoding="utf-8")
    assert "error?: string" in types and "final_payload?" in types

    candidates = (REPO_ROOT / "web" / "src" / "views" / "CandidatesView.vue").read_text(encoding="utf-8")
    assert "import { rowErrorText } from '@/utils/screeningError'" in candidates
    assert "'rejected_hard_gate', 'needs_manual_education', 'error'" in candidates
    assert "rowErrorText(row)" in candidates
    assert "candidate-error-" in candidates

    reports = (REPO_ROOT / "web" / "src" / "views" / "ReportsView.vue").read_text(encoding="utf-8")
    assert "import { rowErrorText } from '@/utils/screeningError'" in reports
    assert "rowErrorText(row)" in reports
    assert "report-run-errors" in reports and "report-error-row-" in reports
    assert "'rejected_hard_gate', 'needs_manual_education', 'error'" in reports

    detail = (REPO_ROOT / "web" / "src" / "views" / "ReportDetailView.vue").read_text(encoding="utf-8")
    assert "import { formatScreeningError } from '@/utils/screeningError'" in detail
    # error 态展示后端脱敏摘要（错误码+短中文提示），非 error 态保留原“尚未生成”提示
    assert "viewData.status === 'error'" in detail
    assert "运行失败：${formatScreeningError(viewData.error)}" in detail
    assert "运行失败：${formatScreeningError(view.value?.error)}" in detail
    assert "匹配报告尚未生成，请稍后刷新或检查筛选运行状态。" in detail
    # 不再只显示通用“尚未生成”覆盖 error 态：三个 view 均跳过 error 的报告请求
    for view_src in (candidates, reports, detail):
        assert "'error'" in view_src


def test_frontend_shell_env_chip_follows_health_mode():
    shell = (REPO_ROOT / "web" / "src" / "layouts" / "AppShell.vue").read_text(encoding="utf-8")
    assert "import { useHealth } from '@/composables/useHealth'" in shell
    assert 'data-testid="shell-env-chip"' in shell
    assert 'data-testid="shell-footer-note"' in shell
    assert "真实服务环境" in shell
    assert "本地演示环境" in shell
    assert "环境未确认" in shell
    assert "当前使用真实 LLM 服务" in shell
    # 旧硬编码“始终本地演示环境”文案不再出现
    assert "当前为本地演示环境：数据写入本机 SQLite，不连接真实外部服务" not in shell
