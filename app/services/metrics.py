"""A1：step_runs 内 skills 明细的读取与聚合（只读，不落库、不输出 PII）。

`step_runs.output_json.skills` 已记录每个 skill 的 latency_ms / tokens / model / prompt_hash；
A1 增补 prompt_tokens / completion_tokens / max_tokens / finish_reason / truncated。
本模块把该结构投影为明细与汇总，供：
- 单测 / 真实 `.env` 验收读取每个 skill 的耗时与 token（替代“黑盒”猜测）；
- 旧 run 兼容：缺失 resume-extract 或新增字段的旧记录按实际存在字段统计，不补 0、不推断。
"""
from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Mapping


def _nearest_rank(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    rank = max(1, min(len(ordered), math.ceil((float(p) / 100.0) * len(ordered))))
    return ordered[rank - 1]


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    return None


def parse_step_skill_entries(step_row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """把一行 step_runs 的 output_json.skills 展开为安全明细（旧字段缺失保持 None/空）。"""
    raw_output = step_row.get("output_json")
    if isinstance(raw_output, str):
        try:
            output = json.loads(raw_output)
        except (TypeError, ValueError):
            return []
    elif isinstance(raw_output, Mapping):
        output = raw_output
    else:
        return []
    if not isinstance(output, Mapping):
        return []
    skills = output.get("skills")
    if not isinstance(skills, list):
        return []
    out: list[dict[str, Any]] = []
    for item in skills:
        if not isinstance(item, Mapping):
            continue
        skill = str(item.get("skill") or "").strip()
        if not skill:
            continue
        out.append(
            {
                "application_id": str(step_row.get("application_id") or ""),
                "run_version": _to_int(step_row.get("run_version")) or 1,
                "node": str(step_row.get("node") or step_row.get("skill_node") or ""),
                "created_at": str(step_row.get("created_at") or ""),
                "skill": skill,
                "ok": bool(item.get("ok")),
                "error_code": str(item.get("error_code") or ""),
                "model": str(item.get("model") or ""),
                "mode": str(item.get("mode") or ""),
                "tokens": _to_int(item.get("tokens")) or 0,
                "latency_ms": float(item.get("latency_ms") or 0.0),
                "prompt_tokens": _to_int(item.get("prompt_tokens")),
                "completion_tokens": _to_int(item.get("completion_tokens")),
                "max_tokens": _to_int(item.get("max_tokens")),
                "finish_reason": str(item.get("finish_reason") or ""),
                "truncated": bool(item.get("truncated") or False),
                "prompt_version": str(item.get("prompt_version") or ""),
                "prompt_hash": str(item.get("prompt_hash") or ""),
            }
        )
    return out


def summarize_skill_metrics(step_rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """聚合多个 step_runs 行的 skill 明细（按 skill 输出 nearest-rank P50/P95 与 token 汇总）。"""
    entries: list[dict[str, Any]] = []
    for row in step_rows:
        entries.extend(parse_step_skill_entries(row))
    grouped: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        grouped.setdefault(entry["skill"], []).append(entry)
    by_skill: dict[str, Any] = {}
    for skill, items in sorted(grouped.items()):
        latencies = [float(i["latency_ms"]) for i in items]
        prompt_vals = [i["prompt_tokens"] for i in items if i["prompt_tokens"] is not None]
        completion_vals = [i["completion_tokens"] for i in items if i["completion_tokens"] is not None]
        by_skill[skill] = {
            "calls": len(items),
            "ok": sum(1 for i in items if i["ok"]),
            "failed": sum(1 for i in items if not i["ok"]),
            "truncated": sum(1 for i in items if i["truncated"]),
            "latency_ms": {
                "p50": _nearest_rank(latencies, 50),
                "p95": _nearest_rank(latencies, 95),
                "max": max(latencies) if latencies else None,
                "mean": (sum(latencies) / len(latencies)) if latencies else None,
            },
            "tokens": sum(int(i["tokens"]) for i in items),
            "prompt_tokens": sum(int(v) for v in prompt_vals) if prompt_vals else None,
            "completion_tokens": sum(int(v) for v in completion_vals) if completion_vals else None,
            "usage_known_calls": len(prompt_vals),
            "models": sorted({i["model"] for i in items if i["model"]}),
        }
    return {
        "entry_count": len(entries),
        "entries": entries,
        "by_skill": by_skill,
    }


def _connect_readonly(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path).resolve()
    con = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def load_skill_metrics(
    db_path: str | Path,
    *,
    application_id: str | None = None,
    run_version: int | None = None,
) -> dict[str, Any]:
    """从 SQLite 只读查询 step_runs 并聚合 skills 明细（不触碰简历原文）。"""
    clauses: list[str] = []
    params: list[Any] = []
    if application_id:
        clauses.append("application_id = ?")
        params.append(str(application_id))
    if run_version is not None:
        clauses.append("run_version = ?")
        params.append(int(run_version))
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = (
        "SELECT application_id, run_version, node, output_json, created_at "
        f"FROM step_runs{where} ORDER BY created_at, rowid"
    )
    con = _connect_readonly(db_path)
    try:
        rows = [dict(r) for r in con.execute(sql, params).fetchall()]
    finally:
        con.close()
    summary = summarize_skill_metrics(rows)
    summary["filters"] = {
        "application_id": application_id or "",
        "run_version": run_version,
    }
    summary["rows_scanned"] = len(rows)
    return summary


__all__ = [
    "load_skill_metrics",
    "parse_step_skill_entries",
    "summarize_skill_metrics",
]