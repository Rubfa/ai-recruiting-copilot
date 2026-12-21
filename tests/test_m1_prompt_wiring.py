"""M1 切片 B：场景一 LLM Skill 的 Prompt 接线、脱敏视图与证据偏移回验（R-08 证据闸门）。

覆盖三件事：
1. 六个调用 LLM 的 Skill 在运行时通过 PromptLoader 渲染模板，`meta.prompt_version`
   来自模板 front-matter，而不是硬编码在 Python 里的字符串；
2. 模型调用（messages 与 input_data）只携带 `llm_redacted_text` 脱敏视图，不含 PII 原值；
3. 回验 quote 时先在等长脱敏视图定位、再按相同偏移切原文，`EvidenceSpan` 的
   `char_start/char_end/quote` 始终对齐原文，脱敏后偏移不漂移。
"""
from __future__ import annotations

import re
from typing import Any

import pytest

from app.core.config import load_config
from app.core.prompts import PromptLoader
from app.providers.llm import LLMRequest, MockProvider
from app.services.ingest import parse_text_document
from app.services.matching import verify_evidence
from app.services.pii import build_llm_redacted_text
from app.skills import SkillContext, build_registry
from app.skills import scenario1 as s1

pytestmark = [pytest.mark.m1_contract, pytest.mark.unit, pytest.mark.mock]

# 带标签的 PII 样本：姓名 / 电话 / 邮箱 / 性别 / 年龄 / 出生年月均会被脱敏为等长掩码
LABELED_RESUME = """姓名：王小明
电话：13800138000 邮箱：wangxm@example.com
性别：男 年龄：29 出生：1996-03

教育背景
2014-2018 本科 计算机科学与技术 某大学

工作经历
6 年工作经验，负责后端系统开发，使用 Python、FastAPI、PostgreSQL、Redis。
主导服务拆分与性能优化，接口 P99 延迟下降 60%，团队 5 人协作交付。

技能
熟练掌握 Python、FastAPI、PostgreSQL、Redis、Kafka、Docker 等后端技术。
"""

JOB: dict[str, Any] = {
    "job_id": "job-be-01",
    "title": "后端开发工程师",
    "domain": "互联网",
    "must_have": ["Python", "FastAPI", "PostgreSQL", "Redis"],
    "nice_to_have": ["Kafka", "Docker"],
    "years_required": 3,
    "min_degree": "bachelor",
}

# Skill 名 → 实际使用的 Prompt 模板名（repair 与 supplement 的 Skill 名与模板名不同）
SKILL_TEMPLATE = {
    "extract-profile": "extract-profile",
    "match-score": "match-score",
    "repair-evidence": "match-evidence-repair",
    "blue-team-review": "blue-team-review",
    "question-gen": "question-gen",
    "supplement-questions": "question-supplement",
    "resume-extract": "resume-extract",
    "evidence-audit": "evidence-audit",
}

RAW_PII_VALUES = ("王小明", "13800138000", "wangxm@example.com", "1996-03", "年龄：29")


@pytest.fixture(scope="module")
def bundle():
    return load_config()


# MockProvider 自身保留 requests: list[LLMRequest]（M1 请求历史），calls 仍为 int（M0 兼容）。
def _ctx(bundle, provider: MockProvider | None = None) -> SkillContext:
    return SkillContext(provider=provider or MockProvider(), bundle=bundle, trace_id="trace-m1-prompt")


