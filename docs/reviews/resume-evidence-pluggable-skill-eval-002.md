# 简历证据匹配「可插拔 Skill」方案可行性评估（eval-002）

- 评审对象：`docs/reviews/resume-evidence-pluggable-skill-plan-001.md`（147 行，讨论稿，未提交；声称基线 HEAD `bda40d8`）
- 评审性质：只读方案可行性评估（非实现签收、非代码评审）；本次只新增本报告，未改任何代码/配置/Prompt/README，未 commit/push/tag，未留临时物
- 基线核对：HEAD `bda40d86a89148d3278b15ac5ac10beaaf93c2c8`；评审开始时工作树仅 `?? docs/reviews/resume-evidence-pluggable-skill-plan-001.md`；写本报告后工作树为 `?? docs/reviews/resume-evidence-pluggable-skill-plan-001.md` 与 `?? docs/reviews/resume-evidence-pluggable-skill-eval-002.md`
- 结论词表：通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收

## 0. 结论摘要

**推荐设计 A（带条件通过），不建议设计 C 作为主线；设计 B 保留为“降本插件”备选。** 草案方向（独立 `resume-evidence-extract` 产出稳定契约 `ResumeEvidenceBundle` + `match-score@v0.2` 消费 bundle + 蓝军复评复用 bundle）与用户三项追加要求（按用户模板输出 JSON、兼容多出章节、可插拔 Skill）一致，且在“不新增 Scene1Graph 主节点”的冻结约束下**可行**；但草案有 8 个必须补齐的契约条件，否则会在实现期返工或出现“假可插拔/换错法”：

| 条件 | 必须补齐的内容 | 依据 |
| --- | --- | --- |
| C1 章节由后端独占 | 确定性章节切分是唯一 canonical；`extra_sections` 由后端对未映射章节自动生成（保留 label/偏移），LLM 只输出槽位映射与逐字 quote；校验 section 覆盖守恒（不丢字） | 草案让 LLM 在 bundle 输出 extra_sections/text，无法保证不丢字、不可回验 |
| C2 证据绑定到字段/槽位 | evidence 至少绑定到槽位字段（如 `education[].major`、`work_experience[].achievements`），或每字段独立 quote；`match-score` 维度→允许槽位且字段级回验；d01 必须工作/项目 usage；d10 只能引 `major` 禁学校/学历 | 现 `DimensionScore` 只有单 quote/span（`app/domain/models.py`）；若不补，d01 引技能清单、d10 引学历院校仍可能复现 |
| C3 单证据模型兼容 | `match-score@v0.2` 的 `evidence_refs[]` 需明确如何落入 `DimensionScore`（推荐：后端回验后选主引用回填 `quote/span`，其余引用与 section 进可选元数据；不建议本轮扩 `DimensionScore` 为多证据数组，会牵动 API/前端/契约测试） | `app/domain/models.py` DimensionScore、`app/services/matching.py:320 build_match_report`（只收 `span.evidence_id`） |
| C4 版本切换的注册契约 | 现 `manifest.prompt_version` 静态且 `SkillContext.expected_prompt_version` fail-closed；同一注册名无法在 `match-score@v0.1`（legacy）与 `@v0.2`（structured）间运行时切换。必须定方案：拆注册名（如 `match-score@v0.2` + 旧 handler/manifest）或 pipeline 层按配置选 spec 并同步 expected version | `app/skills/base.py` invoke、`app/skills/scenario1.py` `_match_score`、manifest |
| C5 失败/回退口径 | extract 或 match v0.2 失败（含 `LLM_BAD_JSON`/schema/归属校验）默认显式失败（沿用现 `match_draft` 失败→ERROR），`legacy_v0_1` 只作人工配置回退并写 `match_evidence_mode` 审计，不静默自动回退（若选自动降级须用户拍板+flag） | `app/engine/graph.py:559-594` match_draft 失败语义；`app/skills/base.py` 无自动重试 |
| C6 资产单一真源 + 版本入审计 | `resume-template-v1` 与 slot map 必须选唯一存放点：若进 `config/` 需扩 `CONFIG_FILES/load_config/ConfigBundle/validators/versions/prepare_items`；若留 `app/` 需把文件 sha256 写入 manifest/report/step_runs。不能同时维护 config schema 与 manifest output_schema 两份 | `app/core/config.py` CONFIG_FILES/ConfigBundle/bundle_hash；`app/engine/step_recorder.py` `_derive_primary_meta`/`_summarize_result` 白名单 |
| C7 golden 最小标注 | `GoldenAnnotation`（extra=forbid）增可选 `evidence_expectations`（维度→允许/禁止章节、跨维去重、字段约束），同步 `scripts/golden_schema.py`、`scripts/validate_golden.py`、`tests/test_golden.py`；36 份原文不动 | `scripts/golden_schema.py:82-120`、`tests/fixtures/golden/**` |
| C8 成本/缓存边界 | 首轮 +1 次 LLM 调用（蓝军复评复用 bundle 不增）；同 run 内 bundle 存 state 复用；跨 run 缓存键至少 (doc_sha256, template_version, extractor_version, prompt_version, schema_version)，首版可不做跨 run 缓存；真实时延/token 增量**未验收**，需 S3 双模式实测后再定默认 | 本仓无真实 LLM 调用证据；`app/engine/step_recorder.py` tokens 审计 |

