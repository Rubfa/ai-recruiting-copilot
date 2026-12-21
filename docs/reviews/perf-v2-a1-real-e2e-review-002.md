# A1 真实链路复评 P1 关闭情况独立窄复评（review-002）

> 复评角色：独立窄复评人（全新上下文，不继承历史评审结论）
> 复评日期：2026-12-21（Asia/Shanghai）
> 复核基线：feature worktree `D:/PythonProject/AI_meeting_perf_v2_a1`，分支 `feature/perf-v2-a1`，HEAD `1618ffc`（父 `14ef695`，`main` 为 `8bc733c`，未合并 main），与 `origin/feature/perf-v2-a1` 同步
> 复核范围：仅前一份复评 `docs/reviews/perf-v2-a1-real-e2e-review-001.md` 的 P1-1 / P1-2 是否已被 `1618ffc` 关闭；独立核对隔离 SQLite/JSON、`load_skill_metrics`、证据文档、runbook 与文档一致性
> 约束遵守：未读取/打印 `.env` 与 API Key；未在报告或输出中写入真实简历 PII/原文/quote/完整路径；未发起真实 LLM 调用；未修改代码；未 commit/push/tag；未触碰 8000/8010/8001/8002 服务；仅写入本报告文件（`check_docs_consistency.py` 的 `TEMP` 按任务要求指向主仓库 gitignored 的 `data/_tmp_review_a1`）

## 1. 最终结论

| 项 | 结论 |
| --- | --- |
| 复评结论（三选一） | **通过** |
| P0 / P1 / P2 | **0 / 0 / 5** |
| P1-1（运行中 stage/stage_state/阶段序列/events 未记录） | **已关闭**：`app-a1fix-002`/`app-a1fix-003` 的真实运行中探针产物独立核对一致 |
| P1-2（“4 次 LLM 调用”实为 5 次、漏 `extract-profile` 及 runbook 字段） | **已关闭**：证据文档已改为 3 次真实运行、补 `extract-profile` 与 5 次 LLM skill 调用、§8.3 补齐 runbook 字段，且与 SQLite/`load_skill_metrics` 一致 |
| A1 自动化门禁 | **通过，可签收**（未重跑全量，引用 reviewer-001 的 882 passed，代码未变；本次独立复跑 `check_docs_consistency.py` 为 PASS） |
| A1 真实单次链路 | **通过，可签收**（范围仅 3 次同一份真实简历 + 金标 JD 的单次链路，非统计验收；P1-1/P1-2 已关闭） |
| A1 分支合并 main | **未执行，仍待用户明确确认**（`1618ffc` 不是 `main` 祖先；合并前不得直接推送 main） |

## 2. 证据矩阵

