# 性能 v2 A1 真实 `.env` 端到端验证记录（2026-12-21）

## 1. 结论

- **通过（3 次真实链路，同一份真实简历与金标 JD）**：修复后的 `feature/perf-v2-a1` 在真实 `.env` 模式下完成 3 次真实简历筛选（`app-a1fix-001`/`002`/`003`；首次为根因验证，后两次补运行期阶段与事件证据），`resume-extract` 均正常返回，不再出现 `LLM_EMPTY_OUTPUT` / 3 次重试。
- 统计级验收、真实浏览器 E2E、真实 RAG（当前环境为 `hash` 降级）、题单/面试链路**未验收**，本记录不将其包装为已验收。

## 2. 被测基线与隔离环境

| 项 | 值 |
| --- | --- |
| 代码基线 | `feature/perf-v2-a1` @ `afdd622`（含 `8a779e9`、`4640f59`、`f28694b`、`afdd622`） |
| 启动方式 | 主仓库 cwd + `--app-dir D:/PythonProject/AI_meeting_perf_v2_a1`，uvicorn `127.0.0.1:8002`（未触碰 8000/8010/8001 旧进程） |
| 运行模式 | `/api/health`：`mode=real`、`llm_mode=real`；config_cache `l2_backend=redis`/`enabled` |
| 数据隔离 | `data/_a1_real_fix_20261221/`（SQLite `recruit.sqlite`、checkpoints、本地对象目录、响应 JSON；gitignored） |
| 对象存储 | 本地回退（`MINIO_ENDPOINT` 置空；`backend=local`） |
| RAG | `built=false`、`backend=local_seed`、`embedding_backend=hash`、`reranker_backend=hash`、`degraded=true`（既有环境状态，本次筛选未进入题单阶段） |
| 真实简历/JD | 用户本机真实 PDF（路径/姓名不落库）、金标 `tests/fixtures/golden/jd-ai-agent/jd.json` |
| 单次授权口径 | 共 3 次真实筛选：目录 A（`data/_a1_real_fix_20261221`）1 次 `app-a1fix-001`；目录 B（`data/_a1_real_fix_20261221_b`）2 次 `app-a1fix-002`/`app-a1fix-003`（其中 002 因蓝军触发二次复核，含额外 LLM 调用）。每次筛选的 LLM skill 调用数见 §4/§8；未重跑题单/面试。执行时间：`step_runs.created_at` 为 UTC 05:46:38 / 05:56:07 / 05:58:21，即 Asia/Shanghai 13:46:38 / 13:56:07 / 13:58:21；运行时业务代码与 `afdd622` 一致，之后的 `96b61a3`/`14ef695`/`494d520` 仅改文档 |

## 3. 调用过程（脱敏）

1. `POST /api/jobs`（金标 JD，`job_id=jd-ai-agent`）→ `201`。
2. `POST /api/resumes`（真实 PDF，`job_id=jd-ai-agent`）→ `201`，`parse_status=parsed`（doc_id 保留在隔离库，不写入本记录）。
3. `POST /api/screenings`（`application_id=app-a1fix-001`）→ **`201`，耗时 86.5s**；返回 `status=awaiting_hr`。

## 4. 关键证据（来自隔离 SQLite `step_runs` 与响应 JSON）

