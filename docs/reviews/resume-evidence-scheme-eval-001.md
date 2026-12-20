# 简历证据匹配方案评估：知识库 + RAG vs 固定 JSON Schema Prompt

> 评估性质：讨论性独立评估，**不是签收**。只读核查代码、配置与数据；未修改任何业务代码/测试/Prompt/配置，未写临时文件。
> 评估基线：`5634b17`（README 落盘「简历章节切分与 RAG 证据召回」设计草案，未实现）；M3 代码基线 `8e1d3be`；工作树 clean。
> 评估人：evaluator-2；报告路径：`docs/reviews/resume-evidence-scheme-eval-001.md`。

## 0. 结论摘要

**推荐：方案二强化版 —— 固定 JSON Schema + 确定性章节切分 + 后端归属/槽位/去重回验；不引入 Milvus / BGE / 重排 / MinerU / VLM / 新集合。**

- 两个原方案的划分并不对称：方案一（RAG）是「检索架构 + 证据召回」；方案二（固定 JSON Schema Prompt）只改了输出格式。**根因是"证据归属无人校验"**——`match-score` v0.1 只要求 quote 是整篇原文的逐字子串，`graph.py` 的 `evidence_verify` 只回验子串与偏移，不校验这句话位于哪个章节、属于哪个槽位、是否被其它维度重复引用。**纯方案二不改校验，只会在错位引文外面套一层固定 JSON，错位照旧**；反之，方案一也不能确定性地保证章节归属（召回错块就会引错/漏证，且引入新的不可控面）。
- 因此推荐的不是"纯模板方案二"，而是 **方案二 + 最小章节结构**：后端确定性切分简历章节，match-score v0.2 输出固定结构（每维 `status` + `evidence[]` 含 `quote`/`section`/`chunk_id`），后端按「允许章节映射 + 槽位约束 + 跨维去重」回验；失败 repair ≤1 后按核心维 `insufficient_evidence` / 可选维 0 分降级。**不建向量库、不调嵌入/重排、不引入 MinerU/VLM**。
- **方案一（知识库 + RAG）不建议作为当前第一阶段主路径**：成本、时延、外部依赖与新增失败面偏高，而收益对当前语料规模有限。可作为后续「长简历/多栏/扫描件增强」的裁剪阶段：仅对长简历按章节块做轻量召回，检索分仍与总分严格隔离。
- **推荐成立的条件**：(1) 用户确认走"章节切分 + Schema 回验"而非 RAG；(2) 允许新增确定性章节切分模块与 `match-score@v0.2`（Prompt、manifest、wire 测试同步改）；(3) 接受修复期 golden 需新增「维度→期望章节/证据」标注（当前 `expected_evidence_quotes` 未被任何代码消费）；(4) 蓝军复评路径（`graph.py:821` 直接再调 `match-score`）同步升级，否则复评会把旧错法带回来。
- **需用户/Lead-2 决策的事项**：是否批准方案二强化版进入实现；是否先补标注再做实现；方案一是否确定本轮不做（若要做需先确认 MinerU 本地/在线与 PII 边界）。

## 1. 问题根因（代码事实，已只读核实）

1. `prompts/match-score.jinja2` v0.1（system+user）：USER 只传 `job / rubric_dims / profile_summary / llm_redacted_text`（**整篇简历**）；每维只要求 `quote` 为原文逐字子串（允许 `*` 掩码），`score/status/gap/confidence`；**无章节字段、无"该维应看哪些章节"的约束、无槽位/角色要求**。
2. `app/engine/graph.py` `match_draft`（L557-594）→ `evidence_verify`（L596+）：只对 `status=scored` 的维度调用 `verify_evidence(parsed_text, quote, doc_id, field=f"dim:{id}", ...)`，该函数（`app/services/matching.py:157-193`）仅做空白规范化子串定位 + 偏移回切原文；**不判断引文所在章节/槽位**。失败走 repair ≤1 后 `_degrade_unverified`（`graph.py:268-301`）：核心维 `insufficient_evidence score=None`、可选维 `optional_missing 0.0`。
3. **跨维重复引用在结构上无法被发现**：`make_evidence_id`（`app/services/matching.py:131-132`）为 `ev:{doc_id}:{field}:{start}:{end}`，`field` 含维度 id，同一句被 d07/d11 引用会生成两个不同 evidence_id；`build_match_report`（`:342-347`）只按 evidence_id 去重 → 不会判重。
4. `config/rubrics/match_11d.yaml` v0.1 已定义 11 维权重、core/optional（d08、d09 为 `core:false`）、anchors 5/3/1、`evidence_requirement`、`education_bonus`、阈值与蓝军参数；**d01 的 `evidence_requirement` 明确要求"在项目/工作/实习中实际使用该技能的后果或产物，而非关键词命中"**。当前 Prompt 与校验都没有把这条落成可校验的结构约束。
5. 实测引文核对（诚实边界）：README.md:300 记载 `app-f4cb6323`（resume-009）d01 引用「开源与自驱」段“深度使用 Codex / Claude Code / Cursor…”而简历另有「技能清单」段、d07/d11 重复引用同一句；本次只读核对 `data/recruit.sqlite`：`screening_runs` 65 行、`step_runs` 524 行（含 8 行 `app-f4cb6323`，其中 1 行 `output_json` 可检索到该 id）、`match_reports` **0 行**，无法在本机业务库复现该次引文原文 → 该实测引文本身标 **未验收**；但"无章节/槽位校验、无跨维去重"的根因机制已由源码证实（**通过**）。