**一句话**：A 值不值得做，取决于是否愿意把上面 C1–C8 当硬契约；若只把“多一次 LLM 抽取”搬进图而不定 bundle/版本/单证据回填/失败口径，A 只会把错位问题从“引用错段”变成“结构化字段错配”，且回归面不小。

## 1. A/B/C 逐项对比

| 维度 | A：双 Skill（extract + match v0.2） | B：单 Skill 一步抽取+评分 | C：扩展现有 extract-profile | 评述 |
| --- | --- | --- | --- | --- |
| 根因解决度 | 高：分离“找证据/整理事实”与“按维度判分”，后端可做 section/槽位/字段校验 | 中高：同样可输出结构化证据，但抽取与评分耦合在一个 Prompt，错误难定位、难以分别回退 | 低中：extract-profile 是画像/学历/年限口径，非证据归位，继续堆字段会破坏题单/面试复用 | A 最可验证 |
| 可插拔性 | 真契约隔离：换提取器不改评分/报告/前端/golden；但 SkillRegistry 为静态注册（manifest+scenario1 globals），非零代码市场 | 弱：换抽取器=换整个评分 Skill，契约即评分输出 | 差：与 profile 行为绑定，改抽取即动画像 | A 最符合要求③ |
| 调用成本 | 首轮 +1 次 LLM（extract→match）；蓝军复评不增；match 输入从整篇简历变 bundle，总 token 未必 2 倍，**需实测** | 一次调用，成本最低 | 一次（若嵌在 extract-profile 内不另加；若另调用等价 A） | B 占优 |
| 时延 | 首轮约 +30–60%（未测）；蓝军不增 | 现水平 | 现水平 | 待实测 |
| 图/节点影响 | 不新增节点：`match_draft` 与 `blue_team_reflect` 两处共享 `_run_match_pipeline`；state 加字段（TypedDict total=False，契约测试只断 required 子集） | 同上但匹配节点内一个 handler | 需改 `_extract_profile` 输出 schema/下游消费 | A/B 均可 |
| 失败粒度 | 抽取失败可单独记录/回退走 legacy；match 失败沿用 ERROR | 失败点混合，难区分“没抽到”还是“判错” | 影响所有消费 extract-profile 的流程 | A 优 |
| 审计/版本 | 两 skill 均进 audit `skills[]`；`_derive_primary_meta` 取最后带 hash→match 为主；需扩 `_summarize_result` 白名单 | 单 skill 单版本 | 原 skill 版本升级 | A 可行 |
| 测试改造面 | 较大：EXPECTED_NAMES 7→8、TEMPLATE_NAMES 11→12、match-score@v0.2 断言、Mock 新 purpose、step_audit、manifest schema | 中：只改 match-score 或其内部 | 大：extract-profile 测试/画像/题单联动 | A 需接受 |
| 加章节/模板 | bundle `extra_sections` + slot map 配置可扩展；但需后端兜底与覆盖校验 | 同 A（schema 同源） | 受 profile 字段限制 | A/B 均需 C1/C6 |
| 主要风险 | 多一次调用、契约漂移、单 quote/span 兼容、legacy 切换 | 评分与抽取耦合、可插拔名不副实、难回归 | profile 语义污染、影响面失控 | — |
| 结论 | **推荐（带 C1–C8 条件）** | 备选降本插件（保持 bundle 契约时可替换 extractor） | 不推荐 | — |

## 2. 不新增主节点前提下的接线可行性（Q2）

**可行，但不等于零改造。** 依据：

