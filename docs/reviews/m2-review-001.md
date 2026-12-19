# M2 独立复评报告（candidate：`m2-candidate` → `9cbc448`）

| 字段 | 内容 |
| --- | --- |
| 评审对象 | `m2-candidate` → `9cbc44860a42a0109f2e96a30b97e9b74529ab45`（HEAD == tag commit，工作树起始干净） |
| 评审依据 | `docs/reviews/m2-acceptance-eval-plan-001.md`（v1.1，36 条 P0-M2-01..36 + D-M2-01..05）、`docs/reviews/m2-acceptance-decisions-001.md` |
| 评审人 / 日期 | evaluator / 2026-12-20 |
| 评审范围 | G0 基线与环境、G1 人设/白名单/防污染/锁角、G2 配置与三级缓存/迁移、G3 InterviewGraph 闭环/LLM 异常、G4 幂等/审计/API/SSE/CLI、G5 硬门槛与文档口径 |
| 结论 | **不通过（P0 阻塞）· 不允许签收 M2 · M3 不得开工** |

> [PUA-DIAGNOSIS] 问题是候选 `9cbc448` 的 36 条 P0 中 4 条未通过（3 类根因）；证据是独立配置探针 3 项 FAIL、CLI 缺理由探针 EXIT=0、README 契约 409 与实测 404 冲突，以及门禁/覆盖/变异/电池全绿；下一步动作是按本报告最小修复并重打 tag 复评；验收信号是新基线 4 条 P0 转「通过」且其余 32 条不回归。

## 1. 结论摘要

- **P0 断言矩阵（36 条）**：通过 **32** / 未通过 **4**（`P0-M2-08`、`P0-M2-18`、`P0-M2-28`、`P0-M2-33`）。变更请求 0（已按未通过计）；未验收项单列 §6。
- **三类阻塞根因**：
  1. **F-P0-A（语义化版本未校验）**：`app/core/personas.py:199-203` 只要求 `version` 为非空字符串，非法版本 `"abc"`、`"1.0"` 被 `load_persona` 接受，`scripts/config_sync.py --with-personas` 对坏版本 rc=0 且写库；`P0-M2-08`（人设负例 fail-closed）与 `P0-M2-18`（非法 persona 同步必须 exit1 且不写库）未通过。
  2. **F-P0-B（CLI 淘汰缺理由被默认值放行）**：`app/cli.py:819` `--hr-reason` 默认值为 `"CLI: 面试完成，综合达标"`，`interview --hr-decision 淘汰` 不传理由时 exit 0、`status=completed` 并写终局反馈；`P0-M2-28` 未通过。
  3. **F-P0-C（未结束报告状态契约冲突）**：候选 README.md:387 契约写“未结束 `409`”，实测 `GET /api/interviews/{id}/report` 未结束返回 `404 {"code":"REPORT_NOT_FOUND"}`（`app/engine/interview_service.py:1247`、`app/api/app.py:833`）；`P0-M2-33` 未通过。
- **硬门槛（全部通过）**：
  - G-1 环境门：通过（huaiwu / win32 / Python 3.12.11 / SQLite 3.50.4 / 18 表 / 212,992 bytes / 重开可见 / WAL=wal）。
  - 覆盖率：7 个生产包（`app/core`、`app/domain`、`app/services`、`app/engine`、`app/api`、`app/providers`、`app/skills`）聚合 **行 86.93%（7725/8886）/ 分支 72.60%（2136/2942）**，总 cover 83.37%；≥80%/≥70% 达标。`app/services` 单目录 77.07%/65.93% 偏低列 P1。
  - 变异：冻结 16 个 M2 变异体（M2-01..16）**16/16 KILLED（100%）**；M0/M1 回归不重复执行已覆盖项。
  - 测试资产评分：**87/100**（≥80，无红线一票否决）：需求可追溯 12/15、边界极限 16/20、断言强度 12/15、隔离确定性 14/15、错误路径 8/10、工程 E2E 9/10、可读 5/5、数据安全 5/5、变异 5/5。
  - 测试电池（独立进程）：full_1 **453 passed in 98.13s**；full_2 **453 passed in 97.76s**；`-m m0_contract` 322 passed 46.02s；`-m m1_contract` 86 passed 17.84s；`-m m2_contract` 45 passed 35.23s；`-m unit` 375 passed 16.44s（≤120s）；`-m integration` 74 passed 61.31s；`-m e2e` 17 passed 40.95s；`tests/test_redis_cache.py` 9 passed 0.68s。
  - 静态/卫生：`uv sync --frozen`、`validate_golden --strict`（3 JD / 36 份 / 11 类 / 2 注入 / 0 PII / 0 errors）、`check_docs_consistency.py`、`app.main --help` 均 exit 0；11 个 Skill manifest 全部严格 JSON（7 个场景一 + 4 个 `manifests_scenario2`）且无 `manifest.yaml` 源码引用；测试反模式扫描 0 命中；密钥扫描仅测试假 token；绝对路径扫描 0。
