"""A1：运行中阶段（stage）内存跟踪器。

- 用途：在节点 / Skill 开始与结束时更新当前阶段，供 `GET /api/screenings/{app}` 与
  `/events` 在运行中读出；A2 的 `screening_jobs.stage/progress_json` 可复用同一上报口。
- 默认 no-op：不在 `stage_scope` 内（单测直接调 handler、脚本等）时不记录任何内容。
- 只记录阶段名、状态、时间戳，不写简历原文 / quote / PII；单个 scope 历史最多保留 40 条，
  进程内最多保留 256 个 scope（超限淘汰最旧已结束 scope，当前运行 scope 不淘汰）。
- 进程内状态（单 uvicorn 进程约束与 run_guard 一致）；重启后由 A2 的 screening_jobs 恢复。
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Iterator

_HISTORY_MAX = 40
# 进程内最多保留的 scope 数（按应用/版本累计；避免长期运行时无界增长）
_STAGES_MAX = 256

_CURRENT_SCOPE: ContextVar[tuple[str, int] | None] = ContextVar("stage_current_scope", default=None)
_LOCK = threading.Lock()
_STAGES: dict[tuple[str, int], dict[str, Any]] = {}
_STAGE_LISTENERS: list[Any] = []

_STATE_BY_PHASE = {
    "start": "running",
    "end": "completed",
    "error": "failed",
    "interrupt": "waiting",
    "cancelled": "cancelled",
}

# 节点名 → 展示阶段名（其余节点原样）
_NODE_STAGE_ALIASES: dict[str, str] = {
    "ingest_parse": "ingest",
    "extract_profile": "extract",
    "repair_evidence": "repair",
    "aggregate_score": "aggregate",
    "blue_team_reflect": "blue_team",
}

# Skill 名 → 展示阶段名（与 §6.1 验收名单对齐）
_SKILL_STAGE_ALIASES: dict[str, str] = {
    "extract-profile": "extract",
    "resume-extract": "resume_extract",
    "match-score": "match_score",
    "repair-evidence": "repair",
    "evidence-audit": "evidence_audit",
    "blue-team-review": "blue_team",
    "question-gen": "question_gen",
    "supplement-questions": "question_supplement",
    "analyze-answer": "analyze_answer",
    "plan-turn": "plan_turn",
    "compose-reply": "compose_reply",
    "evaluate-answer": "evaluate_answer",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def node_stage_name(node: str) -> str:
    return _NODE_STAGE_ALIASES.get(node, node)


def skill_stage_name(skill: str) -> str:
    if skill in _SKILL_STAGE_ALIASES:
        return _SKILL_STAGE_ALIASES[skill]
    return str(skill or "").replace("-", "_")


@contextmanager
def stage_scope(scope_id: str, version: int = 0) -> Iterator[None]:
    """为当前异步任务绑定阶段键（支持嵌套，退出时恢复外层 scope）。"""
    token = _CURRENT_SCOPE.set((str(scope_id), int(version)))
    try:
        yield
    finally:
        _CURRENT_SCOPE.reset(token)


def _evict_stages_locked(keep_key: tuple[str, int]) -> None:
    """在持有 _LOCK 时淘汰最旧的已结束 scope；当前写入的 scope 永不淘汰。"""
    if len(_STAGES) <= _STAGES_MAX:
        return
    finished = [
        (key, str(entry.get("updated_at") or ""))
        for key, entry in _STAGES.items()
        if key != keep_key and entry.get("state") != "running"
    ]
    finished.sort(key=lambda item: item[1])
    for key, _ in finished:
        if len(_STAGES) <= _STAGES_MAX:
            break
        _STAGES.pop(key, None)
    if len(_STAGES) > _STAGES_MAX:
        # 全是 running（极端）：仍按最旧淘汰，但绝不淘汰当前写入的 scope
        oldest = sorted(
            ((key, str(entry.get("updated_at") or "")) for key, entry in _STAGES.items() if key != keep_key),
            key=lambda item: item[1],
        )
        for key, _ in oldest:
            if len(_STAGES) <= _STAGES_MAX:
                break
            _STAGES.pop(key, None)


def report_stage(stage: str, *, phase: str = "start") -> None:
    """上报阶段事件；不在 stage_scope 内则 no-op。"""
    key = _CURRENT_SCOPE.get()
    if key is None:
        return
    stage_name = str(stage or "").strip() or "unknown"
    state = _STATE_BY_PHASE.get(phase, "running")
    now = _now_iso()
    with _LOCK:
        entry = _STAGES.get(key)
        if entry is None:
            entry = {
                "scope_id": key[0],
                "version": key[1],
                "stage": stage_name,
                "state": state,
                "started_at": now,
                "updated_at": now,
                "history": [],
            }
            _STAGES[key] = entry
        else:
            if phase == "start":
                entry["started_at"] = now
            entry["stage"] = stage_name if phase == "start" else (entry.get("stage") or stage_name)
            entry["state"] = state
            entry["updated_at"] = now
        history = entry.setdefault("history", [])
        history.append({"stage": stage_name, "phase": phase, "state": state, "at": now})
        if len(history) > _HISTORY_MAX:
            del history[: len(history) - _HISTORY_MAX]
        if len(_STAGES) > _STAGES_MAX:
            _evict_stages_locked(key)
        snapshot = {
            "scope_id": key[0],
            "version": key[1],
            "stage": entry.get("stage") or stage_name,
            "state": state,
            "phase": phase,
            "updated_at": now,
        }
        listeners = list(_STAGE_LISTENERS)
    # 监听器在锁外调用，单个监听器异常不得影响图执行
    for listener in listeners:
        try:
            listener(snapshot)
        except Exception:  # noqa: BLE001
            continue


def get_stage(key: str, version: int = 0, *, include_history: bool = False) -> dict[str, Any] | None:
    """读取某个 scope 的最近阶段快照（无记录返回 None）。"""
    with _LOCK:
        entry = _STAGES.get((str(key), int(version)))
        if entry is None:
            return None
        data: dict[str, Any] = {
            "stage": entry.get("stage") or "",
            "state": entry.get("state") or "",
            "started_at": entry.get("started_at") or "",
            "updated_at": entry.get("updated_at") or "",
        }
        if include_history:
            data["history"] = [dict(item) for item in entry.get("history") or []]
        return data


def is_running_stage(info: dict[str, Any] | None) -> bool:
    return bool(info) and info.get("state") == "running"


def register_stage_listener(listener: Any) -> None:
    """注册阶段变化监听器（A2 worker 用于同步 screening_jobs.stage）。"""
    with _LOCK:
        if listener not in _STAGE_LISTENERS:
            _STAGE_LISTENERS.append(listener)


def unregister_stage_listener(listener: Any) -> None:
    with _LOCK:
        if listener in _STAGE_LISTENERS:
            _STAGE_LISTENERS.remove(listener)


def reset_stages() -> None:
    """清空进程内阶段记录（测试隔离用）。"""
    with _LOCK:
        _STAGES.clear()


__all__ = [
    "get_stage",
    "is_running_stage",
    "node_stage_name",
    "register_stage_listener",
    "report_stage",
    "reset_stages",
    "skill_stage_name",
    "stage_scope",
    "unregister_stage_listener",
]