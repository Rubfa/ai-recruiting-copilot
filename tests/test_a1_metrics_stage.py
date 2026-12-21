"""A1：step_runs skills 明细聚合（旧 run 兼容）与运行中 stage 跟踪测试。"""
from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from app.core.config import load_config
from app.core.stage_tracker import (
    get_stage,
    report_stage,
    reset_stages,
    stage_scope,
)
from app.domain.models import SkillMeta
from app.engine.step_recorder import wrap_node_with_recorder
from app.providers.llm import MockProvider
from app.services.metrics import (
    load_skill_metrics,
    parse_step_skill_entries,
    summarize_skill_metrics,
)
from app.skills.base import (
    SkillContext,
    SkillExecutionError,
    SkillOutcome,
    SkillRegistry,
    SkillSpec,
)

pytestmark = [pytest.mark.m1_contract, pytest.mark.unit, pytest.mark.mock]


def _skill_row(*, application_id: str, node: str, skills: list[dict[str, Any]], run_version: int = 1) -> dict[str, Any]:
    return {
        "application_id": application_id,
        "run_version": run_version,
        "node": node,
        "created_at": "2026-12-21T00:00:00+00:00",
        "output_json": json.dumps({"skills": skills}, ensure_ascii=False),
    }


def test_parse_and_summarize_splits_resume_extract_and_match_score_with_old_run_compat() -> None:
    new_row = _skill_row(
        application_id="app-x",
        node="match_draft",
        skills=[
            {
                "skill": "resume-extract",
                "ok": True,
                "latency_ms": 46679.5,
                "tokens": 23658,
                "prompt_tokens": 20000,
                "completion_tokens": 3658,
                "max_tokens": 8192,
                "finish_reason": "stop",
                "truncated": False,
                "model": "deepseek-flash",
                "prompt_version": "resume-extract@v0.2",
                "prompt_hash": "h-resume",
            },
            {
                "skill": "match-score",
                "ok": True,
                "latency_ms": 13511.2,
                "tokens": 13196,
                "prompt_tokens": 11000,
                "completion_tokens": 2196,
                "max_tokens": 2048,
                "finish_reason": "stop",
                "truncated": False,
                "model": "deepseek-flash",
                "prompt_version": "match-score@v0.2",
                "prompt_hash": "h-match",
            },
        ],
    )
    # 旧 run：只有 match-score 一项，且没有 A1 新增字段
    old_row = _skill_row(
        application_id="app-old",
        node="match_draft",
        skills=[
            {
                "skill": "match-score",
                "ok": True,
                "latency_ms": 1000.0,
                "tokens": 100,
                "model": "legacy-model",
                "prompt_version": "match-score@v0.1",
                "prompt_hash": "h-old",
            }
        ],
    )
    summary = summarize_skill_metrics([new_row, old_row])
    assert summary["entry_count"] == 3
    assert set(summary["by_skill"]) == {"resume-extract", "match-score"}
    resume = summary["by_skill"]["resume-extract"]
    assert resume["calls"] == 1
    assert resume["latency_ms"]["p50"] == 46679.5
    assert resume["tokens"] == 23658
    assert resume["prompt_tokens"] == 20000 and resume["completion_tokens"] == 3658

    match = summary["by_skill"]["match-score"]
    assert match["calls"] == 2
    assert match["latency_ms"]["p50"] == 1000.0
    assert match["latency_ms"]["p95"] == 13511.2
    assert match["usage_known_calls"] == 1
    assert match["prompt_tokens"] == 11000 and match["completion_tokens"] == 2196

    old_entries = [e for e in summary["entries"] if e["application_id"] == "app-old"]
    assert len(old_entries) == 1
    assert old_entries[0]["prompt_tokens"] is None
    assert old_entries[0]["finish_reason"] == ""
    assert old_entries[0]["truncated"] is False
    # 不因缺 resume-extract 报错、不补 0 伪造记录
    assert all(e["skill"] != "resume-extract" for e in old_entries)


