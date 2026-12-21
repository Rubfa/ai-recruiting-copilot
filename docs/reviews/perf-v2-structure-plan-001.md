# 响应时间 v2 + 结构梳理 详细实施方案（待评审）

> 日期：2026-12-21
> 状态：方案稿（未实施；未提交；待用户确认后交实现方按候选 commit 推进）
> 结论词表（唯一）：通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收
> 数据来源：`data/recruit.sqlite` 真实 `.env` 运行产生的 `step_runs`、`screening_runs`、`interview_messages`；源码只读核对（HEAD `f4b97a3` 附近；主工作区存在 candidate-8 未提交 WIP，本方案未触碰）
> 口径提醒：本方案的自动化验收全部是 **Mock 契约/回归**；真实时延与真实 E2E 必须由用户在真实 `.env` 下单独验收，不得用 Mock/离线数字包装。

---

## 0. 一句话目标

| 线 | 目标 | 优先级 |
| --- | --- | --- |
| 线 A：响应时间 v2 | 单份简历真实筛选从「同步卡 60–75s」变为「立即排队、可看阶段进度、后台完成」；真实阶段时延按实测基线明显下降（目标见 §2.0，待拍板） | P0（用户当前最痛） |
| 线 B：代码结构梳理 | 不改行为地降低维护成本：合并重复 helper、拆 `graph.py`/`app.py` 巨型函数、渐进拆巨型 Vue 视图 | P1（A 的队列/状态改完后做，避免文件冲突） |
| 线 C：测试卫生 | 合并重复 test helper、清理源码字符串断言类低价值测试（先清单后改） | P2（可与 A 线并行、文件域不冲突时做） |

**明确不做**：不改评分公式/阈值/证据回验口径；不拆 langgraph 图（场景一 16 节点 / 23 边，场景二 12 节点 / 2 interrupt 冻结）；不删有效测试、不降低覆盖；不改 API 既有字段/错误码语义（新增异步状态字段除外，需用户拍板）；不引入新依赖/新服务；不读/打印 `.env` 与密钥；不把真实简历/PII 写入代码、日志、文档、提交；不与主工作区 candidate-8 WIP 混提交。

---

## 1. 实测基线与现状证据

### 1.1 真实时延（真实 `.env` + 真实 LLM，脱敏）

| 阶段 / 指标 | 实测值 | 证据 |
| --- | --- | --- |
| 筛选：ingest_parse | 12 ms | `step_runs` app-17eea070 v1（2026-12-21 11:43–11:44 本地） |
| 筛选：extract_profile | 6.57 s / 5202 tok | 同上 |
| 筛选：hard_filter | 1 ms | 同上 |
| 筛选：match_draft（技能计量=`resume-extract,match-score` 合并，内部黑洞） | **60.19 s** / 36854 tok | 同上 |
| 筛选：evidence_verify / aggregate | 11 ms / 1 ms | 同上 |
| 筛选：blue_team_reflect | 8.70 s / 10511 tok | 同上 |
| 筛选：hr_gate | 0.3 ms | 同上 |
| **单份简历创建筛选→awaiting_hr 合计** | **75.49 s**（同步阻塞在这个 HTTP 请求里） | 同上；另一份真实样本 app-c3a1f328 v1 合计 74.7 s（extract 5.79s / match_draft 54.24s / blue 14.65s） |
| HR 通过→题单锁定 | **48.24 s**（question_gen 23548 tok） | app-c3a1f328 v1 同一 run（到题单锁定约 123 s） |
| 面试：单轮墙钟（3 轮） | 约 11.7 s / 28.7 s / 6.5 s | 面试 iv-cd1bd6e88f 的 `interview_messages` 时间戳 |
| 面试分阶段均值：analyze / plan / compose / evaluate | 7.54 s / 1.85 s / 2.40 s / 4.45 s | 同上（analyze 单轮最高 16.08 s；evaluate 单轮最高 7.28 s） |

