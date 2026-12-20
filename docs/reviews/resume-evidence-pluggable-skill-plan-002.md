# 简历固定 Schema 证据抽取（方案二强化 + 可插拔 Skill）实施方案 v2

> 状态：**实施前定稿方案（未实施，待用户确认实现切片后开工）**。本文件只落盘方案与口径，不修改任何代码/配置/Prompt/测试/README；M3 用户验收代码基线 `8e1d3be` 不动；不 push；不启动 M4/M5。
> 前序文档：`docs/reviews/resume-evidence-scheme-eval-001.md`、`resume-evidence-pluggable-skill-plan-001.md`、`resume-evidence-pluggable-skill-eval-002.md`、`resume-evidence-pluggable-skill-eval-003.md`。
> 口径来源：用户确认 `m01537`、`m01586`；evaluator-2 的 eval-003 4 条修正与 K1–K9 契约。
> 当前 HEAD：`80a217c`（本文件落盘前）。

## 0. 已确认口径（m01586，binding）

1. **`resume-extract` 放 `match_draft` 开头，不并进 `extract_profile`**：不新增 Scene1Graph 节点（16 节点冻结契约不变）；`extract_profile` 保持在硬门槛之前，学历淘汰/转人工候选人不做抽取（当期不做人才库）。`match_draft` 与 `blue_team_reflect` 复评共用同一管道；驳回重跑若 `_after_ingest` 在 `rerun_from == "match_draft"` 且 `parsed_text` 非空时直接进入 `match_draft`（绕过 `extract_profile`），挂 `match_draft` 可保证重跑也走同一入口。
2. **抽取内容进 `state` + 业务表，`step_runs` 只留审计元数据**（skill/版本/hash/计数/回验结果/错误/latency/tokens）；不落抽取 items/quote/原文/PII。
3. **taxonomy YAML 进配置**：新增 `config/rubrics/resume_taxonomy.yaml`，同步完成 `CONFIG_FILES / ConfigBundle / BUNDLE_SPECS / prepare_items / versions / bundle_hash` 的 **4→5** 契约改动与测试更新；taxonomy 与用户模板 JSON 分开两份，不混成一份。
4. **用户模板 JSON 按 `plan-001` §3.2 草案冻结为 `resume-template-v1`**：顶层槽位 `basic_info / education / work_experience / project_experience / skills / open_source / publications / patents / awards / certifications / self_evaluation / extra_sections + extraction_meta`；槽位统一 `present + items/evidence(quote + section_id)`；后续用户提供真实样张再改版本。
5. **evaluator-2 eval-003 的 4 条修正全部接受**：
   - 修正 1：JSON 修复（≤2）在真实 Provider（`app/providers/llm.py:243-264`）；`call_llm_json` 只做 `json.loads` + 错误映射；Pydantic 校验在 handler。LLM I/O 保持 JSON。
   - 修正 2：`resume-extract` 置 `match_draft` 开头（理由见 §3）。
   - 修正 3：`step_runs` 只落白名单元数据。
   - 修正 4：taxonomy 入配置的 4→5 契约变更显式完成。
6. **不变约束**：不引入 RAG/Milvus/BGE/重排/MinerU/VLM（方案一仅留作未来长简历/非标准简历增强）；不加图节点；不放宽既有断言/不删除测试；不改 M3 前端 API 形状（仅 additive 审计字段，前端可不消费）。

### 0.1 开工前仍需用户确认的事项

| 编号 | 待确认项 | 本方案默认建议 |
| --- | --- | --- |
| Q1 | 确认实施切片 S1–S5 开工 | 批准后按 §9 顺序实施，每片单独 commit 并回报 |
| Q2 | 是否保留 `legacy_v0_1` 开关 | 保留：拆注册名 `match-score-legacy` + `match-score-v0.1.jinja2`（Skill 7→9、模板 11→13）；不留则 8/12。默认**保留**，配置显式切换 |
| Q3 | 是否接受首轮多 1 次 LLM 调用 | 接受（蓝军复评不增）；S4 做 Mock/真实双模式实测（真实 LLM 需用户批准与可用 Key）后再定默认 |
| Q4 | 是否同意改 golden schema/validator/测试并人工标注 6–8 份 | 同意，S4 前由独立人工确认标注 |
| Q5 | 证据模型 | 保持 `DimensionScore` 单 `quote/span`，主引用回填 + 可选审计元数据；不扩多证据数组 |
| Q6 | `resume-template-v1.json` 存放位置 | 使配置保持 4→5：模板 JSON 作为代码资产 `app/skills/assets/resume-template-v1.json`（sha256 入 manifest/报告/step_runs）；如也要进 config_items 则配置变为 4→6，需另行确认 |

