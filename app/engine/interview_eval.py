"""面试单轮评估的后台管理器（A3b）。

设计目标：
- 非终局轮次的 evaluate-answer 在后台执行，不阻塞下一句回复；
- 评估状态落独立表 ``interview_evaluations``，支持 pending/running/done/failed；
- 下一轮、终局、提前结束前统一等待 pending 完成（有界超时）；
- 同一 (interview_id, turn_no) 幂等，不重复调用 LLM；
- 进程内任务丢失时可按表内 input_json 恢复重跑，失败有界重试并明确报错。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

# 仅保存评估节点真正需要的 state 字段，避免把无关快照写入评估表
_EVAL_STATE_KEYS = (
    "interview_id",
    "turn_no",
    "answered_question_id",
    "current_question_id",
    "answer",
    "questions",
    "turns",
)


class InterviewEvaluationError(RuntimeError):
    """后台评估失败/超时的显式错误（由服务层转为 InterviewUpstreamError）。"""

    def __init__(self, code: str, message: str, *, retryable: bool = True, turn_no: int = 0) -> None:
        super().__init__(message)
        self.code = str(code or "INTERVIEW_EVAL_FAILED")
        self.message = str(message or code)
        self.retryable = bool(retryable)
        self.turn_no = int(turn_no or 0)


def eval_state_snapshot(state: dict[str, Any]) -> dict[str, Any]:
    """抽取评估所需的最小状态快照（用于落库恢复，不含人设/密钥）。"""
    return {k: state.get(k) for k in _EVAL_STATE_KEYS}


class InterviewEvalManager:
    """单进程后台评估管理器（绑定的 store 为 BusinessStore，graph 由服务层传入）。"""

    def __init__(
        self,
        *,
        store: Any,
        run_eval: Callable[[dict[str, Any], str], Awaitable[dict[str, Any]]],
        wait_timeout_s: float = 30.0,
        max_attempts: int = 2,
    ) -> None:
        self.store = store
        self.run_eval = run_eval
        self.wait_timeout_s = max(0.05, float(wait_timeout_s))
        self.max_attempts = max(1, int(max_attempts))
        self._tasks: dict[tuple[str, int], asyncio.Task[dict[str, Any]]] = {}

    def _key(self, interview_id: str, turn_no: int) -> tuple[str, int]:
        return (str(interview_id), int(turn_no))

    def _start_task(self, row: dict[str, Any]) -> asyncio.Task[dict[str, Any]]:
        key = self._key(row["interview_id"], row["turn_no"])
        existing = self._tasks.get(key)
        if existing is not None and not existing.done():
            return existing
        task = asyncio.create_task(self._execute(row), name=f"interview-eval:{key[0]}:{key[1]}")
        self._tasks[key] = task
        task.add_done_callback(lambda _t, k=key: self._cleanup_task(k))
        return task

    def _cleanup_task(self, key: tuple[str, int]) -> None:
        task = self._tasks.get(key)
        if task is not None and task.done():
            # 取出异常避免 "Task exception was never retrieved" 告警；等待方仍会收到同一异常
            if not task.cancelled():
                try:
                    _ = task.exception()
                except Exception:  # noqa: BLE001
                    pass
            self._tasks.pop(key, None)

    async def _execute(self, row: dict[str, Any]) -> dict[str, Any]:
        key = self._key(row["interview_id"], row["turn_no"])
        turn_no = int(row["turn_no"])
        attempt = int(row.get("attempt") or 0) + 1
        try:
            await self.store.mark_interview_evaluation_running(
                row["interview_id"], turn_no, attempt=attempt
            )
            snapshot = row.get("input") or {}
            result = await self.run_eval(snapshot, str(row.get("trace_id") or ""))
            await self.store.mark_interview_evaluation_done(
                row["interview_id"], turn_no, result, attempt=attempt
            )
            return result
        except Exception as exc:  # noqa: BLE001 - 后台任务必须落失败状态，不抛出未处理异常
            raw_code = str(getattr(exc, "code", "") or "INTERVIEW_EVAL_FAILED")
            # 统一对外错误码：保留评估域超时等显式码，其它上游/Skill 异常归为 INTERVIEW_EVAL_FAILED
            code = raw_code if raw_code.startswith("INTERVIEW_EVAL") else "INTERVIEW_EVAL_FAILED"
            message = str(getattr(exc, "message", "") or str(exc))[:300]
            logger.warning("interview background evaluation failed %s: %s", key, code)
            try:
                await self.store.mark_interview_evaluation_failed(
                    row["interview_id"],
                    turn_no,
                    code=code,
                    message=message,
                    attempt=attempt,
                )
            except Exception:  # noqa: BLE001 - 落库失败也不能抛出未处理异常
                logger.exception("failed to persist interview evaluation failure %s", key)
            raise InterviewEvaluationError(
                code, message, retryable=bool(getattr(exc, "retryable", True)), turn_no=turn_no
            ) from exc

    async def aclose(self) -> None:
        """服务关闭时取消仍在跑的后台任务（表内 running 行留待下次启动恢复）。"""
        tasks = [t for t in self._tasks.values() if not t.done()]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    async def schedule(self, state: dict[str, Any], *, trace_id: str = "") -> dict[str, Any]:
        """幂等创建/复用 (interview_id, turn_no) 后台评估任务并立即返回 pending 标记。"""
        iid = str(state.get("interview_id") or "")
        turn_no = int(state.get("turn_no") or 0) or 1
        qid = str(state.get("answered_question_id") or state.get("current_question_id") or "")
        snapshot = eval_state_snapshot(state)
        row = await self.store.create_interview_evaluation(
            iid,
            turn_no,
            question_id=qid,
            input_data=snapshot,
            trace_id=trace_id,
        )
        status = str(row.get("status") or "pending")
        if status == "done":
            return {"pending_evaluation": {"turn_no": turn_no, "question_id": qid, "status": "done"}}
        if status == "failed":
            # 同一轮重复调度不自动重复烧钱；等待方按有界重试策略决定是否重跑
            return {"pending_evaluation": {"turn_no": turn_no, "question_id": qid, "status": "failed"}}
        key = self._key(iid, turn_no)
        task = self._tasks.get(key)
        if task is None or task.done():
            self._start_task(row)
        return {"pending_evaluation": {"turn_no": turn_no, "question_id": qid, "status": "pending"}}

    async def _wait_row(self, row: dict[str, Any]) -> dict[str, Any]:
        iid = str(row["interview_id"])
        turn_no = int(row["turn_no"])
        key = self._key(iid, turn_no)
        status = str(row.get("status") or "pending")
        attempts = int(row.get("attempt") or 0)
        if status == "failed" and attempts >= self.max_attempts:
            raise InterviewEvaluationError(
                str(row.get("error_code") or "INTERVIEW_EVAL_FAILED"),
                str(row.get("error_message") or "面试后台评估失败"),
                retryable=True,
                turn_no=turn_no,
            )
        if status == "failed" and attempts < self.max_attempts:
            # 有界重试：重新置 pending 并重跑
            row = await self.store.reset_interview_evaluation_for_retry(iid, turn_no) or row
        task = self._tasks.get(key)
        if task is None or task.done():
            # 进程内任务丢失（崩溃恢复）或重启后首次等待：按表内 input_json 恢复
            task = self._start_task(row)
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout=self.wait_timeout_s)
        except asyncio.TimeoutError as exc:
            raise InterviewEvaluationError(
                "INTERVIEW_EVAL_TIMEOUT",
                f"面试第 {turn_no} 轮后台评估等待超时（{self.wait_timeout_s:.1f}s）",
                retryable=True,
                turn_no=turn_no,
            ) from exc
        except InterviewEvaluationError:
            raise
        except Exception as exc:  # noqa: BLE001 - 未预期异常统一为显式评估错误
            raise InterviewEvaluationError(
                str(getattr(exc, "code", "") or "INTERVIEW_EVAL_FAILED"),
                str(getattr(exc, "message", "") or str(exc))[:300],
                retryable=True,
                turn_no=turn_no,
            ) from exc

    async def wait_and_apply(self, interview_id: str, graph: Any, cfg: dict[str, Any]) -> bool:
        """等待该场所有未完成评估，合并进 checkpoint 并恢复 await_answer 中断。

        返回 True 表示确实写入过评估结果/恢复了中断；没有待处理评估时返回 False（不改图）。
        """
        rows = await self.store.list_pending_interview_evaluations(interview_id)
        if not rows:
            return False
        rows.sort(key=lambda r: int(r.get("turn_no") or 0))
        updates: dict[str, Any] = {}
        for row in rows:
            turn_no = int(row.get("turn_no") or 0)
            if str(row.get("status") or "") == "done" and row.get("result"):
                result = dict(row.get("result") or {})
            else:
                try:
                    result = await self._wait_row(row)
                except InterviewEvaluationError:
                    raise
                # 任务落 done 后从数据库回读，保证幂等结果一致
                fresh = await self.store.get_interview_evaluation(interview_id, turn_no)
                result = dict((fresh or {}).get("result") or result)
            for key, value in result.items():
                updates[key] = value
        updates["pending_evaluation"] = None
        # checkpoint 注入需要以节点名写回，随后 ainvoke(None) 重新触发 await_answer interrupt
        await graph.aupdate_state(cfg, updates, as_node="evaluate_answer")
        await graph.ainvoke(None, config=cfg)
        # 合并完成后把表内 done 行标记为 applied，防止重复注入
        await self.store.mark_interview_evaluations_applied(interview_id)
        return True