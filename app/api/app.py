"""FastAPI 路由层（M1）：薄适配层，不持有业务真相。

统一约定：
- 成功响应：``{"ok": true, "data": ..., "trace_id": "..."}``；
- 失败响应：``{"ok": false, "error": {"code", "message", "details"?}, "trace_id": "..."}``；
- 每个响应都带 ``X-Trace-ID`` 头；日志与错误消息统一经 ``redact_text`` 脱敏。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Request, Response, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.db import (
    BusinessStore,
    QuestionSetImmutableError,
    RunVersionConflictError,
    ScreeningJobActiveError,
    ScreeningJobIdempotencyConflictError,
)
from app.services.screening_jobs import (
    ACTIVE_JOB_STATUSES,
    DELIVERABLE_RUN_STATUSES,
    ScreeningJobManager,
    is_retryable_screen_attempt,
    job_api_status,
    job_public_view,
)
from app.core.personas import PersonaError, load_persona_assets
from app.core.object_store import (
    ObjectStoreError,
    build_object_store,
    persist_parsed_document,
)
from app.core.error_summary import summarize_run_error
from app.core.redaction import redact_text
from app.core.settings import Settings, load_settings
from app.core.stage_tracker import get_stage, is_running_stage
from app.domain.enums import DegreeLevel, DocumentKind, HRDecision, RerunFrom
from app.domain.models import JobSpec
from app.engine.interview_service import (
    InterviewService,
    InterviewServiceError,
)
from app.engine.service import EngineResult, ScreeningEngine, ThreadReadOnlyError
from app.services.ingest import MAX_FILE_BYTES, IngestError, parse_file
from app.services.knowledge import get_last_rag_status

logger = logging.getLogger(__name__)

# 支持上传解析的简历后缀（与 ingest.parse_file 保持一致）
_ALLOWED_RESUME_SUFFIXES = {".md", ".markdown", ".txt", ".docx", ".pdf"}
# 原始简历文件下载时的媒体类型（仅按白名单后缀映射，未知后缀回落为二进制流）
_RESUME_MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".md": "text/markdown; charset=utf-8",
    ".markdown": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}
# 仅 PDF 允许浏览器内联预览；其余一律按附件下载，避免把上传内容当页面渲染（防存储型 XSS）。
_INLINE_RESUME_SUFFIXES = frozenset({".pdf"})


def _content_disposition(disposition: str, filename: str) -> str:
    """构造 Content-Disposition：清洗控制字符/路径分隔符，ASCII 回退名 + RFC 5987 UTF-8 文件名。"""
    cleaned = "".join(
        ch for ch in filename if ch >= " " and ch not in r'\/:*?"<>|'
    ).strip()[:120] or "resume"
    ascii_name = "".join(
        ch if 32 <= ord(ch) < 127 and ch not in '"\\' else "_" for ch in cleaned
    ) or "resume"
    return f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(cleaned, safe='')}"


_DECISION_VALUES = {item.value for item in HRDecision}
_RERUN_FROM_VALUES = {item.value for item in RerunFrom}
# 响应/日志里出现的“凭据类环境变量名”一律视为敏感名称（只脱敏名称，不回显任何值）。
_ENV_SECRET_NAME_RE = re.compile(
    r"[A-Za-z][A-Za-z0-9_]*(?:SECRET|ACCESS_KEY|API_KEY|TOKEN|PASSWORD|PASSWD|CREDENTIAL)[A-Za-z0-9_]*",
    re.IGNORECASE,
)
# 硬门槛终态（无 HR 决策可执行）在 API 层返回 SCREENING_NOT_ACTIONABLE；
# 旧版本只读（驳回后的 v1 等）保持 M0 冻结码 RUN_READ_ONLY。
_HARD_GATE_READONLY_STATUSES = frozenset({"rejected_hard_gate", "needs_manual_education"})


# --------------------------------------------------------------------------- #
# 错误与响应工具
# --------------------------------------------------------------------------- #
class ApiError(Exception):
    """业务可预期的 HTTP 错误（由统一异常处理器转成错误信封）。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = int(status_code)
        self.code = code
        self.message = message
        self.details = details
        self.retryable = bool(retryable)


def _trace_id(request: Request) -> str:
    """取本次请求的 trace_id（中间件注入；异常处理器也复用同一值）。"""
    value = getattr(request.state, "trace_id", None)
    if not value:
        value = uuid.uuid4().hex
        request.state.trace_id = value
    return str(value)


def _ok(
    request: Request,
    data: Any,
    *,
    status_code: int = 200,
    evidence_refs: list[str] | None = None,
    meta: dict[str, Any] | None = None,
) -> JSONResponse:
    """成功信封：M1 字段 + M2 统一 envelope（error/evidence_refs/meta），兼容既有调用。"""
    trace = _trace_id(request)
    body = {
        "ok": True,
        "data": data,
        "error": None,
        "evidence_refs": list(evidence_refs or []),
        "meta": dict(meta or {}),
        "trace_id": trace,
    }
    return JSONResponse(
        status_code=status_code,
        content=jsonable_encoder(body),
        headers={"X-Trace-ID": trace},
    )


def _error_response(
    request: Request,
    *,
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    retryable: bool = False,
    evidence_refs: list[str] | None = None,
    meta: dict[str, Any] | None = None,
) -> JSONResponse:
    trace = _trace_id(request)
    err: dict[str, Any] = {
        "code": code,
        "message": redact_text(message, max_len=500),
        "retryable": bool(retryable),
    }
    if details:
        err["details"] = details
    body = {
        "ok": False,
        "data": None,
        "error": err,
        "evidence_refs": list(evidence_refs or []),
        "meta": dict(meta or {}),
        "trace_id": trace,
    }
    return JSONResponse(
        status_code=status_code,
        content=jsonable_encoder(body),
        headers={"X-Trace-ID": trace},
    )


def _safe_message(exc: BaseException) -> str:
    """异常消息统一脱敏并截断，避免把密钥/连接串回显给客户端。"""
    return redact_text(f"{type(exc).__name__}: {exc}", max_len=500)


# --------------------------------------------------------------------------- #
# 请求体模型
# --------------------------------------------------------------------------- #
class JobIn(BaseModel):
    """创建/更新职位入参；允许附带金标 jd.json 的 notes 等扩展字段。"""

    model_config = ConfigDict(extra="allow")

    job_id: str | None = None
    title: str = Field(min_length=1)
    seniority: str = "mid"
    domain: str = ""
    job_family: str = ""
    must_have: list[str] = Field(default_factory=list)
    nice_to_have: list[str] = Field(default_factory=list)
    responsibilities: list[str] = Field(default_factory=list)
    soft_skills: list[str] = Field(default_factory=list)
    disqualifiers: list[str] = Field(default_factory=list)
    years_required: float | None = None
    min_degree: DegreeLevel = DegreeLevel.BACHELOR


class ScreeningIn(BaseModel):
    """创建筛选入参：可选 application_id（缺省自动生成）。"""

    application_id: str | None = None
    job_id: str = Field(min_length=1)
    resume_doc_id: str = Field(min_length=1)


class DecisionIn(BaseModel):
    """HR 决策入参（四值，reason 必填非空）。"""

    application_id: str = Field(min_length=1)
    run_version: int = 1
    decision: str
    reason: str
    rerun_from: str | None = None
    operator: str = "hr"
    decision_id: str | None = None


class InterviewCreateIn(BaseModel):
    """创建面试入参（场景二）：必须绑定已锁版题单与白名单人设。"""

    application_id: str = Field(min_length=1)
    persona_id: str = Field(min_length=1)
    question_set_id: str | None = None
    run_version: int = 1
    interview_id: str | None = None
    total_turns_max: int | None = None


class InterviewAnswerIn(BaseModel):
    """提交面试回答入参；early_end=True 表示候选人主动提前结束。"""

    answer: str = ""
    # 故意接收任意 JSON 值后在服务层统一校验：避免 Pydantic 把 true 强制转成 1，
    # 从而让布尔/浮点/字符串轮次也返回 422 INVALID_TURN_NO（与 service 口径一致）。
    turn_no: Any = Field(
        default=None,
        description="正整数轮次；省略时按紧邻同文重放识别",
        json_schema_extra={"type": "integer"},
    )
    early_end: bool = False


class InterviewHrDecisionIn(BaseModel):
    """HR 终局决策入参（通过/待定/淘汰；淘汰必须填写非空理由）。"""

    decision: str
    reason: str = ""
    operator: str = "hr"