def test_parse_step_skill_entries_handles_bad_or_missing_output() -> None:
    assert parse_step_skill_entries({"output_json": "not json"}) == []
    assert parse_step_skill_entries({"output_json": json.dumps({"skills": "bad"})}) == []
    assert parse_step_skill_entries({"output_json": json.dumps({"skills": [{"latency_ms": 1}]})}) == []


def test_load_skill_metrics_readonly_sqlite(tmp_path: Path) -> None:
    db = tmp_path / "metrics.sqlite"
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE step_runs (application_id TEXT, run_version INTEGER, node TEXT, output_json TEXT, created_at TEXT)"
    )
    row = _skill_row(
        application_id="app-db",
        node="match_draft",
        skills=[
            {
                "skill": "resume-extract",
                "ok": True,
                "latency_ms": 100.0,
                "tokens": 10,
                "prompt_tokens": 6,
                "completion_tokens": 4,
                "max_tokens": 8192,
                "finish_reason": "stop",
                "truncated": False,
                "model": "m",
            }
        ],
    )
    con.execute(
        "INSERT INTO step_runs VALUES (?,?,?,?,?)",
        (row["application_id"], row["run_version"], row["node"], row["output_json"], row["created_at"]),
    )
    con.commit()
    con.close()

    result = load_skill_metrics(db, application_id="app-db", run_version=1)
    assert result["rows_scanned"] == 1
    assert result["entry_count"] == 1
    assert result["by_skill"]["resume-extract"]["latency_ms"]["p50"] == 100.0
    assert result["by_skill"]["resume-extract"]["prompt_tokens"] == 6
    assert load_skill_metrics(db, application_id="missing")["entry_count"] == 0


class _FakeStepStore:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    async def record_step_run(self, record: dict[str, Any]) -> None:
        self.records.append(record)


def _stage_spec(handler_name: str, handler) -> SkillSpec:
    return SkillSpec(
        name=handler_name,
        version="1.0.0",
        description="stage test",
        handler=handler,
        input_schema={"type": "object", "properties": {}},
        output_schema={"type": "object", "properties": {}},
        max_tokens=4096,
    )


