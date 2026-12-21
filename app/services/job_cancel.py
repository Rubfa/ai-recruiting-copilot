"""A2：协作式任务取消上下文（节点边界与 Skill 调用前检查）。

只做“请求取消 → 在安全边界抛 ScreeningJobCancelled”，不强杀 asyncio、不删除 checkpoint。
ScreeningJobCancelled 继承 BaseException，避免被节点/Skill 的 ``except Exception`` 误吞。
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

_CURRENT_CANCEL_EVENT: ContextVar[asyncio.Event | None] = ContextVar(
    "screening_job_cancel_event", default=None
)


class ScreeningJobCancelled(BaseException):
    """协作式取消信号（由 worker 捕获并把 job 落为 cancelled）。"""


@contextmanager
def job_cancel_scope(event: asyncio.Event | None) -> Iterator[None]:
    token = _CURRENT_CANCEL_EVENT.set(event)
    try:
        yield
    finally:
        _CURRENT_CANCEL_EVENT.reset(token)


def request_current_cancel() -> None:
    """置位当前任务绑定的取消事件（同进程内可直接唤醒）。"""
    event = _CURRENT_CANCEL_EVENT.get()
    if event is not None:
        event.set()


def is_current_cancel_requested() -> bool:
    event = _CURRENT_CANCEL_EVENT.get()
    return bool(event is not None and event.is_set())


def check_job_cancelled() -> None:
    """在节点/Skill 安全边界调用：已请求取消则抛出 ScreeningJobCancelled。"""
    if is_current_cancel_requested():
        raise ScreeningJobCancelled("screening job cancel requested")


__all__ = [
    "ScreeningJobCancelled",
    "check_job_cancelled",
    "is_current_cancel_requested",
    "job_cancel_scope",
    "request_current_cancel",
]