## 2. 两个方案逐项对比（必评 10 维）

| # | 评估维度 | 方案一：知识库 + RAG | 方案二：固定 JSON Schema Prompt（纯模板） | 方案二强化（推荐） |
|---|---|---|---|---|
| 1 | 问题根因解决度 | 有改善但非确定性：召回块缩小范围，可降低错引；但**检索本身可能召错/漏召**，且若不校验章节归属仍能引错块。 | **不足**：只改输出格式，输入仍是整篇，无章节/槽位/去重校验 → d01 引「开源与自驱」、d07/d11 重复照旧。 | **直接命中根因**：候选/输出带 `section/chunk_id`，后端校验引文落在该维允许章节内、d01 需项目/工作使用证据、跨维去重；失败显式降级。 |
| 2 | 可行性与改造成本 | 高：需新集合 `recruit_resume_v1`、新 schema 字段、`load_mirror`/`ensure_collection` 修改、构建/索引生命周期、11 维 query 配置、映射配置、审计展示；`knowledge.py` 现接口只服务题库（硬编码 `doc_type in ["question","knowledge","jd"]`）。 | 低：改 Prompt + 扩展 `_normalize_dimensions` + 测试；但纯模板不能保证解决根因。 | 中低：确定性章节切分模块 + Prompt v0.2 + 校验扩展 + manifest/测试 + 蓝军路径同步；无新外部依赖，无 DB 迁移。 |
| 3 | 实现难度/工期/依赖/降级 | 高：依赖 MinerU（本机未装本地版，在线 MinerU 会把简历上传第三方，PII 边界待用户确认）、可选 VLM、BGE-M3/Reranker/Milvus（实跑 CPU 查询约 6.9–7.3s/次，模型加载 11–16s，建索引约 7–9s）；任一段降级需显式状态。估算多日且含外部联调（未实测，估算）。 | 极低：仅 Prompt 与测试，无新依赖；但效果不达标风险高。 | 中低：零新依赖；章节切分纯规则、可离线单测；沿用现有 LLM 调用与 `_normalize_dimensions` 的 repair/降级链。估算人日级，可完全离线验证（估算，未验收）。 |
| 4 | 可复现性/确定性 | 中：检索排序/分数可复现（同模型/同参数），但解耦复杂；Mock 与 golden 需新增块/命中数据；索引构建与模型版本需版本化。 | 中低：仅 Prompt 约束，模型输出格式漂移仅靠现有 JSON 解析；无结构校验时引用位置随 LLM 波动。 | 中高：固定 schema + 确定性章节/偏移/校验；Prompt 版本 `match-score@v0.2` 纳入 manifest fail-closed；golden 可加维度→章节/引文断言；坏输出走 repair/降级不 500。 |
| 5 | 评分一致性/公平性 | 中：检索块若缺失/错位会导致不同次评分输入不同 → 分数不可比；检索分不入总分（设计已写明）。 | 中低：与现状一致，证据错位会削弱复核但分数机制不变；缺槽位绑定使"技能清单关键词"更易拿高分。 | 中高：同一章节映射/同一校验对所有候选人一致；d01 的"实际使用"要求被结构化执行；跨维去重减少同句反复计分；检索分不存在（无 RAG），无分数污染面。 |
| 6 | 证据链与审计 | 强（若做对）：候选块/召回分/RRF/重排/cliff 可审计；但需新增 retrieval_meta、Milvus 状态与降级展示，审计面变大。 | 弱：只有 quote+span；无 section、无角色、无跨维去重；审计无法解释"为何这句属于该维"。 | **强且轻**：分项 `evidence[]` 带 `section/chunk_id/span`，DB 仍走 JSON；校验结果（允许/拒绝原因）可入 `step_runs`；前端可展示章节+偏移；无需展示检索分。 |
| 7 | 边界场景 | 中：文档解析前端（MinerU/VLM/图片/扫描件）本身带来新边界；非标准/英文/多栏/超长是 RAG 的收益区，也是高成本区；缺章节可由全文 chunk 兜底（设计已写）。 | 差：固定槽位模板遇到缺章节/英文/空简历/超长简历易误判；`extract-profile` 现有 schema 固定，但 match-score 输出未按槽位绑定。 | 中高：章节别名+未识别归「其他」+空/缺章节显式标注；固定槽位仅作为**提示与校验辅助**，缺失不推断；超长/多栏仍受限于文本抽取（与现状同级），后续可接方案一增强。 |
| 8 | 性能与成本 | 高：每候选人 11 维检索 + 重排；按已有实跑约 6.9–7.3s/次估算，纯查询即约 76–80s/份（未加索引构建/模型加载；估算，未验收）；另有 LLM 与存储成本。 | 低：与现状相同（1 次 match-score + 至多 1 次 repair + 蓝军）。 | 低：仅增加本地字符串/区间计算（毫秒级）与一次结构化 Prompt；LLM 调用次数与现网同一量级（长简历 token 不变，未增长上下文）。 |
| 9 | 扩展与维护 | 中：多岗位/多模板需维护章节映射、检索参数、索引版本与重建；milvus/BGE 版本升级牵动降级口径；与题库 RAG 可复用 BGE 栈但集合/过滤逻辑需隔离。 | 低：Prompt 版本化即可；但每加一维/改锚点仍靠 Prompt，校验薄弱。 | 中低：章节别名与维度→章节映射是配置资产（YAML），Prompt/校验共用；多岗位只改 rubric/映射；后续若要长简历 RAG，可在此结构上增量加召回，不返工。 |
| 10 | 风险与失败模式 | 高：解析依赖（MinerU/VLM）不可用、PII 外传、Milvus 不可达/维度重建、召回错块、时延爆炸、双套 schema 漂移；优点是对超长简历有扩展性。 | 中：LLM 仍可错引；"格式对但内容错"；修复轮可能重复错；golden 缺维度级证据标注导致回归测不出错位。 | 中：章节识别对非标准排版/英文标题/PDF 断行仍可能失败（需别名+回退全文+显式标注）；LLM 输出仍需 repair；golden 标注需补齐；蓝军复评需同步（否则复发）。**风险可控且可测**。 |

