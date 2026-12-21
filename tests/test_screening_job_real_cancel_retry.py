"""A2 P1 回归：真实 ScreeningEngine + worker 模式下的运行中取消 → 详情/列表一致 → 同 app 重试。

MockProvider 仅用于确定性替代 LLM；取消/恢复/重试走真实 SQLite、真实 LangGraph checkpointer 与真实 API lifespan。
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from app.api import create_app
from app.core.settings import load_settings
from app.domain.enums import LLMMode
from app.providers.llm import MockProvider
from app.skills import build_registry

pytestmark = [pytest.mark.a2_contract, pytest.mark.integration]

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden" / "jd-ai-agent"
JD_JSON = GOLDEN / "jd.json"
RESUME_NAME = "res-jd-ai-agent-01.md"


class _FirstCallBlockingProvider(MockProvider):
    """首次 LLM 调用阻塞在事件上，便于在节点执行中触发协作式取消；放行后恢复普通 Mock。"""

    def __init__(self) -> None:
        super().__init__()
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self._blocked = False
        self._block_enabled = True

    async def complete(self, request):  # noqa: ANN001, ANN201
        if self._block_enabled:
            self._block_enabled = False
            self._blocked = True
            self.entered.set()
            await self.release.wait()
            self._blocked = False
        await asyncio.sleep(0.002)
        return await super().complete(request)


async def _wait_detail(
    client: httpx.AsyncClient,
    app_id: str,
    predicate,
    *,
    timeout: float = 20.0,
) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout
    last_status = None
    last_body = None
    while asyncio.get_running_loop().time() < deadline:
        resp = await client.get(f"/api/screenings/{app_id}?run_version=1")
        last_status = resp.status_code
        last_body = resp.text
        if resp.status_code == 200:
            data = resp.json()["data"]
            if predicate(data):
                return data
        await asyncio.sleep(0.05)
    raise AssertionError(f"等待 GET /api/screenings/{app_id} 状态超时：last_status={last_status} body={last_body}")


async def test_cancel_mid_run_detail_matches_list_and_retry_succeeds_real_engine(tmp_path: Path) -> None:
    db_path = tmp_path / "recruit.sqlite"
    checkpoint_path = tmp_path / "checkpoints.sqlite"
    base = load_settings()
    settings = replace(
        base,
        llm_mode=LLMMode.MOCK,
        database_url=f"sqlite+aiosqlite:///{db_path}",
        checkpoint_db_path=str(checkpoint_path),
        local_object_dir=str(tmp_path / "objects"),
        redis_url=None,
        minio_endpoint=None,
        minio_access_key=None,
        minio_secret_key=None,
        milvus_uri=None,
        screening_jobs_mode="worker",
        screening_worker_count=1,
        screening_job_heartbeat_seconds=5.0,
        screening_job_lease_seconds=15.0,
        screening_graceful_shutdown_seconds=3.0,
    )
    provider = _FirstCallBlockingProvider()
    app = create_app(settings, provider=provider, registry=build_registry())
    app_id = "app-a2-cancel-retry"
    body = {
        "application_id": app_id,
        "job_id": "",
        "resume_doc_id": "",
    }
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            payload = json.loads(JD_JSON.read_text(encoding="utf-8"))
            created_job = await client.post("/api/jobs", json=payload)
            assert created_job.status_code == 201, created_job.text
            job_id = created_job.json()["data"]["job"]["job_id"]
            uploaded = await client.post(
                "/api/resumes",
                files={"file": (RESUME_NAME, (GOLDEN / "resumes" / RESUME_NAME).read_bytes(), "text/markdown")},
                data={"job_id": job_id},
            )
            assert uploaded.status_code in (200, 201), uploaded.text
            doc_id = uploaded.json()["data"]["document"]["doc_id"]
            body["job_id"] = job_id
            body["resume_doc_id"] = doc_id

            # 1) 启动首筛（worker 模式立即 202），等待首个 LLM 调用进入阻塞点
            first = await client.post("/api/screenings", json=body)
            assert first.status_code == 202, first.text
            first_job_id = first.json()["data"]["job_id"]
            await asyncio.wait_for(provider.entered.wait(), timeout=15.0)

            # 运行中详情应可读且不 404
            running = await _wait_detail(client, app_id, lambda d: d.get("status") in ("running", "queued"))
            assert running["status"] == "running"

            # 2) 运行中取消 → cancelling；放行阻塞调用后应在 Skill 边界协作退出为 cancelled
            cancel = await client.post(f"/api/screenings/{app_id}/cancel?run_version=1")
            assert cancel.status_code == 200, cancel.text
            assert cancel.json()["data"]["status"] == "cancelling"
            provider.release.set()

            cancelled = await _wait_detail(client, app_id, lambda d: d.get("status") == "cancelled")
            assert cancelled["status"] == "cancelled"
            assert cancelled["job_status"] == "cancelled"
            assert cancelled["screening_job_id"] == first_job_id
            assert cancelled["job_id"] == first_job_id
            assert cancelled["stage"] == "cancelled"
            assert cancelled["review_stage"] == "preliminary"

            # P1-2：列表与详情对取消态口径一致
            listing = await client.get(f"/api/screenings?application_id={app_id}")
            assert listing.status_code == 200, listing.text
            rows = listing.json()["data"]["screenings"]
            assert len(rows) == 1
            assert rows[0]["status"] == "cancelled"
            assert rows[0]["screening_job_id"] == cancelled["screening_job_id"]
            assert rows[0]["stage"] == "cancelled"
            # 取消后报告接口保持 404（无报告），不 500
            report_after_cancel = await client.get(f"/api/screenings/{app_id}/report?run_version=1")
            assert report_after_cancel.status_code == 404

            # 3) 同 app/version 重试（新 Idempotency-Key）：必须 202 并跑出 awaiting_hr
            retry = await client.post(
                "/api/screenings",
                json=body,
                headers={"Idempotency-Key": "retry-after-cancel-1"},
            )
            assert retry.status_code == 202, retry.text
            retry_data = retry.json()["data"]
            assert retry_data["job_id"] != first_job_id
            assert retry_data["status"] in ("queued", "running", "succeeded")

            final = await _wait_detail(
                client,
                app_id,
                lambda d: d.get("status") in ("awaiting_hr", "rejected_hard_gate", "needs_manual_education"),
                timeout=30.0,
            )
            assert final["status"] == "awaiting_hr", final
            assert final["review_stage"] == "final"
            assert final["screening_job_id"] == retry_data["job_id"]
            report = await client.get(f"/api/screenings/{app_id}/report?run_version=1")
            assert report.status_code == 200, report.text
            assert report.json()["data"]["report"]["total"] is not None

            # 重试成功后再次重复 POST 仍按旧终态冲突语义返回 409 SCREENING_EXISTS
            duplicate = await client.post("/api/screenings", json=body)
            assert duplicate.status_code == 409, duplicate.text
            assert duplicate.json()["error"]["code"] == "SCREENING_EXISTS"

    # 元数据核对：第一次任务保持 cancelled，重试任务 succeeded，且旧 pending 运行行已被清理重建为 awaiting_hr
    con = sqlite3.connect(db_path, timeout=10)
    try:
        con.row_factory = sqlite3.Row
        jobs = {
            str(r["job_id"]): dict(r)
            for r in con.execute("SELECT job_id, status FROM screening_jobs").fetchall()
        }
        assert jobs[first_job_id]["status"] == "cancelled"
        assert jobs[retry_data["job_id"]]["status"] == "succeeded"
        run = con.execute(
            "SELECT status FROM screening_runs WHERE application_id=? AND run_version=1", (app_id,)
        ).fetchone()
        assert run is not None and run["status"] == "awaiting_hr"
        ckpt = sqlite3.connect(checkpoint_path, timeout=10)
        try:
            # 旧线程已重置并重跑，不存在重复 version 冲突的残留写
            n = ckpt.execute("SELECT COUNT(*) FROM checkpoints WHERE thread_id=?", (f"screen:{app_id}:v1",)).fetchone()[0]
            assert n >= 1
        finally:
            ckpt.close()
    finally:
        con.close()