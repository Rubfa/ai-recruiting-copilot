"""fresh-eval 修复回归测试（并发 API 级，非契约标记）：F-01/F-02/F-03/F-05、C-01/C-02/C-05/C-06。

覆盖：
- A1 并发驳回 20 轮：无 500，恰一方生效，DB 版本链/决策/outbox 自洽；
- A2 并发通过 20 轮：无 500，题单恰 1 行 locked，LLM 增量恰 1，终结 outbox 恰 1；
- A3 交叉并发（驳回+通过、通过+待定、同 decision_id 重放）20 轮：无 500/死锁，DB 自洽；
- A4 顺序重复提交/终态后不同决策：409 或幂等 200，不新增行/LLM；
- A6 跨申请并发与同申请长 LLM 期间第二请求等待后幂等/409；
- B8 并发不带 turn_no 同回答只推进一轮，provider 增量恰 1；
- D5 并发同内容上传不重复 documents、不 500。

说明：本文件只标 integration，不增加 m0/m1/m2/m3_contract 的 marker 计数。
并发串行化依赖单进程事件循环内的 asyncio.Lock（engine -> store），多进程部署需数据库事务/CAS。
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.api import create_app
from app.core.settings import load_settings
from app.domain.enums import LLMMode
from app.providers.llm import MockProvider
from app.skills import build_registry
from tests.test_m2_interview_service import APP_ID as IV_APP_ID
from tests.test_m2_interview_service import QS_ID as IV_QS_ID
from tests.test_m2_interview_service import _seed as _seed_interview_db
from tests.test_m2_interview_service import _settings as _iv_settings

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden" / "jd-ai-agent"
JD_JSON = GOLDEN / "jd.json"
RESUME_PATH = GOLDEN / "resumes" / "res-jd-ai-agent-01.md"


# --------------------------------------------------------------------------- #
# 辅助
# --------------------------------------------------------------------------- #
class SlowMockProvider(MockProvider):
    """每次 LLM 调用前让出事件循环：放大并发窗口，便于命中锁/事务竞争。"""

    def __init__(self, delay: float = 0.002) -> None:
        super().__init__()
        self.delay = float(delay)

    async def complete(self, request):  # noqa: ANN001, ANN201
        await asyncio.sleep(self.delay)
        return await super().complete(request)


def _api_settings(tmp_path: Path, db_name: str = "recruit.sqlite") -> Any:
    base = load_settings()
    return replace(
        base,
        llm_mode=LLMMode.MOCK,
        database_url=f"sqlite+aiosqlite:///{tmp_path / db_name}",
        checkpoint_db_path=str(tmp_path / "checkpoints.sqlite"),
        local_object_dir=str(tmp_path / "objects"),
        redis_url=None,
        minio_endpoint=None,
        minio_access_key=None,
        minio_secret_key=None,
        milvus_uri=None,
    )


def _rows(db_path: Path, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    con = sqlite3.connect(db_path, timeout=10.0)
    con.row_factory = sqlite3.Row
    try:
        return list(con.execute(sql, params).fetchall())
    finally:
        con.close()


async def _make_job(client: httpx.AsyncClient) -> str:
    payload = json.loads(JD_JSON.read_text(encoding="utf-8"))
    resp = await client.post("/api/jobs", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["data"]["job"]["job_id"]


async def _upload_resume(client: httpx.AsyncClient, job_id: str, content: bytes | None = None) -> str:
    raw = content if content is not None else RESUME_PATH.read_bytes()
    resp = await client.post(
        "/api/resumes",
        files={"file": ("res-jd-ai-agent-01.md", raw, "text/markdown")},
        data={"job_id": job_id},
    )
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["data"]["document"]["doc_id"]


async def _create_screening(client: httpx.AsyncClient, job_id: str, doc_id: str, app_id: str) -> dict[str, Any]:
    resp = await client.post(
        "/api/screenings",
        json={"application_id": app_id, "job_id": job_id, "resume_doc_id": doc_id},
    )
    assert resp.status_code == 202, resp.text
    got = await client.get(f"/api/screenings/{app_id}?run_version=1")
    assert got.status_code == 200, got.text
    return got.json()["data"]


async def _decide(
    client: httpx.AsyncClient,
    app_id: str,
    decision: str,
    *,
    reason: str = "并发回归测试",
    run_version: int = 1,
    rerun_from: str | None = None,
    decision_id: str | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {
        "application_id": app_id,
        "run_version": run_version,
        "decision": decision,
        "reason": reason,
        "operator": "hr",
    }
    if rerun_from is not None:
        body["rerun_from"] = rerun_from
    if decision_id is not None:
        body["decision_id"] = decision_id
    return await client.post("/api/decisions", json=body)


async def _new_app(tmp_path: Path, provider: MockProvider):
    app = create_app(_api_settings(tmp_path), provider=provider, registry=build_registry())
    return app


# --------------------------------------------------------------------------- #
# A1：并发驳回
# --------------------------------------------------------------------------- #
async def test_a1_concurrent_reject_20_rounds(tmp_path):
    provider = SlowMockProvider()
    app = await _new_app(tmp_path, provider)
    db_path = tmp_path / "recruit.sqlite"
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            job_id = await _make_job(client)
            doc_id = await _upload_resume(client, job_id)
            for i in range(20):
                app_id = f"app-a1-{i:02d}"
                await _create_screening(client, job_id, doc_id, app_id)
                r1, r2 = await asyncio.gather(
                    _decide(client, app_id, "驳回", rerun_from="match_draft"),
                    _decide(client, app_id, "驳回", rerun_from="match_draft"),
                )
                codes = sorted([r1.status_code, r2.status_code])
                assert codes == [202, 409], (codes, r1.text, r2.text)
                for resp in (r1, r2):
                    if resp.status_code == 500:
                        raise AssertionError(resp.text)

                runs = _rows(
                    db_path,
                    "SELECT run_version, status, active_run_version, parent_run_id FROM screening_runs "
                    "WHERE application_id=? ORDER BY run_version",
                    (app_id,),
                )
                assert len(runs) == 2, [dict(r) for r in runs]
                v1, v2 = runs
                assert v1["run_version"] == 1 and v1["status"] == "rejected_by_hr"
                assert v1["active_run_version"] == 2
                assert v2["run_version"] == 2 and v2["status"] == "awaiting_hr"
                assert v2["parent_run_id"] == f"screen:{app_id}:v1"
                decisions = _rows(
                    db_path,
                    "SELECT decision_id FROM hr_decisions WHERE application_id=? AND run_version=1",
                    (app_id,),
                )
                assert len(decisions) == 1
                rerun_ev = _rows(
                    db_path,
                    "SELECT event_id FROM outbox WHERE application_id=? AND event_type='rerun_requested'",
                    (app_id,),
                )
                assert len(rerun_ev) == 1


# --------------------------------------------------------------------------- #
# A2：并发通过
# --------------------------------------------------------------------------- #
async def test_a2_concurrent_approve_20_rounds(tmp_path):
    provider = SlowMockProvider()
    app = await _new_app(tmp_path, provider)
    db_path = tmp_path / "recruit.sqlite"
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            job_id = await _make_job(client)
            doc_id = await _upload_resume(client, job_id)
            for i in range(20):
                app_id = f"app-a2-{i:02d}"
                await _create_screening(client, job_id, doc_id, app_id)
                draft_before = provider.calls_by_purpose.get("draft_questions", 0)
                r1, r2 = await asyncio.gather(
                    _decide(client, app_id, "通过"),
                    _decide(client, app_id, "通过"),
                )
                codes = sorted([r1.status_code, r2.status_code])
                assert codes == [202, 409], (codes, r1.text, r2.text)
                for resp in (r1, r2):
                    assert resp.status_code != 500
                assert provider.calls_by_purpose.get("draft_questions", 0) - draft_before == 1

                qs_rows = _rows(
                    db_path,
                    "SELECT id, status, hash FROM question_sets WHERE application_id=? AND run_version=1",
                    (app_id,),
                )
                assert len(qs_rows) == 1
                assert qs_rows[0]["status"] == "locked"
                assert qs_rows[0]["id"] == f"qs:{app_id}:v1"
                assert qs_rows[0]["hash"]
                run = _rows(
                    db_path,
                    "SELECT status FROM screening_runs WHERE application_id=? AND run_version=1",
                    (app_id,),
                )
                assert len(run) == 1 and run[0]["status"] == "completed"
                final_ev = _rows(
                    db_path,
                    "SELECT event_id FROM outbox WHERE application_id=? AND event_type='final_completed'",
                    (app_id,),
                )
                assert len(final_ev) == 1


# --------------------------------------------------------------------------- #
# A3/A4：交叉并发、同 decision_id 重放、顺序重复/终态不同决策
# --------------------------------------------------------------------------- #
async def test_a3_cross_concurrent_decisions_self_consistent(tmp_path):
    provider = SlowMockProvider()
    app = await _new_app(tmp_path, provider)
    db_path = tmp_path / "recruit.sqlite"
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            job_id = await _make_job(client)
            doc_id = await _upload_resume(client, job_id)

            # 驳回 + 通过 交叉并发
            for i in range(20):
                app_id = f"app-a3-ra-{i:02d}"
                await _create_screening(client, job_id, doc_id, app_id)
                r1, r2 = await asyncio.wait_for(
                    asyncio.gather(
                        _decide(client, app_id, "驳回", rerun_from="match_draft"),
                        _decide(client, app_id, "通过"),
                    ),
                    timeout=15.0,
                )
                assert r1.status_code in (200, 202, 409) and r2.status_code in (200, 202, 409), (r1.text, r2.text)
                assert (r1.status_code in (200, 202)) or (r2.status_code in (200, 202))
                _assert_db_self_consistent(db_path, app_id)

            # 通过 + 待定 交叉并发
            for i in range(20):
                app_id = f"app-a3-ap-{i:02d}"
                await _create_screening(client, job_id, doc_id, app_id)
                r1, r2 = await asyncio.wait_for(
                    asyncio.gather(
                        _decide(client, app_id, "通过"),
                        _decide(client, app_id, "待定", reason="补充材料后再定"),
                    ),
                    timeout=15.0,
                )
                assert r1.status_code in (200, 202, 409) and r2.status_code in (200, 202, 409), (r1.text, r2.text)
                assert r1.status_code != 500 and r2.status_code != 500
                _assert_db_self_consistent(db_path, app_id)

            # 同 decision_id 重放（并发）
            for i in range(20):
                app_id = f"app-a3-replay-{i:02d}"
                await _create_screening(client, job_id, doc_id, app_id)
                did = f"dec-replay-{i:02d}"
                r1, r2 = await asyncio.wait_for(
                    asyncio.gather(
                        _decide(client, app_id, "驳回", rerun_from="match_draft", decision_id=did),
                        _decide(client, app_id, "驳回", rerun_from="match_draft", decision_id=did),
                    ),
                    timeout=15.0,
                )
                codes = sorted([r1.status_code, r2.status_code])
                assert codes == [202, 409], (codes, r1.text, r2.text)
                decisions = _rows(
                    db_path,
                    "SELECT decision_id FROM hr_decisions WHERE decision_id=?",
                    (did,),
                )
                assert len(decisions) == 1
                _assert_db_self_consistent(db_path, app_id)


def _assert_db_self_consistent(db_path: Path, app_id: str) -> None:
    """DB 自洽二选一：completed ↔ locked 题单 + final_completed；rejected ↔ rerun_requested + v2。

    说明：并发通过+待定可能先后都返回 200（待定先挂起、通过后完成），最终状态以 DB 为准。
    """
    runs = _rows(
        db_path,
        "SELECT run_version, status, active_run_version FROM screening_runs WHERE application_id=? ORDER BY run_version",
        (app_id,),
    )
    assert runs, f"{app_id} 无 screening_runs 记录"
    v1 = dict(runs[0])
    locked = _rows(
        db_path,
        "SELECT id FROM question_sets WHERE application_id=? AND run_version=1 AND status='locked'",
        (app_id,),
    )
    final_ev = _rows(
        db_path,
        "SELECT event_id FROM outbox WHERE application_id=? AND event_type='final_completed'",
        (app_id,),
    )
    rerun_ev = _rows(
        db_path,
        "SELECT event_id FROM outbox WHERE application_id=? AND event_type='rerun_requested'",
        (app_id,),
    )
    if v1["status"] == "completed":
        assert len(locked) == 1
        assert len(final_ev) == 1
        assert v1["active_run_version"] == 1
        assert len(rerun_ev) == 0
    elif v1["status"] == "rejected_by_hr":
        assert len(locked) == 0
        assert len(final_ev) == 0
        assert len(rerun_ev) == 1
        assert v1["active_run_version"] == 2
        v2 = [dict(r) for r in runs if r["run_version"] == 2]
        assert len(v2) == 1 and v2[0]["status"] in ("awaiting_hr", "pending")
    elif v1["status"] == "awaiting_hr":
        # 待定挂起：未完成、无终结事件、无题单锁定
        assert len(locked) == 0
        assert len(final_ev) == 0
    else:
        raise AssertionError(f"{app_id} 非预期 v1 状态: {v1['status']}")


async def test_a4_sequential_repeat_and_terminal_conflicts(tmp_path):
    provider = SlowMockProvider(delay=0.0)
    app = await _new_app(tmp_path, provider)
    db_path = tmp_path / "recruit.sqlite"
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            job_id = await _make_job(client)
            doc_id = await _upload_resume(client, job_id)

            # 已通过后重复通过/不同决策均 409，不新增行、不调 LLM
            app_id = "app-a4-approved"
            await _create_screening(client, job_id, doc_id, app_id)
            first = await _decide(client, app_id, "通过")
            assert first.status_code == 202, first.text
            calls_after = provider.calls
            for decision in ("通过", "驳回", "待定", "淘汰"):
                resp = await _decide(
                    client, app_id, decision,
                    rerun_from="match_draft" if decision == "驳回" else None,
                )
                assert resp.status_code == 409, (decision, resp.text)
                assert resp.json()["error"]["code"]
            assert provider.calls == calls_after
            assert len(_rows(db_path, "SELECT id FROM question_sets WHERE application_id=?", (app_id,))) == 1
            assert len(_rows(db_path, "SELECT event_id FROM outbox WHERE application_id=?", (app_id,))) == 1

            # 已驳回后重复驳回/通过均 409，不新增 v2/v3 行、不调 LLM
            app_id2 = "app-a4-rejected"
            await _create_screening(client, job_id, doc_id, app_id2)
            r = await _decide(client, app_id2, "驳回", rerun_from="match_draft")
            assert r.status_code == 202, r.text
            calls_rej = provider.calls
            for decision in ("驳回", "通过", "待定"):
                resp = await _decide(
                    client, app_id2, decision,
                    rerun_from="match_draft" if decision == "驳回" else None,
                )
                assert resp.status_code == 409, (decision, resp.text)
            assert provider.calls == calls_rej
            runs = _rows(db_path, "SELECT run_version FROM screening_runs WHERE application_id=?", (app_id2,))
            assert [int(x["run_version"]) for x in runs] == [1, 2]


# --------------------------------------------------------------------------- #
# A6：跨申请并发 + 同申请长 LLM 期间第二请求等待
# --------------------------------------------------------------------------- #
async def test_a6_cross_application_and_long_llm_wait(tmp_path):
    provider = SlowMockProvider(delay=0.02)
    app = await _new_app(tmp_path, provider)
    db_path = tmp_path / "recruit.sqlite"
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            job_id = await _make_job(client)
            doc_id = await _upload_resume(client, job_id)

            # 跨申请并发：A 驳回 / B 通过 各自生效
            for i in range(5):
                a = f"app-a6-a-{i}"
                b = f"app-a6-b-{i}"
                await _create_screening(client, job_id, doc_id, a)
                await _create_screening(client, job_id, doc_id, b)
                ra, rb = await asyncio.wait_for(
                    asyncio.gather(
                        _decide(client, a, "驳回", rerun_from="match_draft"),
                        _decide(client, b, "通过"),
                    ),
                    timeout=15.0,
                )
                assert ra.status_code == 202, ra.text
                assert rb.status_code == 202, rb.text
                assert _rows(db_path, "SELECT status FROM screening_runs WHERE application_id=? AND run_version=1", (a,))[0]["status"] == "rejected_by_hr"
                assert _rows(db_path, "SELECT status FROM screening_runs WHERE application_id=? AND run_version=1", (b,))[0]["status"] == "completed"

            # 同申请长 LLM 期间第二请求等待后得 409，无 500/死锁
            app_id = "app-a6-long"
            await _create_screening(client, job_id, doc_id, app_id)
            r1, r2 = await asyncio.wait_for(
                asyncio.gather(
                    _decide(client, app_id, "通过"),
                    _decide(client, app_id, "通过"),
                ),
                timeout=15.0,
            )
            assert sorted([r1.status_code, r2.status_code]) == [202, 409], (r1.text, r2.text)


# --------------------------------------------------------------------------- #
# B8：并发不带 turn_no 的同文回答只推进一轮
# --------------------------------------------------------------------------- #
async def test_b8_concurrent_answers_without_turn_no_advance_once(tmp_path):
    await _seed_interview_db(tmp_path)
    settings = _iv_settings(tmp_path)
    provider = SlowMockProvider(delay=0.01)
    app = create_app(settings, provider=provider, registry=build_registry())
    db_path = tmp_path / "recruit.sqlite"
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            created = await client.post(
                "/api/interviews",
                json={
                    "application_id": IV_APP_ID,
                    "persona_id": "friendly_hr",
                    "question_set_id": IV_QS_ID,
                    "interview_id": "iv-b8-concurrent",
                },
            )
            assert created.status_code in (200, 201), created.text
            iid = created.json()["data"]["interview_id"]
            answer = "我有五年 Python 后端开发经验，做过高并发接口优化和慢查询排查。"
            calls_before = provider.calls
            r1, r2 = await asyncio.wait_for(
                asyncio.gather(
                    client.post(f"/api/interviews/{iid}/answers", json={"answer": answer}),
                    client.post(f"/api/interviews/{iid}/answers", json={"answer": answer}),
                ),
                timeout=15.0,
            )
            assert r1.status_code == 200 and r2.status_code == 200, (r1.text, r2.text)
            d1, d2 = r1.json()["data"], r2.json()["data"]
            # 恰一个推进一轮，另一个判为紧邻同文重放
            assert sorted([bool(d1["already_processed"]), bool(d2["already_processed"])]) == [False, True]
            assert d1["turn_no"] == 1 and d2["turn_no"] == 1
            # 恰一个推进轮次 → 单轮分析调用恰 1 次（若重放被误判为新一轮会翻倍）
            new_requests = provider.requests[calls_before:]
            analyze_calls = [r for r in new_requests if r.purpose == "interview_analyze_answer"]
            assert len(analyze_calls) == 1, [r.purpose for r in new_requests]
            # 数据库：1 轮、候选人回答消息只落 1 条
            msgs = _rows(
                db_path,
                "SELECT role, content, turn_no FROM interview_messages WHERE interview_id=? ORDER BY id",
                (iid,),
            )
            candidate_msgs = [m for m in msgs if m["role"] == "candidate" and answer in str(m["content"])]
            assert len(candidate_msgs) == 1, [dict(m) for m in msgs]
            assert int(candidate_msgs[0]["turn_no"]) == 1


# --------------------------------------------------------------------------- #
# D5：并发同内容上传不重复 documents
# --------------------------------------------------------------------------- #
async def test_d5_concurrent_same_content_upload_no_duplicate(tmp_path):
    provider = SlowMockProvider(delay=0.0)
    app = await _new_app(tmp_path, provider)
    db_path = tmp_path / "recruit.sqlite"
    raw = RESUME_PATH.read_bytes()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            job_id = await _make_job(client)
            import hashlib

            sha = hashlib.sha256(raw).hexdigest()
            for _ in range(5):
                r1, r2 = await asyncio.wait_for(
                    asyncio.gather(
                        client.post(
                            "/api/resumes",
                            files={"file": ("resume.txt", raw, "text/plain")},
                            data={"job_id": job_id},
                        ),
                        client.post(
                            "/api/resumes",
                            files={"file": ("resume.txt", raw, "text/plain")},
                            data={"job_id": job_id},
                        ),
                    ),
                    timeout=15.0,
                )
                for r in (r1, r2):
                    assert r.status_code in (200, 201), r.text
                docs = _rows(db_path, "SELECT doc_id FROM documents WHERE sha256=?", (sha,))
                assert len(docs) == 1
