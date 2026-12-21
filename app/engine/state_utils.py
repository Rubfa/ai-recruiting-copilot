"""共享图状态助手（B1：合并 screening/interview 重复的 _clean_state）。"""
from __future__ import annotations

from typing import Any


def clean_interrupt_state(result: dict[str, Any]) -> dict[str, Any]:
    """去掉 LangGraph 返回中的 __interrupt__ 键，保留业务状态字段。"""
    if not isinstance(result, dict):
        return {}
    return {k: v for k, v in result.items() if k != "__interrupt__"}