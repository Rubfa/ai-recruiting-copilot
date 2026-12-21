"""共享图状态助手（B1：合并 screening/interview 重复的 _clean_state）。"""
from __future__ import annotations

from typing import Any


def clean_interrupt_state(result: dict[str, Any]) -> dict[str, Any]:
    """去掉 LangGraph 返回中的 __interrupt__ 键，保留业务状态字段。"""
    if not isinstance(result, dict):
        return {}
    return {k: v for k, v in result.items() if k != "__interrupt__"}


def answered_turn_count(state: dict[str, Any]) -> int:
    """只统计真实回答轮次；提前结束/收尾提示轮（skip_evaluation）不计入问答轮数。"""
    turns = [t for t in (state.get("turns") or []) if isinstance(t, dict)]
    if turns:
        return sum(1 for t in turns if not t.get("skip_evaluation"))
    turn_no = int(state.get("turn_no") or 0)
    if state.get("skip_evaluation"):
        return max(0, turn_no - 1)
    return turn_no