根因判断（仅按已观测数据与源码）：
1. **同步阻塞**：`POST /api/screenings` 在请求线程内 `await engine.start(...)` 直到 `hr_gate` interrupt（`app/api/app.py:1060` 起、`app/engine/service.py:246` 起），单次 60–75 s 无阶段进度；`POST /api/decisions` 的「通过」在请求线程里跑 `question_gen` 48 s 以上（`app/api/app.py:1341`）；面试 `POST /api/interviews/{id}/answers` 同步跑 analyze→plan→compose→evaluate（`app/engine/interview_service.py:928`）。
2. **计量黑洞**：`step_runs` 只在节点结束写（`app/engine/step_recorder.py`），所以 `match_draft` 把 `resume-extract` 与 `match-score` 合并计成 54–60 s，看不到各自耗时/token/模型。
3. **没有按阶段的模型与 token 预算**：`config/settings.yaml` 的 `llm` 只有全局 `timeout_seconds: 60`、`max_retries: 2`、`json_repair_max: 2`；`app/providers/llm.py:40` 的 `LLMRequest` 只有 `purpose / input_data / messages / expected_keys`，没有 `model` / `max_tokens` / `timeout_seconds` 覆盖。
4. **重型阶段**：`match_draft`（`resume-extract` 输出模板 + `match-score`）与 `question_gen`（10 题 × 5/3/1 锚点 + follow_ups）单次输出 token 大（36.9k / 23.5k）；`prompts/resume-extract.jinja2` 7.2 KB、`resume-template-v1.json` 模板冻结（sha `559f489624ea992e4fbf671d5949e9812ae77858819b46e1b2a9d4d9d7585b80`）。

### 1.2 结构与维护性度量（当前源码）

| 文件/符号 | 规模 | 说明 |
| --- | --- | --- |
| `app/engine/graph.py` | 2059 行 | `_make_nodes` L603–1921（1319 行）；hr_gate L1313–1582（270 行）；blue_team_reflect L1119–1310（192 行） |
| `app/api/app.py` | 1845 行 | `create_app` L603–1842（1240 行）；`stream_interview_events` L1608–1793；`get_screening_events` L1240–1335；`upload_resume` L901–994 |
| `app/engine/interview_service.py` | 1448 行 | `submit_answer` L928–1101；`submit_hr_decision` L1136–1321 |
| `app/engine/interview_graph.py` | 1582 行 | 12 节点 / 2 interrupt（冻结契约） |
| `app/skills/scenario1.py` | 1696 行 | `_resume_extract` L880–1017；`_question_gen` L1536–1653；`_build_verified_profile` L713–828；`_repair_evidence` L1195–1332 |
| `app/skills/scenario2.py` | 636 行 | `_analyze_answer` L141–258；`_plan_turn` L264–357；`_compose_reply` L363–441；`_evaluate_answer` L447–597 |
| `app/engine/service.py` | 593 行 | `start` ~L246；`_start_unlocked` L266–321；`_resume_unlocked` L340–410 |
| `web/src/views/InterviewReportView.vue` | 2859 行 | 巨型视图 |
| `web/src/views/ReportDetailView.vue` | 2709 行 | 46 个去重 `data-testid`（E2E 依赖） |
| `web/src/views/InterviewRoomView.vue` | 2623 行 | 巨型视图 |
| `web/src/views/QuestionSetDetailView.vue` | 1626 行 | 巨型视图 |
| `web/src/views/CandidatesView.vue` | 1552 行 | 巨型视图 |

重复 helper（已验证 AST 等价，去 docstring 后函数体一致）：
- `_render_prompt`：`app/skills/scenario1.py:84` / `app/skills/scenario2.py:64`
- `_sha256_text`：`app/core/config_store.py:106` / `app/core/personas.py:95`
- `_clean_state`：`app/engine/service.py:87` / `app/engine/interview_service.py:130`

测试 helper 重复：`_settings` 13 个文件、`_ctx` 9、`_run_cli` 4、`_copy_config` 3、`_make_job` 4、`_resume` 4、`_run_to_awaiting_hr` 2。

---

## 2. 线 A：响应时间 v2（P0）

### 2.0 目标 SLO（建议值，**需用户拍板**；真实 `.env` 验收口径）

| 指标 | 现状基线 | 建议目标 |
| --- | --- | --- |
| `POST /api/screenings` 接单响应 | 60–75 s 同步 | P95 ≤ 1 s（返回 job_id + 状态） |
| 单份简历创建→awaiting_hr（真实） | 74.7–75.5 s | P50 ≤ 45 s，P95 ≤ 70 s（先异步化拿体感，再优化阶段耗时） |
| HR 通过→题单可读（真实） | 48.2 s 同步 | 接口立即返回；可读 P50 ≤ 25 s，P95 ≤ 40 s |
| 面试回答→下一句（真实） | 11.7–28.7 s | P50 ≤ 8 s，P95 ≤ 15 s |
| 终局报告 / HR 终局决策 | 部分同步评估 | 接口 ack P95 ≤ 1 s；评估后台完成后可见 |

> SLO 只作实施目标，不先写进 README 宣称；最终以用户真实 `.env` 的同一份样本/多轮实测为准。

### 2.1 任务队列化：`screening_jobs` + 进程内 worker

**表（新增，`app/core/db.py` 建表/迁移；命名避开业务 `jobs` 表）**

