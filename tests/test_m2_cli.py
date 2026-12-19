"""M2 切片 D：CLI `interview` 子命令（非交互 Mock ≥6 轮、human/--json、退出码与错误路径）。"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_m2_interview_service import _seed

pytestmark = [pytest.mark.m2_contract, pytest.mark.e2e]

REPO_ROOT = Path(__file__).resolve().parents[1]


def _run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "app.cli", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )


def _parse_json_stdout(stdout: str) -> dict:
    # 允许 stdout 前面有少量日志行：取最后一个 JSON 对象
    start = stdout.find("{")
    assert start >= 0, stdout
    return json.loads(stdout[start:])


def test_cli_interview_json_and_human(tmp_path):
    asyncio.run(_seed(tmp_path))
    # --json：非交互跑完 ≥6 轮，产出终评报告
    proc = _run_cli("interview", "--data-dir", str(tmp_path), "--json")
    assert proc.returncode == 0, proc.stderr + proc.stdout
    summary = _parse_json_stdout(proc.stdout)
    assert summary["ok"] is True
    assert summary["exit_code"] == 0
    assert summary["status"] == "completed"
    assert summary["turn_count"] >= 6
    assert len(summary["rounds"]) == summary["turn_count"]
    assert summary["rounds"][-1]["action"] == "end_interview"
    assert summary["persona_snapshot"]["persona_id"] == "friendly_hr"
    assert len(summary["persona_snapshot"]["prompt_hash"]) == 64
    assert summary["hr_decision"]["decision"] == "通过"
    assert summary["hr_decision"]["final"] is True
    report = summary["report"]
    assert report["interview_id"] == summary["interview_id"]
    assert report["recommendation"] in ("强烈推荐", "推荐", "待定", "不推荐")
    assert report["persona_snapshot"]["prompt_hash"] == summary["persona_snapshot"]["prompt_hash"]
    assert "dimension_scores" in report and "question_scores" in report
    assert "unexamined_items" in report
    assert summary["report_summary"]["recommendation"] == report["recommendation"]
    # 落库可查：interviews / interview_messages / interview_reports / step_runs
    con = sqlite3.connect(tmp_path / "recruit.sqlite")
    con.row_factory = sqlite3.Row
    iid = summary["interview_id"]
    assert con.execute("SELECT status FROM interviews WHERE interview_id=?", (iid,)).fetchone()["status"] == "completed"
    assert con.execute("SELECT COUNT(*) AS c FROM interview_messages WHERE interview_id=?", (iid,)).fetchone()["c"] >= 12
    assert con.execute("SELECT hr_decision FROM interview_reports WHERE interview_id=?", (iid,)).fetchone()["hr_decision"] == "通过"
    assert con.execute("SELECT COUNT(*) AS c FROM step_runs WHERE interview_id=?", (iid,)).fetchone()["c"] >= 12
    con.close()

    # human 输出：轮次、追问/动作、报告摘要、persona 快照
    proc2 = _run_cli(
        "interview",
        "--data-dir",
        str(tmp_path),
        "--interview-id",
        "iv-cli-human",
        "--persona",
        "strict_tech_director",
    )
    assert proc2.returncode == 0, proc2.stderr + proc2.stdout
    out = proc2.stdout
    assert "iv-cli-human" in out
    assert "strict_tech_director" in out or "严厉技术总监" in out
    assert "轮" in out
    assert "通过" in out
    assert "报告" in out or "推荐" in out
    assert "prompt_hash" in out or "persona" in out.lower()


def test_cli_interview_error_paths_and_exit_codes(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    # 未锁题单（空库）→ 输入错误 exit 2 + 结构化错误
    proc = _run_cli("interview", "--data-dir", str(empty), "--json")
    assert proc.returncode == 2, proc.stderr + proc.stdout
    body = _parse_json_stdout(proc.stdout)
    assert body["ok"] is False and body["exit_code"] == 2
    assert body["error"]["code"] == "QUESTION_SET_NOT_LOCKED"
    assert body["error"]["retryable"] is False

    asyncio.run(_seed(tmp_path))

    # 未知角色 → exit 2 UNKNOWN_PERSONA
    proc = _run_cli(
        "interview", "--data-dir", str(tmp_path), "--persona", "robot", "--json"
    )
    assert proc.returncode == 2, proc.stderr + proc.stdout
    body = _parse_json_stdout(proc.stdout)
    assert body["error"]["code"] == "UNKNOWN_PERSONA"

    # 题单不存在 → exit 2 QUESTION_SET_NOT_FOUND
    proc = _run_cli(
        "interview",
        "--data-dir",
        str(tmp_path),
        "--question-set-id",
        "qs-nope",
        "--json",
    )
    assert proc.returncode == 2
    assert _parse_json_stdout(proc.stdout)["error"]["code"] == "QUESTION_SET_NOT_FOUND"

    # 淘汰缺理由 → exit 2 HR_REASON_REQUIRED，不结束
    proc = _run_cli(
        "interview",
        "--data-dir",
        str(tmp_path),
        "--interview-id",
        "iv-cli-badreason",
        "--hr-decision",
        "淘汰",
        "--hr-reason",
        "   ",
        "--json",
    )
    assert proc.returncode == 2, proc.stderr + proc.stdout
    assert _parse_json_stdout(proc.stdout)["error"]["code"] == "HR_REASON_REQUIRED"

    # HR 待定 → 不终局 exit 4，仍 awaiting_hr
    proc = _run_cli(
        "interview",
        "--data-dir",
        str(tmp_path),
        "--interview-id",
        "iv-cli-pending",
        "--hr-decision",
        "待定",
        "--hr-reason",
        "再等等",
        "--json",
    )
    assert proc.returncode == 4, proc.stderr + proc.stdout
    body = _parse_json_stdout(proc.stdout)
    assert body["exit_code"] == 4
    assert body["status"] == "awaiting_hr"
    assert body["hr_decision"]["decision"] == "待定"
    con = sqlite3.connect(tmp_path / "recruit.sqlite")
    con.row_factory = sqlite3.Row
    assert con.execute(
        "SELECT status FROM interviews WHERE interview_id=?", ("iv-cli-pending",)
    ).fetchone()["status"] == "awaiting_hr"
    con.close()
