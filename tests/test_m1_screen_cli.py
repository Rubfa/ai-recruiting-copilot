"""M1 切片 D：`app.cli screen` 1 JD × 3 简历端到端子进程测试（Mock LLM，离线）。

注意：按用户 2026-12-19 指令，M1 代码交付前不运行测试（仅 compileall / --help 级检查），
本文件为待验收测试资产，供后续评审与验收阶段执行。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.m1_contract, pytest.mark.e2e]

REPO_ROOT = Path(__file__).resolve().parents[1]
JD_PATH = REPO_ROOT / "tests" / "fixtures" / "golden" / "jd-ai-agent" / "jd.json"


def _env() -> dict[str, str]:
    env = dict(os.environ)
    # 显式空值挡住仓库 .env 注入，确保端到端子进程走 Mock + 本地存储 + 本地种子题库
    for key in (
        "LLM_API_KEY",
        "LLM_BASE_URL",
        "LLM_MODEL",
        "MILVUS_URI",
        "MILVUS_COLLECTION",
        "MINIO_ENDPOINT",
        "MINIO_ACCESS_KEY",
        "MINIO_SECRET_KEY",
        "REDIS_URL",
    ):
        env[key] = ""
    env["LLM_MODE"] = "mock"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(REPO_ROOT)
    return env


def _run(*args: str, timeout: float = 180.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "app.cli", *args],
        cwd=str(REPO_ROOT),
        env=_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _parse_json(proc: subprocess.CompletedProcess[str]) -> dict:
    start = proc.stdout.find("{")
    assert start >= 0, f"stdout 无 JSON: {proc.stdout[:500]!r} stderr={proc.stderr[:500]!r}"
    return json.loads(proc.stdout[start:])


def test_screen_cli_json_one_jd_three_resumes(tmp_path: Path) -> None:
    data_dir = tmp_path / "screen-data"
    proc = _run(
        "screen",
        "--jd",
        str(JD_PATH),
        "--data-dir",
        str(data_dir),
        "--decision",
        "通过",
        "--reason",
        "Screen 测试：证据充分",
        "--json",
    )
    assert proc.returncode == 0, f"stdout={proc.stdout[:1000]} stderr={proc.stderr[:1000]}"
    body = _parse_json(proc)
    assert body["ok"] is True
    assert body["mode"] == "mock"
    assert body["graph"] == "scene1:ScreeningGraph"
    assert body["job_id"] == "jd-ai-agent"
    assert body["resume_count"] == 3
    assert len(body["snapshot_hash"]) == 64

    results = body["results"]
    assert len(results) == 3
    by_stem = {Path(r["resume"]).stem: r for r in results}
    assert set(by_stem) == {
        "res-jd-ai-agent-01",
        "res-jd-ai-agent-05",
        "res-jd-ai-agent-09",
    }

    strong = by_stem["res-jd-ai-agent-01"]
    assert strong["status"] == "completed"
    assert strong["decision_applied"] == "通过"
    assert strong["total"] is not None
    assert strong["question_set_id"]
    assert strong["question_count"] >= 10

    medium = by_stem["res-jd-ai-agent-05"]
    assert medium["status"] == "completed"
    assert medium["decision_applied"] == "通过"
    assert medium["question_count"] >= 10

    rejected = by_stem["res-jd-ai-agent-09"]
    assert rejected["status"] == "rejected_hard_gate"
    assert rejected["decision_applied"] is None
    assert rejected["question_set_id"] is None
    assert rejected["question_count"] == 0

    calls = set(body["registry_calls"])
    # registry_calls 来自 registry.call_log，只记录实际调用；三份样本的核心路径固定包含以下 Skill。
    required = {"ingest-parse", "extract-profile", "resume-extract", "match-score", "evidence-audit", "blue-team-review", "question-gen"}
    assert required <= calls
    # 回归保护：repair-evidence 只在回验未命中时触发；本样本未触发则不得伪造调用记录。
    assert "repair-evidence" not in calls
    assert calls == required

    assert (data_dir / "recruit.sqlite").is_file()


def test_screen_cli_negative_quote_triggers_repair_evidence(tmp_path: Path) -> None:
    """P0-08：正常金标样本不触发 repair-evidence；专门负例（伪造引用标记）覆盖真实修复路径。"""
    golden_resume = REPO_ROOT / "tests" / "fixtures" / "golden" / "jd-ai-agent" / "resumes" / "res-jd-ai-agent-01.md"
    negative = tmp_path / "res-negative-quote.md"
    negative.write_text(
        golden_resume.read_text(encoding="utf-8") + "\nMOCK_NEG_QUOTE_CORE\n",
        encoding="utf-8",
    )
    data_dir = tmp_path / "screen-negative-data"
    proc = _run(
        "screen",
        "--jd",
        str(JD_PATH),
        "--resume",
        str(negative),
        "--data-dir",
        str(data_dir),
        "--decision",
        "通过",
        "--reason",
        "Screen 负例：伪造引用触发修复",
        "--json",
    )
    assert proc.returncode == 0, f"stdout={proc.stdout[:1000]} stderr={proc.stderr[:1000]}"
    body = _parse_json(proc)
    assert body["ok"] is True
    assert body["resume_count"] == 1
    calls = set(body["registry_calls"])
    assert "repair-evidence" in calls, f"伪造引用必须触发 repair-evidence，实际={sorted(calls)}"
    result = body["results"][0]
    # 修复上限（evidence.repair_attempts=1）用尽后，核心维 d03 按规则降级为证据不足，不按 0 分计。
    assert result["score_status"] == "insufficient_evidence"
    assert result["decision_applied"] == "通过"
    assert (data_dir / "checkpoints.sqlite").is_file()

    raw = proc.stdout + proc.stderr
    assert "LLM_API_KEY" not in raw
    assert "sk-" not in raw


def test_screen_cli_human_output_key_value_lines(tmp_path: Path) -> None:
    data_dir = tmp_path / "screen-human"
    proc = _run(
        "screen",
        "--jd",
        str(JD_PATH),
        "--data-dir",
        str(data_dir),
        "--decision",
        "通过",
        "--reason",
        "人类可读输出断言",
    )
    assert proc.returncode == 0, f"stdout={proc.stdout[:1000]} stderr={proc.stderr[:1000]}"
    out = proc.stdout
    assert "mode=mock" in out
    assert "snapshot_hash=" in out
    assert "registry_calls=" in out
    assert "graph=scene1:ScreeningGraph" in out
    assert out.count("resume=") == 3
    assert "status=completed" in out
    assert "status=rejected_hard_gate" in out
    assert "ok=True" in out


def test_screen_cli_missing_jd_fails_with_exit_code(tmp_path: Path) -> None:
    proc = _run(
        "screen",
        "--jd",
        str(tmp_path / "no-such-jd.json"),
        "--data-dir",
        str(tmp_path / "d"),
        "--json",
    )
    assert proc.returncode == 1
    body = _parse_json(proc)
    assert body["ok"] is False
    assert body["error"]
