"""Skill 契约（Mod-07/08 共用的统一调用协议）。

Skill 是带版本的最小能力单元；统一返回 SkillResult{ok, data, error, evidence_refs, meta}。
- 所有 LLM 调用通过 SkillContext.provider 注入（mock/real 可替换，不写死）；
- 解析 / evidence 回验 / 聚合 / validator 由确定性代码完成，不由 Skill 自证；
- 未知 skill、非法入参、处理器异常一律返回 ok=False + error，不向上抛裸异常。
"""
from __future__ import annotations
import re

import json
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.core.config import ConfigBundle
from app.core.llm_budget import LLMConfigError, resolve_llm_budget
from app.core.stage_tracker import report_stage, skill_stage_name
from app.domain.models import SkillError, SkillMeta, SkillResult
from app.providers.llm import LLMProvider, LLMProviderError
from app.skills.manifest import validate_payload


class SkillExecutionError(Exception):
    """Skill 内部可预期失败（入参非法 / LLM 输出结构非法等）。

    ``tokens``/``model``/``prompt_version``/``prompt_hash`` 用于失败路径审计：
    已发生的 LLM 调用 token 必须如实进入 SkillMeta / step_runs，不得因失败记为 0。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        tokens: int = 0,
        model: str = "",
        prompt_version: str = "",
        prompt_hash: str = "",
        audit: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.tokens = int(tokens or 0)
        self.model = str(model or "")
        self.prompt_version = str(prompt_version or "")
        self.prompt_hash = str(prompt_hash or "")
        # 失败路径的安全审计附加数据（如重试计数/脱敏摘要），随 SkillError 返回给上层记录
        self.audit = dict(audit or {})


@dataclass
class SkillContext:
    provider: LLMProvider
    bundle: ConfigBundle
    trace_id: str = ""
    # 节点审计收集列表（step_runs 记录用）；None 表示不收集
    audit_sink: list[dict[str, Any]] | None = None
    # 当前 manifest 期望的 prompt_version（handler 渲染结果不一致时 fail-closed）
    expected_prompt_version: str = ""
    # A1：当前调用 skill 名与 manifest 声明的 max_tokens 上限（由 SkillRegistry.invoke 设置）
    skill_name: str = ""
    skill_max_tokens: int | None = None
    # A1：本次 invoke 内每次 LLM 调用的审计记录（purpose/model/max_tokens/usage/finish_reason）
    llm_calls: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class SkillOutcome:
    data: Any = None
    evidence_refs: list[str] = field(default_factory=list)
    tokens: int = 0
    model: str = ""
    prompt_version: str = ""
    prompt_hash: str = ""


SkillHandler = Callable[[dict[str, Any], SkillContext], Awaitable[SkillOutcome]]


@dataclass(frozen=True)
class SkillSpec:
    name: str
    version: str
    description: str
    handler: SkillHandler
    prompt_version: str = ""
    deterministic: bool = False
    scenario: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)
    asset_sha256: str = ""
    # A1：manifest 声明的 max_tokens 输出上限（0 表示无 manifest 声明）
    max_tokens: int = 0


# --------------------------------------------------------------------------- #
# LLM 调用辅助：统一 prompt 构造、JSON 解析与错误映射
# --------------------------------------------------------------------------- #
def build_user_prompt(instruction: str, payload: dict[str, Any], *, fence: str = "INPUT_JSON") -> str:
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    return f"{instruction}\n\n<<<{fence}>>>\n{body}\n<<<END_{fence}>>>"


async def call_llm_json(
    ctx: SkillContext,
    *,
    purpose: str,
    system_prompt: str,
    user_prompt: str,
    input_data: dict[str, Any],
) -> tuple[dict[str, Any], int, str]:
    """调用注入的 LLMProvider 并解析为 JSON 对象（失败映射为 SkillExecutionError）。

    A1：按 purpose 解析生效预算（manifest max_tokens / settings.yaml llm.purposes / 全局默认），
    并把请求/响应的 model、max_tokens、usage、finish_reason 记入 ctx.llm_calls 供审计与 step_runs。
    """
    llm_cfg: dict[str, Any] | None = None
    bundle = getattr(ctx, "bundle", None)
    if bundle is not None and isinstance(getattr(bundle, "settings", None), dict):
        raw_llm = bundle.settings.get("llm")
        if isinstance(raw_llm, dict):
            llm_cfg = raw_llm
    try:
        budget = resolve_llm_budget(
            purpose,
            llm_cfg,
            manifest_max_tokens=getattr(ctx, "skill_max_tokens", None),
        )
    except LLMConfigError as exc:
        raise SkillExecutionError("LLM_CONFIG_ERROR", str(exc), retryable=False) from exc

    call_record: dict[str, Any] = {
        "purpose": purpose,
        "model": budget.model or "",
        "max_tokens": budget.max_tokens,
        "timeout_seconds": budget.timeout_seconds,
        "tokens": 0,
        "prompt_tokens": None,
        "completion_tokens": None,
        "finish_reason": "",
        "truncated": False,
        "error_code": "",
    }
    calls = getattr(ctx, "llm_calls", None)
    if isinstance(calls, list):
        calls.append(call_record)

    request = {
        "purpose": purpose,
        "input_data": input_data,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "model": budget.model,
        "max_tokens": budget.max_tokens,
        "timeout_seconds": budget.timeout_seconds,
    }
    try:
        from app.providers.llm import LLMRequest

        resp = await ctx.provider.complete(LLMRequest(**request))
    except LLMProviderError as exc:
        call_record["error_code"] = exc.code
        call_record["truncated"] = bool(getattr(exc, "truncated", False))
        # A1：失败路径保留已累计 usage（含修复/重试尝试），不伪造 0
        call_record["tokens"] = int(getattr(exc, "tokens", 0) or 0)
        call_record["prompt_tokens"] = getattr(exc, "prompt_tokens", None)
        call_record["completion_tokens"] = getattr(exc, "completion_tokens", None)
        call_record["finish_reason"] = str(getattr(exc, "finish_reason", "") or "")
        if call_record["truncated"] and not call_record["finish_reason"]:
            call_record["finish_reason"] = "length"
        raise SkillExecutionError(
            exc.code,
            exc.message,
            retryable=exc.retryable,
            tokens=int(call_record.get("tokens") or 0),
        ) from exc
    call_record.update(
        {
            "model": str(resp.model or call_record.get("model") or ""),
            "tokens": int(resp.tokens),
            "prompt_tokens": resp.prompt_tokens,
            "completion_tokens": resp.completion_tokens,
            "finish_reason": str(resp.finish_reason or ""),
            "truncated": bool(resp.truncated),
        }
    )
    try:
        parsed = json.loads(resp.content)
    except (json.JSONDecodeError, TypeError) as exc:
        call_record["error_code"] = "LLM_BAD_JSON"
        raise SkillExecutionError(
            "LLM_BAD_JSON",
            f"LLM 输出不是合法 JSON: {str(exc)[:160]}",
            retryable=True,
            tokens=int(resp.tokens),
            model=str(resp.model),
        ) from exc
    if not isinstance(parsed, dict):
        call_record["error_code"] = "LLM_BAD_SCHEMA"
        raise SkillExecutionError(
            "LLM_BAD_SCHEMA",
            "LLM 输出 JSON 顶层必须是对象",
            retryable=True,
            tokens=int(resp.tokens),
            model=str(resp.model),
        )
    return parsed, int(resp.tokens), str(resp.model)


_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


class SkillRegistry:
    """Skill 注册表与统一执行入口。"""

    def __init__(self) -> None:
        self._skills: dict[str, SkillSpec] = {}
        # 调用流水（按调用顺序记录 skill 名，含重试/失败调用），供演示与审计断言实际调用了哪些 skill
        self.call_log: list[str] = []

    def register(self, spec: SkillSpec) -> None:
        """注册 Skill；对 5 个必填 manifest 字段与 semver 版本号做 fail-closed 校验。"""
        if not spec.name or not spec.name.strip():
            raise ValueError("SkillSpec.name 不能为空")
        if not isinstance(spec.version, str) or not _VERSION_RE.match(spec.version):
            raise ValueError(f"skill {spec.name!r} 的版本号非法: {spec.version!r}（要求 semver，如 1.0.0）")
        if not isinstance(spec.description, str) or not spec.description.strip():
            raise ValueError(f"skill {spec.name!r} 缺少必填字段 description")
        if not callable(spec.handler):
            raise ValueError(f"skill {spec.name!r} 缺少必填字段 handler（必须可调用）")
        for field_name in ("input_schema", "output_schema"):
            schema = getattr(spec, field_name)
            if not isinstance(schema, dict) or schema.get("type") != "object" or "properties" not in schema:
                raise ValueError(
                    f"skill {spec.name!r} 缺少必填字段 {field_name}（必须为 type=object 且含 properties 的 schema）"
                )
        if spec.name in self._skills:
            raise ValueError(f"skill 重复注册（不覆盖已有注册）: {spec.name}")
        self._skills[spec.name] = spec

    def get(self, name: str) -> SkillSpec:
        try:
            return self._skills[name]
        except KeyError as exc:
            raise KeyError(f"未知 skill: {name}") from exc

    def list(self) -> list[dict[str, Any]]:
        return [
            {
                "name": s.name,
                "version": s.version,
                "description": s.description,
                "prompt_version": s.prompt_version,
                "deterministic": s.deterministic,
                "scenario": s.scenario,
                "input_schema": s.input_schema,
                "output_schema": s.output_schema,
            }
            for s in self._skills.values()
        ]

    def __contains__(self, name: str) -> bool:
        return name in self._skills

    async def invoke(
        self,
        name: str,
        payload: dict[str, Any],
        ctx: SkillContext,
        *,
        skill_version: str | None = None,
    ) -> SkillResult:
        """统一执行：返回 SkillResult，绝不抛异常。

        skill_version 用于在题单/报告中锁定被调用的版本（默认取注册表当前版本）。
        每次调用（成功或失败）都会把 SkillMeta 追加到 ``ctx.audit_sink``（若提供），
        供 step_runs 审计记录 prompt_version / prompt_hash / model / mode / tokens。
        """
        started = time.perf_counter()
        self.call_log.append(name)
        call_start = len(ctx.llm_calls) if isinstance(ctx.llm_calls, list) else 0

        def _emit(meta: SkillMeta, *, ok: bool, error: SkillError | None = None) -> None:
            sink = ctx.audit_sink
            if sink is not None:
                sink.append(
                    {
                        "skill": name,
                        "ok": ok,
                        "error": error.model_dump(mode="json") if error is not None else None,
                        "meta": meta.model_dump(mode="json"),
                    }
                )

        def _llm_summary(start_idx: int) -> dict[str, Any]:
            """聚合本次 invoke 的 LLM 调用审计记录（无调用时返回空默认值）。"""
            calls = ctx.llm_calls[start_idx:] if isinstance(ctx.llm_calls, list) else []
            prompt_values = [c.get("prompt_tokens") for c in calls if c.get("prompt_tokens") is not None]
            completion_values = [
                c.get("completion_tokens") for c in calls if c.get("completion_tokens") is not None
            ]
            finish_values = [str(c.get("finish_reason") or "") for c in calls if c.get("finish_reason")]
            last_model = ""
            last_max_tokens: int | None = None
            total_tokens = 0
            for call in calls:
                if call.get("model"):
                    last_model = str(call["model"])
                if call.get("max_tokens") is not None:
                    last_max_tokens = int(call["max_tokens"])
                try:
                    total_tokens += int(call.get("tokens") or 0)
                except (TypeError, ValueError):
                    pass
            return {
                "prompt_tokens": sum(int(v) for v in prompt_values) if prompt_values else None,
                "completion_tokens": sum(int(v) for v in completion_values) if completion_values else None,
                "max_tokens": last_max_tokens,
                "finish_reason": finish_values[-1] if finish_values else "",
                "truncated": any(bool(c.get("truncated")) for c in calls),
                "model": last_model,
                "tokens": total_tokens,
            }

        def _meta(
            spec: SkillSpec | None,
            *,
            model: str = "",
            tokens: int = 0,
            pv: str = "",
            ph: str = "",
        ) -> SkillMeta:
            summary = _llm_summary(call_start)
            effective_tokens = int(tokens) if tokens else int(summary.get("tokens") or 0)
            effective_model = model or str(summary.get("model") or "")
            return SkillMeta(
                skill=name,
                skill_version=skill_version or (spec.version if spec else ""),
                prompt_version=pv or (spec.prompt_version if spec else ""),
                prompt_hash=ph,
                model=effective_model or f"{ctx.provider.mode.value}:{ctx.provider.model}",
                mode=ctx.provider.mode.value,
                latency_ms=round((time.perf_counter() - started) * 1000.0, 3),
                tokens=effective_tokens,
                asset_sha256=(spec.asset_sha256 if spec else ""),
                prompt_tokens=summary.get("prompt_tokens"),
                completion_tokens=summary.get("completion_tokens"),
                max_tokens=summary.get("max_tokens"),
                finish_reason=str(summary.get("finish_reason") or ""),
                truncated=bool(summary.get("truncated")),
            )

        def _fail(
            spec: SkillSpec | None,
            err: SkillError,
            *,
            model: str = "",
            tokens: int = 0,
            pv: str = "",
            ph: str = "",
        ) -> SkillResult:
            meta = _meta(spec, model=model, tokens=tokens, pv=pv, ph=ph)
            _emit(meta, ok=False, error=err)
            return SkillResult(ok=False, error=err, meta=meta, trace_id=ctx.trace_id)

        spec = self._skills.get(name)
        if spec is None:
            return _fail(
                None,
                SkillError(code="SKILL_NOT_FOUND", message=f"未注册的 skill: {name}", retryable=False),
            )
        if not isinstance(payload, dict):
            return _fail(
                spec,
                SkillError(code="INVALID_INPUT", message="skill payload 必须是 dict", retryable=False),
            )
        if spec.input_schema:
            input_errors = validate_payload(spec.input_schema, payload)
            if input_errors:
                return _fail(
                    spec,
                    SkillError(
                        code="INVALID_INPUT",
                        message="skill 入参不符合 manifest schema: " + "; ".join(input_errors[:4]),
                        retryable=False,
                    ),
                )
        # 把 manifest 期望的 prompt_version 交给 handler：模板渲染结果与 manifest 不一致时 fail-closed
        prev_expected = ctx.expected_prompt_version
        prev_skill_name = ctx.skill_name
        prev_skill_max = ctx.skill_max_tokens
        ctx.expected_prompt_version = spec.prompt_version or ""
        ctx.skill_name = name
        ctx.skill_max_tokens = spec.max_tokens if spec.max_tokens > 0 else None
        stage = skill_stage_name(name)
        report_stage(stage, phase="start")
        handler_phase = "end"
        try:
            from app.services.job_cancel import check_job_cancelled

            check_job_cancelled()
            outcome = await spec.handler(payload, ctx)
            check_job_cancelled()
        except SkillExecutionError as exc:
            handler_phase = "error"
            return _fail(
                spec,
                SkillError(
                    code=exc.code,
                    message=exc.message,
                    retryable=exc.retryable,
                    audit=exc.audit,
                ),
                model=exc.model,
                tokens=exc.tokens,
                pv=exc.prompt_version,
                ph=exc.prompt_hash,
            )
        except LLMProviderError as exc:
            handler_phase = "error"
            return _fail(spec, SkillError(code=exc.code, message=exc.message, retryable=exc.retryable))
        except Exception as exc:  # noqa: BLE001 - 统一返回协议：内部错误也必须结构化
            handler_phase = "error"
            return _fail(
                spec,
                SkillError(
                    code="SKILL_INTERNAL_ERROR",
                    message=f"{type(exc).__name__}: {str(exc)[:240]}",
                    retryable=False,
                ),
            )
        finally:
            ctx.expected_prompt_version = prev_expected
            ctx.skill_name = prev_skill_name
            ctx.skill_max_tokens = prev_skill_max
            report_stage(stage, phase=handler_phase)
        if spec.output_schema:
            output_errors = validate_payload(spec.output_schema, outcome.data)
            if output_errors:
                report_stage(stage, phase="error")
                return _fail(
                    spec,
                    SkillError(
                        code="SKILL_OUTPUT_SCHEMA_ERROR",
                        message="skill 出参不符合 manifest schema: " + "; ".join(output_errors[:4]),
                        retryable=False,
                    ),
                )
        meta = _meta(
            spec,
            model=outcome.model,
            tokens=outcome.tokens,
            pv=outcome.prompt_version,
            ph=outcome.prompt_hash,
        )
        _emit(meta, ok=True)
        return SkillResult(
            ok=True,
            data=outcome.data,
            evidence_refs=list(outcome.evidence_refs),
            meta=meta,
            trace_id=ctx.trace_id,
        )
