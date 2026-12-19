# M0-A 独立验收评审 · m0-review-001

> [PUA-DIAGNOSIS] 事实与来源：候选版本为 git `90250a1`（工作树干净），依据 `docs/reviews/m0-acceptance-eval-plan-001.md` v1.1 的 35 条 P0 与 §6.2 全局硬门槛、`docs/reviews/m0-lead-decisions-001.md`（D-M0-01..12、A-05/A-06）、`docs/reviews/m0-interface-reconciliation-001.md` 及 README/MODULE/ADR 真源；本报告全部结论来自 evaluator 独立读码、独立命令/跨进程探针、独立覆盖率与临时副本变异，不采信 coder/Lead 自报。 → 下一步：先给出「不通过（P0 阻塞）」的候选结论与逐条证据，再列 M0 签收前最小修复清单。 → 验收信号：35 条 P0 每条有 file:line 与原始输出/测试名；不通过项带最小复现命令；未运行项一律标「未验收」。

- 评审人：evaluator（蓝军；华为味，证据化交付）
- 评审对象：`git 90250a1`「M0-A candidate: LangGraph Scene1/Interview contract, 17-table schema, config cache, skill manifests, golden set, CLI demo (278 tests)」
- 评审日期：2026-12-19
- 环境：Windows 11 / Git Bash；`D:\PythonProject\AI_ meeting`（含空格路径）；`.venv\Scripts\python.exe` Python 3.12.11；无 LLM API Key、无 Docker、无 Redis。
- 写入边界：本轮只新增 `docs/reviews/m0-review-001.md`；未改业务代码、测试/评分资产、配置或方案文档。独立探针与临时库在忽略目录 `data/_eval`、`.tmp_eval` 中生成并在报告落盘前删除；`git status --porcelain` 最终为空。
- 结论性质：**候选判断**；最终签收由 Lead/用户确认。本报告不构成"已验收/可上线"声明。

---

## 1. 结论摘要

**综合结论：不通过（P0 阻塞，不可签收 M0-A，M1 依赖项不得开工）。**

候选实现的基础工程质量不差：G0 骨架/依赖、G1 领域契约与 SQLite schema、G2 配置缓存核心、G5 Mock/CLI/Windows、G6 金标全量、G9 卫生大部分经独立实测成立；但 **G3 图契约 / HR 门语义** 与 **G4 注册表校验** 存在 P0 级契约违背，且 §6.2 全局硬门槛（覆盖率分支、P0 变异 100%、测试质量≥80）未达标。按 `m0-acceptance-eval-plan-001.md §8`，任一 P0 失败/未验证即「不通过」。

### 1.1 35 条 P0 汇总

| 结论 | 数量 | ID |
| --- | --- | --- |
| 通过 | 30 | P0-G0-1/2/3；G1-1..5；G2-1..5；G3-2、G3-5；G4-2；G5-1..6；G6-1..5；G9-1、G9-2、G9-4 |
| 未通过 | 4 | **P0-G3-1、P0-G3-3、P0-G3-4、P0-G4-1** |
| 变更请求 | 1 | P0-G9-3（README 实测回填/契约描述过期） |
| 非阻塞发现 | 0 | — |
| 未验收 | 0 | 35 条 P0 范围内均已有独立实测；范围外见 §5 |

### 1.2 §6.2 全局硬门槛

