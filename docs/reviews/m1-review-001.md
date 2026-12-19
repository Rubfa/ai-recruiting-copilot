# M1 独立验收复评报告（m1-review-001，candidate-1 第一版）

- 候选基线：`d7f1ec7`（`git log -1` = `d7f1ec7 chore(m1): 补齐验收前置（m1_contract、覆盖率范围、README 口径与评审记录）`；`m1-candidate` tag 指向该 commit，起始工作树干净）
- 评审依据：`docs/reviews/m1-acceptance-eval-plan-001.md`（下称“M1 方案”）、`docs/reviews/m0-lead-decisions-001.md`、M0 冻结契约
- 评审人：evaluator（只写 `docs/reviews/**`；不改代码/测试/配置/其它文档）
- 报告性质：**candidate-1 第一版，按 Lead 2026-12-20 01:15 裁决落盘；不签收**
- 基线事件：2026-12-20 01:14:17–01:14:33，工作树被 coder 并发修改（详见 §2、P0-10）；本报告**只采用编辑前干净 d7f1ec7 的有效证据**；编辑后启动/仍在运行的 M1_CONTRACT、覆盖率等命令已立即中止，相关项一律记为 `未验收`，不采用任何编辑后结果

## 1. 结论摘要

**Overall：不通过（候选基线 d7f1ec7 红）——不签收，建议由 coder 修复后提交新 commit、Lead 复跑并打新 tag（如 `m1-candidate-2`），由 evaluator 重新完整复评，另出 `docs/reviews/m1-review-002.md`。**

核心依据（全部来自编辑前干净 d7f1ec7）：

1. **G-1 环境门通过**：独立探针在本机 `.venv` 建立 18 表 SQLite 文件库（212,992 bytes），重开查询 18 表可见，Python 3.12.11 / SQLite 3.50.4。
2. **干净基线测试未全绿**：隔离慢测后 `pytest --ignore=tests/test_parser_m1.py` 为 **11 failed / 371 passed in 54.31s**；`tests/test_parser_m1.py` 单独运行为 **10 passed in 186.70s**（其中 `test_build_object_store_explicit_fallback_and_log` 单项 186.25s，超过 unit ≤120s 门槛，且依赖 127.0.0.1:9000 网络连接）。
3. **M0 冻结契约回归通过**：`pytest -m m0_contract` 为 **322 passed, 70 deselected in 47.80s**（exit 0；完成时间 01:12:33，早于并发修改）。
4. **11 个失败已定位到代码/测试/契约不一致**（见 §4 P0-01..P0-09）：API 3、prompt wiring 4、RAG 3、screen CLI 1；其中 `app/services/knowledge.py:1034` 的 Milvus 降级路径对 frozen dataclass 赋值是真实运行时缺陷，不是测试问题。
5. **后续硬门槛未完成**：M1_CONTRACT、`test_redis_cache.py` 单独运行、unit/integration/e2e 计时、全量双跑、覆盖率（含 `app/api`、`app/providers`）、变异测试因 01:14:17 并发修改被中止/未完成，全部 `未验收`；不以此宣称通过或失败。

### 证据矩阵计数

| 结论词 | 行数 |
| --- | --- |
| 通过 | 10 |
| 未通过 | 10 |
| 未验收 | 7 |
| 变更请求 | 1 |
| 非阻塞发现 | 2 |
| 合计 | 30 |

## 2. 基线与环境事实（编辑前 d7f1ec7）

- `git log -1`：`d7f1ec7`；`m1-candidate` 指向 `d7f1ec7`；编辑前 `git status --porcelain` 为空。
- 并发修改事件（Lead 已确认责任在 Lead，未冻结工作区）：01:14:17–01:14:33 工作树出现 7 个修改文件 `README.md`、`app/api/app.py`、`app/core/db.py`、`app/core/object_store.py`、`app/services/knowledge.py`、`tests/test_m1_api.py`、`tests/test_m1_prompt_wiring.py`，以及 4 个未跟踪 `tmp*` 目录；随后 `tests/test_m1_rag.py`、`tests/test_m1_screen_cli.py`、`tests/test_parser_m1.py` 等也被继续修改。`HEAD` 仍为 `d7f1ec7`，但工作树已不等于 tag。**因此：编辑后的一切运行结果不作为 candidate-1 证据；随后命令全部中止。**
- G-1 独立探针：`data/_eval/g1_gate.py`（使用 `.venv/Scripts/python.exe`）输出：
  `machine=huaiwu python=3.12.11 sqlite=3.50.4 db_path=data/_eval/g1_independent.sqlite size_after_create=212992 tables=18 reopen_ok=True size_reopen=212992 file_gt_zero=True os=nt G1_EXIT=0`。