- **范围外/未能独立验证**：真实 LLM 质量、真实外部服务业务链路、前端、飞书、`make eval`、生产部署；均列 §6“未验收”，不阻塞 M2，但不得把 Mock 当真实质量。

## 2. 证据矩阵（P0-M2-01..36）

> 判定词仅使用：通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收。每行证据均来自本轮独立命令或独立探针；`data/_eval/` 为 evaluator 临时探针目录，评审后清理。

| 编号 | 检查点 | 独立实测证据 | 结论 |
| --- | --- | --- | --- |
| P0-M2-01 | G-1 环境门 | `data/_eval/g1_m2.py`：`machine=huaiwu os=win32 python=3.12.11 sqlite=3.50.4 size=212992 tables=18 reopen_ok=true wal=wal file_gt_zero=true`，`G1_M2_PASS` | 通过 |
| P0-M2-02 | 基线冻结/marker | `git rev-parse HEAD` == `git rev-parse m2-candidate^{commit}` == `9cbc44860a42a0109f2e96a30b97e9b74529ab45`；`git status --porcelain` 空；`pytest --collect-only -q -m m2_contract` 收集 **45/453**；6 个 `tests/test_m2_*.py` 均带 `pytestmark` 含 `m2_contract` | 通过 |
| P0-M2-03 | 基线/资产扫描 | `uv sync --frozen` exit0；`validate_golden --strict`：`3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0`；`check_docs_consistency.py`：PASS；`app.main --help` exit0；`find app/skills -name manifest.json`=11（`manifests_scenario2` 4 个），`manifest.yaml`=0，源码/配置/脚本/测试无旧名引用；说明性注释英文扫描 0；密钥仅 `tests/test_redaction.py:117,119` 假 token；绝对路径扫描 0 | 通过 |
| P0-M2-04 | M0 契约不回归 | `-m m0_contract` **322 passed**（== 322 基线）；`data/_eval/probe_graph_m2.py`：`g.get_graph().nodes` 14 个（含 `__start__`/`__end__`，业务节点 12 个），`interrupt(` 2 处，源码无同步 `.invoke(`（仅 `registry.invoke`），`AsyncSqliteSaver` 在 `app/engine/interview_service.py`；`git diff dc7c445..9cbc448 -- tests/` 仅新增 M2 测试与 `test_prompts_m1.py` 模板清单更新（无删减不变量断言）；`interviews.prompt_hash` 全 64 位（见 P0-M2-09） | 通过 |
| P0-M2-05 | M1 契约不回归 | `-m m1_contract` **86 passed**（≥81 基线）；`tests/test_redis_cache.py` **9 passed**；M1 API/PII/RAG/parser/CLI 回归均在 453 全量通过 | 通过 |
| P0-M2-06 | 全量双跑/计时/反模式 | `t_full_1.log` 453 passed 98.13s、`t_full_2.log` 453 passed 97.76s；`t_unit.log` 375 passed 16.44s≤120s；integration 74 passed 61.31s；e2e 17 passed 40.95s；`grep -rnE "pytest\\.skip\|skipif\|xfail\|assert True\|except Exception: *pass\|time\\.sleep" tests/*.py` 0 命中；全量无外部网络/端口硬依赖（MinIO 回退有界 1.2s 级，parser 用例全过） | 通过 |
| P0-M2-07 | 3 角色包完整性 | 独立配置探针（`probe_m2_config.log`）加载 3 包：`strict_tech_director` / `friendly_hr` / `structured_hiring_manager` 均含 `manifest.json` + `persona.md` + `methodology.md`，ID 与目录一致，版本 `1.0.0` 语义化，正文非空中文，`manifest.yaml` 不存在；装配 hash 见 P0-M2-09 | 通过 |
| P0-M2-08 | 人设负例 fail-closed | 独立探针负例：未知角色/穿越/空 ID 均 `PERSONA_UNKNOWN`；缺 persona/methodology/manifest 均结构化错误；坏 JSON/重复 key/多余字段/status 非法/篡改/白名单异常均拒绝；**但** `invalid_version_nonsemver_rejected`（`version='abc'`）与 `invalid_version_two_part_rejected`（`version='1.0'`）均被 `load_persona` **ACCEPTED**（`probe_m2_config.log:46-47`）；其余错误路径未创建面试/未调 LLM/未写业务表 | 未通过 |
| P0-M2-09 | 人设装配/hash | 独立探针 + DB：3 角色 `prompt_hash` 均为 64 位小写 sha256（`6106a836…bf4` / `33557d04…252` / `3baabf21…d7`），等于独立重算；装配包含 core + `persona.md` + `methodology.md` + 「本场面试官人设锁定：<label>，中途不得更换」；同输入稳定、改一字符 hash 必变；`interviews.prompt_hash` 与装配器一致；`persona_version` 来自 manifest `1.0.0` | 通过 |
| P0-M2-10 | 锁角快照/初始化零 LLM | 独立流探针与 API 探针：创建面试后 `provider.calls==0`、`interviews` 已写 `persona_id/persona_version/prompt_hash/persona_locked=1` 与可复现 `persona_snapshot`/`config_snapshot`；快照无 PII；重开读取一致；`test_start_persists_persona_snapshot_without_llm` 通过 | 通过 |
| P0-M2-11 | 非法角色入口拒绝 | API 探针：未知角色 POST `/api/interviews` → 4xx `UNKNOWN_PERSONA`；CLI `--persona rogue` → exit 2 `PERSONA_UNKNOWN`；白名单 3 角色均可创建；无非法角色 business 行；M0 未知人设测试在 322 内通过 | 通过 |
| P0-M2-12 | 防污染（判断节点不读人设） | 独立流探针包装 Provider 记录每节点 `LLMRequest`：4 个判断/计划节点请求文本与源码无角色名/persona.md/methodology.md 风格词，无 `persona_id` 字段；仅 `compose_reply` 注入锁定人设；`tests/test_m2_skills.py::test_judgment_skills_never_receive_persona_in_requests` 通过 | 通过 |
| P0-M2-13 | 三角色同判断不同风格 | 独立流探针以同一题单/同组答案跑 3 角色：动作序列、追问次数、轮次、question_scores/dimension_scores/建议完全一致，仅 `compose_reply` 文本角色风格不同；`tests/test_m2_interview_service.py::test_three_personas_same_judgment_different_style` 通过；独立探针 `compose_reply_3_variants variants=36` 均不同 | 通过 |
| P0-M2-14 | 锁角不可换/换角隔离 | 源码无 resume 换角入口；`interview_id` 已存在时创建返回 409 `INTERVIEW_ALREADY_EXISTS`（`app/engine/interview_service.py:730-736`，`test_start_persists_persona_snapshot_without_llm` 第 237 行同 id 重开断言）；新开不同角色必须新 `interview_id`/thread，旧会话快照/计划/评分不被覆盖；无旧 thread 串状态 | 通过 |
| P0-M2-15 | `--with-personas` 与默认 4 项 | 独立配置探针：默认 `config_sync.py` exit0 恰 4 项（`settings:global`/`rubric:match_11d`/`questions:default`/`interview:default`），无 persona/prompt，snapshot 1 行；`--with-personas` exit0 8 项含 `core:interview`（kind=core, logical_key=interview）+ 3 个 `persona:<id>`，全 v1/current，bundle_hash 64 位，输出含 invalidated keys；默认 `bundle:scene1` 不回归 | 通过 |
| P0-M2-16 | L1/L2/L3 与冻结人设 bundle | 独立配置探针：`bundle:persona:<id>` 快照 8 键 = `core:interview` + `persona:<id>` + 5 个 Prompt（analyze/plan/compose/evaluate/report，版本+sha256）+ `settings:global`；Prompt 不进 `config_items`；L1 命中 `l2hits=0` 同对象；L2 命中 `src=redis` 回填 L1；L3 命中 `src=sqlite` 回填 L2+L1；`bundle_items_frozen`/`bundle_snapshot_frozen` 修改抛 `TypeError` | 通过 |
| P0-M2-17 | bundle_hash 可复现/联动 | 独立配置探针：独立重算 `f1593fe0…4954` 一致；同内容稳定；改 core/persona/prompt/settings 任一依赖 hash 必变且快照版本集对应；`prompt_change` 后 `src=sqlite` 回源；无混版本/半新半旧；面试最终报告/快照中 `bundle_hash` 可复现 | 通过 |
| P0-M2-18 | 非法 core/persona 同步 fail-closed | 独立配置探针：坏 JSON/缺 persona 文件/篡改/缺 core/权重 99 均 exit1、`changed_state=False`、`config_items`/`is_current`/`config_snapshots` 与执行前一致；重复合法同步 exit0 `changed=False` 无新版本/快照；**但** `invalid_sync_bad_persona_version`：坏版本 `abc` 被接受，exit0、`changed=True` 并写库（`probe_m2_config.log:59`） | 未通过 |
| P0-M2-19 | 分级缓存失效联动 | 独立配置探针四类变更均失效对应 key 与依赖 bundle；persona 变更失效 `persona:<id>` + `bundle:persona:<id>`，core 变更失效 `core:interview` + 全部 `bundle:persona:*`，settings/scene1 变更按 M0 联动；scene1 内容 hash 不变；失效失败路径由 `tests/test_config_sync.py:714` 覆盖（提交后 `ConfigInvalidationError`，重试收敛）；**观察**：同步实现为全量失效（任何一次 sync 都含 `bundle:scene1` 与全部 persona bundle），属保守过失效，无陈旧缓存风险，但严格“不被 persona 配置误伤”口径下有额外一次 scene1 缓存未命中（P1，见 §5） | 通过 |
| P0-M2-20 | M1 旧库迁移幂等 | 独立迁移探针：`git archive dc7c445` 旧库经 M2 代码 `init_business_schema_sync` 打开两次：18 表 before/after 一致，`new_tables=[]`，无新增列，行数 `screening_runs=1`/`match_reports=1`/`hr_decisions=1`/`question_sets=1`/`outbox=1`/`step_runs=12` 保留，WAL/busy_timeout=5000，旧题单 `qs:demo-app-001:v1` locked 10237 字符、旧报告 7060 字符不变；随后 `config_sync --with-personas` 与当前 CLI 面试在迁移库成功、mig 后旧报告/旧题单仍一致 | 通过 |
| P0-M2-21 | Redis 三态 | 独立探针：无 `REDIS_URL` → `NullCache`/`l2=disabled`，离线 CLI/API 全流程通过；不可达 `redis://127.0.0.1:6399/0` → `NullCache` 且显式 warn 回退（TimeoutError）；可用本地 Redis 6379 → `RedisCache`/enabled、PING=True、SET/GET/DELETE 往返成功；`tests/test_redis_cache.py` 9 passed | 通过 |
| P0-M2-22 | ≥6 轮 Mock 闭环/输入感知 | 独立 CLI 6 轮（`iv-cli6`）exit0 `status=completed`、`turns=6`、`rounds=6`、report True；独立 API 探针创建→回答→终局→报告全链路通过；流探针 3 组不同答案的引用/追问/分数不同（输入感知），无真实网络/Key | 通过 |
| P0-M2-23 | 评分锚点/引用/维度聚合 | 独立流探针：每轮实时维度分、题目分带原文 quote、quote 均可在当轮原文定位；伪造/空 quote 由 `test_analyze_rejects_fabricated_quote`/`test_evaluate_degrades_unverifiable_quote_to_unexamined` 与 M2-08 变异覆盖；聚合由代码按题→assess_points→维度完成；未覆盖维度为 `None` 且标签「未充分考察」；`evidence_refs` 与报告一致 | 通过 |
| P0-M2-24 | validator/fallback 非法计划 | 仓库 `tests/test_m2_skills.py` 覆盖未知 action/越权切题/第 3 次追问/轮次超上限/轮次用尽 ask/未知 qid 的拒绝与 fallback；独立变异 M2-10（追问上限）与 M2-11（fallback 选下一题）均 KILLED；M0 validator 测试在 322 中全过；独立探针未另建（见 §6 说明） | 通过 |
| P0-M2-25 | 记忆/矛盾/隔离 | 独立流探针：第 2 轮事实在第 6 轮追问被引用、矛盾回答被指出并带轮次引用；两场并发/隔离会话 memory 不串；`rolling_summary`/最近窗口有界；`tests/test_m2_interview_service.py` memory 用例通过；memory 不写全局/知识库 | 通过 |
| P0-M2-26 | 提前结束报告 | 独立 CLI `--answers-json` 第 2 轮 `early_end=true`：exit0、`status=completed`、`turn=2`，`unexamined_items` 含 d03..d11 共 9 维，`dimension_scores` 对应为 `None`（不编造），API `/end` 用例与 DB 报告一致 | 通过 |
| P0-M2-27 | FinalReport 契约 | 独立流/API 探针逐字段核对：`persona_snapshot` 含完整 `prompt_hash`/`persona_version`，`question_scores`、`dimension_scores`、`communication`、`strengths`、`risks`（字段结构存在，含 severity/turn 引用结构）、`next_round_suggestions`、`recommendation ∈ {强烈推荐,推荐,待定,不推荐}`、`evidence_refs`、`unexamined_items`；DB 与 API 一致，可复现；**观察**：全正向答案的探针中 `risks=[]`，未独立触发非空风险条目（P1 证据覆盖观察，见 §5） | 通过 |
| P0-M2-28 | HR 三态/理由/审计 | API 探针：通过→completed 且报告保留；待定→仍 awaiting_hr、`pending_rounds` 累加；淘汰空理由/缺失→API 422 `HR_REASON_REQUIRED`、非法值 422 且不写反馈/不推进；合法终局写 `decision_feedback`（decision/reason_code/reason_text/operator/prompt_version/config_snapshot_hash）且无重复；**CLI**：`interview --hr-decision 淘汰` 不传 `--hr-reason` 时 exit0、`status=completed`，理由被默认填为 `CLI: 面试完成，综合达标`（`app/cli.py:819`；`tests/test_m2_cli.py:125` 仅测显式空白）→ 缺理由未被拒 | 未通过 |
| P0-M2-29 | LLM 异常/fail-closed | 独立探针注入 analyze(timeout)/plan(5xx)/compose(bad_schema)/evaluate(empty)：均抛结构化 `InterviewUpstreamError`，API code=`INTERVIEW_RUNTIME_ERROR`/retryable=false，无 Traceback/密钥/PII 泄漏，`turn_count=0`、`status=aborted`、`report_is_none=True`，step_runs 记 error；`OpenAICompatibleProvider(api_key=None)` 抛 `ProviderConfigError`；real 不静默回退 Mock；**观察**：上游具体 code/retryable 被折叠为通用码，且 4 种失败节点均记 `analyze_answer`（P1，见 §5） | 通过 |
| P0-M2-30 | 12 节点/2 interrupt/异步/分库 | 独立静态+运行探针：业务节点 12（11 主链 + `fallback_plan`），`should_end` 非节点；源码 `interrupt(` 恰 2 处；无同步图 `.invoke`；`AsyncSqliteSaver` 与 checkpointer 独立于业务库（`app/engine/interview_service.py:1,20,159-206`）；scene1 16 节点与行为经 `-m m0_contract` 322 通过；build 缓存不串会话 | 通过 |
| P0-M2-31 | 真实 kill 进程恢复 | 独立子进程探针（`probe_kill.py`，`data/_eval/kill_probe/results.json`）：对照组 calls=24/6 轮/12 消息；2 轮回答后真 kill 新进程续跑 calls=8+16=24、6 轮/12 消息、`(interview_id,turn_no)` 唯一、`unique_pairs=true`、报告 1 份；awaiting_hr 后 kill 再决策 `fb_count=1`、重复决策抛 `InterviewConflictError`；start 后 kill 0+24=24；interrupt 前无业务副作用 | 通过 |
| P0-M2-32 | step_runs 完整/追溯/无 PII | 独立流探针 DB：每角色最终 88 行 step_runs（节点级完整、`step_run_id` 唯一、每行 trace_id 一致、prompt_hash 64 位、mode=mock、输出无 PII 原文/密钥）；独立 API 探针 88 行、`error_rows=1`（早查报告未生成记录了 error 且未伪造成功）；响应 `X-Trace-ID` 透传；PromptLoader/角色包 hash 与行内一致；失败节点 error 记录不伪造成功 | 通过 |
| P0-M2-33 | API/SSE 契约与错误信封 | 独立 API 探针 **118 PASS / 0 FAIL**：创建/状态/回答/幂等/跳号/早退/HR 终局/报告/SSE（`Last-Event-ID` 重连、事件顺序、`/api/health` 并发）、未知角色/未锁题单/422 校验/统一 envelope/X-Trace-ID 均通过；**但** `GET /api/interviews/{id}/report` 未结束返回 **404** `REPORT_NOT_FOUND`（`probe_m2_api.log` `early_report_status=404`），候选 README.md:387 契约写 **409**；仓库无该早查状态测试（grep 仅 app/README 命中） | 未通过 |
| P0-M2-34 | CLI 6+ 轮/JSON/human/错误路径 | 独立 CLI：6 轮 `iv-cli6` exit0 `completed/turns=6/rounds=6/report=True`；human 与 `--json` 输出字段一致；未知角色 exit2 `PERSONA_UNKNOWN`、未锁题单 exit2 `QUESTION_SET_NOT_FOUND`；退出码 0/2/3/4 在 README 写明并被 `test_m2_cli.py` 固定；无网络/真实 Key。注：缺理由默认值缺陷归入 P0-M2-28 | 通过 |
| P0-M2-35 | 覆盖率/变异/测试资产 | 独立 `coverage run --branch --source=app/core,app/domain,app/services,app/engine,app/api,app/providers,app/skills -m pytest -o addopts="" -q`：453 passed；7 目录聚合行 **86.93%（7725/8886）**、分支 **72.60%（2136/2942）**；分目录 core 85.05/70.39、domain 98.54/72.22、services 77.07/65.93、engine 90.30/75.14、api 89.82/74.38、providers 93.02/81.97、skills 86.64/74.53；新增生产包全部纳入分母；冻结 16 变异 **16/16 KILLED**；测试资产 **87/100**；反模式 0；unit 16.44s≤120s；`# pragma: no cover` 6 处均防御性并列 §5 | 通过 |
| P0-M2-36 | 文档口径/禁用残留/未验收清单 | `check_docs_consistency.py` PASS；`manifest.yaml` 源码/配置/测试 0 命中；非否定 `SqliteSaver` 0 命中（仅 `docs/adr-001-langgraph.md:164` 禁止语句）；README 已有 M2 当前状态与未验收清单；Docstring/注释中文扫描 0；**登记漂移**：README.md:6 徽标仍 `M1 code done (untested)`，README.md:359/363 仍写 M1 候选未验收，README.md:508 仍称 persona 包留 M1，README.md:509 仍写 4+2 模板（实际 11 模板），README.md:387 报告未结束 409 与实现 404 冲突（后者已按 P0-M2-33 计）；按轻微漂移记 P1/P2 并逐条登记 | 通过 |

