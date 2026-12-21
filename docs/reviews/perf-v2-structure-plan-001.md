# 响应时间 v2 + 结构梳理 详细实施方案（v2，待评审）

> 日期：2026-12-21（v2 按独立评审批次修订；v1 同日）
> 状态：方案稿（未实施；未提交；待用户确认后交实现方按候选 commit 推进）
> 结论词表（唯一）：通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收
> 数据来源：`data/recruit.sqlite` 真实 `.env` 运行产生的 `step_runs`、`screening_runs`、`interview_messages`；源码只读核对（HEAD `f4b97a3` 附近；主工作区存在 candidate-8 未提交 WIP，本方案未触碰）
> 口径提醒：本方案的自动化验收全部是 **Mock 契约/回归**；真实时延与真实 E2E 必须由用户在真实 `.env` 下单独验收，不得用 Mock/离线数字包装。

**v2 修订摘要**（对应独立评审批次）：
1. 修正事实：`step_runs.output_json.skills` **已经记录**每个 skill 的 `latency_ms / tokens / model / prompt_hash / prompt_version / ok / error_code`；`match_draft` 不是计量黑盒。实测 `resume-extract` 46.68 s / 23658 tok、`match-score` 13.51 s / 13196 tok（均 `deepseek-flash`）。A1 缩减为“明细投影 + 运行中 stage + LLMRequest 扩展”，优化主靶点移到 `resume-extract`。
2. SLO 拆两档：阶段 1（只异步化/不动模型）只承诺“接单 P95≤1s + 端到端不劣化”；阶段 2（授权模型/并行/优化后）再承诺 45/70、题单 25s、面试 8/15；明确真实样本量与统计口径（≥3–5 份简历 × ≥10 次真实跑）。
3. 补 A2 列表页/刷新可见性：`GET /api/screenings` 合并 `screening_jobs` 活跃任务（不往 `screening_runs` 写 pending 行）；`POST /api/decisions` 预检必须校验线程 snapshot 确实停在 `hr_gate` interrupt（不能只看 run 行存在）。
4. 取消语义不改 `screening_runs` CHECK（该枚举无 `cancelled`）：`screening_jobs.status='cancelled'` + `cancel_requested_at` 列，读模型在接口层映射出取消态；写死状态机与终态优先规则。
5. `max_tokens` 三来源定优先级与校验；记录 `finish_reason`，截断走修复并显式标 `truncated`。
6. 恢复决策表补每个 action 的终态投影核对项与节点重放幂等性；LLM 节点崩溃重放会重复调用（成本接受，显式记录）。
7. 旧测试契约影响面：9 个测试文件 / 48 处引用（评审批次统计；开工前 `git grep` 复核）；单测/契约默认**内联 worker**（同步语义），队列/E2E 测真实异步。
8. A3 目标重排：题单 3 批并行（≈16s/批，留重试余量）；面试大头是 `analyze_answer`（均值 7.54s、峰值 16.1s），evaluate 异步化只挪走 2.4–7.3s，面试 SLO 仅在 analyze 优化/模型授权后承诺。
9. 新增 §6「每一步详细验收标准」：A1/A2/A3/A4、B1–B4、C1–C2 逐项命令、预期输出、通过/不通过判据、证据要求。

---

## 0. 一句话目标

| 线 | 目标 | 优先级 |
| --- | --- | --- |
| 线 A：响应时间 v2 | 单份简历真实筛选从「同步卡 60–75s」变为「立即排队、可看阶段进度、后台完成」；在授权模型/并行/输出瘦身后真实阶段时延显著下降（分档目标见 §2.0） | P0（用户当前最痛） |
| 线 B：代码结构梳理 | 不改行为地降低维护成本：合并重复 helper、拆 `graph.py`/`app.py` 巨型函数、渐进拆巨型 Vue 视图 | P1（A2 队列/状态改完后做，避免文件冲突；B1 可先做） |
| 线 C：测试卫生 | 合并重复 test helper、清理源码字符串断言类低价值测试（先清单后改） | P2（可与 A 线并行、文件域不冲突时做） |

**明确不做**：不改评分公式/阈值/证据回验口径；不拆 langgraph 图（场景一 16 节点 / 23 边，场景二 12 节点 / 2 interrupt 冻结）；不删有效测试、不降低覆盖；不改 `screening_runs.status` CHECK 枚举（只做增量新表/新列）；不改 API 既有字段/错误码语义（新增异步状态字段除外，需用户拍板）；不引入新依赖/新服务；不读/打印 `.env` 与密钥；不把真实简历/PII 写入代码、日志、文档、提交；不部署多 worker 进程（见 §2.1 单进程约束）；不与主工作区 candidate-8 WIP 混提交。

---

## 1. 实测基线与现状证据

### 1.1 真实时延（真实 `.env` + 真实 LLM，脱敏）

| 阶段 / 指标 | 实测值 | 证据 |
| --- | --- | --- |
| 筛选：ingest_parse | 12 ms | `step_runs` app-17eea070 v1（2026-12-21 11:43–11:44 本地） |
| 筛选：extract_profile | 6.57 s / 5202 tok | 同上 |
| 筛选：hard_filter | 1 ms | 同上 |
| 筛选：match_draft **合计** | **60.19 s** / 36854 tok | 同上；其中见下两行 |
| └ resume-extract | **46.68 s** / 23658 tok（占 match_draft 77.5% 时间、64.2% token） | `step_runs.output_json.skills[0]`：`resume-extract@v0.2`、`deepseek-flash`、prompt_hash `1c0fccda…`、asset_sha256 `559f4896…` |
| └ match-score | 13.51 s / 13196 tok | 同上 `skills[1]`：`match-score@v0.1`、`deepseek-flash`、prompt_hash `e9930f71…` |
| 筛选：evidence_verify / aggregate | 11 ms / 1 ms | 同上 |
| 筛选：blue_team_reflect | 8.70 s / 10511 tok | 同上（`blue-team-review@v0.1`、`deepseek-flash`） |
| 筛选：hr_gate | 0.3 ms | 同上 |
| **单份简历创建筛选→awaiting_hr 合计** | **75.49 s**（同步阻塞在这个 HTTP 请求里） | 同上 |
| 另一真实样本 app-c3a1f328 v1 | 合计 74.7 s：extract 5.79s；match_draft 54.24s（resume-extract **36.85s/21463 tok** + match-score **17.39s/14311 tok**）；blue_team 14.65s/11641 tok | 同一 `step_runs.output_json.skills` |
| HR 通过→题单锁定 | **48.24 s**（question_gen 47.82s / 23548 tok） | app-c3a1f328 v1 同一 run（到题单锁定约 123 s） |
| 面试：单轮墙钟（3 轮） | 约 11.7 s / 28.7 s / 6.5 s | 面试 iv-cd1bd6e88f 的 `step_runs`/`interview_messages` |
| 面试分阶段（均值；单轮峰值） | analyze 7.54s（峰值 **16.08s**）；plan 1.85s；compose 2.40s；evaluate 4.45s（峰值 7.28s） | app-c3a1f328 的面试节点 `skills` 明细 |

说明：
- `step_runs.tokens` 记录的是该 skill 调用的总 token（当前未拆 prompt/completion）；`skills` 条目中 `model` 为 `deepseek-flash`，说明当前真实模式已在使用该模型。
- 历史较早的 run（2026-12-20 05:58–06:07 等）`skills` 里只有 `match-score`（`resume-extract` 尚未在 v0.2 拆分记录）；任何明细投影/回归统计必须兼容“旧 run 只有 match-score、无 resume-extract”的记录。
- 根因判断（仅按已观测数据与源码）：
  1. **同步阻塞**：`POST /api/screenings` 在请求线程内 `await engine.start(...)` 直到 `hr_gate` interrupt（`app/api/app.py:1060` 起、`app/engine/service.py:246` 起），单次 60–75 s 无阶段进度；`POST /api/decisions` 的「通过」在请求线程里跑 `question_gen` 48 s 以上（`app/api/app.py:1341`）；面试 `POST /api/interviews/{id}/answers` 同步跑 analyze→plan→compose→evaluate（`app/engine/interview_service.py:928`）。
  2. **明细已有但未投影/未暴露**：`step_runs.output_json.skills` 已有每个 skill 的 latency/tokens/model/prompt_hash，但运行中阶段不可见，列表/前端/性能报表没有消费它；不是需新增“黑盒埋点”，A1 只需投影 + 补运行中 stage + 记录 prompt/completion token 拆分与 `finish_reason`。
  3. **没有按阶段的模型与 token 预算下发**：`config/settings.yaml` 的 `llm` 只有全局 `timeout_seconds: 60`、`max_retries: 2`、`json_repair_max: 2`；`app/providers/llm.py:40` 的 `LLMRequest` 只有 `purpose / input_data / messages / expected_keys`，没有 `model` / `max_tokens` / `timeout_seconds` 覆盖；`OpenAICompatibleProvider._build_body` 从不下发 `max_tokens`。9 个 manifest 已声明 `max_tokens`：`resume-extract 8192`、`match-score 2048`、`question-gen/supplement-questions 4096`、`blue-team-review/repair-evidence 1024`、`evidence-audit/extract-profile 2048`、`ingest-parse 512`；面试相关技能没有 manifest，因此没有声明值。
  4. **重型阶段**：`resume-extract`（46.7s、23.7k tok，已逼近全局 60s 超时线，余量仅 ~13s；一次超时重试就是翻倍）是最大瓶颈；`question_gen` 47.8s / 23.5k tok 次之；`match-score` 13.5s；`blue_team_reflect` 8.7–14.6s；面试 `analyze_answer` 峰值 16.1s 是面试单轮最大头。`prompts/resume-extract.jinja2` 7.2 KB、`resume-template-v1.json` 模板冻结（sha `559f489624ea992e4fbf671d5949e9812ae77858819b46e1b2a9d4d9d7585b80`）。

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