- `uv sync --frozen`：exit 0（`Audited 70 packages in 3ms`）。
- `scripts/validate_golden.py --strict`：exit 0，`GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0`。
- `scripts/check_docs_consistency.py`：exit 0（6 份主文档口径一致、禁止残留 0、冻结口径齐全、README 本地链接全部存在）。
- `python -m app.main --help`：exit 0，usage 含 `demo / screen / config-sync / validate-golden`。
- 容器只读检查（编辑前）：`docker ps` 看到 `recruit-redis`（redis:7-alpine）、`recruit-minio`（bitnamilegacy/minio:latest）、`recruit-milvus`（milvusdb/milvus:v2.6.7）均 healthy；本报告**未**把“容器在跑”等同于应用真实连通验收（见 P1/未验收行）。

## 3. 独立实跑证据（编辑前干净 d7f1ec7）

| 规则来源 | 对应文件/产物/代码区域 | 验证方式 | 实际观察结果 | 结论 |
| --- | --- | --- | --- | --- |
| M1 方案 §5 G-1 | `.venv` + `data/_eval/g1_independent.sqlite` | `data/_eval/g1_gate.py` 实际执行 | Python 3.12.11 / SQLite 3.50.4 / 18 表 / 212,992 bytes / 重开可见 / G1_EXIT=0 | 通过 |
| M1 方案 §5 G0 基线/tag/干净工作树 | `git log -1`、`git rev-parse`、`git status --porcelain`、`git diff --stat` | 命令 + 文件 mtime 记录 | 起始 HEAD=tag=d7f1ec7 且 status 为空；01:14:17–01:14:33 7 个文件被修改，HEAD 未动；编辑后无法继续以 d7f1ec7 取证 | 变更请求 |
| M1 方案 §5 G0 依赖 | `uv.lock`、`.venv` | `uv sync --frozen` | exit 0，`Audited 70 packages in 3ms` | 通过 |
| M1 方案 §5 G6 / G0 金标 | `tests/fixtures/golden/`、`scripts/validate_golden.py` | `python scripts/validate_golden.py --strict` | PASSED：3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0 | 通过 |
| M1 方案 §7 静态脚本 | `scripts/check_docs_consistency.py` | 脚本执行 | PASS（6 份文档、禁止残留 0、冻结口径齐全、链接全存在） | 通过 |
| M1 方案 §7 | `app/main.py`、`app/cli.py` | `python -m app.main --help` | exit 0，列出 demo/screen/config-sync/validate-golden | 通过 |
| M1 方案 §5 G3 / §5 G6 | M0 契约测试集 | `.venv/Scripts/python.exe -m pytest -m m0_contract -o addopts="" -q` | `322 passed, 70 deselected in 47.80s`，exit 0（elapsed_ms=49745，01:12:33 完成，编辑前） | 通过 |
| M1 方案 §5 G6 全量测试 | `tests/`（排除 `tests/test_parser_m1.py`） | `.venv/Scripts/python.exe -m pytest --ignore=tests/test_parser_m1.py -o addopts="" -q` | **11 failed, 371 passed in 54.31s**；失败分四组：API 3、prompt wiring 4、RAG 3、screen CLI 1 | 未通过 |
| M1 方案 §5 G2 / G6 unit≤120s | `tests/test_parser_m1.py`、`app/core/object_store.py` | `.venv/Scripts/python.exe -m pytest tests/test_parser_m1.py -o addopts="" -q` | 10 passed in 186.70s；其中 `test_build_object_store_explicit_fallback_and_log` 占 186.25s（MinIO SDK 默认 300s 超时/重试，连接 127.0.0.1:9000） | 未通过 |
| M1 方案 §5 G6 | `-m m1_contract` | 后台电池进行中被 01:14 并发修改打断，随后 job 被 kill | 仅见部分失败输出（`..........F.F...F.FF..FFF..FF.......F..........`），无完整结果 | 未验收 |
| M1 方案 §5 G6 / §4.2 | `tests/test_redis_cache.py` 单独运行 | 原计划电池未执行完即中止 | 无完整本轮输出（编辑前未独立跑完） | 未验收 |
| M1 方案 §5 G6 | unit / integration / e2e 分 marker 计时 | 后台电池未执行到即中止 | 无编辑前完整结果 | 未验收 |
| M1 方案 §5 G6 | 全量 pytest 第 1、2 次（含 parser） | 被并发修改中止 | 未取得编辑前完整两次结果；候选已因 P0 失败按停止规则不签收 | 未验收 |
| M1 方案 §5 G6 / §4.3 | `[tool.coverage]`（已含 app/api、app/providers） | 独立覆盖率命令启动后被并发修改中止 | 无有效本轮覆盖率报告 | 未验收 |
| M1 方案 §5 G6 | 变异测试 | 未开始即中止 | 未执行（未冻结/未跑） | 未验收 |
| M1 方案 §5 G5 / 独立 API 探针 | `GET /api/health`；`app/api/app.py:308-312` | 独立 `probe_api_m1.py` 第一次运行（编辑前，1 JD 流程） | 200，trace_id 透传；响应 `data.object_store.fallback_reason` 为“未配置 MINIO_ENDPOINT / MINIO_ACCESS_KEY / MINIO_SECRET_KEY，使用本地文件回退（fallback）”，含环境变量名 `MINIO_ACCESS_KEY/SECRET_KEY`，触发测试 `test_health_and_trace_envelope` 断言失败 | 未通过 |
| M1 方案 §5 G5 | `POST/GET/PUT /api/jobs`；`app/core/db.py:471-493` | 独立 API 探针 + `pytest` 失败输出 | `test_job_crud_and_delete` 抛 `KeyError: 'status'`；探针首次 create/get 的 job 键无 `status`（无 active/archived 字段） | 未通过 |
| M1 方案 §5 G5 | `POST /api/decisions`；`app/api/app.py:846-850`；`tests/test_m1_api.py:287-306` | 独立 API 探针 + `pytest` 失败输出 | 对 `rejected_hard_gate` 的申请调用决策返回 409 `RUN_READ_ONLY`；测试期望 `SCREENING_NOT_ACTIONABLE`（`app.py` 先捕获 `ThreadReadOnlyError` 导致 409 RUN_READ_ONLY，`RuntimeError → SCREENING_NOT_ACTIONABLE` 分支不可达）；`test_hard_gate_reject_has_no_question_set` 失败 | 未通过 |
| M1 方案 §5 G2 / G5 | 六个 LLM Skill Prompt 接线；`app/providers/llm.py:73-97`；`tests/test_m1_prompt_wiring.py:83,86,98,103,115,136,141,332,354-356` | `pytest --ignore=parser` 失败输出 + 基线代码阅读 | prompt wiring 4 个失败：测试把 `MockProvider.calls` 当作 `LLMRequest` 列表进行切片/索引/`len()`，实现只有 `self.calls: int` 和 `calls_by_purpose: dict[str,int]`（无请求历史），无法验证“只传脱敏视图 + untrusted 边界 + prompt_version 来源” | 未通过 |
| M1 方案 §5 G4 | 种子题库加载；`config/seed_questions.yaml:42,79,116...`；`tests/test_m1_rag.py:52` | `pytest --ignore=parser` 失败输出 + 基线配置阅读 | 种子 YAML 全部为 `source: "seed_bank"`，测试断言 `rec.source == "seed"`；`test_seed_bank_loads_and_validates` 失败 | 未通过 |
| M1 方案 §5 G4 | 岗位族过滤；`config/seed_questions.yaml:39,...`；`tests/test_m1_rag.py:81-88` | `pytest --ignore=parser` 失败输出 + 基线配置阅读 | 种子 YAML job_family 使用连字符 `ai-agent`/`fusion-data`/`ai-fullstack`，测试过滤值/断言使用下划线 `ai_agent`；`test_search_filters_by_job_family` 失败 | 未通过 |
| M1 方案 §5 G4 | Milvus 不可达显式回退；`app/services/knowledge.py:1034`；`tests/test_m1_rag.py:96-107` | `pytest --ignore=parser` 失败输出 + 基线代码阅读 | `RetrievalResult` 为 `@dataclass(frozen=True)`，`fallback.degraded_reason = reason` 对 frozen 实例赋值抛 `FrozenInstanceError`；`test_runtime_milvus_failure_degrades_visibly_to_local` 失败（真实运行时缺陷，Milvus 失败时回退路径崩溃） | 未通过 |
| M1 方案 §5 G5 CLI | `app.cli screen` 1 JD × 3 简历；`tests/test_m1_screen_cli.py:62-120` | `pytest --ignore=parser` 失败输出 + 基线测试阅读 | `test_screen_cli_json_one_jd_three_resumes` 断言 `{"extract-profile","match-score","repair-evidence","question-gen"} <= calls`；金标 `res-jd-ai-agent-01/05/09` 无 `MOCK_NEG` 标记，正常路径不触发 `repair-evidence`，测试失败（测试期望与样本/链路不一致） | 未通过 |
| M1 方案 §6 独立功能探针 | API 全流程（挂起→待定→非法理由→通过→题单→导出） | `probe_api_m1.py` 第一次运行（编辑前） | 上传首次 201 / 二次 200 `idempotent=True` 同 doc_id；screening 201 `awaiting_hr interrupted=True`，events n=1、report 200；待定 200；空理由 422 `INVALID_DECISION`；通过后 completed、题单 10 题 `locked`；hard gate 201 `rejected_hard_gate`；参数校验 422 `VALIDATION_ERROR`；export md 200（5206 chars） | 通过 |
| M1 方案 §6 独立功能探针 | PII 等长脱敏、证据回验、PromptLoader（编辑前） | `probe_api_m1.py` 第一次运行（编辑前） | `build_llm_redacted_text` 返回等长文本（spans=4），姓名/电话/邮箱均不泄漏；`verify_evidence` 正常命中且切片等于 quote，空/伪造 quote 返回 None；脱敏视图定位后按相同 offset 切原文仍等于 quote；PromptLoader 六个模板 `@v0.1`、hash 长度 64、均含 untrusted 边界 | 通过 |
| M1 方案 D-M1-02 | `tests/test_redis_cache.py:36-37` | `git show d7f1ec7:tests/test_redis_cache.py` | `pytestmark = pytest.mark.m1_contract` 已补（9 条用例具备 marker）；但本轮未成功独立运行该文件（见上） | 通过 |
| M1 方案 §4.1 / §4.4 | `README.md:273,285,389,393`（d7f1ec7） | `git show d7f1ec7:README.md` + `check_docs_consistency.py` | 已写明仅 4 份 YAML 走 `make config-sync`，seed/prompts 不进 ConfigSnapshot；部分配置唯一入口/Redis 口径已修正 | 通过 |
| M1 方案 §4.4 / §7 外部环境项 | `README.md:29-30,359`；`tests/test_redis_cache.py`；真实 DeepSeek/MinIO/Milvus/Redis | 只读检查 `docker ps` + 仓库测试资产阅读 | 容器在跑且 healthy；README 称本地真实 LLM/MinIO/Milvus/Redis 实测通过、Redis 跨实例命中已实测；但仓库内 `test_redis_cache.py` 仅用 `_FakeRedisClient`，无真实 Redis 连通/真实 LLM 的可复现证据文件；本轮未做真实外部连通验证 | 未验收 |
| M1 方案 §4.4 / §10 文档数字 | `README.md:495,525` | `git show d7f1ec7:README.md` | README 仍保留 M0-A 历史声明“322 passed / 覆盖率 88.37%/73.93%（source 仅 4 个目录）”；属于 M0 历史基线，非错误，但 M1 验收后需按实际 commit 更新测试数/覆盖率 source/结论 | 非阻塞发现 |
| M1 方案 §5 G0 仓库卫生 | 工作区 `tmp*`、`.tmp_learn/probe_m0.py`、`data/_eval/`、`.coverage` | `ls -la`、`git status --porcelain` | 工作区有测试运行产生的未跟踪 `tmp*` 目录与 root `.coverage`；`.tmp_learn/probe_m0.py` 为 Lead 既有探针残留（不在交付物，忽略）；evaluator 临时探针放 `data/_eval/` 待清理；最终签收前需清理并复核 status | 非阻塞发现 |