```sql
CREATE TABLE IF NOT EXISTS screening_jobs (
  job_id TEXT PRIMARY KEY,                -- 例：sj:<application_id>:v<run_version>:<action>
  application_id TEXT NOT NULL,
  run_version INTEGER NOT NULL,
  action TEXT NOT NULL CHECK(action IN ('screen','decision_pass','decision_reject')),
  status TEXT NOT NULL CHECK(status IN ('queued','running','succeeded','failed','cancelled')),
  stage TEXT,                             -- 当前阶段：ingest/extract/match/blue_team/hr_gate/question_gen/...
  progress_json TEXT,
  error_code TEXT,
  error_message TEXT,                     -- 必须 redact_text 脱敏
  idempotency_key TEXT,
  request_hash TEXT,
  attempt INTEGER NOT NULL DEFAULT 0,
  recovery_count INTEGER NOT NULL DEFAULT 0,
  lease_until TEXT,
  heartbeat_at TEXT,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  updated_at TEXT NOT NULL
);
-- 同一 application 同时只允许 1 个活跃任务（queued/running）
CREATE UNIQUE INDEX IF NOT EXISTS idx_screening_jobs_active
  ON screening_jobs(application_id) WHERE status IN ('queued','running');
CREATE UNIQUE INDEX IF NOT EXISTS idx_screening_jobs_idem
  ON screening_jobs(idempotency_key) WHERE idempotency_key IS NOT NULL;
```

**约束与规则**
1. **单一真相**：任务/队列状态在 `screening_jobs`；`screening_runs` 继续作为读模型（现有 `upsert_run` / `record_awaiting_hr_run` 逻辑复用，不新增第二套投影写口）。业务状态（`screening_runs.status`、`question_sets`、`match_reports`、`hr_decisions`、`outbox`）仍由现有 graph/engine 写。
2. **幂等**：`Idempotency-Key` 头可选；scope = `application_id + action + run_version`。同 key + 同 `request_hash` → 返回已有 job（200/202 同原状）；同 key + 不同请求体 → 409 `IDEMPOTENCY_CONFLICT`；无 key 时依赖活跃唯一索引：已存在活跃任务 → 409 `SCREENING_JOB_ACTIVE`。**请求体 hash 只覆盖业务字段（排序 JSON），不含 trace_id/时间**。
3. **worker**：进程内 2–3 个 asyncio worker + `asyncio.Queue` 唤醒，另有 1 s 定时 DB 轮询兜底（防入队后进程崩溃/漏唤醒）；任务执行仍走 `engine.start/resume` 与 `run_guard`（同 application/version 串行），不拆图；单 worker 内不并发执行同一 application 的两个任务（唯一索引兜底）。
4. **租约/心跳**：running 时每 10 s 更新 `heartbeat_at` + `lease_until = now + 30s`；节点/阶段边界刷新；过期租约允许恢复。
5. **取消（三选一定死，建议方案 A）**：
   - 仅 `queued` 可立即置 `cancelled`；
   - `running` 置 `cancel_requested`（建议加列或复用 progress），在节点边界/技能调用前检查协作式停止，**不强杀 asyncio / 不删除 checkpoint**；
   - 处置：checkpoint thread 保留可审计，`screening_runs` 标 `cancelled`（需把 `cancelled` 加入状态枚举/读模型与前端映射，或明确不复用 `error`）；不允许半写入的 match_report/question_set 留在读模型。
   - 需用户/lead 拍板是否采用「保留 thread + 读模型 cancelled」；另外两个备选：删除 thread（不推荐，丢失审计）或停在安全点等人工恢复。
6. **启动恢复决策表**（启动时扫 `queued` 与 `running` 且租约过期；无 thread 的 running 也按此表）：

| 业务库/checkpoint 实际状态 | 动作 |
| --- | --- |
| job `queued` | 直接重新入队 |
| job `running`、thread 无任何 state | 重新 `start`（同 application/version，先清理/标记旧 job attempt，写 `recovery_count+1`） |
| job `running`、thread 有值且 snapshot.interrupts 含 `hr_gate` | **只补** `engine.record_awaiting_hr_run(result)` 投影，然后 job 置 succeeded；不得重新 `start` |
| job `running`、thread 非终态且无 interrupt（中断在节点边界） | `await graph.ainvoke(None, config)` 续跑（带 trace_id，run_guard 内），完成后按结果投影 |
| job `running`、thread 已终态 | 按终态收尾（投影/告警）；投影失败重试**不得重新 start** |
| thread 终态为 `reject_outcome=="conflict"`（`RUN_VERSION_CONFLICT`，见 `app/engine/graph.py:1470-1493`，当前未落任何业务库变更） | job 标 `failed`（`error_code=RUN_VERSION_CONFLICT`）+ 读模型写失败/冲突说明；不得标 succeeded |
| 恢复动作本身重复执行 | 必须幂等：同一 job 最多一个 succeeded 终态；以状态 CAS（`UPDATE ... WHERE status='running' AND attempt=?`）认领 |
| 恢复后发现 job 已 cancelled/取消请求 | 不续跑，按取消处置收尾 |

