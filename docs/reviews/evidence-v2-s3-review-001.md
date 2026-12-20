# 证据 v2 / S3（`match-score@v0.2` + 共享校验 + 独立审计 + repair 闭环）候选-1 独立复评（001）

- 日期：2026-12-20
- 复评人：evaluator-2（蓝军独立复评）
- 候选附注 tag：`evidence-v2-s3-candidate-1` → `e49d34c`（父 `5914fcc`）
- 复评时 HEAD：`e49d34ccc60075f02e7d7f7c57516fc93002a7c9`；工作树 clean；未 push
- 写域：仅本报告；未改任何产品代码/测试/配置/既有文档；未读 `.env`、未联网、未用真实 LLM、未 kill 8000；临时物仅在仓库内 `data/_eval_s3_tmp/`，收尾已清理
- 结论词表：通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收

## 1. 结论摘要

**结论：变更请求。** P0=0，P1=1，P2=4。

| 复核项 | 结论 | 关键证据 |
| --- | --- | --- |
| `match-score@v0.2` 仅返回 id/status/score/confidence/gap/evidence_ids；quote/span 后端回填 | 通过 | Manifest `additionalProperties=false`；真实调用仅 1 次 match-score + 1 次 audit；篡改 quote/confidence 不影响总分（59.6）与 evidence_ids，`quote`/`char_start`/`char_end` 由后端回填 |
| 伪造/越槽位/跨维重复/d04 无量化/d10 院校证据全部拒绝 | 通过 | 探针：伪造 id→d01 miss；越槽位→`slot_field_not_allowed`；d04 无量化→`not_quantified`；d10 引院校→`degree_or_school_in_quote`；d02 与 d01 复用同句→d02 `insufficient_evidence`/score None/evidence_ids [] |
| repair 最多 1 次、只从已核验候选重选、原分/状态/gap/confidence 保留 | **变更请求（P1-1）** | 最多 1 次与原分/状态/gap/confidence 还原通过；但 repair 输出未按 `candidate_evidence_ids` 过滤，可引用其他维已有证据，导致其他维被降级、`score_status=insufficient_evidence`、`total=None`（见 §5） |
| 共享校验出现在 match_draft 初评 / repair 复验 / evidence_verify / blue_team_reflect 四处 | 通过（口径 P2-2） | 行为上初评、repair、蓝军复评结果均经 `validate_dimension_evidence` 校验；但显式调用仅 2 处（`_shared_validate_dimensions`/`_verify_and_downgrade`），依赖冻结边路由到 `evidence_verify`，非源码字面 4 处调用 |
| evidence-audit 独立调用、固定 5 键输入、阈值 0.6/0.75/0.9 只分流不改分、失败/超时显式 unverified、step_runs 14 键白名单 | 通过（口径 P2-1） | 输入恰 5 键（job/rubric_dims/dimensions/dimension_rules/evidence_catalog）；unsupported→reject、0.3→manual；bad_schema→`LLM_BAD_SCHEMA`、timeout→`LLM_TIMEOUT` 均 unverified 且不改分；`step_runs` audit 摘要恰 14 键且与 state 一致；audit 未写入 `report_json`/报告 API（见 §4 P2-1） |
| 模型加法字段/API 兼容、catalog 11 维映射、taxonomy 0.2.0、evidence_spans 仅最终引用幂等落库 | 通过 | taxonomy `evidence_dimensions` 恰覆盖 d01–d11，d10 仅 `education.major`；API 报告形状未变；resume-009 API：refs 11、DB span 13（多 profile `major`/`skills`）、全部唯一；无 catalog-only 落库 |
| 16 节点/冻结边未变；`resume-extract` 在 match_draft 开头；蓝军不重抽 | 通过 | `len(SCENE1_NODE_NAMES)==16`、scene1 契约 8 passed；蓝军探针 `extract_profile=1`、`resume_extract=1`、`match_scores=2`、`evidence_audit=1`、`blue_team_review=2`；二次复评仍走共享校验 |
| prompt_hash 双快照一致；real 无静默回退；Mock 输入感知 | 通过 | 5 模板 worktree 与 `git archive` 的 `read_text(encoding='utf-8')` 哈希逐一相同；real 无 key 抛 `ProviderConfigError`（S2 静态核对，未发起真实 LLM）；50 份 kit 50/50 |
| 默认 archive 47 项 `PERSONA_TAMPERED` 未扩大；断言无删弱；27 文件严格范围 | 通过（既有 P2-4） | 干净 archive 全量 `47 failed, 608 passed`，失败文件集合与 S2 基线一致；测试 diff 28 行删除均为显式版本/计数/v2 适配，无 skip/xfail/净删弱；无 S4/S5、legacy、settings.yaml、README/docs/前端/.env、新表、新图节点 |
| 独立门禁 | 通过 | 全量 655 passed；m0 322 / m1 88 / m2 63 / m3 11；S3 定向 55；scene1 8；golden strict PASS；check_docs PASS；diff-check rc0 |

