"""A2 测试用最小 Fake Engine（仅模拟恢复/取消/投影所需接口，不调用真实 LLM）。"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.core.db import BusinessStore
from app.engine.service import EngineResult


class FakeEngine:
    def __init__(self, store: BusinessStore, *, snapshots: dict[tuple[str, int], Any] | None = None) -> None:
        self.store = store
        self.snapshots: dict[tuple[str, int], Any] = dict(snapshots or {})
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.start_result: EngineResult | None = None
        self.continue_result: EngineResult | None = None
        self.resume_result: EngineResult | None = None

    async def open(self) -> None:  # pragma: no cover - 仅满足接口
        return None

    async def close(self) -> None:  # pragma: no cover - 仅满足接口
        return None

    async def get_snapshot(self, app_id: str, run_version: int = 1) -> Any:
        return self.snapshots.get((app_id, int(run_version)))

    async def reset_thread(self, app_id: str, run_version: int = 1) -> None:
        self.calls.append(("reset_thread", (app_id, int(run_version)), {}))
        self.snapshots.pop((app_id, int(run_version)), None)

    async def record_awaiting_hr_run(self, result: EngineResult) -> bool:
        state = result.state or {}
        payload = result.interrupt_payload or {}
        app_id = str(state.get("application_id") or payload.get("application_id") or "")
        ver = int(state.get("run_version") or payload.get("run_version") or 1)
        if not app_id:
            return False
        job = state.get("job") or {}
        report = state.get("match_report") or {}
        await self.store.upsert_run(
            app_id,
            ver,
            status="awaiting_hr",
            job_id=str(job.get("job_id") or ""),
            resume_doc_id=str(state.get("resume_doc_id") or ""),
            total=report.get("total") if isinstance(report, dict) and report else None,
            decision_suggestion=(
                str(report.get("decision_suggestion") or "")
                if isinstance(report, dict) and report
                else None
            ),
        )
        return True

    async def start(self, app_id: str, job_spec: Any, **kwargs: Any) -> EngineResult:
        self.calls.append(("start", (app_id, job_spec), kwargs))
        assert self.start_result is not None
        return self.start_result

    async def continue_run(self, app_id: str, *, run_version: int = 1, trace_id: str = "") -> EngineResult:
        self.calls.append(("continue_run", (app_id,), {"run_version": run_version, "trace_id": trace_id}))
        assert self.continue_result is not None
        return self.continue_result

    async def resume(self, app_id: str, payload: dict[str, Any], **kwargs: Any) -> EngineResult:
        self.calls.append(("resume", (app_id, payload), kwargs))
        assert self.resume_result is not None
        return self.resume_result


def snapshot_with_interrupt(
    values: dict[str, Any], *, gate: str = "hr_gate"
) -> Any:
    payload = {"gate": gate, "application_id": values.get("application_id"), "run_version": values.get("run_version")}
    return SimpleNamespace(values=values, interrupts=(SimpleNamespace(value=payload),))