7. **优雅关停**：真实单节点最长约 48 s（question_gen）；uvicorn `--timeout-graceful-shutdown` 至少 75 s（或 > 单节点实测上限 + 15 s），并在 README/runbook 写清；`heartbeat/lease` 30 s 作为进程被杀后的恢复兜底；不要把「LLM timeout 60s × max_retries 2」当成关停时间。
8. **并发安全**：所有 DB 写事务保持短小；避免并发请求/worker 同时 `BEGIN IMMEDIATE` 共享连接（现有 `tests/test_fresh_eval_api_concurrency.py` 已存在，必须继续通过并补队列并发用例：双 POST 同 application、worker 与决策并发、重复 Idempotency-Key、worker 重启恢复并发）。

### 2.2 API 契约与状态覆盖矩阵

| 端点 | 排队（queued） | 运行（running） | awaiting_hr | 终态/生成中/错误 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `POST /api/screenings` | 201/202？**建议 202** + `{application_id, run_version, job_id, status:"queued", review_stage:"preliminary"}` | — | — | 预检失败保持现有 404/422/409（job/doc 不存在、非 resume、未解析、线程已存在） | 202 为新契约，前端同步升级；需用户拍板兼容策略 |
| `GET /api/screenings/{app}` | 200 + `status:"queued"` + `stage`/`job_id`（**不 404**） | 200 + `status:"running"` + `stage` + `progress` | 现有 `awaiting_hr` payload 保持 | 终态保持现有 status；失败 200 + `status:"error"` + 脱敏 `error` | `review_stage: preliminary` 直到最终报告就绪 |
| `GET /api/screenings/{app}/report` | 409 `REPORT_NOT_READY`（不返回假分；若需 preliminary 部分报告则显式 `review_stage:"preliminary"`） | 同左 | 现有 200 + `review_stage:"final"` | 终态保持现有 404/200 语义 | **不得**用 0 分/占位报告冒充结果 |
| `GET /api/screenings/{app}/events` (SSE) | 推送 job/stage 状态事件 | 同左 | 现有 outbox/hr_decisions/snapshot 事件保持 | 结束 done | 修 Last-Event-ID 边界：检查 `resume_complete` 死变量与 `turn_start` 同 id 重发 |
| `POST /api/decisions` | — | — | 同步 `_parse_decision_payload` + 404/409/422 预检；通过→入队 `decision_pass` 返回 202 + job_id；驳回→入队 `decision_reject`（返回 202，新版本 v+1 排队；`transition_reject` 在 worker 内原子完成，防 TOCTOU 占位）；待定/淘汰保持同步 200 | 只读终态 409 `SCREENING_NOT_ACTIONABLE` 保持 | 预检与占位必须原子（同事务插 job/占位），不允许两个请求同时通过校验 |
| `GET /api/question-sets/{app}` | 生成中 200 + `{status:"generating", application_id, run_version}`（**不 404**） | 同左 | 待 HR 决策时仍 404/未生成按现状 | locked 200 保持 | 前端显示「生成中」，轮询/SSE 推进 |
| `GET /api/question-sets/{app}/export` | 409 `QUESTION_SET_NOT_READY` | 409 同左 | 现有 404 保持 | locked 200 | 导出按钮 disabled |
| `POST /api/interviews/{id}/answers` 等 | — | — | 面试保持同步返回下一轮（A2 优化是否异步由 §2.6 拍板） | 现有 409/422 保持 | 若 evaluate 异步，需 pending 状态字段 |

前端配套（`web/src/api/types.ts`、`api/index.ts`、`CandidatesView.vue`、`ReportsView.vue`、`ReportDetailView.vue`、`QuestionSetsView.vue`、`QuestionSetDetailView.vue`）：
- 提交后立即显示排队/运行中（阶段文案），1–2 s 轮询（或复用 SSE），刷新后保持任务状态；失败展示错误码 + 重试（受幂等键约束）；生成题单期间导出按钮 disabled；不闪烁 404 错误页。
- 抽公共 composable（如 `useScreeningJob`）避免各页面重复轮询逻辑；E2E 增加排队中/运行中/失败/重试/取消/生成中/SSE 重连场景（Mock 下可把 worker 跑成快速/可注入同步模式）。