| 项 | 实测 |
| --- | --- |
| 最终状态 | `awaiting_hr`（`screening_runs.status=awaiting_hr`） |
| 硬门槛 | `hard_gate.status=passed`、`required=bachelor`、`actual=master` |
| `extract-profile` | `ok=true`、`prompt_version=extract-profile@v0.2`、`max_tokens=null`、`finish_reason=stop`、`truncated=false`、`prompt_tokens=2653`、`completion_tokens=1343`、`tokens=3996`、`latency_ms=5011.194`、`model=deepseek-flash` |
| `resume-extract` | `ok=true`、`prompt_version=resume-extract@v0.2`、`prompt_hash=d38016f5…`、`max_tokens=null`、`finish_reason=stop`、`truncated=false`、`prompt_tokens=5985`、`completion_tokens=15320`、`tokens=21305`、`latency_ms=39060.203`、`model=deepseek-flash`、`error_code=""` |
| `match-score` | `ok=true`、`prompt_version=match-score@v0.2`、`finish_reason=stop`、`max_tokens=null`、`truncated=false`、`prompt_tokens=8942`、`completion_tokens=4842`、`tokens=13784`、`latency_ms=16632.605`、`model=deepseek-flash` |
| `repair-evidence` | `ok=true`、`finish_reason=stop`、`max_tokens=null`、`truncated=false`、`prompt_tokens=9711`、`completion_tokens=4315`、`tokens=14026`、`latency_ms=19050.847`、`model=deepseek-flash` |
| `blue-team-review` | `ok=true`、`finish_reason=stop`、`max_tokens=null`、`truncated=false`、`prompt_tokens=6493`、`completion_tokens=1241`、`tokens=7734`、`latency_ms=6596.781`、`model=deepseek-flash` |
| LLM 调用数 | 本次筛选共 **5 次 LLM skill 调用**：`extract-profile`、`resume-extract`、`match-score`、`repair-evidence`、`blue-team-review` 各 1 次（`ingest-parse` 为确定性节点，不计入）；此前写“4 次”漏列 `extract-profile`，已在此更正 |
| `step_runs` 行数 | 10 行（`ingest_parse`、`extract_profile`、`hard_filter`、`match_draft`、`evidence_verify`、`repair_evidence`、`evidence_verify`、`aggregate_score`、`blue_team_reflect`、`hr_gate`；`latency_ms` 取自 `output_json.skills[]` 明细） |
| 失败/重试信号 | 无 `LLM_EMPTY_OUTPUT`、无 `LLM_TRUNCATED`、无 `resume_extract_failed`；每次 LLM skill 调用在 `step_runs` 中恰出现 1 条（`ok=true`），无 schema 重试追加条目；`match_draft.skills` 恰含 `resume-extract` 与 `match-score` 各 1 条 |
| 匹配报告 | `match_report` 已生成（11 维）；`total=null`、`decision_suggestion=待人工核实`、`flags=['optional_dim_zeroed:d08','optional_dim_zeroed:d09','insufficient_core:d04','evidence_repair_started:d03,d10']`；`hard_gate` 已通过，`d04` 为证据不足，属业务判定而非提取失败。注意此时 `match_reports` 数据表为空，报告内容在创建响应 JSON 与图快照中（`/api/screenings/{id}/report` 路由存在，但本次隔离产物未保存其真实 GET 响应，见 §6）；落表发生在 HR 决策后的持久化节点，本次未触发 HR 决策 |
| 脱敏 | 本记录不含真实姓名、简历原文、quote、完整文件路径、API Key；`.env` 未被读取或打印 |

## 5. 与失败基线的对照

| 项 | 修复前（真实 `.env`，A1 首轮） | 修复后（本次） |
| --- | --- | --- |
| `resume-extract` | 默认下发 `max_tokens=8192`，返回空内容，`LLM_EMPTY_OUTPUT`，重试 3 次失败（87.18s / 108.71s） | 默认不下发 `max_tokens`（`max_tokens=null`），一次成功，`finish_reason=stop`，39.06s |
| 失败审计 | 空输出路径 `tokens=0/null`、无 `finish_reason` | 成功路径记录 usage/finish_reason；失败路径累计逻辑由单测覆盖（本次未触发失败） |
| 端到端状态 | `status=error`，无 `match_report` | `status=awaiting_hr`，`match_report` 生成 |

## 6. 未验收 / 边界

