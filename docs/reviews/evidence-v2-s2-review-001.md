# S2 独立窄复评：resume-extract Skill / 模板资产 / ResumeEvidenceBundle（001）

- 日期：2026-12-20
- 评审人：evaluator-2（蓝军，只读独立复评）
- 候选附注 tag：`evidence-v2-s2-candidate-1` → `f6e3980`（父 `1df0b46`，S1 已签收基线）
- 复评基线：`f6e3980`（工作树 clean；`git diff --stat 1df0b46 f6e3980` = 24 files +3938/-15；未 push）
- 写域：仅新增本文件 `docs/reviews/evidence-v2-s2-review-001.md`；未改代码/测试/既有归档/README/settings/脚本
- 方式：不联网、不读 `.env`、不用真实 LLM；使用独立 MockProvider、隔离临时库与仓库内 `data/_eval_s2_tmp` 临时目录（已清理）；8000 实例未触碰
- 结论口径：通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收

## 一、结论

**总体结论：变更请求（P0=0 / P1=2 / P2=4）；不建议按当前候选签收 S2，不建议启动 S3。先修复两个 P1 并提交新候选窄复验。**

| 编号 | 级别 | 发现 | 处置建议 |
| --- | --- | --- | --- |
| P1-1 | 阻断（可复现性） | 干净 `git archive` 快照下模板资产按 CRLF 检出，字节 sha256 变为 `43ff3cdc…`，与 manifest 行 19 冻结的 `43f7585d…` 不一致；干净快照 `tests/test_evidence_v2_s2.py` **3 failed / 22 passed**（tests:220、605、1144） | 修 `.gitattributes`（如 `app/skills/assets/** -text`），重跑干净 archive 复验；当前工作树测试通过不能覆盖此问题 |
| P1-2 | 阻断（契约缺口） | `evidence_spans` 只落 `report.evidence_refs`（dims + gate），**未落 `profile.source_spans` 白名单内 span**；`state.evidence_ids` 比 `report.evidence_refs` 多 `major`、`skills`；与 plan-002 行 180 及 Lead 验收项 7「dimensions + hard_gate/profile 白名单」不符 | 见 §五 P1-2；同时修正锁定旧行为的 tests:1103-1104 |
| P2-1 | 非阻塞（契约细化） | `resume-extract` manifest 的 `input_schema` 缺少 `additionalProperties:false`（`output_schema` 行 54 有）；探针传额外 `job` 字段校验通过，但 handler/LLM 输入已隔离，未泄漏 job | 补 `additionalProperties:false` + 负例 |
| P2-2 | 非阻塞（质量风险） | 覆盖守恒只验证「章节分区覆盖全文」，不发现「已知类别章节被 LLM 整节省略」：23 字技能节 + 全槽 `present=false` 被接受，`coverage_ok=true`、`verified=0`、无 gap 标记 | S4 加指标/flag；不在 S2 扩代码 |
| P2-3 | 非阻塞（ID 可读性） | `basic_info` 的 `field` 为自由文本；探针 `field="邮箱:主."` 生成 `ev:doc-edge-id:basic_info.邮箱:主.:8:27`，含分隔符 `.`/`:` 有歧义；当前无代码拆分 ID，不影响查找 | 限制字段枚举/转义或文档说明；加边界断言 |
| P2-4 | 非阻塞（元数据） | `evidence_map` 对未匹配 catalog 的 dim span 按章节近似映射 slot（探针 `{slot:"publications", field:""}`），与函数注释「slot/field 可为空」不一致；仅审计元数据，不参与评分 | 统一实现与注释/断言 |

非阻塞观察：① 一次 LLM 调用发送全部 sections，符合 plan-002 §5.1 与已批 Q3「首轮 +1 次调用」，不阻断；长简历输出截断风险留 S4 实测。② 模板 JSON、domain 常量、taxonomy 三处字段定义仍靠测试/评审对齐；manifest `asset_sha256` 未在运行时 fail-closed 强校验，建议 S4/S5 加单源守卫。

## 二、逐项验收断言结果

