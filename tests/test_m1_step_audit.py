"""M1 F-P0-01：step_runs 节点审计链、prompt_hash 真实透传、报告元数据与旧库迁移测试。"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.core.db import BusinessStore, init_business_schema_sync
from app.core.prompts import PromptLoader
from app.core.settings import REPO_ROOT, load_settings
from app.domain.enums import LLMMode, RunStatus
from app.engine import ScreeningEngine
from app.providers.llm import MockProvider
from app.skills import build_registry

pytestmark = [pytest.mark.m1_contract, pytest.mark.integration]

GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden" / "jd-ai-agent"
JD_JSON = GOLDEN / "jd.json"
GOLDEN_RESUMES = ("res-jd-ai-agent-01.md", "res-jd-ai-agent-05.md", "res-jd-ai-agent-09.md")

# 节点 → 模板映射：所有 LLM 节点的 prompt_version / prompt_hash 都必须来自 PromptLoader 真实模板
NODE_TEMPLATE = {
    "extract_profile": "extract-profile",
    "match_draft": "match-score",
    "repair_evidence": "match-evidence-repair",
    "blue_team_reflect": "blue-team-review",
    "question_gen": "question-gen",
}

# S3 显式版本口径：match-score / repair-evidence 升级为 v0.2；候选-2 起 extract-profile 升级为 v0.2
# （degree_quote 明确允许英文/缩写学历引文），其余 LLM 模板仍 v0.1。
TEMPLATE_VERSION = {
    "extract-profile": "v0.2",
    "match-score": "v0.2",
    "match-evidence-repair": "v0.2",
    "question-gen": "v0.2",
    "resume-extract": "v0.3",
}

JOB = {
    "job_id": "job-audit-01",
    "title": "后端开发工程师",
    "domain": "互联网",
    "must_have": ["Python", "FastAPI", "PostgreSQL", "Redis"],
    "nice_to_have": ["Kafka", "Docker"],
    "years_required": 3,
    "min_degree": "bachelor",
}

PII_RESUME = """姓名：张伟
电话：13800138000 邮箱：zhangwei@example.com

教育背景
2014-2018 本科 计算机科学与技术 某大学

工作经历
5年工作经验
负责订单系统与推荐系统后端开发，使用 Python、FastAPI、PostgreSQL、Redis 等技术。
主导服务拆分与性能优化，接口 P99 延迟下降 60%，团队 5 人协作交付。

