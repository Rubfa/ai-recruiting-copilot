# A1 真实 E2E 失败返修方案与验收标准

> 范围：分支 `feature/perf-v2-a1`，基线 `31273a2`（含合并 main `b982de4`）。
> 触发事实：真实 `.env` 端到端中，`resume-extract` 因默认下发 manifest `max_tokens=8192` 返回空内容（`LLM_EMPTY_OUTPUT`），两次筛选失败；同 prompt_hash 的旧代码（不下发 `max_tokens`）成功。详见 `docs/reviews/perf-v2-a1-real-e2e-001.md`（若已生成）与本文件“证据”节。
> 约束：不读取/打印 `.env`、API Key、真实简历原文/PII；不合并 main，分支先等用户确认；真实端到端由用户本人执行。

## 1. 根因与证据（已确认）

| 事实 | 证据 |
| --- | --- |
| 默认下发 manifest `max_tokens` | 旧提交 `resolve_llm_budget` 在 `runtime_max is None` 时取 `manifest_limit`；`resume-extract` manifest=8192 → 请求体带 `max_tokens=8192` |
| 下发 8192 后空内容 | A1 真实运行 `app-434de6eb`：`resume-extract` `LLM_EMPTY_OUTPUT`，max_tokens=8192，延迟 87.18s，tokens=0；探针 `app-a1stage01` 同错 108.71s |
| 不下发时同 prompt 成功 | 旧代码运行 `app-6b8eafc2`：`resume-extract` prompt_hash=`d38016…`（与失败运行一致），max_tokens=None，tokens=30514，latency=70.35s |
| 失败路径丢 usage/finish_reason | 旧代码 `_post` 在把 usage 挂到错误前抛出；空输出错误对象无 tokens/prompt_tokens/completion_tokens/finish_reason，`step_runs` 里 tokens=0/空串，无法判断是否 `length` 截断 |
| 真实模型 usage 正常 | 同次 A1 运行 `extract-profile`：prompt_tokens=3347、completion_tokens=1674、finish_reason=stop；探针中 completion_tokens=3255 大于 max_tokens=2048，说明该网关对 `max_tokens` 的处理/计数不可依赖 |

## 2. 修复方案（按优先级；当前 worktree 已有未提交 WIP 实现前两项，须以本方案逐项验收）

### F1（P0，必须）：`max_tokens` 改为“仅显式 purpose 配置才下发”

文件：`app/core/llm_budget.py`

- `resolve_llm_budget()`：`effective_max = runtime_max`（`runtime_max is None` → `None`，请求体不带 `max_tokens`）；`manifest_limit` 只作为上限校验与记录字段 `manifest_max_tokens`，不再进入 `max_tokens`。
- 显式配置 `llm.purposes.<purpose>.max_tokens`：
  - 未知 purpose 键 → `LLMConfigError`（fail-closed，含拼写错误）；
  - `runtime_max > manifest_limit` → `LLMConfigError`（`load_config`/`validate_llm_purposes`/`config_sync` 全部拒绝，不静默截断，不建库）；
  - 合法（`runtime_max <= manifest_limit`）→ 下发给该 purpose，记录 `max_tokens_source="purpose_config"`；未配置 → `max_tokens_source="unset"`。
- 同步更新模块 docstring、`docs/reviews/perf-v2-structure-plan-001.md` §2.4/§5.6 与 `README.md` 的口径：**默认不下发 `max_tokens`；`llm.purposes: {}` 时请求体无 `max_tokens` 字段；manifest 上限仅校验**。
- 保留 `ResolvedLLMBudget.max_tokens_source` 正确输出（不要再出现“未配置却报 manifest”）。

### F2（P0，必须）：Provider 错误路径完整保留 usage / finish_reason

文件：`app/providers/llm.py`

- `OpenAICompatibleProvider._post()`：
  - 解析响应后先取 `usage`、`finish_reason`，再做内容校验；
  - 空内容 + `finish_reason == "length"` → `LLMProviderError("LLM_TRUNCATED", ..., retryable=..., truncated=True, tokens, prompt_tokens, completion_tokens, finish_reason)`；
  - 空内容 + 其它/空 `finish_reason` → `LLMProviderError("LLM_EMPTY_OUTPUT", ..., tokens, prompt_tokens, completion_tokens, finish_reason)`；
  - 非空 + `finish_reason == "length"` → 走既有截断修复/报错路径，并携带 usage。
- `OpenAICompatibleProvider.complete()`：
  - 每次重试/修复尝试（HTTP 重试、空输出重试、JSON/截断修复）都累计 `tokens`、`prompt_tokens`、`completion_tokens` 与最近 `finish_reason`；
  - 最终 `LLMProviderError` 必须带累计 usage（含 `LLM_TRUNCATED`/`LLM_EMPTY_OUTPUT`/`LLM_BAD_JSON`/`LLM_BAD_SCHEMA`/`LLM_HTTP_ERROR`/`LLM_BAD_RESPONSE`）；
  - `_build_body()` 当 `max_tokens is None` 时不写 `max_tokens` 键（加断言测试）；`timeout_seconds` 与 `model` 覆盖保持生效。