| # | 验收项 | 结论 | 独立证据 |
| --- | --- | --- | --- |
| 1 | 契约：manifest order=8/purpose=resume_extract/prompt_version/asset_sha256；输入仅脱敏章节+模板；Prompt UNTRUSTED；模板 12 槽/9+1 分类 | 通过（P2-1 另列） | `app/skills/manifests/resume-extract/manifest.json` order=8、prompt_version=`resume-extract@v0.1`、asset_sha256=`43f7585d…a2f`（与当前工作树 `resume_template_sha256()` 一致）；prompt 含 `<<<UNTRUSTED_DOCUMENT>>>`、输出不要求 offset；探针 LLM 输入键恰 `["doc_id","sections","template_schema"]`，无 job/整篇原文；模板 11 槽 + extra_sections + extraction_meta，basic_info 无 field |
| 2 | 图：16 节点/边冻结；`resume-extract` 在 `match_draft` 开头；extract 失败显式 ERROR 不产报告；`rerun_from=match_draft` 同入口；蓝军复用不重抽；Mock 输入感知、real 无静默回退 | 通过 | `scene1_contract` 8 passed；API 探针 `match_draft` skills=`[resume-extract, match-score]`；结构失败 API 201 但 `status=error`、GET report 404 `REPORT_NOT_FOUND`、`match_reports=0`、step_runs 止于 `persist_and_notify`；蓝军探针 calls=`{extract_profile:1, resume_extract:1, match_scores:2, blue_team_review:2}`（不重抽）；`tests/test_evidence_v2_s2.py` 25 passed（含输入感知、负例 marker、结构失败、API 契约）；`_after_ingest` 仍按 `rerun_from=="match_draft"` 回 `match_draft` |
| 3 | 章节/回验：taxonomy 9 类/别名/fallback/忽略标题/覆盖守恒/双视图；章节内定位禁全文 find；跨章节拒绝；extra_sections 后端补齐 | 通过 | S1 回验基线 + S2 测试 `test_locate_quote_is_section_scoped_and_maps_whitespace_and_redacted_view`、`test_extract_and_validate_*` 通过；`resume-009` 7 节 extra=0；`resume-007-edge-short.docx` fallback `其他`；50 份 kit `fallback_docs=[resume-007-edge-short.docx]`、`evidence_total=1327`、`unverified_total=0` |
| 4 | 证据 ID 兼容：`ev:{doc_id}:{field}:{start}:{end}`（basic_info=`basic_info.{field}`）；旧 extract_profile ID 不变；field 边界安全评估 | 通过（P2-3 边界另列） | `app/services/resume_evidence.py` 目录 ID 与 `app/services/matching.py:131-132` 同格式；旧 `ev:doc-1:education:…` 测试通过；PII 探针 catalog/报告/span 均使用 `ev:{doc}:…` 且无解析失败；`basic_info` 探针生成 `ev:doc-edge-id:basic_info.邮箱:主.:8:27` 但全仓无按冒号拆 ID 的消费者，列为 P2-3 |
| 5 | 报告/state：report_json 加法元数据不破坏 API/UI；state.evidence_ids 与 catalog/report 一致；d01~d11 映射一致 | 通过（state 与 report refs 差异见 P1-2） | `resume-009` API：schema/template/extractor/taxonomy 版本、`catalog_dimension_map=6`、`evidence_map=59`、`dimension_evidence_ids=10`、`evidence_refs=11`；PII 探针 `dimension_evidence_ids` 键 9 个（d08/d09 无 span）、`evidence_map_covers_refs=true`；旧字段与前端类型未改；但 `state.evidence_ids=12` vs `report.evidence_refs=10` 的差集即 P1-2 |
| 6 | 审计脱敏：step_runs 白名单仅 metadata；无 quote/items/parsed_text/原文/PII；PII 不进 output_json/error | 通过 | PII 探针 API step_runs 8 行：`pii_leak=[]`、`forbidden_keys=[]`；`aggregate_score` 摘要 20 keys 无 quote/items；结构失败 error 仅 `resume_extract_failed:RESUME_EVIDENCE_SCHEMA_INVALID:…`，无姓名/手机/邮箱；`_summarize_result` 白名单测试通过 |
| 7 | `evidence_spans`：仅最终引用 span（dims + gate/profile 白名单）幂等；不全量 catalog；FK/合成 doc 跳过；失败不破坏报告；重跑幂等 | **未通过** | dims+gate 幂等/合成 doc/失败恢复均通过（见 §四），但 `profile.source_spans` 中 `major`/`skills` 未落库，与 plan-002 行 180 / Lead 项 7 不符 → P1-2 |
| 8 | 真实端到端：50 份 kit 走 parse_file + Mock `resume-extract`；resume-009 API 全链路 | 通过（Mock 边界） | kit **50/50 成功**、fail=[]、fallback 仅 007、evidence_total=1327、unverified=0、sections_total=280、extra=1；resume-009 API 7 节/46 verified/0 unverified/11 refs/11 span rows/stored_equals_refs=true；未用真实 LLM |
| 9 | 回归门禁：compileall、full、S2 定向、m0-m3、golden、check_docs、diff --check；clean archive 快照复跑 | 当前工作树通过 / **干净快照未通过** | 见 §三；clean archive `3 failed / 22 passed`（P1-1）；当前工作树 full **624 passed** |
| 10 | 文档/状态与未验收边界 | 通过（未夸大） | README 仍写「S1 已签收、S2 进行中」；diff 无 README/PROJECT_PLAN/docs/settings/frontend/`.env`；未验收边界见 §六 |