## 4. P0 缺陷清单（最小复现 + 修复建议 + 复验断言）

> 以下均来自编辑前干净 d7f1ec7；行号为基线文件行号。按 M1 方案 §8，任一 P0 未通过即 Overall 不通过，不签收。

### P0-01 Health 响应泄漏 MinIO 环境变量名（API 测试失败 + 安全边界）

- 证据：`tests/test_m1_api.py::test_health_and_trace_envelope`（`:71-82`）断言响应文本不含 `api_key`/`secret`；第一次独立探针（编辑前）`GET /api/health` 的 `data.object_store.fallback_reason` 为“未配置 MINIO_ENDPOINT / MINIO_ACCESS_KEY / MINIO_SECRET_KEY，使用本地文件回退（fallback）”。来源 `app/api/app.py:308-312` 原样返回 `fallback_reason`。
- 影响：健康检查向未认证调用方暴露配置项名（虽非密钥值，但违反“不返回密钥/敏感配置”与测试断言），且日志/错误响应可能复用同类原始原因文本。
- 最小复现：`pytest tests/test_m1_api.py::test_health_and_trace_envelope`（编辑前基线失败）；或 `GET /api/health` 查看 `data.object_store.fallback_reason`。
- 修复建议：`fallback_reason` 对外只返回安全描述（如“对象存储未配置或不可用，使用本地回退”），不拼接环境变量名；内部日志可保留结构化字段但确保不输出密钥值；补测断言响应中无 `api_key`/`secret`/环境变量名。
- 复验断言：health 200、trace_id 回传、`ok=true`、暴露 backend/fallback 状态，但响应体 lowercase 不含 `api_key`/`secret`/`MINIO_` 环境变量名；对应测试通过。

