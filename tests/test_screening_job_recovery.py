"""A2：启动恢复决策表（只补投影/不重跑终态/冲突终态不得标成功/续跑/取消）。"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from app.core.db import BusinessStore
from app.core.settings import load_settings
from app.engine.service import EngineResult
from app.services.screening_jobs import ScreeningJobManager
from tests.a2_fakes import FakeEngine, snapshot_with_interrupt

pytestmark = [pytest.mark.a2_contract, pytest.mark.integration]


async def _setup(tmp_path: Path, snapshots=None):
    store = await BusinessStore.open(tmp_path / "recover.sqlite")
    engine = FakeEngine(store, snapshots=snapshots)
    settings = replace(load_settings(), screening_jobs_mode="worker")
    manager = ScreeningJobManager(engine, settings, mode="worker", poll_interval=0.05)
    return store, engine, manager


async def _seed_running_job(store: BusinessStore, *, job_id: str, app_id: str, action: str, request: dict):
    row, _ = await store.create_screening_job(
        job_id=job_id,
        application_id=app_id,
        run_version=1,
        action=action,
        request=request,
    )
    assert await store.claim_screening_job(job_id, lease_seconds=30) is True
    assert row["status"] == "queued"
    return await store.get_screening_job(job_id)


async def test_recover_screen_hr_gate_snapshot_only_projects_without_restart(tmp_path: Path):
    app_id = "app-rec-gate"
    values = {
        "application_id": app_id,
        "run_version": 1,
        "status": "awaiting_hr",
        "job": {"job_id": "job-1"},
        "resume_doc_id": "doc-1",
        "match_report": {"total": 88, "decision_suggestion": "通过"},
    }
    store, engine, manager = await _setup(
        tmp_path, snapshots={(app_id, 1): snapshot_with_interrupt(values)}
    )
    try:
        job = await _seed_running_job(
            store,
            job_id="sj:rec-gate:v1:screen:a",
            app_id=app_id,
            action="screen",
            request={"job_id": "job-1", "resume_doc_id": "doc-1", "trace_id": "t1"},
        )
        # 模拟“图已到 hr_gate 但运行行尚未投影”
        assert await store.get_run(app_id, 1) is None
        recovered = await manager.recover_stale_jobs()
        assert recovered == [job["job_id"]]
        done = await store.get_screening_job(job["job_id"])
        assert done["status"] == "succeeded"
        assert done["attempt"] == 2 and done["recovery_count"] == 1
        assert done["progress"]["recovered"] is True
        run = await store.get_run(app_id, 1)
        assert run is not None and run["status"] == "awaiting_hr"
        assert float(run["total"]) == 88
        assert [c[0] for c in engine.calls] == []  # 绝不重新 start/调用 LLM
    finally:
        await store.close()


async def test_recover_terminal_snapshot_projects_missing_row_without_rerun(tmp_path: Path):
    app_id = "app-rec-terminal"
    values = {
        "application_id": app_id,
        "run_version": 1,
        "status": "rejected_hard_gate",
        "job": {"job_id": "job-1"},
        "resume_doc_id": "doc-1",
        "terminal_payload": {"error": "HARD_GATE_EDU"},
    }
    store, engine, manager = await _setup(
        tmp_path, snapshots={(app_id, 1): type("Snap", (), {"values": values, "interrupts": ()})()}
    )
    try:
        job = await _seed_running_job(
            store,
            job_id="sj:rec-term:v1:screen:a",
            app_id=app_id,
            action="screen",
            request={"job_id": "job-1", "resume_doc_id": "doc-1"},
        )
        # 业务行提前存在（常见窗口：persist 写成功但 job 未收尾）
        await store.upsert_run(app_id, 1, status="rejected_hard_gate", job_id="job-1", resume_doc_id="doc-1")
        await manager.recover_stale_jobs()
        done = await store.get_screening_job(job["job_id"])
        assert done["status"] == "succeeded"
        assert engine.calls == []
        run = await store.get_run(app_id, 1)
        assert run["status"] == "rejected_hard_gate"
    finally:
        await store.close()


async def test_recover_conflict_terminal_marks_failed_not_success(tmp_path: Path):
    app_id = "app-rec-conflict"
    values = {
        "application_id": app_id,
        "run_version": 1,
        "status": "rejected_by_hr",
        "reject_outcome": "conflict",
        "job": {"job_id": "job-1"},
        "resume_doc_id": "doc-1",
    }
    store, engine, manager = await _setup(
        tmp_path, snapshots={(app_id, 1): type("Snap", (), {"values": values, "interrupts": ()})()}
    )
    try:
        job = await _seed_running_job(
            store,
            job_id="sj:rec-conflict:v1:decision_reject:a",
            app_id=app_id,
            action="decision_reject",
            request={
                "decision_payload": {
                    "application_id": app_id,
                    "run_version": 1,
                    "decision": "驳回",
                    "reason": "x",
                    "rerun_from": "match_draft",
                },
                "trace_id": "t",
            },
        )
        await manager.recover_stale_jobs()
        done = await store.get_screening_job(job["job_id"])
        assert done["status"] == "failed"
        assert done["error_code"] == "RUN_VERSION_CONFLICT"
        assert done["progress"]["recovered"] is True
        assert engine.calls == []
    finally:
        await store.close()


async def test_recover_nonterminal_no_interrupt_continues_once(tmp_path: Path):
    app_id = "app-rec-continue"
    # 线程有 state 但无 interrupt（节点边界中断）：恢复应 ainvoke(None) 续跑一次
    values = {"application_id": app_id, "run_version": 1, "status": "pending", "job": {"job_id": "job-1"}}
    snap = type("Snap", (), {"values": values, "interrupts": ()})()
    store, engine, manager = await _setup(tmp_path, snapshots={(app_id, 1): snap})
    try:
        await store.upsert_run(app_id, 1, status="pending", job_id="job-1", resume_doc_id="doc-1")
        # 模拟 persist_and_notify 已先落终态行、但 job 尚未收尾的窗口
        await store.upsert_run(app_id, 1, status="rejected_hard_gate", job_id="job-1", resume_doc_id="doc-1")
        engine.continue_result = EngineResult(
            thread_id="thread",
            interrupted=False,
            interrupt_payload=None,
            status="rejected_hard_gate",
            state={"application_id": app_id, "run_version": 1, "status": "rejected_hard_gate"},
        )
        job = await _seed_running_job(
            store,
            job_id="sj:rec-cont:v1:screen:a",
            app_id=app_id,
            action="screen",
            request={"job_id": "job-1", "resume_doc_id": "doc-1"},
        )
        await manager.recover_stale_jobs()
        done = await store.get_screening_job(job["job_id"])
        assert done["status"] == "succeeded"
        assert [c[0] for c in engine.calls] == ["continue_run"]
        assert len(engine.calls) == 1
        run = await store.get_run(app_id, 1)
        assert run["status"] == "rejected_hard_gate"
    finally:
        await store.close()


async def test_recover_cancelled_job_is_cancelled_without_continue(tmp_path: Path):
    app_id = "app-rec-cancel"
    values = {"application_id": app_id, "run_version": 1, "status": "pending", "job": {"job_id": "job-1"}}
    snap = type("Snap", (), {"values": values, "interrupts": ()})()
    store, engine, manager = await _setup(tmp_path, snapshots={(app_id, 1): snap})
    try:
        await store.upsert_run(app_id, 1, status="pending", job_id="job-1", resume_doc_id="doc-1")
        job = await _seed_running_job(
            store,
            job_id="sj:rec-cancel:v1:screen:a",
            app_id=app_id,
            action="screen",
            request={"job_id": "job-1", "resume_doc_id": "doc-1"},
        )
        await store.request_cancel_screening_job(job["job_id"])
        await manager.recover_stale_jobs()
        done = await store.get_screening_job(job["job_id"])
        assert done["status"] == "cancelled"
        assert done["progress"]["recovered"] is True
        assert engine.calls == []
    finally:
        await store.close()