| # | 规则来源 | 文件 / 产物 | 验证方式 | 实测结果 | 结论 |
| --- | --- | --- | --- | --- | --- |
| 1 | 任务指定基线 `1618ffc`（父 `14ef695`） | git 日志 / diff | `git log --oneline -6`、`git diff --stat 1618ffc`、`git diff --name-status 14ef695..1618ffc`、`git diff --stat 1618ffc` | 工作树干净；HEAD=`1618ffc`，父=`14ef695`；`14ef695..1618ffc` 仅改 `docs/reviews/perf-v2-a1-real-e2e-001.md`（+51/−10）并新增 `docs/reviews/perf-v2-a1-real-e2e-review-001.md`（+94），共 2 文件 +145/−10；`git diff --stat 1618ffc` 为空；`git diff --stat afdd622..1618ffc -- app tests config prompts scripts` 为空（代码未变）；`git merge-base --is-ancestor 1618ffc main` 返回 1（未合并） | 通过 |
| 2 | P1-2：总数与 §4 `extract-profile` 行 | `docs/reviews/perf-v2-a1-real-e2e-001.md` §2/§4；隔离库 A `data/_a1_real_fix_20261221/recruit.sqlite` | 只读 URI `mode=ro` 查询 `screening_runs`/`step_runs`，提取 `output_json.skills` 元数据（不打印 PII） | `app-a1fix-001`：`status=awaiting_hr`、`total=None`、`decision_suggestion=待人工核实`、`match_reports` 0 行；`step_runs` 10 行；`extract-profile` 行：`ok=true`、`prompt_tokens=2653`、`completion_tokens=1343`、`tokens=3996`、`latency_ms=5011.194`、`max_tokens=None`、`finish_reason=stop`、`truncated=false`、`model=deepseek-flash`，与 §4 逐字段一致；`resume-extract` 5985/15320/21305/39060.203、`match-score` 8942/4842/13784/16632.605、`repair-evidence` 9711/4315/14026/19050.847、`blue-team-review` 6493/1241/7734/6596.781，均逐字段一致；共 6 条 skill 记录 = 5 个 LLM skill + `ingest-parse`；§2 已写“共 3 次真实筛选”，§4 已写“本次筛选共 5 次 LLM skill 调用”并注明更正 | 通过 |
| 3 | 3 次真实运行与隔离库 B 应用状态 | 隔离库 A、B 两处 `recruit.sqlite` | 只读查询 `screening_runs`/`step_runs`/`match_reports` | A 含 `app-a1fix-001`；B 含 `app-a1fix-002`、`app-a1fix-003`；三者 `status=awaiting_hr`、`job_id=jd-ai-agent`、`run_version=1`、`question_round=0`、`final_payload_json='{}'`；`match_reports` 均 0 行；A/B 各 1 份 `documents`、1 个 `jd-ai-agent` 岗位 | 通过 |
| 4 | P1-1：002 运行中 GET 阶段序列 | `data/_a1_real_fix_20261221_b/stage_probe.json`、`run_stage_probe.py` | 读取 JSON 样本与最终 `/events` 响应结构 | `post_status=201`、`post_elapsed=118.16`、完成后 `status=awaiting_hr`、响应中无 `stage`/`stage_state` 字段；62 条采样均为 `status=pending`，阶段序列 `extract→resume_extract→match_score→repair→blue_team`，各段 `stage_state=running`，切换时刻实测 1.04/5.13/50.29/64.61/69.73s（文档约 1.0/5.1/50.3/64.6/69.7s，一致）；探针脚本未在运行期轮询 `/events`，完成后 `/events` 仅 `run_status`、`snapshot` 2 条且无 `stage`，与 §8.2 一致；002 实际 `step_runs` 11 行（`blue_team_reflect` 两次：一次含 `blue-team-review`+`match-score`，一次含 `blue-team-review`），skill 记录 8 条 = `ingest-parse` + 7 次 LLM，与 §8.2 一致；`load_skill_metrics` 全部 `failed=0` | 通过 |
| 5 | P1-1：003 运行中 GET 阶段序列 + 捕获 `type=stage` 事件 | `data/_a1_real_fix_20261221_b/stage_events_probe.json`、`run_stage_events_probe.py` | 读取 JSON 样本、事件摘要与最终 `/events` 响应结构 | `post_status=201`、`post_elapsed=89.67`、完成后 `status=awaiting_hr`、最终响应无 `stage`/`stage_state`；5 条采样 `status=pending`，阶段序列 `extract→resume_extract→match_score→repair→blue_team`，各段 `stage_state=running`，切换时刻实测 1.0/5.29/57.2/72.64/75.22s（文档约 1.0/5.3/57.2/72.6/75.2s，一致），含 `stage_updated_at`；运行中捕获 `type=stage` 事件 5 条（阶段顺序一致）、`event_types_seen=['snapshot','stage']`；事件载荷键含 `stage`/`state`/`seq`/`run_version`/`created_at`/`updated_at`/`type`，与文档列举一致；说明：探针第 31 行按 `stage_state` 取值导致记录中的 `stage_state=None`，实际事件载荷键为 `state`；文档未声称事件的 `state` 取值，只列载荷键，故可接受；完成后 `events_final` 仅 `run_status`、`snapshot` 2 条且无 `stage`；003 `step_runs` 10 行、skill 记录 6 条 = `ingest-parse` + 5 次 LLM，`failed=0`，与 §8.2 一致 | 通过 |
| 6 | §8.3 `load_skill_metrics` 与 `step_runs` 审计字段 | `app/services/metrics.py`（feature worktree）+ 主仓库 `data/_a1_real_fix_20261221_b/recruit.sqlite`，`application_id='app-a1fix-003'` | 只读调用 `load_skill_metrics` 并交叉核对 `step_runs.output_json.skills` | `by_skill` 6 项与 §8.3 表一致：`extract-profile` 1/1/0/1/3839、`resume-extract` 1/1/0/1/24488、`match-score` 1/1/0/1/13636、`repair-evidence` 1/1/0/1/9897、`blue-team-review` 1/1/0/1/8532、`ingest-parse` 1/1/0/0/0；5 个 LLM skill 的 `step_runs` 元数据均 `model=deepseek-flash`、`max_tokens=None`、`finish_reason=stop`、`truncated=false`、`ok=true`、`error_code=''`、`mode=real`，版本与 latency 与表一致；聚合字段 `model`/`max_tokens` 为 `None`（聚合器未输出这两键，文档已如实说明）；**唯一不一致**：文末 `ingest-parse` 说明写 `mode=real:deepseek-flash`，实际 skill 元数据为 `mode=real`、`model=real:deepseek-flash`（见 P2-1） | 通过（含 P2-1） |
| 7 | 3 次运行错误信号总量 | A、B 两处 `recruit.sqlite` `step_runs` | 只读扫描 `error` 与 `output_json` 中错误码，及逐 skill 字段异常 | 3 次运行共 0 行命中 `LLM_EMPTY_OUTPUT` / `LLM_TRUNCATED` / `resume_extract_failed`；全部 skill 均 `ok=true`、`truncated=false`、`error_code=''`、`max_tokens=None`、`finish_reason=stop`（`ingest-parse` 为 `finish_reason=''`、`tokens=0`、`max_tokens=None`、`model=real:deepseek-flash`），LLM skill `model=deepseek-flash`、`mode=real`；非空 `step_runs.error` 仅 3 次 `hr_gate='interrupted'`，与 §6 说明一致；`resume-extract` 3 次均 `calls=1`、`ok=1` | 通过 |
| 8 | §6 未验收/边界披露完整性 | `docs/reviews/perf-v2-a1-real-e2e-001.md` §4/§6/§8.3 对照真实产物 | 逐条核对 | 已披露：3 次同简历/同 JD 非统计验收（§6:54）；浏览器/UI 未执行（§6:55）；真实 RAG 为 `hash` 降级、题单/面试未执行（§6:56；3 次响应 `rag_status` 实测均为 `built=false`/`degraded=true`/`embedding_backend=hash`/`reranker_backend=hash`）；失败路径真实触发未触发、由单测覆盖（§6:57；实测无错误码）；schema retry 无独立持久化计数（§6:58；`SkillMeta` 无 `repaired/attempts` 字段）；stage 事件完成后不保留（§6:59；两次探针最终 `/events` 仅 `run_status`/`snapshot`）；`finish_reason` 失败路径以 `last_finish_reason` 兜底（§6:60；`app/providers/llm.py:341,398` 存在且代码未变）；`hr_gate.error=interrupted` 正常语义与耗时口径差异（§6:61；实测一致）；合并 main/A2/A3/B 待用户确认（§6:62）；`match_reports` 表空、报告在响应/快照中（§4:41、§8.3:101；3 库 `match_reports` 均 0 行，创建响应 `match_report` 11 维、`total=null`、`d04` 证据不足） | 通过 |
| 9 | `check_docs_consistency.py` | feature worktree `scripts/check_docs_consistency.py`；主仓库 `.venv/Scripts/python.exe`；`TEMP`/`TMP`=主仓库 `data/_tmp_review_a1` | 在 feature worktree 运行，`PYTHONDONTWRITEBYTECODE=1` | 退出码 0：`PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）` | 通过 |
| 10 | `git diff --check`（本次两文件） | `git diff --check 1618ffc^..1618ffc` | 只读 git | **非空**：`docs/reviews/perf-v2-a1-real-e2e-review-001.md:3`、`:4`、`:5` 三处行尾空格（Markdown 硬换行）；证据文档本身无告警。非阻塞格式问题，见 P2-2 | 非阻塞发现 |
| 11 | 脱敏与隔离 | 证据文档、隔离数据目录、feature worktree | 正则计数（不打印匹配）+ `git check-ignore` + `git status --short` | 证据文档 email=0、手机号=0、身份证=0、`sk-` key=0；`data/_a1_real_fix_20261221*/` 命中 `.gitignore:9:data/`；feature worktree `git status --short` 干净；未读取/打印 `.env` | 通过 |
| 12 | A1 自动化门禁（代码未变） | `app`/`tests`/`config`/`prompts`/`scripts` | `git diff --stat afdd622..1618ffc -- app tests config prompts scripts` + 引用 reviewer-001 | **未重跑全量（引用 reviewer-001 的 882 passed，代码未变）**；代码自 reviewer-001 复跑后无改动（仅文档提交 `96b61a3`、`14ef695`、`1618ffc`）；本次独立复跑文档一致性 PASS | 通过 |