### 2.3 阶段计量先行（必须先做，否则无法证明优化）

- 现 `step_runs` 仅在节点结束写；在 skill 调用开始写/更新 stage 记录（建议：`step_runs` 增加 `started_at`/`finished_at`，或以新 `stage_events`/`screening_jobs.stage` 记录；不破坏现有 `step_runs` 测试与审计字段）。
- 拆分计量 `match_draft` 的 `resume-extract` 与 `match-score`（按 `LLMRequest.purpose` 或 skill 子步骤），记录：purpose、model、max_tokens、prompt/completion tokens（真实 provider usage；无 usage 标 null）、耗时、是否修复重试、失败码。
- 前端/SSE 可读当前 stage（排队→提取→匹配→蓝军→HR 决策→出题）。
- 验收：Mock 下单测每 stage 行与时间；真实 `.env` 下 `step_runs`/日志可复算 §1.1 表。

### 2.4 按阶段模型与 token 预算（配置化，不改默认行为）

1. 扩展 `LLMRequest`（`app/providers/llm.py`）：增加 `model: str | None = None`、`max_tokens: int | None = None`、`timeout_seconds: float | None = None`，`OpenAICompatibleProvider` 映射到 Chat Completions 参数；`MockProvider` 忽略但记录到请求明细供断言。
2. 配置：`config/settings.yaml` 增加 per-purpose 映射（或 env `LLM_MODEL_<PURPOSE>` / `config/settings` 集中），缺省回退全局 `LLM_MODEL` / `LLM_TIMEOUT_SECONDS`，保持兼容；密钥仍只来自 `.env`，配置文档不写密钥；`config_sync` 同步 config_items，缓存失效/`config_snapshot` 审计到 run/step。
3. 建议分层（需用户拍板是否允许及供应商/成本上限）：
   - 保持强模型/不改口径：`match_scores`、`repair_evidence`（影响评分与证据回验）。
   - 可配置快模或降 max_tokens：`extract_profile`、`resume_extract`、`blue_team_review`、`question_gen`/`supplement_questions`、`interview_analyze_answer`、`interview_plan_turn`、`interview_compose_reply`、`interview_answer_evaluate`。
   - 每条 purpose 变更必须做质量回归：golden 3 JD/36 简历、现有 785 测试、证据回验/蓝军/题单校验、真实样本 A/B（同一样本对比分数、证据、题单、面试评分，解释差异）；分数漂移无解释则回退。
4. `resume_extract` token 拆解：按实测 `resume-extract` 输入/输出分别计量；优先做模板/输出约束瘦身（固定模板冻结则走模板变更流程：sha、manifest、测试同步，不可悄悄改）；设置输出硬上限时必须保证 schema 不完整触发修复/失败，不得静默丢证据。

### 2.5 重型阶段优化

**a) `match_draft`（当前 54–60 s、35–37k tok，最大瓶颈）**
1. 先拆计量各自耗时/token；按数据决定顺序。
2. 输出瘦身：`resume-extract` 模板字段/长度上限、去重复说明；`match-score` 输入只在需要处携带摘要/证据，不重复塞全文。
3. `extract_profile` 与 `resume-extract` 是否存在可并行空间：两者都读解析文本、但 `resume-extract` 在 `match_draft` 才跑且依赖 hard_filter 通过才值得跑；**不建议**为并行直接改图拓扑；如收益大可作为实验候选（仅当不浪费硬拒 token 时），必须证明不改变输出。
4. 目的级快模（见 §2.4）；不得用“多并发 LLM 调用”未经成本/限流评估就上线。
5. 质量门：golden 36 简历分数与证据完整回归；任何 score 漂移必须有书面解释与用户确认。

**b) `question_gen`（48.2 s、23.5k tok）**
1. 先异步化（HR 通过 202 立即返回，§2.1/2.2），用户侧不再等 48 s。
2. 拆分并行：10 题按 must-have/难度配额拆 2 批（2–3 路）并行生成，合并后复跑现有确定性校验：`validate_question_set`（题量/难度配额/must-have 覆盖/gap 覆盖/重复 jaccard≥0.85/证据引用/歧视词）与 `compute_question_set_hash`；任一批失败只重试缺批次或走现有 supplement 重试；保持题单 hash 口径与 locked 语义。
3. 补题轮（`question_supplement`）需先修/确认契约：现 payload 不传上一轮题目，`prompts/question-supplement.jinja2` 要求“不得重复已出过的题干”无法履行；并行/拆批后同样要明确「保留已通过题目 + 只补缺口」还是整卷重生成（写测试锁定；不得静默覆盖）。
4. 目的级模型/max_tokens 配置与输出瘦身同样适用。