## 三、独立门禁原始输出摘要

执行环境：项目 `.venv`，`TMP/TEMP/TMPDIR` 指向 `data/_eval_s2_tmp/tmp`；脚本/日志在 `data/_eval_s2_tmp/`（已清理）；`conftest` 置空外部服务 env；未读 `.env`。

| 检查 | 命令/范围 | 实测结果 | 判定 |
| --- | --- | --- | --- |
| 编译 | `python -m compileall app scripts` | rc=0 | 通过 |
| 全量 | `pytest -o addopts="" -q` | **624 passed, 1 warning in 170.89s**（warning 为既有 fitz FutureWarning） | 通过 |
| S2 定向 | `pytest -o addopts="" -q tests/test_evidence_v2_s2.py` | **25 passed in 2.09s** | 通过 |
| 场景1冻结契约 | `tests/test_scene1_contract.py` | 8 passed in 1.78s | 通过 |
| m0_contract | marker `m0_contract` | 322 passed, 302 deselected, 52.04s | 通过 |
| m1_contract | marker `m1_contract` | 87 passed, 537 deselected, 18.06s | 通过 |
| m2_contract | marker `m2_contract` | 63 passed, 561 deselected, 52.69s | 通过 |
| m3_contract | marker `m3_contract` | 11 passed, 613 deselected, 7.22s | 通过 |
| 黄金集 | `python scripts/validate_golden.py --strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` | 通过 |
| 文档一致性 | `python scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）` | 通过 |
| diff 卫生 | `git diff --check 1df0b46 f6e3980`；`git status --short` | rc=0；worktree clean | 通过 |
| 提交范围 | `git diff --stat 1df0b46 f6e3980`、`--name-only` | 24 files +3938/-15；无 README/PROJECT_PLAN/docs/settings/前端/`.env`；无 S3（match-score@v0.2/repair/evidence-audit）、无 legacy | 通过 |
| **干净快照复跑** | `git archive f6e3980` 解包到独立目录后跑 `pytest -o addopts="" -q tests/test_evidence_v2_s2.py`（同 venv/TMP） | **3 failed, 22 passed in 2.12s**；失败：`test_resume_extract_manifest_asset_and_prompt_contract`(tests:220)、`test_resume_extract_handler_input_isolation_and_input_aware_mock`(tests:605)、`test_api_resume_evidence_pipeline_metadata_audit_and_evidence_spans`(tests:1144)，均为 `43f7585d… != 43ff3cdc…` | **未通过（P1-1）** |

注：Lead-2 提供的「S2 定向 193 passed」是更宽定向集合；本复评的 S2 单文件为 25 passed，全量 624 passed 覆盖其余；两者不冲突。

## 四、独立探针结果（MockProvider + 隔离库，不读 `.env`）

探针脚本：`data/_eval_s2_tmp/probe_s2_eval.py`、`probe_state_failure.py`（输出 JSON 与工作目录均在 `data/_eval_s2_tmp/`，结束后已清理）。1600 字以内的结论如下：