def test_skill_invoke_reports_running_and_completed_stage() -> None:
    reset_stages()
    observed: dict[str, Any] = {}

    async def handler(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
        observed.update(get_stage("app-stage", 1) or {})
        return SkillOutcome(data={"ok": True}, tokens=3, model="mock")

    registry = SkillRegistry()
    registry.register(_stage_spec("resume-extract", handler))
    ctx = SkillContext(provider=MockProvider(), bundle=load_config(), trace_id="t")

    async def run() -> Any:
        with stage_scope("app-stage", 1):
            return await registry.invoke("resume-extract", {}, ctx)

    res = asyncio.run(run())
    assert res.ok is True
    assert observed.get("stage") == "resume_extract"
    assert observed.get("state") == "running"
    info = get_stage("app-stage", 1, include_history=True)
    assert info is not None
    assert info["stage"] == "resume_extract"
    assert info["state"] == "completed"
    assert [h["phase"] for h in info["history"]] == ["start", "end"]
    # 不在 stage_scope 内调用：no-op，不新建记录
    reset_stages()
    asyncio.run(registry.invoke("resume-extract", {}, ctx))
    assert get_stage("app-stage", 1) is None


def test_skill_failure_updates_stage_to_failed() -> None:
    reset_stages()

    async def failing(payload: dict[str, Any], ctx: SkillContext) -> SkillOutcome:
        raise SkillExecutionError("BOOM", "boom")

    registry = SkillRegistry()
    registry.register(_stage_spec("match-score", failing))
    ctx = SkillContext(provider=MockProvider(), bundle=load_config(), trace_id="t")

    async def run() -> Any:
        with stage_scope("app-fail", 1):
            return await registry.invoke("match-score", {}, ctx)

    res = asyncio.run(run())
    assert res.ok is False
    info = get_stage("app-fail", 1)
    assert info is not None and info["state"] == "failed"
    assert info["stage"] == "match_score"


def test_node_wrapper_reports_stage_on_success_error_interrupt_and_cancel() -> None:
    reset_stages()
    store = _FakeStepStore()
    state = {"application_id": "app-node", "run_version": 1, "thread_id": "screen:app-node:v1"}

    async def ok_node(s: dict[str, Any]) -> dict[str, Any]:
        cur = get_stage("app-node", 1)
        assert cur is not None and cur["stage"] == "ingest" and cur["state"] == "running"
        return {"ok": True}

    wrapped_ok = wrap_node_with_recorder("ingest_parse", ok_node, store=store)
    asyncio.run(_run_in_scope("app-node", 1, wrapped_ok(state)))
    info = get_stage("app-node", 1)
    assert info is not None and info["state"] == "completed" and info["stage"] == "ingest"

    async def boom_node(s: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("boom")

    wrapped_boom = wrap_node_with_recorder("match_draft", boom_node, store=store)
    async def run_boom() -> None:
        with stage_scope("app-node", 1):
            await wrapped_boom(state)

    with pytest.raises(RuntimeError):
        asyncio.run(run_boom())
    info = get_stage("app-node", 1)
    assert info is not None and info["state"] == "failed" and info["stage"] == "match_draft"

    from langgraph.errors import GraphInterrupt

    async def interrupt_node(s: dict[str, Any]) -> dict[str, Any]:
        raise GraphInterrupt("wait-answer")

    wrapped_int = wrap_node_with_recorder("hr_gate", interrupt_node, store=store)
    async def run_int() -> None:
        with stage_scope("app-node", 1):
            await wrapped_int(state)

    with pytest.raises(GraphInterrupt):
        asyncio.run(run_int())
    info = get_stage("app-node", 1)
    assert info is not None and info["state"] == "waiting" and info["stage"] == "hr_gate"

    async def cancel_node(s: dict[str, Any]) -> dict[str, Any]:
        raise asyncio.CancelledError()

    wrapped_cancel = wrap_node_with_recorder("question_gen", cancel_node, store=store)
    async def run_cancel() -> None:
        with stage_scope("app-node", 1):
            await wrapped_cancel(state)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run_cancel())
    info = get_stage("app-node", 1)
    assert info is not None and info["state"] == "cancelled" and info["stage"] == "question_gen"


async def _run_in_scope(app: str, ver: int, coro: Any) -> Any:
    with stage_scope(app, ver):
        return await coro


def test_report_stage_without_scope_is_noop() -> None:
    reset_stages()
    report_stage("ingest", phase="start")
    assert get_stage("anything", 1) is None


def test_stage_name_mappings_cover_a1_acceptance_names() -> None:
    from app.core.stage_tracker import node_stage_name, skill_stage_name

    assert node_stage_name("ingest_parse") == "ingest"
    assert node_stage_name("extract_profile") == "extract"
    assert node_stage_name("repair_evidence") == "repair"
    assert node_stage_name("aggregate_score") == "aggregate"
    assert node_stage_name("blue_team_reflect") == "blue_team"
    assert node_stage_name("hr_gate") == "hr_gate"
    assert node_stage_name("question_gen") == "question_gen"
    assert skill_stage_name("resume-extract") == "resume_extract"
    assert skill_stage_name("match-score") == "match_score"
    assert skill_stage_name("blue-team-review") == "blue_team"
    assert skill_stage_name("question-gen") == "question_gen"
    assert skill_stage_name("extract-profile") == "extract"


def test_api_reads_running_stage_view_and_events_then_returns_404_when_inactive(tmp_path: Path) -> None:
    from dataclasses import replace

    import httpx

    from app.api import create_app
    from app.core.settings import load_settings
    from app.domain.enums import LLMMode
    from app.providers.llm import MockProvider
    from app.skills import build_registry

    reset_stages()
    base = load_settings()
    settings = replace(
        base,
        llm_mode=LLMMode.MOCK,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'stage.sqlite'}",
        checkpoint_db_path=str(tmp_path / "stage_ckpt.sqlite"),
        local_object_dir=str(tmp_path / "objects"),
        redis_url=None,
        minio_endpoint=None,
        minio_access_key=None,
        minio_secret_key=None,
        milvus_uri=None,
    )
    app = create_app(settings, provider=MockProvider(), registry=build_registry())

    async def run() -> None:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                with stage_scope("app-stage-view", 1):
                    report_stage("resume_extract", phase="start")
                    r = await client.get("/api/screenings/app-stage-view?run_version=1")
                    assert r.status_code == 200, r.text
                    data = r.json()["data"]
                    assert data["status"] == "running"
                    assert data["stage"] == "resume_extract"
                    assert data["stage_state"] == "running"
                    ev = await client.get("/api/screenings/app-stage-view/events?run_version=1")
                    assert ev.status_code == 200, ev.text
                    events = ev.json()["data"]["events"]
                    assert any(e.get("type") == "stage" and e.get("stage") == "resume_extract" for e in events)
                    report_stage("resume_extract", phase="error")
                # 失败态不是运行中：没有 snapshot/run 行时仍按 404 返回，不伪造 view
                r2 = await client.get("/api/screenings/app-stage-view?run_version=1")
                assert r2.status_code == 404

    asyncio.run(run())