**c) 面试单轮（6.5–28.7 s；analyze 16.1s / evaluate 7.3s 峰值）**
1. 保持场景二 12 节点 / 2 interrupt 冻结契约；不拆图。
2. 异步评估：`evaluate_answer` 改为后台 pending 落库（或先返回下一题后评估完成持久化）；**状态机硬约束**：终局回合、提前结束、下一轮 plan_turn 必须等待 pending 评估完成（或显式等待/超时失败），并保证幂等与重放正确；`interview_messages`/report 不得出现缺评分或旧评分覆盖。
3. `compose_reply` 可先做流式（现有 SSE 已有 chunk 机制，可边生成边发；或先低风险地保留同步再流式）；analyze/plan/compose/evaluate 应用目的级模型与 max_tokens；精简 analyze 输出结构。
4. 后续实验项（不进首个候选）：analyze+plan 合并单次 LLM 调用（需质量与契约评估）；把 `interview` 单轮整体异步（要设计 pending 状态与前端交互）。

**d) 其他**
- 确认 RAG/BGE/rerank 是否进入首次筛选/出题关键路径（真实 BGE CPU 曾测约 7.3 s）；命中时异步/缓存/显式降级不阻塞主流程（现有降级 hash 64 保留日志）。
- 记录每阶段 token/成本估算，报告“时间 vs 成本”变化；不静默用更高成本换时间。

### 2.6 线 A 实施顺序（每步独立候选 commit + 复评）

| 候选 | 内容 | 主要文件 | 验收 |
| --- | --- | --- | --- |
| A1 观测/配置接口 | stage 开始时埋点 + LLMRequest model/max_tokens/timeout + per-purpose 配置 + 计量（默认行为不变） | `app/providers/llm.py`、`app/core/settings.py`、`config/settings.yaml`、`app/engine/step_recorder.py`、`app/skills/base.py`、`scenario1.py`/`scenario2.py` 传参 | 单测 + 全量 + 真实单文件日志能拆 `resume-extract`/`match-score` |
| A2 异步队列/状态 | `screening_jobs` + worker + 恢复/取消/关停 + API 状态矩阵 + 前端排队/进行中/失败重试 UI | `app/core/db.py`、`app/engine/service.py`、`app/api/app.py`、`web/src/api/*`、`CandidatesView.vue`/`ReportsView.vue`/`ReportDetailView.vue`/`QuestionSetsView.vue`/`QuestionSetDetailView.vue` | 新增队列/恢复/状态矩阵测试；E2E；并发测试 |
| A3 question + 面试优化 | question 并行/补题契约；面试 evaluate 异步 pending / 模型分层 / SSE 流式 | `app/skills/scenario1.py`、`scenario2.py`、`interview_service.py`、`interview_graph.py`（仅必要小心）、`app/api/app.py`、`web/src/views/InterviewRoomView.vue` | 单测 + 全量 + E2E + 真实时延对比（用户执行） |
| A4 收尾 | README/runbook/配置文档、旧同步路径清理（如有）、性能报告（脱敏） | 文档 | check_docs + 独立复评 |

> 分支策略（AGENTS.md 新功能规则）：A 线涉及新功能/契约变更，建议各自独立 `feature/perf-v2-*` 分支，用户确认后合 main；每个候选完成必须过独立复评（P0/P1=0）并保留真实 E2E 由用户执行。

---

## 3. 线 B：结构与可维护性（P1，行为不变重构）

### 3.0 基本原则
- 行为等价优先：先加/确认特征测试，再移动代码；一次提交只做一类改动；禁止顺手改逻辑/改文案/改错误码/改 API；不新增新框架/依赖/全局状态。
- 证据：git diff `--check`、AST/拓扑/路由清单快照对比、定向 + 全量 pytest、E2E、check_docs；每候选独立复评。
- 与 A 线并行规则：B1（helper 合并）可与 A1 并行；B2（graph.py）与 A2/A3 改 app.py/service.py 尽量错开文件域；B3/B4 涉及 `app.py`/Vue 视图，建议 A2 完成并合并后再做，避免冲突。

### 3.1 B1：合并 3 对重复 helper（最小、先做）

| 重复函数 | 位置 | 新位置建议 | 约束 |
| --- | --- | --- | --- |
| `_render_prompt` | `app/skills/scenario1.py:84`、`app/skills/scenario2.py:64` | `app/core/prompt_render.py` 或复用 `app/core/prompts.py` 内 helper | **保留各自 `PromptLoader` 实例缓存语义**，不共享全局 loader；保留原函数名 import 别名，避免外部/测试 import 破坏 |
| `_sha256_text` | `app/core/config_store.py:106`、`app/core/personas.py:95` | `app/core/hashing.py`（或现有 util） | 返回编码/输入类型保持一致，异常口径一致 |
| `_clean_state` | `app/engine/service.py:87`、`app/engine/interview_service.py:130` | `app/core/state_utils.py` | 语义逐字一致 |

