# 性能 v2 A2 独立验收报告（候选 0dba699）

> 评审角色：独立复评人（evaluator-fresh）
> 评审对象：分支 `feature/perf-v2-a2`，提交 `0dba69981f5af0cc49bf89240c201066a1adcba4`（worktree `D:\PythonProject\AI_meeting_perf_v2_a2`）
> 基线：main = `e91fe6b`（候选基于 A1 合并后 main，尚未合并 A2）
> 日期：2026-12-21
> 结论：**变更请求**（P0=0 / P1=2 / P2=2；真实 `.env` 端到端与阶段 1 SLO **未验收**）

## 1. 核验范围与环境

- 分支状态：`HEAD == origin/feature/perf-v2-a2 == 0dba699`；`main == origin/main == e91fe6b`；A2 worktree 工作树干净；`main..HEAD` 41 files +4216/-149。
- 测试环境：Windows PowerShell + 项目 `.venv`（Python 3.12）；TEMP/TMP 指向可写目录；`PYTHONDONTWRITEBYTECODE=1`；E2E 使用 `M3_E2E_RUN_ROOT` 隔离目录与真实 Chromium + Mock 后端（`server.mjs` 未设 `SCREENING_JOBS_MODE`，走默认 `worker` 模式）。
- 边界：本报告只覆盖自动化 Mock 契约/集成测试与浏览器 Mock E2E；**不构成真实 `.env` + 真实 LLM/Redis/MinIO 端到端验收**，不构成阶段 1 SLO 验收。评审未改 A2 代码，未 merge/commit/push。

## 2. 自动化门禁实测

| 检查项 | 命令/方式 | 实际结果 | 结论 |
| --- | --- | --- | --- |
| 测试收集 | `pytest --collect-only -q` | `906 tests collected in 4.12s`（README 数值 906 一致） | 通过 |
| 全量 pytest | `pytest -o addopts="" -q -p no:cacheprovider` | `906 passed, 2 warnings in 257.46s (0:04:17)`，EXIT=0 | 通过 |
| A2 定向 6 文件 | `tests/test_screening_jobs_db.py tests/test_screening_job_api_matrix.py tests/test_screening_job_decision_precheck.py tests/test_screening_job_recovery.py tests/test_screening_job_cancel.py tests/test_screening_job_worker.py` | `24 passed, 1 warning in 8.26s` | 通过 |
| 前端类型检查 | `vue-tsc --noEmit` | exit 0 | 通过 |
| 前端构建 | `vite build` | exit 0，构建成功（3.18s） | 通过 |
| Playwright E2E | `node node_modules/@playwright/test/cli.js test`（11 tests，1 worker） | `11 passed (1.5m)`，E2E_EXIT=0；scenario-one 2、scenario-two 3、zz-quality 5、zzz-hr-resume-viewer 1 | 通过 |
| 文档一致性 | `python scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致` | 通过 |
| diff 卫生 | `git diff --check` | 干净（exit 0） | 通过 |

全量 2 个 warning（与候选自报「1 个」不一致）：
1. 既有 `fitz` FutureWarning（`tests/test_parser_m1.py::test_parse_md_txt_docx_pdf_all_parsed`）。
2. 新增 `PytestUnhandledThreadExceptionWarning`（`tests/test_screening_job_worker.py::test_worker_stop_is_graceful_and_cancels_pollers`：aiosqlite `_connection_worker_thread` 报 `RuntimeError: Event loop is closed`）——P2。

## 3. 独立探针（关键证据）

探针方式：worker 模式（`screening_jobs_mode="worker"`、`screening_worker_count=1`、heartbeat=1s、lease=10s），`SlowMock` 每次 LLM 调用延迟 0.25s，隔离 SQLite + checkpointer，经 TestClient 走真实 API/engine/worker 链路；应用编号 `app-retry-probe`。探针临时文件已清理。

观测序列：

