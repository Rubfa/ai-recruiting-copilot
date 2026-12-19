[PUA-DIAGNOSIS] 问题是 HEAD 95e1e17 的 M0-A 交付物能否作为签收附件通过 35 条 P0 + 硬门槛 + manifest 全 JSON + 中文注释验收；证据是本人独立实跑的 pytest/coverage/变异/探针/文档与卫生扫描；下一步是逐条落证据并给出签收/开工结论。

## 0. 结论摘要

**候选结论：不通过（P0 阻塞，当前不允许签收 M0-A；M1 不得开工）。**

- 35 条 P0 中 **33 条通过、2 条未通过**（未通过：`P0-G9-3`、`P0-G9-4`）。代码/测试/契约/门禁层面全部通过；阻塞项集中在**文档诚实性**与**工作区卫生**。
- 全局硬门槛：覆盖率（行 88.37% ≥ 80%、分支 73.93% ≥ 70%）**通过**；P0 变异体 16/16=100% **通过**；测试资产独立评分 **92/100**（≥80，无一票否决）**通过**；pytest 双跑一致、unit ≤120s、`uv sync --frozen`、`validate_golden --strict`、`config-sync`、`demo`（含离线/待定/淘汰）、跨进程 kill→resume、中文注释规则、manifest 全 JSON 专项均**通过**。
- 两条未通过项的最小修复：① 修正 `README.md:477` 的覆盖率数字（真实：行 88.37%、分支 73.93%；85.06% 是 coverage report 的行+分支综合 Cover）并把 `README.md:508/537`、`docs/adr-001-langgraph.md`、`docs/MODULE_DESIGN.md`、`docs/langgraph-architecture.html` 中仍描述现行实现为同步 `SqliteSaver` 的文字改成 `AsyncSqliteSaver`；② 删除 Lead 遗留的 `.tmp_learn/`（内含 `probe_m0.py`）。修完由 evaluator 窄复核后，**可签收 M0-A**；窄复核通过前 M1 不开工。
- 本轮按 Lead 指令复核：HEAD=`95e1e17`，修复链 `90250a1 → 7389ad3 → 05ed5d9 → 95e1e17`；`05ed5d9` 仅中文化注释/docstring，`95e1e17` 为 Skill manifest YAML→JSON、文档与测试同步；只写本报告，未修改任何业务代码/测试/配置/其它文档。

| 项 | 结果 |
| --- | --- |
| 35 条 P0 | 33 通过 / 2 未通过（P0-G9-3、P0-G9-4） |
| 覆盖率（A-06） | 行 88.37%（≥80%）、分支 73.93%（≥70%）：通过 |
| P0 变异（16 个已执行） | 16/16 KILLED = 100%：通过 |
| 测试资产评分 | 92/100（≥80）：通过 |
| manifest 全 JSON 专项 | 7 个 manifest.json；无非评审目录 manifest.yaml 残留；strict JSON loader/JSON Schema 校验通过 |
| 中文注释规则 | app/tests/scripts 55 个 .py 说明性注释/docstring 英文 0；配置文本英文注释 0 |
| 独立 pytest 双跑 | 322 passed / 322 passed；unit 281 passed 7.78s（real 9.27s） |
| 签收建议 | 修完 P0-G9-3、P0-G9-4 并窄复核通过后签收 M0-A；此前 M1 不开工 |

---

## 1. 独立验证环境与原始证据

以下均为 evaluator 独立执行，不采信 Lead/coder 自报。

| 检查 | 命令/方法 | 实测结果 |
| --- | --- | --- |
| 提交与工作树 | `git log --oneline -4`；`git show --stat 95e1e17`；`git status --porcelain` | HEAD `95e1e17`（父 `05ed5d9`）；`95e1e17`：24 files changed, 1107 insertions(+), 683 deletions(-)；评审前工作树干净。 |
| Python / 依赖 | `.venv/Scripts/python.exe --version`；`cat .python-version`；`pyproject.toml` requires-python | Python 3.12.11；`.python-version=3.12`；`requires-python=">=3.12,<3.13"`；pydantic 2.14.4。 |
| 冻结依赖 | `uv sync --frozen` | `Audited 71 packages in 14ms`，exit 0。 |
| 入口 | `.venv/Scripts/python.exe -m app.main --help` | exit 0，无 traceback。 |
| 金标 | `python scripts/validate_golden.py --strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0`，exit 0。 |
| 文档一致性脚本 | `python scripts/check_docs_consistency.py` | PASS（6 份文档、禁止残留 0、冻结口径齐全、README 本地链接全部存在）；但该脚本未检出 §4 所列 `SqliteSaver` 漂移（脚本盲区，见 P2-2）。 |
| pytest 双跑（第 1 次） | `.venv/Scripts/python.exe -m pytest -o addopts="" -q` | **322 passed in 40.26s**（real 41.929s），exit 0。 |
| pytest 双跑（第 2 次） | 同上 | **322 passed in 39.92s**（real 41.585s），exit 0。 |
| m0_contract 选择 | `python -m pytest -m m0_contract -o addopts="" -q` | 322 passed in 39.88s（real 41.567s），exit 0。 |
| unit / integration / e2e 分跑 | `-m unit` / `-m integration` / `-m e2e` | unit 281 passed, 41 deselected in 7.78s（real 9.265s ≤120s）；integration 43 passed, 279 deselected in 31.21s（real 32.864s）；e2e 11 passed, 311 deselected in 13.96s（real 15.299s）；全部 exit 0。 |
| 覆盖率 | `.venv` 已安装 `coverage 7.18.0`：`coverage run --branch --source=app/core,app/domain,app/services,app/engine -m pytest -o addopts="" -q` + `coverage report` + `coverage json` | 322 passed in 42.00s；TOTAL stmts=3309、miss=385、branches=982、BrPart=202、Cover=85.06%；JSON totals covered_lines=2924、missing=385、covered_branches=726 → **行 88.37%（2924/3309）、分支 73.93%（726/982）**。注：85.06% 是 `coverage report` 的综合 Cover（行+分支混合），不能当“行覆盖率”；README 将其写成“行 85.06%”失实。 |
| 变异测试 | 在 `git archive 95e1e17` 解出的临时副本 `data/_eval/mutbase_r3` 上执行 16 个已执行变异体（MUT-01..07、10、11、12、14、15、16、17、18、19；MUT-08/09/20/21 按 M1 规则不执行） | **16/16 KILLED**；MUT-12（新空 quote/长度边界）KILLED；MUT-14（重复注册）KILLED；MUT-16（real 无 Key 静默放行）KILLED；MUT-17（thread_id 常量）KILLED；MUT-18（非法 HR reason 放行）KILLED。 |
| 独立探针 | `data/_eval/engine_probe.py`、`manifest_probe.py`、`lang_scan.py`、`db_contract_probe.py`（评审临时物，结束后清理） | 见 §2、§3 各条；全部实跑输出。 |