1. `app/engine/graph.py:559-594` `match_draft` 已是“调 skill→校验→写 state→条件边”的节点；`blue_team_reflect`（`app/engine/graph.py:755-900`）复评时直接再调 `match-score`。两处可改为共享 helper（如 `_run_match_pipeline(deps, state, node_name)`）：首次先 `resume-evidence-extract`→`match-score`，复评因 state 已有 bundle 只调 `match-score`。节点名与边不动，`tests/test_scene1_contract.py` 的 16 节点/冻结边不受影响； `ScreeningState` 为 TypedDict(total=False)，契约测试只检查 required 子集存在（`tests/test_scene1_contract.py:157-186`），新增 `resume_evidence_bundle` 等字段是加法。
2. **step_runs 审计天然支持一节点多 Skill**：`app/engine/step_recorder.py` 的 `audit_sink` 记录每次 `registry.invoke`（含失败/重试），`skills[]` 每项含 skill/ok/error_code/prompt_version/prompt_hash/model/mode/tokens/latency_ms；`skill` 列为逗号连接（`resume-evidence-extract,match-score`），`tokens` 为合计。`_derive_primary_meta` 取“最后一个带 prompt_hash 的 audit”，因此**必须保证 extract 先调、match 后调**，节点主 `prompt_version/hash` 仍为 match-score，避免 `test_m1_step_audit` 的节点口径漂移；同时 `_summarize_result` 的 match_report 白名单目前只有 total/base_100/status/suggestion/prompt_version/prompt_hash/model/mode/dimensions_count，要新增 schema/template/extractor 元数据字段需显式加白名单（**不得**把 bundle、quote、原文写进 step_runs/summary）。
3. **错误/修复/降级**：`SkillRegistry.invoke` 不抛异常、不自动重试；`match_draft` 当前遇到失败即 `status=ERROR`→`persist_and_notify`。A 方案下 extract 失败（LLM_BAD_JSON/schema/quote 校验失败）建议同语义显式 ERROR，或按 C5 的开关走 legacy 并在报告/step_runs 留 `match_evidence_mode=legacy_v0_1` 与原因。`repair-evidence`（`graph.py:699-754`）仍只处理 `evidence_verify` 的 misses（≤1 次，配置在 rubric/validator），v0.2 需把“维度→允许槽位/字段”约束带进 repair（否则修回仍错位）；`evidence_verify` 升级为“逐字 quote + 偏移 + 所属 section 允许 + 字段绑定 + 跨维去重”，校验失败走既有 `_verify_and_downgrade`/repair 路径，核心维 `insufficient_evidence` 转人工、可选维 0 分。
4. **蓝军复评必须复用同一 pipeline**：现 `blue_team_reflect` 成功分支还会 `_verify_and_downgrade`；A 下复评直接用 state 的 bundle 调 match-score v0.2，并走同一归属校验（不能只回验逐字，否则 d07/d11 重复引用可在复评回合回归）。`match_prompt_version/hash/model` 两处仍要更新为复评结果。
5. **更干净的替代结构**：graph 节点只保留一处调用入口；把“structured vs legacy”“extract 选型”“bundle 校验/降级”全部收敛到 `_run_match_pipeline`/一个 `match_evidence` 服务模块，graph 不感知 slot/schema 细节；Skill 仅做 LLM 调用与 schema 归一化，确定性规则（章节切分、归属校验、去重、slot map）放服务层纯函数，便于单测与 golden 回归。这比在节点里堆 if 更可维护。
6. **关键缺口（草案未写清）**：`match-score` manifest 的 `prompt_version` 静态且 handler 受 `SkillContext.expected_prompt_version` 约束（`app/skills/base.py`），同一注册名无法运行时切 v0.1/v0.2。legacy 回退必须在设计里明确为：旧 `match-score` handler/注册名保留（如 `match-score-legacy` 或 pipeline 直接按配置构造预期版本并选 spec），否则 `match_evidence.mode=legacy_v0_1` 无法落地。另一个缺口是 `DimensionScore` 只有单个 `quote/span`（`app/domain/models.py`，无 evidence_refs 数组），v0.2 的 `evidence_refs[]` 必须定义映射（推荐主引用回填+扩展元数据），否则会牵动 `MatchReport`/API/前端/`tests/test_m3_*`。

## 3. 模板、扩展槽位与 golden 覆盖（Q3）

