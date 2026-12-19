"""场景一图节点级审计记录器（F-P0-01）。

职责：
- 为每个图节点包一层包装器，把节点执行结果写入业务库 ``step_runs``；
- 记录真实 prompt 元数据（``prompt_version`` / ``prompt_hash`` 来源 PromptLoader 模板 sha256），
  禁止硬编码假哈希；
- PII 边界：``input_hash`` 只对状态摘要做 sha256，``output_json`` 只放白名单摘要字段，
  绝不写入简历原文/脱敏原文/画像原文/岗位原文，字符串统一过 ``redact_text``；
- 幂等：``step_run_id`` 由 ``thread_id|node|attempt_key`` 确定性派生，重放/resume 时
  ``ON CONFLICT DO UPDATE`` 覆盖同一行，不随重试膨胀；新节点/新轮次自然生成新行；
- 异常路径（含 ``GraphInterrupt``）同样记录 ``error`` 与耗时，不吞异常。
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Iterator

from app.core.redaction import redact_text
from app.domain.models import utc_now_iso

logger = logging.getLogger(__name__)

# 图标识与版本：写入 output_json，便于后续审计区分不同图结构
GRAPH_ID = "scene1:ScreeningGraph"
GRAPH_VERSION = "m1-v1"

# 当前请求的 trace_id（由 API 层经 engine.start/resume 写入，step_runs.trace_id 与之对齐）
_current_trace_id: ContextVar[str] = ContextVar("step_current_trace_id", default="")
# 当前节点执行期间的 Skill 调用审计收集列表（由节点包装器创建，_ctx 注入 SkillContext.audit_sink）
_current_audit_sink: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "step_current_audit_sink", default=None
)


def current_step_trace_id() -> str:
    """取当前上下文里的请求 trace_id（没有则返回空串）。"""
    return _current_trace_id.get() or ""


@contextmanager
def step_trace_scope(trace_id: str) -> Iterator[None]:
    """在上下文内绑定请求 trace_id；退出时恢复上一层值。"""
    token = _current_trace_id.set(trace_id or "")
    try:
        yield
    finally:
        _current_trace_id.reset(token)


def current_audit_sink() -> list[dict[str, Any]] | None:
    """取当前节点包装器创建的审计收集列表（供 _ctx 注入 SkillContext）。"""
    return _current_audit_sink.get()


def _attempt_key(state: dict[str, Any], node: str) -> str:
    """确定性 attempt 键：同一轮次/同一次修复重放命中同一行，补题轮/复评轮区分开。"""
    round_no = int(state.get("question_round", 0) or 0)
    repair = int(state.get("repair_attempts", 0) or 0)
    reeval = 1 if state.get("reeval_done") else 0
    rerun = int(state.get("rerun_count", 0) or 0)
    if node in ("question_gen", "question_validate", "question_supplement", "lock_question_set"):
        return f"round:{round_no}"
    if node == "repair_evidence":
        return f"repair:{repair}"
    if node == "blue_team_reflect":
        return f"reeval:{reeval}"
    return f"round:{round_no}|repair:{repair}|reeval:{reeval}|rerun:{rerun}"


def _safe_digest(payload: Any) -> str:
    """对白名单摘要做 canonical JSON sha256（不含 PII 原文）。"""
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _state_digest(state: dict[str, Any], node: str) -> str:
    """输入状态摘要哈希：只含计数/存在性/标识，不落原文。"""
    dims = state.get("dimensions") or []
    profile = state.get("profile") or {}
    qset = state.get("question_set") or {}
    return _safe_digest(
        {
            "node": node,
            "application_id": state.get("application_id", ""),
            "run_version": int(state.get("run_version", 1) or 1),
            "thread_id": state.get("thread_id", ""),
            "question_round": int(state.get("question_round", 0) or 0),
            "repair_attempts": int(state.get("repair_attempts", 0) or 0),
            "rerun_count": int(state.get("rerun_count", 0) or 0),
            "reeval_done": bool(state.get("reeval_done")),
            "phase": state.get("phase", ""),
            "next_action": state.get("next_action", ""),
            "parsed_chars": len(str(state.get("parsed_text") or "")),
            "redacted_chars": len(str(state.get("llm_redacted_text") or "")),
            "injection_hits": len(state.get("injection_hits") or []),
            "profile_present": bool(profile),
            "profile_spans": len(profile.get("source_spans") or []) if isinstance(profile, dict) else 0,
            "dimensions_count": len(dims),
            "validation_errors": len(state.get("validation_errors") or []),
            "question_set_id": qset.get("id", "") if isinstance(qset, dict) else "",
        }
    )


def _redact_short(value: Any, max_len: int = 240) -> str:
    """统一脱敏截断，避免任何错误文本泄露敏感串。"""
    return redact_text(str(value), max_len=max_len)


def _summarize_result(result: Any) -> dict[str, Any]:
    """从节点返回 dict 中抽取白名单摘要字段（不包含任何原文/画像/岗位正文）。"""
    if not isinstance(result, dict):
        return {}
    summary: dict[str, Any] = {}
    for key in (
        "thread_id",
        "phase",
        "next_action",
        "status",
        "route_after_reflection",
        "route_after_hr",
        "route_after_validate",
        "question_round",
        "repair_attempts",
        "rerun_count",
        "report_saved",
        "reject_new_version",
        "reject_existing",
        "reject_outcome",
    ):
        if key in result:
            value = result[key]
            summary[key] = value if isinstance(value, (int, float, bool, type(None))) else _redact_short(value)
    err = result.get("error")
    if err:
        summary["error"] = _redact_short(err, 400)
    verrs = result.get("validation_errors")
    if verrs:
        summary["validation_errors"] = [_redact_short(v, 200) for v in list(verrs)[:6]]
    report = result.get("match_report")
    if isinstance(report, dict):
        summary["match_report"] = {
            "total": report.get("total"),
            "base_100": report.get("base_100"),
            "score_status": report.get("score_status"),
            "decision_suggestion": report.get("decision_suggestion"),
            "prompt_version": report.get("prompt_version", ""),
            "prompt_hash": report.get("prompt_hash", ""),
            "model": report.get("model", ""),
            "mode": report.get("mode", ""),
            "dimensions_count": len(report.get("dimensions") or []),
        }
    qs = result.get("question_set")
    if isinstance(qs, dict):
        summary["question_set"] = {
            "id": qs.get("id", ""),
            "status": qs.get("status"),
            "version": qs.get("version"),
            "hash": qs.get("hash", ""),
            "count": len(qs.get("questions") or []),
            "prompt_version": qs.get("prompt_version", ""),
            "prompt_hash": qs.get("prompt_hash", ""),
            "model": qs.get("model", ""),
            "mode": qs.get("mode", ""),
        }
    return summary


def _summarize_skills(audit: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """把 Skill 调用审计记录裁剪为安全摘要（meta 内仅含版本/哈希/模式/耗时）。"""
    out: list[dict[str, Any]] = []
    for item in audit or []:
        meta = item.get("meta") or {}
        err = item.get("error") or {}
        out.append(
            {
                "skill": str(item.get("skill") or ""),
                "ok": bool(item.get("ok")),
                "error_code": str(err.get("code") or "") if isinstance(err, dict) else "",
                "error_message": _redact_short(err.get("message") or "", 200) if isinstance(err, dict) else "",
                "prompt_version": str(meta.get("prompt_version") or ""),
                "prompt_hash": str(meta.get("prompt_hash") or ""),
                "model": str(meta.get("model") or ""),
                "mode": str(meta.get("mode") or ""),
                "tokens": int(meta.get("tokens") or 0),
                "latency_ms": float(meta.get("latency_ms") or 0.0),
            }
        )
    return out


def _derive_primary_meta(audit: list[dict[str, Any]] | None) -> dict[str, Any]:
    """选主 Skill 元数据：优先带真实 prompt_hash 的 LLM 调用，其次最后一个调用。"""
    entries = list(audit or [])
    if not entries:
        return {}
    with_hash = [e for e in entries if str((e.get("meta") or {}).get("prompt_hash") or "")]
    chosen = with_hash[-1] if with_hash else entries[-1]
    return chosen


def step_run_id_for(thread_id: str, node: str, attempt_key: str) -> str:
    """确定性 step_run_id（同一 run+node+attempt 恒定）。"""
    raw = f"{thread_id}|{node}|{attempt_key}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def wrap_node_with_recorder(
    node_name: str,
    node_fn: Callable[[dict[str, Any]], Any],
    *,
    store: Any,
    graph_id: str = GRAPH_ID,
    graph_version: str = GRAPH_VERSION,
) -> Callable[[dict[str, Any]], Any]:
    """包装图节点：执行前后采集元数据并写 step_runs，异常/中断如实记录后继续抛出。"""

    async def wrapped(state: dict[str, Any]) -> Any:
        from langgraph.errors import GraphInterrupt

        app = str(state.get("application_id") or "")
        ver = int(state.get("run_version", 1) or 1)
        thread_id = str(state.get("thread_id") or f"screen:{app}:v{ver}")
        rerun = int(state.get("rerun_count", 0) or 0)
        # 请求 trace_id 优先；无请求上下文（纯引擎/CLI 调用）时退回运行级 trace 标识
        trace_id = current_step_trace_id() or f"{app}:v{ver}:r{rerun}:{node_name}"
        attempt_key = _attempt_key(state, node_name)
        input_hash = _state_digest(state, node_name)
        sink: list[dict[str, Any]] = []
        token = _current_audit_sink.set(sink)
        started = time.perf_counter()
        result: Any = None
        error_text = ""
        interrupted = False
        try:
            result = await node_fn(state)
        except GraphInterrupt:
            # interrupt 是 LangGraph 控制流异常：记录后原样抛出，不算业务失败
            interrupted = True
            error_text = "interrupted"
            raise
        except Exception as exc:  # noqa: BLE001 - 记录后原样抛出，不吞异常
            error_text = _redact_short(f"{type(exc).__name__}: {exc}", 500)
            raise
        finally:
            _current_audit_sink.reset(token)
            latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
            audit_snapshot = list(sink)
            primary = _derive_primary_meta(audit_snapshot)
            meta = primary.get("meta") or {}
            skills = _summarize_skills(audit_snapshot)
            output = {
                "graph_id": graph_id,
                "graph_version": graph_version,
                "interrupted": interrupted,
                "result": _summarize_result(result),
                "skills": skills,
            }
            # 错误优先级：节点抛异常 > 节点返回 error > Skill 失败 > 校验错误（仅记摘要）
            if not error_text and isinstance(result, dict):
                if result.get("error"):
                    error_text = _redact_short(result.get("error"), 500)
                else:
                    failed = [s for s in skills if not s["ok"]]
                    if failed:
                        first = failed[0]
                        error_text = _redact_short(
                            f"{first['skill']}:{first['error_code']}:{first['error_message']}", 500
                        )
                    elif result.get("validation_errors"):
                        first_err = list(result.get("validation_errors") or [])[0]
                        error_text = _redact_short(first_err, 500)
            record = {
                "step_run_id": step_run_id_for(thread_id, node_name, attempt_key),
                "application_id": app,
                "run_version": ver,
                "interview_id": "",
                "thread_id": thread_id,
                "node": node_name,
                "skill": ",".join(s["skill"] for s in skills) if skills else "",
                "input_hash": input_hash,
                "output_json": json.dumps(output, ensure_ascii=False, sort_keys=True),
                "error": error_text,
                "latency_ms": latency_ms,
                "tokens": sum(int(s["tokens"] or 0) for s in skills),
                "cost": 0.0,
                "trace_id": trace_id,
                "prompt_version": str(meta.get("prompt_version") or ""),
                "prompt_hash": str(meta.get("prompt_hash") or ""),
                "mode": str(meta.get("mode") or "mock"),
                "created_at": utc_now_iso(),
            }
            # 记录失败不得覆盖/吞掉节点原始异常：仅告警（脱敏）
            if store is not None:
                try:
                    await store.record_step_run(record)
                except Exception as rec_exc:  # noqa: BLE001
                    logger.warning(
                        "step_runs 记录失败 node=%s: %s",
                        node_name,
                        _redact_short(f"{type(rec_exc).__name__}: {rec_exc}", 200),
                    )
        return result

    return wrapped
