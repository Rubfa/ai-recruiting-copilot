# 性能 v2 A2（异步筛选任务队列）候选实现 runbook 与验收清单

> 分支：`feature/perf-v2-a2`（候选，**尚未合并 main**）。
> 范围：`screening_jobs` 表/索引 + 单进程 asyncio worker（测试默认 inline）+ 202 异步 API 契约 + 状态覆盖矩阵 + 决策预检/幂等/恢复/取消/关停 + 前端排队/阶段/生成中/取消/重试状态。
> A2 不换模型、不改 Prompt、不改 `screening_runs` schema；真实 `.env` + 真实 LLM 验收由用户本人按隔离数据目录执行，未执行前记为**未验收**；自动化 Mock 结果不等于真实 E2E。

## 1. 部署与运行约束（必须遵守）

- **只允许单 uvicorn 进程**：worker 为进程内 asyncio 任务（默认 2 个，`SCREENING_WORKERS` 可配 1–8）。**禁止 `--workers N`（N>1）或多实例同时指向同一个业务库**；否则同一 SQLite 会有多个进程内 worker 竞争，虽然数据库有活跃唯一索引/租约 CAS 兜底，但不属于本轮支持的部署形态。
- 阶段 1 不换模型、不降 `max_tokens`、不做阶段模型分层（留待 A3 单独授权与真实 A/B）。
- 优雅关停：`uvicorn ... --timeout-graceful-shutdown 80`（需 ≥ `SCREENING_GRACEFUL_SHUTDOWN_SECONDS`，默认 75s）。SIGTERM 后 lifespan 先 `await job_manager.stop()`：不再认领新任务，已在执行任务走协作式取消检查点安全退出/等待当前节点完成，随后再关闭面试服务与图引擎。
- 环境变量（均有默认值，不写入 `.env`）：

| 环境变量 | 默认 | 说明 |
| --- | --- | --- |
| `SCREENING_JOBS_MODE` | `worker` | `worker` 后台执行；`inline` 仅测试注入（POST 仍在请求内同步执行完），生产不要设 `inline` |
| `SCREENING_WORKERS` | `2` | 进程内 worker 数，clamp 到 1–8 |
| `SCREENING_JOB_HEARTBEAT_SECONDS` | `10` | 执行中任务心跳/续租间隔 |
| `SCREENING_JOB_LEASE_SECONDS` | `30` | 租约时长；租约过期 running 任务由轮询兜底/启动恢复按 CAS 接管 |
| `SCREENING_GRACEFUL_SHUTDOWN_SECONDS` | `75` | 关停等待上限；须 ≤ uvicorn `--timeout-graceful-shutdown` |

## 2. 数据与真相源

- 新增表 `screening_jobs`（`BUSINESS_TABLES` 18 张；`screening_runs` 仍为 17 张冻结表之一，其 CHECK 未改、**不允许写 `cancelled`**）。
- 列：`job_id`(PK)、`application_id`、`run_version`、`action`(`screen`/`decision_pass`/`decision_reject`)、`status`(`queued`/`running`/`succeeded`/`failed`/`cancelled`)、`stage`、`progress_json`、`error_code`、`error_message`、`idempotency_key`、`idempotency_scope`、`request_hash`、`request_json`、`attempt`、`recovery_count`、`cancel_requested_at`、`lease_until`、`heartbeat_at`、`trace_id`、`created_at`、`started_at`、`finished_at`、`updated_at`。
- 索引：
  - `idx_screening_jobs_active` UNIQUE `(application_id) WHERE status IN ('queued','running')`：同申请同刻仅一个活跃任务；
  - `idx_screening_jobs_idem` UNIQUE `(idempotency_scope, idempotency_key) WHERE idempotency_key IS NOT NULL`；
  - `idx_screening_jobs_status` `(status, updated_at)`。