测试 helper 重复：`_settings` 13 个文件、`_ctx` 9、`_run_cli` 4、`_copy_config` 3、`_make_job` 4、`_resume` 4、`_run_to_awaiting_hr` 2。当前仓库**没有**图拓扑/路由清单快照测试（只有 `test_graph.py`、`test_interview_graph.py`），B2/B3 第一步必须从改前基线冻结新建。

---

## 2. 线 A：响应时间 v2（P0）

### 2.0 分档 SLO（需用户拍板；真实 `.env` 验收口径）

**样本量与统计口径（写入验收报告）**：真实环境、同一机器/同一模型配置；每个阶段至少 **3–5 份真实简历 × 合计 ≥10 次真实筛选**（面试：≥3 场 / ≥10 轮真实回答）；报告每次原始值、中位数（P50，偶数取中间两数平均）、P95（nearest-rank：第 ⌈0.95n⌉ 小值）；失败/超时样本不得剔除（单列失败率）；简历硬门槛拒绝/错误单独统计不入性能分位。样本不足只写“未验收”，不得外推。

| 指标 | 现状基线 | 阶段 1 目标（A1+A2，仅异步化/可观测，不换模型不并行） | 阶段 2 目标（A3，经用户授权模型/并行/瘦身后） |
| --- | --- | --- | --- |
| `POST /api/screenings` 接单响应 | 60–75 s 同步 | P95 ≤ 1 s（202 + job_id + 状态） | 保持 ≤ 1 s |
| 单份简历创建→awaiting_hr（真实） | 74.7–75.5 s（2 样本） | **不劣化**：P50 ≤ 基线 P50（同一机器同一样本集；放宽上限 ≤ 80s）+ 失败率不升 | P50 ≤ 45 s，P95 ≤ 70 s |
| HR 通过→接口响应 | 48.2 s 同步 | P95 ≤ 1 s（202；题单生成中可见） | 保持 ≤ 1 s |
| HR 通过→题单可读（真实） | 48.2 s | 不承诺（仅异步化，题单生成中状态可见） | P50 ≤ 25 s，P95 ≤ 40 s（3 批并行约 16s/批 + 校验余量） |
| 面试回答→下一句（真实） | 11.7–28.7 s | 不劣化；接口返回语义不变（除明示的 evaluate pending 字段） | 仅在 `analyze_answer` 优化/模型授权后承诺 P50 ≤ 8 s、P95 ≤ 15 s；未授权则写“未验收” |

> SLO 只作实施目标，不先写进 README 宣称；阶段 2 的任何数值必须在阶段 1 真实基线复测后、且相关授权（模型/成本/并行）拍板后生效。

### 2.1 任务队列化：`screening_jobs` + 进程内 worker

**表（新增，`app/core/db.py` 建表/迁移；命名避开业务 `jobs` 表）**

