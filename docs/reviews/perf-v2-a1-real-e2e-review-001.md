# A1（观测与按 purpose 的 LLM 预算）独立复评记录

> 复评角色：evaluator-fresh（独立只读复核，不继承历史评审结论）  
> 复评日期：2026-12-21（Asia/Shanghai）  
> 任务指定复核基线：工作树 `D:/PythonProject/AI_meeting_perf_v2_a1`，分支 `feature/perf-v2-a1`，HEAD `494d520`（父 `afdd622`，`main` 为 `8bc733c`，未合并 main）  
> 约束遵守：未读取/打印 `.env` 与 API Key；未打印真实简历 PII/原文/quote/完整路径；未发起真实 LLM 调用；未修改代码；未 commit/push/tag；未触碰 8000/8010/8001 服务；除本报告外未写入仓库文件（测试临时目录按任务要求使用主仓库 gitignored 的 `data/_tmp_review_a1/`）。

> **复核期间分支变动说明**：复核开始时 HEAD 为任务指定 `494d520`；复核临近结束时分支新增两个仅文档提交 `96b61a3`、`14ef695`（`git diff --stat 494d520..HEAD` 仅 `docs/reviews/perf-v2-a1-real-e2e-runbook-001.md`，+23/-17），HEAD 变为 `14ef695`。代码、测试、证据文档 `perf-v2-a1-real-e2e-001.md` 与 `494d520` 完全一致；`main` 未变（`8bc733c`），分支仍未合并 main 且与 `origin/feature/perf-v2-a1` 同步。本报告的文件行号与实测均基于任务指定基线 `494d520`（代码同 `afdd622`）。

## 1. 最终结论

| 项 | 结论 |
| --- | --- |
| 复评结论（三选一） | **变更请求** |
| P0 / P1 / P2 | **0 / 2 / 5** |
| A1 自动化门禁 | **通过，可签收**（全量 882 passed 独立复跑；定向 37 passed；文档一致性 PASS；无 skip/xfail/断言弱化） |
| A1 真实单次链路 | **核心修复与筛选结果可复核，但按约定验收门禁暂不可签收**（P1：运行中 stage/events 验收项未执行且未披露；证据记录 LLM 调用数错误且漏列 `extract-profile`/缺 runbook 要求字段） |
| A1 分支合并 main | **暂不具备合并条件**：需先完成本报告 P1 变更并复评至 P0=0/P1=0；即使满足，合并仍须用户明确确认 |

## 2. 证据矩阵