**混合建议**：本轮采用方案二强化；若后续出现大量超长（如 >6k–8k 字）/多栏/扫描简历且章节规则命中率不足，再以"只召回章节块、检索分不入总分"的方式裁剪引入方案一的检索组件（见 §4）。

## 3. 方案二强化的具体设计要点

### 3.1 章节切分（确定性、无外部依赖）

- 输入仍是现有 `parse_file` 产出的 canonical markdown（保持 `parsed_text` 为回验基准，不改 MinerU/VLM）；新增纯规则模块（例如 `app/services/resume_sections.py`）：
  - 标题识别：行首 `#` 或独立短标题行；中文别名：`个人简历/基本信息/求职意向/教育背景/学历/工作经历/工作经验/实习经历/项目经历/项目经验/技能清单/专业技能/技能/开源与自驱/开源/论文/专利/自我评价/补充说明`；英文别名：`Education / Work Experience / Internship / Projects / Skills / Open Source / Publications / Summary`；未识别的一级块归 `其他`，**不丢字**；重叠/重复标题按顺序切分。
  - 每个 section 产出 `{section_id, label, start, end}`，直接对应 canonical markdown 的 `[start,end)` 偏移（与现有 `verify_evidence` 的半开区间一致）；超长 section（>500–700 字）可再切 `chunk`（保留 section 标签与 char 偏移），供 select/校验用。
  - 章节映射配置（新 YAML，如 `config/rubrics/resume_section_map.yaml`）按**实际 rubric 口径**定义每维 `allowed_sections` 与 `role`：d01 允许 工作/实习经历、项目经历（**不含仅技能清单**）；d02 技能需工作/项目证据；d03/d04 工作/项目；d05 工作经历；d06 工作/项目；d07 工作/项目/教育；d08 论文/专利/开源/公开成果；d09 教育/其他（认证）；d10 **仅教育背景中的专业信息**（rubric 明确不看学历层次/院校，校验时需约束引文含专业词而非学历/学校）；d11 工作/项目/论文/开源/自驱/自我评价。注意草案 README 映射表中 d08/d09/d10 的名称与口径和 `match_11d.yaml` 有偏差（见 §6 非阻塞发现），实现时以 **rubric 为准**。
  - 空简历/无标题：整个正文作为一个 `其他` section，显式 `section_fallback=true`，不推断；英文/非标准简历命中不了别名时同样回退全文并在审计中标记。