```sql
CREATE TABLE IF NOT EXISTS screening_jobs (
  job_id TEXT PRIMARY KEY,                -- 例：sj:<application_id>:v<run_version>:<action>
  application_id TEXT NOT NULL,
  run_version INTEGER NOT NULL,
  action TEXT NOT NULL CHECK(action IN ('screen','decision_pass','decision_reject')),
  status TEXT NOT NULL CHECK(status IN ('queued','running','succeeded','failed','cancelled')),
  stage TEXT,                             -- 运行中阶段：ingest/extract/resume_extract/match_score/blue_team/hr_gate/question_gen/...
  progress_json TEXT,
  error_code TEXT,
  error_message TEXT,                     -- 必须 redact_text 脱敏
  idempotency_key TEXT,
  request_hash TEXT,
  attempt INTEGER NOT NULL DEFAULT 0,
  recovery_count INTEGER NOT NULL DEFAULT 0,
  cancel_requested_at TEXT,               -- 非空表示运行中收到取消请求（不改 status 枚举；API 映射 cancelling）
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
1. **单一真相**：任务/队列状态在 `screening_jobs`；`screening_runs` 继续作为结果读模型（现有 `upsert_run` / `record_awaiting_hr_run` 逻辑复用，不新增第二套投影写口）。业务状态（`screening_runs.status`、`question_sets`、`match_reports`、`hr_decisions`、`outbox`）仍由现有 graph/engine 写。
2. **不在入队时写 `screening_runs`**：`screening_runs.status` CHECK 枚举为 `pending/awaiting_hr/rejected_hard_gate/needs_manual_education/rejected_by_hr/unqualified/completed/error`（**无 `cancelled`**，SQLite 不能 ALTER CHECK，改枚举需重建表，违反“只做增量”）。因此：入队只在 `screening_jobs` 插行（同事务依赖活跃唯一索引）；`GET /api/screenings`、`GET /api/screenings/{app}`、`/report`、`/question-sets` 在任务活跃期通过 `screening_jobs` 合成状态（见 §2.2），`screening_runs` 仍在 `record_awaiting_hr_run`/终态后写。保持 graph 节点 hr_gate 前零业务库写入契约不变。
3. **幂等**：`Idempotency-Key` 头可选；scope = `application_id + action + run_version`。同 key + 同 `request_hash` → 返回已有 job（200/202 同原状，`idempotent: true`）；同 key + 不同请求体 → 409 `IDEMPOTENCY_CONFLICT`；无 key 时依赖活跃唯一索引：已存在活跃任务 → 409 `SCREENING_JOB_ACTIVE`。`request_hash` 只覆盖业务字段（排序 JSON，不含 trace_id/时间）。
4. **worker**：进程内 2–3 个 asyncio worker + `asyncio.Queue` 唤醒，另有 1 s 定时 DB 轮询兜底（防入队后漏唤醒）；任务执行仍走 `engine.start/resume` 与 `run_guard`（同 application/version 串行），不拆图；单 worker 不并发执行同一 application 的两个任务（唯一索引兜底）。**单进程约束**：`_RunGuard` 是进程内 `asyncio.Lock`、`BusinessStore` 锁为单进程锁、`config_cache` L1 进程内，因此 runbook 明确要求 **单 uvicorn 进程（禁止 `--workers >1` / 多进程部署）**；如未来要多进程需另立分布式锁/队列方案（不在本次范围）。
5. **租约/心跳**：running 时每 10 s 更新 `heartbeat_at` + `lease_until = now + 30s`，skill 边界刷新；过期租约允许恢复。
6. **取消状态机（写死）**：
   - `queued` + cancel → `status='cancelled'`、`finished_at=now`；不调用任何 LLM/图节点；
   - `running` + cancel → 置 `cancel_requested_at=now`（**不改 status**；API/前端映射为 `cancelling`），在**节点边界与技能调用前**检查协作式停止，不强杀 asyncio、不删除 checkpoint；
   - 检查到取消且尚未进入会写业务终态的动作：`status='cancelled'`、`finished_at=now`，`screening_runs` 不新增/不写入 `cancelled`（若已有历史行保留原值）；接口层对 `screening_jobs.status=cancelled` 映射 API `status="cancelled"`（读模型优先：`screening_runs` 若已是终态则不以取消覆盖）；
   - **终态优先规则**：若任务已到达 graph 终态（`awaiting_hr`/`completed`/`rejected_*`/`needs_manual_education`/`unqualified`/`error`）或 `decision_reject` 的 `transition_reject` 事务已提交（新版本已创建），则取消请求不再回滚，job 记 `succeeded`（或实际终态）并在 `progress_json`/日志记 `cancel_ignored="terminal_wins"`；
   - `decision_pass` 取消：若在 `question_gen` 前观察到 → cancelled（不写题单）；若题单已 locked → 终态优先，succeeded；
   - `decision_reject` 取消：`transition_reject` 提交前 → cancelled（不创建新版本）；提交后 → 继续按新版本任务完成/失败，不回滚旧 run。
7. **启动恢复决策表**（启动时扫 `queued` 与 `running` 且租约过期；无 thread 的 running 也按此表）：

| 业务库/checkpoint 实际状态 | 动作 |
| --- | --- |
| job `queued` | 直接重新入队（CAS 认领） |
| job `running`、thread 无任何 state | 重新 `start`（同 application/version；写 `recovery_count+1`/attempt，先确认旧 job 未被其他 worker 认领） |
| job `running`、thread 有值且 `snapshot.interrupts` 含 `hr_gate` | **只补** `engine.record_awaiting_hr_run(result)` 投影，然后 job 置 `succeeded`；**不得重新 `start`** |
| job `running`、thread 非终态且无 interrupt（中断在节点边界） | `await graph.ainvoke(None, config)` 续跑（带 trace_id，run_guard 内），完成后投影/收尾 |
| job `running`、thread 已终态 | 按终态收尾；投影失败重试**不得重新 start**；若 `reject_outcome=="conflict"`（`RUN_VERSION_CONFLICT`，`app/engine/graph.py:1470-1493`，未落任何业务库变更）→ job `failed`（`error_code=RUN_VERSION_CONFLICT`），不得标 succeeded |
| 恢复动作重复/并发执行 | 必须幂等：`UPDATE screening_jobs SET ... WHERE job_id=? AND status='running' AND attempt=?` CAS 认领；同 job 最多一个 succeeded 终态 |
| 恢复时发现 `cancel_requested_at` 非空 | 按取消状态机处置：若尚未进入写业务终态动作 → cancelled；否则终态优先 |

**每个 action 的终态投影核对清单（恢复/收尾必须逐项校验；任一项缺失按投影失败重试，重试仍失败 → job failed 并保留 trace/审计）**

| action | 收尾必须核对（以现有表/行为为准） |
| --- | --- |
| `screen` | ① `screening_runs` 行已按结果投影（awaiting_hr 或终态；`active_run_version`/`total`/`decision_suggestion` 正确）；② 挂起时 thread 的 interrupt 为 `hr_gate` 且 `match_report` 可读；③ 硬拒/需人工分支有 `hard_gate` 终态与 required/actual；④ outbox/step_runs 无半写 |
| `decision_pass` | ① `question_sets` 目标版本存在且 `status='locked'`、`hash` 与题单一致；② `screening_runs` 为 `completed` 且 `current_question_set_id` 指向锁定题单；③ outbox `final` 事件存在；④ 中途失败不得留下 `draft`/半套题单当已交付 |
| `decision_reject` | ① 旧 run `rejected_by_hr` 且 `active_run_version` 推进（`transition_reject` CAS 已提交）；② `hr_decisions` 有该 `decision_id` 记录；③ 新版本 `screening_runs`/thread 存在并按新版本结果投影；④ `decision_feedback` 幂等行存在；⑤ 若 `RunVersionConflictError` → 按冲突收尾，不重复 reject |
| `decision_hold` / `eliminate`（同步分支，不入队） | 保持现有行为：`待定` 写 `awaiting_hr`+outbox 并再次 interrupt；`淘汰` 写终态；不在本次队列化范围 |

**节点重放与幂等说明**：checkpoint 在节点边界保存；崩溃在 LLM 节点中途（尚未写完该节点 checkpoint）恢复时**整节点重放、LLM 会被重复调用**（延迟与 token 成本增加，属于可接受的 at-least-once，必须记入 `attempt`/日志/报告，不静默）；业务副作用要求幂等：`lock_question_set` 的 `save_question_set` 已支持同内容终态幂等（不同内容抛 `QuestionSetImmutableError`）、`transition_reject` 用 CAS + 新版本唯一键、`persist_and_notify`/outbox 使用确定性 event id（实施前核对现有唯一约束并补崩溃重放测试，见 §6 A2）。

8. **优雅关停**：真实单节点最长约 48 s（question_gen），`resume-extract` 46.7s；uvicorn `--timeout-graceful-shutdown` 至少 75 s（或 > 单节点实测上限 + 15 s），写入 README/runbook；heartbeat/lease 30 s 作为进程被杀后的恢复兜底；不要把「LLM timeout 60s × max_retries 2」当关停时间。运行中收到 SIGTERM：停止认领新任务、等待当前节点完成并投影/标记后退出；超时被强杀则下次启动按恢复表处理。
9. **并发安全**：所有 DB 写事务短小；避免并发请求/worker 同时 `BEGIN IMMEDIATE` 共享连接（现有 `tests/test_fresh_eval_api_concurrency.py` 已存在，必须继续通过并补队列并发用例：双 POST 同 application、worker 与决策并发、重复 Idempotency-Key、worker 重启恢复并发）。

### 2.2 API 契约与状态覆盖矩阵

**列表/刷新可见性（v2 新增，必须写进实现与测试）**：
- `GET /api/screenings`（候选人/报告列表数据源）当前只读 `screening_runs`；入队后尚未到 `hr_gate` 时没有 run 行。**本方案选定**：列表接口合并 `screening_jobs` 中活跃任务（`queued`/`running` 或 `running` 且 `cancel_requested_at` 非空），与 `screening_runs` 行合并去重（同 `application_id + run_version` 优先展示任务态；若 run 已是终态且无活跃 job 用 run 行），输出字段保持现有列表字段并补：`status`（`queued`/`running`/`cancelling`）、`stage`、`job_id`、`review_stage:"preliminary"`；此时 `total=null`、`decision_suggestion=""`/null、`job_title`/`filename` 从 jobs/documents 补全；过滤 `application_id/job_id/filename/job_title` 对合并后的行生效；`limit` 在合并排序后应用（按任务/行 `updated_at`/`created_at` 倒序，保证列表刷新后不“消失”）。不往 `screening_runs` 写 pending 行。
- `GET /api/screenings/{app}` 在 queued/running 且无 snapshot/run 时也必须 200（`application_id`、`run_version`、`status=queued|running|cancelling`、`stage`、`job_id`、`review_stage:"preliminary"`、`interrupted:false`、`interrupt:null` 等最小安全字段）；有 snapshot 时现有结构优先，合并 job 状态/阶段。
- `POST /api/decisions` 预检加强：**必须**确认 `engine.get_snapshot(app, ver)` 存在且 `snapshot.values` 非空且 `snapshot.interrupts` 含 `hr_gate` interrupt（通过现有 `engine.resume` 前检查/或 engine 提供 `is_at_hr_gate` helper；不能只因为 `screening_runs` 行存在就入队）；若不满足：保持/返回 409 `SCREENING_NOT_ACTIONABLE`（只读终态沿用 `RUN_READ_ONLY` / 硬门槛 `SCREENING_NOT_ACTIONABLE` 现有码）；同时检查无活跃 `screening_jobs`（有 → 409 `SCREENING_JOB_ACTIVE`；同幂等键同请求体 → 返回已有 job 202）。

| 端点 | 排队（queued） | 运行（running / cancelling） | awaiting_hr | 终态/生成中/错误 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `POST /api/screenings` | **202** + `{application_id, run_version, job_id, status:"queued", review_stage:"preliminary"}` | — | — | 预检失败保持现有 404/422/409（job/doc 不存在、非 resume、未解析、线程已存在、活跃任务 409）；幂等重放 200/202 同原状 | 新契约；旧前端兼容策略见 §5 拍板项 |
| `GET /api/screenings`（列表） | 200，包含 queued 任务行（见上） | 200，包含 running/cancelling 任务行 | 200 现有行 | 现有终态行 | 刷新可见；过滤/limit 语义不变 |
| `GET /api/screenings/{app}` | 200 + `status:"queued"` + `stage`/`job_id`（**不 404**） | 200 + `status:"running"`/`"cancelling"` + `stage` + `progress` | 现有 `awaiting_hr` payload 保持 | 终态保持现有 status；失败 200 + `status:"error"`（job failed）+ 脱敏 `error` | `review_stage:"preliminary"` 直到最终报告就绪 |
| `GET /api/screenings/{app}/report` | 409 `REPORT_NOT_READY`（不返回假分/占位报告；有显式 preliminary 部分报告时也必须带 `review_stage:"preliminary"`） | 同左 | 现有 200 + `review_stage:"final"` | 终态保持现有 404/200 语义 | **不得**用 0 分/空报告冒充结果 |
| `GET /api/screenings/{app}/events` (SSE) | 推送 job/stage 事件 | 同左 | 现有 outbox/hr_decisions/snapshot 事件保持 | 结束 done | 修 Last-Event-ID 边界：`resume_complete` 死变量与 `turn_start` 同 id 重发（turn_start 在 skip_turn 时也重发 `t.start`）；保证重连不重复/不漏 |
| `POST /api/decisions` | — | — | 同步 `_parse_decision_payload` + 404/409/422 预检（含 hr_gate interrupt 校验、活跃任务校验）；通过/驳回入队返回 **202** + job（驳回新版本 v+1 排队，`transition_reject` 在 worker 内原子完成防 TOCTOU）；待定/淘汰保持同步 200 | 只读终态 409 `SCREENING_NOT_ACTIONABLE` 保持；硬门槛保持；无 interrupt 409 `SCREENING_NOT_ACTIONABLE` | 预检+入队必须原子（同事务检查唯一索引插 job）；不允许两个请求同时通过 |
| `GET /api/question-sets/{app}` | 生成中（有 `decision_pass` 活跃 job 或 run completed 但题单未锁）返回 **200** + `{status:"generating", application_id, run_version}`（**不 404**） | 同左 | 未生成按现状 404 | locked 200 保持 | 前端显示「生成中」 |
| `GET /api/question-sets/{app}/export` | 409 `QUESTION_SET_NOT_READY` | 409 同左 | 现有 404 保持 | locked 200 | 导出按钮 disabled |
| 取消接口（新增，建议 `POST /api/screenings/{app}/cancel`） | 202/200：`status:"cancelled"` | 202/200：`status:"cancelling"`（置 cancel_requested_at）或终态已到则返回实际终态 | 409 `SCREENING_NOT_ACTIONABLE`（历史已挂起，无活跃任务） | 404/409 | 需用户拍板是否提供该端点；最小实现可先只做 worker/DB 取消测试不暴露 UI 按钮 |

前端配套（`web/src/api/types.ts`、`api/index.ts`、`CandidatesView.vue`、`ReportsView.vue`、`ReportDetailView.vue`、`QuestionSetsView.vue`、`QuestionSetDetailView.vue`、`InterviewRoomView.vue` 视 A3）：
- 提交后立即显示排队/运行中（阶段文案），1–2 s 轮询（或复用 SSE），刷新后保持任务状态；失败展示错误码 + 重试（受幂等键约束）；生成题单期间导出按钮 disabled；不闪烁 404 错误页；列表页包含进行中行。
- 抽公共 composable（如 `useScreeningJob`）避免各页面重复轮询逻辑；E2E 增加排队中/运行中/失败/重试/取消/生成中/SSE 重连场景（Mock 下 worker 可注入同步/加速模式）。

### 2.3 A1：明细投影 + 运行中 stage + LLMRequest 扩展（不需新增黑盒埋点）

1. **既有明细投影**：`step_runs.output_json.skills` 已含 `skills[].skill/latency_ms/tokens/model/prompt_hash/prompt_version/ok/error_code/asset_sha256`；A1 提供聚合读取（如 `app/services/metrics.py` 或 engine 查询 helper / 脚本）汇总每个 run 的每 skill 明细；兼容旧 run 中 `resume-extract` 缺失（只统计存在的 skill）；必要时给 `step_runs` 增加索引/视图不改旧列语义。
2. **运行中 stage**：现在 `step_runs` 仅节点结束写；A1 提供 stage 回调/记录器（写 `screening_jobs.stage`/`progress_json` 或进程内事件），在 skill 调用开始/结束时更新：`ingest/extract/hard_filter/resume_extract/match_score/evidence_verify/repair/aggregate/blue_team/hr_gate/question_gen/...`；可通过 `GET /api/screenings/{app}` 与 SSE 读取；失败/取消也更新。
3. **LLMRequest 扩展**：`model: str | None`、`max_tokens: int | None`、`timeout_seconds: float | None`；`OpenAICompatibleProvider._build_body` 下发 `max_tokens`（若有效），捕获响应 `usage.prompt_tokens/completion_tokens` 与 `choices[0].finish_reason`；`LLMResponse` 增加 `prompt_tokens/completion_tokens/finish_reason`（默认 None/"" 兼容 Mock/旧测试）；`MockProvider` 记录到请求/响应但不改输出。
4. **记录到 step skills**：在原有字段基础上追加 `prompt_tokens`、`completion_tokens`、`max_tokens`、`finish_reason`、`truncated`（`finish_reason=="length"`），`tokens` 保持原总 token 口径兼容；无 usage 时写 null 不崩。

### 2.4 按阶段模型与 max_tokens 预算（配置化，默认行为不变）

**三个来源与优先级（必须写死，不得两套预算打架）**
1. **manifest 声明**：`app/skills/manifests/*/manifest.json` 的 `max_tokens`（resume-extract 8192、match-score 2048、question-gen/supplement 4096、blue-team-review 1024、repair-evidence 1024、evidence-audit 2048、extract-profile 2048、ingest-parse 512）。这是技能输出上限契约。
2. **运行时 per-purpose 配置**：`config/settings.yaml` 新增 `llm.purposes.<purpose>.{model,max_tokens,timeout_seconds}`（及可选 env `LLM_<PURPOSE>_MODEL/MAX_TOKENS/TIMEOUT_SECONDS` 或统一配置入口，二选一写清并同步 `config_sync`/缓存失效/`config_snapshot`）。
3. **全局默认**：`llm.model/timeout_seconds`（现有 `LLM_MODEL`/`LLM_TIMEOUT_SECONDS`）；无 manifest 的面试技能（analyze/plan/compose/evaluate）没有声明值，回退到此或 per-purpose 配置。

**生效规则（2026-12-21 修订）**：**默认不下发 `max_tokens`**（`effective_max_tokens = None`，请求体不带该字段）；仅当 `llm.purposes.<purpose>.max_tokens` 显式配置时才下发该值；manifest 的 `max_tokens` **只作为上限校验与记录**（显式配置 > manifest 上限时在配置加载/`config_sync` 阶段 fail-closed 报错，拒绝启动/同步，不静默截断）。`effective_model = purpose.model or 全局 model`（缺省与现状一致）；`effective_timeout` 同理。响应记录实际生效 `model/max_tokens/timeout`；若 `finish_reason=="length"` → 标 `truncated=true` 并走既有 JSON 修复/失败路径，**不静默接受不完整输出**；A1 必须补 `finish_reason=length` 测试（修复成功/修复耗尽失败两种）。

> **A1 实施注记（2026-12-21）**：实际仓库中 `app/skills/manifests_scenario2/` 的 4 个面试技能也都有 `manifest.json`，均声明了 `max_tokens`（`analyze-answer 2048`、`plan-turn 1024`、`compose-reply 2048`、`evaluate-answer 4096`）。**真实 `.env` E2E（`app-434de6eb`、`app-a1stage01`）实测**：`purposes: {}` 时默认下发 `resume-extract=8192` 连续返回空内容（`LLM_EMPTY_OUTPUT`，各 3 次重试失败）；同简历/同 prompt_hash 不下发 `max_tokens` 的旧代码成功（70.4s/30514 tokens）；同时 `extract-profile` 出现 `completion_tokens=3255 > max_tokens=2048`，说明该网关对 `max_tokens` 的处理异常。故修订为：**manifest 仅校验上限，默认不下发；显式 purpose 配置才下发**；空输出/截断失败也必须携带累计 `usage` 与 `finish_reason`。未知 purpose key 与显式超 manifest 上限仍在配置加载与 `config_sync` 阶段 fail-closed；同一次调用内重试/修复（含失败响应）的 usage 累计记录。

**模型分层建议（需用户拍板是否允许及供应商/成本上限；阶段 1 不换模型）**
- 保持强模型/不改口径：`match_scores`、`repair_evidence`（影响评分与证据回验）。
- 可配置快模或降 max_tokens（阶段 2 经授权后）：`extract_profile`、`resume_extract`、`blue_team_review`、`question_gen`/`supplement_questions`、`interview_analyze_answer`、`interview_plan_turn`、`interview_compose_reply`、`interview_answer_evaluate`。注意当前真实模型已是 `deepseek-flash`，是否存在更快档位/更低价格需先由用户确认，不假定必然可换。
- 每条 purpose 变更必须做质量回归：golden 3 JD/36 简历、全量测试、证据回验/蓝军/题单校验、真实样本 A/B（同一样本对比分数、证据、题单、面试评分，解释差异）；分数漂移无解释则回退。
- `resume-extract` 逼近 60s 超时：按 purpose 设置合理 timeout（阶段 1 可先配置显式 timeout，例如按实测 P99 留余量，避免 46–50s 被 60s 卡边重试翻倍），但**不把调 timeout 当提速**；重试仍需有界并记录。

### 2.5 重型阶段优化（阶段 2；先计量后动刀）

**a) `resume-extract`（46.68 s / 23658 tok，占 match_draft 77%，第一靶点）**
1. 先用 A1 拆分 prompt/completion token 与耗时（当前总 tokens 含 input+output），确定是输出过长还是输入过大；数据说话。
2. 候选杠杆（按数据选择、每项单独 A/B + 质量门）：
   - 输出模板/提示瘦身：`resume-template-v1.json` 为冻结模板，改模板走模板变更流程（sha/manifest/测试同步，不悄悄改）；字段说明/重复上下文压缩；但不得降低证据 quote 回验要求；
   - `resume-extract` 目的级快模/更小 max_tokens（在 manifest 8192 内）与 per-purpose timeout；截断必须走修复失败路径；
   - 与 `extract_profile`（6.6s，同读全文）的复用/并行实验：先评估职责是否重叠、硬拒样本是否浪费 token、证据是否仍来自原文 quote；**不直接改图拓扑**，收益与质量通过实验和复评后才可采纳；
   - 若输出结构允许分批抽取（按 template 区块）需验证与单次结果一致性；否则不做。
3. `match-score`（13.51 s）：输入只在需要处带摘要/证据，不重复全文；`match_scores` 保持强模型；质量门同 golden 回归。

**b) `question_gen`（47.82 s / 23548 tok）**
1. 先异步化（HR 通过 202 立即返回；生成中可见）——阶段 1 交付。
2. 阶段 2 拆分并行：10 题按 must-have/难度配额拆 **3 批**（约 16s/批，比 2 批的 24s 留出重试余量），合并后复跑现有确定性校验：`validate_question_set`（题量/难度配额/must-have 覆盖/gap 覆盖/重复 jaccard≥0.85/证据引用/歧视词）与 `compute_question_set_hash`；任一批失败只重试缺批次（或走现有 supplement 重试），不整卷白跑；保持 locked 语义与 hash 口径；如 3 批不满足质量/覆盖则退回 2 批或不做并记录。
3. 补题轮（`question_supplement`）先修/确认契约：现 payload 不传上一轮题目，`prompts/question-supplement.jinja2` 要求“不得重复已出过的题干”无法履行；明确「保留已通过题目 + 只补缺口」还是整卷重生成（写测试锁定；不得静默覆盖已通过题）；并行拆批后同样适用。

**c) 面试单轮（6.5–28.7 s）**
1. 保持场景二 12 节点 / 2 interrupt 冻结契约；不拆图。
2. **大头是 `analyze_answer`（均值 7.54s、峰值 16.08s）**：阶段 2 优化其 prompt/输出结构/输入复用（必要时经授权的目的级模型/max_tokens）；不把 evaluate 异步化当作面试达标的主要手段（evaluate 均值 4.45s、峰值 7.28s 只占一部分）。
3. `evaluate_answer` 异步 pending：先返回下一句、后台评估落库；**状态机硬约束**：终局回合、提前结束、下一轮 plan_turn 必须等待 pending 评估完成（或显式等待/超时失败），幂等与重放正确；`interview_messages`/report 不得出现缺评分或旧评分覆盖；具体是否阶段 1 做由用户拍板（其收益有限，需与 analyze 优化配套）。
4. `compose_reply` 可先做流式（现有 SSE 已有 chunk 机制，边生成边发）或保留同步；与 `analyze/plan/evaluate` 目的级模型优化一起测。
5. 后续实验项（不进首个候选）：analyze+plan 合并单次 LLM 调用（质量与契约评估）；把 interview 单轮整体异步（设计 pending 状态与前端交互）。

**d) 其他**
- 确认 RAG/BGE/rerank 是否进入首次筛选/出题关键路径（真实 BGE CPU 曾测约 7.3 s）；命中时异步/缓存/显式降级不阻塞主流程（现有 hash 64 降级日志保留）。
- 记录每阶段 token/成本估算（prompt/completion 分开）；报告“时间 vs 成本”变化；不静默用更高成本换时间；真实 A/B 需用户授权成本。

### 2.6 线 A 实施顺序、测试契约影响面

| 候选 | 内容 | 主要文件 |
| --- | --- | --- |
| A1 观测/配置接口 | skills 明细投影 + stage 运行中记录 + `LLMRequest` model/max_tokens/timeout + max_tokens 默认不下发/显式 purpose 配置才下发（manifest 仅作上限校验）+ finish_reason/usage 记录（默认行为不变） | `app/providers/llm.py`、`app/core/settings.py`、`config/settings.yaml`、`app/engine/step_recorder.py`、`app/skills/base.py`、`app/skills/scenario1.py`/`scenario2.py` 传参、新 `app/services/metrics.py`（或 helper） |
| A2 异步队列/状态 | `screening_jobs` + worker + 恢复/取消/关停 + API 状态矩阵 + 列表合并 + 前端排队/进行中/失败重试 UI | `app/core/db.py`、`app/engine/service.py`、新 `app/engine/job_worker.py`、`app/api/app.py`、`web/src/api/*`、`CandidatesView.vue`/`ReportsView.vue`/`ReportDetailView.vue`/`QuestionSetsView.vue`/`QuestionSetDetailView.vue` |
| A3 阶段优化 | resume-extract 瘦身/配置化、question 3 批并行 + 补题契约、面试 analyze 优化 + evaluate pending/SSE 流式、模型分层效果 | `app/skills/scenario1.py`、`scenario2.py`、`interview_service.py`、`interview_graph.py`（仅必要小心）、`app/api/app.py`、`web/src/views/InterviewRoomView.vue` |
| A4 收尾 | README/runbook/配置文档、旧同步路径清理（如有）、性能报告（脱敏） | 文档 |

**旧测试契约影响面**：评审批次统计 9 个测试文件 / 48 处引用 `POST /api/screenings` 或 `POST /api/decisions`（开工前用 `git grep -n "api/screenings\|api/decisions" tests --include='*.py'` 复核并盘点全部 helper）。对 201/200 → 202 的改造：
- 在 `tests/conftest.py` 提供统一等待 helper（如 `create_screening_and_wait(client, ...)`、`submit_decision_and_wait(...)`，语义：提交→取 job_id→等待 inline 执行完成→返回最终 screening view/report）；
- **单测/契约默认走内联 worker 模式**（配置 `screening.job_mode=inline` 或测试默认；入队后立即同步执行到终态，保持测试确定性、无需 sleep/轮询等待），仍返回 202/新响应结构；队列/恢复/取消/E2E 专门测试显式开启 `async` 模式用事件/轮询等待；
- 前端同仓库同发布，旧前端兼容期可做可不做（需在文档写清）；不保留旧同步语义的 API 行为（除非用户要求兼容期，见 §5）。

---

## 3. 线 B：结构与可维护性（P1，行为不变重构）

### 3.0 基本原则
- 行为等价优先：先加/确认特征测试，再移动代码；一次提交只做一类改动；禁止顺手改逻辑/文案/错误码/API；不新增新框架/依赖/全局状态。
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

**第一步（改前基线，别跳过）**：新建 `tests/test_graph_topology_snapshot.py`，从**当前改前基线**冻结节点集合（16）、边与条件路由、入口/出口、interrupt 行为；先在未重构代码上跑通（必须 通过）。

目标包 `app/engine/nodes/`：
- `ingest.py`：`ingest_parse`、`extract_profile`、`hard_filter`、`rejected_hard_gate`、`needs_manual_education`
- `scoring.py`：`match_draft`、`evidence_verify`、`repair_evidence`、`aggregate_score`、`blue_team_reflect` 及辅助（`_aggregate_state`、`_verify_and_downgrade` 等）
- `hr_gate.py`：`hr_gate` + `_parse_hr_decision` / `_record_screening_feedback`
- `questions.py`：`question_gen`、`question_validate`、`question_supplement`、`lock_question_set`
- `persist.py`：`persist_and_notify` 及辅助
- `graph.py` 仅保留 `_make_nodes` 组装、条件边 `_after_*`、`build_screening_graph` 与依赖注入

硬约束：
1. 节点名称、16 节点、23 条边/条件分支/入口/出口完全不变；拓扑快照测试改前后均通过。
2. state keys、节点返回结构、`deps` 注入结构、异常/错误码/flag 文案不变。
3. 纯移动 commit：不顺手改逻辑；`hr_gate`（270 行）如需拆 helper 另起提交并单独测试。
4. 目标：`graph.py` < 500 行；单节点模块 ≤ 450 行；全量 + 定向 + E2E 通过。

### 3.3 B3：拆 `create_app`（`app.py` 1240 行 → 路由模块）

**第一步（改前基线）**：新建“路由清单快照”测试：遍历 `app.routes` 冻结 `(methods, path, name, order)` 及静态回退/404/SSE 关键行为，改前基线先 通过。

目标包 `app/api/routes/`：`health.py`、`resumes.py`（含 `_content_disposition`）、`screenings.py`（含 SSE events）、`decisions.py`、`question_sets.py`、`interviews.py`（面试 API + SSE）、`static.py`（前端静态托管/SPA 回退/503 引导页）；`app/api/common.py`（`_trace_id`、`_ok`、`_error_response`、`_safe_message` 等）。`app/api/app.py` 仅保留 `create_app`：lifespan、state、middleware、异常处理器、`include_router`。约束：
1. 路由 method/path/顺序/响应信封/错误码/响应头/SSE header/静态回退顺序完全不变（注意静态 `GET /{full_path:path}` 必须在 `/api` 兜底之后/按现有顺序保持）；现有 API contract/visibility/resume viewer 等测试保持通过；E2E 全通过。
2. 避免循环依赖：路由模块通过 `request.app.state` / closure 依赖获取 engine/interview_service/obj_store，不 import `create_app`。
3. 目标：`app.py` ≤ 350 行；每个 route 文件 ≤ 500 行。

### 3.4 B4：巨型 Vue 视图渐进拆分（先试点，不重写）

现状：`InterviewReportView.vue` 2859、`ReportDetailView.vue` 2709（46 个去重 `data-testid`）、`InterviewRoomView.vue` 2623、`QuestionSetDetailView.vue` 1626、`CandidatesView.vue` 1552。

1. **试点 `ReportDetailView.vue`**（建议 A2 完成后做）：抽 composables `useReportData.ts`/`useEvidenceDrawer.ts`/`useResumeViewer.ts`；抽组件 `components/report/DimensionCard.vue`/`EvidenceDrawer.vue`/`ResumeDrawer.vue`/`HrDecisionSection.vue`；保持全部 data-testid、文案、样式、请求次数不变；每步 `npm run typecheck`、`npm run build`、Playwright（`scenario-one`、`zzz-hr-resume-viewer`、`zz-quality`）通过。
2. 再拆 `InterviewReportView`、`InterviewRoomView`（`useInterviewStream` / 消息列表 / 评分卡）、`QuestionSetDetailView`、`CandidatesView`。
3. 目标：主视图 ≤ ~800 行、子组件 ≤ ~400 行；只用现有 Element Plus + `tokens.css` 变量，不新增视觉/依赖；Playwright 全量 + 无横向溢出/a11y 回退作为证据。
4. 若单视图拆分收益低/风险高，可只做 composable 抽取并在报告写明取舍。

### 3.5 B5：测试卫生（先清单，后改）

1. 重复 helper 收拢：`_settings`（13 文件）、`_ctx`（9）、`_run_cli`（4）、`_copy_config`（3）、`_make_job`（4）、`_resume`（4）、`_run_to_awaiting_hr`（2）→ `tests/conftest.py` 或 `tests/_helpers.py`。**各文件默认值有差异时做成工厂函数而非统一常量**，避免隐式改变测试语义；先逐文件列签名/默认值差异，再统一；不改断言语义。
2. 低价值/脆测试清单（改前复核当前文件位置）：
   - `tests/test_skill_manifests.py:218` `assert "yaml" not in src.lower()`、`"json.loads" in src`：源码字符串断言 → 行为断言或移除（需复评同意）。
   - `tests/test_m2_personas.py` 两个仅版本值不同的 semver 测试 → 参数化合并。
   - `tests/test_m1_rag.py` 循环 `tags` 若为空零断言 → 前置非空断言（先核对 audit 修复后现状）。
   - 宽泛 `pytest.raises(Exception)`（历史审计 8 处）可逐步收紧为具体异常（非阻塞，动对应文件时顺手做）。
   - `tests/test_m0_contract.py` README 计数守卫已是真实 `--collect-only`（主工作区 WIP 当前收集 785；提交后以实际为准），保留。
3. 删除任何测试须列「为什么无价值/被谁覆盖」并过独立复评；不得为减测试数/缩短时长删有效断言。

---

## 4. 统一验收与交付流程

### 4.1 每个候选 commit 的必过门禁
1. `git diff --check` 0 残留；工作树无未提交 WIP（不夹带 candidate-8 变更）。
2. `pytest -o addopts="" --collect-only -q` 计数与 README 当前状态一致；全量 `pytest` 通过（仅允许已知 warning，不得有 skipped）。
3. 定向新增/回归测试；前端 `npm run typecheck`、`npm run build`；Playwright E2E（现有 11+ 新增）通过；`scripts/check_docs_consistency.py` PASS。
4. 真实 `.env` 验收（由用户本人执行，隔离 `--data-dir`、不打印简历/Key、单次单份）：记录端到端时延、各阶段 latency/token/model、状态迁移；报告脱敏。
5. 独立复评报告 + 签收（P0/P1=0；未验收项明确写“未验收”）。
6. 分支：新功能/契约改动走独立分支（如 `feature/perf-v2-a1-*`），用户确认后合 main；修复/文档按现有推送规则；禁止 force push、不碰旧 tag、不读/改 `.env`。

### 4.2 证据矩阵（每份复评报告必须带）

| rule source | 文件/区域 | 验证方式 | 实际结果 | 结论 |
| --- | --- | --- | --- | --- |
| 例：异步状态覆盖矩阵 | `app/api/app.py` | 参数化 API 测试 + E2E | 具体输出 | 通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收 |

### 4.3 回滚
- 每个候选独立可 revert；DB 只做**增量**（新表/新列，不改旧列语义/不改 CHECK）；若必须改旧表结构，提供迁移与回滚脚本并先用隔离库演练（本方案不需要）。
- 任务队列上线初期保留**内联执行模式**开关（测试默认 inline；生产 async）；开关默认必须与验收口径一致，不静默切换；若 async 出事故可配置回退 inline（需发版或配置生效路径写清）。

---

## 5. 开工前需用户/lead 拍板的 4 个问题（含建议默认）

1. **异步 API 契约**：接受 `POST /api/screenings` / `POST /api/decisions`（通过/驳回）改为 **202** + job 状态、错误预检保持同步 404/422/409、待定/淘汰同步 200 吗？旧前端兼容期是否需要（同仓库同发布可不需要，建议按推荐直接 202；单测/契约默认内联 worker）。
2. **SLO 与顺序**：接受阶段 1 只承诺“接单 P95≤1s + 端到端不劣化”，阶段 2（授权后在真实样本上）再承诺 45/70、题单 25s、面试 8/15 吗？顺序同意 A1→A2→A3→B1/B2（B3/B4 等 A2 后），真实样本量/口径按 §2.0 吗？
3. **模型分层**：阶段 1 只做参数透传 + 输出瘦身 + 真实 A/B，不换模型；阶段 2 的 purpose 级快模/降 max_tokens/成本上限与真实 A/B 授权单独拍（`match_scores`/`repair_evidence` 保持强模型）。是否接受？若换快模不可行，阶段 2 只做模板/输出瘦身与并行（SLO 以实测为准，达不到写未验收）。
4. **取消 + 队列 + 部署**：接受 `screening_jobs` 新表 + 单 uvicorn 进程内 2–3 worker（runbook 禁止多进程）；取消采用「`screening_jobs.status='cancelled'` + `cancel_requested_at`，不改 `screening_runs` CHECK；保留 checkpoint；接口层映射 cancelled/cancelling；终态优先规则按 §2.1」？是否要暴露 `POST /api/screenings/{app}/cancel` 端点（最小可先只做内部/测试）？

---

## 6. 每一步详细验收标准（施工/验收对照）

> 通用门禁（每一步都适用）：`git diff --check` 干净；全量 `pytest -o addopts="" -q -p no:cacheprovider` 0 failed/0 skipped（README 计数同步）；`scripts/check_docs_consistency.py` PASS；不夹带无关文件；独立复评 P0/P1=0；真实 E2E 由用户 `.env` 单独贴脱敏证据。以下“命令”以主仓库 `.venv/Scripts/python.exe`、cwd=实现分支工作树为准。

### 6.1 A1：观测/配置接口（默认行为不变）

| 验收项 | 命令 / 操作 | 预期 / 通过判据 |
| --- | --- | --- |
| 单元测试 | `pytest tests/test_a1_llm_budget.py tests/test_a1_followup.py tests/test_a1_metrics_stage.py -q` | ① `OpenAICompatibleProvider._build_body` 在 `max_tokens` 有效时下发；无效/0/超 manifest 不进 body；② 默认不下发 `max_tokens`（manifest 8192 仅作 `resume-extract` 上限校验，`meta.max_tokens=null`）；③ 仅 explicit per-purpose 配置才下发，显式配置 > manifest 在 `load_settings`/`config_sync` 抛明确错误（fail-closed）；④ 4 个面试 purpose 均有 manifest 上限，仍默认不下发；⑤ 响应 `finish_reason=length` 写 `truncated=true` 并走既有修复（修复成功/耗尽失败两用例）；⑥ 空输出/截断失败携带累计 usage 与 `finish_reason`；Mock/无 usage 响应不崩、prompt/completion tokens 写 null |
| 明细投影 | 单测/脚本读取 `step_runs.output_json.skills` | ① `match_draft` 能拆出 `resume-extract` 与 `match-score` 两条（新记录）；② 旧记录只有 `match-score` 时不报错、不补 0 当真实值；③ 汇总含 skill 名、latency_ms、tokens、prompt_tokens/completion_tokens、model、max_tokens、finish_reason、ok/error_code |
| 运行中 stage | 内联/异步测试桩在 skill 边界回调 | `screening_jobs.stage` 或等价 stage 状态在 `extract/resume_extract/match_score/blue_team/hr_gate/question_gen` 开始/结束可读；失败/取消更新 stage |
| 默认行为不回归 | `pytest` 全量（含 golden/契约） | 提交时实际计数全通过；默认 LLM 请求体不带 `max_tokens`（与改前一致）；评分/证据/题单 golden 结果与改前一致（若导致输出差异，必须停手回退/说明，不允许默认行为漂移） |
| 真实 `.env` 证据 | 用户执行 1 次真实筛选（隔离 data-dir） | `step_runs.output_json.skills` 中 `match_draft` 两条明细分别有 latency/tokens/model/max_tokens/usage/finish_reason；与 §1.1 基线一致（46.7s/13.5s 量级）；无 60s 超时失败；无简历内容/Key 打印 |
| 文档/配置 | `config/settings.yaml`、README 配置说明、`config_sync` | 新配置有默认值/注释（非密钥）；`config_sync` 通过且 config_items 无漂移；`check_docs_consistency` PASS |

**不通过判据（任一即退回）**：默认模型/超时/输出行为被改动且无用户授权；manifest 配置优先级混乱/两套预算冲突；finish_reason=length 静默接受截断；旧 run 兼容崩溃；默认下发 `max_tokens`、显式配置超过 manifest 上限，或空输出/截断/重试路径的 usage、`finish_reason` 丢失。

### 6.2 A2：异步队列 + 状态矩阵 + 前端

| 验收项 | 命令 / 操作 | 预期 / 通过判据 |
| --- | --- | --- |
| 表与索引 | 新 `tests/test_screening_jobs_db.py`（服务层/BusinessStore 级） | ① `screening_jobs` 列齐全（含 `cancel_requested_at`、lease/heartbeat、idempotency_key/request_hash）；② 同 application 第 2 个 queued/running 插入被部分唯一索引拒绝；③ 前一个 succeeded/failed/cancelled 后允许新任务；④ 同幂等键同 hash 返回原 job；同 key 不同 hash 抛/返回冲突；⑤ 重复迁移幂等（`CREATE TABLE/INDEX IF NOT EXISTS`）；⑥ `screening_runs` schema/CHECK 未被修改（对比 `sqlite_master` 改前改后） |
| 内联模式与旧测试改造 | `tests/conftest.py` 新 helper；`git grep -n "api/screenings\|api/decisions" tests --include='*.py'` 盘点并逐个改造 9 文件/48 处 | ① inline 模式 POST 返回 202 + job_id，随后 helper 取到最终状态/报告/题单；② 无新增 sleep 等待（inline 立即完成）；③ 全量测试 0 failed；④ 已确认无残留旧的“POST 后直接断言 201/awaiting_hr”式假设 |
| 状态覆盖矩阵（参数化） | 新 `tests/test_screening_job_api_matrix.py` | 对 queued/running/cancelling/awaiting_hr/completed/rejected_by_hr/rejected_hard_gate/needs_manual_education/unqualified/error/failed/cancelled 每个状态断言：列表含行且字段正确；`GET /{app}` 200 与 payload；`/report` 状态（409 REPORT_NOT_READY / 200 preliminary/final）；`/question-sets` 200 generating / 200 locked / 404；`/export` 409 QUESTION_SET_NOT_READY；`DECISIONS` 预检；无 404 闪烁；错误信息脱敏 |
| 列表可见性 | API 测试 + Playwright E2E | ① 提交筛选后在 `screening_jobs` queued 状态立即 `GET /api/screenings?application_id=...` 返回 queued 行（含 job_title/filename/run_version/stage/review_stage）；② 刷新页面（reload）仍显示排队/运行中；③ 任务终态后列表无重复行、只有一条该申请记录；④ limit/filter 在合并后仍正确 |
| 决策预检 | 新 `tests/test_screening_job_decision_precheck.py` | ① 线程不存在/无 snapshot/非 hr_gate interrupt（如停在其它节点/已是终态）时 POST /api/decisions → 409 `SCREENING_NOT_ACTIONABLE`（只读终态保持原码），且 `screening_jobs` 不新增行、LLM 调用数 0；② 线程确实在 hr_gate 且无活跃 job → 通过/驳回返回 202 并生成 job；③ 已有活跃 job → 409 `SCREENING_JOB_ACTIVE`；④ 同幂等键重放返回同一 job，不多跑 LLM；⑤ 待定/淘汰保持同步 200 现有行为 |
| 幂等 | 测试 | 同 Idempotency-Key 同 body 并发/串行 → 仅 1 个 job、1 次筛选 LLM 执行；不同 body → 409 `IDEMPOTENCY_CONFLICT`；无 key 并发双 POST → 1 个 202 + 1 个 409 `SCREENING_JOB_ACTIVE`（或约定同返回策略，写测试）；request_hash 不含 trace_id/时间 |
| 启动恢复（故障注入） | 新 `tests/test_screening_job_recovery.py`，用可控 fake provider/engine 计数 | 逐条验证 §2.1 恢复表：(a) queued 重启→执行一次；(b) running 无 thread→start 一次；(c) running 已 hr_gate interrupt→只调用 `record_awaiting_hr_run` 投影，**LLM 调用数=0、不重新 start**；(d) running 非终态无 interrupt→`ainvoke(None)` 续跑完成；(e) 终态→只收尾，不重跑；(f) `RUN_VERSION_CONFLICT`→job failed error_code=RUN_VERSION_CONFLICT，业务库无伪造成功；(g) 投影失败重试→不重新 start，重试成功/耗尽失败明确；(h) 租约过期+重复恢复并发→仅一个 worker CAS 成功，同 job 单终态；每项核对 action 投影清单（§2.1 表）表行数/状态/题单 locked/outbox/decision 记录 |
| 取消 | 新 `tests/test_screening_job_cancel.py` | ① queued 取消→cancelled、LLM 0 次；② running 取消（技能桩卡住）→置 cancel_requested_at、API 映射 cancelling，节点边界停止→cancelled，无部分题单/报告/新版本写入；③ 终态竞态（节点已完成/题单已锁/transition_reject 已提交）→终态优先，job succeeded，记录 cancel_ignored；④ 取消后重新提交同 application→允许（活跃索引释放）；⑤ API 层不写 `screening_runs.cancelled`（CHECK 不破）；若暴露 cancel 端点则补 404/409/202 测试 |
| 关停 | 集成测试（启动 lifespan / 发送 stop 事件） | 运行中收到停止：不认领新任务、当前节点完成后退出；强杀模拟后下次启动按恢复表恢复；README/runbook 写明 `--timeout-graceful-shutdown ≥75` 与禁止多进程 |
| 并发 | `tests/test_fresh_eval_api_concurrency.py` + 新队列并发用例 | 现有并发测试全过；双 POST/worker+decision/恢复并发无 `cannot start a transaction within a transaction` / 500；无丢更新 |
| SSE 事件 | API 测试 | 重连 `Last-Event-ID` 场景不重复/不漏（修复 `resume_complete` 死变量与 turn_start 重发）；job stage 事件按序 |
| 前端 | `cd web && npm run typecheck && npm run build`；`npx playwright test` | typecheck/build exit 0；新增 E2E 覆盖：提交后无刷新显示排队/运行中、刷新后保留、失败+重试、生成中导出 disabled、SSE/轮询终态、取消（如暴露）；既有 11 条 E2E + zzz 质量门禁全过 |
| 真实 `.env` 验收（用户） | 用户运行真实简历 1–2 份，观察 UI/日志/数据库，记录 `POST /api/screenings` 响应时间 | 接单 P95/单次 ≤1s（报告实测值）；UI 阶段推进；刷新不丢；到 awaiting_hr 报告正确；若中途重启服务可恢复；无假分/占位报告；无 PII 泄露 |

**不通过判据**：任意状态端点出现 404 闪烁/假数据；`screening_runs` 表结构或 CHECK 被改；`POST /api/decisions` 可在线程非 hr_gate 时入队；恢复时出现重复 `start`/重复 LLM 调用/重复终态；取消出现半写题单/半写报告或未定义行为；多进程未在 runbook 禁止。

### 6.3 A3：阶段优化（阶段 2，逐项开关 + 质量门）

| 验收项 | 命令 / 操作 | 预期 / 通过判据 |
| --- | --- | --- |
| 计量基线 | A1 投影脚本输出 A/B 前基线 | 每 purpose：n 次、P50/P95、prompt/completion tokens、model、max_tokens、finish_reason、失败/重试率；与 §1.1 同量级（resume-extract≈46.7s 为首靶点） |
| resume-extract 优化 | 新增/更新测试 + golden 回归 + 真实 A/B（用户授权） | ① 质量门：golden 3 JD/36 简历 strict PASS；评分/证据/题单与改前对比漂移逐项有解释并经用户确认；② 证据 quote 回验不降级（仍来自原文）；③ 模板 sha 若改则 manifest/测试/文档同步且走评审（不悄悄改）；④ 真实同一样本 A/B 达阶段 2 SLO（P50≤45/P95≤70，n/口径按 §2.0），否则如实写未达标不粉饰；⑤ 失败/重试计入原始样本；⑥ 成本/token 变化报告 |
| question_gen 3 批 | 新测试 + 真实 A/B | ① 3 批合并后 `validate_question_set` 全过（题量≥10、难度三档配额、must-have 100%、gap 覆盖、anchors 5/3/1、follow_ups、歧视词、jaccard 去重）；② 任一批 LLM 失败只重试该批，不整卷重跑（调用次数断言）；③ hash 口径与 locked 语义不变；④ 补题轮契约（保留已过题/只补缺口或明确整卷）有测试锁定，不重复/不静默覆盖；⑤ 真实题单 P50≤25s/P95≤40s（若授权/达标），否则写明；⑥ 导出/锁定行为不回归 |
| 面试优化 | 新测试 + E2E + 真实 A/B | ① evaluate 异步 pending 时：终局回合/提前结束/下一轮 plan 必须等待或明确拒绝，不出现缺评分/旧评分覆盖；重放幂等；崩溃后 pending 可恢复；② analyze 优化后同一样本 A/B 达 SLO（P50≤8/P95≤15）或如实未达标；③ 思维/计划/回复/评分契约测试全过、12 节点/2 interrupt 未变；④ SSE 重连/流式（若做）不重不漏；⑤ E2E 面试全流程通过 |
| 模型分层（如授权） | 配置测试 + 真实 A/B | ① `match_scores`/`repair_evidence` 未换模型（除非用户另行拍板）；② purpose 级配置生效、缺省回退；③ 真实 A/B 分数/证据/题单/面试评分对比有报告、无未解释漂移；④ 成本变化明示 |
| 全量回归 | `pytest` 全量、`check_docs_consistency`、前端 typecheck/build/Playwright | 0 failed/0 skipped；文档计数同步；E2E 全过 |

**不通过判据**：用多并发/高成本换时间未报告；分数/证据漂移未解释；截断静默通过；evaluate pending 导致终局或下一轮读了未完成评估；题单重生成丢已通过题；SLO 未达标却写“已优化”。

### 6.4 B1：合并 3 对 helper

| 验收项 | 命令 / 操作 | 预期 / 通过判据 |
| --- | --- | --- |
| 引用盘点 | `git grep -n "_render_prompt\|_sha256_text\|_clean_state"`；检查 tests monkeypatch | 所有调用点清单；原函数名仍可 import（别名保留）；无测试 monkeypatch 副作用 |
| 等价性 | 新旧函数同输入对比脚本 / AST 比对 | 去 docstring 后函数体逻辑等价；异常类型/文案/返回值一致；`PromptLoader` 各自实例缓存保留（两个场景不同模板不串缓存） |
| 回归 | 定向 + 全量 pytest | 全过；无测试需要改断言语义（只允许改 import/alias）；diff 仅限新 helper 模块 + 对应 import |
| 体积 | `wc -l` 统计 | 重复定义消除（grep 只剩共享定义 + 别名）；无新增抽象层 |

### 6.5 B2：拆 `_make_nodes`

| 验收项 | 命令 / 操作 | 预期 / 通过判据 |
| --- | --- | --- |
| 基线快照先立 | `pytest tests/test_graph_topology_snapshot.py -q`（在未重构 commit 先跑） | 通过，冻结 16 节点、边/条件路由、入口/出口、interrupt 行为；记录基线 commit |
| 纯移动 | `git diff --stat`；审阅 diff | 仅函数/常量拆分移动与 import 调整，无逻辑/文案/错误码/state key 改动；如需拆 hr_gate helper 单独 commit |
| 拓扑不变 | 同一快照测试 + 全量/定向 | 16 节点/23 边/条件路由/入口出口 完全一致；`test_graph.py`/`test_interview_graph.py`/M1–M3 契约全过 |
| 体积 | `wc -l app/engine/graph.py app/engine/nodes/*.py` | `graph.py` ≤500 行；单节点模块 ≤450 行；模块职责与 §3.2 一致 |
| 端到端 | Playwright E2E 全过 | 场景一/二流程不变（含 zzz 质量门禁） |

### 6.6 B3：拆 `create_app`

| 验收项 | 命令 / 操作 | 预期 / 通过判据 |
| --- | --- | --- |
| 基线路由快照先立 | `pytest tests/test_routes_snapshot.py -q`（改前） | 通过：`(methods, path, name, order)`、静态回退/404/SSE 行为冻结；记录基线 |
| 路由/协议不变 | 同一快照 + 现有 API 契约测试（m1/m3/visibility/resume viewer/events/SSE） | 路径、方法、顺序、状态码、信封、错误码、响应头、SSE header、静态 404/503/SPA 回退全一致；无循环 import |
| 体积 | `wc -l app/api/app.py app/api/routes/*.py app/api/common.py` | `app.py` ≤350 行；单 route 文件 ≤500 行 |
| 回归 | 全量 pytest + `npm run build` + Playwright E2E | 全过（含静态托管/前端路由 E2E） |

### 6.7 B4：前端视图拆分

| 验收项 | 命令 / 操作 | 预期 / 通过判据 |
| --- | --- | --- |
| 试点 ReportDetailView | 每抽一个 composable/组件后：`npm run typecheck`、`npm run build`、`npx playwright test scenario-one zzz-hr-resume-viewer zz-quality` | 每步 exit 0；46 个去重 `data-testid` 与文案/样式不变；无重复请求（E2E/网络断言或代码审查）；主视图行数下降、子组件 ≤400 行；无新增依赖 |
| 其余视图 | 同上逐视图 | 主视图 ≤~800 行；typecheck/build/E2E 全过；无视觉/响应式/a11y 回退（zz-quality 通过）；行为/请求契约不变 |
| 取舍报告 | 报告写明未拆部分与理由 | 不改行为、不引入风险 |

### 6.8 C1/C2：测试卫生

| 验收项 | 命令 / 操作 | 预期 / 通过判据 |
| --- | --- | --- |
| helper 收拢 | 改前清单（文件、签名、默认值差异）；改后 `pytest` 全量 | 工厂函数保留各自默认值语义；无断言语义变化；diff 清晰；全量 0 failed/0 skipped；计时不显著变慢；重复定义数量下降 |
| 低价值测试清单 | 每个拟删/改测试列“文件:行/为什么无价值/由谁覆盖/复评人” | 只删真正无效项（如源码字符串断言改行为断言）；`semver` 合并参数化；rag 空循环前置非空断言；不减少有效覆盖；独立复评同意；README collect 计数同步 |

### 6.9 交付/复评证据包（每候选）

1. commit 列表/base 与 diff 统计；2. 全量/定向/collect 输出摘要；3. typecheck/build/E2E 输出摘要；4. `check_docs_consistency` 输出；5. 真实 `.env` 脱敏证据（仅最终性能优化 A3 与 A2 上线验证需要，由用户执行；其他候选注明“真实 E2E 未验收”）；6. 新增测试清单与失败/回滚演练；7. 独立复评报告（证据矩阵 + P0/P1/P2 + 结论词表）。