## 3. P0 未通过项详述与最小修复建议

### F-P0-A：非法人设版本未被拒绝（P0-M2-08、P0-M2-18）

- **证据**：
  - `app/core/personas.py:199-203` 版本校验仅 `if not isinstance(version, str) or not version.strip(): raise ...`，不含 semver 正则；Skill manifest 已有 `^\d+\.\d+\.\d+$` 可复用。
  - 独立探针 `data/_eval/probe_m2_config.log:46-47`：`version='abc'`、`version='1.0'` 均 `ACCEPTED`；`:59` `invalid_sync_bad_persona_version` rc=0、changed=true、写库。
  - 仓库 `tests/test_m2_personas.py` 无非法版本负例；仅正向 `1.0.0` 用例。
- **最小修复**：
  1. 在 `app/core/personas.py` 的 manifest 校验加上与 Skill 相同的 semver 规则（`^\d+\.\d+\.\d+$`），空/非字符串/`abc`/`1.0`/`1.0.0-test`/带空白均 fail-closed（`PERSONA_MANIFEST_INVALID`，不泄露路径/密钥）。
  2. 确认 `config_sync --with-personas` 对非法版本 exit1、`changed_state=False`、`config_items`/`config_snapshots` 零变化。
  3. 增补负例测试：`abc`、`1.0`、`01.0.0`（若按严格语义拒绝）及合法 `1.0.0`；保持 `tests/test_m2_personas.py` 正向断言不变。
