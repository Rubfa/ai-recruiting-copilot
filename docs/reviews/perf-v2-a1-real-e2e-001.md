# 性能 v2 A1 真实 `.env` 端到端验证记录（2026-12-21）

## 1. 结论

- **通过（单次真实链路）**：修复后的 `feature/perf-v2-a1` 在真实 `.env` 模式下完成 1 次真实简历筛选，`resume-extract` 正常返回，不再出现 `LLM_EMPTY_OUTPUT` / 3 次重试。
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
| 单次授权口径 | 1 份筛选（含 4 次 LLM 阶段调用）；未额外重跑题单/面试 |

## 3. 调用过程（脱敏）

1. `POST /api/jobs`（金标 JD，`job_id=jd-ai-agent`）→ `201`。
2. `POST /api/resumes`（真实 PDF，`job_id=jd-ai-agent`）→ `201`，`parse_status=parsed`（doc_id 保留在隔离库，不写入本记录）。
3. `POST /api/screenings`（`application_id=app-a1fix-001`）→ **`201`，耗时 86.5s**；返回 `status=awaiting_hr`。

## 4. 关键证据（来自隔离 SQLite `step_runs` 与响应 JSON）

| 项 | 实测 |
| --- | --- |
| 最终状态 | `awaiting_hr`（`screening_runs.status=awaiting_hr`） |
| 硬门槛 | `hard_gate.status=passed`、`required=bachelor`、`actual=master` |
| `resume-extract` | `ok=true`、`prompt_version=resume-extract@v0.2`、`prompt_hash=d38016f5…`、`max_tokens=null`、`finish_reason=stop`、`truncated=false`、`prompt_tokens=5985`、`completion_tokens=15320`、`tokens=21305`、`latency_ms=39060.203`、`error_code=""` |
| `match-score` | `ok=true`、`prompt_version=match-score@v0.2`、`finish_reason=stop`、`max_tokens=null`、`tokens=13784`、`latency_ms=16632.605` |
| `repair-evidence` | `ok=true`、`finish_reason=stop`、`tokens=14026`、`latency_ms=19051.088` |
| `blue-team-review` | `ok=true`、`finish_reason=stop`、`tokens=7734`、`latency_ms=6597.356` |
| `step_runs` 行数 | 10 行（`ingest_parse`、`extract_profile`、`hard_filter`、`match_draft`、`evidence_verify`×2、`repair_evidence`、`aggregate_score`、`blue_team_reflect`、`hr_gate`） |
| 失败/重试信号 | 无 `LLM_EMPTY_OUTPUT`、无 `LLM_TRUNCATED`、无 schema retry、无 `resume_extract_failed`；`match_draft.skills` 恰含 `resume-extract` 与 `match-score` 各 1 条 |
| 匹配报告 | `match_report` 已生成（11 维）；`total=null`、`decision_suggestion=待人工核实`、`flags=['optional_dim_zeroed:d08','optional_dim_zeroed:d09','insufficient_core:d04','evidence_repair_started:d03,d10']`；`hard_gate` 已通过，`d04` 为证据不足，属业务判定而非提取失败 |
| 脱敏 | 本记录不含真实姓名、简历原文、quote、完整文件路径、API Key；`.env` 未被读取或打印 |

## 5. 与失败基线的对照

| 项 | 修复前（真实 `.env`，A1 首轮） | 修复后（本次） |
| --- | --- | --- |
| `resume-extract` | 默认下发 `max_tokens=8192`，返回空内容，`LLM_EMPTY_OUTPUT`，重试 3 次失败（87.18s / 108.71s） | 默认不下发 `max_tokens`（`max_tokens=null`），一次成功，`finish_reason=stop`，39.06s |
| 失败审计 | 空输出路径 `tokens=0/null`、无 `finish_reason` | 成功路径记录 usage/finish_reason；失败路径累计逻辑由单测覆盖（本次未触发失败） |
| 端到端状态 | `status=error`，无 `match_report` | `status=awaiting_hr`，`match_report` 生成 |

## 6. 未验收 / 边界

- 单份真实简历单次运行，非统计指标验收；多份样本、不同岗位与真实模型质量未验收。
- 真实浏览器/UI 操作未执行；本记录通过 API 驱动，前端展示以自动化测试为准。
- 真实 RAG（BGE-M3/Milvus/Reranker）在当前环境仍为 `hash` 降级，题单生成与场景二面试未在本轮真实链路中执行。
- 修复后失败路径的 `usage/finish_reason` 行为目前由 `tests/test_a1_followup.py` 单测验证；本次真实运行未触发失败路径。
- A1 分支是否合并 `main`、性能方案 A2/A3/B 是否启动，待用户确认。

## 7. 复评入口

- 独立复评：请 `evaluator-fresh` 复核本记录、`feature/perf-v2-a1` @ `afdd622`、隔离库证据（`data/_a1_real_fix_20261221/recruit.sqlite`）与 `docs/reviews/perf-v2-a1-fix-plan-001.md` 的 F1–F5。
- 复评重点：① `resume-extract` 是否确实不再下发默认 `max_tokens`、usage/finish_reason 是否可见；② 失败路径单测是否覆盖 F2/F3；③ 本记录是否存在未披露的验收夸大；④ A1 是否可签收；合并 main 由用户明确确认。