## 1. 目标与非目标

**目标**

- 修复当前证据错位：d01 引用「开源与自驱」而不是工作/项目实际使用；d10 只能引专业不能引学校/学历；d04 需引量化成果；同一句被 d07/d11 重复引用。
- 把抽取做成**契约可插拔**（稳定 `ResumeEvidenceBundle` 契约 + 独立 Skill），评分/图/API/前端不随提取器更换而改。
- 兼容论文/专利/获奖/证书/作品集等额外章节：固定扩展槽位 + 后端 `extra_sections` 兜底；**不丢字、偏移可逆、逐字可回验**。
- 保留旧链路可人工回退；失败显式，不静默降级；全链路版本/审计可复现。

**非目标**

- 不做 RAG/向量召回/重排/MinerU/VLM；不做人才库；不新增图节点；不改 11 维权重/总分公式/学历加分算法；不做前端新交互（仅可选展示章节标签/模式标识，非本轮必需）；不做多 worker 并发改造。

## 2. 总体流程（不新增节点）

```
hard_filter
  └─(pass)→ match_draft  [_run_match_pipeline]
               1) resume-extract（新 Skill，LLM 抽取 JSON）
               2) 后端校验：schema + 章节内逐字回验 + 覆盖守恒 + 字段绑定
               3) match-score@v0.2（只按 evidence_ids 打分）
               4) evidence_verify（共享校验：归属/槽位/字段/去重）
               5) 失败→ repair-evidence@v0.2（≤1 次，带原因/允许候选）→ 再校验
               6) 仍失败：核心维 insufficient_evidence 转人工；可选维 optional_missing 0 分
  aggregate_score → blue_team_reflect（复用 state 内 bundle，只重跑 match-score@v0.2 + 共享校验，不重抽）
  → hr_gate → question_gen / persist_and_notify
```

- `extract_profile`（硬门槛之前）**不动**；不进 `match_draft` 的淘汰/转人工候选人不产生抽取成本。
- `_after_ingest` 对 `rerun_from == "match_draft"` 的驳回重跑直接进入 `match_draft`，同样走 `_run_match_pipeline`。
- `match_draft`、`repair-evidence`、`evidence_verify`、`blue_team_reflect` **四处共用同一校验函数**（逐字 + 章节归属 + 槽位/字段允许 + 跨维去重），禁止初评严格、复评绕过。

## 3. 章节切分与 taxonomy 配置（config 4→5）

### 3.1 确定性章节切分（代码，canonical）

新增纯函数模块（建议 `app/services/resume_sections.py`，无 LLM、无外部依赖）：

- 输入：`parsed_text`（原文）与等长脱敏视图 `llm_redacted_text`（脱敏保持字符长度，如 `***` 掩码；两视图偏移一致）。
- 规则：
  1. Markdown 标题切分（`#`/`##` 为章节边界；`###` 及以下子标题**留在父章节**作为 item 内容，避免“详述 01..40”产生 40 个噪声 section）；`# 个人简历` 等文档标题不作为独立章节。
  2. 标题归一化后按 taxonomy 别名表归类；无标题/空简历/英文简历进入 fallback section「其他」（不丢字）。
  3. section 结构：`{section_id, label, category|null, char_start, char_end, source: rule|alias|fallback}`；区间在原文与脱敏视图上对齐且互斥（按 `\n` 衔接或包含分隔符，确保覆盖全文）。
  4. **覆盖守恒不变量**：所有 section 字符区间无重叠覆盖 `[0, len(parsed_text))`，长度之和等于 `len(parsed_text)`；每个 section 要么被 taxonomy 槽位消费，要么进入后端 `extra_sections`。
  5. 空章节/缺失章节合法：`present:false`；不含任何 item 的章节不得伪造内容。