def test_step_recorder_skill_summary_contains_a1_fields() -> None:
    """SkillMeta 新增字段经 _summarize_skills 进入 step_runs.output_json.skills 白名单。"""
    from app.engine.step_recorder import _summarize_skills

    audit = [
        {
            "skill": "resume-extract",
            "ok": True,
            "error": None,
            "meta": SkillMeta(
                skill="resume-extract",
                skill_version="0.2.0",
                prompt_version="resume-extract@v0.2",
                prompt_hash="h" * 64,
                model="real-model",
                mode="real",
                latency_ms=123.0,
                tokens=50,
                prompt_tokens=30,
                completion_tokens=20,
                max_tokens=8192,
                finish_reason="stop",
                truncated=False,
            ).model_dump(mode="json"),
        }
    ]
    skills = _summarize_skills(audit)
    assert len(skills) == 1
    entry = skills[0]
    assert entry["prompt_tokens"] == 30
    assert entry["completion_tokens"] == 20
    assert entry["max_tokens"] == 8192
    assert entry["finish_reason"] == "stop"
    assert entry["truncated"] is False
    assert entry["tokens"] == 50


def test_step_recorder_failed_skill_keeps_usage_and_truncated_fields() -> None:
    from app.engine.step_recorder import _summarize_skills

    audit = [
        {
            "skill": "resume-extract",
            "ok": False,
            "error": {"code": "LLM_TRUNCATED", "message": "truncated", "retryable": True},
            "meta": SkillMeta(
                skill="resume-extract",
                skill_version="0.2.0",
                prompt_version="resume-extract@v0.2",
                prompt_hash="h" * 64,
                model="deepseek-flash",
                mode="real",
                latency_ms=90000.0,
                tokens=36,
                prompt_tokens=22,
                completion_tokens=14,
                max_tokens=None,
                finish_reason="length",
                truncated=True,
            ).model_dump(mode="json"),
        }
    ]
    entry = _summarize_skills(audit)[0]
    assert entry["ok"] is False
    assert entry["error_code"] == "LLM_TRUNCATED"
    assert entry["tokens"] == 36 and entry["prompt_tokens"] == 22 and entry["completion_tokens"] == 14
    assert entry["max_tokens"] is None
    assert entry["finish_reason"] == "length" and entry["truncated"] is True