- **模板真源缺位**：全仓 grep 无用户简历模板资产（`resume-template`/`ResumeEvidenceBundle`/`template_version` 仅出现在 plan 草案），仓库不存在 `config/schemas/resume-template-v1.json`。用户要求“JSON 格式严格按用户简历模板”，则**冻结的用户模板 v1 是前置交付物**，不是实现方可自行假设的；草案 draft 只能算占位。
- **golden 36 份结构覆盖**：实测标题分布很偏——含「项目经历」仅 1/36，含「技能清单」0/36，含「开源」0/36，含「教育」4 份缺失，1 份英文、1 份空。样例（`tests/fixtures/golden/jd-ai-agent/resumes/res-jd-ai-agent-01.md`）为 `# 个人简历` / `## 基本信息` / `## 教育背景` / `## 工作经历` / `## 项目经历` / `## 专业技能`。结论：①只用 golden 定型模板会严重过拟合；必须用用户真实模板+额外样本（英文标题别名、无标题/空简历 fallback 全文 section、多栏/PDF 换行）覆盖。②模板槽位需明确“个人简历”是文档标题而非章节、以及 `求职意向`（`resume-009-strong.pdf` 有）落 `basic_info` 额外字段还是 `extra_sections`；草案 §3.2 槽位列举与清单不完全一致（扩展槽位既说 portfolio/volunteer/campus/training/languages，示例只列 publications/patents/awards/certifications），实现前统一。
- **不丢字能否成立**：按草案“LLM 在 bundle 输出 extra_sections/text + 各槽位 items”，**不能证明不丢字**（模型可能漏章/概括改写原文）。必须 C1：后端用确定性规则从 canonical markdown 切 section（含 `#`/`##` 层级、别名、未识别归 extra），LLM 只做槽位映射/字段抽取并引用 section_id+verbatim quote；后端校验所有 section 至少被一个槽位或 extra 覆盖、所有 quote 在对应 section 原文回验通过；`extra_sections` 文本取后端切片而非 LLM 生成。这样才能给出“不丢字”的可验收断言。
- **d10 口径冲突**：`config/rubrics/match_11d.yaml` / README 规定 d10 只看专业不看学历层次/院校；草案模板 education 同时有 `school/degree/major`，若映射为“教育槽位”整体放行则会引用学校/学历。解法：d10 的 evidence 必须指向 `education[].major` 字段级证据（或后端校验 quote 含专业词且不含院校/学历词）；同理会否要求 per-field evidence：d04 成果量化、d01 实际使用（不得仅技能清单罗列）都需要字段/内容约束，不只是“属于哪个 section”。
- **LLM 输出字段无引文**：草案中 responsibilities/tech_stack/achievements 等是模型摘写，只有 item 级 evidence；建议把每个参与评分的 claim 绑定 `field`（至少 achievements、major、company/role 等），否则 match-score 引用一条宽 quote 仍可能“答非所问”；若暂不做字段级，至少验收用例必须包含“同 item 多字段、摘写字段无对应原文”的反例。
- **schema 草案本体**：结构基本合理（extraction_meta/template_version + 12 个固定槽位 present/items/evidence + extra_sections 兜底），但需补：`schema_version`（与 template_version 分离）、`slots_complete`/coverage 元信息由后端填、`sections` 后端切分表（section_id/label/char_start/char_end/page/source `rule|fallback`）随 bundle 或独立 state 字段返回供回验；LLM 输出不应带 `template_version` 以外可伪造的版本字段。额外注意 manifest JSON Schema 子集不支持 `pattern/format/$ref/oneOf`（`app/skills/manifest.py`），bundle 深度校验应放在 Pydantic/handler，manifest 只做宽松结构校验，避免双真源（C6）。
- **golden 缺少维度级证据标注（Q5）**：`scripts/golden_schema.py:82-120` 的 `GoldenAnnotation` 是 `extra="forbid"`，现有 `expected_evidence_quotes: list[str]` 只有扁平引文、无维度/章节/字段绑定，且无运行时代码消费。最小标注方案（不重编 36 份原文、不破坏 `validate_golden.py --strict` 的 3 JD/36 resumes/11 类别/PII 0 门槛）：新增可选字段（默认缺省=旧兼容），例如
  ```yaml
  evidence_expectations:
    - dimension_id: d01
      must_sections: ["工作经历", "项目经历"]
      forbidden_sections: ["技能清单", "开源与自驱"]
      quote_must_contain_any: ["LangGraph", "Python", ...]
    - dimension_id: d10
      field: "education[].major"
    - dimension_id: [d07, d11]
      no_duplicate_quote: true
  ```
  同步 `golden_schema.py`、`validate_golden.py`（quote 能在 resume 原文定位、dimension_id 合法且唯一、section 标签在新切分结果中存在）、`tests/test_golden.py` 负例；先人工标 6–8 份覆盖（强/中/弱/空/英文/无教育/有项目），其余保留向后兼容；标注须独立人工确认，不能由实现者自证。

## 4. 可插拔、配置与维护性（Q4）