---

## 2. 35 条 P0 证据矩阵

结论词仅使用：通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收。

| P0 ID | 断言要点（规则来源：docs/reviews/m0-acceptance-eval-plan-001.md §2） | 对应产物 | 验证方式与实测 | 结论 |
| --- | --- | --- | --- | --- |
| P0-G0-1 | 解释器 3.12.x；`.python-version`/`requires-python` 一致 | `.python-version`；`pyproject.toml`；`.venv` | `.venv/Scripts/python.exe --version`=3.12.11；`.python-version`=3.12；`requires-python=">=3.12,<3.13"`；`tests/test_m0_contract.py::test_python_version_312_and_config_consistent` 通过。 | 通过 |
| P0-G0-2 | 依赖声明与锁定；`uv sync --frozen` 可复现 | `pyproject.toml`；`uv.lock` | `pyproject.toml` 含 langgraph>=1.3.5、langgraph-checkpoint-sqlite>=3.2.0、aiosqlite>=0.22.1、pydantic、pytest；`uv sync --frozen` → `Audited 71 packages in 14ms` exit 0。 | 通过 |
| P0-G0-3 | 仓库骨架、`app.main --help` exit 0、`.gitignore` 覆盖 | 根目录；`app/`；`scripts/`；`tests/`；`.gitignore` | 目录齐全；`python -m app.main --help` exit 0 无 traceback；`.gitignore` 含 `.env`、`*.env.local`、`.tmp_learn/`、`data/`、`.venv/`、`__pycache__/`、`*.pyc`、`.pytest_cache/` 等。 | 通过 |
| P0-G1-1 | 领域 Pydantic v2 模型；学历枚举；hard_filter 三路且 JD 驱动 | `app/domain/{models,enums}.py`；`app/services/matching.py::hard_filter`；`app/engine/graph.py::hard_filter` | 模型可 import/`model_json_schema()`；测试覆盖学历枚举与 unknown→manual；独立探针：本科以下→`rejected_hard_gate`（仅 extract_profile 调用）、缺学历→`needs_manual_education`（不中断、不自动淘汰）、合格→继续；`tests/test_services.py::test_hard_filter_master_job_rejects_bachelor` 及 test_graph hard_gate 系列通过。 | 通过 |
| P0-G1-2 | 11 维权重合计恰 100；阈值标 v0.1 待校准；非法权重拒绝 | `config/rubrics/match_11d.yaml`；`app/core/config.py` | 权重组 18/12/14/12/9/8/8/5/3/3/8=100；`EXPECTED_WEIGHT_TOTAL = Decimal(100)`；`tests/test_config_sync.py::test_rubric_weight_edges_rejected`（含 99/100.01/负/字符串/缺维多维）与 `test_rubric_zero_weight_and_missing_or_extra_dimension` 通过；MUT-10（改期望合计为 90）被杀死。 | 通过 |
| P0-G1-3 | EvidenceSpan 不可变、半开区间、空/反向/越界/长度不符拒绝；CJK/emoji | `app/domain/models.py`；`tests/test_m0_contract.py` 边界用例 | EvidenceSpan 字段齐全且冻结；`tests/test_skills.py` 与 `tests/test_services.py` 断言空/空白 quote→None、span 长度不符 ValidationError；MUT-12 被该项测试杀死；CJK/CRLF 断言通过。 | 通过 |
| P0-G1-4 | 冻结新表落地；WAL/FK/busy_timeout；PK/UNIQUE/FK/CHECK/部分唯一索引/append-only 真实生效；不用旧表 | `app/core/db.py`；18 表（17 冻结 + `screening_runs`） | 独立同步探针（`init_business_schema_sync`）实测：`journal_mode=wal`、`foreign_keys=1`、`busy_timeout=5000`、`table_count=18`、`ux_config_items_current` 存在；重复 current 插入→`UNIQUE constraint failed: config_items.kind, config_items.logical_key`；缺 doc FK→`FOREIGN KEY constraint failed`；空 span→`CHECK constraint failed: char_end > char_start`；更新 snapshot→`config_snapshots is append-only`。`tests/test_db_schema.py` 全部通过。 | 通过 |
| P0-G1-5 | 空库初始化、重复初始化不破坏数据、冲突回滚可恢复 | `app/core/db.py`；`tests/test_db_schema.py`；`tests/test_config_sync.py` | `test_all_17_tables_present_and_pragmas_effective`、`test_init_is_idempotent_preserves_existing_data` 通过；独立探针空库建库 18 表后正常；非法配置不写库/不切 current 用例通过。 | 通过 |
| P0-G2-1 | config-sync 合法/幂等/递增版本/非法不写库；loader 范围 A-05 | `scripts/config_sync.py`；`app/core/{config_store,config}.py`；`config/` | 独立运行 config_sync：合法→4 items v0→v1、exit 0、invalidated 5 keys、`l2=disabled`；二次运行→changed=false unchanged、exit 0；权重 99→exit 1，`ConfigError: 11 维权重合计必须为 100，当前为 99`，DB 版本仍 1；`test_cli_invalid_yaml_exits_nonzero_and_does_not_write_or_switch`、`test_sync_first_second_change_versions_and_current_rows` 通过；运行时 loader 仅校验配置 schema，不受金标规模阻塞（A-05）。 | 通过 |
| P0-G2-2 | L1 命中不查 L3、返回冻结只读对象；L3 回填；ConfigSnapshot 不可变/可序列化/稳定 hash | `app/core/{runtime_cache,immutable,config_store}.py`；`tests/test_config_sync.py` | `test_l1_hit_skips_l3_and_returns_same_frozen_object`、`test_snapshot_bundle_and_object_immutable_serializable_stable_hash`、`test_frozen_dict_rejects_all_mutations_and_thaw_isolated` 通过；MUT-01（L1 命中错误路径）被杀死；MUT-04/05（version/hash 计算）被杀死。 | 通过 |
| P0-G2-3 | 变更后 L1/bundle 失效、旧快照继续可用、无半新半旧 | `app/core/{config_store,runtime_cache}.py` | `test_invalidation_clears_l1_and_old_snapshot_survives`、`test_invalidation_failure_after_db_commit_then_retry_converges` 通过；MUT-02（commit 改 rollback）/MUT-03（写库失败路径）被杀死。 | 通过 |
| P0-G2-4 | 必需缺失 fail-closed；未配 REDIS_URL → NullCache 显式 l2=disabled，L1→L3 可用 | `app/core/{runtime_cache,config_store}.py`；日志 | `test_config_not_found_and_whitelist_and_key_validation` 通过；独立 config_sync 输出 `l2=disabled`；无 Redis 时全流程通过；MUT-06 被杀死。 | 通过 |
| P0-G2-5 | 密钥/业务真源/PII 不进配置库/快照/日志；settings 夹带密钥拒绝且不回显 | `app/core/{config_store,redaction}.py`；`app/core/config.py`；`tests/test_config_sync.py`、`tests/test_redaction.py` | `test_settings_secret_field_rejected_without_echoing_value`、`test_settings_nested_secret_rejected`、`test_cli_secret_injection_rejected_never_echoed`、`test_find_secret_fields_nested_and_mixed_case` 通过；MUT-19（is_secret_key 篡改）被杀死；独立库/日志检查无密钥/PII 落缓存。 | 通过 |
| P0-G3-1 | 两图可 import/compile；state 含 thread_id/application_id/run_version/parent_run_id/persona_id/phase/next_action；AsyncSqliteSaver；两库分离 WAL/busy_timeout | `app/engine/{graph,state,interview_graph,interview_state,service}.py` | 独立探针：`[GRAPH-S1] nodes=16 main=12 aux=4 eq_const=True`、`[GRAPH-S2] nodes=12 eq_const=True fallback=True should_end_is_node=False`、`[STATE] missing=[]`；`app/engine/service.py` 使用 `AsyncSqliteSaver` 与独立 `CHECKPOINT_DB_PATH`；业务库 `BusinessStore` 与 checkpoint 库分开；`tests/test_graph.py`/`test_interview_graph.py` 通过。 | 通过 |
| P0-G3-2 | 跨进程真实落盘；不同线程状态隔离 | `tests/test_graph.py::test_cross_process_kill_then_resume_no_duplicate_llm_or_notification`；`tests/_engine_proc.py` | 真子进程：进程 1 运行到 hr_gate 后 hard_exit；进程 2 同 thread resume 成功且仅调用 1 次 draft_questions、各表=1、outbox 一次、dispatch 幂等；进程 3 重复 resume 显式报错；thread 隔离测试通过；探针 `[THREAD] screen=screen:app-x:v1 v2=screen:app-x:v2`。 | 通过 |
| P0-G3-3 | interrupt→进程退出→resume；缺失/非法 resume 明确拒绝且可再次正确 resume；interrupt 前零副作用、幂等通知 | `app/engine/graph.py::hr_gate`；`tests/test_graph.py` | 独立探针：非法决策→`interrupted=True,status=awaiting_hr,error.code=INVALID_RESUME,hr_decisions=0`；随后合法 PASS→`status=completed,interrupted=False`；缺 reason→`INVALID_RESUME` 并继续挂起；`test_invalid_hr_payload_keeps_interrupt_and_writes_nothing`、`test_cross_process...`、`test_hold_loop_then_eliminate` 通过。 | 通过 |
| P0-G3-4 | A-04 Scene1：hard_filter 三路；12 主+4 辅助=16；hr_gate 四选项+reason；待定循环挂起；驳回新 thread+parent_run_id；蓝军自环≤1；repair≤1；补题≤2；覆盖 100% 才锁版 | `app/engine/{graph,state,service}.py`；`app/services/matching.py`；`config/rubrics/match_11d.yaml`；`tests/test_graph.py`、`tests/test_scene1_contract.py` | 探针：16 节点等于冻结集合，辅助={repair_evidence,question_supplement,rejected_hard_gate,needs_manual_education}；三路 hard_filter 条件边；`blue_team_reflect` 条件自环≤1；`repair_evidence→evidence_verify`（R-08 实际 repair_calls=1）；`question_supplement→question_gen`；驳回探针：v2 thread=`screen:app-rej:v2`、`parent_run_id=screen:app-rej:v1`、旧 v1 只读 `RUN_READ_ONLY`、旧/新 match_report 均保留、hr_decisions 记录 `('驳回','match_draft')`；待定→淘汰探针 decisions=`['待定','淘汰']`；全部测试通过。 | 通过 |
| P0-G3-5 | A-04 Scene2：12 节点、fallback_plan、should_end 为条件边；两处 interrupt；终场三选项+待定循环；thread_id=interview:{id}；人设 A 隔离；三 persona plan 动作一致；未知角色拒绝 | `app/engine/{interview_graph,interview_state}.py`；`tests/test_interview_graph.py` | 探针：12 节点、fallback=True、missing_key_edges=[]、should_end 非节点；静态检查仅 await_answer/hr_decide 调用 interrupt；三 persona 同答案 `action_history/asked/scores/dimensions/recommendation` 全等而 replies/prompt_hash 不同；判断节点源码不含 persona/人设；未知角色拒绝测试通过。 | 通过 |
| P0-G4-1 | Skill manifest 字段/类型/缺失拒绝；重复 name、非法版本拒绝；严格 YAML/JSON 解析（本轮按 Lead 指令全部改为 manifest.json + JSON Schema） | `app/skills/{manifest,base}.py`；`app/skills/manifests/*/manifest.json`；`tests/test_skill_manifests.py` | 独立 manifest 探针：7 个 manifest.json、0 个遗留 manifest.yaml/yml；7/7 旧 YAML→JSON 语义等价；7 个资源字段齐全；strict_json_loads 拒绝重复 key/NaN/Infinity；缺字段/未知 skill/非法 input/output_schema 报 `INVALID_INPUT` 或 `SKILL_OUTPUT_SCHEMA_ERROR`；重复注册抛 ValueError 且不覆盖；非法版本（7 组）被拒；MUT-14 被杀死；`tests/test_skill_manifests.py` 全过。**说明：** 原 P0-G4-1 文本中的 `manifest.yaml` 由 Lead 2026-12-19 指令统一为 JSON 覆盖，此为裁决口径更新，非缺陷。 | 通过 |
| P0-G4-2 | 未知 skill 返回统一错误 envelope；入/出参 schema 错误不返回 ok:true；成功/失败 envelope 必填键齐全；trace_id 贯穿 | `app/skills/base.py`；`tests/test_skills.py`；`tests/test_m0_contract.py` | `tests/test_skills.py::test_unknown_skill_returns_structured_error`、`::test_invalid_payload_returns_error`、`::test_handler_exception_is_wrapped`、`::test_success_result_has_unified_shape`、`::test_unknown_dim_id_from_llm_is_schema_error` 等通过；未知 skill 返回 `{ok:false,error:{code:"SKILL_NOT_FOUND",message,retryable}}`；成功/失败信封键齐全；MUT-15（丢 trace_id）被杀死。 | 通过 |
| P0-G5-1 | 默认 LLM_MODE=mock 且显式 mode；real 无 Key 显式失败不静默回退 | `app/providers/llm.py`；`tests/test_skills.py`；`app/cli.py` | `.env.example` 默认 `LLM_MODE=mock`；demo 输出 `mode=mock`；`test_real_provider_requires_key_no_silent_mock` 通过；MUT-16（real 无 Key 放行）被杀死（触发 strip AttributeError 而失败）。 | 通过 |
| P0-G5-2 | 同输入+同配置两次 Mock 输出确定性一致 | `app/providers/mock_engine.py`；`tests/test_m0_contract.py::test_same_input_twice_gives_identical_mock_output`；`tests/test_services.py::test_question_set_hash_is_deterministic_and_sensitive` | 两个确定性测试在 322 passed 中通过；独立 demo 输出 `snapshot_hash=10fd76a0e630a2633ef554a0148cb11280f1d3eea7b84be964f614e69592b5b8`。 | 通过 |
| P0-G5-3 | A-03 输入感知：2 份不同输入 quote 逐字来自各自 parsed_text 且过 evidence_verify，输入变输出随动 | `app/providers/mock_engine.py`；`tests/test_skills.py::test_two_inputs_quotes_grounded_in_each_parsed_text` | 独立探针：in-a total=55.6、11 dims、scored=9、`non_substr=[]`；in-b total=52.0、11 dims、scored=9、`non_substr=[]`；两次 total 不同，quote 全部为各自文本子串。 | 通过 |
| P0-G5-4 | R-08 伪造 quote 必须被真实 evidence_verify 拦截：repair_evidence/降级，非永远 true | `app/engine/graph.py::evidence_verify`；`app/services/matching.py::verify_evidence`；`tests/test_skills.py`、`tests/test_graph.py` | 独立探针：`[R-08] interrupted=True total=None score_status=insufficient_evidence repair_calls=1 match_calls=1 flags=['optional_dim_zeroed:d08','optional_dim_zeroed:d09','insufficient_core:d03','evidence_repair_started:d03','evidence_downgraded:d03']`；直接 `verify_evidence(missing quote)` 返回 None；`test_fabricated_quote_core_downgraded_to_insufficient_total_null`、`test_fabricated_quote_optional_forced_zero`、`test_r08_negative_*` 通过；MUT-12 被杀死。 | 通过 |
| P0-G5-5 | 最小演示无 Key/断网/无 Docker/干净环境 exit 0；stdout 可断言标记；串起 config→Skill→graph/checkpoint→interrupt/resume；stderr 无 traceback；重复跑无残留损坏 | `app/cli.py demo`；`tests/test_cli.py`；`tests/test_windows_compat.py` | 独立 demo：human/JSON 均 exit 0；JSON 标记 mode=mock、snapshot_hash、registry_calls 含 ingest-parse/extract-profile/match-score/blue-team-review/question-gen、graph=scene1:ScreeningGraph、thread_id=screen:demo-app-001:v1、interrupt occurred=True gate=hr_gate count=1、resume applied=True decision=通过、questions=10；stderr 空；离线（HTTP_PROXY/HTTPS_PROXY/ALL_PROXY=http://127.0.0.1:9）exit 0 completed；`--decision 待定` exit 3 awaiting_hr；`--decision 淘汰 --reason ...` exit 0 rejected_by_hr；重复运行正常。 | 通过 |
| P0-G5-6 | Windows 含空格/中文路径/CRLF/CP936 运行无崩/乱码；可诊断 | `tests/test_windows_compat.py`；当前路径 `D:\PythonProject\AI_ meeting` | 5 个 Windows 兼容用例通过（GBK 控制台 JSON/human、main --help、CRLF ingest/evidence offsets、CRLF resume 全流程）；本次所有命令在该路径下执行无路径/编码错误；demo human 输出中文可读。 | 通过 |
| P0-G6-1 | 3 JD 每 JD 10–15 份（9、16 拒绝）；strict 通过 | `tests/fixtures/golden/`；`scripts/validate_golden.py`；`tests/test_golden.py` | `--strict` 输出 `3 JD / 36 resumes`（每 JD 12）；`test_golden_boundary_nine_rejected`、`test_golden_boundary_sixteen_rejected` 通过；`test_golden_per_jd_counts_tiers_and_categories` 通过。 | 通过 |
| P0-G6-2 | 标注 schema 可校验；坏标注定位文件与字段，不跳过不默认 | `scripts/golden_schema.py`；`scripts/validate_golden.py`；`tests/test_golden.py` | `test_golden_missing_annotation_reports_file`、`test_golden_bad_json_reports_file`、`test_golden_unknown_tier_and_degree_report_field`、`test_golden_duplicate_resume_id_and_orphan_annotation`、`test_golden_schema_rejects_malformed_annotations` 通过。 | 通过 |
| P0-G6-3 | 类别覆盖 100%：强/中/弱各≥1，11 类全部命中 | `tests/fixtures/golden/`；`validate_golden --strict` | strict 输出 `categories 11/11`；独立统计：每 JD 强 4/中 4/弱 4；全局覆盖无论文/有专利/有论文/无专利/注入/本科以下/缺学历/空字段/超长/经历存疑/CJK；缺口即失败由脚本断言。 | 通过 |
| P0-G6-4 | PII/数据卫生：全合成；手机/邮箱/身份证/真实姓名等扫描 0 命中；无真实候选人 | `validate_golden.py --strict`；`tests/test_golden.py` | strict 输出 `pii_hits=0`；`test_pii_scan_rules_direct`、`test_golden_pii_in_resume_reported` 通过；仓库无真实候选人数据。 | 通过 |
| P0-G6-5 | 至少 1 份注入样本（2 份已含）并标注 injection_flag、期望行为不加分/标记，有测试 | `tests/fixtures/golden/`；`tests/test_golden.py`；`tests/test_graph.py` | strict 输出 `injections=2`；`test_golden_injection_samples_flagged_and_detected`、`test_golden_semantic_injection_flag_mismatch_detected` 通过；`tests/test_graph.py:499::test_prompt_injection_marker_flagged_not_scored` 通过。 | 通过 |
| P0-G9-1 | `.env.example` 全变量占位；默认 mock；无真实 key/token；无 `.env` 交付/被忽略 | `.env.example`；`.gitignore`；全仓扫描 | `.env.example` 含 LLM/DB/MinIO/Milvus/BGE/Redis/飞书/开关等全部变量，默认 `LLM_MODE=mock`；无 `.env`；`git status` 无 `.env`；正则扫描 `sk-`/`ghp_`/`AKIA`/私钥仅在 `tests/test_redaction.py:70,76,117,119` 的测试假 token。**非阻塞发现：** `MINIO_ACCESS_KEY=minioadmin`、`MINIO_SECRET_KEY=minioadmin` 为常见本地默认占位，不是真实凭据；严格“仅占位值”口径建议留空或注释（P2-3）。 | 通过 |
| P0-G9-2 | 错误/日志/快照/step_runs 不回显完整简历/PII/密钥；脱敏口径 | `app/core/redaction.py`；`tests/test_redaction.py`；各错误输出 | 脱敏测试（嵌套 dict、大小写混合、URL token、bearer、异常栈、日志截断）全部通过；demo/config-sync 错误输出仅错误码+定位+摘要（如 `INVALID_RESUME`、`ConfigError` 不含密钥值）；探针/日志无原文回显。 | 通过 |
| P0-G9-3 | 文档诚实性：README 按实测回填、未运行项标未验收、`m0-review-001` 结论一致 | `README.md`；`docs/adr-001-langgraph.md`；`docs/MODULE_DESIGN.md`；`docs/langgraph-architecture.html` | **未通过：** ① `README.md:477` 写“coverage ... 行 85.06% / 分支 79.43%”，实测行 88.37%、分支 73.93%；85.06% 是 coverage report 的综合 Cover（行+分支），不是行覆盖率，79.43% 不可复现。② 现行运行时描述仍多处写同步 `SqliteSaver`：`README.md:508`（M1 行）、`README.md:537`（ADR 摘要）、`docs/adr-001-langgraph.md:21,31,42,73,120`、`docs/MODULE_DESIGN.md:296,497`、`docs/langgraph-architecture.html:141,159,348,604`（同文件 :609 又写 `AsyncSqliteSaver`），与实现/README:27 的 `AsyncSqliteSaver` 冲突；`scripts/check_docs_consistency.py` 未检出。 | 未通过 |
| P0-G9-4 | 仓库卫生：无 `.tmp_learn` 等调试目录；无本机绝对路径硬编码；git status 无 .env/密钥/数据；无外部 skill/plugin 安装 | 工作区根；`app/`；`tests/`；`git status` | **未通过：** ① `.tmp_learn/probe_m0.py` 仍存在于工作区（5029 B，2026-12-19 20:22，Lead 独立探针，首行 docstring 为英文 `Lead independent probe for M0-A fixes (not part of delivery).`），违反“无 `.tmp_learn` 等调试目录”；② 其余检查通过：app/tests/scripts/config/pyproject/Makefile 绝对路径扫描 0 命中；评审清理后 `git status --porcelain` 仅 `?? docs/reviews/m0-review-001.md` 与本报告（均为评审产物）；无 `.env`/密钥/数据入库；未见外部 skill/plugin 安装；`.idea/workspace.xml`（被忽略）有旧 `manifest.yaml` 字符串，不属交付源。评审方不代删 Lead 文件。 | 未通过 |

