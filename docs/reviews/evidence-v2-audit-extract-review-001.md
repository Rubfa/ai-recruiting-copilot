# evidence-audit 摘出同步链路候选-1 独立复评报告（review-001）

## 0. 复评对象与边界

| 项目 | 值 |
| --- | --- |
| 候选 tag | `evidence-v2-audit-extract-candidate-1` |
| 候选 commit | `dff660ca41892ff574ef04e2f2fbf50664ede609`（下称 `dff660c`） |
| 父提交 | `49ec6ea`（audit-p0 签收 + README 收口；代码基线 `d6e9513`） |
| 历史基线 | S1/S2/S3 签收 tag 未动；S3 代码基线 `080db4a`；S4 未启动 |
| 候选变更 | 8 files, +222 / -137：`README.md`、`app/engine/graph.py`、`app/engine/step_recorder.py`、`tests/test_cli.py`、`tests/test_evidence_v2_s2.py`、`tests/test_graph.py`、`tests/test_m1_screen_cli.py`、`tests/test_match_score_v2.py` |
| 工作树 | clean（`git status --short` 为空）；`git diff --check 49ec6ea dff660c` rc=0；未 push、未改 tag |
| 写入范围 | 只新增本报告 `docs/reviews/evidence-v2-audit-extract-review-001.md`；不修改业务代码/测试/配置/README/既有归档 |
| 临时物 | `data/_eval_audit_extract_tmp/`（隔离门禁日志、干净 archive、独立探针）在交付前自清；不读/改 `.env`、不联网、不碰 8000 |
| 复评性质 | 单轮独立窄复评：核默认链路摘出、直调资产与覆盖保留、评分/证据无变化、README 守卫、范围与测试诚实性 |

本轮不扩 scope，不验收 S4 人工标注、真实 LLM/Redis/MinIO/Milvus/BGE 或 audit 阈值标定。

## 1. 结论

**通过（P0=0，P1=0，P2=3，均非阻塞）**；建议 lead-2 归档并签收，打 tag `evidence-v2-audit-extract-accepted`，按 lead 计划进入 S4。

- **摘出完成**：默认 `match_draft` 不再同步调用 `evidence-audit`；独立引擎探针调用计数恰为 `{extract_profile:1, resume_extract:1, match_scores:1, blue_team_review:1}`，`evidence_audit=0`；`state["evidence_audit"] is None`，`report_json` 无审计字段，默认 `step_runs` 8 行中 `match_draft` 仅记录 `resume-extract` + `match-score`，无 `evidence_audit` 摘要。
- **资产与唯一裁判保留**：registry 仍 9 个 Skill（含 `evidence-audit`），manifest/prompt/handler/阈值常量/SKILL/单测均在；5 个 Prompt 文本归一化 hash 与 S3 基线一致；16 节点/冻结边契约通过；`validate_dimension_evidence` 未改动，仍为默认链路唯一证据裁判。
- **评分/证据无变化**：基线 total **59.6 / scored**，11 维中 9 个 scored 维（d08/d09 为 optional_missing）、10 条 `evidence_refs`、12 个 `state.evidence_ids`；维度 quote/span/`evidence_ids` 字段与 `span.field=dim:<id>` 回填一致；`repair`、蓝军、降级、落库白名单与去重逻辑未动。
- **直调能力与覆盖保留**：通过 `_direct_audit` 显式调用仍返回完整 10 键评分卡（supported/confidence/checks/reason/rubric_version/verdict/threshold_band/thresholds/heuristic/threshold_note）、5 键 LLM 输入、不改分；低置信 `manual`、不支持 `reject`、坏 schema `LLM_BAD_SCHEMA`、超时 `LLM_TIMEOUT` 的 fail-closed 覆盖均迁到显式直调用例；无删除弱化（测试函数 673→674，仅新增 1 项默认零调用测试）。
- **门禁全绿**：独立全量 **674 passed, 1 warning in 193.55s**；定向 81 passed；m0 322 / m1 88 / m2 63 / m3 11 / scene1 8；golden strict PASS；check_docs PASS；默认 `git archive` 定向 4 文件 **153 passed**；自建探针 **51/51**。

## 2. 摘出实现与边界核对

