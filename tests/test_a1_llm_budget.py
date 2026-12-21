"""A1：LLMRequest 预算/超时/usage/finish_reason/截断修复与 per-purpose 预算测试（全 Mock，不联网）。"""
from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.config import CONFIG_FILES, ConfigError, load_config
from app.core.immutable import deep_freeze
from app.core.llm_budget import LLMConfigError, resolve_llm_budget, validate_llm_purposes
from app.providers.llm import (
    LLMProviderError,
    LLMRequest,
    MockProvider,
    OpenAICompatibleProvider,
)
from app.skills.base import (
    SkillContext,
    SkillExecutionError,
    SkillOutcome,
    SkillRegistry,
    SkillSpec,
    call_llm_json,
)
from app.skills.scenario1 import register_scenario1_skills

pytestmark = [pytest.mark.m1_contract, pytest.mark.unit, pytest.mark.mock]

MESSAGES = [
    {"role": "system", "content": "只输出 JSON"},
    {"role": "user", "content": "请输出字段 a"},
]


def _response(
    content: str,
    *,
    finish_reason: str | None = "stop",
    usage: dict[str, Any] | None = None,
    model: str = "real-model-x",
) -> httpx.Response:
    choice: dict[str, Any] = {
        "index": 0,
        "message": {"role": "assistant", "content": content},
    }
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    payload: dict[str, Any] = {"id": "chatcmpl-test", "model": model, "choices": [choice]}
    if usage is not None:
        payload["usage"] = usage
    return httpx.Response(200, json=payload)


def _provider(handler, **kwargs: Any) -> OpenAICompatibleProvider:
    params: dict[str, Any] = dict(
        api_key="sk-test-key-12345678",
        base_url="https://llm.test/v1",
        model="real-model",
        timeout_seconds=1.0,
        max_retries=0,
        json_repair_max=2,
    )
    params.update(kwargs)
    return OpenAICompatibleProvider(transport=httpx.MockTransport(handler), **params)


def _req(**kwargs: Any) -> LLMRequest:
    base: dict[str, Any] = {
        "purpose": "match_scores",
        "input_data": {"resume": "x"},
        "messages": MESSAGES,
        "expected_keys": ["a"],
    }
    base.update(kwargs)
    return LLMRequest(**base)


def test_request_model_max_tokens_timeout_and_usage_are_sent_and_captured() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content.decode("utf-8"))
        captured["timeout"] = request.extensions.get("timeout")
        return _response(
            '{"a": 1}',
            usage={"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150},
        )

    provider = _provider(handler)
    resp = asyncio.run(
        provider.complete(
            _req(model="override-model", max_tokens=2048, timeout_seconds=7.5)
        )
    )
    body = captured["body"]
    assert body["model"] == "override-model"
    assert body["max_tokens"] == 2048
    assert body["messages"] == MESSAGES
    assert resp.model == "real-model-x"
    assert resp.tokens == 150
    assert resp.prompt_tokens == 120
    assert resp.completion_tokens == 30
    assert resp.finish_reason == "stop"
    assert resp.truncated is False and resp.repaired is False
    timeout_ext = captured["timeout"]
    if isinstance(timeout_ext, dict):
        assert 7.5 in timeout_ext.values()
    else:
        assert float(getattr(timeout_ext, "read", 0)) == 7.5


def test_default_request_keeps_global_model_and_omits_invalid_max_tokens() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content.decode("utf-8")))
        return _response('{"a": 1}', usage={"total_tokens": 7})

    provider = _provider(handler)
    import asyncio

    asyncio.run(provider.complete(_req()))
    for invalid in (0, -5, True, None):
        asyncio.run(provider.complete(_req(max_tokens=invalid)))
    assert bodies[0]["model"] == "real-model"
    assert "max_tokens" not in bodies[0]
    assert all("max_tokens" not in body for body in bodies[1:])


def test_missing_usage_and_finish_reason_stays_null_without_crashing() -> None:
    provider = _provider(lambda request: _response('{"a": 1}', finish_reason=None))
    import asyncio

    resp = asyncio.run(provider.complete(_req()))
    assert resp.tokens == 0
    assert resp.prompt_tokens is None
    assert resp.completion_tokens is None
    assert resp.finish_reason == ""
    assert resp.truncated is False


def test_finish_reason_length_repair_success_is_not_silently_accepted() -> None:
    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append(body)
        if len(calls) == 1:
            # 即使截断内容碰巧是合法 JSON，也不得静默接受
            return _response('{"a": 1}', finish_reason="length", usage={"total_tokens": 10})
        return _response('{"a": 1}', finish_reason="stop", usage={"total_tokens": 20})

    provider = _provider(handler, json_repair_max=2)
    import asyncio

    resp = asyncio.run(provider.complete(_req(max_tokens=2048, expected_keys=["a"])))
    assert len(calls) == 2
    assert resp.repaired is True
    assert resp.finish_reason == "stop"
    assert resp.truncated is False
    repair_messages = calls[1]["messages"]
    assert repair_messages[-1]["role"] == "user"
    assert "截断" in repair_messages[-1]["content"]