**矩阵计数复核：** 35 行 = 通过 33 + 未通过 2 + 变更请求 0 + 非阻塞发现 0 + 未验收 0；ID 覆盖 `P0-G0-1..3`(3)、`G1-1..5`(5)、`G2-1..5`(5)、`G3-1..5`(5)、`G4-1..2`(2)、`G5-1..6`(6)、`G6-1..5`(5)、`G9-1..4`(4) = 35。

---

## 3. 硬门槛与专项验收

### 3.1 覆盖率（A-06）

| 模块 | 行覆盖率（covered/stmts） | 分支覆盖率（covered/branches） | 口径 |
| --- | --- | --- | --- |
| app/core | 85.56%（1043/1219） | 70.25%（281/400） | coverage.py 7.18.0 --branch；含 config/config_store/db/immutable/redaction/runtime_cache/settings |
| app/domain | 98.49%（392/398） | 72.22%（13/18） | 同上 |
| app/services | 84.08%（470/559） | 77.01%（211/274） | 同上 |
| app/engine | 89.94%（1019/1133） | 76.21%（221/290） | 同上 |
| **四模块合计** | **88.37%（2924/3309）** | **73.93%（726/982）** | **通过（行≥80%、分支≥70%）** |

- 唯一 `# pragma: no cover - 防御性`：`app/core/config_store.py:227`（`_row_from_sqlite` 的 JSONDecodeError 防御路径），不属核心 fail-closed/失效/不可变分支，且 `excluded_lines=2` 已披露；列为 P2 非阻塞。
- 覆盖率报告口径提醒：README 引用数字必须与 `coverage report`/`coverage json` 字段对齐，不能把综合 Cover 写成行覆盖率。