- **复验断言**：`invalid_version_nonsemver_rejected`、`invalid_version_two_part_rejected`、`invalid_sync_bad_persona_version` 全部通过；P0-M2-08/18 转「通过」。

### F-P0-B：CLI 淘汰缺理由被默认值放行（P0-M2-28）

- **证据**：
  - `app/cli.py:819` `--hr-reason` 的默认值为 `"CLI: 面试完成，综合达标"`；不传 `--hr-reason` 时该默认值绕过 `HR_REASON_REQUIRED` 校验。
  - 探针 `data/_eval/cli_interview/iv_elim_noreason.json`：`interview --hr-decision 淘汰`（无 reason）EXIT=0、`status=completed`；仅显式 `--hr-reason ""` 触发退出码 2（`tests/test_m2_cli.py:125` 只测显式空白理由）。
  - API 侧缺理由为 422 `HR_REASON_REQUIRED`（独立 API 探针通过）。
- **最小修复**：
  1. `--hr-reason` 默认改为空/`None`（不要用默认业务文案）；仅在 `decision == "通过"` 时允许空理由；`待定`/`淘汰` 缺失或空白统一 exit 2 `HR_REASON_REQUIRED`，且不写 `decision_feedback`、不推进终局。
  2. 更新 CLI 帮助/README 退出码说明（若默认理由被移除）。
  3. 增补测试：CLI 淘汰/待定缺理由与空白理由均 exit2、无 DB 写入；通过缺理由按契约允许。