### 3.2 taxonomy YAML（配置第 5 项）

文件：`config/rubrics/resume_taxonomy.yaml`；配置键 `rubric:resume_taxonomy`（沿用现有 `kind:logical_key` 约定）；不包含任何候选人数据。

类别（9 类，含别名与模板槽位映射；最终别名表以 YAML 为准）：

| taxonomy 类别 | 标题别名（示例，覆盖中英文与简历变体） | 对应模板槽位 |
| --- | --- | --- |
| `basic_info` | 基本信息、个人信息、联系方式、求职意向、求职期望、Profile | `basic_info` |
| `education` | 教育背景、教育经历、Education | `education` |
| `work_experience` | 工作经历、工作/实习经历、实习经历、工作经验、Work Experience | `work_experience` |
| `project_experience` | 项目经历、项目经验、Projects | `project_experience`（`###` 项目一/二 与子标题归入同一 section 的 items） |
| `skills` | 专业技能、技能清单、技能、技能特长、Skills | `skills` |
| `open_source` | 开源与自驱、开源项目、开源、作品集、GitHub、个人作品 | `open_source` |
| `publications_patents` | 论文、专利、论文与专利、公开成果、Publications、Patents | `publications` / `patents`（LLM 按条目内容分槽，二者均为扩展槽位） |
| `awards_certifications` | 获奖、奖项、荣誉、竞赛获奖、证书、资质、认证、Awards、Certifications | `awards` / `certifications` |
| `self_evaluation` | 自我评价、个人评价、个人总结、补充说明、Summary、其他 | `self_evaluation` |

- `extra_sections` 兜底：所有未匹配上述类别的标题（如「志愿经历」「培训经历」「校园经历」「语言能力」「论文答辩」等）进入后端生成的 `extra_sections`，`text` **直接取后端切片的原文**，不允许 LLM 改写或生成文本。
- 标题别名、`###` 处理、`个人简历` 文档标题忽略规则、fallback 规则、槽位字段与证据字段枚举（见 §4）均以 `config/rubrics/resume_taxonomy.yaml` 为单一真源（与 `resume-template-v1.json` 的字段名保持一致，不双写冲突定义）。

### 3.3 配置 4→5 契约改动（必须一起做）

| 位置 | 改动 |
| --- | --- |
| `app/core/config.py` | `CONFIG_FILES` 增 `resume_taxonomy.yaml`；`load_config` 读取并校验 YAML；`ConfigBundle` 增 taxonomy 字段；`raw_sha256`/`versions` 纳入；`bundle_hash` 覆盖第 5 项 |
| `app/core/config_store.py` | `SEED_ITEMS` 增 `("rubric", "resume_taxonomy", "rubrics/resume_taxonomy.yaml")`（默认 4→5 项）；`BUNDLE_SPECS["scene1"]` 增 `"rubric:resume_taxonomy"`；`prepare_items` 随 `ConfigBundle` 生成 |
| `scripts/config_sync.py` | 默认同步 5 项；`--with-personas` 时随配置项输出含 taxonomy（不改变人设 bundle 7 子项的逻辑，除非实现另有说明） |
| `app/core/runtime_cache.py` / 失效联动 | `bundle:scene1` 含 taxonomy；taxonomy 变更失效 `bundle:scene1` 相关 L1/L2 缓存并触发 `bundle_hash` 变化 |
| `config/settings.yaml` | 新增 `match_evidence` 段：`mode: structured_v1`（默认；人工可切 `legacy_v0_1`）、`extractor: llm_schema_v1`；仅白名单枚举，非法 fail-closed |
| 测试与口径 | 显式更新 `tests/test_config_sync.py`（默认 4→5、scene1 bundle 4→5 键、`versions` 键集）、`tests/test_m2_config_bundle.py` 及任何 M0/M1/M2 配置计数断言；**只允许显式更新预期值，不得删断言**。`README` 配置说明与 M0 数字口径在 S5 统一回写 |