| 核对点 | 证据 | 结论 |
| --- | --- | --- |
| 默认调用链移除 | `app/engine/graph.py:883,900` 返回 `"evidence_audit": None`；全文件已无 `_audit_state_from_result`、`audit_payload`、`audit_res`、`audit_state` 与 `evidence-audit` 调用；`_shared_validate_dimensions` 与 `validate_dimension_evidence` 未改 | 通过 |
| 默认 `step_runs` 无审计摘要 | `app/engine/step_recorder.py:361-364` 仅在显式存在 `result["evidence_audit"]` 时写 14 键白名单摘要；默认引擎 `step_runs` 8 行中 `match_draft` 的 `result` 无 `evidence_audit` 键、无 PII/quote/parsed/profile/catalog；显式摘要白名单与截断覆盖保留 | 通过 |
| 审计资产零改动 | 8 文件范围外零 diff；9 个 manifest、`evidence-audit` handler、`prompts/evidence-audit.jinja2`、`EVIDENCE_AUDIT_*` 常量、`app/skills/scenario1.py` 均未改；5 个 Prompt 归一化 hash 与 S3 基线一致（见 §4） | 通过 |
| 直调输入输出契约 | 独立探针 `_direct_audit`：`SkillResult.ok=true`；audit 恰 10 键；LLM 请求 5 键（job/rubric_dims/dimension_rules/dimensions/evidence_catalog）；dimensions 视图 6 键；UNTRUSTED catalog 带脱敏 quote、无原始 PII/`parsed_text`/`llm_redacted_text`；`evidence_refs=[]`、dims 分数不变 | 通过 |
| 异常/阈值路径 | 直调探针：低置信 0.3→`manual`、`supported=false`→`reject`、坏 schema→`LLM_BAD_SCHEMA`、超时→`LLM_TIMEOUT`，均不改维度分/总分；阈值 `0.6/0.75/0.9`、`heuristic=true` 与 `AUDIT_THRESHOLD_NOTE` 保留；`test_audit_threshold_is_explicitly_marked_heuristic` 未改 | 通过 |
| 复核服务/改分配置未动 | `app/skills/scenario1.py`、`app/services/evidence_validation.py`、taxonomy、config、settings、frontend、prompts、personas 零 diff；`graph.py` 仅摘除 audit 同步链 | 通过 |
| 图拓扑 | 16 个节点与冻结边契约测试通过（`tests/test_scene1_contract.py` 8 passed）；无新增节点/边 | 通过 |
| 证据/评分/蓝军/维修不变 | 探针：默认 total 59.6/scored；11 维（9 scored + 2 optional_missing）中 scored 维度 quote/span/evidence_ids 完整；`MOCK_NEG_REFLECT`：`resume_extract=1`、`match_scores=2`、audit=0；core 负例 repair=1→d03 降级、total=None；optional 负例→d08 optional_missing/0.0、total 59.6；直接 repair 篡改被还原为原 score/status/confidence/gap | 通过 |
| 落库范围 | 探针 HR 通过后 `evidence_spans` 落库集合 = state 最终 `evidence_ids`（含 profile 2 条）；无伪造/候选外 ID；`audit` 不进入 report/API | 通过 |
| 50 kit | 独立探针 50/50 解析成功、catalog 总计 2593、unverified 0、无 audit 调用；仅既有无目录条目 `resume-007-edge-short.docx` 保留 fallback 标注 | 通过 |

说明：`state.evidence_audit` 字段与 key 仍保留并显式置 `None`，未删除 `ScreeningState` 字段；`evidence-audit` 只从默认同步链摘出，不删除 Skill 资产，属于向后兼容的加法式收敛。

## 3. 测试诚实性与断言迁移核对