## 2. 证据矩阵

| rule source | 对应文件/代码区域 | 验证方式 | 实际结果 | 结论 |
| --- | --- | --- | --- | --- |
| plan-002 §5.2；Lead-2 验收重点 1 | `app/skills/manifests/match-score/manifest.json`、`prompts/match-score.jinja2`、`app/skills/scenario1.py:618-736`、`app/services/evidence_validation.py` | 独立综合探针（`data/_eval_s3_tmp/probe_s3_eval.py`，`TamperProvider` 篡改 quote/confidence/evidence_ids） | 调用 `match_scores=1`、`evidence_audit=1`；基线 total 59.6/10 scored；quote/conf 篡改后总分与 evidence_ids 不变，quote/span 为原文回填；伪造 id 被共享校验转 miss | 通过 |
| plan-002 §5.2；Lead-2 验收重点 2 | `app/services/evidence_validation.py`、`config/rubrics/resume_taxonomy.yaml` | 直接构造维度/ev 规则调用 `validate_dimension_evidence` + 引擎负例 | 越槽位 `slot_field_not_allowed`；d04 无量化 `not_quantified`；d10 含院校 `degree_or_school_in_quote`；跨维同句使 d02 `insufficient_evidence`；伪造/非 catalog 不进 catalog | 通过 |
| plan-002 §5.3；Lead-2 验收重点 3 | `app/skills/scenario1.py:790-870`、`app/engine/graph.py:1005-1046`、`app/services/evidence_validation.py:328/365/396-397` | 独立 `probe_steal.py`（StealProvider 在 repair 返回另一维合法 evidence_id）；核对 restore 与候选集合 | 原分/状态/conf/gap 还原通过；repair 最多 1 次通过；**候选白名单未生效**：d01 取走 d02 证据后 d02 被降级、最终 total None（见 §5 P1-1） | **变更请求** |
| plan-002 §5.2；Lead-2 验收重点 4 | `app/engine/graph.py:784/798/966/268/284`、`app/engine/graph.py:1155`、`app/engine/graph.py:1005-1046` | 源码逐节点调用链 + 蓝军/repair 行为探针 | 显式调用 `validate_dimension_evidence` 仅 `_shared_validate_dimensions`（evidence_verify）与 `_verify_and_downgrade`（蓝军）；match_draft/repair 输出随后路由到 evidence_verify；蓝军二次复评验证经共享校验；无绕过 | 通过（P2-2 口径） |
| plan-002 §5.2/§5.4；Lead-2 验收重点 5 | `app/services/evidence_validation.py:84-105/209-260/455-530`、`prompts/evidence-audit.jinja2`、`app/engine/step_recorder.py:366/408-413` | 静态核对 + 独立探针四路径（不支持/低置信/bad_schema/timeout）+ step_runs 对比 | audit 固定 5 键输入；阈值 0.6/0.75/0.9；四种异常均不通过且不改分；step_runs audit 摘要 14 键，与 state 的 verdict/supported/confidence/checks_len/prompt_hash/rubric_version 一致；无 PII/quote/原文 | 通过（P2-1 口径） |
| plan-002 §5.3/§5.4；Lead-2 验收重点 6 | `app/domain/models.py`、`app/engine/graph.py:300-455`、`app/api/app.py:245-271`、`app/services/matching.py:342-347` | resume-009 真实 PDF API 探针 + 报告/DB 对比 | total 68.7、10 scored、taxonomy 0.2.0、extractor `resume-extract@1.0.0`；report refs 11；DB span 13 唯一（profile `major`/`skills` 两条）；API 形状未变；无新表 | 通过 |
| plan-002 §5.1；Lead-2 验收重点 7 | `app/engine/graph.py:753/850-890`、`app/engine/graph.py:998-1155`、`app/engine/state.py` | 图常量 + scene1 契约测试 + 蓝军探针 | 16 节点/冻结边通过；`resume-extract` 位于 match_draft 开头；蓝军不重抽、不重审，仅重跑 match-score 并走共享校验 | 通过 |
| plan-002 §5.1/§5.3；Lead-2 验收重点 8 | 5 个 `prompts/*.jinja2`、`app/providers/llm.py`、`app/providers/mock_engine.py` | worktree/archive 双快照 `read_text` 哈希；50 kit + resume-009 API | 5 模板哈希双快照一致；50/50 成功、unverified 0、fallback 仅 `resume-007-edge-short.docx`；real 未发起，静态无静默回退 | 通过（真实 LLM 未验收） |
| Lead-2 验收重点 9 | 27 文件 diff；tests 全部改动 | `git diff --name-only 5914fcc e49d34c`、逐文件测试 diff 审查、干净 archive 全量 | 范围 27 文件；无 S4/S5/legacy/settings.yaml/README/docs/前端/.env；测试 28 行删除均为显式计数/版本/技能名/新 v2 接口替换，无净删弱；archive 47 failed 集合与 S2 基线相同 | 通过（P2-4 既有） |
| Lead-2 门禁口径 | 仓库环境 | 自跑 compileall/全量/合同/S3 定向/golden/check_docs/diff-check/archive | 见 §3 | 通过 |