**模板 JSON 存放（Q6 默认）**：`resume-template-v1.json` 放 `app/skills/assets/resume-template-v1.json`（代码资产，不进 config_items，保持 4→5），其 sha256 写入 `resume-extract` manifest/报告/step_runs；taxonomy YAML 与模板 JSON 分离（前者管“怎么切/怎么归类/别名”，后者管“输出字段/形态”）。

## 4. 冻结模板 `resume-template-v1`

依据：`plan-001` §3.2（用户 m01586 确认冻结）。在 §3.2 基础上按 eval-003 修正做**additive** 细化：`evidence` 记录为 `{quote, section_id, field?}`，其中 `field` 用于把引文绑定到条目字段（C2/K1）：

- 顶层固定：`schema_version`（`resume-evidence-v1`）、`template_version`（`resume-template-v1`）、`basic_info`、`education`、`work_experience`、`project_experience`、`skills`、`open_source`、`publications`、`patents`、`awards`、`certifications`、`self_evaluation`、`extra_sections`、`extraction_meta`。
- 槽位统一：`present: true|false`；`present:false` 时 `items`（或 `groups`/`text`）为空且 `evidence` 为空；未知/缺少章节不报错。
- 槽位字段（保持 plan-001 §3.2）：
  - `basic_info.items[]`: `{field, value, evidence:[{quote, section_id}]}`（`field` 为条目字段，如「姓名」「电话」「邮箱」「求职意向」）
  - `education.items[]`: `{school, major, degree, start, end, highlights[], evidence:[{quote, section_id, field}]}`；`field` 取值：school/major/degree/start/end/highlights
  - `work_experience.items[]`: `{company, role, start, end, responsibilities[], achievements[], tech_stack[], evidence:[{quote, section_id, field}]}`；`field` 取值：company/role/start/end/responsibilities/achievements/tech_stack
  - `project_experience.items[]`: `{name, role, start, end, background, responsibilities[], achievements[], tech_stack[], links[], evidence:[{quote, section_id, field}]}`；`field` 取值：name/role/start/end/background/responsibilities/achievements/tech_stack/links
  - `skills.groups[]`: `{category, items[], evidence:[{quote, section_id, field}]}`；`field` 取值：category/items
  - `open_source.items[]`: `{name, url, description, evidence:[{quote, section_id, field}]}`；`field` 取值：name/url/description
  - `publications.items[]` / `patents.items[]`: `{title, venue, authors[], year, evidence:[{quote, section_id, field}]}`（专利可无 venue/year 时留空）
  - `awards.items[]` / `certifications.items[]`: `{name, issuer, year, evidence:[{quote, section_id, field}]}`
  - `self_evaluation`: `{present, text, evidence:[{quote, section_id, field:"text"}]}`
  - `extra_sections[]`: `{label, text, section_id}` —— 由后端对未归类 section 补齐，**不要求 LLM 生成 text**；每项覆盖一个未映射 section 的完整原文切片
  - `extraction_meta`: `{language, missing_sections[], warnings[], confidence}` —— 仅审计与排错，**不能作为评分证据**
- 版本字段由后端填入/校验：LLM 若回显 `schema_version`/`template_version` 必须与当前配置一致（不一致 fail-closed），后端最终以配置值覆盖写入；`extractor_version` 由 Skill/manifest 写入。
- 扩展章节映射：论文/专利 → `publications`/`patents`；获奖/证书 → `awards`/`certifications`；作品集/GitHub → `open_source`；其余（志愿/校园/培训/语言等）→ `extra_sections`。

## 5. Skill 与管道契约

### 5.1 新 Skill：`resume-extract`