| 场景 | 实测结果 | 判定 |
| --- | --- | --- |
| 静态契约 | manifest names=8、order=8、prompt_version=`resume-extract@v0.1`、asset_sha256 与工作树一致；**`input_schema.additionalProperties=<absent>`**；output_schema 有 `additionalProperties:false`；prompt UNTRUSTED 计数=1，无 offset 输出要求；模板 `top_level_fields=15`（含 extra_sections/extraction_meta，不含额外 extractor_version） | P2-1；其余通过 |
| schema 额外字段 | 合法 payload 与带额外 `job` 的 payload 均 `validate_payload=[]`；invoke 仍成功；LLM 输入键仅 `doc_id/sections/template_schema`，无 `JOB-SECRET` | P2-1（未泄漏） |
| 空白/双视图/跨章 | 同句在两节：work 节命中偏移 ≠ 全文首次出现；跨章引文拒绝；空白折叠引文映射回含换行原文；脱敏 `姓名：**` 映射回原文 `李雷` 偏移 | 通过 |
| 覆盖边界 | 23 字技能节 + 已知类别整节省略（全槽 `present=false`、`extra_sections=[]`）→ `extract_and_validate` 接受，`coverage_ok=true`、`covered=total=23`、`extra_count=0`、`verified=0`；篡改 `section.text` 仍被接受（未校对 `sec.text==parsed_text[start:end]`） | P2-2 / 硬化建议 |
| basic_info 边界 | `field="邮箱:主."` → catalog ID `ev:doc-edge-id:basic_info.邮箱:主.:8:27`，无异常 | P2-3 |
| fallback 元数据 | 无 catalog 的 dim span 落在 `publications_patents` 节 → `evidence_map` 得到 `{slot:"publications", field:""}`，与函数注释「slot/field 可为空」不一致 | P2-4 |
| API resume-009 | 7 节（基本信息/教育背景/工作经历/项目经历/专业技能/开源与自驱/自我评价）、extra=0、verified=46、unverified=0、refs=11、catalog_dim_map=6、evidence_map=59、dimension_evidence_ids=10、span_rows=11、stored_equals_refs=true、step_runs=8；HR「待定」HTTP 200→awaiting_hr | 通过 |
| API PII 简历 | refs=10、span_rows=10、stored_equals_refs=true、step_runs=8；`match_draft` skills=`[resume-extract, match-score]`；resume-extract meta ok=true/mode=mock/tokens=2290/latency≈4.5ms；step_runs `pii_leak=[]`、`forbidden_keys=[]`；aggregate 摘要 20 keys 无 quote/items；dimension_evidence_ids 覆盖 9 个有 span 维度（d01~d07、d10、d11，d08/d09 optional 无 span）；重复 `save_evidence_spans` 两次返回 0；`config_items=5/config_snapshots=1`；18 张既有表无新增 | 通过（P1-2 除外） |
| 结构失败（`MOCK_NEG_EXTRACT_BAD_SCHEMA` + PII） | API 201、`status=error`；report 404；`match_reports=0`；step_runs 5 节点止于 `persist_and_notify`；error 无 PII；step_runs `pii_leak=[]`、`forbidden_keys=[]` | 通过 |
| 50 份合成 kit | `parse_file` + `build_llm_redacted_text` + `registry.invoke("resume-extract")`：**50/50 成功**、fail=[]、fallback_docs 仅 `resume-007-edge-short.docx` labels=["其他"]、evidence_total=1327、unverified_total=0、sections_total=280、extra_sections_total=1 | 通过（Mock） |
| state vs report | 直调 ScreeningEngine（PII）：`state.evidence_ids=12` = 3 profile spans（`degree_level:67:93`、`major:67:93`、`skills:310:360`）+ 9 dim spans；`report.evidence_refs=10` = 9 dims + degree_level gate；`state_equals_refs=false`；差集 **`[ev:resume:probe:major:67:93, ev:resume:probe:skills:310:360]`**；`_final_referenced_spans` 只返回 10 个 | **未通过（P1-2）** |
| 蓝军复用 | PII + `MOCK_NEG_REFLECT`：calls=`{extract_profile:1, resume_extract:1, match_scores:2, blue_team_review:2}`（复评不重抽）；`reflection_triggered=true`、`re_evaluated=true`、`resolved=false`；bundle/meta 仍在，`section_count=7`、extra=1、verified=17 | 通过 |
| evidence_spans 失败注入 | 首次 POST 决策（待定）注入 `save_evidence_spans` 抛错 → HTTP 409 `SCREENING_NOT_ACTIONABLE`（message=injected span write failure，retryable=false）；失败后 DB：match_reports=1、evidence_spans=0、hr_decisions=1、screening_runs=1；恢复后同决策重试 → HTTP 200 awaiting_hr；重试后 evidence_spans=10（=report refs）、stored_equals_refs=true、hr_decisions=1 | 通过（dims+gate 幂等与失败恢复） |

## 五、发现细节与修复要求

### P1-1：模板资产在干净快照按 CRLF 检出导致冻结 hash 漂移（阻断）

