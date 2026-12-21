# A2 异步筛选任务队列 · 真实 `.env` 端到端验收记录 001

- 验收对象：`feature/perf-v2-a2 @ 7a77f80`（代码基线同 `perf-v2-a2-candidate-2`；归档复评 002 的 `fce88f2` 与本记录、runbook 修补均为文档提交，未改运行时代码）
- 真实链路环境：主仓 `.env` 真实配置（`LLM_MODE=real`、真实模型/Redis 配置），**未打印/未提交 `.env` 与任何 Key**；为隔离业务数据，通过本地启动器在不打印值的前提下把主仓 `.env` 加载进进程，并设置 `DATABASE_URL` / `CHECKPOINT_DB_PATH` / `LOCAL_OBJECT_DIR` 指向 `data/_a2_real_20261221/`（主仓 `data/` 下，gitignored）。启动器、驱动与落盘证据仅在本机 `data/_a2_real_20261221/`，不入库。
- 服务：`127.0.0.1:8003` 单进程 uvicorn，`--app-dir` 指向 A2 worktree；`GET /api/health`：`status=ok`、`mode=real`、`llm_mode=real`、`config_cache.l2_backend=redis`、`l2_status=enabled`、`degraded=false`。
- 真实对象与样本：用户本机真实 PDF 简历 1 份（仅本机、不打印/不提交，记录中不含姓名/路径/正文/原文件名） + 本分支金标 JD `tests/fixtures/golden/jd-ai-agent/jd.json`（`job_id=jd-ai-agent`）。
- 验收范围：A2 的异步入队、运行期取消、取消态详情/列表一致性、取消后重试、真实 LLM 完成至 `awaiting_hr`、报告可读、重复 POST 409。
- **环境边界（不包装）**：本机 `.env` 中 MinIO 端点被启动器置空，走本地对象存储回退（`object_store.backend=local/fallback=true`）；RAG 为显式降级哈希检索（`rag.degraded=true, backend=local_seed, embedding_backend=hash, reranker_backend=hash, indexed_count=0`）；本次**未验收** MinIO 真实对象写入、BGE-M3/Milvus 真实检索、真实浏览器 UI、阶段 1 多样本 SLO、多 worker 并发/强杀恢复、HR 决策/题单/面试真实链路。

## 结论

**通过（真实 `.env` 筛选链路中 A2 新增能力范围）**：入队 202、运行中取消→`cancelling`→`cancelled`、详情/列表一致、取消后同 app 重试 202 新任务并真实 LLM 完成至 `awaiting_hr`、报告 HTTP 200、重复 POST 409 均已实测。阶段 1 SLO 仅单样本入队耗时，不构成 P50/P95 验收；其余边界见上。

## 1. 真实筛选 + 运行中取消 + 重试（`app-a2e2e-001`）

### 1.1 时间线与任务状态（`screening_jobs` 数据库行）

| 阶段 | job_id | status | stage | created_at (UTC) | cancel_requested_at (UTC) | finished_at (UTC) |
| --- | --- | --- | --- | --- | --- | --- |
| 首次筛选（被取消） | `sj:app-a2e2e-001:v1:screen:a54aa795` | `cancelled` | `cancelled` | 07:49:40 | 07:49:41 | 07:49:47 |
| 同 app 重试 | `sj:app-a2e2e-001:v1:screen:4abb0930` | `succeeded` | `done` | 07:49:47 | — | 07:51:47 |

- 首轮在运行期间（约 07:49:41）请求取消，07:49:47 在节点边界落 `cancelled`，**没有** `screening_runs` 行、没有 `match_reports` 行、没有 `hr_decisions` 行；job 行保留了旧任务 `cancelled`。
- 同 app 再次 `POST /api/screenings` 返回 **202** 并生成**新 job** `...4abb0930`（与旧 job 不同），最终 `succeeded`/`done`。
- 说明：app-001 首轮创建/取消的 HTTP 响应码与毫秒数、以及重试 POST 的 202 响应与耗时，在驱动脚本中因列表索引缺陷未完整落盘；上表状态来自数据库持久化行，取消 API 的响应码/耗时与详情/列表一致性由 `app-a2e2e-002` 的实测补齐（见 §2）。
- 本地落盘说明：`e2e_result.json` 中 `report_total=null`、`report_dimensions_count=0`、`app2_list_item=null` 系驱动脚本取错嵌套层/列表键；正确报告值取自 `summary.json`（`data.report` 嵌套层）与数据库/接口响应，不构成行为缺口。