# --------------------------------------------------------------------------- #
# 视图/摘要工具（只暴露安全字段，不 dump 简历原文）
# --------------------------------------------------------------------------- #
def _report_summary(report: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(report, dict) or not report:
        return None
    dims = report.get("dimensions") or []
    dim_summary = []
    for d in dims:
        if isinstance(d, dict):
            dim_summary.append(
                {k: d.get(k) for k in ("id", "name", "weight", "score", "status") if k in d}
            )
    return {
        "application_id": report.get("application_id"),
        "job_id": report.get("job_id"),
        "total": report.get("total"),
        "base_100": report.get("base_100"),
        "score_status": report.get("score_status"),
        "decision_suggestion": report.get("decision_suggestion"),
        "hard_gate": report.get("hard_gate"),
        "flags": report.get("flags") or [],
        "dimensions": dim_summary,
        "prompt_version": report.get("prompt_version", ""),
        "prompt_hash": report.get("prompt_hash", ""),
        "model": report.get("model", ""),
        "mode": report.get("mode", ""),
        # D-RAG-03：报告摘要透传 RAG 后端/降级事实；报告生成早于出题检索时回填最近状态（未构建即显式降级默认值）
        "rag_status": report.get("rag_status") or get_last_rag_status(),
    }


def _question_set_summary(qs: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(qs, dict) or not qs:
        return None
    questions = qs.get("questions") or []
    return {
        "id": qs.get("id"),
        "status": qs.get("status"),
        "version": qs.get("version"),
        "hash": qs.get("hash"),
        "count": len(questions),
        "prompt_version": qs.get("prompt_version", ""),
        "prompt_hash": qs.get("prompt_hash", ""),
        "model": qs.get("model", ""),
        "mode": qs.get("mode", ""),
        # D-RAG-03：题单摘要透传 RAG 后端/降级事实
        "rag_status": qs.get("rag_status") or {},
    }


def _screening_view(result: EngineResult) -> dict[str, Any]:
    state = result.state or {}
    return {
        "application_id": state.get("application_id"),
        "run_version": state.get("run_version"),
        "thread_id": result.thread_id,
        "status": result.status,
        "interrupted": result.interrupted,
        "interrupt": result.interrupt_payload,
        "phase": state.get("phase"),
        "next_action": state.get("next_action"),
        "match_report": _report_summary(state.get("match_report")),
        "question_set": _question_set_summary(state.get("question_set")),
        "rag_status": state.get("rag_status")
        or (state.get("question_set") or {}).get("rag_status")
        or get_last_rag_status(),
        # 运行错误对外只返回「前缀:错误码:固定短中文提示」脱敏摘要，不回显原始错误正文/PII。
        "error": summarize_run_error(state.get("error")),
        "validation_errors": state.get("validation_errors") or [],
    }


def _snapshot_interrupt_payload(snapshot: Any) -> tuple[bool, dict[str, Any] | None]:
    interrupts = getattr(snapshot, "interrupts", None) or ()
    if not interrupts:
        return False, None
    first = interrupts[0]
    value = getattr(first, "value", None)
    if isinstance(value, dict):
        return True, value
    return True, {"value": value}


def _snapshot_view(
    app_id: str,
    run_version: int,
    snapshot: Any,
    run_row: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    values = getattr(snapshot, "values", None) if snapshot is not None else None
    if not values:
        return None
    interrupted, payload = _snapshot_interrupt_payload(snapshot)
    status = values.get("status")
    if interrupted:
        gate = (payload or {}).get("gate")
        if gate == "hr_gate":
            status = "awaiting_hr"
    return {
        "application_id": app_id,
        "run_version": int(run_version),
        "thread_id": values.get("thread_id"),
        "status": status,
        "interrupted": interrupted,
        "interrupt": payload,
        "phase": values.get("phase"),
        "next_action": values.get("next_action"),
        "match_report": _report_summary(values.get("match_report")),
        "question_set": _question_set_summary(values.get("question_set")),
        "rag_status": values.get("rag_status")
        or (values.get("question_set") or {}).get("rag_status")
        or get_last_rag_status(),
        # 运行错误对外只返回脱敏摘要；run_row 已由 _decode_run_row 同步脱敏 final_payload.error。
        "error": summarize_run_error(values.get("error")),
        "validation_errors": values.get("validation_errors") or [],
        "run": run_row,
    }


def _decode_run_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    raw = out.pop("final_payload_json", None)
    if raw:
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            payload = {}
    else:
        payload = {}
    if isinstance(payload, dict) and "error" in payload:
        # 落库的 final_payload.error 可能是内部错误原文；API 读模型统一收敛为脱敏摘要。
        payload = {**payload, "error": summarize_run_error(payload.get("error"))}
    out["final_payload"] = payload if isinstance(payload, dict) else {}
    return out


def _parse_decision_payload(payload: Any) -> dict[str, Any]:
    """校验 HR 决策入参（与图内 _parse_hr_decision 口径一致），非法抛 ApiError 422。"""
    if not isinstance(payload, dict):
        raise ApiError(422, "INVALID_DECISION", "HR 决策必须是对象")
    decision = str(payload.get("decision") or "").strip()
    if decision not in _DECISION_VALUES:
        raise ApiError(
            422,
            "INVALID_DECISION",
            f"decision 必须是 {'/'.join(sorted(_DECISION_VALUES))} 之一，当前为 {decision!r}",
        )
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise ApiError(422, "INVALID_DECISION", "HR 决策 reason 必填且不能为空白")
    out: dict[str, Any] = {
        "decision": decision,
        "reason": reason,
        "operator": str(payload.get("operator") or "hr"),
    }
    if payload.get("decision_id"):
        out["decision_id"] = str(payload["decision_id"])
    rerun_from = payload.get("rerun_from")
    if rerun_from not in (None, ""):
        if decision != HRDecision.REJECT.value:
            raise ApiError(422, "INVALID_DECISION", "rerun_from 仅驳回时可指定")
        if rerun_from not in _RERUN_FROM_VALUES:
            raise ApiError(
                422,
                "INVALID_DECISION",
                f"rerun_from 必须是 {'/'.join(sorted(_RERUN_FROM_VALUES))} 之一",
            )
        out["rerun_from"] = rerun_from
    return out


def _config_cache_meta(cache: Any) -> dict[str, Any]:
    """配置三级缓存可观察摘要（供 /api/health）；只读属性，不访问 Redis/DB，不泄露 URL/凭据/路径。"""
    if cache is None:
        return {
            "l2_backend": "null",
            "l2_status": "disabled",
            "last_source": "",
            "last_key": "",
            "degraded": True,
        }
    l2 = getattr(cache, "l2", None)
    l2_backend = str(getattr(l2, "backend", "null") or "null")
    l2_status = str(getattr(l2, "status", "disabled") or "disabled")
    degraded = getattr(l2, "degraded", None)
    if degraded is None:
        degraded = l2_status != "enabled"
    return {
        "l2_backend": l2_backend,
        "l2_status": l2_status,
        "last_source": str(getattr(cache, "last_source", "") or ""),
        "last_key": str(getattr(cache, "last_key", "") or ""),
        "degraded": bool(degraded),
    }


def _object_store_meta(info: Any) -> dict[str, Any]:
    """对象存储状态摘要（供 health/上传/筛选用）；回退原因先脱敏再输出。"""
    # 顺序：先按值形态脱敏（URL/Bearer/key=value 等），再抹掉凭据类环境变量名，最后截断。
    reason = redact_text(str(getattr(info, "fallback_reason", "") or ""))
    reason = _ENV_SECRET_NAME_RE.sub("[redacted]", reason)
    return {
        "backend": getattr(info, "backend", ""),
        "fallback": bool(getattr(info, "fallback", False)),
        "fallback_reason": reason,
    }


def _question_set_markdown(qs_doc: dict[str, Any]) -> str:
    """把题单渲染为 Markdown 导出文本（供 HR 复制/存档）。"""
    lines: list[str] = []
    title = str(qs_doc.get("id") or "question-set")
    lines.append(f"# 题单 {title}")
    lines.append("")
    lines.append(f"- job_id: {qs_doc.get('job_id', '')}")
    lines.append(f"- version: {qs_doc.get('version', 1)}")
    lines.append(f"- status: {qs_doc.get('status', '')}")
    lines.append(f"- hash: {qs_doc.get('hash', '')}")
    rag = qs_doc.get("rag_status")
    if isinstance(rag, dict) and rag:
        # D-RAG-03：导出 Markdown 同步展示 RAG 后端/降级事实，避免把降级路径误读为真实 BGE/Milvus
        lines.append(
            f"- rag_status: backend={rag.get('backend', '')} degraded={bool(rag.get('degraded'))} "
            f"embedding_backend={rag.get('embedding_backend', '')} "
            f"reranker_backend={rag.get('reranker_backend', '')}"
        )
        reason = str(rag.get("degraded_reason") or "").strip()
        if reason:
            lines.append(f"- rag_degraded_reason: {reason[:300]}")
    lines.append("")
    for idx, q in enumerate(qs_doc.get("questions") or [], start=1):
        if not isinstance(q, dict):
            continue
        lines.append(f"## 第 {idx} 题 · {q.get('difficulty', '')} · {q.get('category', '')}")
        lines.append("")
        lines.append(str(q.get("question") or ""))
        lines.append("")
        if q.get("why_this_candidate"):
            lines.append(f"- 为什么问这位候选人：{q['why_this_candidate']}")
        if q.get("assess_points"):
            lines.append(f"- 考察点：{'；'.join(str(x) for x in q['assess_points'])}")
        anchors = q.get("anchors") or {}
        if isinstance(anchors, dict):
            lines.append(
                f"- 锚点 5：{anchors.get('5', anchors.get('excellent', ''))}；"
                f"3：{anchors.get('3', anchors.get('qualified', ''))}；"
                f"1：{anchors.get('1', anchors.get('unqualified', ''))}"
            )
        if q.get("follow_ups"):
            lines.append("- 追问：" + "；".join(str(x) for x in q["follow_ups"]))
        if q.get("reference_answer_outline"):
            lines.append(f"- 参考答案要点：{q['reference_answer_outline']}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# 前端静态托管（M3-D）：Vue 构建产物由 FastAPI 同源托管
# --------------------------------------------------------------------------- #
_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_FRONTEND_DIST_DIR = _REPO_ROOT / "web" / "dist"
_FRONTEND_DIST_ENV = "MIANSHIYA_FRONTEND_DIST_DIR"

# dist 缺失时的中文引导页：只给相对构建命令，不暴露本机绝对路径/堆栈。
_FRONTEND_BUILD_GUIDE_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>识才工作台 · 前端尚未构建</title>
  <style>
    body { margin: 0; font-family: "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
           background: #f3f5fb; color: #0f172a; }
    main { max-width: 720px; margin: 8vh auto; padding: 36px 40px; background: #fff;
           border: 1px solid #e2e8f0; border-radius: 18px;
           box-shadow: 0 8px 30px rgba(15, 23, 42, .06); }
    h1 { margin: 0 0 12px; font-size: 26px; }
    p { line-height: 1.7; color: #475569; }
    pre { margin: 18px 0; padding: 16px 18px; background: #0b1324; color: #e2e8f0;
          border-radius: 12px; overflow-x: auto; font-size: 14px; line-height: 1.7; }
    code { font-family: "Cascadia Code", Consolas, monospace; }
    .hint { font-size: 14px; color: #64748b; }
  </style>
</head>
<body>
  <main>
    <h1>前端工作台尚未构建</h1>
    <p>后端服务已正常启动，但没有找到前端构建产物。请先在仓库根目录构建工作台，再刷新本页：</p>
    <pre><code>cd web
npm ci
npm run build</code></pre>
    <p class="hint">也可以直接在仓库根目录执行：<code>npm --prefix web ci &amp;&amp; npm run build</code>。</p>
    <p class="hint">构建完成后无需重启后端，刷新本页即可。API 健康检查始终可用：<code>/api/health</code>。</p>
  </main>
</body>
</html>
"""


def _resolve_frontend_dist_dir(frontend_dist_dir: str | Path | None = None) -> Path:
    """解析前端构建产物目录：显式参数 > 环境变量 > 默认 web/dist。"""
    if frontend_dist_dir is not None and str(frontend_dist_dir).strip():
        return Path(frontend_dist_dir).expanduser().resolve()
    env_value = os.environ.get(_FRONTEND_DIST_ENV, "").strip()
    if env_value:
        return Path(env_value).expanduser().resolve()
    return _DEFAULT_FRONTEND_DIST_DIR.resolve()


def _frontend_build_guide() -> HTMLResponse:
    return HTMLResponse(
        content=_FRONTEND_BUILD_GUIDE_HTML,
        status_code=503,
        headers={"Cache-Control": "no-store"},
    )


def _dist_file(dist_dir: Path, rel_path: str) -> Path | None:
    """把相对路径安全解析到 dist 目录内；越界、目录或不存在一律返回 None。"""
    candidate_rel = rel_path.lstrip("/")
    if not candidate_rel:
        return None
    try:
        target = (dist_dir / candidate_rel).resolve()
        target.relative_to(dist_dir.resolve())
    except (OSError, ValueError):
        return None
    return target if target.is_file() else None


# --------------------------------------------------------------------------- #
# 应用工厂
# --------------------------------------------------------------------------- #
def create_app(
    settings: Settings | None = None,
    *,
    provider: Any = None,
    registry: Any = None,
    business_db_path: str | Path | None = None,
    checkpoint_db_path: str | Path | None = None,
    frontend_dist_dir: str | Path | None = None,
) -> FastAPI:
    """构造 FastAPI 应用；测试可注入临时 DB 路径与确定性 provider。"""
    resolved_settings = settings or load_settings()
    resolved_dist_dir = _resolve_frontend_dist_dir(frontend_dist_dir)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        from app.core.runtime_cache import build_runtime_config_cache

        config_cache = build_runtime_config_cache(
            resolved_settings,
            business_db_path=business_db_path if business_db_path is not None else resolved_settings.business_db_path,
        )
        engine = ScreeningEngine(
            resolved_settings,
            provider=provider,
            registry=registry,
            business_db_path=business_db_path,
            checkpoint_db_path=checkpoint_db_path,
            config_cache=config_cache,
        )
        await engine.open()
        interview_service = InterviewService(
            resolved_settings,
            provider=provider,
            business_db_path=business_db_path,
            checkpoint_db_path=checkpoint_db_path,
            config_cache=config_cache,
        )
        await interview_service.open()
        object_store, object_info = build_object_store(
            resolved_settings.local_object_dir,
            minio_endpoint=resolved_settings.minio_endpoint,
            minio_access_key=resolved_settings.minio_access_key,
            minio_secret_key=resolved_settings.minio_secret_key,
            minio_bucket=resolved_settings.minio_bucket,
            minio_secure=resolved_settings.minio_secure,
        )
        job_manager = ScreeningJobManager(
            engine,
            resolved_settings,
            object_store=object_store,
        )
        application.state.engine = engine
        application.state.interview_service = interview_service
        application.state.config_cache = config_cache
        application.state.object_store = object_store
        application.state.object_store_info = object_info
        application.state.job_manager = job_manager
        await job_manager.start()
        try:
            yield
        finally:
            await job_manager.stop()
            await interview_service.close()
            await engine.close()

    application = FastAPI(title="AI Recruiting Copilot API", version="0.1.0", lifespan=lifespan)
    application.state.settings = resolved_settings
    application.state.frontend_dist_dir = resolved_dist_dir

    # 中间件：生成/透传 trace_id，并把 X-Trace-ID 写回响应头
    @application.middleware("http")
    async def _trace_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
        incoming = request.headers.get("X-Trace-ID", "").strip()
        request.state.trace_id = incoming[:64] if incoming else uuid.uuid4().hex
        response = await call_next(request)
        response.headers["X-Trace-ID"] = request.state.trace_id
        return response

    # ------------------------------------------------------------------ #
    # 统一异常处理器
    # ------------------------------------------------------------------ #
    @application.exception_handler(ApiError)
    async def _handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        return _error_response(
            request,
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            details=exc.details,
        )

    @application.exception_handler(RunVersionConflictError)
    async def _handle_run_version_conflict(
        request: Request, exc: RunVersionConflictError
    ) -> JSONResponse:
        return _error_response(
            request,
            status_code=409,
            code="RUN_VERSION_CONFLICT",
            message=redact_text(str(exc), max_len=500),
        )

    @application.exception_handler(QuestionSetImmutableError)
    async def _handle_question_set_immutable(
        request: Request, exc: QuestionSetImmutableError
    ) -> JSONResponse:
        return _error_response(
            request,
            status_code=409,
            code="QUESTION_SET_IMMUTABLE",
            message=redact_text(str(exc), max_len=500),
        )

    @application.exception_handler(InterviewServiceError)
    async def _handle_interview_error(request: Request, exc: InterviewServiceError) -> JSONResponse:
        return _error_response(
            request,
            status_code=int(getattr(exc, "http_status", 400) or 400),
            code=str(getattr(exc, "code", "INTERVIEW_ERROR")),
            message=str(exc),
            retryable=bool(getattr(exc, "retryable", False)),
        )

    @application.exception_handler(RequestValidationError)
    async def _handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = []
        for err in exc.errors()[:10]:
            details.append(
                {
                    "loc": [str(x) for x in (err.get("loc") or ())],
                    "msg": redact_text(str(err.get("msg") or ""), max_len=200),
                }
            )
        return _error_response(
            request,
            status_code=422,
            code="VALIDATION_ERROR",
            message="请求参数校验失败",
            details={"errors": details},
        )

    @application.exception_handler(StarletteHTTPException)
    async def _handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR"
        return _error_response(
            request,
            status_code=exc.status_code,
            code=code,
            message=redact_text(str(exc.detail or ""), max_len=500),
        )

    @application.exception_handler(Exception)
    async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        trace = _trace_id(request)
        # 异常类型/堆栈/原始消息只进服务端日志；对外固定文案，避免泄露 SQL、表名或实现细节。
        logger.exception(
            "未处理异常 trace_id=%s type=%s: %s",
            trace,
            type(exc).__name__,
            _safe_message(exc),
        )
        return _error_response(
            request,
            status_code=500,
            code="INTERNAL_ERROR",
            message=f"服务内部错误，请稍后重试（trace_id={trace}）",
        )

    # ------------------------------------------------------------------ #
    # 内部辅助
    # ------------------------------------------------------------------ #
    def _store(request: Request) -> BusinessStore:
        engine: ScreeningEngine = request.app.state.engine
        store = engine.store
        if store is None:  # pragma: no cover
            raise ApiError(503, "ENGINE_NOT_READY", "引擎尚未初始化完成")
        return store

    def _engine(request: Request) -> ScreeningEngine:
        return request.app.state.engine

    def _job_manager(request: Request) -> ScreeningJobManager:
        manager: ScreeningJobManager | None = getattr(request.app.state, "job_manager", None)
        if manager is None:  # pragma: no cover - lifespan 未执行
            raise ApiError(503, "JOB_MANAGER_NOT_READY", "任务队列尚未初始化完成")
        return manager

    def _idempotency_key(request: Request) -> str | None:
        raw = request.headers.get("Idempotency-Key", "").strip()
        return raw[:200] if raw else None

    def _request_hash(payload: dict[str, Any]) -> str:
        """只覆盖业务字段（排序 JSON，不含 trace_id/时间）。"""
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _review_stage_for(
        view: dict[str, Any] | None, *, active_job: dict[str, Any] | None = None
    ) -> str:
        if active_job is not None:
            return "preliminary"
        if isinstance(view, dict):
            if view.get("match_report"):
                return "final"
            status = str(view.get("status") or "")
            if status in (
                "awaiting_hr",
                "completed",
                "rejected_hard_gate",
                "needs_manual_education",
                "unqualified",
                "error",
            ):
                return "final"
        return "preliminary"

    async def _job_for_scope(
        store: BusinessStore, application_id: str, run_version: int
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """返回 (active_job, latest_job)（同 application/run_version）。"""
        active = await store.get_active_screening_job(application_id)
        if active is not None and int(active.get("run_version") or 1) != int(run_version):
            active = None
        latest = await store.get_latest_screening_job(application_id, run_version=int(run_version))
        return active, latest

    async def _handle_job_store_error(exc: Exception) -> None:
        if isinstance(exc, ScreeningJobActiveError):
            raise ApiError(409, "SCREENING_JOB_ACTIVE", "该申请已有进行中的任务，请等待完成或先取消")
        if isinstance(exc, ScreeningJobIdempotencyConflictError):
            raise ApiError(409, "IDEMPOTENCY_CONFLICT", "同一 Idempotency-Key 对应的请求体不一致")
        raise exc

    def _interview_service(request: Request) -> InterviewService:
        service: InterviewService | None = getattr(
            request.app.state, "interview_service", None
        )
        if service is None:  # pragma: no cover - lifespan 未执行
            raise ApiError(503, "INTERVIEW_SERVICE_NOT_READY", "面试服务尚未初始化完成")
        return service

    async def _get_job_or_404(store: BusinessStore, job_id: str) -> dict[str, Any]:
        job = await store.get_job(job_id)
        if job is None:
            raise ApiError(404, "JOB_NOT_FOUND", f"职位 {job_id} 不存在")
        return job

    # ------------------------------------------------------------------ #
    # 健康检查
    # ------------------------------------------------------------------ #
    @application.get("/api/health")
    async def health(request: Request) -> JSONResponse:
        engine = _engine(request)
        info = request.app.state.object_store_info
        return _ok(
            request,
            {
                "status": "ok",
                "mode": getattr(getattr(engine, "provider", None), "mode", None) or resolved_settings.llm_mode,
                "llm_mode": resolved_settings.llm_mode,
                "object_store": _object_store_meta(info),
                # S0：运行期配置缓存状态只读属性，不触发 Redis ping/访问 L3，不暴露 URL/凭据/路径
                "config_cache": _config_cache_meta(getattr(request.app.state, "config_cache", None)),
                # D-RAG-03：RAG 状态事实只读进程内缓存，绝不在此触发模型加载/重建或 Milvus 请求
                "rag": get_last_rag_status(),
            },
        )

    @application.get("/api/personas")
    async def list_personas(request: Request) -> JSONResponse:
        """白名单人设摘要读模型：只暴露标签/版本/描述/真实 prompt_hash，不返回原文。"""
        try:
            _core, packages = load_persona_assets(resolved_settings.config_dir)
        except PersonaError as exc:
            raise ApiError(
                500,
                "PERSONA_ASSETS_INVALID",
                f"人设资产校验失败（{exc.code}），无法提供面试官人设列表",
            )
        personas: list[dict[str, Any]] = []
        for persona_id, pkg in packages.items():
            manifest = pkg.manifest or {}
            personas.append(
                {
                    "persona_id": pkg.persona_id,
                    "label": pkg.label,
                    "version": pkg.version,
                    "description": str(manifest.get("description") or ""),
                    "status": str(manifest.get("status") or "active"),
                    "available": True,
                    "prompt_hash": pkg.prompt_hash,
                    "core_version": pkg.core_version,
                }
            )
        return _ok(request, {"personas": personas, "count": len(personas)})

    # ------------------------------------------------------------------ #
    # 职位 CRUD
    # ------------------------------------------------------------------ #
    @application.post("/api/jobs")
    async def create_job(request: Request, payload: JobIn) -> JSONResponse:
        store = _store(request)
        raw = payload.model_dump(mode="json")
        job_id = str(payload.job_id or f"job-{uuid.uuid4().hex[:8]}")
        raw["job_id"] = job_id
        try:
            JobSpec.model_validate(raw)
        except ValidationError as exc:
            raise ApiError(422, "INVALID_JOB", f"职位字段校验失败: {exc.errors()[0].get('msg')}")
        existing = await store.get_job(job_id)
        if existing is not None:
            raise ApiError(409, "JOB_EXISTS", f"职位 {job_id} 已存在")
        saved = await store.upsert_job(raw, status="active")
        return _ok(request, {"job": saved}, status_code=201)

    @application.get("/api/jobs")
    async def list_jobs(request: Request, include_archived: bool = False) -> JSONResponse:
        store = _store(request)
        jobs = await store.list_jobs(include_archived=include_archived)
        return _ok(request, {"jobs": jobs, "total": len(jobs)})

    @application.get("/api/jobs/{job_id}")
    async def get_job(request: Request, job_id: str) -> JSONResponse:
        store = _store(request)
        job = await _get_job_or_404(store, job_id)
        return _ok(request, {"job": job})

    @application.put("/api/jobs/{job_id}")
    async def update_job(request: Request, job_id: str, payload: JobIn) -> JSONResponse:
        store = _store(request)
        await _get_job_or_404(store, job_id)
        raw = payload.model_dump(mode="json")
        raw["job_id"] = job_id
        try:
            JobSpec.model_validate(raw)
        except ValidationError as exc:
            raise ApiError(422, "INVALID_JOB", f"职位字段校验失败: {exc.errors()[0].get('msg')}")
        saved = await store.upsert_job(raw, status="active")
        return _ok(request, {"job": saved})

    @application.delete("/api/jobs/{job_id}")
    async def delete_job(request: Request, job_id: str) -> JSONResponse:
        store = _store(request)
        await _get_job_or_404(store, job_id)
        try:
            deleted = await store.delete_job(job_id)
        except sqlite3.IntegrityError:
            # 被试题等外键引用时改为归档（软删），保留审计链
            await store.set_job_status(job_id, "archived")
            return _ok(request, {"job_id": job_id, "deleted": False, "archived": True})
        if not deleted:
            raise ApiError(404, "JOB_NOT_FOUND", f"职位 {job_id} 不存在")
        return _ok(request, {"job_id": job_id, "deleted": True, "archived": False})

    # ------------------------------------------------------------------ #
    # 简历上传（multipart，sha256 幂等）
    # ------------------------------------------------------------------ #
    @application.post("/api/resumes")
    async def upload_resume(
        request: Request,
        file: UploadFile = File(...),
        job_id: str | None = Form(None),
    ) -> JSONResponse:
        store = _store(request)
        obj_store = request.app.state.object_store
        info = request.app.state.object_store_info

        if job_id:
            await _get_job_or_404(store, job_id)

        # F-05 顺序：后缀白名单 → 分块流式累计限长（超限立即 413，不落临时文件/对象存储）→
        # sha256 去重 → 解析。后缀先于去重，避免同字节 .exe 命中已有 .txt 后返回 200。
        original_name = Path(file.filename or "").name
        suffix = Path(original_name).suffix.lower()
        if suffix not in _ALLOWED_RESUME_SUFFIXES:
            raise ApiError(
                415,
                "UNSUPPORTED_FILE_TYPE",
                f"不支持的简历文件类型 {suffix or '(无后缀)'}；仅支持 {sorted(_ALLOWED_RESUME_SUFFIXES)}",
            )

        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_FILE_BYTES:
                raise ApiError(
                    413,
                    "FILE_TOO_LARGE",
                    f"文件过大: 超过上限 {MAX_FILE_BYTES} 字节（拒绝解析，不静默截断）",
                )
            chunks.append(chunk)
        raw = b"".join(chunks)
        sha = hashlib.sha256(raw).hexdigest()
        existing = await store.find_document_by_sha256(sha, kind="resume")
        if existing is not None:
            return _ok(
                request,
                {
                    "document": existing,
                    "parse_status": existing.get("parse_status"),
                    "injection_hits": existing.get("injection_hits") or [],
                    "object_store": _object_store_meta(info),
                    "idempotent": True,
                },
            )

        doc_id = f"resume-{sha[:16]}"
        tmpdir = tempfile.mkdtemp(prefix="recruit-upload-")
        try:
            tmp_path = Path(tmpdir) / f"resume{suffix}"
            tmp_path.write_bytes(raw)
            try:
                parsed = parse_file(tmp_path, doc_id, DocumentKind.RESUME)
            except IngestError as exc:
                status = 413 if exc.code == "FILE_TOO_LARGE" else 422
                raise ApiError(status, exc.code, f"简历解析失败: {exc}")
            persisted = persist_parsed_document(obj_store, parsed, raw_bytes=raw)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

        saved = await store.save_document(
            {
                "doc_id": doc_id,
                "kind": "resume",
                "source_channel": "upload",
                "filename": original_name,
                "sha256": sha,
                "minio_key": persisted.markdown_key,
                "parser": parsed.parser,
                "parse_status": parsed.status.value,
                "page_count": len(parsed.pages),
                "injection_hits": list(parsed.injection_hits),
                "markdown_ref": persisted.markdown_key,
                "job_id": job_id or None,
            }
        )
        return _ok(
            request,
            {
                "document": saved,
                "parse_status": parsed.status.value,
                "page_error": parsed.error,
                "injection_hits": list(parsed.injection_hits),
                "object_store": _object_store_meta(info),
                "idempotent": False,
            },
            status_code=201,
        )

    # ------------------------------------------------------------------ #
    # 原简历查看（HR 在匹配报告中核对完整简历：解析全文 + 原始文件）
    # ------------------------------------------------------------------ #
    @application.get("/api/resumes/{doc_id}/content")
    async def get_resume_content(request: Request, doc_id: str) -> JSONResponse:
        """返回简历的完整解析文本与原始文件可用性；仅允许 kind=resume 的文档。"""
        store = _store(request)
        obj_store = request.app.state.object_store
        doc = await store.get_document(doc_id)
        if doc is None or doc.get("kind") != "resume":
            raise ApiError(404, "RESUME_NOT_FOUND", f"简历文档 {doc_id} 不存在")
        markdown_ref = str(doc.get("markdown_ref") or "")
        if not markdown_ref:
            raise ApiError(422, "RESUME_CONTENT_UNAVAILABLE", f"简历 {doc_id} 缺少解析文本引用")
        try:
            text = obj_store.get(markdown_ref).decode("utf-8")
        except (ObjectStoreError, OSError, UnicodeDecodeError) as exc:
            raise ApiError(422, "RESUME_CONTENT_UNAVAILABLE", f"简历 {doc_id} 的解析文本不可用") from exc
        # 原始文件 key 与 persist_parsed_document 写入时保持一致：raw/{doc_id}/{raw_sha256}
        sha = str(doc.get("sha256") or "")
        raw_available = bool(sha) and obj_store.exists(f"raw/{doc_id}/{sha}")
        # 只返回页面所需的白名单字段，不回显对象存储内部路径。
        document = {
            "doc_id": doc.get("doc_id"),
            "kind": doc.get("kind"),
            "filename": doc.get("filename"),
            "parser": doc.get("parser"),
            "parse_status": doc.get("parse_status"),
            "page_count": doc.get("page_count"),
            "sha256": doc.get("sha256"),
        }
        response = _ok(request, {"document": document, "text": text, "raw_available": raw_available})
        # 简历全文含 PII，禁止浏览器/代理缓存（与 /file 的 no-store 口径一致）。
        response.headers["Cache-Control"] = "no-store"
        return response

    @application.get("/api/resumes/{doc_id}/file")
    async def get_resume_file(request: Request, doc_id: str) -> Response:
        """返回原始简历文件；PDF 内联预览，其余按附件下载，并禁用内容嗅探与缓存。"""
        store = _store(request)
        obj_store = request.app.state.object_store
        doc = await store.get_document(doc_id)
        if doc is None or doc.get("kind") != "resume":
            raise ApiError(404, "RESUME_NOT_FOUND", f"简历文档 {doc_id} 不存在")
        sha = str(doc.get("sha256") or "")
        try:
            raw = obj_store.get(f"raw/{doc_id}/{sha}")
        except (ObjectStoreError, OSError) as exc:
            raise ApiError(404, "RESUME_FILE_NOT_FOUND", f"原始简历文件不可用: {doc_id}") from exc
        suffix = Path(str(doc.get("filename") or "")).suffix.lower()
        media_type = _RESUME_MEDIA_TYPES.get(suffix, "application/octet-stream")
        disposition = "inline" if suffix in _INLINE_RESUME_SUFFIXES else "attachment"
        filename = str(doc.get("filename") or f"{doc_id}{suffix}")
        headers = {
            "Content-Disposition": _content_disposition(disposition, filename),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        }
        return Response(content=raw, media_type=media_type, headers=headers)

    # ------------------------------------------------------------------ #
    # 筛选运行
    # ------------------------------------------------------------------ #
    @application.post("/api/screenings")
    async def create_screening(request: Request, payload: ScreeningIn) -> JSONResponse:
        store = _store(request)
        engine = _engine(request)
        manager = _job_manager(request)
        app_id = payload.application_id or f"app-{uuid.uuid4().hex[:8]}"
        trace_id = _trace_id(request)
        idem_key = _idempotency_key(request)
        request_payload = {"job_id": payload.job_id, "resume_doc_id": payload.resume_doc_id}
        req_hash = _request_hash(request_payload)
        # 幂等重放：同一 (app, action, run_version, key) 直接返回原任务，不重复建任务/不重复预检资源
        if idem_key:
            existing = await store.find_screening_job_by_idempotency(app_id, "screen", 1, idem_key)
            if existing is not None:
                if str(existing.get("request_hash") or "") != req_hash:
                    raise ApiError(409, "IDEMPOTENCY_CONFLICT", "同一 Idempotency-Key 对应的请求体不一致")
                data = job_public_view(existing, idempotent=True)
                data.update({"application_id": app_id, "run_version": 1})
                return _ok(request, data, status_code=202)
        job = await _get_job_or_404(store, payload.job_id)
        doc = await store.get_document(payload.resume_doc_id)
        if doc is None:
            raise ApiError(404, "DOCUMENT_NOT_FOUND", f"简历文档 {payload.resume_doc_id} 不存在")
        if doc.get("kind") != "resume":
            raise ApiError(422, "DOCUMENT_NOT_RESUME", "筛选只接受简历文档（kind=resume）")
        if doc.get("parse_status") != "parsed":
            raise ApiError(
                422,
                "DOCUMENT_NOT_PARSED",
                f"简历解析状态为 {doc.get('parse_status')}，不能进入筛选（须为 parsed）",
            )
        markdown_ref = str(doc.get("markdown_ref") or "")
        try:
            request.app.state.object_store.get(markdown_ref).decode("utf-8")
        except (ObjectStoreError, FileNotFoundError, OSError, UnicodeDecodeError) as exc:
            raise ApiError(422, "DOCUMENT_CONTENT_MISSING", f"简历解析内容不可读: {_safe_message(exc)}")
        snap = await engine.get_snapshot(app_id, 1)
        run_row = await store.get_run(app_id, 1)
        active = await store.get_active_screening_job(app_id)
        if active is not None:
            raise ApiError(409, "SCREENING_JOB_ACTIVE", "该申请已有进行中的任务，请等待完成或先取消")
        has_state = snap is not None and bool(getattr(snap, "values", None))
        if has_state or run_row is not None:
            latest_screen = await store.get_latest_screening_job(
                app_id, run_version=1, action="screen"
            )
            snap_values = (getattr(snap, "values", None) or {}) if snap is not None else {}
            snap_status = str(snap_values.get("status") or "")
            snap_interrupted = bool(getattr(snap, "interrupts", None) or ())
            retryable = (
                is_retryable_screen_attempt(run_row, latest_screen)
                and not snap_interrupted
                and snap_status not in DELIVERABLE_RUN_STATUSES
            )
            if not retryable:
                raise ApiError(409, "SCREENING_EXISTS", f"申请 {app_id} 已存在运行状态")
        try:
            job_row, idempotent = await manager.submit(
                action="screen",
                application_id=app_id,
                run_version=1,
                request={
                    "job_id": payload.job_id,
                    "resume_doc_id": str(doc["doc_id"]),
                    "trace_id": trace_id,
                },
                idempotency_key=idem_key,
                request_hash=req_hash,
                trace_id=trace_id,
            )
        except (ScreeningJobActiveError, ScreeningJobIdempotencyConflictError) as exc:
            await _handle_job_store_error(exc)
            raise  # pragma: no cover
        except ValueError as exc:
            raise ApiError(422, "SCREENING_FAILED", f"启动筛选入参非法: {_safe_message(exc)}")
        data = job_public_view(job_row, idempotent=idempotent)
        data.update({"application_id": app_id, "run_version": 1, "job_spec": job.get("job_id")})
        return _ok(request, data, status_code=202)

    @application.get("/api/screenings")
    async def list_screenings(
        request: Request,
        application_id: str | None = None,
        job_id: str | None = None,
        filename: str | None = None,
        job_title: str | None = None,
        limit: int = 100,
    ) -> JSONResponse:
        store = _store(request)
        rows = await store.list_runs()
        jobs = {
            str(job.get("job_id") or ""): job
            for job in await store.list_jobs(include_archived=True)
        }
        doc_name_cache: dict[str, str] = {}
        report_cache: dict[tuple[str, int], dict[str, Any] | None] = {}

        async def _derive_doc_job(
            app_key: str, run_version: int, doc_id: str, job_id_value: str
        ) -> tuple[str, str]:
            if not doc_id or not job_id_value:
                cache_key = (app_key, run_version)
                if cache_key not in report_cache:
                    report_row = await store.get_match_report(app_key, run_version)
                    report_cache[cache_key] = (
                        report_row.get("report") if isinstance(report_row, dict) else None
                    )
                report = report_cache.get(cache_key) or {}
                if not isinstance(report, dict):
                    report = {}
                if not doc_id:
                    doc_id = str(report.get("resume_doc_id") or "")
                if not job_id_value:
                    job_id_value = str(report.get("job_id") or "")
            return doc_id, job_id_value

        async def _fill_display(
            row: dict[str, Any], doc_id: str, job_id_value: str
        ) -> dict[str, Any]:
            row["resume_doc_id"] = doc_id
            row["job_id"] = job_id_value
            job = jobs.get(job_id_value) or {}
            row["job_title"] = str(job.get("title") or "")
            filename_value = ""
            if doc_id:
                if doc_id not in doc_name_cache:
                    doc = await store.get_document(doc_id)
                    doc_name_cache[doc_id] = str(doc.get("filename") or "") if doc else ""
                filename_value = doc_name_cache[doc_id]
            row["filename"] = filename_value
            return row

        def _job_fields(job: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
            base.update(
                {
                    "status": job_api_status(job),
                    "job_status": str(job.get("status") or ""),
                    "stage": str(job.get("stage") or ""),
                    "progress": job.get("progress") or {},
                    "review_stage": "preliminary",
                    "total": None,
                    "decision_suggestion": "",
                    "screening_job_id": str(job.get("job_id") or ""),
                    "task_job_id": str(job.get("job_id") or ""),
                    "action": str(job.get("action") or ""),
                    "job_created_at": job.get("created_at") or "",
                    "job_updated_at": job.get("updated_at") or "",
                    "error_code": job.get("error_code") or "",
                    "error_message": job.get("error_message") or "",
                    "cancel_requested": bool(job.get("cancel_requested_at")),
                }
            )
            return base

        all_jobs = await store.list_screening_jobs()
        active_by_key: dict[tuple[str, int], dict[str, Any]] = {}
        latest_job_by_key: dict[tuple[str, int], dict[str, Any]] = {}
        for job in all_jobs:
            key = (str(job.get("application_id") or ""), int(job.get("run_version") or 1))
            latest_job_by_key.setdefault(key, job)
            if job.get("status") in ("queued", "running"):
                active_by_key.setdefault(key, job)

        enriched: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, int]] = set()
        for raw in rows:
            row = _decode_run_row(dict(raw)) or {}
            app_key = str(row.get("application_id") or "")
            try:
                run_version = int(row.get("run_version") or 1)
            except (TypeError, ValueError):
                run_version = 1
            key = (app_key, run_version)
            seen_keys.add(key)
            doc_id, job_id_value = await _derive_doc_job(
                app_key, run_version, str(row.get("resume_doc_id") or ""), str(row.get("job_id") or "")
            )
            active_job = active_by_key.get(key)
            latest_job = latest_job_by_key.get(key)
            job_status = str((latest_job or {}).get("status") or "")
            run_status = str(row.get("status") or "")
            terminal_run = run_status in (
                "awaiting_hr",
                "completed",
                "rejected_by_hr",
                "rejected_hard_gate",
                "needs_manual_education",
                "unqualified",
                "error",
            )
            overlay_job = active_job or (
                latest_job
                if latest_job is not None
                and job_status in ("failed", "cancelled")
                and not terminal_run
                else None
            )
            if overlay_job is not None:
                row = _job_fields(overlay_job, row)
                # decision 任务的 request 不含 JD/简历，沿用 run 行补齐后仍覆盖任务状态字段
                row["status"] = job_api_status(overlay_job)
            else:
                row["review_stage"] = _review_stage_for(row)
            await _fill_display(row, doc_id, job_id_value)
            enriched.append(row)

        # 没有 run 行的任务（排队/运行中的首筛、失败/取消的首筛）也要可见
        for key, job in {**latest_job_by_key}.items():
            if key in seen_keys:
                continue
            if job.get("status") not in ("queued", "running", "failed", "cancelled"):
                continue
            app_key, run_version = key
            req = job.get("request") or {}
            doc_id, job_id_value = await _derive_doc_job(
                app_key,
                run_version,
                str(req.get("resume_doc_id") or "" if isinstance(req, dict) else ""),
                str(req.get("job_id") or "" if isinstance(req, dict) else ""),
            )
            row = _job_fields(
                job,
                {
                    "application_id": app_key,
                    "run_version": run_version,
                    "created_at": job.get("created_at") or "",
                    "updated_at": job.get("updated_at") or "",
                    "final_payload": {},
                    "run": None,
                },
            )
            await _fill_display(row, doc_id, job_id_value)
            enriched.append(row)

        if application_id:
            enriched = [r for r in enriched if r.get("application_id") == application_id]
        if job_id:
            enriched = [
                r
                for r in enriched
                if str(r.get("job_id") or "") == job_id
                or str(r.get("screening_job_id") or "") == job_id
            ]
        if filename and filename.strip():
            needle = filename.strip().lower()
            enriched = [
                r for r in enriched if needle in str(r.get("filename") or "").lower()
            ]
        if job_title and job_title.strip():
            needle = job_title.strip().lower()
            enriched = [
                r for r in enriched if needle in str(r.get("job_title") or "").lower()
            ]
        limit = max(1, min(int(limit), 500))
        enriched = enriched[:limit]
        return _ok(
            request,
            {"screenings": enriched, "total": len(enriched)},
        )

    @application.get("/api/screenings/{application_id}")
    async def get_screening(
        request: Request,
        application_id: str,
        run_version: int = 1,
    ) -> JSONResponse:
        store = _store(request)
        engine = _engine(request)
        snap = await engine.get_snapshot(application_id, run_version)
        row = await store.get_run(application_id, run_version)
        view = _snapshot_view(application_id, run_version, snap, _decode_run_row(dict(row)) if row else None)
        stage_info = get_stage(application_id, run_version)
        active, latest = await _job_for_scope(store, application_id, run_version)
        job = active or latest

        def _job_overlay(data: dict[str, Any], job_row: dict[str, Any]) -> dict[str, Any]:
            out = dict(data)
            out.update(
                {
                    "status": job_api_status(job_row),
                    "job_status": str(job_row.get("status") or ""),
                    "job_id": str(job_row.get("job_id") or ""),
                    "screening_job_id": str(job_row.get("job_id") or ""),
                    "action": str(job_row.get("action") or ""),
                    "stage": str(job_row.get("stage") or ""),
                    "progress": job_row.get("progress") or {},
                    "review_stage": "preliminary",
                    "task_job_id": str(job_row.get("job_id") or ""),
                    "job_created_at": job_row.get("created_at") or "",
                    "job_updated_at": job_row.get("updated_at") or "",
                    "error_code": job_row.get("error_code") or "",
                    "error_message": job_row.get("error_message") or "",
                    "cancel_requested": bool(job_row.get("cancel_requested_at")),
                }
            )
            if job_row.get("error_code"):
                out["error"] = {
                    "code": str(job_row.get("error_code") or ""),
                    "message": str(job_row.get("error_message") or ""),
                }
            return out

        if view is None:
            if active is not None:
                return _ok(
                    request,
                    _job_overlay(
                        {
                            "application_id": application_id,
                            "run_version": int(run_version),
                            "thread_id": None,
                            "interrupted": False,
                            "interrupt": None,
                            "match_report": None,
                            "question_set": None,
                            "rag_status": get_last_rag_status(),
                            "validation_errors": [],
                            "run": None,
                        },
                        active,
                    ),
                )
            if latest is not None and str(latest.get("status") or "") in ("failed", "cancelled"):
                return _ok(
                    request,
                    _job_overlay(
                        {
                            "application_id": application_id,
                            "run_version": int(run_version),
                            "thread_id": None,
                            "interrupted": False,
                            "interrupt": None,
                            "match_report": None,
                            "question_set": None,
                            "rag_status": get_last_rag_status(),
                            "validation_errors": [],
                            "run": None,
                        },
                        latest,
                    ),
                )
            if is_running_stage(stage_info):
                return _ok(
                    request,
                    {
                        "application_id": application_id,
                        "run_version": int(run_version),
                        "status": "running",
                        "stage": stage_info.get("stage") or "",
                        "stage_state": stage_info.get("state") or "",
                        "stage_updated_at": stage_info.get("updated_at") or "",
                        "interrupted": False,
                        "interrupt": None,
                        "review_stage": "preliminary",
                    },
                )
            raise ApiError(404, "SCREENING_NOT_FOUND", f"申请 {application_id} v{run_version} 不存在")

        if active is not None:
            view = _job_overlay(view, active)
        elif (
            job is not None
            and str(job.get("status") or "") in ("failed", "cancelled")
            and not _review_stage_for(view) == "final"
        ):
            view = _job_overlay(view, job)
        else:
            view = dict(view)
            view["review_stage"] = _review_stage_for(view)
            if job is not None and job.get("status") in ("succeeded", "failed", "cancelled"):
                view["screening_job_id"] = str(job.get("job_id") or "")
                view["stage"] = str(job.get("stage") or "")
                view["cancel_requested"] = bool(job.get("cancel_requested_at"))
        if is_running_stage(stage_info) and not view.get("stage"):
            view["stage"] = stage_info.get("stage") or ""
            view["stage_state"] = stage_info.get("state") or ""
            view["stage_updated_at"] = stage_info.get("updated_at") or ""
        if isinstance(view.get("run"), dict):
            view["run"] = _decode_run_row(view["run"])
        return _ok(request, view)

    @application.post("/api/screenings/{application_id}/cancel")
    async def cancel_screening(
        request: Request,
        application_id: str,
        run_version: int = 1,
    ) -> JSONResponse:
        store = _store(request)
        engine = _engine(request)
        manager = _job_manager(request)
        active, latest = await _job_for_scope(store, application_id, run_version)
        job = active or latest
        if job is None:
            run_row = await store.get_run(application_id, run_version)
            snap = await engine.get_snapshot(application_id, run_version)
            if run_row is None and not (snap is not None and getattr(snap, "values", None)):
                raise ApiError(
                    404, "SCREENING_NOT_FOUND", f"申请 {application_id} v{run_version} 不存在"
                )
            raise ApiError(409, "SCREENING_NOT_ACTIONABLE", "该申请当前没有进行中的任务可取消")
        if str(job.get("status") or "") not in ("queued", "running"):
            raise ApiError(409, "SCREENING_NOT_ACTIONABLE", "该申请当前没有进行中的任务可取消")
        updated = await manager.cancel_job(str(job.get("job_id") or ""))
        if updated is None:
            raise ApiError(404, "SCREENING_JOB_NOT_FOUND", "任务不存在")
        data = job_public_view(updated)
        data.update({"application_id": application_id, "run_version": int(run_version)})
        return _ok(request, data)

    @application.get("/api/screenings/{application_id}/report")
    async def get_screening_report(
        request: Request,
        application_id: str,
        run_version: int = 1,
    ) -> JSONResponse:
        store = _store(request)
        engine = _engine(request)
        active, _latest = await _job_for_scope(store, application_id, run_version)
        if active is not None:
            raise ApiError(409, "REPORT_NOT_READY", "筛选/题单任务进行中，报告尚未就绪，请稍后重试")
        stored = await store.get_match_report(application_id, run_version)
        report = stored.get("report") if isinstance(stored, dict) else None
        values: dict[str, Any] | None = None
        if not report:
            snap = await engine.get_snapshot(application_id, run_version)
            values = getattr(snap, "values", None) if snap is not None else None
            if values:
                report = values.get("match_report")
        if not report or not isinstance(report, dict):
            raise ApiError(404, "REPORT_NOT_FOUND", f"申请 {application_id} v{run_version} 尚无匹配报告")
        report = dict(report)
        # D-RAG-03：报告响应必须带 RAG 后端/降级事实：报告自身 > 快照/题单 state > 已落库题单 > 进程最近事实
        rag_status = dict(report.get("rag_status") or {})
        if not rag_status and values:
            rag_status = dict(
                values.get("rag_status")
                or (values.get("question_set") or {}).get("rag_status")
                or {}
            )
        if not rag_status:
            sets = await store.list_question_sets(application_id, run_version=run_version)
            if sets:
                qs_doc = sets[0].get("question_set") or {}
                if isinstance(qs_doc, dict):
                    rag_status = dict(qs_doc.get("rag_status") or {})
        if not rag_status:
            rag_status = get_last_rag_status()
        report["rag_status"] = rag_status
        return _ok(
            request,
            {
                "application_id": application_id,
                "run_version": int(run_version),
                "report": report,
                "rag_status": rag_status,
                "review_stage": "final",
            },
        )

    @application.get("/api/screenings/{application_id}/events")
    async def get_screening_events(
        request: Request,
        application_id: str,
        run_version: int | None = None,
    ) -> JSONResponse:
        store = _store(request)
        engine = _engine(request)
        runs = [r for r in await store.list_runs() if r.get("application_id") == application_id]
        if run_version is not None:
            runs = [r for r in runs if int(r.get("run_version") or 0) == int(run_version)]
        current_ver = int(run_version) if run_version is not None else (
            max((int(r.get("run_version") or 1) for r in runs), default=1)
        )
        snap = await engine.get_snapshot(application_id, current_ver)
        snap_view = _snapshot_view(application_id, current_ver, snap, None)
        stage_info = get_stage(application_id, current_ver)
        active_job, latest_job = await _job_for_scope(store, application_id, current_ver)
        if (
            not runs
            and snap_view is None
            and not is_running_stage(stage_info)
            and active_job is None
            and latest_job is None
        ):
            raise ApiError(404, "SCREENING_NOT_FOUND", f"申请 {application_id} v{current_ver} 不存在")

        events: list[dict[str, Any]] = []
        outbox_rows = await store.list_outbox(only_pending=False)
        for row in outbox_rows:
            if row.get("application_id") != application_id:
                continue
            if run_version is not None and int(row.get("run_version") or 0) != int(run_version):
                continue
            try:
                payload = json.loads(row.get("payload_json") or "{}")
            except (TypeError, ValueError):
                payload = {}
            events.append(
                {
                    "type": "outbox",
                    "event_id": row.get("event_id"),
                    "event_type": row.get("event_type"),
                    "run_version": row.get("run_version"),
                    "payload": payload,
                    "created_at": row.get("created_at") or "",
                    "delivered": bool(row.get("delivered")),
                }
            )
        versions = {int(r.get("run_version") or 1) for r in runs} or {current_ver}
        if run_version is not None:
            versions = {int(run_version)}
        for ver in sorted(versions):
            for d in await store.list_hr_decisions(application_id, ver):
                events.append(
                    {
                        "type": "hr_decision",
                        "decision_id": d.get("decision_id"),
                        "run_version": ver,
                        "decision": d.get("decision"),
                        "reason": d.get("reason"),
                        "rerun_from": d.get("rerun_from"),
                        "operator": d.get("operator"),
                        "created_at": d.get("created_at") or "",
                    }
                )
        for r in runs:
            decoded = _decode_run_row(dict(r))
            assert decoded is not None
            events.append(
                {
                    "type": "run_status",
                    "run_version": decoded.get("run_version"),
                    "status": decoded.get("status"),
                    "updated_at": decoded.get("updated_at") or "",
                    "final_payload": decoded.get("final_payload") or {},
                }
            )
        if snap_view is not None:
            events.append(
                {
                    "type": "snapshot",
                    "run_version": current_ver,
                    "status": snap_view.get("status"),
                    "interrupted": snap_view.get("interrupted"),
                    "interrupt": snap_view.get("interrupt"),
                    "current": True,
                }
            )
        if is_running_stage(stage_info):
            events.append(
                {
                    "type": "stage",
                    "run_version": current_ver,
                    "stage": stage_info.get("stage") or "",
                    "state": stage_info.get("state") or "",
                    "created_at": stage_info.get("updated_at") or "",
                    "updated_at": stage_info.get("updated_at") or "",
                }
            )
        if latest_job is not None:
            job_stage = str(latest_job.get("stage") or "")
            events.append(
                {
                    "type": "job",
                    "run_version": int(latest_job.get("run_version") or current_ver),
                    "job_id": str(latest_job.get("job_id") or ""),
                    "action": str(latest_job.get("action") or ""),
                    "job_status": str(latest_job.get("status") or ""),
                    "status": job_api_status(latest_job),
                    "stage": job_stage,
                    "progress": latest_job.get("progress") or {},
                    "created_at": latest_job.get("created_at") or "",
                    "updated_at": latest_job.get("updated_at") or "",
                }
            )
            if job_stage and job_stage != str((stage_info or {}).get("stage") or ""):
                events.append(
                    {
                        "type": "stage",
                        "run_version": int(latest_job.get("run_version") or current_ver),
                        "stage": job_stage,
                        "state": job_api_status(latest_job),
                        "created_at": latest_job.get("updated_at") or "",
                        "updated_at": latest_job.get("updated_at") or "",
                    }
                )
        events.sort(key=lambda e: str(e.get("created_at") or e.get("updated_at") or ""))
        for seq, ev in enumerate(events, start=1):
            ev["seq"] = seq
        latest_status = snap_view.get("status") if snap_view else None
        if latest_status is None and runs:
            latest_status = max(runs, key=lambda r: int(r.get("run_version") or 1)).get("status")
        if latest_status is None and active_job is not None:
            latest_status = job_api_status(active_job)
        if latest_status is None and latest_job is not None:
            latest_status = job_api_status(latest_job)
        if latest_status is None and is_running_stage(stage_info):
            latest_status = "running"
        return _ok(
            request,
            {
                "application_id": application_id,
                "run_version": current_ver,
                "status": latest_status,
                "latest_status": latest_status,
                "events": events,
                "count": len(events),
            },
        )

    # ------------------------------------------------------------------ #
    # HR 决策
    # ------------------------------------------------------------------ #
    @application.post("/api/decisions")
    async def create_decision(request: Request, payload: DecisionIn) -> JSONResponse:
        store = _store(request)
        engine = _engine(request)
        manager = _job_manager(request)
        trace_id = _trace_id(request)
        decision_payload = _parse_decision_payload(payload.model_dump(mode="json"))
        decision_value = str(decision_payload.get("decision") or "")
        action: str | None = None
        if decision_value == HRDecision.PASS.value:
            action = "decision_pass"
        elif decision_value == HRDecision.REJECT.value:
            action = "decision_reject"
        idem_key = _idempotency_key(request)
        req_hash = _request_hash(decision_payload)

        # 幂等重放（通过/驳回）：同一 key+body 返回原任务；body 不同 → 409
        if action is not None and idem_key:
            existing = await store.find_screening_job_by_idempotency(
                payload.application_id, action, payload.run_version, idem_key
            )
            if existing is not None:
                if str(existing.get("request_hash") or "") != req_hash:
                    raise ApiError(409, "IDEMPOTENCY_CONFLICT", "同一 Idempotency-Key 对应的请求体不一致")
                data = job_public_view(existing, idempotent=True)
                data.update(
                    {
                        "application_id": payload.application_id,
                        "run_version": int(payload.run_version),
                    }
                )
                return _ok(request, data, status_code=202)

        active = await store.get_active_screening_job(payload.application_id)
        if active is not None:
            # 预检顺序：活跃任务优先于运行态检查（排队/运行中可能尚无 run 行/快照）
            raise ApiError(409, "SCREENING_JOB_ACTIVE", "该申请已有进行中的任务，请等待完成或先取消")
        run_row = await store.get_run(payload.application_id, payload.run_version)
        snap = await engine.get_snapshot(payload.application_id, payload.run_version)
        values = getattr(snap, "values", None) if snap is not None else None
        if run_row is None and not values:
            raise ApiError(
                404, "SCREENING_NOT_FOUND", f"申请 {payload.application_id} v{payload.run_version} 不存在"
            )

        status = str(
            (run_row or {}).get("status")
            or (values or {}).get("status")
            or ""
        )
        read_only_statuses = {
            "rejected_by_hr",
            "rejected_hard_gate",
            "needs_manual_education",
            "unqualified",
            "completed",
            "error",
        }
        if status in read_only_statuses:
            if status in _HARD_GATE_READONLY_STATUSES:
                raise ApiError(
                    409,
                    "SCREENING_NOT_ACTIONABLE",
                    f"线程 screen:{payload.application_id}:v{payload.run_version} 已处于只读终态 {status}，不可再决策",
                )
            raise ApiError(
                409,
                "RUN_READ_ONLY",
                f"线程 screen:{payload.application_id}:v{payload.run_version} 已处于只读终态 {status}，不可再决策",
            )
        interrupts = getattr(snap, "interrupts", None) or () if snap is not None else ()
        interrupted, interrupt_payload = _snapshot_interrupt_payload(snap)
        gate = (interrupt_payload or {}).get("gate") if isinstance(interrupt_payload, dict) else None
        if not values or not interrupts or not interrupted or gate != "hr_gate":
            raise ApiError(
                409,
                "SCREENING_NOT_ACTIONABLE",
                "当前筛选未停留在 HR 决策挂起点（hr_gate），无法写入决策",
            )

        if action is not None:
            # 通过/驳回：入队异步任务，202 + job_id + 状态
            try:
                job_row, idempotent = await manager.submit(
                    action=action,
                    application_id=payload.application_id,
                    run_version=int(payload.run_version),
                    request={
                        "decision_payload": decision_payload,
                        "trace_id": trace_id,
                    },
                    idempotency_key=idem_key,
                    request_hash=req_hash,
                    trace_id=trace_id,
                )
            except (ScreeningJobActiveError, ScreeningJobIdempotencyConflictError) as exc:
                await _handle_job_store_error(exc)
                raise  # pragma: no cover
            data = job_public_view(job_row, idempotent=idempotent)
            data.update(
                {
                    "application_id": payload.application_id,
                    "run_version": int(payload.run_version),
                    "decision": decision_value,
                }
            )
            return _ok(request, data, status_code=202)

        # 待定/淘汰：保持同步 200（不创建 screening_jobs 行）
        try:
            async with engine.run_guard(payload.application_id, payload.run_version):
                result = await engine.resume(
                    payload.application_id,
                    decision_payload,
                    run_version=payload.run_version,
                    trace_id=trace_id,
                )
                await engine.record_awaiting_hr_run(result)
        except ThreadReadOnlyError as exc:
            if exc.status in _HARD_GATE_READONLY_STATUSES:
                raise ApiError(409, "SCREENING_NOT_ACTIONABLE", str(exc))
            raise ApiError(409, exc.code, str(exc))
        except RunVersionConflictError as exc:
            raise ApiError(409, "RUN_VERSION_CONFLICT", redact_text(str(exc), max_len=500))
        except RuntimeError as exc:
            raise ApiError(409, "SCREENING_NOT_ACTIONABLE", str(exc))
        return _ok(request, _screening_view(result))

    @application.get("/api/decisions")
    async def list_decisions(
        request: Request,
        application_id: str | None = None,
        run_version: int | None = None,
    ) -> JSONResponse:
        store = _store(request)
        if not application_id:
            raise ApiError(422, "APPLICATION_ID_REQUIRED", "查询 HR 决策必须提供 application_id")
        versions: list[int]
        if run_version is not None:
            versions = [int(run_version)]
        else:
            runs = [r for r in await store.list_runs() if r.get("application_id") == application_id]
            versions = sorted({int(r.get("run_version") or 1) for r in runs}) or [1]
        decisions: list[dict[str, Any]] = []
        for ver in versions:
            decisions.extend(await store.list_hr_decisions(application_id, ver))
        return _ok(request, {"application_id": application_id, "decisions": decisions, "total": len(decisions)})

    # ------------------------------------------------------------------ #
    # 题单查询与导出
    # ------------------------------------------------------------------ #
    async def _latest_question_set(
        store: BusinessStore, application_id: str, run_version: int | None
    ) -> dict[str, Any]:
        sets = await store.list_question_sets(application_id, run_version=run_version)
        if not sets:
            raise ApiError(
                404,
                "QUESTION_SET_NOT_FOUND",
                f"申请 {application_id} 尚无题单" + (f"（run_version={run_version}）" if run_version else ""),
            )
        return dict(sets[0])

    async def _question_set_generating(
        store: BusinessStore, application_id: str, run_version: int | None
    ) -> dict[str, Any] | None:
        """题单是否仍在生成：有活跃 decision_pass 任务，或 run 已 completed 但尚无已锁题单。"""
        active = await store.get_active_screening_job(application_id)
        if active is not None and str(active.get("action") or "") == "decision_pass":
            if run_version is None or int(active.get("run_version") or 1) == int(run_version):
                return active
        runs = [r for r in await store.list_runs() if r.get("application_id") == application_id]
        if run_version is not None:
            runs = [r for r in runs if int(r.get("run_version") or 0) == int(run_version)]
        for run in sorted(runs, key=lambda r: int(r.get("run_version") or 1), reverse=True):
            if str(run.get("status") or "") == "completed":
                run_ver = int(run.get("run_version") or 1)
                sets = await store.list_question_sets(application_id, run_version=run_ver)
                if sets and str(sets[0].get("status") or "") == "locked":
                    continue
                latest_job = await store.get_latest_screening_job(
                    application_id, run_version=run_ver, action="decision_pass"
                )
                if latest_job is not None and str(latest_job.get("status") or "") in (
                    "failed",
                    "cancelled",
                ):
                    continue
                return latest_job or run
        return None

    @application.get("/api/question-sets/{application_id}")
    async def list_question_sets(
        request: Request,
        application_id: str,
        run_version: int | None = None,
    ) -> JSONResponse:
        store = _store(request)
        sets = await store.list_question_sets(application_id, run_version=run_version)
        if not sets:
            generating = await _question_set_generating(store, application_id, run_version)
            if generating is not None:
                ver = run_version if run_version is not None else int(
                    generating.get("run_version") or 1
                )
                return _ok(
                    request,
                    {
                        "application_id": application_id,
                        "run_version": ver,
                        "status": "generating",
                        "question_sets": [],
                    },
                )
            raise ApiError(404, "QUESTION_SET_NOT_FOUND", f"申请 {application_id} 尚无题单")
        return _ok(
            request,
            {
                "application_id": application_id,
                "question_sets": sets,
                "status": "ready" if str(sets[0].get("status") or "") == "locked" else "generating",
            },
        )

    @application.get("/api/question-sets/{application_id}/export")
    async def export_question_set(
        request: Request,
        application_id: str,
        run_version: int | None = None,
        format: str = "json",  # noqa: A002  （对外查询参数名就是 format）
    ) -> JSONResponse:
        store = _store(request)
        fmt = str(format or "json").strip().lower()
        if fmt not in ("json", "md", "markdown"):
            raise ApiError(422, "INVALID_FORMAT", "导出格式仅支持 json 或 md")
        sets = await store.list_question_sets(application_id, run_version=run_version)
        if not sets:
            generating = await _question_set_generating(store, application_id, run_version)
            if generating is not None:
                raise ApiError(409, "QUESTION_SET_NOT_READY", "题单仍在生成中，暂不可导出")
            qs_row = await _latest_question_set(store, application_id, run_version)
        else:
            qs_row = dict(sets[0])
        if str(qs_row.get("status") or "") != "locked":
            raise ApiError(409, "QUESTION_SET_NOT_READY", "题单尚未锁版，暂不可导出")
        qs_doc = qs_row.get("question_set") or {}
        qs_id = str(qs_row.get("id") or qs_doc.get("id") or "question-set")
        eff_ver = int(qs_row.get("run_version") or 1)
        if fmt == "json":
            content = json.dumps(qs_doc, ensure_ascii=False, indent=2)
            filename = f"{qs_id}.json"
            content_type = "application/json"
            out_fmt = "json"
        else:
            content = _question_set_markdown(qs_doc)
            filename = f"{qs_id}.md"
            content_type = "text/markdown"
            out_fmt = "md"
        return _ok(
            request,
            {
                "application_id": application_id,
                "run_version": eff_ver,
                "question_set_id": qs_id,
                "format": out_fmt,
                "filename": filename,
                "content_type": content_type,
                "content": content,
            },
        )

    # ------------------------------------------------------------------ #
    # 场景二：面试（人设 E 方案 / 4 Skill / 12 节点图 / SSE）
    # ------------------------------------------------------------------ #
    def _sse_event(event: str, data: dict[str, Any], event_id: str | None = None) -> str:
        lines: list[str] = []
        if event_id is not None:
            lines.append(f"id: {event_id}")
        lines.append(f"event: {event}")
        lines.append(f"data: {json.dumps(data, ensure_ascii=False)}")
        return "\n".join(lines) + "\n\n"

    def _raise_api_from_interview(exc: Exception) -> None:
        """把 InterviewService 结构化错误映射为 HTTP 错误信封（不泄露内部细节）。"""
        if isinstance(exc, InterviewServiceError):
            raise ApiError(
                int(getattr(exc, "http_status", 400) or 400),
                str(getattr(exc, "code", "INTERVIEW_ERROR")),
                redact_text(str(exc), max_len=500),
                retryable=bool(getattr(exc, "retryable", False)),
            ) from exc
        raise exc

    @application.post("/api/interviews")
    async def create_interview(request: Request, payload: InterviewCreateIn) -> JSONResponse:
        service = _interview_service(request)
        interview_id = (payload.interview_id or "").strip() or f"iv-{uuid.uuid4().hex[:10]}"
        try:
            result = await service.start(
                interview_id,
                payload.application_id,
                payload.persona_id,
                payload.question_set_id,
                run_version=payload.run_version,
                total_turns_max=payload.total_turns_max,
                trace_id=_trace_id(request),
            )
        except Exception as exc:  # noqa: BLE001 - 统一转为 HTTP 错误信封
            _raise_api_from_interview(exc)
        row = await service.store.get_interview(interview_id) if service.store else None
        return _ok(request, service.result_view(result, row), status_code=201)

    @application.get("/api/interviews")
    async def list_interviews_route(
        request: Request, application_id: str | None = None
    ) -> JSONResponse:
        service = _interview_service(request)
        try:
            views = await service.list_interviews(application_id)
        except Exception as exc:  # noqa: BLE001
            _raise_api_from_interview(exc)
        return _ok(request, {"interviews": views, "count": len(views)})

    @application.get("/api/interviews/{interview_id}")
    async def get_interview_route(request: Request, interview_id: str) -> JSONResponse:
        service = _interview_service(request)
        try:
            view = await service.get_interview(interview_id)
        except Exception as exc:  # noqa: BLE001
            _raise_api_from_interview(exc)
        return _ok(request, view)

    @application.get("/api/interviews/{interview_id}/messages")
    async def list_interview_messages_route(
        request: Request, interview_id: str, after_turn_no: int | None = None
    ) -> JSONResponse:
        service = _interview_service(request)
        try:
            messages = await service.list_messages(interview_id, after_turn_no=after_turn_no)
        except Exception as exc:  # noqa: BLE001
            _raise_api_from_interview(exc)
        return _ok(request, {"interview_id": interview_id, "messages": messages})

    @application.post("/api/interviews/{interview_id}/answers")
    async def submit_interview_answer(
        request: Request, interview_id: str, payload: InterviewAnswerIn
    ) -> JSONResponse:
        service = _interview_service(request)
        try:
            result = await service.submit_answer(
                interview_id,
                payload.answer,
                turn_no=payload.turn_no,
                trace_id=_trace_id(request),
                early_end=payload.early_end,
            )
        except Exception as exc:  # noqa: BLE001
            _raise_api_from_interview(exc)
        row = await service.store.get_interview(interview_id) if service.store else None
        return _ok(request, service.result_view(result, row))

    @application.post("/api/interviews/{interview_id}/end")
    async def end_interview_early(request: Request, interview_id: str) -> JSONResponse:
        """候选人主动提前结束面试：仍生成终评报告并标未充分考察项。"""
        service = _interview_service(request)
        try:
            result = await service.submit_answer(
                interview_id,
                "候选人主动提前结束面试",
                trace_id=_trace_id(request),
                early_end=True,
                skip_evaluation=True,
            )
        except Exception as exc:  # noqa: BLE001
            _raise_api_from_interview(exc)
        row = await service.store.get_interview(interview_id) if service.store else None
        return _ok(request, service.result_view(result, row))

    @application.post("/api/interviews/{interview_id}/hr-decision")
    async def submit_interview_hr_decision(
        request: Request, interview_id: str, payload: InterviewHrDecisionIn
    ) -> JSONResponse:
        service = _interview_service(request)
        try:
            result = await service.submit_hr_decision(
                interview_id,
                payload.decision,
                payload.reason,
                operator=payload.operator,
                trace_id=_trace_id(request),
            )
        except Exception as exc:  # noqa: BLE001
            _raise_api_from_interview(exc)
        row = await service.store.get_interview(interview_id) if service.store else None
        return _ok(request, service.result_view(result, row))

    @application.get("/api/interviews/{interview_id}/report")
    async def get_interview_report_route(request: Request, interview_id: str) -> JSONResponse:
        service = _interview_service(request)
        try:
            row = await service.get_report(interview_id)
        except Exception as exc:  # noqa: BLE001
            _raise_api_from_interview(exc)
        return _ok(
            request,
            {
                "interview_id": interview_id,
                "report": row.get("final_report") or {},
                "recommendation": row.get("recommendation"),
                "average_score": row.get("average_score"),
                "persona_snapshot": row.get("persona_snapshot") or {},
                "config_snapshot": row.get("config_snapshot") or {},
                "hr_decision": row.get("hr_decision"),
                "hr_reason": row.get("hr_reason"),
                "hr_operator": row.get("hr_operator"),
                "hr_decided_at": row.get("hr_decided_at"),
            },
        )

    @application.get("/api/interviews/{interview_id}/events")
    async def stream_interview_events(
        request: Request,
        interview_id: str,
        after_turn_no: int = 0,
        after_seq: int = 0,
    ) -> StreamingResponse:
        """SSE：按 turn_no 顺序回放已持久化的面试轮次（compose_reply 分块 + 完成事件）。

        断线重连：`Last-Event-ID`（格式 ``<turn>`` 或 ``<turn>.<seq>``）或查询参数
        ``after_turn_no`` / ``after_seq`` 决定从哪条事件之后继续，不丢不重。
        """
        service = _interview_service(request)
        try:
            view = await service.get_interview(interview_id)
            messages = await service.list_messages(interview_id)
        except Exception as exc:  # noqa: BLE001
            _raise_api_from_interview(exc)

        skip_turn = max(0, int(after_turn_no or 0))
        skip_seq = max(0, int(after_seq or 0))
        resume_turn: int | None = None
        last_id = request.headers.get("Last-Event-ID", "").strip()
        if last_id and last_id != "snapshot":
            base, _, sub = last_id.partition(".")
            try:
                last_turn = int(base)
            except ValueError:
                last_turn = 0
            if last_turn > 0:
                if sub in ("", "complete"):
                    # 该轮已完整送达：整轮跳过（含 turn_start/chunks/turn_complete）
                    skip_turn, skip_seq = last_turn, 0
                    resume_turn = None
                else:
                    # 轮内重连（t.start 或 t.<seq>）：不重发已送达的 turn_start，只补后续 chunk
                    resume_turn = last_turn
                    try:
                        skip_seq = 0 if sub == "start" else int(sub)
                    except ValueError:
                        skip_seq = 0
                    skip_turn = last_turn - 1
        skip_turn = max(skip_turn, 0)

        turns: dict[int, dict[str, Any]] = {}
        for msg in messages:
            t = int(msg.get("turn_no") or 0)
            if t < 1:
                continue
            slot = turns.setdefault(
                t,
                {
                    "turn_no": t,
                    "reply": "",
                    "plan": {},
                    "plan_source": "",
                    "analysis": {},
                    "question": "",
                    "question_id": "",
                    "action": "",
                    "evaluation": None,
                },
            )
            role = str(msg.get("role") or "")
            if role == "interviewer":
                slot["reply"] = str(msg.get("content") or "")
                plan = msg.get("plan") if isinstance(msg.get("plan"), dict) else {}
                slot["plan"] = plan.get("plan") if isinstance(plan.get("plan"), dict) else {}
                slot["plan_source"] = str(plan.get("plan_source") or "")
                slot["question"] = str(plan.get("question") or "")
                slot["question_id"] = str(plan.get("question_id") or "")
            elif role == "candidate":
                analysis = msg.get("analysis") if isinstance(msg.get("analysis"), dict) else {}
                slot["analysis"] = analysis
                slot["action"] = str(analysis.get("plan_action") or "")
                slot["evaluation"] = (
                    analysis.get("evaluation")
                    if isinstance(analysis.get("evaluation"), dict)
                    else None
                )
                slot["question_id"] = slot["question_id"] or str(analysis.get("question_id") or "")

        terminal = str(view.get("status") or "")
        payload_snapshot = {
            "interview_id": interview_id,
            "status": terminal,
            "turn_no": int(view.get("turn_no") or 0),
            "total_turns_max": int(view.get("total_turns_max") or 0),
            "next_turn_no": view.get("next_turn_no"),
            "question": view.get("current_question"),
            "persona_snapshot": view.get("persona_snapshot") or {},
        }

        async def _gen() -> AsyncIterator[str]:
            yield _sse_event("snapshot", payload_snapshot, "snapshot")
            await asyncio.sleep(0)
            chunk_size = 24
            for t in sorted(turns):
                if t <= skip_turn:
                    continue
                slot = turns[t]
                if resume_turn == t:
                    # 断线发生在该轮中途：turn_start 已送达，不再用同一 id 重发
                    pass
                else:
                    yield _sse_event(
                        "turn_start",
                        {
                            "turn_no": t,
                            "question_id": slot.get("question_id") or "",
                            "question": slot.get("question") or "",
                            "action": slot.get("action") or "",
                            "plan_source": slot.get("plan_source") or "",
                        },
                        f"{t}.start",
                    )
                await asyncio.sleep(0)
                reply = str(slot.get("reply") or "")
                chunks = [reply[i : i + chunk_size] for i in range(0, len(reply), chunk_size)] or [""]
                for seq, chunk in enumerate(chunks, start=1):
                    if resume_turn == t and seq <= skip_seq:
                        continue
                    yield _sse_event(
                        "reply_chunk",
                        {
                            "turn_no": t,
                            "seq": seq,
                            "chunk": chunk,
                            "final": seq == len(chunks),
                        },
                        f"{t}.{seq}",
                    )
                    await asyncio.sleep(0)
                yield _sse_event(
                    "turn_complete",
                    {
                        "turn_no": t,
                        "question_id": slot.get("question_id") or "",
                        "action": slot.get("action") or "",
                        "plan_source": slot.get("plan_source") or "",
                        "evaluation": slot.get("evaluation"),
                    },
                    f"{t}.complete",
                )
                await asyncio.sleep(0)
            if terminal == "completed":
                yield _sse_event(
                    "completed",
                    {
                        "interview_id": interview_id,
                        "turn_no": int(view.get("turn_no") or 0),
                        "recommendation": (view.get("report_meta") or {}).get("recommendation"),
                        "hr_decision": view.get("hr_decision"),
                    },
                    "status",
                )
            elif terminal == "awaiting_hr":
                yield _sse_event(
                    "awaiting_hr",
                    {
                        "interview_id": interview_id,
                        "turn_no": int(view.get("turn_no") or 0),
                        "pending_rounds": int(view.get("pending_rounds") or 0),
                        "options": ((view.get("interrupt") or {}).get("options") or []),
                    },
                    "status",
                )
            else:
                yield _sse_event(
                    "awaiting_answer",
                    {
                        "interview_id": interview_id,
                        "turn_no": int(view.get("turn_no") or 0),
                        "next_turn_no": view.get("next_turn_no"),
                        "question_id": view.get("current_question_id") or "",
                        "question": view.get("current_question"),
                        "error": view.get("error"),
                    },
                    "status",
                )
            yield _sse_event(
                "done",
                {"interview_id": interview_id, "turn_no": int(view.get("turn_no") or 0)},
                "done",
            )

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ------------------------------------------------------------------ #
    # 前端静态资源与 SPA 回退（必须注册在全部 /api 路由之后）
    # ------------------------------------------------------------------ #
    @application.api_route(
        "/api",
        methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"],
    )
    @application.api_route(
        "/api/{rest:path}",
        methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"],
    )
    async def unknown_api_route(rest: str = ""):
        """兜底未知 /api 路径：任何方法都保持 JSON 404，不被 SPA 回退吞掉。"""
        raise StarletteHTTPException(status_code=404)

    @application.get("/assets/{asset_path:path}")
    async def serve_frontend_asset(asset_path: str) -> FileResponse:
        target = _dist_file(resolved_dist_dir, f"assets/{asset_path}")
        if target is None:
            raise StarletteHTTPException(status_code=404)
        return FileResponse(
            target,
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    @application.get("/{full_path:path}")
    async def serve_frontend_spa(full_path: str):
        normalized = full_path.strip("/")
        # 未知 /api 路径必须继续返回 JSON 404，不能被 SPA 回退吞掉。
        if normalized == "api" or normalized.startswith("api/"):
            raise StarletteHTTPException(status_code=404)
        # /assets 下缺失的静态资源一律 404，不回退到 index.html。
        if normalized == "assets" or normalized.startswith("assets/"):
            raise StarletteHTTPException(status_code=404)
        index_path = resolved_dist_dir / "index.html"
        if not index_path.is_file():
            return _frontend_build_guide()
        if normalized:
            file_path = _dist_file(resolved_dist_dir, normalized)
            if file_path is not None:
                return FileResponse(file_path, headers={"Cache-Control": "no-cache"})
        try:
            index_html = index_path.read_text(encoding="utf-8")
        except OSError:
            return _frontend_build_guide()
        return HTMLResponse(content=index_html, headers={"Cache-Control": "no-cache"})

    return application


__all__ = ["ApiError", "create_app", "_question_set_markdown"]
