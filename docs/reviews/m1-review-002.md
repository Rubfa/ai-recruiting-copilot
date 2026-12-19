# M1 复评报告（candidate-2 / 405b168）

> [PUA-DIAGNOSIS] 本次复评要回答的问题是：tag `m1-candidate-2` 指向的干净基线 `405b168` 是否满足 `m1-acceptance-eval-plan-001` 的 G0–G6 全部门禁、candidate-1 的 P0-01..10 是否全部关闭、中文注释/docstring 规则是否持续满足；证据来自本轮独立实跑（397 passed×2、G1 独立建库、独立覆盖率、独立探针、14/14 变异杀伤、容器实测、文档漂移扫描与 hygiene 扫描）；下一步动作是以 `docs/reviews/m1-review-002.md` 固定候选结论并交 `lead-2` 裁决；验收信号是 37 行证据矩阵与独立命令输出一一对应、未采信 coder/lead 自报结论。

- 评审对象：`m1-candidate-2` → commit `405b1687b439fbc6350257987bcd5cd47da87972`（复评起始 `git rev-parse HEAD` 与 `git rev-parse m1-candidate-2^{commit}` 均为该值，工作树 clean）
- 依据：`docs/reviews/m1-acceptance-eval-plan-001.md`（含 §4.1 prompt/seed 追溯、§4.3 覆盖率门槛、§4.4 文档漂移、§5 G0–G6 与 P0 零容忍、§7 报告格式）、`docs/reviews/m0-lead-decisions-001.md`、README/MODULE/ADR、`docs/reviews/m1-review-001.md`
- 评审权限：仅写 `docs/reviews/**`；本轮未修改业务代码、测试、配置；所有临时数据库/脚本/日志放在被忽略的 `data/_eval/`，报告定稿后清理
- 评审时间：2026-12-20（Asia/Shanghai）

## 1. 结论摘要

**候选结论：不通过（P0 阻塞，不允许签收 M1；M2 暂不开工）。**

| 裁决维度 | 结果 |
| --- | --- |
| candidate-1 的 P0-01..P0-10 | **10/10 已关闭**（见 §6） |
| 冻结门禁 G0–G6 | 仅 **G1 的 prompt/seed 追溯**未通过（F-P0-01）；其余门禁通过 |
| 37 行证据矩阵 | 通过 30 / 未通过 1 / 未验收 1 / 变更请求 2 / 非阻塞发现 3 |
| 测试资产评分 | **92/100**（≥80，无一票否决项） |
| 覆盖率（聚合核心六目录） | 行 **86.06%** / 分支 **71.37%**（≥80%/70%，通过）；`app/services` 单目录 77.07%/65.93% 偏低，列 P1 风险 |
| 变异 | 冻结 14 个 M1 变异 **14/14 KILLED（100%）** |
| 中文注释/docstring | 持续满足：55 个 .py 文件 0 条非中文说明性注释/docstring，0 个 JSON 注释 |

阻塞项只有一条，但它是硬门禁且是 README 对外声明：

- **F-P0-01（P0，G1/§4.1）**：`step_runs` 全仓无写入方（任何 API/CLI/Graph 运行后 `step_runs` 行数均为 0）；`step_runs` DDL、报告模型、报告 JSON 均缺 `prompt_hash`（`step_runs` 只有 `prompt_version` 列）；`MatchReport` 只有 `prompt_version`，`QuestionSet` 无 prompt 元数据；README 却宣称“版本/hash 写入 `step_runs` 与报告”“`step_runs` 节点级留痕”。这使 M1 的 AI 工程可追溯性（G1）不成立，也与 README 事实不符。
- 修复成本小（新增 recorder/列/元数据/断言/README 更正），不需要推翻 candidate-2 其他已通过实现；修复后由 coder 提交新 commit 并重新打 `m1-candidate-3`，evaluator 窄复验即可（见 §8）。
- 按方案“P0 零容忍”与“不得为了让结果通过而放宽标准”，本报告不写“通过/有条件通过”。最终签收由 `lead-2`/用户裁决。

### 1.1 一行结论

> [🔴 华为味] 397 条测试全绿不等于可以交账：客户要的是“每一次判断可回溯到哪版 Prompt”，而 `step_runs` 是空的。军令状里没有“测试过了就算完”，只有“证据化交付”；F-P0-01 未闭合前，我不同意签收。

## 2. 基线与环境事实

| 项 | 实测值 |
| --- | --- |
| 起始 HEAD | `405b1687b439fbc6350257987bcd5cd47da87972` |
| tag `m1-candidate-2` | 指向 `405b168`（`rev-parse` 一致） |
| 起始工作树 | `git status --porcelain` 为空 |
| Python | `.venv/Scripts/python.exe` → Python 3.12.11 |
| 依赖 | `uv sync --frozen` → exit 0，`Audited 70 packages in 3ms` |
| SQLite | 3.50.4 |
| machine/OS | `huaiwu` / `nt`（Windows；Git Bash 执行命令） |
| 测试机隔离 | 复评未读取/未依赖 `.env`（其中真实 Key 未用于取证）；所有测试与探针均在“显式传参/空环境覆盖”下独立执行 |
| 本轮编辑范围 | 仅新增本报告 + `data/_eval/` 临时产物；未改 `app/`、`tests/`、`config/`、`scripts/`、README、既有 docs |