### P0-02 Job API/解码缺少 status（API 测试失败）

- 证据：`tests/test_m1_api.py::test_job_crud_and_delete`（`:99-106`）断言创建返回 `job["status"] == "active"`；`app/core/db.py:471-493` 的 `_decode_job_row` 只回填 `job_id/title/seniority/.../min_degree`，未回填 `jobs.status`；第一次独立 API 探针 create/get 返回键列表无 `status`。
- 影响：岗位 API 契约缺关键状态字段；删除转 `archived` 的状态无法从返回体确认，下游无法区分 active/archived。
- 最小复现：`pytest tests/test_m1_api.py::test_job_crud_and_delete`（编辑前失败 `KeyError: 'status'`）。
- 修复建议：`_decode_job_row` 补齐 `"status": row.get("status") or "active"`（同时核对 created_at/updated_at 是否应暴露，保持 API 契约一致）；回归 list/get/put/delete/archived 行为。
- 复验断言：POST/GET/PUT 返回 job 含 `status="active"`；删除后 GET 404、列表不返回；重复创建 409 `JOB_EXISTS`。

### P0-03 硬门槛拒绝后的 HR 决策错误码不一致（API 测试失败）

- 证据：`tests/test_m1_api.py::test_hard_gate_reject_has_no_question_set`（`:287-306`）断言 409 `SCREENING_NOT_ACTIONABLE`；第一次独立探针调用 `POST /api/decisions` 对 `rejected_hard_gate` 返回 409 `RUN_READ_ONLY`。代码 `app/api/app.py:846-850` 先捕获 `ThreadReadOnlyError`：`exc.code == "RUN_READ_ONLY"` → 409 `RUN_READ_ONLY`；后面 `RuntimeError` 分支的 `SCREENING_NOT_ACTIONABLE` 不可达。
- 影响：API 错误码对同一“终态不可推进”语义分裂；调用方按错误码分支会误判；需明确契约（场景一旧版本/旧 thread 只读与硬门槛终态是否同码）。
- 最小复现：`pytest tests/test_m1_api.py::test_hard_gate_reject_has_no_question_set`；或对 `rejected_hard_gate` 申请 `POST /api/decisions {"decision":"通过","reason":"x"}`。
- 修复建议：明确并统一 API 映射：硬门槛终态 `rejected_hard_gate/needs_manual_education` 等返回 `SCREENING_NOT_ACTIONABLE`，旧 run_version 只读仍返回 `RUN_READ_ONLY`（或在契约中选定唯一映射并同步改测试与文档）；不要弱化“硬门槛拒绝后不可决策、无题单”的断言。
- 复验断言：硬门槛申请决策返回 409 `SCREENING_NOT_ACTIONABLE`；旧版本 resume 仍为 `RUN_READ_ONLY`；`/api/question-sets/{app}` 返回 404 `QUESTION_SET_NOT_FOUND`；M0 跨版本只读测试保持通过。