| 测试文件 | 变更前/后函数数 | 核对结果 | 结论 |
| --- | --- | --- | --- |
| `tests/test_cli.py` | 6 / 6 | calls 期望中移除 `evidence_audit`，保留其余 skill 调用断言 | 通过 |
| `tests/test_graph.py` | 14 / 14 | 三处 audit 计数/断言移除，其余节点/边/状态断言保留 | 通过 |
| `tests/test_m1_screen_cli.py` | 4 / 4 | 必需/允许调用集合移除 audit，其他断言保留 | 通过 |
| `tests/test_evidence_v2_s2.py` | 17 / 17 | 默认 `skills` 改为恰 `{resume-extract, match-score}`，断言 `state.evidence_audit is None` 且 `md_out["result"]` 无 `evidence_audit`、无 `"evidence-audit"` 字符串；API/落库/refs 断言保留且仍通过 | 通过 |
| `tests/test_match_score_v2.py` | 18 / 19 | 旧审计行为（低置信/不支持/坏 schema/超时/不篡改分数/评分卡/输入隔离）迁移为 `_direct_audit` 显式直调；新增 `test_default_match_draft_does_not_invoke_evidence_audit:1155`；`test_step_runs_audit_whitelist_and_no_pii_or_quote:1015` 保留显式摘要 14 键覆盖；`test_s3_manifest_prompt_and_primary_skill_contract` 与阈值测试未改 | 通过 |
| 全 tests diff | — | 无 skip/xfail；删除 45 条断言、新增 63 条；除 audit 域外删除仅 5 处 `_run_engine` 双变量解包改写，无等价覆盖丢失或放宽 | 通过 |

未发现为通过而删除需求、放宽测试、改评分器或伪造证据的改动。

## 4. 独立门禁与静态核对

| 检查 | 命令/证据 | 观察结果 | 判定 |
| --- | --- | --- | --- |
| 编译 | `.venv/Scripts/python.exe -m compileall -q app tests` | rc=0 | 通过 |
| 独立全量 | `.venv/Scripts/python.exe -m pytest -o addopts="" -q` | **674 passed, 1 warning in 193.55s**（warning 为既有 fitz） | 通过 |
| 定向（5 个候选测试文件 + README 守卫） | 同解释器，`tests/test_cli.py tests/test_graph.py tests/test_m1_screen_cli.py tests/test_match_score_v2.py tests/test_evidence_v2_s2.py tests/test_m0_contract.py::test_readme_status_is_honest` | **81 passed in 42.99s**（`test_readme_status_is_honest` 实跑收集 674 并相等；README 674 当前状态通过） | 通过 |
| 契约标记 | `-m m0_contract/m1_contract/m2_contract/m3_contract` | m0 **322 passed**（352 deselected，53.97s）；m1 **88 passed**（586 deselected，19.09s）；m2 **63 passed**（611 deselected，53.58s）；m3 **11 passed**（663 deselected，8.16s） | 通过 |
| 场景一契约 | `tests/test_scene1_contract.py` | **8 passed in 1.83s** | 通过 |
| golden strict | `scripts/validate_golden.py --strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` | 通过 |
| 文档一致性 | `scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）` | 通过 |
| diff 卫生 | `git diff --check 49ec6ea dff660c` | rc=0 | 通过 |
| 默认干净归档定向 | `git archive dff660c` + 4 个报告相关测试文件（`test_match_score_v2/test_evidence_v2_s2/test_m1_prompt_wiring/test_skill_manifests`） | **153 passed in 10.06s** | 通过 |
| Prompt 双快照 | worktree vs archive 用 `read_text(encoding="utf-8")` 归一化后 sha256 | 5 模板全同：match-score `1a1b1a2662319029`（2300 字符）、evidence-audit `9ea3b4463dcd426f`（1938）、resume-extract `fde65947887a2f78`（3523）、match-evidence-repair `50304c09cbe8400c`（2057）、blue-team-review `c5be6cd9f9899536`（1007）；archive raw bytes 因既有 `core.autocrlf` 为 CRLF（仅字节数差异，非内容变更） | 通过 |
| 范围 | `git diff --name-only 49ec6ea dff660c` | 恰 8 文件；无 config/prompts/personas/settings/frontend/.env/数据库迁移/S4/S5 改动 | 通过 |
| 工作树 | `git status --short` | 空 | 通过 |

### 4.1 自建独立探针

探针文件 `data/_eval_audit_extract_tmp/probe_audit_extract.py`（`.venv/Scripts/python.exe` 运行，`Settings(llm_mode="mock", ...)` 显式构造，不读 `.env`，隔离临时 SQLite；输出 `probe_audit_extract.json/.out`，临时目录已清理）：**51/51 PASS，rc=0**。

覆盖与结果：

