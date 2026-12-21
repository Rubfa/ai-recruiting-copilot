"""M3 候选-2：筛选读模型可见性、待定不写反馈与筛选决策反馈契约测试。

对应裁决 R-M3-01 / R-M3-02：
- 筛选在 hr_gate 挂起后（HR 决策前）即可在 `/api/screenings` 与候选人/报告列表看到
  `awaiting_hr` 行，并带 `filename` / `job_title` / `job_id`；
- 待定不写 `decision_feedback`，仅写 `hr_decisions` 并保持 `awaiting_hr`；
- 通过 / 驳回 / 淘汰各写一行反馈：`decision_id` 与 `hr_decisions` 一致、`operator`
  透传、`config_snapshot_hash` 取冻结配置包哈希、`feedback_id` 确定性派生可幂等重放；
- 硬门槛终态不写反馈、不产生可决策入口的假反馈。
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.core.config import config_snapshot_dict
from app.core.settings import load_settings
from app.domain.enums import LLMMode
from app.providers.llm import MockProvider
from app.skills import build_registry

pytestmark = [pytest.mark.m3_contract, pytest.mark.integration]

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden" / "jd-ai-agent"
JD_JSON = GOLDEN / "jd.json"
FEEDBACK_ID_RE = re.compile(r"^sfb:[0-9a-f]{24}$")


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


@pytest.fixture
def env(tmp_path: Path):
    settings = _settings(tmp_path)
    application = create_app(settings, provider=MockProvider(), registry=build_registry())
    with TestClient(application) as client:
        yield client, tmp_path, settings


def _resume(name: str) -> bytes:
    return (GOLDEN / "resumes" / name).read_bytes()


def _make_job(client: TestClient) -> dict:
    payload = json.loads(JD_JSON.read_text(encoding="utf-8"))
    resp = client.post("/api/jobs", json=payload)
    if resp.status_code == 409:
        # 同一测试内二次建岗（硬门槛场景）复用既有岗位即可。
        got = client.get(f"/api/jobs/{payload['job_id']}")
        assert got.status_code == 200, got.text
        return got.json()["data"]["job"]
    assert resp.status_code == 201, resp.text
    return resp.json()["data"]["job"]


def _prepare_screening(
    client: TestClient, tmp_path: Path, *, app_id: str, resume_name: str = "res-jd-ai-agent-01.md"
):
    """创建岗位、上传简历并启动筛选，返回 (job, 简历 doc_id, 筛选响应 data)。"""
    job = _make_job(client)
    upload = client.post(
        "/api/resumes",
        files={"file": (resume_name, _resume(resume_name), "text/markdown")},
        data={"job_id": job["job_id"]},
    )
    assert upload.status_code == 201, upload.text
    doc_id = upload.json()["data"]["document"]["doc_id"]
    created = client.post(
        "/api/screenings",
        json={"application_id": app_id, "job_id": job["job_id"], "resume_doc_id": doc_id},
    )
    assert created.status_code == 202, created.text
    got = client.get(f"/api/screenings/{app_id}?run_version=1")
    assert got.status_code == 200, got.text
    return job, doc_id, got.json()["data"]


def _db(tmp_path: Path, sql: str, params: tuple = ()) -> list[dict]:
    conn = sqlite3.connect(str(tmp_path / "recruit.sqlite"), timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def _bundle_hash(client: TestClient, settings) -> str:
    """冻结配置包哈希（与报告/题单 config_snapshot_hash 同源）。"""
    bundle = getattr(getattr(client.app.state, "engine", None), "bundle", None)
    assert bundle is not None, "引擎未暴露冻结配置包"
    return config_snapshot_dict(bundle)["bundle_hash"]


def test_awaiting_hr_row_visible_before_hr_decision_and_hold_writes_no_feedback(env):
    client, tmp_path, _settings_obj = env
    app_id = "app-vis-001"
    job, doc_id, screening = _prepare_screening(client, tmp_path, app_id=app_id)
    assert screening["status"] == "awaiting_hr"
    assert screening["interrupted"] is True
    assert (screening["interrupt"] or {}).get("gate") == "hr_gate"

    # R-M3-01：HR 决策前 screening_runs 已有且仅有一行 awaiting_hr，并带岗位/简历关联。
    runs = _db(
        tmp_path,
        "SELECT * FROM screening_runs WHERE application_id = ? ORDER BY run_version",
        (app_id,),
    )
    assert len(runs) == 1
    run = runs[0]
    assert run["run_version"] == 1
    assert run["status"] == "awaiting_hr"
    assert run["job_id"] == job["job_id"]
    assert run["resume_doc_id"] == doc_id
    assert run["active_run_version"] == 1
    assert run["total"] is not None
    assert run["decision_suggestion"]
    assert _db(tmp_path, "SELECT * FROM hr_decisions WHERE application_id = ?", (app_id,)) == []
    assert _db(tmp_path, "SELECT * FROM decision_feedback WHERE application_id = ?", (app_id,)) == []

    # 列表读模型：决策前即可见 + filename/job_title/job_id 全量返回并支持过滤。
    listed = client.get(
        "/api/screenings",
        params={
            "application_id": app_id,
            "job_id": job["job_id"],
            "filename": "res-jd-ai-agent-01.md",
            "job_title": "AI Agent 工程师",
        },
    )
    assert listed.status_code == 200, listed.text
    data = listed.json()["data"]
    assert data["total"] == 1
    row = data["screenings"][0]
    assert row["status"] == "awaiting_hr"
    assert row["run_version"] == 1
    assert row["job_id"] == job["job_id"]
    assert row["job_title"] == "AI Agent 工程师"
    assert row["filename"] == "res-jd-ai-agent-01.md"

    # 重复 POST 仍按 SCREENING_EXISTS 拒绝，且不产生第二行。
    dup = client.post(
        "/api/screenings",
        json={"application_id": app_id, "job_id": job["job_id"], "resume_doc_id": doc_id},
    )
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "SCREENING_EXISTS"
    assert len(_db(tmp_path, "SELECT * FROM screening_runs WHERE application_id = ?", (app_id,))) == 1

    # 待定：保持 awaiting_hr，只写 hr_decisions，不写 decision_feedback。
    hold = client.post(
        "/api/decisions",
        json={
            "application_id": app_id,
            "run_version": 1,
            "decision": "待定",
            "reason": "补充材料后复核",
            "operator": "hr-hold",
        },
    )
    assert hold.status_code == 200, hold.text
    held = hold.json()["data"]
    assert held["status"] == "awaiting_hr" and held["interrupted"] is True
    runs_after_hold = _db(
        tmp_path,
        "SELECT * FROM screening_runs WHERE application_id = ? ORDER BY run_version",
        (app_id,),
    )
    assert len(runs_after_hold) == 1
    assert runs_after_hold[0]["status"] == "awaiting_hr"
    hold_decisions = _db(
        tmp_path,
        "SELECT * FROM hr_decisions WHERE application_id = ? ORDER BY rowid",
        (app_id,),
    )
    assert len(hold_decisions) == 1
    assert hold_decisions[0]["decision"] == "待定"
    assert hold_decisions[0]["operator"] == "hr-hold"
    assert hold_decisions[0]["run_version"] == 1
    assert _db(tmp_path, "SELECT * FROM decision_feedback WHERE application_id = ?", (app_id,)) == []

    # 通过：终局写一行反馈，decision_id 对齐 hr_decisions，operator/config_snapshot_hash 正确。
    passed = client.post(
        "/api/decisions",
        json={
            "application_id": app_id,
            "run_version": 1,
            "decision": "通过",
            "reason": "材料齐全，进入面试",
            "operator": "hr-lead",
        },
    )
    assert passed.status_code == 202, passed.text
    passed_view = client.get(f"/api/screenings/{app_id}?run_version=1")
    assert passed_view.status_code == 200, passed_view.text
    passed_data = passed_view.json()["data"]
    assert passed_data["status"] == "completed"
    assert passed_data["question_set"] is not None and passed_data["question_set"]["count"] >= 10

    run_after_pass = _db(
        tmp_path,
        "SELECT * FROM screening_runs WHERE application_id = ? ORDER BY run_version",
        (app_id,),
    )
    assert len(run_after_pass) == 1
    assert run_after_pass[0]["status"] == "completed"
    assert run_after_pass[0]["job_id"] == job["job_id"]
    assert run_after_pass[0]["resume_doc_id"] == doc_id

    decisions = _db(
        tmp_path,
        "SELECT * FROM hr_decisions WHERE application_id = ? ORDER BY rowid",
        (app_id,),
    )
    assert [d["decision"] for d in decisions] == ["待定", "通过"]
    pass_decision = decisions[-1]
    assert pass_decision["reason"] == "材料齐全，进入面试"
    assert pass_decision["operator"] == "hr-lead"

    feedback = _db(
        tmp_path,
        "SELECT * FROM decision_feedback WHERE application_id = ? ORDER BY run_version",
        (app_id,),
    )
    assert len(feedback) == 1
    fb = feedback[0]
    assert fb["decision"] == "通过"
    assert fb["run_version"] == 1
    assert fb["reason_code"] == "HR_PASS"
    assert fb["reason_text"] == "材料齐全，进入面试"
    assert fb["operator"] == "hr-lead"
    assert fb["decision_id"] == pass_decision["decision_id"]
    assert FEEDBACK_ID_RE.match(fb["feedback_id"])
    assert fb["config_snapshot_hash"] == _bundle_hash(client, _settings_obj)
    assert fb["created_at"]

    # 终局后列表仍可见，且保留 filename/job_title。
    listed_after = client.get("/api/screenings", params={"application_id": app_id})
    assert listed_after.status_code == 200
    after_data = listed_after.json()["data"]
    assert after_data["total"] == 1
    assert after_data["screenings"][0]["status"] == "completed"
    assert after_data["screenings"][0]["filename"] == "res-jd-ai-agent-01.md"
    assert after_data["screenings"][0]["job_title"] == "AI Agent 工程师"


def test_reject_writes_v1_feedback_and_v2_run_remains_visible_then_pass_writes_second(env):
    client, tmp_path, settings = env
    app_id = "app-rej-001"
    job, doc_id, screening = _prepare_screening(client, tmp_path, app_id=app_id)
    assert screening["status"] == "awaiting_hr"
    expected_hash = _bundle_hash(client, settings)

    rejected = client.post(
        "/api/decisions",
        json={
            "application_id": app_id,
            "run_version": 1,
            "decision": "驳回",
            "reason": "证据不足，重跑匹配草稿",
            "rerun_from": "match_draft",
            "operator": "hr-rejector",
        },
    )
    assert rejected.status_code == 202, rejected.text
    v2_view = client.get(f"/api/screenings/{app_id}?run_version=2")
    assert v2_view.status_code == 200, v2_view.text
    v2 = v2_view.json()["data"]
    assert v2["run_version"] == 2
    assert v2["status"] == "awaiting_hr" and v2["interrupted"] is True

    runs = _db(
        tmp_path,
        "SELECT * FROM screening_runs WHERE application_id = ? ORDER BY run_version",
        (app_id,),
    )
    assert [(r["run_version"], r["status"]) for r in runs] == [
        (1, "rejected_by_hr"),
        (2, "awaiting_hr"),
    ]
    assert runs[0]["job_id"] == job["job_id"] and runs[0]["resume_doc_id"] == doc_id
    assert runs[1]["job_id"] == job["job_id"] and runs[1]["resume_doc_id"] == doc_id
    assert runs[1]["active_run_version"] == 2

    # 新版本 v2 在 HR 决策前即可见；v1 只读仍可列出；两行均带 filename/job_title。
    listed = client.get("/api/screenings", params={"application_id": app_id})
    assert listed.status_code == 200, listed.text
    rows = listed.json()["data"]["screenings"]
    assert [(r["run_version"], r["status"]) for r in rows] == [
        (1, "rejected_by_hr"),
        (2, "awaiting_hr"),
    ]
    for row in rows:
        assert row["filename"] == "res-jd-ai-agent-01.md"
        assert row["job_title"] == "AI Agent 工程师"
    assert _db(tmp_path, "SELECT * FROM screening_runs WHERE status = 'awaiting_hr' AND application_id = ?", (app_id,)) != []

    # 驳回只写 v1 一行反馈。
    reject_decisions = _db(
        tmp_path,
        "SELECT * FROM hr_decisions WHERE application_id = ? AND run_version = 1 ORDER BY rowid",
        (app_id,),
    )
    assert len(reject_decisions) == 1
    assert reject_decisions[0]["decision"] == "驳回"
    assert reject_decisions[0]["operator"] == "hr-rejector"
    feedback = _db(
        tmp_path,
        "SELECT * FROM decision_feedback WHERE application_id = ? ORDER BY run_version",
        (app_id,),
    )
    assert len(feedback) == 1
    fb = feedback[0]
    assert fb["decision"] == "驳回"
    assert fb["run_version"] == 1
    assert fb["reason_code"] == "HR_REJECT"
    assert fb["reason_text"] == "证据不足，重跑匹配草稿"
    assert fb["operator"] == "hr-rejector"
    assert fb["decision_id"] == reject_decisions[0]["decision_id"]
    assert fb["config_snapshot_hash"] == expected_hash
    assert FEEDBACK_ID_RE.match(fb["feedback_id"])

    # 旧版本 v1 仍为只读，失败决策不产生新反馈。
    old = client.post(
        "/api/decisions",
        json={
            "application_id": app_id,
            "run_version": 1,
            "decision": "通过",
            "reason": "尝试修改旧版本终态",
        },
    )
    assert old.status_code == 409, old.text
    assert old.json()["error"]["code"] == "RUN_READ_ONLY"
    assert len(_db(tmp_path, "SELECT * FROM decision_feedback WHERE application_id = ?", (app_id,))) == 1

    # v2 通过：写第二行反馈，operator 透传。
    passed = client.post(
        "/api/decisions",
        json={
            "application_id": app_id,
            "run_version": 2,
            "decision": "通过",
            "reason": "新版本复核通过",
            "operator": "hr-approver",
        },
    )
    assert passed.status_code == 202, passed.text
    passed_v2 = client.get(f"/api/screenings/{app_id}?run_version=2")
    assert passed_v2.status_code == 200
    assert passed_v2.json()["data"]["status"] == "completed"
    feedback2 = _db(
        tmp_path,
        "SELECT * FROM decision_feedback WHERE application_id = ? ORDER BY run_version",
        (app_id,),
    )
    assert len(feedback2) == 2
    assert [(f["run_version"], f["decision"], f["reason_code"], f["operator"]) for f in feedback2] == [
        (1, "驳回", "HR_REJECT", "hr-rejector"),
        (2, "通过", "HR_PASS", "hr-approver"),
    ]
    pass_decisions = _db(
        tmp_path,
        "SELECT * FROM hr_decisions WHERE application_id = ? AND run_version = 2 ORDER BY rowid",
        (app_id,),
    )
    assert len(pass_decisions) == 1
    assert feedback2[1]["decision_id"] == pass_decisions[0]["decision_id"]
    assert feedback2[1]["reason_text"] == "新版本复核通过"
    assert feedback2[1]["config_snapshot_hash"] == expected_hash
    assert feedback2[0]["feedback_id"] != feedback2[1]["feedback_id"]

    # 终局后重复决策被拒，不新增反馈行。
    replay = client.post(
        "/api/decisions",
        json={
            "application_id": app_id,
            "run_version": 2,
            "decision": "通过",
            "reason": "重复提交不应新增",
            "operator": "hr-approver",
        },
    )
    assert replay.status_code == 409, replay.text
    assert len(_db(tmp_path, "SELECT * FROM decision_feedback WHERE application_id = ?", (app_id,))) == 2


def test_eliminate_writes_feedback_and_hard_gate_writes_none(env):
    client, tmp_path, settings = env
    app_id = "app-elim-001"
    job, doc_id, screening = _prepare_screening(
        client, tmp_path, app_id=app_id, resume_name="res-jd-ai-agent-05.md"
    )
    assert screening["status"] == "awaiting_hr"
    expected_hash = _bundle_hash(client, settings)

    eliminated = client.post(
        "/api/decisions",
        json={
            "application_id": app_id,
            "run_version": 1,
            "decision": "淘汰",
            "reason": "核心技能与岗位要求差距明显",
            "operator": "hr-elim",
        },
    )
    assert eliminated.status_code == 200, eliminated.text
    elim_data = eliminated.json()["data"]
    assert elim_data["status"] == "rejected_by_hr"

    elim_runs = _db(
        tmp_path,
        "SELECT * FROM screening_runs WHERE application_id = ? ORDER BY run_version",
        (app_id,),
    )
    assert len(elim_runs) == 1
    assert elim_runs[0]["status"] == "rejected_by_hr"
    assert elim_runs[0]["job_id"] == job["job_id"]
    assert elim_runs[0]["resume_doc_id"] == doc_id
    elim_decisions = _db(
        tmp_path,
        "SELECT * FROM hr_decisions WHERE application_id = ? ORDER BY rowid",
        (app_id,),
    )
    assert len(elim_decisions) == 1
    assert elim_decisions[0]["decision"] == "淘汰"
    assert elim_decisions[0]["operator"] == "hr-elim"
    elim_feedback = _db(
        tmp_path,
        "SELECT * FROM decision_feedback WHERE application_id = ?",
        (app_id,),
    )
    assert len(elim_feedback) == 1
    fb = elim_feedback[0]
    assert fb["decision"] == "淘汰"
    assert fb["run_version"] == 1
    assert fb["reason_code"] == "HR_ELIMINATE"
    assert fb["reason_text"] == "核心技能与岗位要求差距明显"
    assert fb["operator"] == "hr-elim"
    assert fb["decision_id"] == elim_decisions[0]["decision_id"]
    assert fb["config_snapshot_hash"] == expected_hash
    assert FEEDBACK_ID_RE.match(fb["feedback_id"])

    # 硬门槛终态：不产生任何决策反馈，尝试决策仍被 409 拦截。
    hard_id = "app-hard-002"
    _job_hard, _doc_hard, hard_screening = _prepare_screening(
        client, tmp_path, app_id=hard_id, resume_name="res-jd-ai-agent-09.md"
    )
    assert hard_screening["status"] == "rejected_hard_gate"
    hard_runs = _db(
        tmp_path,
        "SELECT * FROM screening_runs WHERE application_id = ? ORDER BY run_version",
        (hard_id,),
    )
    assert len(hard_runs) == 1
    assert hard_runs[0]["status"] == "rejected_hard_gate"
    assert _db(
        tmp_path, "SELECT * FROM decision_feedback WHERE application_id = ?", (hard_id,)
    ) == []
    assert _db(tmp_path, "SELECT * FROM hr_decisions WHERE application_id = ?", (hard_id,)) == []

    denied = client.post(
        "/api/decisions",
        json={
            "application_id": hard_id,
            "run_version": 1,
            "decision": "通过",
            "reason": "硬门槛尝试恢复",
            "operator": "hr-attempt",
        },
    )
    assert denied.status_code == 409, denied.text
    assert denied.json()["error"]["code"] == "SCREENING_NOT_ACTIONABLE"
    assert _db(
        tmp_path, "SELECT * FROM decision_feedback WHERE application_id = ?", (hard_id,)
    ) == []
    assert _db(tmp_path, "SELECT * FROM hr_decisions WHERE application_id = ?", (hard_id,)) == []