### P0-04 MockProvider 无请求历史导致 Prompt 接线/PII 视图测试 4 项失败

- 证据：`tests/test_m1_prompt_wiring.py:83,86,98,103,115,136,141,332,354-356` 需要 `provider.calls` 作为请求列表（切片、`len()`、`[0].input_data/.messages`）；`app/providers/llm.py:73-97` 只维护 `self.calls: int` 与 `calls_by_purpose`。编辑前 `pytest --ignore=tests/test_parser_m1.py` 中 prompt wiring 4 failed。
- 影响：无法验证六个 LLM Skill 的 `prompt_version` 来源、messages/input_data 只含脱敏视图与 untrusted 边界、脱敏视图偏移回验、supplement 模板等 M1 关键安全要求。
- 最小复现：`pytest tests/test_m1_prompt_wiring.py -q`（编辑前 4 failed）。
- 修复建议：MockProvider 记录每次 `LLMRequest`（建议新增 `requests: list[LLMRequest]` 与 `calls: int` 并存，或在保持现有 M0 计数断言的同时按测试约定提供请求列表；需与 coder 的 M0 测试对 `calls` 的既有用法统一，避免破坏 M0 计数断言）；保留 `calls_by_purpose` 供 M0 测试；为 `test_m1_prompt_wiring.py` 补足断言而不放宽 PII 要求。注：编辑中的 coder 已改动该文件，但编辑后结果未用于本报告。
- 复验断言：6 个 LLM Skill 的 `meta.prompt_version` 来自 PromptLoader（非硬编码）；每次 LLM 调用可检查 `input_data["llm_redacted_text"]` 与 `messages` 只含脱敏视图、带 untrusted 边界；姓名/电话/邮箱/年龄原值不出现；缺失模板 fail-closed；六模板测试通过。

### P0-05 种子题库 source 枚举不一致（RAG 测试失败）