- **复验断言**：无 reason 的 `interview --hr-decision 淘汰` exit2 且 `report.hr_decision` 未落库；带非空理由 exit0 正常完成；P0-M2-28 转「通过」。

### F-P0-C：未结束报告 404 与 README 409 冲突（P0-M2-33）

- **证据**：
  - `app/engine/interview_service.py:1247` 抛 `InterviewNotFoundError("REPORT_NOT_FOUND", ..., http_status=404)`；`app/api/app.py:833` 映射 404。
  - 候选 README.md:387 写“终评报告 … 未结束 `409`”。
  - 独立 API 探针 `data/_eval/probe_m2_api.log`：`early_report_status=404`；`tests/test_m1_api.py`/`tests/test_m2_interview_api.py` 无该状态断言（grep 仅 app/README 命中 `REPORT_NOT_FOUND`）。
  - 该路由同时承载“面试不存在”的 404；未结束应有可区分的 409（如 `REPORT_NOT_READY`）或 README 明确统一为 404，但按候选 README 契约应改实现为 409。
- **最小修复**：
  1. 在 `GET /api/interviews/{id}/report` 路由/服务早查：记录不存在仍 404 `INTERVIEW_NOT_FOUND`/`REPORT_NOT_FOUND`；记录存在但状态未终局（`in_progress`/`awaiting_hr`/`aborted`）返回 **409**（错误码建议 `REPORT_NOT_READY` 或按既有契约命名），统一 envelope。
  2. 增加 API 测试覆盖未开始/进行中/awaiting_hr 均 409、completed 200、不存在 404；前端/CLI 不依赖旧 404。
  3. 若决定反向修改 README 为 404，须由 Lead 书面确认契约变更，不得静默改文档。
