"""A2：场景一异步任务队列（screening_jobs）+ 单进程 asyncio worker。

约定：
- 单一真相：任务/队列状态在 screening_jobs；screening_runs 仍由 graph / engine 投影。
- inline 模式：POST 返回 202 + job_id，但任务在本次请求内同步执行完（供自动化测试确定性验收）。
- worker 模式：进程内 N 个 asyncio worker + asyncio.Queue 唤醒 + 1s DB 轮询兜底；
  单 uvicorn 进程约束由 runbook 固化（run_guard / BusinessStore / config L1 都是进程内原语）。
- 不在此模块写业务终态：所有业务写入仍走 engine.start/resume/record_awaiting_hr_run 与图节点。
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from app.core.db import (
    BusinessStore,
    RunVersionConflictError,
    ScreeningJobActiveError,
    ScreeningJobIdempotencyConflictError,
)
from app.core.redaction import redact_text
from app.core.stage_tracker import register_stage_listener, unregister_stage_listener
from app.core.settings import Settings
from app.domain.enums import RunStatus
from app.engine.service import EngineResult, ScreeningEngine, thread_id_for
from app.services.job_cancel import (
    ScreeningJobCancelled,
    check_job_cancelled,
    job_cancel_scope,
)

logger = logging.getLogger(__name__)

ACTIVE_JOB_STATUSES: tuple[str, ...] = ("queued", "running")
FINAL_RUN_STATUSES: frozenset[str] = frozenset(
    {
        RunStatus.AWAITING_HR.value,
        RunStatus.REJECTED_BY_HR.value,
        RunStatus.REJECTED_HARD_GATE.value,
        RunStatus.NEEDS_MANUAL_EDUCATION.value,
        RunStatus.UNQUALIFIED.value,
        RunStatus.COMPLETED.value,
        RunStatus.ERROR.value,
    }
)
# 可交付/只读业务终态：已有这些运行行或 checkpoint 状态时必须按 SCREENING_EXISTS 拒绝重试。
# error 不在此列：上一轮首筛 failed/cancelled 或运行行 error 时允许重跑。
DELIVERABLE_RUN_STATUSES: frozenset[str] = frozenset(
    {
        RunStatus.AWAITING_HR.value,
        RunStatus.REJECTED_BY_HR.value,
        RunStatus.REJECTED_HARD_GATE.value,
        RunStatus.NEEDS_MANUAL_EDUCATION.value,
        RunStatus.UNQUALIFIED.value,
        RunStatus.COMPLETED.value,
    }
)


def is_retryable_screen_attempt(
    run_row: dict[str, Any] | None, latest_screen_job: dict[str, Any] | None
) -> bool:
    """判断同 (application_id, v1) 是否允许重试首筛（API 预检与 worker 清理共用口径）。

    - 运行行处于可交付终态（awaiting_hr/completed/rejected_* 等）→ 不可重试；
    - 最近一次 screen 任务 failed/cancelled 且运行行不是可交付终态 → 可重试；
    - 运行行 status=error（图级失败）→ 可重试（即使该任务本身投影为 succeeded）；
    - 其余（无失败任务、活跃任务由调用方先以 SCREENING_JOB_ACTIVE 拒绝）→ 不可重试。
    """
    run_status = str((run_row or {}).get("status") or "")
    if run_status in DELIVERABLE_RUN_STATUSES:
        return False
    latest_status = str((latest_screen_job or {}).get("status") or "")
    if latest_status in ("failed", "cancelled"):
        return True
    return run_status == RunStatus.ERROR.value


class ProjectionFailedError(RuntimeError):
    code = "PROJECTION_FAILED"


class ScreeningJobExecuteError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def job_api_status(job: dict[str, Any] | None) -> str:
    """screening_jobs 状态 → API 对外状态（running+cancel_requested_at = cancelling）。"""
    if not job:
        return ""
    status = str(job.get("status") or "")
    if status == "running" and job.get("cancel_requested_at"):
        return "cancelling"
    if status == "failed":
        return "error"
    return status


def job_public_view(
    job: dict[str, Any], *, review_stage: str = "preliminary", idempotent: bool | None = None
) -> dict[str, Any]:
    """任务对外的安全字段（不含 request_json 中的原文/理由等内部载荷）。"""
    view: dict[str, Any] = {
        "job_id": job.get("job_id"),
        "application_id": job.get("application_id"),
        "run_version": int(job.get("run_version") or 1),
        "action": job.get("action"),
        "status": job_api_status(job),
        "job_status": job.get("status"),
        "stage": job.get("stage") or "",
        "review_stage": review_stage,
        "progress": dict(job.get("progress") or {}),
        "cancel_requested_at": job.get("cancel_requested_at"),
        "attempt": int(job.get("attempt") or 0),
        "recovery_count": int(job.get("recovery_count") or 0),
        "created_at": job.get("created_at") or "",
        "started_at": job.get("started_at") or "",
        "finished_at": job.get("finished_at") or "",
        "updated_at": job.get("updated_at") or "",
    }
    if job.get("error_code") or job.get("error_message"):
        code = str(job.get("error_code") or "SCREENING_JOB_FAILED")
        message = redact_text(str(job.get("error_message") or ""), max_len=500)
        view["error_code"] = code
        view["error_message"] = message
        view["error"] = {"code": code, "message": message}
    if idempotent is not None:
        view["idempotent"] = bool(idempotent)
    return view


class ScreeningJobManager:
    """单进程任务管理器：入队、worker 领取、恢复、取消、优雅关停。"""

    def __init__(
        self,
        engine: ScreeningEngine,
        settings: Settings,
        *,
        object_store: Any = None,
        mode: str | None = None,
        worker_count: int | None = None,
        heartbeat_seconds: float | None = None,
        lease_seconds: float | None = None,
        graceful_shutdown_seconds: float | None = None,
        poll_interval: float = 1.0,
        cancel_poll_interval: float = 0.1,
    ) -> None:
        self.engine = engine
        self.settings = settings
        self.object_store = object_store
        self.mode = str(mode or getattr(settings, "screening_jobs_mode", "worker") or "worker").strip().lower()
        if self.mode not in ("inline", "worker"):
            self.mode = "worker"
        self.worker_count = max(
            1, int(worker_count if worker_count is not None else getattr(settings, "screening_worker_count", 2))
        )
        self.heartbeat_seconds = float(
            heartbeat_seconds
            if heartbeat_seconds is not None
            else getattr(settings, "screening_job_heartbeat_seconds", 10.0)
        )
        self.lease_seconds = float(
            lease_seconds
            if lease_seconds is not None
            else getattr(settings, "screening_job_lease_seconds", 30.0)
        )
        self.graceful_shutdown_seconds = float(
            graceful_shutdown_seconds
            if graceful_shutdown_seconds is not None
            else getattr(settings, "screening_graceful_shutdown_seconds", 75.0)
        )
        self.poll_interval = max(0.05, float(poll_interval))
        self.cancel_poll_interval = max(0.02, float(cancel_poll_interval))
        self._queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        self._worker_tasks: list[asyncio.Task[Any]] = []
        self._poller_task: asyncio.Task[Any] | None = None
        self._cancel_watch_task: asyncio.Task[Any] | None = None
        self._recovery_task: asyncio.Task[Any] | None = None
        self._started = False
        self._stopping = False
        self._active_events: dict[str, asyncio.Event] = {}
        self._active_scopes: dict[tuple[str, int], str] = {}
        self._stage_tasks: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------------ #
    # 生命周期
    # ------------------------------------------------------------------ #
    @property
    def store(self) -> BusinessStore:
        if self.engine.store is None:
            raise RuntimeError("ScreeningJobManager 需要先 await engine.open()")
        return self.engine.store

    async def start(self) -> "ScreeningJobManager":
        if self._started:
            return self
        self._started = True
        self._stopping = False
        register_stage_listener(self._on_stage_change)
        if self.mode == "inline":
            return self
        self._worker_tasks = [
            asyncio.create_task(self._worker_loop(i), name=f"screening-job-worker-{i}")
            for i in range(self.worker_count)
        ]
        self._poller_task = asyncio.create_task(self._poll_loop(), name="screening-job-poller")
        self._cancel_watch_task = asyncio.create_task(
            self._cancel_watch_loop(), name="screening-job-cancel-watch"
        )
        # 启动恢复：所有孤儿 running 任务（单进程启动时旧进程已不存在，全部按恢复表处理）；
        # queued 任务由 poller 立即扫描入队。
        self._recovery_task = asyncio.create_task(
            self.recover_stale_jobs(), name="screening-job-recovery"
        )
        await self._enqueue_queued_jobs()
        return self

    async def stop(self) -> None:
        if not self._started:
            return
        self._stopping = True
        unregister_stage_listener(self._on_stage_change)
        if self.mode != "inline":
            # 停止认领新任务：唤醒所有 worker 让它们退出等待，已在执行的继续等当前节点完成
            for _ in self._worker_tasks:
                self._queue.put_nowait(("stop", ""))
            tasks = [t for t in [*self._worker_tasks, self._recovery_task] if t is not None]
            if tasks:
                try:
                    await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=self.graceful_shutdown_seconds)
                except asyncio.TimeoutError:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
            loop_tasks = [t for t in (self._poller_task, self._cancel_watch_task) if t is not None]
            if loop_tasks:
                # 轮询循环在每个迭代检查 _stopping 后自然退出；优先等它们完成当前 DB 查询，
                # 避免取消 aiosqlite 在途查询导致后台线程在事件循环关闭后回调。
                try:
                    await asyncio.wait_for(
                        asyncio.gather(*loop_tasks, return_exceptions=True),
                        timeout=max(0.2, self.poll_interval + self.cancel_poll_interval + 0.2),
                    )
                except asyncio.TimeoutError:
                    for task in loop_tasks:
                        task.cancel()
                    await asyncio.gather(*loop_tasks, return_exceptions=True)
            for task in list(self._stage_tasks):
                task.cancel()
            await asyncio.gather(*list(self._stage_tasks), return_exceptions=True)
        self._worker_tasks = []
        self._poller_task = None
        self._cancel_watch_task = None
        self._recovery_task = None
        self._active_events.clear()
        self._active_scopes.clear()
        self._stage_tasks.clear()
        self._started = False

    # ------------------------------------------------------------------ #
    # 入队 / 取消
    # ------------------------------------------------------------------ #
    async def submit(
        self,
        *,
        action: str,
        application_id: str,
        run_version: int,
        request: dict[str, Any],
        idempotency_key: str | None = None,
        request_hash: str | None = None,
        trace_id: str = "",
        job_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """创建任务并唤醒 worker；inline 模式下在本次调用内同步执行完。"""
        jid = job_id or f"sj:{application_id}:v{int(run_version)}:{action}:{uuid.uuid4().hex[:8]}"
        job, idempotent = await self.store.create_screening_job(
            job_id=jid,
            application_id=application_id,
            run_version=int(run_version),
            action=action,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            request=request,
            trace_id=trace_id,
            lease_seconds=self.lease_seconds,
        )
        if idempotent:
            return job, True
        if self.mode == "inline":
            await self._run_claimed_inline(job["job_id"])
            fresh = await self.store.get_screening_job(job["job_id"]) or job
            return fresh, False
        self._notify("run", job["job_id"])
        return job, False

    def _notify(self, kind: str, job_id: str) -> None:
        try:
            self._queue.put_nowait((kind, job_id))
        except asyncio.QueueFull:  # pragma: no cover - 无界队列
            pass

    async def cancel_job(self, job_id: str) -> dict[str, Any] | None:
        """写取消请求并唤醒同进程正在执行的任务。"""
        job = await self.store.request_cancel_screening_job(job_id)
        if job is not None and job.get("status") == "running":
            event = self._active_events.get(job_id)
            if event is not None:
                event.set()
        return job

    async def _run_claimed_inline(self, job_id: str) -> None:
        claimed = await self.store.claim_screening_job(job_id, lease_seconds=self.lease_seconds)
        if not claimed:
            return
        job = await self.store.get_screening_job(job_id)
        if job is None:
            return
        await self._execute_claimed_job(job)

    async def _enqueue_queued_jobs(self) -> None:
        jobs = await self.store.list_screening_jobs(statuses=("queued",))
        for job in jobs:
            self._notify("run", str(job.get("job_id") or ""))

    # ------------------------------------------------------------------ #
    # worker / poller / heartbeat / cancel watch
    # ------------------------------------------------------------------ #
    async def _worker_loop(self, index: int) -> None:
        while not self._stopping:
            try:
                kind, job_id = await asyncio.wait_for(self._queue.get(), timeout=self.poll_interval)
            except asyncio.TimeoutError:
                job = await self._claim_next_queued()
                if job is not None:
                    await self._execute_claimed_job(job)
                continue
            except asyncio.CancelledError:
                break
            if kind == "stop" or self._stopping:
                break
            if kind == "recover":
                await self._recover_one(job_id)
            elif kind == "run" and job_id:
                claimed = await self.store.claim_screening_job(job_id, lease_seconds=self.lease_seconds)
                if claimed:
                    job = await self.store.get_screening_job(job_id)
                    if job is not None:
                        await self._execute_claimed_job(job)

    async def _poll_loop(self) -> None:
        while not self._stopping:
            try:
                await asyncio.sleep(self.poll_interval)
                if self._stopping:
                    break
                await self._enqueue_queued_jobs()
                # 兜底：租约过期的 running（例如旧进程被强杀后新进程运行期间）按恢复表处理
                stale = await self.store.list_stale_running_jobs()
                for job in stale:
                    self._notify("recover", str(job.get("job_id") or ""))
            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001 - 轮询兜底不得因单次 DB 异常退出
                logger.warning("screening job poller error: %s", redact_text(str(exc), 200))

    async def _cancel_watch_loop(self) -> None:
        while not self._stopping:
            try:
                await asyncio.sleep(self.cancel_poll_interval)
                for job_id, event in list(self._active_events.items()):
                    if event.is_set():
                        continue
                    try:
                        if await self.store.is_screening_job_cancel_requested(job_id):
                            event.set()
                    except Exception:  # noqa: BLE001
                        continue
            except asyncio.CancelledError:
                break

    async def _claim_next_queued(self) -> dict[str, Any] | None:
        jobs = await self.store.list_screening_jobs(statuses=("queued",))
        for job in jobs:
            job_id = str(job.get("job_id") or "")
            if not job_id:
                continue
            if await self.store.claim_screening_job(job_id, lease_seconds=self.lease_seconds):
                return await self.store.get_screening_job(job_id)
        return None

    async def _heartbeat_loop(self, job_id: str, attempt: int, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                ok = await self.store.heartbeat_screening_job(
                    job_id, attempt=attempt, lease_seconds=self.lease_seconds
                )
                if not ok:
                    break
                try:
                    await asyncio.wait_for(stop.wait(), timeout=max(0.05, self.heartbeat_seconds))
                except asyncio.TimeoutError:
                    continue
            except asyncio.CancelledError:
                break
            except Exception:  # noqa: BLE001
                try:
                    await asyncio.wait_for(stop.wait(), timeout=max(0.05, self.heartbeat_seconds))
                except asyncio.TimeoutError:
                    continue

    def _on_stage_change(self, snapshot: dict[str, Any]) -> None:
        scope = (str(snapshot.get("scope_id") or ""), int(snapshot.get("version") or 0))
        job_id = self._active_scopes.get(scope)
        if not job_id:
            return
        stage = str(snapshot.get("stage") or "")
        if not stage:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._persist_stage(job_id, stage))
        self._stage_tasks.add(task)
        task.add_done_callback(self._stage_tasks.discard)

    async def _persist_stage(self, job_id: str, stage: str) -> None:
        try:
            await self.store.update_screening_job_stage(job_id, stage)
        except Exception:  # noqa: BLE001 - 阶段同步失败不影响主流程
            return

    # ------------------------------------------------------------------ #
    # 执行与收尾
    # ------------------------------------------------------------------ #
    async def _execute_claimed_job(self, job: dict[str, Any]) -> None:
        job_id = str(job.get("job_id") or "")
        attempt = int(job.get("attempt") or 0)
        app_id = str(job.get("application_id") or "")
        run_version = int(job.get("run_version") or 1)
        action = str(job.get("action") or "")
        cancel_event = asyncio.Event()
        self._active_events[job_id] = cancel_event
        self._active_scopes[(app_id, run_version)] = job_id
        hb_stop = asyncio.Event()
        hb_task = asyncio.create_task(self._heartbeat_loop(job_id, attempt, hb_stop))
        try:
            if await self.store.is_screening_job_cancel_requested(job_id):
                cancel_event.set()
            with job_cancel_scope(cancel_event):
                if action == "screen":
                    await self._execute_screen(job)
                elif action == "decision_pass":
                    await self._execute_decision(job, expect_reject=False)
                elif action == "decision_reject":
                    await self._execute_decision(job, expect_reject=True)
                else:
                    raise ScreeningJobExecuteError("UNKNOWN_ACTION", f"未知 action: {action}")
        except ScreeningJobCancelled:
            await self.store.finish_screening_job(
                job_id,
                status="cancelled",
                attempt=attempt,
                stage="cancelled",
                progress={"cancelled": True},
            )
        except RunVersionConflictError as exc:
            await self.store.finish_screening_job(
                job_id,
                status="failed",
                attempt=attempt,
                error_code="RUN_VERSION_CONFLICT",
                error_message=redact_text(str(exc), 500),
            )
        except ScreeningJobExecuteError as exc:
            # 若终态已经在取消前落定，按终态优先规则不回滚；否则 failed
            await self.store.finish_screening_job(
                job_id,
                status="failed",
                attempt=attempt,
                error_code=exc.code,
                error_message=redact_text(str(exc), 500),
            )
        except Exception as exc:  # noqa: BLE001 - worker 边界统一落 failed（脱敏）
            code = str(getattr(exc, "code", "") or type(exc).__name__ or "SCREENING_JOB_FAILED")
            if isinstance(exc, ProjectionFailedError):
                code = "PROJECTION_FAILED"
            await self.store.finish_screening_job(
                job_id,
                status="failed",
                attempt=attempt,
                error_code=code,
                error_message=redact_text(str(exc), 500),
            )
        else:
            fresh = await self.store.get_screening_job(job_id)
            cancel_requested = bool(fresh and fresh.get("cancel_requested_at"))
            await self.store.finish_screening_job(
                job_id,
                status="succeeded",
                attempt=attempt,
                stage="done",
                cancel_ignored=cancel_requested,
            )
        finally:
            hb_stop.set()
            hb_task.cancel()
            await asyncio.gather(hb_task, return_exceptions=True)
            self._active_events.pop(job_id, None)
            self._active_scopes.pop((app_id, run_version), None)

    async def _project_awaiting_with_retry(self, result: EngineResult, *, attempts: int = 2) -> None:
        last_exc: Exception | None = None
        for _ in range(max(1, attempts)):
            try:
                ok = await self.engine.record_awaiting_hr_run(result)
                state = result.state or {}
                payload = result.interrupt_payload or {}
                app_id = str(state.get("application_id") or payload.get("application_id") or "")
                ver = int(state.get("run_version") or payload.get("run_version") or 1)
                row = await self.store.get_run(app_id, ver) if app_id else None
                if ok and row is not None and row.get("status") == RunStatus.AWAITING_HR.value:
                    return
                last_exc = ProjectionFailedError("awaiting_hr 投影未落库")
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
        raise ProjectionFailedError(f"投影失败: {last_exc}")

    async def _verify_run_projection(self, job: dict[str, Any], result: EngineResult) -> bool:
        app_id = str(job.get("application_id") or "")
        ver = int(job.get("run_version") or 1)
        state = result.state or {}
        status = str(result.status or state.get("status") or "")
        if result.interrupted:
            payload = result.interrupt_payload or {}
            if payload.get("gate") == "hr_gate":
                await self._project_awaiting_with_retry(result)
                return True
            return False
        eff_ver = int(state.get("run_version") or ver)
        if job.get("action") == "decision_reject":
            old_row = await self.store.get_run(app_id, ver)
            if old_row is None or old_row.get("status") != RunStatus.REJECTED_BY_HR.value:
                return False
            if eff_ver == ver:
                return True
            new_row = await self.store.get_run(app_id, eff_ver)
            if new_row is None:
                return False
            if status in FINAL_RUN_STATUSES and str(new_row.get("status") or "") != status:
                return False
            return True
        row = await self.store.get_run(app_id, ver)
        if row is None:
            return False
        if str(row.get("status") or "") != status and status in FINAL_RUN_STATUSES:
            return False
        if job.get("action") == "decision_pass" and status == RunStatus.COMPLETED.value:
            sets = await self.store.list_question_sets(app_id, run_version=ver)
            if not sets or str(sets[0].get("status") or "") != "locked":
                return False
        return True

    async def _finalize_result(self, job: dict[str, Any], result: EngineResult) -> None:
        # 注意：不在这里检查取消——graph 已返回终态/awaiting_hr 时按“终态优先”收尾，
        # 由 _execute_claimed_job 的 else 分支写 succeeded + cancel_ignored；取消只在
        # 节点/Skill 边界通过 ScreeningJobCancelled 中断未完成的执行。
        ok = await self._verify_run_projection(job, result)
        if not ok:
            ok = await self._verify_run_projection(job, result)
        if not ok:
            raise ProjectionFailedError(f"终态投影核对失败: {job.get('action')} {result.status}")

    async def _build_screen_inputs(self, job: dict[str, Any]) -> tuple[str, dict[str, Any], str, str, str]:
        request = dict(job.get("request") or {})
        app_id = str(job.get("application_id") or "")
        ver = int(job.get("run_version") or 1)
        job_id_input = str(request.get("job_id") or "").strip()
        doc_id = str(request.get("resume_doc_id") or "").strip()
        if not job_id_input or not doc_id:
            raise ScreeningJobExecuteError("JOB_INPUT_MISSING", "任务缺少 job_id 或 resume_doc_id")
        job_spec = await self.store.get_job(job_id_input)
        if job_spec is None:
            raise ScreeningJobExecuteError("JOB_NOT_FOUND", f"岗位 {job_id_input} 不存在")
        doc = await self.store.get_document(doc_id)
        if doc is None:
            raise ScreeningJobExecuteError("DOCUMENT_NOT_FOUND", f"简历文档 {doc_id} 不存在")
        if doc.get("kind") != "resume":
            raise ScreeningJobExecuteError("DOCUMENT_NOT_RESUME", "筛选只接受简历文档（kind=resume）")
        if doc.get("parse_status") != "parsed":
            raise ScreeningJobExecuteError(
                "DOCUMENT_NOT_PARSED", f"简历解析状态为 {doc.get('parse_status')}，不能进入筛选"
            )
        if self.object_store is None:
            raise ScreeningJobExecuteError("OBJECT_STORE_UNAVAILABLE", "对象存储未初始化")
        try:
            text = self.object_store.get(str(doc.get("markdown_ref") or "")).decode("utf-8")
        except Exception as exc:  # noqa: BLE001
            raise ScreeningJobExecuteError(
                "DOCUMENT_CONTENT_MISSING", f"简历解析内容不可读: {redact_text(str(exc), 200)}"
            )
        trace_id = str(request.get("trace_id") or job.get("trace_id") or "")
        return app_id, job_spec, text, doc_id, trace_id  # type: ignore[return-value]

    async def _prepare_screen_retry_if_stale(self, app_id: str, ver: int) -> None:
        """重试首筛前清理旧 checkpoint 与可重试残留行（只在非可交付态时执行）。"""
        snap = await self.engine.get_snapshot(app_id, ver)
        values = getattr(snap, "values", None) if snap is not None else None
        has_snap = bool(values)
        row = await self.store.get_run(app_id, ver)
        if not has_snap and row is None:
            return
        row_status = str((row or {}).get("status") or "")
        if row_status in DELIVERABLE_RUN_STATUSES:
            raise ScreeningJobExecuteError("SCREENING_EXISTS", f"申请 {app_id} 已存在运行状态")
        interrupts = (getattr(snap, "interrupts", None) or ()) if snap is not None else ()
        if has_snap:
            snap_status = str((values or {}).get("status") or "")
            if snap_status in DELIVERABLE_RUN_STATUSES or interrupts:
                raise ScreeningJobExecuteError("SCREENING_EXISTS", f"申请 {app_id} 已存在运行状态")
        await self.engine.reset_thread(app_id, ver)
        await self.store.delete_retryable_screening_run(
            app_id, ver, snapshot_has_interrupt=bool(interrupts)
        )

    async def _execute_screen(self, job: dict[str, Any]) -> None:
        app_id = str(job.get("application_id") or "")
        ver = int(job.get("run_version") or 1)
        app_id, job_spec, text, doc_id, trace_id = await self._build_screen_inputs(job)
        check_job_cancelled()
        # 上一轮首筛 failed/cancelled（或 run status=error）后的重试：先清掉旧线程与残留行再重新 start；
        # 全新申请无快照/运行行时该函数直接返回，不触碰任何状态。
        await self._prepare_screen_retry_if_stale(app_id, ver)
        check_job_cancelled()
        result = await self.engine.start(
            app_id,
            job_spec,
            resume_text=text,
            resume_doc_id=doc_id,
            run_version=ver,
            trace_id=trace_id,
        )
        await self._finalize_result(job, result)

    async def _execute_decision(self, job: dict[str, Any], *, expect_reject: bool) -> None:
        request = dict(job.get("request") or {})
        payload = dict(request.get("decision_payload") or {})
        trace_id = str(request.get("trace_id") or job.get("trace_id") or "")
        app_id = str(job.get("application_id") or "")
        ver = int(job.get("run_version") or 1)
        action = str(job.get("action") or "")

        # 恢复/重放核对：业务已到终态则只做投影核对，不重复 resume/LLM
        old_run = await self.store.get_run(app_id, ver)
        if expect_reject and old_run is not None and old_run.get("status") == RunStatus.REJECTED_BY_HR.value:
            new_ver = int(old_run.get("active_run_version") or ver + 1)
            new_run = await self.store.get_run(app_id, new_ver)
            if new_run is not None:
                return
        if not expect_reject and old_run is not None and old_run.get("status") == RunStatus.COMPLETED.value:
            sets = await self.store.list_question_sets(app_id, run_version=ver)
            if sets and str(sets[0].get("status") or "") == "locked":
                return

        snap = await self.engine.get_snapshot(app_id, ver)
        values = getattr(snap, "values", None) if snap is not None else None
        interrupts = getattr(snap, "interrupts", None) or ()
        if values:
            status = str(values.get("status") or "")
            if status in FINAL_RUN_STATUSES and not interrupts:
                # 已终态（或冲突收尾）：交给投影核对；冲突直接失败
                if values.get("reject_outcome") == "conflict" or (
                    values.get("reject_existing") and status == RunStatus.REJECTED_BY_HR.value
                ):
                    raise RunVersionConflictError("版本冲突：旧线程已封存但新版本未成功创建")
        if not values or not interrupts:
            if values and not interrupts:
                check_job_cancelled()
                result = await self.engine.continue_run(app_id, run_version=ver, trace_id=trace_id)
            else:
                raise ScreeningJobExecuteError("THREAD_MISSING", f"线程不存在，无法执行 {action}")
        else:
            check_job_cancelled()
            result = await self.engine.resume(
                app_id, payload, run_version=ver, trace_id=trace_id
            )
        if expect_reject and result.state.get("reject_outcome") == "conflict":
            raise RunVersionConflictError("版本冲突：驳回未能安全创建新版本")
        if expect_reject and result.state.get("reject_existing") and result.status == RunStatus.PENDING.value:
            # 服务层在冲突且无既有新线程时返回合成结果
            if not result.state.get("reject_outcome"):
                raise RunVersionConflictError("版本冲突：新版本线程不可用")
        await self._finalize_result(job, result)

    # ------------------------------------------------------------------ #
    # 启动恢复
    # ------------------------------------------------------------------ #
    async def recover_stale_jobs(self) -> list[str]:
        """启动恢复：扫所有孤儿 running 任务，按恢复表 CAS 认领并处理。"""
        recovered: list[str] = []
        jobs = await self.store.list_running_screening_jobs()
        for job in jobs:
            job_id = str(job.get("job_id") or "")
            if not job_id:
                continue
            claimed = await self.store.claim_stale_screening_job(
                job_id,
                expected_attempt=int(job.get("attempt") or 0),
                lease_seconds=self.lease_seconds,
            )
            if not claimed:
                continue
            fresh = await self.store.get_screening_job(job_id)
            if fresh is None:
                continue
            await self._execute_recovered_job(fresh)
            recovered.append(job_id)
        return recovered

    async def _recover_one(self, job_id: str) -> None:
        job = await self.store.get_screening_job(job_id)
        if job is None or job.get("status") != "running":
            return
        claimed = await self.store.claim_stale_screening_job(
            job_id,
            expected_attempt=int(job.get("attempt") or 0),
            lease_seconds=self.lease_seconds,
        )
        if not claimed:
            return
        fresh = await self.store.get_screening_job(job_id)
        if fresh is not None:
            await self._execute_recovered_job(fresh)

    async def _execute_recovered_job(self, job: dict[str, Any]) -> None:
        job_id = str(job.get("job_id") or "")
        attempt = int(job.get("attempt") or 0)
        app_id = str(job.get("application_id") or "")
        ver = int(job.get("run_version") or 1)
        action = str(job.get("action") or "")
        cancel_event = asyncio.Event()
        self._active_events[job_id] = cancel_event
        self._active_scopes[(app_id, ver)] = job_id
        hb_stop = asyncio.Event()
        hb_task = asyncio.create_task(self._heartbeat_loop(job_id, attempt, hb_stop))
        try:
            if await self.store.is_screening_job_cancel_requested(job_id):
                cancel_event.set()
            with job_cancel_scope(cancel_event):
                await self._recover_job_body(job, action=action, app_id=app_id, ver=ver)
        except ScreeningJobCancelled:
            await self.store.finish_screening_job(
                job_id, status="cancelled", attempt=attempt, stage="cancelled", progress={"recovered": True}
            )
        except RunVersionConflictError as exc:
            await self.store.finish_screening_job(
                job_id,
                status="failed",
                attempt=attempt,
                error_code="RUN_VERSION_CONFLICT",
                error_message=redact_text(str(exc), 500),
                progress={"recovered": True},
            )
        except Exception as exc:  # noqa: BLE001
            code = str(getattr(exc, "code", "") or type(exc).__name__ or "SCREENING_JOB_FAILED")
            if isinstance(exc, ProjectionFailedError):
                code = "PROJECTION_FAILED"
            await self.store.finish_screening_job(
                job_id,
                status="failed",
                attempt=attempt,
                error_code=code,
                error_message=redact_text(str(exc), 500),
                progress={"recovered": True},
            )
        else:
            fresh = await self.store.get_screening_job(job_id)
            cancel_requested = bool(fresh and fresh.get("cancel_requested_at"))
            await self.store.finish_screening_job(
                job_id,
                status="succeeded",
                attempt=attempt,
                stage="done",
                progress={"recovered": True},
                cancel_ignored=cancel_requested,
            )
        finally:
            hb_stop.set()
            hb_task.cancel()
            await asyncio.gather(hb_task, return_exceptions=True)
            self._active_events.pop(job_id, None)
            self._active_scopes.pop((app_id, ver), None)

    async def _recover_job_body(
        self, job: dict[str, Any], *, action: str, app_id: str, ver: int
    ) -> None:
        snap = await self.engine.get_snapshot(app_id, ver)
        values = getattr(snap, "values", None) if snap is not None else None
        interrupts = getattr(snap, "interrupts", None) or ()
        request = dict(job.get("request") or {})
        trace_id = str(request.get("trace_id") or job.get("trace_id") or "")

        if action == "screen":
            if not values:
                # 线程无任何 state：先检查取消请求，未取消才重新 start 一次（同 application/version）
                check_job_cancelled()
                _, job_spec, text, doc_id, trace_id = await self._build_screen_inputs(job)
                result = await self.engine.start(
                    app_id,
                    job_spec,
                    resume_text=text,
                    resume_doc_id=doc_id,
                    run_version=ver,
                    trace_id=trace_id,
                )
                await self._finalize_result(job, result)
                return
            result = ScreeningEngine.result_from_snapshot(thread_id_for(app_id, ver), snap)
            if result is None:
                raise ScreeningJobExecuteError("THREAD_EMPTY", "线程快照为空")
            if result.interrupted:
                payload = result.interrupt_payload or {}
                if payload.get("gate") == "hr_gate":
                    # 只补投影，绝不重新 start、不调用 LLM
                    await self._project_awaiting_with_retry(result)
                    return
                raise ScreeningJobExecuteError("UNEXPECTED_INTERRUPT", "恢复时遇到非 hr_gate 中断")
            status = str(result.status or "")
            if status in FINAL_RUN_STATUSES:
                if result.state.get("reject_outcome") == "conflict":
                    raise RunVersionConflictError("RUN_VERSION_CONFLICT")
                # 终态：只核对/补齐投影，不得重跑
                row = await self.store.get_run(app_id, ver)
                if row is None:
                    # 图已到终态但投影缺失：按快照补写一次（不重跑图）
                    state = result.state
                    report = state.get("match_report") or {}
                    qs = state.get("question_set") or {}
                    tp = dict(state.get("terminal_payload") or {})
                    await self.store.upsert_run(
                        app_id,
                        ver,
                        status=status,
                        job_id=str((state.get("job") or {}).get("job_id") or ""),
                        resume_doc_id=str(state.get("resume_doc_id") or ""),
                        parent_run_id=str(state.get("parent_run_id") or ""),
                        active_run_version=ver,
                        rerun_count=int(state.get("rerun_count") or 0),
                        question_round=int(state.get("question_round") or 0),
                        current_question_set_id=str(qs.get("id") or tp.get("question_set_id") or "") or None,
                        total=report.get("total") if report else None,
                        decision_suggestion=str(report.get("decision_suggestion") or "") if report else None,
                        final_payload=tp,
                    )
                ok = await self._verify_run_projection(job, result)
                if not ok:
                    ok = await self._verify_run_projection(job, result)
                if not ok:
                    raise ProjectionFailedError("恢复终态投影核对失败")
                return
            # 非终态、无 interrupt（中断在节点边界）→ ainvoke(None) 续跑
            check_job_cancelled()
            result2 = await self.engine.continue_run(app_id, run_version=ver, trace_id=trace_id)
            await self._finalize_result(job, result2)
            return

        # decision_pass / decision_reject 恢复
        old_run = await self.store.get_run(app_id, ver)
        if action == "decision_reject":
            if old_run is not None and old_run.get("status") == RunStatus.REJECTED_BY_HR.value:
                new_ver = int(old_run.get("active_run_version") or ver + 1)
                new_run = await self.store.get_run(app_id, new_ver)
                if new_run is not None:
                    return
                raise RunVersionConflictError("RUN_VERSION_CONFLICT")
        if action == "decision_pass":
            if old_run is not None and old_run.get("status") == RunStatus.COMPLETED.value:
                sets = await self.store.list_question_sets(app_id, run_version=ver)
                if sets and str(sets[0].get("status") or "") == "locked":
                    return
        if not values:
            raise ScreeningJobExecuteError("THREAD_MISSING", f"恢复时线程不存在，无法执行 {action}")
        if interrupts:
            # 仍停在 hr_gate → 决策尚未生效，重新 resume（决策幂等）
            payload = dict(request.get("decision_payload") or {})
            result = await self.engine.resume(app_id, payload, run_version=ver, trace_id=trace_id)
            if action == "decision_reject" and result.state.get("reject_outcome") == "conflict":
                raise RunVersionConflictError("RUN_VERSION_CONFLICT")
            await self._finalize_result(job, result)
            return
        status = str(values.get("status") or "")
        if status in FINAL_RUN_STATUSES:
            if values.get("reject_outcome") == "conflict":
                raise RunVersionConflictError("RUN_VERSION_CONFLICT")
            result = ScreeningEngine.result_from_snapshot(thread_id_for(app_id, ver), snap)
            assert result is not None
            ok = await self._verify_run_projection(job, result)
            if not ok:
                ok = await self._verify_run_projection(job, result)
            if not ok:
                raise ProjectionFailedError("恢复决策终态投影核对失败")
            return
        result = await self.engine.continue_run(app_id, run_version=ver, trace_id=trace_id)
        await self._finalize_result(job, result)


__all__ = [
    "ACTIVE_JOB_STATUSES",
    "DELIVERABLE_RUN_STATUSES",
    "FINAL_RUN_STATUSES",
    "ProjectionFailedError",
    "ScreeningJobActiveError",
    "ScreeningJobExecuteError",
    "ScreeningJobIdempotencyConflictError",
    "ScreeningJobManager",
    "is_retryable_screen_attempt",
    "job_api_status",
    "job_public_view",
]