- 命名统一：注册名、manifest 目录、Prompt 名统一为 `resume-extract`（与用户 m01586 与 eval-003 一致；`plan-001`/`eval-002` 中的 `resume-evidence-extract` 为同一 Skill 的早期草案名，实施时不再混用）；`purpose` 为 `resume_extract`。
- 资产：`app/skills/manifests/resume-extract/{manifest.json,SKILL.md}`、`prompts/resume-extract.jinja2`（front-matter 版本 `resume-extract@v0.1`）、handler（建议 `app/skills/resume_evidence.py` 或 `scenario1.py` 内注册）、领域模型 `app/domain/resume_evidence.py`。
- manifest：`scenario: scenario1`、`order: 8`（未占用值；不进现有 1–7）、`prompt_version: resume-extract@v0.1`、`deterministic: false`、`input_schema`/`output_schema`（宽松 JSON Schema 子集；深度校验放 Pydantic）、`additionalProperties: false`。
- 输入（由 pipeline 装配，不读原始全文给 LLM）：`doc_id`、`sections`（`section_id/label/category/text_redacted` 切片）、`template_schema`（`resume-template-v1` 摘要）、`job` 基本信息（如需）、脱敏隔离标记 `<<<UNTRUSTED_DOCUMENT>>>`（沿用现有注入防护）。
- 输出：严格 Pydantic `ResumeEvidenceBundle`（§4）。
- 校验（handler 内 + 后端紧邻后处理，全部确定性）：
  1. schema/类型/枚举校验；`present:false` 与空数组一致；未知槽位字段拒绝；
  2. **章节内逐字回验**（K1）：对每条 `evidence.quote` 先按现有空白规范化定位，但必须限定在声明的 `section_id` 区间内（在 section 切片内定位并映射回原始 `parsed_text` 偏移；原 `_locate_quote` 仅全文首个匹配，不可直接复用）；越 section/找不到 → 该证据 `unverified` 并从主证据候选剔除（不得伪造偏移）；
  3. `field` 必须在模板允许的字段枚举内；
  4. **覆盖守恒**：所有 sections 要么被槽位消费、要么由后端补入 `extra_sections`（text 取原文切片）；全部 section 字符数之和 = `len(parsed_text)`；`extra_sections` 不接受 LLM 自造文本；
  5. 通过校验的证据分配 `evidence_id`：`ev:{doc_id}:{section_id}:{slot}:{item_index}:{field}:{start}:{end}`（唯一、带 section/item/field 维度；跨越 section 或无法定位的不生成 ID）；
  6. 把校验后的 bundle 写入 state：`resume_evidence_bundle`（含 sections 元数据、槽位 items、已验证证据目录、extra_sections 覆盖、版本元数据）；不写 `step_runs` 内容。

### 5.2 `match-score@v0.2`（消费已验证证据）

- Prompt：`prompts/match-score.jinja2` 升 `match-score@v0.2`（front-matter 版本）、manifest `prompt_version: match-score@v0.2`；输入不再给整篇简历，只给岗位/维度 rubric/维度→允许槽位字段规则/已验证证据目录（`evidence_id + slot + field + quote + section label + item 摘要`）；明确 `untrusted_document` 隔离。
- 输出（每维）：`{id, status, score, confidence, gap, evidence_ids[]}`；**不让 LLM 再抄 quote**；不输出总分/权重/检索分。
- 后端校验（共享函数 `validate_dimension_evidence`）：
  1. 每个 `evidence_id` 必须存在于本 run 已核验证据目录，且该证据未被其他维度引用（**跨维去重**，结构性修复 d07/d11 复用）；
  2. 维度 → 槽位/字段允许表（§6）必须满足；`scored` 维度至少 1 条有效证据；
  3. **主引用回填**：取首个有效 `evidence_id` 解析出 bundle 的 quote/span/section，回填 `DimensionScore.quote/span`（保持单 quote/span，不扩多证据数组）；其余 evidence_id 进审计元数据；
  4. 任何校验不通过 → 记 miss（带原因、拒绝的 evidence_id、允许的槽位/字段/候选证据），进入 `repair-evidence@v0.2`（≤1 次）；仍失败：核心维 `insufficient_evidence` 转人工，可选维 `optional_missing` 0 分（K9）；不得把 `summary`/`extraction_meta` 当证据；
  5. 四处共用：`match_draft` 初评、`repair-evidence` 复验、`evidence_verify`、`blue_team_reflect` 复评后校验都调用同一函数；蓝军复评直接复用 state 内 bundle，**不重抽**（`provider` 的 `resume_extract` 调用数初评 1、复评后仍 1）。

