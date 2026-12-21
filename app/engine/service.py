"""场景一运行时服务：LangGraph + AsyncSqliteSaver + 独立 SQLite 业务库。

- thread_id = ``screen:{application_id}:v{run_version}``（跨进程可恢复）；
- ``ainvoke`` / ``astream`` 驱动，禁止 ``invoke``（R-09）；
- 图在 interrupt 之前不写任何业务库表（零副作用）；resume 之前先核对决策合法性；
- 驳回：旧版本 thread 只读终态（再 resume 抛 ``ThreadReadOnlyError``），
  服务以新 run_version 启动新 thread（parent_run_id 指向旧 thread，rerun_from 决定起点）；
- 通知类副作用经 outbox：先落库、后由 ``dispatch_notifications`` 投递，重复投递不重复通知。
"""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from app.core.config import ConfigBundle, config_snapshot_dict
from app.core.db import BusinessStore, connect_sqlite
from app.core.runtime_cache import RuntimeConfigCache, resolve_runtime_bundle
from app.core.settings import Settings
from app.domain.enums import RunStatus
from app.domain.models import JobSpec
from app.engine.graph import EngineDeps, build_screening_graph
from app.engine.step_recorder import step_trace_scope
from app.core.stage_tracker import stage_scope
from app.providers.llm import LLMProvider, create_provider
from app.skills import SkillRegistry, build_registry

RECURSION_LIMIT = 200

READ_ONLY_STATUSES: frozenset[str] = frozenset(
    {
        RunStatus.REJECTED_BY_HR.value,
        RunStatus.REJECTED_HARD_GATE.value,
        RunStatus.NEEDS_MANUAL_EDUCATION.value,
        RunStatus.UNQUALIFIED.value,
        RunStatus.COMPLETED.value,
        RunStatus.ERROR.value,
    }
)


def thread_id_for(application_id: str, run_version: int = 1) -> str:
    return f"screen:{application_id}:v{int(run_version)}"


class ThreadReadOnlyError(RuntimeError):
    """旧版本 thread 已处于只读终态（如驳回后的 rejected_by_hr），不可再 resume。"""

    code = "RUN_READ_ONLY"

    def __init__(self, thread_id: str, status: str, message: str | None = None) -> None:
        self.thread_id = thread_id
        self.status = status
        super().__init__(
            message
            or f"线程 {thread_id} 已处于只读终态 {status}，不可再 resume；"
            f"请改为 resume 新版本线程或重新发起申请"
        )


@dataclass
class EngineResult:
    thread_id: str
    interrupted: bool
    interrupt_payload: dict[str, Any] | None
    status: str | None
    state: dict[str, Any] = field(default_factory=dict)


def _extract_interrupt(result: dict[str, Any]) -> tuple[bool, dict[str, Any] | None]:
    """从 ainvoke 返回值解析中断（LangGraph 以 ``__interrupt__`` 元组携带 Interrupt 对象）。"""
    raw = result.get("__interrupt__") if isinstance(result, dict) else None
    if not raw:
        return False, None
    first = raw[0] if isinstance(raw, (list, tuple)) else raw
    value = getattr(first, "value", first)
    if isinstance(value, dict):
        return True, value
    return True, {"value": value}