技能
熟练掌握 Python、FastAPI、PostgreSQL、Redis、Kafka、Docker 等后端技术。
"""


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


def _template_hashes() -> dict[str, str]:
    loader = PromptLoader()
    return {name: loader.load(name).sha256 for name in set(NODE_TEMPLATE.values())}


def _golden_pii_values() -> list[str]:
    """从金标简历中抽取姓名/手机/邮箱原值，用于断言 step_runs 不落 PII 原文。"""
    values: list[str] = []
    for name in GOLDEN_RESUMES:
        text = (GOLDEN / "resumes" / name).read_text(encoding="utf-8")
        for m in re.finditer(r"姓名[：:]\s*([^\s，,|]+)", text):
            if m.group(1):
                values.append(m.group(1))
        for m in re.finditer(r"1[3-9]\d{9}", text):
            values.append(m.group(0))
        for m in re.finditer(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", text):
            values.append(m.group(0))
    return sorted(set(v for v in values if v))


def _rows(db_path: Path, application_id: str) -> list[dict]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.execute(
            "SELECT * FROM step_runs WHERE application_id=? ORDER BY node, created_at",
            (application_id,),
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def _assert_llm_rows_have_real_prompt_meta(rows: list[dict], hashes: dict[str, str]) -> dict[str, dict]:
    by_node: dict[str, dict] = {}
    for row in rows:
        output = json.loads(row["output_json"])
        assert output["graph_id"] == "scene1:ScreeningGraph"
        assert output["graph_version"]
        assert row["mode"] == "mock"
        assert row["trace_id"]
        node = row["node"]
        if node in NODE_TEMPLATE and row["prompt_version"]:
            template = NODE_TEMPLATE[node]
            expected_version = TEMPLATE_VERSION.get(template, "v0.1")
            assert row["prompt_version"] == f"{template}@{expected_version}", (node, row["prompt_version"])
            assert row["prompt_hash"] == hashes[template], (node, row["prompt_hash"], hashes[template])
            assert len(row["prompt_hash"]) == 64
            by_node[node] = row
    return by_node


def test_api_screenings_write_step_runs_prompt_hash_and_report_metadata(tmp_path: Path):
    """API 1 JD × 3 简历：step_runs 真实落库、prompt_hash 等于 PromptLoader 哈希、报告元数据与 trace 对齐。"""
    settings = _settings(tmp_path)
    db_path = tmp_path / "recruit.sqlite"
    application = create_app(settings, provider=MockProvider(), registry=build_registry())
    sample_pii = [
        "林知远",
        "res-jd-ai-agent-01@test.invalid",
    ]
    with TestClient(application) as client:
        job_resp = client.post("/api/jobs", json=json.loads(JD_JSON.read_text(encoding="utf-8")))
        assert job_resp.status_code == 201, job_resp.text
        job = job_resp.json()["data"]["job"]

        doc_ids: list[str] = []
        for name in GOLDEN_RESUMES:
            files = {"file": (name, (GOLDEN / "resumes" / name).read_bytes(), "text/markdown")}
            up = client.post("/api/resumes", files=files)
            assert up.status_code in (200, 201), up.text
            doc_ids.append(up.json()["data"]["document"]["doc_id"])

        screening_status: dict[str, dict] = {}
        for idx, doc_id in enumerate(doc_ids):
            app_id = f"app-audit-{idx}"
            resp = client.post(
                "/api/screenings",
                json={"application_id": app_id, "job_id": job["job_id"], "resume_doc_id": doc_id},
                headers={"X-Trace-ID": f"trace-audit-start-{idx}"},
            )
            assert resp.status_code == 202, resp.text
            got = client.get(f"/api/screenings/{app_id}?run_version=1")
            assert got.status_code == 200, got.text
            screening_status[app_id] = got.json()["data"]

        for idx in (0, 1):
            app_id = f"app-audit-{idx}"
            assert screening_status[app_id]["status"] == "awaiting_hr"
            assert screening_status[app_id]["interrupted"] is True
            dec = client.post(
                "/api/decisions",
                json={
                    "application_id": app_id,
                    "run_version": 1,
                    "decision": "通过",
                    "reason": "证据充分，进入面试",
                },
                headers={"X-Trace-ID": f"trace-audit-decide-{idx}"},
            )
            assert dec.status_code == 202, dec.text
            got_dec = client.get(f"/api/screenings/{app_id}?run_version=1")
            assert got_dec.status_code == 200, got_dec.text
            assert got_dec.json()["data"]["status"] == "completed"

        # 09 号大专学历走硬门槛终态，不进入 hr_gate
        assert screening_status["app-audit-2"]["status"] == "rejected_hard_gate"
        assert screening_status["app-audit-2"]["interrupted"] is False

        hashes = _template_hashes()
        golden_pii = sorted(set(sample_pii + _golden_pii_values()))
        for idx, name in enumerate(GOLDEN_RESUMES):
            app_id = f"app-audit-{idx}"
            rows = _rows(db_path, app_id)
            assert len(rows) > 0
            by_node = _assert_llm_rows_have_real_prompt_meta(rows, hashes)
            llm_nodes = {"extract_profile", "match_draft", "repair_evidence", "blue_team_reflect", "question_gen"}
            for row in rows:
                if row["node"] in llm_nodes:
                    if row["node"] == "repair_evidence" and not row["skill"]:
                        continue
                    assert row["prompt_version"], (app_id, row["node"])
                    assert row["prompt_hash"], (app_id, row["node"])
            assert "extract_profile" in by_node
            assert by_node["extract_profile"]["trace_id"] == f"trace-audit-start-{idx}"
            assert by_node["extract_profile"]["prompt_hash"]
            if idx in (0, 1):
                for node in ("match_draft", "blue_team_reflect", "question_gen"):
                    assert node in by_node, (app_id, node, [r["node"] for r in rows])
                    assert by_node[node]["prompt_hash"]
                for node in ("match_draft", "blue_team_reflect"):
                    assert by_node[node]["trace_id"] == f"trace-audit-start-{idx}"
                assert by_node["question_gen"]["trace_id"] == f"trace-audit-decide-{idx}"
                hr_rows = [r for r in rows if r["node"] == "hr_gate"]
                assert len(hr_rows) == 1
                assert hr_rows[0]["trace_id"] == f"trace-audit-decide-{idx}"
                assert hr_rows[0]["error"] == ""
            else:
                assert "match_draft" not in by_node
                assert "blue_team_reflect" not in by_node
                assert "question_gen" not in by_node
                assert "hr_gate" not in [r["node"] for r in rows]
                assert "rejected_hard_gate" in [r["node"] for r in rows]
            # PII 边界：任何 step_runs.output_json 不得出现原文姓名/手机/邮箱，也不得含 parsed_text 键
            for row in rows:
                blob = row["output_json"]
                assert '"parsed_text"' not in blob
                assert '"resume_text"' not in blob
                for value in golden_pii:
                    assert value not in blob, (app_id, row["node"], value)

        # 报告元数据（JSON 落库 + API 视图）与题单元数据
        for idx in (0, 1):
            app_id = f"app-audit-{idx}"
            report_resp = client.get(f"/api/screenings/{app_id}/report")
            assert report_resp.status_code == 200, report_resp.text
            report = report_resp.json()["data"]["report"]
            assert report["prompt_version"] == "match-score@v0.2"
            assert report["prompt_hash"] == hashes["match-score"]
            assert report["model"] == "mock-deterministic-v1"
            assert report["mode"] == "mock"

            conn = sqlite3.connect(str(db_path))
            try:
                raw = conn.execute(
                    "SELECT report_json FROM match_reports WHERE application_id=? AND run_version=1",
                    (app_id,),
                ).fetchone()
            finally:
                conn.close()
            assert raw is not None
            stored = json.loads(raw[0])
            assert stored["prompt_version"] == "match-score@v0.2"
            assert stored["prompt_hash"] == hashes["match-score"]
            assert stored["model"] == "mock-deterministic-v1"
            assert stored["mode"] == "mock"

            qs_resp = client.get(f"/api/question-sets/{app_id}")
            assert qs_resp.status_code == 200, qs_resp.text
            qs = qs_resp.json()["data"]["question_sets"][0]["question_set"]
            assert qs["prompt_version"] == "question-gen@v0.2"
            assert qs["prompt_hash"] == hashes["question-gen"]
            assert qs["model"] == "mock-deterministic-v1"
            assert qs["mode"] == "mock"

            conn = sqlite3.connect(str(db_path))
            try:
                raw_qs = conn.execute(
                    "SELECT question_set_json FROM question_sets WHERE application_id=? AND run_version=1",
                    (app_id,),
                ).fetchone()
            finally:
                conn.close()
            assert raw_qs is not None
            stored_qs = json.loads(raw_qs[0])
            assert stored_qs["prompt_version"] == "question-gen@v0.2"
            assert stored_qs["prompt_hash"] == hashes["question-gen"]
            assert stored_qs["model"] == "mock-deterministic-v1"
            assert stored_qs["mode"] == "mock"


async def test_hold_resume_and_cross_process_resume_are_idempotent_without_pii(tmp_path: Path):
    """待定→跨进程恢复→通过：同一节点不重复膨胀、新节点有记录、trace 随请求、output_json 无 PII 原文。"""
    settings = _settings(tmp_path)
    db_path = tmp_path / "recruit.sqlite"
    cp_path = tmp_path / "checkpoints.sqlite"
    hashes = _template_hashes()

    eng1 = ScreeningEngine(
        settings,
        provider=MockProvider(),
        registry=build_registry(),
        business_db_path=db_path,
        checkpoint_db_path=cp_path,
    )
    async with eng1:
        r1 = await eng1.start(
            "app-hold-audit",
            JOB,
            resume_text=PII_RESUME,
            resume_doc_id="resume:audit",
            trace_id="trace-hold-start",
        )
        assert r1.interrupted is True
        assert r1.status == "awaiting_hr"
        rows1 = await eng1.store.list_step_runs(thread_id=r1.thread_id)
        ids1 = {r["step_run_id"] for r in rows1}
        assert len(rows1) == len(ids1) > 0
        nodes1 = {r["node"] for r in rows1}
        for node in ("ingest_parse", "extract_profile", "hard_filter", "match_draft", "hr_gate"):
            assert node in nodes1
        assert "question_gen" not in nodes1
        assert all(r["trace_id"] == "trace-hold-start" for r in rows1)

        r2 = await eng1.resume(
            "app-hold-audit",
            {"decision": "待定", "reason": "需与业务方确认"},
            trace_id="trace-hold-hold",
        )
        assert r2.interrupted is True
        assert r2.status == "awaiting_hr"
        rows2 = await eng1.store.list_step_runs(thread_id=r1.thread_id)
        assert len(rows2) == len(rows1)
        assert {r["step_run_id"] for r in rows2} == ids1
        hr_rows = [r for r in rows2 if r["node"] == "hr_gate"]
        assert len(hr_rows) == 1
        assert hr_rows[0]["trace_id"] == "trace-hold-hold"
        assert hr_rows[0]["error"] == "interrupted"
        core_rows = [r for r in rows2 if r["node"] != "hr_gate"]
        assert all(r["trace_id"] == "trace-hold-start" for r in core_rows)

    # 跨进程：全新引擎实例（新连接、新 checkpointer），仅共享磁盘库
    eng2 = ScreeningEngine(
        settings,
        provider=MockProvider(),
        registry=build_registry(),
        business_db_path=db_path,
        checkpoint_db_path=cp_path,
    )
    async with eng2:
        r3 = await eng2.resume(
            "app-hold-audit",
            {"decision": "通过", "reason": "证据充分，进入面试"},
            trace_id="trace-hold-pass",
        )
        assert r3.status == RunStatus.COMPLETED.value
        rows3 = await eng2.store.list_step_runs(thread_id=r1.thread_id)
        ids3 = {r["step_run_id"] for r in rows3}
        assert len(rows3) == len(ids3)
        assert len(rows3) > len(rows2)
        assert ids1 <= ids3

        old_core = {r["step_run_id"]: r for r in rows2 if r["node"] != "hr_gate"}
        new_by_id = {r["step_run_id"]: r for r in rows3}
        for sid, old in old_core.items():
            assert new_by_id[sid]["trace_id"] == old["trace_id"]
        new_nodes = {r["node"] for r in rows3 if r["step_run_id"] not in ids1}
        assert {"question_gen", "question_validate", "lock_question_set"} <= new_nodes
        # 通过后 hr_gate 行仍是同一行（覆盖更新为最新 trace 与非中断态）
        hr_rows3 = [r for r in rows3 if r["node"] == "hr_gate"]
        assert len(hr_rows3) == 1
        assert hr_rows3[0]["trace_id"] == "trace-hold-pass"
        assert hr_rows3[0]["error"] == ""

        qgen_rows = [r for r in rows3 if r["node"] == "question_gen"]
        first_round = [r for r in qgen_rows if r["prompt_version"] == "question-gen@v0.2"]
        assert len(first_round) == 1
        assert first_round[0]["trace_id"] == "trace-hold-pass"
        assert first_round[0]["prompt_hash"] == hashes["question-gen"]
        _assert_llm_rows_have_real_prompt_meta(rows3, hashes)

        # PII 边界：output_json 不含原文姓名/手机/邮箱
        for row in rows3:
            blob = row["output_json"]
            assert "张伟" not in blob
            assert "13800138000" not in blob
            assert "zhangwei@example.com" not in blob
            assert '"parsed_text"' not in blob


async def test_repair_evidence_node_records_real_match_evidence_repair_hash(tmp_path: Path):
    """负例触发 repair-evidence：该 LLM 节点的 prompt_version/prompt_hash 来自 match-evidence-repair 模板。"""
    settings = _settings(tmp_path)
    hashes = _template_hashes()
    eng = ScreeningEngine(settings, provider=MockProvider(), registry=build_registry())
    async with eng:
        res = await eng.start(
            "app-repair-audit",
            JOB,
            resume_text=PII_RESUME + "\nMOCK_NEG_QUOTE_CORE\n",
            resume_doc_id="resume:repair",
            trace_id="trace-repair-start",
        )
        assert res.interrupted is True
        rows = await eng.store.list_step_runs(thread_id=res.thread_id)
        repair_rows = [r for r in rows if r["node"] == "repair_evidence"]
        assert len(repair_rows) == 1
        row = repair_rows[0]
        assert row["prompt_version"] == "match-evidence-repair@v0.2"
        assert row["prompt_hash"] == hashes["match-evidence-repair"]
        assert row["mode"] == "mock"
        assert row["trace_id"] == "trace-repair-start"
        assert row["error"] == ""
        assert "repair-evidence" in row["skill"]
        _assert_llm_rows_have_real_prompt_meta(rows, hashes)


def _copy_prompts(dst: Path, *, skip: str = "", version_override: dict[str, str] | None = None) -> Path:
    dst.mkdir(parents=True, exist_ok=True)
    for src in (REPO_ROOT / "prompts").glob("*.jinja2"):
        if src.stem == skip:
            continue
        text = src.read_text(encoding="utf-8")
        for name, version in (version_override or {}).items():
            if src.stem == name:
                text = re.sub(r"(?m)^version:\s*\S+\s*$", f"version: {version}", text, count=1)
        (dst / src.name).write_text(text, encoding="utf-8")
    return dst


async def test_missing_template_fails_closed_and_records_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app.skills import scenario1

    prompt_dir = _copy_prompts(tmp_path / "prompts-missing", skip="extract-profile")
    monkeypatch.setattr(scenario1, "_PROMPT_LOADER", PromptLoader(prompt_dir))
    settings = _settings(tmp_path)
    eng = ScreeningEngine(settings, provider=MockProvider(), registry=build_registry())
    async with eng:
        res = await eng.start("app-missing-tpl", JOB, resume_text=PII_RESUME, trace_id="trace-missing")
        assert res.status == RunStatus.ERROR.value
        assert res.interrupted is False
        rows = await eng.store.list_step_runs(thread_id=res.thread_id)
        extract_rows = [r for r in rows if r["node"] == "extract_profile"]
        assert len(extract_rows) == 1
        row = extract_rows[0]
        assert "PROMPT_ERROR" in row["error"] or "PROMPT_NOT_FOUND" in row["error"]
        output = json.loads(row["output_json"])
        skills = output["skills"]
        assert skills and skills[0]["ok"] is False
        assert skills[0]["error_code"] == "PROMPT_ERROR"
        # 失败调用没有真实渲染结果：不得伪造 prompt_hash
        assert row["prompt_hash"] == ""
        assert "extract-profile" in row["error"] or "PROMPT_NOT_FOUND" in row["output_json"]


async def test_prompt_version_mismatch_fails_closed_and_records_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from app.skills import scenario1

    prompt_dir = _copy_prompts(
        tmp_path / "prompts-mismatch",
        version_override={"extract-profile": "v9.9"},
    )
    monkeypatch.setattr(scenario1, "_PROMPT_LOADER", PromptLoader(prompt_dir))
    settings = _settings(tmp_path)
    eng = ScreeningEngine(settings, provider=MockProvider(), registry=build_registry())
    async with eng:
        res = await eng.start("app-mismatch", JOB, resume_text=PII_RESUME, trace_id="trace-mismatch")
        assert res.status == RunStatus.ERROR.value
        assert "PROMPT_VERSION_MISMATCH" in (res.state.get("error") or "")
        rows = await eng.store.list_step_runs(thread_id=res.thread_id)
        extract_rows = [r for r in rows if r["node"] == "extract_profile"]
        assert len(extract_rows) == 1
        row = extract_rows[0]
        assert "PROMPT_VERSION_MISMATCH" in row["error"]
        output = json.loads(row["output_json"])
        skills = output["skills"]
        assert skills and skills[0]["ok"] is False
        assert skills[0]["error_code"] == "PROMPT_VERSION_MISMATCH"
        # 模板版本不匹配：不得把其他版本的哈希冒充为本次执行哈希
        assert row["prompt_hash"] == ""
        assert "v9.9" in row["error"] and "extract-profile@v0.2" in row["error"]


OLD_STEP_RUNS_DDL = """
CREATE TABLE step_runs (
    step_run_id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL DEFAULT '',
    run_version INTEGER NOT NULL DEFAULT 1 CHECK(run_version >= 1),
    interview_id TEXT NOT NULL DEFAULT '',
    thread_id TEXT NOT NULL DEFAULT '',
    node TEXT NOT NULL CHECK(length(trim(node)) > 0),
    skill TEXT NOT NULL DEFAULT '',
    input_hash TEXT NOT NULL DEFAULT '',
    output_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(output_json)),
    error TEXT NOT NULL DEFAULT '',
    latency_ms REAL NOT NULL DEFAULT 0 CHECK(latency_ms >= 0),
    tokens INTEGER NOT NULL DEFAULT 0 CHECK(tokens >= 0),
    cost REAL NOT NULL DEFAULT 0 CHECK(cost >= 0),
    trace_id TEXT NOT NULL,
    prompt_version TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT 'mock' CHECK(mode IN ('mock', 'real')),
    created_at TEXT NOT NULL
);
"""


async def test_old_db_without_prompt_hash_is_migrated_idempotently(tmp_path: Path):
    """旧库 step_runs 无 prompt_hash 列：初始化幂等补列、旧数据保留、升级后可写可读。"""
    db_path = tmp_path / "legacy.sqlite"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(OLD_STEP_RUNS_DDL)
        conn.execute(
            """
            INSERT INTO step_runs (
                step_run_id, application_id, run_version, thread_id, node, skill,
                input_hash, output_json, error, latency_ms, tokens, cost, trace_id,
                prompt_version, mode, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "legacy-step-1",
                "app-old",
                1,
                "thread-old",
                "extract_profile",
                "extract-profile",
                "abc",
                "{}",
                "",
                1.5,
                10,
                0.0,
                "trace-old",
                "extract-profile@v0.1",
                "mock",
                "2026-01-01T00:00:00Z",
            ),
        )
        conn.commit()
    finally:
        conn.close()

    # 第一次升级：补列 + BUSINESS_SCHEMA 幂等
    sync_conn = init_business_schema_sync(db_path)
    try:
        cols = [row[1] for row in sync_conn.execute("PRAGMA table_info(step_runs)").fetchall()]
        assert "prompt_hash" in cols
        old = sync_conn.execute(
            "SELECT step_run_id, prompt_hash FROM step_runs WHERE step_run_id='legacy-step-1'"
        ).fetchone()
        assert old is not None and old[0] == "legacy-step-1" and old[1] == ""
    finally:
        sync_conn.close()

    # 第二次升级幂等：不报错、数据仍在
    sync_conn2 = init_business_schema_sync(db_path)
    try:
        cols2 = [row[1] for row in sync_conn2.execute("PRAGMA table_info(step_runs)").fetchall()]
        assert cols2.count("prompt_hash") == 1
        count = sync_conn2.execute("SELECT COUNT(*) FROM step_runs").fetchone()[0]
        assert count == 1
    finally:
        sync_conn2.close()

    # BusinessStore.open 路径同样幂等，升级后可写入并读出 prompt_hash
    store = await BusinessStore.open(db_path)
    try:
        await store.record_step_run(
            {
                "step_run_id": "new-step-1",
                "application_id": "app-new",
                "run_version": 1,
                "interview_id": "",
                "thread_id": "thread-new",
                "node": "match_draft",
                "skill": "match-score",
                "input_hash": "def",
                "output_json": json.dumps({"graph_id": "scene1:ScreeningGraph"}),
                "error": "",
                "latency_ms": 2.0,
                "tokens": 5,
                "cost": 0.0,
                "trace_id": "trace-new",
                "prompt_version": "match-score@v0.1",
                "prompt_hash": "a" * 64,
                "mode": "mock",
                "created_at": "2026-01-02T00:00:00Z",
            }
        )
        rows = await store.list_step_runs(thread_id="thread-new")
        assert len(rows) == 1
        assert rows[0]["prompt_hash"] == "a" * 64
        old_rows = await store.list_step_runs(thread_id="thread-old")
        assert len(old_rows) == 1
        assert old_rows[0]["prompt_hash"] == ""
        # 同 step_run_id 重放 upsert 不膨胀
        record = dict(rows[0])
        record["trace_id"] = "trace-new-2"
        await store.record_step_run(record)
        again = await store.list_step_runs(thread_id="thread-new")
        assert len(again) == 1
        assert again[0]["trace_id"] == "trace-new-2"
    finally:
        await store.close()