#### 证据更正与字段口径（W2 P2-1/P2-4 清尾）

- 原始 `e2e_result.json` 为历史落盘证据，保持原样不重写、不伪造；其中 `report_total`/`report_dimensions_count`/`report_suggestion`/`app2_list_item` 为驱动脚本取错层级/列表键所得 null/0，**不作为验收依据**。
- 正确口径以 `summary.json` + 隔离库 `recruit.sqlite` 交叉核对为准：报告 `total=57.9`、`dimensions=11`、`decision_suggestion=待定`；`app-a2e2e-002` 列表项 `status=cancelled`、`stage=cancelled`、`screening_job_id` 与详情一致。
- 本地驱动/汇总脚本已修正：报告字段从 `data.report` 读取，列表从 `data.screenings` 读取，详情/列表一致性比较 `screening_job_id`；离线 fixture 验证可重算出非空 `total=57.9`、11 维、列表 `cancelled`。
- `app-a2e2e-001` 重试 POST 的 202 与毫秒数当时未落盘：其重试产生新 job 并由 `screening_jobs` 行（`succeeded`/`done`）与 `screening_runs.awaiting_hr` 确认；202 契约由 `app-a2e2e-002` 实测（7.2ms）与自动化用例补足，不补造历史字段。
- 本地 `summary.json` 已脱敏：`report_hard_gate.span` 移除 `quote`/`doc_id` 正文与文档标识，仅保留 `evidence_id`/`field`/位置/`sha256`/`quote_len` 等定位元数据。PII 扫描已扩展覆盖姓名、文件名/路径、邮箱、手机号、身份证样式、常见 API Key 前缀、JSON 内 Key 值及 `quote`/`doc_id` 键；负样例 fixture 能触发报错。
- 字段口径更正：`summary.json` 原 `app1_llm_step_count=5` 已改名为 `app1_token_step_row_count=5`（“带 token 的 step 行数”），并新增 `app1_llm_call_count=7`（按 `skill` 列逗号分隔统计 LLM skill 调用次数）；文档继续按“7 次 LLM 调用 / 5 个带 token 的 step 行”表述。

### 1.2 重试运行阶段观测（`GET /api/screenings/app-a2e2e-001?run_version=1` 轮询）

`resume_extract` → `match_score` → `repair` → `aggregate` → `blue_team` → `match_score`（蓝军二次复核）→ `blue_team` → `done`；连接耗时约 83.8s（重试 job 总墙钟 120s，含首个驱动脚本退出后的执行时间）。

### 1.3 终态、报告与步骤证据

- 终态：`GET /api/screenings/app-a2e2e-001` → `200`，`status=awaiting_hr`、`stage=done`、`review_stage=final`；`screening_runs` 1 行：`status=awaiting_hr`、`total=57.9`、`decision_suggestion=待定`。
- 报告：`GET /api/screenings/app-a2e2e-001/report?run_version=1` → `200`，响应 `data.report` 内 `total=57.9`、`decision_suggestion=待定`、`dimensions` 11 维（9 个 `scored`，含降级后仍为 `scored` 的 d10；d08/d09 为 `optional_missing`）、`hard_gate.status=passed`（学历等级 master ≥ 岗位 bachelor），`flags` 含 `reflection_triggered`/`reflection_unresolved`/`evidence_repair_started:d03,d10`/`evidence_downgraded:d10` 等。
- `match_reports` 表为 0 行、`hr_decisions` 为 0 行符合当前设计（落表在 HR 决策后的持久化节点；报告内容由创建结果/图快照及 `/report` 返回）。
- `step_runs`：**app-001 共 11 行，全部 `mode=real`**（本库合计 13 行 = app-001 11 行 + app-002 2 行）；app-001 为 7 次 LLM skill 调用（5 个带 token 的 step 行，match_draft 与首次 blue_team_reflect 各合并 2 次 skill 调用），累计 **84,177 tokens**。注：本地 `summary.json` 使用 `app1_token_step_row_count=5` 表示“带 token 的 step 行数”，`app1_llm_call_count=7` 表示 LLM 调用次数；

