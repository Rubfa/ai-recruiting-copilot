"""LLM Provider 契约：Mock（输入感知确定性替代）与 OpenAI 兼容真实实现。

红线（R-08 / R-05 / ADR-001）：
- LLM 只负责判断与生成（画像抽取、维度初评、引用修复、蓝军复评、题单草稿）；
  分数聚合 / 硬门槛 / 预算 / 校验 / 锁版全部由确定性代码完成并真实运行。
- Mock **只替代 LLM 调用**：不预置"简历 -> 结果"映射表；每次调用都读取当次输入
  （job / parsed_text / profile / rubric / required_gaps），quote 只能取自当次 parsed_text；
  证据回验、repair/downgrade、聚合、validator 与真实模式完全同一条链路。
- 所有 Mock 结果显式标 mode=mock；real 模式缺 Key 在创建期显式报错，禁止静默回退 Mock。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

import httpx

from app.domain.enums import LLMMode


class ProviderConfigError(ValueError):
    """Provider 配置非法（如 real 模式缺少 API Key）。"""


class LLMProviderError(RuntimeError):
    """LLM 调用 / 输出解析失败。"""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass
class LLMRequest:
    """一次 LLM 调用所需上下文。

    - purpose：调用目的（extract_profile / match_scores / repair_evidence /
      blue_team_review / draft_questions / supplement_questions）。
    - input_data：结构化输入（Mock 的唯一输入来源；真实模式下与 messages 同源）。
    - messages：真实模式发送的对话消息（system + user）。
    """

    purpose: str
    input_data: dict[str, Any] = field(default_factory=dict)
    messages: list[dict[str, str]] = field(default_factory=list)


@dataclass
class LLMResponse:
    content: str
    model: str
    tokens: int = 0
    mode: LLMMode = LLMMode.MOCK


@runtime_checkable
class LLMProvider(Protocol):
    mode: LLMMode
    model: str

    async def complete(self, request: LLMRequest) -> LLMResponse: ...


class MockProvider:
    """确定性 Mock LLM：按 purpose 读取当次 input_data 产出 JSON 文本。

    负例钩子（仅 mock 模式生效，由 fixtures 文本中的标记触发，用于测试回验/降级链路）：
    - MOCK_NEG_QUOTE_CORE          → d03 引用原文中不存在的伪造字符串（核心维）
    - MOCK_NEG_QUOTE_OPTIONAL      → d08 引用伪造字符串（可选维）
    - MOCK_NEG_REFLECT             → 蓝军复评分与初评 d01 差 2 分（触发复评）
    - MOCK_NEG_QUESTIONS_FIXABLE   → 首轮草稿缺 gap 覆盖，补题轮修正
    - MOCK_NEG_QUESTIONS_UNQUALIFIED → 草稿与补题轮均缺 gap 覆盖（2 轮后 unqualified）
    - MOCK_NEG_NO_DEGREE           → 抽取不返回学历（硬门槛转人工）
    """

    mode: LLMMode = LLMMode.MOCK

    def __init__(self, model: str = "mock-deterministic-v1") -> None:
        self.model = model
        self.calls: int = 0
        self.calls_by_purpose: dict[str, int] = {}

    async def complete(self, request: LLMRequest) -> LLMResponse:
        # 延迟导入避免模块循环（mock_engine 不需要 provider）
        from app.providers import mock_engine

        self.calls += 1
        self.calls_by_purpose[request.purpose] = self.calls_by_purpose.get(request.purpose, 0) + 1
        payload = mock_engine.respond(request.purpose, request.input_data or {})
        content = json.dumps(payload, ensure_ascii=False)
        # 粗估 token（仅用于 meta 统计，非计费口径）
        tokens = max(1, (len(content) + len(json.dumps(request.input_data, ensure_ascii=False, default=str))) // 4)
        return LLMResponse(content=content, model=self.model, tokens=tokens, mode=self.mode)


class OpenAICompatibleProvider:
    """OpenAI 兼容 Chat Completions 实现（M0 只完成接线与错误口径，不联网测试）。"""

    mode: LLMMode = LLMMode.REAL

    def __init__(
        self,
        *,
        api_key: str | None,
        base_url: str = "https://api.openai.com/v1",
        model: str = "gpt-4o-mini",
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ProviderConfigError(
                "LLM_MODE=real 但未配置 LLM_API_KEY：real 模式禁止静默回退 Mock，请配置 Key 或切换 LLM_MODE=mock"
            )
        self._api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(0, int(max_retries))

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}

    async def complete(self, request: LLMRequest) -> LLMResponse:
        url = f"{self.base_url}/chat/completions"
        body: dict[str, Any] = {
            "model": self.model,
            "messages": request.messages
            or [
                {"role": "system", "content": "你是招聘辅助模型，只输出严格 JSON，不编造原文中不存在的事实。"},
                {"role": "user", "content": json.dumps(request.input_data, ensure_ascii=False, default=str)},
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        last_err: Exception | None = None
        for _ in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    resp = await client.post(url, headers=self._headers(), json=body)
                if resp.status_code >= 400:
                    raise LLMProviderError(
                        "LLM_HTTP_ERROR",
                        f"LLM HTTP {resp.status_code}: {resp.text[:300]}",
                        retryable=resp.status_code in (408, 429, 500, 502, 503, 504),
                    )
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
                if not isinstance(content, str) or not content.strip():
                    raise LLMProviderError("LLM_EMPTY_OUTPUT", "LLM 返回空内容", retryable=True)
                # 校验为 JSON 对象（schema 校验由 skill 负责）
                parsed = json.loads(content)
                if not isinstance(parsed, dict):
                    raise LLMProviderError("LLM_BAD_JSON", "LLM 输出不是 JSON 对象", retryable=True)
                usage = data.get("usage") or {}
                return LLMResponse(
                    content=content,
                    model=str(data.get("model") or self.model),
                    tokens=int(usage.get("total_tokens") or 0),
                    mode=self.mode,
                )
            except LLMProviderError as exc:
                last_err = exc
                if not exc.retryable:
                    raise
            except (httpx.HTTPError, json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError) as exc:
                last_err = LLMProviderError("LLM_CALL_FAILED", f"LLM 调用/解析失败: {exc}", retryable=True)
        if isinstance(last_err, LLMProviderError):
            raise last_err
        raise LLMProviderError("LLM_CALL_FAILED", f"LLM 调用失败: {last_err}", retryable=False)


def create_provider(
    mode: LLMMode | str,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    timeout_seconds: float = 60.0,
    max_retries: int = 2,
) -> LLMProvider:
    """按模式创建 Provider；real 缺 Key 显式报错（不静默回退 Mock）。"""
    resolved = LLMMode(mode) if not isinstance(mode, LLMMode) else mode
    if resolved == LLMMode.MOCK:
        return MockProvider()
    return OpenAICompatibleProvider(
        api_key=api_key,
        base_url=base_url or "https://api.openai.com/v1",
        model=model or "gpt-4o-mini",
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
    )