- `request_json` 不存简历原文：screen 请求只存 `job_id`/`resume_doc_id`/`trace_id`；decision 请求存决策载荷与 `trace_id`。简历正文执行时从对象存储读取。
- **不在入队时写 `screening_runs`**；业务状态仍由现有 LangGraph/`ScreeningEngine` 写入；`screening_jobs` 是任务进度/取消/恢复的唯一真相，最后做终态投影核对（不重新调用 LLM）。

## 3. API 契约（阶段 1）

- `POST /api/screenings`：预检 404/422/409 保持同步；通过后 **202 + `job_id` + `application_id` + `run_version` + `status`/`stage`/`review_stage=preliminary`**。支持 `Idempotency-Key` 头（同 key+同请求体返回原任务并标 `idempotent: true`；同 key 不同请求体 → 409 `IDEMPOTENCY_CONFLICT`）。
- `POST /api/decisions`：
  - **通过/驳回** → **202 + `job_id` + 状态**（支持 `Idempotency-Key`，同 key 不同请求体 409 `IDEMPOTENCY_CONFLICT`）；
  - **待定/淘汰** → 保持同步 200（不创建 `screening_jobs` 行）；
  - 预检同步错误：不存在 → 404 `SCREENING_NOT_FOUND`；活跃任务 → 409 `SCREENING_JOB_ACTIVE`；只读终态（硬门槛等）→ 409 `SCREENING_NOT_ACTIONABLE`；`rejected_by_hr`/`completed` 等只读 → 409 `RUN_READ_ONLY`；有 run 但无快照/未停留在 `hr_gate` interrupt → 409 `SCREENING_NOT_ACTIONABLE`。
- `POST /api/screenings/{application_id}/cancel`：queued → 立即 `cancelled`；running → 只写 `cancel_requested_at`，API 投影 `cancelling`，执行到节点/Skill 边界抛 `ScreeningJobCancelled` 后落 `cancelled`；若已到业务终态/awaiting_hr 则终态优先，job 落 `succeeded` 且 `progress.cancel_ignored="terminal_wins"`；无活跃任务 → 409 `SCREENING_NOT_ACTIONABLE`；完全不存在 → 404 `SCREENING_NOT_FOUND`。
- `GET /api/screenings`（列表）：合并 run 行与任务行；同 application+run_version 优先展示活跃任务态/失败取消任务态；无 run 行的排队/执行中/失败/取消首筛也可见；字段保留现有列表字段并补 `status`（含 `queued`/`running`/`cancelling`/`cancelled`/`error`）、`stage`、`progress`、`review_stage`、`screening_job_id`、`task_job_id`、`action`、`job_status`、`error_code`/`error_message`；`job_id` 仍为 JD 岗位编号（兼容现有过滤），按 `job_id` 过滤同时匹配 `screening_job_id`。
- `GET /api/screenings/{application_id}`：排队/运行中/取消中/失败/已取消无 run 时也返回 200（含 `status`/`stage`/`progress`/`job_id`(任务 id)/`screening_job_id`/`review_stage=preliminary`/`cancel_requested`）；终态仍保持原有状态与 404 语义；终态 `review_stage=final`。
- `GET /api/screenings/{application_id}/report`：活跃任务期间 409 `REPORT_NOT_READY`；就绪后 200 并带 `review_stage=final`；终态无报告仍 404。
- `GET /api/question-sets/{application_id}`：无题单但存在活跃 `decision_pass` 任务，或 run 已 `completed` 且尚无锁版题单（且最近 `decision_pass` 任务非 failed/cancelled）→ 200 `{status:"generating", question_sets: []}`；已锁版 → 200 `{status:"ready", question_sets: [...]}`；否则 404 `QUESTION_SET_NOT_FOUND`。
- `GET /api/question-sets/{application_id}/export`：生成中或未锁版 → 409 `QUESTION_SET_NOT_READY`；否则原导出逻辑。
- `GET /api/screenings/{application_id}/events`：活跃任务/失败取消任务即使无 run/snapshot 也不 404；增加 `type=job` 事件（job_id/action/job_status/status/stage/progress/时间）及缺失时的 `type=stage`；`status` 与 `latest_status` 均为任务态/运行态映射。