| # | 规则来源 | 文件 / 产物 | 验证方式 | 实测结果 | 结论 |
| --- | --- | --- | --- | --- | --- |
| 1 | 任务范围 `afdd622..494d520` 仅证据文档 | `git log/diff --name-status afdd622..494d520` | 只读 git | 仅 `docs/reviews/perf-v2-a1-real-e2e-001.md`，+61 行，无代码/测试改动 | 通过 |
| 2 | 返修 F1–F5 改动范围（`docs/reviews/perf-v2-a1-fix-plan-001.md`） | `git diff --name-status 8a779e9^..494d520`（含 `8a779e9`、`f28694b`、`4640f59`、`afdd622`） | 只读 git | 修改：`app/core/llm_budget.py`、`app/providers/llm.py`、`config/settings.yaml`（仅注释）、3 个 A1 测试文件、README、A1 方案/runbook/fix-plan；新增：A1 证据文档、A1 复评报告（本文件）；`4640f59` 合并 main 仅带 README + evidence-v2 签收/复评文档；无评分规则/图结构/人设/模板/Prompt/`.env`/真实数据/敏感文件改动 | 通过 |
| 3 | 不得弱化测试 / skip / xfail | 3 个 A1 测试文件与 `tests/` 改动 diff | 只读 diff + `grep -E "pytest.mark.(skip|xfail)|skip(|xfail("` | 无 skip/xfail/`assert False`；断言变化为按 F1 明确修订 `manifest_only.max_tokens: 8192 → None`、补充更强断言（failure usage/finish_reason/截断） | 通过 |
| 4 | F1 默认不下发 `max_tokens`，manifest 仅作上限 | `app/core/llm_budget.py:63-68`、`:208-227`；`config/settings.yaml:22`；`app/providers/llm.py:169-185` | 源码阅读 + 定向测试 | `resolve_llm_budget()` 返回 `max_tokens=runtime_max`（未配置即 `None`），`configured_max_tokens=None`、`max_tokens_source="unset"`、`manifest_max_tokens=8192` 仅校验/记录；`_build_body()` 仅合法正整数才写 `max_tokens` 键；`purposes: {}` 默认无 `max_tokens`；显式配置超过 manifest 在 `load_config`/`resolve`/`config_sync` fail-closed（测试通过） | 通过 |
| 5 | F2 失败路径保留 usage/finish_reason 与重试累计 | `app/providers/llm.py:263-286`、`:318-342`、`:344-352`、`:393-399`；`app/skills/base.py:167-182`、`:301-329`；`app/engine/step_recorder.py:405-432` | 源码阅读 + 测试 `tests/test_a1_llm_budget.py`、`tests/test_a1_followup.py` | 空内容+`length` → `LLM_TRUNCATED`（`truncated=True`）带本次 usage/finish_reason；空内容+其它 → `LLM_EMPTY_OUTPUT` 带 usage/finish_reason；`complete()` 对每次异常响应/成功响应累计 tokens/prompt/completion 并保留最近非空 `finish_reason`；修复耗尽错误携带累计 usage；失败调用写入 `ctx.llm_calls`，`_llm_summary` 汇总进 `SkillMeta`，`_summarize_skills` 落 `step_runs.output_json.skills`；单测覆盖 500→成功、空输出→成功、空输出重试 3 次失败、空+length、截断修复耗尽、失败 skill meta/step 摘要 | 通过 |
| 6 | `finish_reason` 不误继承（`f28694b`） | `app/providers/llm.py:344-352`、`:389-399`；`tests/test_a1_followup.py:188-212` | 源码阅读 + 定向测试 | 成功路径 `LLMResponse.finish_reason` 只取本次响应值（本次缺失保持 `""`），不会把上一次 `length` 回填到修复成功响应，`truncated=False`；测试 `test_repair_success_without_finish_reason_is_not_falsely_truncated` 通过。**失败路径**仍有兜底：`exc.finish_reason = exc_finish or last_finish_reason` 与 `err.finish_reason = finish_reason or last_finish_reason`，当前失败尝试无 `finish_reason` 时携带此前最近一次非空值（符合 F2“最近 finish_reason”表述，且未误置 `truncated=True`）；见 P2-3 | 通过（含 P2 边界说明） |
| 7 | 隔离 SQLite `screening_runs` 状态 | `data/_a1_real_fix_20261221/recruit.sqlite`（只读 URI `mode=ro`） | Python sqlite3 只读查询 | `app-a1fix-001`，`run_version=1`，`job_id=jd-ai-agent`，`status=awaiting_hr`，`total=None`，`decision_suggestion=待人工核实`，`final_payload_json='{}'`，`question_round=0`；`match_reports` 表 0 行 | 通过（见 P2-2） |
| 8 | 隔离 SQLite `step_runs` 行数/节点/错误 | 同上，`step_runs` 元数据列 | 只读查询（不打印 output 中 PII） | `app-a1fix-001` 共 **10 行**：`ingest_parse`、`extract_profile`、`hard_filter`、`match_draft`、`evidence_verify`、`repair_evidence`、`evidence_verify`、`aggregate_score`、`blue_team_reflect`、`hr_gate`；各节点 `error=''`，仅 `hr_gate.error='interrupted'`（中断落库，符合 await 人工门语义）；无 `LLM_EMPTY_OUTPUT`/`LLM_TRUNCATED`/`resume_extract_failed` 错误码；`match_draft.skills` 恰为 `resume-extract`、`match-score` 各 1 条，`mode=real` | 通过（见 P2-5） |
| 9 | 各 LLM skill 元数据（独立读取 + `load_skill_metrics`） | 同上 `step_runs.output_json.skills`；只读调用 `app.services.metrics.load_skill_metrics` | Python 只读 + `load_skill_metrics(application_id='app-a1fix-001')` | **5 个真实 LLM skill 调用**，全部 `ok=true`、`error_calls=0`、`calls=1`、`usage_known_calls=1`、`truncated=false`、`max_tokens=null`、`finish_reason=stop`、`model=deepseek-flash`、`mode=real`：`extract-profile` prompt 2653 / completion 1343 / tokens 3996 / 5011.194ms / `extract-profile@v0.2`；`resume-extract` 5985/15320/21305/39060.203ms/`resume-extract@v0.2`/hash `d38016f5…`；`match-score` 8942/4842/13784/16632.605ms/`match-score@v0.2`；`repair-evidence` 9711/4315/14026/19050.847ms/`match-evidence-repair@v0.2`；`blue-team-review` 6493/1241/7734/6596.781ms/`blue-team-review@v0.1`。另 `ingest-parse` 非 LLM，`ok=true`、`tokens=0`、`max_tokens=null` | 通过（记录遗漏见 P1-2） |
| 10 | 证据文档数字逐项核对 | `docs/reviews/perf-v2-a1-real-e2e-001.md:19`、`:29-39` vs SQLite/响应 JSON | 逐字段比对 | `resume-extract`/`match-score`/`repair-evidence`/`blue-team-review` 的 ok/prompt_version/prompt_hash 前缀/max_tokens/finish_reason/truncated/tokens/prompt_tokens/completion_tokens/latency_ms/error_code **逐项一致**；`step_runs` 10 行一致；状态 `awaiting_hr` 一致；`match_report` 在 `screen_resp.json` 中 11 维、`total=null`、`decision_suggestion=待人工核实`、flags 一致。**不一致/遗漏**：`perf-v2-a1-real-e2e-001.md:19` 写“含 4 次 LLM 阶段调用”，实际为 **5 次 LLM skill 调用**；`:33-36` 表格漏列 `extract-profile`（及非 LLM `ingest-parse`），且未按 runbook §5 记录 `model`、`calls/ok/failed/usage_known_calls`、stage 序列/events 数（见 P1-1、P1-2） | 变更请求 |
| 11 | `total=null` 业务含义 | `app/services/matching.py:270-310`；响应 JSON `match_report` | 源码 + 响应数据 | `score_status=insufficient_evidence`，`d04`（核心维）`status=insufficient_evidence`、`score=null`，故 `base_100=null`、`total=null`、`decision_suggestion=待人工核实`；`d08/d09` 可选维无证据置 0；`evidence_repair_started:d03,d10`；`hard_gate.status=passed`、`required=bachelor`、`actual=master`。属证据不足业务判定，不是抽取失败，文档该口径准确 | 通过 |
| 12 | RAG 降级与运行模式 | 响应 JSON `rag_status`；`perf-v2-a1-real-e2e-001.md:14,17,54` | 响应 JSON 只读 | `built=false`、`backend=local_seed`、`fallback=true`、`degraded=true`、`embedding_backend=hash`、`reranker_backend=hash`、`indexed_count=0`，与文档一致；文档明确把真实 RAG 列为未验收 | 通过 |
| 13 | 脱敏与隔离 | 证据文档、`git check-ignore`、证据目录 | 正则计数（不打印匹配） | 证据文档 email=0、手机号=0、身份证=0、`sk-` key=0；文档未写简历原文/姓名/quote/完整简历路径；`data/_a1_real_fix_20261221/recruit.sqlite` 与 `data/_tmp_review_a1/` 均命中 `.gitignore:9:data/`；feature worktree `git status --short` 干净 | 通过 |
| 14 | 定向测试（任务要求） | `tests/test_a1_llm_budget.py`、`tests/test_a1_followup.py`、`tests/test_a1_metrics_stage.py`；`tests/test_m0_contract.py::test_config_loads_and_freezes_snapshot` | 主仓库 `.venv/Scripts/python.exe -m pytest -o addopts="" -q -p no:cacheprovider`（cwd=feature worktree；`TEMP`/`TMP`=主仓库 `data/_tmp_review_a1`；`PYTHONDONTWRITEBYTECODE=1`） | 任务指定 `test_m0_contract.py::test_config_loads_and_freezes_snapshot` **不存在**（`grep`/`--collect-only` 定位）；实际测试位于 `tests/test_services.py:55`（同名）。3 个 A1 文件：**37 passed in 2.29s**；另跑 `tests/test_services.py::test_config_loads_and_freezes_snapshot` + `tests/test_m0_contract.py::test_python_version_312_and_config_consistent`：**2 passed in 0.39s** | 通过 |
| 15 | 全量 pytest（独立复跑） | 全仓库 tests | 同上命令运行全量，后台 job 收集输出 | `--collect-only`：**882 tests collected**，与 README `882 passed` 声明一致；全量：**882 passed, 1 warning in 212.49s (0:03:32)**，exit 0（未引用 Lead 数字） | 通过 |
| 16 | 文档一致性 / 配置 fail-closed | `scripts/check_docs_consistency.py`；`tests/test_a1_followup.py:293-346` | 运行脚本 + 定向测试 | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）`；`config_sync` 超 manifest 副本测试在 37 passed 内，断言 exit 1、`ok=false`、不创建 DB | 通过 |
| 17 | `git diff --check`（fix-plan 3.1） | `8a779e9^..494d520` | `git diff --check` | 非空：`docs/reviews/evidence-v2-real-schema-review-009.md` 4 处行尾空格（该文件经 `4640f59` 从 main 合入，非 A1 代码/文档改动引入）；A1 自身文件无告警 | 通过（含 P2-4） |
| 18 | 运行中 stage/events 真实链路验收（fix-plan 3.2 / runbook §2、§5） | `perf-v2-a1-real-e2e-001.md`、隔离目录 `screen_probe.py`、`screen_resp.json`、`step_runs` | 文档逐条核对 + 只读检查探针脚本与产物 | 证据文档没有记录运行中 `GET /api/screenings/{app}` 的 `stage`/`stage_state=running`、阶段序列、`/events` 中 `type=stage` 事件数，也没有“完成后 stage 消失”的记录；隔离目录 `screen_probe.py` 仅 `POST /api/screenings` 并输出最终响应字段，未轮询 GET/events；最终 `screen_resp.json` 无 stage 字段；证据文档 §6 未将该项列为未验收。自动化测试 `tests/test_a1_metrics_stage.py:326-374` 仅覆盖 Mock/ASGI stage 视图 | **未通过（P1-1）** |

## 3. 发现清单（P0/P1/P2）

### P1（阻塞签收/合并，需变更后复评）

- **P1-1：真实单次链路的“运行中 stage / events”验收项未执行、无产物，且证据记录未披露。**
  - 规则来源：`docs/reviews/perf-v2-a1-fix-plan-001.md:91,99,103`；`docs/reviews/perf-v2-a1-real-e2e-runbook-001.md:44-57,110`。
  - 事实：证据文档 `perf-v2-a1-real-e2e-001.md` 未记录任何运行中轮询结果或 stage 事件数；隔离目录探针 `screen_probe.py` 仅调用 `POST /api/screenings`，无轮询/events；`screen_resp.json` 为完成态响应不含 stage；`step_runs` 只存完成后的 skill 元数据。证据文档 §6 也未把该项列为未验收，却在 §1 写“通过（单次真实链路）”。
  - 影响：按 fix-plan 3.2/3.3，运行中 `stage` 可见是真实 E2E 通过门禁的组成部分；自动化 Mock 测试通过不能替代真实 `.env` 链路验收，且记录口径违反“未执行检查必须标未验收”。
  - 整改建议：补充一次真实运行中轮询证据（记录 200/`stage_state=running`/≥2 阶段/`type=stage` 事件数/结束态无 stage），或在证据文档结论与 §6 明确把“真实运行中 stage/events”标为**未验收**并同步降低真实 E2E 结论口径。

- **P1-2：证据文档 LLM 调用数错误（写 4 次，实际 5 次）并漏列 `extract-profile` 等 runbook 必填记录字段。**
  - 规则来源：`perf-v2-a1-fix-plan-001.md:92-99`；`perf-v2-a1-real-e2e-runbook-001.md:106-112`。
  - 事实：`perf-v2-a1-real-e2e-001.md:19` 写“1 份筛选（含 4 次 LLM 阶段调用）”；`step_runs`/`load_skill_metrics` 实测为 **5 次 LLM skill 调用**（`extract-profile`、`resume-extract`、`match-score`、`repair-evidence`、`blue-team-review`），另有 1 次非 LLM `ingest-parse`。`:33-36` 表格漏列 `extract-profile`（prompt 2653 / completion 1343 / tokens 3996 / 5011.194ms / `max_tokens=null` / `finish_reason=stop` / `truncated=false`），也未完整记录 runbook §5 要求的 `model`、`calls/ok/failed/usage_known_calls` 等字段（底层 SQLite 数据存在且全部满足标准，但记录本身不完整）。
  - 影响：`494d520` 提交的唯一产物就是该验收记录；记录中的调用次数与表格与实际数据不一致，作为签收证据不准确、不完整。
  - 整改建议：将 `:19` 修正为 5 次 LLM skill 调用（含 repair-evidence）；补列 `extract-profile`（及非 LLM `ingest-parse`）与 `model`、`calls/ok/failed/usage_known_calls` 等字段；可由 `load_skill_metrics`/只读 SQL 复核后回填。

### P2（非阻塞发现/记录或观测边界）

- **P2-1：证据文档“无 schema retry”无法从持久化产物直接证明。** `perf-v2-a1-real-e2e-001.md:38` 声称无 schema retry，但 `SkillMeta`/`step_runs.skills` 未持久化 provider 的 `repaired` 标志或逐次尝试次数（`match_draft.result.repair_attempts=0` 是证据修复次数，不是 schema retry）；现有产物只能证明各 skill `ok=true`、无错误码、`finish_reason=stop`。建议改写为“无失败错误码；schema 修复次数未落盘，无法由产物独立证明”，或后续在审计字段补 `repaired/attempts`。
- **P2-2：`match_reports` 表在 `awaiting_hr` 时为空，`match_report` 仅见于响应 JSON/图状态。** `screening_runs.final_payload_json='{}'`、`match_reports` 0 行；证据文档标题写明来自“SQLite `step_runs` 与响应 JSON”，其 11 维报告与 `total=null` 均可从 `screen_resp.json` 复核，故不构成虚假，但若期望落库持久化则未被本轮证据覆盖。
- **P2-3：失败路径 `finish_reason` 兜底语义需说明。** `app/providers/llm.py:341,398` 在当前失败尝试无 `finish_reason`（如 HTTP 500/超时/坏响应）时会回填此前最近一次非空 `finish_reason`（例如前一次 `length` 后接超时，最终 `LLM_TIMEOUT` 仍带 `finish_reason="length"`，但 `truncated=False`）。该行为符合 F2“最近 finish_reason”口径且不误置截断，但记录里可能被误读为最后尝试的响应特征；建议在代码注释/文档明确该语义。
- **P2-4：`git diff --check` 非空来自 main 合并带入的既有文档行尾空格。** `4640f59` 从 main 带入 `docs/reviews/evidence-v2-real-schema-review-009.md` 的 4 处 trailing whitespace，非 A1 代码修改；与 fix-plan 3.1 期望“无输出”有差异，建议后续在 main 同步清理或复评说明接受。
- **P2-5：证据记录细节不完整。** `hr_gate` 的 `step_runs.error='interrupted'` 属预期中断，未在记录中说明；文档“耗时 86.5s”无法由产物精确复核到 0.1s（`step_runs` 时间戳 05:46:38→05:48:05 UTC 约 87s，量级一致）。

## 4. 已核实/已公开的未验收边界

以下边界在证据文档中已披露或由本次独立核对确认，**未验收**：

- 单份真实简历单次运行，**非统计验收**；多份样本、不同岗位、真实模型质量未验收（文档 §6 已披露）。
- 真实运行中 stage / events 链路**未验收**（本次指出，文档未披露，见 P1-1；仅 Mock/ASGI 自动化测试覆盖）。
- 真实浏览器/UI 操作未执行（文档已披露，API 驱动）。
- 题单生成、场景二面试链路（`question-gen`、`analyze-answer`、`plan-turn`、`compose-reply`、`evaluate-answer`）真实 `.env` 未执行（文档已披露）。
- 真实 RAG（BGE-M3 / Milvus / Reranker）当前为 `hash` 降级，未验收（文档与响应 JSON 均已披露）。
- 失败路径的 usage/finish_reason 行为仅由 Mock/`httpx.MockTransport` 单测覆盖，本次真实运行未触发失败路径（文档已披露）。
- 显式 `llm.purposes.<purpose>.max_tokens` 覆盖在真实 `.env` 链路未执行（runbook 标注可选，未验收）。
- `A1` 合并 main 未执行，仍需用户明确确认。

## 5. 复评执行记录（命令与输出摘要）

- 临时目录：`D:/PythonProject/AI_ meeting/data/_tmp_review_a1`（已创建，位于主仓库 gitignored `data/` 下）。
- 定向 A1：`tests/test_a1_llm_budget.py tests/test_a1_followup.py tests/test_a1_metrics_stage.py` → `37 passed in 2.29s`。
- 配置契约测试：任务指定 `tests/test_m0_contract.py::test_config_loads_and_freezes_snapshot` 不存在；定位到实际 `tests/test_services.py:55:def test_config_loads_and_freezes_snapshot(bundle)`；运行该测试与 `tests/test_m0_contract.py::test_python_version_312_and_config_consistent` → `2 passed in 0.39s`。
- 全量独立复跑：`882 passed, 1 warning in 212.49s (0:03:32)`；`--collect-only` → `882 tests collected in 4.53s`（与 README 882 一致）。
- `scripts/check_docs_consistency.py` → `PASS`。
- 隔离 SQLite 只读核对：`screening_runs` 状态 `awaiting_hr`；`step_runs` 10 行；5 个 LLM skill 全部 `ok=true`、`max_tokens=null`、`finish_reason=stop`、`truncated=false`、usage 完整；`match_report` 11 维、`total=null`、`hard_gate=passed`（`bachelor`/`master`）。
- 代码与文档：无 `.env` 读取/打印；未发起真实 LLM；未触碰 8000/8010/8001；测试后 feature worktree `git status --short` 干净；未 commit/push/tag。

## 6. 签收口径

- **A1 自动化：通过，可签收。** 代码改动符合 F1–F5，未触碰评分/图结构/人设/模板/敏感文件，无 skip/xfail/断言弱化；独立复跑全量 882 passed、定向 37 passed、config 快照 2 passed、文档一致性 PASS。
- **A1 真实单次链路：变更请求。** 核心缺陷修复已由真实单次数据证实（`resume-extract` 默认 `max_tokens=null`、`finish_reason=stop`、usage 保留、`awaiting_hr`），但按 fix-plan 3.2/3.3 与 runbook §2/§5：运行中 stage/events 真实链路验收未执行且未披露（P1-1），证据记录存在 LLM 调用数错误与必填字段遗漏（P1-2）。完成两项 P1 变更并复评至 P0=0/P1=0 后，方可按修正后的范围签收。
- **合并 main：暂不具备条件。** 需先关闭 P1 并复审；即使复审通过，按用户口径仍须用户明确确认后才可合并，合并前不得直接推送 main。
