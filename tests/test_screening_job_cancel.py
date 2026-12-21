"""A2：协作式取消（queued 立即取消 / running 请求取消 / 事件唤醒 / 取消上下文）。"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

from app.core.db import BusinessStore
from app.core.settings import load_settings
from app.services.job_cancel import (
    ScreeningJobCancelled,
    check_job_cancelled,
    is_current_cancel_requested,
    job_cancel_scope,
    request_current_cancel,
)
from app.services.screening_jobs import ScreeningJobManager, job_api_status, job_public_view
from tests.a2_fakes import FakeEngine

pytestmark = [pytest.mark.a2_contract, pytest.mark.unit]


def test_job_cancel_scope_sets_context_event():
    assert is_current_cancel_requested() is False
    event = asyncio.Event()
    with job_cancel_scope(event):
        check_job_cancelled()
        assert is_current_cancel_requested() is False
        request_current_cancel()
        assert event.is_set() is True
        assert is_current_cancel_requested() is True
        with pytest.raises(ScreeningJobCancelled):
            check_job_cancelled()
    assert is_current_cancel_requested() is False


def test_job_public_view_maps_status_and_redacts_payload():
    row = {
        "job_id": "sj:app:v1:screen:abc",
        "application_id": "app",
        "run_version": 1,
        "action": "screen",
        "status": "running",
        "stage": "match_score",
        "progress": {"percent": 50},
        "request": {"resume_text": "不应外泄的简历原文"},
        "error_code": None,
        "error_message": None,
        "cancel_requested_at": None,
        "attempt": 1,
        "recovery_count": 0,
    }
    view = job_public_view(row)
    assert view["status"] == "running"
    assert view["review_stage"] == "preliminary"
    assert "request" not in view
    assert "不应外泄的简历原文" not in str(view)
    row["cancel_requested_at"] = "2026-12-21T12:00:00Z"
    assert job_api_status(row) == "cancelling"
    failed = {**row, "status": "failed", "error_code": "LLM_TRUNCATED", "error_message": "截断"}
    view_failed = job_public_view(failed)
    assert view_failed["status"] == "error"
    assert view_failed["error_code"] == "LLM_TRUNCATED"
    assert "截断" in view_failed["error_message"]
    succeeded = {**row, "status": "succeeded"}
    assert job_api_status(succeeded) == "succeeded"


async def test_manager_cancel_queued_and_running(tmp_path: Path):
    store = await BusinessStore.open(tmp_path / "cancel.sqlite")
    settings = replace(load_settings(), screening_jobs_mode="worker")
    engine = FakeEngine(store)
    manager = ScreeningJobManager(engine, settings, mode="worker", poll_interval=0.05)
    try:
        queued, _ = await store.create_screening_job(
            job_id="sj:c1:v1:screen:q",
            application_id="app-c1",
            run_version=1,
            action="screen",
            request={"job_id": "job", "resume_doc_id": "doc"},
        )
        out = await manager.cancel_job(queued["job_id"])
        assert out["status"] == "cancelled"
        assert job_api_status(out) == "cancelled"
        # queued 取消后释放活跃索引，可重新入队
        requeued, idem = await store.create_screening_job(
            job_id="sj:c1:v1:screen:q2",
            application_id="app-c1",
            run_version=1,
            action="screen",
            request={"job_id": "job", "resume_doc_id": "doc"},
        )
        assert idem is False
        assert await store.claim_screening_job(requeued["job_id"], lease_seconds=30) is True
        running = await store.get_screening_job(requeued["job_id"])
        active_event = asyncio.Event()
        manager._active_events[requeued["job_id"]] = active_event
        out2 = await manager.cancel_job(requeued["job_id"])
        assert out2["status"] == "running"
        assert out2["cancel_requested_at"]
        assert job_api_status(out2) == "cancelling"
        assert active_event.is_set() is True
        # 重复取消幂等（保留首次 cancel_requested_at）
        out3 = await manager.cancel_job(requeued["job_id"])
        assert out3["cancel_requested_at"] == out2["cancel_requested_at"]
        # 未知 job 返回 None
        assert await manager.cancel_job("sj:missing") is None
        # 未登记 active event 时也仅写 DB 标记（跨进程/恢复场景）
        del manager._active_events[requeued["job_id"]]
        out4 = await manager.cancel_job(requeued["job_id"])
        assert out4["status"] == "running" and out4["cancel_requested_at"]
        assert running["status"] == "running"
    finally:
        await store.close()