"""B3 前置：FastAPI 路由表快照（方法/路径/name/顺序）与基础回退行为。

后续拆分 create_app 到 app/api/routes/* 时，本快照必须完全一致。
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from app.api import create_app
from app.core.settings import load_settings
from app.domain.enums import LLMMode
from app.providers.llm import MockProvider
from app.skills import build_registry

EXPECTED_ROUTES = [
    ("/openapi.json", ["GET", "HEAD"], "openapi"),
    ("/docs", ["GET", "HEAD"], "swagger_ui_html"),
    ("/docs/oauth2-redirect", ["GET", "HEAD"], "swagger_ui_redirect"),
    ("/redoc", ["GET", "HEAD"], "redoc_html"),
    ("/api/health", ["GET"], "health"),
    ("/api/personas", ["GET"], "list_personas"),
    ("/api/jobs", ["POST"], "create_job"),
    ("/api/jobs", ["GET"], "list_jobs"),
    ("/api/jobs/{job_id}", ["GET"], "get_job"),
    ("/api/jobs/{job_id}", ["PUT"], "update_job"),
    ("/api/jobs/{job_id}", ["DELETE"], "delete_job"),
    ("/api/resumes", ["POST"], "upload_resume"),
    ("/api/resumes/{doc_id}/content", ["GET"], "get_resume_content"),
    ("/api/resumes/{doc_id}/file", ["GET"], "get_resume_file"),
    ("/api/screenings", ["POST"], "create_screening"),
    ("/api/screenings", ["GET"], "list_screenings"),
    ("/api/screenings/{application_id}", ["GET"], "get_screening"),
    ("/api/screenings/{application_id}/cancel", ["POST"], "cancel_screening"),
    ("/api/screenings/{application_id}/report", ["GET"], "get_screening_report"),
    ("/api/screenings/{application_id}/events", ["GET"], "get_screening_events"),
    ("/api/decisions", ["POST"], "create_decision"),
    ("/api/decisions", ["GET"], "list_decisions"),
    ("/api/question-sets/{application_id}", ["GET"], "list_question_sets"),
    ("/api/question-sets/{application_id}/export", ["GET"], "export_question_set"),
    ("/api/interviews", ["POST"], "create_interview"),
    ("/api/interviews", ["GET"], "list_interviews_route"),
    ("/api/interviews/{interview_id}", ["GET"], "get_interview_route"),
    ("/api/interviews/{interview_id}/messages", ["GET"], "list_interview_messages_route"),
    ("/api/interviews/{interview_id}/answers", ["POST"], "submit_interview_answer"),
    ("/api/interviews/{interview_id}/end", ["POST"], "end_interview_early"),
    ("/api/interviews/{interview_id}/hr-decision", ["POST"], "submit_interview_hr_decision"),
    ("/api/interviews/{interview_id}/report", ["GET"], "get_interview_report_route"),
    ("/api/interviews/{interview_id}/events", ["GET"], "stream_interview_events"),
    ("/api/{rest:path}", ["DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"], "unknown_api_route"),
    ("/api", ["DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"], "unknown_api_route"),
    ("/assets/{asset_path:path}", ["GET"], "serve_frontend_asset"),
    ("/{full_path:path}", ["GET"], "serve_frontend_spa"),
]


def _app(tmp_path: Path):
    base = load_settings()
    settings = replace(
        base,
        llm_mode=LLMMode.MOCK,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'recruit.sqlite'}",
        checkpoint_db_path=str(tmp_path / "checkpoints.sqlite"),
        local_object_dir=str(tmp_path / "objects"),
        redis_url=None,
        minio_endpoint=None,
        minio_access_key=None,
        minio_secret_key=None,
        milvus_uri=None,
    )
    return create_app(
        settings,
        provider=MockProvider(),
        registry=build_registry(),
        business_db_path=tmp_path / "recruit.sqlite",
        checkpoint_db_path=tmp_path / "checkpoints.sqlite",
        frontend_dist_dir=tmp_path / "dist",
    )


def test_routes_snapshot(tmp_path: Path):
    app = _app(tmp_path)
    actual = [
        (getattr(r, "path", ""), sorted(getattr(r, "methods", None) or []), getattr(r, "name", ""))
        for r in app.routes
    ]
    assert actual == EXPECTED_ROUTES


def test_unknown_api_route_and_frontend_fallback(tmp_path: Path):
    app = _app(tmp_path)
    with TestClient(app) as client:
        missing = client.get("/api/not-exists")
        assert missing.status_code == 404
        body = missing.json()
        assert body["ok"] is False
        assert body["error"]["code"] == "NOT_FOUND"
        spa = client.get("/some/spa/route")
        assert spa.status_code == 503