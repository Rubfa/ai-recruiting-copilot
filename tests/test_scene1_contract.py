"""Scene1 冻结图契约与运行态边界测试（P0-G3-4 / P0-G3-1 / P0-G3-3）。

断言：
- 12 个主节点 + 4 个辅助节点，名称与冻结契约一致；
- 条件边/自环/终态符合冻结契约（hr_gate 四选项路由、blue_team_reflect 自环 ≤1、
  question_supplement ≤2 轮、rejected_hard_gate/needs_manual_education 终态不进入评分）；
- ScreeningState 冻结字段存在；
- thread_id = screen:{application_id}:v{run_version}；
- 驳回新版本 CAS：同申请并发/重放只产生一个新版本 run 与一条驳回决策；
- 旧版本/终态只读：再 resume 抛 ThreadReadOnlyError（RUN_READ_ONLY）；
- 引擎只使用 ainvoke/astream（源码无 .invoke( 同步调用）。
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from app.core.config import load_config
from app.core.db import BusinessStore, RunVersionConflictError
from app.domain.enums import HRDecision, LLMMode, RerunFrom, RunStatus
from app.domain.models import HRDecisionRecord
from app.engine import (
    SCENE1_AUX_NODES,
    SCENE1_MAIN_NODES,
    SCENE1_NODE_NAMES,
    ScreeningEngine,
    ScreeningState,
    build_screening_graph,
    thread_id_for,
)
from app.engine.graph import EngineDeps
from app.providers.llm import MockProvider
from app.skills import build_registry

pytestmark = [pytest.mark.m0_contract, pytest.mark.integration]

JOB = {
    "job_id": "job-be-01",
    "title": "后端开发工程师",
    "domain": "互联网",
    "must_have": ["Python", "FastAPI", "PostgreSQL", "Redis"],
    "nice_to_have": ["Kafka", "Docker"],
    "years_required": 3,
    "min_degree": "bachelor",
}

RESUME = """张伟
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

PASS = {"decision": "通过", "reason": "证据充分，进入面试"}
REJECT = {"decision": "驳回", "reason": "初评引用存在疑问，请重新评分", "rerun_from": "match_draft"}


async def _builder(tmp_path: Path):
    store = await BusinessStore.open(tmp_path / "contract.sqlite")
    deps = EngineDeps(
        bundle=load_config(),
        provider=MockProvider(),
        registry=build_registry(),
        store=store,
    )
    return store, build_screening_graph(deps)


async def _graph_info(tmp_path: Path) -> tuple[set[str], set[tuple[str, str, bool]]]:
    store, builder = await _builder(tmp_path)
    try:
        graph = builder.compile().get_graph()
        nodes = {n for n in graph.nodes if not n.startswith("__")}
        edges = {(e.source, e.target, bool(e.conditional)) for e in graph.edges}
        return nodes, edges
    finally:
        await store.close()


async def test_scene1_graph_has_12_main_plus_4_aux_nodes(tmp_path: Path) -> None:
    nodes, _ = await _graph_info(tmp_path)
    assert len(SCENE1_MAIN_NODES) == 12
    assert len(SCENE1_AUX_NODES) == 4
    assert len(SCENE1_NODE_NAMES) == 16
    assert set(SCENE1_MAIN_NODES) == {
        "ingest_parse",
        "extract_profile",
        "hard_filter",
        "match_draft",
        "evidence_verify",
        "aggregate_score",
        "blue_team_reflect",
        "hr_gate",
        "question_gen",
        "question_validate",
        "lock_question_set",
        "persist_and_notify",
    }
    assert set(SCENE1_AUX_NODES) == {
        "repair_evidence",
        "question_supplement",
        "rejected_hard_gate",
        "needs_manual_education",
    }
    assert nodes == set(SCENE1_NODE_NAMES)