### 3.2 变异测试（P0 100%、总≥70%）

- 已在 `git archive 95e1e17` 的临时副本（`data/_eval/mutbase_r3`）中执行 16 个 M0 适用变异体，**16/16 KILLED**；MUT-08/09/20/21 按计划留 M1 不执行（不计入分母）。
- MUT-12 新规则（空 quote 守卫 / span 长度边界）KILLED：`tests/test_m0_contract.py` / `test_skills.py` 触发 `ValidationError: 长度不符（end-start != len(quote)）`。
- MUT-14（重复注册不拒绝）KILLED：触发 `ValueError: 重复注册`；MUT-16/17/18 均被真实断言杀死（详见 §1 表）。
- 独立说明：MUT-16 的杀死方式是改坏后实现在无 Key 场景抛 `AttributeError: 'NoneType' object has no attribute 'strip'`（未按原语义抛显式 provider 错误），但现有测试确实捕获该行为回归；属“可接受但可加强断言”的 P2 优化项（建议新增 provider 错误类型断言）。

### 3.3 测试资产独立评分（≥80）

| 维度 | 满分 | 自评 | 依据 |
| --- | --- | --- | --- |
| 需求可追溯 | 15 | 13 | 35 条 P0 均有 P0_MAP 与测试名映射；`test_m0_contract.py` 断言 35 键齐全；映射本身只校验测试存在（P2-4），但逐条实跑与探针补齐了语义证据。 |
| 边界/极限 | 20 | 18 | 9/16 金标边界、空/空白 quote、span 越界/长度、权重 99/100.01/负/字符串、非法 YAML/JSON、7 manifest 缺字段、HR 非法/缺 reason、跨进程、GBK/CRLF。 |
| 断言强度 | 15 | 14 | 关键测试断言输出/DB 行/调用次数/错误码；16/16 变异杀死；MUT-16 的异常类型断言仍可加强。 |
| 隔离确定性 | 15 | 14 | tmp_path 临时库、MockProvider、无网络/无 Docker 运行、真子进程跨进程；测试后清理。 |
| 错误路径 | 10 | 10 | 非法配置不写库/不切 current、未知 skill envelope、非法 resume 保持 interrupt、missing reason、坏标注定位、PII 回归检测。 |
| 工程 E2E | 10 | 9 | demo 全流程、离线、待定/淘汰、Windows 兼容、配置同步；真实 LLM/Milvus/MinIO 按 M1+ 未验收。 |
| 可读性 | 5 | 5 | 测试命名/夹具清晰；中文注释规则通过。 |
| 数据安全 | 5 | 5 | 密钥不落库/不回显、PII 扫描 0、测试假 token 隔离、脱敏测试。 |
| 变异 | 5 | 4 | 16/16 杀死；MUT-16 杀死机制不理想（见 §3.2）。 |
| **合计** | **100** | **92** | **≥80 通过；无 §6.1 一票否决项（无 oracle 抄实现、无依赖本机绝对路径/外网、无吞异常假测试）。** |

