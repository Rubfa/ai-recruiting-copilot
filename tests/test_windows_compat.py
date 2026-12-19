"""Windows 工程兼容测试（P0-G5-6）：CP936/GBK 控制台、CRLF 文件与回验偏移、中文+空格路径。

- CP936：子进程 stdout 按 GBK 字节输出，可按 GBK 严格解码、exit 0、无 UnicodeEncodeError/traceback；
- CRLF：`\\r\\n` 文本解析后 quote 回验、char_start/char_end 指向原文且 hash 一致；CLI 文件输入全链路跑通；
- 中文 + 空格路径：CLI 读 JD/简历/数据目录均可跑通。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.services.ingest import parse_text_document
from app.services.matching import verify_evidence

pytestmark = [pytest.mark.m0_contract, pytest.mark.e2e, pytest.mark.integration]

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_RESUME = REPO_ROOT / "tests" / "fixtures" / "golden" / "jd-ai-agent" / "resumes" / "res-jd-ai-agent-01.md"


def _clean_env(encoding: str | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for key in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "PYTHONUTF8", "PYTHONIOENCODING"):
        env.pop(key, None)
    # 显式隔离仓库 .env：Windows 兼容测试固定 Mock 模式、不依赖真实 Redis
    env["LLM_MODE"] = "mock"
    env["LLM_API_KEY"] = ""
    env["LLM_BASE_URL"] = ""
    env["LLM_MODEL"] = ""
    env["REDIS_URL"] = ""
    if encoding is not None:
        env["PYTHONIOENCODING"] = encoding
    return env


def _run_bytes(args: list[str], *, encoding: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        env=_clean_env(encoding),
    )


def _decode_gbk_strict(data: bytes) -> str:
    return data.decode("gbk", errors="strict")


# --------------------------------------------------------------------------- #
# CP936 / GBK 控制台（P0-G5-6）
# --------------------------------------------------------------------------- #


def test_gbk_console_demo_json_runs_and_decodes(tmp_path: Path) -> None:
    data_dir = tmp_path / "gbk 目录"
    proc = _run_bytes(
        ["-m", "app.cli", "demo", "--json", "--use-golden-sample", "--data-dir", str(data_dir)],
        encoding="gbk",
    )
    assert proc.returncode == 0, proc.stderr
    stdout = _decode_gbk_strict(proc.stdout)
    stderr = proc.stderr.decode("gbk", errors="replace")
    assert "Traceback" not in stderr
    assert "UnicodeEncodeError" not in stderr
    payload = json.loads(stdout)
    assert payload["ok"] is True and payload["completed"] is True
    assert payload["mode"] == "mock"
    assert payload["snapshot_hash"]
    assert payload["registry_calls"]
    assert payload["graph"] == "scene1:ScreeningGraph"
    assert payload["checkpoint"]["checkpoint_db"].endswith("checkpoints.sqlite")


def test_gbk_console_demo_human_output_not_garbled(tmp_path: Path) -> None:
    data_dir = tmp_path / "gbk人类"
    proc = _run_bytes(
        ["-m", "app.cli", "demo", "--use-golden-sample", "--data-dir", str(data_dir)],
        encoding="gbk",
    )
    assert proc.returncode == 0, proc.stderr
    stdout = _decode_gbk_strict(proc.stdout)
    stderr = proc.stderr.decode("gbk", errors="replace")
    assert "Traceback" not in stderr
    assert "AI 招聘助手 MVP" in stdout
    assert "mode=mock" in stdout
    assert "snapshot_hash=" in stdout
    assert "registry_calls=" in stdout
    assert "HR 挂起（gate=hr_gate）" in stdout
    assert "状态：completed" in stdout


def test_gbk_console_main_help_runs_without_traceback() -> None:
    proc = _run_bytes(["-m", "app.main", "--help"], encoding="gbk")
    assert proc.returncode == 0, proc.stderr
    stdout = _decode_gbk_strict(proc.stdout)
    stderr = proc.stderr.decode("gbk", errors="replace")
    assert "Traceback" not in stderr
    assert "UnicodeEncodeError" not in stderr
    assert "usage" in stdout
    assert "AI 招聘助手" in stdout


# --------------------------------------------------------------------------- #
# CRLF 文本：解析 + quote 偏移 + 回验（P0-G5-6）
# --------------------------------------------------------------------------- #


def test_crlf_ingest_and_evidence_verify_offsets() -> None:
    crlf_text = (
        "姓名：林澈\r\n"
        "工作经历：5 年 Python 开发经验，负责检索系统。\r\n"
        "技能：Python、LangGraph\r\n"
    )
    doc = parse_text_document(crlf_text, doc_id="crlf-doc-1", kind="resume")
    assert doc.status.value == "parsed"
    assert "\r\n" in doc.markdown  # 解析结果保留原始换行

    # 单行 quote：命中，span 指向原文且切片逐字一致
    span = verify_evidence(doc.markdown, "5 年 Python 开发经验，负责检索系统。", "crlf-doc-1", "experience")
    assert span is not None
    assert doc.markdown[span.char_start : span.char_end] == span.quote == "5 年 Python 开发经验，负责检索系统。"
    assert span.char_start == 12 and span.char_end == 35

    # 跨行 quote：用 \n 规范化空白也能命中，原文字符串含 \r\n 且 offset 精确
    cross = verify_evidence(
        doc.markdown,
        "5 年 Python 开发经验，负责检索系统。\n技能：Python、LangGraph",
        "crlf-doc-1",
        "skills",
    )
    assert cross is not None
    raw = doc.markdown[cross.char_start : cross.char_end]
    assert raw == cross.quote
    assert "\r\n" in raw
    assert cross.char_start == 12 and cross.char_end == 56

    # 原文不存在的 quote 仍然判未命中（CRLF 不能放松回验）
    assert verify_evidence(doc.markdown, "不存在的经历描述", "crlf-doc-1", "experience") is None


def test_crlf_resume_file_full_demo_pipeline(tmp_path: Path) -> None:
    """CRLF 文件 + 中文空格路径作为简历输入，走完整 demo 链路且结果与 LF 基线一致。"""
    chinese_dir = tmp_path / "中文 路径"
    chinese_dir.mkdir(parents=True, exist_ok=True)
    crlf_resume = chinese_dir / "简历 crlf.md"
    raw = GOLDEN_RESUME.read_text(encoding="utf-8")
    crlf_resume.write_bytes(raw.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8"))
    assert crlf_resume.read_bytes().count(b"\r\n") > 10

    base = _run_bytes(["-m", "app.cli", "demo", "--json", "--use-golden-sample", "--data-dir", str(tmp_path / "base")])
    crlf = _run_bytes(
        [
            "-m", "app.cli", "demo", "--json", "--use-golden-sample",
            "--resume", str(crlf_resume),
            "--data-dir", str(chinese_dir / "输出 目录"),
        ]
    )
    assert base.returncode == 0, base.stderr
    assert crlf.returncode == 0, crlf.stderr
    assert b"Traceback" not in crlf.stderr
    p_base = json.loads(base.stdout.decode("utf-8"))
    p_crlf = json.loads(crlf.stdout.decode("utf-8"))
    assert p_crlf["ok"] is True and p_crlf["completed"] is True
    assert p_crlf["match_report"]["total"] == p_base["match_report"]["total"]
    assert p_crlf["match_report"]["score_status"] == "scored"
    assert p_crlf["question_set"]["status"] == "locked"
    assert p_crlf["question_set"]["count"] == p_base["question_set"]["count"]
    assert p_crlf["mode"] == "mock"