## 3. 独立实跑证据（原始输出摘要）

### 3.1 基线四项

| 命令 | 结果 |
| --- | --- |
| `git rev-parse HEAD` / `m1-candidate-2^{commit}` | 两者均 `405b1687b439fbc6350257987bcd5cd47da87972` |
| `git status --porcelain`（复评开始，运行测试前） | 空 |
| `uv sync --frozen` | exit 0；`Audited 70 packages in 3ms` |
| `.venv/Scripts/python.exe scripts/validate_golden.py --strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0`，exit 0 |
| `.venv/Scripts/python.exe scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）`，exit 0 |
| `.venv/Scripts/python.exe -m app.main --help` | exit 0；列出子命令 `demo / screen / config-sync / validate-golden` |

### 3.2 G-1 独立建库（不依赖 Lead 产物；`data/_eval/g1_cand2.py`）

```text
machine=huaiwu python=3.12.11 sqlite=3.50.4 db_path=data/_eval/g1_independent.sqlite
size_after_create=212992 tables=18 reopen_ok=True size_reopen=212992 file_gt_zero=True os=nt
G1_EXIT=0
```

- 18 表清单含 17 张冻结表 + `screening_runs`；`sqlite_master` 中 `ux_config_items_current` 唯一索引存在；`config_snapshots` 的 `trg_config_snapshots_no_delete` / `trg_config_snapshots_no_update` 触发器存在。
- 与 candidate-1 不同：本轮由 evaluator 自己建库/读库，未复用 Lead 的 `data/_g1`/`data/_ops`。

### 3.3 pytest 电池（`data/_eval/battery_c2_results.json`）

| 批次 | 结果（原始 tail） | wall elapsed | exit |
| --- | --- | --- | --- |
| full_1 | `397 passed, 1 warning in 53.80s` | 55.65s | 0 |
| full_2 | `397 passed, 1 warning in 51.43s` | 53.14s | 0 |
| `-m m0_contract` | `322 passed, 75 deselected in 39.60s` | 41.15s | 0 |
| `-m m1_contract` | `75 passed, 322 deselected, 1 warning in 12.11s` | 13.87s | 0 |
| `tests/test_redis_cache.py` | `9 passed in 0.66s` | 2.13s | 0 |
| `-m unit` | `339 passed, 58 deselected, 1 warning in 9.29s`（≤120s） | 11.04s | 0 |
| `-m integration` | `56 passed, 341 deselected in 36.22s` | 37.87s | 0 |
| `-m e2e` | `15 passed, 382 deselected in 25.74s` | 27.47s | 0 |

- 唯一 warning 为第三方 `fitz` 的 `FutureWarning`（PyMuPDF 依赖），非测试失败。
- 两次全量均 397 passed；candidate-1 中 11 个失败（API 3、prompt wiring 4、RAG 3、screen CLI 1）与 186.70s parser 慢测全部消失；`test_parser_m1.py` 不再占用分钟级网络超时，unit 9.29s。
- 本轮用干净环境独立运行，且测试启动前工作树 clean；不存在并发改文件。

### 3.4 独立覆盖率（`coverage run --branch --source=app/core,app/domain,app/services,app/engine,app/api,app/providers -m pytest ...`，`data/_eval/coverage_c2.json`）

| 目录 | 行覆盖 | 分支覆盖 |
| --- | --- | --- |
| app/api | 90.02%（442/491） | 73.44%（94/128） |
| app/core | 84.90%（1541/1815） | 71.37%（374/524） |
| app/domain | 98.52%（399/405） | 72.22%（13/18） |
| app/engine | 90.04%（1031/1145） | 76.21%（221/290） |
| app/providers | 93.09%（431/463） | 81.01%（128/158） |
| app/services | 77.07%（1089/1413） | 65.93%（389/590） |
| **六目录合计** | **86.06%（4933/5732）** | **71.37%（1219/1708）** |

- `coverage report` 的 TOTAL percent 为 **82.69%**（分支计入后口径，不是行覆盖口径，报告中不混用）。
- 按方案 §4.3“聚合核心范围行≥80%、分支≥70%”：**通过**。
- 但 `app/services` 单目录低于 80%/70%（`app/services/knowledge.py` 行 64.17% / 分支 44.57%），且 `# pragma: no cover` 4 处（`app/api/app.py:474`、`app/core/config_store.py:227`、`app/core/db.py:978`、`app/core/db.py:1048`）；列 P1 风险（见 §5），不改变聚合门禁结论。

### 3.5 独立功能探针（`data/_eval/probe_cand2.py`，最终轮 `probe_cand2_v2.log`：`PROBE_FAILURES 0`、`PROBE_EXIT=0`）

探针不调用 coder 测试代码，直接调用 API/服务/CLI/存储，覆盖：

