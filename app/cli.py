"""最小可运行入口：`recruit demo`（Mock LLM，无需任何 Key）与 `recruit validate-golden`。

M0 切片演示命令：
    python -m app.cli demo                 # 或安装后 recruit demo
    python -m app.cli demo --json
    python -m app.cli validate-golden --strict

demo 流程：加载金标 JD 与简历 → ScreeningEngine.start（ingest→extract→hard_gate→match→
evidence_verify→reflection→HR 挂起）→ 打印挂起摘要 → 以给定 HR 决策 resume →
validate→question_gen→锁版 → dispatch outbox 通知 → 输出最终摘要。
LLM 只负责判断与生成（MockProvider 模拟），分数/门槛/校验/预算全部由确定性代码计算。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_JD = "tests/fixtures/golden/jd-ai-agent/jd.json"
DEFAULT_RESUME = "tests/fixtures/golden/jd-ai-agent/resumes/res-jd-ai-agent-01.md"
DECISIONS = ("通过", "待定", "驳回", "淘汰")
TERMINAL_STATUSES = (
    "completed",
    "rejected_hard_gate",
    "needs_manual_education",
    "rejected_by_hr",
    "unqualified",
)


def _ensure_utf8_stdio() -> None:
    """控制台编码安全：尊重宿主编码（UTF-8 / CP936/GBK 等），仅把编码错误降级为替换，避免 Traceback。

    不强行改写 encoding：在 CP936 控制台（或 PYTHONIOENCODING=gbk）下输出仍可按 GBK 正确解码；
    在 UTF-8 控制台（或 PYTHONUTF8=1）下保持 UTF-8。无法编码的字符以 ? 代替而不崩。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def _resolve(path_str: str) -> Path:
    p = Path(path_str)
    if p.exists():
        return p
    alt = REPO_ROOT / path_str
    if alt.exists():
        return alt
    return p


def _load_demo_inputs(args: argparse.Namespace) -> tuple[dict[str, Any], str, str]:
    jd_path = _resolve(args.jd)
    resume_path = _resolve(args.resume)
    if not jd_path.is_file():
        raise FileNotFoundError(f"JD 文件不存在：{jd_path}")
    if not resume_path.is_file():
        raise FileNotFoundError(f"简历文件不存在：{resume_path}")
    jd = json.loads(jd_path.read_text(encoding="utf-8"))
    resume_text = resume_path.read_text(encoding="utf-8")
    return jd, resume_text, resume_path.stem


def _create_provider(settings: Any, *, bundle: Any = None) -> Any:
    """按 ``LLM_MODE`` 创建 Provider（H1：CLI 不再硬编码 MockProvider）。

    - mock：返回 MockProvider；
    - real：经 ``create_provider_from_settings`` 真实接线，缺 LLM_API_KEY 等配置时
      抛出 ProviderConfigError，由 CLI 顶层转非零退出码，绝不静默回落 mock。
    ``bundle`` 由调用方从运行时配置三级缓存解析后传入；缺省时（单测兼容）从 YAML 加载。
    """
    from app.core.config import load_config
    from app.providers.llm import create_provider_from_settings

    if bundle is None:
        bundle = load_config(getattr(settings, "config_dir", None) or None)
    return create_provider_from_settings(settings, bundle)


def _gate_summary(payload: dict[str, Any]) -> dict[str, Any]:
    bonus = payload.get("education_bonus")
    return {
        "gate": payload.get("gate"),
        "job_id": payload.get("job_id"),
        "total": payload.get("total"),
        "base_100": payload.get("base_100"),
        "score_status": payload.get("score_status"),
        "decision_suggestion": payload.get("decision_suggestion"),
        "hard_gate": payload.get("hard_gate"),
        "education_bonus": bonus.get("points") if isinstance(bonus, dict) else bonus,
        "flags": payload.get("flags", []),
        "options": payload.get("options", []),
        "rerun_from_options": payload.get("rerun_from_options", []),
        "dimensions": [
            {
                "id": d.get("id") or d.get("dimension_id"),
                "score": d.get("score"),
                "status": d.get("status"),
            }
            for d in payload.get("dimensions", [])
            if isinstance(d, dict)
        ],
    }


class _Notifier:
    """演示用通知接收器：只收集 outbox 事件，不真的发送任何外部通知。"""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def __call__(self, event: dict[str, Any]) -> None:
        self.events.append(event)


