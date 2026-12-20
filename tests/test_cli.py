"""M0 最小可运行入口测试（P0-G5-5）：`python -m app.cli demo`（Mock LLM，无 Key）与 validate-golden。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.m0_contract, pytest.mark.e2e, pytest.mark.integration]

REPO_ROOT = Path(__file__).resolve().parents[1]


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    # 显式隔离仓库 .env：demo 测试必须走 Mock，且不依赖真实 Redis
    env["LLM_MODE"] = "mock"
    env["LLM_API_KEY"] = ""
    env["LLM_BASE_URL"] = ""
    env["LLM_MODEL"] = ""
    env["REDIS_URL"] = ""
    return env


def _run_cli(*args: str, module: str = "app.cli") -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", module, *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_env(),
    )


def test_demo_json_runs_without_api_key(tmp_path: Path) -> None:
    data_dir = tmp_path / "demo data"
    proc = _run_cli("demo", "--json", "--data-dir", str(data_dir))
    assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
    payload = json.loads(proc.stdout)

    assert payload["ok"] is True
    assert payload["completed"] is True
    assert payload["status"] == "completed"
    assert payload["thread_id"] == "screen:demo-app-001:v1"
    assert payload["error"] is None

    # P0-G5-5：可断言标记顶层键齐全且非空（JSON 路径）
    assert payload["mode"] == "mock"
    assert isinstance(payload["snapshot_hash"], str) and len(payload["snapshot_hash"]) == 64
    assert payload["registry_calls"] == [
        "ingest-parse",
        "extract-profile",
        "resume-extract",
        "match-score",
        "evidence-audit",
        "blue-team-review",
        "question-gen",
    ]
    assert payload["graph"] == "scene1:ScreeningGraph"
    assert payload["checkpoint"]["thread_id"] == "screen:demo-app-001:v1"
    assert payload["checkpoint"]["business_db"].endswith("recruit.sqlite")
    assert payload["checkpoint"]["checkpoint_db"].endswith("checkpoints.sqlite")
    assert payload["interrupt"] == {"occurred": True, "gate": "hr_gate", "count": 1}
    assert payload["resume"]["applied"] is True
    assert payload["resume"]["decision"] == "通过"

    # HR 挂起 payload 存在且硬门槛为确定性结果
    assert len(payload["gate_payloads"]) == 1
    gate = payload["gate_payloads"][0]
    assert gate["gate"] == "hr_gate"
    assert gate["hard_gate"] == "passed"
    assert isinstance(gate["total"], (int, float)) and 0 <= gate["total"] <= 120
    assert gate["options"] == ["通过", "待定", "驳回", "淘汰"]
    assert gate["rerun_from_options"] == ["match_draft", "extract_profile"]
    assert len(gate["dimensions"]) == 11

    # MatchReport 分数由确定性代码计算，与挂起时一致
    mr = payload["match_report"]
    assert mr["total"] == gate["total"]
    assert mr["score_status"] == "scored"
    assert mr["hard_gate"]["passed"] is True
    assert len(mr["dimensions"]) == 11

    # 试题锁版且 hash 为 64 位 sha256
    qs = payload["question_set"]
    assert qs["status"] == "locked"
    assert qs["id"] == "qs:demo-app-001:v1"
    assert 5 <= qs["count"] <= 15
    assert len(qs["hash"]) == 64
    for q in qs["questions"]:
        assert q["id"] and q["question"] and q["category"] and q["difficulty"]

    # outbox 通知与两库落盘
    assert payload["notifications"]
    assert payload["outbox_events"]
    business_db = Path(payload["db"]["business"])
    checkpoint_db = Path(payload["db"]["checkpoint"])
    assert business_db.is_file() and business_db.stat().st_size > 0
    assert checkpoint_db.is_file() and checkpoint_db.stat().st_size > 0
    assert business_db.parent == data_dir


def test_demo_human_output_contains_closable_summary(tmp_path: Path) -> None:
    proc = _run_cli("demo", "--data-dir", str(tmp_path / "d"))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = proc.stdout
    assert "AI 招聘助手 MVP" in out
    assert "HR 挂起（gate=hr_gate）" in out
    assert "HR 决策：通过" in out
    assert "最终 MatchReport" in out
    assert "QuestionSet（校验后锁版）" in out
    assert "状态：completed" in out

    # P0-G5-5：human 路径可断言 key=value 行
    lines = {ln.split("=", 1)[0]: ln.split("=", 1)[1] for ln in out.splitlines() if "=" in ln}
    assert "mode=mock" in out
    assert lines["snapshot_hash"] and len(lines["snapshot_hash"]) == 64
    assert lines["registry_calls"] == "ingest-parse, extract-profile, resume-extract, match-score, evidence-audit, blue-team-review, question-gen"
    assert lines["graph"] == "scene1:ScreeningGraph"
    assert lines["checkpoint"].startswith("thread_id=screen:demo-app-001:v1 ")
    assert "checkpoint_db=" in lines["checkpoint"] and "business_db=" in lines["checkpoint"]
    assert lines["interrupt"] == "occurred=True gate=hr_gate count=1"
    assert lines["resume"].startswith("applied=True decision=通过 reason=")


def test_demo_hold_decision_re_gates_and_exits_3(tmp_path: Path) -> None:
    proc = _run_cli("demo", "--json", "--decision", "待定", "--reason", "Demo: 待业务确认", "--data-dir", str(tmp_path / "h"))
    assert proc.returncode == 3, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False
    assert payload["completed"] is False
    assert len(payload["gate_payloads"]) == 2
    assert all(g["gate"] == "hr_gate" for g in payload["gate_payloads"])


def test_demo_eliminate_decision_completes(tmp_path: Path) -> None:
    proc = _run_cli("demo", "--json", "--decision", "淘汰", "--reason", "Demo: 综合不满足", "--data-dir", str(tmp_path / "e"))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True and payload["completed"] is True
    assert payload["question_set"]["id"] is None
    assert payload["match_report"]["total"] is not None
    assert payload["notifications"]


def test_validate_golden_subcommand_via_module_entry() -> None:
    proc = _run_cli("validate-golden", "--strict", "--json", module="app")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["strict"] is True
    assert payload["jd_count"] == 3
    assert payload["resume_count"] == 36


def test_demo_via_app_module_entry(tmp_path: Path) -> None:
    proc = _run_cli("demo", "--json", "--data-dir", str(tmp_path / "m"), module="app")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True and payload["completed"] is True