- **API**：`/api/health` 200（trace_id 透传，响应无 MinIO/Redis 环境变量名）；创建岗位、列表、更新；上传首次 201、第二次 200 `idempotent=True` 同 `doc_id`；`POST /api/screenings` 201 → `awaiting_hr`/`interrupted=True`；重复决策非法理由 422；待定循环；通过后 `completed`、`question_set.status=locked`、10 题；`rejected_hard_gate` 决策 409 且错误码为 `SCREENING_NOT_ACTIONABLE`（candidate-1 的 `RUN_READ_ONLY` 已修）；参数校验 422 `VALIDATION_ERROR`；旧的 rejection 版本再次 resume 抛只读错误（`RUN_READ_ONLY`）且版本 1 报告未被覆盖、版本 2 新报告生成；`interviews`/`questions`/`question_sets` 路由可用（未实现项返回明确 404/405，不静默 200）；大文件上传超限返回 413；敏感字段不进入日志/响应。
- **PII / 证据**：`build_llm_redacted_text` 等长替换（姓名/电话/邮箱/学校），脱敏文本长度与原文字符长度一致；脱敏 quote 经相同 offset 切原文仍逐字相等；`verify_evidence` 空/空白/伪造 quote 均为 None，正常 quote 返回原文切片 span；PII 不进入评分 prompt 视图（探针以 MockProvider 记录实际 prompt 输入，未含姓名/电话/邮箱）。
- **Provider**：缺 Key 时 real 模式显式 `ProviderConfigError`（不静默回退 Mock）；MockTransport 401 不重试；429/超时按策略重试；畸形 JSON/围栏 JSON 触发一次修复且最终 schema 校验；`provider.calls_by_purpose` 与请求历史可查。
- **RAG/知识库**：种子题库 `source=seed`、`job_family` 规范化（`ai_agent`/`ai_fullstack`/`fusion_data`）与互斥；hybrid RRF + 断崖 TopK 规则；Milvus 不可达时降级本地种子，`degraded_reason` 明确含“Milvus 检索失败”，不再出现 `FrozenInstanceError`；面试鸭默认关闭，开启时只抽取白名单安全字段。
- **配置**：`scripts/config_sync.py` 合法配置（4 项 v0→v1 + snapshot、bundle_hash `be966c7b891ea6fb4a6a28e3ff44e119c959f1a3ecf9df4261b56b7712d5c86d`、invalidated=5 含 `bundle:scene1`、`l2=enabled @ localhost:6379/0`）exit 0；二次运行 changed=false、4 项全 unchanged、不新增 snapshot（但仍 invalidated=5，见 P2）；权重 99 的非法 YAML exit 1 且 `config_items` 仍为 4 项 v1、snapshots 仍为 1，未脏写。
- **CLI / Windows**：`demo --use-golden-sample` human exit 0（`mode=mock`、`snapshot_hash=10fd76a0…`、thread `screen:demo-app-001:v1`、interrupt `hr_gate`、resume 后 total=57.1、10 题 locked）；`demo --json` exit 0；`demo --decision 待定` exit 3；`demo --decision 淘汰 --reason …` exit 0；`screen --json` 1 JD × 3 简历 exit 0（3 results，total 57.1/52.x，第 3 份 `rejected_hard_gate`；`registry_calls` 精确命中，无需 repair-evidence 的正常样本不出现该调用）；GBK 控制台 `main --help` exit 0；CRLF markdown 解析与证据 span 偏移正确。
- **MinIO 回退**：MinIO 不可达且短超时下回退本地对象存储，`elapsed=1.299s`、`backend=local`、`fallback=True`，`fallback_reason` 不泄露环境变量名/凭据。

### 3.6 变异测试（`data/_eval/mutation_c2_results.json` / `mutation_c2_v4.log`）

- 冻结 14 个 M1 变异（M-01..M-14，见 `data/_eval/mutation_c2_list.md`，覆盖 M1 新增的 API、Provider、PII、RAG、config 选项、parser、prompt wiring 等）；每个变异在临时副本 `data/_eval/mut_c2`（由 clean HEAD 导出，不碰主仓库）执行对应红/绿测试。
- 结果：**14/14 KILLED = 100%**（exit 0）。candidate-1 的“M-12 需换测、M-14 目标不可达”都已解决：M-12 改用 `test_hard_gate_rejected_degree_and_years` 后 killed；M-14 改为带缩进的 `cache.invalidate(keys)` 后 killed。
- 未执行/不适用项：无；MUT-01..21 中属于 M1 新增的 14 个全部执行。

### 3.7 外部服务独立实测（只读/短超时）

| 服务 | 实测 | 结果 |
| --- | --- | --- |
| Redis 7.4.12 (`recruit-redis:6379`) | PING / SET / GET + `config_sync` `l2=enabled` | 通过（真实客户端路径；非 `_FakeRedisClient`） |
| MinIO (`recruit-minio`, 宿主 19000/19001) | `http://127.0.0.1:19000/minio/health/live|ready` → 200；`MinioObjectStore(endpoint='127.0.0.1:19000', access_key='minioadmin', secret_key='minioadmin', bucket='recruiting')` 真 `put / exists / get / delete` | 通过（`backend=minio`，非本地回退） |
| Milvus 2.6.7 (`recruit-milvus:19530`) | `/v2/vectordb/collections/list` → `["recruit_knowledge_v1"]`；`/v2/vectordb/entities/query` 返回 10 条 `seed:seed-s01..10` | 通过 |
| DeepSeek 真实 LLM | `.env` 读取被 CC Safety Net 拦截；evaluator 未获取 Key、未绕过拦截、未独立发起真实 LLM 调用 | **未独立验证**（见 §5/P1-02 与 §7） |