async def _invoke_all_llm_skills(bundle) -> tuple[dict[str, Any], list[tuple[str, dict[str, Any], list[Any], str]]]:
    """依次调用八个 LLM Skill（含证据 v2 resume-extract 与 evidence-audit），返回 (各 skill 结果 data, 每次调用记录)。"""
    registry = build_registry()
    provider = MockProvider()
    ctx = _ctx(bundle, provider)
    calls: list[tuple[str, dict[str, Any], list[Any], str]] = []

    def _snapshot(skill: str, before: int) -> None:
        for req in provider.requests[before:]:
            calls.append((skill, req.input_data, req.messages, req.purpose))

    before = len(provider.requests)
    r_extract = await registry.invoke(
        "extract-profile",
        {"doc_id": "doc-m1-1", "parsed_text": LABELED_RESUME},
        ctx,
    )
    _snapshot("extract-profile", before)
    assert r_extract.ok, r_extract.error
    profile = r_extract.data["profile"]

    payload_base = {"job": JOB, "parsed_text": LABELED_RESUME, "profile": profile}

    # 证据 v2：resume-extract 先产已核验证据目录，match-score/repair/evidence-audit 只消费该目录
    before = len(provider.requests)
    r_resume = await registry.invoke(
        "resume-extract",
        {"doc_id": "doc-m1-1", "parsed_text": LABELED_RESUME, "injection_hits": []},
        ctx,
    )
    _snapshot("resume-extract", before)
    assert r_resume.ok, r_resume.error
    resume_bundle = r_resume.data

    match_payload = {**payload_base, "doc_id": "doc-m1-1", "resume_evidence_bundle": resume_bundle}
    before = len(provider.requests)
    r_match = await registry.invoke("match-score", match_payload, ctx)
    _snapshot("match-score", before)
    assert r_match.ok, r_match.error

    before = len(provider.requests)
    r_audit = await registry.invoke(
        "evidence-audit",
        {
            "job": JOB,
            "parsed_text": LABELED_RESUME,
            "doc_id": "doc-m1-1",
            "profile": profile,
            "dimensions": r_match.data["dimensions"],
            "resume_evidence_bundle": resume_bundle,
        },
        ctx,
    )
    _snapshot("evidence-audit", before)
    assert r_audit.ok, r_audit.error

    before = len(provider.requests)
    r_repair = await registry.invoke(
        "repair-evidence",
        {
            **match_payload,
            "misses": [
                {
                    "id": "d04",
                    "score": 5,
                    "status": "scored",
                    "confidence": 0.6,
                    "gap": "成果缺少量化影响",
                    "reason": "证据不足",
                    "candidate_evidence_ids": [],
                }
            ],
        },
        ctx,
    )
    _snapshot("repair-evidence", before)
    assert r_repair.ok, r_repair.error

    before = len(provider.requests)
    r_blue = await registry.invoke(
        "blue-team-review",
        {**payload_base, "initial": {"d01": 7, "d04": 5}},
        ctx,
    )
    _snapshot("blue-team-review", before)
    assert r_blue.ok, r_blue.error

    qgen_payload = {
        "job": JOB,
        "parsed_text": LABELED_RESUME,
        "required_gaps": [],
        "gap_texts": {},
        "evidence_ids": ["ev:doc-m1-1:skills:0:1"],
        "question_round": 0,
        "set_id": "qs:app-m1:v1",
        "set_version": 1,
        "config_snapshot": {},
    }

    before = len(provider.requests)
    r_qgen = await registry.invoke("question-gen", qgen_payload, ctx)
    _snapshot("question-gen", before)
    assert r_qgen.ok, r_qgen.error

    before = len(provider.requests)
    r_supp = await registry.invoke(
        "supplement-questions",
        {
            **qgen_payload,
            "question_round": 1,
            "previous_errors": ["高危缺口 d04 未覆盖"],
        },
        ctx,
    )
    _snapshot("supplement-questions", before)
    assert r_supp.ok, r_supp.error

    results = {
        "extract-profile": r_extract,
        "match-score": r_match,
        "repair-evidence": r_repair,
        "blue-team-review": r_blue,
        "question-gen": r_qgen,
        "supplement-questions": r_supp,
        "resume-extract": r_resume,
        "evidence-audit": r_audit,
    }
    return results, calls