## 3. 独立门禁

环境：项目 `.venv`；`TMP`/`TEMP`/`TMPDIR` 指向仓库内 `data/_eval_s3_tmp/tmp`；显式清空 LLM/REDIS/MINIO/MILVUS/BGE/Meanshiya 相关 env；未读 `.env`。日志在 `data/_eval_s3_tmp/logs/`。

| 检查 | 实测结果 | 判定 |
| --- | --- | --- |
| `python -m compileall app scripts` | rc=0 | 通过 |
| 全量 `pytest -o addopts="" -q`（工作树） | **655 passed, 1 warning**，185.92s（唯一 warning 为既有 fitz FutureWarning） | 通过 |
| S3 定向 `tests/test_match_score_v2.py tests/test_evidence_v2_s2.py` | **55 passed**，9.03s | 通过 |
| M0 合同 `-m m0_contract` | 322 passed，333 deselected，53.08s | 通过 |
| M1 合同 `-m m1_contract` | 88 passed，567 deselected，1 warning，20.45s | 通过 |
| M2 合同 `-m m2_contract` | 63 passed，592 deselected，54.99s | 通过 |
| M3 合同 `-m m3_contract` | 11 passed，644 deselected，7.60s | 通过 |
| `tests/test_scene1_contract.py` | 8 passed，1.89s | 通过 |
| `scripts/validate_golden.py --strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` | 通过 |
| `scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）` | 通过 |
| `git diff --check 5914fcc e49d34c` | rc=0，无输出 | 通过 |
| `git status --short` | 空（报告落盘前） | 通过 |

干净快照：

| 快照 | 命令/场景 | 实测结果 | 判定 |
| --- | --- | --- | --- |
| 默认 archive | `git archive e49d34c` 解包到 `data/_eval_s3_tmp/archive` + S3 定向 | **55 passed**，11.80s | 通过 |
| 默认 archive | 同快照全量 `pytest -o addopts="" -q` | **47 failed, 608 passed**，195.44s | 既有 P2-4（未扩大） |
| 双快照 Prompt | worktree vs archive `Path.read_text(encoding='utf-8')` 哈希 | 5 模板逐一相同（match-score `1a1b1a26…`、evidence-audit `9ea3b446…`、resume-extract `fde65947…`、match-evidence-repair `50304c09…`、blue-team-review `c5be6cd9…`）；archive 原始字节因 `core.autocrlf=true` 为 CRLF，PromptLoader 走 `read_text` 归一化 | 通过 |