## 3. 发现清单（P0 / P1 / P2）

### P0（阻塞）：无

### P1（阻塞签收/合并）：无（P1-1、P1-2 均已关闭）

**P1-1 关闭依据**：真实运行 2/3 的 `stage_probe.json`/`stage_events_probe.json` 独立复核满足 runbook §2 验收标准——运行中 `GET` 200（探针仅在 200 时记录）且 `stage` 非空、`stage_state=running`、观察到 5 个不同阶段（≥2）；运行中 `/events` 捕获 5 条 `type=stage` 事件；完成后接口不再暴露 `stage`；§8.2 描述与实际产物一致，探针 `stage_state=None` 属探针字段取值问题且文档未声称未观测的 `state` 值。

**P1-2 关闭依据**：§2 改为“共 3 次真实筛选”；§4 补 `extract-profile` 行（2653/1343/3996/5011.194/`max_tokens=null`/`finish_reason=stop`/`ok=true`/`model=deepseek-flash`）并明确“5 次 LLM skill 调用”；§8.3 补齐 `calls/ok/failed/usage_known_calls/tokens(prompt+completion)/max_tokens/finish_reason/truncated/latency_ms/model` 字段；全部与只读 SQLite/`load_skill_metrics` 一致（除 P2-1 字段标签笔误）。