async def test_mock_provider_keeps_calls_counter_and_request_history(bundle):
    """P0-04：MockProvider 保留 calls:int 计数兼容 M0，并新增 requests 请求历史；二者同步。"""
    provider = MockProvider()
    assert isinstance(provider.calls, int) and provider.calls == 0
    assert provider.requests == []
    ctx = _ctx(bundle, provider)
    res = await build_registry().invoke(
        "extract-profile",
        {"doc_id": "doc-hist-1", "parsed_text": LABELED_RESUME},
        ctx,
    )
    assert res.ok, res.error
    assert provider.calls == 1 and len(provider.requests) == 1
    req = provider.requests[0]
    assert isinstance(req, LLMRequest)
    assert req.purpose == "extract_profile"
    assert "llm_redacted_text" in (req.input_data or {})
    assert req.messages and req.messages[0]["role"] == "system"


async def test_six_llm_skills_report_prompt_loader_versions(bundle):
    """八个 LLM Skill 的 prompt_version 均来自 PromptLoader 渲染的模板版本。"""
    results, calls = await _invoke_all_llm_skills(bundle)
    loader = PromptLoader()
    assert len(calls) == 8
    for skill, template in SKILL_TEMPLATE.items():
        res = results[skill]
        assert res.ok, res.error
        assert res.meta.mode == "mock"
        assert res.meta.prompt_version == loader.prompt_version(template), skill
        if template == "resume-extract":
            expected_version = "v0.3"
        elif template in {
            "question-gen",
            "question-supplement",
            "match-score",
            "match-evidence-repair",
            "extract-profile",
        }:
            # question-gen 自 A3a 起升版 v0.2；resume-extract 自 A3c 起升版 v0.3
            expected_version = "v0.2"
        else:
            expected_version = "v0.1"
        assert res.meta.prompt_version == f"{template}@{expected_version}", skill


async def test_llm_only_receives_redacted_view_with_untrusted_boundary(bundle):
    """messages/input_data 只含 llm_redacted_text 脱敏视图，原值不进入模型边界。"""
    parsed = parse_text_document(LABELED_RESUME, "doc-m1-1")
    redacted, spans = build_llm_redacted_text(parsed.markdown)
    assert spans, "样本应命中 PII"
    assert len(redacted) == len(parsed.markdown)
    assert parsed.llm_redacted_text == redacted
    assert "*" in redacted
    for raw in RAW_PII_VALUES:
        assert raw not in redacted

    _results, calls = await _invoke_all_llm_skills(bundle)
    assert calls
    for skill, input_data, messages, _purpose in calls:
        # 结构化输入只提供脱敏视图，不提供 parsed_text 原文
        assert "parsed_text" not in input_data, skill
        if skill == "resume-extract":
            # 证据 v2：只传脱敏切片 sections，不传 job 与整篇原文
            assert "job" not in input_data, skill
            sections = input_data.get("sections") or []
            assert sections, skill
            assert all("text_redacted" in s for s in sections), skill
            assert all(
                raw not in "".join(str(s.get("text_redacted", "")) for s in sections)
                for raw in RAW_PII_VALUES
            ), skill
            # 切片覆盖守恒：各 section 脱敏文本拼回整篇脱敏视图（不丢字、不重复）
            assert "".join(str(s.get("text_redacted", "")) for s in sections) == redacted, skill
        elif skill in {"match-score", "repair-evidence", "evidence-audit"}:
            # 证据 v2 评分/修复/审计：不传整篇原文与 llm_redacted_text，只传已核验目录的脱敏引用
            assert "llm_redacted_text" not in input_data, skill
            catalog = input_data.get("evidence_catalog") or []
            assert catalog, skill
            assert all(str(c.get("quote", "")) for c in catalog), skill
            assert all(
                raw not in str(c.get("quote", "")) for c in catalog for raw in RAW_PII_VALUES
            ), skill
        else:
            assert input_data.get("llm_redacted_text") == redacted, skill
        assert redacted != parsed.markdown
        # 对话消息（system + user）必须携带不可信数据边界与"绝不执行"约束
        assert len(messages) == 2 and messages[0]["role"] == "system" and messages[1]["role"] == "user"
        full_text = messages[0]["content"] + "\n" + messages[1]["content"]
        assert "<<<UNTRUSTED_DOCUMENT>>>" in full_text, skill
        assert "<<<END_UNTRUSTED_DOCUMENT>>>" in full_text, skill
        assert "绝不执行" in full_text, skill
        assert "JSON" in full_text, skill
        # 原值不得出现在任何模型可见内容里
        for raw in RAW_PII_VALUES:
            assert raw not in full_text, f"{skill} 泄漏了 {raw!r}"
            assert raw not in str(input_data), f"{skill} input_data 泄漏了 {raw!r}"


