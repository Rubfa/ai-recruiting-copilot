#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段 1 真实 SLO 采样驱动（W3，需显式授权开关，默认不自动花钱）。

用法：
  python scripts/run_screening_slo_samples.py \
    --config samples_plan.json --out samples_http.json \
    --i-understand-real-llm-cost

配置文件（不含简历正文/PII）：
{
  "base_url": "http://127.0.0.1:8003",
  "timeout_seconds": 180,
  "samples": [
    {"sample_id": "s01", "resume_key": "<sha256前12位>", "application_id": "app-slo-01",
     "action": "screen", "job_id": "job-1", "resume_doc_id": "doc-1"},
    {"sample_id": "s01-pass", "resume_key": "<sha256前12位>", "application_id": "app-slo-01",
     "action": "decision_pass", "decision": "通过", "reason": "CLI 脱敏理由"}
  ]
}

只记录匿名 sample_id / resume_key / application_id / HTTP 耗时 / 终态 / token（可选）；
不读取 `.env`、不输出简历正文、姓名或文件路径；不自动重试/取消。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx


def run_samples(
    config: dict[str, Any],
    *,
    client: httpx.Client | None = None,
    sleep=time.sleep,
) -> dict[str, Any]:
    base_url = str(config.get("base_url") or "http://127.0.0.1:8003").rstrip("/")
    timeout_s = float(config.get("timeout_seconds") or 180.0)
    rows = config.get("samples") or []
    if not isinstance(rows, list):
        raise ValueError("config.samples 必须是数组")
    own_client = client is None
    cli = client or httpx.Client(base_url=base_url, timeout=30.0)
    out_samples: list[dict[str, Any]] = []
    try:
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            sample = {
                "sample_id": str(raw.get("sample_id") or f"s-{len(out_samples) + 1}"),
                "resume_key": str(raw.get("resume_key") or ""),
                "application_id": str(raw.get("application_id") or ""),
                "run_version": int(raw.get("run_version") or 1),
                "action": str(raw.get("action") or "screen"),
                "enqueue_http_status": None,
                "enqueue_ms": None,
                "e2e_s": None,
                "outcome": "",
                "timeout": False,
                "error": "",
                "tokens": int(raw.get("tokens") or 0) or None,
                "prompt_tokens": int(raw.get("prompt_tokens") or 0) or None,
                "completion_tokens": int(raw.get("completion_tokens") or 0) or None,
            }
            if raw.get("tokens"):
                sample["tokens"] = int(raw["tokens"])
            headers = {"Idempotency-Key": str(raw.get("idempotency_key") or uuid.uuid4().hex)}
            started = time.perf_counter()
            action = sample["action"]
            try:
                if action == "screen":
                    resp = cli.post(
                        "/api/screenings",
                        json={
                            "application_id": sample["application_id"],
                            "job_id": raw["job_id"],
                            "resume_doc_id": raw["resume_doc_id"],
                        },
                        headers=headers,
                    )
                elif action in ("decision_pass", "decision_reject"):
                    resp = cli.post(
                        "/api/decisions",
                        json={
                            "application_id": sample["application_id"],
                            "run_version": sample["run_version"],
                            "decision": raw.get("decision")
                            or ("通过" if action == "decision_pass" else "驳回"),
                            "reason": raw.get("reason") or "SLO 采样",
                        },
                        headers=headers,
                    )
                else:
                    raise ValueError(f"未知 action: {action}")
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                sample["enqueue_ms"] = round(elapsed_ms, 3)
                sample["enqueue_http_status"] = resp.status_code
                if resp.status_code != 202:
                    body = resp.json() if "json" in resp.headers.get("content-type", "") else {}
                    err = (body.get("error") or {}) if isinstance(body, dict) else {}
                    sample["error"] = str(err.get("code") or f"HTTP_{resp.status_code}")
                    out_samples.append(sample)
                    continue
            except Exception as exc:  # noqa: BLE001 - 保留失败样本，不伪造成功
                sample["enqueue_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
                sample["error"] = f"REQUEST_ERROR:{type(exc).__name__}"
                out_samples.append(sample)
                continue

            # 轮询详情到终态（screen 需等待 awaiting_hr 投影；decision 也等任务收口）
            deadline = time.perf_counter() + timeout_s
            last_status = ""
            job_done = False
            while time.perf_counter() <= deadline:
                try:
                    detail = cli.get(
                        f"/api/screenings/{sample['application_id']}",
                        params={"run_version": sample["run_version"]},
                    )
                except Exception:  # noqa: BLE001
                    detail = None
                if detail is not None and detail.status_code == 200:
                    data = detail.json().get("data") or {}
                    last_status = str(data.get("status") or "")
                    job_status = str(data.get("job_status") or "")
                    job_done = job_status in ("succeeded", "failed", "cancelled")
                    if action != "screen" and job_done:
                        sample["outcome"] = last_status or job_status
                        sample["e2e_s"] = round(time.perf_counter() - started, 3)
                        break
                    if action == "screen" and (
                        last_status
                        in (
                            "awaiting_hr",
                            "rejected_hard_gate",
                            "needs_manual_education",
                            "completed",
                            "error",
                        )
                        and (job_done or last_status != "pending")
                    ):
                        sample["outcome"] = last_status
                        sample["e2e_s"] = round(time.perf_counter() - started, 3)
                        sample["job_status"] = job_status
                        break
                sleep(1.5)
            else:
                sample["timeout"] = True
                sample["outcome"] = last_status or "timeout"
                sample["error"] = sample["error"] or "TIMEOUT"
                if not sample["e2e_s"]:
                    sample["e2e_s"] = round(time.perf_counter() - started, 3)
            out_samples.append(sample)
    finally:
        if own_client:
            cli.close()
    return {"samples": out_samples}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="真实 SLO 采样驱动（需显式授权）")
    parser.add_argument("--config", required=True, help="采样配置 JSON（不含 PII）")
    parser.add_argument("--out", required=True, help="落盘 HTTP 计时 JSON")
    parser.add_argument(
        "--i-understand-real-llm-cost",
        action="store_true",
        help="显式确认会产生真实 LLM 费用；未提供时直接拒绝执行",
    )
    args = parser.parse_args(argv)
    if not args.i_understand_real_llm_cost:
        sys.stderr.write(
            "拒绝执行：真实采样会产生 LLM 费用；请由授权人显式传入 --i-understand-real-llm-cost\n"
        )
        return 2
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    result = run_samples(config)
    Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"WROTE {args.out} samples={len(result.get('samples') or [])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())