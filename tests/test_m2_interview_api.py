"""M2 切片 D：面试 FastAPI 路由、统一 envelope、SSE 事件序列与断线重连（TestClient，MockProvider）。"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.core.personas import persona_prompt_hash
from app.core.settings import load_settings
from app.domain.enums import LLMMode
from app.providers.llm import MockProvider
from app.skills import build_registry
from tests.test_m2_interview_service import ANSWERS, APP_ID, QS_ID, _seed, _settings

pytestmark = [pytest.mark.m2_contract, pytest.mark.integration]


@pytest.fixture
def env(tmp_path):
    import asyncio

    asyncio.run(_seed(tmp_path))
    base = _settings(tmp_path)
    provider = MockProvider()
    application = create_app(base, provider=provider, registry=build_registry())
    with TestClient(application) as client:
        yield client, tmp_path, provider


def _parse_sse(body: str) -> list[dict]:
    """把 SSE 文本解析为事件列表：[{id, event, data}]。"""
    events: list[dict] = []
    cur: dict = {}
    for line in body.splitlines():
        if not line:
            if cur:
                events.append(cur)
                cur = {}
            continue
        if line.startswith("id: "):
            cur["id"] = line[4:]
        elif line.startswith("event: "):
            cur["event"] = line[7:]
        elif line.startswith("data: "):
            try:
                cur["data"] = json.loads(line[6:])
            except ValueError:
                cur["data"] = line[6:]
    if cur:
        events.append(cur)
    return events


def _answer_all(client: TestClient, iid: str, answers: list[str] | None = None) -> list[dict]:
    out: list[dict] = []
    for idx, ans in enumerate(answers or ANSWERS):
        if idx >= 12:
            break
        resp = client.post(
            f"/api/interviews/{iid}/answers",
            json={"answer": ans},
            headers={"X-Trace-ID": f"api-flow-{idx + 1}"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["ok"] is True
        assert body["trace_id"] == f"api-flow-{idx + 1}"
        assert resp.headers.get("X-Trace-ID") == f"api-flow-{idx + 1}"
        out.append(body["data"])
        if body["data"]["status"] == "awaiting_hr":
            break
    return out


def test_interview_api_full_flow_sse_hr_and_report(env):
    client, tmp_path, provider = env
    # --- 创建（未知角色 / 账本校验）---
    resp = client.post(
        "/api/interviews",
        json={"application_id": APP_ID, "persona_id": "robot"},
        headers={"X-Trace-ID": "create-bad"},
    )
    assert 400 <= resp.status_code < 500
    err = resp.json()
    assert err["ok"] is False and err["error"]["code"] == "UNKNOWN_PERSONA"
    assert err["error"]["retryable"] is False
    assert err["trace_id"] == "create-bad" and "data" in err and "meta" in err and "evidence_refs" in err

    resp = client.post(
        "/api/interviews",
        json={"application_id": APP_ID, "persona_id": "friendly_hr"},
        headers={"X-Trace-ID": "create-ok"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert set(body.keys()) >= {"ok", "data", "error", "evidence_refs", "meta", "trace_id"}
    assert body["trace_id"] == "create-ok"
    assert resp.headers.get("X-Trace-ID") == "create-ok"
    data = body["data"]
    iid = data["interview_id"]
    assert data["status"] == "in_progress"
    assert data["interrupt"]["type"] == "await_answer"
    assert data["turn"]["turn_no"] == 0
    # 初始化不调用 LLM；interviews 立即落锁角快照
    assert provider.calls == 0
    con = sqlite3.connect(tmp_path / "recruit.sqlite")
    con.row_factory = sqlite3.Row
    row = con.execute("SELECT * FROM interviews WHERE interview_id=?", (iid,)).fetchone()
    assert row is not None
    assert row["persona_id"] == "friendly_hr"
    assert row["persona_version"] == "1.0.0"
    assert row["persona_locked"] == 1
    assert row["prompt_hash"] == persona_prompt_hash("friendly_hr")
    con.close()

    # HR 决策在终场前被拒
    r = client.post(f"/api/interviews/{iid}/hr-decision", json={"decision": "通过", "reason": "x"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INTERVIEW_AWAITING_HR" or (
        r.status_code == 409 and "HR" in r.json()["error"]["code"]
    )

    # --- 多轮回答（≥6 轮）---
    rounds = _answer_all(client, iid)
    assert len(rounds) >= 6
    last = rounds[-1]
    assert last["status"] == "awaiting_hr"
    assert last["interrupt"]["type"] == "hr_decide"
    assert last["turn"]["action"] == "end_interview"
    assert last["turn_no"] == len(rounds)

    # --- 状态与消息 ---
    v = client.get(f"/api/interviews/{iid}").json()["data"]
    assert v["status"] == "awaiting_hr"
    assert v["turn_no"] == len(rounds)
    assert v["interrupt"]["type"] == "hr_decide"
    msgs = client.get(f"/api/interviews/{iid}/messages").json()["data"]
    assert msgs["count"] if "count" in msgs else True
    assert len(msgs["messages"]) == 2 * len(rounds)
    assert [m["role"] for m in msgs["messages"][:2]] == ["interviewer", "candidate"]

    # --- 终评报告 ---
    rep = client.get(f"/api/interviews/{iid}/report")
    assert rep.status_code == 200
    rdata = rep.json()["data"]
    assert rdata["interview_id"] == iid
    assert rdata["recommendation"] in ("强烈推荐", "推荐", "待定", "不推荐")
    assert rdata["persona_snapshot"]["prompt_hash"] == persona_prompt_hash("friendly_hr")
    assert rdata["report"]["interview_id"] == iid
    assert "unexamined_items" in rdata["report"]
    assert rdata["hr_decision"] is None

    # --- SSE 重放：事件顺序 + 按 turn_no 断线重连不丢不重 ---
    with client.stream("GET", f"/api/interviews/{iid}/events?after_turn_no=0") as sresp:
        assert sresp.status_code == 200
        assert "text/event-stream" in sresp.headers.get("content-type", "")
        body_text = "".join(sresp.iter_text())
    events = _parse_sse(body_text)
    names = [e["event"] for e in events]
    assert names[0] == "snapshot"
    assert names[1] == "turn_start"
    assert "reply_chunk" in names and "turn_complete" in names
    assert "awaiting_hr" in names
    assert names[-1] == "done"
    # 每一轮都出现 turn_start → reply_chunk* → turn_complete
    turn_events: dict[int, list[str]] = {}
    for e in events:
        if e["event"] in ("turn_start", "reply_chunk", "turn_complete"):
            tno = int(e["data"]["turn_no"])
            turn_events.setdefault(tno, []).append(e["event"])
    assert set(turn_events.keys()) == set(range(1, len(rounds) + 1))
    for tno, seq in turn_events.items():
        assert seq[0] == "turn_start" and seq[-1] == "turn_complete"
        assert all(ev == "reply_chunk" for ev in seq[1:-1])
        assert len(seq) >= 3

    # 断线重连：Last-Event-ID 指向第 2 轮某个 reply_chunk → 不再重发该轮更早 chunk
    second_turn_start = next(
        i for i, e in enumerate(events) if e["event"] == "turn_start" and int(e["data"]["turn_no"]) == 2
    )
    chunk_ids = [
        e["id"] for e in events[second_turn_start:] if e["event"] == "reply_chunk"
    ]
    # 找到第 2 轮的归属（后续事件中 turn_no == 2）
    turn2_chunks = [
        e["id"]
        for e in events
        if e["event"] == "reply_chunk" and int(e["data"]["turn_no"]) == 2
    ]
    assert turn2_chunks
    resume_id = turn2_chunks[0]
    with client.stream(
        "GET", f"/api/interviews/{iid}/events", headers={"Last-Event-ID": resume_id}
    ) as sresp:
        body2 = "".join(sresp.iter_text())
    ev2 = _parse_sse(body2)
    assert ev2[0]["event"] == "snapshot"
    chunk_ids2 = [e["id"] for e in ev2 if e["event"] == "reply_chunk"]
    assert resume_id not in chunk_ids2  # 已发送过的不重发
    assert chunk_ids2 == chunk_ids[1:]  # 后续 chunk 不丢
    # 已发送过的 chunk 不再重发（turn_start 可重发用于重同步题目元数据）
    assert all(e["id"] != turn2_chunks[0] for e in ev2)
    assert all(
        int(e["id"].split(".")[1]) > 1
        for e in ev2
        if e["event"] == "reply_chunk" and int(e["data"]["turn_no"]) == 2
    )
    # 重连后最终仍能拿到完成/等待事件与 done
    names2 = [e["event"] for e in ev2]
    assert "awaiting_hr" in names2 and names2[-1] == "done"

    # A2：从第 2 轮 turn_start id 重连时不得用同 id 重发 turn_start，只补该轮后续 chunk
    with client.stream(
        "GET", f"/api/interviews/{iid}/events", headers={"Last-Event-ID": "2.start"}
    ) as sresp:
        body_start = "".join(sresp.iter_text())
    ev_start = _parse_sse(body_start)
    assert all(e["id"] != "2.start" for e in ev_start)
    assert all(
        not (e["event"] == "turn_start" and int(e["data"].get("turn_no", 0)) == 2)
        for e in ev_start
    )
    assert [
        e["id"]
        for e in ev_start
        if e["event"] == "reply_chunk" and int(e["data"].get("turn_no", 0)) == 2
    ] == turn2_chunks

    # 从第 1 轮 complete 重连：跳整轮 1
    with client.stream(
        "GET", f"/api/interviews/{iid}/events", headers={"Last-Event-ID": "1.complete"}
    ) as sresp:
        body3 = "".join(sresp.iter_text())
    ev3 = _parse_sse(body3)
    assert all(int(e["data"]["turn_no"]) != 1 for e in ev3 if "turn_no" in e.get("data", {}))
    assert any(e["event"] == "turn_start" and int(e["data"]["turn_no"]) == 2 for e in ev3)

    # --- HR 三态（P0-M2-28）---
    r_pending = client.post(
        f"/api/interviews/{iid}/hr-decision", json={"decision": "待定", "reason": "再想想"}
    )
    assert r_pending.status_code == 200
    assert r_pending.json()["data"]["status"] == "awaiting_hr"
    assert r_pending.json()["data"]["pending_rounds"] == 1
    assert r_pending.json()["data"]["interrupt"]["type"] == "hr_decide"
    # 淘汰空理由被拒，不结束
    r_bad = client.post(
        f"/api/interviews/{iid}/hr-decision", json={"decision": "淘汰", "reason": "   "}
    )
    assert r_bad.status_code == 422
    assert r_bad.json()["error"]["code"] == "HR_REASON_REQUIRED"
    assert client.get(f"/api/interviews/{iid}").json()["data"]["status"] == "awaiting_hr"
    # 合法终局
    r_final = client.post(
        f"/api/interviews/{iid}/hr-decision",
        json={"decision": "通过", "reason": "综合达标", "operator": "hr-lead"},
        headers={"X-Trace-ID": "hr-final-trace"},
    )
    assert r_final.status_code == 200
    fdata = r_final.json()["data"]
    assert fdata["status"] == "completed"
    assert fdata["turn"]["action"] == "end_interview" or fdata["status"] == "completed"
    assert fdata["hr_decision"]["decision"] == "通过"
    assert fdata["hr_decision"]["final"] is True
    assert r_final.json()["trace_id"] == "hr-final-trace"
    # 终态后再操作 409
    assert client.post(f"/api/interviews/{iid}/answers", json={"answer": "x"}).status_code == 409
    assert client.post(
        f"/api/interviews/{iid}/hr-decision", json={"decision": "通过", "reason": "重复"}
    ).status_code == 409
    # 报告与 DB 一致、decision_feedback 唯一
    rep2 = client.get(f"/api/interviews/{iid}/report").json()["data"]
    assert rep2["hr_decision"] == "通过" and rep2["hr_reason"] == "综合达标"
    assert rep2["hr_operator"] == "hr-lead"
    assert rep2["recommendation"] == rdata["recommendation"]
    con = sqlite3.connect(tmp_path / "recruit.sqlite")
    con.row_factory = sqlite3.Row
    fb = con.execute("SELECT * FROM decision_feedback WHERE decision_id=?", (f"interview:{iid}",)).fetchall()
    assert len(fb) == 1 and fb[0]["decision"] == "通过" and fb[0]["operator"] == "hr-lead"
    # step_runs：trace_id 透传 + output_json 无 PII/回答原文
    rows = con.execute(
        "SELECT node, trace_id, prompt_hash, output_json, error FROM step_runs WHERE interview_id=?",
        (iid,),
    ).fetchall()
    assert rows
    assert any(r["trace_id"] == "api-flow-1" for r in rows)
    assert any(r["trace_id"] == "hr-final-trace" for r in rows)
    assert any(r["node"] == "analyze_answer" and r["prompt_hash"] for r in rows)
    for r in rows:
        assert "13800138000" not in r["output_json"]
        assert ANSWERS[0] not in r["output_json"]
    con.close()

    # 列表
    listed = client.get(f"/api/interviews?application_id={APP_ID}").json()["data"]
    assert listed["count"] == 1
    assert listed["interviews"][0]["interview_id"] == iid


def test_interview_api_validation_and_early_end(tmp_path):
    import asyncio

    asyncio.run(_seed(tmp_path, status="draft"))
    base = _settings(tmp_path)
    application = create_app(base, provider=MockProvider(), registry=build_registry())
    with TestClient(application) as client:
        # 非法负载：缺 application_id
        r = client.post("/api/interviews", json={"persona_id": "friendly_hr"})
        assert r.status_code == 422
        err = r.json()
        assert err["ok"] is False and "error" in err and "trace_id" in err
        assert "retryable" in err["error"]
        # 未锁题单 / 不存在
        r = client.post(
            "/api/interviews", json={"application_id": APP_ID, "persona_id": "friendly_hr"}
        )
        assert r.status_code == 400
        assert r.json()["error"]["code"] == "QUESTION_SET_NOT_LOCKED"
        r = client.post(
            "/api/interviews",
            json={"application_id": APP_ID, "persona_id": "friendly_hr", "question_set_id": "nope"},
        )
        assert r.status_code == 404
        assert r.json()["error"]["code"] == "QUESTION_SET_NOT_FOUND"
        # 不存在会话 404
        r = client.get("/api/interviews/nope")
        assert r.status_code == 404 and r.json()["error"]["code"] == "INTERVIEW_NOT_FOUND"
        r = client.post("/api/interviews/nope/answers", json={"answer": "hi"})
        assert r.status_code == 404
        # 空回答 422
        r = client.post("/api/interviews/nope/answers", json={"answer": ""})
        assert 400 <= r.status_code < 500


def test_interview_api_early_end_and_answer_idempotency(tmp_path):
    import asyncio

    asyncio.run(_seed(tmp_path))
    base = _settings(tmp_path)
    application = create_app(base, provider=MockProvider(), registry=build_registry())
    with TestClient(application) as client:
        r = client.post(
            "/api/interviews",
            json={"application_id": APP_ID, "persona_id": "structured_hiring_manager", "interview_id": "iv-api-early"},
        )
        assert r.status_code == 201, r.text
        r1 = client.post("/api/interviews/iv-api-early/answers", json={"answer": ANSWERS[0], "turn_no": 1})
        assert r1.status_code == 200, r1.text
        # 重复提交同一 turn_no：already_processed 且不重复写消息
        r1b = client.post(
            "/api/interviews/iv-api-early/answers",
            json={"answer": ANSWERS[0], "turn_no": 1},
        )
        assert r1b.status_code == 200
        assert r1b.json()["data"]["already_processed"] is True
        # turn_no 大于期待值：409
        r_bad = client.post("/api/interviews/iv-api-early/answers", json={"answer": ANSWERS[1], "turn_no": 9})
        assert r_bad.status_code == 409
        # 提前结束：仍生成报告并标未覆盖项
        r_end = client.post("/api/interviews/iv-api-early/end")
        assert r_end.status_code == 200, r_end.text
        data = r_end.json()["data"]
        assert data["status"] == "awaiting_hr"
        assert data["interrupt"]["type"] == "hr_decide"
        rep = client.get("/api/interviews/iv-api-early/report").json()["data"]
        assert rep["report"]["interview_id"] == "iv-api-early"
        assert rep["report"]["unexamined_items"]
        assert any("未充分考察" in x for x in rep["report"]["unexamined_items"])


def test_interview_api_early_end_skip_and_real_answer_semantics(env):
    """API 级回归：/end 不把结束提示当答案；真实回答 + early_end 仍评分；空答案入参 422。"""
    client, _, _ = env
    # 1) 答 1 题后 /end：只保留真实回答的 1 条评分，轮次显示 1，结论待定
    iid = "iv-api-end-skip"
    created = client.post(
        "/api/interviews",
        json={"application_id": APP_ID, "persona_id": "structured_hiring_manager", "interview_id": iid},
    )
    assert created.status_code == 201, created.text
    answered = client.post(f"/api/interviews/{iid}/answers", json={"answer": ANSWERS[0]})
    assert answered.status_code == 200, answered.text
    ended = client.post(f"/api/interviews/{iid}/end")
    assert ended.status_code == 200, ended.text
    data = ended.json()["data"]
    assert data["status"] == "awaiting_hr"
    assert data["turn_no"] == 1
    report = client.get(f"/api/interviews/{iid}/report").json()["data"]["report"]
    assert report["recommendation"] == "待定"
    assert report["score_status"] == "early_end"
    assert report["turn_count"] == 1
    assert report["question_scores"]
    assert {int(r.get("turn_no") or 0) for r in report["question_scores"]} == {1}
    assert report["score_coverage"]["sufficient_for_recommendation"] is False
    assert report["score_coverage"]["scored_dimensions"] < report["score_coverage"]["total_dimensions"]

    # 2) /answers 带真实回答 + early_end=True：真实回答仍被评分
    iid2 = "iv-api-real-early"
    created2 = client.post(
        "/api/interviews",
        json={"application_id": APP_ID, "persona_id": "friendly_hr", "interview_id": iid2},
    )
    assert created2.status_code == 201, created2.text
    real_end = client.post(
        f"/api/interviews/{iid2}/answers",
        json={"answer": ANSWERS[1], "early_end": True},
    )
    assert real_end.status_code == 200, real_end.text
    report2 = client.get(f"/api/interviews/{iid2}/report").json()["data"]["report"]
    assert report2["question_scores"]
    assert {int(r.get("turn_no") or 0) for r in report2["question_scores"]} == {1}
    assert report2["score_status"] == "early_end"
    assert report2["recommendation"] == "待定"

    # 3) 空回答 + early_end=True：仍按输入错误 422
    iid3 = "iv-api-empty-early"
    created3 = client.post(
        "/api/interviews",
        json={"application_id": APP_ID, "persona_id": "friendly_hr", "interview_id": iid3},
    )
    assert created3.status_code == 201, created3.text
    bad = client.post(f"/api/interviews/{iid3}/answers", json={"answer": "", "early_end": True})
    assert bad.status_code == 422


def _assert_error_envelope(resp, *, status: int, code: str, trace_id: str | None = None) -> dict:
    """统一错误信封：ok/data/error{code,message,retryable}/evidence_refs/meta/trace_id + X-Trace-ID。"""
    assert resp.status_code == status, resp.text
    body = resp.json()
    assert body["ok"] is False
    assert body["data"] is None
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    assert body["error"]["retryable"] is False
    assert isinstance(body["evidence_refs"], list)
    assert isinstance(body["meta"], dict)
    assert isinstance(body["trace_id"], str) and body["trace_id"]
    assert resp.headers.get("X-Trace-ID") == body["trace_id"]
    if trace_id is not None:
        assert body["trace_id"] == trace_id
    return body


def test_interview_report_status_contract(tmp_path):
    """D-M2-06：不存在 404；报告未生成（in_progress/aborted）409 REPORT_NOT_READY；awaiting_hr/completed 200。"""
    import asyncio

    asyncio.run(_seed(tmp_path))
    base = _settings(tmp_path)
    application = create_app(base, provider=MockProvider(), registry=build_registry())
    with TestClient(application) as client:
        # 1) 面试不存在 → 404 INTERVIEW_NOT_FOUND（统一信封）
        r_missing = client.get(
            "/api/interviews/iv-report-missing/report",
            headers={"X-Trace-ID": "trace-report-404"},
        )
        _assert_error_envelope(
            r_missing, status=404, code="INTERVIEW_NOT_FOUND", trace_id="trace-report-404"
        )

        # 2) 刚创建（in_progress，报告未生成）→ 409 REPORT_NOT_READY
        iid = "iv-api-report"
        r_create = client.post(
            "/api/interviews",
            json={"application_id": APP_ID, "persona_id": "friendly_hr", "interview_id": iid},
        )
        assert r_create.status_code == 201, r_create.text
        assert r_create.json()["data"]["status"] == "in_progress"
        r_early = client.get(
            f"/api/interviews/{iid}/report",
            headers={"X-Trace-ID": "trace-report-inprogress"},
        )
        _assert_error_envelope(
            r_early, status=409, code="REPORT_NOT_READY", trace_id="trace-report-inprogress"
        )

        # 3) 答 1 题后仍 in_progress → 409 REPORT_NOT_READY
        r_ans = client.post(f"/api/interviews/{iid}/answers", json={"answer": ANSWERS[0]})
        assert r_ans.status_code == 200, r_ans.text
        assert r_ans.json()["data"]["status"] == "in_progress"
        r_mid = client.get(f"/api/interviews/{iid}/report")
        _assert_error_envelope(r_mid, status=409, code="REPORT_NOT_READY")

        # 4) 提前结束 → awaiting_hr（报告已生成、未 HR 决策）→ 200，hr_decision=null
        r_end = client.post(f"/api/interviews/{iid}/end")
        assert r_end.status_code == 200, r_end.text
        assert r_end.json()["data"]["status"] == "awaiting_hr"
        r_awaiting = client.get(f"/api/interviews/{iid}/report")
        assert r_awaiting.status_code == 200, r_awaiting.text
        body_wait = r_awaiting.json()
        assert body_wait["ok"] is True and body_wait["error"] is None
        assert body_wait["data"]["interview_id"] == iid
        assert body_wait["data"]["hr_decision"] is None
        assert body_wait["data"]["report"]["interview_id"] == iid
        assert body_wait["data"]["persona_snapshot"]["prompt_hash"] == persona_prompt_hash("friendly_hr")

        # 5) HR 通过 → completed → 200，报告与 HR 决策一致
        r_hr = client.post(
            f"/api/interviews/{iid}/hr-decision",
            json={"decision": "通过", "reason": "综合达标"},
        )
        assert r_hr.status_code == 200, r_hr.text
        assert r_hr.json()["data"]["status"] == "completed"
        r_done = client.get(f"/api/interviews/{iid}/report")
        assert r_done.status_code == 200, r_done.text
        body_done = r_done.json()
        assert body_done["ok"] is True
        assert body_done["data"]["hr_decision"] == "通过"
        assert body_done["data"]["hr_reason"] == "综合达标"
        assert body_done["data"]["report"]["interview_id"] == iid

        # 6) 面试存在但报告缺失（如 aborted 未结束）→ 409 REPORT_NOT_READY
        con = sqlite3.connect(tmp_path / "recruit.sqlite")
        con.execute("DELETE FROM interview_reports WHERE interview_id=?", (iid,))
        con.commit()
        con.close()
        r_aborted = client.get(f"/api/interviews/{iid}/report")
        _assert_error_envelope(r_aborted, status=409, code="REPORT_NOT_READY")