- 位置：`.gitattributes:2` 只保护 `tests/fixtures/golden/** -text`；`app/skills/assets/resume-template-v1.json` 未保护；`app/services/resume_evidence.py:58-63` 对原始字节做 sha256；`app/skills/manifests/resume-extract/manifest.json:19` 冻结 `43f7585d9dce02b0e0159068a997ec110fc6accb88e5e4ec0d55e40a71299a2f`。
- 证据：本机 `core.autocrlf=true`。当前工作树与 git blob 均为 7251 字节、0 个 CRLF、sha `43f7585d…`；`git archive f6e3980` 解包文件为 7596 字节、345 个 CRLF、sha `43ff3cdc2ec75185e21d7270a435b1b76bd65774415e38a6871fadb1a8c1b971`。干净快照跑 `tests/test_evidence_v2_s2.py`：**3 failed / 22 passed**（断言于 220、605、1144 行）。任何新克隆/其他 Windows 机器（autocrlf=true）都会复现同样的 manifest/报告/step_runs hash 漂移与测试失败。
- 修复：在 `.gitattributes` 为资产加 `-text` 或 `eol=lf`（建议 `app/skills/assets/** -text`，与金标夹具同理），保持 manifest sha 不变；提交后重新做 clean `git archive` 复跑，必须 25 passed。若未来选择改按规范化文本哈希，则须同步更新 manifest 冻结值与所有断言，不推荐本轮做。

### P1-2：evidence_spans 未落 profile 白名单 span（阻断）

- 位置：`app/engine/graph.py:463-488` 的 `_final_referenced_spans` 虽把 `profile.source_spans` 收进 `spans_by_id`，最后却用 `report.evidence_refs` 过滤；`app/services/matching.py:342-347` 的 `report.evidence_refs` 只由 dims + hard_gate 构造；调用点 `app/engine/graph.py:1238-1242` 只落该结果；而 `app/engine/graph.py:551-560` 的 `state.evidence_ids` 包含全部 profile spans。
- 证据：见 §四「state vs report」——`state_minus_refs=[major:67:93, skills:310:360]`；resume-009 API `span_rows=11 == refs`（无 profile 行）；PII API `span_rows=10 == refs`（无 profile 行）。与 `docs/reviews/resume-evidence-pluggable-skill-plan-002.md:180` 及 Lead 验收项 7「dimensions + hard_gate/profile 白名单」不符；`_final_referenced_spans` 自身 docstring 行 464 也声称包含「白名单内 profile span」，实现与注释矛盾。S3 题库白名单来自 `state.evidence_ids`，profile span 不落 `evidence_spans` 会使被引用的 `major`/`skills` 无对应证据行。
- 修复（建议 A）：保持 `report.evidence_refs` 不变（仅 dims+gate，兼容 API/前端）；落库集合改为 `report.evidence_refs ∪ profile.source_spans` 中位于 `state.evidence_ids` 白名单内的 span（或 S3 后按实际题库引用过滤，但 S2 应至少落 `state.evidence_ids` 中的 profile 白名单）；同步改 `tests/test_evidence_v2_s2.py:1103-1104` 的 `stored_ids == set(rep["evidence_refs"])` 为白名单断言，并加 profile span 落库测试与 API span 行数断言。若产品/Lead 决定只落 dims+gate，则必须显式修订 plan-002 行 180、验收项 7 与 `_final_referenced_spans` docstring，不得两套口径并存。

### P2 明细

- **P2-1**：`app/skills/manifests/resume-extract/manifest.json:24-51` 的 `input_schema` 无 `additionalProperties:false`（plan-002:150 明确要求；output_schema 行 54 有）；探针证明 handler 只把 `doc_id/sections/template_schema` 送 LLM，额外 `job` 不泄漏，故非阻断。修复：补字段 + 一例负向 schema 断言。
- **P2-2**：覆盖守恒仅保证切分分区守恒（plan-002:86、157），不保证 LLM 不整节漏抽；探针 23 字技能节 + 全槽 `present=false` 被接受且无 gap。修复（S4 前）：在审计元数据/报告中记录「已知类别 section 但槽位 present=false 且无有效 evidence」的 `coverage_gap` 或 flag，golden 指标增加「核心维误判漏证」；不改变「缺章节合法」语义。
- **P2-3**：`app/domain/resume_evidence.py:104-108` `BasicInfoItem.field` 仅 `min_length=1`，无枚举/字符约束；catalog ID 含 `.`/`:` 时难以机器解析（探针 ID 见上）；当前全仓不拆 ID，功能可用。修复：把 basic_info field 限制为模板常见字段枚举或拒绝 `.`/`:`（同步模板/测试），或文档明确 ID 为不透明字符串。
- **P2-4**：`app/engine/graph.py:426` 附近回退映射给未匹配 span 填近似 slot；探针 `{slot:"publications", field:""}`；与行 370 注释「slot/field 可为空」不一致。修复：两者择一并补断言，仅影响审计元数据。