- **默认链路**：total 59.6/scored；11 维分数与基线一致（9 scored、d08/d09 optional_missing 0）；调用计数无 `evidence_audit`；state audit 为 None；report 无 audit；`match_draft` step 行仅 2 个 skill；step_runs 8 行、无 PII/quote/parsed/profile/audit 字段；evidence_refs 10、state evidence_ids 12。
- **直调**：`_direct_audit` 成功 1 次、audit 10 键、LLM 输入 5 键、dim view 6 键、catalog 5 键（无 PII/原文）、不改分；低置信/不支持/坏 schema/超时 4 路行为正确且均不改分；默认链路即使 Provider 返回 `MOCK_NEG_AUDIT_BAD_SCHEMA` 也不触发 audit。
- **维修与蓝军**：core 负例 repair=1、d03 降级、total=None；optional 负例 repair=1、d08 optional_missing 0、total 59.6；直接 repair 篡改字段被还原；蓝军 `MOCK_NEG_REFLECT` 下 `resume_extract=1`、`match_scores=2`、`audit=0`。
- **资产/图/kit**：registry 9 Skill、manifest match-score@v0.2/evidence-audit@v0.1、16 节点与所需边；50 kit 50/50、catalog 2593、unverified 0、仅有目录缺失的 short.docx fallback；evidence_spans 落库白名单与 state 一致。
- **显式 step 摘要**：`_summarize_result` 对显式 audit 结果输出 14 键白名单（status/supported/confidence/verdict/rubric_version/threshold_band/heuristic/checks_count/prompt_version/prompt_hash/model/mode/error_code/error_message），无 reason/checks 原文/quote/PII。

## 5. P2 / 非阻塞观察

- **P2-1（默认可见性收敛，符合本轮摘出目标）**：默认 `state["evidence_audit"]` 为 `None`，默认 `step_runs` 无审计摘要；`report_json`/API 本来就没有 audit 字段，本轮未新增。若后续需要运营侧查看独立审计结果，需要显式直调入口或 S5 另行拍板，不属于本轮缺口。
- **P2-2（显式直调失败语义变为 `SkillResult` 错误）**：原 `_audit_state_from_result` 会把失败映射成 `state` 的 `unverified` 结构（含 error_code/error_message）；摘出后默认链路不再执行它，显式直调 handler/registry 失败时返回 fail-closed 的 `SkillResult.error`（`LLM_TIMEOUT`/`LLM_BAD_SCHEMA`/`LLM_BAD_JSON`）。旧测试已迁移为显式断言错误码且不改分，行为符合“不静默、不改分”；离线调用方需要检查 `SkillResult.ok`。`_direct_audit` 的 4 路探针已覆盖（timeout/bad schema 返回 error；low/unsupported 返回正常 audit 的 manual/reject，不改分）。
- **P2-3（无 CLI/HTTP 公开入口）**：“离线/显式直调”目前通过 Python registry/handler（`_direct_audit` 覆盖）实现，没有新增 CLI 子命令或 API 路由；若需要非开发者命令行/HTTP 调用，应另立增量需求。
- **既有环境边界（非本候选引入）**：默认 `git archive` 全量仍受 `core.autocrlf=true` 影响，历史基线为 47 项 `PERSONA_TAMPERED` 及下游；本轮独立跑的是默认 archive 的 4 文件 **153 passed**，未独立重跑 archive 全量；Prompt 归一化 hash 双快照一致，评分/证据不依赖 personas。

## 6. 未验收边界

- 未在真实 LLM/真实网络下运行 `evidence-audit` 直调或默认链路的真实时延/成本；`0.6/0.75/0.9` 阈值仍是启发式、未校准。
- 未运行 S4 人工标注/真实样本、S5 真实 A/B；未执行真实 Redis/MinIO/Milvus/BGE、浏览器 E2E、多进程/多 worker 并发验收。
- 未独立重跑默认 `git archive` 全量（仅定向 153）；既有 47 项 `PERSONA_TAMPERED` 基线不因本候选改变。
- 未验证 Python 3.10 以外版本、macOS/Linux 路径、旧 8000 服务重启（8000 未动）；未 push、未修改任何 tag。

## 7. 签收建议

候选范围严格限定为 8 文件，默认同步审计已摘出且评分/证据/去重/降级/repair/蓝军/落库行为不变，审计资产与显式直调覆盖完整保留，README 守卫与全量门禁（674 passed）全绿；P0=0、P1=0，3 条 P2 均为收敛/显式调用/既有环境边界，不影响签收。建议 lead-2 归档本报告并签收 `evidence-v2-audit-extract-candidate-1`，打 tag `evidence-v2-audit-extract-accepted`，随后按 lead 计划启动 S4。
