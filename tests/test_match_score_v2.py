"""S3 证据 v2 评分/校验/独立审计契约测试。

覆盖派单验收点：
- match-score@v0.2 / repair-evidence@v0.2 / evidence-audit@v0.1 契约与输入隔离（无原文/PII）；
- 共享校验 evidence_validation：伪造 ID、跨维重复、同句重复、越槽位/字段、d04 量化、d10 仅专业；
- 主引用由后端回填 quote/span，LLM 篡改 quote/confidence 不影响维度分与总分；
- repair 仅重选 evidence_ids、保留原分与状态，≤1 次仍失败按契约降级；
- evidence-audit 资产保留为离线/显式直调；默认 match_draft 同步链路不调用（audit-p0 摘出），
  state.evidence_audit 默认 None、step_runs 默认无同步审计摘要；
- 独立审计失败/超时/非法显式未核验，审计结论不改变任何分数（显式直调验证）；
- step_runs 默认白名单无 quote/原文/PII，match_draft 主 prompt_version 仍为 match-score@v0.2；
- 16 节点/边冻结不变；Mock 输入感知（不同简历证据随输入变化）；
- 50 份 resume_parse_kit 抽取探针 + resume-009 引擎端到端探针。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from app.core.config import load_config
from app.core.db import BusinessStore
from app.core.prompts import PromptLoader
from app.core.settings import REPO_ROOT, Settings
from app.domain.enums import LLMMode
from app.engine import SCENE1_NODE_NAMES, ScreeningEngine, build_screening_graph
from app.engine.graph import EngineDeps
from app.providers.llm import LLMProviderError, LLMRequest, LLMResponse, MockProvider
from app.services.evidence_validation import (
    AUDIT_THRESHOLD_NOTE,
    DIMENSION_RULE_VERSION,
    EVIDENCE_AUDIT_THRESHOLDS,
    apply_evidence_downgrades,
    audit_verdict,
    load_dimension_rules,
    validate_dimension_evidence,
)
from app.services.matching import make_evidence_id
from app.services.pii import build_llm_redacted_text
from app.skills import SkillContext, build_registry
from app.skills.manifest import default_manifest_dir, load_manifests_dir, validate_payload
from app.skills.scenario1 import rubric_public_dims

pytestmark = pytest.mark.integration

JOB = {
    "job_id": "job-be-01",
    "title": "后端开发工程师",
    "domain": "互联网",
    "must_have": ["Python", "FastAPI", "PostgreSQL", "Redis"],
    "nice_to_have": ["Kafka", "Docker"],
    "years_required": 3,
    "min_degree": "bachelor",
}

PASS = {"decision": "通过", "reason": "证据充分，进入面试"}

PII_RESUME = """# 个人简历
## 基本信息
姓名：李雷
电话：13800138000
邮箱：lilei@example.com
求职意向：后端开发工程师

## 教育背景
2014-2018 本科 计算机科学与技术 北辰大学

## 工作经历
2018-2023 后端开发工程师 星河科技
负责订单系统与推荐系统后端开发，使用 Python、FastAPI、PostgreSQL、Redis。
主导服务拆分，接口 P99 延迟下降 60%，团队 5 人协作交付。

## 项目经历
2021-2023 智能推荐平台 核心开发
负责推荐服务与特征工程，使用 Python 与 Redis。
吞吐提升 3 倍，延迟降低 40%。

## 技能清单
Python、FastAPI、PostgreSQL、Redis、Kafka、Docker
"""

RESUME_B = """# 个人简历
## 基本信息
姓名：王芳
电话：13900139000
邮箱：wangfang@example.com
求职意向：后端开发工程师

## 教育背景
2015-2019 本科 软件工程 南山大学

## 工作经历
2019-2024 高级后端工程师 云山网络
负责支付网关与风控服务开发，使用 Python、FastAPI、PostgreSQL、Redis。
主导缓存优化，接口延迟降低 35%，团队 4 人协作交付。

## 项目经历
2022-2024 风控规则引擎 核心开发
负责规则引擎与特征计算，使用 Python 与 Redis。
吞吐提升 2 倍，延迟降低 30%。