- 证据：`config/seed_questions.yaml:42,79,116,153,191,229,267,305,344,383` 全部 `source: "seed_bank"`；`tests/test_m1_rag.py::test_seed_bank_loads_and_validates`（`:42-52`）断言 `rec.source == "seed"`。
- 影响：种子题来源字段的两套口径；后续飞轮/看板来源过滤、按 source 统计可能失效；测试红。
- 最小复现：`pytest tests/test_m1_rag.py::test_seed_bank_loads_and_validates`（编辑前失败）。
- 修复建议：选定唯一规范化值（推荐 `seed_bank` 与配置文件/文档一致，或统一 `seed` 并迁移 YAML），在 loader/领域枚举中集中定义常量，测试与配置同步；文档注明来源枚举。
- 复验断言：种子题库加载成功且所有条目 `source` 等于规范值；仅 `status=published` 可检索；非法/缺失记录被拒。

### P0-06 job_family 标识连字符/下划线不一致（RAG 测试失败）

- 证据：`config/seed_questions.yaml:39,76,113,150,188,226,264,302,341,380` 使用 `ai-agent`/`fusion-data`/`ai-fullstack`；`tests/test_m1_rag.py:81-88` 用 `filters={"job_family": "ai_agent"}` 并断言命中元数据 `in ("ai_agent","")`。
- 影响：按岗位族检索会返回空结果或混入其它族；种子题过滤链路不可用。
- 最小复现：`pytest tests/test_m1_rag.py::test_search_filters_by_job_family`（编辑前失败）。
- 修复建议：定义 `job_family` 规范命名（与 goldens `jd.json` 的 `job_family` 对齐；检查所有 JD 实际值）并在检索过滤处统一规范化（如 hyphen/underscore 归一），或在 YAML+测试中统一为一种写法；补跨族排除断言。
- 复验断言：`filters={"job_family":"<规范值>"}` 只返回该族命中，其它族不返回；标签/元数据中的 `job_family` 与过滤输入规范一致。

### P0-07 Milvus 不可达回退路径对 frozen `RetrievalResult` 赋值崩溃（真实运行时缺陷）

- 证据：`app/services/knowledge.py:1034` 在异常分支执行 `fallback.degraded_reason = reason`；`RetrievalResult` 定义于 `knowledge.py:160-161` 为 `@dataclass(frozen=True)`；`tests/test_m1_rag.py::test_runtime_milvus_failure_degrades_visibly_to_local`（`:96-107`）失败（`FrozenInstanceError`）。
- 影响：**当 Milvus 配置了但不可达/超时时，RAG 检索直接抛异常而非显式降级到本地种子题库**；违反 M1 P0 离线回退与“错误可见”契约；健康业务路径被外部依赖故障打崩。
- 最小复现：`pytest tests/test_m1_rag.py::test_runtime_milvus_failure_degrades_visibly_to_local`（编辑前失败）；独立等价探针：构造 `Milvus...Retriever` 抛 `RuntimeError("down")` 并调用 `search`。
- 修复建议：不要修改 frozen 实例；用 `dataclasses.replace(fallback, degraded_reason=reason)` 或构造新的 `RetrievalResult` 返回；保留/拼接原因文本（如“Milvus 检索失败：RuntimeError...”），确保 `degraded_reason` 非空且 `backend`/结果来源明确标本地回退；检查同函数是否有其它字段赋值。
- 复验断言：Milvus 抛错/超时/畸形响应时 `search()` 返回本地种子结果不抛异常；`result.degraded_reason` 含 “Milvus 检索失败” 与异常类型；正常 Milvus 路径不误标降级。

### P0-08 screen CLI 测试期望 repair-evidence，但金标正常样本不触发修复（测试/链路期望不一致）

- 证据：`tests/test_m1_screen_cli.py:112-113` 断言 `{"extract-profile","match-score","repair-evidence","question-gen"} <= calls`；金标 `tests/fixtures/golden/jd-ai-agent/resumes/res-jd-ai-agent-01/05/09.md` 均无 `MOCK_NEG`/伪造引用标记（全目录 `grep MOCK_NEG` 0 命中）；编辑前失败 `test_screen_cli_json_one_jd_three_resumes`。
- 影响：`app.cli screen` 1 JD × 3 简历端到端测试红；若为满足断言强行使正常样本调用 repair-evidence，反而违反“仅证据未命中才修复”的真实链路；若改断言则需确认修复路径是否另有端到端覆盖。
- 最小复现：`pytest tests/test_m1_screen_cli.py::test_screen_cli_json_one_jd_three_resumes`（编辑前失败）。
- 修复建议：由 coder/Lead 明确验收语义：二选一——(a) 测试改用/追加含伪造引用或缺口样本以真实触发 `repair-evidence`（保留对修复路径的断言）；(b) 若三份金标不在 CLI 中触发修复，把断言拆为“核心链路 calls 包含 extract-profile/match-score/question-gen”并另用负例样本/测试覆盖 repair-evidence。**不得静默降低安全断言**，也不得让正常样本人为触发修复。
- 复验断言：`screen` CLI JSON 返回 3 份结果（强/中/弱/硬门槛符合金标预期）、≥10 题、locked、mode=mock、无密钥泄漏；修复路径由专门的负例/伪造引用用例覆盖且真实经过 `repair-evidence`。