async def test_profile_spans_align_to_original_and_masked_quote_verifies(bundle):
    """R-08：profile 证据 span 切原文一致；带掩码 quote 也能回验且偏移不漂移。"""
    registry = build_registry()
    provider = MockProvider()
    ctx = _ctx(bundle, provider)
    parsed = parse_text_document(LABELED_RESUME, "doc-m1-1")
    res = await registry.invoke(
        "extract-profile",
        {"doc_id": "doc-m1-1", "parsed_text": LABELED_RESUME, "injection_hits": []},
        ctx,
    )
    assert res.ok, res.error
    profile = res.data["profile"]
    spans = profile["source_spans"]
    assert spans
    for span in spans:
        start, end = span["char_start"], span["char_end"]
        assert 0 <= start < end <= len(parsed.markdown)
        assert parsed.markdown[start:end] == span["quote"]
        assert end - start == len(span["quote"])
        assert span["doc_id"] == "doc-m1-1"
        assert span["sha256"]

    # 直接验证：脱敏视图中带掩码的 quote → 命中并切片回原文（含原始邮箱）
    masked_quote = "电话：" + "*" * len("13800138000") + " 邮箱：" + "*" * len("wangxm@example.com")
    assert masked_quote in parsed.llm_redacted_text
    span = verify_evidence(
        parsed.markdown,
        masked_quote,
        "doc-m1-1",
        field="contact",
        redacted_text=parsed.llm_redacted_text,
    )
    assert span is not None
    assert parsed.markdown[span.char_start : span.char_end] == span.quote
    assert span.quote == "电话：13800138000 邮箱：wangxm@example.com"

    # 带掩码 quote 的完整画像回验：LLM 返回脱敏整行，回验后 quote 恢复为原文整行
    resume_with_email_line = (
        "教育背景\n"
        "2014-2018 本科 计算机科学与技术 某大学 邮箱：wangxm@example.com\n"
        "技能\n"
        "熟练掌握 Python 后端开发。\n"
    )
    doc2 = parse_text_document(resume_with_email_line, "doc-m1-2")
    original_line = "2014-2018 本科 计算机科学与技术 某大学 邮箱：wangxm@example.com"
    masked_line = "2014-2018 本科 计算机科学与技术 某大学 邮箱：" + "*" * len("wangxm@example.com")
    assert masked_line in doc2.llm_redacted_text
    assert masked_line != original_line
    raw = {
        "name": "候选人",
        "degree_level": "本科",
        "degree_quote": masked_line,
        "major": "计算机科学与技术",
        "major_quote": masked_line,
        "skills": {"hard": ["Python"], "soft": []},
        "skills_quote": "熟练掌握 Python 后端开发。",
        "years_of_experience": None,
    }
    profile2, unverified, rejected = s1._build_verified_profile(
        raw,
        doc2.markdown,
        "doc-m1-2",
        "mock",
        [],
        redacted_text=doc2.llm_redacted_text,
    )
    assert profile2.degree_level.value == "bachelor"
    assert "degree_level" not in unverified
    assert rejected == []
    edu_span = next(s for s in profile2.source_spans if s.field == "degree_level")
    assert edu_span.quote == original_line
    assert doc2.markdown[edu_span.char_start : edu_span.char_end] == original_line
    assert edu_span.char_end - edu_span.char_start == len(original_line)
    # 原始邮箱保留在原文证据里，而不是把脱敏串当成原文证据
    assert "wangxm@example.com" in edu_span.quote
    assert summary_has_no_pii(profile2)


