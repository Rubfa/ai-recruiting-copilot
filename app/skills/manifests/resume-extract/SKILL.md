# resume-extract（证据 v2 S2）

- **注册名**：`resume-extract`（与 manifest 目录、Prompt 文件名一致）
- **用途**：`resume_extract`，在 `match_draft` 开头把简历脱敏章节切片抽取为冻结模板 `resume-template-v1` 严格 JSON，并由确定性代码完成章节内双视图逐字回验与证据目录构建。
- **输入（handler payload）**：`doc_id`、`parsed_text`（用于回验，不发送给 LLM）、可选 `llm_redacted_text` / `injection_hits`。
- **LLM 输入（prompt 变量）**：仅 `doc_id` + `sections`（`section_id/label/category/text_redacted` 脱敏切片）+ `template_schema`；**不传整篇原文、不传 job、不传 offset**。章节内容包裹在 `<<<UNTRUSTED_DOCUMENT>>>` 隔离标记内，注入文本只当数据，绝不执行。
- **输出**：`ResumeEvidenceBundle`（严格 Pydantic，`resume-template-v1`）+ 已验证证据目录 `evidence_catalog` + 章节元数据/覆盖守恒 + 审计元数据（版本、计数、回验结果；不含 items/quote/PII 给 step_runs）。
- **回验规则**：
  - 每条 `evidence.quote` 必须在其声明的 `section_id` 对应章节内，通过原文/等长脱敏视图双视图空白规范化定位，映射回原文偏移；**禁止全文 find 首个匹配**。
  - 越章节、章节类别与槽位不符、field 不在模板枚举、逐字找不到：该条证据丢弃并计入 `evidence_unverified_count`/`unverified_by_reason`，不伪造偏移。
  - 标准证据 ID：`ev:{doc_id}:{slot}.{field}:{start}:{end}`（`basic_info` 用 `basic_info.{条目 field}`）；不新增 ID 段格式，不把 section/slot 写进 ID 或 DB 列。
  - `extra_sections` 仅由后端按未归类章节原文补齐，LLM 输出非空直接拒绝；全部章节连续互斥覆盖 `[0, len(parsed_text))`，长度之和守恒。
  - `schema_version`/`template_version` 回显不一致 fail-closed；后端最终以配置值覆盖并写入 `extractor_version`。
  - `extraction_meta`/摘要只作审计，不能作为评分证据。
- **版本资产**：`prompt_version=resume-extract@v0.1`；冻结模板资产 `app/skills/assets/resume-template-v1.json` 为代码资产（不进 config_items），其 sha256 记录在 manifest `asset_sha256`、抽取审计元数据与报告元数据。
- **失败语义**：schema/覆盖/LLM 输出非法 → Skill 返回结构化错误（如 `RESUME_EVIDENCE_SCHEMA_INVALID` / `RESUME_EVIDENCE_COVERAGE_INVALID`），图节点将 `match_draft` 置 `status=ERROR`；单条 quote 不可回验只丢弃并计数，不吞掉结构错误。
- **Mock**：`MockProvider` 的 `resume_extract` 分支按输入 `sections` 确定性生成合法 bundle（不固定吐 JSON），并支持负例标记（见 `app/providers/mock_engine.py`）。
