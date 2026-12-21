"""A2：screening_jobs 表/索引/Store 原子语义与重复迁移回归。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.core.db import (
    BUSINESS_SCHEMA,
    BUSINESS_TABLES,
    BusinessStore,
    ScreeningJobActiveError,
    ScreeningJobIdempotencyConflictError,
    _decode_screening_job_row,
)

pytestmark = [pytest.mark.a2_contract, pytest.mark.integration]


def _new_job_kwargs(app_id: str = "app-db-1", action: str = "screen", **overrides):
    base = dict(
        job_id=f"sj:{app_id}:v1:{action}:db",
        application_id=app_id,
        run_version=1,
        action=action,
        request={"job_id": "job-1", "resume_doc_id": "doc-1", "trace_id": "trace-1"},
        trace_id="trace-1",
    )
    base.update(overrides)
    return base


def test_screening_jobs_schema_columns_and_indexes(tmp_path: Path):
    db_path = tmp_path / "schema.sqlite"
    conn = sqlite3.connect(db_path)
    conn.executescript(BUSINESS_SCHEMA)
    conn.commit()
    cols = {row[1] for row in conn.execute("PRAGMA table_info(screening_jobs)").fetchall()}
    expected_cols = {
        "job_id",
        "application_id",
        "run_version",
        "action",
        "status",
        "stage",
        "progress_json",
        "error_code",
        "error_message",
        "idempotency_key",
        "idempotency_scope",
        "request_hash",
        "request_json",
        "attempt",
        "recovery_count",
        "cancel_requested_at",
        "lease_until",
        "heartbeat_at",
        "trace_id",
        "created_at",
        "started_at",
        "finished_at",
        "updated_at",
    }
    assert expected_cols.issubset(cols)
    indexes = {row[1]: (row[2], row[4]) for row in conn.execute("PRAGMA index_list(screening_jobs)")}
    assert "idx_screening_jobs_active" in indexes
    active_sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND name='idx_screening_jobs_active'"
    ).fetchone()[0]
    assert "UNIQUE" in active_sql.upper()
    assert "WHERE status IN ('queued','running')" in active_sql
    assert "idx_screening_jobs_idem" in indexes
    assert "idx_screening_jobs_status" in indexes
    assert "screening_jobs" in BUSINESS_TABLES
    # screening_runs CHECK 契约不得被 A2 改动（不能出现 cancelled）
    runs_ddl = BUSINESS_SCHEMA.split("CREATE TABLE IF NOT EXISTS screening_runs", 1)[1].split(";", 1)[0]
    assert "cancelled" not in runs_ddl
    conn.close()


def test_duplicate_migration_is_idempotent_and_keeps_existing_rows(tmp_path: Path):
    db_path = tmp_path / "migrate.sqlite"
    conn = sqlite3.connect(db_path)
    conn.executescript(BUSINESS_SCHEMA)
    conn.commit()
    conn.execute(
        """INSERT INTO screening_jobs (job_id, application_id, run_version, action, status, progress_json, attempt, recovery_count, created_at, updated_at)
        VALUES ('sj:keep', 'app-keep', 1, 'screen', 'queued', '{}', 0, 0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"""
    )
    conn.commit()
    conn.executescript(BUSINESS_SCHEMA)
    conn.commit()
    row = conn.execute("SELECT job_id,status FROM screening_jobs WHERE job_id='sj:keep'").fetchone()
    assert row == ("sj:keep", "queued")
    conn.close()


async def test_store_create_idempotency_active_unique_and_terminal_guard(tmp_path: Path):
    store = await BusinessStore.open(tmp_path / "store.sqlite")
    try:
        # 先完成一个任务，释放活跃唯一索引
        first, idem_first = await store.create_screening_job(
            **_new_job_kwargs(job_id="sj:app-db-1:v1:screen:first")
        )
        assert idem_first is False and first["status"] == "queued"
        assert first["request"]["resume_doc_id"] == "doc-1"
        assert await store.claim_screening_job(first["job_id"], lease_seconds=30) is True
        await store.finish_screening_job(first["job_id"], status="succeeded", attempt=1, stage="done")

        # 幂等键：首次创建
        again, idem2 = await store.create_screening_job(
            **_new_job_kwargs(
                job_id="sj:app-db-1:v1:screen:keyed",
                idempotency_key="key-1",
                request_hash="h1",
            )
        )
        assert idem2 is False and again["status"] == "queued"
        # 同 key+同 hash 幂等重放返回原任务
        replay, idem3 = await store.create_screening_job(
            **_new_job_kwargs(
                job_id="sj:app-db-1:v1:screen:replay",
                idempotency_key="key-1",
                request_hash="h1",
            )
        )
        assert idem3 is True
        assert replay["job_id"] == again["job_id"]
        # 同 key 不同 hash 冲突
        with pytest.raises(ScreeningJobIdempotencyConflictError):
            await store.create_screening_job(
                **_new_job_kwargs(
                    job_id="sj:app-db-1:v1:screen:conflict",
                    idempotency_key="key-1",
                    request_hash="h2",
                )
            )
        # 同申请存在活跃任务时拒绝新任务（哪怕幂等键/动作不同）
        with pytest.raises(ScreeningJobActiveError) as exc_info:
            await store.create_screening_job(
                **_new_job_kwargs(
                    job_id="sj:app-db-1:v1:decision_pass:x",
                    action="decision_pass",
                )
            )
        assert exc_info.value.code == "SCREENING_JOB_ACTIVE"
        # 认领 CAS 仅成功一次
        assert await store.claim_screening_job(again["job_id"], lease_seconds=30) is True
        assert await store.claim_screening_job(again["job_id"], lease_seconds=30) is False
        claimed = await store.get_screening_job(again["job_id"])
        assert claimed["status"] == "running" and claimed["attempt"] == 1
        assert await store.update_screening_job_stage(
            again["job_id"], "match_score", progress={"percent": 40}
        ) is None
        staged = await store.get_screening_job(again["job_id"])
        assert staged["stage"] == "match_score" and staged["progress"]["percent"] == 40
        assert await store.is_screening_job_cancel_requested(again["job_id"]) is False
        # running 取消仅写 cancel_requested_at，不改 status
        cancelled = await store.request_cancel_screening_job(again["job_id"])
        assert cancelled["status"] == "running" and cancelled["cancel_requested_at"]
        assert await store.is_screening_job_cancel_requested(again["job_id"]) is True
        # finish CAS：错误 attempt 不落终态
        wrong = await store.finish_screening_job(
            again["job_id"], status="succeeded", attempt=99, stage="done"
        )
        assert wrong["status"] == "running"
        done = await store.finish_screening_job(
            again["job_id"],
            status="succeeded",
            attempt=1,
            stage="done",
            cancel_ignored=True,
        )
        assert done["status"] == "succeeded"
        assert done["progress"]["cancel_ignored"] == "terminal_wins"
        # 终态只落一次，后续 finish 被忽略
        again_finish = await store.finish_screening_job(
            again["job_id"], status="failed", attempt=1, error_code="LATE"
        )
        assert again_finish["status"] == "succeeded"
        assert again_finish["error_code"] is None
        # 终态后活跃唯一释放：可以为同一申请创建新任务
        after, idem_after = await store.create_screening_job(
            **_new_job_kwargs(job_id="sj:app-db-1:v1:decision_pass:new", action="decision_pass")
        )
        assert idem_after is False and after["status"] == "queued"
        # queued 取消立即终态 cancelled
        cancelled_q = await store.request_cancel_screening_job(after["job_id"])
        assert cancelled_q["status"] == "cancelled" and cancelled_q["finished_at"]
    finally:
        await store.close()


async def test_claim_stale_uses_attempt_cas_and_stale_list(tmp_path: Path):
    store = await BusinessStore.open(tmp_path / "stale.sqlite")
    try:
        row, _ = await store.create_screening_job(**_new_job_kwargs(app_id="app-stale"))
        assert await store.claim_screening_job(row["job_id"], lease_seconds=-5) is True
        claimed = await store.get_screening_job(row["job_id"])
        stale = await store.list_stale_running_jobs()
        assert [j["job_id"] for j in stale] == [row["job_id"]]
        assert await store.claim_stale_screening_job(row["job_id"], expected_attempt=0) is False
        assert await store.claim_stale_screening_job(
            row["job_id"], expected_attempt=claimed["attempt"], lease_seconds=30
        ) is True
        recovered = await store.get_screening_job(row["job_id"])
        assert recovered["attempt"] == claimed["attempt"] + 1
        assert recovered["recovery_count"] == 1
        assert recovered["status"] == "running"
    finally:
        await store.close()


async def _seed_run_and_report(store: BusinessStore, app_id: str, status: str) -> None:
    await store.upsert_run(app_id, 1, status=status)
    await store.save_match_report(
        app_id,
        1,
        0,
        {"total": 1.0},
        total=1.0,
        score_status="scored",
    )


async def _run_report_counts(store: BusinessStore, app_id: str) -> tuple[int, int]:
    cur = await store._conn.execute(
        "SELECT COUNT(*) FROM screening_runs WHERE application_id=? AND run_version=1",
        (app_id,),
    )
    runs = int((await cur.fetchone())[0])
    cur = await store._conn.execute(
        "SELECT COUNT(*) FROM match_reports WHERE application_id=? AND run_version=1",
        (app_id,),
    )
    reports = int((await cur.fetchone())[0])
    return runs, reports


async def test_delete_retryable_screening_run_guards_deliverables(tmp_path: Path):
    """P2-5：仅 pending/error 且无交付物时删除；可交付终态/中断/锁版题单不删不 commit。"""
    store = await BusinessStore.open(tmp_path / "delete-guard.sqlite")
    try:
        # 可交付终态（awaiting_hr）拒绝，且运行行与报告均保留
        await _seed_run_and_report(store, "app-awaiting", "awaiting_hr")
        assert await store.delete_retryable_screening_run("app-awaiting", 1) is False
        assert await _run_report_counts(store, "app-awaiting") == (1, 1)

        # 其余可交付终态（completed）同样拒绝
        await _seed_run_and_report(store, "app-completed", "completed")
        assert await store.delete_retryable_screening_run("app-completed", 1) is False
        assert await _run_report_counts(store, "app-completed") == (1, 1)

        # interrupt 由调用方快照确认：即使运行行是 error 也拒绝且不写库
        await _seed_run_and_report(store, "app-interrupt", "error")
        assert (
            await store.delete_retryable_screening_run(
                "app-interrupt", 1, snapshot_has_interrupt=True
            )
            is False
        )
        assert await _run_report_counts(store, "app-interrupt") == (1, 1)

        # 已锁题单（locked）拒绝删除
        await _seed_run_and_report(store, "app-locked", "error")
        await store.save_question_set(
            "app-locked",
            1,
            {"id": "qs-app-locked-v1", "version": 1, "status": "locked", "hash": "h-locked"},
        )
        assert await store.delete_retryable_screening_run("app-locked", 1) is False
        assert await _run_report_counts(store, "app-locked") == (1, 1)

        # 无运行行但残留报告：无法确认可丢弃，拒绝
        await store.save_match_report(
            "app-orphan", 1, 0, {"total": 2.0}, total=2.0, score_status="scored"
        )
        assert await store.delete_retryable_screening_run("app-orphan", 1) is False
        assert await _run_report_counts(store, "app-orphan") == (0, 1)

        # 可重试失败态（error）且无交付物：正常清理运行行与旧报告
        await _seed_run_and_report(store, "app-error", "error")
        assert await store.delete_retryable_screening_run("app-error", 1) is True
        assert await _run_report_counts(store, "app-error") == (0, 0)

        # 无运行行且无报告：幂等返回 False
        assert await store.delete_retryable_screening_run("app-empty", 1) is False
    finally:
        await store.close()


def test_decode_screening_job_row_tolerates_bad_json():
    row = _decode_screening_job_row(
        {
            "job_id": "sj:x",
            "application_id": "app-x",
            "run_version": 1,
            "action": "screen",
            "status": "queued",
            "progress_json": "not-json",
            "request_json": "[1,2]",
            "attempt": 0,
            "recovery_count": 0,
        }
    )
    assert row["progress"] == {}
    assert row["request"] == {}