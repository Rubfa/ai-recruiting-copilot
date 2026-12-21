# A2 真实 `.env` 端到端证据 · 独立复评报告 001

- 复评对象：`feature/perf-v2-a2 @ 3abeb53`（代码基线 `7a77f80` = tag `perf-v2-a2-candidate-2`；文档提交 `fce88f2`、`3abeb53`）
- 基线：`HEAD == 3abeb53`、worktree 干净；`main == e91fe6b`（未合并）；`3abeb53` 仅改 2 个文档文件（`perf-v2-a2-real-e2e-001.md`、`perf-v2-a2-runbook-001.md`），未改运行时代码
- 复评方式：只读核对文档、`data/_a2_real_20261221/` 下 `e2e_result.json` / `summary.json`、`recruit.sqlite`（SQLite `mode=ro`）以及本地驱动/收尾/汇总脚本；未重跑真实 LLM、未读取或打印 `.env`、未修改业务代码/文档；真实服务 8003 已停止，因此报告/列表结论以落盘 JSON + 数据库行 + 汇总脚本逻辑交叉核对为准
- 脱敏：本报告不记录简历姓名、文件名、路径、正文或 API Key；只引用任务/申请编号、状态、时间戳、计数与 token 数

## 结论

**通过**（真实 `.env` 筛选链路中 A2 新增能力范围）。P0 = 0，P1 = 0，P2 = 4（证据落盘与文档精度类，非阻塞）；真实 `.env` 取消→重试→`awaiting_hr`、取消态详情/列表一致、重复 POST 409 的结论成立，可签收 A2；合并 `main` 仍待用户明确确认。

## 证据矩阵（独立只读复核）

| 验收项 | 证据来源与方式 | 实际观察 | 结论 |
| --- | --- | --- | --- |
| 真实模式生效 | `summary.json.health` + `step_runs.mode` | `status=ok`、`mode=real`、`llm_mode=real`、Redis L2 enabled；全部 `step_runs`（含 app-001 11 行、app-002 2 行）`mode=real`；真实模型 `deepseek-flash` | 通过 |
| 环境降级如实披露 | `summary.json.health` + 文档 §环境边界/§4 | `object_store=local/fallback=true`；`rag.degraded=true`、`hash/hash`、`indexed_count=0`；文档与覆盖矩阵均明确列为未验收 | 通过 |
| app-001 取消→重试 job 行 | `screening_jobs`（3 行） | app-001 首 job `cancelled`/`cancelled`（07:49:40→07:49:47，`cancel_requested_at=07:49:41`）；重试 job `succeeded`/`done`（07:49:47→07:51:47） | 通过 |
| 重试到达 `awaiting_hr` 与报告 | `screening_runs`、`e2e_result.json`、`summary.json` | `screening_runs` 1 行 app-001 `awaiting_hr`、`total=57.9`、`decision_suggestion=待定`；`/report` 200；报告 11 维（9 scored、d08/d09 optional_missing）、`hard_gate passed`（master ≥ bachelor）、7 个 flags | 通过 |
| step_runs 与 LLM 用量 | 只读 SQL 按 app 聚合 | app-001 11 行全部 `mode=real`，7 次带 token 的 LLM skill 调用（5 个 step 行），合计 **84,177 tokens**，唯一 error 为 `hr_gate interrupted`；app-002 2 行（`ingest_parse` + `extract_profile error=cancelled`，0 token） | 通过 |
| app-002 取消、详情/列表一致、无半成品 | `e2e_result.json` + `summary.json` + DB | `POST /api/screenings` 202（7.2ms）→ running/starting；cancel 200（6.0ms）→ `cancelling`；0.33s 后详情 `cancelled`/stage `cancelled`/`review_stage=preliminary`；`summary.json` 列表匹配项同为 `cancelled` 且 `screening_job_id` 同值；DB app-002 job 1 行 cancelled，runs/match_reports/hr_decisions 均 0 行 | 通过 |
| 重复 POST 409 | `e2e_result.json` | `duplicate_post_http=409`、`duplicate_post_error_code=SCREENING_EXISTS` | 通过 |
| 写入边界/脱敏 | `screening_jobs.request_json`、提交内容、落盘 JSON | 3 条 job 的 `request_json` 均为 3 键（`job_id`/`resume_doc_id`/`trace_id`）、117 字符；`3abeb53` 仅 2 个文档文件；文档中无简历姓名、简历文件名、简历路径、`.pdf` 文件名 | 通过（范围见 P2-2） |
| 文档与门禁 | `check_docs_consistency.py` | `PASS: 6 份文档口径一致` | 通过 |

## 对 5 项审查要点的回答

### ① app-001 首轮创建/取消 HTTP 与毫秒未落盘：P2，不是 P1