### 3.8 仓库卫生与静态扫描

- `git status --porcelain` 在复评开始/测试前为空；实际测试运行只产生被忽略的 `tmp*`/`pytest-of-23326` 等运行期目录。`.tmp_learn` 不存在（candidate-1 的 Lead 探针残留已清理）。
- 密钥扫描：tracked 文件中仅 `tests/test_redaction.py:117,119` 的假 token（`sk-…`/`ghp_…` 样例）；无真实密钥、无 `.env` 入库。
- 绝对路径扫描：`D:\PythonProject`、`C:\Users\23326` 等硬编码 0 命中。
- 中文注释/docstring 扫描（`data/_eval/lang_scan.py`）：`app/tests/scripts` 55 个 `.py` 文件 + 9 个根配置/说明文件（Makefile/.env.example/.gitignore/pyproject/config YAML）→ `FLAGGED 0`（仅 2 个 shebang `#!/usr/bin/env python3|python` 属工具指令白名单）；`JSON_COMMENT_FLAGS 0`。
- `# pragma: no cover` 仅 4 处（见 §3.4）；`manifest.yaml` 仅命中忽略目录的 `.pyc` 缓存，tracked 源码/配置为 0 命中。
- `tests/test_redis_cache.py` 同时带 `unit` + `integration` 标记（`collection` 时 397 = 339+58、397 = 56+341、397 = 15+382 分别闭合），故 unit/integration/e2e 数量之和可大于 397，属正常标记选择，不是重复用例。

## 4. 证据矩阵（37 行）