### 5.3 `repair-evidence@v0.2`

- 现有 `repair-evidence` Skill 升级：prompt `match-evidence-repair@v0.2`（或新增版本文件，S3 定），输入带 miss 列表（原因/允许槽位/允许字段/候选 evidence_id 清单/维度），输出修正后的维度评分与 evidence_ids；最多 1 次；repair 后再次走共享校验，不允许绕过章节/字段/去重校验；蓝军复评与初评同样适用。

### 5.4 版本与审计

- `state`（TypedDict total=False，新增字段为加法）：`resume_evidence_bundle`（运行期内容）、`resume_section_meta`、`resume_evidence_meta`（schema/template/extractor/taxonomy 版本、覆盖计数、回验通过/失败数）。
- 业务表：已验证证据落现有 `evidence_spans`；`match_reports.report_json` 增可选审计元数据（`match_evidence_mode`、`resume_schema_version`、`resume_template_version`、`resume_extractor_version`、`resume_taxonomy_version/hash`、`resume_template_hash`、`section_coverage`、`dimension_evidence_ids` 或等价映射）；不新增 DB 表（若 S2 发现报告体积/检索需求必须落全量 items，再单独评审 schema 变更）。
- `step_runs` 白名单（仅元数据，K6）：`skills[]` 自动含 Skill 调用版本/hash/模型/mode/tokens/latency/ok/error；`_summarize_result` 的 match_report 摘要仅追加 `match_evidence_mode`、`resume_schema_version`、`resume_template_version`、`resume_extractor_version`、`section_count`、`extra_section_count`、`evidence_verified_count`、`evidence_unverified_count`、`repair_attempts` 等计数/版本；**不得写 items、quote、parsed_text、姓名/手机/邮箱/PII**。
- 兼容：`MatchReport`/API 既有字段与前端类型不变；新增字段均带默认值（additive）；旧报告/旧 bundle 版本不兼容时 fail-closed 并给出可读错误。

## 6. 维度 → 槽位/字段允许映射（初稿，以 `resume_taxonomy.yaml` + rubric 校验为准）

| 维度 | 允许槽位（字段） | 禁止/约束 |
| --- | --- | --- |
| d01 核心技能匹配 | `work_experience`（achievements/responsibilities/tech_stack）、`project_experience`（achievements/responsibilities/tech_stack） | 仅 `skills` 清单罗列或自评摘要不足以 `scored`；需体现实际使用 |
| d02 技能深度 | `work_experience` / `project_experience` 的技术难点、职责/成果字段 | 仅技能清单不足；与 d01 不得复用同一 evidence |
| d03 项目相关度 | `project_experience`（background/responsibilities/achievements/tech_stack）；可辅 `work_experience` | 需与岗位领域相关 |
| d04 项目成果与量化影响 | `project_experience.achievements`、`work_experience.achievements` | quote 必须体现量化成果（数字/指标/提升幅度） |
| d05 年限与职级匹配 | `work_experience`（start/end/role）、`education`（start/end 仅作辅助） | 不得仅靠自评或无日期摘要 |
| d06 职责范围与协作复杂度 | `work_experience`（responsibilities/achievements/role）、`project_experience`（responsibilities/role） | — |
| d07 领域/行业背景 | `work_experience` / `project_experience`（行业/领域相关职责与成果） | 与 d11 同一 evidence 不可复用 |
| d08 论文/专利/开源与公开成果 | `publications` / `patents` / `open_source` / `awards` | 对应 item 的 title/venue/name/description 等字段 |
| d09 专业资质/技术认证 | `certifications` / `awards` | — |
| d10 教育专业相关度 | `education[].major` 字段的 evidence | **仅允许 major 字段**；禁止 school/degree/start/end；quote 需含专业相关词，不含院校/学历层级词（后端字段+文本校验） |
| d11 成长轨迹与学习敏锐度 | `work_experience` / `project_experience` 的时间、职责/技术栈演进证据 | `self_evaluation` 不可单独作证据；与 d07 去重 |

