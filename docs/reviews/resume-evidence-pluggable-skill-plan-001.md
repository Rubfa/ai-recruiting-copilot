# 简历固定 Schema 证据抽取（方案二强化 + 可插拔 Skill）方案草案

> 状态：**讨论稿，未实施**。用户已确认采用方案二（固定 JSON Schema 约束证据抽取），并要求：① 以用户简历格式为 JSON 模板基准；② 兼容候选人多出论文等额外章节（可扩展字段）；③ 做成可插拔 Skill，降低后续维护成本。
> 约束：本文件只落盘方案，不修改任何代码/Prompt/测试/配置；M3 用户验收基线 `8e1d3be` 不动；先交 evaluator-2 评估可行性，评估通过并经用户拍板后再实施。
> 方案基线：`bda40d8`（已归档 `resume-evidence-scheme-eval-001.md`，推荐方案二强化版：固定 JSON Schema + 确定性章节切分 + 后端归属/槽位/去重校验，本轮不做 RAG）。

## 1. 背景与已确认前提

1. **问题根因**：`match-score` v0.1 把整篇简历交给 LLM，只要求 `quote` 为原文逐字子串；后端只做逐字+偏移回验，不校验引文所在章节、槽位与跨维重复。实测 d01「核心技能匹配」引用了「开源与自驱」段的“深度使用 Codex / Claude Code / Cursor…”，d07/d11 重复引用同一句。
2. **已确认方向**：方案二强化版——固定 JSON Schema 约束 LLM 按简历结构抽取证据，确定性章节切分 + 后端章节/槽位/去重回验；**本轮不引入 RAG/Milvus/BGE/重排/MinerU/VLM**。
3. **新增诉求**：
   - JSON 格式**严格按用户简历模板**（当前可对照 `data/_synthetic_resume_kit/resumes/resume-009-strong.pdf` 的章节结构起草：教育背景 / 工作实习经历 / 项目经历 / 技能清单 / 开源与自驱 / 自我评价；**最终以用户提供的真实简历样本冻结 `resume-template@v1`**）。
   - 候选人简历多出「论文/专利/获奖/证书/作品集/志愿经历」等章节时必须兼容：既要有常见扩展槽位，也要有兜底 `extra_sections`，**未知章节不得丢弃**。
   - 把方案二做成**可插拔 Skill**：后续可替换提取器（规则/更强模型/未来 RAG）、增删章节槽位或调整 Prompt 时，不牵动评分、图结构、API 与前端；维护成本低、可回退、可版本化。