验收：改前 grep 确认 tests 未 monkeypatch 这三对函数（此前核对无）；AST/行为 diff 比对（去 docstring 后等价）；定向 + 全量通过。

### 3.2 B2：拆 `_make_nodes`（`graph.py` 1319 行 → 分节点模块）

目标包 `app/engine/nodes/`：
- `ingest.py`：`ingest_parse`、`extract_profile`、`hard_filter`、`rejected_hard_gate`、`needs_manual_education`
- `scoring.py`：`match_draft`、`evidence_verify`、`repair_evidence`、`aggregate_score`、`blue_team_reflect` 及其辅助（`_aggregate_state`、`_verify_and_downgrade` 等）
- `hr_gate.py`：`hr_gate` + `_parse_hr_decision` / `_record_screening_feedback`
- `questions.py`：`question_gen`、`question_validate`、`question_supplement`、`lock_question_set`
- `persist.py`：`persist_and_notify` 及其辅助
- `graph.py` 仅保留 `_make_nodes` 组装、条件边 `_after_*`、`build_screening_graph` 与依赖注入

硬约束：
1. 节点名称、16 个节点、23 条边/条件分支/入口/出口完全不变；新增 `tests/test_graph_topology_snapshot.py` 从**改前基线**冻结节点集合、边、条件路由映射、interrupt 行为（改前后断言相等）。
2. state keys、节点返回结构、`deps` 注入结构、异常/错误码/flag 文案不变。
3. 纯移动 commit：不顺手改逻辑；`hr_gate`（270 行）如需拆 helper 另起提交并单独测试。
4. 目标：`graph.py` < 500 行；单节点模块 ≤ 450 行；全量 + 定向 + E2E 通过。

### 3.3 B3：拆 `create_app`（`app.py` 1240 行 → 路由模块）

目标包 `app/api/routes/`：
- `health.py`（`/api/health`）
- `resumes.py`（`/api/resumes*`，含 `_content_disposition` 等）
- `screenings.py`（`/api/screenings*` + SSE events）
- `decisions.py`
- `question_sets.py`
- `interviews.py`（面试 API + SSE）
- `static.py`（前端静态托管/SPA 回退/503 引导页）
- `app/api/common.py`（`_trace_id`、`_ok`、`_error_response`、`_safe_message` 等）

`app/api/app.py` 仅保留 `create_app`：lifespan、state、middleware、异常处理器、`include_router`。约束：
1. 路由 method/path/顺序/响应信封/错误码/SSE header/静态回退规则完全不变；新增“路由清单快照”测试：遍历 `app.routes` 冻结 `(methods, path, name)` 改前改后一致；现有 `test_m1_api` / `test_m3_api_contract` / `test_m3_screening_visibility` 等保持通过。
2. 避免循环依赖：路由模块通过 `request.app.state` / closure 依赖获取 engine/interview_service/obj_store，不 import `create_app`；各路由共享 helper 放 `common.py`。
3. 目标：`app.py` ≤ 350 行；每个 route 文件 ≤ 500 行；E2E 全通过。

### 3.4 B4：巨型 Vue 视图渐进拆分（先试点，不重写）

现状：`InterviewReportView.vue` 2859、`ReportDetailView.vue` 2709（46 个去重 `data-testid`）、`InterviewRoomView.vue` 2623、`QuestionSetDetailView.vue` 1626、`CandidatesView.vue` 1552。

1. **试点 `ReportDetailView.vue`**（最近刚改过、与线 A 状态 UI 也相关，建议 A2 完成后做）：
   - 抽 composables：`useReportData.ts`（load/version/decisions）、`useEvidenceDrawer.ts`、`useResumeViewer.ts`（刚新增的 resume 查看逻辑）；
   - 抽组件：`components/report/DimensionCard.vue`、`EvidenceDrawer.vue`、`ResumeDrawer.vue`、`HrDecisionSection.vue`；
   - **保持全部 data-testid、文案、样式、请求次数不变**；每步 `npm run typecheck`、`npm run build`、Playwright（`scenario-one`、`zzz-hr-resume-viewer`、`zz-quality`）通过。