- **“可插拔”现有能力边界**：`SkillRegistry` 是编译期静态注册（`build_registry()`→`register_scenario1_skills`→manifest+`scenario1` 模块 globals 的 `_handler`），没有入口点发现/外部包加载；新提取器仍需改代码（新增 `_xxx` handler + manifest + 注册/配置）。因此对用户应诚实表述为“**契约可插拔**：替换提取器实现不改评分/报告/API/图”，不是零代码插件市场；这仍能真实降低后续维护（只需满足 `ResumeEvidenceBundle` 契约 + 过契约测试）。
- **配置选择**：`app/core/config.py` 的 `CONFIG_FILES` 只有 `settings.yaml`、`rubrics/match_11d.yaml`、`questions.yaml`、`interview.yaml`，`validate_settings_config` 无 `match_evidence` 段，`ConfigBundle` 字段固定；加 `match_evidence.extractor/mode` 需扩校验与测试。建议在配置里只放白名单枚举（如 `extractor: llm_schema_v1`、`mode: structured_v1|legacy_v0_1`），pipeline 内策略表分派，未知值 fail-closed；不要用环境变量绕过 config 快照（会破坏 `bundle_hash`/M3 可复现口径）。若新增 `config/schemas/resume-template-v1.json`、`config/rubrics/resume_slot_map.yaml`：需同步 `CONFIG_FILES`、`load_config`、`ConfigBundle`、`raw_sha256`/`versions`、`bundle_hash`、`config_sync`/`prepare_items` 及 `tests/test_config_sync.py`/`test_m2_config_bundle.py`（`tests` 无直接 `ConfigBundle(...)` 构造，但配置同步/缺失/篡改测试需新增覆盖）。成本约 0.5–1 人日，且会让既有 `bundle_hash`/快照版本变化，须在测试与验收中显式声明。
- **契约测试与版本化（证明“换提取器/加章节不破坏评分/不回归”）**：
  1) Bundle schema 严格校验：缺字段/多字段/类型错/非法 enum/未知 slot 额外字段（allowed 仅 `extra_sections`）；`template_version/schema_version/extractor_version` 入 `step_runs` 与报告元数据；旧版本 bundle 回放/不兼容 fail-closed。
  2) 归属/回验：quote 非逐字（空白规范化仍不匹配）、越 section、跨 section 拼接、仅来自 `skills` 清单的 d01、来自 school/degree 的 d10、d07/d11 同 quote 复用、缺 evidence 的 scored 维度 → 全部拒绝/repair；repair 后二次回验失败 → 降级/转人工；`repair_attempts ≤ 1`。
  3) 无丢字/边界：36 份 golden + 6–10 份扩展样本（空/英文/无标题/多栏/超长/未知章节/PDF 硬换行）走确定性切分，断言 section 覆盖守恒、extra_sections 文本来自原文切片、char_start/char_end 可逆；`verify_evidence` 空白规范化后的原文 span 落在正确 section 内（`app/services/matching.py:135-193` 的 `_locate_quote` 做空白规范化映射回原偏移，section 判定必须用映射后的原文 span，不能用归一化文本索引）。
  4) 可插拔隔离：FakeExtractor 返回合法 bundle / 故意错误 bundle（缺 section、多字段、错槽位、伪造 quote）下，match-score 评分/总分/报告 schema 不回归；切换 `extractor` 配置不改图节点/边/API/DB schema；未知 extractor fail-closed；legacy 开关回退 v0.1 且报告/step_runs 可见标志；蓝军复评不与初评重复抽取（`provider.calls_by_purpose[extract]` 初始 1、复评后仍 1）。
  5) 既有回归：新 Skill 会让 `tests/test_skill_manifests.py`（EXPECTED_NAMES 7→8、len==7 断言）、`tests/test_prompts_m1.py`（TEMPLATE_NAMES 11→12、`match-score@v0.1` 断言、`_ctx_for`）、`tests/test_m1_step_audit.py`（NODE_TEMPLATE/prompt_version@v0.1、报告 prompt_version 断言）、`tests/test_m1_prompt_wiring.py`（单 skill calls==1）以及 `MockProvider.respond` 新 purpose 必须同步更新；必须保留旧 handler 或在测试中显式切 mode，不可通过删断言过关。全量基线（当前 571 passed）/M0 322/M1 86/M2 63/M3 11/golden strict/check_docs 作为门禁。
  6) 审计安全：`_summarize_result` 只加白名单元数据（schema/template/extractor 版本、section 覆盖计数等），不写 bundle 原文/quote/PII；step_runs `skills[]` 已含元数据，不新增敏感字段；A5/A7 脱敏与并发用例不回归。

