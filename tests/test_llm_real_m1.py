"""M1 切片 A：真实 OpenAI 兼容 Provider（httpx.MockTransport，不联网）+ fail-closed 接线。

覆盖：401 不重试、超时重试后显式错误、5xx 重试成功、非 JSON 修复重试成功/失败、
缺字段修复重试成功/失败、错误信息脱敏不回显 Key、mode 透传、真实模式缺 Key 显式报错、
Mock 默认与无静默回退。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.config import load_config
from app.core.settings import REPO_ROOT, Settings, load_settings
from app.domain.enums import LLMMode
from app.providers.llm import (
    LLMProviderError,
    LLMRequest,
    MockProvider,
    OpenAICompatibleProvider,
    ProviderConfigError,
    create_provider,
    create_provider_from_settings,
)

pytestmark = [pytest.mark.m1_contract, pytest.mark.unit, pytest.mark.mock]

MESSAGES = [
    {"role": "system", "content": "只输出 JSON"},
    {"role": "user", "content": "请输出字段 a"},
]


def _req(**kwargs: Any) -> LLMRequest:
    return LLMRequest(purpose="match_scores", input_data={"resume": "x"}, messages=MESSAGES, **kwargs)


def _json_response(content: str, *, status: int = 200, model: str = "real-model-x") -> httpx.Response:
    return httpx.Response(
        status,
        json={
            "id": "chatcmpl-test",
            "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
            "usage": {"total_tokens": 42},
        },
    )


def _provider(handler, **kwargs: Any) -> OpenAICompatibleProvider:
    transport = httpx.MockTransport(handler)
    params = dict(api_key="sk-test-key-12345678", base_url="https://llm.test/v1", model="real-model", timeout_seconds=1.0)
    params.update(kwargs)
    return OpenAICompatibleProvider(transport=transport, **params)


async def test_401_fails_immediately_without_retry_or_silent_mock() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(401, json={"error": {"message": "invalid key sk-test-key-12345678"}})

    p = _provider(handler, max_retries=2)
    with pytest.raises(LLMProviderError) as ei:
        await p.complete(_req(expected_keys=["a"]))
    err = ei.value
    assert err.code == "LLM_HTTP_ERROR"
    assert err.retryable is False
    assert "401" in err.message
    assert len(calls) == 1, "401 不得重试，更不得静默回退 Mock"
    assert "sk-test-key-12345678" not in err.message
    assert "[redacted]" in err.message
    # 请求头带 Bearer Key，请求体符合 OpenAI 兼容协议
    assert calls[0].headers["authorization"] == "Bearer sk-test-key-12345678"
    body = json.loads(calls[0].content.decode("utf-8"))
    assert body["model"] == "real-model" and body["messages"] == MESSAGES


async def test_timeout_retries_then_explicit_error() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("read timed out", request=request)

    p = _provider(handler, max_retries=2)
    with pytest.raises(LLMProviderError) as ei:
        await p.complete(_req())
    assert ei.value.code == "LLM_TIMEOUT" and ei.value.retryable is True
    assert calls == 3, "max_retries=2 表示最多 1 次首调 + 2 次重试"


async def test_5xx_retry_then_success_returns_real_mode() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, json={"error": "busy"})
        return _json_response('{"a": 1, "b": 2}')

    p = _provider(handler, max_retries=2)
    resp = await p.complete(_req(expected_keys=["a", "b"]))
    assert calls == 2
    assert resp.mode == LLMMode.REAL
    assert resp.model == "real-model-x"
    assert resp.tokens == 42
    assert json.loads(resp.content) == {"a": 1, "b": 2}
    assert resp.repaired is False


async def test_non_json_then_repair_success() -> None:
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content.decode("utf-8")))
        if len(calls) == 1:
            return _json_response("这不是 JSON，只是解释文字")
        return _json_response('{"a": 1}')

    p = _provider(handler, json_repair_max=2)
    resp = await p.complete(_req(expected_keys=["a"]))
    assert len(calls) == 2
    assert resp.repaired is True and resp.mode == LLMMode.REAL
    assert json.loads(resp.content) == {"a": 1}
    # 第二次请求带上 assistant 原输出 + 修复指令（user）
    repair_msgs = calls[1]["messages"]
    assert repair_msgs[-2]["role"] == "assistant" and "不是 JSON" in repair_msgs[-2]["content"]
    assert repair_msgs[-1]["role"] == "user" and "合法 JSON" in repair_msgs[-1]["content"]


async def test_non_json_always_fails_after_repair_budget() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _json_response("not-json-always")

    p = _provider(handler, json_repair_max=1)
    with pytest.raises(LLMProviderError) as ei:
        await p.complete(_req(expected_keys=["a"]))
    assert ei.value.code == "LLM_BAD_JSON" and ei.value.retryable is True
    assert calls == 2, "json_repair_max=1 → 首次 + 1 次修复"


async def test_missing_fields_trigger_repair_with_explicit_hint() -> None:
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append(body)
        if len(calls) == 1:
            return _json_response('{"a": 1}')
        return _json_response('{"a": 1, "b": 2}')

    p = _provider(handler, json_repair_max=2)
    resp = await p.complete(_req(expected_keys=["a", "b"]))
    assert len(calls) == 2
    assert resp.repaired is True
    hint = calls[1]["messages"][-1]["content"]
    assert "LLM_BAD_SCHEMA" in hint and "a, b" in hint


async def test_missing_fields_always_fails_explicit_schema_error() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _json_response('{"a": 1}')

    p = _provider(handler, json_repair_max=2)
    with pytest.raises(LLMProviderError) as ei:
        await p.complete(_req(expected_keys=["a", "b"]))
    err = ei.value
    assert err.code == "LLM_BAD_SCHEMA" and err.retryable is True
    assert "b" in err.message
    assert calls == 3, "json_repair_max=2 → 首次 + 2 次修复"


async def test_top_level_non_object_and_empty_content_are_explicit_errors() -> None:
    def handler_list(request: httpx.Request) -> httpx.Response:
        return _json_response("[1, 2, 3]")

    p = _provider(handler_list, json_repair_max=0)
    with pytest.raises(LLMProviderError) as ei:
        await p.complete(_req())
    assert ei.value.code == "LLM_BAD_JSON"

    def handler_empty(request: httpx.Request) -> httpx.Response:
        return _json_response("   ")

    p2 = _provider(handler_empty, max_retries=0)
    with pytest.raises(LLMProviderError) as ei2:
        await p2.complete(_req())
    assert ei2.value.code == "LLM_EMPTY_OUTPUT"

    def handler_bad_body(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})

    p3 = _provider(handler_bad_body, max_retries=0)
    with pytest.raises(LLMProviderError) as ei3:
        await p3.complete(_req())
    assert ei3.value.code == "LLM_BAD_RESPONSE"


def test_real_mode_without_key_fails_explicitly_and_mock_is_default(tmp_path: Path) -> None:
    with pytest.raises(ProviderConfigError):
        create_provider("real")
    with pytest.raises(ProviderConfigError):
        create_provider_from_settings(
            Settings(
                llm_mode=LLMMode.REAL,
                database_url=f"sqlite+aiosqlite:///{tmp_path / 'r.sqlite'}",
                checkpoint_db_path=str(tmp_path / "c.sqlite"),
                sqlite_busy_timeout_ms=5000,
                local_object_dir=str(tmp_path / "objects"),
                redis_url=None,
                config_dir=REPO_ROOT / "config",
            ),
            load_config(),
        )

    # 默认 mock 模式：无 Key 可创建，mode 原样透出
    default_settings = Settings(
        llm_mode=LLMMode.MOCK,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'r.sqlite'}",
        checkpoint_db_path=str(tmp_path / "c.sqlite"),
        sqlite_busy_timeout_ms=5000,
        local_object_dir=str(tmp_path / "objects"),
        redis_url=None,
        config_dir=REPO_ROOT / "config",
    )
    mock = create_provider_from_settings(default_settings, load_config())
    assert isinstance(mock, MockProvider) and mock.mode == LLMMode.MOCK

    # 真实模式配置齐全：返回真实 provider（不联网，仅构造）
    real_settings = Settings(
        llm_mode=LLMMode.REAL,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'r.sqlite'}",
        checkpoint_db_path=str(tmp_path / "c.sqlite"),
        sqlite_busy_timeout_ms=5000,
        local_object_dir=str(tmp_path / "objects"),
        redis_url=None,
        config_dir=REPO_ROOT / "config",
        llm_api_key="sk-test-key-12345678",
        llm_base_url="https://llm.test/v1",
        llm_model="real-model",
    )
    real = create_provider_from_settings(real_settings, load_config())
    assert isinstance(real, OpenAICompatibleProvider)
    assert real.mode == LLMMode.REAL and real.model == "real-model"
    # config/settings.yaml 的预算（timeout=60, max_retries=2, json_repair_max=2）生效
    assert real.timeout_seconds == 60.0 and real.max_retries == 2 and real.json_repair_max == 2


def test_load_settings_reads_llm_and_minio_env(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LLM_MODE", "real")
    monkeypatch.setenv("LLM_API_KEY", "sk-env-key-12345678")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example/v1")
    monkeypatch.setenv("LLM_MODEL", "deepseek-chat")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("LLM_MAX_RETRIES", "1")
    monkeypatch.setenv("LLM_JSON_REPAIR_MAX", "0")
    monkeypatch.setenv("MINIO_ENDPOINT", "127.0.0.1:9000")
    monkeypatch.setenv("MINIO_ACCESS_KEY", "ak")
    monkeypatch.setenv("MINIO_SECRET_KEY", "sk-minio")
    monkeypatch.setenv("MINIO_BUCKET", "recruit-test")
    monkeypatch.setenv("MINIO_SECURE", "true")
    s = load_settings(tmp_path / "missing.env")
    assert s.llm_mode == LLMMode.REAL
    assert s.llm_api_key == "sk-env-key-12345678"
    assert s.llm_base_url == "https://llm.example/v1"
    assert s.llm_model == "deepseek-chat"
    assert s.llm_timeout_seconds == 12.5
    assert s.llm_max_retries == 1
    assert s.llm_json_repair_max == 0
    assert s.minio_endpoint == "127.0.0.1:9000"
    assert s.minio_bucket == "recruit-test" and s.minio_secure is True
    assert "sk-env-key-12345678" not in repr(s), "Settings repr 不得泄露 API Key"
    assert "sk-minio" not in repr(s), "Settings repr 不得泄露 MinIO Secret"

    monkeypatch.setenv("LLM_MODE", "bogus")
    with pytest.raises(ValueError) as ei:
        load_settings(tmp_path / "missing.env")
    assert "LLM_MODE" in str(ei.value)

    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "not-a-number")
    with pytest.raises(ValueError) as ei2:
        load_settings(tmp_path / "missing.env")
    assert "LLM_TIMEOUT_SECONDS" in str(ei2.value)
