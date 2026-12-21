#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段 1 性能 SLO 只读汇总（W3）。

口径：
- 接单延迟：`POST /api/screenings` 与 `POST /api/decisions`（通过/驳回）返回 202 的
  HTTP elapsed ms；目标 P95 <= 1000ms。
- 端到端：从 job 入队到 `awaiting_hr` 投影就绪的耗时；硬门槛拒绝/待人工补学历/失败/
  超时不进入分位，单独列计数；目标 P50 <= min(80s, 基线 P50 * 1.10)（未给基线时按 80s）。
- 失败率：失败/超时数 / 全部 `screen` 尝试数；失败/超时保留样本，不剔除。
- 样本量：真实筛选 >=10 次且覆盖 >=3 份不同简历；接单动作 screen/decision_pass/
  decision_reject 均需有样本；不满足时结论固定为「未验收」。
- 面试样本另列：>=3 场 / >=10 轮，目标回答→下一句 P50<=8s、P95<=15s（未达标如实写）。
- token/成本：样本 JSON 中显式记录，或由 `--db` 只读从隔离库补全；不读取简历正文。

本脚本不访问网络、不写数据库、不输出姓名/路径/API Key。产物为脱敏 Markdown 报告。
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping

SCREEN_ACTIONS = ("screen", "decision_pass", "decision_reject")
ENQUEUE_P95_TARGET_MS = 1000.0
E2E_P50_CAP_S = 80.0
E2E_BASELINE_REGRESSION = 1.10
INTERVIEW_P50_TARGET_MS = 8000.0
INTERVIEW_P95_TARGET_MS = 15000.0
MIN_SCREEN_SAMPLES = 10
MIN_SCREEN_RESUMES = 3
MIN_INTERVIEWS = 3
MIN_INTERVIEW_TURNS = 10


def nearest_rank(values: Iterable[float], pct: float) -> float | None:
    """nearest-rank 百分位（与 app.services.metrics 口径一致）。"""
    vals = sorted(float(v) for v in values)
    if not vals:
        return None
    rank = max(1, min(len(vals), math.ceil((float(pct) / 100.0) * len(vals))))
    return vals[rank - 1]


def average_rank(values: Iterable[float], pct: float) -> float | None:
    """线性平均百分位（中位数在偶数样本时取中间两数均值，便于人工核对）。"""
    vals = sorted(float(v) for v in values)
    if not vals:
        return None
    if len(vals) == 1:
        return vals[0]
    pos = (float(pct) / 100.0) * (len(vals) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return vals[lo]
    return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)


def percentile_block(values: Iterable[float]) -> dict[str, Any]:
    vals = [float(v) for v in values]
    return {
        "count": len(vals),
        "p50": average_rank(vals, 50),
        "p95": nearest_rank(vals, 95),
        "min": min(vals) if vals else None,
        "max": max(vals) if vals else None,
    }


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _int(v: Any) -> int:
    if isinstance(v, bool):
        return 0
    if isinstance(v, (int, float)) and math.isfinite(float(v)):
        return int(v)
    return 0


def _outcome(sample: Mapping[str, Any]) -> str:
    if sample.get("timeout"):
        return "timeout"
    if str(sample.get("error") or "").strip():
        return "failed"
    return str(sample.get("outcome") or sample.get("status") or "").strip() or "unknown"


def _enrich_from_db(sample: dict[str, Any], con: sqlite3.Connection) -> None:
    """只用隔离库补全非 PII 字段；查不到保持原值，不编造。"""
    app = str(sample.get("application_id") or "")
    ver = _int(sample.get("run_version") or 1) or 1
    if not app:
        return
    sample.setdefault("db_available", True)
    try:
        row = con.execute(
            "SELECT status FROM screening_runs WHERE application_id=? AND run_version=?",
            (app, ver),
        ).fetchone()
        if row is not None:
            sample["db_run_status"] = str(row[0])
            if not str(sample.get("outcome") or sample.get("status") or "").strip():
                sample["outcome"] = str(row[0])
        row = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(total), 0) FROM match_reports "
            "WHERE application_id=? AND run_version=?",
            (app, ver),
        ).fetchone()
        if row is not None:
            sample["db_report_rows"] = int(row[0])
            sample["db_report_total"] = float(row[1] or 0.0)
        tok = 0
        prompt_tok = 0
        completion_tok = 0
        for out_json, in con.execute(
            "SELECT output_json FROM step_runs WHERE application_id=? AND run_version=?",
            (app, ver),
        ).fetchall():
            try:
                parsed = json.loads(out_json or "{}")
            except (TypeError, ValueError):
                continue
            for item in parsed.get("skills") or []:
                if not isinstance(item, dict):
                    continue
                tok += _int(item.get("tokens"))
                prompt_tok += _int(item.get("prompt_tokens"))
                completion_tok += _int(item.get("completion_tokens"))
        if tok and not _int(sample.get("tokens")):
            sample["tokens"] = tok
        if prompt_tok and not _int(sample.get("prompt_tokens")):
            sample["prompt_tokens"] = prompt_tok
        if completion_tok and not _int(sample.get("completion_tokens")):
            sample["completion_tokens"] = completion_tok
    except sqlite3.Error:
        sample["db_available"] = False


