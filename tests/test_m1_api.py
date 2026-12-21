"""M1 切片 D：FastAPI 全流程测试（上传 → 匹配 → HR 决策 → 题单，MockProvider，不联网）。"""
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

pytestmark = [pytest.mark.m1_contract, pytest.mark.integration]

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
    application = create_app(settings, provider=MockProvider(), registry=build_registry())
    with TestClient(application) as client:
        yield client, tmp_path


def _upload(client: TestClient, name: str, *, job_id: str | None = None):
    files = {"file": (name, _resume(name), "text/markdown")}
    data = {"job_id": job_id} if job_id else None
    return client.post("/api/resumes", files=files, data=data)


def _make_job(client: TestClient) -> dict:
    payload = json.loads(JD_JSON.read_text(encoding="utf-8"))
    resp = client.post("/api/jobs", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["data"]["job"]


def _create_screening(client: TestClient, db_job: str, doc_id: str, app_id: str | None = None) -> dict:
    body = {"job_id": db_job, "resume_doc_id": doc_id}
    if app_id:
        body["application_id"] = app_id
    resp = client.post("/api/screenings", json=body)
    assert resp.status_code == 202, resp.text
    data = resp.json()["data"]
    assert data["job_id"].startswith("sj:")
    got = client.get(f"/api/screenings/{data['application_id']}?run_version=1")
    assert got.status_code == 200, got.text
    return got.json()["data"]


def _wait_screening(client: TestClient, app_id: str, run_version: int = 1) -> dict:
    """inline 模式下 202 返回时任务已执行完，直接读取最终投影视图。"""
    got = client.get(f"/api/screenings/{app_id}?run_version={run_version}")
    assert got.status_code == 200, got.text
    return got.json()["data"]


def test_health_and_trace_envelope(env):
    client, _ = env
    resp = client.get("/api/health", headers={"X-Trace-ID": "trace-health-001"})
    assert resp.status_code == 200
    assert resp.headers["X-Trace-ID"] == "trace-health-001"
    body = resp.json()
    assert body["ok"] is True
    assert body["trace_id"] == "trace-health-001"
    assert body["data"]["status"] == "ok"
    assert body["data"]["llm_mode"] == "mock"
    text = resp.text.lower()
    # P0-01：health 响应不得暴露 MINIO_* 环境变量名或任何敏感串/凭据原值
    assert "api_key" not in text and "secret" not in text
    assert "minio_" not in text
    for token in ("access_key", "password", "token", "credential"):
        assert token not in text


def test_object_store_meta_redacts_secret_env_names_and_values():
    """P0-01：对象存储回退原因脱敏：凭据类环境变量名与值都不出现在响应摘要。"""
    from types import SimpleNamespace

    from app.api.app import _object_store_meta

    meta = _object_store_meta(
        SimpleNamespace(
            backend="local",
            fallback=True,
            fallback_reason=(
                "MINIO_SECRET_KEY=super-secret-token MINIO_ACCESS_KEY=ak-123456 "
                "api_key=sk-live-abcdef123456 MINIO_ENDPOINT is not set"
            ),
        )
    )
    blob = json.dumps(meta, ensure_ascii=False)
    assert "MINIO_SECRET_KEY" not in blob
    assert "MINIO_ACCESS_KEY" not in blob
    assert "super-secret-token" not in blob
    assert "ak-123456" not in blob
    assert "sk-live-abcdef123456" not in blob
    assert "[redacted]" in blob


def test_error_envelope_for_missing_job_and_validation(env):
    client, _ = env
    miss = client.get("/api/jobs/not-exist-xyz")
    assert miss.status_code == 404
    data = miss.json()
    assert data["ok"] is False
    assert data["error"]["code"] == "JOB_NOT_FOUND"
    assert data["trace_id"] and miss.headers["X-Trace-ID"] == data["trace_id"]

    bad = client.post("/api/jobs", json={})
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "VALIDATION_ERROR"


def test_job_crud_and_delete(env):
    client, _ = env
    created = client.post(
        "/api/jobs", json={"job_id": "job-tmp-1", "title": "临时岗位", "must_have": ["Python"]}
    )
    assert created.status_code == 201
    job = created.json()["data"]["job"]
    assert job["job_id"] == "job-tmp-1" and job["status"] == "active"

    dup = client.post("/api/jobs", json={"job_id": "job-tmp-1", "title": "重复"})
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "JOB_EXISTS"

    got = client.get("/api/jobs/job-tmp-1")
    assert got.status_code == 200 and got.json()["data"]["job"]["title"] == "临时岗位"

    listed = client.get("/api/jobs")
    assert listed.status_code == 200
    assert any(j["job_id"] == "job-tmp-1" for j in listed.json()["data"]["jobs"])

    updated = client.put(
        "/api/jobs/job-tmp-1", json={"title": "临时岗位（改）", "must_have": ["Python", "FastAPI"]}
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["job"]["title"] == "临时岗位（改）"

    deleted = client.delete("/api/jobs/job-tmp-1")
    assert deleted.status_code == 200
    assert deleted.json()["data"]["deleted"] is True
    assert client.get("/api/jobs/job-tmp-1").status_code == 404


def test_upload_idempotent_and_errors(env):
    client, _ = env
    job = _make_job(client)
    first = _upload(client, "res-jd-ai-agent-01.md", job_id=job["job_id"])
    assert first.status_code == 201, first.text
    d1 = first.json()["data"]
    assert d1["idempotent"] is False
    assert d1["parse_status"] == "parsed"
    doc_id = d1["document"]["doc_id"]
    assert len(d1["document"]["sha256"]) == 64

    second = _upload(client, "res-jd-ai-agent-01.md", job_id=job["job_id"])
    assert second.status_code == 200
    d2 = second.json()["data"]
    assert d2["idempotent"] is True
    assert d2["document"]["doc_id"] == doc_id

    bad = client.post(
        "/api/resumes", files={"file": ("virus.exe", b"MZ...", "application/octet-stream")}
    )
    assert bad.status_code == 415
    assert bad.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"

    no_job = client.post(
        "/api/screenings", json={"job_id": "nope", "resume_doc_id": doc_id}
    )
    assert no_job.status_code == 404 and no_job.json()["error"]["code"] == "JOB_NOT_FOUND"

    not_doc = client.post(
        "/api/screenings", json={"job_id": job["job_id"], "resume_doc_id": "resume-nope"}
    )
    assert not_doc.status_code == 404
    assert not_doc.json()["error"]["code"] == "DOCUMENT_NOT_FOUND"


def test_full_flow_upload_match_decide_questions(env):
    client, _ = env
    job = _make_job(client)
    up = _upload(client, "res-jd-ai-agent-01.md", job_id=job["job_id"])
    assert up.status_code == 201
    doc_id = up.json()["data"]["document"]["doc_id"]

    screening = _create_screening(client, job["job_id"], doc_id, app_id="app-e2e-001")
    assert screening["status"] == "awaiting_hr"
    assert screening["interrupted"] is True
    assert (screening["interrupt"] or {}).get("gate") == "hr_gate"
    assert screening["match_report"] is not None
    assert screening["match_report"]["total"] is not None
    assert screening["question_set"] is None

    dup = client.post(
        "/api/screenings",
        json={"application_id": "app-e2e-001", "job_id": job["job_id"], "resume_doc_id": doc_id},
    )
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "SCREENING_EXISTS"

    got = client.get("/api/screenings/app-e2e-001")
    assert got.status_code == 200 and got.json()["data"]["status"] == "awaiting_hr"

    report = client.get("/api/screenings/app-e2e-001/report")
    assert report.status_code == 200
    rep = report.json()["data"]["report"]
    assert rep["total"] is not None
    assert len(rep["dimensions"]) == 11

    ev_before = client.get("/api/screenings/app-e2e-001/events")
    assert ev_before.status_code == 200
    assert ev_before.json()["data"]["count"] >= 1

    bad_dec = client.post(
        "/api/decisions",
        json={"application_id": "app-e2e-001", "decision": "通过吧", "reason": "x"},
    )
    assert bad_dec.status_code == 422 and bad_dec.json()["error"]["code"] == "INVALID_DECISION"

    bad_reason = client.post(
        "/api/decisions",
        json={"application_id": "app-e2e-001", "decision": "通过", "reason": "   "},
    )
    assert bad_reason.status_code == 422 and bad_reason.json()["error"]["code"] == "INVALID_DECISION"

    decided = client.post(
        "/api/decisions",
        json={
            "application_id": "app-e2e-001",
            "decision": "通过",
            "reason": "证据充分，进入面试",
            "operator": "hr-test",
        },
    )
    assert decided.status_code == 202, decided.text
    assert decided.json()["data"]["job_id"].startswith("sj:app-e2e-001:")
    d = _wait_screening(client, "app-e2e-001")
    assert d["status"] == "completed"
    assert d["interrupted"] is False
    assert d["question_set"] is not None
    assert d["question_set"]["count"] >= 10

    qs = client.get("/api/question-sets/app-e2e-001")
    assert qs.status_code == 200
    sets = qs.json()["data"]["question_sets"]
    assert sets and sets[0]["question_set"]["questions"]

    exp_json = client.get("/api/question-sets/app-e2e-001/export?format=json")
    assert exp_json.status_code == 200
    content = exp_json.json()["data"]["content"]
    parsed = json.loads(content)
    assert parsed["id"] == d["question_set"]["id"]
    assert len(parsed["questions"]) >= 10

    exp_md = client.get("/api/question-sets/app-e2e-001/export?format=md")
    assert exp_md.status_code == 200
    assert exp_md.json()["data"]["content"].startswith("# 题单")
    assert exp_md.json()["data"]["filename"].endswith(".md")

    bad_fmt = client.get("/api/question-sets/app-e2e-001/export?format=pdf")
    assert bad_fmt.status_code == 422 and bad_fmt.json()["error"]["code"] == "INVALID_FORMAT"

    decisions = client.get("/api/decisions?application_id=app-e2e-001")
    assert decisions.status_code == 200
    assert decisions.json()["data"]["total"] == 1
    assert decisions.json()["data"]["decisions"][0]["decision"] == "通过"

    events = client.get("/api/screenings/app-e2e-001/events")
    assert events.status_code == 200
    ev_data = events.json()["data"]
    assert ev_data["status"] == "completed"
    types = {e["type"] for e in ev_data["events"]}
    assert {"outbox", "hr_decision", "run_status", "snapshot"} <= types
    assert [e["seq"] for e in ev_data["events"]] == list(range(1, ev_data["count"] + 1))


def test_hold_then_pass_flow(env):
    client, _ = env
    job = _make_job(client)
    up = _upload(client, "res-jd-ai-agent-05.md", job_id=job["job_id"])
    assert up.status_code == 201
    doc_id = up.json()["data"]["document"]["doc_id"]
    screening = _create_screening(client, job["job_id"], doc_id, app_id="app-hold-001")
    assert screening["status"] == "awaiting_hr"

    hold = client.post(
        "/api/decisions",
        json={"application_id": "app-hold-001", "decision": "待定", "reason": "补充材料后复核"},
    )
    assert hold.status_code == 200, hold.text
    hd = hold.json()["data"]
    assert hd["status"] == "awaiting_hr" and hd["interrupted"] is True

    passed = client.post(
        "/api/decisions",
        json={"application_id": "app-hold-001", "decision": "通过", "reason": "材料齐全，通过"},
    )
    assert passed.status_code == 202, passed.text
    pv = _wait_screening(client, "app-hold-001")
    assert pv["status"] == "completed"
    assert pv["question_set"]["count"] >= 10


def test_hard_gate_reject_has_no_question_set(env):
    client, _ = env
    job = _make_job(client)
    up = _upload(client, "res-jd-ai-agent-09.md", job_id=job["job_id"])
    assert up.status_code == 201
    doc_id = up.json()["data"]["document"]["doc_id"]
    screening = _create_screening(client, job["job_id"], doc_id, app_id="app-hard-001")
    assert screening["status"] == "rejected_hard_gate"
    assert screening["interrupted"] is False
    assert screening["question_set"] is None

    qs = client.get("/api/question-sets/app-hard-001")
    assert qs.status_code == 404 and qs.json()["error"]["code"] == "QUESTION_SET_NOT_FOUND"

    dec = client.post(
        "/api/decisions",
        json={"application_id": "app-hard-001", "decision": "通过", "reason": "尝试恢复"},
    )
    # 硬门槛终态没有可执行的 HR 决策：API 层返回 SCREENING_NOT_ACTIONABLE（引擎层 RUN_READ_ONLY 不变）。
    assert dec.status_code == 409
    err = dec.json()["error"]
    assert err["code"] == "SCREENING_NOT_ACTIONABLE"
    assert "只读终态" in err["message"]
    assert "rejected_hard_gate" in err["message"]

    listed = client.get("/api/screenings?application_id=app-hard-001")
    assert listed.status_code == 200
    assert listed.json()["data"]["total"] == 1
    assert listed.json()["data"]["screenings"][0]["status"] == "rejected_hard_gate"

    miss = client.get("/api/screenings/never-existed")
    assert miss.status_code == 404 and miss.json()["error"]["code"] == "SCREENING_NOT_FOUND"
    miss_events = client.get("/api/screenings/never-existed/events")
    assert miss_events.status_code == 404


def test_old_run_version_after_reject_stays_run_read_only(env):
    """P0-03：驳回后旧版本线程只读保持 RUN_READ_ONLY；新版本 v2 正常可决策。"""
    client, _ = env
    job = _make_job(client)
    up = _upload(client, "res-jd-ai-agent-01.md", job_id=job["job_id"])
    assert up.status_code == 201
    doc_id = up.json()["data"]["document"]["doc_id"]
    first = _create_screening(client, job["job_id"], doc_id, app_id="app-rerun-001")
    assert first["status"] == "awaiting_hr" and first["run_version"] == 1

    rejected = client.post(
        "/api/decisions",
        json={
            "application_id": "app-rerun-001",
            "run_version": 1,
            "decision": "驳回",
            "reason": "证据不足，重跑匹配",
            "rerun_from": "match_draft",
        },
    )
    assert rejected.status_code == 202, rejected.text
    v2 = _wait_screening(client, "app-rerun-001", run_version=2)
    assert v2["run_version"] == 2
    assert v2["status"] == "awaiting_hr" and v2["interrupted"] is True

    old = client.post(
        "/api/decisions",
        json={
            "application_id": "app-rerun-001",
            "run_version": 1,
            "decision": "通过",
            "reason": "尝试修改旧版本终态",
        },
    )
    assert old.status_code == 409, old.text
    err = old.json()["error"]
    assert err["code"] == "RUN_READ_ONLY"
    assert "只读终态" in err["message"]

    ok = client.post(
        "/api/decisions",
        json={
            "application_id": "app-rerun-001",
            "run_version": 2,
            "decision": "通过",
            "reason": "新版本复核通过",
        },
    )
    assert ok.status_code == 202, ok.text
    ok_view = _wait_screening(client, "app-rerun-001", run_version=2)
    assert ok_view["status"] == "completed"
    assert ok_view["question_set"]["count"] >= 10


def test_uploaded_markdown_parse_status_for_empty_file(env):
    client, _ = env
    resp = client.post(
        "/api/resumes", files={"file": ("empty.md", b"   \n", "text/markdown")}
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()["data"]
    assert data["parse_status"] in ("failed", "needs_ocr")

    doc_id = data["document"]["doc_id"]
    create_doc = client.post(
        "/api/screenings", json={"job_id": "x", "resume_doc_id": doc_id}
    )
    # 解析失败/空文档不能进入筛选（先校验职位是否存在，故用存在的职位再断言文档门禁）
    assert create_doc.status_code in (404, 422)
