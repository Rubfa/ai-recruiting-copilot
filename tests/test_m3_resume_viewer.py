"""M3 补充：HR 在匹配报告中查看原简历（解析全文 + 原始文件）API 契约测试（MockProvider，不联网）。

覆盖：
- GET /api/resumes/{doc_id}/content 返回解析全文、白名单文档字段与 raw_available，不泄漏对象存储内部路径；
- GET /api/resumes/{doc_id}/file 返回原始字节与安全响应头（nosniff / no-store / RFC 5987 文件名 / 非 PDF 按附件下载）；
- 缺文档或非简历文档 → 404 RESUME_NOT_FOUND；解析文本/原始文件缺失 → 422 / raw_available=false；
- 匹配报告可端到端用 report.resume_doc_id 拉取原简历（上传 → 建岗 → 筛选 → 报告 → 原简历）。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.api.app import _content_disposition
from app.core.settings import load_settings
from app.domain.enums import LLMMode
from app.providers.llm import MockProvider
from app.skills import build_registry

pytestmark = [pytest.mark.m3_contract, pytest.mark.integration]

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden" / "jd-ai-agent"
JD_JSON = GOLDEN / "jd.json"

RESUME_TEXT = (
    "# 候选人简历\n\n"
    "姓名：测试候选人\n"
    "求职意向：AI Agent 工程师\n\n"
    "## 工作经历\n"
    "- 负责 Agent 编排与工具调用链路的开发与评测。\n"
    "- 参与 RAG 检索增强与反幻觉校验模块建设。\n"
)
RESUME_NAME = "候选人_简历.md"


@pytest.fixture
def env(tmp_path):
    base = load_settings()
    db_path = tmp_path / "recruit.sqlite"
    settings = replace(
        base,
        llm_mode=LLMMode.MOCK,
        database_url=f"sqlite+aiosqlite:///{db_path}",
        checkpoint_db_path=str(tmp_path / "checkpoints.sqlite"),
        local_object_dir=str(tmp_path / "objects"),
        redis_url=None,
        minio_endpoint=None,
        minio_access_key=None,
        minio_secret_key=None,
        milvus_uri=None,
    )
    application = create_app(settings, provider=MockProvider(), registry=build_registry())
    with TestClient(application) as client:
        yield client, tmp_path


def _upload_resume(client: TestClient, name: str = RESUME_NAME, raw: bytes = RESUME_TEXT.encode("utf-8")):
    return client.post("/api/resumes", files={"file": (name, raw, "text/markdown")})


def _insert_document(
    tmp_path: Path,
    *,
    doc_id: str,
    kind: str,
    sha256: str,
    markdown_ref: str,
    filename: str | None = None,
) -> None:
    conn = sqlite3.connect(str(tmp_path / "recruit.sqlite"), timeout=5)
    try:
        conn.execute(
            """INSERT INTO documents
            (doc_id, kind, source_channel, source_id, filename, sha256, minio_key, parser,
             parse_status, page_count, injection_hits_json, markdown_ref, job_id, candidate_id,
             created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                doc_id, kind, "manual", "", filename or f"{doc_id}.md", sha256, markdown_ref, "markdown",
                "parsed", 1, "[]", markdown_ref, None, None,
                "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z",
            ),
        )
        conn.commit()
    finally:
        conn.close()


def test_resume_content_returns_full_text_and_whitelisted_document(env):
    client, tmp_path = env
    raw = RESUME_TEXT.encode("utf-8")
    uploaded = _upload_resume(client, RESUME_NAME, raw)
    assert uploaded.status_code == 201, uploaded.text
    doc = uploaded.json()["data"]["document"]
    doc_id = doc["doc_id"]

    resp = client.get(f"/api/resumes/{doc_id}/content")
    assert resp.status_code == 200, resp.text
    # 简历全文含 PII，禁止浏览器/代理缓存（与 /file 口径一致）。
    assert resp.headers.get("cache-control") == "no-store"
    body = resp.json()
    assert body["ok"] is True
    data = body["data"]
    assert data["text"] == RESUME_TEXT
    assert data["raw_available"] is True
    assert data["document"]["doc_id"] == doc_id
    assert data["document"]["filename"] == RESUME_NAME
    assert data["document"]["parse_status"] == "parsed"
    assert data["document"]["sha256"] == hashlib.sha256(raw).hexdigest()
    # 只返回展示所需白名单字段（精确键集合），不暴露对象存储内部 key。
    assert set(data["document"].keys()) == {
        "doc_id", "kind", "filename", "parser", "parse_status", "page_count", "sha256",
    }
    assert "minio_key" not in data["document"]
    assert "markdown_ref" not in data["document"]


