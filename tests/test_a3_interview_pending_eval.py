"""A3b：面试后台评估（pending/done/failed）单测。

默认 Mock 环境保持同步；本文件用 INTERVIEW_ASYNC_EVAL=1 强制开启后台评估，
覆盖等待闸门、终局/提前结束、失败重试、超时、幂等与崩溃恢复。
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.core.db import BusinessStore, connect_sqlite
from app.engine.interview_eval import InterviewEvaluationError, InterviewEvalManager
from app.engine.interview_graph import build_interview_graph
from app.engine.interview_service import InterviewService, InterviewUpstreamError
from app.providers.llm import MockProvider
from app.skills import build_interview_registry
from tests.test_m2_interview_service import (
    APP_ID,
    ANSWERS,
    QS_ID,
    _make_service,
    _seed,
    _settings,
)

pytestmark = [pytest.mark.integration]


class ControlledProvider(MockProvider):
    """可控 Mock：按 purpose 命中队列中的 gate/失败次数（不影响其它 Skill 输出）。"""

    def __init__(self) -> None:
        super().__init__()
        self.eval_gates: list[asyncio.Event] = []
        self.eval_fail_times = 0
        self.eval_calls = 0
        self.eval_started = asyncio.Event()

    async def complete(self, request):
        if request.purpose == "interview_answer_evaluate":
            self.eval_calls += 1
            self.eval_started.set()
            if self.eval_gates:
                gate = self.eval_gates[0]
                await gate.wait()
            if self.eval_fail_times > 0:
                self.eval_fail_times -= 1
                raise RuntimeError("mock-eval-boom")
        return await super().complete(request)


async def _make_controlled(tmp_path, provider: ControlledProvider, **extra: Any) -> InterviewService:
    settings = _settings(tmp_path)
    svc = InterviewService(
        settings,
        provider=provider,
        business_db_path=settings.business_db_path,
        checkpoint_db_path=settings.checkpoint_db_path,
        **extra,
    )
    await svc.open()
    return svc


def test_async_eval_returns_before_evaluate_then_waits_next_turn(tmp_path, monkeypatch):
    monkeypatch.setenv("INTERVIEW_ASYNC_EVAL", "1")

    async def run() -> None:
        await _seed(tmp_path)
        provider = ControlledProvider()
        gate = asyncio.Event()
        provider.eval_gates.append(gate)
        svc = await _make_controlled(tmp_path, provider)
        try:
            await svc.start("iv-async", APP_ID, "friendly_hr", QS_ID, trace_id="t0")
            started = time.perf_counter()
            res1 = await asyncio.wait_for(
                svc.submit_answer("iv-async", ANSWERS[0], trace_id="t1"), timeout=2.0
            )
            elapsed = time.perf_counter() - started
            # evaluate 被 gate 卡住，但本轮回复已返回
            assert elapsed < 2.0
            assert res1.status == "in_progress"
            assert (res1.state.get("pending_evaluation") or {}).get("turn_no") == 1
            assert not any(
                r.get("turn_no") == 1 for r in (res1.state.get("question_scores") or [])
            )
            row = await svc.store.get_interview_evaluation("iv-async", 1)
            assert row is not None and row["status"] in ("pending", "running")

            # 幂等：同一轮重复 schedule 不新增任务/调用
            again = await svc._eval_manager.schedule(res1.state, trace_id="dup")
            assert (again.get("pending_evaluation") or {}).get("turn_no") == 1
            assert provider.eval_calls == 1

            async def release_soon() -> None:
                await asyncio.sleep(0.05)
                gate.set()

            gate.set()
            await asyncio.sleep(0)  # 让后台任务有机会完成
            res2 = await svc.submit_answer("iv-async", ANSWERS[1], trace_id="t2")
            assert res2.turn_no == 2
            scores = res2.state.get("question_scores") or []
            assert any(r.get("turn_no") == 1 for r in scores)
            row1 = await svc.store.get_interview_evaluation("iv-async", 1)
            assert row1 is not None and row1["status"] == "done"
            assert row1["applied"] == 1
        finally:
            gate.set()
            await svc.close()

    asyncio.run(run())


def test_eval_failure_retried_and_merged(tmp_path, monkeypatch):
    monkeypatch.setenv("INTERVIEW_ASYNC_EVAL", "1")

    async def run() -> None:
        await _seed(tmp_path)
        provider = ControlledProvider()
        provider.eval_fail_times = 1  # 第一次失败，第二次恢复
        svc = await _make_controlled(tmp_path, provider)
        try:
            await svc.start("iv-retry", APP_ID, "friendly_hr", QS_ID)
            res1 = await svc.submit_answer("iv-retry", ANSWERS[0])
            assert res1.status == "in_progress"
            # 等待后台任务第一次失败落库
            for _ in range(100):
                row = await svc.store.get_interview_evaluation("iv-retry", 1)
                if row and row["status"] == "failed":
                    break
                await asyncio.sleep(0.01)
            assert row is not None and row["status"] == "failed" and row["attempt"] == 1
            res2 = await svc.submit_answer("iv-retry", ANSWERS[1])
            assert res2.turn_no == 2
            row1 = await svc.store.get_interview_evaluation("iv-retry", 1)
            assert row1 is not None and row1["status"] == "done" and row1["attempt"] == 2
            assert provider.eval_calls >= 2  # 第1轮失败1次+重试1次（第2轮后台评估可能已启动）
            assert any(r.get("turn_no") == 1 for r in (res2.state.get("question_scores") or []))
        finally:
            await svc.close()

    asyncio.run(run())


def test_eval_failure_explicit_error_without_advancing(tmp_path, monkeypatch):
    monkeypatch.setenv("INTERVIEW_ASYNC_EVAL", "1")

    async def run() -> None:
        await _seed(tmp_path)
        provider = ControlledProvider()
        provider.eval_fail_times = 10
        svc = await _make_controlled(tmp_path, provider)
        try:
            await svc.start("iv-fail", APP_ID, "friendly_hr", QS_ID)
            await svc.submit_answer("iv-fail", ANSWERS[0])
            with pytest.raises(InterviewUpstreamError) as ei:
                await svc.submit_answer("iv-fail", ANSWERS[1])
            assert ei.value.code == "INTERVIEW_EVAL_FAILED"
            assert provider.eval_calls == 2  # 有界重试 2 次后明确失败
            snap = await svc._graph.aget_state(svc._cfg("iv-fail"))
            assert int(snap.values.get("turn_no") or 0) == 1
            assert not any(r.get("turn_no") == 2 for r in (snap.values.get("question_scores") or []))
        finally:
            await svc.close()

    asyncio.run(run())


def test_eval_wait_timeout_does_not_advance(tmp_path, monkeypatch):
    monkeypatch.setenv("INTERVIEW_ASYNC_EVAL", "1")
    monkeypatch.setenv("INTERVIEW_EVAL_WAIT_TIMEOUT_S", "0.05")

    async def run() -> None:
        await _seed(tmp_path)
        provider = ControlledProvider()
        gate = asyncio.Event()
        provider.eval_gates.append(gate)
        svc = await _make_controlled(tmp_path, provider)
        try:
            await svc.start("iv-timeout", APP_ID, "friendly_hr", QS_ID)
            res1 = await svc.submit_answer("iv-timeout", ANSWERS[0])
            assert res1.status == "in_progress"
            with pytest.raises(InterviewUpstreamError) as ei:
                await svc.submit_answer("iv-timeout", ANSWERS[1])
            assert ei.value.code == "INTERVIEW_EVAL_TIMEOUT"
            snap = await svc._graph.aget_state(svc._cfg("iv-timeout"))
            assert int(snap.values.get("turn_no") or 0) == 1
        finally:
            gate.set()
            await svc.close()

    asyncio.run(run())


def test_early_end_and_final_report_wait_pending_eval(tmp_path, monkeypatch):
    monkeypatch.setenv("INTERVIEW_ASYNC_EVAL", "1")

    async def run() -> None:
        await _seed(tmp_path)
        provider = ControlledProvider()
        gate = asyncio.Event()
        provider.eval_gates.append(gate)
        svc = await _make_controlled(tmp_path, provider)
        try:
            await svc.start("iv-end", APP_ID, "friendly_hr", QS_ID)

            async def release_later() -> None:
                await asyncio.sleep(0.05)
                gate.set()

            await svc.submit_answer("iv-end", ANSWERS[0])
            # 提前结束：必须等待第 1 轮后台评估完成，再同步评估本轮并出终评
            rel = asyncio.create_task(release_later())
            res = await asyncio.wait_for(
                svc.submit_answer("iv-end", ANSWERS[1], early_end=True), timeout=3.0
            )
            await rel
            assert res.status == "awaiting_hr"
            scores = res.state.get("question_scores") or []
            assert {int(r.get("turn_no") or 0) for r in scores} >= {1, 2}
            report = res.report or {}
            assert report.get("final_report", {}).get("question_scores")
            row1 = await svc.store.get_interview_evaluation("iv-end", 1)
            assert row1 is not None and row1["status"] == "done" and row1["applied"] == 1
        finally:
            gate.set()
            await svc.close()

    asyncio.run(run())


def test_crash_recovery_requeues_row_from_input_json(tmp_path, monkeypatch):
    monkeypatch.setenv("INTERVIEW_ASYNC_EVAL", "1")

    async def run() -> None:
        await _seed(tmp_path)
        provider1 = ControlledProvider()
        gate = asyncio.Event()
        provider1.eval_gates.append(gate)
        svc1 = await _make_controlled(tmp_path, provider1)
        try:
            await svc1.start("iv-recover", APP_ID, "friendly_hr", QS_ID)
            res1 = await svc1.submit_answer("iv-recover", ANSWERS[0])
            assert res1.status == "in_progress"
            for _ in range(100):
                row = await svc1.store.get_interview_evaluation("iv-recover", 1)
                if row and row["status"] == "running":
                    break
                await asyncio.sleep(0.01)
            assert row is not None and row["status"] == "running"
        finally:
            await svc1.close()  # 模拟进程崩溃：后台任务被取消，表内留下 running 行

        provider2 = ControlledProvider()
        svc2 = await _make_controlled(tmp_path, provider2)
        try:
            # 新进程等待时应从 input_json 恢复评估，不推进空评分
            res2 = await svc2.submit_answer("iv-recover", ANSWERS[1])
            assert res2.turn_no == 2
            assert provider2.eval_calls >= 1  # 第1轮从 input_json 恢复评估（第2轮异步评估另计）
            row1 = await svc2.store.get_interview_evaluation("iv-recover", 1)
            assert row1 is not None and row1["status"] == "done" and row1["attempt"] == 2
            assert any(r.get("turn_no") == 1 for r in (res2.state.get("question_scores") or []))
            row = await svc2.store.get_interview_evaluation("iv-recover", 1)
            assert row is not None and row["status"] == "done" and row["applied"] == 1
        finally:
            await svc2.close()

    asyncio.run(run())


def test_interview_graph_topology_snapshot_unchanged() -> None:
    """A3b 不改冻结图拓扑：12 主节点 + fallback_plan，await_answer/hr_decide 两处 interrupt。"""
    settings = _settings(__import__("pathlib").Path("."))
    from app.core.runtime_cache import resolve_runtime_bundle

    bundle, _ = resolve_runtime_bundle(settings)
    graph = build_interview_graph(bundle, checkpointer=None, runtime=None, store=None)
    nodes = set(graph.get_graph().nodes.keys())
    expected = {
        "__start__",
        "__end__",
        "init_interview",
        "await_answer",
        "analyze_answer",
        "plan_turn",
        "validate_turn_plan",
        "fallback_plan",
        "compose_reply",
        "update_state",
        "evaluate_answer",
        "aggregate_dimensions",
        "final_report",
        "hr_decide",
    }
    assert nodes == expected
    assert len(expected) == 14  # 2 个虚拟节点 + 11 个主节点 + fallback_plan（含 fallback 共 12 个工作节点）