- 证据必须 `evidence_id` 指向已核验且字段绑定正确的证据；同一 `evidence_id` 跨维重复 → 后者记 miss（或按 repair 规则修正）；无满足条件的证据时：核心维 `insufficient_evidence` 转人工、可选维 `optional_missing` 0 分。
- 该映射表作为 taxonomy/config 版本化资产的一部分，与 `config/rubrics/match_11d.yaml` 的维度定义对齐；修改需升版本并跑 golden/契约测试。

## 7. 失败、降级与 legacy 策略

- **默认显式失败**：`resume-extract` 失败（PROMPT_ERROR/LLM_BAD_JSON/schema/覆盖不守恒/全部证据不可回验）或 `match-score@v0.2` 失败 → 沿用现有 `match_draft` 语义置 `status=ERROR` 并持久化，不静默回退。
- **legacy `legacy_v0_1`**：仅通过 `config/settings.yaml` 的 `match_evidence.mode: legacy_v0_1` 人工配置切换，报告与 `step_runs` 写入 `match_evidence_mode=legacy_v0_1` 及原因；不自动切换。旧链路 `match-score@v0.1` 原逻辑保留。
- **legacy 注册（Q2 默认）**：因 manifest `prompt_version` 静态 + `_render_prompt` fail-closed，`match-score` 升级 v0.2 后旧版需独立注册名 `match-score-legacy`（旧 handler + 旧 prompt `match-score-v0.1.jinja2`），Skill 总数 7→9、模板总数 11→13；若用户确认不保留 legacy，则只新增 `resume-extract`（8/12）并删除开关（需用户书面确认后才可省）。两套模式均跑回归，报告/筛选列表标明模式。
- **空/缺章节**（K9）：`present:false`/空章节不是错误；无证据时按上面核心/可选维规则处理，不伪造 0 分或假引用。
- **成本**：首轮多 1 次 LLM 调用（`resume_extract`），`blue_team_reflect` 不增；bundle 在 state 内复用；跨 run 缓存（键含 `doc_sha256, template_version, extractor_version, prompt_version, schema_version`）首版不做；真实时延/token 与抽取质量未实测，S4 做 Mock 与（如获准）真实双模式对比。

## 8. 测试、门禁与契约断言（实施时）

- **新增测试（建议文件）**：`tests/test_resume_sections.py`（切分/别名/`###`/覆盖守恒/偏移可逆/空/英文/缺章/额外章节）、`tests/test_resume_extract_skill.py`（manifest/prompt 版本、schema 负例、章节内回验、越界/伪造 quote、字段枚举、extra_sections 后端兜底、PII 不进 step_runs）、`tests/test_match_score_v2.py`（证据 ID/主引用回填/11 维映射/跨维去重/d10 专业/ d04 量化/repair ≤1/核心转人工/可选 0/蓝军复用不重抽/四处共用校验）、`tests/test_match_evidence_legacy.py`（如保留 legacy）。
- **可插拔契约测试**：FakeExtractor 返回合法/非法 bundle 时评分/报告不变；未知 extractor 配置 fail-closed；换模板/加章节不改图/API；`tests/test_scene1_contract.py` 16 节点与冻结边不变。
- **显式更新的既有断言**（不得删断言）：`tests/test_skill_manifests.py`（EXPECTED_NAMES 7→8/9、len/order）、`tests/test_prompts_m1.py`（TEMPLATE_NAMES 11→12/13、match-score@v0.1→v0.2 或 legacy 并存）、`tests/test_m1_step_audit.py`（节点主 prompt 版本/match-score 版本/摘要白名单）、`tests/test_m1_prompt_wiring.py`、`tests/test_config_sync.py`（5 项/bundle 5 键）、`tests/test_m2_config_bundle.py`、`tests/test_golden.py` 及 `scripts/golden_schema.py`、`scripts/validate_golden.py`（新增可选 `evidence_expectations`，`extra=forbid`；36 份原文不动；人工标 6–8 份覆盖强/中/弱/空/英文/无教育/有项目/额外章节）。
- **回归门禁基线（当前，实施后按新增用例显式更新）**：全量 `pytest` 571 passed、m0_contract 322、m1_contract 86、m2_contract 63、m3_contract 11、rag 43、`validate_golden.py --strict` PASS、`check_docs_consistency.py` PASS；前端 `npm run typecheck/build` 与既有 E2E 不回归（本方案默认不改前端）；代码卫生/中文注释/manifest JSON/无 `.env` 读取/不 push。
- **对比验收样本**：`resume-009`（真实模式已生成 app-f4cb6323）修复前后对比：d01 必须来自工作/项目实际使用而非「开源与自驱」或仅技能清单；d10 仅 major；d07/d11 不重复引用同一证据；额外章节（论文/专利/获奖）不丢失且可回验。