### P2（非阻塞发现/记录边界）

- **P2-1：§8.3 对 `ingest-parse` 的字段标签不准确。** `docs/reviews/perf-v2-a1-real-e2e-001.md:98` 写“`mode=real:deepseek-flash` 仅为记录字段”，实际 `step_runs.output_json.skills` 中该条为 `mode='real'`、`model='real:deepseek-flash'`（`load_skill_metrics.by_skill['ingest-parse'].models=['real:deepseek-flash']`）。不影响“确定性节点、无 LLM 调用、tokens=0”的结论，也不影响 LLM 调用计数/用量验收；建议改为“`model=real:deepseek-flash`（`mode=real`）仅为记录字段”。
- **P2-2：`git diff --check 1618ffc^..1618ffc` 非空。** 告警为 `docs/reviews/perf-v2-a1-real-e2e-review-001.md:3/4/5` 行尾两空格（Markdown 硬换行），证据文档无告警；与 fix-plan 3.1 “`git diff --check` 无输出”的形式期望有差异，属格式问题，不影响内容验收，后续可清理或复评接受。
- **P2-3：runbook §5 要求的“执行时间（Asia/Shanghai）”与运行 commit 未在证据文档中显式回填。** 文档仅标题日期 `2026-12-21` 与 §2 基线 `afdd622`，未写 3 次运行各自的执行时刻与运行时 `HEAD`；可由隔离库 `step_runs.created_at`（UTC 05:46:38 / 05:56:07 / 05:58:21，即 Asia/Shanghai 13:46:38 / 13:56:07 / 13:58:21）复核，且运行期间代码相对 `afdd622` 未变（后续仅文档提交）。属记录完整性小项。
- **P2-4：证据文档若干精度/措辞小瑕疵。** ① §1:5 仍写“完成 1 次真实简历筛选”，与 §2:19 汇总的 3 次真实筛选不一致（可理解为仅指首次运行，但建议统一）；② §4:39 节点列举把 `evidence_verify×2` 写在 `repair_evidence` 之前，实际时间序为 `evidence_verify → repair_evidence → evidence_verify`（行数 10 与节点集合一致）；③ §6:61 写“以 `step_runs` 的 `latency_ms` 为准”，而 §4/§8.3 表内 `latency_ms` 取自 `step_runs.output_json.skills[].latency_ms`，与 `step_runs.latency_ms` 步骤列存在约 0.07–1.0ms 差异，建议写明取 skills 明细口径。
- **P2-5：`/api/screenings/{id}/report` “可读”在隔离产物中无直接 GET 响应留证。** §4:41 与 §8.3:101 称 `/report` 可读，但 3 次运行的探针脚本与保存的 JSON 均未包含对 `/report` 的 GET 调用（仅创建/POST 响应含 `match_report` 11 维、`total=null`）；代码路由存在（`app/api/app.py:1214`）。报告内容本身已由创建响应复核，属“未留证”的表述，建议删除“GET `/report` 可读”或补一次真实只读 GET 记录。