| # | 规则来源 | 对应文件/产物/代码区域 | 验证方式 | 实际观察结果 | 结论 |
| --- | --- | --- | --- | --- | --- |
| 1 | M1 方案 §5 G0 | git log / tag / status | `git rev-parse`、`git status --porcelain` | HEAD=tag=`405b168…`，起始 clean | 通过 |
| 2 | M1 方案 §5 G0 | `.venv` | `.venv/Scripts/python.exe --version` | Python 3.12.11 | 通过 |
| 3 | M1 方案 §5 G0 | `uv.lock` / `.venv` | `uv sync --frozen` | exit 0，Audited 70 packages | 通过 |
| 4 | M1 方案 §4.1 G1 | `app/core/db.py:277-293`；`app/domain/models.py:253,300`；`README.md:389,134,229,290` | `grep -rn step_runs`、独立 API 全流程后查库、`m1-review-002` §5 F-P0-01 | `step_runs` 全仓无写入方，运行后行数 0；DDL/报告均无 `prompt_hash`；README 声明与实现不符 | 未通过 |
| 5 | M1 方案 §4.1 | `app/core/prompts.py`、`prompts/*.jinja2` | 独立探针：加载 6 个模板、`@v0.1`、hash 长 64、StrictUndefined、untrusted 边界、缺文件 fail-closed | 全部满足 | 通过 |
| 6 | M1 方案 §4.1 / §4.2 | 6 个 LLM Skill + `tests/test_m1_prompt_wiring.py` | pytest（6 通过）+ 探针校验实际 prompt 输入不含 PII、只含脱敏视图 | 通过 | 通过 |
| 7 | M1 方案 §4.2 / G4 | `config/seed_questions.yaml`、`app/services/knowledge.py`、`tests/test_m1_rag.py` | `pytest -m m1_contract`（75 通过）+ 探针 | 种子 `source=seed`、`job_family` 规范化、hybrid/RRF/cliff、回退本地种子 | 通过 |
| 8 | M1 方案 G2 | `tests/test_parser_m1.py`、解析器/对象存储 | 全量 pytest（397 通过）+ 探针 OCR/加密/损坏/空文件 | 通过 | 通过 |
| 9 | M1 方案 G2 | `app/services/pii.py`、脱敏+证据偏移 | 探针：等长脱敏、原文 offset 切片相等、评分 prompt 无 PII | 通过 | 通过 |
| 10 | M1 方案 G2 / G5 | `app/core/object_store.py`、`/api/health` | 探针 MinIO 有界回退 1.299s；`test_health_and_trace_envelope` 通过 | 不泄漏环境变量名，回退耗时 < 2s | 通过 |
| 11 | M1 方案 G3 | `app/engine/graph.py`、`app/engine/service.py`、`state.py` | 探针 + `test_scene1_contract.py` / `test_graph.py`：16 节点、HR 四选项+待定循环、驳回 `v2` 新 thread/`parent_run_id`、旧版本只读 | 通过 | 通过 |
| 12 | M1 方案 G3 | `evidence_verify` / `repair_evidence` / `aggregate_score` | `test_evidence_gate.py` + 探针负例（quote 伪造/空） | repair≤1 次、核心维 `insufficient_evidence`、总分为 None、可选维 0 分 | 通过 |
| 13 | M1 方案 G3 | `hard_filter` 三路 + `JobSpec.min_degree` | `test_graph.py` / 探针（本科<硕士 rejected_hard_gate；缺学历 needs_manual_education；博士+10 年门槛由 JD 配置） | 通过 | 通过 |
| 14 | M1 方案 G3 / G4 | `question_gen` / `question_validate` / `lock_question_set` / `question_supplement` | 全量 pytest（含补题≤2 轮、unqualified、锁版不可改） | 通过 | 通过 |
| 15 | M1 方案 G3 | cross-process kill→resume | `test_cross_process_kill_then_resume_no_duplicate_llm_or_notification` 等 | 通过（全量 pytest） | 通过 |
| 16 | M1 方案 G3 / A-05 | `app/engine/interview_graph.py`、`interview_state.py` | `test_interview_graph.py` / `test_scene1_contract.py`：12 节点、`should_end` 为条件边、两处 interrupt、人设 A 只进 `compose_reply`、3 角色动作/评分一致 | 通过 | 通过 |
| 17 | M1 方案 G4 | `app/api/app.py`、`tests/test_m1_api.py` | 探针 + `pytest`：FastAPI 路由、统一 envelope、trace_id | 通过 | 通过 |
| 18 | M1 方案 G4 | 上传/筛选/决策/报告/事件路由 | 探针全流程 + `tests/test_m1_api.py` | 上传幂等、待定循环、409 错误码正确、事件/报告可读、旧版本只读 | 通过 |
| 19 | M1 方案 G4 | `app/cli.py`、`tests/test_m1_screen_cli.py` | 探针 `screen --json` + 全量 pytest | 1 JD × 3 简历，exit 0，正常样本不触发 repair-evidence | 通过 |
| 20 | M1 方案 G4 | `scripts/seed_demo.py` | 离线隔离执行（mock/空 Milvus/MinIO/Redis） | exit 0：3 简历解析、10 条种子索引、本地回退日志 | 通过 |
| 21 | M1 方案 G4 / §7 | `docker-compose.yml` + 三容器 | 静态检查 + 容器实测（Redis/MinIO/Milvus） | 配置服务齐全，真实连通通过 | 通过 |
| 22 | M1 方案 G5 / §4.2 | `app/core/runtime_cache.py`、`tests/test_redis_cache.py` | `pytest tests/test_redis_cache.py`（9 passed）+ 真实 Redis 探针 | L1/L2/L3 命中回填、NullCache 显式降级、真实 Redis l2=enabled | 通过 |
| 23 | M1 方案 G5 / §4.4 | `scripts/config_sync.py` | 合法/幂等/非法三轮独立执行 | 合法 v0→v1；幂等 unchanged；非法权重 99 exit 1 且 DB 未脏写 | 通过 |
| 24 | M1 方案 G5 / P1 | 真实 DeepSeek LLM | 未执行（`.env` 读取被 CC Safety Net 拦截，不绕过） | 无独立调用证据 | 未验收 |
| 25 | M1 方案 G5 | Redis/MinIO/Milvus 真实服务 | 真实 ping / MinIO put-get-exists-delete / Milvus query 10 entities | 通过 | 通过 |
| 26 | M1 方案 G6 | 全量 pytest | 独立跑两次（full_1/full_2） | `397 passed` × 2（53.80s / 51.43s） | 通过 |
| 27 | M1 方案 G6 | pytest 分 marker | 电池执行 m0_contract/m1_contract/redis/unit/integration/e2e | 322/75/9/339/56/15；unit 9.29s≤120s | 通过 |
| 28 | M1 方案 §4.3 | `coverage_c2.json` 六目录 | 独立 coverage 运行 + 聚合计算 | 行 86.06% / 分支 71.37%（≥80/70） | 通过 |
| 29 | M1 方案 G6 | 变异 M-01..M-14 | 临时副本逐条注入并执行目标测试 | 14/14 KILLED（100%） | 通过 |
| 30 | M1 方案 G6 | 测试资产 | 按 M0 方案 §5.1 九维评分 | 92/100，无一票否决 | 通过 |
| 31 | M1 方案 G6 / G0 | `scripts/validate_golden.py`、`scripts/check_docs_consistency.py`、`app.main` | 三个命令独立执行 | 全 exit 0；金标 3 JD/36；文档一致性 PASS | 通过 |
| 32 | M1 方案 G0 / §7 | tracked 文件、扫描 | `git status`、密钥/绝对路径/中文注释/manifest.yaml 扫描 | 无真实密钥/无绝对路径；中文规则 0 违规；工作树 clean | 通过 |
| 33 | M1 方案 §4.4 / §10 | `docs/MODULE_DESIGN.md:367`、`docs/config-cache-architecture.html:548`、`m1-acceptance-eval-plan-001.md:110` | 文档漂移扫描 | MODULE 仍写 Milvus 2.4.x/Redis 默认启用；config-cache 仍称 config-sync 唯一入口；方案称 db.py 已有 prompt_hash 列（实际无） | 变更请求 |
| 34 | M1 方案 §4.4 / README 诚实性 | `README.md:26-30,495,525` | 文档核对 | M1 仍标未验收（符合事实）；M0 历史 322/88.37 数字属于历史段，验收后需更新 | 非阻塞发现 |
| 35 | M1 方案 §4.3 | `app/services`、`app/services/knowledge.py`、pragma 行 | coverage json + 源码扫描 | 单目录 77.07%/65.93% 低于 80/70；knowledge.py 64.17/44.57；4 个 pragma 行 | 非阻塞发现 |
| 36 | M1 方案 G4 | `scripts/seed_demo.py` | `grep -rn seed_demo tests` + 运行 | 脚本功能通过；仓库无自动化测试引用 | 非阻塞发现 |
| 37 | M1 方案 §3.2 / G5 | `README.md:29-30`、真实 LLM 声明 | 文档核对 + 独立实测对照 | Redis/MinIO/Milvus 已由 evaluator 独立确认；DeepSeek real 仅 Lead 自报，未独立复现，README 表述需标注「待独立验收」 | 变更请求 |