## 4. 启动恢复与取消语义

启动时（`job_manager.start()`）扫描所有 `running` 任务，按 `attempt` CAS 认领（`recovery_count+1`），按恢复决策表执行，**不重复调用 LLM / 不重复写业务终态**：

| 快照/业务现状 | 恢复动作 |
| --- | --- |
| screen 线程无 state | 检查取消请求后重新 `engine.start` 一次 |
| screen 快照停在 `hr_gate` interrupt | 只补 `record_awaiting_hr_run` 投影（重试 ≤2），不重跑图；仍失败 → job `failed` `PROJECTION_FAILED` |
| screen 快照已终态、业务行缺失 | 按快照 `upsert_run` 补投影一次；不重跑图 |
| screen 快照终态且 `reject_outcome=conflict` | job `failed`，`error_code=RUN_VERSION_CONFLICT`，**绝不标 succeeded** |
| 快照非终态且无 interrupt | 先检查取消，再 `engine.continue_run` 续跑一次 |
| decision_reject 旧 run 已 `rejected_by_hr` 且新版本 run 存在 | 直接成功收尾（幂等，不重复 resume） |
| decision_pass 旧 run 已 `completed` 且题单已锁版 | 直接成功收尾（幂等） |
| decision 快照仍在 `hr_gate` interrupt | 先检查取消，再 `engine.resume` 一次 |
| 运行中 `cancel_requested_at` 且尚未到业务终态 | 协作式取消落 `cancelled`，不写新业务决策/题单 |
| 已到业务终态（awaiting_hr/completed 等）后收到取消 | 终态优先：投影保留，job 落 `succeeded` 且记录 `cancel_ignored=terminal_wins` |

协作式取消检查点：`app/services/job_cancel.py` 的 ContextVar + `wrap_node_with_recorder` 节点前后 + `SkillRegistry.invoke` handler 前后。

## 5. 前端状态

- 候选人列表：排队/运行中/取消中显示状态与中文阶段（`stage`），每 2s 静默刷新；活跃行提供「取消」，`error`/`cancelled` 行提供「重试」。列表加载对活跃/取消状态跳过 `/report` 请求，避免 404/409 控制台噪音。
- 匹配报告页：无报告且任务排队/执行/取消中显示任务状态卡片（状态、阶段、进度条、刷新、取消、返回）；无报告且任务已取消/失败时显示「任务已取消」或错误态专用面板，不显示「匹配报告尚未生成」；有报告且活跃任务显示顶部运行中横幅并禁用重复决策（按钮 `isActionable` 为 false）；自动每 1.5s 刷新直到终态。提交通过/驳回后进入后台处理态并自动刷新；驳回等待任务完成后自动切到新版本；409 `SCREENING_JOB_ACTIVE` 有明确错误提示。
- 题单详情页：`status=generating` 显示生成中面板并每 1.5s 自动刷新，完成后显示锁版题单；取消/失败后经后端 404 语义进入空态。
- 题单列表页：展示生成中横幅（可点进详情），自动 2s 刷新。
- 面试 SSE 重连修复：`Last-Event-ID: <turn>.start` 或 `<turn>.<seq>` 重连不再用同 id 重发 `turn_start`，只补该轮后续 `reply_chunk`；`<turn>.complete` 跳过整轮。

## 5.1 复评 P1/P2 返修口径（2026-12-21）