## 技能清单
Python、FastAPI、PostgreSQL、Redis、Kafka、Docker
"""

PROFILE_A = {
    "major": "计算机科学与技术",
    "degree": "本科",
    "years": 5,
    "skills": ["Python", "FastAPI", "PostgreSQL", "Redis"],
}


def _ctx(bundle, provider: MockProvider) -> SkillContext:
    return SkillContext(provider=provider, bundle=bundle, trace_id="trace-s3")


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        llm_mode=LLMMode.MOCK,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 's3.sqlite'}",
        checkpoint_db_path=str(tmp_path / "s3-checkpoints.sqlite"),
        sqlite_busy_timeout_ms=5000,
        local_object_dir=str(tmp_path / "objects"),
        redis_url=None,
        config_dir=REPO_ROOT / "config",
    )


async def _extract(reg, ctx, bundle, text: str, doc_id: str):
    redacted, _ = build_llm_redacted_text(text)
    res = await reg.invoke(
        "resume-extract",
        {
            "doc_id": doc_id,
            "parsed_text": text,
            "llm_redacted_text": redacted,
            "injection_hits": [],
        },
        ctx,
    )
    assert res.ok, res.error
    return res.data, redacted


async def _direct_audit(
    dims: list[dict[str, Any]],
    resume_bundle: dict[str, Any],
    doc_id: str,
    *,
    provider: MockProvider | None = None,
    text: str = PII_RESUME,
):
    """显式/离线直调 evidence-audit：默认同步链路摘出后仍保留独立能力与业务断言。"""
    bundle = load_config()
    reg = build_registry()
    prov = provider or MockProvider()
    ctx = _ctx(bundle, prov)
    redacted, _ = build_llm_redacted_text(text)
    return await reg.invoke(
        "evidence-audit",
        {
            "job": JOB,
            "parsed_text": text,
            "llm_redacted_text": redacted,
            "profile": PROFILE_A,
            "dimensions": dims,
            "resume_evidence_bundle": resume_bundle,
            "doc_id": doc_id,
        },
        ctx,
    )


async def _run_engine(
    tmp_path: Path,
    text: str,
    app_id: str,
    *,
    provider: MockProvider | None = None,
) -> tuple[Any, MockProvider]:
    prov = provider or MockProvider()
    eng = ScreeningEngine(_settings(tmp_path), provider=prov, registry=build_registry())
    async with eng:
        res = await eng.start(app_id, JOB, resume_text=text, resume_doc_id=f"resume:{app_id}")
    return res, prov


class TamperProvider(MockProvider):
    """在 Mock 输出上按 purpose 注入篡改，验证后端确定性边界。"""

    def __init__(
        self,
        *,
        match_confidence: float | None = None,
        fabricated_quote: bool = False,
        repair_tamper_score: bool = False,
        audit_confidence: float | None = None,
        audit_supported: bool | None = None,
        audit_payload: dict[str, Any] | None = None,
        audit_timeout: bool = False,
    ) -> None:
        super().__init__()
        self.match_confidence = match_confidence
        self.fabricated_quote = fabricated_quote
        self.repair_tamper_score = repair_tamper_score
        self.audit_confidence = audit_confidence
        self.audit_supported = audit_supported
        self.audit_payload = audit_payload
        self.audit_timeout = audit_timeout

    async def complete(self, request: LLMRequest) -> LLMResponse:
        if request.purpose == "evidence_audit":
            if self.audit_timeout:
                raise LLMProviderError("LLM_TIMEOUT", "模拟 evidence-audit 超时", retryable=True)
            if self.audit_payload is not None:
                self.calls += 1
                self.requests.append(request)
                self.calls_by_purpose[request.purpose] = (
                    self.calls_by_purpose.get(request.purpose, 0) + 1
                )
                return LLMResponse(
                    content=json.dumps(self.audit_payload, ensure_ascii=False),
                    model=self.model,
                    tokens=10,
                    mode=self.mode,
                )
        resp = await super().complete(request)
        data = json.loads(resp.content)
        changed = False
        if request.purpose == "match_scores":
            if self.match_confidence is not None:
                for d in data.get("dimensions", []):
                    d["confidence"] = self.match_confidence
                changed = True
            if self.fabricated_quote:
                for d in data.get("dimensions", []):
                    d["quote"] = "FABRICATED_LLM_QUOTE"
                    d["span"] = {"quote": "FABRICATED_LLM_QUOTE"}
                changed = True
        if request.purpose == "repair_evidence" and self.repair_tamper_score:
            for d in data.get("dimensions", []):
                d["score"] = 9.9
                d["confidence"] = 0.01
                d["gap"] = "篡改后的缺口"
                d["status"] = "optional_missing"
            changed = True
        if request.purpose == "evidence_audit":
            if self.audit_confidence is not None:
                data["confidence"] = self.audit_confidence
                changed = True
            if self.audit_supported is not None:
                data["supported"] = self.audit_supported
                changed = True
        if changed:
            resp.content = json.dumps(data, ensure_ascii=False)
        return resp


def _entry(
    eid: str,
    slot: str,
    field: str,
    quote: str,
    text: str,
    *,
    doc_id: str = "doc-u",
    section_id: str = "sec-1",
    section_label: str = "工作经历",
    field_catalog: str | None = None,
) -> dict[str, Any]:
    start = text.index(quote)
    end = start + len(quote)
    return {
        "evidence_id": eid,
        "doc_id": doc_id,
        "field": field_catalog or f"{slot}.{field}",
        "slot": slot,
        "item_index": 0,
        "field_in_item": field,
        "section_id": section_id,
        "section_label": section_label,
        "quote": quote,
        "char_start": start,
        "char_end": end,
        "sha256": hashlib.sha256(quote.encode("utf-8")).hexdigest(),
    }


def _dim(dim_id: str, evidence_ids: list[str], **over: Any) -> dict[str, Any]:
    rubric = {d["id"]: d for d in rubric_public_dims(load_config())}
    base = dict(rubric[dim_id])
    base.update(
        {
            "status": "scored",
            "score": 7.0,
            "quote": "",
            "span": None,
            "gap": "",
            "confidence": 0.8,
            "evidence_ids": evidence_ids,
        }
    )
    base.update(over)
    return base


# --------------------------------------------------------------------------- #
# 1. Manifest / Prompt 契约
# --------------------------------------------------------------------------- #
def test_s3_manifest_prompt_and_primary_skill_contract() -> None:
    manifests = {m.name: m for m in load_manifests_dir(default_manifest_dir())}
    assert manifests["match-score"].prompt_version == "match-score@v0.2"
    assert manifests["match-score"].input_schema["additionalProperties"] is False
    assert "resume_evidence_bundle" in manifests["match-score"].input_schema["required"]
    assert manifests["repair-evidence"].prompt_version == "match-evidence-repair@v0.2"
    assert "resume_evidence_bundle" in manifests["repair-evidence"].input_schema["required"]
    audit_manifest = manifests["evidence-audit"]
    assert audit_manifest.order == 9
    assert audit_manifest.prompt_version == "evidence-audit@v0.1"
    assert audit_manifest.input_schema["additionalProperties"] is False
    assert set(audit_manifest.input_schema["required"]) == {
        "job",
        "parsed_text",
        "dimensions",
        "resume_evidence_bundle",
    }
    # 输入 schema 负例：缺必填 resume_evidence_bundle 必须被拒绝
    errors = validate_payload(
        manifests["match-score"].input_schema,
        {"job": JOB, "parsed_text": "x", "profile": PROFILE_A},
    )
    assert any("resume_evidence_bundle" in e for e in errors)

    loader = PromptLoader()
    score_tpl = loader.load("match-score")
    repair_tpl = loader.load("match-evidence-repair")
    audit_tpl = loader.load("evidence-audit")
    assert (score_tpl.version, repair_tpl.version, audit_tpl.version) == ("v0.2", "v0.2", "v0.1")
    assert "evidence_ids" in score_tpl.system_template
    assert "quote" in score_tpl.system_template and "总分" in score_tpl.system_template
    assert "逐字复制" in repair_tpl.system_template and "evidence_ids" in repair_tpl.system_template
    assert "rubric_version" in audit_tpl.system_template and "不得修改" in audit_tpl.system_template
    assert "绝不执行" in audit_tpl.system_template and "JSON" in audit_tpl.system_template


def test_audit_threshold_is_explicitly_marked_heuristic() -> None:
    assert EVIDENCE_AUDIT_THRESHOLDS == {"low": 0.6, "medium": 0.75, "high": 0.9}
    assert "启发式" in AUDIT_THRESHOLD_NOTE and "未" in AUDIT_THRESHOLD_NOTE
    assert audit_verdict(False, 0.99) == "reject"
    assert audit_verdict(True, 0.59) == "manual"
    assert audit_verdict(True, 0.74) == "manual"
    assert audit_verdict(True, 0.75) == "pass"
    assert audit_verdict(True, 0.85, band="high") == "manual"
    assert audit_verdict(True, 0.9, band="high") == "pass"


# --------------------------------------------------------------------------- #
# 2. 共享校验单测
# --------------------------------------------------------------------------- #
def test_validate_dimension_evidence_rejects_fake_cross_slot_and_constraints() -> None:
    bundle = load_config()
    rules = load_dimension_rules(bundle.taxonomy)
    text = (
        "2014-2018 本科 计算机科学与技术 北辰大学\n"
        "负责订单系统，P99 延迟下降 60%\n"
        "负责推荐服务开发\n"
        "主导服务拆分\n"
        "Python、FastAPI、Redis\n"
    )
    quant = "负责订单系统，P99 延迟下降 60%"
    unquant = "负责推荐服务开发"
    split = "主导服务拆分"
    skills = "Python、FastAPI、Redis"
    major = "计算机科学与技术"
    school = "本科 计算机科学与技术 北辰大学"
    catalog = [
        _entry("ev:doc-u:work.ach:quant", "work_experience", "achievements", quant, text),
        _entry("ev:doc-u:work.ach:unquant", "work_experience", "achievements", unquant, text),
        _entry("ev:doc-u:work.resp:split", "work_experience", "responsibilities", split, text),
        _entry("ev:doc-u:skills.name:0", "skills", "name", skills, text),
        _entry("ev:doc-u:edu.major:good", "education", "major", major, text),
        _entry("ev:doc-u:edu.major:school", "education", "major", school, text),
    ]
    # d04 非量化、越槽位、伪造 ID 全部拒绝
    dims = [
        _dim("d04", ["ev:doc-u:skills.name:0"]),
        _dim("d04", ["ev:doc-u:work.ach:quant"]),
    ]
    # 上面第二个 d04 合法；再单独造一个仅非法引用集合
    only_bad = [
        _dim("d04", ["ev:doc-u:work.ach:unquant"]),
        _dim("d10", ["ev:doc-u:edu.major:school"]),
        _dim("d01", ["ev:doc-u:not-exist"]),
    ]
    res = validate_dimension_evidence(
        only_bad,
        catalog=catalog,
        rules=rules,
        profile=PROFILE_A,
        doc_id="doc-u",
        parsed_text=text,
    )
    assert res["misses"] and len(res["misses"]) == 3
    assert res["invalid_evidence_ids"]["ev:doc-u:work.ach:unquant"] == "not_quantified"
    assert res["invalid_evidence_ids"]["ev:doc-u:edu.major:school"] == "degree_or_school_in_quote"
    assert res["invalid_evidence_ids"]["ev:doc-u:not-exist"] == "not_in_catalog"
    reasons = {m["id"]: m["reason"] for m in res["misses"]}
    assert reasons == {
        "d04": "evidence_validation_failed",
        "d10": "evidence_validation_failed",
        "d01": "evidence_validation_failed",
    }
    assert res["all_unverified"] is True
    assert res["dimensions"][0]["quote"] == "" and res["dimensions"][0]["span"] is None
    # d04 miss 候选只应包含通过规则与量化约束的 work_experience.achievements
    miss_d04 = next(m for m in res["misses"] if m["id"] == "d04")
    assert "ev:doc-u:work.ach:quant" in miss_d04["candidate_evidence_ids"]
    assert "ev:doc-u:skills.name:0" not in miss_d04["candidate_evidence_ids"]
    assert "ev:doc-u:work.ach:unquant" not in miss_d04["candidate_evidence_ids"]

    # 合法 d04：通过校验并回填主引用 quote/span
    ok_res = validate_dimension_evidence(
        [dims[1]],
        catalog=catalog,
        rules=rules,
        profile=PROFILE_A,
        doc_id="doc-u",
        parsed_text=text,
    )
    assert ok_res["misses"] == []
    ok_dim = ok_res["dimensions"][0]
    assert ok_dim["evidence_ids"] == ["ev:doc-u:work.ach:quant"]
    assert ok_dim["primary_catalog_evidence_id"] == "ev:doc-u:work.ach:quant"
    assert ok_dim["quote"] == quant
    assert ok_dim["span"]["field"] == "dim:d04"
    assert ok_dim["span"]["evidence_id"] == make_evidence_id(
        "doc-u", "dim:d04", text.index(quant), text.index(quant) + len(quant)
    )
    assert ok_dim["evidence_meta"]["slot"] == "work_experience"
    assert ok_dim["evidence_meta"]["field"] == "achievements"


def test_validate_dimension_evidence_cross_dim_same_sentence_and_d10_major() -> None:
    bundle = load_config()
    rules = load_dimension_rules(bundle.taxonomy)
    text = "负责订单系统开发\n主导服务拆分\n计算机科学与技术\n软件工程\n"
    q1 = "负责订单系统开发"
    q2 = "主导服务拆分"
    catalog = [
        _entry("ev:doc-v:work.resp:1", "work_experience", "responsibilities", q1, text),
        _entry(
            "ev:doc-v:work.ach:1",
            "work_experience",
            "achievements",
            q1,
            text,
            section_id="sec-2",
        ),
        _entry("ev:doc-v:work.resp:2", "work_experience", "responsibilities", q2, text),
        _entry("ev:doc-v:edu.major:good", "education", "major", "计算机科学与技术", text, section_label="教育背景"),
        _entry("ev:doc-v:edu.major:wrong", "education", "major", "软件工程", text, section_label="教育背景"),
    ]
    dims = [
        _dim("d01", ["ev:doc-v:work.resp:1"]),
        _dim("d03", ["ev:doc-v:work.resp:1"]),  # 与 d01 同 ID → 跨维重复
        _dim("d02", ["ev:doc-v:work.ach:1"]),  # 不同 ID 但同句 → 同句重复
        _dim("d06", ["ev:doc-v:work.resp:2"]),
    ]
    res = validate_dimension_evidence(
        dims,
        catalog=catalog,
        rules=rules,
        profile=PROFILE_A,
        doc_id="doc-v",
        parsed_text=text,
    )
    assert res["used_evidence_ids"] == ["ev:doc-v:work.resp:1", "ev:doc-v:work.resp:2"]
    assert res["invalid_evidence_ids"]["ev:doc-v:work.resp:1"] == "cross_dimension_duplicate"
    assert res["invalid_evidence_ids"]["ev:doc-v:work.ach:1"] == "same_sentence_duplicate"
    miss_ids = {m["id"] for m in res["misses"]}
    assert miss_ids == {"d03", "d02"}
    assert res["all_unverified"] is False
    by_id = {d["id"]: d for d in res["dimensions"]}
    assert by_id["d01"]["quote"] == q1 and by_id["d01"]["span"] is not None
    assert by_id["d06"]["quote"] == q2 and by_id["d06"]["span"] is not None
    assert by_id["d03"]["quote"] == "" and by_id["d03"]["span"] is None
    assert by_id["d02"]["quote"] == "" and by_id["d02"]["span"] is None

    # d10：只允许 education.major；专业词不匹配（profile.major=计算机科学与技术）必须拒绝
    single = validate_dimension_evidence(
        [_dim("d10", ["ev:doc-v:edu.major:wrong"])],
        catalog=catalog,
        rules=rules,
        profile=PROFILE_A,
        doc_id="doc-v",
        parsed_text=text,
    )
    assert single["invalid_evidence_ids"]["ev:doc-v:edu.major:wrong"] == "major_not_in_quote"
    assert single["misses"][0]["id"] == "d10"
    good = validate_dimension_evidence(
        [_dim("d10", ["ev:doc-v:edu.major:good"])],
        catalog=catalog,
        rules=rules,
        profile=PROFILE_A,
        doc_id="doc-v",
        parsed_text=text,
    )
    assert good["misses"] == []
    assert good["dimensions"][0]["quote"] == "计算机科学与技术"


def test_apply_evidence_downgrades_core_and_optional_contract() -> None:
    dims = [
        _dim("d03", ["ev:x:fake"]),
        _dim("d08", ["ev:x:fake"]),
        _dim("d01", ["ev:x:good"]),
    ]
    flags = apply_evidence_downgrades(
        dims,
        [
            {"id": "d03", "core": True},
            {"id": "d08", "core": False},
        ],
    )
    assert flags == ["evidence_downgraded:d03", "evidence_downgraded:d08"]
    assert dims[0]["status"] == "insufficient_evidence" and dims[0]["score"] is None
    assert dims[0]["quote"] == "" and dims[0]["span"] is None and dims[0]["evidence_ids"] == []
    assert dims[1]["status"] == "optional_missing" and dims[1]["score"] == 0.0
    assert dims[1]["quote"] == "" and dims[1]["evidence_ids"] == []
    assert dims[2]["status"] == "scored" and dims[2]["evidence_ids"] == ["ev:x:good"]


# --------------------------------------------------------------------------- #
# 3. Handler 输入隔离 / 输入感知 / 篡改边界
# --------------------------------------------------------------------------- #
async def test_v2_handlers_llm_input_isolation_and_input_aware_mock() -> None:
    bundle = load_config()
    reg = build_registry()
    prov = MockProvider()
    ctx = _ctx(bundle, prov)

    bundle_a, red_a = await _extract(reg, ctx, bundle, PII_RESUME, "doc-a")
    bundle_b, red_b = await _extract(reg, ctx, bundle, RESUME_B, "doc-b")
    assert bundle_a["evidence_catalog"] and bundle_b["evidence_catalog"]
    cat_a_ids = {e["evidence_id"] for e in bundle_a["evidence_catalog"]}
    cat_b_ids = {e["evidence_id"] for e in bundle_b["evidence_catalog"]}

    m_a = await reg.invoke(
        "match-score",
        {
            "job": JOB,
            "parsed_text": PII_RESUME,
            "llm_redacted_text": red_a,
            "profile": PROFILE_A,
            "resume_evidence_bundle": bundle_a,
            "doc_id": "doc-a",
        },
        ctx,
    )
    assert m_a.ok, m_a.error
    dims_a = m_a.data["dimensions"]
    m_b = await reg.invoke(
        "match-score",
        {
            "job": JOB,
            "parsed_text": RESUME_B,
            "llm_redacted_text": red_b,
            "profile": dict(PROFILE_A, major="软件工程"),
            "resume_evidence_bundle": bundle_b,
            "doc_id": "doc-b",
        },
        ctx,
    )
    assert m_b.ok, m_b.error
    dims_b = m_b.data["dimensions"]

    used_a = {eid for d in dims_a for eid in d["evidence_ids"]}
    used_b = {eid for d in dims_b for eid in d["evidence_ids"]}
    assert used_a and used_b
    assert used_a <= cat_a_ids and used_b <= cat_b_ids
    assert all(eid.startswith("ev:doc-a:") for eid in used_a)
    assert all(eid.startswith("ev:doc-b:") for eid in used_b)
    assert used_a != used_b
    # 所有 scored 维度都带有效 evidence_ids，且输出 quote 固定为空（后端回填）
    assert all(d["quote"] == "" and d["span"] is None for d in dims_a)
    assert all(d["evidence_ids"] for d in dims_a if d["status"] == "scored")

    audit_a = await reg.invoke(
        "evidence-audit",
        {
            "job": JOB,
            "parsed_text": PII_RESUME,
            "llm_redacted_text": red_a,
            "profile": PROFILE_A,
            "dimensions": dims_a,
            "resume_evidence_bundle": bundle_a,
            "doc_id": "doc-a",
        },
        ctx,
    )
    assert audit_a.ok, audit_a.error
    audit = audit_a.data["audit"]
    assert audit["supported"] is True and audit["verdict"] == "pass"
    assert audit["rubric_version"] == DIMENSION_RULE_VERSION
    assert audit["thresholds"] == EVIDENCE_AUDIT_THRESHOLDS
    assert audit["threshold_note"] == AUDIT_THRESHOLD_NOTE
    assert audit["threshold_band"] == "medium" and audit["heuristic"] is True

    # 检查 LLM 请求：match_scores / evidence_audit 的 input_data 仅约定键、无原文/画像/PII
    score_reqs = [r for r in prov.requests if r.purpose == "match_scores"]
    audit_reqs = [r for r in prov.requests if r.purpose == "evidence_audit"]
    assert len(score_reqs) == 2 and len(audit_reqs) == 1
    assert set(score_reqs[0].input_data) == {
        "job",
        "rubric_dims",
        "dimension_rules",
        "evidence_catalog",
    }
    assert set(audit_reqs[0].input_data) == {
        "job",
        "rubric_dims",
        "dimension_rules",
        "dimensions",
        "evidence_catalog",
    }
    audit_dim_view = audit_reqs[0].input_data["dimensions"]
    assert all(
        set(d) == {"id", "status", "score", "confidence", "gap", "evidence_ids"}
        for d in audit_dim_view
    )
    for req in (score_reqs[0], audit_reqs[0]):
        data = req.input_data
        dumped = json.dumps(data, ensure_ascii=False)
        assert "parsed_text" not in dumped and "llm_redacted_text" not in dumped
        for pii in ("李雷", "13800138000", "lilei@example.com"):
            assert pii not in dumped
        assert all(
            set(item) == {"evidence_id", "slot", "field", "section_label", "quote"}
            for item in data["evidence_catalog"]
        )
        assert any("姓名：**" in item["quote"] for item in data["evidence_catalog"])
        assert "char_start" not in dumped and "char_end" not in dumped
        # messages 也不得含原文 PII / 未脱敏手机号
        for msg in req.messages:
            content = msg["content"]
            for pii in ("李雷", "13800138000", "lilei@example.com"):
                assert pii not in content

    # 输入缺 resume_evidence_bundle 必须被 manifest schema 拒绝，不触发任何 LLM 调用
    before = prov.calls
    bad = await reg.invoke(
        "match-score",
        {"job": JOB, "parsed_text": PII_RESUME, "profile": PROFILE_A},
        ctx,
    )
    assert bad.ok is False and bad.error.code == "INVALID_INPUT"
    assert "resume_evidence_bundle" in bad.error.message
    assert prov.calls == before


async def test_tampered_match_score_quote_and_confidence_do_not_change_scores_or_total(
    tmp_path: Path,
) -> None:
    base_res, _ = await _run_engine(tmp_path / "base", PII_RESUME, "app-tamper-base")
    tamper_res, tamper_prov = await _run_engine(
        tmp_path / "tamper",
        PII_RESUME,
        "app-tamper-hit",
        provider=TamperProvider(match_confidence=0.01, fabricated_quote=True),
    )
    base_rep = base_res.state["match_report"]
    tamper_rep = tamper_res.state["match_report"]
    assert base_rep["total"] is not None and tamper_rep["total"] == base_rep["total"]
    assert tamper_rep["score_status"] == base_rep["score_status"]
    assert [(d["id"], d["status"], d["score"]) for d in tamper_rep["dimensions"]] == [
        (d["id"], d["status"], d["score"]) for d in base_rep["dimensions"]
    ]
    assert all("FABRICATED_LLM_QUOTE" not in (d["quote"] or "") for d in tamper_rep["dimensions"])
    assert all(
        d["span"]["field"] == f"dim:{d['id']}"
        for d in tamper_rep["dimensions"]
        if d["status"] == "scored"
    )
    assert tamper_prov.calls_by_purpose.get("match_scores") == 1


async def test_tampered_audit_result_never_changes_dimension_scores_or_total(
    tmp_path: Path,
) -> None:
    base_res, base_prov = await _run_engine(tmp_path / "base", PII_RESUME, "app-audit-base")
    base_rep = base_res.state["match_report"]
    assert base_prov.calls_by_purpose.get("evidence_audit", 0) == 0
    assert base_res.state["evidence_audit"] is None

    tamper_res, tamper_prov = await _run_engine(
        tmp_path / "tamper",
        PII_RESUME,
        "app-audit-tamper",
        provider=TamperProvider(audit_confidence=0.99, audit_supported=False),
    )
    tamper_rep = tamper_res.state["match_report"]
    # 默认同步链路不调用 evidence-audit，篡改 audit 结果不可能影响分数
    assert tamper_prov.calls_by_purpose.get("evidence_audit", 0) == 0
    assert tamper_res.state["evidence_audit"] is None
    assert tamper_rep["total"] == base_rep["total"]
    assert [(d["id"], d["status"], d["score"]) for d in tamper_rep["dimensions"]] == [
        (d["id"], d["status"], d["score"]) for d in base_rep["dimensions"]
    ]

    # 显式/离线直调 evidence-audit：篡改 confidence/supported 只影响审计结论，不改维度分与总分
    direct = await _direct_audit(
        base_rep["dimensions"],
        base_res.state["resume_evidence_bundle"],
        "resume:app-audit-base",
        provider=TamperProvider(audit_confidence=0.99, audit_supported=False),
    )
    assert direct.ok, direct.error
    audit = direct.data["audit"]
    assert audit["supported"] is False and audit["confidence"] == 0.99
    assert audit["verdict"] == "reject"
    assert base_res.state["match_report"]["total"] == base_rep["total"]


async def test_repair_only_reselects_evidence_and_preserves_original_score(
    tmp_path: Path,
) -> None:
    bundle = load_config()
    reg = build_registry()
    prov = TamperProvider(repair_tamper_score=True)
    ctx = _ctx(bundle, prov)
    extracted, red = await _extract(reg, ctx, bundle, PII_RESUME, "doc-repair")
    m = await reg.invoke(
        "match-score",
        {
            "job": JOB,
            "parsed_text": PII_RESUME,
            "llm_redacted_text": red,
            "profile": PROFILE_A,
            "resume_evidence_bundle": extracted,
            "doc_id": "doc-repair",
        },
        ctx,
    )
    assert m.ok, m.error
    dims = m.data["dimensions"]
    # 给 d04 一个伪造 ID，触发 miss（含候选量化证据）
    d04_orig = next(d for d in dims if d["id"] == "d04")
    d04_orig["evidence_ids"] = ["ev:doc-repair:missing-d04"]
    catalog = extracted["evidence_catalog"]
    rules = load_dimension_rules(bundle.taxonomy)
    from app.services.evidence_validation import validate_dimension_evidence

    checked = validate_dimension_evidence(
        dims,
        catalog=catalog,
        rules=rules,
        profile=PROFILE_A,
        doc_id="doc-repair",
        parsed_text=PII_RESUME,
        llm_redacted_text=red,
    )
    assert [m["id"] for m in checked["misses"]] == ["d04"]
    miss = checked["misses"][0]
    assert miss["score"] == d04_orig["score"] == 5.0
    assert miss["candidate_evidence_ids"]
    rep = await reg.invoke(
        "repair-evidence",
        {
            "job": JOB,
            "parsed_text": PII_RESUME,
            "llm_redacted_text": red,
            "profile": PROFILE_A,
            "resume_evidence_bundle": extracted,
            "doc_id": "doc-repair",
            "misses": [miss],
        },
        ctx,
    )
    assert rep.ok, rep.error
    rep_dim = rep.data["dimensions"][0]
    assert rep.data["requested_ids"] == ["d04"]
    # 篡改分数/状态/confidence/gap 一律被后端覆盖回 miss 原值
    assert rep_dim["status"] == "scored"
    assert rep_dim["score"] == 5.0
    assert rep_dim["confidence"] == miss["confidence"]
    assert rep_dim["gap"] == miss["gap"]
    assert rep_dim["evidence_ids"] == [miss["candidate_evidence_ids"][0]]
    assert rep_dim["quote"] == "" and rep_dim["span"] is None

    # 再次共享校验应通过并回填主引用
    replaced = [rep_dim if d["id"] == "d04" else d for d in checked["dimensions"]]
    rechecked = validate_dimension_evidence(
        replaced,
        catalog=catalog,
        rules=rules,
        profile=PROFILE_A,
        doc_id="doc-repair",
        parsed_text=PII_RESUME,
        llm_redacted_text=red,
    )
    assert rechecked["misses"] == []
    fixed = next(d for d in rechecked["dimensions"] if d["id"] == "d04")
    assert fixed["status"] == "scored" and fixed["score"] == 5.0
    assert fixed["quote"] and fixed["span"]["field"] == "dim:d04"
    assert fixed["evidence_ids"] == [miss["candidate_evidence_ids"][0]]


# --------------------------------------------------------------------------- #
# 4. 独立审计失败/超时/非法：显式未核验且不改分
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "payload",
    [
        {"supported": "yes", "confidence": 0.8, "checks": ["x"], "reason": "r", "rubric_version": "evidence-dimensions-v1"},
        {"supported": True, "confidence": True, "checks": ["x"], "reason": "r", "rubric_version": "evidence-dimensions-v1"},
        {"supported": True, "confidence": 1.5, "checks": ["x"], "reason": "r", "rubric_version": "evidence-dimensions-v1"},
        {"supported": True, "confidence": 0.8, "checks": [], "reason": "r", "rubric_version": "evidence-dimensions-v1"},
        {"supported": True, "confidence": 0.8, "checks": ["x"], "reason": "", "rubric_version": "evidence-dimensions-v1"},
        {"supported": True, "confidence": 0.8, "checks": ["x"], "reason": "r", "rubric_version": "other-v1"},
        {"supported": True, "confidence": 0.8, "checks": ["x"], "reason": "r"},
    ],
)
async def test_evidence_audit_handler_rejects_malformed_scorecard(
    payload: dict[str, Any],
) -> None:
    bundle = load_config()
    reg = build_registry()
    prov = TamperProvider(audit_payload=payload)
    ctx = _ctx(bundle, prov)
    extracted, red = await _extract(reg, ctx, bundle, PII_RESUME, "doc-audit-bad")
    m = await reg.invoke(
        "match-score",
        {
            "job": JOB,
            "parsed_text": PII_RESUME,
            "llm_redacted_text": red,
            "profile": PROFILE_A,
            "resume_evidence_bundle": extracted,
            "doc_id": "doc-audit-bad",
        },
        ctx,
    )
    assert m.ok, m.error
    res = await reg.invoke(
        "evidence-audit",
        {
            "job": JOB,
            "parsed_text": PII_RESUME,
            "llm_redacted_text": red,
            "profile": PROFILE_A,
            "dimensions": m.data["dimensions"],
            "resume_evidence_bundle": extracted,
            "doc_id": "doc-audit-bad",
        },
        ctx,
    )
    assert res.ok is False and res.error.code == "LLM_BAD_SCHEMA"


async def test_audit_timeout_is_explicitly_unverified_and_scores_unchanged(tmp_path: Path) -> None:
    base_res, _ = await _run_engine(tmp_path / "base", PII_RESUME, "app-audit-base2")
    base_total = base_res.state["match_report"]["total"]
    timeout_res, timeout_prov = await _run_engine(
        tmp_path / "timeout",
        PII_RESUME,
        "app-audit-timeout",
        provider=TamperProvider(audit_timeout=True),
    )
    # 默认同步链路不调用审计：超时注入不会进入流程，分数不变、state 保持 None
    assert timeout_prov.calls_by_purpose.get("evidence_audit", 0) == 0
    assert timeout_res.state["match_report"]["total"] == base_total
    assert timeout_res.state["evidence_audit"] is None

    # 显式直调：超时以 provider 错误码 fail-closed 暴露，不产生非法审计结论
    direct = await _direct_audit(
        base_res.state["match_report"]["dimensions"],
        base_res.state["resume_evidence_bundle"],
        "resume:app-audit-base2",
        provider=TamperProvider(audit_timeout=True),
    )
    assert direct.ok is False
    assert direct.error.code == "LLM_TIMEOUT"
    assert "超时" in direct.error.message


async def test_audit_bad_schema_and_heuristic_verdicts_are_explicit(tmp_path: Path) -> None:
    base_res, _ = await _run_engine(tmp_path / "base", PII_RESUME, "app-audit-base3")
    base_total = base_res.state["match_report"]["total"]

    # 默认链路带 marker 也不调用审计：三份简历均 state None 且总分与基线一致
    bad_res, bad_prov = await _run_engine(
        tmp_path / "bad",
        PII_RESUME + "\nMOCK_NEG_AUDIT_BAD_SCHEMA\n",
        "app-audit-bad",
    )
    assert bad_prov.calls_by_purpose.get("evidence_audit", 0) == 0
    assert bad_res.state["evidence_audit"] is None
    assert bad_res.state["match_report"]["total"] == base_total

    low_res, low_prov = await _run_engine(
        tmp_path / "low",
        PII_RESUME + "\nMOCK_NEG_AUDIT_LOW\n",
        "app-audit-low",
    )
    assert low_prov.calls_by_purpose.get("evidence_audit", 0) == 0
    assert low_res.state["evidence_audit"] is None
    assert low_res.state["match_report"]["total"] == base_total

    unsupported_res, unsupported_prov = await _run_engine(
        tmp_path / "unsupported",
        PII_RESUME + "\nMOCK_NEG_AUDIT_UNSUPPORTED\n",
        "app-audit-unsupported",
    )
    assert unsupported_prov.calls_by_purpose.get("evidence_audit", 0) == 0
    assert unsupported_res.state["evidence_audit"] is None
    assert unsupported_res.state["match_report"]["total"] == base_total

    # 显式/离线直调保留评分卡校验与启发式 verdict 业务断言
    audit_bad = await _direct_audit(
        bad_res.state["match_report"]["dimensions"],
        bad_res.state["resume_evidence_bundle"],
        "resume:app-audit-bad",
        text=PII_RESUME + "\nMOCK_NEG_AUDIT_BAD_SCHEMA\n",
    )
    assert audit_bad.ok is False and audit_bad.error.code == "LLM_BAD_SCHEMA"

    audit_low = await _direct_audit(
        low_res.state["match_report"]["dimensions"],
        low_res.state["resume_evidence_bundle"],
        "resume:app-audit-low",
        text=PII_RESUME + "\nMOCK_NEG_AUDIT_LOW\n",
    )
    assert audit_low.ok, audit_low.error
    low_audit = audit_low.data["audit"]
    assert low_audit["supported"] is True and low_audit["confidence"] == 0.3
    assert low_audit["verdict"] == "manual"

    audit_unsupported = await _direct_audit(
        unsupported_res.state["match_report"]["dimensions"],
        unsupported_res.state["resume_evidence_bundle"],
        "resume:app-audit-unsupported",
        text=PII_RESUME + "\nMOCK_NEG_AUDIT_UNSUPPORTED\n",
    )
    assert audit_unsupported.ok, audit_unsupported.error
    unsupported_audit = audit_unsupported.data["audit"]
    assert unsupported_audit["supported"] is False
    assert unsupported_audit["verdict"] == "reject"
    # 显式审计不改写任何总分/维度分
    assert bad_res.state["match_report"]["total"] == base_total
    assert low_res.state["match_report"]["total"] == base_total
    assert unsupported_res.state["match_report"]["total"] == base_total


# --------------------------------------------------------------------------- #
# 5. repair ≤1 / 仍失败降级；step_runs 白名单；16 节点边冻结
# --------------------------------------------------------------------------- #
async def test_core_and_optional_negatives_repair_once_then_downgrade(tmp_path: Path) -> None:
    core_res, core_prov = await _run_engine(
        tmp_path / "core",
        PII_RESUME + "\nMOCK_NEG_QUOTE_CORE\n",
        "app-neg-core",
    )
    core_rep = core_res.state["match_report"]
    assert core_prov.calls_by_purpose.get("resume_extract") == 1
    assert core_prov.calls_by_purpose.get("repair_evidence") == 1
    assert core_prov.calls_by_purpose.get("evidence_audit", 0) == 0
    assert core_rep["total"] is None and core_rep["score_status"] == "insufficient_evidence"
    d03 = next(d for d in core_rep["dimensions"] if d["id"] == "d03")
    assert d03["status"] == "insufficient_evidence" and d03["score"] is None
    assert d03["quote"] == "" and d03["span"] is None and d03["evidence_ids"] == []
    assert "evidence_downgraded:d03" in core_rep["flags"]
    # 降级由共享校验唯一裁判；默认链路不生成同步审计状态
    assert core_res.state["evidence_audit"] is None

    opt_res, opt_prov = await _run_engine(
        tmp_path / "opt",
        PII_RESUME + "\nMOCK_NEG_QUOTE_OPTIONAL\n",
        "app-neg-opt",
    )
    opt_rep = opt_res.state["match_report"]
    assert opt_prov.calls_by_purpose.get("repair_evidence") == 1
    assert opt_rep["total"] is not None
    d08 = next(d for d in opt_rep["dimensions"] if d["id"] == "d08")
    assert d08["status"] == "optional_missing" and d08["score"] == 0.0
    assert d08["quote"] == "" and d08["span"] is None and d08["evidence_ids"] == []
    assert "evidence_downgraded:d08" in opt_rep["flags"]


async def test_blue_team_reeval_reuses_bundle_and_does_not_reaudit_or_reextract(
    tmp_path: Path,
) -> None:
    res, prov = await _run_engine(
        tmp_path,
        PII_RESUME + "\nMOCK_NEG_REFLECT\n",
        "app-reflect",
    )
    assert prov.calls_by_purpose.get("resume_extract") == 1
    assert prov.calls_by_purpose.get("match_scores") == 2
    assert prov.calls_by_purpose.get("evidence_audit", 0) == 0
    assert res.state["evidence_audit"] is None
    rep = res.state["match_report"]
    assert rep["total"] is not None
    # 复评后的维度同样由共享校验回填主引用
    assert all(
        d["span"]["field"] == f"dim:{d['id']}"
        for d in rep["dimensions"]
        if d["status"] == "scored"
    )


async def test_step_runs_audit_whitelist_and_no_pii_or_quote(tmp_path: Path) -> None:
    prov = MockProvider()
    eng = ScreeningEngine(_settings(tmp_path), provider=prov, registry=build_registry())
    async with eng:
        res = await eng.start(
            "app-s3-audit",
            JOB,
            resume_text=PII_RESUME,
            resume_doc_id="resume:s3-audit",
        )
        assert res.interrupted is True and res.status == "awaiting_hr"
        rows = await eng.store.list_step_runs(thread_id=res.thread_id)
    # 默认 match_draft 摘出 evidence-audit：不再产生同步审计调用与摘要
    assert prov.calls_by_purpose.get("evidence_audit", 0) == 0
    assert res.state["evidence_audit"] is None
    assert len(rows) >= 8
    for row in rows:
        blob = row["output_json"] + "\n" + row["error"]
        for pii in ("李雷", "13800138000", "lilei@example.com"):
            assert pii not in blob
        for forbidden in ('"quote"', '"parsed_text"', '"llm_redacted_text"', '"profile"'):
            assert forbidden not in row["output_json"]
        for forbidden in ('"quote"', '"parsed_text"', '"llm_redacted_text"'):
            assert forbidden not in row["error"]

    match_rows = [r for r in rows if r["node"] == "match_draft"]
    assert len(match_rows) == 1
    mrow = match_rows[0]
    assert mrow["prompt_version"] == "match-score@v0.2"
    mout = json.loads(mrow["output_json"])
    skills = {s["skill"]: s for s in mout["skills"]}
    assert set(skills) == {"resume-extract", "match-score"}
    assert "evidence-audit" not in skills
    assert skills["match-score"]["prompt_version"] == "match-score@v0.2"
    for s in skills.values():
        assert s["ok"] is True and s["mode"] == "mock" and s["tokens"] > 0
    assert "evidence_audit" not in mout["result"]
    assert "MOCK 独立审计" not in mrow["output_json"]

    # 显式/离线传入 evidence_audit 时，step_recorder 白名单摘要能力仍保留且无 quote/PII
    from app.engine.step_recorder import _summarize_result

    explicit_summary = _summarize_result(
        {
            "evidence_audit": {
                "status": "verified",
                "supported": True,
                "confidence": 0.82,
                "verdict": "pass",
                "rubric_version": DIMENSION_RULE_VERSION,
                "threshold_band": "medium",
                "heuristic": True,
                "checks": ["evidence_ids_in_catalog"],
                "reason": "李雷 13800138000 lilei@example.com 敏感理由",
                "prompt_version": "evidence-audit@v0.1",
                "prompt_hash": "a" * 64,
                "model": "mock",
                "mode": "mock",
                "error_code": "",
                "error_message": "审计运行失败",
            }
        }
    )
    audit_summary = explicit_summary["evidence_audit"]
    assert set(audit_summary) == {
        "status",
        "supported",
        "confidence",
        "verdict",
        "rubric_version",
        "threshold_band",
        "heuristic",
        "checks_count",
        "prompt_version",
        "prompt_hash",
        "model",
        "mode",
        "error_code",
        "error_message",
    }
    assert audit_summary["status"] == "verified"
    assert audit_summary["verdict"] == "pass"
    assert audit_summary["checks_count"] == 1
    assert "reason" not in audit_summary and "checks" not in audit_summary
    assert audit_summary["prompt_version"] == "evidence-audit@v0.1"
    serialized = json.dumps(explicit_summary, ensure_ascii=False)
    for pii in ("李雷", "13800138000", "lilei@example.com"):
        assert pii not in serialized


async def test_s3_keeps_sixteen_nodes_and_frozen_edges(tmp_path: Path) -> None:
    store = await BusinessStore.open(tmp_path / "s3-graph.sqlite")
    try:
        builder = build_screening_graph(
            EngineDeps(
                bundle=load_config(),
                provider=MockProvider(),
                registry=build_registry(),
                store=store,
            )
        )
        graph = builder.compile().get_graph()
        nodes = {n for n in graph.nodes if not n.startswith("__")}
        edges = {(e.source, e.target, bool(e.conditional)) for e in graph.edges}
    finally:
        await store.close()
    assert len(SCENE1_NODE_NAMES) == 16
    assert nodes == set(SCENE1_NODE_NAMES)
    expected = {
        ("__start__", "ingest_parse", False),
        ("hard_filter", "match_draft", True),
        ("hard_filter", "rejected_hard_gate", True),
        ("hard_filter", "needs_manual_education", True),
        ("rejected_hard_gate", "persist_and_notify", False),
        ("needs_manual_education", "persist_and_notify", False),
        ("evidence_verify", "repair_evidence", True),
        ("evidence_verify", "aggregate_score", True),
        ("repair_evidence", "evidence_verify", False),
        ("aggregate_score", "blue_team_reflect", False),
        ("blue_team_reflect", "blue_team_reflect", True),
        ("blue_team_reflect", "hr_gate", True),
        ("hr_gate", "hr_gate", True),
        ("hr_gate", "question_gen", True),
        ("hr_gate", "persist_and_notify", True),
        ("hr_gate", "__end__", True),
        ("question_gen", "question_validate", False),
        ("question_validate", "lock_question_set", True),
        ("question_validate", "question_supplement", True),
        ("question_validate", "persist_and_notify", True),
        ("question_supplement", "question_gen", False),
        ("lock_question_set", "persist_and_notify", False),
        ("persist_and_notify", "__end__", False),
    }
    assert expected <= edges
    assert len([e for e in edges if e[0] == "hard_filter" and e[2]]) == 3


# --------------------------------------------------------------------------- #
# 6. 50 份 kit 抽取探针 + resume-009 引擎端到端探针
# --------------------------------------------------------------------------- #
async def test_default_match_draft_does_not_invoke_evidence_audit(tmp_path: Path) -> None:
    """audit-p0 摘出：默认 match_draft 只调 resume-extract + match-score，不调 evidence-audit。"""
    prov = MockProvider()
    eng = ScreeningEngine(_settings(tmp_path), provider=prov, registry=build_registry())
    async with eng:
        res = await eng.start(
            "app-audit-extracted",
            JOB,
            resume_text=PII_RESUME,
            resume_doc_id="resume:app-audit-extracted",
        )
        assert res.interrupted is True and res.status == "awaiting_hr"
        rows = await eng.store.list_step_runs(thread_id=res.thread_id)
    assert prov.calls_by_purpose.get("evidence_audit", 0) == 0
    assert res.state["evidence_audit"] is None
    md_rows = [r for r in rows if r["node"] == "match_draft"]
    assert len(md_rows) == 1
    md_row = md_rows[0]
    assert md_row["prompt_version"] == "match-score@v0.2"
    md_out = json.loads(md_row["output_json"])
    skills = {s["skill"]: s for s in md_out["skills"]}
    assert set(skills) == {"resume-extract", "match-score"}
    assert md_row["prompt_version"] == skills["match-score"]["prompt_version"]
    assert len(skills["match-score"]["prompt_hash"]) == 64
    assert "evidence_audit" not in md_out["result"]
    # 唯一裁判仍由共享校验产出主引用/降级；总分与证据与既有契约一致
    rep = res.state["match_report"]
    assert rep["total"] == 59.6 and rep["score_status"] == "scored"
    for d in rep["dimensions"]:
        if d["status"] == "scored":
            assert d["quote"] and d["span"] and d["evidence_ids"]
            assert d["span"]["field"] == f"dim:{d['id']}"


async def test_resume_parse_kit_fifty_documents_extract_probe() -> None:
    docs = json.loads(
        (REPO_ROOT / "tests/fixtures/resume_parse_kit.json").read_text(encoding="utf-8")
    )["documents"]
    assert len(docs) == 50
    bundle = load_config()
    reg = build_registry()
    prov = MockProvider()
    ctx = _ctx(bundle, prov)
    ok_count = 0
    catalog_total = 0
    unverified_total = 0
    no_catalog: list[str] = []
    for doc in docs:
        res = await reg.invoke(
            "resume-extract",
            {
                "doc_id": doc["doc_id"],
                "parsed_text": doc["markdown"],
                "llm_redacted_text": doc["llm_redacted_text"],
                "injection_hits": [],
            },
            ctx,
        )
        assert res.ok, f"{doc['file']}: {res.error}"
        ok_count += 1
        catalog_total += len(res.data["evidence_catalog"])
        unverified_total += res.data["evidence_meta"]["evidence_unverified_count"]
        if not res.data["evidence_catalog"]:
            no_catalog.append(doc["file"])
    assert ok_count == 50
    assert catalog_total >= 2000
    assert unverified_total == 0
    assert no_catalog == ["resume-007-edge-short.docx"]


async def test_resume_009_engine_end_to_end_v2_evidence_and_audit(tmp_path: Path) -> None:
    docs = json.loads(
        (REPO_ROOT / "tests/fixtures/resume_parse_kit.json").read_text(encoding="utf-8")
    )["documents"]
    doc = next(d for d in docs if d["file"] == "resume-009-strong.pdf")
    prov = MockProvider()
    eng = ScreeningEngine(_settings(tmp_path), provider=prov, registry=build_registry())
    async with eng:
        res = await eng.start(
            "app-s3-resume-009",
            JOB,
            resume_text=doc["markdown"],
            resume_doc_id=doc["doc_id"],
        )
        assert res.interrupted is True and res.status == "awaiting_hr"
        state = res.state
        rep = state["match_report"]
        bundle = state["resume_evidence_bundle"]
        catalog_ids = {e["evidence_id"] for e in bundle["evidence_catalog"]}
        dim_cat_ids = rep["dimension_catalog_evidence_ids"]
        dim_ev_ids = rep["dimension_evidence_ids"]
        assert rep["total"] is not None and rep["score_status"] == "scored"
        scored_dims = [d for d in rep["dimensions"] if d["status"] == "scored"]
        assert len(scored_dims) >= 9
        for d in scored_dims:
            assert d["quote"] and d["span"] and d["evidence_ids"]
            assert d["span"]["field"] == f"dim:{d['id']}"
            assert d["span"]["quote"] == d["quote"]
            assert dim_cat_ids.get(d["id"]) == d["evidence_ids"]
            assert set(d["evidence_ids"]) <= catalog_ids
            assert len(dim_ev_ids.get(d["id"], [])) == 1
        # 证据目录映射到 10 个有效维度；维度 span 与 catalog 映射都保留
        assert len(dim_cat_ids) == len(scored_dims)
        assert len(rep["catalog_dimension_map"]) > 0
        for m in rep["catalog_dimension_map"]:
            assert m["catalog_evidence_id"] in catalog_ids
            assert m["dimension_evidence_id"].startswith(
                f"ev:{doc['doc_id']}:dim:{m['dimension_id']}:"
            )
        # 默认同步链路不调用 evidence-audit：state 为 None、calls 无审计 purpose
        assert state["evidence_audit"] is None
        assert "evidence_audit" not in prov.calls_by_purpose
        assert prov.calls_by_purpose == {
            "extract_profile": 1,
            "resume_extract": 1,
            "match_scores": 1,
            "blue_team_review": 1,
        }
        # 显式/离线直调 evidence-audit：独立评分卡仍可用且不改分
        direct = await _direct_audit(
            rep["dimensions"],
            bundle,
            doc["doc_id"],
            text=doc["markdown"],
        )
        assert direct.ok, direct.error
        audit = direct.data["audit"]
        assert audit["supported"] is True and audit["verdict"] == "pass"
        assert audit["confidence"] == 0.82
        assert audit["rubric_version"] == DIMENSION_RULE_VERSION
        assert direct.meta.prompt_version == "evidence-audit@v0.1"
    # 50 份 kit 抽取探针独立覆盖；resume-009 端到端校验 evidence_refs 来自实际 span
    assert len(rep["evidence_refs"]) >= len(scored_dims)
    assert rep["evidence_verified_count"] > 0
    assert rep["resume_taxonomy_version"] == "0.2.0"
