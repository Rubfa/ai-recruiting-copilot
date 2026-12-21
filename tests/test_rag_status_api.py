"""task-16：RAG 降级事实在产品入口（health / 报告 / 题集 / 导出）可观察的接口测试。

覆盖 D-RAG-03 的产品入口透传：
- GET /api/health 返回 ``data.rag`` 降级事实且不触发真实模型加载；
- 筛选流程完成后，筛选视图、``/report``、``/question-sets/{id}`` 与 Markdown 导出
  都携带 ``rag_status``（默认 Mock + 无 Milvus/BGE 环境 → 显式降级双 hash）。
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.core.settings import load_settings
from app.domain.enums import LLMMode
from app.providers.llm import MockProvider
from app.services.knowledge import HASH_BACKEND, reset_last_rag_status
from app.skills import build_registry

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden" / "jd-ai-agent"
JD_JSON = GOLDEN / "jd.json"


def _resume(name: str) -> bytes:
    return (GOLDEN / "resumes" / name).read_bytes()


@pytest.fixture
def env(tmp_path):
    base = load_settings()
    db_path = tmp_path / "recruit.sqlite"
    settings = replace(
        base,
        llm_mode=LLMMode.MOCK,
        database_url=f"sqlite+aiosqlite:///{db_path}",
        checkpoint_db_path=str(tmp_path / "checkpoints.sqlite"),
        local_object_dir=str(tmp_path / "objects"),
        redis_url=None,
        minio_endpoint=None,
        minio_access_key=None,
        minio_secret_key=None,
        milvus_uri=None,
    )
    reset_last_rag_status()
    application = create_app(settings, provider=MockProvider(), registry=build_registry())
    with TestClient(application) as client:
        yield client
    reset_last_rag_status()


def _assert_hash_degraded(rag: dict, *, context: str) -> None:
    assert isinstance(rag, dict) and rag, f"{context}: rag_status 不能为空"
    assert rag.get("degraded") is True, f"{context}: 应显式标记 degraded"
    assert rag.get("embedding_backend") == HASH_BACKEND, f"{context}: embedding_backend 应为 hash"
    assert rag.get("reranker_backend") == HASH_BACKEND, f"{context}: reranker_backend 应为 hash"
    reason = str(rag.get("degraded_reason") or rag.get("fallback_reason") or "")
    assert reason, f"{context}: 应提供可读降级原因"
    assert (
        ("未配置 MILVUS_URI" in reason)
        or ("未启用 Milvus" in reason)
        or ("未配置 BGE_M3_MODEL_PATH" in reason)
        or ("尚未构建" in reason)
    ), f"{context}: 降级原因不匹配: {reason}"


def test_health_and_full_flow_expose_rag_status(env):
    client = env

    health = client.get("/api/health")
    assert health.status_code == 200, health.text
    hdata = health.json()["data"]
    assert "rag" in hdata, "/api/health 必须返回 rag 状态段"
    rag_health = hdata["rag"]
    assert rag_health["embedding_backend"] == HASH_BACKEND
    assert rag_health["reranker_backend"] == HASH_BACKEND
    assert rag_health["degraded"] is True
    blob = health.text.lower()
    assert "sk-" not in blob and "api_key" not in blob

    job_payload = json.loads(JD_JSON.read_text(encoding="utf-8"))
    job_resp = client.post("/api/jobs", json=job_payload)
    assert job_resp.status_code == 201, job_resp.text
    job = job_resp.json()["data"]["job"]

    up = client.post(
        "/api/resumes",
        files={"file": ("res-jd-ai-agent-01.md", _resume("res-jd-ai-agent-01.md"), "text/markdown")},
        data={"job_id": job["job_id"]},
    )
    assert up.status_code == 201, up.text
    doc_id = up.json()["data"]["document"]["doc_id"]

    screening = client.post(
        "/api/screenings",
        json={"job_id": job["job_id"], "resume_doc_id": doc_id, "application_id": "app-rag-status-001"},
    )
    assert screening.status_code == 202, screening.text
    got_screen = client.get("/api/screenings/app-rag-status-001?run_version=1")
    assert got_screen.status_code == 200, got_screen.text
    sdata = got_screen.json()["data"]
    _assert_hash_degraded(sdata.get("rag_status") or {}, context="创建筛选项 rag_status")
    _assert_hash_degraded(
        (sdata.get("match_report") or {}).get("rag_status") or {},
        context="创建筛选项 match_report.rag_status",
    )

    report = client.get("/api/screenings/app-rag-status-001/report")
    assert report.status_code == 200, report.text
    rep = report.json()["data"]
    _assert_hash_degraded(rep.get("rag_status") or {}, context="报告 rag_status")
    _assert_hash_degraded((rep.get("report") or {}).get("rag_status") or {}, context="报告 report.rag_status")

    decided = client.post(
        "/api/decisions",
        json={
            "application_id": "app-rag-status-001",
            "decision": "通过",
            "reason": "证据充分，进入面试",
            "operator": "hr-test",
        },
    )
    assert decided.status_code == 202, decided.text
    got_decided = client.get("/api/screenings/app-rag-status-001?run_version=1")
    assert got_decided.status_code == 200, got_decided.text
    ddata = got_decided.json()["data"]
    _assert_hash_degraded(ddata.get("rag_status") or {}, context="决策后 rag_status")
    qs_summary = ddata.get("question_set") or {}
    assert qs_summary.get("count", 0) >= 10
    _assert_hash_degraded(qs_summary.get("rag_status") or {}, context="题单摘要 rag_status")

    qsets = client.get("/api/question-sets/app-rag-status-001")
    assert qsets.status_code == 200, qsets.text
    items = qsets.json()["data"]["question_sets"]
    assert items, "应返回已落库题单"
    _assert_hash_degraded(
        (items[0].get("question_set") or {}).get("rag_status") or {},
        context="题单详情 rag_status",
    )

    exp_md = client.get("/api/question-sets/app-rag-status-001/export?format=md")
    assert exp_md.status_code == 200, exp_md.text
    content = exp_md.json()["data"]["content"]
    assert "rag_status:" in content, "Markdown 导出应带 rag_status 摘要"
    assert "degraded=True" in content
    assert HASH_BACKEND in content

    # 题单生成后最近状态已更新为 built=true，health 仍不触发真实模型加载
    health2 = client.get("/api/health")
    assert health2.status_code == 200
    rag2 = health2.json()["data"]["rag"]
    assert rag2.get("built") is True
    assert rag2.get("embedding_backend") == HASH_BACKEND
