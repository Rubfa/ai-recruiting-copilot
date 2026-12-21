# -*- coding: utf-8 -*-
"""W3：阶段 1 SLO 只读统计与采样脚本契约测试（确定性，不访问真实 LLM）。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import httpx
import pytest

from scripts import perf_slo_report, run_screening_slo_samples


def _sample(
    i: int,
    *,
    resume: str,
    action: str = "screen",
    outcome: str = "awaiting_hr",
    status: int = 202,
    enqueue_ms: float = 120.0,
    e2e_s: float | None = 46.0,
    timeout: bool = False,
    error: str = "",
    tokens: int = 100,
) -> dict:
    return {
        "sample_id": f"s{i:02d}",
        "resume_key": resume,
        "application_id": f"app-sl-{i:02d}",
        "run_version": 1,
        "action": action,
        "enqueue_http_status": status,
        "enqueue_ms": enqueue_ms,
        "e2e_s": e2e_s,
        "outcome": outcome,
        "timeout": timeout,
        "error": error,
        "tokens": tokens,
        "prompt_tokens": 80,
        "completion_tokens": 20,
    }


def _passing_payload() -> dict:
    samples = []
    e2e_vals = [40.0, 42.0, 44.0, 46.0, 48.0, 50.0, 52.0]
    for i, e2e in enumerate(e2e_vals):
        samples.append(
            _sample(i + 1, resume=f"resume-{i % 3}", enqueue_ms=100.0 + i, e2e_s=e2e)
        )
    samples.append(
        _sample(8, resume="resume-0", outcome="rejected_hard_gate", enqueue_ms=100.0, e2e_s=9.0)
    )
    samples.append(
        _sample(9, resume="resume-1", outcome="failed", enqueue_ms=110.0, e2e_s=12.0, error="LLM_FAILED")
    )
    samples.append(
        _sample(10, resume="resume-2", outcome="timeout", enqueue_ms=120.0, e2e_s=180.0, timeout=True, error="TIMEOUT")
    )
    # 接单动作覆盖：decision_pass / decision_reject
    samples.append(_sample(11, resume="resume-0", action="decision_pass", enqueue_ms=90.0, e2e_s=None))
    samples.append(_sample(12, resume="resume-1", action="decision_pass", enqueue_ms=95.0, e2e_s=None))
    samples.append(_sample(13, resume="resume-2", action="decision_reject", enqueue_ms=85.0, e2e_s=None))
    return {"samples": samples}


def test_percentiles_and_slo_exact_assertions():
    report = perf_slo_report.build_slo_report(
        _passing_payload(), role="post", baseline_p50_s=45.0, baseline_failure_rate=0.2
    )
    assert report["verdict"] == "通过"
    # 7 个有效 e2e：偶数/奇数按平均秩位置；P50=46.0，P95=nearest-rank 52.0
    assert report["e2e"]["count"] == 7
    assert report["e2e"]["p50"] == pytest.approx(46.0)
    assert report["e2e"]["p95"] == pytest.approx(52.0)
    # 硬门槛拒绝不进入 e2e；失败与超时单列且保留在失败率
    s = report["samples"]
    assert s["screen_attempts"] == 10
    assert s["distinct_resumes"] == 3
    assert s["failures"] == 2
    assert s["failure_rate"] == pytest.approx(0.2)
    assert s["hard_gate_excluded_from_e2e"] == 1
    # 接单 202 P95：每动作均 <=1000ms
    assert report["enqueue"]["screen"]["p95"] == pytest.approx(120.0)
    assert report["enqueue"]["decision_pass"]["p95"] == pytest.approx(95.0)
    assert report["enqueue"]["decision_reject"]["p95"] == pytest.approx(85.0)
    assert all(v["pass"] for v in report["checks"].values())
    token = report["tokens"]
    assert token["tokens"] == 10 * 100  # token 汇总只统计 screen 尝试样本
    assert token["prompt_tokens"] == 10 * 80
    assert token["cost_estimate"] is None


def test_slo_failure_rate_regression_over_baseline_fails():
    report = perf_slo_report.build_slo_report(
        _passing_payload(), role="post", baseline_p50_s=45.0, baseline_failure_rate=0.1
    )
    assert report["verdict"] == "未通过"
    assert "failure_rate" in report["checks"]
    assert report["checks"]["failure_rate"]["pass"] is False


def test_slo_insufficient_samples_marked_unverified():
    payload = _passing_payload()
    payload["samples"] = [s for s in payload["samples"] if s["sample_id"] != "s10"]
    report = perf_slo_report.build_slo_report(payload, role="post")
    assert report["verdict"] == "未验收"
    assert any("screen 样本 9 < 10" in r for r in report["insufficiency"])

    tiny = {"samples": [_sample(1, resume="r1")]}
    report2 = perf_slo_report.build_slo_report(tiny, role="baseline")
    assert report2["verdict"] == "未验收"
    assert "缺少接单动作样本" in report2["verdict_reason"]


def test_slo_baseline_role_and_cost_estimate():
    report = perf_slo_report.build_slo_report(
        _passing_payload(),
        role="baseline",
        input_cost_per_1m=2.0,
        output_cost_per_1m=8.0,
    )
    assert report["verdict"] == "基线"
    assert report["tokens"]["cost_estimate"]["total"] == pytest.approx(
        (800 / 1_000_000) * 2.0 + (200 / 1_000_000) * 8.0
    )


def test_slo_report_markdown_contains_required_sections_and_no_raw_pii():
    payload = _passing_payload()
    report = perf_slo_report.build_slo_report(
        payload, role="post", baseline_p50_s=45.0, baseline_failure_rate=0.2
    )
    md = perf_slo_report.render_markdown(report, payload["samples"])
    for token in ("阶段 1 性能 SLO 报告", "接单延迟", "端到端", "Token 与成本", "逐样本明细", "未验收"):
        assert token in md
    assert "简历正文" in md
    assert "resume-0" in md


def test_slo_report_enriches_from_readonly_sqlite(tmp_path: Path):
    db = tmp_path / "slo.sqlite"
    con = sqlite3.connect(db)
    con.executescript(
        """
        CREATE TABLE screening_runs (application_id TEXT, run_version INT, status TEXT);
        CREATE TABLE match_reports (application_id TEXT, run_version INT, total REAL);
        CREATE TABLE step_runs (application_id TEXT, run_version INT, output_json TEXT);
        CREATE TABLE screening_jobs (job_id TEXT);
        INSERT INTO screening_runs VALUES ('app-db-1', 1, 'awaiting_hr');
        INSERT INTO match_reports VALUES ('app-db-1', 1, 57.9);
        INSERT INTO step_runs VALUES ('app-db-1', 1, '{"skills":[{"skill":"resume-extract","tokens":120,"prompt_tokens":100,"completion_tokens":20},{"skill":"match-score","tokens":80,"prompt_tokens":60,"completion_tokens":20}]}');
        INSERT INTO screening_jobs VALUES ('sj-1');
        """
    )
    con.commit()
    con.close()
    payload = {
        "samples": [
            {
                "sample_id": "s-db",
                "resume_key": "rk",
                "application_id": "app-db-1",
                "run_version": 1,
                "action": "screen",
                "enqueue_http_status": 202,
                "enqueue_ms": 10.0,
                "e2e_s": 20.0,
                "outcome": "",
                "tokens": 0,
            }
        ]
    }
    report = perf_slo_report.build_slo_report(payload, db_path=db)
    # DB 补全 outcome/tokens，不读取任何正文列
    report_db = report["db"]
    assert payload["samples"][0]["outcome"] == ""  # 不修改调用方输入
    assert report["e2e"]["count"] == 1
    assert report["samples"]["outcomes"] == {"awaiting_hr": 1}
    assert report["tokens"]["tokens"] == 200
    assert report["tokens"]["prompt_tokens"] == 160
    assert report["tokens"]["completion_tokens"] == 40
    assert report_db["table_counts"]["screening_jobs"] == 1


def test_sampling_script_requires_explicit_cost_flag(tmp_path: Path):
    rc = run_screening_slo_samples.main(["--config", "x.json", "--out", str(tmp_path / "o.json")])
    assert rc == 2
    assert not (tmp_path / "o.json").exists()


def test_sampling_script_records_http_timing_and_terminal_outcome():
    calls = {"post": 0, "get": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            calls["post"] += 1
            return httpx.Response(202, json={"ok": True, "data": {"job_id": "sj-1", "status": "queued"}})
        calls["get"] += 1
        status = "awaiting_hr" if calls["get"] >= 1 else "pending"
        return httpx.Response(
            200,
            json={"ok": True, "data": {"status": status, "job_status": "succeeded"}},
        )

    transport = httpx.MockTransport(handler)
    client = httpx.Client(base_url="http://test", transport=transport)
    config = {
        "base_url": "http://test",
        "timeout_seconds": 5,
        "samples": [
            {
                "sample_id": "s-http",
                "resume_key": "rk-1",
                "application_id": "app-http",
                "action": "screen",
                "job_id": "job-1",
                "resume_doc_id": "doc-1",
            }
        ],
    }
    result = run_screening_slo_samples.run_samples(config, client=client, sleep=lambda _s: None)
    s = result["samples"][0]
    assert s["enqueue_http_status"] == 202
    assert s["enqueue_ms"] is not None and s["enqueue_ms"] >= 0
    assert s["outcome"] == "awaiting_hr"
    assert s["timeout"] is False
    assert s["error"] == ""
    client.close()