- 3 次真实运行均为同一份真实简历/金标 JD 的单次链路，非统计指标验收；多份样本、不同岗位与真实模型质量未验收。
- 真实浏览器/UI 操作未执行；本记录通过 API 驱动，前端展示以自动化测试为准。
- 真实 RAG（BGE-M3/Milvus/Reranker）在当前环境仍为 `hash` 降级，题单生成与场景二面试未在本轮真实链路中执行。
- 修复后失败路径（`LLM_EMPTY_OUTPUT`/`LLM_TRUNCATED` 的真实触发）未在真实 `.env` 中触发，其 `usage/finish_reason` 行为目前由 `tests/test_a1_followup.py` 单测验证。
- schema 重试次数没有独立的持久化计数字段可直接证明为 0；本次依据 `step_runs` 中每个 LLM skill 仅 1 条 `ok=true` 记录、无重试追加条目与无错误码推断未发生重试。
- 运行中 `stage`/`stage_state`、阶段序列与 `/events` 的 `type=stage` 事件已在 §8 的第 2、3 次真实运行中实测（此前 §1 首轮探针未轮询，已补测）；`/events` 在完成后的最终响应只保留 `run_status`/`snapshot`，`stage` 事件仅在运行期间可见，该现象如实记录。
- 失败路径若网关未返回 `finish_reason`，实现会以最近一次失败调用的 `last_finish_reason` 兜底；这是为避免误判截断的既有约定，本次真实成功链路未受影响，失败场景需由单测覆盖。
- `hr_gate` 步骤的 `error=interrupted` 是 LangGraph 人工门中断的正常语义，不是执行失败；POST 墙钟耗时（如 86.5s）与各步骤耗时之和存在精度/调度差异，以 skill 明细 `step_runs.output_json.skills[].latency_ms` 为准（与步骤级 `step_runs.latency_ms` 相差约 0.07–1.0ms）。
- `GET /api/screenings/{id}/report` 的真实 GET 响应未在隔离产物中保存；报告内容由创建响应 `match_report` 11 维确认（该路由代码存在，见 `app/api/app.py:1214`）。
- A1 分支是否合并 `main`、性能方案 A2/A3/B 是否启动，待用户确认。

## 7. 复评入口

- 独立复评：请复核本记录、`feature/perf-v2-a1` 当前 HEAD、隔离库证据（`data/_a1_real_fix_20261221/recruit.sqlite`、`data/_a1_real_fix_20261221_b/recruit.sqlite`）与 `docs/reviews/perf-v2-a1-fix-plan-001.md` 的 F1–F5。
- 复评重点：① `resume-extract` 是否确实不再下发默认 `max_tokens`、usage/finish_reason 是否可见；② 失败路径单测是否覆盖 F2/F3；③ 本记录是否存在未披露的验收夸大；④ A1 是否可签收；合并 main 由用户明确确认。

## 8. 复评 P1 关闭补充证据（第 2、3 次真实运行）

### 8.1 运行方式与隔离

- 服务：主仓库 cwd + `--app-dir D:/PythonProject/AI_meeting_perf_v2_a1`，`127.0.0.1:8002`；`/api/health` 为 `mode=real`、`llm_mode=real`、对象存储 `local`。
- 隔离数据：`data/_a1_real_fix_20261221_b/`（`recruit.sqlite`、`checkpoints.sqlite`、`objects/`、`stage_probe.json`、`stage_events_probe.json`）；均为 gitignored，不含真实简历原文或 Key。
- 真实样本：同一份用户本机 PDF 与金标 JD `jd-ai-agent`；`app-a1fix-002`、`app-a1fix-003` 均通过 `POST /api/screenings` 提交。

### 8.2 运行中 stage/stage_state、阶段序列与 events（关闭 P1-1）