- **可重试首筛（P1-1）**：同 `(application_id, run_version)` 上一轮 `screen` 任务为 `failed`/`cancelled`（或运行行 `status=error`）且不存在可交付终态（`awaiting_hr`/`completed`/`rejected_by_hr`/`rejected_hard_gate`/`needs_manual_education`/`unqualified`）与 interrupt 时，再次 `POST /api/screenings` 返回 202；worker 在执行前清理旧 checkpoint 线程（`engine.reset_thread`）与可重试残留运行行/旧报告，然后重新 `engine.start`。已有可交付终态或活跃任务仍按 409 `SCREENING_EXISTS` / `SCREENING_JOB_ACTIVE` 拒绝。
- **取消态投影一致性（P1-2）**：列表与详情对非终态运行行的最近 `failed`/`cancelled` 任务使用同一覆盖规则，详情返回 `status=cancelled|error`、`job_id`、`job_status`、`stage`，前端展示「本次后台任务已取消」而非「匹配报告尚未生成」。
- **取消按钮请求方法**：前端 `cancelScreening` 显式使用 `POST`（与 `POST /api/screenings/{app}/cancel` 对齐）。
- **同秒任务排序**：`screening_jobs.created_at` 为秒级精度，`get_latest_screening_job`/`list_screening_jobs` 以 `rowid DESC` 兜底，避免同一秒内取消→重试时随机 `job_id` 决定“最新任务”。
- **测试补齐**：新增 `tests/test_screening_job_real_cancel_retry.py`（真实 `ScreeningEngine` + 真实 checkpointer + worker 模式：运行中取消 → 详情/列表一致 → 同 app 重试至 awaiting_hr → 重复 POST 仍 409）；`tests/test_screening_job_api_matrix.py` 新增 failed 任务清理旧 error 投影后重试成功、活跃任务仍 409 `SCREENING_JOB_ACTIVE` 用例；新增浏览器 E2E `web/e2e/zzzz-a2-jobs.spec.ts`（候选人列表取消运行中任务 → 出现重试按钮并重新提交；直接打开取消态报告详情页展示「任务已取消」面板且不出现「匹配报告尚未生成」）；`test_worker_stop...` 用例补 `store.close()`，消除 `PytestUnhandledThreadExceptionWarning`。

## 6. SLO 口径（阶段 1）

- 阶段 1 仅承诺：**接单（入队）P95 ≤ 1s** + **端到端 P50 ≤ 基线 +10%**（基线取 A1 真实 `.env` 实测；不得用 Mock 数字替代）。
- 阶段 2 目标（真实多份样本统计后再验收）：首筛 P50 ≤ 45s / P95 ≤ 70s；题单 P50 ≤ 25s / P95 ≤ 40s；面试单轮 P50 ≤ 8s / P95 ≤ 15s。

## 7. 自动化验证命令（Mock/SQLite，不代表真实 E2E）

使用项目 venv 或隔离 shim（本机若 `.venv` 临时目录异常，用 TMP 指向可写目录）：

```powershell
pytest tests/test_screening_jobs_db.py tests/test_screening_job_api_matrix.py tests/test_screening_job_decision_precheck.py tests/test_screening_job_recovery.py tests/test_screening_job_cancel.py tests/test_screening_job_worker.py tests/test_screening_job_real_cancel_retry.py -q
pytest --collect-only -q   # 909 tests
pytest -q                  # 全量
python scripts/check_docs_consistency.py
git diff --check
```

前端（依赖可用时）：

```powershell
cd web
npm run typecheck
npm run build
npm run e2e
```

> 本机 A2 候选验证记录见独立复评/门禁输出；真实 `.env` + 真实 LLM 真实链路证据见 `perf-v2-a2-real-e2e-001.md`（未验收项以该文档列明边界为准）。

## 8. 真实 `.env` 端到端验收步骤

前置同 A1 runbook：在隔离数据目录、指定独立端口（如空闲端口 `8003`，不触碰 8000/8010 服务）、不打开/打印 `.env`、不提交真实简历。