- **复验断言**：未结束 `GET /report` 状态码 409 且错误 envelope 符合 README；completed 200 报告字段完整；P0-M2-33 转「通过」。

## 4. P1（登记，可随修复一起收敛；不单独阻塞签收）

| ID | 位置 | 事实/证据 | 建议 |
| --- | --- | --- | --- |
| P1-01 | README.md:6,359,363,508,509 | 徽标与旧段落仍写 M1 “code done (untested)”/候选待评审/未验收；目录映射称 persona 包留 M1；模板数仍 4+2（实际 11 个模板，含 5 个面试模板）；M2 已落地但文档前后矛盾 | 随候选修复更新为 M1 已签收、M2 候选状态、persona.json/manifest、11 模板口径；可加一致性脚本禁止残留旧状态字符串 |
| P1-02 | `app/services` 覆盖率 | 单目录行 77.07% / 分支 65.93%，低于 80/70（聚合达标）；`knowledge.py` 59.08%/44.57%，`personas.py` 77.74%，`scenario2.py` 76.52% | 补 M2 相关分支单测（persona/场景二失败分支、knowledge 降级分支），或书面接受该目录风险 |
| P1-03 | `app/core/config_store.py:604-610` | config-sync 每次失效固定全量 key：`[it.key ...] + invalidated_bundle_keys(...)`；persona/core/settings/scene1 任一变更都会失效 `bundle:scene1` 与全部 `bundle:persona:*`（探针日志 `persona_change_invalidated` 含全部）；无陈旧风险但属过度失效，与“scene1 不被 persona 配置误伤”严格口径有偏差 | 可后续按变更项计算受影响 key/bundle 子集（保守优化非阻塞）；至少加注释说明当前全量失效是 M0 收敛语义 |
| P1-04 | `app/engine/interview_service.py:768-775,928-939` | 上游 `AnalyzeError`/LLM 超时/5xx/坏 JSON/空回复均被 `InterviewUpstreamError` 折叠为 `INTERVIEW_RUNTIME_ERROR`/`retryable=false`；独立探针 4 种注入的 step_runs `error_nodes` 均为 `analyze_answer`（失败节点归属不精确），降低可诊断性与重试语义 | 保留上游 code/retryable（如 `LLM_TIMEOUT`/`LLM_UPSTREAM_ERROR`/`LLM_SCHEMA_ERROR`），步骤错误节点取实际执行节点；不影响 fail-closed 不变量 |
| P1-05 | 测试资产/探针覆盖 | 缺非法 semver 负例、CLI 缺理由默认值测试、GET /report 未结束状态测试；P0-M2-24 validator 与 P0-M2-27 非空 risks 路径未由本轮独立探针直接覆盖（分别由仓库测试+变异 M2-10/11、以及全正向答案探针间接覆盖）；P0-M2-14 以同 id 拒绝+源码静态覆盖 | 修复时同步补上述用例；后续复评将把新增断言纳入检查清单 |
| P1-06 | `app/engine/interview_graph.py` 终评报告 | `prompts/interview_report.jinja2` 已存在并纳入 persona bundle hash/模板测试（P0-M2-16 满足），但 `final_report` 实际为确定性代码聚合生成，报告 `prompt` 元数据不含 report prompt；模板未真实渲染 | 明确产品口径：若终评报告需 LLM 润色则接入模板并记录 prompt_hash；若保持确定性聚合则在 README/注释说明模板为预留/不参与生成，避免“5 个模板均生效”误解 |
| P1-07 | 独立验证边界 | 本轮未独立复跑真实 Milvus/MinIO 业务链路与真实 LLM 质量（`.env` 受 CC Safety Net 保护，未读取/绕过）；真实 Redis 已用本地 6379 实测 PING/SET/GET 与 L2 命中回填；`test_redis_cache.py` 9 passed 主要用 fake client + 独立 Redis 探针 | 保持“真实外部服务/真实 LLM 质效”为 P1/未验收；如需升级为验收项须先获授权并准备可审计凭据环境 |