默认 archive 的 47 项失败精确落在与 S2 候选-2 干净 archive 基线相同的 11 个测试文件（共 47 项：`test_fresh_eval_api_concurrency` 1、`test_fresh_eval_fixes` 3、`test_interview_graph` 6、`test_m2_cli` 3、`test_m2_config_bundle` 4、`test_m2_interview_api` 4、`test_m2_interview_service` 9、`test_m2_personas` 10、`test_m2_skills` 4、`test_m3_api_contract` 1、`test_m3_interview_progress` 2）；错误为既有 `PERSONA_TAMPERED: personas/... 与 manifest 声明哈希不一致` 及下游断言，非 S3 新增、数量未扩大。根因仍是仓库 `core.autocrlf=true` 且 `.gitattributes` 未覆盖 `config/personas/**`、`prompts/**`，与 S2 复评已记录的 P2 相同。

## 4. 非阻塞发现（P2）

- **P2-1 `evidence-audit` 结果未进入 `report_json` / 报告 API**：`app/engine/step_recorder.py:366/408-413` 将 audit 摘要写入 `step_runs`，`app/engine/graph.py` 将完整结果写 `state.evidence_audit`；`app/domain/models.py` 的 `MatchReport` 无 audit 字段，`app/api/app.py:245-271 _report_summary` 未透传。已拍板方案 §5.4 的报告加法清单未列 audit，且“前端/API 形状不变”是约束，因此该实现可接受；但 Lead-2 验收口径写“audit 元数据与报告/API 一致”，当前只能确认 `step_runs` 摘要与 state 一致、分数与报告一致，报告本身无 audit。建议 S5 或后续小切片拍板：保持内部审计（仅 step_runs/state），或按 additive 字段把精简结果写入 report_json/API；本轮不阻塞。
- **P2-2 “四处共用校验”的源码字面与行为**：`validate_dimension_evidence` 的显式调用只有两处——`app/engine/graph.py:284 _verify_and_downgrade`（蓝军复评）与 `:798 _shared_validate_dimensions`（`evidence_verify` 节点，`:966` 调用）；`match_draft` 与 `repair_evidence` 节点自身不调用，依赖冻结边进入 `evidence_verify` 完成共享校验。探针证明初评、repair、蓝军输出都实际经过同一函数校验，无绕过路径；但与方案“四处调用同一函数”的字面表述不一致。建议在 plan/README 澄清为“初评/repair/蓝军均汇入 evidence_verify 同一共享校验；蓝军复评另经 `_verify_and_downgrade`”，或在 match_draft/repair 节点增加显式调用。
- **P2-3 旧 L2/DB bundle 升级需显式 `config-sync`**：taxonomy 由 `0.1.0` 升至 `0.2.0` 并新增 `evidence_dimensions`（`app/core/config.py:755-796` fail-closed 校验；`config_store` 未改，仍 5 项必需配置）。已存在的 S1/S2 L2 旧 bundle 不会自动刷新/补齐；若命中旧 L2，`_resume_bundle_inputs` 的 `load_dimension_rules` 抛 `EVIDENCE_RULES_INVALID` → 评分显式失败而非静默降级。部署升级流程必须执行 `config-sync`（S0/S1 已记录旧 L2 不自愈边界，非本候选缺陷）。
- **P2-4 默认 `git archive` 47 项 `PERSONA_TAMPERED`**：既有环境/仓库配置问题（见 §3），与 S2 基线一致、未扩大；本候选 5 个 Prompt 因 `read_text` 归一化双快照 hash 一致，但 archive 原始字节为 CRLF。建议后续单独 infra 切片为 `config/personas/**`、`prompts/**` 补 `.gitattributes -text`，不阻塞 S3。

## 5. P1-1 详情：repair-evidence 未强制候选白名单，可跨维盗取证据并改变总分

**规则要求**：Lead-2 验收重点 3 与已拍板 plan-002 §5.3 明确“repair 最多 1 次、仅从已核验候选重选、原 score/status/confidence/gap 保留”；`evidence_validation.py` 生成的每个 miss 已带 `candidate_evidence_ids`（`:328/:365/:396-397`，且 :397 排除已被其他维 claim 的 id）。