| 门槛 | 结论 | 实测摘要 |
| --- | --- | --- |
| 35 条 P0 全通过 | 未通过 | 30 通过 / 4 未通过 / 1 变更请求 |
| pytest 双跑零失败 | 通过 | `278 passed in 40.55s`；`-m m0_contract` `278 passed in 39.55s` |
| unit ≤120s；integration/e2e 单独计时 | 通过 | unit 245 passed / 9.15s（real 10.87s）；integration 35 passed / 31.97s（real 33.54s）；e2e 11 passed / 17.61s（real 19.14s） |
| 覆盖率硬门槛（A-06：app/core+domain+services+engine 行≥80%、分支≥70%） | **未通过** | 行 2397/2742 = **87.42%**；分支 694/994 = **69.82% < 70%**（差 0.18pp）；`app/core` 分支 271/416 = **65.14%** |
| 测试资产评分 ≥80/100 且无一票否决 | **未通过** | 独立评分 **79/100**（依据见 §4.6；未发现一票否决项） |
| P0 变异体 100% 杀死、总 ≥70% | **未通过** | 16 执行 / 14 杀死 = 87.5% 总达标；P0 存活 **MUT-14**（真实测试缺口）、MUT-12（等价冗余守卫，可凭证据豁免但仍需登记）；P0 100% 未达 |
| G6 `validate_golden.py --strict` | 通过 | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` |
| 无网络依赖 / 演示 exit 0 | 通过 | 无 Key 下 `demo --use-golden-sample` exit 0；以无效代理环境变量复跑仍 exit 0；Mock 路径无网络调用 |
| 仓库卫生 | 通过 | 清理 evaluator 临时物后 `git status --porcelain` 为空；无 `.tmp_learn`；app/tests 无本机绝对路径；无密钥/数据被跟踪 |

### 1.3 Top 风险（阻塞签收）

1. **P0-G3-4 未通过**：Scene1 驳回语义仍是「同 run_version/同 thread + `rerun_count=1`」而非「新 `screen:{application_id}:v{run_version}` + `parent_run_id`、旧报告只读」；实际 15 节点且缺失/改名的 6 个契约节点；证据修复实跑 **2 次** 而契约/配置是 **≤1 次**；测试还把错误语义固化成断言。
2. **P0-G3-3 未通过**：非法 HR resume 被写成终态 `error`，之后正确 resume 直接抛 `RuntimeError: 线程 ... 当前不处于可恢复的中断点`，不满足「非法值明确拒绝且可再次正确 resume」。
3. **P0-G3-1 未通过**：`ScreeningState` 缺 `thread_id` / `parent_run_id` 等冻结字段（`InterviewState` 齐全），AsyncSqliteSaver 独立库/WAL/busy_timeout 正确。
4. **P0-G4-1 未通过**：重复 skill name / 非法版本号无测试覆盖（MUT-14 存活），且 `SkillManifest.version` 仅 `min_length=1`、`SkillRegistry.register` 不做 version 校验。
5. **全局门槛失败**：核心模块分支覆盖率 69.82%<70%（`app/core` 65.14%）、P0 变异 100% 未达、测试资产评分 79<80。

---

## 2. 35 条 P0 逐条证据矩阵

> 结论词仅取：`通过` / `未通过` / `变更请求` / `非阻塞发现` / `未验收`。证据中测试名均在本机 `.venv/Scripts/python.exe -m pytest -o addopts="" -q`（278 passed）中实际执行通过；命令原始输出摘要见 §4。

| ID | 结论 | 证据（产物与位置 / 验证方式 / 实际观察） |
| --- | --- | --- |
| P0-G0-1 | 通过 | `git 90250a1`；`.venv/Scripts/python.exe --version` → `Python 3.12.11`；`.python-version` = `3.12`；`pyproject.toml:9` `requires-python = ">=3.12"`；`tests/test_m0_contract.py::test_python_version_312_and_config_consistent` 通过。注：`>=3.12` 语义上允许 3.14，建议后续收紧为 `<3.13`（P2）。 |
| P0-G0-2 | 通过 | `pyproject.toml:21-23` 声明 `langgraph`/`langgraph-checkpoint-sqlite`/`aiosqlite`，`pydantic`/`pytest`/`fastapi` 等；`uv.lock` 存在；独立 `uv sync --frozen` → `Audited 70 packages in 3ms`，exit 0；`test_m0_contract.py::test_uv_lock_and_dependencies_declared` 通过。 |
| P0-G0-3 | 通过 | 根目录实际存在 `app/{core,engine,skills,providers,domain,services}`、`config/`、`scripts/`、`tests/`、`.env.example`、`Makefile`、`pyproject.toml`、`uv.lock`；`python -m app.main --help` exit 0 无 traceback；`.gitignore` 覆盖 `.env`/`data/`/`.venv/`/`__pycache__`/`.pytest_cache/`/`.tmp_learn/`；`README.md:461-473` 给出 `app/agent`、`app/db`、`prompts` 的 M0 等效映射；`test_skeleton_dirs_and_readme_equivalence` 通过。 |
| P0-G1-1 | 通过 | `app/domain/models.py` / `enums.py`：`JobSpec`、`ResumeProfile`、`MatchReport`、`QuestionSet`、`TurnPlan`、`FinalReport`、`EvidenceSpan`、`HRDecisionRecord` 为 Pydantic v2；学历枚举含 `high_school/associate/bachelor/master/phd/unknown`；`test_m0_contract.py::test_core_domain_models_are_pydantic_v2` 通过。 |
| P0-G1-2 | 通过 | `config/rubrics/match_11d.yaml` 11 维权重合计 100（Decimal/整数口径），阈值 75/60/45（7.5/6.0/4.5）标注 v0.1 默认待校准；`test_m0_contract.py::test_rubric_weights_exact_100_and_thresholds` 及 config 边界测试通过。 |
| P0-G1-3 | 通过 | `app/domain/models.py` `EvidenceSpan` 不可变，字段 `evidence_id/doc_id/field/quote/char_start/char_end/sha256`；半开区间 `[start,end)` 文档化；`test_evidence_span_half_open_documented_and_bounded` 及边界参数化通过。 |
| P0-G1-4 | 通过 | 独立建库探针（`.venv/Scripts/python.exe` 调 `init_business_schema_sync`）得到 18 张表：17 张冻结业务表全部在（`documents/jobs/candidates/evidence_spans/match_reports/hr_decisions/question_sets/questions/interviews/interview_messages/interview_reports/decision_feedback/step_runs/config_items/config_snapshots/outbox/question_stats`）+ 额外 `screening_runs`；唯一部分索引 `ux_config_items_current` 存在；`tests/test_db_schema.py` 14 用例通过（含 `test_all_17_tables_present_and_pragmas_effective`、`test_config_items_partial_unique_index_and_negative_cases`、`test_foreign_keys_enforced_cascade_and_set_null`）。注：`screening_runs` 属契约清单外附加表，无违禁，但应在数据模型文档登记（P2）。 |
| P0-G1-5 | 通过 | `tests/test_db_schema.py::test_init_is_idempotent_preserves_existing_data`、`test_init_upgrades_legacy_schema_without_dropping_data`、`test_conflicting_transaction_rolls_back_cleanly` 全通过；空库初始化/重复初始化/冲突回滚有实测。 |
| P0-G2-1 | 通过 | 独立 `config_sync.py --db <tmp>` 首次输出 4 项 `inserted v0->v1`、`exit=0`；二次运行 `unchanged v1`、`audit_snapshot_id=（无变更，无新审计行）`、`exit=0`；非法权重 99 时 `CONFIG SYNC FAILED: ConfigError: 11 维权重合计必须为 100，当前为 99`、`exit=1` 且 `config_items` 保持 4 行/版本 1。`tests/test_config_sync.py` 27 用例全通过（含 `test_sync_first_second_change_versions_and_current_rows`、`test_invalid_config_does_not_write_or_switch_current`、`test_cli_config_sync_lifecycle_subprocess`）。 |
| P0-G2-2 | 通过 | `tests/test_config_sync.py::test_l1_hit_skips_l3_and_returns_same_frozen_object`、`test_l3_hit_backfills_l1_and_l2_then_l2_hit_backfills_l1`、`test_snapshot_bundle_and_object_immutable_serializable_stable_hash` 通过；`app/core/runtime_cache.py` 有 L1 spy/source 与冻结快照断言。注：M0 范围 L2 Redis 不接真实，真实 L2 集成按裁决留 M1。 |
| P0-G2-3 | 通过 | `tests/test_config_sync.py::test_invalidation_clears_l1_and_old_snapshot_survives`、`test_invalidation_failure_after_db_commit_then_retry_converges` 通过；独立 config_sync 输出 `invalidated_keys=settings:global,rubric:match_11d,questions:default,interview:default,bundle:scene1`。 |
| P0-G2-4 | 通过 | 独立 config_sync 与 pytest 启动日志均显式 `l2_status=disabled` / `l2=disabled (NullCache: REDIS_URL 未配置或未启用)`；`test_config_sync.py::test_nullcache_disabled_and_logged`、`test_config_not_found_and_whitelist_and_key_validation`、`test_config_missing_required_file_is_fail_closed` 通过；非法配置不落库、版本不变。 |
| P0-G2-5 | 通过 | `tests/test_config_sync.py::test_settings_secret_field_rejected_without_echoing_value`、`test_settings_nested_secret_rejected` 通过；`tests/test_redaction.py` 9 用例通过；独立 tracked 秘密扫描仅命中 `tests/test_redaction.py:117` 的显式假 token 测试数据，无真实 `sk-`/AKIA/私钥/飞书 secret；配置快照/日志无密钥实测（测试覆盖）。 |
| P0-G3-1 | **未通过** | 两图可 import/compile：`tests/test_graph.py`、`tests/test_interview_graph.py` 全过；`app/engine/service.py:15,105` 使用 `AsyncSqliteSaver`，独立 `checkpoints.sqlite` 与 `recruit.sqlite` 分库、WAL + busy_timeout（`app/core/db.py:375-383`、`app/engine/service.py:102-105`）均核对通过；但 `app/engine/state.py:7-62` 的 `ScreeningState` **缺 `thread_id`、`parent_run_id`、`persona_id`、`phase`、`next_action`**（仅 `InterviewState` 在 `app/engine/interview_state.py:19-80` 齐全）。冻结契约要求 state schema 含这些字段 → 部分未满足。 |
| P0-G3-2 | 通过 | `tests/test_graph.py::test_cross_process_kill_then_resume_no_duplicate_llm_or_notification`（真实 3 次 python 子进程，`tmp_path` 独立业务+checkpoint 库）：进程 1 到 `hr_gate` 后硬退出，业务表计数全 0；进程 2 同 `thread_id` resume 完成且只调 `draft_questions` 1 次、outbox 仅 1 次；进程 3 再 resume 抛错、无重复 LLM/通知。`tests/test_interview_graph.py::test_sqlite_checkpointer_persists_and_resumes`、`test_two_threads_isolated` 通过。注：并发交错压力未做（按 P1 改进）。 |
| P0-G3-3 | **未通过** | 零副作用/outbox 幂等/跨进程恢复条款通过（见 P0-G3-2 证据）；但独立探针实测：`resume({"decision":"直接通过吧","reason":"x"})` 后 `status=error interrupted=False`（`tests/test_graph.py:201-215` 只断言 error、hr_decisions=[]）；**随后再次正确 resume 抛 `RuntimeError: 线程 screen:app-hr:v1 当前不处于可恢复的中断点（可能已完成）`**（探针 `[HR-invalid-retry]`）。InterviewGraph `await_answer` 对空/非法回答可重新 interrupt 并恢复（`test_empty_answer_resume_reinterrupts_then_recovers` 通过），但 Scene1 `hr_gate` 不满足「非法值明确拒绝且可再次正确 resume」。 |
| P0-G3-4 | **未通过** | 对照 `m0-acceptance-eval-plan-001.md:120` 五子项：① 行为上本科<门槛→`rejected_hard_gate`（独立探针仅 `extract_profile` 调用、无 LLM 评分）、缺学历→`needs_manual_education`（`test_hard_gate_missing_degree_needs_manual` 通过），但 `hard_filter` 只有 2 条条件边（→`match_draft` / →`finalize_terminal`），无 `rejected_hard_gate`/`needs_manual_education` 分支节点；② **未通过**：实际 `graph.get_graph()` 为 **15 节点**：`ingest_parse, extract_profile, hard_filter, match_draft, evidence_verify, repair_evidence, aggregate_score, blue_team_review, reflection_check, hr_gate, question_gen, question_validate, persist_lock, persist_unqualified, finalize_terminal`；契约要求 **12 主+4 辅助=16** 且辅助/分支含 `repair_evidence`、`question_supplement`、`rejected_hard_gate`、`needs_manual_education`，实际缺 `rejected_hard_gate`、`needs_manual_education`、`question_supplement`、`persist_and_notify`、`blue_team_reflect`、`lock_question_set`（独立探针 `[graph-scene1]`/`[graph-contract-names]`）；③ **未通过（驳回）**：独立探针 `[HR-reject]`：`thread_id=screen:app-rej:v1`（同 v1）、`run_version=1`、`rerun_count=1`、`screening_runs` 无 `parent_run_id`/`active_run_version`、`hr_decisions` 无 `parent_run_id`、`match_reports_rows=1`；`app/engine/service.py` 不递增版本/不建新 thread，`tests/test_graph.py:224-253` 反而断言 `rerun_count=1`、`get_run(...,1)`、旧报告同版本；`hold` 循环 interrupt 通过（`test_hold_loop_then_eliminate`）；④ **未通过（修复上限/图形态）**：证据修复独立探针与测试均为 `repair_evidence: 2`（`tests/test_graph.py:283/296/333` 断言 `==2`），但契约/README/MODULE 规定「×1」，`config/rubrics/match_11d.yaml:145` `repair_attempts: 1`，`app/engine/graph.py:73` 硬编码 `REPAIR_ATTEMPTS_MAX = 2` 未读配置；蓝军复评功能上 ≤1 次成立（`test_reflection_triggers_re_eval_once_then_flags_unresolved`: `match_scores==2`、`blue_team_review==2`）但形态是 `blue_team_review→reflection_check→match_draft/aggregate_score` 而非契约 `blue_team_reflect` 自环；补题≤2 轮/unqualified 与校验覆盖 100% 锁版行为测试通过（`test_question_validation_fixed_by_one_supplement_round`、`test_question_validation_unqualified_after_two_supplement_rounds`）。 |
| P0-G3-5 | 通过 | 独立探针 `[graph-interview]`：node_count=12、节点名与冻结清单完全一致（`expected_names_match=True`）；`tests/test_interview_graph.py::test_graph_contract_nodes_edges` 断言 `len(nodes)==12`、`should_end` 不是节点、4 组条件边与全部静态边；`test_two_interrupt_sites_present` 仅 `await_answer`/`hr_decide` 调 `interrupt()`；`thread_id=interview:{interview_id}`（`thread_id_for_interview('abc')=='interview:abc'`）；终场三选项：通过→END、待定循环 interrupt、淘汰空理由/非法 decision 拒绝并重新 interrupt（`test_end_to_end_pending_loop_reject_reason_and_audit`）；人设 A 隔离：3 persona 的 `action_history/asked/scores/dimensions/recommendation` 全等、replies 互不相同、prompt_hash 互不相同（`test_personas_change_style_only`），判断类 4 节点源码不含 persona/reply_style/人设（`test_judgment_nodes_do_not_read_persona`），未知人设拒绝（`test_validate_persona_whitelist`、`test_unknown_persona_rejected_by_graph`）。 |
| P0-G4-1 | **未通过** | 7 个 manifest 的必填资源字段 `name/version/timeout/max_tokens/input_schema/output_schema/required_providers/side_effects/limits` 及错误提示 skill+field 已实现并通过 `test_skill_manifests.py::test_missing_required_manifest_field_fails_with_skill_and_field`、`test_all_real_manifests_have_required_resource_fields`、`test_manifest_resource_fields_type_errors_rejected`（24 个新增用例）；`safe_load` 与危险 Python tag 拒绝通过（`test_dangerous_python_tag_rejected_without_execution` 等）。但 ① 全部测试中**不存在**重复 skill name 拒绝/非法版本号拒绝用例（`grep -rn "duplicate\|重复注册\|semver" tests/` 无对应项；只有 `tests/test_skills.py:146-147` 正常注册）；② `app/skills/base.py:116-121` `register()` 只校验 name 非空与重复（重复抛 `ValueError`），**不校验 version**；`app/skills/manifest.py:228` `version: str = Field(min_length=1)` 仅非空，非 semver 字符串可过；③ 变异 MUT-14（把重复 name 检查改 False）**存活**，证明重复注册分支未被任何测试执行。 |
| P0-G4-2 | 通过 | `tests/test_skills.py::test_unknown_skill_returns_structured_error`、`test_invalid_payload_returns_error`、`test_handler_exception_is_wrapped`、`test_success_result_has_unified_shape` 通过：成功信封键恰好 `{ok,data,error,evidence_refs,meta,trace_id}`，meta 含 skill/skill_version/prompt_version/mode/latency_ms/tokens；异常被包装为结构化 error 且 retryable 正确。注：未知 skill 错误码为 `SKILL_NOT_FOUND`（计划文字为「unknown_skill 等」），语义等价，列 P2 提示。 |
| P0-G5-1 | 通过 | `tests/test_skills.py::test_real_provider_requires_key_no_silent_mock` 通过（无 Key 构造 `OpenAICompatibleProvider` 抛 `ProviderConfigError`）；`test_ingest_parse_deterministic_and_injection_marked` 通过；无 Key 下 demo/测试均 `mode=mock`，无真实网络请求。 |
| P0-G5-2 | 通过 | `tests/test_m0_contract.py::test_same_input_twice_gives_identical_mock_output` 通过；连续两次 Mock 结构化输出逐字段一致（无随机/时间戳字段差异）。 |
| P0-G5-3 | 通过 | 独立探针 `[A-03]` 两份不同合成输入：r1 `total=55.6`、r2 `total=48.3`，均 `11 dims / 9 scored_quotes / non_substring_quotes=0`，`profile_name=None` 而 `parsed_has_name=True`（不把姓名输出到画像），输出随输入变化；`tests/test_m0_contract.py::test_two_inputs_quotes_grounded_in_each_parsed_text` 通过。 |
| P0-G5-4 | 通过 | 独立探针 `[R-08]`：伪造 quote 触发 `evidence_verify` 未命中 → `repair_evidence` → 核心维 `insufficient_evidence`、`total=None`，`score_status=insufficient_evidence`，`flags` 含 `evidence_repair_started:d03`/`evidence_downgraded:d03`；`[R-08-direct] verify_evidence(missing quote).matched=None`；`tests/test_skills.py::test_r08_negative_fabricated_quote_not_verified`、`test_r08_negative_empty_quote_not_verified`、`test_r08_negative_fabricated_quote_in_extract_fails_closed`、`test_r08_negative_cross_field_quote_rejected`、`test_r08_negative_tampered_match_quote_and_repair_only_requested` 全通过。注：修复次数 2 次超上限问题已计入 P0-G3-4。 |
| P0-G5-5 | 通过 | 独立 `demo --use-golden-sample` exit 0：human 输出含 `mode=mock`、`snapshot_hash=10fd76a0...`、`registry_calls=ingest-parse, extract-profile, match-score, blue-team-review, question-gen`、`graph=scene1:ScreeningGraph`、`checkpoint=thread_id=screen:demo-app-001:v1 ...`、`interrupt=occurred=True gate=hr_gate count=1`、`resume=applied=True decision=通过 ...`；JSON 顶层键齐（application_id/checkpoint/.../snapshot_hash/status/thread_id/validation_errors）。以无效代理环境变量（`HTTP_PROXY=http://127.0.0.1:1` 等）复跑仍 exit 0、`mode=mock`、completed；无 Key/无 Docker 下运行。另 `--decision 待定 --reason ...` exit 3 `awaiting_hr`（需人工），`--decision 淘汰 --reason ...` exit 0 `rejected_by_hr`；`tests/test_cli.py` 全通过。 |
| P0-G5-6 | 通过 | `tests/test_windows_compat.py` 5 用例全部通过（GBK 控制台 demo JSON/human、GBK `main --help`、CRLF ingest/evidence 偏移、CRLF 全链路 demo）；本机路径含空格 `D:\PythonProject\AI_ meeting` 下所有命令实际运行正常。注：本会话在 Git Bash 中实测，未交互式启动真实 CP936 控制台窗口（语义由子进程编码测试覆盖），列环境限制而非失败。 |
| P0-G6-1 | 通过 | 独立 `scripts/validate_golden.py --strict` → `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0`；独立统计 3 个 JD 各 12 份简历（每 JD 强 4 / 中 4 / 弱 4）；`tests/test_golden.py::test_golden_strict_validation_passes`、`test_golden_per_jd_counts_tiers_and_categories`、`test_golden_boundary_nine_rejected`、`test_golden_boundary_sixteen_rejected` 通过。 |
| P0-G6-2 | 通过 | 36 份标注 JSON 均含 `resume_id/jd_id/expected_tier/degree_level/missing_fields/paper_flag/injection_flag/categories/expected_evidence_quotes/...`；坏样本拒绝测试通过：`test_golden_missing_annotation_reports_file`、`test_golden_bad_json_reports_file`、`test_golden_unknown_tier_and_degree_report_field`、`test_golden_duplicate_resume_id_and_orphan_annotation`、`test_golden_jd_id_mismatch_and_quote_not_in_resume`、`test_golden_schema_rejects_malformed_annotations`。注：`test_m0_contract.py` 的 `P0_MAP` 把 G6-2 映射到边界 9/16 用例（错位，P1）。 |
| P0-G6-3 | 通过 | 独立统计 categories 全部 11 类命中：无论文 26、有专利 8、有论文 10、无专利 28、Prompt注入 2、本科以下 6、缺学历 4、空字段/只有姓名 1、超长文本 1、经历存疑 2、CJK/emoji/混合换行 1；`--strict` 输出 `categories 11/11`；`test_golden_per_jd_counts_tiers_and_categories`、`test_golden_handcrafted_edge_samples_match_category_definitions` 通过。 |
| P0-G6-4 | 通过 | 独立 `--strict` → `pii_hits=0`；`meta.json`/标注 `source=synthetic`；`tests/test_golden.py::test_pii_scan_rules_direct`、`test_golden_pii_in_resume_reported`、`test_golden_injection_samples_flagged_and_detected`、`test_golden_semantic_injection_flag_mismatch_detected` 通过；未见真实手机/邮箱/身份证/真实公司数据。 |
| P0-G6-5 | 通过 | 独立统计 `injections=2`，两份标注 `injection_flag=true` 且 `injection_expected` 有值；`test_golden_injection_samples_flagged_and_detected`、`test_golden_semantic_injection_flag_mismatch_detected` 通过，验证注入样本被标记、不加分且不改变期望。 |
| P0-G9-1 | 通过 | `.env.example` 列出 LLM/DB/MinIO/Milvus/Redis/飞书/开关变量，仅占位值，默认 `LLM_MODE=mock`，含可选注释；独立 tracked 扫描无真实 `sk-`/AKIA/私钥/飞书 secret（仅 `tests/test_redaction.py:117` 假 token 夹具）；无 `.env` 文件/未被 tracked；`test_m0_contract.py::test_env_example_complete_placeholders_and_gitignored` 通过。 |
| P0-G9-2 | 通过 | `tests/test_redaction.py` 9 用例通过：嵌套/混合大小写/URL token 脱敏、异常堆栈无原值；独立 tracked 秘密扫描无真实密钥；G6 PII 扫描 0 命中；`step_runs`/日志脱敏实现由测试覆盖（`app/core/redaction.py`）。注：未对全部运行时日志做穷举扫描，以测试与夹具为准（范围限制说明见 §5）。 |
| P0-G9-3 | **变更请求** | 状态诚实性总体成立：`README.md:26-34` 标「M0 工程地基为候选实现（待 evaluator 复核）；M1–M5 未开始 / 未验收」，未写「已验收」；`test_m0_contract.py::test_readme_status_is_honest` 通过。但 README 未按实测回填且与实现漂移：`README.md:477` 写 `pytest -q 254 passed`，实测 **278 passed**；`README.md:267` 与 `README.md:508` 仍声称 12 主+4 辅助节点与「驳回产生新版本新 thread」，而候选实现是 15 节点/同 thread `rerun_count`（见 P0-G3-4）；`README.md:281` 写 `SqliteSaver`，实现是 `AsyncSqliteSaver`（与 P0-G3-1 要求一致，但文档需同步）。修复：随代码修复同步回填实测数字与契约描述，重跑 `check_docs_consistency.py`。 |
| P0-G9-4 | 通过 | 清理 evaluator 临时物后：`git status --porcelain` 空，`git log -1` = `90250a1`；无 `.tmp_learn`；`grep -rn "D:\\PythonProject\|D:/PythonProject" app/ tests/ scripts/ config/` 无命中；无 `.env`/`data/`/`pytest-of-*` 被 tracked（165 个 tracked 文件中无）；仓库根仅项目目录 + 被忽略 `.venv/.pytest_cache/.idea`；未发现安装外部 skill/plugin 目录。注：评审期间我创建的 `data/_eval`、`data`、`pytest-of-23326`、`.tmp_eval` 均已删除；`data/` 与 `pytest-of-*/` 本就在 `.gitignore` 中。 |

