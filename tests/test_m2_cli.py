"""M2 切片 D：CLI `interview` 子命令（非交互 Mock ≥6 轮、human/--json、退出码与错误路径）。"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_m2_interview_service import _seed

pytestmark = [pytest.mark.m2_contract, pytest.mark.e2e]

REPO_ROOT = Path(__file__).resolve().parents[1]


def _run_cli(*args: str) -> subprocess.CompletedProcess:
    # H1：CLI 跟随 LLM_MODE 后，子进程环境必须显式 mock（Windows 下空值环境变量会被丢弃，
    # 否则子进程会从仓库 .env 读到 real 并尝试联网）；Mock 测试不依赖真实 Key/网络。
    env = dict(os.environ)
    env["LLM_MODE"] = "mock"
    env["LLM_API_KEY"] = ""
    env["LLM_BASE_URL"] = ""
    env["LLM_MODEL"] = ""
    return subprocess.run(
        [sys.executable, "-m", "app.cli", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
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


def test_cli_interview_early_end_without_answer_skips_evaluation(tmp_path):
    """CLI 级回归：空 answer + early_end 只收尾，不把结束提示语当答案评分。"""
    asyncio.run(_seed(tmp_path))
    answers_json = json.dumps([{"answer": "", "early_end": True}], ensure_ascii=False)
    proc = _run_cli(
        "interview",
        "--data-dir",
        str(tmp_path),
        "--interview-id",
        "iv-cli-early-empty",
        "--answers-json",
        answers_json,
        "--json",
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    summary = _parse_json_stdout(proc.stdout)
    report = summary["report"]
    assert report["recommendation"] == "待定"
    assert report["score_status"] == "no_scores"
    assert report["average_score"] is None
    assert report["question_scores"] == []
    assert report["turn_count"] == 0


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


def test_cli_interview_hr_reason_contract(tmp_path):
    """F-P0-B：--hr-reason 无默认业务文案；仅通过允许省略，待定/淘汰缺失或空白 exit2 且不落终局。"""
    asyncio.run(_seed(tmp_path))
    con = sqlite3.connect(tmp_path / "recruit.sqlite")
    con.row_factory = sqlite3.Row

    def _state(iid: str) -> tuple[str, object, int]:
        row = con.execute(
            "SELECT status FROM interviews WHERE interview_id=?", (iid,)
        ).fetchone()
        rep = con.execute(
            "SELECT hr_decision FROM interview_reports WHERE interview_id=?", (iid,)
        ).fetchone()
        fb = con.execute(
            "SELECT COUNT(*) AS c FROM decision_feedback WHERE decision_id=?",
            (f"interview:{iid}",),
        ).fetchone()
        return (str(row["status"]) if row else "", rep["hr_decision"] if rep else None, int(fb["c"]))

    # 1) 淘汰缺 --hr-reason：exit 2 HR_REASON_REQUIRED，仍 awaiting_hr、无终局/反馈
    proc = _run_cli(
        "interview", "--data-dir", str(tmp_path), "--interview-id", "iv-cli-elim-noreason",
        "--hr-decision", "淘汰", "--json",
    )
    assert proc.returncode == 2, proc.stderr + proc.stdout
    body = _parse_json_stdout(proc.stdout)
    assert body["ok"] is False and body["exit_code"] == 2
    assert body["error"]["code"] == "HR_REASON_REQUIRED"
    assert body["error"]["retryable"] is False
    assert _state("iv-cli-elim-noreason") == ("awaiting_hr", None, 0)

    # 2) 待定缺 --hr-reason：exit 2，不推进终局
    proc = _run_cli(
        "interview", "--data-dir", str(tmp_path), "--interview-id", "iv-cli-pending-noreason",
        "--hr-decision", "待定", "--json",
    )
    assert proc.returncode == 2, proc.stderr + proc.stdout
    assert _parse_json_stdout(proc.stdout)["error"]["code"] == "HR_REASON_REQUIRED"
    assert _state("iv-cli-pending-noreason") == ("awaiting_hr", None, 0)

    # 3) 待定空白 --hr-reason：exit 2，不推进终局
    proc = _run_cli(
        "interview", "--data-dir", str(tmp_path), "--interview-id", "iv-cli-pending-blank",
        "--hr-decision", "待定", "--hr-reason", "   ", "--json",
    )
    assert proc.returncode == 2, proc.stderr + proc.stdout
    assert _parse_json_stdout(proc.stdout)["error"]["code"] == "HR_REASON_REQUIRED"
    assert _state("iv-cli-pending-blank") == ("awaiting_hr", None, 0)

    # 4) 淘汰带非空理由：exit 0 正常完成并写 decision_feedback
    proc = _run_cli(
        "interview", "--data-dir", str(tmp_path), "--interview-id", "iv-cli-elim-reason",
        "--hr-decision", "淘汰", "--hr-reason", "项目经历与岗位要求不匹配", "--json",
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    body = _parse_json_stdout(proc.stdout)
    assert body["status"] == "completed"
    assert body["hr_decision"]["decision"] == "淘汰"
    status, hr_dec, fb = _state("iv-cli-elim-reason")
    assert (status, hr_dec, fb) == ("completed", "淘汰", 1)
    fb_row = con.execute(
        "SELECT decision, reason_text, operator FROM decision_feedback WHERE decision_id=?",
        ("interview:iv-cli-elim-reason",),
    ).fetchone()
    assert fb_row["decision"] == "淘汰"
    assert fb_row["reason_text"] == "项目经历与岗位要求不匹配"
    assert fb_row["operator"] == "hr"

    # 5) 通过缺省理由：按契约允许，exit 0 正常完成
    proc = _run_cli(
        "interview", "--data-dir", str(tmp_path), "--interview-id", "iv-cli-pass-noreason",
        "--json",
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    body = _parse_json_stdout(proc.stdout)
    assert body["status"] == "completed"
    assert body["hr_decision"]["decision"] == "通过"
    status, hr_dec, fb = _state("iv-cli-pass-noreason")
    assert (status, hr_dec, fb) == ("completed", "通过", 1)
    fb_row = con.execute(
        "SELECT decision, reason_text FROM decision_feedback WHERE decision_id=?",
        ("interview:iv-cli-pass-noreason",),
    ).fetchone()
    assert fb_row["decision"] == "通过"
    assert fb_row["reason_text"] == ""

    con.close()