| 步骤 | 调用 | 观测结果 |
| --- | --- | --- |
| 1 | `POST /api/screenings` | `202 {status: queued, job_id: "sj:app-retry-probe:v1:screen:c8d766cf", stage: ""}` |
| 2 | 轮询 `GET /api/screenings/app-retry-probe?run_version=1` | `status=running, stage=starting → extract` |
| 3 | `POST /api/screenings/app-retry-probe/cancel?run_version=1` | `200 {status: cancelling, job_status: running, stage: extract}` |
| 4 | 轮询详情 | `{status: pending, stage: cancelled, job_id: null, review_stage: preliminary}` |
| 5 | 检查 `screening_runs`/列表与 checkpoint | 列表行 `{status: cancelled, stage: cancelled, screening_job_id: sj:app-retry-probe:v1:screen:c8d766cf}`；checkpoints/writes 共 36 行（线程已进图） |
| 6 | 同 app 重试 `POST /api/screenings`（同 job_id/resume_doc_id） | **409 `SCREENING_EXISTS`「申请 app-retry-probe 已存在运行状态」** |

### P1-1 取消后重试被 409 `SCREENING_EXISTS` 阻塞

- 事实：取消在 `extract` 阶段生效（job 落 `cancelled`，列表正确显示 cancelled），但同 app/version 重试请求被拒绝 409；行为覆盖「已进入图执行后被取消/中断的筛选」。
- 根因：`app/api/app.py` 的 `POST /api/screenings` 预检（约 L1140–L1191）在 active 任务检查之后直接以 `snap is not None and snap.values` 判定「已存在运行状态」返回 409；未区分上一 `screen` 任务已 `failed`/`cancelled` 且没有终态 `screening_runs` 行、仅有部分 checkpoint 的情形。
- 影响：`web/src/views/CandidatesView.vue:275-293` 的 `handleRetryScreening` 正是对新幂等键重新调用 `POST /api/screenings`；runbook §5 规定 `error`/`cancelled` 行提供「重试」。当前所有已进图后取消/失败的筛选，前端「重试」都会报 409，恢复路径断链。
- 修复建议：预检仅对「活跃任务、已有终态/可交付 run、或存在旧终态业务决策」返回冲突；上一 `screen` 任务为 failed/cancelled 且无终态 run 时允许重试（清理/重置该线程 checkpoint，或由 engine 以显式重置语义启动），同时保留 `Idempotency-Key` 幂等与 `IDEMPOTENCY_CONFLICT` 语义。
- 验收断言：取消/失败后同 app 重试返回 202，任务最终产出 `awaiting_hr`（或有报告终态）；活跃任务/终态 run 的 409 契约保持不变；新增 API + 真实 engine 集成用例覆盖。

### P1-2 运行中取消后详情接口与列表状态不一致，报告页进入错误态

- 事实：取消后 `GET /api/screenings/app-retry-probe?run_version=1` 返回 `{status: "pending", stage: "cancelled", job_id: null, review_stage: "preliminary"}`；同一时刻列表返回 `status: "cancelled"`。详情与列表互相矛盾。
- 根因：运行中取消时 `engine.start` 已先写入 `status=pending` 的 `screening_runs` 行；`app/api/app.py` 的 `GET /api/screenings/{application_id}`（约 L1366–L1470）在 `view is not None` 分支仅对 active 或 `failed` 任务做 overlay，不覆盖 `cancelled`；列表分支对 `failed/cancelled` 且 `terminal_run=false` 做了 overlay，因此两者口径分裂。
- 影响：前端 `ReportDetailView.vue:125-131` 的 `isJobActive`（status/job_status 均非活跃）与 `isJobCancelled`（仅认 `status === "cancelled"`）均为 false；`L760-780` 因此进入「匹配报告尚未生成，请稍后刷新或检查筛选运行状态」错误态；`L989` 的已取消任务面板不会展示。runbook §3 对「已取消无 run 时返回 cancelled」的语义在「已写 pending run 行」的取消路径上未兑现。
- 修复建议：统一列表与详情的任务态投影规则：当 run 行尚未处于可交付终态（`awaiting_hr`/`completed`/`rejected_by_hr`/`rejected_hard_gate`/`needs_manual_education`/`unqualified`/`error` 等）且最近任务为 `failed`/`cancelled` 时，详情必须返回 `status=error/cancelled`、`job_id`、`job_status`、`stage`、`progress`、`cancel_requested`。
- 验收断言：运行中取消后 GET 详情与列表状态一致（`cancelled`）、含任务 id；报告页显示「任务已取消」专用面板而非错误态；终态 run 不受任务 overlay 影响。新增 API + 前端/E2E 用例覆盖。