## 9. 实施切片（待用户批准后按序开工）

| 切片 | 内容 | 主要产出 | 估算 |
| --- | --- | --- | --- |
| S0 前置确认 | 用户确认 Q1–Q6（切片开工、legacy、+1 调用、golden 改动、证据模型、模板 JSON 位置） | 本方案定稿/用户口径记录 | 0 |
| S1 章节与配置 | 确定性章节切分模块、taxonomy YAML、模板 JSON 冻结、`ResumeEvidenceBundle` 模型、配置 4→5 全链路与测试 | `resume_sections.py`、`config/rubrics/resume_taxonomy.yaml`、`app/skills/assets/resume-template-v1.json`、config 4→5、测试 | 1–1.5 人日 |
| S2 抽取 Skill | `resume-extract` manifest/SKILL/prompt/handler、章节内逐字回验、MockProvider 输入感知、state/业务落库契约、`_summarize_result` 白名单、单测 | Skill 资产、handler、测试；`step_runs` 仅元数据 | 1.5–2 人日 |
| S3 评分与图接线 | `match-score@v0.2` + `repair-evidence@v0.2`、`match_draft` 共享 pipeline + 蓝军复用、四处共用校验、字段/槽位映射与去重、主引用回填、legacy 切换、审计/报告元数据、显式更新既有断言 | 评分/修复/校验实现、图接线、测试、全量/契约回归 | 2–3 人日 |
| S4 金标与实测 | golden 可选 `evidence_expectations` + 人工标注 6–8 份 + 负例、36 份回归、resume-009 前后对比、Mock/（获准后）真实双模式时延/token 记录 | golden 资产/测试/对比报告 | 1–2 人日 + 人工标注 |
| S5 文档与评审 | README 口径更新（结构化证据抽取为主路径、RAG 草案标注为未采用/未来备选）、check_docs、独立复评、用户验收 | 文档、独立复评报告、验收记录 | 0.5–1 人日 |

合计约 **6–9 人日 + 用户模板/标注确认 + 独立复评**，均为估算，未验收；S3 不压缩、不与 S4 合并；每片单独中文 commit，不 amend/push/tag/改历史，不动 `docs/reviews/**` 既有归档。

## 10. 未验收与风险

- 未验收：真实 LLM 下 `resume-extract` 的 schema 一次通过率、抽取/归属准确率、时延与 token 成本；真实样本（尤其英文/扫描 PDF/多栏/超长）的切分准确率；用户真实模板；golden 维度级人工标注；实现代码尚未编写。
- 风险：同句多 section 回验错配（K1 以 section 内定位缓解）；LLM 摘写字段无原文支持（要求 quote 逐字+字段绑定）；`summary` 被误当证据（K9 禁止）；taxonomy/模板/manifest 双真源（单一真源 + 版本/哈希入审计）；step_runs 写内容触碰 PII（K6 白名单测试）；版本/计数断言未同步导致 M0–M3 回归（K5 显式更新）；真实成本超预期（S4 双模式实测后定默认）。
- **明确不在本轮**：RAG/Milvus/BGE/MinerU/VLM、人才库、多 worker 并发锁改造、前端新交互、M4/M5。