### P0-09 parser/对象存储 unit 慢测 + 依赖网络（186.70s，超 unit≤120s）

- 证据：`tests/test_parser_m1.py:259-277` `test_build_object_store_explicit_fallback_and_log` 调用 `build_object_store(..., minio_endpoint="127.0.0.1:9000", ...)`；实测该测试 186.25s，整个 parser 文件 186.70s（10 passed）；MinIO SDK 默认连接/重试超时长导致；文件级 `pytestmark` 标 `unit`。
- 影响：M1 硬门槛 unit ≤120s 必然不达；测试依赖本地端口（一票否决项“依赖网络/端口”风险）；若生产环境配置了不可达 MinIO，健康/构造路径同样可能长时间阻塞（产品风险见 P1）。
- 最小复现：`pytest tests/test_parser_m1.py::test_build_object_store_explicit_fallback_and_log -q`（约 186s）。
- 修复建议：实现侧给 `MinioObjectStore`/`Minio` 客户端显式短超时与有限重试（可配置，默认秒级），同时提供可注入 fake client 供测试；测试注入 fake/本地 server 或 mock `bucket_exists` 抛连接错误，保证离线纳秒-秒级返回且不依赖 127.0.0.1:9000。**不要只把测试挪出 unit marker 而不修无界超时**（unit 计时仍须 ≤120s 且不能依赖网络）。
- 复验断言：测试 <1s 完成、不发起真实网络连接；`build_object_store` 对不可达 MinIO 在配置超时内返回 `LocalObjectStore` 且 `fallback_reason` 含 “MinIO”；unit marker 总耗时 ≤120s。

### P0-10 工作树并发修改导致基线失效/命令未完成（流程阻塞）

- 证据：01:14:17–01:14:33 修改 7 文件（`README.md`、`app/api/app.py`、`app/core/db.py`、`app/core/object_store.py`、`app/services/knowledge.py`、`tests/test_m1_api.py`、`tests/test_m1_prompt_wiring.py`），随后继续修改 RAG/CLI/parser 测试；`HEAD` 仍 `d7f1ec7`；第二次独立探针（编辑后）已看不到 health 泄漏/job 缺 status，证明工作树已在移动。
- 影响：编辑后运行结果（M1_CONTRACT、覆盖率、后续测试）不能作为 d7f1ec7 的证据；本轮按 Lead 指示立即停止并 kill 后台任务；剩余 gate 未完成。
- 修复/流程要求：coder 在**独立提交**中完成修复并提交（不改 history、不 push、不打 tag、不碰 `docs/reviews/**`），Lead 独立复跑后再打新 tag（如 `m1-candidate-2`）；复评期间冻结工作树，确保 `git status --porcelain` 为空且 `git rev-parse HEAD == git rev-parse <tag>^{commit}`。
- 复验断言：新 tag 指向新 commit、工作树 clean、`git diff <tag> == 空`；候选-2 重新完整复评（不复用旧 tag 的失败清单替代新测试）。

## 5. P1 / P2 与非阻塞发现

