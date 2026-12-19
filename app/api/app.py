"""FastAPI 路由层（M1）：薄适配层，不持有业务真相。

统一约定：
- 成功响应：``{"ok": true, "data": ..., "trace_id": "..."}``；
- 失败响应：``{"ok": false, "error": {"code", "message", "details"?}, "trace_id": "..."}``；
- 每个响应都带 ``X-Trace-ID`` 头；日志与错误消息统一经 ``redact_text`` 脱敏。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import sqlite3
import tempfile
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.db import BusinessStore
from app.core.object_store import (
    ObjectStoreError,
    build_object_store,
    persist_parsed_document,
)
from app.core.redaction import redact_text
from app.core.settings import Settings, load_settings
from app.domain.enums import DegreeLevel, DocumentKind, HRDecision, RerunFrom
from app.domain.models import JobSpec
from app.engine.service import EngineResult, ScreeningEngine, ThreadReadOnlyError
from app.services.ingest import IngestError, parse_file

logger = logging.getLogger(__name__)

# 支持上传解析的简历后缀（与 ingest.parse_file 保持一致）
_ALLOWED_RESUME_SUFFIXES = {".md", ".markdown", ".txt", ".docx", ".pdf"}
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
    ) -> None:
        super().__init__(message)
        self.status_code = int(status_code)
        self.code = code
        self.message = message
        self.details = details


def _trace_id(request: Request) -> str:
    """取本次请求的 trace_id（中间件注入；异常处理器也复用同一值）。"""
    value = getattr(request.state, "trace_id", None)
    if not value:
        value = uuid.uuid4().hex
        request.state.trace_id = value
    return str(value)


def _ok(request: Request, data: Any, *, status_code: int = 200) -> JSONResponse:
    trace = _trace_id(request)
    body = {"ok": True, "data": data, "trace_id": trace}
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
) -> JSONResponse:
    trace = _trace_id(request)
    err: dict[str, Any] = {"code": code, "message": redact_text(message, max_len=500)}
    if details:
        err["details"] = details
    body = {"ok": False, "error": err, "trace_id": trace}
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
        "error": state.get("error"),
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
        "error": values.get("error"),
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
            out["final_payload"] = json.loads(raw)
        except (TypeError, ValueError):
            out["final_payload"] = {}
    else:
        out["final_payload"] = {}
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
# 应用工厂
# --------------------------------------------------------------------------- #
def create_app(
    settings: Settings | None = None,
    *,
    provider: Any = None,
    registry: Any = None,
    business_db_path: str | Path | None = None,
    checkpoint_db_path: str | Path | None = None,
) -> FastAPI:
    """构造 FastAPI 应用；测试可注入临时 DB 路径与确定性 provider。"""
    resolved_settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        engine = ScreeningEngine(
            resolved_settings,
            provider=provider,
            registry=registry,
            business_db_path=business_db_path,
            checkpoint_db_path=checkpoint_db_path,
        )
        await engine.open()
        object_store, object_info = build_object_store(
            resolved_settings.local_object_dir,
            minio_endpoint=resolved_settings.minio_endpoint,
            minio_access_key=resolved_settings.minio_access_key,
            minio_secret_key=resolved_settings.minio_secret_key,
            minio_bucket=resolved_settings.minio_bucket,
            minio_secure=resolved_settings.minio_secure,
        )
        application.state.engine = engine
        application.state.object_store = object_store
        application.state.object_store_info = object_info
        try:
            yield
        finally:
            await engine.close()

    application = FastAPI(title="AI Recruiting Copilot API", version="0.1.0", lifespan=lifespan)
    application.state.settings = resolved_settings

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
        logger.exception("未处理异常 trace_id=%s: %s", _trace_id(request), _safe_message(exc))
        return _error_response(
            request,
            status_code=500,
            code="INTERNAL_ERROR",
            message=_safe_message(exc),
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
            },
        )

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

        raw = await file.read()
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

        original_name = Path(file.filename or "").name
        suffix = Path(original_name).suffix.lower()
        if suffix not in _ALLOWED_RESUME_SUFFIXES:
            raise ApiError(
                415,
                "UNSUPPORTED_FILE_TYPE",
                f"不支持的简历文件类型 {suffix or '(无后缀)'}；仅支持 {sorted(_ALLOWED_RESUME_SUFFIXES)}",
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
    # 筛选运行
    # ------------------------------------------------------------------ #
    @application.post("/api/screenings")
    async def create_screening(request: Request, payload: ScreeningIn) -> JSONResponse:
        store = _store(request)
        engine = _engine(request)
        obj_store = request.app.state.object_store
        app_id = payload.application_id or f"app-{uuid.uuid4().hex[:8]}"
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
            text = obj_store.get(markdown_ref).decode("utf-8")
        except (ObjectStoreError, FileNotFoundError, OSError, UnicodeDecodeError) as exc:
            raise ApiError(422, "DOCUMENT_CONTENT_MISSING", f"简历解析内容不可读: {_safe_message(exc)}")
        try:
            result = await engine.start(
                app_id,
                job,
                resume_text=text,
                resume_doc_id=str(doc["doc_id"]),
                trace_id=_trace_id(request),
            )
        except RuntimeError as exc:
            if "已存在运行状态" in str(exc):
                raise ApiError(409, "SCREENING_EXISTS", f"申请 {app_id} 已存在运行状态")
            raise ApiError(422, "SCREENING_FAILED", f"启动筛选失败: {_safe_message(exc)}")
        except ValueError as exc:
            raise ApiError(422, "SCREENING_FAILED", f"启动筛选入参非法: {_safe_message(exc)}")
        return _ok(request, _screening_view(result), status_code=201)

    @application.get("/api/screenings")
    async def list_screenings(
        request: Request,
        application_id: str | None = None,
        limit: int = 100,
    ) -> JSONResponse:
        store = _store(request)
        rows = await store.list_runs()
        if application_id:
            rows = [r for r in rows if r.get("application_id") == application_id]
        limit = max(1, min(int(limit), 500))
        rows = rows[:limit]
        return _ok(
            request,
            {"screenings": [_decode_run_row(dict(r)) for r in rows], "total": len(rows)},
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
        if view is None:
            raise ApiError(404, "SCREENING_NOT_FOUND", f"申请 {application_id} v{run_version} 不存在")
        return _ok(request, view)

    @application.get("/api/screenings/{application_id}/report")
    async def get_screening_report(
        request: Request,
        application_id: str,
        run_version: int = 1,
    ) -> JSONResponse:
        store = _store(request)
        engine = _engine(request)
        stored = await store.get_match_report(application_id, run_version)
        report = stored.get("report") if isinstance(stored, dict) else None
        if not report:
            snap = await engine.get_snapshot(application_id, run_version)
            values = getattr(snap, "values", None) if snap is not None else None
            if values:
                report = values.get("match_report")
        if not report:
            raise ApiError(404, "REPORT_NOT_FOUND", f"申请 {application_id} v{run_version} 尚无匹配报告")
        return _ok(
            request,
            {"application_id": application_id, "run_version": int(run_version), "report": report},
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
        if not runs and snap_view is None:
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
        events.sort(key=lambda e: str(e.get("created_at") or ""))
        for seq, ev in enumerate(events, start=1):
            ev["seq"] = seq
        latest_status = snap_view.get("status") if snap_view else None
        if latest_status is None and runs:
            latest_status = max(runs, key=lambda r: int(r.get("run_version") or 1)).get("status")
        return _ok(
            request,
            {
                "application_id": application_id,
                "run_version": current_ver,
                "status": latest_status,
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
        decision_payload = _parse_decision_payload(payload.model_dump(mode="json"))
        run_row = await store.get_run(payload.application_id, payload.run_version)
        snap = await engine.get_snapshot(payload.application_id, payload.run_version)
        values = getattr(snap, "values", None) if snap is not None else None
        if run_row is None and not values:
            raise ApiError(
                404, "SCREENING_NOT_FOUND", f"申请 {payload.application_id} v{payload.run_version} 不存在"
            )
        try:
            result = await engine.resume(
                payload.application_id,
                decision_payload,
                run_version=payload.run_version,
                trace_id=_trace_id(request),
            )
        except ThreadReadOnlyError as exc:
            # 硬门槛终态没有 HR 决策可执行，API 层返回 SCREENING_NOT_ACTIONABLE；
            # 旧版本只读（驳回后的 v1 等）保持 M0 冻结码 RUN_READ_ONLY，不弱化只读保护。
            if exc.status in _HARD_GATE_READONLY_STATUSES:
                raise ApiError(409, "SCREENING_NOT_ACTIONABLE", str(exc))
            raise ApiError(409, exc.code, str(exc))
        except RuntimeError as exc:
            # 仅当线程存在但当前不在可恢复 interrupt 点（非只读终态）时使用 SCREENING_NOT_ACTIONABLE。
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

    @application.get("/api/question-sets/{application_id}")
    async def list_question_sets(
        request: Request,
        application_id: str,
        run_version: int | None = None,
    ) -> JSONResponse:
        store = _store(request)
        sets = await store.list_question_sets(application_id, run_version=run_version)
        if not sets:
            raise ApiError(404, "QUESTION_SET_NOT_FOUND", f"申请 {application_id} 尚无题单")
        return _ok(request, {"application_id": application_id, "question_sets": sets})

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
        qs_row = await _latest_question_set(store, application_id, run_version)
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

    return application


__all__ = ["ApiError", "create_app", "_question_set_markdown"]