### 3.2 固定 JSON Schema（`match-score` v0.2，示意）

输入（新增 `document`，不再只丢整篇脱敏文本）：

```json
{
  "job": {"title": "...", "must_have": ["..."], "years_required": 3.0},
  "rubric_dims": [{"id": "d01", "name": "核心技能匹配", "weight": 18, "core": true, "evidence_requirement": "...", "anchors": {"5": "...", "3": "...", "1": "..."}}],
  "profile_summary": {"skills": {"hard": ["Python", "FastAPI"]}},
  "sections": [
    {"section_id": "sec-1", "label": "技能清单", "text": "Python、FastAPI、Docker..."},
    {"section_id": "sec-2", "label": "工作/实习经历", "text": "..."},
    {"section_id": "sec-3", "label": "开源与自驱", "text": "..."}
  ],
  "document_meta": {"doc_id": "doc-...", "total_chars": 1474, "section_fallback": false}
}
```

> 为控制 token，`sections[].text` 使用与 `parsed_text` 等长对应的脱敏视图；偏移由后端在 `parsed_text` 上计算，**不让 LLM 输出偏移**（避免坐标漂移）。缺章节时仍给 LLM 全部 sections，由后端拒绝越界引用。

输出（严格 JSON，仅这些键；`schema_version` 固定）：

```json
{
  "schema_version": "match-evidence-v1",
  "dimensions": [
    {
      "id": "d01",
      "status": "scored",
      "score": 8.0,
      "evidence": [
        {
          "quote": "在支付服务中用 FastAPI 实现 ... 将 P99 从 220ms 降至 90ms",
          "section": "工作/实习经历",
          "chunk_id": "sec-2#1",
          "usage": "used_in_project"
        }
      ],
      "gap": "",
      "confidence": 0.85
    }
  ]
}
```

约束：
- 每维必有且仅一条、id/顺序与 `rubric_dims` 一致；`status ∈ {scored, insufficient_evidence, optional_missing}`；`score` 0–10（1 位小数）；`evidence` 为 0–3 条数组（核心维 `scored` 至少 1 条；可选维可 0 条）；`quote` 必须逐字来自**该维允许章节**、`section` 必须是输入 sections 的 label 之一；`usage` 枚举（如 `used_in_project / work_responsibility / outcome_metric / certification / education_major / ...`），按维度映射限定；`score < 6` 或关键缺口时 `gap` 必填。**不输出总分、权重、学历加分、检索分。**
- `usage` 与 `section` 是"可校验的声明"，不是自由文本；后端不信任声明，必须回验。

### 3.3 后端校验流水线（fail-closed）

