"""场景二模拟面试服务层：LangGraph + AsyncSqliteSaver + 独立 SQLite 业务库。

- 一场一线程：``thread_id = interview:{interview_id}``（换角/重开必须新 interview_id）；
- 初始化只做确定性装配（人设 prompt/version/hash、题单、配置快照），**不调用 LLM**；
- 图在 interrupt 之前不写业务表；服务在每次图推进返回后幂等落库消息/报告/状态；
- 断线/进程重启后可基于检查点恢复；重复提交同一 ``turn_no`` 不会重复调用 LLM、不会重复写库；
- HR 三态：通过→completed；待定→继续挂起并累加待定轮次；淘汰→必须非空理由；
- LLM/Skill 失败返回结构化错误（code/message/retryable），不伪造报告与分数。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from app.core.config import ConfigBundle, config_snapshot_dict
from app.core.db import BusinessStore, connect_sqlite
from app.core.personas import INTERVIEW_PROMPT_NAMES, PersonaError, load_persona
from app.core.prompts import PromptLoader
from app.core.redaction import redact_text
from app.core.runtime_cache import RuntimeConfigCache, resolve_runtime_bundle
from app.core.settings import Settings
from app.domain.models import utc_now_iso
from app.engine.interview_eval import InterviewEvalManager, InterviewEvaluationError
from app.engine.interview_graph import (
    InterviewGraphError,
    InterviewRuntime,
    build_interview_graph,
    evaluate_state_for_background,
    thread_id_for_interview,
)
from app.engine.step_recorder import step_trace_scope
from app.engine.state_utils import answered_turn_count
from app.providers.llm import LLMProvider, MockProvider, create_provider_from_settings
from app.skills import SkillRegistry, build_interview_registry

RECURSION_LIMIT = 200
_PHASES_ALLOWED = ("开场", "简历核实", "技术深挖", "场景/行为", "反问/收尾")
_HR_OPTIONS = ("通过", "待定", "淘汰")


# ---------------------------------------------------------------------------
# 异常与结果
# ---------------------------------------------------------------------------
class InterviewServiceError(RuntimeError):
    """服务层结构化错误（API/CLI 统一映射为 envelope / 退出码）。"""

    code = "INTERVIEW_ERROR"
    http_status = 400
    retryable = False

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        http_status: int | None = None,
        retryable: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.message = str(message)
        if code is not None:
            self.code = code
        if http_status is not None:
            self.http_status = int(http_status)
        if retryable is not None:
            self.retryable = bool(retryable)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }


class InterviewValidationError(InterviewServiceError):
    code = "INTERVIEW_INVALID"
    http_status = 400


class InterviewNotFoundError(InterviewServiceError):
    code = "INTERVIEW_NOT_FOUND"
    http_status = 404


class InterviewConflictError(InterviewServiceError):
    code = "INTERVIEW_CONFLICT"
    http_status = 409


class InterviewUpstreamError(InterviewServiceError):
    code = "INTERVIEW_UPSTREAM_FAILED"
    http_status = 502


@dataclass
class InterviewResult:
    interview_id: str
    thread_id: str
    status: str
    interrupted: bool
    interrupt_payload: dict[str, Any] | None
    state: dict[str, Any] = field(default_factory=dict)
    report: dict[str, Any] | None = None
    turn_no: int = 0
    pending_rounds: int = 0
    error: dict[str, Any] | None = None
    already_processed: bool = False


# ---------------------------------------------------------------------------
# 公共小工具
# ---------------------------------------------------------------------------
def _extract_interrupt(result: dict[str, Any]) -> tuple[bool, dict[str, Any] | None]:
    raw = result.get("__interrupt__") if isinstance(result, dict) else None
    if not raw:
        return False, None
    first = raw[0] if isinstance(raw, (list, tuple)) else raw
    value = getattr(first, "value", first)
    if isinstance(value, dict):
        return True, value
    return True, {"value": value}


from app.engine.state_utils import clean_interrupt_state as _clean_state


def _stable_hash(obj: Any) -> str:
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _safe_phase(value: Any) -> str:
    phase = str(value or "开场")
    return phase if phase in _PHASES_ALLOWED else "开场"


# ---------------------------------------------------------------------------
# InterviewService
# ---------------------------------------------------------------------------
class InterviewService:
    """场景二面试服务（一个实例绑定一对业务库/检查点库；测试可传临时路径）。"""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        bundle: ConfigBundle | None = None,
        provider: LLMProvider | None = None,
        registry: SkillRegistry | None = None,
        business_db_path: str | Path | None = None,
        checkpoint_db_path: str | Path | None = None,
        prompt_loader: PromptLoader | None = None,
        config_cache: RuntimeConfigCache | None = None,
    ) -> None:
        from app.core.settings import load_settings

        self.settings = settings or load_settings()
        self.prompt_loader = prompt_loader or PromptLoader()
        self.business_db_path = (
            Path(business_db_path) if business_db_path is not None else self.settings.business_db_path
        )
        self.checkpoint_db_path = (
            Path(checkpoint_db_path)
            if checkpoint_db_path is not None
            else Path(self.settings.checkpoint_db_path)
        )
        if bundle is not None:
            self.bundle = bundle
            self.config_cache = config_cache
        else:
            # 运行时配置走三级缓存；转换后的 ConfigBundle.root 保留 config_dir 以加载人设文件资产。
            self.bundle, self.config_cache = resolve_runtime_bundle(
                self.settings,
                business_db_path=self.business_db_path,
                config_dir=getattr(self.settings, "config_dir", None),
                prompt_loader=self.prompt_loader,
                cache=config_cache,
            )
        if provider is not None:
            self.provider = provider
        elif str(self.settings.llm_mode).lower() == "mock":
            self.provider = MockProvider()
        else:
            self.provider = create_provider_from_settings(self.settings, self.bundle)
        self.registry = registry or build_interview_registry()
        self.store: BusinessStore | None = None
        self._conn: Any = None
        self._saver: AsyncSqliteSaver | None = None
        self._graph: Any = None
        self._runtime = InterviewRuntime(
            registry=self.registry,
            provider=self.provider,
            trace_id="",
            memory_scope="session_only",
        )
        self._locks: dict[str, asyncio.Lock] = {}
        self._eval_manager: InterviewEvalManager | None = None

    # ------------------------------------------------------------------ #
    # 生命周期
    # ------------------------------------------------------------------ #
    async def open(self) -> "InterviewService":
        timeout_ms = int(self.settings.sqlite_busy_timeout_ms)
        if str(self.business_db_path) == str(self.checkpoint_db_path):
            raise InterviewValidationError(
                "业务库与检查点库必须是独立的 SQLite 文件（禁止同步 Saver/混库）",
                code="CHECKPOINT_DB_CONFLICT",
                http_status=500,
            )
        self.store = await BusinessStore.open(self.business_db_path, busy_timeout_ms=timeout_ms)
        self._conn = await connect_sqlite(self.checkpoint_db_path, timeout_ms)
        self._saver = AsyncSqliteSaver(self._conn)
        await self._saver.setup()
        self._graph = build_interview_graph(
            self.bundle,
            checkpointer=self._saver,
            runtime=self._runtime,
            store=self.store,
        )
        self._eval_manager = None
        if self._async_eval_enabled():
            try:
                timeout = float(os.environ.get("INTERVIEW_EVAL_WAIT_TIMEOUT_S", "30") or 30)
            except ValueError:
                timeout = 30.0
            self._eval_manager = InterviewEvalManager(
                store=self.store,
                run_eval=self._run_background_evaluation,
                wait_timeout_s=timeout,
            )
            self._runtime.eval_manager = self._eval_manager
        return self

    async def __aenter__(self) -> "InterviewService":
        return await self.open()

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    def _async_eval_enabled(self) -> bool:
        """A3b 开关：真实 Provider 默认开启；Mock 默认保持同步以兼容契约测试；可用环境变量强制开关。"""
        raw = str(os.environ.get("INTERVIEW_ASYNC_EVAL", "") or "").strip().lower()
        if raw in ("1", "true", "yes", "on"):
            return True
        if raw in ("0", "false", "no", "off"):
            return False
        mode = getattr(getattr(self.provider, "mode", None), "value", getattr(self.provider, "mode", ""))
        return str(mode).strip().lower() != "mock"

    async def _run_background_evaluation(self, snapshot: dict[str, Any], trace_id: str) -> dict[str, Any]:
        """后台执行单轮 evaluate-answer（独立 runtime，不依赖请求级可变的 trace/人设状态）。"""
        iid = str(snapshot.get("interview_id") or "")
        runtime = InterviewRuntime(
            registry=self.registry,
            provider=self.provider,
            trace_id=str(trace_id or f"interview:{iid}:evaluate_answer"),
            memory_scope="session_only",
        )
        with step_trace_scope(str(trace_id or "")):
            return await evaluate_state_for_background(dict(snapshot), self.bundle, runtime)

    async def _await_pending_evaluations(self, interview_id: str) -> bool:
        """A3b 等待闸门：下一轮/终局/提前结束前等待后台评估并注入 checkpoint；失败/超时显式报错。"""
        if self._eval_manager is None or self._graph is None:
            return False
        try:
            return await self._eval_manager.wait_and_apply(interview_id, self._graph, self._cfg(interview_id))
        except InterviewEvaluationError as exc:
            raise InterviewUpstreamError(
                redact_text(exc.message, max_len=300),
                code=exc.code,
                http_status=502,
                retryable=exc.retryable,
            ) from exc

    async def close(self) -> None:
        if self._eval_manager is not None:
            self._runtime.eval_manager = None
            try:
                await self._eval_manager.aclose()
            finally:
                self._eval_manager = None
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
            raise RuntimeError(
                "InterviewService 未打开：请使用 `async with InterviewService(...)` 或先 await service.open()"
            )
        assert self.store is not None

    def _lock_for(self, interview_id: str) -> asyncio.Lock:
        lock = self._locks.get(interview_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[interview_id] = lock
        return lock

    @staticmethod
    def _cfg(interview_id: str) -> dict[str, Any]:
        return {
            "configurable": {"thread_id": thread_id_for_interview(interview_id)},
            "recursion_limit": RECURSION_LIMIT,
        }

    # ------------------------------------------------------------------ #
    # 人设 / 配置 / 快照
    # ------------------------------------------------------------------ #
    def _load_persona_package(self, persona_id: Any) -> Any:
        """加载并校验白名单角色包；任何异常 fail-closed（不写库、不调 LLM）。"""
        if not isinstance(persona_id, str) or not persona_id.strip():
            raise InterviewValidationError(
                f"未知人设: {persona_id!r}", code="UNKNOWN_PERSONA", http_status=400
            )
        try:
            return load_persona(persona_id, root=self.bundle.root)
        except PersonaError as exc:
            code = "UNKNOWN_PERSONA" if exc.code == "PERSONA_UNKNOWN" else str(exc.code)
            raise InterviewValidationError(str(exc), code=code, http_status=400) from exc

    def _config_snapshot(self, pkg: Any) -> dict[str, Any]:
        """冻结配置快照：YAML 版本/hash + 人设锁角 + 5 个面试 Prompt 版本/hash。"""
        base = config_snapshot_dict(self.bundle)
        prompts: dict[str, dict[str, str]] = {}
        try:
            for name in INTERVIEW_PROMPT_NAMES:
                tpl = self.prompt_loader.load(name)
                prompts[name] = {
                    "version": str(tpl.version),
                    "prompt_version": f"{tpl.name}@{tpl.version}",
                    "sha256": str(tpl.sha256),
                }
        except Exception:
            # Prompt 缺失时不在 start 阶段伪造：运行到对应 Skill 时会 fail-closed 并记录错误。
            prompts = {}
        body = {
            "versions": dict(base.get("versions") or {}),
            "bundle_hash": str(base.get("bundle_hash") or ""),
            "persona": {
                "persona_id": pkg.persona_id,
                "label": pkg.label,
                "persona_version": pkg.version,
                "prompt_hash": pkg.prompt_hash,
                "core_version": pkg.core_version,
            },
            "prompts": prompts,
        }
        body["config_snapshot_hash"] = _stable_hash(body)
        return body

    def _sync_runtime_from_state(self, values: dict[str, Any]) -> None:
        """用检查点里已锁角快照回填运行时（中段改配置/换角不影响已开始会话）。"""
        snap = values.get("persona_snapshot") if isinstance(values.get("persona_snapshot"), dict) else {}
        if snap:
            self._runtime.persona_snapshot = dict(snap)
            prompt = snap.get("prompt")
            if isinstance(prompt, str) and prompt.strip():
                self._runtime.persona_prompt = prompt
            else:
                # 旧快照缺 prompt 时按锁定 persona_id 从配置重装配（仅回退，不改变身份）
                pid = str(snap.get("persona_id") or values.get("persona_id") or "")
                if pid:
                    pkg = self._load_persona_package(pid)
                    self._runtime.persona_prompt = pkg.prompt
        cfg_snap = values.get("config_snapshot")
        if isinstance(cfg_snap, dict):
            self._runtime.config_snapshot = dict(cfg_snap)
        cfg = self.bundle.interview
        mem_cfg = cfg.get("memory") if isinstance(cfg.get("memory"), dict) else {}
        self._runtime.memory_scope = str(cfg.get("memory_scope") or "session_only")
        _ = mem_cfg

    # ------------------------------------------------------------------ #
    # 题单解析（必须已锁定）
    # ------------------------------------------------------------------ #
    async def _resolve_question_set(
        self,
        application_id: str,
        run_version: int,
        question_set_id: str | None,
    ) -> dict[str, Any]:
        assert self.store is not None
        rows: list[dict[str, Any]] = []
        if question_set_id:
            for rv in [run_version]:
                row = await self.store.get_question_set(question_set_id, application_id, rv)
                if row is not None and rv == run_version:
                    rows.append(
                        {
                            "id": row.get("id"),
                            "application_id": row.get("application_id"),
                            "run_version": row.get("run_version"),
                            "version": row.get("version"),
                            "status": row.get("status"),
                            "hash": row.get("hash"),
                            "question_set": row.get("question_set") or {},
                        }
                    )
            if not rows:
                # 跨 run_version 查找同 id（仍必须归属同一 application）
                for cand in await self.store.list_question_sets(application_id):
                    if cand.get("id") == question_set_id:
                        rows.append(cand)
                        break
            if not rows:
                raise InterviewValidationError(
                    f"题单不存在: {question_set_id}", code="QUESTION_SET_NOT_FOUND", http_status=404
                )
            row = rows[0]
            if str(row.get("status") or "") != "locked":
                raise InterviewValidationError(
                    f"题单 {question_set_id} 状态为 {row.get('status')!r}，必须锁定（locked）后才能开始面试",
                    code="QUESTION_SET_NOT_LOCKED",
                    http_status=400,
                )
        else:
            rows = await self.store.list_question_sets(application_id, run_version=run_version)
            if not rows:
                raise InterviewValidationError(
                    "未找到已锁定题单：请先完成场景一 screening 并锁定题单，或显式传入 question_set_id",
                    code="QUESTION_SET_NOT_LOCKED",
                    http_status=400,
                )
            locked = [r for r in rows if str(r.get("status") or "") == "locked"]
            if not locked:
                raise InterviewValidationError(
                    f"题单状态为 {rows[0].get('status')!r}，必须锁定（locked）后才能开始面试",
                    code="QUESTION_SET_NOT_LOCKED",
                    http_status=400,
                )
            row = locked[0]
        qset = row.get("question_set") if isinstance(row.get("question_set"), dict) else {}
        questions = qset.get("questions") or []
        if not isinstance(questions, list) or not questions:
            raise InterviewValidationError(
                "题单 questions 为空，无法开始面试", code="QUESTION_SET_EMPTY", http_status=400
            )
        return row

    # ------------------------------------------------------------------ #
    # 持久化（幂等）
    # ------------------------------------------------------------------ #
    async def _persist_interview(
        self,
        interview_id: str,
        state: dict[str, Any],
        status: str,
        *,
        error: dict[str, Any] | None = None,
        ended_at: str | None = None,
    ) -> dict[str, Any]:
        assert self.store is not None
        row = await self.store.get_interview(interview_id)
        now = utc_now_iso()
        stored_state = dict(state)
        if error is not None:
            stored_state["error"] = error
        elif isinstance(stored_state.get("error"), dict) and status != "aborted":
            # 成功推进后清除上一轮可恢复错误
            stored_state["error"] = None
        snap = stored_state.get("persona_snapshot") if isinstance(stored_state.get("persona_snapshot"), dict) else {}
        persona_id = str(snap.get("persona_id") or stored_state.get("persona_id") or "")
        persona_version = str(snap.get("persona_version") or snap.get("version") or "")
        prompt_hash = str(snap.get("prompt_hash") or "")
        record = {
            "interview_id": interview_id,
            "application_id": str(
                (row or {}).get("application_id") or stored_state.get("application_id") or ""
            ),
            "run_version": int((row or {}).get("run_version") or stored_state.get("run_version") or 1),
            "parent_run_id": str((row or {}).get("parent_run_id") or stored_state.get("parent_run_id") or ""),
            "question_set_id": str(
                (row or {}).get("question_set_id") or stored_state.get("question_set_id") or ""
            ),
            "persona_id": persona_id,
            "persona_version": persona_version,
            "prompt_hash": prompt_hash,
            "persona_locked": 1,
            "status": status,
            "phase": _safe_phase(stored_state.get("phase")),
            "state_json": json.dumps(stored_state, ensure_ascii=False),
            "turn_count": answered_turn_count(stored_state),
            "started_at": str((row or {}).get("started_at") or now),
            "ended_at": ended_at if ended_at is not None else (row or {}).get("ended_at"),
            "created_at": str((row or {}).get("created_at") or now),
            "updated_at": now,
        }
        await self.store.save_interview(record)
        return stored_state

    async def _reconcile_persist(
        self, interview_id: str, state: dict[str, Any], status: str
    ) -> None:
        """把图状态中的已完成轮次/报告幂等落库（kill/重放安全，不触发 LLM）。"""
        assert self.store is not None
        turns = state.get("turns") if isinstance(state.get("turns"), list) else []
        for turn in turns:
            if not isinstance(turn, dict):
                continue
            turn_no = int(turn.get("turn_no") or 0)
            if turn_no < 1:
                continue
            answer = str(turn.get("answer") or "")
            reply = str(turn.get("reply") or "")
            qid = str(turn.get("question_id") or "")
            analysis = {
                "question_id": qid,
                "plan_action": str(turn.get("action") or ""),
                "plan_source": str(turn.get("plan_source") or ""),
                "analysis": turn.get("analysis") if isinstance(turn.get("analysis"), dict) else {},
                "evaluation": turn.get("evaluation") if isinstance(turn.get("evaluation"), dict) else {},
            }
            if answer.strip():
                await self.store.save_interview_message(
                    {
                        "interview_id": interview_id,
                        "turn_no": turn_no,
                        "role": "candidate",
                        "content": answer,
                        "analysis_json": json.dumps(analysis, ensure_ascii=False),
                        "plan_json": "{}",
                    }
                )
            if reply.strip():
                plan_payload = {
                    "plan": turn.get("plan") if isinstance(turn.get("plan"), dict) else {},
                    "plan_source": str(turn.get("plan_source") or ""),
                    "question_id": qid,
                    "question": str(turn.get("question") or ""),
                }
                await self.store.save_interview_message(
                    {
                        "interview_id": interview_id,
                        "turn_no": turn_no,
                        "role": "interviewer",
                        "content": reply,
                        "analysis_json": "{}",
                        "plan_json": json.dumps(plan_payload, ensure_ascii=False),
                    }
                )
        report = state.get("final_report")
        if isinstance(report, dict) and report:
            await self.store.save_interview_report(
                interview_id,
                report,
                persona_snapshot=state.get("persona_snapshot") if isinstance(state.get("persona_snapshot"), dict) else {},
                config_snapshot=state.get("config_snapshot") if isinstance(state.get("config_snapshot"), dict) else {},
            )

    # ------------------------------------------------------------------ #
    # 结果视图
    # ------------------------------------------------------------------ #
    def _live_progress(self, state: dict[str, Any]) -> dict[str, Any]:
        """实时面板只读投影：维度均分/覆盖、最新一轮评分与有界记忆摘要（均不含原文）。

        仅作为前端展示用读模型：分数来自状态里已回验过的 question_scores/turn_evaluations，
        不重新计算、不补造；记忆事实与滚动摘要由面试图在写入状态前完成脱敏。
        """
        raw = getattr(self.bundle, "rubric", {}) or {}
        catalog: dict[str, dict[str, Any]] = {}
        for item in (raw.get("dimensions") if isinstance(raw, dict) else None) or []:
            if isinstance(item, dict) and item.get("id"):
                catalog[str(item["id"])] = dict(item)
        sums: dict[str, float] = {}
        counts: dict[str, int] = {}
        for rec in state.get("question_scores") or []:
            if not isinstance(rec, dict):
                continue
            did = str(rec.get("dimension_id") or "")
            score = rec.get("score")
            if not did or isinstance(score, bool) or not isinstance(score, (int, float)):
                continue
            sums[did] = sums.get(did, 0.0) + float(score)
            counts[did] = counts.get(did, 0) + 1
        dimension_scores: dict[str, float | None] = {}
        dimension_labels: dict[str, str] = {}
        dimension_items: list[dict[str, Any]] = []
        for did, item in catalog.items():
            label = str(item.get("name") or did)
            score = round(sums[did] / counts[did], 2) if counts.get(did) else None
            dimension_scores[did] = score
            dimension_labels[did] = label
            dimension_items.append(
                {
                    "dimension_id": did,
                    "name": label,
                    "weight": item.get("weight"),
                    "core": bool(item.get("core", False)),
                    "score": score,
                    "covered": score is not None,
                }
            )
        for did in sums:
            if did in catalog:
                continue
            score = round(sums[did] / counts[did], 2)
            dimension_scores[did] = score
            dimension_labels[did] = did
            dimension_items.append(
                {
                    "dimension_id": did,
                    "name": did,
                    "weight": None,
                    "core": False,
                    "score": score,
                    "covered": True,
                }
            )
        covered = sum(1 for item in dimension_items if item["covered"])
        latest_eval: dict[str, Any] | None = None
        evaluations = state.get("turn_evaluations") or []
        if evaluations and isinstance(evaluations[-1], dict):
            ev = evaluations[-1]
            latest_eval = {
                "turn_no": int(ev.get("turn_no") or 0),
                "question_id": str(ev.get("question_id") or ""),
                "dimension_scores": [
                    {
                        "dimension_id": str(r.get("dimension_id") or ""),
                        "dimension_name": str(r.get("dimension_name") or ""),
                        "score": r.get("score") if isinstance(r.get("score"), (int, float)) and not isinstance(r.get("score"), bool) else None,
                        "level": str(r.get("level") or ""),
                    }
                    for r in (ev.get("dimension_scores") or [])
                    if isinstance(r, dict)
                ],
                "communication": {
                    "score": (
                        (ev.get("communication") or {}).get("score")
                        if isinstance(ev.get("communication"), dict)
                        and isinstance((ev.get("communication") or {}).get("score"), (int, float))
                        and not isinstance((ev.get("communication") or {}).get("score"), bool)
                        else None
                    ),
                    "level": str((ev.get("communication") or {}).get("level") or "")
                    if isinstance(ev.get("communication"), dict)
                    else "",
                },
                "unexamined_dimension_ids": [
                    str(x) for x in (ev.get("unexamined_dimension_ids") or []) if isinstance(x, str)
                ],
            }
        facts = [
            {
                "turn_no": int(f.get("turn_no") or 0),
                "question_id": str(f.get("question_id") or ""),
                "fact": str(f.get("fact") or ""),
            }
            for f in (state.get("memory_facts") or [])
            if isinstance(f, dict)
        ][-8:]
        cfg = getattr(self.bundle, "interview", {}) or {}
        fu_max = int(cfg.get("follow_up_per_question_max") or 2)
        return {
            "follow_up_count": int(state.get("follow_up_count") or 0),
            "follow_up_total": int(state.get("follow_up_total") or 0),
            "follow_up_per_question_max": min(2, max(0, fu_max)),
            "memory_scope": str(state.get("memory_scope") or "session_only"),
            "memory_summary": str(state.get("rolling_summary") or ""),
            "memory_facts": facts,
            "live_dimension_scores": dimension_scores,
            "dimension_labels": dimension_labels,
            "dimension_items": dimension_items,
            "coverage": {"covered": covered, "total": len(dimension_items)},
            "live_evaluation": latest_eval,
        }

    def _state_view(self, state: dict[str, Any], payload: dict[str, Any] | None) -> dict[str, Any]:
        questions = state.get("questions") if isinstance(state.get("questions"), list) else []
        pending_qid = None
        if isinstance(payload, dict) and payload.get("type") == "await_answer":
            pending_qid = payload.get("question_id")
        if pending_qid is None and state.get("current_question_id"):
            pending_qid = state.get("current_question_id")
        question = None
        for q in questions:
            if isinstance(q, dict) and str(q.get("id")) == str(pending_qid):
                question = {
                    "id": str(q.get("id")),
                    "question": str(q.get("question") or ""),
                    "category": str(q.get("category") or ""),
                    "dimension_id": str(
                        q.get("dimension_id") or q.get("target_dimension") or q.get("dimension") or ""
                    ),
                }
                break
        return {
            "phase": str(state.get("phase") or "开场"),
            "turn_no": int(state.get("turn_no") or 0),
            "total_turns_max": int(state.get("total_turns_max") or 0),
            "question_count": len(questions),
            "current_question_id": str(pending_qid or ""),
            "current_question": question,
            "next_turn_no": int((payload or {}).get("turn_no") or (int(state.get("turn_no") or 0) + 1)),
            "action_history": list(state.get("action_history") or []),
            "persona_snapshot": {
                k: v
                for k, v in (state.get("persona_snapshot") or {}).items()
                if k in ("persona_id", "label", "persona_version", "prompt_hash", "persona_locked", "core_version")
            }
            if isinstance(state.get("persona_snapshot"), dict)
            else {},
            "last_reply": str(state.get("reply") or ""),
            "pending_actions": [],
            "audit": [
                a
                for a in (state.get("audit") or [])
                if isinstance(a, dict)
            ],
            "progress": self._live_progress(state),
        }

    def build_view(
        self,
        row: dict[str, Any],
        *,
        state: dict[str, Any] | None = None,
        interrupt_payload: dict[str, Any] | None = None,
        report_row: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """组装对外安全视图（不包含人设全文 prompt/原始回答列表）。"""
        state = state if isinstance(state, dict) else (row.get("state") if isinstance(row.get("state"), dict) else {})
        status = str(row.get("status") or "")
        payload = interrupt_payload
        if payload is None:
            if status == "awaiting_hr":
                options = list(self.bundle.interview.get("hr_decide_options") or _HR_OPTIONS)
                payload = {
                    "type": "hr_decide",
                    "interview_id": row.get("interview_id"),
                    "thread_id": f"interview:{row.get('interview_id')}",
                    "options": options,
                    "pending_rounds": int(state.get("hr_pending_rounds") or 0),
                    "error": None,
                }
            elif status == "completed":
                payload = None
            else:
                cur_qid = str(state.get("current_question_id") or "")
                qtext = ""
                for q in state.get("questions") or []:
                    if isinstance(q, dict) and str(q.get("id")) == cur_qid:
                        qtext = str(q.get("question") or "")
                        break
                payload = {
                    "type": "await_answer",
                    "interview_id": row.get("interview_id"),
                    "thread_id": f"interview:{row.get('interview_id')}",
                    "question_id": cur_qid,
                    "question": qtext,
                    "turn_no": int(state.get("turn_no") or 0) + 1,
                    "error": None,
                }
        state_view = self._state_view(state, payload)
        report = None
        if report_row is not None:
            report = {
                "report": report_row.get("final_report") or report_row.get("report") or {},
                "recommendation": report_row.get("recommendation"),
                "average_score": report_row.get("average_score"),
                "hr_decision": report_row.get("hr_decision"),
                "hr_reason": report_row.get("hr_reason"),
                "hr_operator": report_row.get("hr_operator"),
                "hr_decided_at": report_row.get("hr_decided_at"),
            }
        return {
            "interview_id": row.get("interview_id"),
            "application_id": row.get("application_id"),
            "run_version": row.get("run_version"),
            "thread_id": f"interview:{row.get('interview_id')}",
            "question_set_id": row.get("question_set_id"),
            "persona_id": row.get("persona_id"),
            "persona_version": row.get("persona_version"),
            "prompt_hash": row.get("prompt_hash"),
            "persona_locked": bool(row.get("persona_locked", 1)),
            "status": status,
            "phase": state_view["phase"],
            "turn_no": int(row.get("turn_count") or state.get("turn_no") or 0),
            "total_turns_max": state_view["total_turns_max"],
            "question_count": state_view["question_count"],
            "current_question_id": state_view["current_question_id"],
            "current_question": state_view["current_question"],
            "next_turn_no": state_view["next_turn_no"],
            "interrupted": payload is not None,
            "interrupt": payload,
            "pending_rounds": int((payload or {}).get("pending_rounds") or state.get("hr_pending_rounds") or 0),
            "persona_snapshot": state_view["persona_snapshot"],
            "action_history": state_view["action_history"],
            "last_reply": state_view["last_reply"],
            "audit": state_view["audit"],
            "progress": state_view["progress"],
            "hr_decision": state.get("hr_decision") or (
                {
                    "decision": report_row.get("hr_decision"),
                    "reason": report_row.get("hr_reason"),
                    "final": True,
                }
                if report_row and report_row.get("hr_decision") is not None
                else None
            ),
            "report": report["report"] if report else None,
            "report_meta": (
                {k: report[k] for k in ("recommendation", "average_score", "hr_decision", "hr_reason", "hr_operator", "hr_decided_at")}
                if report
                else None
            ),
            "error": state.get("error"),
            "config_snapshot": state.get("config_snapshot") if isinstance(state.get("config_snapshot"), dict) else {},
            "started_at": row.get("started_at"),
            "ended_at": row.get("ended_at"),
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
        }

    def result_view(self, result: InterviewResult, row: dict[str, Any] | None = None) -> dict[str, Any]:
        """把一次操作结果组装为对外视图。"""
        row = row or {
            "interview_id": result.interview_id,
            "application_id": result.state.get("application_id"),
            "run_version": result.state.get("run_version"),
            "question_set_id": result.state.get("question_set_id"),
            "persona_id": result.state.get("persona_id"),
            "persona_version": (result.state.get("persona_snapshot") or {}).get("persona_version")
            if isinstance(result.state.get("persona_snapshot"), dict)
            else "",
            "prompt_hash": (result.state.get("persona_snapshot") or {}).get("prompt_hash")
            if isinstance(result.state.get("persona_snapshot"), dict)
            else "",
            "persona_locked": 1,
            "status": result.status,
            "turn_count": result.turn_no,
            "started_at": None,
            "ended_at": None,
            "created_at": None,
            "updated_at": None,
        }
        view = self.build_view(
            row,
            state=result.state,
            interrupt_payload=result.interrupt_payload,
            report_row=result.report,
        )
        view["already_processed"] = result.already_processed
        view["turn"] = {
            "turn_no": result.turn_no,
            "action": (result.state.get("action_history") or [""])[-1]
            if result.state.get("action_history")
            else "",
            "reply": str(result.state.get("reply") or ""),
            "question_id": result.state.get("answered_question_id") or "",
            "plan": result.state.get("validated_plan"),
            "plan_valid": result.state.get("plan_valid"),
            "plan_source": result.state.get("plan_source"),
            "plan_reasons": list(result.state.get("plan_reasons") or []),
            "evaluation": (result.state.get("turn_evaluations") or [])[-1]
            if result.state.get("turn_evaluations")
            else None,
        }
        view["provider"] = {
            "mode": str(getattr(self.provider, "mode", "")).split(".")[-1].lower(),
            "model": str(getattr(self.provider, "model", "") or ""),
        }
        return view

    # ------------------------------------------------------------------ #
    # 对外操作：开始面试
    # ------------------------------------------------------------------ #
    async def start(
        self,
        interview_id: str,
        application_id: str,
        persona_id: str,
        question_set_id: str | None = None,
        *,
        run_version: int = 1,
        total_turns_max: int | None = None,
        trace_id: str = "",
    ) -> InterviewResult:
        """创建面试并推进到首个 await_answer 挂起点（初始化不调用 LLM、不生成回复）。"""
        self._require()
        assert self._graph is not None and self.store is not None
        iid = str(interview_id or "").strip()
        app_id = str(application_id or "").strip()
        if not iid:
            raise InterviewValidationError("interview_id 不能为空", code="INVALID_INTERVIEW_ID", http_status=400)
        if not app_id:
            raise InterviewValidationError("application_id 不能为空", code="INVALID_APPLICATION_ID", http_status=400)

        lock = self._lock_for(iid)
        async with lock:
            pkg = self._load_persona_package(persona_id)
            row = await self._resolve_question_set(app_id, int(run_version), question_set_id)

            existing = await self.store.get_interview(iid)
            snap = await self._graph.aget_state(self._cfg(iid))
            if existing is not None or (snap is not None and getattr(snap, "values", None)):
                raise InterviewConflictError(
                    f"面试 {iid} 已存在：换角/重开必须使用新的 interview_id 与线程",
                    code="INTERVIEW_ALREADY_EXISTS",
                    http_status=409,
                )

            persona_snap = pkg.snapshot()
            persona_snap["core_version"] = pkg.core_version
            config_snap = self._config_snapshot(pkg)
            self._runtime.persona_snapshot = dict(persona_snap)
            self._runtime.persona_prompt = pkg.prompt
            self._runtime.config_snapshot = dict(config_snap)
            self._runtime.trace_id = str(trace_id or "")

            init: dict[str, Any] = {
                "thread_id": thread_id_for_interview(iid),
                "application_id": app_id,
                "run_version": int(run_version),
                "parent_run_id": "",
                "interview_id": iid,
                "persona_id": pkg.persona_id,
                "question_set_id": str(row.get("id") or ""),
                "question_set": row.get("question_set") or {},
                "persona_snapshot": persona_snap,
                "config_snapshot": config_snap,
            }
            if total_turns_max is not None:
                init["total_turns_max"] = int(total_turns_max)

            try:
                with step_trace_scope(trace_id):
                    result = await self._graph.ainvoke(init, config=self._cfg(iid))
            except InterviewGraphError as exc:
                raise InterviewUpstreamError(
                    redact_text(exc.message, max_len=300),
                    code=exc.code,
                    http_status=502,
                    retryable=exc.retryable,
                ) from exc

            interrupted, payload = _extract_interrupt(result)
            state = _clean_state(result)
            status = "in_progress"
            if payload is not None and payload.get("type") == "hr_decide":
                status = "awaiting_hr"
            await self._persist_interview(iid, state, status)
            return InterviewResult(
                interview_id=iid,
                thread_id=thread_id_for_interview(iid),
                status=status,
                interrupted=interrupted,
                interrupt_payload=payload,
                state=state,
                turn_no=int(state.get("turn_no") or 0),
                pending_rounds=int((payload or {}).get("pending_rounds") or 0),
            )

    # ------------------------------------------------------------------ #
    # 对外操作：提交回答
    # ------------------------------------------------------------------ #
    def _turn_from_state(self, state: dict[str, Any], turn_no: int) -> dict[str, Any] | None:
        for turn in reversed(state.get("turns") or []):
            if isinstance(turn, dict) and int(turn.get("turn_no") or 0) == turn_no:
                return turn
        return None

    async def submit_answer(
        self,
        interview_id: str,
        answer: Any,
        *,
        turn_no: int | None = None,
        trace_id: str = "",
        early_end: bool = False,
        skip_evaluation: bool = False,
    ) -> InterviewResult:
        """提交一轮回答；幂等（同一 turn_no 不重复推进/不重复调用 LLM/不重复写库）。

        early_end=True：候选人主动提前结束面试（仍生成终评报告，未覆盖维度显式标未充分考察）。
        skip_evaluation=True：仅用于“只结束、没有新回答”的收尾轮，避免把结束提示语当答案评分。
        """
        self._require()
        assert self._graph is not None and self.store is not None
        iid = str(interview_id or "").strip()
        if not iid:
            raise InterviewValidationError("interview_id 不能为空", code="INVALID_INTERVIEW_ID", http_status=400)
        if not isinstance(answer, str) or not answer.strip():
            raise InterviewValidationError(
                "答案必须是非空字符串", code="INVALID_ANSWER", http_status=422
            )
        text = answer.strip()
        if len(text) > 20000:
            raise InterviewValidationError(
                "答案长度超过上限（20000 字符）", code="ANSWER_TOO_LONG", http_status=422
            )

        lock = self._lock_for(iid)
        async with lock:
            row = await self.store.get_interview(iid)
            snap = await self._graph.aget_state(self._cfg(iid))
            values = dict(getattr(snap, "values", None) or {}) if snap is not None else {}
            if row is None or not values:
                raise InterviewNotFoundError(
                    f"面试不存在: {iid}", code="INTERVIEW_NOT_FOUND", http_status=404
                )
            interrupts = getattr(snap, "interrupts", None) or ()
            payload: dict[str, Any] | None = None
            if interrupts:
                first = interrupts[0]
                val = getattr(first, "value", first)
                payload = val if isinstance(val, dict) else {"value": val}
            self._sync_runtime_from_state(values)
            self._runtime.trace_id = str(trace_id or "")

            # 已处理轮次的幂等重放：即使面试已终态（completed/awaiting_hr）也返回历史结果，
            # 不重复调用 LLM、不重复写消息；turn_no 只增不减。
            replay_expected = int(
                (payload or {}).get("turn_no")
                or (int(values.get("turn_no") or 0) + 1)
            )
            # 省略 turn_no 时的紧邻重放识别：最新已完成轮次的回答与本次完全相同，则视为
            # 重放（不推进、不重复调用 LLM、不重复写消息）。如需连续两轮提交完全相同的回答，
            # 请显式传入 turn_no；带 turn_no 的既有重放/跳号规则保持不变。
            if turn_no is None:
                turns = [
                    t for t in (values.get("turns") or [])
                    if isinstance(t, dict) and int(t.get("turn_no") or 0) >= 1
                ]
                if turns:
                    latest = max(turns, key=lambda t: int(t.get("turn_no") or 0))
                    if str(latest.get("answer") or "").strip() == text:
                        turn_no = int(latest.get("turn_no") or 0) or None
            if turn_no is not None:
                if isinstance(turn_no, bool) or not isinstance(turn_no, int) or turn_no < 1:
                    raise InterviewValidationError(
                        "turn_no 必须为正整数", code="INVALID_TURN_NO", http_status=422
                    )
                if turn_no < replay_expected:
                    await self._reconcile_persist(iid, values, str(row.get("status") or "in_progress"))
                    turn = self._turn_from_state(values, turn_no) or {}
                    idem_state = dict(values)
                    idem_state["reply"] = str(turn.get("reply") or values.get("reply") or "")
                    idem_state["answered_question_id"] = str(
                        turn.get("question_id") or values.get("answered_question_id") or ""
                    )
                    idem_state["action_history"] = list(
                        (values.get("action_history") or [])[:turn_no]
                    )
                    refreshed = await self.store.get_interview(iid) or row
                    return InterviewResult(
                        interview_id=iid,
                        thread_id=thread_id_for_interview(iid),
                        status=str(refreshed.get("status") or "in_progress"),
                        interrupted=bool(interrupts),
                        interrupt_payload=payload,
                        state=idem_state,
                        report=await self.store.get_interview_report(iid),
                        turn_no=turn_no,
                        pending_rounds=int((payload or {}).get("pending_rounds") or 0),
                        already_processed=True,
                    )

            if not interrupts:
                raise InterviewConflictError(
                    f"面试 {iid} 已结束（completed），不可再提交回答",
                    code=self._already_completed_code(values),
                    http_status=409,
                )
            ptype = str((payload or {}).get("type") or "")
            if ptype == "hr_decide":
                raise InterviewConflictError(
                    f"面试 {iid} 已进入 HR 终局决策阶段，不能继续提交回答",
                    code="INTERVIEW_AWAITING_HR",
                    http_status=409,
                )
            if ptype != "await_answer":
                raise InterviewConflictError(
                    f"面试 {iid} 当前中断类型非法: {ptype!r}",
                    code="INTERVIEW_INVALID_STATE",
                    http_status=409,
                )

            expected_next = int((payload or {}).get("turn_no") or (int(values.get("turn_no") or 0) + 1))
            if turn_no is not None:
                if isinstance(turn_no, bool) or not isinstance(turn_no, int) or turn_no < 1:
                    raise InterviewValidationError(
                        "turn_no 必须为正整数", code="INVALID_TURN_NO", http_status=422
                    )
                if turn_no > expected_next:
                    raise InterviewConflictError(
                        f"turn_no 不匹配：当前等待第 {expected_next} 轮回答，收到 {turn_no}",
                        code="TURN_NO_MISMATCH",
                        http_status=409,
                    )

            # A3b 等待闸门：上一轮后台评估必须完成/注入后才能推进下一轮或进入终局
            await self._await_pending_evaluations(iid)
            before_turn = int(values.get("turn_no") or 0)
            resume_value: Any = {"answer": text, "early_end": True} if early_end else text
            if early_end and skip_evaluation:
                resume_value["skip_evaluation"] = True
            try:
                with step_trace_scope(trace_id):
                    result = await self._graph.ainvoke(Command(resume=resume_value), config=self._cfg(iid))
            except InterviewGraphError as exc:
                await self._record_failure(iid, values, exc.code, exc.message, exc.retryable, node=exc.node)
                raise InterviewUpstreamError(
                    redact_text(exc.message, max_len=300),
                    code=exc.code,
                    http_status=502,
                    retryable=exc.retryable,
                ) from exc
            except Exception as exc:  # noqa: BLE001 - 图异常统一转结构化错误
                await self._record_failure(iid, values, "INTERVIEW_RUNTIME_ERROR", str(exc), False, node="")
                raise InterviewUpstreamError(
                    redact_text(f"{type(exc).__name__}: {exc}", max_len=300),
                    code="INTERVIEW_RUNTIME_ERROR",
                    http_status=500,
                    retryable=False,
                ) from exc

            interrupted, new_payload = _extract_interrupt(result)
            state = _clean_state(result)
            next_type = str((new_payload or {}).get("type") or "")
            if not interrupted:
                status = "completed"
            elif next_type == "hr_decide":
                status = "awaiting_hr"
            else:
                status = "in_progress"
            await self._reconcile_persist(iid, state, status)
            await self._persist_interview(iid, state, status)
            refreshed = await self.store.get_interview(iid) or row
            report_row = await self.store.get_interview_report(iid)
            return InterviewResult(
                interview_id=iid,
                thread_id=thread_id_for_interview(iid),
                status=str(refreshed.get("status") or status),
                interrupted=interrupted,
                interrupt_payload=new_payload,
                state=state,
                report=report_row,
                turn_no=answered_turn_count(state),
                pending_rounds=int((new_payload or {}).get("pending_rounds") or 0),
                already_processed=int(state.get("turn_no") or 0) == before_turn,
            )

    def _already_completed_code(self, values: dict[str, Any]) -> str:
        hr = values.get("hr_decision") if isinstance(values.get("hr_decision"), dict) else {}
        if hr.get("final"):
            return "INTERVIEW_ALREADY_COMPLETED"
        return "INTERVIEW_NOT_RESUMABLE"

    async def _record_failure(
        self,
        interview_id: str,
        values: dict[str, Any],
        code: str,
        message: str,
        retryable: bool,
        *,
        node: str = "",
    ) -> None:
        """记录失败（不推进业务状态、不伪造报告；允许后续重试同一轮）。"""
        assert self.store is not None
        error = {
            "code": str(code or "INTERVIEW_RUNTIME_ERROR"),
            "message": redact_text(str(message or code or ""), max_len=300),
            "retryable": bool(retryable),
            "node": str(node or ""),
        }
        try:
            await self._persist_interview(interview_id, values, "aborted", error=error)
        except Exception:
            # 记录失败本身不掩盖原始错误
            pass

    # ------------------------------------------------------------------ #
    # 对外操作：HR 终局决策
    # ------------------------------------------------------------------ #
    async def submit_hr_decision(
        self,
        interview_id: str,
        decision: Any,
        reason: Any = "",
        *,
        operator: str = "hr",
        trace_id: str = "",
    ) -> InterviewResult:
        """HR 终局：通过→completed；待定→继续挂起并累加轮次；淘汰→必须非空理由。"""
        self._require()
        assert self._graph is not None and self.store is not None
        iid = str(interview_id or "").strip()
        if not iid:
            raise InterviewValidationError("interview_id 不能为空", code="INVALID_INTERVIEW_ID", http_status=400)

        lock = self._lock_for(iid)
        async with lock:
            row = await self.store.get_interview(iid)
            snap = await self._graph.aget_state(self._cfg(iid))
            values = dict(getattr(snap, "values", None) or {}) if snap is not None else {}
            if row is None or not values:
                raise InterviewNotFoundError(
                    f"面试不存在: {iid}", code="INTERVIEW_NOT_FOUND", http_status=404
                )
            interrupts = getattr(snap, "interrupts", None) or ()
            payload: dict[str, Any] | None = None
            if interrupts:
                first = interrupts[0]
                val = getattr(first, "value", first)
                payload = val if isinstance(val, dict) else {"value": val}
            if not interrupts:
                hr = values.get("hr_decision") if isinstance(values.get("hr_decision"), dict) else {}
                if hr.get("final"):
                    raise InterviewConflictError(
                        f"面试 {iid} 已完成 HR 终局决策（{hr.get('decision')!r}），不可重复决策",
                        code="INTERVIEW_ALREADY_COMPLETED",
                        http_status=409,
                    )
                raise InterviewConflictError(
                    f"面试 {iid} 当前不在 HR 决策阶段", code="INTERVIEW_INVALID_STATE", http_status=409
                )
            if str((payload or {}).get("type") or "") != "hr_decide":
                raise InterviewConflictError(
                    f"面试 {iid} 尚未进入 HR 终局决策阶段（当前等待候选人回答）",
                    code="INTERVIEW_NOT_AWAITING_HR",
                    http_status=409,
                )
            options = list((payload or {}).get("options") or self.bundle.interview.get("hr_decide_options") or _HR_OPTIONS)
            if not isinstance(decision, str) or decision not in options:
                raise InterviewValidationError(
                    f"decision 必须取 {options} 之一，收到 {decision!r}",
                    code="INVALID_HR_DECISION",
                    http_status=422,
                )
            clean_reason = str(reason or "").strip()
            if decision == "淘汰" and not clean_reason:
                raise InterviewValidationError(
                    "淘汰必须填写非空理由", code="HR_REASON_REQUIRED", http_status=422
                )
            self._sync_runtime_from_state(values)
            self._runtime.trace_id = str(trace_id or "")

            before_pending = int((payload or {}).get("pending_rounds") or 0)
            try:
                with step_trace_scope(trace_id):
                    result = await self._graph.ainvoke(
                        Command(resume={"decision": decision, "reason": clean_reason}),
                        config=self._cfg(iid),
                    )
            except InterviewGraphError as exc:
                await self._record_failure(iid, values, exc.code, exc.message, exc.retryable, node=exc.node)
                raise InterviewUpstreamError(
                    redact_text(exc.message, max_len=300),
                    code=exc.code,
                    http_status=502,
                    retryable=exc.retryable,
                ) from exc
            except Exception as exc:  # noqa: BLE001
                await self._record_failure(iid, values, "INTERVIEW_RUNTIME_ERROR", str(exc), False, node="")
                raise InterviewUpstreamError(
                    redact_text(f"{type(exc).__name__}: {exc}", max_len=300),
                    code="INTERVIEW_RUNTIME_ERROR",
                    http_status=500,
                    retryable=False,
                ) from exc

            interrupted, new_payload = _extract_interrupt(result)
            state = _clean_state(result)
            if interrupted and str((new_payload or {}).get("type") or "") == "hr_decide":
                # 待定：继续挂起，状态仍为 awaiting_hr；不写 decision_feedback。
                # 图节点在循环 interrupt 时尚未把本地累加的待定轮次写回 state，
                # 这里同步补写到持久化状态，保证刷新后待定轮次不丢。
                pending_count = int((new_payload or {}).get("pending_rounds") or before_pending + 1)
                if isinstance(state, dict):
                    state["hr_pending_rounds"] = pending_count
                await self._persist_interview(iid, state, "awaiting_hr")
                refreshed = await self.store.get_interview(iid) or row
                return InterviewResult(
                    interview_id=iid,
                    thread_id=thread_id_for_interview(iid),
                    status="awaiting_hr",
                    interrupted=True,
                    interrupt_payload=new_payload,
                    state=state,
                    report=await self.store.get_interview_report(iid),
                    turn_no=answered_turn_count(state),
                    pending_rounds=pending_count,
                )

            # 终局（通过 / 淘汰）：写报告 HR 字段、HR 消息、decision_feedback、会话状态
            hr_decision = state.get("hr_decision") if isinstance(state.get("hr_decision"), dict) else {}
            final_decision = str(hr_decision.get("decision") or decision)
            final_reason = str(hr_decision.get("reason") if hr_decision.get("reason") is not None else clean_reason)
            now = utc_now_iso()
            await self._reconcile_persist(iid, state, "completed")
            report_row = await self.store.get_interview_report(iid)
            if report_row is None and isinstance(state.get("final_report"), dict):
                report_row = await self.store.save_interview_report(
                    iid,
                    state["final_report"],
                    persona_snapshot=state.get("persona_snapshot") if isinstance(state.get("persona_snapshot"), dict) else {},
                    config_snapshot=state.get("config_snapshot") if isinstance(state.get("config_snapshot"), dict) else {},
                )
            try:
                await self.store.update_interview_report_hr(
                    iid, final_decision, final_reason, operator=operator, decided_at=now
                )
            except ValueError as exc:
                raise InterviewValidationError(str(exc), code="HR_REASON_REQUIRED", http_status=422) from exc

            turn_count = answered_turn_count(state)
            await self.store.save_interview_message(
                {
                    "interview_id": iid,
                    "turn_no": max(1, turn_count),
                    "role": "hr",
                    "content": f"HR 终局决策：{final_decision}；理由：{final_reason or '（无）'}",
                    "analysis_json": "{}",
                    "plan_json": json.dumps(
                        {"decision": final_decision, "operator": str(operator or "hr"), "at": now},
                        ensure_ascii=False,
                    ),
                    "created_at": now,
                }
            )
            config_snap = state.get("config_snapshot") if isinstance(state.get("config_snapshot"), dict) else {}
            snap_persona = state.get("persona_snapshot") if isinstance(state.get("persona_snapshot"), dict) else {}
            persona_id = str(snap_persona.get("persona_id") or row.get("persona_id") or "")
            persona_version = str(
                snap_persona.get("persona_version") or snap_persona.get("version") or row.get("persona_version") or ""
            )
            config_hash = str(
                config_snap.get("config_snapshot_hash")
                or config_snap.get("bundle_hash")
                or ""
            )
            feedback_id = "ifb:" + hashlib.sha256(f"{iid}:{final_decision}".encode("utf-8")).hexdigest()[:24]
            await self.store.record_decision_feedback(
                {
                    "feedback_id": feedback_id,
                    "decision_id": f"interview:{iid}",
                    "application_id": str(state.get("application_id") or row.get("application_id") or ""),
                    "run_version": int(row.get("run_version") or 1),
                    "decision": final_decision,
                    "reason_code": "HR_FINAL",
                    "reason_text": final_reason or "",
                    "operator": str(operator or "hr"),
                    "prompt_version": f"{persona_id}@{persona_version}" if persona_id else "",
                    "config_snapshot_hash": config_hash,
                    "created_at": now,
                }
            )
            await self._persist_interview(iid, state, "completed", ended_at=now)
            refreshed = await self.store.get_interview(iid) or row
            return InterviewResult(
                interview_id=iid,
                thread_id=thread_id_for_interview(iid),
                status="completed",
                interrupted=False,
                interrupt_payload=None,
                state=state,
                report=await self.store.get_interview_report(iid),
                turn_no=turn_count,
                pending_rounds=int(hr_decision.get("pending_rounds") or before_pending),
            )

    # ------------------------------------------------------------------ #
    # 查询 / 恢复 / 重连
    # ------------------------------------------------------------------ #
    async def reconcile(self, interview_id: str) -> None:
        """kill/重启后修复业务库与检查点的一致状态（幂等、不调用 LLM）。"""
        self._require()
        assert self._graph is not None and self.store is not None
        iid = str(interview_id or "").strip()
        if not iid:
            return
        row = await self.store.get_interview(iid)
        if row is None:
            return
        snap = await self._graph.aget_state(self._cfg(iid))
        values = dict(getattr(snap, "values", None) or {}) if snap is not None else {}
        if not values:
            return
        interrupts = getattr(snap, "interrupts", None) or ()
        payload: dict[str, Any] | None = None
        if interrupts:
            first = interrupts[0]
            val = getattr(first, "value", first)
            payload = val if isinstance(val, dict) else {"value": val}
        status = str(row.get("status") or "in_progress")
        if not interrupts:
            status = "completed"
        elif str((payload or {}).get("type") or "") == "hr_decide":
            status = "awaiting_hr"
            # 待定循环中图节点尚未把累加轮次写回 state；以中断 payload 的
            # pending_rounds 为准回填，避免刷新/重连后待定轮次被清零。
            payload_pending = int(payload.get("pending_rounds") or 0)
            if payload_pending > int(values.get("hr_pending_rounds") or 0):
                values["hr_pending_rounds"] = payload_pending
        if status == "aborted" and interrupts:
            status = "in_progress"
        self._sync_runtime_from_state(values)
        await self._reconcile_persist(iid, values, status)
        await self._persist_interview(iid, values, status)

    async def get_snapshot(self, interview_id: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """读取图状态与当前中断 payload（不存在返回空）。"""
        self._require()
        assert self._graph is not None
        snap = await self._graph.aget_state(self._cfg(str(interview_id)))
        values = dict(getattr(snap, "values", None) or {}) if snap is not None else {}
        interrupts = getattr(snap, "interrupts", None) or ()
        payload: dict[str, Any] | None = None
        if interrupts:
            first = interrupts[0]
            val = getattr(first, "value", first)
            payload = val if isinstance(val, dict) else {"value": val}
        return values, payload

    async def get_interview(self, interview_id: str) -> dict[str, Any]:
        """读取面试视图（如存在检查点则先对账修复业务库；不存在抛 404）。"""
        self._require()
        assert self.store is not None
        iid = str(interview_id or "").strip()
        row = await self.store.get_interview(iid)
        if row is None:
            raise InterviewNotFoundError(
                f"面试不存在: {iid}", code="INTERVIEW_NOT_FOUND", http_status=404
            )
        await self.reconcile(iid)
        row = await self.store.get_interview(iid) or row
        report_row = await self.store.get_interview_report(iid)
        return self.build_view(row, state=row.get("state") if isinstance(row.get("state"), dict) else {}, report_row=report_row)

    async def get_report(self, interview_id: str) -> dict[str, Any]:
        """读取终评报告（含 HR 字段）。

        契约（D-M2-06，以报告是否已生成为界）：
        - 面试不存在 → 404 INTERVIEW_NOT_FOUND；
        - 面试存在但终评报告尚未生成（in_progress/aborted 等未结束）→ 409 REPORT_NOT_READY；
        - awaiting_hr（报告已生成、待 HR 决策，hr_decision=null）与 completed → 200。
        """
        self._require()
        assert self.store is not None
        iid = str(interview_id or "").strip()
        interview = await self.store.get_interview(iid)
        if interview is None:
            raise InterviewNotFoundError(
                f"面试不存在: {iid}", code="INTERVIEW_NOT_FOUND", http_status=404
            )
        row = await self.store.get_interview_report(iid)
        if row is None:
            raise InterviewConflictError(
                f"终评报告尚未生成（面试尚未结束）: {iid}",
                code="REPORT_NOT_READY",
                http_status=409,
            )
        return row

    async def list_interviews(self, application_id: str | None = None) -> list[dict[str, Any]]:
        self._require()
        assert self.store is not None
        rows = await self.store.list_interviews(application_id)
        out: list[dict[str, Any]] = []
        for row in rows:
            report_row = await self.store.get_interview_report(str(row.get("interview_id") or ""))
            out.append(
                self.build_view(row, state=row.get("state") if isinstance(row.get("state"), dict) else {}, report_row=report_row)
            )
        return out

    async def list_messages(self, interview_id: str, *, after_turn_no: int | None = None) -> list[dict[str, Any]]:
        self._require()
        assert self.store is not None
        row = await self.store.get_interview(str(interview_id))
        if row is None:
            raise InterviewNotFoundError(
                f"面试不存在: {interview_id}", code="INTERVIEW_NOT_FOUND", http_status=404
            )
        return await self.store.list_interview_messages(str(interview_id), after_turn_no=after_turn_no)


__all__ = [
    "InterviewConflictError",
    "InterviewNotFoundError",
    "InterviewResult",
    "InterviewService",
    "InterviewServiceError",
    "InterviewUpstreamError",
    "InterviewValidationError",
    "RECURSION_LIMIT",
]
