"""M3 切片 C：面试实时面板读模型（progress）与待定轮次持久化契约（MockProvider，不联网）。

覆盖两类回归：
1. `progress` 为 additive 读模型：维度覆盖/均分与最近一轮评分来自已落库的 question_scores /
   turn_evaluations，不补造未考察维度分数；记忆摘要与会话隔离口径正确。
2. HR“待定”后 `pending_rounds` 必须持久化并在刷新（`get_interview` 对账）后保持；
   待定不写终局反馈，仅终局（通过/淘汰）才写 `decision_feedback` 与报告 HR 字段。
"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from app.core.db import BusinessStore
from app.core.settings import load_settings
from app.domain.enums import LLMMode
from app.engine.interview_service import InterviewService
from app.providers.llm import MockProvider

pytestmark = [pytest.mark.m3_contract, pytest.mark.integration]

APP_ID = "app-m3-progress"
QS_ID = "qs-m3-progress"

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


async def _seed(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    store = await BusinessStore.open(settings.business_db_path)
    try:
        await store.upsert_run(APP_ID, 1, status="completed", job_id="job-m3")
        qset = {
            "id": QS_ID,
            "application_id": APP_ID,
            "version": 1,
            "status": "locked",
            "hash": "qs-hash-m3-locked",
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


async def _run_to_awaiting_hr(svc: InterviewService, iid: str) -> dict[str, Any]:
    last: dict[str, Any] = {}
    for idx, ans in enumerate(ANSWERS):
        if idx >= 12:
            break
        res = await svc.submit_answer(iid, ans, trace_id=f"m3-progress-{idx + 1}")
        last = svc.result_view(res)
        if res.status == "awaiting_hr":
            break
    return last


# --------------------------------------------------------------------------- #
# progress 读模型
# --------------------------------------------------------------------------- #
def test_progress_is_additive_and_derived_from_persisted_scores(tmp_path):
    async def run():
        await _seed(tmp_path)
        svc = await _make_service(tmp_path)
        try:
            started = await svc.start(
                "iv-m3-progress", APP_ID, "friendly_hr", QS_ID, total_turns_max=12, trace_id="m3-start"
            )
            view = svc.result_view(started)
            progress = view.get("progress")
            assert isinstance(progress, dict)
            # 初始无作答：覆盖数为 0，11 维全为 None，不补造分数
            assert progress["coverage"]["covered"] == 0
            assert progress["coverage"]["total"] >= 11
            assert len(progress["live_dimension_scores"]) >= 11
            assert all(v is None for v in progress["live_dimension_scores"].values())
            assert all(item["covered"] is False for item in progress["dimension_items"])
            assert progress["live_evaluation"] is None
            assert progress["memory_scope"] == "session_only"
            assert progress["follow_up_per_question_max"] in (0, 1, 2)
            assert isinstance(progress["memory_facts"], list)

            # 完成若干轮后，progress 与已落库的 question_scores / turn_evaluations 一致
            res = await svc.submit_answer("iv-m3-progress", ANSWERS[0], trace_id="m3-ans-1")
            after = svc.result_view(res)
            p1 = after["progress"]
            assert p1["live_evaluation"] is not None
            assert int(p1["live_evaluation"]["turn_no"]) == 1
            assert p1["live_evaluation"]["dimension_scores"], "首轮至少应有一个维度评分"
            scored_ids = {
                d["dimension_id"]
                for d in p1["live_evaluation"]["dimension_scores"]
                if isinstance(d.get("score"), (int, float))
            }
            assert scored_ids
            # 每个有分维度在 live_dimension_scores 中非空，其余保持 None
            for did, value in p1["live_dimension_scores"].items():
                if did in scored_ids:
                    assert isinstance(value, (int, float))
                else:
                    assert value is None
            # 覆盖数等于非空维度数量
            assert p1["coverage"]["covered"] == sum(
                1 for v in p1["live_dimension_scores"].values() if v is not None
            )
            assert p1["coverage"]["covered"] <= p1["coverage"]["total"]
            # live_evaluation 只暴露安全摘要，不泄漏 quote/rationale/原文
            for dim in p1["live_evaluation"]["dimension_scores"]:
                assert "quote" not in dim and "rationale" not in dim
            # 记忆中只含脱敏事实结构，不含业务库之外的全局写入
            for fact in p1["memory_facts"]:
                assert set(fact) == {"turn_no", "question_id", "fact"}

            # 刷新链路（get_interview 对账后重建视图）progress 仍存在且不补造分数
            refreshed = await svc.get_interview("iv-m3-progress")
            assert isinstance(refreshed.get("progress"), dict)
            assert refreshed["progress"]["coverage"] == p1["coverage"]
            assert refreshed["progress"]["live_dimension_scores"] == p1["live_dimension_scores"]
        finally:
            await svc.close()

    asyncio.run(run())


# --------------------------------------------------------------------------- #
# 待定 pending_rounds 持久化与终局反馈边界
# --------------------------------------------------------------------------- #
def test_hr_pending_rounds_persist_across_refresh_and_only_final_writes_feedback(tmp_path):
    async def run():
        await _seed(tmp_path)
        svc = await _make_service(tmp_path)
        try:
            await svc.start("iv-m3-pending", APP_ID, "friendly_hr", QS_ID, total_turns_max=12)
            final = await _run_to_awaiting_hr(svc, "iv-m3-pending")
            assert final["status"] == "awaiting_hr"
            assert final["interrupt"]["type"] == "hr_decide"
            assert final["pending_rounds"] == 0

            # 第一次待定：返回与刷新视图都必须保留 pending_rounds=1
            r1 = await svc.submit_hr_decision("iv-m3-pending", "待定", "再补充一轮材料")
            assert r1.status == "awaiting_hr"
            assert r1.pending_rounds == 1
            v1 = await svc.get_interview("iv-m3-pending")
            assert v1["status"] == "awaiting_hr"
            assert v1["pending_rounds"] == 1
            assert v1["interrupt"]["type"] == "hr_decide"
            assert v1["interrupt"]["pending_rounds"] == 1
            # 待定不写终局反馈、不写报告 HR 字段
            assert await svc.store.list_decision_feedback(decision_id="interview:iv-m3-pending") == []
            report_before = await svc.store.get_interview_report("iv-m3-pending")
            assert report_before is not None
            assert report_before.get("hr_decision") in (None, "")

            # 第二次待定：累加到 2，刷新后仍为 2（防回归：图循环待定后业务库被 0 覆盖）
            r2 = await svc.submit_hr_decision("iv-m3-pending", "待定", "继续观望")
            assert r2.status == "awaiting_hr"
            assert r2.pending_rounds == 2
            v2 = await svc.get_interview("iv-m3-pending")
            assert v2["pending_rounds"] == 2
            assert v2["interrupt"]["pending_rounds"] == 2
            assert await svc.store.list_decision_feedback(decision_id="interview:iv-m3-pending") == []

            # 终局淘汰（必须理由）：才写 decision_feedback 与报告 HR 字段，状态 completed
            r3 = await svc.submit_hr_decision("iv-m3-pending", "淘汰", "综合证据不足", operator="hr-lead")
            assert r3.status == "completed"
            assert r3.pending_rounds == 2
            feedback = await svc.store.list_decision_feedback(decision_id="interview:iv-m3-pending")
            assert len(feedback) == 1
            assert feedback[0]["decision"] == "淘汰"
            assert feedback[0]["reason_text"] == "综合证据不足"
            report_after = await svc.store.get_interview_report("iv-m3-pending")
            assert report_after is not None
            assert report_after["hr_decision"] == "淘汰"
            assert report_after["hr_reason"] == "综合证据不足"
            assert report_after["hr_operator"] == "hr-lead"
            v3 = await svc.get_interview("iv-m3-pending")
            assert v3["status"] == "completed"
            assert v3["hr_decision"]["decision"] == "淘汰"
            assert v3["hr_decision"]["final"] is True
            assert v3["interrupt"] is None
        finally:
            await svc.close()

    asyncio.run(run())