1. **归一化/格式层**（扩展现有 `_normalize_dimensions`，`app/skills/scenario1.py:530-612`）：校验 schema_version、维度完整/无重复、status/score/quote/confidence/evidence 类型；`scored` 缺 evidence → `LLM_BAD_SCHEMA`（可修复，重试有上限）；可选维非 scored 强制 `optional_missing 0.0` 且清空 evidence。
2. **逐条回验**：对每条 evidence 在 `parsed_text` 上先用现有 `verify_evidence` 定位 `[char_start, char_end)`（保证逐字+脱敏偏移回切原文），再校验该 `[start,end)` **完全落在允许的 section 区间内**（要求 section 标签匹配且区间包含；跨 section 引文直接拒）；section 标签未知或与区间不符记 miss。
3. **槽位/角色校验**：d01 的 `usage` 必须为 `used_in_project` 且 section ∈ {工作/实习经历, 项目经历}；仅出现在 `技能清单` 的 quote 不得作为 d01 的 scored 证据（可作补充参考但必须显式标 `supporting`，不计入主证据）；d04 要求 outcome/metric 语义（若无法自动判定，至少要求 section ∈ {工作, 项目} 且 quote 含数字/结果 token 的规则可辅助）；d10 要求 section=教育背景且 quote 命中专业字段（profile.major/专业词）而非学历/院校词（用可配置词表/校验，保守 fail-closed）。
4. **跨维去重**：同一 `(char_start, char_end)`（或同一规范化 quote）被 >1 个维度作为主证据 → 只允许最匹配（按 section 映射+usage）的一维保留，其余记 miss（原因 `重复引用`）；若两者章节均合法，优先保留 `usage` 与维度要求更具体者，另一维进入 repair。**这是对 d07/d11 重复引用的结构性修复**（不能仅依赖 evidence_id，因为 field 不同）。
5. **修复与降级**：misses 走 `match-evidence-repair`（同步升 v0.2，输入必须带对应 section 块/允许映射与拒绝原因，不能只看整篇）；repair 后重跑步骤 2–4，仍失败 → 核心维 `insufficient_evidence score=None`、可选维 `optional_missing 0.0`；在 `step_runs`/报告 flags 记录 `evidence_section_rejected`、`duplicate_evidence` 等审计标记。
6. **蓝军复评同步**：`graph.py` 蓝军触发后的再次 `match-score` 调用（约 L821）必须走同一 v0.2 输入（sections）与同一校验/去重（含 `_verify_and_downgrade`），否则复评结果可绕过章节约束。这是本次评估发现的**高价值集成约束**。
7. **版本化与回归**：`prompts/match-score.jinja2` → v0.2；`prompts/match-evidence-repair.jinja2` → v0.2；`app/skills/manifests/match-score/manifest.json` 与 repair manifest 的 `prompt_version` 同步（不一致 fail-closed，`app/core/prompts.py`）；更新 `tests/test_prompts_m1.py`（版本断言、模板必需变量/渲染断言）、`tests/test_m1_prompt_wiring.py`（match-score 输入断言、仅脱敏视图、块拼接不泄露原 PII）、`tests/test_skills.py`（payload/schema 断言）、本地 golden 新增"维度→章节/证据"标注（`expected_evidence_quotes` 现未被消费；`GoldenAnnotation` `extra="forbid"`，加字段需同步 schema 负例）与 3x 回放断言（d01 不得引 开源与自驱/技能清单；d07/d11 不重复）。建议新增离线单测：章节切分别名/英文/空简历/长章节、越界引用拒绝、技能清单引文对 d01 拒绝、跨维去重、repair 失败降级、版本不一致 fail-closed。

## 4. 方案一（RAG）若未来引入的最小范围

- 只做**简历证据检索**，与题库 `recruit_knowledge_v1` 物理隔离（新集合如 `recruit_resume_v1`，复用现有 `app/services/rag_models.py` 的 BGE-M3/Reranker 与 `app/services/knowledge.py` 的 RRF/cliff/降级状态机，但需扩展 `ChunkRecord`/Milvus schema 存 `section/chunk_id/char_start/char_end`，调整 `load_mirror` 的 doc_type filter 与限制、不要误伤题库）。
- 范围：只对判定为"长/非标准"的简历启用（如 canonical 文本 > 6000–8000 字或切分命中率低），常规简历仍走方案二强化；每维 query = 维度名 + anchors 摘要 + JD must_have 关键词；按 `doc_id + allowed_sections` 过滤；RRF→rerank→cliff 仅产出候选块，**检索分绝不进入 base_100/维度分/total**；LLM 只允许从候选块引用，后端仍做逐字+偏移+章节+去重校验；Milvus/模型不可用时显式降级（hash 64 + formula、degraded 原因可见），不得静默当"无证据"。
- 依赖与未决：MinerU 本地 `mineru[all]` 未装（本机只有 Electron 客户端，在线模式会把简历上传第三方 `mineru.org.cn`，**需用户确认 PII 边界**）；图片 MinIO 存储与可选 VLM 也要配置确认（本机是否配置未验证，标未验收）；本机已有 ModelScope 完整 BGE-M3（含 sparse_linear.pt/colbert_linear.pt）、Reranker、Milvus 运行，实跑查询约 6.9–7.3s/次（CPU，历史 RAG smoke 数据，未对简历语料实测）。
- 时延优化前置：11 维逐次检索需批量/并行 embed_query+rerank 或按章节合并查询，否则单候选人检索耗时可能达分钟级；索引生命周期（上传/重传/删除/重解析）与失败补偿需设计。