def _clean_state(result: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {}
    return {k: v for k, v in result.items() if k != "__interrupt__"}


class _RunGuard:
    """同一 (application_id, run_version) 的可重入运行锁条目（仅单进程事件循环有效）。"""

    __slots__ = ("lock", "owner", "depth")

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.owner: Any = None
        self.depth = 0


class ScreeningEngine:
    """场景一筛选引擎（一个实例绑定一对业务库/检查点库；测试可传临时路径）。

    并发约定：同一 ``(application_id, run_version)`` 的 start/resume/record_awaiting_hr_run
    由 ``run_guard`` 串行化（asyncio.Lock 仅在单进程事件循环内有效；多进程部署需改用
    数据库事务/CAS 或分布式锁）。锁序固定为 engine -> store，store 写锁内不等待 LLM。
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        bundle: ConfigBundle | None = None,
        provider: LLMProvider | None = None,
        registry: SkillRegistry | None = None,
        business_db_path: str | Path | None = None,
        checkpoint_db_path: str | Path | None = None,
        config_cache: RuntimeConfigCache | None = None,
    ) -> None:
        from app.core.settings import load_settings

        self.settings = settings or load_settings()
        self.business_db_path = Path(business_db_path) if business_db_path is not None else self.settings.business_db_path
        self.checkpoint_db_path = Path(checkpoint_db_path) if checkpoint_db_path is not None else Path(self.settings.checkpoint_db_path)
        if bundle is not None:
            self.bundle = bundle
            self.config_cache = config_cache
        else:
            # 运行时配置走三级缓存（L1 内存 → L2 Redis/显式 NullCache → L3 SQLite config_items）；
            # 空库首启自动以 YAML 资产初始化 L3；已有配置只读 L3，不自动覆盖。
            self.bundle, self.config_cache = resolve_runtime_bundle(
                self.settings,
                business_db_path=self.business_db_path,
                config_dir=getattr(self.settings, "config_dir", None),
                cache=config_cache,
            )
        if provider is not None:
            self.provider = provider
        else:
            self.provider = create_provider(
                self.settings.llm_mode,
                api_key=os.environ.get("LLM_API_KEY"),
                base_url=os.environ.get("LLM_BASE_URL"),
                model=os.environ.get("LLM_MODEL"),
                timeout_seconds=float(os.environ.get("LLM_TIMEOUT_SECONDS", "60")),
                max_retries=int(os.environ.get("LLM_MAX_RETRIES", "2")),
            )
        self.registry = registry or build_registry()
        self.store: BusinessStore | None = None
        self._conn: Any = None
        self._saver: AsyncSqliteSaver | None = None
        self._graph: Any = None
        self.last_notifications: list[dict[str, Any]] = []
        self._run_guards: dict[tuple[str, int], _RunGuard] = {}

    # ------------------------------------------------------------------ #
    # 生命周期
    # ------------------------------------------------------------------ #
    async def open(self) -> "ScreeningEngine":
        timeout_ms = int(self.settings.sqlite_busy_timeout_ms)
        self.store = await BusinessStore.open(self.business_db_path, busy_timeout_ms=timeout_ms)
        self._conn = await connect_sqlite(self.checkpoint_db_path, timeout_ms)
        self._saver = AsyncSqliteSaver(self._conn)
        await self._saver.setup()
        deps = EngineDeps(
            bundle=self.bundle,
            provider=self.provider,
            registry=self.registry,
            store=self.store,
        )
        self._graph = build_screening_graph(deps).compile(checkpointer=self._saver)
        return self

    async def __aenter__(self) -> "ScreeningEngine":
        return await self.open()

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    async def close(self) -> None:
        if self._conn is not None:
            try:
                await self._conn.close()
            finally:
                self._conn = None
        if self.store is not None:
            try:
                await self.store.close()
            finally:
                self.store = None
        self._saver = None
        self._graph = None
        # C-02 锁表生命周期：close() 不获取任何 run_guard 锁，直接清空条目引用，
        # 因此不会被仍持有锁的协程阻塞；等待中的旧协程继续使用自己持有的 entry，
        # 不会卡死。清空后锁表不随申请数无界增长（单进程事件循环内有效）。
        self._run_guards.clear()

    @asynccontextmanager
    async def run_guard(self, application_id: str, run_version: int = 1):
        """按 (application_id, run_version) 串行化运行/恢复操作；同任务重入安全。"""
        key = (str(application_id or "").strip(), int(run_version))
        entry = self._run_guards.get(key)
        if entry is None:
            entry = _RunGuard()
            self._run_guards[key] = entry
        task = asyncio.current_task()
        if entry.owner is task and entry.depth > 0:
            entry.depth += 1
            try:
                yield
            finally:
                entry.depth -= 1
            return
        await entry.lock.acquire()
        entry.owner = task
        entry.depth = 1
        try:
            yield
        finally:
            entry.depth -= 1
            if entry.depth <= 0:
                entry.owner = None
                entry.depth = 0
                entry.lock.release()

    def _require(self) -> None:
        if self._graph is None or self.store is None:
            raise RuntimeError("ScreeningEngine 未打开：请使用 `async with ScreeningEngine(...)` 或先 await engine.open()")

    # ------------------------------------------------------------------ #
    # 运行
    # ------------------------------------------------------------------ #
    @staticmethod
    def _cfg(application_id: str, run_version: int) -> dict[str, Any]:
        return {
            "configurable": {"thread_id": thread_id_for(application_id, run_version)},
            "recursion_limit": RECURSION_LIMIT,
        }

    async def start(
        self,
        application_id: str,
        job: JobSpec | dict[str, Any],
        *,
        resume_text: str | None = None,
        resume_doc_id: str = "",
        resume_path: str | None = None,
        run_version: int = 1,
        trace_id: str = "",
    ) -> EngineResult:
        """启动一次筛选运行（到 hr_gate interrupt 或终态）；同 (app, version) 串行。"""
        async with self.run_guard(application_id, run_version):
            return await self._start_unlocked(
                application_id,
                job,
                resume_text=resume_text,
                resume_doc_id=resume_doc_id,
                resume_path=resume_path,
                run_version=run_version,
                trace_id=trace_id,
            )

    async def _start_unlocked(
        self,
        application_id: str,
        job: JobSpec | dict[str, Any],
        *,
        resume_text: str | None = None,
        resume_doc_id: str = "",
        resume_path: str | None = None,
        run_version: int = 1,
        trace_id: str = "",
    ) -> EngineResult:
        """启动一次筛选运行（到 hr_gate interrupt 或终态）。

        trace_id：调用方（API 请求）的 trace_id；节点审计行 step_runs.trace_id 与其一致。
        """
        self._require()
        assert self._graph is not None
        if not application_id or not application_id.strip():
            raise ValueError("application_id 必填")
        job_obj = job if isinstance(job, JobSpec) else JobSpec.model_validate(job)
        if resume_text is None and not resume_path:
            raise ValueError("必须提供 resume_text 或 resume_path")
        tid = thread_id_for(application_id, run_version)
        existing = await self._graph.aget_state({"configurable": {"thread_id": tid}})
        if existing is not None and getattr(existing, "values", None):
            raise RuntimeError(
                f"线程 {tid} 已存在运行状态：不要重复 start；待定/中断请用 resume({application_id!r}, {run_version})"
            )
        init: dict[str, Any] = {
            "thread_id": tid,
            "parent_run_id": "",
            "persona_id": None,
            "phase": "ingest",
            "next_action": "ingest_parse",
            "rerun_from": None,
            "application_id": application_id,
            "run_version": int(run_version),
            "job": job_obj.model_dump(mode="json"),
            "resume_doc_id": resume_doc_id or "",
            "resume_text": resume_text or "",
            "resume_path": resume_path or "",
            "config_snapshot": config_snapshot_dict(self.bundle),
            "parsed": None,
            "parsed_text": "",
            "llm_redacted_text": "",
            "injection_hits": [],
            "evidence_flags": [],
            "rerun_count": 0,
            "question_round": 0,
            "terminal_payload": {},
            "status": RunStatus.PENDING.value,
            "error": None,
        }
        with step_trace_scope(trace_id), stage_scope(application_id, run_version):
            result = await self._graph.ainvoke(init, config=self._cfg(application_id, run_version))
        return self._to_result(tid, result)

    async def resume(
        self,
        application_id: str,
        resume_payload: Any,
        *,
        run_version: int = 1,
        trace_id: str = "",
    ) -> EngineResult:
        """从 HR 挂起点恢复运行；同 (app, version) 串行，驳回新版本亦在锁内推进。"""
        async with self.run_guard(application_id, run_version):
            return await self._resume_unlocked(
                application_id,
                resume_payload,
                run_version=run_version,
                trace_id=trace_id,
            )

    async def _resume_unlocked(
        self,
        application_id: str,
        resume_payload: Any,
        *,
        run_version: int = 1,
        trace_id: str = "",
    ) -> EngineResult:
        """从 HR 挂起点恢复运行（trace_id 为本次恢复请求的 trace_id，写入新执行节点审计行）。

        - 旧版本只读终态（如驳回后的 v1）→ 抛 ``ThreadReadOnlyError``；
        - 非法 resume → 图内不写库，重新 interrupt（状态 awaiting_hr，payload.ok=false）；
        - 待定 → 写 awaiting_hr + outbox 后再次 interrupt；
        - 通过 → 继续出题锁版；淘汰 → 终态；
        - 驳回 → 旧 run 转只读终态（原子事务），随后以新 run_version 启动新 thread 至 hr_gate。
        """
        self._require()
        assert self._graph is not None
        tid = thread_id_for(application_id, run_version)
        cfg = {"configurable": {"thread_id": tid}}
        snapshot = await self._graph.aget_state(cfg)
        if snapshot is None or not getattr(snapshot, "values", None):
            raise RuntimeError(f"线程 {tid} 不存在运行状态，请先 start")
        values = dict(snapshot.values)
        status = values.get("status")
        interrupts = getattr(snapshot, "interrupts", None) or ()
        if status in READ_ONLY_STATUSES:
            extra = ""
            if status == RunStatus.REJECTED_BY_HR.value:
                extra = (
                    f"；该申请已被驳回，请使用新版本线程 {thread_id_for(application_id, int(run_version) + 1)}"
                )
            raise ThreadReadOnlyError(
                tid, str(status), f"线程 {tid} 已处于只读终态 {status}，不可再 resume{extra}"
            )
        if not interrupts:
            raise RuntimeError(f"线程 {tid} 当前不处于可恢复的中断点（可能已完成）")
        with step_trace_scope(trace_id), stage_scope(application_id, run_version):
            result = await self._graph.ainvoke(
                Command(resume=resume_payload),
                config=self._cfg(application_id, run_version),
            )
        res = self._to_result(tid, result)
        if not res.interrupted and res.state.get("reject_new_version"):
            new_ver = int(res.state["reject_new_version"])
            new_tid = str(res.state.get("reject_new_thread_id") or thread_id_for(application_id, new_ver))
            if res.state.get("reject_existing"):
                async with self.run_guard(application_id, new_ver):
                    existing = await self._await_existing_run(new_tid, timeout_s=5.0)
                if existing is not None:
                    return existing
                return EngineResult(
                    thread_id=new_tid,
                    interrupted=False,
                    interrupt_payload=None,
                    status=RunStatus.PENDING.value,
                    state={
                        "application_id": application_id,
                        "run_version": new_ver,
                        "thread_id": new_tid,
                        "parent_run_id": tid,
                        "status": RunStatus.PENDING.value,
                        "reject_existing": True,
                    },
                )
            async with self.run_guard(application_id, new_ver):
                seed = self._rerun_seed(application_id, new_ver, new_tid, tid, {**values, **res.state})
                with step_trace_scope(trace_id), stage_scope(application_id, new_ver):
                    result2 = await self._graph.ainvoke(seed, config=self._cfg(application_id, new_ver))
                return self._to_result(new_tid, result2)
        return res

    async def record_awaiting_hr_run(self, result: EngineResult) -> bool:
        """把 hr_gate 挂起结果投影到 screening_runs；按 (app, version) 与 start/resume 同锁。"""
        state = result.state or {}
        payload = result.interrupt_payload or {}
        app_id = str(state.get("application_id") or payload.get("application_id") or "").strip()
        if not app_id:
            return await self._record_awaiting_hr_run_unlocked(result)
        run_version = int(state.get("run_version") or payload.get("run_version") or 1)
        async with self.run_guard(app_id, run_version):
            return await self._record_awaiting_hr_run_unlocked(result)

    async def _record_awaiting_hr_run_unlocked(self, result: EngineResult) -> bool:
        """把 hr_gate 挂起结果投影到 screening_runs（API 读模型层）。

        - 图的 hr_gate 节点在 interrupt 之前保持零业务库写入（M0 契约不变）；
        - API 在 ``start`` / ``resume`` 返回挂起结果后调用本方法，将当前版本
          幂等落为 ``awaiting_hr``，供匹配报告列表/候选人列表在 HR 决策前即可见；
        - 仅处理 ``interrupted=True`` 且 gate=``hr_gate`` 的结果，其它状态不触碰；
        - 同一 ``(application_id, run_version)`` 仅占一行，重复调用只刷新状态与摘要。
        """
        self._require()
        assert self.store is not None
        if not result.interrupted:
            return False
        payload = result.interrupt_payload or {}
        if payload.get("gate") != "hr_gate":
            return False
        state = result.state or {}
        app_id = str(state.get("application_id") or payload.get("application_id") or "").strip()
        if not app_id:
            return False
        run_version = int(state.get("run_version") or payload.get("run_version") or 1)
        job_obj = state.get("job") or {}
        report = state.get("match_report") or {}
        total = payload.get("total", report.get("total"))
        suggestion = payload.get("decision_suggestion", report.get("decision_suggestion"))
        rerun_raw = payload.get("rerun_count")
        if rerun_raw is None:
            rerun_raw = state.get("rerun_count")
        await self.store.upsert_run(
            app_id,
            run_version,
            status=RunStatus.AWAITING_HR.value,
            job_id=str(payload.get("job_id") or job_obj.get("job_id") or ""),
            resume_doc_id=str(payload.get("resume_doc_id") or state.get("resume_doc_id") or ""),
            parent_run_id=str(payload.get("parent_run_id") or state.get("parent_run_id") or ""),
            active_run_version=run_version,
            rerun_count=int(rerun_raw or 0),
            total=total,
            decision_suggestion=str(suggestion) if suggestion is not None else None,
        )
        return True

    async def _await_existing_run(
        self, thread_id: str, *, timeout_s: float = 5.0
    ) -> EngineResult | None:
        """并发驳回 CAS 失败方：等待并读取已存在的新版本线程结果（幂等返回）。"""
        assert self._graph is not None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        while True:
            snap = await self._graph.aget_state({"configurable": {"thread_id": thread_id}})
            if snap is not None and getattr(snap, "values", None):
                values = dict(snap.values)
                interrupts = getattr(snap, "interrupts", None) or ()
                payload: dict[str, Any] | None = None
                if interrupts:
                    first = interrupts[0]
                    val = getattr(first, "value", first)
                    payload = val if isinstance(val, dict) else {"value": val}
                if interrupts:
                    status = RunStatus.AWAITING_HR.value
                    values["status"] = status
                else:
                    status = values.get("status")
                return EngineResult(
                    thread_id=thread_id,
                    interrupted=bool(interrupts),
                    interrupt_payload=payload,
                    status=status,
                    state=values,
                )
            if loop.time() >= deadline:
                return None
            await asyncio.sleep(0.05)

    def _rerun_seed(
        self,
        application_id: str,
        new_version: int,
        new_thread_id: str,
        old_thread_id: str,
        src: dict[str, Any],
    ) -> dict[str, Any]:
        """从旧 run 状态构造新版本 thread 的初始 state（重新进入 hr_gate）。"""
        return {
            "thread_id": new_thread_id,
            "parent_run_id": old_thread_id,
            "persona_id": None,
            "phase": "ingest",
            "next_action": "ingest_parse",
            "rerun_from": src.get("reject_rerun_from") or src.get("rerun_from") or "match_draft",
            "application_id": application_id,
            "run_version": int(new_version),
            "job": src.get("job") or {},
            "resume_doc_id": src.get("resume_doc_id") or "",
            "resume_text": "",
            "resume_path": "",
            "config_snapshot": src.get("config_snapshot") or config_snapshot_dict(self.bundle),
            "parsed": src.get("parsed"),
            "parsed_text": src.get("parsed_text") or "",
            "llm_redacted_text": src.get("llm_redacted_text") or "",
            "injection_hits": list(src.get("injection_hits") or []),
            "profile": src.get("profile"),
            "unverified_fields": list(src.get("unverified_fields") or []),
            "hard_gate": src.get("hard_gate"),
            "bonus": src.get("bonus"),
            "dimensions": None,
            "repair_attempts": 0,
            "repair_misses": [],
            "evidence_flags": [],
            "evidence_ids": [],
            "blue_review": None,
            "blue_note": "",
            "blue_failed": False,
            "reeval_done": False,
            "reflection": None,
            "reflection_unresolved": False,
            "match_report": None,
            "report_saved": False,
            "required_gaps": [],
            "gap_texts": {},
            "rerun_count": 0,
            "question_round": 0,
            "question_set": None,
            "validation_errors": [],
            "previous_errors": [],
            "terminal_payload": {},
            "status": RunStatus.PENDING.value,
            "error": None,
        }

    async def get_snapshot(self, application_id: str, run_version: int = 1) -> Any:
        self._require()
        assert self._graph is not None
        return await self._graph.aget_state({"configurable": {"thread_id": thread_id_for(application_id, run_version)}})

    async def is_at_hr_gate(self, application_id: str, run_version: int = 1) -> bool:
        """当前 checkpoint 是否确实停在 hr_gate interrupt（决策预检/恢复共用）。"""
        snap = await self.get_snapshot(application_id, run_version)
        values = getattr(snap, "values", None) if snap is not None else None
        if not values:
            return False
        interrupts = getattr(snap, "interrupts", None) or ()
        if not interrupts:
            return False
        first = interrupts[0]
        val = getattr(first, "value", first)
        payload = val if isinstance(val, dict) else {"value": val}
        return payload.get("gate") == "hr_gate"

    @staticmethod
    def result_from_snapshot(thread_id: str, snapshot: Any) -> EngineResult | None:
        """把 checkpoint 快照转换为 EngineResult（恢复/核对在 hr_gate 仅投影时使用）。"""
        values = getattr(snapshot, "values", None) if snapshot is not None else None
        if not values:
            return None
        interrupts = getattr(snapshot, "interrupts", None) or ()
        payload: dict[str, Any] | None = None
        if interrupts:
            first = interrupts[0]
            val = getattr(first, "value", first)
            payload = val if isinstance(val, dict) else {"value": val}
        state = dict(values)
        status = state.get("status")
        if interrupts and payload and payload.get("gate") == "hr_gate":
            status = RunStatus.AWAITING_HR.value
            state["status"] = status
        return EngineResult(
            thread_id=thread_id,
            interrupted=bool(interrupts),
            interrupt_payload=payload,
            status=status,
            state=state,
        )

    async def reset_thread(self, application_id: str, run_version: int = 1) -> None:
        """重试首筛前清理旧 checkpoint 线程（与 start/resume 同 (app, version) 锁串行）。

        仅在上一轮首筛任务已 failed/cancelled 且没有可交付业务终态时由
        ScreeningJobManager 调用；删除 checkpoints/writes/blobs 中该 thread_id 的记录，
        使同 (application_id, run_version) 可以重新 start。
        """
        self._require()
        assert self._saver is not None
        tid = thread_id_for(application_id, run_version)
        async with self.run_guard(application_id, run_version):
            await self._saver.adelete_thread(tid)

    async def continue_run(
        self, application_id: str, *, run_version: int = 1, trace_id: str = ""
    ) -> EngineResult:
        """A2 恢复：线程存在、非终态且无 interrupt（中断在节点边界）时 ainvoke(None) 续跑。"""
        self._require()
        assert self._graph is not None
        tid = thread_id_for(application_id, run_version)
        async with self.run_guard(application_id, run_version):
            snap = await self._graph.aget_state({"configurable": {"thread_id": tid}})
            if snap is None or not getattr(snap, "values", None):
                raise RuntimeError(f"线程 {tid} 不存在运行状态，无法续跑")
            existing = self.result_from_snapshot(tid, snap)
            if existing is not None and existing.interrupted:
                return existing
            with step_trace_scope(trace_id), stage_scope(application_id, run_version):
                result = await self._graph.ainvoke(
                    None, config=self._cfg(application_id, run_version)
                )
            return self._to_result(tid, result)

    def _to_result(self, tid: str, result: dict[str, Any]) -> EngineResult:
        interrupted, payload = _extract_interrupt(result)
        state = _clean_state(result)
        status = state.get("status") if state else None
        if interrupted:
            gate = (payload or {}).get("gate")
            status = RunStatus.AWAITING_HR.value if gate == "hr_gate" else (status or RunStatus.PENDING.value)
            state["status"] = status
        return EngineResult(
            thread_id=tid,
            interrupted=interrupted,
            interrupt_payload=payload,
            status=status,
            state=state,
        )

    # ------------------------------------------------------------------ #
    # 通知（outbox）
    # ------------------------------------------------------------------ #
    async def dispatch_notifications(
        self, notifier: Callable[[dict[str, Any]], None] | None = None
    ) -> list[str]:
        """投递未发送 outbox 事件；返回本次投递的 event_id（重复调用不重复投递）。"""
        self._require()
        assert self.store is not None
        events: list[dict[str, Any]] = []

        def _capture(ev: dict[str, Any]) -> None:
            events.append(ev)
            if notifier is not None:
                notifier(ev)

        sent = await self.store.dispatch_outbox(_capture)
        self.last_notifications = events
        return sent