- 结论仍成立：app-001 的两个 job 行、`cancel_requested_at`、终态、重试 job 的新旧 job_id、`screening_runs` 与 `total=57.9` 均由持久化 DB 行独立复核；app-002 实测补足了同一端点的 `202`（7.2ms）与 `cancel 200`（6.0ms）→ `cancelled`（0.33s）；重复 409 已落盘；A2 自动化用例覆盖 API 矩阵与真实引擎取消/重试。因此缺失毫秒/首轮响应码不构成产品行为缺口，不应升为 P1。
- 但证据落盘有 3 处需要修正（P2-1）：① 文档只披露了首次创建/取消的 HTTP 与毫秒缺失，`app-001` 重试 POST 的 **202 与耗时同样不在 `e2e_result.json`**（`retry_status`/`retry_elapsed_ms` 字段不存在），而 §1.1/§4 仍写“返回 202”；建议改为“重试产生新 job 并由 DB/终态确认，202 契约由 app-002 实测 + 自动化用例补足”，或补一次短样本落盘。② `e2e_result.json` 中 `report_total=null`、`report_dimensions_count=0`、`report_suggestion=null`（驱动脚本读的是外层 `data`，报告实际嵌套在 `data.report`）、`app2_list_item=null`（脚本取 `data.items`，实际列表键为 `data.screenings`）；正确值只存在于 `summary.json`（`report_total=57.9`、11 维、app-002 列表 `cancelled`）。文档引用了正确结论，但未披露 `e2e_result.json` 的这些矛盾字段，建议在文档标注或重新生成该文件，避免后续读者误判。③ 文档 §1.3 写“step_runs 11 行”，DB 合计为 13 行（app-001 11 + app-002 2）；建议明确作用域。

### ② MinIO 置空与 RAG 降级：已如实披露

- `summary.json.health` 与文档头部“环境边界”、§4 覆盖矩阵均明确写明 local fallback 与 hash 降级，并把“MinIO 真实对象写入、BGE-M3/Milvus 真实 RAG”列为 **未验收**；未发现把降级包装成真实链路的表述。**通过**。

### ③ `.env` worktree 查找口径：已说明

- `perf-v2-a2-runbook-001.md` §8 已补充：进程按代码所在 worktree 的 `REPO_ROOT` 查找 `.env`，仅在主仓 cwd 加 `--app-dir` 会静默回落 `mock`；要求启动后先核对 `/api/health` 的 `mode`/`llm_mode=real`。文档 §5 同步记录该运维发现及“mock 启动未产生验收数据”的处置。该口径与 `app/core/settings.py` 实现一致。**通过**。

### ④ 未验收边界：基本完整，建议补 1 项

- 已列出：阶段 1 SLO 多样本统计（仅 1 个 7.2ms 入队样本）、多 worker 并发/强杀租约恢复、真实浏览器 UI 走查、MinIO/BGE-M3/Milvus、HR 决策/题单/面试链路、服务访问日志逐行 PII 扫描（仅核对落盘结果与 `request_json`）。这些均标为 **未验收**，范围诚实。
- 建议补充列明：**失败任务（`error`）重试链路真实运行未验收**（本轮真实链路只验证了取消后重试；失败清理旧投影后重试仅有 Mock/自动化用例）；以及**取消发生在进行中的真实 LLM 调用期间**未单独留证（app-002 在 LLM 调用前取消，0 token）。

### ⑤ 夸大或不实陈述：未发现产品行为夸大；有 P2 文档精度问题

- 结论口径（“通过”限定于真实 `.env` 筛选链路中 A2 新增能力范围）与实测证据匹配；未验收项均未写成通过；降级环境未包装。
- P2 文档精度：a) §1.1 “脚本在记录取消后退出”与现存 `drive`/`finish` 脚本时间线无法完全复核（`finish_a2_real.py` 以新的 `result` 覆盖了 `e2e_result.json`，前序响应字段因此丢失），建议不覆盖前序证据文件并准确描述缺失字段；b) 见 P2-1/P2-2。

## 非阻塞发现（P2，共 4 条）

1. **P2-1 证据落盘不一致/缺失（非阻塞）**：`e2e_result.json` 的 `report_total=null`、`report_dimensions_count=0`、`app2_list_item=null` 为驱动脚本取错嵌套层/列表键所致，正确值见 `summary.json` 与 DB；app-001 重试 202/耗时也未落盘。建议标注/重生成或修正文档表述。
2. **P2-2 PII 检查与表述范围（非阻塞，W2 已清尾）**：落盘本地 `summary.json` 的 `report_hard_gate.span.quote` 曾保留 48 字符简历证据引用及 `doc_id`（未提交、未出现在复评文档与提交中）；脚本 PII 检查已扩展为姓名/文件名/路径/正文片段/邮箱/电话/证件号/API Key 值/常见 Key 前缀，并对负样例报错；W2 已移除本地 `summary.json` 的 `quote`/`doc_id` 并改为只保留定位元数据与哈希。文档措辞统一为“未出现 API Key 值或 API Key 环境变量键名字符串”。
3. **P2-3 边界清单与作用域（非阻塞）**：`step_runs` 11 行应写明“app-001”；未验收边界建议补充“失败任务重试真实链路”“LLM 调用进行中取消”。
4. **P2-4 收尾记录（非阻塞）**：`summary.json` 的 `app1_llm_step_count=5` 实际是“带 token 的 step 行数”（LLM skill 调用为 7 次），文档已正确写成 7 次调用/5 个 step 行；建议字段名或注释对齐，避免误读。

## 签收建议

- 真实 `.env` 筛选链路（入队 202、运行中取消、取消态一致、取消后重试、`awaiting_hr`/报告、重复 409、脱敏边界）证据充分，**通过**；P2 项不影响签收结论，建议随文档修正处理。
- A2 合并前自动化门禁见 `perf-v2-a2-review-002.md`（P0=0/P1=0/P2=1）；`main` 仍未合并，合并动作待用户明确确认。
- 未验收项保持 **未验收**，不得用本次真实链路结果包装为阶段 1 SLO、多 worker 恢复、真实浏览器或 MinIO/RAG 验收。