| 运行 | POST 结果 | 运行中 GET 采样（status / stage / stage_state） | `/events` 观测 |
| --- | --- | --- | --- |
| `app-a1fix-002` | `201`、118.16s、`awaiting_hr` | `pending`：`extract`→`resume_extract`→`match_score`→`repair`→`blue_team`，每段 `stage_state=running`；切换时刻约 t=1.0/5.1/50.3/64.6/69.7s | 运行期间未轮询 `/events`；完成后 `/events` 仅 `run_status`、`snapshot`（无 `stage`） |
| `app-a1fix-003` | `201`、89.67s、`awaiting_hr` | `pending`：`extract`→`resume_extract`→`match_score`→`repair`→`blue_team`，每段 `stage_state=running`；切换时刻约 t=1.0/5.3/57.2/72.6/75.2s | 运行中捕获到 `type=stage` 事件 5 条：`extract`、`resume_extract`、`match_score`、`repair`、`blue_team`（载荷键含 `stage`/`state`/`seq`/`run_version`/`created_at`/`updated_at`）；另有 `type=snapshot`；完成后最终响应仅 `run_status`、`snapshot` |

- 说明：运行中 `GET /api/screenings/{app}` 未暴露完整 snapshot 时返回 `status=pending`、`stage`、`stage_state=running`、`stage_updated_at`；`/events` 的 `type=stage` 为运行期内存阶段记录，完成后不再保留，属于既有实现语义。
- `app-a1fix-002` 中蓝军触发了二次复核（`blue_team_reflect` 阶段出现额外 `match-score`/`blue-team-review` 调用），因此该次共 8 条 skill 记录（`ingest-parse` + 7 次 LLM 调用），而 `app-a1fix-003` 为 6 条 skill 记录（`ingest-parse` + 5 次 LLM 调用）。两次均无 `failed`。

### 8.3 运行 3 的指标与调用审计字段（关闭 P1-2 并补 runbook 字段）

`app-a1fix-003`（`load_skill_metrics` + `step_runs` 交叉核对，均为 `mode=real`、`model=deepseek-flash`、`max_tokens=null`、`finish_reason=stop`、`truncated=false`、`ok=true`）：

| skill | calls | ok | failed | usage_known_calls | tokens（prompt+completion） | 说明 |
| --- | --- | --- | --- | --- | --- | --- |
| `extract-profile` | 1 | 1 | 0 | 1 | 3839（2653+1186） | 版本 `extract-profile@v0.2`，latency 4769.698ms |
| `resume-extract` | 1 | 1 | 0 | 1 | 24488（5985+18503） | 版本 `resume-extract@v0.2`，latency 52096.237ms |
| `match-score` | 1 | 1 | 0 | 1 | 13636（9236+4400） | 版本 `match-score@v0.2`，latency 15570.227ms |
| `repair-evidence` | 1 | 1 | 0 | 1 | 9897（9499+398） | 版本 `match-evidence-repair@v0.2`，latency 2247.573ms |
| `blue-team-review` | 1 | 1 | 0 | 1 | 8532（6690+1842） | 版本 `blue-team-review@v0.1`，latency 14777.233ms |
| `ingest-parse` | 1 | 1 | 0 | 0 | 0 | 确定性节点，`model=real:deepseek-flash`（`mode=real`）仅为记录字段，无 LLM 调用 |

- `load_skill_metrics` 的 `by_skill` 中 `model`/`max_tokens` 聚合字段本次为 `None`；上表模型与预算字段来自 `step_runs.output_json.skills[]`，`calls/ok/failed/usage_known_calls` 来自 `by_skill`，两者已交叉核对一致（5 个 LLM skill 均 calls=ok=usage_known_calls=1、failed=0）。
- 运行 3 的 `step_runs` 仍为 10 行；`match_reports` 表为空，报告内容见创建响应 `match_report` 与图快照（`/api/screenings/app-a1fix-003/report` 路由存在，但本次隔离产物未保存该 GET 响应，列为未留证边界；`total=null` 为 `d04` 证据不足的业务判定）。
- 3 次运行均未出现 `LLM_EMPTY_OUTPUT`、`LLM_TRUNCATED`、`resume_extract_failed`；`resume-extract` 均一次成功、`max_tokens=null`、`finish_reason=stop`。
