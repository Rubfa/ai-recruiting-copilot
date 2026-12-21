"""M3 切片 D：前端同源托管、人设读模型与筛选列表 additive 字段契约测试。

覆盖：
- dist 缺失时 GET / 与非 API/非静态路径返回 503 中文引导页（含构建命令、无绝对路径/堆栈），
  /assets/* 404，/api/health 仍 200，未知 /api 路径保持 JSON 404；
- dist 存在时同源托管 index.html / assets / SPA 深链回退，缺失静态资源 404 不回退；
- GET /api/personas 返回 3 个白名单角色摘要与真实 prompt_hash，不泄漏 prompt/core 原文；
- GET /api/screenings 增补 filename / job_title / job_id，支持兼容过滤，
  且 resume_doc_id 为空时从匹配报告回填。
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.core.personas import PERSONA_IDS, load_persona, persona_prompt_hash
from app.core.settings import load_settings
from app.domain.enums import LLMMode
from app.providers.llm import MockProvider
from app.skills import build_registry

pytestmark = [pytest.mark.m3_contract, pytest.mark.integration]

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden" / "jd-ai-agent"
JD_JSON = GOLDEN / "jd.json"


def _settings(tmp_path: Path):
    base = load_settings()
    db_path = tmp_path / "recruit.sqlite"
    return replace(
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


def _client(settings, dist_dir: Path) -> TestClient:
    application = create_app(
        settings,
        provider=MockProvider(),
        registry=build_registry(),
        frontend_dist_dir=dist_dir,
    )
    return TestClient(application)


def _make_dist(dist_dir: Path) -> None:
    (dist_dir / "assets").mkdir(parents=True, exist_ok=True)
    (dist_dir / "index.html").write_text(
        "<!doctype html><html lang=\"zh-CN\"><body><div id=\"app\">识才工作台</div>"
        "<script src=\"/assets/app-abc.js\"></script></body></html>",
        encoding="utf-8",
    )
    (dist_dir / "assets" / "app-abc.js").write_text("console.log('ok')\n", encoding="utf-8")
    (dist_dir / "favicon.svg").write_text("<svg xmlns=\"http://www.w3.org/2000/svg\"></svg>", encoding="utf-8")


def _is_html(resp, *, charset: bool = True) -> bool:
    content_type = resp.headers.get("content-type", "").lower()
    return "text/html" in content_type and (not charset or "charset=utf-8" in content_type)


def test_frontend_dist_missing_returns_503_guide_without_leaking_paths(tmp_path):
    settings = _settings(tmp_path)
    missing_dist = tmp_path / "no-such-dist"
    with _client(settings, missing_dist) as client:
        for path in ("/", "/jobs", "/screenings/app-1", "/question-sets/qs-1", "/interviews/iv-1"):
            resp = client.get(path)
            assert resp.status_code == 503, (path, resp.status_code, resp.text[:200])
            assert _is_html(resp), (path, resp.headers.get("content-type"))
            text = resp.text
            assert "前端工作台尚未构建" in text
            assert "npm ci" in text and "npm run build" in text
            # 引导页不得暴露 Traceback、本机绝对路径或 web/dist 路径
            assert "Traceback" not in text
            assert str(tmp_path) not in text
            assert "D:\\" not in text and "C:\\" not in text
            assert "/web/dist" not in text

        # /assets/* 在 dist 缺失时仍为 404
        assert client.get("/assets/app-abc.js").status_code == 404
        assert client.get("/assets/").status_code == 404

        # API 不受影响
        health = client.get("/api/health")
        assert health.status_code == 200 and health.json()["ok"] is True
        for method, path in (
            ("get", "/api/unknown"),
            ("get", "/api/unknown/deep/path"),
            ("post", "/api/unknown"),
        ):
            resp = getattr(client, method)(path, **({"json": {}} if method == "post" else {}))
            assert resp.status_code == 404, (method, path, resp.status_code, resp.text[:200])
            body = resp.json()
            assert body["ok"] is False
            assert body["error"]["code"] == "NOT_FOUND"


def test_frontend_dist_served_with_spa_fallback_and_env_override(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    dist = tmp_path / "dist"
    _make_dist(dist)
    monkeypatch.setenv("MIANSHIYA_FRONTEND_DIST_DIR", str(dist))

    # 环境变量覆盖默认 web/dist
    env_app = create_app(settings, provider=MockProvider(), registry=build_registry())
    assert Path(env_app.state.frontend_dist_dir) == dist.resolve()
    with TestClient(env_app) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert _is_html(root)
        assert root.text == (dist / "index.html").read_text(encoding="utf-8")
        assert "no-cache" in (root.headers.get("cache-control") or "").lower()

        asset = client.get("/assets/app-abc.js")
        assert asset.status_code == 200
        assert "javascript" in (asset.headers.get("content-type") or "").lower()
        assert "console.log('ok')" in asset.text

        favicon = client.get("/favicon.svg")
        assert favicon.status_code == 200
        assert "<svg" in favicon.text

        # SPA 深链全部回退到 index.html
        for path in ("/jobs", "/screenings/app-1", "/question-sets/qs-1", "/interviews/iv-1"):
            resp = client.get(path)
            assert resp.status_code == 200, (path, resp.status_code)
            assert _is_html(resp)
            assert '<div id="app">识才工作台</div>' in resp.text

        # 缺失资源 404，不能回退 index.html
        for path in ("/assets/missing.js", "/assets/", "/assets", "/assets/%2e%2e/secret.txt"):
            resp = client.get(path)
            assert resp.status_code == 404, (path, resp.status_code)
            assert "识才工作台" not in resp.text

        # 未知 API 路径仍为 JSON 404（不被 SPA 吞掉）
        unknown = client.get("/api/not-exists")
        assert unknown.status_code == 404
        assert "json" in (unknown.headers.get("content-type") or "").lower()
        assert unknown.json()["error"]["code"] == "NOT_FOUND"
        assert client.get("/api/health").status_code == 200

    # 显式参数优先于环境变量
    explicit_dist = tmp_path / "explicit-dist"
    _make_dist(explicit_dist)
    (explicit_dist / "index.html").write_text("<html><body>EXPLICIT-DIST</body></html>", encoding="utf-8")
    monkeypatch.setenv("MIANSHIYA_FRONTEND_DIST_DIR", str(tmp_path / "env-broken"))
    with _client(settings, explicit_dist) as client:
        resp = client.get("/jobs/deep-link")
        assert resp.status_code == 200
        assert "EXPLICIT-DIST" in resp.text


def test_personas_endpoint_returns_whitelist_summaries_without_prompt_leak(tmp_path):
    settings = _settings(tmp_path)
    with _client(settings, tmp_path / "dist") as client:
        resp = client.get("/api/personas", headers={"X-Trace-ID": "personas-001"})
        assert resp.status_code == 200, resp.text
        assert resp.headers.get("X-Trace-ID") == "personas-001"
        body = resp.json()
        assert body["ok"] is True
        assert body["trace_id"] == "personas-001"
        data = body["data"]
        personas = data["personas"]
        assert data["count"] == 3
        assert len(personas) == 3

        ids = [p["persona_id"] for p in personas]
        assert set(ids) == set(PERSONA_IDS)
        assert len(set(ids)) == 3
        expected_keys = {
            "persona_id",
            "label",
            "version",
            "description",
            "status",
            "available",
            "prompt_hash",
            "core_version",
        }
        for item in personas:
            assert set(item.keys()) == expected_keys
            assert item["available"] is True
            assert item["status"] == "active"
            assert item["label"].strip()
            assert item["version"] == "1.0.0"
            assert item["core_version"] == "1.0.0"
            assert item["description"].strip()
            assert isinstance(item["prompt_hash"], str) and len(item["prompt_hash"]) == 64
            assert all(c in "0123456789abcdef" for c in item["prompt_hash"])
            assert item["prompt_hash"] == persona_prompt_hash(item["persona_id"])

        # 摘要响应不得泄漏 prompt/core/methodology 原文
        raw_text = resp.text
        for pid in ids:
            pkg = load_persona(pid, settings.config_dir)
            assert pkg.prompt[:80] not in raw_text
            assert pkg.persona_md[:60] not in raw_text
            assert pkg.methodology_md[:60] not in raw_text
        for forbidden in ("persona_md", "methodology_md", "manifest", "prompt\":", "core:interview", "interview_core"):
            assert forbidden not in raw_text, forbidden


def test_screenings_list_adds_filename_job_title_and_supports_filters(tmp_path):
    settings = _settings(tmp_path)
    jd = json.loads(JD_JSON.read_text(encoding="utf-8"))
    with _client(settings, tmp_path / "dist") as client:
        job1 = client.post("/api/jobs", json=jd)
        assert job1.status_code == 201, job1.text
        job1_id = job1.json()["data"]["job"]["job_id"]
        assert job1_id == "jd-ai-agent"

        jd2 = dict(jd)
        jd2["job_id"] = "job-api-002"
        jd2["title"] = "高级平台工程师（API 契约）"
        job2 = client.post("/api/jobs", json=jd2)
        assert job2.status_code == 201, job2.text
        job2_id = job2.json()["data"]["job"]["job_id"]

        def upload(name: str, job_id: str) -> str:
            files = {"file": (name, (GOLDEN / "resumes" / name).read_bytes(), "text/markdown")}
            resp = client.post("/api/resumes", files=files, data={"job_id": job_id})
            assert resp.status_code in (200, 201), resp.text
            return resp.json()["data"]["document"]["doc_id"]

        doc1 = upload("res-jd-ai-agent-01.md", job1_id)
        doc2 = upload("res-jd-ai-agent-02.md", job2_id)

        for app_id, job_id, doc_id in (
            ("app-d-001", job1_id, doc1),
            ("app-d-002", job2_id, doc2),
        ):
            resp = client.post(
                "/api/screenings",
                json={"application_id": app_id, "job_id": job_id, "resume_doc_id": doc_id},
            )
            assert resp.status_code == 202, resp.text
            got_screen = client.get(f"/api/screenings/{app_id}?run_version=1")
            assert got_screen.status_code == 200, got_screen.text
            # 待定决策使运行行落库（不改变 additive 字段语义）
            decision = client.post(
                "/api/decisions",
                json={"application_id": app_id, "decision": "待定", "reason": "等待补充项目细节后再决策"},
            )
            assert decision.status_code == 200, decision.text

        # 模拟旧数据 / 列表行 resume_doc_id 为空：应从匹配报告回填
        con = sqlite3.connect(tmp_path / "recruit.sqlite")
        con.execute(
            "UPDATE screening_runs SET resume_doc_id='' WHERE application_id=? AND run_version=1",
            ("app-d-001",),
        )
        con.commit()
        con.close()

        listed = client.get("/api/screenings")
        assert listed.status_code == 200, listed.text
        data = listed.json()["data"]
        assert data["total"] == 2
        rows = {row["application_id"]: row for row in data["screenings"]}
        assert set(rows) == {"app-d-001", "app-d-002"}
        assert rows["app-d-001"]["job_id"] == job1_id
        assert rows["app-d-001"]["job_title"] == "AI Agent 工程师"
        assert rows["app-d-001"]["resume_doc_id"] == doc1
        assert rows["app-d-001"]["filename"] == "res-jd-ai-agent-01.md"
        assert rows["app-d-002"]["job_id"] == job2_id
        assert rows["app-d-002"]["job_title"] == "高级平台工程师（API 契约）"
        assert rows["app-d-002"]["filename"] == "res-jd-ai-agent-02.md"
        # 既有字段保持兼容
        for row in rows.values():
            assert {
                "application_id",
                "run_version",
                "job_id",
                "resume_doc_id",
                "status",
                "active_run_version",
                "rerun_count",
                "current_question_set_id",
                "total",
                "decision_suggestion",
                "final_payload",
            } <= set(row.keys())

        by_job = client.get("/api/screenings", params={"job_id": job2_id}).json()["data"]
        assert [r["application_id"] for r in by_job["screenings"]] == ["app-d-002"]
        assert by_job["total"] == 1

        by_filename = client.get("/api/screenings", params={"filename": "agent-01"}).json()["data"]
        assert [r["application_id"] for r in by_filename["screenings"]] == ["app-d-001"]

        by_title = client.get("/api/screenings", params={"job_title": "平台工程师"}).json()["data"]
        assert [r["application_id"] for r in by_title["screenings"]] == ["app-d-002"]

        by_app = client.get("/api/screenings", params={"application_id": "app-d-002"}).json()["data"]
        assert [r["application_id"] for r in by_app["screenings"]] == ["app-d-002"]

        combined = client.get(
            "/api/screenings", params={"job_id": job1_id, "filename": "agent-01"}
        ).json()["data"]
        assert [r["application_id"] for r in combined["screenings"]] == ["app-d-001"]

        none_match = client.get("/api/screenings", params={"filename": "no-such-resume"}).json()["data"]
        assert none_match["screenings"] == [] and none_match["total"] == 0

        limited = client.get("/api/screenings", params={"limit": 1}).json()["data"]
        assert len(limited["screenings"]) == 1 and limited["total"] == 1