def test_resume_file_returns_raw_bytes_with_security_headers(env):
    client, _ = env
    raw = RESUME_TEXT.encode("utf-8")
    uploaded = _upload_resume(client, RESUME_NAME, raw)
    assert uploaded.status_code == 201, uploaded.text
    doc_id = uploaded.json()["data"]["document"]["doc_id"]

    resp = client.get(f"/api/resumes/{doc_id}/file")
    assert resp.status_code == 200
    assert resp.content == raw
    headers = {k.lower(): v for k, v in resp.headers.items()}
    assert headers["content-type"].lower().startswith("text/markdown")
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["cache-control"] == "no-store"
    disposition = headers["content-disposition"]
    # 非 PDF 一律按附件下载，文件名同时带 ASCII 回退与 RFC 5987 UTF-8 编码。
    assert disposition.startswith("attachment; filename=")
    assert f"filename*=UTF-8''{quote(RESUME_NAME, safe='')}" in disposition


def test_content_disposition_strips_header_injection_and_control_chars():
    header = _content_disposition("inline", 'bad"\r\nX-Injected: 1.txt')
    # 控制字符与双引号被清洗：无法注入新响应头，引号始终成对。
    assert "\r" not in header and "\n" not in header
    assert header.startswith("inline; filename=")
    assert header.count('"') == 2
    assert ":" not in header.split("; filename=")[1].split(";")[0]
    # 中文文件名走 RFC 5987 百分号编码，ASCII 回退名不包含非 ASCII 字符。
    cn = _content_disposition("attachment", "张三_简历.pdf")
    assert cn.startswith("attachment; filename=")
    assert f"filename*=UTF-8''{quote('张三_简历.pdf', safe='')}" in cn
    assert all(ord(ch) < 128 for ch in cn.split("filename=")[1].split(";")[0])


def test_resume_missing_or_non_resume_returns_404_and_missing_objects_fail_closed(env):
    client, tmp_path = env
    # 不存在的文档
    missing = client.get("/api/resumes/resume-not-exist/content")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "RESUME_NOT_FOUND"
    missing_file = client.get("/api/resumes/resume-not-exist/file")
    assert missing_file.status_code == 404
    assert missing_file.json()["error"]["code"] == "RESUME_NOT_FOUND"

    # kind=jd 的文档不得通过 /api/resumes/* 读取（防止任意文档内容被当作简历暴露）
    _insert_document(tmp_path, doc_id="jd-doc-1", kind="jd", sha256="0" * 64, markdown_ref="parsed/jd-doc-1.md")
    assert client.get("/api/resumes/jd-doc-1/content").status_code == 404
    assert client.get("/api/resumes/jd-doc-1/file").status_code == 404

    # 解析文本与原始文件都不存在的简历：content 返回 422，file 返回 404 RESUME_FILE_NOT_FOUND
    _insert_document(
        tmp_path,
        doc_id="resume-broken-1",
        kind="resume",
        sha256="1" * 64,
        markdown_ref="parsed/missing.md",
    )
    content = client.get("/api/resumes/resume-broken-1/content")
    assert content.status_code == 422
    assert content.json()["error"]["code"] == "RESUME_CONTENT_UNAVAILABLE"
    file_resp = client.get("/api/resumes/resume-broken-1/file")
    assert file_resp.status_code == 404
    assert file_resp.json()["error"]["code"] == "RESUME_FILE_NOT_FOUND"


def test_resume_raw_available_false_when_raw_object_missing(env):
    client, tmp_path = env
    raw = RESUME_TEXT.encode("utf-8")
    uploaded = _upload_resume(client, RESUME_NAME, raw)
    assert uploaded.status_code == 201, uploaded.text
    doc = uploaded.json()["data"]["document"]
    doc_id = doc["doc_id"]
    raw_file = tmp_path / "objects" / "raw" / doc_id / doc["sha256"]
    assert raw_file.is_file()
    raw_file.unlink()

    content = client.get(f"/api/resumes/{doc_id}/content")
    assert content.status_code == 200
    assert content.json()["data"]["raw_available"] is False
    assert content.json()["data"]["text"] == RESUME_TEXT
    file_resp = client.get(f"/api/resumes/{doc_id}/file")
    assert file_resp.status_code == 404
    assert file_resp.json()["error"]["code"] == "RESUME_FILE_NOT_FOUND"


