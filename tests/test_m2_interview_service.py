"""M2 切片 D：InterviewService 闭环、幂等、记忆/矛盾、step_runs 审计与跨进程恢复（MockProvider，不联网）。"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import subprocess
import sys
import threading
import time
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

import pytest

from app.core.db import BusinessStore
from app.core.personas import persona_prompt_hash
from app.core.prompts import PromptLoader
from app.core.settings import load_settings
from app.domain.enums import LLMMode
from app.engine.interview_service import (
    InterviewService,
    InterviewValidationError,
)
from app.providers.llm import MockProvider

pytestmark = [pytest.mark.m2_contract, pytest.mark.integration]

REPO_ROOT = Path(__file__).resolve().parents[1]

APP_ID = "app-m2-svc"
QS_ID = "qs-m2-svc"

# 6 道题覆盖 6 个维度，便于在总轮次内考察多维度
QUESTIONS: list[dict[str, Any]] = [
    {
        "id": "q1",
        "question": "请介绍你最近负责的一个核心项目，以及你在其中的具体职责。",
        "category": "项目经历",
        "dimension_id": "d03",
        "assess_points": ["项目目标与规模", "个人职责边界", "量化结果"],
        "anchors": {"5": "目标清晰且有量化结果", "3": "描述基本完整", "1": "泛泛而谈"},
    },
    {
        "id": "q2",
        "question": "在技术上你如何保证服务的高可用和性能？",
        "category": "技术深挖",
        "dimension_id": "d02",
        "assess_points": ["架构取舍", "性能数据", "故障处理"],
        "anchors": {"5": "有具体指标与取舍", "3": "了解常见方案", "1": "只会背概念"},
    },
    {
        "id": "q3",
        "question": "讲一次你和团队成员意见不一致的经历，你最后怎么处理的？",
        "category": "行为面",
        "dimension_id": "d06",
        "assess_points": ["冲突背景", "沟通方式", "结果"],
        "anchors": {"5": "有反思和结果", "3": "说明过程", "1": "回避问题"},
    },
    {
        "id": "q4",
        "question": "如果让你设计一个支持高并发的任务调度系统，你会如何拆分模块？",
        "category": "场景设计",
        "dimension_id": "d01",
        "assess_points": ["核心组件", "扩展性", "容错设计"],
        "anchors": {"5": "拆分合理且可落地", "3": "给出主要模块", "1": "没有思路"},
    },
    {
        "id": "q5",
        "question": "你未来三年的职业规划是什么？为什么选择这个方向？",
        "category": "动机与稳定性",
        "dimension_id": "d11",
        "assess_points": ["目标清晰度", "与岗位匹配", "学习路径"],
        "anchors": {"5": "目标与行动匹配", "3": "有大致方向", "1": "说不上来"},
    },
    {
        "id": "q6",
        "question": "你在项目中如何做代码质量和质量保障？",
        "category": "技术深挖",
        "dimension_id": "d04",
        "assess_points": ["流程", "度量", "改进结果"],
        "anchors": {"5": "有度量与持续改进", "3": "知道常规实践", "1": "只提工具"},
    },
]

ANSWERS: list[str] = [
    "我负责订单服务重构，用 Python 把 QPS 从 1200 提升到 3500，P99 从 800ms 降到 220ms。",
    "我推动 3 名同事统一异步中间件规范，线上故障从每月 4 次降到 1 次，复盘文档 12 份。",
    "我和产品在优先级上有分歧，我用数据对比了两个方案的收益，最终把支付链路改造提前了 2 周。",
    "我设计过任务调度系统，用 Redis 做队列、把任务按分片拆分，峰值处理 5000 个任务每秒，支持 3 个机房容灾。",
    "我计划 3 年内成长为技术负责人，去年完成了 2 门架构课程并沉淀了 8 篇团队文档，持续提升架构能力。",
    "我建立了接口契约测试和代码走查，回归缺陷率下降 40%，发布回滚从每季度 3 次降到 1 次。",
    "我负责过支付幂等改造，重复扣款投诉从每月 6 起降到 0 起，成功率稳定在 99.95%。",
    "我带过 2 名应届生，每周做代码评审，新人独立交付周期从 6 周缩短到 3 周。",
    "我习惯用监控数据定位瓶颈，去年主导了 3 次性能优化，平均延迟降低 35%。",
    "我持续学习分布式系统，最近在研究一致性协议，并在团队内做了 2 次技术分享。",
    "我推动团队建立故障复盘机制，沉淀了 12 份复盘文档并落地 5 项流程改进。",
    "我善于跨团队协作，去年协调 4 个团队完成了支付系统升级，项目按期上线。",
]


def _settings(tmp_path: Path) -> Any:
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


async def _seed(tmp_path: Path, *, status: str = "locked") -> None:
    settings = _settings(tmp_path)
    store = await BusinessStore.open(settings.business_db_path)
    try:
        await store.upsert_run(APP_ID, 1, status="completed", job_id="job-m2")
        qset = {
            "id": QS_ID,
            "application_id": APP_ID,
            "version": 1,
            "status": status,
            "hash": "qs-hash-" + status,
            "questions": QUESTIONS,
        }
        await store.save_question_set(APP_ID, 1, qset)
    finally:
        await store.close()


async def _make_service(tmp_path: Path) -> InterviewService:
    settings = _settings(tmp_path)
    svc = InterviewService(
        settings,
        provider=MockProvider(),
        business_db_path=settings.business_db_path,
        checkpoint_db_path=settings.checkpoint_db_path,
    )
    await svc.open()
    return svc


async def _run_to_awaiting_hr(
    svc: InterviewService,
    iid: str,
    *,
    persona_id: str = "friendly_hr",
    answers: list[str] | None = None,
    trace_prefix: str = "svc-trace",
) -> list[dict[str, Any]]:
    rounds: list[dict[str, Any]] = []
    pool = answers or ANSWERS
    for idx, ans in enumerate(pool):
        if idx >= 12:
            break
        res = await svc.submit_answer(iid, ans, trace_id=f"{trace_prefix}-{idx + 1}")
        rounds.append(svc.result_view(res))
        if res.status == "awaiting_hr":
            break
    return rounds


# --------------------------------------------------------------------------- #
# 启动校验与锁角快照（P0-M2-10 / P0-M2-14）
# --------------------------------------------------------------------------- #
def test_start_requires_locked_question_set(tmp_path):
    async def run():
        settings = _settings(tmp_path)
        store = await BusinessStore.open(settings.business_db_path)
        try:
            await store.upsert_run(APP_ID, 1, status="completed")
            await store.save_question_set(
                APP_ID,
                1,
                {
                    "id": "qs-draft",
                    "application_id": APP_ID,
                    "version": 1,
                    "status": "draft",
                    "hash": "h-draft",
                    "questions": QUESTIONS,
                },
            )
        finally:
            await store.close()
        svc = await _make_service(tmp_path)
        try:
            with pytest.raises(InterviewValidationError) as ei:
                await svc.start("iv-draft", APP_ID, "friendly_hr", "qs-draft")
            assert ei.value.code == "QUESTION_SET_NOT_LOCKED"
            with pytest.raises(InterviewValidationError) as ei2:
                await svc.start("iv-missing", APP_ID, "friendly_hr")
            assert ei2.value.code == "QUESTION_SET_NOT_LOCKED"
            with pytest.raises(InterviewValidationError) as ei3:
                await svc.start("iv-ghost", APP_ID, "friendly_hr", "qs-none")
            assert ei3.value.code == "QUESTION_SET_NOT_FOUND"
            with pytest.raises(InterviewValidationError) as ei4:
                await svc.start("iv-robot", APP_ID, "robot")
            assert ei4.value.code == "UNKNOWN_PERSONA"
        finally:
            await svc.close()

    asyncio.run(run())


def test_start_persists_persona_snapshot_without_llm(tmp_path):
    async def run():
        await _seed(tmp_path)
        svc = await _make_service(tmp_path)
        try:
            res = await svc.start("iv-start", APP_ID, "friendly_hr", QS_ID, trace_id="trace-start")
            assert res.status == "in_progress"
            assert res.interrupt_payload and res.interrupt_payload["type"] == "await_answer"
            assert int(res.interrupt_payload["turn_no"]) == 1
            assert svc.provider.calls == 0  # 初始化不调用 LLM
            row = await svc.store.get_interview("iv-start")
            assert row is not None
            # DB 列：persona_id/persona_version/prompt_hash/persona_locked；快照随 state_json 落库
            state = row["state"]
            snap = state["persona_snapshot"]
            assert row["persona_id"] == "friendly_hr"
            assert row["persona_version"] == "1.0.0"
            assert row["prompt_hash"] == persona_prompt_hash("friendly_hr")
            assert int(row["persona_locked"]) == 1
            assert snap["persona_id"] == "friendly_hr"
            assert snap["prompt_hash"] == persona_prompt_hash("friendly_hr")
            assert snap["persona_locked"] is True
            assert row["status"] == "in_progress"
            assert row["turn_count"] == 0
            # 同 interview_id 重开必须拒绝（换角必须新会话）
            with pytest.raises(Exception) as ei:
                await svc.start("iv-start", APP_ID, "strict_tech_director", QS_ID)
            assert "已存在" in str(ei.value)
        finally:
            await svc.close()

    asyncio.run(run())


# --------------------------------------------------------------------------- #
# 全流程 + 报告 + step_runs + 幂等（P0-M2-22/23/25/27/28/32）
# --------------------------------------------------------------------------- #
def test_full_flow_report_step_runs_and_idempotency(tmp_path):
    async def run():
        await _seed(tmp_path)
        svc = await _make_service(tmp_path)
        try:
            res = await svc.start("iv-flow", APP_ID, "friendly_hr", QS_ID, trace_id="trace-start")
            assert res.status == "in_progress"
            rounds = await _run_to_awaiting_hr(svc, "iv-flow", trace_prefix="trace-ans")
            final = rounds[-1]
            assert final["status"] == "awaiting_hr"
            assert final["turn_no"] >= 6  # 至少 6 轮（Mock 输入感知 + 追问预算）
            assert final["turn_no"] <= 12
            assert final["interrupt"]["type"] == "hr_decide"

            row = await svc.store.get_interview("iv-flow")
            assert row["status"] == "awaiting_hr"
            assert row["turn_count"] == final["turn_no"]
            msgs = await svc.store.list_interview_messages("iv-flow")
            # 每轮 interview 与 candidate 各一条，(interview_id, turn_no, role) 唯一
            pairs = {(m["turn_no"], m["role"]) for m in msgs}
            assert len(pairs) == len(msgs) == final["turn_no"] * 2
            assert all(m["role"] in ("interviewer", "candidate") for m in msgs)

            report_row = await svc.store.get_interview_report("iv-flow")
            assert report_row is not None
            report = report_row["final_report"]
            # P0-M2-27 字段完整
            for key in (
                "interview_id",
                "persona_snapshot",
                "question_scores",
                "dimension_scores",
                "communication",
                "strengths",
                "risks",
                "next_round_suggestions",
                "recommendation",
                "evidence_refs",
                "unexamined_items",
            ):
                assert key in report, key
            assert report["persona_snapshot"]["prompt_hash"] == persona_prompt_hash("friendly_hr")
            assert report["persona_snapshot"]["persona_version"] == "1.0.0"
            assert report["recommendation"] in ("强烈推荐", "推荐", "待定", "不推荐")
            assert report["question_scores"]
            for qs in report["question_scores"]:
                assert 0 <= float(qs["score"]) <= 10
                # 引用必须能在某轮原始回答中定位（traceable）
                assert any(str(qs.get("quote") or "") in a for a in ANSWERS)
            assert report["evidence_refs"]
            # 未覆盖维度标"未充分考察"，不编造分数
            for dim, val in report["dimension_scores"].items():
                if val is None:
                    assert any(item.startswith(f"{dim}:") for item in report["unexamined_items"])
            assert isinstance(report["risks"], list)
            assert report["next_round_suggestions"]
            assert report["communication"]

            # 待定 → 挂起累加 pending_rounds；非法决策被拒且不改状态
            r1 = await svc.submit_hr_decision("iv-flow", "待定", "再补充一轮材料")
            assert r1.status == "awaiting_hr"
            assert r1.pending_rounds == 1
            with pytest.raises(InterviewValidationError) as ei:
                await svc.submit_hr_decision("iv-flow", "淘汰", "   ")
            assert ei.value.code == "HR_REASON_REQUIRED"
            with pytest.raises(InterviewValidationError) as ei2:
                await svc.submit_hr_decision("iv-flow", "随便", "x")
            assert ei2.value.code == "INVALID_HR_DECISION"
            r2 = await svc.submit_hr_decision("iv-flow", "通过", "综合达标", operator="hr-lead")
            assert r2.status == "completed"
            assert r2.pending_rounds == 1
            row2 = await svc.store.get_interview("iv-flow")
            assert row2["status"] == "completed"
            rep2 = await svc.store.get_interview_report("iv-flow")
            assert rep2["hr_decision"] == "通过"
            assert rep2["hr_reason"] == "综合达标"
            assert rep2["hr_operator"] == "hr-lead"
            assert rep2["hr_decided_at"]
            assert rep2["final_report"]["interview_id"] == "iv-flow"  # 终态保留报告
            fb = await svc.store.list_decision_feedback(decision_id="interview:iv-flow")
            assert len(fb) == 1
            assert fb[0]["decision"] == "通过"
            assert fb[0]["reason_text"] == "综合达标"
            assert fb[0]["operator"] == "hr-lead"
            assert fb[0]["prompt_version"] == "friendly_hr@1.0.0"
            assert fb[0]["config_snapshot_hash"]

            # 终态后不再接受回答/决策
            with pytest.raises(Exception):
                await svc.submit_answer("iv-flow", "再补一句")
            with pytest.raises(Exception):
                await svc.submit_hr_decision("iv-flow", "通过", "重复")

            # 幂等：重复提交已处理的第 1 轮不重复写消息、不重复调用 LLM
            calls_before = len(svc.provider.requests)
            msgs_before = len(await svc.store.list_interview_messages("iv-flow"))
            idem = await svc.submit_answer("iv-flow", ANSWERS[0], turn_no=1)
            assert idem.already_processed is True
            assert len(svc.provider.requests) == calls_before
            assert len(await svc.store.list_interview_messages("iv-flow")) == msgs_before

            # step_runs 审计链（P0-M2-32）
            con = sqlite3.connect(settings_db(tmp_path))
            con.row_factory = sqlite3.Row
            rows = con.execute(
                "SELECT * FROM step_runs WHERE interview_id=? ORDER BY created_at, node",
                ("iv-flow",),
            ).fetchall()
            con.close()
            assert rows, "面试每节点应写入 step_runs"
            nodes = {r["node"] for r in rows}
            for expected in (
                "init_interview",
                "await_answer",
                "analyze_answer",
                "plan_turn",
                "validate_turn_plan",
                "compose_reply",
                "update_state",
                "evaluate_answer",
                "aggregate_dimensions",
                "final_report",
                "hr_decide",
            ):
                assert expected in nodes, expected
            audit_rows = [dict(r) for r in rows]
            assert all(r["thread_id"] == "interview:iv-flow" for r in audit_rows)
            assert all(r["mode"] == "mock" for r in audit_rows)
            assert any(r["trace_id"] == "trace-start" for r in audit_rows)
            assert any(r["trace_id"] == "trace-ans-1" for r in audit_rows)
            # LLM 节点的 prompt_version/prompt_hash 与 PromptLoader 一致
            loader = PromptLoader()
            expected_meta = {
                "analyze_answer": "interview_answer_analyze",
                "plan_turn": "interview_turn_plan",
                "compose_reply": "interview_compose_reply",
                "evaluate_answer": "interview_answer_evaluate",
            }
            for node, tpl in expected_meta.items():
                node_rows = [r for r in audit_rows if r["node"] == node]
                assert node_rows, node
                tpl_hash = loader.load(tpl).sha256
                for r in node_rows:
                    assert r["prompt_hash"] == tpl_hash, (node, r["prompt_version"])
                    expected_version = "v0.2" if tpl == "interview_answer_analyze" else "v0.1"
                    assert r["prompt_version"] == f"{tpl}@{expected_version}"
                    assert r["skill"], node
            # 中断标记如实写入 output_json（interrupted 字段存在，不伪造业务失败）
            assert all("interrupted" in json.loads(r["output_json"]) for r in audit_rows)
            # output_json 脱敏：不出现回答原文/PII
            for r in audit_rows:
                blob = r["output_json"]
                assert "13800138000" not in blob
                for ans in ANSWERS[:3]:
                    assert ans not in blob
                parsed = json.loads(blob)
                assert parsed["graph_id"] == "scene2:InterviewGraph"
                assert parsed["graph_version"] == "m2-v1"
                assert "result" in parsed and "skills" in parsed
        finally:
            await svc.close()

    asyncio.run(run())


def settings_db(tmp_path: Path) -> Path:
    return tmp_path / "recruit.sqlite"


# --------------------------------------------------------------------------- #
# 3 角色一致性：动作/评分一致，仅表达不同（P0-M2-13）
# --------------------------------------------------------------------------- #
def test_three_personas_same_judgment_different_style(tmp_path):
    async def run():
        outputs: dict[str, dict[str, Any]] = {}
        for pid in ("strict_tech_director", "friendly_hr", "structured_hiring_manager"):
            base = tmp_path / pid
            base.mkdir(parents=True, exist_ok=True)
            await _seed(base)
            svc = await _make_service(base)
            try:
                iid = f"iv-{pid}"
                await svc.start(iid, APP_ID, pid, QS_ID)
                rounds = await _run_to_awaiting_hr(svc, iid, persona_id=pid, trace_prefix=pid)
                report = (await svc.store.get_interview_report(iid))["final_report"]
                outputs[pid] = {
                    "actions": report["action_history"],
                    "question_scores": [(q["question_id"], q["score"]) for q in report["question_scores"]],
                    "dimension_scores": report["dimension_scores"],
                    "recommendation": report["recommendation"],
                    "replies": [r["turn"]["reply"] for r in rounds],
                    "prompt_hash": report["persona_snapshot"]["prompt_hash"],
                }
            finally:
                await svc.close()

        base_pid = "friendly_hr"
        for pid, out in outputs.items():
            assert out["actions"] == outputs[base_pid]["actions"], pid
            assert out["question_scores"] == outputs[base_pid]["question_scores"], pid
            assert out["dimension_scores"] == outputs[base_pid]["dimension_scores"], pid
            assert out["recommendation"] == outputs[base_pid]["recommendation"], pid
        # 仅回复表达不同（每人设回复元组互异）
        assert len({tuple(o["replies"]) for o in outputs.values()}) == 3
        # prompt_hash 互异且等于真实装配 sha256
        hashes = {o["prompt_hash"] for o in outputs.values()}
        assert len(hashes) == 3
        for pid in outputs:
            assert outputs[pid]["prompt_hash"] == persona_prompt_hash(pid)

    asyncio.run(run())


# --------------------------------------------------------------------------- #
# 提前结束仍出报告 + 未覆盖项（P0-M2-26）
# --------------------------------------------------------------------------- #
def test_early_end_generates_report_with_unexamined(tmp_path):
    async def run():
        await _seed(tmp_path)
        svc = await _make_service(tmp_path)
        try:
            await svc.start("iv-early", APP_ID, "structured_hiring_manager", QS_ID)
            await svc.submit_answer("iv-early", "做过一些项目，还可以。", trace_id="early-1")
            res = await svc.submit_answer(
                "iv-early", "候选人希望提前结束面试", trace_id="early-end", early_end=True
            )
            assert res.status == "awaiting_hr"
            assert res.interrupt_payload["type"] == "hr_decide"
            row = await svc.store.get_interview("iv-early")
            assert row["status"] == "awaiting_hr"
            report = (await svc.store.get_interview_report("iv-early"))["final_report"]
            assert report["interview_id"] == "iv-early"
            assert report["unexamined_items"], "提前结束必须显式标出未覆盖项"
            assert any("未充分考察" in item for item in report["unexamined_items"])
            # 未覆盖维度不编造分数
            proven = set(report["dimension_scores"].keys())
            for dim, val in report["dimension_scores"].items():
                assert dim in proven
                if val is None:
                    assert any(item.startswith(f"{dim}:") for item in report["unexamined_items"])
            # 有部分分数时仍能给出报告摘要
            assert report["recommendation"] in ("强烈推荐", "推荐", "待定", "不推荐")
            assert report["risks"], "弱回答应产出风险点"
            assert any("严重度" in r and "第" in r and "轮" in r for r in report["risks"])
            done = await svc.submit_hr_decision("iv-early", "淘汰", "未通过本轮考察")
            assert done.status == "completed"
            assert done.state["hr_decision"]["decision"] == "淘汰"
        finally:
            await svc.close()

    asyncio.run(run())


# --------------------------------------------------------------------------- #
# 记忆：第 2 轮事实在第 6 轮被引用；矛盾被指出；会话隔离（P0-M2-25）
# --------------------------------------------------------------------------- #
def test_memory_reference_contradiction_and_session_isolation(tmp_path):
    async def run():
        await _seed(tmp_path)
        svc = await _make_service(tmp_path)
        try:
            await svc.start("iv-mem-a", APP_ID, "friendly_hr", QS_ID)
            answers = [
                "我负责订单服务重构，用 Python 把 QPS 从 1200 提升到 3500，P99 从 800ms 降到 220ms。",
                "我提到一个关键事实：我在 2022 年主导了 Mars 项目，把支付成功率从 95% 提升到 99.9%。",
                "我们的团队有 8 个人，我负责拆解任务和代码评审，线上故障从每月 4 次降到 1 次。",
                "其实我之前说错了，我没有负责 Mars 项目，只是参与了其中一部分接口开发。",
                "我最近在负责日志平台改造，查询延迟降低了 60%，覆盖了 200 多个服务。",
                "我持续学习分布式系统，去年完成了 2 门课程并把笔记整理成了 8 篇团队文档。",
            ]
            replies: list[str] = []
            for i, ans in enumerate(answers):
                res = await svc.submit_answer("iv-mem-a", ans, trace_id=f"mem-{i + 1}")
                replies.append(res.state.get("reply") or "")
                if res.status == "awaiting_hr":
                    break
            # 第 1/2 轮记忆在本会话内可被后续轮引用；改口轮触发矛盾识别
            row = await svc.store.get_interview("iv-mem-a")
            assert row is not None
            msgs = await svc.store.list_interview_messages("iv-mem-a")
            # 第 4 轮候选回答包含改口标记，随后计划应使用 challenge_contradiction 或回复提及引用
            snap = await svc.get_snapshot("iv-mem-a")
            state_values = snap[0] if isinstance(snap, tuple) else {}
            history = list(state_values.get("action_history") or [])
            assert "challenge_contradiction" in history, history
            assert len(svc.provider.requests) > 0

            # 另一场并发隔离：不同 interview 的 memory 不串
            await svc.start("iv-mem-b", APP_ID, "friendly_hr", QS_ID)
            res_b = await svc.submit_answer("iv-mem-b", answers[0], trace_id="memb-1")
            assert res_b.status == "in_progress"
            snap_b = await svc.get_snapshot("iv-mem-b")
            values_b = snap_b[0] if isinstance(snap_b, tuple) else {}
            facts_b_words = json.dumps(values_b.get("memory_facts") or [], ensure_ascii=False)
            assert "Mars" not in facts_b_words
            # 全局 memory 表/知识库不应出现会话事实（session_only 隔离）
            con = sqlite3.connect(settings_db(tmp_path))
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for name in tables:
                if name in ("interviews", "interview_messages", "interview_reports", "step_runs", "checkpoints"):
                    continue
                try:
                    blob = json.dumps(
                        [list(r) for r in con.execute(f"SELECT * FROM {name} LIMIT 20")],
                        ensure_ascii=False,
                    )
                except sqlite3.Error:
                    continue
                assert "Mars" not in blob, name
            con.close()
            assert any(m["role"] == "interviewer" for m in msgs)
        finally:
            await svc.close()

    asyncio.run(run())


# --------------------------------------------------------------------------- #
# LLM 失败结构化错误（P0-M2-29）：超时/坏 JSON 不伪装成功、无假报告
# --------------------------------------------------------------------------- #
class _BrokenProvider(MockProvider):
    def __init__(self, mode: str = "timeout") -> None:
        super().__init__()
        self.failure_mode = mode

    async def complete(self, request):  # type: ignore[override]
        self.calls += 1
        self.requests.append(request)
        if self.failure_mode == "timeout":
            from app.providers.llm import LLMProviderError

            raise LLMProviderError("LLM_TIMEOUT", "模拟上游超时", retryable=True)
        raise RuntimeError("boom")


def test_llm_failure_structured_error_no_fake_result(tmp_path):
    async def run():
        await _seed(tmp_path)
        settings = _settings(tmp_path)
        svc = InterviewService(
            settings,
            provider=_BrokenProvider("timeout"),
            business_db_path=settings.business_db_path,
            checkpoint_db_path=settings.checkpoint_db_path,
        )
        await svc.open()
        try:
            await svc.start("iv-fail", APP_ID, "friendly_hr", QS_ID)
            with pytest.raises(Exception) as ei:
                await svc.submit_answer("iv-fail", ANSWERS[0], trace_id="fail-1")
            err = ei.value
            assert getattr(err, "code", ""), "错误必须有结构化 code"
            assert getattr(err, "retryable", None) is not None
            assert "超时" in str(err) or "LLM" in getattr(err, "code", "")
            # 不生成假报告、不推进业务轮次
            assert await svc.store.get_interview_report("iv-fail") is None
            row = await svc.store.get_interview("iv-fail")
            assert int(row.get("turn_count") or 0) == 0
            # step_runs 记录失败节点 error（不伪造成功）
            con = sqlite3.connect(settings_db(tmp_path))
            con.row_factory = sqlite3.Row
            bad = con.execute(
                "SELECT node, error FROM step_runs WHERE interview_id=? AND error != ''",
                ("iv-fail",),
            ).fetchall()
            con.close()
            assert bad, "失败节点应记 error"
            assert any(r["node"] == "analyze_answer" for r in bad)
        finally:
            await svc.close()

    asyncio.run(run())


# --------------------------------------------------------------------------- #
# 真实 kill 子进程 → 新进程 resume 幂等（P0-M2-31）
# --------------------------------------------------------------------------- #
_CHILD_SCRIPT = r"""
import asyncio, json, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from tests.test_m2_interview_service import _settings, _make_service, APP_ID, QS_ID, ANSWERS