async def _run_demo(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    from app.core.runtime_cache import resolve_runtime_bundle
    from app.core.settings import load_settings
    from app.engine import ScreeningEngine
    from app.skills import build_registry

    jd, resume_text, resume_stem = _load_demo_inputs(args)
    if args.data_dir:
        data_dir = Path(args.data_dir)
        if not data_dir.is_absolute():
            data_dir = Path.cwd() / data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
    else:
        # 未指定数据目录时每次演示使用独立临时目录，保证同一条命令可重复执行（不撞 thread_id）。
        import tempfile

        base = REPO_ROOT / "data"
        base.mkdir(parents=True, exist_ok=True)
        data_dir = Path(tempfile.mkdtemp(prefix="demo-", dir=str(base)))
    business_db = data_dir / "recruit.sqlite"
    checkpoint_db = data_dir / "checkpoints.sqlite"

    settings = load_settings()
    app_id = args.application_id
    decision = {"decision": args.decision, "reason": args.reason}
    if args.rerun_from:
        decision["rerun_from"] = args.rerun_from

    gate_payloads: list[dict[str, Any]] = []
    notifier = _Notifier()
    bundle, config_cache = resolve_runtime_bundle(
        settings, business_db_path=business_db, config_dir=getattr(settings, "config_dir", None)
    )
    provider = _create_provider(settings, bundle=bundle)
    registry = build_registry()

    async with ScreeningEngine(
        settings,
        bundle=bundle,
        config_cache=config_cache,
        provider=provider,
        registry=registry,
        business_db_path=business_db,
        checkpoint_db_path=checkpoint_db,
    ) as eng:
        result = await eng.start(
            app_id,
            jd,
            resume_text=resume_text,
            resume_doc_id=f"resume:{resume_stem}",
        )
        resume_applied = False
        if result.interrupted and result.interrupt_payload is not None:
            gate_payloads.append(result.interrupt_payload)
            result = await eng.resume(app_id, decision)
            resume_applied = True
            if result.interrupted and result.interrupt_payload is not None:
                # 待定 会再次挂起达到预算，需 HR 再次决策；演示只提交一次决策，不自动替 HR 循环拍板。
                gate_payloads.append(result.interrupt_payload)

        sent = await eng.dispatch_notifications(notifier)
        state = result.state
        match_report = state.get("match_report") or {}
        question_set = state.get("question_set") or {}
        questions = question_set.get("questions", []) or []
        # 去重保序：列出本次实际调用过的 skill（registry.call_log 含重试/失败调用）
        registry_calls = list(dict.fromkeys(getattr(registry, "call_log", [])))
        config_snapshot = state.get("config_snapshot") or {}
        snapshot_hash = str(
            config_snapshot.get("bundle_hash") or eng.bundle.snapshot.bundle_hash
        )
        first_gate = gate_payloads[0].get("gate") if gate_payloads else None
        summary: dict[str, Any] = {
            "thread_id": result.thread_id,
            "application_id": app_id,
            "status": result.status,
            "completed": bool(not result.interrupted and result.status in TERMINAL_STATUSES),
            # 可断言标记（P0-G5-5）：human 与 JSON 两条路径都输出
            "mode": provider.mode.value,
            "snapshot_hash": snapshot_hash,
            "registry_calls": registry_calls,
            "graph": "scene1:ScreeningGraph",
            "checkpoint": {
                "thread_id": result.thread_id,
                "business_db": str(business_db),
                "checkpoint_db": str(checkpoint_db),
            },
            "interrupt": {
                "occurred": bool(gate_payloads),
                "gate": first_gate,
                "count": len(gate_payloads),
            },
            "resume": {
                "applied": resume_applied,
                "decision": decision.get("decision"),
                "reason": decision.get("reason"),
                "rerun_from": decision.get("rerun_from"),
            },
            "resume_doc_id": f"resume:{resume_stem}",
            "job": {"job_id": jd.get("job_id"), "title": jd.get("title")},
            "gate_payloads": [_gate_summary(p) for p in gate_payloads],
            "decision": decision,
            "match_report": {
                "total": match_report.get("total"),
                "base_100": match_report.get("base_100"),
                "score_status": match_report.get("score_status"),
                "decision_suggestion": match_report.get("decision_suggestion"),
                "hard_gate": {
                    "passed": (match_report.get("hard_gate") or {}).get("passed"),
                    "status": (match_report.get("hard_gate") or {}).get("status"),
                    "reason": (match_report.get("hard_gate") or {}).get("reason"),
                }
                if match_report.get("hard_gate")
                else None,
                "education_bonus": (match_report.get("education_bonus") or {}).get("bonus")
                if match_report.get("education_bonus")
                else None,
                "flags": match_report.get("flags", []),
                "dimensions": [
                    {"dimension_id": d.get("dimension_id"), "score": d.get("score"), "status": d.get("status")}
                    for d in match_report.get("dimensions", [])
                ],
            },
            "question_set": {
                "id": question_set.get("id"),
                "status": question_set.get("status"),
                "hash": question_set.get("hash"),
                "count": len(questions),
                "questions": [
                    {
                        "id": q.get("id"),
                        "category": q.get("category"),
                        "difficulty": q.get("difficulty"),
                        "question": q.get("question"),
                    }
                    for q in questions
                ],
            },
            "notifications": sent,
            "outbox_events": notifier.events,
            "db": {
                "business": str(business_db),
                "checkpoint": str(checkpoint_db),
            },
            "error": state.get("error"),
            "validation_errors": state.get("validation_errors", []),
        }

    ok = bool(summary["completed"])
    return (0 if ok else 3), summary


def _print_demo_human(summary: dict[str, Any]) -> None:
    out = sys.stdout
    out.write("=== AI 招聘助手 MVP · M0 演示（Mock LLM，无 Key）===\n")
    # 可断言标记（P0-G5-5）：key=value 行，JSON 路径有同名顶层键
    cp = summary.get("checkpoint") or {}
    itr = summary.get("interrupt") or {}
    rs = summary.get("resume") or {}
    out.write(f"mode={summary.get('mode')}\n")
    out.write(f"snapshot_hash={summary.get('snapshot_hash')}\n")
    out.write(f"registry_calls={', '.join(summary.get('registry_calls') or []) or '无'}\n")
    out.write(f"graph={summary.get('graph')}\n")
    out.write(
        f"checkpoint=thread_id={cp.get('thread_id')} business_db={cp.get('business_db')} "
        f"checkpoint_db={cp.get('checkpoint_db')}\n"
    )
    out.write(
        f"interrupt=occurred={itr.get('occurred')} gate={itr.get('gate')} count={itr.get('count')}\n"
    )
    out.write(
        f"resume=applied={rs.get('applied')} decision={rs.get('decision')} reason={rs.get('reason')}\n"
    )
    job = summary["job"]
    out.write(f"岗位：{job.get('job_id')} · {job.get('title')}\n")
    out.write(f"简历：{summary['resume_doc_id']}   线程：{summary['thread_id']}\n")
    for idx, gate in enumerate(summary["gate_payloads"], 1):
        out.write(f"\n--- 第 {idx} 次 HR 挂起（gate={gate.get('gate')}）---\n")
        out.write(
            f"硬门槛：{gate.get('hard_gate')}  总分={gate.get('total')}"
            f"（base_100={gate.get('base_100')}，score_status={gate.get('score_status')}，"
            f"学历加分={gate.get('education_bonus')}）\n"
        )
        out.write(f"建议：{gate.get('decision_suggestion')}    flags={gate.get('flags')}\n")
        dims = gate.get("dimensions", [])
        if dims:
            preview = "，".join(f"{d['id']}={d['score']}" for d in dims[:6])
            out.write(f"维度前 6 项：{preview}\n")
        out.write(f"可选决策：{gate.get('options')}    可重跑起点：{gate.get('rerun_from_options')}\n")
    dec = summary["decision"]
    out.write(f"\nHR 决策：{dec.get('decision')}（理由：{dec.get('reason')}）\n")

    mr = summary["match_report"]
    if mr.get("total") is not None:
        hg = mr.get("hard_gate") or {}
        hg_status = hg.get("status") if isinstance(hg, dict) else hg
        out.write("\n--- 最终 MatchReport（确定性计算）---\n")
        out.write(
            f"total={mr.get('total')} base_100={mr.get('base_100')} score_status={mr.get('score_status')} "
            f"suggestion={mr.get('decision_suggestion')} hard_gate={hg_status} flags={mr.get('flags')}\n"
        )
    qs = summary["question_set"]
    if qs.get("id"):
        out.write("\n--- QuestionSet（校验后锁版）---\n")
        out.write(f"id={qs.get('id')} status={qs.get('status')} count={qs.get('count')} hash={str(qs.get('hash'))[:12]}…\n")
        for i, q in enumerate(qs.get("questions", []), 1):
            text = str(q.get("question", ""))
            out.write(f"  Q{i}. [{q.get('category')}/{q.get('difficulty')}] {text[:70]}{'…' if len(text) > 70 else ''}\n")
    out.write("\n--- 通知 outbox ---\n")
    out.write(f"已投递：{summary['notifications'] or '无'}   事件数：{len(summary['outbox_events'])}\n")
    out.write(f"\n状态：{summary['status']}   完成：{summary['completed']}\n")
    if summary.get("error"):
        out.write(f"错误：{summary['error']}\n")
    out.write(f"业务库：{summary['db']['business']}\n检查点库：{summary['db']['checkpoint']}\n")


DEFAULT_SCREEN_RESUMES = (
    "tests/fixtures/golden/jd-ai-agent/resumes/res-jd-ai-agent-01.md",
    "tests/fixtures/golden/jd-ai-agent/resumes/res-jd-ai-agent-05.md",
    "tests/fixtures/golden/jd-ai-agent/resumes/res-jd-ai-agent-09.md",
)


async def _run_screen(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """`recruit screen`：1 个 JD × N 份简历的批量端到端筛选（默认金标 3 份）。"""
    import tempfile

    from app.core.runtime_cache import resolve_runtime_bundle
    from app.core.settings import load_settings
    from app.engine import ScreeningEngine
    from app.skills import build_registry

    jd_path = Path(args.jd)
    job = json.loads(jd_path.read_text(encoding="utf-8"))
    if not isinstance(job, dict):
        raise ValueError(f"JD 文件顶层必须是对象: {jd_path}")

    resumes: list[str] = list(args.resume) if args.resume else list(DEFAULT_SCREEN_RESUMES)
    temp_dir: Path | None = None
    if args.data_dir:
        data_dir = Path(args.data_dir)
        if not data_dir.is_absolute():
            data_dir = Path.cwd() / data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
    else:
        base = REPO_ROOT / "data"
        base.mkdir(parents=True, exist_ok=True)
        temp_dir = Path(tempfile.mkdtemp(prefix="screen-", dir=str(base)))
        data_dir = temp_dir
    business_db = data_dir / "recruit.sqlite"
    checkpoint_db = data_dir / "checkpoints.sqlite"

    settings = load_settings()
    bundle, config_cache = resolve_runtime_bundle(
        settings, business_db_path=business_db, config_dir=getattr(settings, "config_dir", None)
    )
    provider = _create_provider(settings, bundle=bundle)
    registry = build_registry()
    results: list[dict[str, Any]] = []

    async with ScreeningEngine(
        settings,
        bundle=bundle,
        config_cache=config_cache,
        provider=provider,
        registry=registry,
        business_db_path=business_db,
        checkpoint_db_path=checkpoint_db,
    ) as eng:
        for idx, resume_path in enumerate(resumes, start=1):
            stem = Path(resume_path).stem
            app_id = f"screen-{idx:02d}-{stem}"
            decision_applied: str | None = None
            res = await eng.start(app_id, job, resume_path=str(resume_path))
            gate = (res.interrupt_payload or {}).get("gate") if res.interrupted else None
            if res.interrupted and gate == "hr_gate":
                payload: dict[str, Any] = {"decision": args.decision, "reason": args.reason}
                if args.rerun_from and args.decision == "驳回":
                    payload["rerun_from"] = args.rerun_from
                res = await eng.resume(app_id, payload)
                decision_applied = args.decision
            sent = await eng.dispatch_notifications()
            state = res.state or {}
            mr = state.get("match_report") or {}
            qs = state.get("question_set") or {}
            results.append(
                {
                    "application_id": app_id,
                    "resume": str(resume_path),
                    "thread_id": res.thread_id,
                    "status": res.status,
                    "interrupted": res.interrupted,
                    "total": mr.get("total"),
                    "score_status": mr.get("score_status"),
                    "decision_suggestion": mr.get("decision_suggestion"),
                    "question_set_id": qs.get("id"),
                    "question_count": len(qs.get("questions") or []),
                    "question_set_hash": qs.get("hash", ""),
                    "decision_applied": decision_applied,
                    "notifications": len(sent or []),
                }
            )

    ok = all(
        r["status"] in TERMINAL_STATUSES
        or (r["status"] == "awaiting_hr" and args.decision in ("待定", "驳回"))
        for r in results
    )
    summary: dict[str, Any] = {
        "mode": provider.mode.value,
        "graph": "scene1:ScreeningGraph",
        "snapshot_hash": eng.bundle.snapshot.bundle_hash,
        "registry_calls": list(dict.fromkeys(getattr(registry, "call_log", []))),
        "job_id": str(job.get("job_id") or ""),
        "resume_count": len(results),
        "results": results,
        "ok": ok,
        "db": {"business": str(business_db), "checkpoint": str(checkpoint_db)},
    }
    if temp_dir is not None:
        summary["data_dir"] = str(temp_dir)
    return (0 if ok else 3), summary


def _print_screen_human(summary: dict[str, Any]) -> None:
    out = sys.stdout
    out.write("=== AI 招聘助手 MVP · screen 批量筛选（Mock LLM 默认，无 Key）===\n")
    out.write(f"mode={summary.get('mode')}\n")
    out.write(f"snapshot_hash={summary.get('snapshot_hash')}\n")
    out.write(f"registry_calls={', '.join(summary.get('registry_calls') or []) or '无'}\n")
    out.write(f"graph={summary.get('graph')}\n")
    out.write(f"job_id={summary.get('job_id')}\n")
    for r in summary.get("results", []):
        out.write(
            f"resume={r.get('resume')} app={r.get('application_id')} status={r.get('status')} "
            f"total={r.get('total')} suggestion={r.get('decision_suggestion')} "
            f"qset={r.get('question_set_id')} questions={r.get('question_count')}\n"
        )
    out.write(f"ok={summary.get('ok')} db={summary.get('db', {}).get('business')}\n")


# --------------------------------------------------------------------------- #
# 场景二：面试 CLI（Mock，非交互脚本输入）
# --------------------------------------------------------------------------- #
DEFAULT_INTERVIEW_ANSWERS: tuple[str, ...] = (
    "我上一份工作在后端团队负责订单服务，用 Python 和 FastAPI 重构了核心链路，QPS 从 1200 提升到 3500，P99 延迟从 800ms 降到 220ms。",
    "项目里我负责拆解任务和代码评审，推动 3 名同事统一了异步中间件规范，线上故障从每月 4 次降到 1 次。",
    "有一次缓存击穿导致数据库连接池耗尽，我加了互斥重建和随机过期时间，恢复了 99.9% 的可用性并沉淀了压测脚本。",
    "我在团队里主导过技术方案评审，用数据说服产品延后一项低收益需求，把资源集中到支付链路的幂等改造上。",
    "平时我会用复盘文档记录事故原因和改进项，并跟踪到下一次迭代完成，近半年我负责的模块没有再出现重复故障。",
    "我还参与过新人培养，带 2 名应届生完成上线，组织每周一次代码走查，团队整体交付效率提升了约 25%。",
    "面对跨部门冲突时，我会先把目标和约束写清楚，再对齐接口边界，必要时拿出两套方案让负责人拍板。",
    "如果重新做一次，我会更早引入链路追踪和容量压测，把问题暴露在发布前，而不是等到大促当天救火。",
)

_INTERVIEW_EXIT_OK = 0
_INTERVIEW_EXIT_INPUT = 2
_INTERVIEW_EXIT_RUNTIME = 3
_INTERVIEW_EXIT_NOT_FINAL = 4


def _load_interview_answers(args: argparse.Namespace) -> list[dict[str, Any]]:
    """读取脚本化回答（JSON 文件/JSON 字符串/内置默认 8 条），统一成 [{answer, early_end}]。"""
    raw: Any = None
    if getattr(args, "answers_file", None):
        path = Path(args.answers_file)
        if not path.is_file():
            raise ValueError(f"回答脚本文件不存在：{path}")
        raw = json.loads(path.read_text(encoding="utf-8"))
    elif getattr(args, "answers_json", None):
        raw = json.loads(args.answers_json)
    else:
        raw = list(DEFAULT_INTERVIEW_ANSWERS)
    if not isinstance(raw, list) or not raw:
        raise ValueError("回答脚本必须是非空 JSON 数组")
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw, start=1):
        if isinstance(item, str):
            if not item.strip():
                raise ValueError(f"回答脚本第 {idx} 条为空")
            out.append({"answer": item, "early_end": False, "skip_evaluation": False})
        elif isinstance(item, dict):
            answer = item.get("answer")
            early_end = bool(item.get("early_end", False))
            skip_evaluation = False
            if not isinstance(answer, str) or (not answer.strip() and not early_end):
                raise ValueError(f"回答脚本第 {idx} 条缺少非空 answer")
            if early_end and not answer.strip():
                answer = "候选人主动提前结束面试"
                skip_evaluation = True
            out.append({"answer": answer, "early_end": early_end, "skip_evaluation": skip_evaluation})
        else:
            raise ValueError(f"回答脚本第 {idx} 条必须是字符串或对象")
    return out


async def _discover_locked_question_set(
    store: Any, application_id: str | None
) -> dict[str, Any]:
    """在业务库查找已锁版题单：优先指定 application_id，否则按最近筛选运行倒序探测。"""
    if application_id:
        sets = await store.list_question_sets(application_id)
        for row in sets:
            qs = row.get("question_set") or {}
            if str(qs.get("status") or row.get("status") or "") == "locked":
                return {"application_id": application_id, "run_version": int(row.get("run_version") or 1), "question_set_id": str(qs.get("id") or row.get("id") or "")}
        raise LookupError(f"申请 {application_id} 尚无已锁版题单（locked question_set）")

    runs = await store.list_runs()
    seen_apps: list[str] = []
    for run in reversed(runs):
        app_id = str(run.get("application_id") or "")
        if app_id and app_id not in seen_apps:
            seen_apps.append(app_id)
    for app_id in seen_apps:
        sets = await store.list_question_sets(app_id)
        for row in sets:
            qs = row.get("question_set") or {}
            if str(qs.get("status") or row.get("status") or "") == "locked":
                return {"application_id": app_id, "run_version": int(row.get("run_version") or 1), "question_set_id": str(qs.get("id") or row.get("id") or "")}
    raise LookupError("业务库中没有已锁版题单：请先运行 `python -m app.cli screen --data-dir <dir>` 生成并锁版题单")


async def _run_interview(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """`recruit interview`：Mock 非交互脚本化面试（≥6 轮）→ 终评报告 → HR 三态。"""
    import tempfile
    import uuid as _uuid

    from app.core.runtime_cache import resolve_runtime_bundle
    from app.core.settings import load_settings
    from app.engine.interview_service import (
        InterviewService,
        InterviewServiceError,
        InterviewValidationError,
    )

    if args.data_dir:
        data_dir = Path(args.data_dir)
        if not data_dir.is_absolute():
            data_dir = Path.cwd() / data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
    else:
        base = REPO_ROOT / "data"
        base.mkdir(parents=True, exist_ok=True)
        data_dir = Path(tempfile.mkdtemp(prefix="interview-", dir=str(base)))
    business_db = data_dir / "recruit.sqlite"
    checkpoint_db = data_dir / "checkpoints.sqlite"

    answers = _load_interview_answers(args)
    settings = load_settings()
    bundle, config_cache = resolve_runtime_bundle(
        settings, business_db_path=business_db, config_dir=getattr(settings, "config_dir", None)
    )
    provider = _create_provider(settings, bundle=bundle)
    interview_id = (args.interview_id or "").strip() or f"iv-{_uuid.uuid4().hex[:8]}"
    trace_base = f"cli-{interview_id}"

    async with InterviewService(
        settings,
        bundle=bundle,
        config_cache=config_cache,
        provider=provider,
        business_db_path=business_db,
        checkpoint_db_path=checkpoint_db,
    ) as svc:
        store = svc.store
        assert store is not None
        if args.question_set_id:
            row = None
            if args.application_id:
                row = await store.get_question_set(
                    args.question_set_id, args.application_id, int(args.run_version or 1)
                )
            else:
                for run in reversed(await store.list_runs()):
                    app_candidate = str(run.get("application_id") or "")
                    if not app_candidate:
                        continue
                    for cand in await store.list_question_sets(app_candidate):
                        qs_cand = cand.get("question_set") or {}
                        if str(qs_cand.get("id") or cand.get("id") or "") == args.question_set_id:
                            row = cand
                            break
                    if row is not None:
                        break
            if row is None:
                raise InterviewValidationError(
                    f"题单不存在: {args.question_set_id}",
                    code="QUESTION_SET_NOT_FOUND",
                    http_status=404,
                )
            qs_doc = row.get("question_set") or {}
            if str(qs_doc.get("status") or "") != "locked":
                raise InterviewValidationError(
                    f"题单未锁版（status={qs_doc.get('status')}）：必须先锁版再创建面试",
                    code="QUESTION_SET_NOT_LOCKED",
                    http_status=400,
                )
            app_id = str(args.application_id or row.get("application_id") or "")
            qset_id = args.question_set_id
            run_version = int(args.run_version or row.get("run_version") or 1)
        else:
            try:
                found = await _discover_locked_question_set(store, args.application_id)
            except LookupError as exc:
                raise InterviewValidationError(
                    str(exc), code="QUESTION_SET_NOT_LOCKED", http_status=400
                ) from exc
            app_id = found["application_id"]
            qset_id = found["question_set_id"]
            run_version = int(args.run_version or found["run_version"])
        if not app_id:
            raise InterviewValidationError("缺少 application_id", code="APPLICATION_ID_REQUIRED", http_status=400)

        start_res = await svc.start(
            interview_id,
            app_id,
            args.persona,
            qset_id,
            run_version=run_version,
            total_turns_max=args.total_turns_max,
            trace_id=f"{trace_base}:start",
        )
        rounds: list[dict[str, Any]] = []
        view: dict[str, Any] = svc.result_view(start_res)
        idx = 0
        max_loops = int(view.get("total_turns_max") or 12) + 2
        while view.get("status") not in ("awaiting_hr", "completed") and idx < max_loops:
            entry = answers[idx % len(answers)]
            idx += 1
            res = await svc.submit_answer(
                interview_id,
                entry["answer"],
                early_end=bool(entry.get("early_end", False)),
                skip_evaluation=bool(entry.get("skip_evaluation", False)),
                trace_id=f"{trace_base}:turn{idx}",
            )
            view = svc.result_view(res)
            turn_info = view.get("turn") or {}
            rounds.append(
                {
                    "turn_no": turn_info.get("turn_no"),
                    "action": turn_info.get("action"),
                    "plan_valid": turn_info.get("plan_valid"),
                    "plan_source": turn_info.get("plan_source"),
                    "plan_reasons": turn_info.get("plan_reasons") or [],
                    "reply": turn_info.get("reply") or "",
                    "answered_question_id": turn_info.get("question_id") or "",
                    "status": view.get("status"),
                    "next_question": view.get("current_question"),
                    "evaluation": turn_info.get("evaluation"),
                }
            )
            if view.get("status") == "awaiting_answer" and view.get("error"):
                # 结构化错误（不伪装成功）；可重试/恢复
                break

        final_status = str(view.get("status") or "")
        hr_view: dict[str, Any] | None = None
        report_payload: dict[str, Any] | None = None
        exit_code = _INTERVIEW_EXIT_OK
        if final_status == "awaiting_hr":
            reason = str(args.hr_reason or "").strip()
            # 仅「通过」允许空理由；待定/淘汰缺失或空白统一输入错误（写库前拒绝）
            if args.hr_decision in ("待定", "淘汰") and not reason:
                raise InterviewValidationError(
                    f"{args.hr_decision}必须填写非空理由（--hr-reason 不可为空）",
                    code="HR_REASON_REQUIRED",
                    http_status=422,
                )
            hr_res = await svc.submit_hr_decision(
                interview_id,
                args.hr_decision,
                reason,
                operator=args.hr_operator,
                trace_id=f"{trace_base}:hr-decide",
            )
            hr_view = svc.result_view(hr_res)
            view = hr_view
            final_status = str(view.get("status") or "")
            if final_status != "completed":
                exit_code = _INTERVIEW_EXIT_NOT_FINAL
        elif final_status != "completed":
            exit_code = _INTERVIEW_EXIT_RUNTIME
        try:
            report_payload = await svc.get_report(interview_id)
        except InterviewServiceError:
            report_payload = None
        final_view = await svc.get_interview(interview_id)

    if report_payload is None and exit_code == _INTERVIEW_EXIT_OK:
        exit_code = _INTERVIEW_EXIT_RUNTIME

    hr_decision = final_view.get("hr_decision")
    if not isinstance(hr_decision, dict) and hr_view is not None:
        # 待定/未终局：如实回显本次 HR 决策（final=False），不伪装为已终局
        hr_decision = {
            "decision": args.hr_decision,
            "reason": str(args.hr_reason or ""),
            "final": final_status == "completed",
            "pending_rounds": int(hr_view.get("pending_rounds") or 0),
        }
    summary: dict[str, Any] = {
        "ok": exit_code == _INTERVIEW_EXIT_OK,
        "exit_code": exit_code,
        "interview_id": interview_id,
        "application_id": app_id,
        "question_set_id": qset_id,
        "persona_snapshot": final_view.get("persona_snapshot") or {},
        "status": final_status,
        "turn_count": final_view.get("turn_no"),
        "total_turns_max": final_view.get("total_turns_max"),
        "rounds": rounds,
        "hr_decision": hr_decision,
        "report": (report_payload or {}).get("final_report") if report_payload else None,
        "report_summary": (
            {
                k: (report_payload or {}).get(k)
                for k in (
                    "recommendation",
                    "average_score",
                    "hr_decision",
                    "hr_reason",
                    "hr_operator",
                    "hr_decided_at",
                )
            }
            if report_payload
            else None
        ),
        "data_dir": str(data_dir),
        "db": {"business": str(business_db), "checkpoint": str(checkpoint_db)},
    }
    return exit_code, summary


def _print_interview_human(summary: dict[str, Any]) -> None:
    out = sys.stdout
    out.write("=== AI 招聘助手 · 场景二面试（Mock LLM，无 Key）===\n")
    ps = summary.get("persona_snapshot") or {}
    out.write(
        f"interview_id={summary.get('interview_id')} application_id={summary.get('application_id')} "
        f"question_set_id={summary.get('question_set_id')}\n"
    )
    out.write(
        f"persona={ps.get('persona_id')} version={ps.get('persona_version')} "
        f"prompt_hash={ps.get('prompt_hash')} locked={ps.get('persona_locked')}\n"
    )
    out.write(f"status={summary.get('status')} turns={summary.get('turn_count')}/{summary.get('total_turns_max')}\n")
    for r in summary.get("rounds") or []:
        q = (r.get("next_question") or {}).get("question") if isinstance(r.get("next_question"), dict) else ""
        out.write(
            f"\n--- 第 {r.get('turn_no')} 轮 ---\n"
            f"action={r.get('action')} plan_valid={r.get('plan_valid')} source={r.get('plan_source')} "
            f"reasons={r.get('plan_reasons') or []}\n"
            f"面试官：{(r.get('reply') or '')[:200]}\n"
        )
        if q:
            out.write(f"下一题：{str(q)[:120]}\n")
    hr = summary.get("hr_decision") or {}
    if hr:
        out.write(f"\nHR 终局决策：{hr.get('decision')}（理由：{hr.get('reason')}）\n")
    rs = summary.get("report_summary") or {}
    if rs:
        out.write(
            f"终评报告：recommendation={rs.get('recommendation')} average_score={rs.get('average_score')} "
            f"hr_decision={rs.get('hr_decision')} hr_reason={rs.get('hr_reason')}\n"
        )
    report = summary.get("report") or {}
    if report:
        dims = report.get("dimension_scores") or {}
        out.write("维度分：" + "，".join(f"{k}={v}" for k, v in dims.items()) + "\n")
        out.write(f"优势：{report.get('strengths')}\n")
        out.write(f"风险：{report.get('risks')}\n")
        out.write(f"未充分考察：{report.get('unexamined_items')}\n")
        out.write(f"下一轮建议：{report.get('next_round_suggestions')}\n")
    out.write(f"\n数据目录：{summary.get('data_dir')}\n退出码：{summary.get('exit_code')}\n")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="recruit",
        description="AI 招聘助手 MVP 最小入口（M0：场景一筛选 + 试题生成，Mock LLM 可离线演示）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    demo = sub.add_parser("demo", help="运行场景一最小演示（Mock LLM，无需 API Key）")
    demo.add_argument(
        "--use-golden-sample",
        action="store_true",
        help="使用金标样例（jd-ai-agent 强档简历）作为演示输入；M0 默认即金标样例，此参数保留为 Makefile/文档接口",
    )
    demo.add_argument("--jd", default=DEFAULT_JD, help="JD JSON 文件路径（默认金标 jd-ai-agent）")
    demo.add_argument("--resume", default=DEFAULT_RESUME, help="简历 .md 文件路径（默认金标 res-jd-ai-agent-01）")
    demo.add_argument("--application-id", default="demo-app-001", help="application_id（同一数据目录下勿重复使用未完成线程）")
    demo.add_argument("--decision", default="通过", choices=DECISIONS, help="HR 挂起时提交的决策（默认 通过）")
    demo.add_argument("--reason", default="Demo: 证据充分，进入面试", help="HR 决策理由（必填语义）")
    demo.add_argument("--rerun-from", default=None, choices=("match_draft", "extract_profile"), help="可选：从某阶段重跑")
    demo.add_argument("--data-dir", default=None, help="SQLite 数据目录（省略时在 data/ 下新建临时演示目录，可重复运行）")
    demo.add_argument("--json", action="store_true", help="输出机器可读 JSON 摘要")

    sc = sub.add_parser("screen", help="批量筛选：1 个 JD × N 份简历（默认金标 3 份）端到端运行")
    sc.add_argument("--jd", default=DEFAULT_JD, help="JD JSON 文件路径（默认金标 jd-ai-agent）")
    sc.add_argument(
        "--resume",
        action="append",
        default=None,
        help="简历文件路径（可重复；省略时使用金标 3 份：01/05/09）",
    )
    sc.add_argument("--decision", default="通过", choices=DECISIONS, help="HR 挂起时提交的决策（默认 通过）")
    sc.add_argument("--reason", default="Screen: 证据充分，进入面试", help="HR 决策理由（必填语义）")
    sc.add_argument("--rerun-from", default=None, choices=("match_draft", "extract_profile"), help="驳回时可选的 Rerun 起点")
    sc.add_argument("--data-dir", default=None, help="SQLite 数据目录（省略时在 data/ 下新建临时目录）")
    sc.add_argument("--json", action="store_true", help="输出机器可读 JSON 摘要")

    cs = sub.add_parser("config-sync", help="配置同步唯一写入口（先写库 → 后失效 L1/bundle）")
    cs.add_argument("--root", default=None, help="配置目录（默认 CONFIG_DIR 或仓库 config/）")
    cs.add_argument("--db", default=None, help="业务 SQLite 路径（默认设置 DATABASE_URL 对应路径）")
    cs.add_argument(
        "--with-personas",
        action="store_true",
        help="同时同步场景二人设资产（core:interview + persona:<id>）并失效 persona bundle",
    )
    cs.add_argument("--json", action="store_true", help="输出机器可读 JSON")

    iv = sub.add_parser("interview", help="运行场景二面试（Mock 非交互脚本，≥6 轮并产出终评报告）")
    iv.add_argument("--application-id", default=None, help="申请 ID（省略时自动从业务库探测最近已锁版题单）")
    iv.add_argument("--question-set-id", default=None, help="已锁版题单 ID（省略时自动探测；未锁版/不存在将报错退出）")
    iv.add_argument("--run-version", type=int, default=None, help="申请运行版本（默认题单所属版本）")
    iv.add_argument("--interview-id", default=None, help="面试 ID（默认自动生成）")
    iv.add_argument("--persona", default="friendly_hr", help="人设 ID（白名单：strict_tech_director/friendly_hr/structured_hiring_manager）")
    iv.add_argument("--answers-file", default=None, help="回答脚本文 JSON 文件（字符串数组或 {answer, early_end} 对象数组）")
    iv.add_argument("--answers-json", default=None, help="回答脚本 JSON 字符串（与 --answers-file 二选一）")
    iv.add_argument("--hr-decision", default="通过", choices=("通过", "待定", "淘汰"), help="HR 终局决策（默认 通过）")
    iv.add_argument(
        "--hr-reason",
        default=None,
        help="HR 决策理由（通过允许省略；待定/淘汰必填，缺失或空白退出码 2 + HR_REASON_REQUIRED）",
    )
    iv.add_argument("--hr-operator", default="hr", help="HR 操作人标识")
    iv.add_argument("--total-turns-max", type=int, default=None, help="覆盖最大轮次（默认取 config/interview.yaml 的 12）")
    iv.add_argument("--data-dir", default=None, help="SQLite 数据目录（须已有已锁版题单，除非使用 --question-set-id）")
    iv.add_argument("--json", action="store_true", help="输出机器可读 JSON")

    vg = sub.add_parser("validate-golden", help="校验金标样本集（3 JD × 10–15 份）")
    vg.add_argument("--strict", action="store_true", help="严格模式：3 JD、每 JD 强/中/弱、全局 11 类覆盖")
    vg.add_argument("--root", default=str(REPO_ROOT / "tests" / "fixtures" / "golden"), help="金标根目录")
    vg.add_argument("--json", action="store_true", help="输出 JSON")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _ensure_utf8_stdio()
    args = _build_parser().parse_args(list(argv) if argv is not None else None)

    if args.command == "config-sync":
        from scripts.config_sync import main as config_sync_main

        cargv: list[str] = []
        if args.root:
            cargv += ["--root", args.root]
        if args.db:
            cargv += ["--db", args.db]
        if getattr(args, "with_personas", False):
            cargv.append("--with-personas")
        if args.json:
            cargv.append("--json")
        return int(config_sync_main(cargv))

    if args.command == "validate-golden":
        from scripts.validate_golden import main as validate_main

        vargv = ["--root", args.root]
        if args.strict:
            vargv.append("--strict")
        if args.json:
            vargv.append("--json")
        return int(validate_main(vargv))

    if args.command == "interview":
        from app.engine.interview_service import InterviewServiceError

        try:
            code, summary = asyncio.run(_run_interview(args))
        except InterviewServiceError as exc:
            code = 2 if int(getattr(exc, "http_status", 400) or 400) < 500 else 3
            err = {
                "ok": False,
                "exit_code": code,
                "error": {
                    "code": str(getattr(exc, "code", "INTERVIEW_ERROR")),
                    "message": str(exc),
                    "retryable": bool(getattr(exc, "retryable", False)),
                },
            }
            if args.json:
                print(json.dumps(err, ensure_ascii=False))
            else:
                print(f"INTERVIEW FAILED [{err['error']['code']}]: {exc}", file=sys.stderr)
            return code
        except Exception as exc:  # noqa: BLE001 - CLI 顶层错误转为退出码与非零证据
            code = _INTERVIEW_EXIT_INPUT if isinstance(exc, (ValueError, FileNotFoundError)) else _INTERVIEW_EXIT_RUNTIME
            if args.json:
                print(json.dumps({"ok": False, "exit_code": code, "error": {"code": type(exc).__name__, "message": str(exc), "retryable": False}}, ensure_ascii=False))
            else:
                print(f"INTERVIEW FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
            return code
        if args.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            _print_interview_human(summary)
        return code

    if args.command == "screen":
        try:
            code, summary = asyncio.run(_run_screen(args))
        except Exception as exc:  # noqa: BLE001 - CLI 顶层错误转为退出码与非零证据
            if args.json:
                print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
            else:
                print(f"SCREEN FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps({"ok": code == 0, **summary}, ensure_ascii=False, indent=2))
        else:
            _print_screen_human(summary)
        return code

    if args.command == "demo":
        try:
            code, summary = asyncio.run(_run_demo(args))
        except Exception as exc:  # noqa: BLE001 - CLI 顶层错误转为退出码与非零证据
            if args.json:
                print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
            else:
                print(f"DEMO FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps({"ok": code == 0, **summary}, ensure_ascii=False, indent=2))
        else:
            _print_demo_human(summary)
        return code

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