> **`.env` 查找口径（必须核对）**：`app/core/settings.py` 按代码所在 worktree 的 `REPO_ROOT` 查找 `.env`；只在主仓当前目录加 `--app-dir` 而 worktree 根没有 `.env` 时，进程会静默回落 `mock`。真实 E2E 必须让进程实际加载 `.env`（由用户手动把 `.env` 放到该 worktree 根，或使用不打印任何值的启动器加载主仓 `.env`），启动后先核对 `GET /api/health` 的 `mode` 与 `llm_mode` 均为 `real`，否则本次结果不得记为真实端到端验收。`.env` 不提交、不打印内容。

1. 启动服务（单进程，不要加 `--workers`）：

```powershell
Set-Location "D:\PythonProject\AI_ meeting"
& "D:\PythonProject\AI_ meeting\.venv\Scripts\python.exe" -m uvicorn app.main:app --app-dir "D:\PythonProject\AI_meeting_perf_v2_a2" --host 127.0.0.1 --port 8001 --timeout-graceful-shutdown 80
```

2. 界面/接口走查：
   - 上传 1–2 份真实简历并开始筛选：`POST /api/screenings` 应在 1s 内返回 202 + `job_id`（记录响应时间）；前端立即进入排队/阶段展示；刷新页面后阶段/状态不丢；等待 `awaiting_hr` 后自动出报告，无假分/占位分。
   - 点击通过：202 后报告页显示生成中横幅，题单详情页显示生成中并在完成后自动出锁版题单；导出 JSON/MD 成功。
   - 另起一份简历：筛选运行中点击取消，确认状态进入 `cancelling` 并在节点边界落 `cancelled`（无半成品报告/决策）；同刻检查 `GET /api/screenings/{app}?run_version=1` 与 `GET /api/screenings`，两者均为 `cancelled` 且带任务 `job_id`/`stage`；打开报告页显示「任务已取消」专用面板，不出现「匹配报告尚未生成」；回到候选人列表点击「重试」，确认 `POST /api/screenings` 返回 202 新任务并可正常走到 `awaiting_hr` 与报告（重复 POST 仍 409）。再验证失败任务重试（若首轮筛选失败且无终态可交付 run，重试可清理旧投影并成功）与终态/活跃任务 409 冲突；再测试停止服务重启后的启动恢复（可选：强杀进程后重启，观察 `recovery_count` 与投影恢复，不重复生成已终态数据）。
   - 检查日志/响应不含简历原文或 API Key；`screening_jobs.request_json` 不含简历正文。
3. 记录指标：入队响应时间 P50/P95、端到端耗时、是否出现 `cancelling` 卡死/重复投影/409 误门控；结果写入验收记录（区分 Mock 自动化与真实 E2E）。

## 9. 显式收尾清单（A1 遗留 P2，A2 验收前必须逐项核对）

| A1 遗留项 | 处理位置 | 状态 |
| --- | --- | --- |
| P2-1 README “默认行为不变”口径 + 默认真实 max_tokens 下发范围 | `README.md` / A1 runbook 已记录 | 已随 A1 e91fe6b 清理文档口径；真实截断仍需真实 `.env` 验收 |
| P2-2 重试/修复 usage 累计 | `app/services/metrics.py` 等 A1 返修 | 已修（以 A1 复评 002 记录为准），A3 成本基线需引用累计语义 |
| P2-3 未知 purpose fail-closed / `max_tokens_source` | `app/core/llm_budget.py` A1 返修 | 已修（以 A1 复评 002 记录为准） |
| P2-4 stage_tracker entry 有界清理 | `app/core/stage_tracker.py` A1 返修 + A2 监听器注销 | 已修 |
| P2-5 config_sync fail-closed 自动化用例 | A1 返修测试 | 已补 |

> 说明：本 A2 候选不重新修改 A1 已合入代码；上表依据 A1 复评 `docs/reviews/perf-v2-a1-real-e2e-review-002.md` 的闭环项在 A2 验收时复核，若发现回归立即记录为 A2 缺陷。