async def test_scene1_conditional_edges_and_loops(tmp_path: Path) -> None:
    _, edges = await _graph_info(tmp_path)
    expected = {
        ("__start__", "ingest_parse", False),
        # 硬门槛三路终态：不进入 match_draft
        ("hard_filter", "match_draft", True),
        ("hard_filter", "rejected_hard_gate", True),
        ("hard_filter", "needs_manual_education", True),
        ("rejected_hard_gate", "persist_and_notify", False),
        ("needs_manual_education", "persist_and_notify", False),
        # 证据修复回路：repair_evidence ≤ repair_attempts(1)
        ("evidence_verify", "repair_evidence", True),
        ("evidence_verify", "aggregate_score", True),
        ("repair_evidence", "evidence_verify", False),
        # 蓝军自环 ≤1（代码内 reeval_done 门控）
        ("aggregate_score", "blue_team_reflect", False),
        ("blue_team_reflect", "blue_team_reflect", True),
        ("blue_team_reflect", "hr_gate", True),
        # HR 门：待定自环 / 通过出题 / 驳回落新 thread(END) / 淘汰落库
        ("hr_gate", "hr_gate", True),
        ("hr_gate", "question_gen", True),
        ("hr_gate", "persist_and_notify", True),
        ("hr_gate", "__end__", True),
        # 题单校验 / 补题 ≤2 轮 / 锁版
        ("question_gen", "question_validate", False),
        ("question_validate", "lock_question_set", True),
        ("question_validate", "question_supplement", True),
        ("question_validate", "persist_and_notify", True),
        ("question_supplement", "question_gen", False),
        ("lock_question_set", "persist_and_notify", False),
        ("persist_and_notify", "__end__", False),
    }
    missing = expected - edges
    assert not missing, f"缺少冻结契约边: {sorted(missing)}"
    assert len([e for e in edges if e[0] == "hard_filter" and e[2]]) == 3


def test_screening_state_has_frozen_fields() -> None:
    annotations = ScreeningState.__annotations__
    required = {
        "application_id",
        "run_version",
        "thread_id",
        "parent_run_id",
        "rerun_from",
        "job",
        "resume_doc_id",
        "config_snapshot",
        "parsed_text",
        "profile",
        "hard_gate",
        "dimensions",
        "reflection",
        "match_report",
        "hr_decision",
        "question_round",
        "question_set",
        "validation_errors",
        "terminal_payload",
        "status",
        "reject_new_version",
        "reject_new_thread_id",
        "reject_rerun_from",
        "reject_existing",
        "reject_outcome",
    }
    missing = required - set(annotations)
    assert not missing, f"ScreeningState 缺字段: {sorted(missing)}"


def test_thread_ids_for_screen_and_version() -> None:
    assert thread_id_for("app-1") == "screen:app-1:v1"
    assert thread_id_for("app-1", 2) == "screen:app-1:v2"


async def test_reject_cas_is_idempotent_and_creates_only_one_new_version(tmp_path: Path) -> None:
    store = await BusinessStore.open(tmp_path / "cas.sqlite")
    try:
        base = dict(
            application_id="app-cas",
            run_version=1,
            rerun_count=0,
            parent_run_id="",
            decision=HRDecision.REJECT,
            reason="驳回",
            rerun_from=RerunFrom.MATCH_DRAFT,
        )
        r1 = HRDecisionRecord(decision_id="hr:cas:1", **base)
        r2 = HRDecisionRecord(decision_id="hr:cas:2", **base)
        kw: dict[str, Any] = dict(
            new_version=2,
            parent_thread_id="screen:app-cas:v1",
            outbox_event_id="ev:app-cas:v1:r0:rerun:hr:cas:1",
            outbox_payload={"new_run_version": 2},
            final_payload={"decision": "驳回", "new_run_version": 2},
        )
        t1 = await store.transition_reject(record=r1, **kw)
        assert t1["outcome"] == "created"
        assert t1["new_version"] == 2
        assert t1["inserted_decision"] is True
        assert t1["new_thread_id"] == "screen:app-cas:v2"
        # 重放 / 并发另一决策：CAS 失败方幂等返回同一新版本，不产生 v3
        kw2 = {**kw, "outbox_event_id": "ev:app-cas:v1:r0:rerun:hr:cas:2"}
        t2 = await store.transition_reject(record=r2, **kw2)
        assert t2["outcome"] == "existing"
        assert t2["inserted_decision"] is False
        assert t2["new_version"] == 2
        runs = [r for r in await store.list_runs() if r["application_id"] == "app-cas"]
        assert [r["run_version"] for r in runs] == [1, 2]
        assert runs[0]["status"] == "rejected_by_hr"
        assert runs[0]["active_run_version"] == 2
        assert runs[1]["parent_run_id"] == "screen:app-cas:v1"
        assert (await store.list_hr_decisions("app-cas", 1))[0]["decision_id"] == "hr:cas:1"
        # 旧版本已经推进到 v2 后，再针对 v1 用不同决策 CAS 也不会生成 v3
        r3 = HRDecisionRecord(decision_id="hr:cas:3", **base)
        t3 = await store.transition_reject(
            record=r3, **{**kw, "outbox_event_id": "ev:app-cas:v1:r0:rerun:hr:cas:3"}
        )
        assert t3["outcome"] == "existing"
        assert [r["run_version"] for r in [r for r in await store.list_runs() if r["application_id"] == "app-cas"]] == [1, 2]
    finally:
        await store.close()