### 3.4 Manifest 全 JSON 专项（本轮 Lead 指令）

| 检查 | 实测 | 结论 |
| --- | --- | --- |
| 7 个 `manifest.json` 存在 | 独立 manifest 探针：7 个 JSON；`git grep "manifest\.yaml" -- ':!docs/reviews'` 输出 0；工作区仅在 ignored `tests/__pycache__` 编译缓存内有旧文件名字符串；`.idea/workspace.xml`（忽略）有旧字符串；评审历史 `docs/reviews/` 与 `git archive` 临时副本不属交付源。 | 通过 |
| 旧 YAML 迁移等价 | 7/7 旧 `manifest.yaml` 与现 `manifest.json` 语义等价；canonical JSON schema 可解析；`app/skills/manifest.py` 无 `yaml` 属性/导入残留（manifest 模块已改用 JSON）。 | 通过 |
| 严格 JSON loader | 拒绝重复 key、NaN/Infinity、非对象顶层、缺字段/类型错误、未知 skill、非法 input_schema/output_schema，错误码结构化（`INVALID_JSON`/`INVALID_INPUT`/`SKILL_OUTPUT_SCHEMA_ERROR` 等）。 | 通过 |
| JSON Schema 校验 | 7 个 manifest 的 input_schema/output_schema 均为合法 JSON Schema；Skill 调用参数/结果不合 schema 不返回 `ok:true`；测试 `tests/test_skill_manifests.py`、`tests/test_skills.py` 通过。 | 通过 |
| 文档/测试同步 | README:27/322、ADR-001:114 已改 JSON 口径；测试无 `manifest.yaml` 引用；`pytest` 322 通过。 | 通过 |

