"""A2：202 异步契约、任务状态覆盖矩阵、幂等冲突与题单生成中投影。"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import uuid
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.core.db import BusinessStore
from app.core.settings import load_settings
from app.domain.enums import LLMMode
from app.providers.llm import MockProvider
from app.skills import build_registry

pytestmark = [pytest.mark.a2_contract, pytest.mark.integration]

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden" / "jd-ai-agent"
JD_JSON = GOLDEN / "jd.json"
RESUME_NAME = "res-jd-ai-agent-01.md"


@pytest.fixture
def env(tmp_path: Path):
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
    application = create_app(
        settings,
        provider=MockProvider(),
        registry=build_registry(),
        business_db_path=str(db_path),
        checkpoint_db_path=str(tmp_path / "checkpoints.sqlite"),
    )
    with TestClient(application) as client:
        yield client, db_path


def _sql(db_path: Path, sql: str, params: tuple = ()) -> None:
    conn = sqlite3.connect(db_path, timeout=10)
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute(sql, params)
    conn.commit()
    conn.close()


def _rows(db_path: Path, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return list(rows)


def _make_job_and_doc(client: TestClient, app_id: str | None = None) -> tuple[str, str]:
    job_payload = json.loads(JD_JSON.read_text(encoding="utf-8"))
    job_payload["job_id"] = f"{job_payload['job_id']}-{uuid.uuid4().hex[:6]}"
    created_job = client.post("/api/jobs", json=job_payload)
    assert created_job.status_code == 201, created_job.text
    job_id = created_job.json()["data"]["job"]["job_id"]
    resume_bytes = (GOLDEN / "resumes" / RESUME_NAME).read_bytes()
    uploaded = client.post(
        "/api/resumes",
        files={"file": (RESUME_NAME, resume_bytes, "text/markdown")},
        data={"job_id": job_id},
    )
    assert uploaded.status_code in (200, 201), uploaded.text
    doc_id = uploaded.json()["data"]["document"]["doc_id"]
    return job_id, doc_id


def _create_awaiting(client: TestClient, app_id: str) -> tuple[str, str]:
    job_id, doc_id = _make_job_and_doc(client, app_id)
    resp = client.post(
        "/api/screenings",
        json={"application_id": app_id, "job_id": job_id, "resume_doc_id": doc_id},
    )
    assert resp.status_code == 202, resp.text
    got = client.get(f"/api/screenings/{app_id}?run_version=1")
    assert got.status_code == 200, got.text
    view = got.json()["data"]
    assert view["status"] in ("awaiting_hr", "rejected_hard_gate", "needs_manual_education")
    return job_id, doc_id


def _seed_job(
    db_path: Path,
    *,
    job_id: str,
    application_id: str,
    action: str,
    status: str,
    run_version: int = 1,
    stage: str = "resume_extract",
    request: dict | None = None,
    progress: dict | None = None,
) -> None:
    now = "2026-12-21T12:00:00Z"
    scope = f"{application_id}|{action}|{run_version}"
    _sql(
        db_path,
        """INSERT INTO screening_jobs
        (job_id, application_id, run_version, action, status, stage, progress_json,
         idempotency_key, idempotency_scope, request_hash, request_json, attempt,
         recovery_count, trace_id, created_at, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,0,0,'',?,?)""",
        (
            job_id,
            application_id,
            run_version,
            action,
            status,
            stage,
            json.dumps(progress or {}, ensure_ascii=False),
            None,
            scope,
            None,
            json.dumps(request or {}, ensure_ascii=False),
            now,
            now,
        ),
    )


def _insert_run(db_path: Path, app_id: str, job_id: str, doc_id: str, status: str = "awaiting_hr") -> None:
    async def _go() -> None:
        store = await BusinessStore.open(db_path)
        try:
            await store.upsert_run(app_id, 1, status=status, job_id=job_id, resume_doc_id=doc_id)
        finally:
            await store.close()

    asyncio.run(_go())


def test_post_screening_returns_202_job_id_and_idempotency(env):
    client, _db = env
    job_id, doc_id = _make_job_and_doc(client)
    body = {"application_id": "app-202", "job_id": job_id, "resume_doc_id": doc_id}
    first = client.post("/api/screenings", json=body, headers={"Idempotency-Key": "idem-screen-1"})
    assert first.status_code == 202, first.text
    data = first.json()["data"]
    assert data["job_id"].startswith("sj:app-202:v1:screen:")
    assert data["application_id"] == "app-202"
    assert data["run_version"] == 1
    assert data["status"] in ("queued", "running", "succeeded")
    # inline 已执行完成，可直接读取最终投影
    got = client.get("/api/screenings/app-202?run_version=1")
    assert got.status_code == 200, got.text
    view = got.json()["data"]
    assert view["status"] in ("awaiting_hr", "rejected_hard_gate", "needs_manual_education")
    assert view["review_stage"] == "final"
    assert view["screening_job_id"] == data["job_id"]
    if view["status"] == "awaiting_hr":
        report = client.get("/api/screenings/app-202/report")
        assert report.status_code == 200, report.text
        assert report.json()["data"]["review_stage"] == "final"
    # 同 key 同 body 重放：同一 job_id + idempotent=true
    replay = client.post("/api/screenings", json=body, headers={"Idempotency-Key": "idem-screen-1"})
    assert replay.status_code == 202, replay.text
    replay_data = replay.json()["data"]
    assert replay_data["job_id"] == data["job_id"]
    assert replay_data["idempotent"] is True
    # 同 key 不同 body：409 IDEMPOTENCY_CONFLICT
    conflict = client.post(
        "/api/screenings",
        json={**body, "resume_doc_id": "doc-different"},
        headers={"Idempotency-Key": "idem-screen-1"},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_failed_screen_job_retry_cleans_stale_error_run_and_allows_new_job(env):
    """失败任务无终态可交付 run 时允许重试：清理旧 error 投影并正常走到终态。"""
    client, db_path = env
    job_id, doc_id = _make_job_and_doc(client)
    app_id = "app-failed-retry"
    old_sj = "sj:app-failed-retry:v1:screen:failed"
    _insert_run(db_path, app_id, job_id, doc_id, status="error")
    _seed_job(
        db_path,
        job_id=old_sj,
        application_id=app_id,
        action="screen",
        status="failed",
        stage="resume_extract",
        request={"job_id": job_id, "resume_doc_id": doc_id},
    )
    # 种子任务时间早于本次重试创建的新任务（默认种子时间 12:00Z 可能晚于测试运行时刻）。
    _sql(db_path, "UPDATE screening_jobs SET created_at=?, updated_at=? WHERE job_id=?", ("2020-01-01T00:00:00Z", "2020-01-01T00:00:00Z", old_sj))
    resp = client.post(
        "/api/screenings",
        json={"application_id": app_id, "job_id": job_id, "resume_doc_id": doc_id},
        headers={"Idempotency-Key": "retry-after-failed-1"},
    )
    assert resp.status_code == 202, resp.text
    data = resp.json()["data"]
    assert data["job_id"] != old_sj
    got = client.get(f"/api/screenings/{app_id}?run_version=1")
    assert got.status_code == 200, got.text
    view = got.json()["data"]
    assert view["screening_job_id"] == data["job_id"]
    assert view["status"] in ("awaiting_hr", "rejected_hard_gate", "needs_manual_education")
    assert view["review_stage"] == "final"
    job_rows = {
        row["job_id"]: dict(row)
        for row in _rows(db_path, "SELECT job_id, status FROM screening_jobs WHERE application_id=?", (app_id,))
    }
    assert job_rows[old_sj]["status"] == "failed"
    assert job_rows[data["job_id"]]["status"] == "succeeded"
    # 终态已交付后再次 POST 仍按 SCREENING_EXISTS 冲突拒绝
    conflict = client.post(
        "/api/screenings",
        json={"application_id": app_id, "job_id": job_id, "resume_doc_id": doc_id},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"]["code"] == "SCREENING_EXISTS"


def test_post_screening_while_screen_job_active_still_conflicts(env):
    """存在活跃任务时仍返回 409 SCREENING_JOB_ACTIVE，不因重试放开而绕过。"""
    client, db_path = env
    job_id, doc_id = _make_job_and_doc(client)
    app_id = "app-active-conflict"
    _seed_job(
        db_path,
        job_id="sj:app-active-conflict:v1:screen:active",
        application_id=app_id,
        action="screen",
        status="running",
        stage="resume_extract",
        request={"job_id": job_id, "resume_doc_id": doc_id},
    )
    resp = client.post(
        "/api/screenings",
        json={"application_id": app_id, "job_id": job_id, "resume_doc_id": doc_id},
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "SCREENING_JOB_ACTIVE"


def test_queued_job_matrix_list_events_report_decision_cancel(env):
    client, db_path = env
    job_id, doc_id = _make_job_and_doc(client)
    app_id = "app-queued"
    sj_id = "sj:app-queued:v1:screen:seed"
    _seed_job(
        db_path,
        job_id=sj_id,
        application_id=app_id,
        action="screen",
        status="queued",
        stage="resume_extract",
        progress={"percent": 10},
        request={"job_id": job_id, "resume_doc_id": doc_id},
    )
    got = client.get(f"/api/screenings/{app_id}?run_version=1")
    assert got.status_code == 200, got.text
    view = got.json()["data"]
    assert view["status"] == "queued"
    assert view["job_id"] == sj_id and view["screening_job_id"] == sj_id
    assert view["stage"] == "resume_extract"
    assert view["review_stage"] == "preliminary"
    assert view["progress"]["percent"] == 10
    assert view["match_report"] is None
    # 报告未就绪 409
    report = client.get(f"/api/screenings/{app_id}/report")
    assert report.status_code == 409, report.text
    assert report.json()["error"]["code"] == "REPORT_NOT_READY"
    # 列表可见（无 run 行的排队任务）
    listing = client.get(f"/api/screenings?application_id={app_id}")
    assert listing.status_code == 200, listing.text
    rows = listing.json()["data"]["screenings"]
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "queued" and row["stage"] == "resume_extract"
    assert row["screening_job_id"] == sj_id and row["review_stage"] == "preliminary"
    assert row["total"] is None and row["job_id"] == job_id and row["filename"]
    # 按 screening_job_id 过滤同样可见
    filtered = client.get(f"/api/screenings?job_id={sj_id}")
    assert filtered.status_code == 200
    assert len(filtered.json()["data"]["screenings"]) == 1
    # /events 不 404，包含 job 事件与排队状态
    events = client.get(f"/api/screenings/{app_id}/events?run_version=1")
    assert events.status_code == 200, events.text
    ev = events.json()["data"]
    assert any(e.get("type") == "job" and e.get("status") == "queued" for e in ev["events"])
    assert ev["status"] == "queued" and ev["latest_status"] == "queued"
    # 活跃任务期间决策预检 409（通过/驳回/待定/淘汰均门控）
    for decision in ("通过", "驳回", "待定", "淘汰"):
        resp = client.post(
            "/api/decisions",
            json={"application_id": app_id, "run_version": 1, "decision": decision, "reason": "测试"},
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["error"]["code"] == "SCREENING_JOB_ACTIVE"
    # queued 取消：直接 cancelled
    cancelled = client.post(f"/api/screenings/{app_id}/cancel?run_version=1")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["data"]["status"] == "cancelled"
    got2 = client.get(f"/api/screenings/{app_id}?run_version=1")
    assert got2.status_code == 200
    assert got2.json()["data"]["status"] == "cancelled"
    # 再次取消：无活跃任务 409
    again = client.post(f"/api/screenings/{app_id}/cancel?run_version=1")
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "SCREENING_NOT_ACTIONABLE"
    # 取消后无 run/快照：报告恢复 404，决策预检 404
    assert client.get(f"/api/screenings/{app_id}/report").status_code == 404
    dec = client.post(
        "/api/decisions",
        json={"application_id": app_id, "run_version": 1, "decision": "通过", "reason": "测试"},
    )
    assert dec.status_code == 404 and dec.json()["error"]["code"] == "SCREENING_NOT_FOUND"


def test_running_cancelling_and_question_set_generating_matrix(env):
    client, db_path = env
    app_id = "app-running"
    job_id, doc_id = _create_awaiting(client, app_id)
    sj_id = "sj:app-running:v1:decision_pass:seed"
    _seed_job(
        db_path,
        job_id=sj_id,
        application_id=app_id,
        action="decision_pass",
        status="running",
        stage="question_gen",
        progress={"percent": 55},
        request={
            "decision_payload": {
                "application_id": app_id,
                "run_version": 1,
                "decision": "通过",
                "reason": "通过",
                "operator": "hr",
            },
            "trace_id": "trace-seed",
        },
    )
    got = client.get(f"/api/screenings/{app_id}?run_version=1")
    assert got.status_code == 200, got.text
    view = got.json()["data"]
    assert view["status"] == "running"
    assert view["job_id"] == sj_id
    assert view["stage"] == "question_gen"
    assert view["action"] == "decision_pass"
    assert view["review_stage"] == "preliminary"
    # 活跃任务期间 /report 一律 409 REPORT_NOT_READY（即便旧报告在）
    report = client.get(f"/api/screenings/{app_id}/report")
    assert report.status_code == 409, report.text
    assert report.json()["error"]["code"] == "REPORT_NOT_READY"
    # 决策门控 409 SCREENING_JOB_ACTIVE（含同步待定/淘汰）
    for decision in ("通过", "待定", "淘汰"):
        resp = client.post(
            "/api/decisions",
            json={"application_id": app_id, "run_version": 1, "decision": decision, "reason": "测试"},
        )
        assert resp.status_code == 409 and resp.json()["error"]["code"] == "SCREENING_JOB_ACTIVE"
    # 题单生成中：200 + status=generating，导出 409
    qs = client.get(f"/api/question-sets/{app_id}?run_version=1")
    assert qs.status_code == 200, qs.text
    qs_data = qs.json()["data"]
    assert qs_data["status"] == "generating" and qs_data["question_sets"] == []
    export = client.get(f"/api/question-sets/{app_id}/export?run_version=1&format=json")
    assert export.status_code == 409, export.text
    assert export.json()["error"]["code"] == "QUESTION_SET_NOT_READY"
    # 列表行展示任务态优先
    rows = client.get(f"/api/screenings?application_id={app_id}").json()["data"]["screenings"]
    assert len(rows) == 1
    assert rows[0]["status"] == "running" and rows[0]["action"] == "decision_pass"
    assert rows[0]["stage"] == "question_gen" and rows[0]["review_stage"] == "preliminary"
    # 运行中取消：写 cancel_requested_at，status 仍 running 但 API 映射 cancelling
    cancelled = client.post(f"/api/screenings/{app_id}/cancel?run_version=1")
    assert cancelled.status_code == 200, cancelled.text
    cdata = cancelled.json()["data"]
    assert cdata["status"] == "cancelling"
    assert cdata["cancel_requested_at"]
    got_c = client.get(f"/api/screenings/{app_id}?run_version=1")
    assert got_c.status_code == 200
    assert got_c.json()["data"]["status"] == "cancelling"
    # 事件含 running job 事件
    events = client.get(f"/api/screenings/{app_id}/events?run_version=1").json()["data"]
    assert any(e.get("type") == "job" and e.get("job_id") == sj_id for e in events["events"])
    # 模拟 worker 协作退出落 cancelled：旧 awaiting_hr 快照仍可用于下一步决策，
    # 但活跃索引释放后题单接口回到 404（run 尚未 completed）
    _sql(
        db_path,
        "UPDATE screening_jobs SET status='cancelled', finished_at='2026-12-21T12:01:00Z', updated_at='2026-12-21T12:01:00Z' WHERE job_id=?",
        (sj_id,),
    )
    qs2 = client.get(f"/api/question-sets/{app_id}?run_version=1")
    assert qs2.status_code == 404 and qs2.json()["error"]["code"] == "QUESTION_SET_NOT_FOUND"
    export2 = client.get(f"/api/question-sets/{app_id}/export?run_version=1&format=json")
    assert export2.status_code == 404
    # 取消后旧状态 awaiting_hr 不丢：GET 仍可读（review_stage final）
    got_after = client.get(f"/api/screenings/{app_id}?run_version=1")
    assert got_after.status_code == 200
    assert got_after.json()["data"]["status"] == "awaiting_hr"


def test_completed_run_without_sets_reports_generating(env):
    client, db_path = env
    job_id, doc_id = _make_job_and_doc(client)
    app_id = "app-gen"
    _insert_run(db_path, app_id, job_id, doc_id, status="completed")
    sj_id = "sj:app-gen:v1:decision_pass:seed"
    _seed_job(
        db_path,
        job_id=sj_id,
        application_id=app_id,
        action="decision_pass",
        status="queued",
        stage="question_gen",
        request={"decision_payload": {"decision": "通过"}, "trace_id": ""},
    )
    qs = client.get(f"/api/question-sets/{app_id}?run_version=1")
    assert qs.status_code == 200, qs.text
    assert qs.json()["data"]["status"] == "generating"
    export = client.get(f"/api/question-sets/{app_id}/export?run_version=1&format=md")
    assert export.status_code == 409
    assert export.json()["error"]["code"] == "QUESTION_SET_NOT_READY"
    # 取消后生成中态消失
    cancel = client.post(f"/api/screenings/{app_id}/cancel?run_version=1")
    assert cancel.status_code == 200 and cancel.json()["data"]["status"] == "cancelled"
    qs2 = client.get(f"/api/question-sets/{app_id}?run_version=1")
    assert qs2.status_code == 404


def test_decision_precheck_202_replay_conflict_and_sync_hold(env):
    client, db_path = env
    # 1) 不存在 → 404
    missing = client.post(
        "/api/decisions",
        json={"application_id": "app-none", "run_version": 1, "decision": "通过", "reason": "x"},
    )
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "SCREENING_NOT_FOUND"
    # 2) 有 run 行但无快照/不在 hr_gate → 409 SCREENING_NOT_ACTIONABLE
    job_id, doc_id = _make_job_and_doc(client)
    _insert_run(db_path, "app-ghost", job_id, doc_id, status="awaiting_hr")
    ghost = client.post(
        "/api/decisions",
        json={"application_id": "app-ghost", "run_version": 1, "decision": "通过", "reason": "x"},
    )
    assert ghost.status_code == 409, ghost.text
    assert ghost.json()["error"]["code"] == "SCREENING_NOT_ACTIONABLE"
    # 3) 待定保持同步 200
    app_hold = "app-hold-sync"
    _create_awaiting(client, app_hold)
    hold = client.post(
        "/api/decisions",
        json={"application_id": app_hold, "run_version": 1, "decision": "待定", "reason": "补充材料"},
    )
    assert hold.status_code == 200, hold.text
    hold_data = hold.json()["data"]
    assert hold_data["status"] == "awaiting_hr"
    assert "job_id" not in hold_data or not str(hold_data.get("job_id", "")).startswith("sj:")
    jobs_hold = _rows(db_path, "SELECT * FROM screening_jobs WHERE application_id=?", (app_hold,))
    assert len(jobs_hold) == 1  # 仅首筛任务，待定不创建 job
    # 4) 通过：202 + job_id；幂等重放/冲突
    app_pass = "app-pass-202"
    _create_awaiting(client, app_pass)
    body = {
        "application_id": app_pass,
        "run_version": 1,
        "decision": "通过",
        "reason": "证据充分",
        "operator": "hr",
    }
    passed = client.post("/api/decisions", json=body, headers={"Idempotency-Key": "idem-pass-1"})
    assert passed.status_code == 202, passed.text
    pdata = passed.json()["data"]
    assert pdata["job_id"].startswith(f"sj:{app_pass}:v1:decision_pass:")
    assert pdata["application_id"] == app_pass and pdata["run_version"] == 1
    assert pdata["decision"] == "通过"
    replay = client.post("/api/decisions", json=body, headers={"Idempotency-Key": "idem-pass-1"})
    assert replay.status_code == 202, replay.text
    assert replay.json()["data"]["job_id"] == pdata["job_id"]
    assert replay.json()["data"]["idempotent"] is True
    conflict = client.post(
        "/api/decisions",
        json={**body, "reason": "不同理由"},
        headers={"Idempotency-Key": "idem-pass-1"},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    done = client.get(f"/api/screenings/{app_pass}?run_version=1")
    assert done.status_code == 200, done.text
    done_view = done.json()["data"]
    assert done_view["status"] == "completed"
    assert done_view["review_stage"] == "final"
    assert done_view["question_set"] is not None
    report = client.get(f"/api/screenings/{app_pass}/report")
    assert report.status_code == 200 and report.json()["data"]["review_stage"] == "final"
    qs = client.get(f"/api/question-sets/{app_pass}?run_version=1")
    assert qs.status_code == 200 and qs.json()["data"]["status"] == "ready"
    # 5) 驳回：202 → 新版本 v2 awaiting_hr；旧版本只读 409 RUN_READ_ONLY
    app_rej = "app-rej-202"
    _create_awaiting(client, app_rej)
    rejected = client.post(
        "/api/decisions",
        json={
            "application_id": app_rej,
            "run_version": 1,
            "decision": "驳回",
            "reason": "重跑匹配",
            "rerun_from": "match_draft",
        },
    )
    assert rejected.status_code == 202, rejected.text
    assert rejected.json()["data"]["job_id"].startswith(f"sj:{app_rej}:v1:decision_reject:")
    v2 = client.get(f"/api/screenings/{app_rej}?run_version=2")
    assert v2.status_code == 200, v2.text
    assert v2.json()["data"]["status"] == "awaiting_hr"
    for decision in ("通过", "驳回", "待定", "淘汰"):
        old = client.post(
            "/api/decisions",
            json={"application_id": app_rej, "run_version": 1, "decision": decision, "reason": "旧版本"},
        )
        assert old.status_code == 409, old.text
        assert old.json()["error"]["code"] == "RUN_READ_ONLY"