- **P1-01（外部环境未验收）**：README:29-30、359 宣称 DeepSeek 真实 LLM 连通、MinIO/Milvus 适配器与 Redis L2 跨实例命中“已本地实测”；本轮只读 `docker ps` 确认 `recruit-milvus`/`recruit-minio`/`recruit-redis` healthy；未重新执行真实 LLM/MinIO/Milvus/Redis 连通探针（Lead 要求停止运行），且 `tests/test_redis_cache.py` 全部使用 `_FakeRedisClient`（无真实 Redis 连通测试）。**结论：未验收（P1）**，不得把 README 自述当作独立验收证据；建议在复评时按 D-M1-04 分层验证并留存原始输出（含版本/命令/结果），或正式标“未验收”。
- **P1-02（文档历史数字待对账）**：`README.md:495`（M0-A 已签收基线：322 passed、旧 source 覆盖率 88.37%/73.93%）与 `:525` 为 M0 历史记录，不构成 M1 结论；M1 验收后按 §10 文档对账更新测试数（全量 392/最终数以通过为准）、覆盖率（source 含 `app/api`、`app/providers`）、M1 状态/结论；当前作为非阻塞发现登记，避免后续误读。
- **P2-01（Prompt/种子配置链路验证未完成）**：M1 方案 §4.1 要求 `prompt_version/prompt_hash` 写入 `step_runs`/报告、种子题 version/status/source 可追溯且仅 published 可检索；因测试中止，这些点的完整测试证据本轮未取得（编辑前独立探针只验证了 PromptLoader 模板加载与证据回填，未覆盖 `step_runs` 落库），**未验收**，留待 candidate-2 验证。
- **P2-02（文档/注释与工作区卫生）**：`data/_eval/` 下含 Lead/coder 历史探针文件、evaluator 本轮探针脚本/日志；根目录有测试生成的未跟踪 `tmp*` 目录；`.tmp_learn/probe_m0.py` 为 Lead 既有探针残留（不在交付物）；`.coverage` 在根目录出现。最终签收前应由 Lead/coder 统一清理并复核 `git status --porcelain`，evaluator 只清理自己的 `data/_eval` 临时物（`g1_gate.py`/`g1_independent.sqlite`/`probe_api_m1.py`/`probe_api_m1.log`/`probe_api_run` 等）与不删除他人物。
- **P2-03（测试输出未持久化）**：编辑前 11 failed 的完整输出只在终端中取得，未落盘为文件（M1_CONTRACT 电池被中止）；建议 candidate-2 的测试命令统一重定向保存原始 stdout/stderr 供报告引用与复现。
- **P2-04（测试资产评分的暂定观察）**：已读测试文件注释/断言结构显示测试覆盖意图较完整，但本轮存在 11 个失败断言、1 个依赖真实端口/超时的 unit 用例（可能触发“依赖网络/端口”一票否决项）、screen CLI 断言与金标样本不一致等；在修复前**不进行正式 ≥80 分评分**（若最终仍有网络依赖/失败测试，评分将不通过）。

## 6. 未验收清单（candidate-1 不签收）

以下项在 01:14:17 工作树并发修改后中止，或因 P0 红按停止规则未运行，**一律为 `未验收`**：

1. `pytest -m m1_contract` 全量结果（0 failed/0 error/P0 无 skip）
2. `pytest tests/test_redis_cache.py` 单独 9 条结果（真实/降级三态）
3. `-m unit` / `-m integration` / `-m e2e` 分 marker 计时（unit≤120s）
4. 全量 `pytest` 双跑（含 parser）两次均 0 failed 的记录
5. 覆盖率（`app/core`、`app/domain`、`app/services`、`app/engine`、`app/api`、`app/providers`，行≥80%、分支≥70%，排除项清单）
6. 变异测试（已执行 P0 变异体 100% 杀死、总≥70%）
7. 独立 `config_sync.py --db` 合法/幂等/非法权重 99 不写库、危险 YAML、快照冻结、seed/prompts 版本/hash 写入 `step_runs` 与报告
8. 独立探针：Provider 无 Key/401/429/超时/JSON 修复≤2、RAG 空库/仅 published/非法种子/面试鸭关闭、无网络演示、Window GBK/CRLF 端到端、`screen --json/human`（编辑前 CLI 测试失败）
9. 真实外部服务连通性（LLM/MinIO/Milvus/Redis；P1，容器在跑但本轮未验）
10. 文档对账 §10 与最终 `git status` 干净复核

## 7. 下一步建议（candidate-2 复评入口）

1. **先冻结工作区**：coder 将修复提交为新 commit（基于 d7f1ec7，不改 history、不 push/打 tag），修复清单：
   - P0-01 health 脱敏原因；P0-02 job status；P0-03 错误码统一；P0-04 MockProvider 请求历史 + 不弱化 PII/身份断言；P0-05/06 种子 source/job_family 统一；P0-07 frozen dataclass 回退修复；P0-08 screen CLI 断言/负例语义对齐；P0-09 MinIO 有界超时 + 测试隔离。
   - 提交前自跑全量 + m0/m1_contract + unit/integration/e2e，回传原始输出（不弱化断言、中文注释）。
2. **Lead 独立复跑并打新 tag**（如 `m1-candidate-2`），工作树 clean 后通知 evaluator。
3. **evaluator 完整复评**（另出 `docs/reviews/m1-review-002.md`）：
   - 重新执行 G-1 → 基线 → 全量双跑 → m0/m1_contract → redis_cache 单跑 → unit/integration/e2e 计时 → coverage（含 app/api、app/providers）→ 独立探针（API、PII/证据偏移、Provider、RAG 回退、window/GBK、config-sync、screen CLI）→ 变异测试 → 测试资产评分；**不以 candidate-1 失败结果替代新基线测试**；
   - 只信本轮实际输出，最终给候选结论 + 证据链 + 剩余风险，由 Lead/用户签收。

---

*本报告为 candidate-1 第一版，只写 `docs/reviews/m1-review-001.md`；未修改业务代码/测试/配置/其它文档。证据全部来自编辑前干净 d7f1ec7；01:14:17 后并发修改事件与中止命令见 §2/P0-10。*
