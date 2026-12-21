"""A2：worker 模式、设置解析、关停与节点协作式取消接线。"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.db import BusinessStore
from app.core.settings import load_settings
from app.engine import step_recorder
from app.engine.service import EngineResult
from app.services.job_cancel import ScreeningJobCancelled, job_cancel_scope
from app.services.screening_jobs import ScreeningJobManager
from tests.a2_fakes import FakeEngine

pytestmark = [pytest.mark.a2_contract, pytest.mark.integration]


async def _wait_job_status(store: BusinessStore, job_id: str, statuses: tuple[str, ...], timeout: float = 5.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        job = await store.get_screening_job(job_id)
        if job is not None and job.get("status") in statuses:
            return job
        await asyncio.sleep(0.05)
    raise AssertionError(f"job {job_id} 未在 {timeout}s 内进入 {statuses}，当前={await store.get_screening_job(job_id)}")


def test_settings_screening_jobs_mode_and_worker_clamp(monkeypatch):
    monkeypatch.setenv("SCREENING_JOBS_MODE", "worker")
    monkeypatch.setenv("SCREENING_WORKERS", "99")
    monkeypatch.setenv("SCREENING_JOB_HEARTBEAT_SECONDS", "3.5")
    monkeypatch.setenv("SCREENING_JOB_LEASE_SECONDS", "12")
    monkeypatch.setenv("SCREENING_GRACEFUL_SHUTDOWN_SECONDS", "50")
    settings = load_settings()
    assert settings.screening_jobs_mode == "worker"
    assert settings.screening_worker_count == 8  # clamp 1..8
    assert settings.screening_job_heartbeat_seconds == 3.5
    assert settings.screening_job_lease_seconds == 12.0
    assert settings.screening_graceful_shutdown_seconds == 50.0
    monkeypatch.setenv("SCREENING_WORKERS", "0")
    assert load_settings().screening_worker_count == 1
    for key in (
        "SCREENING_JOBS_MODE",
        "SCREENING_WORKERS",
        "SCREENING_JOB_HEARTBEAT_SECONDS",
        "SCREENING_JOB_LEASE_SECONDS",
        "SCREENING_GRACEFUL_SHUTDOWN_SECONDS",
    ):
        monkeypatch.delenv(key, raising=False)
    defaults = load_settings()
    assert defaults.screening_jobs_mode == "worker"
    assert defaults.screening_worker_count == 2


async def test_worker_mode_submit_queues_and_background_executes(tmp_path: Path):
    store = await BusinessStore.open(tmp_path / "worker.sqlite")
    app_id = "app-worker"
    values = {
        "application_id": app_id,
        "run_version": 1,
        "status": "awaiting_hr",
        "job": {"job_id": "job-1"},
        "resume_doc_id": "doc-1",
        "match_report": {"total": 80, "decision_suggestion": "通过"},
    }
    snap = SimpleNamespace(
        values=values,
        interrupts=(SimpleNamespace(value={"gate": "hr_gate", "application_id": app_id, "run_version": 1}),),
    )
    engine = FakeEngine(store, snapshots={(app_id, 1): snap})
    engine.resume_result = EngineResult(
        thread_id=f"screen:{app_id}:v1",
        interrupted=False,
        interrupt_payload=None,
        status="completed",
        state={
            "application_id": app_id,
            "run_version": 1,
            "status": "completed",
            "job": {"job_id": "job-1"},
            "resume_doc_id": "doc-1",
            "match_report": {"total": 80},
        },
    )
    settings = replace(load_settings(), screening_jobs_mode="worker", screening_worker_count=2)
    manager = ScreeningJobManager(
        engine,
        settings,
        mode="worker",
        worker_count=2,
        poll_interval=0.05,
        cancel_poll_interval=0.02,
        graceful_shutdown_seconds=2.0,
    )
    await manager.start()
    try:
        assert len(manager._worker_tasks) == 2
        assert all(not t.done() for t in manager._worker_tasks)
        job, idem = await manager.submit(
            action="decision_pass",
            application_id=app_id,
            run_version=1,
            request={
                "decision_payload": {
                    "application_id": app_id,
                    "run_version": 1,
                    "decision": "通过",
                    "reason": "通过",
                    "operator": "hr",
                },
                "trace_id": "trace-worker",
            },
        )
        assert idem is False
        # 异步契约：submit 立即返回 queued，不等待业务完成
        assert job["status"] == "queued"
        done = await _wait_job_status(store, job["job_id"], ("succeeded", "failed"))
        assert [c[0] for c in engine.calls] == ["resume"]
        if done["status"] == "failed":
            # FakeEngine 的 resume 返回 completed 但未写题单；若实现要求题单锁版，则按失败暴露
            assert done["error_code"] == "PROJECTION_FAILED"
    finally:
        await manager.stop()
        await store.close()
    assert manager._started is False
    assert manager._worker_tasks == []


async def test_worker_stop_is_graceful_and_cancels_pollers(tmp_path: Path):
    store = await BusinessStore.open(tmp_path / "stop.sqlite")
    try:
        engine = FakeEngine(store)
        settings = replace(load_settings(), screening_jobs_mode="worker")
        manager = ScreeningJobManager(
            engine,
            settings,
            mode="worker",
            worker_count=1,
            poll_interval=0.05,
            graceful_shutdown_seconds=0.5,
        )
        await manager.start()
        await asyncio.sleep(0.1)
        await manager.stop()
        assert manager._started is False
        assert manager._poller_task is None
        assert manager._cancel_watch_task is None
        assert manager._recovery_task is None
        # 停止后可再次 start（幂等可恢复）
        await manager.start()
        assert len(manager._worker_tasks) == 1
        await manager.stop()
    finally:
        await store.close()


async def test_wrap_node_with_recorder_checks_job_cancel_at_boundaries():
    class _Store:
        async def record_step_run(self, *args, **kwargs):  # noqa: ANN002, ANN003
            return None

    called = {"node": 0}

    async def node_fn(state):
        called["node"] += 1
        return {"ok": True}

    wrapped = step_recorder.wrap_node_with_recorder("extract_profile", node_fn, store=_Store())
    state = {"application_id": "app-x", "run_version": 1, "rerun_count": 0}
    # 进入节点前已取消：不执行节点，抛 ScreeningJobCancelled
    event = asyncio.Event()
    event.set()
    with pytest.raises(ScreeningJobCancelled):
        with job_cancel_scope(event):
            await wrapped(state)
    assert called["node"] == 0
    # 执行完节点后已取消：同样抛出，避免把结果继续传给后续节点
    event2 = asyncio.Event()

    async def cancel_during(state):
        called["node"] += 1
        event2.set()
        return {"ok": True}

    wrapped2 = step_recorder.wrap_node_with_recorder("extract_profile", cancel_during, store=_Store())
    with pytest.raises(ScreeningJobCancelled):
        with job_cancel_scope(event2):
            await wrapped2(state)
    assert called["node"] == 1