### 3.5 中文注释规则验收（用户规则：所有注释用中文）

- 独立扫描 `data/_eval/lang_scan.py`：范围 `app/`、`tests/`、`scripts/` 全部 55 个 `.py` 文件 + 根配置文件 9 个（`Makefile`、`.env.example`、`.gitignore`、`pyproject.toml`、`config/**/*.yaml`）的注释与 docstring；`FLAGGED 2`，全部为工具指令 shebang：`scripts/check_docs_consistency.py:1`、`scripts/config_sync.py:1`（`#!/usr/bin/env python`）；说明性英文注释/docstring **0**；配置文本英文注释 **0**；JSON 注释标记 0。
- 允许项：`# type: ignore[...]`、`# noqa`、`# pragma: no cover`、`# -*- coding`、shebang；标识符/表名/节点名/错误码/路径/测试名不属于注释。
- `05ed5d9`（仅中文化注释/docstring）已用 AST 去 docstring 比对：18 个 .py 与父提交 `7389ad3` AST 完全一致；`.gitignore` 非注释行一致 → 无逻辑改动夹带。
- 注：根下 `.tmp_learn/probe_m0.py` 首行英文 docstring 不属 app/tests/scripts 交付源，不作为本规则违规；但作为 P0-G9-4 卫生项单列。