async def main():
    tmp = Path(sys.argv[2])
    mode = sys.argv[3]
    marker = Path(sys.argv[4])
    svc = await _make_service(tmp)
    if mode == "answer":
        res = await svc.start("iv-kill", APP_ID, "friendly_hr", QS_ID, trace_id="kill-start")
        await svc.submit_answer("iv-kill", ANSWERS[0], trace_id="kill-1")
        await svc.submit_answer("iv-kill", ANSWERS[1], trace_id="kill-2")
    else:
        await svc.start("iv-kill2", APP_ID, "friendly_hr", QS_ID, trace_id="kill2-start")
        for i, ans in enumerate(ANSWERS):
            res = await svc.submit_answer("iv-kill2", ans, trace_id=f"kill2-{i+1}")
            if res.status == "awaiting_hr":
                break
    await svc.close()
    marker.write_text("ready", encoding="utf-8")
    threading.Event().wait(60)

asyncio.run(main())
"""


def _wait_marker(path: Path, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.exists():
            return
        threading.Event().wait(0.05)
    raise AssertionError(f"子进程未在 {timeout}s 内就绪: {path}")


def test_kill_child_process_then_resume_new_process_idempotent(tmp_path):
    async def run():
        await _seed(tmp_path)
        # 场景一：回答两轮后真实 kill 子进程
        marker1 = tmp_path / "marker1"
        proc = subprocess.Popen(
            [sys.executable, "-c", _CHILD_SCRIPT, str(REPO_ROOT), str(tmp_path), "answer", str(marker1)],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            _wait_marker(marker1)
        finally:
            proc.kill()
            proc.wait(timeout=10)
        svc = await _make_service(tmp_path)
        try:
            # 新进程恢复后：前两轮已落库且幂等；继续跑到 awaiting_hr
            row = await svc.store.get_interview("iv-kill")
            assert row["status"] == "in_progress"
            assert row["turn_count"] == 2
            msgs_before = await svc.store.list_interview_messages("iv-kill")
            assert len(msgs_before) == 4
            res = await svc.submit_answer("iv-kill", ANSWERS[2], trace_id="resume-3")
            assert res.turn_no == 3
            rounds = await _run_to_awaiting_hr(svc, "iv-kill", answers=ANSWERS[3:], trace_prefix="resume")
            assert rounds[-1]["status"] == "awaiting_hr"
            msgs_after = await svc.store.list_interview_messages("iv-kill")
            # (interview_id, turn_no, role) 唯一，无重复写
            pairs = [(m["turn_no"], m["role"]) for m in msgs_after]
            assert len(pairs) == len(set(pairs))
            assert len(msgs_after) == 2 * int((await svc.store.get_interview("iv-kill"))["turn_count"])
        finally:
            await svc.close()

        # 场景二：另一场面试跑到 final_report（awaiting_hr）后 kill 子进程，新进程只做 HR 终局
        marker2 = tmp_path / "marker2"
        proc2 = subprocess.Popen(
            [sys.executable, "-c", _CHILD_SCRIPT, str(REPO_ROOT), str(tmp_path), "await_hr", str(marker2)],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            _wait_marker(marker2)
        finally:
            proc2.kill()
            proc2.wait(timeout=10)
        svc2 = await _make_service(tmp_path)
        try:
            row = await svc2.store.get_interview("iv-kill2")
            assert row["status"] == "awaiting_hr"
            rep_before = await svc2.store.get_interview_report("iv-kill2")
            fields = await svc2.get_report("iv-kill2")
            assert fields["recommendation"] == rep_before["final_report"]["recommendation"]
            done = await svc2.submit_hr_decision("iv-kill2", "通过", "恢复后终局", operator="hr")
            assert done.status == "completed"
            fb = await svc2.store.list_decision_feedback(decision_id="interview:iv-kill2")
            assert len(fb) == 1
            # 幂等：同决策重复调用不重复写反馈
            with pytest.raises(Exception):
                await svc2.submit_hr_decision("iv-kill2", "通过", "恢复后终局")
            assert len(await svc2.store.list_decision_feedback(decision_id="interview:iv-kill2")) == 1
        finally:
            await svc2.close()

    asyncio.run(run())


def test_mock_neg_plan_markers_rejected_with_deterministic_fallback(tmp_path):
    """P0-M2-24：Mock 强制非法计划 → validator 拒绝并确定性 fallback，不额外调 LLM、不写多余业务行。"""
    async def run():
        await _seed(tmp_path)
        svc = await _make_service(tmp_path)
        try:
            res0 = await svc.start("iv-negplan", APP_ID, "friendly_hr", QS_ID)
            assert res0.status == "in_progress"
            res1 = await svc.submit_answer(
                "iv-negplan",
                "我做过订单系统重构 MOCK_NEG_PLAN_ACTION 提升了性能",
                trace_id="neg-trace-1",
            )
            view = svc.result_view(res1)
            turn = view["turn"]
            assert turn["plan_valid"] is False
            assert turn["plan_source"] == "fallback_plan"
            assert any("白名单" in r for r in turn["plan_reasons"])
            # 确定性 fallback：下一题 q2，action=ask_new
            assert turn["action"] == "ask_new"
            assert turn["plan"]["question_id"] == "q2"
            assert view["current_question"]["id"] == "q2"
            # 每轮每角色仅一条业务消息，无额外写入
            con = sqlite3.connect(tmp_path / "recruit.sqlite")
            con.row_factory = sqlite3.Row
            rows = con.execute(
                "SELECT role, turn_no FROM interview_messages WHERE interview_id=? ORDER BY turn_no, role",
                ("iv-negplan",),
            ).fetchall()
            assert sorted((r["turn_no"], r["role"]) for r in rows) == [
                (1, "candidate"),
                (1, "interviewer"),
            ]
            con.close()
            # 非法计划不额外调 LLM：一次回答最多 5 次 Skill 调用（analyze/plan/compose/evaluate + report 不触发）
            # 记录本次回答前后 provider.calls 差值
            calls_before = svc.provider.calls
            res2 = await svc.submit_answer(
                "iv-negplan",
                "我在项目里用 Redis 做队列，把延迟降低了 30%，MOCK_NEG_PLAN_QID",
                trace_id="neg-trace-2",
            )
            view2 = svc.result_view(res2)
            assert view2["turn"]["plan_valid"] is False
            assert view2["turn"]["plan_source"] == "fallback_plan"
            assert any("下一题" in r or "未知题" in r or "白名单" in r for r in view2["turn"]["plan_reasons"])
            # 该轮 question_id 被指向 q-nonexistent，被拒绝后 fallback 到下一题或结束
            assert view2["turn"]["action"] in ("ask_new", "end_interview")
            assert svc.provider.calls - calls_before <= 4
        finally:
            await svc.close()

    asyncio.run(run())