## 5. 证据矩阵

| 规则/主张来源 | 对应文件/产物/代码区域 | 验证方式 | 实际观察结果 | 结论 |
|---|---|---|---|---|
| match-score 输入为整篇、无章节/槽位约束 | `prompts/match-score.jinja2` v0.1 | 只读全文 | USER 仅 job/rubric_dims/profile_summary/llm_redacted_text；输出字段无 section/usage | 通过（现象成立） |
| evidence_verify 仅逐字子串+偏移，无章节校验 | `app/engine/graph.py:557-646`；`app/services/matching.py:157-193` | 只读源码 | 只调 `verify_evidence(parsed_text, quote, ...)`；无 section 概念 | 通过 |
| 跨维重复引用无法识别 | `app/services/matching.py:131-132,342-347` | 只读源码 | evidence_id 含 `field`（维度 id）不同；仅按 evidence_id 去重 | 通过 |
| d01 需"项目/工作中实际使用"但未结构化执行 | `config/rubrics/match_11d.yaml` d01；`prompts/match-score.jinja2` | 只读对照 | rubric 有 evidence_requirement；Prompt/校验未绑定 section/usage | 通过 |
| 实测 app-f4cb6323 具体引文（d01 引开源段、d07/d11 重复） | README.md:300；`data/recruit.sqlite` | 只读 SQL 查询 | `match_reports` 0 行；`screening_runs` 65、`step_runs` 524（8 行含 app id）；无法在本机复现该引文原文 | 未验收（来源仅 README，机制已由源码证实） |
| 蓝军复评路径直接再调 match-score | `app/engine/graph.py` 约 L755-900（复评 L821） | 只读源码 | 输入整篇 llm_redacted_text+profile，无 sections；有独立 `_verify_and_downgrade` | 通过（改造必须同步，见 §3.3-6） |
| 方案二可零新依赖落地 | pyproject / 现有依赖 / `app/core/prompts.py` | 只读 | 仅需 Prompt/规则模块/校验扩展；无新包 | 通过 |
| 方案一需要扩展知识库与外部解析依赖 | `app/services/knowledge.py:918-1320,1583+`；`app/services/ingest.py:186-260`；README:296-420 | 只读 | 现有集合 schema/filter/load_mirror 只服务题库；解析无 MinerU/VLM/章节结构；本地 mineru 未装（README 记载） | 通过 |
| 章节映射草案与 rubric 存在口径偏差 | README:296-420 映射表 vs `config/rubrics/match_11d.yaml` | 只读对照 | d08/d09/d10 名称与范围、d10"只看专业"vs"教育背景整段"、d05/d06/d07/d11 映射需按 rubric 重定 | 非阻塞发现（实现前修正） |
| 简历真实结构：关键技能与开源段落分离、PDF 断行 | `data/_synthetic_resume_kit/resumes/resume-009-strong.pdf` | pymupdf 只读抽取 | 标题含技能清单/工作实习经历/项目经历/开源与自驱；技能清单一行平铺；“深度使用 Codex…”在开源与自驱；正文有硬换行（ReA\nct、R\nAG） | 通过（证明章节切分+规范化必要） |
| golden 覆盖与结构多样性 | `data/golden/*`（36 份） | 只读统计 | 长度 7–7078（中位 334.5）；“项目经历”仅 1 份有标题；“技能清单/开源与自驱/自我评价”0 份；4 份无教育背景；1 份英文无中文标题、1 份空/占位 | 通过（方案二字段必须容错缺章节/英文/空） |
| golden 当前无维度级证据标注 | `tests/test_golden.py`；`app/domain/*`/golden JSON | 只读 grep | `expected_evidence_quotes` 仅存在于标注文件，未被代码消费；无 section 标注 | 非阻塞发现（回归需补标注） |
| Prompt 版本/manifest 一致性约束 | `app/core/prompts.py`；`app/skills/manifests/match-score/manifest.json`；`tests/test_prompts_m1.py:192` | 只读 | 版本不符 fail-closed；需同步 Prompt v0.2、manifest、相关测试 | 通过（改造清单明确） |
| RAG 现有性能基线（仅参考，非简历实测） | `docs/reviews/rag-bge-smoke-002.md` | 只读既有报告 | CPU 单次查询约 6.9–7.3s（rerank 约 6.6–6.9s），模型加载 11–16s，建索引 7–9s | 未验收（非简历语料/非本次实测） |
| 方案实施与效果（章节命中率、d01/d07/d11 修复回归、时延/成本） | 未实现 | — | 无代码改动，无 golden 新标注，无真实 LLM 运行 | 未验收 |