---

## 3. 新发现与修复建议（P0/P1/P2）

> P0 = 阻塞 M0 签收；P1 = 不单独阻塞但 M1 前必须处理；P2 = 改进建议。每条给最小复现、影响、具体修复、验收断言。

### P0（阻塞签收）

#### F-P0-01 · P0-G3-4：驳回未落新 thread/新版本，且测试固化错误语义
- 证据：`app/engine/service.py:73-76`（`thread_id_for` 仅 `application_id/run_version`）、`app/engine/service.py` resume 路径不递增 `run_version`/不建新 thread；`app/engine/graph.py` `hr_gate` 驳回分支仅 `rerun_count+1` 并同线程回 `match_draft`；`screening_runs` 无 `parent_run_id`/`active_run_version`，`hr_decisions` 无 `parent_run_id`（独立建库列清单）；`tests/test_graph.py:224-253`（`test_reject_rerun_from_match_draft`）断言 `rerun_count==1`、`get_run("app-rerun-md",1)`、`get_match_report("app-rerun-md",1,rerun_count=1)`、`prov.calls_by_purpose match_scores==2`；独立探针 `[HR-reject]`：`thread=screen:app-hr:v1`、`state_run_version=1`、`rerun_count=1`、`match_reports_rows=1`。
- 违反：`m0-acceptance-eval-plan-001.md:120` ③「驳回落新 thread `screen:{application_id}:v{run_version}` + `parent_run_id`，默认从 `match_draft` 重跑」；`m0-lead-decisions-001.md:40,42`；`README.md:267`。
- 最小复现：用 `probe_engine.py`（临时副本已删，逻辑：建 engine 跑 `app-rej` 到 hr_gate → `resume({"decision":"驳回","reason":"x","rerun_from":"match_draft"})` → 打印 state/thread/DB 列）观察 `[HR-reject]` 输出；或 `pytest -q tests/test_graph.py::test_reject_rerun_from_match_draft -s`。
- 影响：同一 `run_version` 被重写、旧报告无法按版本只读保留、并发驳回无乐观锁/版本隔离；审计与回放失败，违反核心 A-04/R-02 口径。
- 修复建议：① `screening_runs` 增加 `parent_run_id`、`active_run_version`（或等价乐观锁），`hr_decisions` 增加 `parent_run_id`；② 驳回时在单事务中写 HR 决策（reason 非空、decision=驳回、rerun_from）+ 递增 `run_version` + 新 thread `screen:{application_id}:v{run_version}` + `parent_run_id` 指向旧运行，旧 `match_reports` 保留只读；③ `ScreeningState` 增加 `thread_id`/`parent_run_id`；④ 修改 `test_reject_rerun_from_match_draft`/`extract_profile` 断言新版本/新 thread/旧报告保留/新报告 `run_version=2`；⑤ payload schema 预留 `rerun_from ∈ {match_draft, extract_profile}` 已存在，保留。
- 验收断言：驳回后 DB 出现 `run_version=2`、`parent_run_id` 指向 v1、新 thread `screen:{app}:v2`；v1 报告仍在且可读；新报告 v2 独立；对并发重复驳回幂等/409；`pytest -m m0_contract` 全绿。