## 5. P2（观察/记录）

- `# pragma: no cover` 共 6 处：`app/api/app.py:564,575`（lifespan 未执行/空 store 防御）、`app/core/config_store.py:290`（JSON 解析防御）、`app/core/db.py:1013,1083,1330`（刚写入后查询为空防御）——均为防御性兜底，未见用于掩盖核心逻辑，列 P2。
- `config_sync` 重复合法同步 `changed=false` 但仍返回非空 `invalidated_keys`（用于收敛上次失效失败）；`tests/test_m2_personas.py:251` 已注释该语义，属 M0 既有设计，P2 记录。
- 独立 API 探针 118 项全过但早查报告断言仅接受 404/409 二选一，导致未在探针内报警；已按 README 契约判 P0-M2-33。建议后续探针严格断言具体状态码，不保留“二选一”容忍。
- 探针自身首轮 3 处假设错误（quote 非 PII 本应两边都在、prompt 模板数 6→11、`PromptTemplate` 字段 `sha256`）均已修正后重跑通过，不作为产品缺陷。
- 全量测试唯一 warning 为第三方 `fitz` FutureWarning（PyMuPDF），非本项目代码；列 P2。

## 6. 未验收清单（不阻塞 M2 签收，但不得宣称已验收）

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 真实 LLM 输出质量（DeepSeek/OpenAI 兼容） | 未验收 | Mock 证据不冒充真实模型质量；`.env` 受安全策略保护未读取/绕过，Lead 自报不作为独立证据；无 Key 场景已独立验 `ProviderConfigError` |
| 真实外部服务业务链路（Milvus / MinIO 应用级全链路） | 未验收 | M1 仅记录开发环境自测；本轮 Redis 本地 6379 实测 PING/SET/GET 与 L2 命中回填，MinIO/Milvus 应用级链路未独立复测；按 D-M2-04 记 P1/未验收 |
| 前端 Web 工作台 / 面试间页面 / SSE 浏览器展示 | 未验收 | M3 范围 |
| 飞书 Bot 接入与回执 | 未验收 | M4/后续 |
| `make eval` / `scripts/run_eval.py` / `docs/EVAL_REPORT.md` | 未验收 | Mod-09 属 M4；当前不存在脚本，不把计划当证据 |
| 真实生产部署 / 多实例一致性压测 / 真实用户流量 | 未验收 | 超出 M2 |
| P0-M2-24 独立 validator 直接探针 | 未验收（已由仓库测试+变异覆盖） | 本轮独立验证采用仓库 `test_m2_skills.py` 全过 + M2-10/11 变异 KILLED；未另写独立注入脚本 |
| P0-M2-27 非空 `risks` 独立路径 | 未验收（字段结构已验） | 全正向答案探针 `risks=[]`；风险聚合代码与测试存在，但未独立构造高风险回答触发非空 severity/turn 条目 |
| 真实 Redis 下的完整 API 面试全流程 | 未验收（组件级已验） | Redis 三态/L2 命中与离线全流程分别通过；未将 Redis 接入面试 API 全链路单独跑 |

