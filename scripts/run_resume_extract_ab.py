"""resume_extract 真实 A/B 采样脚本（主模型 deepseek-flash vs 候选模型 qwen3.7-flash）。

安全边界：
- 必须显式传入 --i-understand-real-llm-cost 才会发起真实 LLM 调用；
- 只跑 resume-extract Skill，不触发其他 LLM purpose；不改业务默认模型、不改 .env；
- 不默认下发 max_tokens（沿用现有 Skill 预算解析）；
- 累计 token 达到上限或估算成本达到上限立即停止，不追加；
- 报告仅输出脱敏统计与结果摘要，不包含简历原文/quote/PII，默认写入 gitignored 的 data/ 目录。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.config import load_config
from app.core.prompts import PromptLoader
from app.core.settings import load_settings
from app.domain.enums import LLMMode, ParseStatus
from app.providers.llm import (
    OpenAICompatibleProvider,
    ProviderConfigError,
    create_provider_from_settings,
)
from app.services.ingest import parse_file
from app.skills import SkillContext, build_registry

DEFAULT_CANDIDATE_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEFAULT_CANDIDATE_MODEL = "qwen3.7-flash"
DEFAULT_CANDIDATE_INPUT_PRICE = 0.2  # CNY / 1M tokens（官方价格表 ≤32K 档）
DEFAULT_CANDIDATE_OUTPUT_PRICE = 0.8
DEFAULT_BUDGET_TOKENS = 300_000
DEFAULT_BUDGET_CNY = 10.0


class ABConfigError(RuntimeError):
    """A/B 配置错误（缺 Key/缺开关/参数非法）。"""


class BudgetExceededError(RuntimeError):
    """达到 A/B 预算上限，立即停止。"""


@dataclass
class BudgetTracker:
    """统计两臂合计 token 与估算成本；达到任一上限即拒绝下一次调用。"""

    max_tokens: int
    max_cny: float
    input_price_per_m: float = 0.0
    output_price_per_m: float = 0.0
    tokens: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_cny: float = 0.0
    calls: int = 0

    def exceeded(self) -> str:
        if self.tokens >= int(self.max_tokens):
            return f"tokens {self.tokens} >= 上限 {self.max_tokens}"
        if self.cost_cny >= float(self.max_cny):
            return f"估算成本 {self.cost_cny:.6f} 元 >= 上限 {self.max_cny} 元"
        return ""

    def check_before_call(self) -> None:
        reason = self.exceeded()
        if reason:
            raise BudgetExceededError(reason)

    def record(self, *, prompt_tokens: int | None, completion_tokens: int | None, total: int) -> None:
        p = max(0, int(prompt_tokens or 0))
        c = max(0, int(completion_tokens or 0))
        t = max(0, int(total or 0), p + c)
        self.calls += 1
        self.tokens += t
        self.prompt_tokens += p
        self.completion_tokens += c
        self.cost_cny += (p / 1_000_000.0) * float(self.input_price_per_m)
        self.cost_cny += (c / 1_000_000.0) * float(self.output_price_per_m)


class BudgetedProvider:
    """包装 Provider：真实调用原样透传请求（不额外设置 max_tokens），仅做预算守卫与统计。"""

    def __init__(self, inner: Any, tracker: BudgetTracker) -> None:
        self._inner = inner
        self._tracker = tracker
        self.mode = getattr(inner, "mode", LLMMode.REAL)
        self.model = getattr(inner, "model", "")

    async def complete(self, request: Any):
        self._tracker.check_before_call()
        response = await self._inner.complete(request)
        self._tracker.record(
            prompt_tokens=getattr(response, "prompt_tokens", None),
            completion_tokens=getattr(response, "completion_tokens", None),
            total=getattr(response, "tokens", 0),
        )
        return response


def _read_windows_user_env(name: str) -> str:
    """读取 Windows 用户级环境变量（只读不打印）；非 Windows 或缺失返回空串。"""
    if os.name != "nt":
        return ""
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, name)
            return str(value or "")
    except Exception:
        return ""


def resolve_candidate_api_key() -> str:
    for name in ("QIANWEN_API_KEY", "DASHSCOPE_API_KEY"):
        value = (os.environ.get(name) or "").strip().strip("<>")
        if value:
            return value
    for name in ("QIANWEN_API_KEY", "DASHSCOPE_API_KEY"):
        value = _read_windows_user_env(name).strip().strip("<>")
        if value:
            return value
    raise ABConfigError(
        "未找到千问 API Key：请设置环境变量 QIANWEN_API_KEY（或 DASHSCOPE_API_KEY），不要在命令行参数里传 Key"
    )


def _safe_resume_path(path: Path) -> Path:
    p = path.expanduser().resolve()
    if not p.is_file():
        raise ABConfigError(f"简历文件不存在: {p}")
    return p


def _load_resume_payload(path: Path) -> dict[str, Any]:
    doc = parse_file(path, "resume:ab-sample")
    if doc.status != ParseStatus.PARSED or not (doc.markdown or "").strip():
        raise ABConfigError(f"简历解析失败: status={doc.status.value} error={getattr(doc, 'error', '')[:120]}")
    return {
        "doc_id": "resume:ab-sample",
        "parsed_text": doc.markdown,
        "llm_redacted_text": doc.llm_redacted_text,
        "injection_hits": list(doc.injection_hits or []),
    }


def _summary_from_result(res: Any) -> dict[str, Any]:
    if not getattr(res, "ok", False):
        err = getattr(res, "error", None)
        return {
            "ok": False,
            "error_code": getattr(err, "code", "UNKNOWN"),
            "retryable": bool(getattr(err, "retryable", False)),
            "prompt_version": getattr(getattr(res, "meta", None), "prompt_version", ""),
            "tokens": int(getattr(getattr(res, "meta", None), "tokens", 0) or 0),
        }
    meta = res.data.get("evidence_meta") or {}
    bundle = res.data.get("bundle") or {}
    return {
        "ok": True,
        "error_code": "",
        "prompt_version": getattr(res.meta, "prompt_version", ""),
        "prompt_hash": getattr(res.meta, "prompt_hash", ""),
        "tokens": int(getattr(res.meta, "tokens", 0) or 0),
        "coverage_ok": bool((res.data.get("section_coverage") or {}).get("ok")),
        "evidence_verified_count": int(meta.get("evidence_verified_count") or 0),
        "evidence_unverified_count": int(meta.get("evidence_unverified_count") or 0),
        "evidence_catalog_count": len(res.data.get("evidence_catalog") or []),
        "present_slots": sorted(k for k, v in bundle.items() if isinstance(v, dict) and v.get("present")),
    }


def _build_provider(
    *,
    arm: str,
    settings: Any,
    bundle: Any,
    candidate_model: str,
    candidate_base_url: str,
    candidate_api_key: str,
    timeout_seconds: float,
    max_retries: int,
    json_repair_max: int,
) -> Any:
    if arm == "main":
        return create_provider_from_settings(settings, bundle)
    if settings.llm_mode != LLMMode.REAL:
        raise ABConfigError("A/B 要求 .env 的 LLM_MODE=real，禁止用 Mock 冒充实测")
    return OpenAICompatibleProvider(
        api_key=candidate_api_key,
        base_url=candidate_base_url,
        model=candidate_model,
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
        json_repair_max=json_repair_max,
    )


async def run_ab(
    *,
    resume_path: Path,
    out_dir: Path,
    runs: int,
    candidate_model: str,
    candidate_base_url: str,
    main_model_label: str,
    budget_tokens: int,
    budget_cny: float,
    candidate_input_price: float,
    candidate_output_price: float,
    main_input_price: float,
    main_output_price: float,
) -> dict[str, Any]:
    payload = _load_resume_payload(resume_path)
    settings = load_settings()
    if settings.llm_mode != LLMMode.REAL:
        raise ABConfigError("A/B 要求 LLM_MODE=real；当前不是 real 模式")
    bundle = load_config()
    registry = build_registry()
    candidate_key = resolve_candidate_api_key()

    tracker = BudgetTracker(
        max_tokens=budget_tokens,
        max_cny=budget_cny,
        # 用主模型/Candidate 加权平均上限无法直接拆分，成本按各臂实际单价在 record_arm 中计算
        input_price_per_m=0.0,
        output_price_per_m=0.0,
    )
    main_input_price = max(0.0, float(main_input_price))
    main_output_price = max(0.0, float(main_output_price))
    candidate_input_price = max(0.0, float(candidate_input_price))
    candidate_output_price = max(0.0, float(candidate_output_price))

    rows: list[dict[str, Any]] = []
    aborted_reason = ""
    expected_prompt_version = PromptLoader().prompt_version("resume-extract")

    for run_idx in range(1, runs + 1):
        for arm in ("main", "candidate"):
            reason = tracker.exceeded()
            if reason:
                aborted_reason = reason
                break
            model_label = main_model_label if arm == "main" else candidate_model
            price_in = main_input_price if arm == "main" else candidate_input_price
            price_out = main_output_price if arm == "main" else candidate_output_price
            arm_tracker = BudgetTracker(
                max_tokens=max(1, budget_tokens - tracker.tokens),
                max_cny=max(0.0, budget_cny - tracker.cost_cny),
                input_price_per_m=price_in,
                output_price_per_m=price_out,
            )
            try:
                inner = _build_provider(
                    arm=arm,
                    settings=settings,
                    bundle=bundle,
                    candidate_model=candidate_model,
                    candidate_base_url=candidate_base_url,
                    candidate_api_key=candidate_key,
                    timeout_seconds=float(getattr(settings, "llm_timeout_seconds", None) or 60.0),
                    max_retries=int(getattr(settings, "llm_max_retries", None) or 0),
                    json_repair_max=int(getattr(settings, "llm_json_repair_max", None) or 0),
                )
                provider = BudgetedProvider(inner, arm_tracker)
                ctx = SkillContext(
                    provider=provider,
                    bundle=bundle,
                    trace_id=f"ab-{arm}-{run_idx}",
                    expected_prompt_version=expected_prompt_version,
                )
                started = time.perf_counter()
                res = await registry.invoke("resume-extract", payload, ctx)
                latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
                # 将本臂实际消耗并入全局预算（即使部分失败，已发生 token 如实计入）
                tracker.calls += arm_tracker.calls
                tracker.tokens += arm_tracker.tokens
                tracker.prompt_tokens += arm_tracker.prompt_tokens
                tracker.completion_tokens += arm_tracker.completion_tokens
                tracker.cost_cny += arm_tracker.cost_cny
                row = {
                    "run": run_idx,
                    "arm": arm,
                    "model": model_label,
                    "latency_ms": latency_ms,
                    "prompt_tokens": arm_tracker.prompt_tokens,
                    "completion_tokens": arm_tracker.completion_tokens,
                    "tokens": arm_tracker.tokens,
                    "cost_cny": round(arm_tracker.cost_cny, 6),
                    **_summary_from_result(res),
                }
            except BudgetExceededError as exc:
                aborted_reason = str(exc)
                row = {
                    "run": run_idx,
                    "arm": arm,
                    "model": model_label,
                    "latency_ms": 0.0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "tokens": 0,
                    "cost_cny": 0.0,
                    "ok": False,
                    "error_code": "AB_BUDGET_EXCEEDED",
                    "error": str(exc),
                }
            except ProviderConfigError as exc:
                raise ABConfigError(str(exc)) from exc
            rows.append(row)
            if aborted_reason:
                break
        if aborted_reason:
            break

    summary: dict[str, Any] = {
        "schema": "resume_extract_ab.v1",
        "candidate_model": candidate_model,
        "main_model": main_model_label,
        "runs_per_arm_requested": runs,
        "budget": {
            "max_tokens": budget_tokens,
            "max_cny": budget_cny,
            "candidate_input_per_m": candidate_input_price,
            "candidate_output_per_m": candidate_output_price,
            "main_input_per_m": main_input_price,
            "main_output_per_m": main_output_price,
            "main_price_configured": bool(main_input_price or main_output_price),
        },
        "totals": {
            "calls": tracker.calls,
            "tokens": tracker.tokens,
            "prompt_tokens": tracker.prompt_tokens,
            "completion_tokens": tracker.completion_tokens,
            "estimated_cost_cny": round(tracker.cost_cny, 6),
        },
        "aborted": bool(aborted_reason),
        "aborted_reason": aborted_reason,
        "rows": rows,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "ab_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = [
        "# resume_extract A/B 采样报告（自动汇总，脱敏）",
        "",
        f"- 主模型：`{main_model_label}`；候选模型：`{candidate_model}`",
        f"- 每臂请求次数：{runs}；实际调用次数：{tracker.calls}",
        f"- 预算上限：{budget_tokens} tokens / {budget_cny} 元（先到先停）",
        f"- 累计：tokens={tracker.tokens}（prompt={tracker.prompt_tokens}, completion={tracker.completion_tokens}），估算成本={tracker.cost_cny:.6f} 元",
        f"- 是否触发预算停止：{'是：' + aborted_reason if aborted_reason else '否'}",
        f"- 主模型价格是否已配置：{'是' if (main_input_price or main_output_price) else '否（主模型成本未计入，仅按 token 上限硬停）'}",
        "",
        "| run | arm | model | ok | error | tokens | prompt | completion | latency_ms | cited | unverified | cost_cny |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        lines.append(
            "| {run} | {arm} | {model} | {ok} | {error_code} | {tokens} | {pt} | {ct} | {lat} | {cited} | {unv} | {cost:.6f} |".format(
                run=r["run"],
                arm=r["arm"],
                model=r["model"],
                ok="是" if r.get("ok") else "否",
                error_code=r.get("error_code", ""),
                tokens=r.get("tokens", 0),
                pt=r.get("prompt_tokens", 0),
                ct=r.get("completion_tokens", 0),
                lat=r.get("latency_ms", 0),
                cited=r.get("evidence_catalog_count", 0),
                unv=r.get("evidence_unverified_count", 0),
                cost=float(r.get("cost_cny", 0.0)),
            )
        )
    lines += [
        "",
        "## 说明",
        "- 本报告不包含简历原文、quote、文件名与 PII；仅保留脱敏计数与状态。",
        "- 质量门：Skill 返回 ok 且 schema/quote 回验通过；失败记录 error_code，不替换主模型。",
        "- 真实调用成本以网关账单为准；本报告估算成本按传入单价折算，未配置单价时不计入成本。",
    ]
    (out_dir / "ab_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="resume_extract A/B 采样（默认不花钱，需显式确认）")
    parser.add_argument("--resume", required=True, help="本地真实简历路径（PDF/DOCX/MD/TXT；只留本地，不提交）")
    parser.add_argument("--runs", type=int, default=3, help="每个模型运行次数（默认 3）")
    parser.add_argument("--out-dir", default=str(REPO_ROOT / "data" / "_ab_resume_extract"), help="脱敏报告输出目录（默认 gitignored data/）")
    parser.add_argument("--candidate-model", default=DEFAULT_CANDIDATE_MODEL)
    parser.add_argument("--candidate-base-url", default=os.environ.get("QWEN_BASE_URL") or DEFAULT_CANDIDATE_BASE_URL)
    parser.add_argument("--main-model-label", default="", help="仅用于报告标签；实际主模型来自 .env 的 LLM_MODEL")
    parser.add_argument("--budget-tokens", type=int, default=DEFAULT_BUDGET_TOKENS)
    parser.add_argument("--budget-cny", type=float, default=DEFAULT_BUDGET_CNY)
    parser.add_argument("--candidate-input-per-m", type=float, default=DEFAULT_CANDIDATE_INPUT_PRICE)
    parser.add_argument("--candidate-output-per-m", type=float, default=DEFAULT_CANDIDATE_OUTPUT_PRICE)
    parser.add_argument("--main-input-per-m", type=float, default=0.0)
    parser.add_argument("--main-output-per-m", type=float, default=0.0)
    parser.add_argument(
        "--i-understand-real-llm-cost",
        action="store_true",
        help="显式确认会发起真实 LLM 调用并产生费用；未提供则直接退出不调用",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if not args.i_understand_real_llm_cost:
        print("拒绝执行：未提供 --i-understand-real-llm-cost（本脚本会发起真实 LLM 调用并产生费用）")
        return 2
    if args.runs < 1 or args.runs > 10:
        print("--runs 必须在 1..10 之间")
        return 2
    try:
        summary = asyncio.run(
            run_ab(
                resume_path=_safe_resume_path(Path(args.resume)),
                out_dir=Path(args.out_dir),
                runs=int(args.runs),
                candidate_model=str(args.candidate_model).strip(),
                candidate_base_url=str(args.candidate_base_url).strip(),
                main_model_label=str(args.main_model_label or load_settings().llm_model or "deepseek-flash"),
                budget_tokens=int(args.budget_tokens),
                budget_cny=float(args.budget_cny),
                candidate_input_price=float(args.candidate_input_per_m),
                candidate_output_price=float(args.candidate_output_per_m),
                main_input_price=float(args.main_input_per_m),
                main_output_price=float(args.main_output_per_m),
            )
        )
    except ABConfigError as exc:
        print(f"配置错误：{exc}")
        return 2
    print(
        f"A/B 完成：calls={summary['totals']['calls']} tokens={summary['totals']['tokens']} "
        f"aborted={summary['aborted']}；报告已写入 {Path(args.out_dir).resolve()}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())