| step 行 | skill（实际调用） | prompt_version | tokens | latency_ms | error |
| --- | --- | --- | --- | --- | --- |
| `ingest_parse` | `ingest-parse`（确定性） | deterministic | 0 | 0.661 | 空 |
| `extract_profile` | `extract-profile` | `extract-profile@v0.2` | 5,644 | 11,364.114 | 空 |
| `hard_filter` | —（确定性） | — | 0 | 0.133 | 空 |
| `match_draft` | `resume-extract` + `match-score` | `match-score@v0.2` | 32,641 | 53,650.514 | 空 |
| `evidence_verify`（首次） | — | — | 0 | 3.165 | 空 |
| `repair_evidence` | `repair-evidence` | `match-evidence-repair@v0.2` | 14,025 | 15,711.651 | 空 |
| `evidence_verify`（修复后） | — | — | 0 | 4.232 | 空 |
| `aggregate_score` | — | — | 0 | 1.810 | 空 |
| `blue_team_reflect`（首次） | `blue-team-review` + `match-score` | `blue-team-review@v0.1` | 23,705 | 31,530.395 | 空 |
| `blue_team_reflect`（二次） | `blue-team-review` | `blue-team-review@v0.1` | 8,162 | 7,430.800 | 空 |
| `hr_gate` | —（中断） | — | 0 | 0.123 | `interrupted`（人工门正常语义） |

- 唯一 `error` 是 `hr_gate` 的 `interrupted`（LangGraph 人工门中断的正常语义），无 `LLM_EMPTY_OUTPUT`/`LLM_TRUNCATED`/`resume_extract_failed`/schema 重试追加；真实模型 `deepseek-flash`，均 `mode=real`，无静默回退。
- 重复提交：重试完成后对同 `app-a2e2e-001` 再次 `POST /api/screenings`（新 `Idempotency-Key`）→ **409**，错误码 **`SCREENING_EXISTS`**。
- 列表：`GET /api/screenings?application_id=app-a2e2e-001` → `200`，`data.screenings` 1 条，`status=awaiting_hr`、`review_stage=final`。

## 2. 运行中取消与详情/列表一致性（`app-a2e2e-002`）

- `POST /api/screenings`（同 JD/同真实简历、新 `app-a2e2e-002`、新幂等键）→ **202**，入队响应 **7.2 ms**（单样本；非 P50/P95），新 job `sj:app-a2e2e-002:v1:screen:1c62fca8`。
- 取消前详情：`status=running`、`job_status=running`、`stage=starting`、`screening_job_id` 与新 job 一致。
- 运行中 `POST /api/screenings/app-a2e2e-002/cancel` → **200**（6.0 ms），`status=cancelling`、`job_status=running`、`stage=starting`。
- 约 0.33s 后详情：`status=cancelled`、`job_status=cancelled`、`stage=cancelled`、`job_id=sj:app-a2e2e-002:v1:screen:1c62fca8`、`screening_job_id` 同值、`review_stage=preliminary`。
- 列表：`GET /api/screenings?application_id=app-a2e2e-002` → `200`，`data.screenings` 1 条：`status=cancelled`、`stage=cancelled`、`screening_job_id=sj:app-a2e2e-002:v1:screen:1c62fca8`；与详情一致（列表的 `job_id` 为岗位 spec `jd-ai-agent`，任务标识在 `screening_job_id`；两者均一致）。
- 数据库核对：`screening_jobs` 仅 1 行 `cancelled`；`screening_runs` 0 行、`match_reports` 0 行、`hr_decisions` 0 行（无半成品报告/决策）；`step_runs` 2 行：`ingest_parse`（确定性 0.787ms）、`extract_profile`（`error=cancelled`、tokens=0、0.018ms）→ 本次取消在 LLM 调用前生效，**无额外 LLM 费用**。

## 3. 脱敏与写入边界