def build_slo_report(
    payload: Mapping[str, Any],
    *,
    role: str = "post",
    baseline_p50_s: float | None = None,
    baseline_failure_rate: float | None = None,
    input_cost_per_1m: float | None = None,
    output_cost_per_1m: float | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """根据落盘 HTTP 样本 JSON（可选隔离库）生成可审计 SLO 报告字典。"""
    raw_samples = payload.get("samples")
    samples: list[dict[str, Any]] = [
        dict(s) for s in raw_samples if isinstance(s, Mapping)
    ] if isinstance(raw_samples, list) else []

    db_summary: dict[str, Any] | None = None
    if db_path:
        db_file = Path(db_path).resolve()
        if db_file.is_file():
            con = sqlite3.connect(f"{db_file.as_uri()}?mode=ro", uri=True)
            try:
                for s in samples:
                    _enrich_from_db(s, con)
                counts: dict[str, int] = {}
                for table in ("screening_jobs", "screening_runs", "step_runs", "match_reports"):
                    try:
                        counts[table] = int(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                    except sqlite3.Error:
                        counts[table] = -1
                db_summary = {"path_name": db_file.name, "table_counts": counts}
            finally:
                con.close()
        else:
            db_summary = {"path_name": db_file.name, "missing": True}

    # 1) 接单延迟（202 才计入；失败/超时保留在 failures 中）
    enqueue_ms: dict[str, list[float]] = {a: [] for a in SCREEN_ACTIONS}
    invalid_enqueue = 0
    for s in samples:
        action = str(s.get("action") or "screen").strip()
        if action not in enqueue_ms:
            action = "screen"
        status = s.get("enqueue_http_status")
        ms = s.get("enqueue_ms")
        if status == 202 and _is_number(ms):
            enqueue_ms[action].append(float(ms))
        elif _is_number(ms) or status is not None:
            invalid_enqueue += 1
    enqueue_stats = {a: percentile_block(v) for a, v in enqueue_ms.items()}

    screen_samples = [
        s for s in samples if str(s.get("action") or "screen").strip() == "screen"
    ]
    outcomes: dict[str, int] = {}
    for s in screen_samples:
        out = _outcome(s)
        outcomes[out] = outcomes.get(out, 0) + 1

    failures = [s for s in screen_samples if _outcome(s) in ("failed", "timeout")]
    total_screen = len(screen_samples)
    failure_rate = (len(failures) / total_screen) if total_screen else None

    # 2) 端到端分位：仅 awaiting_hr 且无 timeout/error，其余单列
    e2e_valid: list[float] = []
    e2e_excluded: dict[str, int] = {}
    for s in screen_samples:
        out = _outcome(s)
        if out == "awaiting_hr" and _is_number(s.get("e2e_s")):
            e2e_valid.append(float(s["e2e_s"]))
        else:
            e2e_excluded[out] = e2e_excluded.get(out, 0) + 1
    e2e_stats = percentile_block(e2e_valid)

    if baseline_p50_s is not None and baseline_p50_s > 0:
        e2e_target = min(E2E_P50_CAP_S, float(baseline_p50_s) * E2E_BASELINE_REGRESSION)
    else:
        e2e_target = E2E_P50_CAP_S

    # 3) 样本充分性
    resume_keys = {
        str(s.get("resume_key") or "").strip()
        for s in screen_samples
        if str(s.get("resume_key") or "").strip()
    }
    missing_actions = [a for a in SCREEN_ACTIONS if enqueue_stats[a]["count"] == 0]
    insufficiency: list[str] = []
    if total_screen < MIN_SCREEN_SAMPLES:
        insufficiency.append(f"screen 样本 {total_screen} < {MIN_SCREEN_SAMPLES}")
    if len(resume_keys) < MIN_SCREEN_RESUMES:
        insufficiency.append(f"不同简历 {len(resume_keys)} < {MIN_SCREEN_RESUMES}")
    if missing_actions:
        insufficiency.append("缺少接单动作样本: " + ",".join(missing_actions))
    if not e2e_valid:
        insufficiency.append("无 awaiting_hr 端到端有效样本")

    # 4) 判定
    checks: dict[str, Any] = {}
    for a in SCREEN_ACTIONS:
        p95 = enqueue_stats[a]["p95"]
        checks[f"{a}_enqueue_p95_ms"] = {
            "value": p95,
            "target": ENQUEUE_P95_TARGET_MS,
            "pass": bool(p95 is not None and p95 <= ENQUEUE_P95_TARGET_MS),
        }
    checks["e2e_p50_s"] = {
        "value": e2e_stats["p50"],
        "target": e2e_target,
        "cap": E2E_P50_CAP_S,
        "baseline_p50_s": baseline_p50_s,
        "pass": bool(e2e_stats["p50"] is not None and e2e_stats["p50"] <= e2e_target),
    }
    if failure_rate is not None:
        fr_ok = None
        if baseline_failure_rate is not None:
            fr_ok = failure_rate <= float(baseline_failure_rate) + 1e-9
        checks["failure_rate"] = {
            "value": failure_rate,
            "baseline": baseline_failure_rate,
            "pass": fr_ok,
        }

    if role == "baseline":
        verdict = "基线" if not insufficiency else "未验收"
        verdict_reason = "W3-pre 基线采样（不作为达标签收）" if not insufficiency else "；".join(insufficiency)
    elif insufficiency:
        verdict = "未验收"
        verdict_reason = "；".join(insufficiency)
    else:
        failed_checks = [
            k for k, v in checks.items() if v.get("pass") is False
        ]
        if failed_checks:
            verdict = "未通过"
            verdict_reason = "未达标: " + ",".join(failed_checks)
        else:
            verdict = "通过"
            verdict_reason = "接单 P95、端到端 P50 与失败率均达标"

    token_summary = {
        "tokens": sum(_int(s.get("tokens")) for s in screen_samples),
        "prompt_tokens": sum(_int(s.get("prompt_tokens")) for s in screen_samples),
        "completion_tokens": sum(_int(s.get("completion_tokens")) for s in screen_samples),
        "samples_with_tokens": sum(1 for s in screen_samples if _int(s.get("tokens")) > 0),
        "cost_estimate": None,
    }
    if input_cost_per_1m is not None or output_cost_per_1m is not None:
        in_cost = (token_summary["prompt_tokens"] / 1_000_000.0) * float(input_cost_per_1m or 0.0)
        out_cost = (token_summary["completion_tokens"] / 1_000_000.0) * float(output_cost_per_1m or 0.0)
        token_summary["cost_estimate"] = {
            "currency": "CNY",
            "input_cost_per_1m": input_cost_per_1m,
            "output_cost_per_1m": output_cost_per_1m,
            "total": round(in_cost + out_cost, 6),
        }

    # 5) 面试样本另列（可选）
    interview_samples = payload.get("interviews")
    interview_rows = [dict(x) for x in interview_samples if isinstance(x, Mapping)] if isinstance(interview_samples, list) else []
    turns_lat: list[float] = []
    turn_count = 0
    for itv in interview_rows:
        turns = itv.get("turns")
        if isinstance(turns, list):
            for t in turns:
                if not isinstance(t, Mapping):
                    continue
                if t.get("latency_ms") is not None and _is_number(t.get("latency_ms")):
                    turns_lat.append(float(t["latency_ms"]))
                    turn_count += 1
        if _is_number(itv.get("reply_latency_ms")):
            turns_lat.append(float(itv["reply_latency_ms"]))
            turn_count += 1
    itv_stats = percentile_block(turns_lat)
    interview_insufficiency: list[str] = []
    if len(interview_rows) < MIN_INTERVIEWS:
        interview_insufficiency.append(f"面试场次 {len(interview_rows)} < {MIN_INTERVIEWS}")
    if turn_count < MIN_INTERVIEW_TURNS:
        interview_insufficiency.append(f"面试轮次 {turn_count} < {MIN_INTERVIEW_TURNS}")
    interview_verdict = (
        "未验收"
        if interview_insufficiency
        else (
            "通过"
            if itv_stats["p50"] is not None
            and itv_stats["p50"] <= INTERVIEW_P50_TARGET_MS
            and itv_stats["p95"] is not None
            and itv_stats["p95"] <= INTERVIEW_P95_TARGET_MS
            else "未通过"
        )
    )
    interview_summary = {
        "interviews": len(interview_rows),
        "turns": turn_count,
        "reply_latency_ms": itv_stats,
        "targets": {
            "p50_ms": INTERVIEW_P50_TARGET_MS,
            "p95_ms": INTERVIEW_P95_TARGET_MS,
        },
        "insufficiency": interview_insufficiency,
        "verdict": interview_verdict,
    }

    return {
        "role": role,
        "verdict": verdict,
        "verdict_reason": verdict_reason,
        "insufficiency": insufficiency,
        "targets": {
            "enqueue_p95_ms": ENQUEUE_P95_TARGET_MS,
            "e2e_p50_s": e2e_target,
            "e2e_p50_cap_s": E2E_P50_CAP_S,
            "e2e_baseline_regression": E2E_BASELINE_REGRESSION,
            "min_screen_samples": MIN_SCREEN_SAMPLES,
            "min_screen_resumes": MIN_SCREEN_RESUMES,
        },
        "samples": {
            "screen_attempts": total_screen,
            "distinct_resumes": len(resume_keys),
            "outcomes": outcomes,
            "failures": len(failures),
            "failure_rate": failure_rate,
            "hard_gate_excluded_from_e2e": int(outcomes.get("rejected_hard_gate", 0)),
            "e2e_excluded": e2e_excluded,
            "invalid_enqueue": invalid_enqueue,
        },
        "enqueue": enqueue_stats,
        "e2e": e2e_stats,
        "checks": checks,
        "tokens": token_summary,
        "interviews": interview_summary,
        "db": db_summary,
    }


def render_markdown(report: Mapping[str, Any], samples: Iterable[Mapping[str, Any]] = ()) -> str:
    """生成脱敏 Markdown 报告（仅统计与匿名 sample_id，不含简历正文/路径/Key）。"""
    role_label = "W3-pre 基线" if report.get("role") == "baseline" else "W3-post 结果"
    lines: list[str] = []
    lines.append("# 阶段 1 性能 SLO 报告（脱敏）")
    lines.append("")
    lines.append(f"- 角色：{role_label}")
    lines.append(f"- 结论：**{report.get('verdict')}** — {report.get('verdict_reason')}")
    lines.append("")
    lines.append("## 目标口径")
    t = report.get("targets") or {}
    lines.append(
        f"- 接单 202 P95 ≤ {t.get('enqueue_p95_ms')}ms；"
        f"端到端 P50 ≤ {t.get('e2e_p50_s')}s（上限 {t.get('e2e_p50_cap_s')}s，"
        f"基线+{(t.get('e2e_baseline_regression', 1.1)-1)*100:.0f}%）；"
        f"失败率不高于基线"
    )
    lines.append(
        f"- 样本门槛：≥{t.get('min_screen_samples')} 次真实筛选、≥{t.get('min_screen_resumes')} 份不同简历；"
        "硬门槛拒绝不进入端到端分位；失败/超时保留并单列"
    )
    lines.append("")
    lines.append("## 样本概览")
    s = report.get("samples") or {}
    lines.append("| 指标 | 值 |")
    lines.append("| --- | --- |")
    lines.append(f"| screen 尝试数 | {s.get('screen_attempts')} |")
    lines.append(f"| 不同简历（resume_key 去重） | {s.get('distinct_resumes')} |")
    lines.append(f"| 失败/超时数 | {s.get('failures')} |")
    fr = s.get("failure_rate")
    lines.append(f"| 失败率 | {'%.2f%%' % (fr*100) if fr is not None else '无样本'} |")
    lines.append(f"| 硬门槛拒绝（不入 e2e 分位） | {s.get('hard_gate_excluded_from_e2e')} |")
    lines.append(f"| 各结果计数 | {json.dumps(s.get('outcomes') or {}, ensure_ascii=False, sort_keys=True)} |")
    lines.append("")
    lines.append("## 接单延迟（HTTP 202）")
    lines.append("| 动作 | n | P50(ms) | P95(ms) | min | max |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for action in SCREEN_ACTIONS:
        block = (report.get("enqueue") or {}).get(action) or {}
        lines.append(
            f"| {action} | {block.get('count', 0)} | {_fmt(block.get('p50'))} | "
            f"{_fmt(block.get('p95'))} | {_fmt(block.get('min'))} | {_fmt(block.get('max'))} |"
        )
    lines.append("")
    lines.append("## 端到端（awaiting_hr 投影就绪，秒）")
    e2e = report.get("e2e") or {}
    lines.append("| n | P50 | P95 | min | max |")
    lines.append("| --- | --- | --- | --- | --- |")
    lines.append(
        f"| {e2e.get('count', 0)} | {_fmt(e2e.get('p50'), 2)} | {_fmt(e2e.get('p95'), 2)} | "
        f"{_fmt(e2e.get('min'), 2)} | {_fmt(e2e.get('max'), 2)} |"
    )
    lines.append("")
    tok = report.get("tokens") or {}
    lines.append("## Token 与成本")
    lines.append("| 项目 | 值 |")
    lines.append("| --- | --- |")
    lines.append(f"| tokens 合计 | {tok.get('tokens')} |")
    lines.append(f"| prompt tokens | {tok.get('prompt_tokens')} |")
    lines.append(f"| completion tokens | {tok.get('completion_tokens')} |")
    lines.append(f"| 带 token 样本数 | {tok.get('samples_with_tokens')} |")
    lines.append(f"| 成本估算 | {json.dumps(tok.get('cost_estimate'), ensure_ascii=False) if tok.get('cost_estimate') else '未提供单价，未计算'} |")
    lines.append("")
    itv = report.get("interviews") or {}
    lines.append("## 面试样本（另列）")
    lines.append(
        f"- 结论：**{itv.get('verdict')}**；场次={itv.get('interviews')}，轮次={itv.get('turns')}；"
        f"回答→下一句 P50={_fmt((itv.get('reply_latency_ms') or {}).get('p50'), 1)}ms，"
        f"P95={_fmt((itv.get('reply_latency_ms') or {}).get('p95'), 1)}ms"
    )
    if itv.get("insufficiency"):
        lines.append("- 未验收原因：" + "；".join(itv["insufficiency"]))
    lines.append("")
    lines.append("## 逐样本明细（脱敏）")
    lines.append("| sample | 动作 | 简历key | HTTP | 接单ms | e2e_s | 结果 | 失败 | tokens |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for s in samples:
        if not isinstance(s, Mapping):
            continue
        resume_key = str(s.get("resume_key") or "")
        resume_key = resume_key[:10] if resume_key else "—"
        lines.append(
            f"| {s.get('sample_id', '—')} | {s.get('action', 'screen')} | {resume_key} | "
            f"{s.get('enqueue_http_status', '—')} | {_fmt(s.get('enqueue_ms'), 1)} | "
            f"{_fmt(s.get('e2e_s'), 2)} | {_outcome(s)} | "
            f"{'是' if _outcome(s) in ('failed', 'timeout') else '否'} | {_int(s.get('tokens'))} |"
        )
    lines.append("")
    lines.append("## 未验收/边界")
    lines.append("- 本报告仅汇总落盘数据；未执行的场景（真实 `.env` 失败任务重试、LLM 调用进行中取消、多 worker 并发等）按各证据文档口径保持未验收。")
    lines.append("- 真实简历正文、路径、原始文件名与 `.env` 不进入本报告；样本以匿名 `resume_key` 标识。")
    lines.append("")
    return "\n".join(lines)


def _fmt(v: Any, digits: int = 1) -> str:
    if _is_number(v):
        return f"{float(v):.{digits}f}"
    return "—"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="阶段 1 性能 SLO 只读汇总")
    parser.add_argument("--input", required=True, help="落盘 HTTP 计时样本 JSON")
    parser.add_argument("--db", default=None, help="可选：隔离环境业务 SQLite（只读）")
    parser.add_argument("--out", default=None, help="可选：输出 Markdown 路径")
    parser.add_argument("--json-out", default=None, help="可选：输出 JSON 汇总路径")
    parser.add_argument("--role", choices=("baseline", "post"), default="post")
    parser.add_argument("--baseline-p50", type=float, default=None, help="W3-pre 基线 P50（秒）")
    parser.add_argument("--baseline-failure-rate", type=float, default=None, help="W3-pre 基线失败率（0..1）")
    parser.add_argument("--input-cost-per-1m", type=float, default=None)
    parser.add_argument("--output-cost-per-1m", type=float, default=None)
    args = parser.parse_args(argv)

    payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    report = build_slo_report(
        payload,
        role=args.role,
        baseline_p50_s=args.baseline_p50,
        baseline_failure_rate=args.baseline_failure_rate,
        input_cost_per_1m=args.input_cost_per_1m,
        output_cost_per_1m=args.output_cost_per_1m,
        db_path=args.db,
    )
    md = render_markdown(report, payload.get("samples") or [])
    if args.out:
        Path(args.out).write_text(md, encoding="utf-8")
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.out and not args.json_out:
        sys.stdout.write(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())