**复现**（`data/_eval_s3_tmp/probe_steal.py`，`StealProvider` 继承 `MockProvider`，日志 `data/_eval_s3_tmp/logs/probe_steal.log`，RC=0）：

1. 基线 `PII_RESUME` 评分 total=59.6、`score_status=scored`。
2. provider 让 d01 首次引用不存在的 `ev:forged:does-not-exist`，触发 d01 miss；repair 输入 `misses=[d01]`，d01 候选 12 个**不含** d02 合法证据 `ev:resume:app-steal-3:work_experience.responsibilities:115:137`（`victim_in_candidates=False`）。
3. `StealProvider` 在 repair 输出 d01 `evidence_ids=[d02 的 victim id]`，并故意篡改 `score=9.9/status=optional_missing/confidence=0.01/gap`。后端正确还原了 score/status/confidence/gap（探针确认），但没有按候选白名单过滤 `evidence_ids`。
4. 结果：d01 被装配上 d02 的原文 quote「2018-2023 后端开发工程师 星河」；随后共享校验按“跨维重复”把 **d02** 降级为 `insufficient_evidence`（score None，evidence_ids []）；最终 flags 包含 `insufficient_core:d02`、`evidence_repair_started:d01`、`evidence_downgraded:d02`；`repair_attempts=1`，**`score_status=insufficient_evidence`、`total=None`、`base_100=None`**（基线 59.6/scored 被改变）。

**代码根因**：

- `app/skills/scenario1.py:618-713 _normalize_dimensions_v2` 只校验 dimension id 属于 rubric、`evidence_ids` 为字符串数组，不接收候选白名单；`:790-870 _repair_evidence` 只做入参/输出 schema 归一与 score/status/confidence/gap 还原（`:855-862`），不校验候选。
- `app/engine/graph.py:1005-1046 repair_evidence` 只按 miss 维度 id 替换维度（`:1034-1038`），不筛 `evidence_ids`。
- `app/services/evidence_validation.py` 的全量校验按整个 catalog 校验槽位/内容/跨维去重，没有 miss 候选约束；因此 repair 可以拿到任意其他维证据，再靠跨维去重把原持有维打掉。

**为何 Lead-2 60/60 探针未发现**：`repair_tamper_total_equal` 对照的场景基线本身 `total=None`，没有暴露“repair 换走其他维证据导致分数状态变化”；建议补充“repair 返回非候选/跨维已用 evidence_id”的负例。

**修复建议（供 coder-2）**：

1. 在 `_repair_evidence` 中把每个 miss 的 `candidate_evidence_ids` 作为白名单传给归一/过滤逻辑：repair 返回的 `evidence_ids` 若不在该 miss 候选内（或不在当前 coder 的已核验候选内），丢弃该 evidence_id 或拒绝该维度修正；更严格可直接 fail-reject 该维度修正（保留原 miss，交由 evidence_verify 降级），避免“换证据”式洗分。
2. 同步在 `repair_evidence` 节点装配前过滤（或把候选白名单传入 `validate_dimension_evidence` 作为该维允许集合），确保即使 handler 被篡改也无法跨维取用；保留原分/状态/conf/gap 还原与 repair≤1。
3. 新增测试：repair 返回其他维已用 id、候选外 id、重复 id → 不得影响其他维分数/状态，d01 维持原 miss 降级；并重跑全量 655 + 干净 archive 定向 55。

## 6. 其他独立探针结果（通过项）

探针 `data/_eval_s3_tmp/probe_s3_eval.py`（Settings 直接构造，不调用 `load_settings`/`.env`）最终 **57/57 PASS**：