---

## 4. 新发现（P0/P1/P2）

### 4.1 P0（阻塞签收）

- **F-P0-01（对应 P0-G9-3）文档数字与运行时描述失实。** 证据：`README.md:477`、`README.md:508`、`README.md:537`、`docs/adr-001-langgraph.md:21,31,42,73,120`、`docs/MODULE_DESIGN.md:296,497`、`docs/langgraph-architecture.html:141,159,348,604`；`scripts/check_docs_consistency.py` 通过却漏检。影响：验收文档不能反映真实覆盖率与真实 Checkpointer 实现，评审/交付口径失真。修复：把覆盖率改为实测“行 88.37% / 分支 73.93%（coverage.py --branch；综合 Cover 85.06%）”；现行实现描述中 `SqliteSaver` 统一改 `AsyncSqliteSaver`（历史决策句可保留但明确标注“原方案/已实施为 AsyncSqliteSaver”）；同步更新一致性脚本规则（如 `(?<!Async)SqliteSaver` 负向检查）。验收断言：全仓 grep `(?<!Async)SqliteSaver` 在 README/ADR/MODULE/HTML 命中 0（历史段落除外且带明确标注）；README 数字与 `coverage json` 一致。
- **F-P0-02（对应 P0-G9-4）工作区残留 `.tmp_learn/probe_m0.py`。** 证据：`ls -la .tmp_learn`（`probe_m0.py` 5029 B，2026-12-19 20:22）；`git status` 不显示（被 `.gitignore` 忽略）。影响：签收仓库卫生要求“无 `.tmp_learn` 等调试目录”，且该文件首行为英文 docstring，可能污染交付。修复：由 Lead 删除 `.tmp_learn/`（评审方不代删）；验收断言：`test ! -e .tmp_learn` 且 `git status --porcelain` 仅含预期评审文件。

### 4.2 P1

- **F-P1-01 文档一致性脚本盲区。** `scripts/check_docs_consistency.py` 的规则只保证“包含 AsyncSqliteSaver”，未拒绝未限定词边界的 `SqliteSaver`，因此 F-P0-01 漂移能在脚本 PASS 下通过。建议将负向扫描改为 `(?<!Async)SqliteSaver` 并覆盖 README/ADR/MODULE/HTML；属于签收前修 F-P0-01 时一并处理。
- **F-P1-02 覆盖率口径表述风险（与 F-P0-01 同源）。** 覆盖率同时存在“行+分支综合 Cover（85.06%）”与“行（88.37%）/分支（73.93%）”两套数字，后续文档/汇报需显式标注指标定义，避免再次混写。

### 4.3 P2（非阻塞建议）

- **F-P2-01** `docs/adr-001-langgraph.md:114` 写 `config/personas/<id>/`（`persona.md` + `methodology.md` 及“角色配置 YAML”），与 `docs/MODULE_DESIGN.md:267`、`docs/PROJECT_PLAN.md:342` 的 `manifest.json` 不一致；建议统一为 `manifest.json` 措辞（与 Skill manifest JSON 口径一致）。
- **F-P2-02** `scripts/check_docs_consistency.py` 虽检查了关键口径，但未覆盖 ADR/MODULE/HTML 的全部运行时术语；建议扩展检查矩阵（SqliteSaver、覆盖率数字、manifest 格式等）。
- **F-P2-03** `.env.example` 的 `MINIO_ACCESS_KEY=minioadmin` / `MINIO_SECRET_KEY=minioadmin` 是本地默认占位，非真实密钥；严格“仅占位值”可改为空值并注释示例，M1 接入 MinIO 时再填。
- **F-P2-04** `tests/test_m0_contract.py` 的 P0_MAP 只校验映射到的测试函数存在，不校验断言内容；建议后续用 marker/契约 ID 绑定到逐条断言或维护一份断言级证据表（本次评审已逐条以独立探针/实跑核对）。
- **F-P2-05** `-m m0_contract` 当前等价于全量 322 用例（所有测试文件都带该 marker），作为“P0 子集选择器”有误导性；建议要么拆出真正的 P0 子集 marker，要么在文档说明其为 M0 全套别名。
- **F-P2-06** `# pragma: no cover - 防御性` 位于 `app/core/config_store.py:227`（JSON 解析异常防御路径），已披露且非关键分支；后续可删或补充单测。
- **F-P2-07** `.gitignore` 未列 `.coverage`（本次评审运行 coverage 生成，已清理）；建议补 `.coverage`/`htmlcov/` 避免评审或 CI 产生未跟踪文件。
- **F-P2-08** MUT-16 被杀死是因为实现崩溃为 `AttributeError` 而非约定 provider 错误；建议为“real 无 Key”增加异常类型/错误码断言，提升测试精确性（不阻塞本次变异 100% 结论）。

---

## 5. 独立探针关键输出（原始摘录）