#### F-P0-02 · P0-G3-4：Scene1 节点数与命名未按冻结图落地
- 证据：独立探针 `[graph-scene1] node_count=15`；`[graph-contract-names]` 六项 False（`rejected_hard_gate / needs_manual_education / question_supplement / persist_and_notify / blue_team_reflect / lock_question_set`）；实际节点含 `blue_team_review / reflection_check / persist_lock / persist_unqualified / finalize_terminal`；`app/engine/graph.py` 条件边见探针 `[graph-scene1-edges]`（`hard_filter→match_draft/finalize_terminal`；`reflection_check→aggregate_score/match_draft`；`question_validate→question_gen/persist_lock/persist_unqualified`）。
- 违反：`m0-acceptance-eval-plan-001.md:120` ②（12 主+4 辅助节点计数冻结，辅助/分支含 `repair_evidence`、`question_supplement`、`rejected_hard_gate`、`needs_manual_education`）；`README.md:267`；`docs/reviews/m0-lead-decisions-001.md:71`。
- 最小复现：临时探针 `build_engine(...); gg = engine.graph.get_graph(); print(len(gg.nodes), sorted(gg.nodes))`；或 `python -m pytest -q tests/test_graph.py` 对照（当前测试不检查节点名单）。
- 影响：图契约无法作为 M1/M2 验收基线，文档/Mermaid 与实现不一致；`hard_filter` 的自动淘汰/转人工分支在图结构上不可见。
- 修复建议：按冻结图（或由 Lead 书面修订并同步 5 份文档）统一节点/边：建议落成冻结命名与计数 `12 主 + 4 辅助`（`rejected_hard_gate`/`needs_manual_education` 作为显式分支节点，`question_supplement` 独立辅助节点，`blue_team_reflect` 条件自环 ≤1，`lock_question_set`/`persist_and_notify` 命名对齐）；更新 `tests/test_graph.py` 增加图契约静态断言（节点集合/边/条件边/计数），并同步 `README.md`、`docs/langgraph-architecture.html`、`docs/MODULE_DESIGN.md`、ADR。
- 验收断言：`len(nodes)==16`；节点集合等于冻结清单；`hard_filter` 三路条件边、`blue_team_reflect` 自环、`repo` 等静态测例通过；文档与代码节点清单一致。