## 4. 已核实/已公开的未验收边界

以下仍为**未验收**（文档已披露或由本次独立核对确认）：

- 3 次真实运行均为同一份真实简历 + 金标 JD 的单次链路，**非统计验收**；多份样本、不同岗位、真实模型质量未验收。
- 真实浏览器/UI 操作未执行（仅 API 驱动与自动化测试）。
- 真实 RAG（BGE-M3 / Milvus / Reranker）为 `hash` 降级，未验收；题单生成与场景二面试链路真实 `.env` 未执行。
- 失败路径（`LLM_EMPTY_OUTPUT` / `LLM_TRUNCATED` / `resume_extract_failed` 的真实触发）未在真实 `.env` 中触发，仅单测覆盖。
- schema retry 无独立持久化计数，只能由单条 skill 记录/无错误码推断为 0。
- 显式 `llm.purposes.<purpose>.max_tokens` 覆盖在真实 `.env` 链路未执行。
- `GET /api/screenings/{id}/report` 真实调用未留证（P2-5）。
- A1 合并 `main` 未执行，仍待用户明确确认；A2/A3/B 未开始。

## 5. 复评执行记录

- `git log --oneline -6`：`1618ffc` → `14ef695` → `96b61a3` → `494d520` → `afdd622` → `f28694b`；`main`=`8bc733c`；`origin/feature/perf-v2-a1`=`1618ffc`。
- `git diff --name-status 14ef695..1618ffc`：`M docs/reviews/perf-v2-a1-real-e2e-001.md`、`A docs/reviews/perf-v2-a1-real-e2e-review-001.md`；`git diff --stat 1618ffc` 空；`git diff --stat afdd622..1618ffc -- app tests config prompts scripts` 空；`git merge-base --is-ancestor 1618ffc main` = 1。
- 只读 SQLite（URI `mode=ro`）：A `app-a1fix-001` 10 行/6 skill 条；B `app-a1fix-002` 11 行/8 skill 条、`app-a1fix-003` 10 行/6 skill 条；三者 `awaiting_hr`、`match_reports` 0 行；错误码扫描 0 命中；非空 step error 仅 `hr_gate='interrupted'`×3。
- `load_skill_metrics`（feature worktree `app/services/metrics.py`，主仓 B 库，`application_id='app-a1fix-003'`）：6 个 skill 的 `calls/ok/failed/usage_known_calls/tokens` 与 §8.3 表一致。
- 探针 JSON：`stage_probe.json`（002，201/118.16s，62 样本，5 阶段，最终 events 2 条无 stage）；`stage_events_probe.json`（003，201/89.67s，5 样本，5 条 `type=stage` 事件，最终 events 2 条无 stage）。
- `check_docs_consistency.py`（feature worktree，主仓 `.venv/Scripts/python.exe`，`TEMP`/`TMP`=主仓 `data/_tmp_review_a1`）：`PASS: 6 份文档口径一致`，exit 0。
- `git diff --check 1618ffc^..1618ffc`：非空（review-001 3 处 trailing whitespace，见 P2-2）。
- **未重跑全量（引用 reviewer-001 的 882 passed，代码未变）**；未重跑定向 pytest（代码未变，任务未要求）；未发起真实 LLM；未触碰服务；未读取/打印 `.env` 与真实简历 PII。
