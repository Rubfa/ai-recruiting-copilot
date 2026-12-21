"""A1 复评返修测试：未知 purpose fail-closed、usage 跨重试/修复累计、config_sync 门禁、stage 上限淘汰。"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core import stage_tracker
from app.core.config import CONFIG_FILES
from app.core.llm_budget import LLMConfigError, resolve_llm_budget, validate_llm_purposes
from app.providers.llm import LLMProviderError, MockProvider, OpenAICompatibleProvider
from app.skills.base import (
    SkillContext,
    SkillOutcome,
    SkillRegistry,
    SkillSpec,
    call_llm_json,
)

pytestmark = [pytest.mark.m1_contract, pytest.mark.unit, pytest.mark.mock]

MESSAGES = [
    {"role": "system", "content": "只输出 JSON"},
    {"role": "user", "content": "请输出字段 a"},
]
REPO_ROOT = Path(__file__).resolve().parents[1]


def _response(
    content: str,
    *,
    finish_reason: str | None = "stop",
    usage: dict[str, Any] | None = None,
) -> httpx.Response:
    choice: dict[str, Any] = {
        "index": 0,
        "message": {"role": "assistant", "content": content},
    }
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    payload: dict[str, Any] = {"id": "chatcmpl-test", "model": "real-model-x", "choices": [choice]}
    if usage is not None:
        payload["usage"] = usage
    return httpx.Response(200, json=payload)


def _provider(handler, *, max_retries: int = 0, json_repair_max: int = 2) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        api_key="sk-test-key-12345678",
        base_url="https://llm.test/v1",
        model="real-model",
        timeout_seconds=1.0,
        max_retries=max_retries,
        json_repair_max=json_repair_max,
        transport=httpx.MockTransport(handler),
    )


def _req(**kwargs: Any):
    from app.providers.llm import LLMRequest

    base: dict[str, Any] = {
        "purpose": "match_scores",
        "input_data": {"resume": "x"},
        "messages": MESSAGES,
        "expected_keys": ["a"],
    }
    base.update(kwargs)
    return LLMRequest(**base)


def test_resolve_llm_budget_rejects_explicit_unknown_purpose() -> None:
    # 空配置下未知 purpose 仍回退未设置（兼容未来/临时 purpose），但显式写在 purposes 中必须拒绝
    assert resolve_llm_budget("resume_extrcat", {"purposes": {}}).max_tokens is None
    with pytest.raises(LLMConfigError) as ei:
        resolve_llm_budget("resume_extrcat", {"purposes": {"resume_extrcat": {"max_tokens": 1024}}})
    assert "未知 purpose" in str(ei.value) and "resume_extrcat" in str(ei.value)


def test_validate_llm_purposes_rejects_unknown_purpose_typo() -> None:
    with pytest.raises(LLMConfigError) as ei:
        validate_llm_purposes({"resume_extrcat": {"model": "fast-model"}})
    msg = str(ei.value)
    assert "resume_extrcat" in msg and "未知 purpose" in msg
    # 合法 purpose 继续通过（不改变既有行为）
    validate_llm_purposes(
        {"resume_extract": {"model": "fast-model", "max_tokens": 4096}},
        manifest_limits={"resume-extract": 8192},
    )


def test_manifest_is_ceiling_only_and_max_tokens_source_requires_explicit_config() -> None:
    llm = {"purposes": {"resume_extract": {"max_tokens": 4096}}}
    resolved = resolve_llm_budget("resume_extract", llm)
    assert resolved.max_tokens == 4096
    assert resolved.configured_max_tokens == 4096
    assert resolved.max_tokens_source == "purpose_config"
    manifest_only = resolve_llm_budget("resume_extract", {"purposes": {}})
    # 默认不下发 max_tokens；manifest 上限仅用于校验，不代表会进入请求体
    assert manifest_only.max_tokens is None
    assert manifest_only.configured_max_tokens is None
    assert manifest_only.manifest_max_tokens == 8192
    assert manifest_only.max_tokens_source == "unset"
    unknown = resolve_llm_budget("custom_purpose", {"purposes": {}})
    assert unknown.max_tokens is None and unknown.max_tokens_source == "unset"


def test_usage_accumulates_across_truncation_repair_attempts() -> None:
    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content.decode("utf-8")))
        if len(calls) == 1:
            return _response(
                '{"a": 1}',
                finish_reason="length",
                usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            )
        return _response(
            '{"a": 1}',
            finish_reason="stop",
            usage={"prompt_tokens": 120, "completion_tokens": 20, "total_tokens": 140},
        )

    provider = _provider(handler, json_repair_max=2)
    resp = asyncio.run(provider.complete(_req(max_tokens=2048)))
    assert len(calls) == 2
    assert resp.repaired is True and resp.truncated is False
    assert resp.tokens == 290
    assert resp.prompt_tokens == 220
    assert resp.completion_tokens == 70


def test_complete_http_retry_then_success_reports_final_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(500, text="upstream error")
        return _response(
            '{"a": 1}',
            finish_reason="stop",
            usage={"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40},
        )

    provider = _provider(handler, max_retries=1, json_repair_max=0)
    resp = asyncio.run(provider.complete(_req()))
    assert calls == 2
    assert resp.tokens == 40 and resp.prompt_tokens == 30 and resp.completion_tokens == 10
    assert resp.finish_reason == "stop" and resp.repaired is False


def test_complete_empty_output_then_success_accumulates_usage() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return _response(
                "",
                finish_reason="stop",
                usage={"prompt_tokens": 100, "completion_tokens": 0, "total_tokens": 100},
            )
        return _response(
            '{"a": 1}',
            finish_reason="stop",
            usage={"prompt_tokens": 110, "completion_tokens": 20, "total_tokens": 130},
        )

    provider = _provider(handler, max_retries=1, json_repair_max=0)
    resp = asyncio.run(provider.complete(_req()))
    assert calls == 2
    assert resp.tokens == 230
    assert resp.prompt_tokens == 210 and resp.completion_tokens == 20
    assert resp.finish_reason == "stop" and resp.truncated is False


def test_repair_success_without_finish_reason_is_not_falsely_truncated() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return _response(
                '{"a": 1}',
                finish_reason="length",
                usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            )
        # 修复成功但网关未返回 finish_reason：不得沿用上一次的 length 误判为截断
        return _response(
            '{"a": 1}',
            finish_reason=None,
            usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        )

    provider = _provider(handler, json_repair_max=1)
    resp = asyncio.run(provider.complete(_req(max_tokens=2048)))
    assert calls == 2
    assert resp.repaired is True and resp.truncated is False
    assert resp.finish_reason == ""
    assert resp.tokens == 30


def test_truncated_failure_error_carries_accumulated_usage_and_finish_reason() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _response(
            '{"a": 1}',
            finish_reason="length",
            usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        )

    provider = _provider(handler, json_repair_max=1)
    with pytest.raises(LLMProviderError) as ei:
        asyncio.run(provider.complete(_req(max_tokens=2048)))
    err = ei.value
    assert calls == 2
    assert err.code == "LLM_TRUNCATED" and err.truncated is True
    assert err.finish_reason == "length"
    assert err.tokens == 30
    assert err.prompt_tokens == 20
    assert err.completion_tokens == 10


def test_skill_failure_preserves_consumed_tokens_after_truncation_exhausted() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _response(
            '{"a": 1}',
            finish_reason="length",
            usage={"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        )

    async def skill_handler(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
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
            description="test truncation usage",
            handler=skill_handler,
            input_schema={"type": "object", "properties": {}},
            output_schema={"type": "object", "properties": {}},
            max_tokens=8192,
        )
    )
    provider = _provider(handler, json_repair_max=1)
    from app.core.config import load_config

    ctx = SkillContext(provider=provider, bundle=load_config(), trace_id="trace-a1")
    result = asyncio.run(registry.invoke("resume-extract", {}, ctx))
    assert result.ok is False
    assert result.error is not None
    assert result.error.code == "LLM_TRUNCATED"
    # 2 次调用 × 18 tokens = 36；失败路径也必须保留已消耗 usage 供审计
    assert result.meta.tokens == 36
    assert result.meta.prompt_tokens == 22
    assert result.meta.completion_tokens == 14
    assert result.meta.truncated is True
    assert result.meta.finish_reason == "length"


def _copy_config(dst: Path) -> None:
    src = REPO_ROOT / "config"
    for rel in CONFIG_FILES:
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((src / rel).read_bytes())


def test_config_sync_cli_rejects_over_manifest_purpose_budget_fail_closed(tmp_path: Path) -> None:
    config_root = tmp_path / "config"
    _copy_config(config_root)
    settings_path = config_root / "settings.yaml"
    text = settings_path.read_text(encoding="utf-8")
    assert "purposes: {}" in text
    settings_path.write_text(
        text.replace(
            "purposes: {}",
            "purposes:\n    resume_extract:\n      max_tokens: 99999",
        ),
        encoding="utf-8",
    )
    db_path = tmp_path / "business.sqlite"
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in {
            "CONFIG_DIR",
            "DATABASE_URL",
            "REDIS_URL",
            "LLM_MODE",
            "LLM_API_KEY",
            "LLM_BASE_URL",
            "LLM_MODEL",
            "MINIO_ENDPOINT",
            "MILVUS_URI",
        }
    }
    env["LLM_MODE"] = "mock"
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "config_sync.py"),
            "--root",
            str(config_root),
            "--db",
            str(db_path),
            "--json",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["ok"] is False
    assert "resume_extract" in payload["error"] and "manifest" in payload["error"]
    assert not db_path.exists(), "校验失败时 config_sync 不应创建/写入数据库"


def test_stage_tracker_evicts_oldest_finished_scopes_beyond_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    stage_tracker.reset_stages()
    monkeypatch.setattr(stage_tracker, "_STAGES_MAX", 3)
    try:
        for index in range(5):
            with stage_tracker.stage_scope("app-evict", version=index):
                stage_tracker.report_stage(f"stage-{index}", phase="start")
                stage_tracker.report_stage(f"stage-{index}", phase="end")
        assert len(stage_tracker._STAGES) == 3
        assert stage_tracker.get_stage("app-evict", 0) is None
        assert stage_tracker.get_stage("app-evict", 1) is None
        for keep in (2, 3, 4):
            info = stage_tracker.get_stage("app-evict", keep)
            assert info is not None and info["stage"] == f"stage-{keep}"
        # running scope 不被淘汰：写入第 6 个 running scope 时，最旧的已结束 scope 先被淘汰
        with stage_tracker.stage_scope("app-evict", version=5):
            stage_tracker.report_stage("stage-5", phase="start")
        assert len(stage_tracker._STAGES) == 3
        assert stage_tracker.get_stage("app-evict", 5) is not None
        assert stage_tracker.get_stage("app-evict", 2) is None
    finally:
        stage_tracker.reset_stages()


def test_mock_provider_unaffected_by_budget_fields() -> None:
    from app.core.config import load_config

    provider = MockProvider()
    request = _req(max_tokens=2048, model="override", timeout_seconds=3.0)
    resp = asyncio.run(provider.complete(request))
    assert resp.mode.value == "mock"
    assert isinstance(resp.content, str)
