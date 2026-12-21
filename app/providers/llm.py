"""LLM Provider 契约：Mock（输入感知确定性替代）与 OpenAI 兼容真实实现。

红线（R-08 / R-05 / ADR-001）：
- LLM 只负责判断与生成（画像抽取、维度初评、引用修复、蓝军复评、题单草稿）；
  分数聚合 / 硬门槛 / 预算 / 校验 / 锁版全部由确定性代码完成并真实运行。
- Mock **只替代 LLM 调用**：不预置"简历 -> 结果"映射表；每次调用都读取当次输入
  （job / parsed_text / profile / rubric / required_gaps），quote 只能取自当次 parsed_text；
  证据回验、repair/downgrade、聚合、validator 与真实模式完全同一条链路。
- 所有 Mock 结果显式标 mode=mock；real 模式缺 Key 在创建期显式报错，禁止静默回退 Mock。
- real 模式：HTTP 错误/超时/非 JSON/缺字段 → json_repair 修复重试 ≤ json_repair_max 后
  显式抛出结构化 LLMProviderError；绝不静默回退 Mock。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

import httpx

from app.core.redaction import redact_text
from app.domain.enums import LLMMode


class ProviderConfigError(ValueError):
    """Provider 配置非法（如 real 模式缺少 API Key）。"""


class LLMProviderError(RuntimeError):
    """LLM 调用 / 输出解析失败。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        truncated: bool = False,
        tokens: int = 0,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        finish_reason: str = "",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        # A1：finish_reason == "length" 的截断失败显式标记，供 SkillMeta/step_runs 记录 truncated=true
        self.truncated = bool(truncated)
        # A1：失败时也保留已累计的 usage（含修复/重试尝试），供审计与成本统计
        self.tokens = int(tokens or 0)
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.finish_reason = str(finish_reason or "")


@dataclass
class LLMRequest:
    """一次 LLM 调用所需上下文。

    - purpose：调用目的（extract_profile / match_scores / repair_evidence /
      blue_team_review / draft_questions / supplement_questions）。
    - input_data：结构化输入（Mock 的唯一输入来源；真实模式下与 messages 同源）。
    - messages：真实模式发送的对话消息（system + user）。
    - expected_keys：真实模式期望 JSON 顶层必须包含的字段；缺失触发修复重试，仍缺则 LLM_BAD_SCHEMA。
    - model / max_tokens / timeout_seconds：A1 新增的可选覆盖；None 表示使用 Provider 全局默认。
    """

    purpose: str
    input_data: dict[str, Any] = field(default_factory=dict)
    messages: list[dict[str, str]] = field(default_factory=list)
    expected_keys: list[str] = field(default_factory=list)
    model: str | None = None
    max_tokens: int | None = None
    timeout_seconds: float | None = None