- 可选（P2，建议同批做，避免失败耗时翻倍）：`LLM_TRUNCATED` 视为确定性失败（`retryable=False`，直接抛错交节点记录失败），仅网络/5xx/空输出/JSON 错误保留重试；不改变总重试次数上限与配置键。若不做，至少记录每次尝试 usage 与 `finish_reason`。
- 说明：HTTP 非 2xx 响应体可能含 usage 的网关不在本批处理；保持错误码 `LLM_HTTP_ERROR` 与状态码规则不变。

### F3（P0，必须）：Skill / 审计层把失败 usage 写进 step_runs

文件：`app/skills/base.py`、`app/engine/step_recorder.py`

- `call_llm_json()` 捕获 `LLMProviderError` 时把 `tokens/prompt_tokens/completion_tokens/finish_reason/truncated` 写入 `ctx.llm_calls` 的 `call_record`（WIP 已有，验收时确认）。
- `SkillRegistry.invoke()` 的 `_llm_summary()` 对本次 invoke 的全部 `ctx.llm_calls` 求和（含失败调用），`_emit/_meta` 写入 `SkillMeta`；`step_runs.output_json.skills` 保留 `prompt_tokens/completion_tokens/max_tokens/finish_reason/truncated`；`truncated=true` 仅由 `finish_reason=length` 或 `LLM_TRUNCATED` 触发。
- `app/services/metrics.py`：`usage_known_calls`、`prompt_tokens`、`completion_tokens`、`truncated_calls`、`error_calls` 统计口径不变，旧 run（缺字段）仍兼容。

### F4（P1，文档/契约）

- 运行中状态：`GET /api/screenings/{app}` 运行中 200，`data.status` 可能为 `pending`（run 行已建）或 `running`，以 `data.stage` 存在且 `stage_state=running` 为准；完成后 `stage` 字段消失，保持旧版响应。**不要为了 status 字段名改动既有读模型/前端契约**，只在 runbook/README 写清楚（WIP runbook 已改，复核）。
- runbook 命令修正：worktree 无 `.venv`，解释器统一用 `D:\PythonProject\AI_ meeting\.venv\Scripts\python.exe`（或说明在主仓库虚拟环境执行、cwd=worktree）。真实 `.env` 属本地临时副本，验证后删除，不入库；对象隔离说明保持（设置 `MINIO_ENDPOINT=` 走本地对象存储，或明确仅测试 bucket；数据目录 `data/_a1_real_<ts>/` 已 ignored）。
- 真实运行记录：新增 `docs/reviews/perf-v2-a1-real-e2e-001.md` 只写元数据/计数/哈希/时间/错误码；不写简历内容/PII/Key。

### F5（P1，测试补齐）

至少覆盖以下用例（自动化 Mock/httpx.MockTransport，离线）：

1. `resolve_llm_budget("resume_extract", {})` → `max_tokens is None`、`manifest_max_tokens == 8192`、`max_tokens_source == "unset"`；
2. 显式 `max_tokens` 合法 → 下发；超 manifest → `LLMConfigError`；未知 purpose 键 → `LLMConfigError`（含 `load_config` 与 `config_sync` 集成：退出码 1、`ok=false`、不创建 DB）；
3. `_build_body(..., max_tokens=None)` 无 `max_tokens` 键；传正整数时有该键；`model`/`timeout_seconds` 覆盖生效；
4. `_post` 四类：空+stop → `LLM_EMPTY_OUTPUT` 带 usage；空+length → `LLM_TRUNCATED`、`truncated=True` 带 usage；非空+length → 截断修复/报错且 usage 累计；正常 → 字段完整；
5. `complete()` 重试累计：500→成功、空输出→成功、全部失败（含 HTTP 重试+空输出）时错误对象与 `LLMResponse` 的 tokens/prompt/completion/finish_reason 正确；
6. skill 失败路径：`call_llm_json` 抛错后 `step_runs` skills 条目仍含 usage/finish_reason/truncated/max_tokens，且 `error_code` 正确；成功路径与旧 run 兼容；
7. 运行中 API/stage：GET 200 带 stage；events 含 `type=stage`；结束后不再暴露 stage；未知 app 仍 404；
8. 旧 run 兼容测试（缺 A1 字段 → null/0）；`check_docs_consistency`；README 计数与实际 collect 一致。

## 3. 验收标准（逐项打勾，全部有命令/输出证据）

### 3.1 自动化门禁（修复提交后、推分支前）