#### F-P0-03 · P0-G3-4：证据修复次数超契约上限（实 2 次 vs 配置/文档 ≤1）
- 证据：`config/rubrics/match_11d.yaml:145` `repair_attempts: 1`；`README.md:92,96,117,118,144,267`、`docs/MODULE_DESIGN.md:70,197` 均「修复×1」；`app/engine/graph.py:73` `REPAIR_ATTEMPTS_MAX = 2`、`graph.py:304-311` `attempts < REPAIR_ATTEMPTS_MAX`；独立探针 `[R-08]` `calls={'extract_profile': 1, 'match_scores': 1, 'repair_evidence': 2, 'blue_team_review': 1}`；`tests/test_graph.py:283/296/333` 断言 `repair_evidence == 2`。
- 影响：防幻觉证据闸门的成本/时延预算翻倍，且配置 `repair_attempts=1` 成为死配置，文档与行为不一致。
- 最小复现：运行探针 `[R-08]`（或 `pytest -q tests/test_graph.py::test_fabricated_quote_core_downgraded_to_insufficient_total_null`）观察 `repair_evidence` 调用计数为 2。
- 修复建议：`graph`/config 读取 `evidence.repair_attempts`（或常量=1），修正 `graph.py:73` 及路由；将测试期望改为 `repair_evidence == 1`（如需保留两次修复必须走 Lead 修订配置与 5 份文档，并同步探针，不得静默偏离）；补充配置边界测试（0/1/2 合法范围，越界拒绝）。
- 验收断言：`repair_evidence` 最多 1 次；`config/rubrics/match_11d.yaml:145` 值被实际使用；文档/测试/实现一致，`pytest -m m0_contract` 全绿。

#### F-P0-04 · P0-G3-3：非法 HR resume 后线程终态 error，不能再次正确 resume
- 证据：独立探针 `[HR-invalid] status=error interrupted=False error="HR 决策非法: 非法 HR 决策: '直接通过吧'"`；`[HR-invalid-retry] EXC RuntimeError: 线程 screen:app-hr:v1 当前不处于可恢复的中断点（可能已完成）`；`tests/test_graph.py:201-215` 断言非法决策→`RunStatus.ERROR`、hr_decisions 为空（未测试再次 resume）。
- 违反：`m0-acceptance-eval-plan-001.md:119`「resume 缺失/非法值明确拒绝且可再次正确 resume」。
- 最小复现：见上（engine.start("app-hr",...) → engine.resume("app-hr", {"decision":"直接通过吧","reason":"x"}) → engine.resume("app-hr", PASS)）。
- 影响：HR 误点/输错一次即导致整个申请永久失败，无法人工纠正；可用性与人工门语义不成立。
- 修复建议：`hr_gate` 在 `interrupt()` 返回后用代码校验 decision∈{通过,待定,驳回,淘汰} 与 reason 非空；非法时记录错误字段并再次 `interrupt()`（返回 error 说明，不写 hr_decisions、不推进、不把 run 置 error），保持 `awaiting_hr`/可恢复；缺失值同样处理。修改 `test_invalid_hr_payload_ends_in_error_not_silent_pass` 为「非法被拒→再次 interrupt→随后合法决策成功完成」，并覆盖缺少 reason、非法 decision、待定后非法再正确 resume。
- 验收断言：非法 resume 后 `interrupted=True`、`status=awaiting_hr`、业务表零写入/无 hr_decisions；后续合法 resume 完成；`pytest -m m0_contract` 全绿。

#### F-P0-05 · P0-G3-1：`ScreeningState` 缺冻结字段
- 证据：`app/engine/state.py:7-62` 无 `thread_id`、`parent_run_id`、`persona_id`、`phase`、`next_action`；`app/engine/interview_state.py:19-80` 齐全；独立探针建库/状态验证与 `m0-acceptance-eval-plan-001.md:117` 对照。
- 影响：Scene1 无法承载新 thread/父运行关系，直接导致 F-P0-01；state 契约与冻结文档不一致。
- 最小复现：读 `app/engine/state.py:7-62`；python 打印 `ScreeningState.__annotations__.keys()` 与冻结字段差集。
- 修复建议：补齐 `ScreeningState` 字段（至少 `thread_id`、`parent_run_id`；如契约要求也补 `persona_id`/`phase`/`next_action` 占位或说明 Scene1 适用子集，经 Lead 确认）；`service.start` 写入 `thread_id=screen:{app}:v1`、`parent_run_id=None`；驳回时写入新 thread/parent；增加 state 字段契约测试。
- 验收断言：`set(ScreeningState.__annotations__) ⊇ {thread_id, application_id, run_version, parent_run_id}`；新运行 state 里 `thread_id` 与 checkpointer config 一致；`pytest -m m0_contract` 通过。

#### F-P0-06 · P0-G4-1：重复注册/非法版本号无测试且 version 无校验
- 证据：`tests/` 无 duplicate registry / illegal version 测试；`app/skills/base.py:116-121` 不校验 version；`app/skills/manifest.py:228` `version: str = Field(min_length=1)`；变异 MUT-14（`base.py:119` 去重检查改 False）**SURVIVED**。
- 影响：重复注册可能覆盖首个 skill（若检查被回归），版本号可能为任意字符串导致审计/回放不可比；P0-G4-1 未完整满足。
- 最小复现：在临时副本中把 `if spec.name in self._skills:` 改为 `if False:`，运行 `pytest tests/test_skills.py tests/test_skill_manifests.py` 仍全过；或直接向 `SkillRegistry.register` 传重复 name / 空白 version 观察无拒绝（重复 name 抛 ValueError 但无测试保护；非法 version 如 "abc" 通过 manifest 校验）。
- 修复建议：为 `SkillManifest.version`/`SkillSpec.version` 增加 semver 或约定格式校验（如 `^\d+\.\d+\.\d+$`，与真实 manifest 一致），并在 `register()` 中校验；新增测试：重复 name 抛错且不覆盖首个、重复/空/非 semver version 被拒并指出 skill 名与字段；确保 MUT-14 被测试杀死。
- 验收断言：新增测试红→绿；MUT-14 killed；manifest 全部真实版本合法；`pytest -q -m m0_contract` 通过。

#### F-P0-07 · 覆盖率硬门槛未达（A-06）
- 证据（独立探针 `COV_FULL` 解析）：`app/core` + `app/domain` + `app/services` + `app/engine` 合计：行 2397/2742=87.42%（≥80% ✓），**分支 694/994=69.82%（<70% ✗，差 2 条分支覆盖：需 ≥696）**；`app/core` 分支 271/416=65.14%（config.py 64.5%、config_store.py 61.1%、immutable.py 64.3%、settings.py 8.3%、db.py 77.3%、redaction.py 80.8%、runtime_cache.py 71.7%）；`app/services/ingest.py` 行 29.2%、分支 19.4%；`app/engine/service.py` 分支 63.3%。
- 影响：A-06 核心模块分支硬门槛未过，按 `m0-acceptance-eval-plan-001.md §8` 不能签收；未覆盖分支集中在配置错误路径/不可变边界/服务编排异常。
- 最小复现：用 `.venv/Scripts/python.exe` 建临时副本运行带 `sys.settrace` + AST 分支覆盖探针（本次评审脚本已随 `data/_eval` 删除；重跑命令见 §4.5）；阈值判定 `branch_covered / branch_total ≥ 0.70`。
- 修复建议：不得用 pragma 排除关键分支；为 `app/core/settings.py` 环境变量覆盖/错误分支、`immutable.py` 嵌套只读/解冻边界、`config_store.py` 失效失败/回滚路径、`graph.py`/`service.py` 异常/终态分支补真实行为测试；同时补 `ingest.py` 解析失败/异常分支；再跑独立 coverage 复核。
- 验收断言：核心四模块合计 `line ≥80%` 且 `branch ≥70%`（建议 `app/core` 模块分支也达 70%）；未用 pragma 排除关键 fail-closed 分支；新增测试均为行为断言。