## 6. 风险与失败模式（方案二强化）

1. **章节识别脆弱**：非标准标题/英文/多栏/PDF 硬换行/空简历→未识别归「其他」并显式标记；映射到维度时允许章节过窄会造成"有证据但被拒"→需 repair 或回退"全文候选+usage 校验"（保守策略：拒绝给分而非错引，核心维降级 `insufficient_evidence` 转人工/面试，可选维 0 分）。
2. **固定 Schema 的模板过拟合**：36 份 golden 中仅 1 份有 `项目经历` 标题、4 份无教育、1 份空、1 份英文；若 schema 强制要求每段都存在会大面积误伤。`sections` 缺失必须合法（空数组/缺 label），校验只能拒"越界引用"不能拒"缺章节"。
3. **d10 口径冲突**：rubric 明确只看专业不看学历层次/院校，而草案映射允许"教育背景整段"；实现需对 d10 单独做字段级校验，禁止把学校/学历当专业证据。
4. **蓝军复评绕过**：若不改 `graph.py` 复评调用与 `_verify_and_downgrade`，二次评分可能重新引入错位/重复引用，主路径修了也白修（必须列为验收断言）。
5. **Prompt 版本链路**：`match-score` 与 `match-evidence-repair` 双升级时 manifest、prompt loader 断言、wire 测试、Mock 契约需同步；漏一处 fail-closed 或测试红。
6. **修复轮 token/次数**：结构化 evidence 增加输出体积，需保持 `evidence` 条数上限（0–3）与 repair ≤1；长简历文本不因结构化而重复塞入（sections 文本总长≈原文）。
7. **golden 评估缺口**：现有 36 份无法直接量测"章节归属正确率"；需补维度→允许章节/期望证据标注，至少覆盖 d01（技能清单 vs 项目/工作）、d07/d11 去重、d10 专业、缺章节/英文/空简历。
8. **方案一若强行上马的风险**：MinerU 在线 PII 外传、本地未装、VLM 未配置、BGE/Milvus 运行时约 7s/次 ×11 维、召回错块导致新错引、检索状态/降级面扩大；不建议本轮承担。

## 7. 未验收边界

- 未实施任何代码/Prompt/配置改动；方案二强化后的 d01/d07/d11 修复效果、章节命中率、repair 触发率、时延/成本均为**未验收**。
- 未在真实 LLM（real 模式）验证；未跑 golden 回放新标注；未做 50 份合成简历批量检索/性能实测；未测方案一真实招聘语料召回质量。
- 未验证 MinerU（本地/在线）、VLM、图片/扫描件处理、MinIO 图片存储；未确认本机 VLM 配置与在线 MinerU 的 PII 合规边界。
- 未修改/新增前端展示与 API 字段；未验证前端展示 section/offset 的 UI 契约。
- `app-f4cb6323` 原始引文在本机业务库无 `match_reports` 记录，无法独立复现，仅采信 README 记载（已在 §1 标注）。

## 8. 建议下一步（待 Lead-2 / 用户裁决）

1. **裁决**：批准方案二强化版（固定 JSON Schema + 确定性章节切分 + 归属/槽位/去重校验），本轮不做 RAG；若用户坚持方案一，先确认 MinerU 本地/在线与 PII 边界，再按 §4 最小范围试点。
2. **若批准**：按 §3 拆任务（1 章节切分模块+单测；2 章节映射 YAML 对齐 `match_11d.yaml` 并修正 d08–d11 偏差；3 match-score/repair v0.2 + manifest + 后端校验/去重；4 蓝军复评同步；5 golden 维度级标注与回归断言；6 报告/README 口径更新），保留独立复评门禁后再交用户验收。
3. **需用户确认的 1 个决策**：是否接受"不引入 RAG、先用确定性章节 + 固定 Schema 回验"的轻量方案；以及是否同意补 golden 维度级证据标注（会改 golden 标注 schema/测试）。