4. **不改代码**：本文件与 evaluator-2 评估报告均只写 docs/reviews/**；实施另起任务。

## 2. 总体方案（推荐设计 A：拆分「证据抽取 Skill」+「评分 Skill」）

### 2.1 两种候选结构（交 evaluator-2 评估取舍）

- **设计 A（推荐）：`resume-evidence-extract` 可插拔 Skill + `match-score` 消费结构化证据**
  - `resume-evidence-extract`：输入规范正文 + 章节 + 模板 schema，输出固定 JSON 的 `ResumeEvidenceBundle`（有/无 + 条目 + 逐字证据 + section 引用）；后端做 schema 校验、逐字/偏移/章节归属回验、未知内容兜底。
  - `match-score` v0.2：只读 `ResumeEvidenceBundle` 与 rubric，输出 11 维分数 + 对 bundle 中证据的引用 + gap；后端校验维度→槽位允许映射、跨维去重、repair ≤1、核心维/可选维降级。
  - 蓝军复评复用同一份 `ResumeEvidenceBundle`（不重复抽取），复用同一校验/去重。
  - 优点：抽取器可插拔（换实现不动评分/graph/API）；职责清晰、可复用（题库/搜索/候选人检索后续可共享）；Prompt 与 schema 解耦；缺点：首次筛选多 1 次 LLM 调用（须评估成本/时延与缓存）。
- **设计 B：单 Skill `match-score@v0.2` 内部一步完成抽取+评分**（一份固定 JSON 同时含各槽位证据与 11 维分数）
  - 优点：LLM 调用次数不增、改动面小；
  - 缺点：抽取与评分耦合，复用性差；换抽取器/加槽位要动评分 Prompt 与 schema；“可插拔”只能停留在 Prompt 版本层。
- **设计 C：扩展现有 `extract-profile` Skill**（复用其已抽取的 profile 字段）
  - 优点：少一个新 Skill；
  - 缺点：`extract-profile` 同时服务题单/面试/其他用途，字段与口径耦合；改坏影响面大；证据槽位与画像字段不是一回事。作为对照评估。

**Lead-2 倾向设计 A**，请 evaluator-2 从可维护性、可复现性、成本/时延、改动面、风险与实施工期独立评估并给出推荐。

### 2.2 图与调用点约束（冻结契约）

- **不新增 Scene1Graph 主节点**：M0/M1 冻结的 12 主节点 + 4 辅助节点契约不变（`SCENE1_NODE_NAMES`、`tests/test_graph.py` 等不能回归）。
- 在现有 `match_draft` 节点与蓝军复评内部调用点（`app/engine/graph.py` 中 `match-score` 的两处调用：`match_draft` 与 `blue_team_reflect` 复评）统一走一个共享函数（如 `_run_match_pipeline`）：
  1. `resume-evidence-extract`（新 Skill，可插拔配置选择实现）；
  2. `match-score`（v0.2，消费 bundle）。
- `step_runs` 继续按节点记录；`output_json` 白名单摘要中追加 `pipeline_skills`/`schema_version`/`template_version`/`extractor` 等元数据（不落原始 PII；引文与现有 MatchReport 口径一致）。是否额外记录子步骤审计由 evaluator-2 评估。
- 可回退：配置开关（如 `match_evidence.mode: structured_v1 | legacy_v0_1`，默认在验收后切 `structured_v1`；M3 冻结期不动）允许关闭新链路回到当前 `match-score` v0.1。

## 3. 简历模板与固定 JSON Schema（`resume-evidence-v1`）

### 3.1 设计原则

- **固定顶层结构 + 槽位对象**：每个槽位统一输出 `present: true|false` + `items`/`evidence`；缺失章节合法（`present:false`、空数组），不要求每段必填（golden 中仅 1/36 有「项目经历」标题、4/36 无教育、1 份英文、1 份空简历 → 必须容错）。
- **严格但不脆弱**：LLM 只输出引文 `quote` + `section_id`（+ 可选 `item_ref`），**不让 LLM 输出偏移/页号**；偏移由后端在规范 Markdown 上定位；引文必须逐字存在于输入 `sections[].text` 与所声明 `section_id` 区间内，越界拒绝。
- **可扩展**：常见扩展槽位内建（可配置）；未知标题归 `extra_sections[]`（保留 `label` + `text` + `evidence`，不丢字）；新增槽位优先改配置/模板版本，不改代码结构（`extra_sections` 兜底）。
- **版本化**：`schema_version`、`template_version`、`prompt_version`、`prompt_hash` 全链路落库/落 `step_runs`；模板/schema 变更显式升版本，旧报告仍可回放。

### 3.2 顶层字段（草案 v1）

```json
{
  "schema_version": "resume-evidence-v1",
  "template_version": "resume-template-v1",
  "basic_info": {"present": true, "items": [{"field": "姓名", "value": "***", "evidence": [{"quote": "姓名：***", "section_id": "sec-0"}]}], "evidence": []},
  "education": {"present": true, "items": [{"school": "...", "major": "...", "degree": "...", "start": "...", "end": "...", "highlights": ["..."], "evidence": [{"quote": "...", "section_id": "sec-1"}]}]},
  "work_experience": {"present": true, "items": [{"company": "...", "role": "...", "start": "...", "end": "...", "responsibilities": ["..."], "achievements": ["..."], "tech_stack": ["..."], "evidence": [{"quote": "...", "section_id": "sec-2"}]}]},
  "project_experience": {"present": true, "items": [{"name": "...", "role": "...", "start": "...", "end": "...", "background": "...", "responsibilities": ["..."], "achievements": ["..."], "tech_stack": ["..."], "links": ["..."], "evidence": [{"quote": "...", "section_id": "sec-3"}]}]},
  "skills": {"present": true, "groups": [{"category": "后端", "items": ["Python", "FastAPI"], "evidence": [{"quote": "...", "section_id": "sec-4"}]}]},
  "open_source": {"present": true, "items": [{"name": "...", "url": "...", "description": "...", "evidence": [{"quote": "...", "section_id": "sec-5"}]}]},
  "publications": {"present": false, "items": [{"title": "...", "venue": "...", "authors": ["..."], "year": "...", "evidence": [{"quote": "...", "section_id": "sec-?"}]}]},
  "patents": {"present": false, "items": []},
  "awards": {"present": false, "items": []},
  "certifications": {"present": false, "items": []},
  "self_evaluation": {"present": true, "text": "...", "evidence": [{"quote": "...", "section_id": "sec-6"}]},
  "extra_sections": [{"label": "作品集", "text": "...", "evidence": [{"quote": "...", "section_id": "sec-7"}]}],
  "extraction_meta": {"language": "zh", "missing_sections": ["publications"], "warnings": [], "confidence": 0.9}
}
```

- 说明：`present:false` 的槽位仍输出空 `items` + 空 `evidence`；`extra_sections` 是逃生舱，未知/新增章节（如“志愿经历”“培训经历”“作品集”“竞赛获奖”）必须进入这里而不是丢弃。
- 槽位字段集合以 `resume-template-v1` 配置为准（YAML/JSON schema 资产，不放 Prompt 里硬编码）；扩展槽位（`publications/patents/awards/certifications/portfolio/volunteer/campus/training/languages`）全部可选，缺省合法。
- `extraction_meta` 只做审计与排错，不参与评分。

### 3.3 输入给 LLM 的结构

- `sections[]`：确定性章节切分产出的 `{section_id, label, text, present}`（text 为与 `parsed_text` 等长对应的脱敏视图切片；不含原始 PII）。
- `template_schema`：当前 `resume-template-v1` 的槽位定义与枚举（含扩展槽位清单）。
- `untrusted_document`：仍用 `<<<UNTRUSTED_DOCUMENT>>>` 开闭隔离，执行现有注入防护；`quote` 仍逐字取自脱敏文本（允许 `*` 掩码）。

## 4. 可插拔 Skill 设计

### 4.1 新增 Skill：`resume-evidence-extract`

- 注册方式：沿用现有 SkillRegistry / JSON manifest 机制：
  - `app/skills/manifests/resume-evidence-extract/manifest.json`（`scenario: scenario1`、`order` 在 match-score 之前、`prompt_version: resume-evidence-extract@v0.1`、`deterministic: false`、`input_schema`/`output_schema` 完整、`additionalProperties: false`）
  - `app/skills/manifests/resume-evidence-extract/SKILL.md`
  - `prompts/resume-evidence-extract.jinja2`（front-matter 版本 + 中文 prompt）
  - handler（如 `app/skills/resume_evidence.py` 或 `scenario1.py` 内注册；实现 `ResumeEvidenceExtractor` 协议）
- 输入：`doc_id`、`parsed_text`、`llm_redacted_text`、`sections`（来自确定性切分）、`template_schema`（模板/槽位定义版本）。
- 输出：`ResumeEvidenceBundle`（Pydantic/JSON schema 严格校验）。
- 后端确定性校验（handler 内或紧邻后处理）：
  1. 严格 schema/类型校验（复用现有 `LLM_BAD_SCHEMA` 可重试路径）；
  2. 每条 `evidence.quote` 在对应 `section_id` 区间内逐字定位；跨 section/找不到 → miss（进入 repair 或显式拒绝，不伪造偏移）；
  3. 任何 section 未覆盖/未分类的文本进入 `extra_sections` 或保留标记，禁止丢字；
  4. 输出不信任 LLM 给出的章节外内容；`section_id` 必须来自输入 sections。
- 可插拔点：
  - **策略选择**：配置 `match_evidence.extractor`（默认 `llm_schema_v1`；可换 `stub`/未来 `rag_bundle_v1`），由 SkillRegistry 注册表或工厂选择 handler；不改变下游接口。
  - **输出契约稳定**：`ResumeEvidenceBundle` 是稳定契约；新提取器只需产出同一契约并通过同样校验，`match-score`、报告结构、API、前端、golden 断言无需改动。
  - **模板/槽位可配置**：`config/schemas/resume-template-v1.json`（或 YAML）+ 可选的 `config/rubrics/resume_slot_map.yaml`（维度→允许槽位）；新增章节/字段=改配置 + 升 `template_version` + 测试，不动图/服务层。
  - **回退**：配置关闭时走当前 `match-score` v0.1 兼容路径；新链路异常时显式降级/报错，不静默伪装通过。

### 4.2 `match-score` 消费结构化证据（v0.2）

- 输入改为 `ResumeEvidenceBundle`（+ job + rubric_dims + 维度→允许槽位映射），不再需要整篇原文；输出仍为 11 维：`id/status/score/evidence_refs[]/gap/confidence`（`evidence_refs` 指向 bundle 中的 `section_id + quote` 或条目索引），不输出总分/权重/检索分。
- 后端校验：
  - 每维至少一条有效证据才能 scored；引用的证据必须存在于 bundle 且归属该维允许的槽位（如 d01 必须来自 `work_experience`/`project_experience` 的实际使用证据，**仅 `skills` 关键词清单不足**；d10 只看专业不看学历院校，需 rubric 口径确认）；
  - 同一证据被 >1 维引用 → 去重/拒绝（结构性修复 d07/d11 重复引用）；
  - 校验失败走 `match-evidence-repair`（升版，输入带允许槽位与拒绝原因）≤1 次；仍失败：核心维 `insufficient_evidence` 转人工、可选维 `optional_missing` 0 分；
  - 蓝军复评共享同一 bundle 与校验器，禁止绕过。
- `MatchReport` 新增可选审计字段（如 `evidence_schema_version`/`resume_template_version`/`extractor`/`section_id` 元数据），总分/维度分/权重规则不变，前端展示证据可带章节标签。

## 5. 维护性与“可插拔”的实际含义

- **换提取器（规则/模型/RAG）**：新增 handler + manifest（同一输出契约），切配置即可；评分、校验、图、前端不动。
- **加章节/字段（如论文、专利、获奖、作品集）**：优先改模板/槽位配置 + 升版本；未知章节自动入 `extra_sections`，无需改代码。
- **改 Prompt/模型**：Prompt 版本 + manifest fail-closed（现有机制），旧 `schema_version/prompt_version` 落库可回放；金标可锁定。
- **不承诺零测试成本**：schema/槽位映射/Prompt 版本变化必须同步契约测试与 golden 标注；可插拔降低的是“图/服务/前端改造”成本，不是取消验证。
- **风险提示**：LLM 仍可能把引文放错槽位/漏抽——后端严格校验拒绝，失败显式降级；非标准/英文/空简历走 missing_sections/extra_sections；两次 LLM 调用成本/时延需实测，蓝军复评缓存 bundle 避免重复抽取。

## 6. 实施切片（待批准后）

1. **S1 模板与契约**：`resume-template-v1` schema 资产 + `ResumeEvidenceBundle` 领域模型 + 确定性章节切分/偏移模块 + 单测（用户简历结构 + 论文等扩展章节 + 缺章节/英文/空简历）。
2. **S2 抽取 Skill**：manifest/SKILL.md/prompt/handler + schema/逐字/章节校验 + MockProvider 输入感知 + `tests/test_*`（可插拔契约、未知章节、越界拒绝、版本 fail-closed）。
3. **S3 评分与图接线**：`match-score` v0.2 + `match-evidence-repair` v0.2 + 蓝军复评同步 + `match_draft` 内部共享 pipeline（不新增节点）；`step_runs`/报告元数据；旧开关回退。
4. **S4 金标与回归**：补 golden 维度级证据/槽位标注（需用户确认改 golden schema/测试）；resume-009 修复前后对比（d01 引用工作/项目证据、d07/d11 去重）；全量/m0 322/m1 86/m2 63/m3 11/golden/check_docs 门禁；真实/Mock 对比。
5. **S5 文档与评审**：README 口径更新（替换本次草案的 RAG 主路径表述为“已实施的结构化证据抽取”，RAG 留作后续增强）、独立复评与用户验收。

## 7. 待评估问题（交 evaluator-2）

请按可行性、改动成本、可维护性/可插拔性、可复现性、评分公平性、性能/成本、失败模式、验收与工期独立评估，重点回答：

1. 设计 A（抽取 Skill + 评分 Skill 两段）与设计 B（单 Skill 合并）哪个更合适？是否值得多一次 LLM 调用？蓝军复评复用 bundle 是否可行？
2. 在**不新增 Scene1Graph 节点**（冻结 12 主节点契约）的前提下，`match_draft` 内部调用两个 Skill 的审计、错误处理、repair/降级路径是否可行？有无更干净做法？
3. 固定 JSON Schema 的“用户简历模板 + 扩展槽位 + extra_sections”设计是否能覆盖 golden 36 份与未来拓展（论文/专利/获奖/作品集/英文/空简历）？是否存在过度拟合或漏字风险？
4. `resume-evidence-extract` 作为 SkillRegistry manifest 插件 + 配置选择的方案，是否真的可替换/易维护？需要哪些契约测试来证明“插拔不破坏评分”？
5. 与现有 `extract-profile` Skill 的边界与是否应复用；对 M0–M3 既有测试/签收契约的影响与回归风险。
6. 需用户拍板的事项（真实简历样本冻结 template v1、是否改 golden schema、是否接受首轮多一次 LLM 调用、是否保留 legacy 开关）。

## 8. 明确不在本方案内

- 不引入 RAG/Milvus/BGE/重排/MinerU/VLM（方案一留作未来长简历/非标准简历增强，另案评估）。
- 不改任何业务代码/Prompt/测试/配置；不 push；不动 M3 基线 `8e1d3be`；不启动 M4/M5。