## 5. 风险与失败模式

1. **假可插拔**：只换 prompt 文案但仍依赖 scenario1 私有结构，换提取器时评分侧需要改代码——用契约测试（FakeExtractor）防止。
2. **错位问题转移**：section 归属对了但字段级错配（d04 引职责、d01 引技能清单），或用宽 quote 覆盖多字段；必须字段级 evidence + 维度→字段约束。
3. **LLM 抽错/漏抽无兜底**：抽取失败默认 ERROR 会提高初筛失败率；需错误率监控与显式降级策略（用户拍板自动 legacy 还是失败）。
4. **多一次调用成本/时延**：真实 LLM 未验证；长简历输入 token 大；首轮筛选时延增加影响 UX；需双模式实测（S3 验收数据）再定默认，不能凭“多一次调用便宜”上线。
5. **单 quote/span 模型不匹配**：v0.2 多证据若强改 `DimensionScore`/`MatchReport`/API/前端，会牵动 M3 冻结 UI/类型/契约测试并扩大工期；按 C3 回填主引用+元数据可将范围控在服务/审计层。
6. **用户模板未冻结**：若用户真实模板与草案槽位不同（列布局、表格、多栏、英文/混合），S1 返工；先交付模板样例再冻结 v1。
7. **配置/快照漂移**：新增 config 文件改变 `bundle_hash`/快照版本，未更新 `config_sync`/缓存/测试会造成 M2/M3 回归或线上配置不一致。
8. **golden 过拟合/无标注**：36 份中项目/技能等标题极少、无维度级期望，回归只能测“不崩”不能测“引对”；不补标注则 d01/d07/d11 修复无法证明。
9. **repair/蓝军回退**：v0.2 的 repair/复评若未共用归属校验，错误引用可能在复评后重新出现；`blue_team_reflect` 两处 `match-score` 调用必须同步升级。
10. **PII 外溢**：bundle 若存入 state/report/step_runs 或日志，可能带入原文 quote（含未脱敏片段）；须沿用 `llm_redacted_text` 抽取+原文回验、新字段白名单+脱敏测试。
11. **模板/manifest 版本不一致**：`SkillContext.expected_prompt_version` fail-closed，但模板配置资产版本并未自动绑定；需将 template/schema/config bundle hash 纳入报告元数据与契约测试，否则“换模板不报错但输出错 JSON”。
12. **迁移期双轨**：structured_v1 与 legacy_v0_1 同时存在时，报告/前端/评测混用两套结果；需在报告和筛选列表可见 `match_evidence_mode`，评测与 golden 对比需固定模式。

## 6. 实施切片与工期估算（建议在草案 S1–S5 上细化）

| 切片 | 内容 | 估算（人日，未验收） | 验收门 |
| --- | --- | --- | --- |
| S0 前置确认 | 用户冻结简历模板 v1 文件与扩展槽位清单；确认是否接受 +1 次 LLM 调用、golden schema/测试改动、legacy 开关；确认证据模型范围（单 quote 回填 or 扩数组） | 0（用户拍板）+ 往返等待 | 模板文件入库/签字 |
| S1 章节与契约 | 确定性切分（标题别名/层级/空/英文/未识别 extra/偏移/不丢字）、`ResumeEvidenceBundle` Pydantic、模板/slot map 资产与版本；单测 | 1–1.5 | 36 golden + 扩展样本切分/覆盖断言通过 |
| S2 抽取 Skill | `resume-evidence-extract` manifest/Prompt/handler、逐字+section+字段绑定校验、MockProvider 新 purpose、契约测试/负例、`_summarize_skills` 自动覆盖 | 1.5–2 | schema/负例/输入感知 Mock 测试通过 |
| S3 评分图接线 | `match-score@v0.2` + repair v0.2 + manifest/版本/legacy 切换、共享 pipeline、蓝军复用、state/审计/MatchReport 兼容、`_summarize_result` 白名单、Mapping 校验 | 2–3 | 全量/M0–M3 回归 + 新模式单测 + legacy 回退测试 |
| S4 golden/回归 | `GoldenAnnotation` 扩展 + validator + 6–8 份最小标注 + 负例；36 份回归；成本/时延双模式实测记录 | 1–2 + 人工标注 | golden strict + check_docs + 新契约测试 + 实测数据 |
| S5 文档/独立复评 | README 口径替换（RAG 草案标注为未采用/引用本方案）、独立复评、用户验收 | 0.5–1 | 独立复评报告 + 用户验收 |

