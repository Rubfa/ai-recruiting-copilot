"""fresh-eval 修复回归测试（非契约标记）：F-03/F-04/F-05/F-06/F-07/F-08、H1/H2、A5/A7。

说明：
- 这些用例只标 unit / integration，不增加 m0/m1/m2/m3_contract 的 marker 计数；
- 并发 API 级用例见 tests/test_fresh_eval_api_concurrency.py；
- 所有断言均通过公开 API / 引擎 / 纯函数结果验证，不读取外部状态。
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import sqlite3
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.core.db import BusinessStore, QuestionSetImmutableError
from app.core.settings import REPO_ROOT, load_settings
from app.domain.enums import HRDecision, LLMMode, QuestionSetStatus, RunStatus
from app.domain.models import HRDecisionRecord, QuestionSet
from app.engine import ScreeningEngine
from app.engine.graph import _validator_cfg
from app.engine.interview_service import InterviewService, InterviewValidationError
from app.providers.llm import MockProvider
from app.services.validators import validate_question_set
from app.skills import build_registry
from app.skills import scenario1 as s1
from app.skills.base import SkillExecutionError
from tests.conftest import make_golden_questions, make_job, make_question_set
from tests.test_m2_interview_service import ANSWERS, APP_ID, _seed, _settings as _iv_settings

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden" / "jd-ai-agent"
JD_JSON = GOLDEN / "jd.json"


# --------------------------------------------------------------------------- #
# 公共辅助
# --------------------------------------------------------------------------- #
def _api_settings(tmp_path: Path) -> Any:
    base = load_settings()
    return replace(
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


def _sqlite_rows(db_path: Path, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        return list(con.execute(sql, params).fetchall())
    finally:
        con.close()


def _make_job_via_api(client: TestClient) -> str:
    payload = json.loads(JD_JSON.read_text(encoding="utf-8"))
    resp = client.post("/api/jobs", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["data"]["job"]["job_id"]


def _upload_via_api(
    client: TestClient,
    content: bytes,
    filename: str = "resume.txt",
    *,
    job_id: str | None = None,
):
    files = {"file": (filename, content, "text/plain")}
    data = {"job_id": job_id} if job_id else None
    return client.post("/api/resumes", files=files, data=data)


# --------------------------------------------------------------------------- #
# F-06 年限语义绑定（表驱动 + 端到端伪造 quote）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "years,quote,expected",
    [
        (3.0, "2013年本科毕业", False),
        (5.0, "2015年本科毕业", False),
        (3.0, "2013.09-2021.06 本科", False),
        (5.0, "15年经验", False),
        (5.0, "15年工作经验", False),
        (1.0, "10年经验", False),
        (2.0, "2.5年工作经验", False),
        (5.0, "5年工作经验", True),
        (3.0, "3年工作经验", True),
        (2.5, "2.5年工作经验", True),
        (5.0, "约5年开发经验", True),
        (5.0, "2015年毕业，5年经验", True),
        (0.0, "应届生", True),
        (0.0, "2020年本科毕业", False),
        (5.0, "5 年工作经验", True),
        (5.0, "5年以上", True),
        (5.0, "15年以上", False),
        (2.0, "15年及以上工作经验", False),
        # 中文数字口径（一~九十九 + 两）：与阿拉伯数字同等语义边界
        (3.0, "三年工作经验", True),
        (5.0, "五年以上", True),
        (5.0, "五年开发经验", True),
        (15.0, "十五年经验", True),
        (5.0, "十五年经验", False),
        (2.0, "两年经验", True),
        (2.0, "两年工作经验", True),
        (10.0, "十年工作经验", True),
        (11.0, "十一年开发经验", True),
        (20.0, "二十年工作经验", True),
        (25.0, "二十五年工作经验", True),
        (5.0, "二十五年工作经验", False),
        (3.0, "三年本科毕业", False),
        (0.0, "零年工作经验", True),
        (15.0, "十五年及以上工作经验", True),
    ],
)
def test_years_quote_matches_semantics_table(years: float, quote: str, expected: bool) -> None:
    assert s1._years_quote_matches(years, quote) is expected


def test_years_forged_quote_rejected_end_to_end() -> None:
    text = "教育背景\n2013年本科毕业 计算机科学与技术 某大学\n技能\n熟练掌握 Python 与 FastAPI。"
    raw = {
        "name": "候选人",
        "degree_level": "本科",
        "degree_quote": "2013年本科毕业 计算机科学与技术 某大学",
        "major": "计算机科学与技术",
        "major_quote": "2013年本科毕业 计算机科学与技术 某大学",
        "skills": {"hard": ["Python", "FastAPI"], "soft": []},
        "skills_quote": "熟练掌握 Python 与 FastAPI。",
        "years_of_experience": 3.0,
        # LLM 把毕业年份伪造为年限引用
        "years_quote": "2013年本科毕业",
    }
    profile, unverified, rejected = s1._build_verified_profile(raw, text, "doc-years", "mock", [])
    assert profile.years_of_experience is None
    assert "years" in unverified
    assert any(r.get("field") == "years" for r in rejected)


# --------------------------------------------------------------------------- #
# F-08 覆盖度重算 + 伪造 gap 映射 fail-closed
# --------------------------------------------------------------------------- #
def test_validate_question_set_recomputes_gaps_and_rejects_forged_map(bundle) -> None:
    job = make_job()
    questions = make_golden_questions(job)
    # 场景 G1：没有题覆盖 skill:redis，却伪造 coverage_json.gaps 声称已覆盖。
    qs = make_question_set(questions, job, gaps=[])
    qs.coverage_json = {**(qs.coverage_json or {}), "gaps": {"skill:redis": ["q-01"]}}
    res = validate_question_set(qs, job, _validator_cfg(bundle), required_gaps=["skill:redis"])
    assert not res.passed
    assert "高危 gap 未覆盖：['skill:redis']" in res.errors
    assert res.gap_missing == ["skill:redis"]
    assert any("不一致" in e for e in res.errors)

    # 场景 G2：真实由 q-01.target_gaps 覆盖 → 通过。
    covered = make_golden_questions(job)
    covered[0].target_gaps = ["skill:redis"]
    qs_ok = make_question_set(covered, job, gaps=["skill:redis"])
    res_ok = validate_question_set(qs_ok, job, _validator_cfg(bundle), required_gaps=["skill:redis"])
    assert res_ok.passed, res_ok.errors

    # 场景 G3：两个 gap 只覆盖一个 → gap_missing 恰为未覆盖项。
    partial = make_golden_questions(job)
    partial[0].target_gaps = ["g1"]
    qs_partial = make_question_set(partial, job, gaps=["g1"])
    res_partial = validate_question_set(
        qs_partial, job, _validator_cfg(bundle), required_gaps=["g1", "g2"]
    )
    assert not res_partial.passed
    assert res_partial.gap_missing == ["g2"]
    assert "高危 gap 未覆盖：['g2']" in res_partial.errors


def test_question_set_validator_rejects_prior_round_identical_stem(bundle) -> None:
    job = make_job()
    qs = make_question_set(make_golden_questions(job), job)
    res = validate_question_set(
        qs,
        job,
        _validator_cfg(bundle),
        required_gaps=[],
        previous_questions=[qs.questions[0].question],
    )
    assert not res.passed
    assert any("上一轮题单题干完全相同" in e for e in res.errors)


# --------------------------------------------------------------------------- #
# F-05 上传：后缀先于去重、流式限长、无临时物残留、并发同内容不重复
# --------------------------------------------------------------------------- #
@pytest.mark.integration
def test_upload_suffix_checked_before_dedup(tmp_path: Path) -> None:
    application = create_app(_api_settings(tmp_path), provider=MockProvider(), registry=build_registry())
    with TestClient(application) as client:
        job_id = _make_job_via_api(client)
        cv = b"Zhang Wei\nPython FastAPI 5 years experience\n"
        ok = _upload_via_api(client, cv, "cv.txt", job_id=job_id)
        assert ok.status_code == 201, ok.text
        # 相同字节但后缀非法：必须在查重前被 415 拒绝，不能 200 idempotent。
        exe = _upload_via_api(client, cv, "evil.exe", job_id=job_id)
        assert exe.status_code == 415
        assert exe.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"
        new_exe = _upload_via_api(client, b"MZ...other-bytes", "other.exe", job_id=job_id)
        assert new_exe.status_code == 415
        assert new_exe.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"


@pytest.mark.integration
def test_upload_over_limit_streamed_rejects_without_temp_dir(tmp_path: Path, monkeypatch) -> None:
    import app.api.app as api_app

    application = create_app(_api_settings(tmp_path), provider=MockProvider(), registry=build_registry())
    mkdtemp_calls: list[str] = []
    orig_mkdtemp = api_app.tempfile.mkdtemp

    def _spy_mkdtemp(*args, **kwargs):
        mkdtemp_calls.append(str(args) + str(kwargs))
        return orig_mkdtemp(*args, **kwargs)

    monkeypatch.setattr(api_app.tempfile, "mkdtemp", _spy_mkdtemp)
    with TestClient(application) as client:
        job_id = _make_job_via_api(client)
        # 20MB + 1KB 文本：应流式累计后立即 413，不进入临时文件/对象存储/解析。
        oversized = b"a" * (20 * 1024 * 1024 + 1024)
        resp = _upload_via_api(client, oversized, "big.txt", job_id=job_id)
        assert resp.status_code == 413, resp.text
        assert resp.json()["error"]["code"] == "FILE_TOO_LARGE"
        assert mkdtemp_calls == [], "超限请求不应创建临时目录"
        rows = _sqlite_rows(tmp_path / "recruit.sqlite", "SELECT COUNT(*) AS c FROM documents")
        assert rows[0]["c"] == 0
        # 非法 job_id 必须在读文件前 404
        bad_job = _upload_via_api(client, b"abc", "cv.txt", job_id="job-does-not-exist")
        assert bad_job.status_code == 404
        assert bad_job.json()["error"]["code"] == "JOB_NOT_FOUND"


# --------------------------------------------------------------------------- #
# F-03 面试：不带 turn_no 紧邻同文重放 / 非法边界 / 终态与 early_end
# --------------------------------------------------------------------------- #
def _seeded_interview_client(tmp_path: Path) -> tuple[TestClient, MockProvider, Any]:
    asyncio.run(_seed(tmp_path))
    provider = MockProvider()
    settings = _iv_settings(tmp_path)
    application = create_app(settings, provider=provider, registry=build_registry())
    return TestClient(application), provider, application


@pytest.mark.integration
def test_interview_no_turn_no_replay_and_turn_validation(tmp_path: Path) -> None:
    client, provider, application = _seeded_interview_client(tmp_path)
    with client:
        created = client.post(
            "/api/interviews", json={"application_id": APP_ID, "persona_id": "friendly_hr"}
        )
        assert created.status_code == 201, created.text
        iid = created.json()["data"]["interview_id"]

        first = client.post(f"/api/interviews/{iid}/answers", json={"answer": ANSWERS[0]})
        assert first.status_code == 200, first.text
        d1 = first.json()["data"]
        assert d1["turn_no"] == 1
        assert d1.get("already_processed") is False
        calls_after_first = provider.calls
        msg_count_1 = _sqlite_rows(
            tmp_path / "recruit.sqlite",
            "SELECT COUNT(*) AS c FROM interview_messages WHERE interview_id=?",
            (iid,),
        )[0]["c"]

        # B3：不带 turn_no 的紧邻同文重放 → 幂等，不推进、不调 LLM、不重复写消息
        replay = client.post(f"/api/interviews/{iid}/answers", json={"answer": ANSWERS[0]})
        assert replay.status_code == 200, replay.text
        d2 = replay.json()["data"]
        assert d2["turn_no"] == 1
        assert d2.get("already_processed") is True
        assert provider.calls == calls_after_first
        msg_count_2 = _sqlite_rows(
            tmp_path / "recruit.sqlite",
            "SELECT COUNT(*) AS c FROM interview_messages WHERE interview_id=?",
            (iid,),
        )[0]["c"]
        assert msg_count_2 == msg_count_1

        # B4：不同回答正常推进
        nxt = client.post(f"/api/interviews/{iid}/answers", json={"answer": ANSWERS[1]})
        assert nxt.status_code == 200, nxt.text
        d3 = nxt.json()["data"]
        assert d3["turn_no"] == 2
        assert d3.get("already_processed") is False
        assert provider.calls > calls_after_first

        # B1/B5：带 turn_no 重放（旧轮）幂等，LLM 不再调用
        calls_before = provider.calls
        with_no = client.post(
            f"/api/interviews/{iid}/answers", json={"answer": ANSWERS[1], "turn_no": 2}
        )
        assert with_no.status_code == 200, with_no.text
        dw = with_no.json()["data"]
        assert dw["turn_no"] == 2 and dw.get("already_processed") is True
        assert provider.calls == calls_before

        # B5：非法 turn_no → 422 INVALID_TURN_NO（0 / -1 / true / 非整数）
        for bad in (0, -1, True, 1.5, "1"):
            resp = client.post(
                f"/api/interviews/{iid}/answers", json={"answer": ANSWERS[2], "turn_no": bad}
            )
            assert resp.status_code == 422, f"turn_no={bad!r} → {resp.status_code} {resp.text}"
            assert resp.json()["error"]["code"] == "INVALID_TURN_NO"
        # 跳号 → 409 TURN_NO_MISMATCH
        skip = client.post(
            f"/api/interviews/{iid}/answers", json={"answer": ANSWERS[2], "turn_no": 9}
        )
        assert skip.status_code == 409
        assert skip.json()["error"]["code"] == "TURN_NO_MISMATCH"

        # 推进到终态（awaiting_hr），验证终态同内容重放幂等、不同回答 409
        trace = client.get(f"/api/interviews/{iid}")
        assert trace.status_code == 200
        status = trace.json()["data"]["status"]
        last_answer = ANSWERS[1]
        for idx, ans in enumerate(ANSWERS[2:], start=2):
            if status != "in_progress":
                break
            resp = client.post(f"/api/interviews/{iid}/answers", json={"answer": ans})
            assert resp.status_code == 200, resp.text
            last_answer = ans
            status = resp.json()["data"]["status"]
        assert status in {"awaiting_hr", "completed"}
        calls_terminal = provider.calls
        terminal_same = client.post(
            f"/api/interviews/{iid}/answers", json={"answer": last_answer}
        )
        assert terminal_same.status_code == 200, terminal_same.text
        assert terminal_same.json()["data"].get("already_processed") is True
        assert provider.calls == calls_terminal
        terminal_diff = client.post(
            f"/api/interviews/{iid}/answers", json={"answer": "这是一个全新的回答内容"}
        )
        assert terminal_diff.status_code == 409
        assert terminal_diff.json()["error"]["code"].startswith("INTERVIEW_")


@pytest.mark.integration
def test_interview_early_end_repeat_is_idempotent_and_single_llm(tmp_path: Path) -> None:
    client, provider, _ = _seeded_interview_client(tmp_path)
    with client:
        created = client.post(
            "/api/interviews", json={"application_id": APP_ID, "persona_id": "friendly_hr"}
        )
        iid = created.json()["data"]["interview_id"]
        ans = client.post(f"/api/interviews/{iid}/answers", json={"answer": ANSWERS[0]})
        assert ans.status_code == 200
        first = client.post(f"/api/interviews/{iid}/end")
        assert first.status_code == 200, first.text
        calls_after_end = provider.calls
        row1 = _sqlite_rows(
            tmp_path / "recruit.sqlite",
            "SELECT status, turn_count FROM interviews WHERE interview_id=?",
            (iid,),
        )[0]
        # 重复 end：不 500、不双调 LLM、不破坏终态
        second = client.post(f"/api/interviews/{iid}/end")
        assert second.status_code in {200, 409}, second.text
        assert second.status_code != 500
        assert provider.calls == calls_after_end
        row2 = _sqlite_rows(
            tmp_path / "recruit.sqlite",
            "SELECT status, turn_count FROM interviews WHERE interview_id=?",
            (iid,),
        )[0]
        assert row2["status"] == row1["status"]
        assert row2["turn_count"] == row1["turn_count"]


# --------------------------------------------------------------------------- #
# F-04 蓝军复评后第二次蓝军失败：保留 unresolved 事实并四处一致
# --------------------------------------------------------------------------- #
def _registry_fail_second_blue_team() -> Any:
    reg = build_registry()
    spec = reg.get("blue-team-review")
    count = {"n": 0}

    async def handler(payload: dict[str, Any], ctx: Any):
        count["n"] += 1
        if count["n"] >= 2:
            raise SkillExecutionError("LLM_TEST_FAIL", "第二次蓝军复核失败（测试注入）")
        return await spec.handler(payload, ctx)

    reg._skills["blue-team-review"] = dataclasses.replace(spec, handler=handler)
    reg.blue_call_count = count  # 暴露调用计数供断言“不触发第三次蓝军”
    return reg


@pytest.mark.integration
def test_second_blue_team_failure_preserves_unresolved_flags(tmp_path: Path) -> None:
    settings = _api_settings(tmp_path)
    provider = MockProvider()
    registry = _registry_fail_second_blue_team()
    application = create_app(settings, provider=provider, registry=registry)
    resume_text = (
        (GOLDEN / "resumes" / "res-jd-ai-agent-01.md")
        .read_text(encoding="utf-8")
    ) + "\nMOCK_NEG_REFLECT\n"
    with TestClient(application, raise_server_exceptions=False) as client:
        job_id = _make_job_via_api(client)
        up = _upload_via_api(client, resume_text.encode("utf-8"), "res.md", job_id=job_id)
        assert up.status_code == 201, up.text
        doc_id = up.json()["data"]["document"]["doc_id"]
        app_id = "app-blue-fail-2"
        created = client.post(
            "/api/screenings", json={"job_id": job_id, "resume_doc_id": doc_id, "application_id": app_id}
        )
        assert created.status_code == 202, created.text
        got = client.get(f"/api/screenings/{app_id}?run_version=1")
        assert got.status_code == 200, got.text
        data = got.json()["data"]
        flags = data["match_report"]["flags"]
        assert "reflection_unresolved" in flags
        assert any(f.startswith("blue_team_failed:LLM_TEST_FAIL") for f in flags), flags
        # 查看 state 快照细节（reflection 字段）
        snap = client.get(f"/api/screenings/{app_id}")
        assert snap.status_code == 200, snap.text
        snap_data = snap.json()["data"]
        assert snap_data["match_report"]["flags"] == flags

        # 决策通过，落库报告与 API 报告一致
        decided = client.post(
            "/api/decisions",
            json={"application_id": app_id, "decision": "通过", "reason": "复评失败但保留标记"},
        )
        assert decided.status_code == 202, decided.text
        done_view = client.get(f"/api/screenings/{app_id}?run_version=1")
        assert done_view.status_code == 200
        assert done_view.json()["data"]["status"] == "completed"
        report_api = client.get(f"/api/screenings/{app_id}/report")
        assert report_api.status_code == 200, report_api.text
        report = report_api.json()["data"]["report"]
        assert "reflection_unresolved" in report["flags"]
        assert any(f.startswith("blue_team_failed:LLM_TEST_FAIL") for f in report["flags"])
        assert report["reflection"]["triggered"] is True
        assert report["reflection"]["resolved"] is False
        assert report["reflection"]["re_evaluated"] is True
        row = _sqlite_rows(
            tmp_path / "recruit.sqlite",
            "SELECT report_json FROM match_reports WHERE application_id=? AND run_version=1",
            (app_id,),
        )[0]
        stored = json.loads(row["report_json"])
        assert set(report["flags"]) == set(stored["flags"])
        assert "reflection_unresolved" in stored["flags"]
        assert any(f.startswith("blue_team_failed:LLM_TEST_FAIL") for f in stored["flags"])


def test_second_blue_team_failure_engine_state_and_first_failure_legacy(tmp_path: Path) -> None:
    from app.domain.enums import RunStatus
    from app.engine import thread_id_for

    job = {
        "job_id": "job-be-01",
        "title": "后端开发工程师",
        "domain": "互联网",
        "must_have": ["Python", "FastAPI", "PostgreSQL", "Redis"],
        "nice_to_have": ["Kafka", "Docker"],
        "years_required": 3,
        "min_degree": "bachelor",
    }
    resume = (GOLDEN / "resumes" / "res-jd-ai-agent-01.md").read_text(encoding="utf-8")
    from tests.test_graph import RESUME

    pass_decision = {"decision": "通过", "reason": "证据充分"}

    async def run():
        # 第二次蓝军失败
        eng = ScreeningEngine(
            _iv_settings(tmp_path), provider=MockProvider(), registry=_registry_fail_second_blue_team()
        )
        async with eng:
            app_id = "app-blue-2nd"
            r1 = await eng.start(app_id, job, resume_text=RESUME + "\nMOCK_NEG_REFLECT\n", resume_doc_id="resume:b2")
            assert r1.interrupted and r1.status == RunStatus.AWAITING_HR.value
            st = r1.state
            assert st["reflection"]["triggered"] is True
            assert st["reflection"]["resolved"] is False
            assert st["reflection"]["re_evaluated"] is True
            assert st["reflection_unresolved"] is True
            assert "reflection_unresolved" in st["evidence_flags"]
            assert any(f.startswith("blue_team_failed:LLM_TEST_FAIL") for f in st["evidence_flags"])
            assert any(f.startswith("blue_team_failed:LLM_TEST_FAIL") for f in st["match_report"]["flags"])
            # 不触发第三次蓝军：blue-team-review 恰被调用 2 次
            r2 = await eng.resume(app_id, pass_decision)
            assert r2.status == RunStatus.COMPLETED.value
            assert eng.registry.blue_call_count["n"] == 2, "第二次蓝军失败后不得触发第三次蓝军"
            assert eng.provider.calls_by_purpose.get("blue_team_review") == 1

        # 首轮蓝军失败保持旧语义：不触发复评、不标 reflection_unresolved
        reg = build_registry()
        spec = reg.get("blue-team-review")

        first_fail_calls = {"n": 0}

        async def always_fail(payload, ctx):
            first_fail_calls["n"] += 1
            raise SkillExecutionError("LLM_TEST_FAIL", "首轮蓝军失败")

        reg._skills["blue-team-review"] = dataclasses.replace(spec, handler=always_fail)
        (tmp_path / "first").mkdir(parents=True, exist_ok=True)
        eng2 = ScreeningEngine(_iv_settings(tmp_path / "first"), provider=MockProvider(), registry=reg)
        async with eng2:
            r = await eng2.start("app-blue-1st", job, resume_text=RESUME, resume_doc_id="resume:b1")
            assert r.interrupted
            st = r.state
            assert st["reflection"]["triggered"] is False
            assert st["reflection"]["resolved"] is True
            assert st.get("reflection_unresolved") is False
            assert any(f.startswith("blue_team_failed:LLM_TEST_FAIL") for f in st["match_report"]["flags"])
            assert "reflection_unresolved" not in st["match_report"]["flags"]
            assert first_fail_calls["n"] == 1
            await eng2.resume("app-blue-1st", pass_decision)

    asyncio.run(run())


# --------------------------------------------------------------------------- #
# F-07 补题：整份重出 + 携带上一轮题单 + 模板 v0.2
# --------------------------------------------------------------------------- #
def test_supplement_prompt_v02_and_manifest() -> None:
    from app.core.prompts import PromptLoader

    reg = build_registry()
    assert reg.get("supplement-questions").prompt_version == "question-supplement@v0.2"
    loader = PromptLoader(REPO_ROOT / "prompts")
    rendered = loader.render(
        "question-supplement",
        {
            "job": {"title": "后端开发工程师"},
            "rubric_dims": [],
            "min_questions": 10,
            "difficulty_quota": {},
            "must_have": [],
            "required_gaps": [],
            "gap_texts": [],
            "evidence_ids": [],
            "question_round": 1,
            "previous_errors": ["缺覆盖"],
            "reference_hits": [],
            "llm_redacted_text": "简历文本",
            "previous_questions": [
                {"id": "q-01", "question": "上一轮题干示例", "category": "项目", "target_gaps": []}
            ],
        },
    )
    assert rendered.prompt_version == "question-supplement@v0.2"
    # Jinja tojson 会把中文转义成 JSON unicode 序列，按转义形式断言
    assert '"q-01"' in rendered.user
    assert json.dumps("上一轮题干示例")[1:-1] in rendered.user
    raw = (REPO_ROOT / "prompts" / "question-supplement.jinja2").read_text(encoding="utf-8")
    assert "并入或替换" not in raw
    assert "整套题单" in raw or "完整题单" in raw


@pytest.mark.integration
def test_supplement_round_carries_previous_questions_in_graph(tmp_path: Path) -> None:
    from tests.test_graph import JOB, RESUME

    prov = MockProvider()
    eng = ScreeningEngine(_settings_for_engine(tmp_path), provider=prov, registry=build_registry())

    async def run():
        async with eng:
            app_id = "app-qfix-task14"
            r1 = await eng.start(
                app_id, JOB, resume_text=RESUME + "\nMOCK_NEG_QUESTIONS_FIXABLE\n", resume_doc_id="resume:qf"
            )
            assert r1.interrupted
            r2 = await eng.resume(app_id, {"decision": "通过", "reason": "证据充分"})
            assert r2.status == "completed"
            draft_reqs = [req for req in prov.requests if req.purpose == "draft_questions"]
            supp_reqs = [req for req in prov.requests if req.purpose == "supplement_questions"]
            assert len(draft_reqs) == 1 and len(supp_reqs) == 1
            assert "previous_questions" not in (draft_reqs[0].input_data or {})
            supp_input = supp_reqs[0].input_data or {}
            prev = supp_input.get("previous_questions") or []
            assert prev, "补题轮 payload 必须携带上一轮题目"
            assert all(isinstance(p, dict) and p.get("question") for p in prev)
            messages = supp_reqs[0].messages or []
            user_text = "\n".join(str(m.get("content") or "") for m in messages)
            q_snippet = str(prev[0]["question"])[:12]
            assert (
                q_snippet in user_text
                or json.dumps(q_snippet, ensure_ascii=True)[1:-1] in user_text
            ), "补题轮 Prompt 必须包含上一轮题单"
            qs = QuestionSet.model_validate(r2.state["question_set"])
            assert qs.status == QuestionSetStatus.LOCKED
            assert "question-supplement@v0.2" in (qs.prompt_version or "")
            assert qs.version == 2

    asyncio.run(run())


class _EchoStemProvider(MockProvider):
    """补题轮把返回题干的题干替换为上一轮题单题干：验证图节点确实接线跨轮判重。"""

    async def complete(self, request):
        resp = await super().complete(request)
        if request.purpose == "supplement_questions":
            prev = (request.input_data or {}).get("previous_questions") or []
            prev_stems = [
                str(p.get("question") or "")
                for p in prev
                if isinstance(p, dict) and str(p.get("question") or "").strip()
            ]
            data = json.loads(resp.content)
            items = data.get("questions") or []
            if prev_stems:
                for idx, item in enumerate(items):
                    if isinstance(item, dict):
                        # 让每道补题都与上一轮某道题干完全相同（至少覆盖首题）
                        item["question"] = prev_stems[idx % len(prev_stems)]
            resp = replace(resp, content=json.dumps(data, ensure_ascii=False))
        return resp


@pytest.mark.integration
def test_supplement_round_duplicate_stems_blocked_in_graph(tmp_path: Path) -> None:
    """F-07 F3 图级回归：补题轮照抄上一轮题干时校验节点拦截、两轮仍受限、最终不落 locked。"""
    from tests.test_graph import JOB, RESUME

    prov = _EchoStemProvider()
    eng = ScreeningEngine(_settings_for_engine(tmp_path), provider=prov, registry=build_registry())

    async def run():
        async with eng:
            app_id = "app-dup-stems-task14"
            r1 = await eng.start(
                app_id,
                JOB,
                resume_text=RESUME + "\\nMOCK_NEG_QUESTIONS_FIXABLE\\n",
                resume_doc_id="resume:dup",
            )
            assert r1.interrupted
            r2 = await eng.resume(app_id, {"decision": "通过", "reason": "证据充分"})
            # 两轮补题都照抄上一轮题干：耗尽补题轮次后仍不合格，不得 locked/completed
            assert r2.status == RunStatus.UNQUALIFIED.value
            assert not r2.interrupted
            supp_reqs = [req for req in prov.requests if req.purpose == "supplement_questions"]
            assert len(supp_reqs) == 2, "校验失败应继续补题至上限（下一轮仍受跨轮判重约束）"
            for req in supp_reqs:
                assert (req.input_data or {}).get("previous_questions"), "补题轮必须携带上一轮题单"
            st = r2.state
            errors = list(st.get("validation_errors") or []) + list(st.get("previous_errors") or [])
            assert any("上一轮题单题干完全相同" in e for e in errors), errors
            qs_raw = st.get("question_set") or {}
            assert qs_raw.get("status") == QuestionSetStatus.UNQUALIFIED.value
            rows = _sqlite_rows(
                tmp_path / "recruit.sqlite",
                "SELECT status FROM question_sets WHERE application_id=?",
                (app_id,),
            )
            assert [r["status"] for r in rows] == [QuestionSetStatus.UNQUALIFIED.value]
            assert all(r["status"] != QuestionSetStatus.LOCKED.value for r in rows)

    asyncio.run(run())


def test_engine_close_clears_run_guards_without_blocking(tmp_path: Path) -> None:
    """C-02 锁表生命周期：close() 不获取 run_guard 锁、不被持锁协程阻塞，并清空锁表。"""
    eng = ScreeningEngine(_settings_for_engine(tmp_path), provider=MockProvider(), registry=build_registry())

    async def run():
        await eng.open()
        entered = asyncio.Event()
        release = asyncio.Event()

        async def holder():
            async with eng.run_guard("app-guard", 1):
                entered.set()
                await release.wait()

        async def waiter():
            async with eng.run_guard("app-guard", 1):
                return "acquired"

        h = asyncio.create_task(holder())
        await entered.wait()
        w = asyncio.create_task(waiter())
        await asyncio.sleep(0.02)
        assert ("app-guard", 1) in eng._run_guards
        # close() 不得等待持有/等待 run_guard 的协程；直接清空锁表
        await asyncio.wait_for(eng.close(), timeout=1.0)
        assert eng._run_guards == {}
        assert not w.done(), "持锁期间等待者应仍在等待（close 只清表不释放/阻塞）"
        release.set()
        assert await asyncio.wait_for(w, timeout=1.0) == "acquired"
        await asyncio.wait_for(h, timeout=1.0)

    asyncio.run(run())


def _settings_for_engine(tmp_path: Path) -> Any:
    from app.core.settings import Settings

    return Settings(
        llm_mode=LLMMode.MOCK,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'recruit.sqlite'}",
        checkpoint_db_path=str(tmp_path / "checkpoints.sqlite"),
        sqlite_busy_timeout_ms=5000,
        local_object_dir=str(tmp_path / "objects"),
        redis_url=None,
        config_dir=REPO_ROOT / "config",
    )


# --------------------------------------------------------------------------- #
# H1/H2 CLI 跟随 LLM_MODE + step_runs mode 口径一致
# --------------------------------------------------------------------------- #
class _RealStubProvider(MockProvider):
    mode: LLMMode = LLMMode.REAL


@pytest.mark.integration
def test_cli_follows_llm_mode_real_stub_and_mock(tmp_path: Path, monkeypatch, capsys) -> None:
    from app import cli as cli_mod

    # mock：默认环境（测试隔离 LLM_MODE=""）仍走 mock
    code_mock = cli_mod.main(["demo", "--json", "--data-dir", str(tmp_path / "mock-demo")])
    out_mock = json.loads(capsys.readouterr().out)
    assert code_mock == 0 and out_mock["mode"] == "mock"

    # real + 离线桩 provider：不联网，CLI 走 real 分支
    import app.providers.llm as llm_mod

    monkeypatch.setattr(
        llm_mod,
        "create_provider_from_settings",
        lambda settings, bundle=None: _RealStubProvider(),
    )
    code_real = cli_mod.main(["demo", "--json", "--data-dir", str(tmp_path / "real-demo")])
    out_real = json.loads(capsys.readouterr().out)
    assert code_real == 0, out_real
    assert out_real["mode"] == "real"
    assert "mock" not in json.dumps(out_real, ensure_ascii=False)


@pytest.mark.integration
def test_cli_real_without_key_fails_closed(tmp_path: Path, monkeypatch, capsys) -> None:
    from app import cli as cli_mod

    # 真实 create_provider_from_settings：LLM_MODE=real 但无 Key → 非零退出且明确报错
    monkeypatch.setenv("LLM_MODE", "real")
    monkeypatch.setenv("LLM_API_KEY", "")
    code = cli_mod.main(["demo", "--json", "--data-dir", str(tmp_path / "real-nokey")])
    captured = capsys.readouterr()
    assert code != 0
    blob = captured.out + captured.err
    assert "LLM_API_KEY" in blob or "ProviderConfigError" in blob or "real" in blob.lower()


@pytest.mark.integration
def test_step_runs_modes_follow_provider_scene1_and_scene2(tmp_path: Path) -> None:
    from app.engine.interview_service import InterviewService
    from tests.test_m2_interview_service import QS_ID

    async def run():
        # 场景一：real 桩 provider 时所有 step_runs 必须 mode=real（含确定性节点）
        prov = _RealStubProvider()
        eng = ScreeningEngine(_settings_for_engine(tmp_path / "s1"), provider=prov, registry=build_registry())
        async with eng:
            app_id = "app-mode-real"
            await eng.start(
                app_id,
                {
                    "job_id": "job-be-01",
                    "title": "后端开发工程师",
                    "domain": "互联网",
                    "must_have": ["Python", "FastAPI", "PostgreSQL", "Redis"],
                    "nice_to_have": ["Kafka", "Docker"],
                    "years_required": 3,
                    "min_degree": "bachelor",
                },
                resume_text=(GOLDEN / "resumes" / "res-jd-ai-agent-01.md").read_text(encoding="utf-8"),
                resume_doc_id="resume:mode",
            )
            rows = await eng.store.list_step_runs(application_id=app_id)
            assert rows
            modes = {str(r.get("mode")) for r in rows}
            assert modes == {"real"}, [r["node"] + ":" + str(r["mode"]) for r in rows]
            r2 = await eng.resume(app_id, {"decision": "通过", "reason": "通过"})
            assert r2.status == "completed"
            rows2 = await eng.store.list_step_runs(application_id=app_id)
            modes2 = {str(r.get("mode")) for r in rows2}
            assert modes2 == {"real"}, sorted(modes2)

        # 场景二：real 桩 provider 时所有 step_runs 同样无 mock 混入
        p2 = tmp_path / "s2"
        p2.mkdir(parents=True, exist_ok=True)
        s = _iv_settings(p2)
        await _seed(p2)
        svc = InterviewService(
            s, provider=_RealStubProvider(), business_db_path=s.business_db_path,
            checkpoint_db_path=s.checkpoint_db_path,
        )
        await svc.open()
        try:
            iid = "iv-mode-real"
            created = await svc.start(iid, APP_ID, "friendly_hr")
            assert created.interview_id == iid
            res = await svc.submit_answer(iid, ANSWERS[0])
            assert res.turn_no == 1
            messages = await svc.list_messages(iid)
            assert messages
            rows = await svc.store.list_step_runs(thread_id=f"interview:{iid}")
            assert rows, "场景二应写入 step_runs"
            modes = {str(r.get("mode")) for r in rows}
            assert modes == {"real"}, [(r.get("node"), r.get("mode")) for r in rows]
        finally:
            await svc.close()

    asyncio.run(run())


# --------------------------------------------------------------------------- #
# A5 BusinessStore 并发写事务 / 题单幂等与不可变
# --------------------------------------------------------------------------- #
@pytest.mark.integration
def test_store_concurrent_transition_reject_and_save_question_set(tmp_path: Path) -> None:
    async def run():
        store = await BusinessStore.open(tmp_path / "store.sqlite")
        try:
            errors: list[BaseException] = []
            for i in range(20):
                app = f"app-a5-{i}"
                await store.upsert_run(app, 1, status="awaiting_hr", job_id="job-x", resume_doc_id="doc-x")
                record = HRDecisionRecord(
                    decision_id=f"dec-a5-{i}",
                    application_id=app,
                    run_version=1,
                    decision=HRDecision.REJECT,
                    reason="需要重跑",
                )
                qset = {
                    "id": f"qs:{app}:v1",
                    "application_id": app,
                    "version": 1,
                    "status": "locked",
                    "hash": f"h-{i}",
                    "questions": [],
                }

                def _trans():
                    return store.transition_reject(
                        record=record,
                        new_version=2,
                        parent_thread_id=f"screen:{app}:v1",
                        outbox_event_id=f"ev:{app}:v1:rerun",
                        outbox_payload={"from": 1, "to": 2},
                        final_payload={"decision": "驳回"},
                    )

                results = await asyncio.gather(
                    _trans(),
                    _trans(),
                    store.save_question_set(app, 1, qset),
                    store.save_question_set(app, 1, qset),
                    store.save_question_set(app, 1, qset),
                    return_exceptions=True,
                )
                for r in results:
                    if isinstance(r, BaseException):
                        errors.append(r)
                # 两次 transition_reject：一次 created、一次 existing（幂等）
                outcomes = sorted(r["outcome"] for r in results[:2] if isinstance(r, dict))
                assert outcomes == ["created", "existing"], results[:2]
                # locked 后同内容幂等；不同内容必须抛 QuestionSetImmutableError
                same = await store.save_question_set(app, 1, qset)
                assert same is None
                with pytest.raises(QuestionSetImmutableError):
                    await store.save_question_set(
                        app, 1, {**qset, "hash": "different-hash", "status": "locked"}
                    )
            assert not errors, [f"{type(e).__name__}: {e}" for e in errors]
            # 连接仍可继续读写
            await store.upsert_run("app-after", 1, status="pending")
            assert (await store.get_run("app-after", 1))["status"] == "pending"
            rows = await store.list_runs()
            assert len(rows) >= 20
        finally:
            await store.close()

    asyncio.run(run())


# --------------------------------------------------------------------------- #
# A7 未处理异常 500 脱敏
# --------------------------------------------------------------------------- #
@pytest.mark.integration
def test_unexpected_500_is_sanitized_and_logs_trace(tmp_path: Path, monkeypatch, caplog) -> None:
    application = create_app(_api_settings(tmp_path), provider=MockProvider(), registry=build_registry())
    with TestClient(application, raise_server_exceptions=False) as client:
        store = application.state.engine.store

        async def _boom(*args, **kwargs):
            raise RuntimeError(
                "OperationalError: cannot start a transaction within a transaction; "
                "UNIQUE constraint failed: question_sets.id, screening_runs.application_id; "
                "BEGIN IMMEDIATE SELECT INSERT"
            )

        monkeypatch.setattr(store, "list_jobs", _boom, raising=False)
        with caplog.at_level("ERROR"):
            resp = client.get("/api/jobs", headers={"X-Trace-ID": "trace-500-001"})
        assert resp.status_code == 500, resp.text
        body = resp.json()
        assert body["ok"] is False
        assert body["error"]["code"] == "INTERNAL_ERROR"
        message = body["error"]["message"]
        for forbidden in (
            "OperationalError",
            "IntegrityError",
            "sqlite",
            "UNIQUE",
            "question_sets",
            "screening_runs",
            "hr_decisions",
            "SELECT",
            "INSERT",
            "BEGIN IMMEDIATE",
            "cannot start a transaction",
            "constraint failed",
        ):
            assert forbidden not in message, f"500 响应泄露内部信息: {forbidden}"
        assert body["trace_id"] == "trace-500-001"
        assert "trace-500-001" in message
        assert "RuntimeError" in caplog.text
        assert "trace-500-001" in caplog.text