### 对 Lead-2 六项待评估问题的直接回应

| 问题 | 回应 |
| --- | --- |
| ① `input_schema` 未设 `additionalProperties:false` | 记为 P2-1；handler/LLM 输入隔离已实测通过，不阻断 S2，但建议本轮顺手补 |
| ② `basic_info.field` 自由文本致 ID 歧义 | 记为 P2-3；当前无解析器依赖分隔符，不阻断；建议限制/转义 |
| ③ 一次 LLM 调用送全部 sections 与「逐节/小批」表述差异 | 与 plan-002 §5.1 及 Q3 已批 +1 调用一致，**不阻断**；长文输出截断风险留 S4 实测，必要时再评估分批 |
| ④ `extra_sections` 仅兜底未归类章节，已知类别整节省略不检测 | 不违反当前「分区覆盖守恒」定义，但存在漏证质量风险 → P2-2；建议 S4 指标/flag |
| ⑤ `evidence_map` 未匹配 span 近似 slot 映射 | P2-4，仅元数据；建议实现与注释统一 |
| ⑥ 其它独立发现 | P1-1（干净快照 CRLF 致 3 failed）、P1-2（profile 白名单 span 未落库）、`state.evidence_ids` vs `report.evidence_refs` 差异；模板/常量/manifest 无运行时单源强校验等观察 |

## 六、未验收边界

- 真实 LLM 下 `resume-extract` 的 schema 一次通过率、抽取归属准确率、截断率、p95 时延与 token 成本：**未验收**（本轮全部 MockProvider，仅记录 mock latency/tokens）。
- 用户真实模板/人工冻结样张：**未验收**（本轮沿用 `resume-template-v1` 资产）。
- S3/S4：`match-score@v0.2`、`repair-evidence@v0.2`、共享校验、主引用回填、跨维去重、`evidence-audit`、golden 维度级标注与 6–8 份人工标注、真实 A/B 时延/命中/错位指标：**未实现/未验收**；本报告仅评估 S2 切片。
- 真实前端/浏览器 E2E：**未验收**（无前端改动）。
- 多 worker/并发/压测/长稳运行、真实 Redis 下 S2 路径复跑：**未验收**（S2 探针 `redis_url=None`，未触碰真实 Redis）。
- 运行中的 8000 实例（PID 55692/63416 旧进程）未重启，未验证真实运行实例上的 S2；所有探针用隔离 `create_app`/临时库。
- 50 份 kit 仅通过 `parse_file` + Skill 调用验证，**未逐份走 HTTP API**；API 全链路抽样为 resume-009、PII 简历、结构失败三例。
- 干净快照复跑仅在本机 Windows + `core.autocrlf=true` 下执行，Linux/macOS 干净克隆未测（修复 `.gitattributes` 后应补一次干净快照复跑）。
- `docs/PROJECT_PLAN.md` 仍保留「证据 v2 待实施/计划」旧状态行，本轮按 S2 范围未改文档，留 S5 统一回写；README 当前「S1 已签收、S2 进行中」口径准确，未夸大 S2。

## 七、签收建议

1. **不建议签收 `evidence-v2-s2-candidate-1`，不建议启动 S3**；结论为 **变更请求**。
2. 修复 P1-1（`.gitattributes` 资产行尾保护 + clean archive 25/25 复跑）与 P1-2（profile 白名单 span 落库 + 对应测试；或显式修订 plan/验收口径并经 Lead 确认），P2-1/P2-3 可同批修，P2-2/P2-4 可记录到 S4 跟踪。
3. 修复提交新候选 tag 后，做窄复验：clean `git archive` 快照 S2 定向 25 passed、profile span 落库 API/引擎探针、full/契约/golden/check_docs 回归；通过后再签收 S2 并放行 S3。

---

本报告为独立蓝军候选复评结论，不替代 Lead-2 签收或用户验收；未运行/未覆盖项均按「未验收」保留。