合计约 **6–9 人日 + 用户模板/标注确认 + 独立复评**（估算，未验收；不含真实 LLM 调优往返）。最容易被低估的是 S3：legacy 切换与 `DimensionScore` 单证据兼容、既有测试的版本断言与 Mock 改造都在这里，建议 S3 不压缩、不合并 S4，保留中途可回退（legacy 默认可通过配置回切）。

## 7. 必须由用户拍板的事项

1. 冻结用户简历模板 v1（真实样张/字段布局/是否允许扩展字段的新增规则），作为 S1 输入；扩展槽位清单（publications/patents/awards/certifications + portfolio/volunteer/campus/training/languages + extra_sections 兜底）确认。
2. 是否接受首轮筛选多 1 次 LLM 调用（蓝军复评不增）；或先按草案双模式实测后由数据定默认。真实时延/token 目前**未验收**。
3. 是否接受修改 golden schema/validator 与补充最小维度级标注（需人工确认，不能由实现者自证），以及是否接受既有测试中的模板版本/计数断言更新。
4. 是否保留 `legacy_v0_1` 开关；其自动/人工触发规则（建议：配置显式回退并写审计标志，不静默自动降级）；默认值由谁定。
5. 证据模型范围：同意 `DimensionScore` 保持单 `quote/span`（主引用回填 + 新增可选 metadata）还是升级为多证据数组（牵动 API/前端/契约，工期与风险显著上升）。
6. 是否允许新增 Skill 注册名/顺序与 manifest 版本升级；以及“可插拔”的对外承诺口径（契约可插拔，而非零代码插件）。

## 8. 证据矩阵