#### F-P0-08 · 变异测试 P0 100% 未达 + 测试资产评分 79<80
- 证据：临时副本执行 16 个已实现 mutant（MUT-08/09/20/21 按规则 N/A 留 M1）：KILLED 14，**SURVIVED MUT-12、MUT-14** → 总杀率 14/16=87.5%≥70% ✓，但 **P0 变异 100% ✗**。MUT-14 为真实测试缺口（见 F-P0-06）；MUT-12（`app/services/matching.py:148` 空 quote 守卫改 False）存活原因是 `matching.py:152` `if not norm_quote: return None` 仍兜底 → **等价/冗余守卫变异**，可凭代码证据豁免但必须登记并在测试中说明，建议不再将空 quote 视为未覆盖。
- 测试资产评分（`m0-acceptance-eval-plan-001.md §5.1`，100 分制，独立判断）：需求可追溯 **11/15**（35 ID 齐但 `P0_MAP` 对 G6-2..G6-5 错位、P0-G3-4 无图契约断言）；边界/极限 **15/20**（缺口：duplicate/version、非法 HR 恢复、修复上限、图节点）；断言强度 **11/15**（多数强，但 `test_reject_*` 与 `repair_evidence==2` 固化错误语义、`test_invalid_hr_payload` 未断言可再恢复）；隔离与确定性 **13/15**（tmp_path/无网络/确定性好；无并发交错，marker 粗粒度）；错误路径 **8/10**；工程场景 E2E **9/10**（跨进程 kill/resume、GBK/CRLF 真子进程；未做真正断网/并发）；可读性 **4/5**；数据/安全卫生 **5/5**；变异 **3/5**（总达标但 P0 未达）。**合计 79/100 < 80 门槛**。
- 修复建议：修 F-P0-01..06 后补足断言与映射；`P0_MAP` 重新对齐；补 Scene1 图契约测试、非法 HR 再恢复测试、重复/非法版本测试、并发交错测试；在报告中登记 MUT-12 等价变异证据；提升测试评分至 ≥80 并重跑变异（P0 100% killed）。
- 验收断言：`P0_MAP` 每 ID 指向真正断言的测试且测试名可复现；变异表 P0 全部 KILLED（或等价变异均附 file:line 证据且 Lead 书面接受）；独立评分 ≥80；`pytest` 三组 marker 计时/结果报告。

### P1（重要，M1 前处理）

- **P1-01 · `P0_MAP` 对 G6-2..G6-5 映射错位**：`tests/test_m0_contract.py` 中 `P0-G6-2` 指向 `test_golden_boundary_nine/sixteen_rejected`（实属 G6-1），`P0-G6-3` 指向 PII/injection 测试（实属 G6-4/G6-5），`P0-G6-4` 指向标注坏样本（实属 G6-2），`P0-G6-5` 指向 CLI strict/handcrafted（非注入测试）。虽然相关测试在 suite 中存在，但矩阵追溯失真。修复：重映射到正确测试名并加自检测试。验收：每条映射测试断言匹配 P0 文本要求。
- **P1-02 · 文档漂移（合并 P0-G9-3 变更请求）**：`README.md:477` 254 vs 278 passed；`README.md:267,508` 仍写 12+4 节点/驳回新 thread；`README.md:281` SqliteSaver vs AsyncSqliteSaver。修复后同步 README/HTML/MODULE/ADR 并跑 `scripts/check_docs_consistency.py`。
- **P1-03 · 并发/交错运行未实测**：P0-G3-2 验证方式要求「并发/交错运行输出」，当前仅顺序跨进程 + `test_two_threads_isolated`；建议增加 `asyncio.gather` 两个不同 thread 并发运行/交错 resume 测试（含 AsyncSqliteSaver 并发连接）。
- **P1-04 · marker 粒度**：278 个测试全部带 `m0_contract`，`-m m0_contract` 与全量等价；`unit(245)+integration(35)+e2e(11)=291 > 278` 说明存在多 marker 叠加。建议每个测试以主分类 marker 为主、`m0_contract` 仅标 P0 契约相关用例（或文档说明 `m0_contract` 为累积回归全集）。
- **P1-05 · Scene1 图契约无自动化断言**：`test_m0_contract.py` 对 P0-G3-4 只映射行为测试，未断言节点集合/计数/边/驳回新 thread；修复 F-P0-01/02 时一并补静态图测试。
- **P1-06 · `screening_runs` 表未在冻结 17 表清单登记**：独立建库看到 18 表（17 必需 + `screening_runs`）；非违禁，但应写入数据模型/接口对账文档并加 schema 测试引用。
- **P1-07 · `requires-python = ">=3.12"` 未限制 `<3.13`**：与「3.12.x」目标略有漂移；建议改 `>=3.12,<3.13` 或文档说明由 `.python-version`/`uv.lock` 锁定并在 CI 校验。

### P2（改进建议）

- P2-01 `SkillRegistry` 未知 skill 错误码 `SKILL_NOT_FOUND` 与计划示例「unknown_skill 等」不统一，建议在接口对账表固定错误码枚举。
- P2-02 `hard_filter` 三路语义行为正确但文档/PLAN 中旧名（`rejected_hard_gate`/`needs_manual_education` 作为状态而非节点）易误读，随 F-P0-02 统一命名。
- P2-03 MUT-12 冗余空 quote 守卫（`matching.py:148` 与 `:152`）建议保留双重防御，在变异说明中登记为等价变异，避免下一轮误判。
- P2-04 CP936 真实控制台窗口未在本会话启动（由 `tests/test_windows_compat.py` 子进程编码测试覆盖），建议在最终演示环境补一次真实 `cmd.exe /c chcp 936` 复跑记录。
- P2-05 `test_m0_contract.py` 中“35 条 P0 索引”自检只验证映射键存在，不验证映射测试名语义/存在性（存在名字错位也通过）；建议加强映射校验。
- P2-06 `demo` 待定分支 exit 3 已在 `tests/test_cli.py` 固化，建议 README 快速开始区补充退出码表（0/3 等）避免演示误判失败。

---

## 4. 独立实跑原始输出（命令 + exit code + 关键 stdout/stderr）

> 所有命令在 `D:\PythonProject\AI_ meeting` 下用 `.venv\Scripts\python.exe` 执行；Windows + Git Bash。完整长日志未入库（避免污染仓库），以下为关键原文；探针与临时库已删除。

### 4.1 环境 / 仓库

```text
$ git log --oneline -1
90250a1 M0-A candidate: LangGraph Scene1/Interview contract, 17-table schema, config cache, skill manifests, golden set, CLI demo (278 tests)
$ git status --porcelain
(空；exit 0)
$ .venv/Scripts/python.exe --version
Python 3.12.11
$ cat .python-version
3.12
$ grep -n "requires-python" pyproject.toml
9:requires-python = ">=3.12"
$ uv sync --frozen
Audited 70 packages in 3ms
(exit 0)
$ .venv/Scripts/python.exe -m app.main --help
(帮助信息输出，无 traceback；exit 0)
$ .venv/Scripts/python.exe scripts/check_docs_consistency.py
PASS
(exit 0)
```

### 4.2 pytest（连续独立运行；全绿）

```text
$ .venv/Scripts/python.exe -m pytest -o addopts="" -q
278 passed in 40.55s
(exit 0)

$ .venv/Scripts/python.exe -m pytest -m m0_contract -o addopts="" -q
278 passed in 39.55s
(exit 0)   # 注：全部测试都带 m0_contract marker，等价全量

$ .venv/Scripts/python.exe -m pytest -m unit -o addopts="" -q
245 passed, 33 deselected in 9.15s (0:00:09)   [real 10.869s]   # ≤120s 通过
(exit 0)

$ .venv/Scripts/python.exe -m pytest -m integration -o addopts="" -q
35 passed in 31.97s (0:00:31)   [real 33.541s]
(exit 0)

$ .venv/Scripts/python.exe -m pytest -m e2e -o addopts="" -q
11 passed in 17.61s (0:00:17)   [real 19.140s]
(exit 0)
```

`278 passed` 包含 `tests/test_graph.py` 14、`tests/test_interview_graph.py` 18、`tests/test_config_sync.py` 27、`tests/test_db_schema.py` 14、`tests/test_golden.py` 18、`tests/test_skills.py` 21、`tests/test_skill_manifests.py` 22、`tests/test_services.py` 42、`tests/test_redaction.py` 9、`tests/test_cli.py` 6、`tests/test_windows_compat.py` 5、`tests/test_m0_contract.py` 14 等（参数化展开后合计 278）。

### 4.3 金标 / 配置同步 / 演示