@dataclass
class LLMResponse:
    content: str
    model: str
    tokens: int = 0
    mode: LLMMode = LLMMode.MOCK
    repaired: bool = False
    # A1：分项 usage 与 finish_reason（无 usage 时为 None / 空串，兼容 Mock 与旧断言）
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    finish_reason: str = ""
    truncated: bool = False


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
        # M0 契约：calls 必须是 int（调用次数）；M1 新增 requests 列表保存每次请求明细供断言，
        # 两者保持同步递增（calls == len(requests)）。
        self.calls: int = 0
        self.calls_by_purpose: dict[str, int] = {}
        self.requests: list[LLMRequest] = []

    async def complete(self, request: LLMRequest) -> LLMResponse:
        # 延迟导入避免模块循环（mock_engine 不需要 provider）
        from app.providers import mock_engine

        self.calls += 1
        self.requests.append(request)
        self.calls_by_purpose[request.purpose] = self.calls_by_purpose.get(request.purpose, 0) + 1
        payload = mock_engine.respond(request.purpose, request.input_data or {})
        content = json.dumps(payload, ensure_ascii=False)
        # 粗估 token（仅用于 meta 统计，非计费口径）
        tokens = max(1, (len(content) + len(json.dumps(request.input_data, ensure_ascii=False, default=str))) // 4)
        return LLMResponse(content=content, model=self.model, tokens=tokens, mode=self.mode)


class OpenAICompatibleProvider:
    """OpenAI 兼容 Chat Completions 实现（M1：真实接线 + 修复重试 + 可注入测试 transport）。"""

    mode: LLMMode = LLMMode.REAL

    def __init__(
        self,
        *,
        api_key: str | None,
        base_url: str = "https://api.openai.com/v1",
        model: str = "gpt-4o-mini",
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        json_repair_max: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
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
        self.json_repair_max = max(0, int(json_repair_max))
        self._transport = transport
        self._injected_client = client

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}

    def _build_body(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """构造 Chat Completions 请求体；max_tokens 仅在为合法正整数时下发。"""
        body: dict[str, Any] = {
            "model": model.strip() if isinstance(model, str) and model.strip() else self.model,
            "messages": messages,
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        if isinstance(max_tokens, int) and not isinstance(max_tokens, bool) and max_tokens > 0:
            body["max_tokens"] = int(max_tokens)
        return body

    async def _post(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        max_tokens: int | None = None,
        timeout_seconds: float | None = None,
    ) -> tuple[str, str, int, int | None, int | None, str]:
        """发送一次请求，返回 (content, model, total_tokens, prompt_tokens, completion_tokens, finish_reason)。"""
        url = f"{self.base_url}/chat/completions"
        body = self._build_body(messages, model=model, max_tokens=max_tokens)
        effective_timeout = self.timeout_seconds
        if (
            isinstance(timeout_seconds, (int, float))
            and not isinstance(timeout_seconds, bool)
            and float(timeout_seconds) > 0
        ):
            effective_timeout = float(timeout_seconds)
        try:
            if self._injected_client is not None:
                if timeout_seconds is not None:
                    resp = await self._injected_client.post(
                        url, headers=self._headers(), json=body, timeout=effective_timeout
                    )
                else:
                    resp = await self._injected_client.post(url, headers=self._headers(), json=body)
            else:
                async with httpx.AsyncClient(
                    timeout=effective_timeout, transport=self._transport
                ) as client:
                    resp = await client.post(url, headers=self._headers(), json=body)
        except httpx.TimeoutException as exc:
            raise LLMProviderError(
                "LLM_TIMEOUT",
                f"LLM 请求超时（{effective_timeout}s）: {type(exc).__name__}",
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMProviderError(
                "LLM_CALL_FAILED",
                f"LLM 网络调用失败: {type(exc).__name__}: {redact_text(str(exc), 200)}",
                retryable=True,
            ) from exc

        if resp.status_code >= 400:
            raise LLMProviderError(
                "LLM_HTTP_ERROR",
                f"LLM HTTP {resp.status_code}: {redact_text(resp.text[:300], 300)}",
                retryable=resp.status_code in (408, 429, 500, 502, 503, 504),
            )
        try:
            data = resp.json()
            choice0 = data["choices"][0]
            content = choice0["message"]["content"]
            usage = data.get("usage") or {}
            model_name = str(data.get("model") or body.get("model") or self.model)
            tokens = int(usage.get("total_tokens") or 0)
            raw_prompt_tokens = usage.get("prompt_tokens")
            raw_completion_tokens = usage.get("completion_tokens")
            prompt_tokens = (
                int(raw_prompt_tokens)
                if raw_prompt_tokens is not None and not isinstance(raw_prompt_tokens, bool)
                else None
            )
            completion_tokens = (
                int(raw_completion_tokens)
                if raw_completion_tokens is not None and not isinstance(raw_completion_tokens, bool)
                else None
            )
            finish_reason = str(choice0.get("finish_reason") or "")
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise LLMProviderError(
                "LLM_BAD_RESPONSE",
                f"LLM 响应体结构非法（缺少 choices[0].message.content）: {type(exc).__name__}",
                retryable=True,
            ) from exc
        if finish_reason == "length" and (not isinstance(content, str) or not content.strip()):
            # 空内容也可能是 max_tokens 截断；显式携带本次响应的 usage / finish_reason，
            # 避免失败记录丢失 tokens 与截断证据（真实 E2E 曾出现空输出无法判断是否被截断）。
            raise LLMProviderError(
                "LLM_TRUNCATED",
                f"LLM 输出因 max_tokens 截断（finish_reason=length，max_tokens={max_tokens}）",
                retryable=True,
                truncated=True,
                tokens=tokens,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                finish_reason=finish_reason,
            )
        if not isinstance(content, str) or not content.strip():
            raise LLMProviderError(
                "LLM_EMPTY_OUTPUT",
                "LLM 返回空内容",
                retryable=True,
                tokens=tokens,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                finish_reason=finish_reason,
            )
        return content, model_name, tokens, prompt_tokens, completion_tokens, finish_reason

    async def complete(self, request: LLMRequest) -> LLMResponse:
        messages: list[dict[str, str]] = [
            dict(m) for m in request.messages
        ] or [
            {"role": "system", "content": "你是招聘辅助模型，只输出严格 JSON，不编造原文中不存在的事实。"},
            {"role": "user", "content": json.dumps(request.input_data, ensure_ascii=False, default=str)},
        ]

        http_attempt = 0
        repair_used = 0
        # A1：累计所有已返回响应（HTTP 重试 / 截断或 JSON 修复）的 usage，避免只记最后一次导致低估
        accum_tokens = 0
        accum_prompt_tokens: int | None = None
        accum_completion_tokens: int | None = None
        last_finish_reason = ""
        while True:
            try:
                (
                    content,
                    model_name,
                    tokens,
                    prompt_tokens,
                    completion_tokens,
                    finish_reason,
                ) = await self._post(
                    messages,
                    model=request.model,
                    max_tokens=request.max_tokens,
                    timeout_seconds=request.timeout_seconds,
                )
            except LLMProviderError as exc:
                # A1：空输出/截断等失败响应也可能已产生 usage；先累计本次失败响应，
                # 再决定是否重试，保证最终错误与 step_runs 不丢失已消耗 token / finish_reason。
                try:
                    accum_tokens += int(getattr(exc, "tokens", 0) or 0)
                except (TypeError, ValueError):
                    pass
                exc_prompt = getattr(exc, "prompt_tokens", None)
                if exc_prompt is not None:
                    accum_prompt_tokens = (accum_prompt_tokens or 0) + int(exc_prompt)
                exc_completion = getattr(exc, "completion_tokens", None)
                if exc_completion is not None:
                    accum_completion_tokens = (accum_completion_tokens or 0) + int(exc_completion)
                exc_finish = str(getattr(exc, "finish_reason", "") or "")
                if exc_finish:
                    last_finish_reason = exc_finish
                # 仅可重试错误按 max_retries 重试；401/403 等立即显式失败
                if exc.retryable and http_attempt < self.max_retries:
                    http_attempt += 1
                    continue
                exc.tokens = accum_tokens
                exc.prompt_tokens = accum_prompt_tokens
                exc.completion_tokens = accum_completion_tokens
                exc.finish_reason = exc_finish or last_finish_reason
                raise

            accum_tokens += int(tokens or 0)
            if prompt_tokens is not None:
                accum_prompt_tokens = (accum_prompt_tokens or 0) + int(prompt_tokens)
            if completion_tokens is not None:
                accum_completion_tokens = (accum_completion_tokens or 0) + int(completion_tokens)
            if finish_reason:
                last_finish_reason = finish_reason
            # 注意：本次响应缺少 finish_reason 时保持空串，不能回填上一次的 finish_reason，
            # 否则上一次 length + 本次成功但缺字段会被误判为截断（只在失败路径用 last_finish_reason 兜底）。

            err: LLMProviderError | None = None
            if finish_reason == "length":
                # A1：截断输出不静默接受；按可重试错误走既有 JSON 修复/失败路径
                err = LLMProviderError(
                    "LLM_TRUNCATED",
                    f"LLM 输出因 max_tokens 截断（finish_reason=length，max_tokens={request.max_tokens}）",
                    retryable=True,
                    truncated=True,
                )
            else:
                try:
                    parsed = json.loads(content)
                except (json.JSONDecodeError, TypeError):
                    err = LLMProviderError("LLM_BAD_JSON", "LLM 输出不是合法 JSON", retryable=True)
                else:
                    if not isinstance(parsed, dict):
                        err = LLMProviderError("LLM_BAD_JSON", "LLM 输出不是 JSON 对象", retryable=True)
                    else:
                        missing = [k for k in request.expected_keys if k not in parsed]
                        if missing:
                            err = LLMProviderError(
                                "LLM_BAD_SCHEMA",
                                f"LLM 输出缺少必需字段: {', '.join(missing)}",
                                retryable=True,
                            )

            if err is None:
                return LLMResponse(
                    content=content,
                    model=model_name,
                    tokens=accum_tokens,
                    mode=self.mode,
                    repaired=repair_used > 0,
                    prompt_tokens=accum_prompt_tokens,
                    completion_tokens=accum_completion_tokens,
                    finish_reason=finish_reason,
                    truncated=False,
                )

            # 非 JSON / 缺字段 / 截断 → 携带修复指令重试（≤ json_repair_max）；仍失败则显式抛错
            if repair_used >= self.json_repair_max:
                err.tokens = accum_tokens
                err.prompt_tokens = accum_prompt_tokens
                err.completion_tokens = accum_completion_tokens
                err.finish_reason = finish_reason or last_finish_reason
                raise err
            repair_used += 1
            if err.code == "LLM_TRUNCATED":
                repair_hint = (
                    "上一次输出因达到 max_tokens 上限被截断（finish_reason=length），不是完整 JSON。"
                    "请只输出一个合法、完整的 JSON 对象，不要输出 Markdown 代码围栏、解释文字或额外内容。"
                )
            elif err.code == "LLM_BAD_SCHEMA" and request.expected_keys:
                repair_hint = (
                    f"上一次输出无法通过 JSON 校验（{err.code}: {err.message}）。"
                    f"请只输出一个合法 JSON 对象，且顶层必须包含字段：{', '.join(request.expected_keys)}；"
                    "不要输出 Markdown 代码围栏、解释文字或额外内容。"
                )
            else:
                repair_hint = (
                    "上一次输出无法解析为 JSON 对象。请只输出一个合法 JSON 对象，"
                    "不要输出 Markdown 代码围栏、解释文字或额外内容。"
                )
            messages = messages + [
                {"role": "assistant", "content": content},
                {"role": "user", "content": repair_hint},
            ]


def create_provider(
    mode: LLMMode | str,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    timeout_seconds: float = 60.0,
    max_retries: int = 2,
    json_repair_max: int = 2,
    transport: httpx.AsyncBaseTransport | None = None,
    client: httpx.AsyncClient | None = None,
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
        json_repair_max=json_repair_max,
        transport=transport,
        client=client,
    )


def create_provider_from_settings(
    settings: Any,
    bundle: Any | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    client: httpx.AsyncClient | None = None,
) -> LLMProvider:
    """从 Settings（env）+ ConfigBundle（config/settings.yaml 的 llm 段）真实接线。

    - LLM_MODE=mock：返回 MockProvider（mode=mock 透出）；
    - LLM_MODE=real：缺 LLM_API_KEY / 非法配置立即 ProviderConfigError，绝不静默回退 Mock；
    - timeout / max_retries / json_repair_max：env 显式值优先，其次 settings.yaml，最后默认值。
    """
    llm_cfg: dict[str, Any] = {}
    if bundle is not None and isinstance(getattr(bundle, "settings", None), dict):
        llm_cfg = dict(bundle.settings.get("llm") or {})
    mode = settings.llm_mode
    if isinstance(mode, str):
        mode = LLMMode(mode)
    if mode == LLMMode.MOCK:
        return MockProvider()
    api_key = getattr(settings, "llm_api_key", "") or ""
    if not api_key.strip():
        raise ProviderConfigError(
            "LLM_MODE=real 但未配置 LLM_API_KEY：real 模式禁止静默回退 Mock，请在 .env 配置 Key 或切换 LLM_MODE=mock"
        )
    timeout = getattr(settings, "llm_timeout_seconds", None)
    if timeout is None:
        timeout = float(llm_cfg.get("timeout_seconds", 60.0))
    retries = getattr(settings, "llm_max_retries", None)
    if retries is None:
        retries = int(llm_cfg.get("max_retries", 2))
    repair_max = getattr(settings, "llm_json_repair_max", None)
    if repair_max is None:
        repair_max = int(llm_cfg.get("json_repair_max", 2))
    return OpenAICompatibleProvider(
        api_key=api_key,
        base_url=getattr(settings, "llm_base_url", None) or str(llm_cfg.get("base_url") or "https://api.openai.com/v1"),
        model=getattr(settings, "llm_model", None) or str(llm_cfg.get("model") or "gpt-4o-mini"),
        timeout_seconds=timeout,
        max_retries=retries,
        json_repair_max=repair_max,
        transport=transport,
        client=client,
    )