- `screening_jobs.request_json` 仅含 `job_id`/`resume_doc_id`/`trace_id` 三个键（117 字符），不含简历正文。
- 本记录与落盘的 `e2e_result.json`/`summary.json` 中未出现简历姓名、简历文件名、简历路径、API Key 值或 API Key 环境变量键名字符串；本地 `summary.json` 原 `report_hard_gate.span.quote`/`doc_id` 已在 W2 清尾中移除（仅保留 `sha256`/长度等定位元数据，文件位于本机 gitignored 的 `data/_a2_real_20261221/`，未入库、未在复评文档中输出）。仍保留未检查项：未对全部服务访问日志做逐行 PII 扫描，未打开/打印 `.env`；真实 PDF 与隔离 SQLite/MinIO 回退对象仅留本机 `data/_a2_real_20261221/`（gitignored）。

## 4. 覆盖矩阵

| 验收项 | 实测 | 结论 |
| --- | --- | --- |
| 真实 `.env` 模式生效（非 Mock 回落） | `/api/health` `mode=real`/`llm_mode=real`；`step_runs` 全 `mode=real`；真实 LLM 调用 84,177 tokens | 通过 |
| 入队 202 秒回 | `app-a2e2e-002` 202 / 7.2ms（单样本） | 通过（单样本） |
| 运行中取消 → cancelling → cancelled | `app-002` 200 / 6.0ms → 0.33s cancelled；`app-001` job 行 07:49:41→07:49:47 | 通过 |
| 取消态详情/列表一致 | `app-002` 两者 `cancelled`、stage `cancelled`、`screening_job_id` 同值 | 通过 |
| 取消后同 app 重试 | `app-001` 旧 job cancelled → 新 job `4abb0930` 202 → `awaiting_hr`。 | 通过 |
| 真实 LLM 完成至报告 | `awaiting_hr`/`review_stage=final`、`/report` 200、11 维、total 57.9、hard_gate passed；仅 `hr_gate interrupted` | 通过 |
| 重复 POST 409 | `app-001` → 409 `SCREENING_EXISTS` | 通过 |
| 取消无半成品报告/决策 | `app-002` runs/reports/decisions 均 0 行 | 通过 |
| 脱敏 | request_json 三键；结果 JSON 无姓名/文件名/路径/Key 名，但本地 `summary.json` 含证据引文与 `doc_id`（已披露、未入库）；未做全字段/全日志 PII 扫描 | 通过（范围见 §3） |
| 阶段 1 SLO（P50/P95、端到端 P50≤基线+10%） | 仅 1 个入队样本 7.2ms、1 次完整重试 120s；无多样本统计 | **未验收** |
| 多 worker 并发/启动恢复/强杀租约恢复实跑 | 未运行（单进程真实运行） | **未验收** |
| 真实浏览器 UI 取消/重试走查 | 未运行（接口级真实链路；浏览器 E2E 为 Mock 后端） | **未验收** |
| 失败任务（error）后真实重试链路 | 本次重试来自 `cancelled` 任务，未真实触发失败任务后再重试 | **未验收** |
| LLM 调用进行中取消 | 本次取消在 `extract_profile` LLM 调用前生效；未实测调用中途收到取消请求的边界行为 | **未验收** |
| MinIO 真实对象写入、BGE-M3/Milvus 真实 RAG | 本次启动器置空 MinIO、RAG 为 hash 显式降级 | **未验收** |
| HR 决策/题单生成/面试真实链路 | 本次停在 `awaiting_hr` | **未验收** |

## 5. 运维发现（已在 `perf-v2-a2-runbook-001.md` §8 修补）

- `app/core/settings.py` 以代码所在 worktree 的 `REPO_ROOT` 查找 `.env`；仅在主仓当前目录用 `--app-dir` 启动 A2 worktree 而没有 worktree 根 `.env` 时，进程会**静默回落 `mock`**（本轮首次启动即复现，已立即停止并改用加载主仓 `.env` 的启动器重跑；那次 mock 启动未产生任何真实/验收数据）。
- 因此 runbook §8 已补充 `mode/llm_mode=real` 启动前核对与 `.env` 加载口径；真实自测若由用户在 worktree 手动起服务，需确保 worktree 根有 `.env` 或由启动器加载，且不打印/不提交 `.env`。
