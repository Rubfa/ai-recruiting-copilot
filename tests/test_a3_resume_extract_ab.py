"""A3c/A/B 脚本：预算守卫、Key 处理与显式授权开关的离线契约测试（不发起真实 LLM 调用）。"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_resume_extract_ab.py"
spec = importlib.util.spec_from_file_location("run_resume_extract_ab", SCRIPT)
ab = importlib.util.module_from_spec(spec)
assert spec and spec.loader
sys.modules[spec.name] = ab
spec.loader.exec_module(ab)


def test_cli_refuses_without_explicit_cost_ack(capsys, monkeypatch, tmp_path):
    called = {"run": False}

    def _boom(*args, **kwargs):
        called["run"] = True
        raise AssertionError("未授权时不应进入 run_ab")

    monkeypatch.setattr(ab, "run_ab", _boom)
    rc = ab.main(["--resume", str(tmp_path / "resume.md"), "--out-dir", str(tmp_path / "out")])
    assert rc == 2
    assert called["run"] is False
    assert "--i-understand-real-llm-cost" in capsys.readouterr().out


def test_budget_tracker_stops_on_tokens_or_cost():
    t = ab.BudgetTracker(max_tokens=100, max_cny=10.0, input_price_per_m=1.0, output_price_per_m=1.0)
    t.record(prompt_tokens=40, completion_tokens=20, total=60)
    assert not t.exceeded()
    t.record(prompt_tokens=30, completion_tokens=20, total=50)
    assert t.tokens == 110
    assert "tokens" in t.exceeded()
    with pytest.raises(ab.BudgetExceededError):
        t.check_before_call()

    c = ab.BudgetTracker(max_tokens=10_000, max_cny=0.0001, input_price_per_m=1.0, output_price_per_m=1.0)
    c.record(prompt_tokens=100, completion_tokens=100, total=200)
    assert c.cost_cny == pytest.approx(0.0002)
    assert "估算成本" in c.exceeded()


def test_budgeted_provider_preserves_request_and_blocks_after_limit():
    calls = []

    class Inner:
        mode = "real"
        model = "qwen3.7-flash"

        async def complete(self, request):
            calls.append(request)
            return SimpleNamespace(tokens=60, prompt_tokens=40, completion_tokens=20)

    tracker = ab.BudgetTracker(max_tokens=100, max_cny=10.0)
    provider = ab.BudgetedProvider(Inner(), tracker)
    request = SimpleNamespace(purpose="resume_extract", max_tokens=None)
    import asyncio

    asyncio.run(provider.complete(request))
    assert calls[0] is request
    assert request.max_tokens is None
    assert tracker.tokens == 60

    asyncio.run(provider.complete(SimpleNamespace(purpose="resume_extract", max_tokens=None)))
    assert tracker.tokens == 120
    with pytest.raises(ab.BudgetExceededError):
        asyncio.run(provider.complete(SimpleNamespace(purpose="resume_extract", max_tokens=None)))
    assert len(calls) == 2  # 超限后不再调用底层 Provider


def test_resolve_candidate_key_trims_angle_brackets_and_reports_missing(monkeypatch):
    monkeypatch.setenv("QIANWEN_API_KEY", "<sk-ws-test-value>")
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    assert ab.resolve_candidate_api_key() == "sk-ws-test-value"

    monkeypatch.delenv("QIANWEN_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.setattr(ab, "_read_windows_user_env", lambda name: "")
    with pytest.raises(ab.ABConfigError):
        ab.resolve_candidate_api_key()