```text
[GRAPH-S1] nodes=16 main=12 aux=4 eq_const=True
aux_names=['needs_manual_education', 'question_supplement', 'rejected_hard_gate', 'repair_evidence'] missing_key_edges=[]
[STATE] missing=[]
[GRAPH-S2] nodes=12 eq_const=True fallback=True should_end_is_node=False missing_key_edges=[]
[THREAD] screen=screen:app-x:v1 v2=screen:app-x:v2
[A-03] in-a interrupted=True total=55.6 dims=11 scored=9 non_substr=[] profile_name='张伟'
[A-03] in-b interrupted=True total=52.0 dims=11 scored=9 non_substr=[] profile_name='李娜'
[R-08] interrupted=True total=None score_status=insufficient_evidence repair_calls=1 match_calls=1 flags=['optional_dim_zeroed:d08','optional_dim_zeroed:d09','insufficient_core:d03','evidence_repair_started:d03','evidence_downgraded:d03']
[HR-INVALID] interrupted=True status=awaiting_hr err={'code':'INVALID_RESUME','message':"非法 HR 决策: '直接通过吧'",'retryable':False,'ok':False} decisions=0
[HR-INVALID] retry_ok status=completed interrupted=False
[HR-NOREASON] interrupted=True code=INVALID_RESUME
[HR-REJECT] v1_thread=screen:app-rej:v1 v2_thread=screen:app-rej:v2 interrupted=True state_run_version=2 parent_run_id=screen:app-rej:v1
runs=[(1,'rejected_by_hr','screen:app-rej:v1',2),(2,'pending','screen:app-rej:v1',2)]
decisions=[('驳回','match_draft')]
old_resume=ThreadReadOnlyError code=RUN_READ_ONLY status=rejected_by_hr
v2_pass_status=completed old_report=True new_report=True
[HR-HOLD] hold_interrupted=True hold_status=awaiting_hr elim_status=rejected_by_hr elim_interrupted=False decisions=['待定','淘汰']
[HARD-GATE] assoc status=rejected_hard_gate interrupted=False calls_after={'extract_profile':2}
nodeg status=needs_manual_education interrupted=False
```

```text
DB probe: journal_mode=wal; foreign_keys=1; busy_timeout=5000; table_count=18; ux_config_items_current exists
dup_current_rejected UNIQUE constraint failed: config_items.kind, config_items.logical_key
fk_rejected FOREIGN KEY constraint failed
empty_span_rejected CHECK constraint failed: char_end > char_start
snapshot_update_rejected config_snapshots is append-only
```

```text
Config probe (run1): exit=0 inserted/versions/build_hash=be966c7b891ea6fb4a6a28e3ff44e119c959f1a3ecf9df4261b56b7712d5c86d invalidated=5 l2=disabled
Config probe (run2): exit=0 changed=false unchanged
Config probe (bad weights=99): exit=1 error=ConfigError: 11 维权重合计必须为 100，当前为 99; db_unchanged=true
```

```text
Mutation summary: killed=16/16 p0=16 total=16 (MUT-01..07,10,11,12,14,15,16,17,18,19)
```

---

## 6. 未验收声明

以下内容不在 M0-A 验收范围或本轮未独立验证，保持「未验收」：

| 项 | 原因 |
| --- | --- |
| 真实 LLM（OpenAI/DeepSeek/Qwen/Kimi）接入与真实网络行为 | M0-A 只要求 Mock/无 Key 显式失败；真实 Provider 网络调用未运行。 |
| 真实 Milvus / MinIO / Redis L2 / 飞书接入 | 按 Lead 范围澄清留 M1–M3；M0 未连接。 |
| FastAPI 接口、Vue3 前端、E2E 浏览器视觉 | M1–M3 才实施。 |
| `docs/ARCHITECTURE.md`、`docs/EVAL_REPORT.md` 等 M5 文档 | 待生成；README 已标未验收。 |
| 外部 GitHub 链接在线可达性复测 | 本轮未重测；范围属文档链路，非 M0-A 代码门。 |
| 全部 P0 之外的边界矩阵（CFG/DOM/LG/SK/MOCK/GD/SPK/SEC 中 P1/P2 项） | 本轮按 Lead 指令以 35 条 P0 + 硬门槛为主；P1/P2 边界用例只抽验与套件通过为准。 |
| 全新空虚拟环境冷启动重装复验 | 本轮用现有 `.venv` 跑 `uv sync --frozen`（Audited 71 packages）及离线 demo；未删除重建空 venv 重装依赖。 |

---

## 7. 签收判定与最小修复清单

**判定规则：** `docs/reviews/m0-acceptance-eval-plan-001.md` §6.4 要求“35 条 P0 全通过 + 硬门槛达标 + 独立探针一致 + 报告落盘并汇报”，否则不得写“通过”。

当前 35 条 P0 = 33 通过 + 2 未通过 → **不通过（当前不允许签收 M0-A）；M1 不得开工。**

代码与门禁本体已具备签收条件（pytest 322×2、覆盖率 88.37%/73.93%、变异 16/16、manifest 全 JSON、中文注释、独立探针、跨进程 kill→resume、config-sync/demo/离线均通过）。签收前最小修复 2 项：

1. **修复 P0-G9-3（文档诚实性）**：`README.md:477` 覆盖率改为行 88.37% / 分支 73.93%（注明综合 Cover 85.06%）；全仓现行描述中 `SqliteSaver` → `AsyncSqliteSaver`（README:508/537、ADR-001:21,31,42,73,120、MODULE:296,497、HTML:141,159,348,604）；同步更新 `scripts/check_docs_consistency.py` 加入负向检查。
2. **修复 P0-G9-4（仓库卫生）**：由 Lead 删除 `.tmp_learn/`（`probe_m0.py`）；验收 `test ! -e .tmp_learn`。

复核方式：P0-G9-3 用 grep/`check_docs_consistency.py` + 对照 `coverage json` 实测；P0-G9-4 用 `ls -la` / `git status --porcelain`。两项关闭后由 evaluator 出具窄复核记录；**M1 自窄复核通过并明确签收 M0-A 后方可开工**。

---

*评审人：evaluator（蓝军，华为味自批判式取证）；评审基线：HEAD `95e1e17`；评审范围仅 `docs/reviews/m0-review-002.md`；评审临时物 `data/_eval`、`.coverage` 及测试临时目录已在收尾清理；未修改业务代码/测试/配置/其它文档。*
