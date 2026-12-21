"""A2：决策预检（活跃任务/不存在/仅只读终态/非 hr_gate 挂起）与幂等冲突。"""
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
from app.skills import build_registry

pytestmark = [pytest.mark.a2_contract, pytest.mark.integration]

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden" / "jd-ai-agent"


@pytest.fixture
def client(tmp_path: Path):
    base = load_settings()
    db_path = tmp_path / "precheck.sqlite"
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
    app = create_app(
        settings,
        provider=MockProvider(),
        registry=build_registry(),
        business_db_path=str(db_path),
        checkpoint_db_path=str(tmp_path / "checkpoints.sqlite"),
    )
    with TestClient(app) as c:
        yield c


def _seed_app(client: TestClient, app_id: str) -> str:
    job_payload = json.loads((GOLDEN / "jd.json").read_text(encoding="utf-8"))
    job = client.post("/api/jobs", json=job_payload).json()["data"]["job"]["job_id"]
    resume_bytes = (GOLDEN / "resumes" / "res-jd-ai-agent-01.md").read_bytes()
    doc = client.post(
        "/api/resumes",
        files={"file": ("res-jd-ai-agent-01.md", resume_bytes, "text/markdown")},
        data={"job_id": job},
    ).json()["data"]["document"]["doc_id"]
    created = client.post(
        "/api/screenings",
        json={"application_id": app_id, "job_id": job, "resume_doc_id": doc},
    )
    assert created.status_code == 202, created.text
    return job


def test_decision_precheck_missing_readonly_and_sync_hold(client: TestClient):
    none = client.post(
        "/api/decisions",
        json={"application_id": "app-missing", "run_version": 1, "decision": "通过", "reason": "x"},
    )
    assert none.status_code == 404
    assert none.json()["error"]["code"] == "SCREENING_NOT_FOUND"
    # 待定/淘汰是同步 200；通过/驳回是 202 + job_id
    app_id = "app-precheck-1"
    _seed_app(client, app_id)
    hold = client.post(
        "/api/decisions",
        json={"application_id": app_id, "run_version": 1, "decision": "待定", "reason": "补充材料"},
    )
    assert hold.status_code == 200, hold.text
    assert hold.json()["data"]["status"] == "awaiting_hr"
    # 通过后 completed：重复通过/驳回/待定/淘汰 → 409（只读终态，且不是 202）
    passed = client.post(
        "/api/decisions",
        json={"application_id": app_id, "run_version": 1, "decision": "通过", "reason": "通过"},
    )
    assert passed.status_code == 202, passed.text
    assert passed.json()["data"]["job_id"].startswith("sj:")
    for decision in ("通过", "驳回", "待定", "淘汰"):
        again = client.post(
            "/api/decisions",
            json={"application_id": app_id, "run_version": 1, "decision": decision, "reason": "重复"},
        )
        assert again.status_code == 409, again.text
        assert again.json()["error"]["code"] == "RUN_READ_ONLY"


def test_decision_hold_does_not_create_job_row(client: TestClient):
    app_id = "app-precheck-hold"
    _seed_app(client, app_id)
    hold = client.post(
        "/api/decisions",
        json={"application_id": app_id, "run_version": 1, "decision": "待定", "reason": "观察"},
    )
    assert hold.status_code == 200
    # 响应体是同步视图（含 status/run_version），不是 202 job 信封
    data = hold.json()["data"]
    assert data["status"] == "awaiting_hr" and data["run_version"] == 1
    # 淘汰同步 200 且进入只读终态
    eliminate = client.post(
        "/api/decisions",
        json={"application_id": app_id, "run_version": 1, "decision": "淘汰", "reason": "不匹配"},
    )
    assert eliminate.status_code == 200, eliminate.text
    assert eliminate.json()["data"]["status"] == "rejected_by_hr"
    after = client.post(
        "/api/decisions",
        json={"application_id": app_id, "run_version": 1, "decision": "通过", "reason": "反悔"},
    )
    assert after.status_code == 409 and after.json()["error"]["code"] == "RUN_READ_ONLY"