2. 再拆 `InterviewReportView`、`InterviewRoomView`（拆 `useInterviewStream` / 消息列表 / 评分卡）、`QuestionSetDetailView`、`CandidatesView`。
3. 目标：主视图 ≤ ~800 行，子组件 ≤ ~400 行；只用现有 Element Plus + `tokens.css` 变量，不新增视觉/依赖；Playwright 全量通过 + 页面无横向溢出/无 a11y 回退作为证据。
4. 若单视图拆分收益低/风险高，可先只做 composable 抽取（script 量下降），报告写明取舍。

### 3.5 B5：测试卫生（先清单，后改）

1. 重复 helper 收拢：`_settings`（13 文件）、`_ctx`（9）、`_run_cli`（4）、`_copy_config`（3）、`_make_job`（4）、`_resume`（4）、`_run_to_awaiting_hr`（2）→ `tests/conftest.py` 或 `tests/_helpers.py`。先逐文件列签名/默认值差异，再统一；不改变断言语义。
2. 低价值/脆测试清单（改前复核当前文件位置）：
   - `tests/test_skill_manifests.py:218` `assert "yaml" not in src.lower()`、`"json.loads" in src`：源码字符串断言，改行为断言或移除（需复评同意）。
   - `tests/test_m2_personas.py` 两个仅版本值不同的 semver 测试 → 参数化合并。
   - `tests/test_m1_rag.py` 循环 `tags` 若为空零断言 → 前置非空断言（先核对 audit 修复后现状）。
   - 宽泛 `pytest.raises(Exception)`（历史审计 8 处）可逐步收紧为具体异常（非阻塞，但建议在动对应文件时顺手做）。
   - `tests/test_m0_contract.py` README 计数守卫已是真实 `--collect-only`（当前主工作区 WIP 收集 785；提交后以实际为准），保留。
3. 删除任何测试须列「为什么无价值/被谁覆盖」并过独立复评；不得为减测试数/缩短时长删有效断言。

---

## 4. 统一验收与交付流程

### 4.1 每个候选 commit 的必过门禁
1. `git diff --check` 0 残留；工作树无未提交 WIP（不夹带 candidate-8 变更）。
2. `pytest -o addopts="" --collect-only -q` 计数与 README 当前状态一致；全量 `pytest` 通过（仅允许已知 warning，不得有 skipped）。
3. 定向新增/回归测试；前端 `npm run typecheck`、`npm run build`；Playwright E2E（现有 11+ 新增）通过；`scripts/check_docs_consistency.py` PASS。
4. 真实 `.env` 验收（由用户本人执行，隔离 `--data-dir`、不打印简历/Key、单次单份）：记录端到端时延、各阶段 latency/token/model、状态迁移；报告脱敏。
5. 独立复评报告 + 签收（P0/P1=0；未验收项明确写“未验收”）。
6. 分支：新功能/契约改动走独立分支，用户确认后合 main；修复/文档按现有推送规则；禁止 force push、不碰旧 tag、不读/改 `.env`。

### 4.2 证据矩阵（每份复评报告必须带）

| rule source | 文件/区域 | 验证方式 | 实际结果 | 结论 |
| --- | --- | --- | --- | --- |
| 例：异步状态覆盖矩阵 | `app/api/app.py` | 参数化 API 测试 + E2E | 具体输出 | 通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收 |

### 4.3 回滚
- 每个候选独立可 revert；DB 只做**增量**（新表/新列，不改旧列语义）；若必须改旧表结构，提供迁移与回滚脚本并先用隔离库演练。
- 任务队列上线初期保留同步执行开关（配置/测试用）以便快速回退；开关默认必须与验收口径一致，不静默切换。

---

## 5. 开工前需用户/lead 拍板的 4 个问题（其余按本方案默认执行）

1. **异步 API 契约**：接受 `POST /api/screenings` 改为 202+job 状态、`POST /api/decisions` 通过/驳回 202 吗？旧前端与外部调用是否需要兼容期（先发新前端/保留旧同步路径开关）？
2. **SLO 目标与顺序**：§2.0 数值是否认可？是否按 “A1 计量/配置接口 → A2 异步队列+状态+前端 → A3 question/面试优化 → B1/B2/B3/B4” 的顺序推进？B 线是否等 A2 合入后再动 `app.py`/Vue 视图？
3. **模型分层**：是否允许按 purpose 选更快/更便宜的模型与 max_tokens（保持 `match_scores`/`repair_evidence` 强模型）？供应商/成本上限与真实 A/B 样本授权？（没有授权则只做异步与提示/输出瘦身、计量）。
4. **取消语义**：running 任务取消是否采用“保留 checkpoint（可审计）+ `screening_runs` 标 cancelled + 不删 thread”？是否允许新增 `screening_jobs` 表与 2–3 个进程内 worker（单 uvicorn 进程部署）？
