"""LLM 按 purpose 预算解析（A1：配置化模型 / max_tokens / timeout）。

三个来源与优先级（见 docs/reviews/perf-v2-structure-plan-001.md §2.4）：
1. manifest 声明：`app/skills/manifests*/…/manifest.json` 的 `max_tokens`（技能输出上限契约）；
2. 运行时 per-purpose 配置：`settings.yaml` 的 `llm.purposes.<purpose>.{model,max_tokens,timeout_seconds}`；
3. 全局默认：`llm.model` / `llm.timeout_seconds`（由 Provider 构造时的默认值承载）。

生效规则：
- max_tokens：若运行时显式配置与 manifest 均存在，取 `min(配置, manifest)`；
  显式配置 > manifest 上限 → 配置加载/校验阶段 fail-closed 报错（不静默截断）；
- model：`purpose.model` 或 None（Provider 使用全局默认模型）；
- timeout_seconds：`purpose.timeout_seconds` 或 None（Provider 使用全局默认超时）。
- manifest 的 `timeout` 字段是 skill 执行声明（10–20s），**不作为 LLM 请求超时**，避免把 46s 的
  resume-extract 误杀到 20s。

本模块不读取 `.env` 与密钥；只处理非密钥的预算配置。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

# purpose（调用目的）→ manifest skill 名称（用于取 manifest.max_tokens 上限）
PURPOSE_SKILL_MAP: dict[str, str] = {
    "extract_profile": "extract-profile",
    "resume_extract": "resume-extract",
    "match_scores": "match-score",
    "repair_evidence": "repair-evidence",
    "evidence_audit": "evidence-audit",
    "blue_team_review": "blue-team-review",
    "draft_questions": "question-gen",
    "supplement_questions": "supplement-questions",
    "interview_analyze_answer": "analyze-answer",
    "interview_plan_turn": "plan-turn",
    "interview_compose_reply": "compose-reply",
    "interview_answer_evaluate": "evaluate-answer",
}

ALLOWED_PURPOSE_KEYS = frozenset({"model", "max_tokens", "timeout_seconds"})


class LLMConfigError(ValueError):
    """LLM 预算配置非法（未知字段 / 超 manifest 上限 / 非法数值）。"""


@dataclass(frozen=True)
class ResolvedLLMBudget:
    """一次 LLM 调用的生效预算；None 表示交给 Provider 全局默认。"""

    purpose: str
    model: str | None = None
    max_tokens: int | None = None
    timeout_seconds: float | None = None
    manifest_max_tokens: int | None = None
    # 运行时 `llm.purposes.<purpose>.max_tokens` 的显式配置值（未配置为 None）
    configured_max_tokens: int | None = None

    @property
    def max_tokens_source(self) -> str:
        if self.configured_max_tokens is not None:
            return "purpose_config"
        if self.manifest_max_tokens is not None:
            return "manifest"
        if self.max_tokens is not None:
            return "purpose_config"
        return "unset"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def load_manifest_max_tokens(root: str | Path | None = None) -> dict[str, int]:
    """读取 manifest 声明的 max_tokens（skill 名 → 上限）。

    只读 JSON，不执行任何代码；文件缺失/损坏时忽略该项，由 manifest 自身测试负责拦截。
    """
    base = Path(root) if root is not None else _repo_root()
    out: dict[str, int] = {}
    for rel in ("app/skills/manifests", "app/skills/manifests_scenario2"):
        directory = base / rel
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*/manifest.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            name = data.get("name")
            value = data.get("max_tokens")
            if isinstance(name, str) and isinstance(value, int) and not isinstance(value, bool) and value > 0:
                out[name] = int(value)
    return out


def manifest_max_tokens_for_purpose(
    purpose: str, *, manifest_max_tokens: int | None = None, root: str | Path | None = None
) -> int | None:
    """取某个 purpose 的 manifest max_tokens 上限（显式传入优先）。"""
    if manifest_max_tokens is not None:
        return int(manifest_max_tokens) if int(manifest_max_tokens) > 0 else None
    skill = PURPOSE_SKILL_MAP.get(str(purpose or ""))
    if not skill:
        return None
    return load_manifest_max_tokens(root).get(skill)


def _positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise LLMConfigError(f"{field} 必须是正整数（当前 {value!r}）")
    return int(value)


def _positive_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LLMConfigError(f"{field} 必须为数值（当前类型 {type(value).__name__}）")
    out = float(value)
    if not (out > 0) or out == float("inf"):
        raise LLMConfigError(f"{field} 必须 > 0 且为有限数值（当前 {value!r}）")
    return out


def validate_llm_purposes(
    purposes: Any,
    *,
    manifest_limits: Mapping[str, int] | None = None,
    prefix: str = "llm.purposes",
) -> None:
    """校验 `llm.purposes` 配置；显式 max_tokens 超过 manifest 上限时 fail-closed。"""
    if purposes is None:
        return
    if not isinstance(purposes, Mapping):
        raise LLMConfigError(f"{prefix} 必须为 mapping")
    limits = dict(manifest_limits) if manifest_limits is not None else load_manifest_max_tokens()
    for purpose, entry in purposes.items():
        if not isinstance(purpose, str) or not purpose.strip():
            raise LLMConfigError(f"{prefix} 的 key 必须为非空字符串")
        if purpose not in PURPOSE_SKILL_MAP:
            raise LLMConfigError(
                f"{prefix}.{purpose} 是未知 purpose（允许：{', '.join(sorted(PURPOSE_SKILL_MAP))}）；"
                "已 fail-closed 拒绝，避免拼写错误静默不生效"
            )
        if not isinstance(entry, Mapping):
            raise LLMConfigError(f"{prefix}.{purpose} 必须为 mapping")
        unknown = sorted(set(entry.keys()) - ALLOWED_PURPOSE_KEYS)
        if unknown:
            raise LLMConfigError(
                f"{prefix}.{purpose} 含未知字段 {unknown}（只允许 {sorted(ALLOWED_PURPOSE_KEYS)}）"
            )
        if "model" in entry and entry["model"] is not None:
            if not isinstance(entry["model"], str) or not entry["model"].strip():
                raise LLMConfigError(f"{prefix}.{purpose}.model 必须为非空字符串")
        if "max_tokens" in entry and entry["max_tokens"] is not None:
            max_tokens = _positive_int(entry["max_tokens"], f"{prefix}.{purpose}.max_tokens")
            skill = PURPOSE_SKILL_MAP.get(purpose)
            limit = limits.get(skill) if skill else None
            if limit is not None and max_tokens > int(limit):
                raise LLMConfigError(
                    f"{prefix}.{purpose}.max_tokens={max_tokens} 超过 manifest 上限 {limit}"
                    f"（skill={skill}）；已 fail-closed 拒绝，不静默截断"
                )
        if "timeout_seconds" in entry and entry["timeout_seconds"] is not None:
            _positive_number(entry["timeout_seconds"], f"{prefix}.{purpose}.timeout_seconds")


def resolve_llm_budget(
    purpose: str,
    llm_cfg: Mapping[str, Any] | None,
    *,
    manifest_max_tokens: int | None = None,
    root: str | Path | None = None,
) -> ResolvedLLMBudget:
    """解析单次调用预算；配置不合法时 fail-closed 抛 LLMConfigError。"""
    purpose_key = str(purpose or "").strip()
    cfg = llm_cfg if isinstance(llm_cfg, Mapping) else {}
    purposes = cfg.get("purposes")
    entry: Mapping[str, Any] = {}
    if isinstance(purposes, Mapping):
        raw = purposes.get(purpose_key)
        if raw is not None and purpose_key not in PURPOSE_SKILL_MAP:
            raise LLMConfigError(
                f"llm.purposes.{purpose_key} 是未知 purpose（允许：{', '.join(sorted(PURPOSE_SKILL_MAP))}）；"
                "已 fail-closed 拒绝，避免拼写错误静默不生效"
            )
        if isinstance(raw, Mapping):
            entry = raw
        elif raw is not None:
            raise LLMConfigError(f"llm.purposes.{purpose_key} 必须为 mapping")

    model: str | None = None
    if entry.get("model") is not None:
        if not isinstance(entry["model"], str) or not entry["model"].strip():
            raise LLMConfigError(f"llm.purposes.{purpose_key}.model 必须为非空字符串")
        model = entry["model"].strip()

    runtime_max: int | None = None
    if entry.get("max_tokens") is not None:
        runtime_max = _positive_int(entry["max_tokens"], f"llm.purposes.{purpose_key}.max_tokens")

    timeout: float | None = None
    if entry.get("timeout_seconds") is not None:
        timeout = _positive_number(
            entry["timeout_seconds"], f"llm.purposes.{purpose_key}.timeout_seconds"
        )

    manifest_limit = manifest_max_tokens_for_purpose(
        purpose_key, manifest_max_tokens=manifest_max_tokens, root=root
    )
    if runtime_max is not None and manifest_limit is not None and runtime_max > manifest_limit:
        raise LLMConfigError(
            f"llm.purposes.{purpose_key}.max_tokens={runtime_max} 超过 manifest 上限 {manifest_limit}；"
            "已 fail-closed 拒绝（不静默截断）"
        )
    effective_max: int | None
    if runtime_max is not None and manifest_limit is not None:
        effective_max = min(runtime_max, manifest_limit)
    elif runtime_max is not None:
        effective_max = runtime_max
    else:
        effective_max = manifest_limit

    return ResolvedLLMBudget(
        purpose=purpose_key,
        model=model,
        max_tokens=effective_max,
        timeout_seconds=timeout,
        manifest_max_tokens=manifest_limit,
        configured_max_tokens=runtime_max,
    )


__all__ = [
    "ALLOWED_PURPOSE_KEYS",
    "LLMConfigError",
    "PURPOSE_SKILL_MAP",
    "ResolvedLLMBudget",
    "load_manifest_max_tokens",
    "manifest_max_tokens_for_purpose",
    "resolve_llm_budget",
    "validate_llm_purposes",
]