- **契约/Manifest**：`evidence-audit` order=9、prompt_version=`evidence-audit@v0.1`；`match-score`=`match-score@v0.2`；`match-evidence-repair`=`match-evidence-repair@v0.2`；3 个 manifest 的 `input_schema.additionalProperties=false` 且 required 正确；5 个 Prompt 哈希与 archive 一致；audit 阈值显式标注 heuristic（0.6/0.75/0.9）。
- **match-score 输入/输出隔离**：score 输入仅 job/rubric_dims/dimension_rules/evidence_catalog（5 键），无完整 PII 简历文本；audit 输入恰 job/rubric_dims/dimensions/dimension_rules/evidence_catalog 5 键，无原文/PII；repair 输入 5 键且无 `parsed_text`/原文（catalog 中为脱敏 quote）；audit dimensions 视图仅 6 键。
- **match-score 篡改**：TamperProvider 篡改 quote/confidence 不改总分（59.6）与 evidence_ids；后端 quote/span 来自原文。
- **audit 失败三路径**：`unsupported→reject`、`low 0.3→manual`、`bad_schema→unverified(LLM_BAD_SCHEMA)`、`timeout→unverified(LLM_TIMEOUT)`；四者均不改 total 与维度分；bad_schema 时 audit 摘要仅 14 键白名单。
- **repair 计数与还原**：核心负例 `repair_attempts=1` 后仍失败→d03 insufficient_evidence、total None、`score_status=insufficient_evidence`；直接 repair 保留原分/状态/conf/gap，复验主引用 `dim:d04` 通过（除 P1-1 的候选白名单缺口外）。
- **蓝军不重抽**：`PII_RESUME + MOCK_NEG_REFLECT`，`BlueTamperProvider` 使二次 match-score 注入伪造 evidence id；calls `{extract_profile:1, resume_extract:1, match_scores:2, evidence_audit:1, blue_team_review:2}`；二次复评被共享校验拦下（d01 `insufficient_evidence`、flags `insufficient_core:d01`/`evidence_downgraded:d01`），未调用 resume-extract/evidence-audit/repair。
- **50 份套件**：MockProvider 50/50 ok，unverified 0，catalog_total 2593，fallback 仅 `resume-007-edge-short.docx`。
- **resume-009 真实 PDF API**：`POST /api/upload` 201 → `POST /api/screen` 201 → `POST /api/applications/{id}/decision`（待定）200 `awaiting_hr`；report total 68.7、10 维 scored、taxonomy 0.2.0、extractor `resume-extract@1.0.0`、`match_draft` prompt_version `match-score@v0.2`、step_runs 8 节点；audit 摘要 `checks_count=3`、`confidence=0.82`、`verdict=pass`、`prompt_hash=9ea3b446...`、`status=verified`、`supported=true`、`threshold_band=medium`；step_runs 无 PII/quote/原文/bundle/catalog 泄漏。
- **落库**：API report refs 11、DB evidence_spans 13 条全部唯一，多出的 2 条为 profile `major`（218:266）/`skills`（1080:1128）；无 catalog-only 落库；step_runs 8 行，无新增表（18 表）。

## 7. 未验收边界与交接

- **真实 LLM / 联网**：本轮所有运行均 MockProvider，未使用真实 LLM、未请求外部服务；真实 LLM 的评分稳定性、audit 阈值调优（0.6/0.75/0.9 仅 heuristic，未做人工校准）**未验收**。
- **S4 人工标注与 golden 维度级期望**：`evidence_expectations` 未在仓库出现、无 S4 产物；本轮**未验收**。
- **S5 真实 A/B、S4/S5 耗时/命中率指标**：**未验收**；S4/S5 仍冻结。
- **多进程/多 worker、并发压测、生产 8000 服务重启**：未执行，**未验收**。
- **干净 archive 全量绿**：受既有 `PERSONA_TAMPERED` CRLF 问题影响，仍为未验收（P2-4，既有）。
- **修复 P1-1 后需复核**：候选-2 需独立复评确认候选白名单生效、补负例、无新范围扩张、全量 655 + archive 定向 55 通过。

## 8. 签收建议

**本轮不建议签收 S3（变更请求）**：除 P1-1 外，契约、评分篡改防护、共享校验行为、audit 阈值/失败路径、蓝军不重抽、16 节点冻结、API/落库、范围与门禁均通过；请 coder-2 修复 P1-1（repair-evidence 候选白名单）并补对应负例后提交 `evidence-v2-s3-candidate-2`，由 evaluator-2 窄复评。P2-1/P2-2 作为口径澄清项在 S5 或 README/plan 更新时统一处理；P2-3 纳入升级/部署 checklist；P2-4 维持既有 infra 追踪项。