| 规则/问题 | 对应文件/区域 | 验证方式 | 实际观察 | 结论 |
| --- | --- | --- | --- | --- |
| 基线核对 bda40d8 / 工作树只含方案草案 | git 状态 | `git rev-parse HEAD`、`git status --porcelain` | HEAD=bda40d8；仅 `?? docs/reviews/resume-evidence-pluggable-skill-plan-001.md` | 通过（只读核对） |
| 方案 A/B/C 与 6 项评估问题覆盖 | 方案草案 147 行 | 逐节阅读 | 草案已列 A/B/C、约束、schema、切片、问题清单；但未写 legacy 运行时切换/单 quote/span 兼容/后端 extra_sections 兜底/配置资产入 ConfigBundle 细节 | 变更请求（需在 S1/S3 前补齐 C1–C8） |
| 不新增主节点可行 | `app/engine/graph.py:559-594,699-754,755-900`；`tests/test_scene1_contract.py` | 读源码 + 契约测试阅读 | `match_draft`/`blue_team_reflect` 可直接调用两个 skill；16 节点/边冻结只检查契约；state 为 TypedDict(total=False)，测试只断 required 字段存在 | 通过（可行，需共享 pipeline + 审计调整） |
| step_runs 审计多 Skill | `app/engine/step_recorder.py` `audit_sink`/`_summarize_skills`/`_derive_primary_meta`/`_summarize_result` | 源码阅读 | audit 记录每次 invoke；主 meta 取最后带 prompt_hash → extract 先/match 后则 node 主版本仍 match-score；match_report 白名单缺新元数据字段 | 非阻塞发现（需扩白名单，不得落原文） |
| 版本切换难点（C4） | `app/skills/base.py`、`app/skills/scenario1.py`、`resume-evidence-extract` manifest | 源码阅读 | manifest.prompt_version 静态；SkillContext.expected_prompt_version fail-closed；同一注册名无法运行期切 v0.1/v0.2 | 变更请求（必须明确 legacy 注册/切换方案） |
| 证据模型兼容（C3） | `app/domain/models.py` DimensionScore/MatchReport；`app/services/matching.py:157-193,320-360` | 源码阅读 | DimensionScore 仅单 quote/span；build_match_report 只汇总 span.evidence_id；verify_evidence 空白规范化映射原文并落 span | 变更请求（明确主引用回填/元数据或扩模型，否则跨 API/UI） |
| 现有校验只看逐字不查归属/重复 | `app/services/matching.py:157-193`；`app/engine/graph.py:595-697` | 源码阅读 | 回验 quote 是否在 parsed_text 子串（空白规范化），不校验 section/槽位/字段；evidence_id 含 field→同文跨维不判重 | 变更请求（方案需补归属/字段/去重契约） |
| MockProvider 无新 purpose | `app/providers/mock_engine.py:912-933` | 读源码 + 搜索 | respond 白名单仅现有 purposes；未知 purpose 抛 ValueError | 非阻塞发现（S2 必加输入感知 Mock） |
| 配置资产单一真源/版本化 | `app/core/config.py` CONFIG_FILES/ConfigBundle/load_config/bundle_hash；`config/settings.yaml`；`scripts/config_sync.py`；`tests/test_config_sync.py` | 源码/测试阅读 | CONFIG_FILES 仅 4 文件；bundle_hash 覆盖文件 sha；settings 无 match_evidence；新增 schema/slot map 必须扩 CONFIG_FILES/校验/快照/同步并影响 bundle_hash | 变更请求（定存放与版本口径；C6） |
| 模板资产缺失 | 全仓 grep `resume-template`/`ResumeEvidenceBundle`/`template_version` | grep/读 README、config | 仅方案草案提及，无用户模板文件 | 未验收（需用户冻结模板 v1） |
| 扩展槽位/不丢字 | 方案 §3.2；golden 36 份标题统计 | 读方案 + 统计 golden | 项目经历 1/36、技能清单 0/36、开源 0/36、4 缺教育、1 英文、1 空；resume-009 有「求职意向」；LLM 生成 extra_sections 不可证明不丢字 | 变更请求（C1：后端切分/兜底 + 覆盖守恒） |
| d10 只看专业不看院校学历 | `config/rubrics/match_11d.yaml`、README 评分体系、方案模板 education 字段 | 读配置/方案 | 模板含 school/degree/major；草案按教育槽位放行，无字段级约束 | 变更请求（C2：字段级 evidence 或专业词校验） |
| golden 标注缺维度级期望 | `scripts/golden_schema.py:82-120`、`tests/fixtures/golden/**`、`tests/test_golden.py` | 读 schema/样例标注 + grep | `GoldenAnnotation` extra=forbid；`expected_evidence_quotes` 为扁平引文列表、无维度/section、无运行时代码消费 | 变更请求（C7 最小标注 + 三处 schema/validator 同步） |
| 测试回归面 | `tests/test_skill_manifests.py`、`tests/test_prompts_m1.py`、`tests/test_m1_step_audit.py`、`tests/test_m1_prompt_wiring.py`、`tests/test_scene1_contract.py` | grep/阅读 | EXPECTED_NAMES/len==7、TEMPLATE_NAMES 11、match-score@v0.1、NODE_TEMPLATE、单 skill calls==1 等硬编码断言会随新 Skill/版本变化而红 | 非阻塞发现（需在 slice 中显式更新，禁止删断言） |
| 蓝军复评必须同管线 | `app/engine/graph.py:755-900` | 读源码 | 复评直接调用 match-score 并 `_verify_and_downgrade`；若只改 match_draft，复评可绕归属校验/重复抽取 | 变更请求（C2/共享 pipeline） |
| 用户拍板事项 | 派单 m01478、方案 §7 | 对齐 | 模板冻结、调用成本、golden 改动、legacy 开关、证据模型范围均需用户确认 | 未验收（待用户拍板） |
| 真实成本/时延/抽取质量 | 真实 LLM/用户样本 | 未运行（无真实 LLM 调用证据） | 无实测数据 | 未验收 |

## 9. 未验收边界

- 真实 LLM 下 extract→match 的时延、token 成本、失败率、schema 一次通过率均**未实测**。
- 用户真实简历模板、扩展章节清单**未提供/未冻结**；章节切分在真实样本上的准确率、丢字率**未验收**。
- golden 维度级证据标注尚未编写/人工确认；36 份 golden 上的抽取/归属准确率**未验收**。
- 草案未实现：本报告仅评审；未改任何代码/配置/Prompt/测试/README；未 commit/push/tag。
- 未做前端/API 真机验证、M4 评测、飞书/外部服务、真实并发性能、生产部署验证。

## 10. 建议

1. **采纳设计 A 作为主方案**（带 C1–C8 条件）；把 B 保留为同一 `ResumeEvidenceBundle` 契约下的降本插件（后续可让单次调用同时产出 bundle+评分，评分与报告侧不需要改）；不建议 C。
2. 推进顺序：先让用户冻结模板 v1 并拍板 C3/C5/调用成本（S0），再落 S1 章节/契约与 S2 抽取 Skill；S3 前必须给出 legacy 切换与单证据兼容的明确设计（补一份修订后的方案，不要边写边定）。
3. 不建议在未实测真实 LLM 成本前把 structured_v1 设为不可回退的默认；建议先双模式对比数据，再定默认与是否保留 legacy 开关。
4. 在 S4 完成后按既有流程交独立复评（不采信实现者自测），复评通过后才进入用户验收；M4 继续暂缓。