def test_finish_reason_length_exhausts_repair_and_fails_explicitly() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _response('{"a": 1}', finish_reason="length", usage={"total_tokens": 10})

    provider = _provider(handler, json_repair_max=1)
    import asyncio

    with pytest.raises(LLMProviderError) as ei:
        asyncio.run(provider.complete(_req(max_tokens=2048)))
    err = ei.value
    assert err.code == "LLM_TRUNCATED"
    assert err.truncated is True
    assert calls == 2


def _bundle_with_purposes(purposes: dict[str, Any]):
    base = load_config()
    llm = {**base.settings["llm"], "purposes": purposes}
    settings = deep_freeze({**base.settings, "llm": llm})
    return replace(base, settings=settings)


def _registry_with_budget_skill(provider) -> tuple[SkillRegistry, SkillContext]:
    async def handler(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
        data, tokens, model = await call_llm_json(
            ctx,
            purpose="resume_extract",
            system_prompt="system",
            user_prompt="user",
            input_data={"resume": "x"},
        )
        return SkillOutcome(data=data, tokens=tokens, model=model)

    registry = SkillRegistry()
    registry.register(
        SkillSpec(
            name="resume-extract",
            version="1.0.0",
            description="test budget skill",
            handler=handler,
            input_schema={"type": "object", "properties": {}},
            output_schema={"type": "object", "properties": {}},
            prompt_version="resume-extract@v0.2",
            max_tokens=8192,
        )
    )
    ctx = SkillContext(provider=provider, bundle=load_config(), trace_id="trace-a1")
    return registry, ctx


def test_manifest_max_tokens_is_ceiling_only_and_not_sent_by_default() -> None:
    import asyncio

    provider = MockProvider()
    registry, ctx = _registry_with_budget_skill(provider)
    result = asyncio.run(registry.invoke("resume-extract", {}, ctx))
    assert result.ok is True
    sent = provider.requests[-1]
    assert sent.purpose == "resume_extract"
    # 真实 E2E 证明该网关对显式 max_tokens 处理异常：manifest 仅作上限校验，默认不下发
    assert sent.max_tokens is None
    assert sent.model is None and sent.timeout_seconds is None
    assert result.meta.max_tokens is None
    # Mock 无 usage：必须写 null / 空串，不伪造 0
    assert result.meta.prompt_tokens is None
    assert result.meta.completion_tokens is None
    assert result.meta.finish_reason == ""
    assert result.meta.truncated is False


def test_purpose_config_overrides_model_timeout_and_caps_max_tokens() -> None:
    import asyncio

    provider = MockProvider()
    registry, ctx = _registry_with_budget_skill(provider)
    ctx.bundle = _bundle_with_purposes(
        {"resume_extract": {"model": "fast-model", "max_tokens": 4096, "timeout_seconds": 12.5}}
    )
    result = asyncio.run(registry.invoke("resume-extract", {}, ctx))
    assert result.ok is True
    sent = provider.requests[-1]
    assert sent.model == "fast-model"
    assert sent.max_tokens == 4096
    assert sent.timeout_seconds == 12.5
    assert result.meta.max_tokens == 4096


def test_purpose_config_above_manifest_fails_closed_on_validation_and_runtime() -> None:
    default_budget = resolve_llm_budget("resume_extract", {"purposes": {}})
    assert default_budget.max_tokens is None
    assert default_budget.max_tokens_source == "unset"
    assert default_budget.manifest_max_tokens == 8192
    # 无 manifest 的 purpose：不编造 manifest 上限，只用显式配置或回退全局默认（None）
    unknown = resolve_llm_budget("custom_purpose", {"purposes": {}})
    assert unknown.max_tokens is None and unknown.manifest_max_tokens is None
    assert unknown.model is None and unknown.timeout_seconds is None
    # 显式配置未知 purpose（拼写错误）时必须 fail-closed，不得静默不生效
    with pytest.raises(LLMConfigError):
        resolve_llm_budget(
            "custom_purpose", {"purposes": {"custom_purpose": {"max_tokens": 1234}}}
        )
    assert (
        resolve_llm_budget(
            "resume_extract", {"purposes": {"resume_extract": {"max_tokens": 4096}}}
        ).max_tokens
        == 4096
    )
    with pytest.raises(LLMConfigError):
        validate_llm_purposes(
            {"resume_extract": {"max_tokens": 99999}},
            manifest_limits={"resume-extract": 8192},
        )
    with pytest.raises(LLMConfigError):
        validate_llm_purposes({"resume_extract": {"unknown_key": 1}})
    with pytest.raises(LLMConfigError):
        resolve_llm_budget(
            "resume_extract",
            {"purposes": {"resume_extract": {"max_tokens": 99999}}},
        )


def test_load_config_rejects_over_manifest_purpose_budget(tmp_path: Path) -> None:
    src = Path(__file__).resolve().parents[1] / "config"
    dst = tmp_path / "config"
    for rel in CONFIG_FILES:
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((src / rel).read_bytes())
    settings_path = dst / "settings.yaml"
    text = settings_path.read_text(encoding="utf-8")
    assert "purposes: {}" in text
    settings_path.write_text(
        text.replace(
            "purposes: {}",
            "purposes:\n    resume_extract:\n      max_tokens: 99999",
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as ei:
        load_config(dst)
    msg = str(ei.value)
    assert "resume_extract" in msg and "manifest" in msg


def test_registered_manifests_expose_max_tokens_on_specs() -> None:
    registry = SkillRegistry()
    register_scenario1_skills(registry)
    expected = {
        "resume-extract": 8192,
        "match-score": 2048,
        "extract-profile": 2048,
        "question-gen": 4096,
        "repair-evidence": 1024,
        "supplement-questions": 4096,
    }
    for name, max_tokens in expected.items():
        assert registry.get(name).max_tokens == max_tokens


def test_skill_failure_on_truncation_records_finish_reason_and_truncated_flag() -> None:
    import asyncio

    def handler(request: httpx.Request) -> httpx.Response:
        return _response('{"a": 1}', finish_reason="length", usage={"total_tokens": 10})

    provider = _provider(handler, json_repair_max=0, max_retries=0)
    registry, ctx = _registry_with_budget_skill(provider)
    # 仅显式 purpose 配置才下发 max_tokens；本用例验证显式 8192 时 meta 正确记录
    ctx.bundle = _bundle_with_purposes({"resume_extract": {"max_tokens": 8192}})
    result = asyncio.run(registry.invoke("resume-extract", {}, ctx))
    assert result.ok is False
    assert result.error is not None and result.error.code == "LLM_TRUNCATED"
    assert result.meta.truncated is True
    assert result.meta.finish_reason == "length"
    assert result.meta.max_tokens == 8192
    # 失败路径的 LLM 调用记录保留在 audit_sink 中（供 step_runs 审计）
    assert ctx.llm_calls and ctx.llm_calls[-1]["truncated"] is True


def test_empty_output_failure_carries_usage_and_finish_reason_across_retries() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _response(
            "",
            finish_reason="stop",
            usage={"prompt_tokens": 100, "completion_tokens": 0, "total_tokens": 100},
        )

    provider = _provider(handler, json_repair_max=0, max_retries=2)
    with pytest.raises(LLMProviderError) as ei:
        asyncio.run(provider.complete(_req()))
    err = ei.value
    assert calls == 3
    assert err.code == "LLM_EMPTY_OUTPUT" and err.retryable is True
    assert err.code != "LLM_TRUNCATED" and err.truncated is False
    assert err.tokens == 300 and err.prompt_tokens == 300 and err.completion_tokens == 0
    assert err.finish_reason == "stop"
    # 默认不下发 max_tokens：请求体不得带该字段
    bodies: list[dict[str, Any]] = []

    def capture(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content.decode("utf-8")))
        return _response("", finish_reason="stop", usage={"total_tokens": 10})

    provider2 = _provider(capture, json_repair_max=0, max_retries=0)
    with pytest.raises(LLMProviderError):
        asyncio.run(provider2.complete(_req()))
    assert bodies and all("max_tokens" not in body for body in bodies)
    # 失败路径的 SkillResult/SkillMeta 同样保留累计 usage 与 finish_reason（不因失败丢账）
    receiver = MockProvider()
    registry, ctx = _registry_with_budget_skill(receiver)
    ctx.provider = provider
    result = asyncio.run(registry.invoke("resume-extract", {}, ctx))
    assert result.ok is False and result.error is not None
    assert result.error.code == "LLM_EMPTY_OUTPUT"
    assert result.meta.tokens == 300
    assert result.meta.prompt_tokens == 300
    assert result.meta.completion_tokens == 0
    assert result.meta.finish_reason == "stop"
    assert result.meta.truncated is False
    assert result.meta.max_tokens is None


def test_empty_output_with_length_finish_reason_is_truncated_and_carries_usage() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _response(
            "",
            finish_reason="length",
            usage={"prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15},
        )

    provider = _provider(handler, json_repair_max=0, max_retries=1)
    with pytest.raises(LLMProviderError) as ei:
        asyncio.run(provider.complete(_req()))
    err = ei.value
    assert err.code == "LLM_TRUNCATED" and err.truncated is True
    assert err.tokens == 30 and err.prompt_tokens == 22 and err.completion_tokens == 8
    assert err.finish_reason == "length"


def test_skill_execution_error_still_returns_structured_failure() -> None:
    async def boom_handler(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
        raise SkillExecutionError("BOOM", "爆炸", retryable=False)

    registry = SkillRegistry()
    registry.register(
        SkillSpec(
            name="boom",
            version="1.0.0",
            description="boom",
            handler=boom_handler,
            input_schema={"type": "object", "properties": {}},
            output_schema={"type": "object", "properties": {}},
        )
    )
    ctx = SkillContext(provider=MockProvider(), bundle=load_config(), trace_id="t")
    import asyncio

    res = asyncio.run(registry.invoke("boom", {}, ctx))
    assert res.ok is False and res.error is not None and res.error.code == "BOOM"
    assert res.meta.prompt_tokens is None and res.meta.truncated is False