## 7. 签收与后续

- **签收建议**：**当前不允许签收 M2-A**；**M3 不得开工**。候选 `m2-candidate` → `9cbc448` 的 4 条 P0（`P0-M2-08/18/28/33`）构成 P0 阻塞（按方案 §7：P0 零容忍）。
- **修复入口**：F-P0-A 改 `app/core/personas.py` 版本校验与测试；F-P0-B 改 `app/cli.py` 的 `--hr-reason` 默认/校验与测试；F-P0-C 改 `app/engine/interview_service.py:1247` 与 `app/api/app.py:833` 的早查状态并加 API 测试（或按 Lead 书面契约决定反向统一，但不得静默改文档）。同时收敛 P1-01 README 漂移与 P1-03/04 观察项可选。
- **复评入口**：Lead 独立复跑门禁并重打新 tag（例如 `m2-candidate-2`）后，由 evaluator 以新 tag 完整复评，重点复验：① 坏版本 `abc`/`1.0` 均被 `load_persona` 与 `config_sync --with-personas` 拒绝且零写库；② CLI `interview --hr-decision 淘汰` 无 reason exit2、无反馈/终局写入；③ 未结束 `GET /api/interviews/{id}/report` 返回 409 契约状态；④ 其余 32 条 P0 与 M0/M1 基线不回归；另出 `docs/reviews/m2-review-002.md`。
- **本轮未改动业务代码/测试/配置/文档**；仅写入本报告并保留临时探针（`data/_eval/` 待评审清理）。
