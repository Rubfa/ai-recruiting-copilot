"""场景一运行时服务：LangGraph + AsyncSqliteSaver + 独立 SQLite 业务库。

- thread_id = ``screen:{application_id}:v{run_version}``（跨进程可恢复）；
- ``ainvoke`` / ``astream`` 驱动，禁止 ``invoke``（R-09）；
- 图在 interrupt 之前不写任何业务库表（零副作用）；resume 之前先核对决策合法性；
- 通知类副作用经 outbox：先落库、后由 ``dispatch_notifications`` 投递，重复投递不重复通知。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from app.core.config import ConfigBundle, config_snapshot_dict, load_config
from app.core.db import BusinessStore, connect_sqlite
from app.core.settings import Settings
from app.domain.enums import RunStatus
from app.domain.models import JobSpec
from app.engine.graph import EngineDeps, build_screening_graph
from app.providers.llm import LLMProvider, create_provider
from app.skills import SkillRegistry, build_registry

RECURSION_LIMIT = 200


def thread_id_for(application_id: str, run_version: int = 1) -> str:
    return f"screen:{application_id}:v{int(run_version)}"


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


class ScreeningEngine:
    """场景一筛选引擎（一个实例绑定一对业务库/检查点库；测试可传临时路径）。"""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        bundle: ConfigBundle | None = None,
        provider: LLMProvider | None = None,
        registry: SkillRegistry | None = None,
        business_db_path: str | Path | None = None,
        checkpoint_db_path: str | Path | None = None,
    ) -> None:
        from app.core.settings import load_settings

        self.settings = settings or load_settings()
        self.bundle = bundle or load_config(self.settings.config_dir)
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
        self.business_db_path = Path(business_db_path) if business_db_path is not None else self.settings.business_db_path
        self.checkpoint_db_path = Path(checkpoint_db_path) if checkpoint_db_path is not None else Path(self.settings.checkpoint_db_path)
        self.store: BusinessStore | None = None
        self._conn: Any = None
        self._saver: AsyncSqliteSaver | None = None
        self._graph: Any = None
        self.last_notifications: list[dict[str, Any]] = []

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
    ) -> EngineResult:
        """启动（或恢复同一 thread 上未完成的中断）一次筛选运行。"""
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
            "application_id": application_id,
            "run_version": int(run_version),
            "job": job_obj.model_dump(mode="json"),
            "resume_doc_id": resume_doc_id or "",
            "resume_text": resume_text or "",
            "resume_path": resume_path or "",
            "config_snapshot": config_snapshot_dict(self.bundle),
            "parsed": None,
            "parsed_text": "",
            "injection_hits": [],
            "evidence_flags": [],
            "rerun_count": 0,
            "question_round": 0,
            "terminal_payload": {},
            "status": RunStatus.PENDING.value,
            "error": None,
        }
        result = await self._graph.ainvoke(init, config=self._cfg(application_id, run_version))
        return self._to_result(tid, result)

    async def resume(
        self,
        application_id: str,
        resume_payload: Any,
        *,
        run_version: int = 1,
    ) -> EngineResult:
        """从 HR 挂起点恢复运行（可以 resume 任意多次：待定 → 再次挂起，或通过/驳回/淘汰）。"""
        self._require()
        assert self._graph is not None
        tid = thread_id_for(application_id, run_version)
        cfg = {"configurable": {"thread_id": tid}}
        snapshot = await self._graph.aget_state(cfg)
        if snapshot is None or not getattr(snapshot, "values", None):
            raise RuntimeError(f"线程 {tid} 不存在运行状态，请先 start")
        interrupts = getattr(snapshot, "interrupts", None) or ()
        if not interrupts:
            raise RuntimeError(f"线程 {tid} 当前不处于可恢复的中断点（可能已完成）")
        result = await self._graph.ainvoke(
            Command(resume=resume_payload),
            config=self._cfg(application_id, run_version),
        )
        return self._to_result(tid, result)

    async def get_snapshot(self, application_id: str, run_version: int = 1) -> Any:
        self._require()
        assert self._graph is not None
        return await self._graph.aget_state({"configurable": {"thread_id": thread_id_for(application_id, run_version)}})

    def _to_result(self, tid: str, result: dict[str, Any]) -> EngineResult:
        interrupted, payload = _extract_interrupt(result)
        state = _clean_state(result)
        return EngineResult(
            thread_id=tid,
            interrupted=interrupted,
            interrupt_payload=payload,
            status=state.get("status") if state else None,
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