```text
$ .venv/Scripts/python.exe scripts/validate_golden.py --strict
GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0
(exit 0)

$ .venv/Scripts/python.exe scripts/config_sync.py --db .tmp_eval/cfg.sqlite
  ... interview:default          inserted v0->v1 sha=9d50477fe33c…
invalidated_keys=settings:global,rubric:match_11d,questions:default,interview:default,bundle:scene1
audit_snapshot_id=snap:config-sync:v4:be966c7b891e
l1_entries=0 l2_backend=null l2_status=disabled
snapshot={"bundle_hash": "be966c7b891ea6fb4a6a28e3ff44e119c959f1a3ecf9df4261b56b7712d5c86d", ...}
(exit 0)

$ .venv/Scripts/python.exe scripts/config_sync.py --db .tmp_eval/cfg.sqlite   # 幂等复跑
  interview:default          unchanged v1 sha=9d50477fe33c…
audit_snapshot_id=（无变更，无新审计行）
l1_entries=0 l2_backend=null l2_status=disabled
(exit 0)

$ .venv/Scripts/python.exe scripts/config_sync.py --root .tmp_eval/badroot --db .tmp_eval/cfg.sqlite   # 权重 18→17，合计 99
INFO app.core.runtime_cache: l2=disabled (NullCache: REDIS_URL 未配置或未启用)
CONFIG SYNC FAILED: ConfigError: 11 维权重合计必须为 100，当前为 99
(exit 1；随后查 config_items 仍 4 行/各版本 1，无脏写)

$ .venv/Scripts/python.exe -m app.cli demo --use-golden-sample
mode=mock
snapshot_hash=10fd76a0e630a2633ef554a0148cb11280f1d3eea7b84be964f614e69592b5b8
registry_calls=ingest-parse, extract-profile, match-score, blue-team-review, question-gen
graph=scene1:ScreeningGraph
checkpoint=thread_id=screen:demo-app-001:v1 ...
interrupt=occurred=True gate=hr_gate count=1
resume=applied=True decision=通过 reason=Demo: 证据充分，进入面试
(exit 0)

$ .venv/Scripts/python.exe -m app.cli demo --json --use-golden-sample
{"ok": true, "completed": true, "status": "completed", "mode": "mock",
 "registry_calls": ["ingest-parse","extract-profile","match-score","blue-team-review","question-gen"],
 "graph": "scene1:ScreeningGraph",
 "interrupt": {"occurred": true, "gate": "hr_gate", "count": 1},
 "resume": {"applied": true, "decision": "通过", ...}, ...}
(exit 0)

$ HTTP_PROXY=http://127.0.0.1:1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY= LLM_MODE=mock \
  .venv/Scripts/python.exe -m app.cli demo --json --data-dir .tmp_eval/offline
{'ok': True, 'status': 'completed', 'mode': 'mock', 'graph': 'scene1:ScreeningGraph', 'interrupt': {'occurred': True, 'gate': 'hr_gate', 'count': 1}, 'resume': {'applied': True, 'decision': '通过', ...}}
(exit 0)

$ .venv/Scripts/python.exe -m app.cli demo --json --decision 待定 --reason 'Demo: 待业务确认' --data-dir .tmp_eval/dhold
{'ok': False, 'completed': False, 'status': 'awaiting_hr', 'interrupt': {'occurred': True, 'gate': 'hr_gate', 'count': 2}, ...}
(exit 3)

$ .venv/Scripts/python.exe -m app.cli demo --json --decision 淘汰 --reason 'Demo: 证据不足淘汰' --data-dir .tmp_eval/delim
{'ok': True, 'completed': True, 'status': 'rejected_by_hr', ...}
(exit 0)
```

### 4.4 独立探针（临时副本，已删除；不修改业务代码）

```text
[A-03] input=r1 interrupted=True total=55.6 score_status=scored dims=11 scored_quotes=9 non_substring_quotes=0
       profile_name=None parsed_has_name=True
[A-03] input=r2 interrupted=True total=48.3 score_status=scored dims=11 scored_quotes=9 non_substring_quotes=0
       profile_name=None parsed_has_name=True
[R-08] interrupted=True total=None score_status=insufficient_evidence calls={'extract_profile': 1, 'match_scores': 1, 'repair_evidence': 2, 'blue_team_review': 1}
       flags=['optional_dim_zeroed:d08', 'optional_dim_zeroed:d09', 'insufficient_core:d03', 'evidence_repair_started:d03', 'evidence_downgraded:d03']
[R-08-direct] verify_evidence(missing quote).matched=None
[HR-start] interrupted=True thread=thread_id_for('app-hr',1)='screen:app-hr:v1'
[HR-invalid] status=error interrupted=False state_status=error error="HR 决策非法: 非法 HR 决策: '直接通过吧'"
[HR-invalid-retry] EXC RuntimeError: 线程 screen:app-hr:v1 当前不处于可恢复的中断点（可能已完成）
[HR-reject] resumed_status=pending interrupted=True state_run_version=1 rerun_count=1 run_row_status=pending run_row_rerun_count=1
[HR-reject-db] screening_runs_cols=['application_id','run_version','job_id','resume_doc_id','status','rerun_count','question_round','current_question_set_id','total','decision_suggestion','final_payload_json','created_at','updated_at']
               hr_decisions_cols=['decision_id','application_id','run_version','rerun_count','decision','reason','rerun_from','operator','created_at']
               screening_runs_rows=[('app-rej', 1, 'pending', 1)] match_reports_rows=1 active_run_version_col=False
[hard-gate] status=rejected_hard_gate interrupted=False calls={'extract_profile': 1} reports=None
[graph-scene1] node_count=15 nodes=['aggregate_score','blue_team_review','evidence_verify','extract_profile','finalize_terminal','hard_filter','hr_gate','ingest_parse','match_draft','persist_lock','persist_unqualified','question_gen','question_validate','reflection_check','repair_evidence']
[graph-interview] node_count=12 nodes=['aggregate_dimensions','analyze_answer','await_answer','compose_reply','evaluate_answer','fallback_plan','final_report','hr_decide','init_interview','plan_turn','update_state','validate_turn_plan']
[graph-contract-names] rejected_hard_gate=False needs_manual_education=False question_supplement=False persist_and_notify=False blue_team_reflect=False lock_question_set=False
[graph-interview-contract] expected_names_match=True
[graph-scene1-edges] [('aggregate_score','hr_gate'),('blue_team_review','reflection_check'),('evidence_verify','blue_team_review'),('evidence_verify','repair_evidence'),('hard_filter','finalize_terminal'),('hard_filter','match_draft'),('hr_gate','extract_profile'),('hr_gate','finalize_terminal'),('hr_gate','hr_gate'),('hr_gate','match_draft'),('hr_gate','question_gen'),('question_validate','persist_lock'),('question_validate','persist_unqualified'),('question_validate','question_gen'),('reflection_check','aggregate_score'),('reflection_check','match_draft')]
```

### 4.5 覆盖率独立探针（核心硬门槛）

环境未安装 coverage/pytest-cov（`pyproject.toml` dev 仅 pytest），使用独立 Python 标准库 `sys.settrace` + AST 分支映射探针运行全量测试（不写入仓库业务代码；探针脚本随后删除），得到 `COV_FULL` JSON：

```text
pytest_rc=0 duration_s=68.89
overall   line 2397/2742 = 87.42%   branch 694/994 = 69.82%
app/core/     line 833/1001 = 83.22%  branch 271/416 = 65.14%
app/domain/   line 324/329  = 98.48%  branch 14/20   = 70.00%
app/services/ line 428/515  = 83.11%  branch 213/284 = 75.00%
app/engine/   line 812/897  = 90.52%  branch 196/274 = 71.53%
核心文件：
  app/core/config.py           line 81.0%  branch 64.5%
  app/core/config_store.py     line 82.4%  branch 61.1%
  app/core/db.py               line 93.9%  branch 77.3%
  app/core/immutable.py        line 67.7%  branch 64.3%
  app/core/redaction.py        line 92.7%  branch 80.8%
  app/core/runtime_cache.py    line 86.9%  branch 71.7%
  app/core/settings.py         line 47.1%  branch 8.3%
  app/services/ingest.py       line 29.2%  branch 19.4%
  app/engine/graph.py          line 84.2%  branch 66.9%
  app/engine/interview_graph.py line 94.9% branch 78.9%
  app/engine/service.py        line 91.0%  branch 63.3%
```

判定：A-06 要求已实现核心模块行≥80%、分支≥70% → **行通过，分支 69.82% 不通过**（差 0.18pp，需多覆盖 2 条分支；`app/core` 作为子模块分支 65.14% 也不达标）。