async def test_reject_cas_conflict_when_parent_thread_mismatch(tmp_path: Path) -> None:
    store = await BusinessStore.open(tmp_path / "cas2.sqlite")
    try:
        rec = HRDecisionRecord(
            decision_id="hr:c1",
            application_id="app-c",
            run_version=1,
            rerun_count=0,
            parent_run_id="",
            decision=HRDecision.REJECT,
            reason="驳回",
            rerun_from=RerunFrom.MATCH_DRAFT,
        )
        kw: dict[str, Any] = dict(
            new_version=2,
            parent_thread_id="screen:app-c:v1",
            outbox_event_id="ev:c1",
            outbox_payload={},
            final_payload={},
        )
        await store.transition_reject(record=rec, **kw)
        other = HRDecisionRecord(
            decision_id="hr:c2",
            application_id="app-c",
            run_version=1,
            rerun_count=0,
            parent_run_id="",
            decision=HRDecision.REJECT,
            reason="驳回",
            rerun_from=RerunFrom.MATCH_DRAFT,
        )
        with pytest.raises(RunVersionConflictError):
            await store.transition_reject(
                record=other, **{**kw, "parent_thread_id": "screen:app-c:OTHER"}
            )
    finally:
        await store.close()


async def test_old_version_and_terminal_runs_are_read_only(tmp_path: Path) -> None:
    from app.core.settings import REPO_ROOT, Settings
    from app.engine.service import ThreadReadOnlyError

    settings = Settings(
        llm_mode=LLMMode.MOCK,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'recruit.sqlite'}",
        checkpoint_db_path=str(tmp_path / "checkpoints.sqlite"),
        sqlite_busy_timeout_ms=5000,
        local_object_dir=str(tmp_path / "objects"),
        redis_url=None,
        config_dir=REPO_ROOT / "config",
    )
    eng = ScreeningEngine(settings, provider=MockProvider(), registry=build_registry())
    async with eng:
        r1 = await eng.start("app-ro", JOB, resume_text=RESUME, resume_doc_id="resume:ro")
        assert r1.interrupted
        r2 = await eng.resume("app-ro", REJECT)
        assert r2.interrupted and r2.state["run_version"] == 2
        # v1 只读
        with pytest.raises(ThreadReadOnlyError) as ei:
            await eng.resume("app-ro", PASS, run_version=1)
        assert ei.value.code == "RUN_READ_ONLY"
        assert ei.value.status == RunStatus.REJECTED_BY_HR.value
        assert "screen:app-ro:v2" in str(ei.value)
        # v2 通过后可恢复性检查：终态 v2 只读
        r3 = await eng.resume("app-ro", PASS, run_version=2)
        assert r3.status == RunStatus.COMPLETED.value
        with pytest.raises(ThreadReadOnlyError) as ei2:
            await eng.resume("app-ro", PASS, run_version=2)
        assert ei2.value.status == RunStatus.COMPLETED.value


def test_engine_service_never_uses_sync_invoke() -> None:
    root = Path(__file__).resolve().parents[1] / "app" / "engine"
    text = (root / "service.py").read_text(encoding="utf-8")
    assert (".ainvoke(" in text) or (".astream(" in text)
    assert ".invoke(" not in text
    assert "AsyncSqliteSaver" in text
    assert "Command(resume=" in text