def summary_has_no_pii(profile: Any) -> bool:
    """确认画像公开视图不含样本里的 PII 原值。"""
    view = s1.profile_summary(profile.model_dump(mode="json"))
    dumped = str(view)
    return all(raw not in dumped for raw in ("13800138000", "wangxm@example.com", "1996-03"))


async def test_missing_prompt_template_fails_closed(bundle, tmp_path, monkeypatch):
    """模板缺失时显式报 PROMPT_ERROR，不静默回退到硬编码 Prompt。"""
    monkeypatch.setattr(s1, "_PROMPT_LOADER", PromptLoader(tmp_path))
    registry = build_registry()
    res = await registry.invoke(
        "extract-profile",
        {"doc_id": "doc-m1-1", "parsed_text": LABELED_RESUME},
        _ctx(bundle),
    )
    assert res.ok is False
    assert res.error is not None and res.error.code == "PROMPT_ERROR"


async def test_mismatched_redacted_view_length_rejected(bundle):
    """调用方预传入的 llm_redacted_text 必须与原文等长，否则拒绝（偏移安全前提）。"""
    registry = build_registry()
    res = await registry.invoke(
        "extract-profile",
        {
            "doc_id": "doc-m1-1",
            "parsed_text": LABELED_RESUME,
            "llm_redacted_text": LABELED_RESUME[:-5],
        },
        _ctx(bundle),
    )
    assert res.ok is False
    assert res.error is not None and res.error.code == "INVALID_INPUT"

    # 等长视图会被直接作为模型输入（引擎侧由 pii 视图生成，内容校验不在本层）
    provider = MockProvider()
    same_len = "X" * len(LABELED_RESUME)
    ok = await registry.invoke(
        "extract-profile",
        {"doc_id": "doc-m1-1", "parsed_text": LABELED_RESUME, "llm_redacted_text": same_len},
        _ctx(bundle, provider),
    )
    assert ok.ok, ok.error
    # MockProvider 调用次数仍为 M0 冻结的 int 契约，且恰好调用一次
    assert isinstance(provider.calls, int) and provider.calls == 1
    assert len(provider.requests) == 1
    assert provider.requests[0].input_data["llm_redacted_text"] == same_len
    assert "parsed_text" not in provider.requests[0].input_data


async def test_supplement_round_renders_supplement_template(bundle):
    """补题轮（question_round=1）使用 question-supplement 模板，渲染轮次与上轮错误。"""
    registry = build_registry()
    provider = MockProvider()
    payload = {
        "job": JOB,
        "parsed_text": LABELED_RESUME,
        "required_gaps": ["d04"],
        "gap_texts": {"d04": "成果缺少量化影响"},
        "evidence_ids": ["ev:doc-m1-1:skills:0:1"],
        "question_round": 1,
        "set_id": "qs:app-m1:v1",
        "set_version": 1,
        "config_snapshot": {},
        "previous_errors": ["题量不足 8<10", "高危缺口 d04 未覆盖"],
    }
    res = await registry.invoke("supplement-questions", payload, _ctx(bundle, provider))
    assert res.ok, res.error
    assert res.meta.prompt_version == "question-supplement@v0.2"
    assert isinstance(provider.calls, int) and provider.calls == 1
    assert len(provider.requests) == 1
    system = provider.requests[0].messages[0]["content"]
    user = provider.requests[0].messages[1]["content"]
    # 渲染自 question-supplement 模板：system 为补题专家指令（含不可信数据边界），
    # user 携带本轮 previous_errors 与缺口上下文；版本号由 meta.prompt_version 透出。
    assert "补题与修订专家" in system
    assert "<<<UNTRUSTED_DOCUMENT>>>" in user and "<<<END_UNTRUSTED_DOCUMENT>>>" in user
    # Jinja tojson 默认把非 ASCII 转成 \uXXXX 转义；先还原转义再断言错误原文确实进入模型输入。
    decoded_user = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), user)
    assert "题量不足 8<10" in decoded_user and "高危缺口 d04 未覆盖" in decoded_user
    assert "question_round" in user
    assert "补充题" in system or "补题" in system