### 4.6 变异测试（临时副本，已删除）

方法：用 `git archive HEAD` 解出干净临时副本，逐个注入变异运行对应测试子集（`-x`，超时 240s），失败即 KILLED；不修改交付工作树或测试资产。

| Mutant | 变异（代码位置） | 结果 | 说明 |
| --- | --- | --- | --- |
| MUT-01 | runtime_cache L1 source 标成 sqlite | KILLED | L1 spy 测试捕杀 |
| MUT-02 | config_store 去掉 commit | KILLED | 版本测试捕杀 |
| MUT-03 | config_store 旧 current 不置 0 | KILLED | current 唯一测试捕杀 |
| MUT-04 | runtime_cache 不删 L1 | KILLED | 失效测试捕杀 |
| MUT-05 | bundle_hash 常量 | KILLED | bundle hash 测试捕杀 |
| MUT-06 | 缺必需配置返回空 bundle | KILLED | fail-closed 测试捕杀 |
| MUT-07 | FrozenDict 放开 __setitem__ | KILLED | 不可变测试捕杀 |
| MUT-10 | 权重校验 ==100 改 <90 | KILLED | 权重边界捕杀 |
| MUT-11 | 学历硬门槛失效 | KILLED | 学历门槛测试捕杀 |
| MUT-12 | verify_evidence 去空 quote 守卫 | **SURVIVED** | `matching.py:148` 守卫与 `:152` 重复；去掉后空 quote 仍被 `:152` 拒绝 → 等价/冗余变异；需登记，不构成行为缺陷但暴露冗余 |
| MUT-14 | SkillRegistry 去重复 name 检查 | **SURVIVED（真实缺口）** | 无任何重复注册测试；见 F-P0-06 |
| MUT-15 | Skill envelope ok 恒 False | KILLED | 信封测试捕杀 |
| MUT-16 | real 无 Key 仍 mock 成功 | KILLED | 模式切换测试捕杀 |
| MUT-17 | thread_id 常量 | KILLED | thread 隔离测试捕杀 |
| MUT-18 | 待定路由到 question_gen | KILLED | hold 循环测试捕杀 |
| MUT-19 | 脱敏漏嵌套/大小写 | KILLED | 脱敏测试捕杀 |
| MUT-08/09/20/21 | TTL jitter/LRU/文件大小边界/去 UNIQUE | N/A（M1 累积，按 A-06/§5.3 规则不执行） |

合计：已执行 16，KILLED 14，SURVIVED 2 → 总杀率 87.5%（≥70% 达标）；**P0 变异 100% 未达**（MUT-14 真实存活；MUT-12 等价证据见上）。

### 4.7 金标 / Schema / 卫生补充实测

```text
golden: total=36 perjd={'jd-ai-agent':12,'jd-fusion-data':12,'jd-ai-fullstack':12}
        tiers={'强':12,'中':12,'弱':12} (每 JD 4/4/4)
        categories: 无论文26 有专利8 有论文10 无专利28 Prompt注入2 本科以下6 缺学历4
                    空字段/只有姓名1 超长文本1 经历存疑2 CJK/emoji/混合换行1
validate: GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0

schema (独立建库):
18 tables = 17 冻结业务表 + screening_runs
unique partial indexes: ['ux_config_items_current']

hygiene (清理后):
$ git status --porcelain
(空；exit 0)
$ git ls-files | wc -l
165
$ grep -rn "D:\\PythonProject\|D:/PythonProject" app/ tests/ scripts/ config/
(无命中)
$ git grep -nE "sk-[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|BEGIN (RSA |OPENSSH )?PRIVATE KEY|cli_[a-z0-9]{10,}"
tests/test_redaction.py:117: tok = "key is sk-abcdef0123456789ABCDEF and ghp_abcdefghijklmnopqrstuvwxyz0123456789"
tests/test_redaction.py:119:    assert "sk-abcdef0123456789ABCDEF" not in out3
(仅假测试 token，无真实密钥)
```

---

## 5. 未验收 / 未覆盖声明

1. **真实 LLM / 网络**：无 API Key，所有演示/测试为 Mock；真实 `LLM_MODE=real` 的模型调用、超时/重试/结构化输出未运行（按 M0 范围不要求，但真实模式未验收）。
2. **真实 Redis L2 / Milvus / MinIO / 飞书 / FastAPI / 前端**：按 A-05/A-06 裁决，M0-A 不接这些服务；本报告未运行，全部未验收。
3. **断网/CP936 系统级环境**：未在操作系统级断网/真实 CP936 控制台窗口下交互实测；以无 Key Mock、无效代理环境变量与 `test_windows_compat.py` 子进程编码测试替代验证，列为限制而非「已验收生产环境」。
4. **并发压力**：多线程/多进程并发写 checkpoint 与业务库未做压力/竞态测试（P1-03）。
5. **测试评分**：79/100 为 evaluator 独立判断（候选）；若 Lead 采用不同尺度，仍不改变「4 条 P0 失败 + 覆盖率/P0 变异/文档硬门槛未过 → 不通过」的结论。
6. **未修改声明**：本轮仅新增 `docs/reviews/m0-review-001.md`；未改任何业务代码、测试/评分资产、配置、方案文档；临时探针与数据库均删除，最终 `git status --porcelain` 为空。

---

## 6. 下一步建议 / M0 签收前最小修复清单

1. **修 Scene1 驳回语义与 state（F-P0-01/F-P0-05）**：`screening_runs/hr_decisions` 增 `parent_run_id`/`active_run_version`（或等价唯一约束+版本），`ScreeningState` 增 `thread_id/parent_run_id`；驳回写新 `run_version` + 新 thread `screen:{app}:v{n}`，旧报告只读保留；更新 `test_reject_*` 与探针。验收：探针驳回输出 v2 新 thread/parent_run_id；旧/新报告并存；并发驳回幂等。
2. **对齐 Scene1 冻结图（F-P0-02）**：按 Lead 确认口径落地 12 主+4 辅助节点与条件边（`rejected_hard_gate`/`needs_manual_education`/`question_supplement`/`blue_team_reflect` 自环/`lock_question_set`/`persist_and_notify`），或由 Lead 书面修订契约并同步 README/HTML/MODULE/ADR；补图契约静态测试。验收：节点/边静态断言通过。
3. **统一证据修复上限（F-P0-03）**：`graph.py` 读取 `config/rubrics/match_11d.yaml` 的 `repair_attempts=1`（删除硬编码 2），改测试与探针期望。验收：修复调用 ≤1 次；配置边界测试。
4. **修 HR 非法 resume 行为（F-P0-04）**：非法 decision/空 reason 时 `hr_gate` 重新 `interrupt` 返回错误说明，保持可恢复；更新 `test_invalid_hr_payload_ends_in_error_not_silent_pass` 测试再次合法 resume 完成。验收：非法→interrupt→合法 resume 完成；无业务写入/不推进。
5. **补注册表校验与测试（F-P0-06）**：`version` 格式校验（manifest/register），新增重复 name 不覆盖、空/非法 version 拒绝测试，杀死 MUT-14。验收：新增测试红→绿；MUT-14 KILLED。
6. **补覆盖率与测试资产（F-P0-07/F-P0-08）**：补 settings/immutable/config_store/graph/service/ingest 未覆盖分支的真实行为测试，不使用 pragma；修复 `P0_MAP` G6-2..G6-5 错位；补 Scene1 图契约、非法恢复、修复上限测试；登记 MUT-12 等价证据或换更有效变异；目标：核心模块分支 ≥70%、测试评分 ≥80、P0 变异 100% KILLED。
7. **同步文档（P0-G9-3/P1-02）**：README 更新 `278 passed`、`AsyncSqliteSaver`、修复后节点/驳回口径；再跑 `scripts/check_docs_consistency.py`。
8. **重新提交独立复评**：以上完成后由 Lead 通知 evaluator 复跑 `pytest` 双跑、`pytest -m unit` 耗时、`validate_golden --strict`、demo、覆盖率、临时副本变异与独立探针；全部通过后 M0-A 才可签收并进入 M1；复评前 M1 只可做不依赖 G3/G4 契约的准备工作。

> 军令状交账：本报告只对证据负责——能通过的 30 条已逐条给出可核对的 file:line/测试/命令输出；未通过的 4 条与 3 项硬门槛均给可复现证据，不放宽标准、不修改业务代码/测试/配置。结论候选：**不通过（P0 阻塞）**，最终由 Lead/用户裁决。