计数复核：通过 30（#1-3,5-23,25-32）；未通过 1（#4）；未验收 1（#24）；变更请求 2（#33,#37）；非阻塞发现 3（#34,#35,#36）；合计 37，行号 1..37 无缺无重。

## 5. 发现与分级

### 5.1 F-P0-01（P0，阻塞签收）：`step_runs` 审计链与 `prompt_hash` 未落地，README 声明失实

**事实（file:line + 独立实测）**

1. `grep -rn "step_runs" app scripts tests --include='*.py'` 的全部命中只有：
   - `app/core/db.py:38`（表名清单）、`:277-293`（DDL）、`:344`（索引/元数据），
   - `tests/test_db_schema.py:685,695`（测试里手工 `INSERT INTO step_runs ...`），
   - `scripts/check_docs_consistency.py:124`（清单常量）。
   **`app/` 与 `scripts/` 中没有任何代码会向 `step_runs` 写入一行。**
2. 独立 API 全流程（1 JD × 3 简历，`screen`/API 均执行）结束后直查 SQLite：`step_runs_count=0`；`match_reports.report_json` 中 `prompt_version="match-score@v0.1"`、`prompt_hash=None`、`model="mock-deterministic-v1"`、`mode="mock"`；`question_sets.question_set_json` 无 `prompt_version`/`prompt_hash`/`model`/`mode`。
3. 结构缺口：`app/core/db.py:277-293` 的 `step_runs` 只有 `prompt_version` 列，无 `prompt_hash`；`app/domain/models.py:253` 的 `MatchReport` 只有 `prompt_version`；`:300-309` 的 `QuestionSet` 无 prompt 元数据。
4. 方案与 README 契约：`m1-acceptance-eval-plan-001.md:110` 要求“`prompt_version` / `prompt_hash` 是否真正写入 `step_runs` 与报告……未写入记 P1/P0（按影响定级）缺陷”，并误称 `app/core/db.py` 已有列；`README.md:389` 宣称“seed_questions.yaml 与 prompts/*.jinja2 由代码加载，版本/hash 写入 `step_runs` 与报告”，`README.md:134/229/290` 宣称 `step_runs` 节点级审计与 prompt_version 留痕。

**影响**

- M1 的 G1 是 P0 门禁；Prompt 版本/hash 的端到端可追溯是“AI 工程化/可审计”的核心验收价值，不是展示字段。当前无法从任意一次运行回溯：哪个节点、用了哪个 Prompt 版本/模板哈希、输入输出摘要、耗时、trace_id；也没有 `mode=mock|real` 的节点级证据。
- README 的运行声明与实际行为直接冲突；若直接交付，评审/客户按 README 查 `step_runs` 会得到空表，并且 `prompt_hash` 字段不存在。
- 这是系统性的（所有运行都缺），不是边界 case；按 P0 零容忍和“不得虚假完成声明”应判 **P0 阻塞**。

**最小修复建议（不规定 coder 实现细节，只给验收边界）**

1. 在 `step_runs` DDL/模型增加 `prompt_hash`（`TEXT`，可空），并确保 `prompt_version`/`prompt_hash` 在 LLM 节点与报告落库；`app/core/db.py:277-293` 同步；迁移/初始化逻辑需兼容已有 `data/*.sqlite`（或明确重建口径）。
2. 在 Graph/Skill 执行边界加统一的 step 记录器（建议在节点入口/出口、包住 `SkillRegistry.invoke` 与图节点；含 `graph_id/graph_version/thread_id/application_id/node/input_hash/output_json/error/latency/trace_id/prompt_version/prompt_hash/mode`），写库须幂等（重放/resume 不重复膨胀或按 run+node 去重），异常路径也记录 error。
3. `MatchReport`/`QuestionSet`/`InterviewReport`（若 M1 已有）在 JSON 中写入至少 `prompt_version`、`prompt_hash`、`model`、`mode`；Mock 与 real 都写，不伪造。
4. 测试（新增/扩展）：
   - 1 JD×3 简历 `screen` 后，`step_runs` 行数 >0，且 LLM 节点每行 `prompt_version`/`prompt_hash` 非空、`trace_id` 与 API 返回一致；
   - `prompt_hash` 等于 `PromptLoader` 加载对应模板的真实哈希（防“硬编码假 hash”）；
   - 待定/resume 后不重复记录同一节点，跨进程恢复后新节点有记录；
   - 报告 JSON 字段断言（`prompt_hash` 与 loader 一致、`mode=mock`）；
   - 负例：模板文件缺失/版本不匹配需 fail-closed 或明确报错并记录 error。
5. README 待修复后再更新声明；方案 line 110 的“已有列”也应改为实际状态（属文档漂移，与 §5.4 一并清理）。

**复验断言（candidate-3 窄复核）**

- 先核对新 commit/tag/clean 与 `git diff` 仅含相关改动；
- 跑全量 pytest 两次 397+ 通过（新增测试计入）；
- 独立探针跑 API 1 JD×3 简历并直查 DB：`step_runs` 行数、LLM 节点 `prompt_hash` 非空且等于 loader 哈希、`match_report`/`question_set` 报告字段齐全；
- 读 `README.md` 与实际行为逐句对齐（无“写入 step_runs”类虚假声明）。

### 5.2 P1 风险（不阻塞本次“P0 零容忍”判定，但需登记并跟到 M2）

- **P1-01 覆盖率结构风险**：聚合六目录 86.06%/71.37% 达标，但 `app/services` 单目录 77.07%/65.93%，`app/services/knowledge.py` 64.17%/44.57%，`# pragma: no cover` 4 处（`app/api/app.py:474`、`app/core/config_store.py:227`、`app/core/db.py:978`、`app/core/db.py:1048`）。建议 M2 前补 Milvus HTTP 真实路径、面试鸭可选源、Redis 失效失败路径等测试；本次不将其作为 P0 失败原因，但不得把“聚合达标”理解为“所有模块无风险”。
- **P1-02 真实外部依赖的独立验证不完整**：Redis/MinIO/Milvus 已由 evaluator 真实连通验证；DeepSeek 真实 LLM 未独立验证（`.env` 读取被 CC Safety Net 拦截，未重试绕过）。按方案 §3.2，README 的“本地实测记录”不能替代独立验收证据；若要让 real 模式从“未验收”转“通过”，需提供不泄密的可复现脚本/脱敏结果，或由用户/lead-2 明确接受 P1 风险签收。
- **P1-03 文档漂移**：见 §5.4，需在 M1/M2 文档收口时同步；其中 `m1-acceptance-eval-plan-001.md:110` 的“db.py 已有列”已与事实不符，本次不修改方案文件（只读）。

### 5.3 P2 与非阻塞发现

- **P2-01 文档漂移**：`docs/MODULE_DESIGN.md:367` 仍写 Milvus 2.4.x（实际 compose 2.6.7）与 Redis “默认启用、可用 profile 关闭”（与 README/code 的“未配置 REDIS_URL 即 NullCache 显式关闭”冲突）；`docs/config-cache-architecture.html:548` 仍称 config-sync 为所有配置唯一入口（实际仅 4 份 YAML，seed/prompts 由代码加载）；`README.md:29-30` 外部实测措辞为 Lead 自报，建议标注“lead-2/独立复验状态”；`README.md:495/525` 的 M0 历史测试数/覆盖率保持历史段标注，验收后更新为 M1 实测（397 passed；六目录 86.06%/71.37%）；`SqliteSaver` 仅 `docs/adr-001-langgraph.md:164` 的否定式说明，无旧口径漂移。
- **P2-02 幂等 config-sync 仍失效缓存**：`changed=false` 时 `invalidated=5`、`unchanged=4`（`scripts/config_sync.py` 行为），没有新增 snapshot 也没有脏写；仅造成不必要 L1/L2 冷启动，可能是有意保守策略，按要求记录即可。
- **P2-03 `scripts/seed_demo.py` 无自动化测试**：离线运行独立通过（3 简历/10 种子/回退日志），但 `tests/` 中无引用；建议 M2 补一条 smoke 测试（低风险）。
- **P2-04 覆盖率口径提醒**：`coverage report` 的 TOTAL 82.69% 是含分支口径，方案 §4.3 的门槛应按行/分支分别读；本报告统一用 `coverage json` 的 `covered_lines/num_statements` 与 `covered_branches/num_branches`。后续报告勿把 82.69% 当作行覆盖。
- **已核实无问题**：tracked `manifest.yaml` 0 命中（仅 `.pyc` 忽略缓存）；`SqliteSaver` 仅否定表述；README 的 M1 “未测试/未验收”状态与事实一致；`.tmp_learn` 已清理；中文注释/docstring 0 违规。

## 6. candidate-1 P0-01..P0-10 关闭核对

| candidate-1 项 | 关闭证据（candidate-2） | 结论 |
| --- | --- | --- |
| P0-01 Health 泄漏 MinIO 环境变量名 | `tests/test_m1_api.py::test_health_and_trace_envelope` 通过；探针 `/api/health` 响应不含 `MINIO_ACCESS_KEY/SECRET_KEY` | 已关闭 |
| P0-02 Job API/解码缺 `status` | `tests/test_m1_api.py::test_job_crud_and_delete` 通过；探针 create/list/get/delete 正常，job 含 `status` | 已关闭 |
| P0-03 硬门槛拒绝后决策错误码不一致 | `tests/test_m1_api.py::test_hard_gate_reject_has_no_question_set` 通过；探针返回 409 `SCREENING_NOT_ACTIONABLE` | 已关闭 |
| P0-04 MockProvider 无请求历史（4 项 prompt wiring 失败） | `tests/test_m1_prompt_wiring.py` 6 passed；探针读取请求历史验证脱敏视图/untrusted 边界 | 已关闭 |
| P0-05 种子题库 `source` 枚举不一致 | `tests/test_m1_rag.py::test_seed_bank_loads_and_validates` 通过；探针 rec.source=`seed` | 已关闭 |
| P0-06 `job_family` 连字符/下划线不一致 | `tests/test_m1_rag.py::test_search_filters_by_job_family` 通过；探针规范化 + 互斥 | 已关闭 |
| P0-07 Milvus 回退对 frozen 实例赋值崩溃 | `tests/test_m1_rag.py::test_runtime_milvus_failure_degrades_visibly_to_local` 通过；探针回退日志含原因且无 `FrozenInstanceError` | 已关闭 |
| P0-08 screen CLI 测试期望 repair-evidence | `tests/test_m1_screen_cli.py::test_screen_cli_json_one_jd_three_resumes` 通过；探针正常样本无 repair-evidence | 已关闭 |
| P0-09 parser/对象存储 unit 慢测 + 网络依赖 | unit `339 passed in 9.29s`（real 11.04s）；full 397 passed 53.80/51.43s；探针 MinIO 回退 1.299s，health 不泄漏 env 名 | 已关闭 |
| P0-10 并发修改导致基线失效 | 起始 HEAD=tag=`405b168…`、status clean；复评过程中无并发写入；完整电池全部跑完 | 已关闭 |

## 7. 未验收清单（本报告不覆盖）

1. **DeepSeek 真实 LLM 端到端**：evaluator 未独立调用（Key 环境不可读，未绕过 CC Safety Net）；`tests/test_m1_real_llm_m1.py` 仅用 MockTransport/injected client 级验证，不代表真实 API 往返/延迟/限流行为。
2. **面试鸭真实源**：默认关闭；仅验证了关闭状态与白名单抽取逻辑，未连真实源（按方案为可选参考源，不阻塞 M1）。
3. **M2–M5 范围**：Vue3 工作台、场景二完整端到端 UI、评测 `make eval`/EVAL_REPORT、飞书 Bot、视频/截图、洁净环境一键启动、Docker 重启后恢复、跨平台（Linux/macOS）运行；均未验收。
4. **持久化数据迁移兼容性**：仅在全新 SQLite 库验证；已有 `data/` 旧库升级/迁移未验收（F-P0-01 修复后需补）。
5. **排除行**：4 个 `# pragma: no cover` 行按既有约定不计入覆盖率；本轮未审查其是否应保留。
6. **浏览器/视觉/性能**：无前端不在本轮范围；无性能基准（除 unit 耗时、MinIO 超时边界）。
7. **评审环境限制**：Windows/Git Bash + `huaiwu` 单机；`test_redis_cache.py` 含真实 Redis 但本机 Redis 容器在跑；未验证无容器环境下 `tests/test_redis_cache.py` 的行为（按 M1 夹具设计应可缺省跳过或使用 fake，待 M2 确证）。

## 8. 下一步建议（candidate-3 入口）

1. **coder 修复 F-P0-01（P0）**：新增 `step_runs` 写入（节点/LLM 调用边界统一记录）+ `prompt_hash` 列/模型/报告字段 + 幂等/恢复测试 + README/方案漂移修正（仅必要处）；提交后由 lead-2 通知 evaluator。
2. 新 commit 打 tag `m1-candidate-3`，保持工作树 clean；evaluator 窄复验入口：
   - `git rev-parse HEAD` / `m1-candidate-3^{commit}` / `git status --porcelain`；
   - `pytest -o addopts="" -q` 两次 + `-m m0_contract`、`-m m1_contract`；
   - 独立探针：API 1 JD×3 简历 → `step_runs` 行数/`prompt_hash`/`prompt_version`/`trace_id`/`mode` 与 loader 哈希一致；报告 JSON 字段断言；resume 幂等；
   - `coverage` 六目录聚合仍 ≥80/70，`-m unit` ≤120s；
   - `validate_golden --strict`、`check_docs_consistency.py`、`grep` 残留、`git status`；
   - 回归 P0-01..P0-10 已关闭项与中文注释规则。
3. `lead-2`/用户裁决：若同意 F-P0-01 为 P0，则 M1 签收挂起、M2 不开工；若用户决定将 F-P0-01 降为 P1 带风险签收（不建议），需书面记录“`step_runs` 审计为空、prompt_hash 不可追溯”的风险与补偿计划。本报告不建议带此风险签收。

## 9. 边界与签名

- 本报告为独立复评候选结论，不代替 `lead-2`/用户的签收裁决；所有结论均以本轮独立实跑+代码/文档行号为依据，未采信 coder/Lead 自报数字。
- 本轮只写 `docs/reviews/m1-review-002.md`；未修改业务代码、测试、配置、README、既有文档；临时产物在 `data/_eval/`，清理后复核 `git status`。
- 华为味自批：本轮没有把“全绿测试”当作交付，继续追到了 G1 的审计空链；若后续复验只看到新测试数字而不查 DB 的 `step_runs` 行数/哈希，就是自嗨，不算闭环。
- 评审人：evaluator（蓝军）；日期：2026-12-20（Asia/Shanghai）。