def test_match_report_resume_doc_id_can_open_original_resume(env):
    client, _ = env
    job_payload = json.loads(JD_JSON.read_text(encoding="utf-8"))
    created_job = client.post("/api/jobs", json=job_payload)
    assert created_job.status_code == 201, created_job.text
    job_id = created_job.json()["data"]["job"]["job_id"]

    raw = (GOLDEN / "resumes" / "res-jd-ai-agent-01.md").read_bytes()
    uploaded = client.post(
        "/api/resumes",
        files={"file": ("res-jd-ai-agent-01.md", raw, "text/markdown")},
        data={"job_id": job_id},
    )
    assert uploaded.status_code == 201, uploaded.text
    doc_id = uploaded.json()["data"]["document"]["doc_id"]

    created = client.post(
        "/api/screenings",
        json={"application_id": "app-resume-viewer-1", "job_id": job_id, "resume_doc_id": doc_id},
    )
    assert created.status_code == 202, created.text
    got_view = client.get("/api/screenings/app-resume-viewer-1?run_version=1")
    assert got_view.status_code == 200, got_view.text
    assert got_view.json()["data"]["match_report"] is not None

    report_resp = client.get("/api/screenings/app-resume-viewer-1/report")
    assert report_resp.status_code == 200, report_resp.text
    report = report_resp.json()["data"]["report"]
    assert report["resume_doc_id"] == doc_id

    content = client.get(f"/api/resumes/{report['resume_doc_id']}/content")
    assert content.status_code == 200, content.text
    text = content.json()["data"]["text"]
    assert len(text.strip()) > 0
    file_resp = client.get(f"/api/resumes/{report['resume_doc_id']}/file")
    assert file_resp.status_code == 200
    assert file_resp.content == raw


@pytest.mark.parametrize(
    ("filename", "raw", "expected_media", "expected_disposition"),
    [
        ("候选人.pdf", b"%PDF-1.4\n%fake\n", "application/pdf", "inline"),
        (
            "候选人.docx",
            b"PK\x03\x04fake-docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "attachment",
        ),
        ("候选人.txt", "纯文本简历".encode("utf-8"), "text/plain", "attachment"),
        ("候选人.md", b"# md", "text/markdown", "attachment"),
        ("候选人.bin", b"\x00\x01", "application/octet-stream", "attachment"),
    ],
)
def test_resume_file_media_type_and_disposition_by_suffix(env, filename, raw, expected_media, expected_disposition):
    """A9：仅 PDF 内联预览；其余后缀一律按附件下载并映射白名单媒体类型（未知后缀 octet-stream）。"""
    client, tmp_path = env
    doc_id = f"resume-{hashlib.sha256(raw).hexdigest()[:16]}"
    sha = hashlib.sha256(raw).hexdigest()
    markdown_ref = f"parsed/{doc_id}.md"
    _insert_document(
        tmp_path,
        doc_id=doc_id,
        kind="resume",
        sha256=sha,
        markdown_ref=markdown_ref,
        filename=filename,
    )
    raw_path = tmp_path / "objects" / "raw" / doc_id / sha
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_bytes(raw)

    resp = client.get(f"/api/resumes/{doc_id}/file")
    assert resp.status_code == 200, resp.text
    assert resp.content == raw
    headers = {k.lower(): v for k, v in resp.headers.items()}
    assert headers["content-type"].lower().startswith(expected_media)
    assert headers["content-disposition"].startswith(f"{expected_disposition}; filename=")
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["cache-control"] == "no-store"
    assert "filename*=UTF-8''" in headers["content-disposition"]


def test_resume_view_endpoints_do_not_write_business_tables(env):
    """A12：/content 与 /file 是纯读接口，调用前后业务表行数不变。"""
    client, tmp_path = env
    raw = RESUME_TEXT.encode("utf-8")
    uploaded = _upload_resume(client, RESUME_NAME, raw)
    assert uploaded.status_code == 201, uploaded.text
    doc_id = uploaded.json()["data"]["document"]["doc_id"]

    tables = ("screening_runs", "match_reports", "hr_decisions", "outbox", "step_runs", "documents")

    def _counts() -> dict[str, int]:
        conn = sqlite3.connect(str(tmp_path / "recruit.sqlite"), timeout=5)
        try:
            return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
        finally:
            conn.close()

    before = _counts()
    for _ in range(2):
        assert client.get(f"/api/resumes/{doc_id}/content").status_code == 200
        assert client.get(f"/api/resumes/{doc_id}/file").status_code == 200
    assert _counts() == before