- [ ] 全量 pytest：`D:\PythonProject\AI_ meeting\.venv\Scripts\python.exe -m pytest -o addopts="" -q -p no:cacheprovider` → exit 0，全通过、0 skipped；`--collect-only` 数量 = README `## 当前状态` 声明数（新增测试后同步 README）。
- [ ] A1 定向：`tests/test_a1_llm_budget.py tests/test_a1_followup.py tests/test_a1_metrics_stage.py` 全通过（≥ 原 31 + 新增用例）。
- [ ] `scripts/check_docs_consistency.py` → PASS；`git diff --check` 无输出。
- [ ] `config_sync`：合法配置首次 `ok=true, changed=true`、再次 `changed=false`；超 manifest 配置副本 → exit 1、`ok=false`、bad.sqlite 未创建。
- [ ] 分支：`git status --short` 仅含本次 A1 修复文件（不混入他人 WIP/其他候选）；已合并最新 `main` 并 push `origin/feature/perf-v2-a1`；未合并 main。

### 3.2 真实 `.env` 端到端（用户本人执行；Mock 结果不计）

前置：worktree 放本地 `.env` 副本（验证后删除）；隔离 `DATABASE_URL`/`CHECKPOINT_DB_PATH`/`LOCAL_OBJECT_DIR` 到 `data/_a1_real_<ts>/`；启动 `uvicorn ... --port 8001 --timeout-graceful-shutdown 75`；`GET /api/health` 显示 `llm_mode=real`、`object_store` 正常；不触碰 8000/8010。

步骤与通过标准：

- [ ] **筛选**：创建岗位 → 上传 1 份真实简历 → 提交筛选（显式填申请编号便于轮询）→ 进入 `awaiting_hr`。
- [ ] **运行中 stage**：筛选期间每 1–2s 轮询 `GET /api/screenings/{app}`，观察到 200 且 `stage` 为非空值、`stage_state=running`，至少 2 个不同阶段（如 `extract`/`resume_extract`/`match_score`/`blue_team`）；`GET /api/screenings/{app}/events` 含 `stage` 事件；完成后 `stage` 不再暴露。
- [ ] **步骤/用量核对**（`load_skill_metrics` + 只读 SQL 元数据）：
  - `extract-profile`、`resume-extract`、`match-score`、`blue-team-review`（以及实际调用的 `repair-evidence`）全部 `ok=1`、`error_calls=0`、`calls≥1`；
  - 每个真实 LLM skill：`max_tokens is None`（`purposes: {}` 默认）、`prompt_tokens`/`completion_tokens` 非空且 >0、`tokens>0`、`finish_reason="stop"`、`truncated=false`、`usage_known_calls == calls`；
  - `models` 为真实模型名（非 `mock-*`）；`ingest-parse` 非 LLM 技能允许 `max_tokens=None/tokens=0`。
- [ ] **HR 通过 → 题单**：提交 HR 决策“通过”（理由非空）→ 题单生成并锁定；`question-gen` 记录满足同类标准（`max_tokens None`、usage 完整、`finish_reason=stop`、无截断）。
- [ ] **面试 1 轮**：创建面试并提交 1 条回答（真实 LLM），检查 `analyze-answer`、`plan-turn`、`compose-reply`、`evaluate-answer` 的记录满足同类标准（`max_tokens None`、usage 完整、`finish_reason=stop`、无截断）；如某 purpose 未调用，记录实际调用清单，不得把未调用写成通过。
- [ ] **脱敏**：`step_runs.output_json` 抽查/程序化扫描不含手机号/邮箱/身份证模式、不含 `.env` 中任何密钥值（脚本只输出 true/false，不打印值）；不打印/不提交真实简历与 `.env`；`git status --short` 不含数据目录/`.env`。
- [ ] **记录**：`docs/reviews/perf-v2-a1-real-e2e-001.md` 填入脱敏元数据（时间、commit、模型、各 skill 计数/耗时/tokens、stage 序列/事件数、判定）。

### 3.3 判定门与流程

- 上述 3.1 + 3.2 全通过 → 自动化与真实 E2E 均标 `通过`（范围仅 A1；A2/A3/B 线仍未开始）；若任一 skill 出现空输出/截断/usage 缺失/默认下发 max_tokens/运行中 404 或 500 → `变更请求`/`未通过`。
- 独立复评 P0=0、P1=0 后，等用户确认才合并 `main`；合并后同步 README 计数与最终 commit 引用。
- A1 不承诺时延下降（时延属于 A3/A2）；但真实基线数据要保留给后续 A3。

## 4. 明确不做（避免扩张范围）

- 不做 A2 异步队列/状态矩阵；不改 `POST /api/screenings` 同步语义。
- 不改评分公式、证据回验、节点拓扑、API 既有字段与错误码；不改 `LLM_MODE=mock` 行为。
- 不引入新依赖；不修改/重写 `.env`；不 force push；不触碰 8000/8010 服务。
- 不把 `completion_tokens > max_tokens` 的网关异常静默吞掉，也不据此断言网关一定截断；仅记录观测并保持 fail-closed/默认不下发。