## 4. P2 非阻塞发现

| 编号 | 发现 | 证据 | 建议 |
| --- | --- | --- | --- |
| P2-1 | 测试覆盖缺口：取消/重试只覆盖 manager/DB 层；API 矩阵用 `_seed_job` 直接插行，未经过真实 engine；E2E 未覆盖 A2 取消/重试/恢复/题单生成中状态 | `tests/test_screening_job_cancel.py`、`tests/test_screening_job_api_matrix.py`、`web/e2e` 相对 main 无改动；独立探针暴露 P1-1/P1-2 | 补 API + 真实 engine 的取消→详情/重试集成用例与浏览器 E2E |
| P2-2 | 全量 warning 实际 2 个（候选自报 1 个），新增 aiosqlite 线程告警 | `test_worker_stop_is_graceful_and_cancels_pollers` 的 `PytestUnhandledThreadExceptionWarning: Event loop is closed` | 修正 worker 关停测试的连接/事件循环清理顺序，消除线程告警 |
| P2-3 | 真实 `.env` + 真实 LLM/Redis/MinIO 端到端未执行；阶段 1 SLO（接单入队 P95≤1s、端到端 P50≤基线+10%）无真实 HTTP 测量 | 仅 Mock 自动化与 TestClient 探针；无真实隔离库筛选记录 | 按 runbook §8 在隔离数据目录执行并留脱敏验收记录；SLO 用 ≥10 次真实样本统计 |

补充核对：
- 决策通过/驳回 202、待定/淘汰同步 200、题单生成中状态等主要路径由既有 scenario-one 浏览器 E2E 在默认 worker 模式下通过（Mock 后端），但未单独覆盖取消/恢复矩阵全部分支。
- A1 遗留 P2 清单（runbook §9）：全量回归包含 A1 37 条定向用例且全部通过；本轮未发现 A1 回归。

## 5. 未验收边界

| 项 | 状态 |
| --- | --- |
| 真实 `.env` + 真实 LLM/Redis/MinIO 端到端（筛选/取消/重启恢复/决策/题单） | 未验收 |
| 阶段 1 SLO：接单 P95≤1s、端到端 P50≤基线+10% | 未验收 |
| 多 worker（默认 2）并发下取消竞态、租约接管、强杀进程启动恢复真实场景 | 未验收 |
| A2 新增前端状态（排队/阶段/取消/重试/题单生成中）真实 `.env` 浏览器走查 | 未验收 |
| 真实简历/PII 样本与数据脱敏验收 | 未验收 |

## 6. 结论

**变更请求**：自动化门禁全绿（906 passed / A2 定向 24 / check_docs PASS / vue-tsc 0 / vite build 0 / Playwright 11 passed），但独立探针在真实 API/engine/worker 链路发现 2 个 P1——
1. 取消后重试被 409 `SCREENING_EXISTS` 阻塞（预检 `snap.values` 未排除上一任务 failed/cancelled 且无终态 run）；
2. 运行中取消后详情返回 `status=pending`、`job_id=null` 与列表 `cancelled` 不一致（详情 overlay 遗漏 cancelled），报告页进入错误态。

P1 修复并复测通过、真实 `.env` 端到端与阶段 1 SLO 验收完成前，**不建议合并 main**。

> 军令状口径：证据化交付优先于面子上线；两条 P1 不关闭，不签字。
