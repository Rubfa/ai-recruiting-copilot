# 简历证据匹配方案二「Skill 化」修订稿可行性评估（eval-003）

- 评审对象：用户/Lead 在 m01537 给出的修订方案（YAML 仅做配置模板、LLM I/O 保持 JSON、代码粗切章节 + skill `resume-extract` 逐条抽取/quote 回验、`match-score@v0.2` 引用带 ID 清单、审核节点加归属/槽位/去重、不新增图节点、候选人数据不进配置）
- 评审性质：只读方案评估（不是实现签收）；只新增本报告，未改代码/配置/Prompt/README，未 commit/push/tag，未留临时物
- 基线：评审期间 HEAD 由 `bda40d8` 前进到 `fbc412d`（`docs(review): 归档简历证据可插拔 Skill 方案草案与可行性评估`，仅归档前序草案与 eval-002 报告，未含本报告）；本报告落盘后 `git status` 仅 `?? docs/reviews/resume-evidence-pluggable-skill-eval-003.md`
- 结论词表：通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收

## 0. 总体结论

**修订方向通过（推荐按本方案“Skill 化”落地），但有 4 处必须修正/补充，另有 5 项条件需在实现前定稿：**

| 编号 | 结论 | 要点 |
| --- | --- | --- |
| 修正 1 | **纠正对 `call_llm_json` 的描述** | JSON 修复 ≤2 在真实 Provider（`app/providers/llm.py:243-264`，`json_repair_max` 0–2），不在 `call_llm_json`；`call_llm_json`（`app/skills/base.py:77-110`）只做 `json.loads` + 错误映射；Pydantic 校验在各自 handler（如 `_normalize_dimensions`），不在 `call_llm_json`。结论“LLM I/O 保持 JSON”成立且理由更强 |
| 修正 2 | **`resume-extract` 不要并进 `extract_profile`，放在 `match_draft` 开头** | `extract_profile` 在 `hard_filter` 之前（`app/engine/graph.py:1536-1558`），对所有解析成功的简历都会执行（含硬门槛淘汰/转人工）；并进去会让不需要评分的候选人多付一次 LLM 调用，且节点主 audit 版本/失败语义会受影响。见 §2 |
| 修正 3 | **`step_runs` 不能存抽取出的简历内容/quote/原文** | 现有契约明确 `_summarize_result` 摘要“不包含任何原文/画像/岗位正文”（`app/engine/step_recorder.py:284-285`），且有 `test_m1_step_audit.py:218-224,366-372` 断言不得出现 PII 姓名/手机/邮箱与 `parsed_text`。`step_runs` 只放元数据（skill、版本、hash、计数、回验通过/失败数、错误）；内容放 `state` + 业务表/报告，配置零内容 |
| 修正 4 | **taxonomy 进 `config/` 不是免费动作** | 现 `config_items` 是冻结的 4 项、scene1 bundle 固定 4 键（`app/core/config_store.py:44-53` 注释、`tests/test_config_sync.py:383-399,779-783`）。新增 `config/rubrics/resume_taxonomy.yaml` 需扩 `CONFIG_FILES/config.py`、`ConfigBundle`、`BUNDLE_SPECS`、`prepare_items`/校验、versions/bundle_hash 与测试（4→5），快照版本会变；或把 taxonomy 像 Prompt 一样放代码资产并记录 sha256（但就不是 config_items）。二选一必须明确 |

**其余核心判断**（与 eval-002 C1–C8 一致，按修订稿更新）：

- ✅ “YAML 只做配置模板、LLM 输出仍是 JSON”正确。仓库现有链路就是 `Prompt 渲染 → provider JSON → call_llm_json → handler 归一化/校验 → manifest output_schema`；YAML 给 LLM 输出没有任何基础设施收益，只会增加解析/转义/类型坑。
- ✅ “代码先粗切章节 + LLM 只在块内归类/抄原句 + 后端回验”正确；这是解决“改写原文导致回验挂/漏字”的关键，比 eval-002 的“LLM 生成 extra_sections”更可靠。
- ✅ “单次调用整份抽取、不分段多次”对 1–2 页简历合理；只有超长简历（超出输入 token 预算）再按 section 分片，且分片结果需合并校验。
- ✅ “不新增节点 + 审核规则不变、接口随数据变”正确；但 `evidence_verify`、`repair_evidence`、蓝军复评中的 `match-score` 调用、`_verify_and_downgrade` 四处必须共用同一套归属/槽位/去重校验。
- ✅ “Skill 可插拔”定位应诚实为**契约可插拔**（注册仍是 `manifest + scenario1 handler` 静态注册；换实现不改 graph/评分/报告即可，非零代码插件市场）。
- ⚠️ 仍未解决/未定：用户模板 v1 真实文件仍不在仓库（全仓仅方案草案提及）；taxonomy 的“9 类”与草案 12 槽位需对齐；golden 无维度级/章节级标注；`DimensionScore` 仍是单 `quote/span`。

## 1. 对修订方案逐条评估

| 修订点 | 评估 | 证据/说明 |
| --- | --- | --- |
| YAML 只做配置模板（taxonomy/字段/映射），LLM I/O JSON | 通过 | 真实 LLM JSON 修复与错误重试已存在（`app/providers/llm.py:243-264`）；skill 返回 `data` 为 dict、manifest `output_schema` 校验已存在（`app/skills/base.py`）。YAML 只作为配置资产进入 Prompt 的 JSON 结构说明 |
| “抽取内容存到配置当中”改为业务数据 | 通过（需补 storage 口径，修正 3） | 候选人数据不能进 `config_items`/`ConfigSnapshot`；配置只放格式/规则。state 为 TypedDict(total=False) 可加字段；业务持久层已有 `screening_runs.final_payload_json` / `match_reports.report_json` / `evidence_spans`；`step_runs` 只放白名单元数据 |
| 一次调用整份抽取，不逐段多次 | 通过 | 1–2 页简历一次调用即可；多次调用增加时延/失败点。超长简历再按 section 分片，且分片合并后必须全量覆盖校验、不能重复计 item |
| 代码 `resume_sections.py` 粗切，保证每字在某 section、坐标可回验 | 通过（但需补标题层级/别名/subheading 规则） | 36 份 golden 标题实测：`个人简历` 35、`基本信息` 35、`工作经历` 35、`专业技能` 35、`教育背景` 32、`补充说明` 2、`项目经历` 1；另有 1 份含 `### 企业知识库…`、`### 附录：项目详述` + `### 详述 01..40` 子标题。→ 需明确：`个人简历` 是文档标题不是 section；`专业技能`/`技能清单`/`Skills`、`工作/实习经历`/`工作经历`、`开源与自驱`/`开源` 等别名；h3+ 子标题默认留在父 section 作为 item 内容（否则 40 个“详述”会变 extra 噪声）；4 份无教育、1 份英文、1 份空 → 允许缺章/空章并显式 present=false |
| 新增 skill `resume-extract`（manifest + `_resume_extract` + prompt + Pydantic） | 通过（需补 4 个接口细节） | ① manifest order 需取未占用值（现最大 7；`tests/test_skill_manifests.py` 硬编码 EXPECTED_NAMES/len==7 需更新为 8）；② manifest JSON Schema 子集不支持 `pattern/$ref/oneOf`（`app/skills/manifest.py`），深度校验放 Pydantic/handler；③ `resume-extract@v0.1` 版本须与 Prompt front-matter 一致（`_render_prompt` 对版本不匹配 fail-closed，`app/skills/scenario1.py:63-83`）；④ 新增 `purpose="resume_extract"` 必须给 `MockProvider.respond` 输入感知实现（`app/providers/mock_engine.py:912-933`，现未知 purpose 抛 ValueError），否则测试全红 |
| 每条 `item.quote` 过 `verify_evidence` → 通过才挂 `ev:` ID；不过标 unverified 并剔除主证据 | 通过（但有一个真实定位缺陷要修） | `verify_evidence`/`_locate_quote`（`app/services/matching.py:135-193`）只做空白规范化后在**全文**找第一个匹配，不接受 section 范围。若同一句在多个 section 出现，LLM 声称的 section 与回验命中的 span 可能不一致。→ 必须做 section 内回验（在 `[char_start,char_end)` 切片或带范围查找），或校验映射后的 span ⊆ 声明 section 区间；`make_evidence_id(doc_id, field, start, end)` 的 field 建议带 `section_id/item_id/字段名`，否则跨维度重复用同一段不判重 |
| `match-score@v0.2` 从已核验 items 选证据（id + 原文 quote）逐维打分 | 通过（需定输出协议，避免“LLM 复述 quote 二次漂移”） | 建议 match-score 只输出 `evidence_ids`（+score/status/gap/confidence），由后端按 ID 从已核验 bundle 取 `quote/span` 回填 `DimensionScore.quote/span`；不要信任 LLM 再抄的 quote（可校验相等，但没必要）。`DimensionScore` 仍为单 `quote/span`（`app/domain/models.py`），多引用只能作为新增可选元数据或后续扩模型；`build_match_report`（`matching.py:320-346`）只收 `span.evidence_id` → 避免本轮扩大 API/前端改造面 |
| 审核节点规则语义不变、接口随数据变（归属/槽位/去重、repair 带原因、复评共用） | 通过（这是重点，必须四处齐改） | 现 `evidence_verify`（`graph.py:595-697`）与 `_verify_and_downgrade`（`graph.py:261-302`）都直接对 `d["quote"]` 调 `verify_evidence`；`blue_team_reflect` 复评后走 `_verify_and_downgrade`（`graph.py:810-900`）。v0.2 必须把“quote 回验 + section 归属 + slot 允许 + 字段绑定 + 跨维去重”抽成同一个校验函数，`match_draft`、`repair_evidence`、`blue_team_reflect` 复评三处都调用，否则主路径拦住、复评绕过会引错 |
| 不新增图节点：并进 `extract_profile` 或 `match_draft` | **变更请求：建议 `match_draft` 开头，不是 `extract_profile`** | 详见 §2。新增节点会动 16 节点冻结契约（`app/engine/graph.py:94-112`：12 主节点 + 4 辅助；`tests/test_scene1_contract.py` 卡节点/边），不推荐 |
| 抽取结果落 state + step_runs（不进配置） | **部分变更请求** | state + 业务持久化通过；`step_runs` 只落审计元数据/计数/版本/回验结果，不能落抽取内容、quote 或 PII 原文（`test_m1_step_audit.py:82-96,218-224`；`_summarize_result` docstring“不包含任何原文/画像/岗位正文”）。若用户所说 step_runs 只是“可看到 skill 调用/版本/通过率”，那满足 |
| 格式模板放 YAML 配置（taxonomy） | 通过（但需拍板配置契约 4→5 的改动） | 见修正 4：`CONFIG_FILES`/`ConfigBundle`/`BUNDLE_SPECS`/`prepare_items`/tests 联动。taxonomy 与用户模板 JSON 是两件事：taxonomy 决定“抽什么/怎么归类”，用户模板决定“输出字段名/形态”；用户模板仍缺，需冻结 |
| 整体流程完整（名字/学历/工作/项目/技能各段 -> JSON，供 11 维评分） | 通过（概念） | `hard_filter → match_draft(resume-extract→verify→match-score v0.2) → evidence_verify → aggregate_score → blue_team_reflect → hr_gate → question_gen…` 链路不变；`resume-extract` 只在 passed 硬门槛后的 LLM 评分链运行，避免无谓成本 |

## 2. 关键裁决：`resume-extract` 放哪里？

**推荐：不新增节点，放在 `match_draft` 开头（与蓝军复评共享 `_run_match_pipeline`）；不建议并入 `extract_profile`。** 理由按代码证据：

1. **成本路径**：`extract_profile` 在 `hard_filter` 之前（路由 `_after_extract → hard_filter`，`_after_hard_filter` 在 `graph.py:1544-1558`），只要解析成功就会执行 `extract-profile`；硬门槛淘汰（`rejected_hard_gate`）和缺学历转人工（`needs_manual_education`）不会进入 `match_draft`。把 `resume-extract` 放 `extract_profile`，会为所有被淘汰/转人工候选人也多付一次 LLM 抽取（真实比例未统计，结构上确定）；放 `match_draft` 只对通过硬门槛、真正要评分的候选人付这一次。
2. **审计主元数据**：`step_recorder._derive_primary_meta` 取“最后一个带 prompt_hash 的 audit”。若 `extract_profile` 节点内先 extract-profile 再 resume-extract，该节点主 `prompt_version` 会从 `extract-profile@v0.1` 变成 `resume-extract@v0.1`，打破 `test_m1_step_audit.py:28-31,124,191-200` 对 `extract_profile` 节点版本的既有断言；若把 resume-extract 放前面可规避，但语义别扭。放 `match_draft`（extract 先、match 后）时主 prompt 仍是 `match-score`，改动面更自然。
3. **失败语义**：`extract_profile` 失败当前直接 `status=ERROR`→`persist_and_notify`（`graph.py:470-483`）。若把 resume-extract 塞进去，抽取失败会阻断画像/硬门槛路径；而 resume-extract 是评分前的增强步骤，放在 `match_draft` 失败时同样进入错误/降级口径（需定义：默认显式 ERROR，或按配置回退 legacy 并写标志），不影响未进入评分环节的候选人。
4. **复评复用**：`blue_team_reflect` 已在 `match_draft` 之后、state 保存 bundle；`match_draft` 的共享 helper 可让初评抽取一次、复评只调 match-score v0.2。放 `extract_profile` 也能做到，但 `extract_profile` 与评分链解耦更差。
5. **如果你坚持 `extract_profile`（作为最小改动备选）**：必须接受/处理三点——① 顺序把 resume-extract 放在 extract-profile 之前或显式接受节点主 prompt 版本变更并更新契约测试；② 硬门槛淘汰候选人多一次 LLM 调用与失败面；③ 抽取失败不阻断 hard_filter 的降级规则（否则淘汰路径可能被抽取故障变成 ERROR）。**与 `match_draft` 相比没有维护性优势，只有“节点名更语义化”的心理优势。**

（放 `match_draft` 的前提：state 新字段需在 `ScreeningState` 增加并确保 checkpoint 序列化可容纳；`test_scene1_contract.py:157-186` 只检查 required 子集存在，新增字段是加法，不破 16 节点/冻结边。）

## 3. Taxonomy 与 JSON 输出的具体设计评估

- **9 类 vs 12 槽位**：用户修订说“9 个章节类别”，eval-002 草案是 12 个固定槽位。两者不一致，必须在配置里定唯一列表。按 golden 实测标题与 resume-009 结构，建议 taxonomy 至少覆盖以下别名并支持 `extra_sections` 兜底（数量以配置版本为准，不强求 12）：
  - `basic_info`（基本信息/个人信息/联系方式/求职意向可并入或单列）
  - `education`（教育背景/教育经历/Education；含 school/major/degree/period）
  - `work_experience`（工作经历/工作/实习经历/实习经历/Work Experience；golden 以“工作经历”为主，resume-009 是“工作/实习经历”）
  - `project_experience`（项目经历/项目经验/Projects；含项目一/项目二、子标题 `###` 作为 item 归入）
  - `skills`（专业技能/技能清单/Skills；golden 35 份用“专业技能”，resume-009 用“技能清单”）
  - `open_source`（开源/开源与自驱/作品/作品集/GitHub）
  - `publications_patents`（论文/专利/公开成果/Publications/Patents）
  - `awards_certifications`（获奖/奖项/证书/资质/Awards/Certifications）
  - `self_evaluation`（自我评价/个人总结/补充说明/其他/Summary）
  - 落不进上述的标题一律进后端生成的 `extra_sections`（保留 label/原文/偏移），不丢字。
- **粗切规则的关键边界**：`# 个人简历` 是文档标题（35/36 出现），不能当作 section；`###` 子标题不要逐级当 section（1 份 golden 有 `### 详述 01..40`，会产生 40 个 section 噪声）；空简历/无标题/英文标题需 fallback 单 `其他` section。代码切分输出 section_id/label/char_start/char_end/source(rule|alias|fallback)；section 区间覆盖全文且互斥，`extra_sections` 文本取后端切片。
- **不丢字校验**：后端断言全部 section 字数之和 = len(parsed_text)（剔除重叠后）、每个 section 要么被 taxonomy 槽位消费、要么进 extra_sections；LLM 输出不产生 canonical 文本。
- **用户模板 v1 仍缺**：仓库无真实用户模板文件，当前只有草案。用户要求“JSON 严格按用户简历模板”+“多出章节写可扩展字段”，因此需要用户提供/冻结模板（字段名、嵌套、是否存在 `extra` 字段），再让 `taxonomy` 与输出 schema 映射到该模板。taxonomy YAML 只是抽取规则，不等于用户 JSON 模板；两者不要混用同一份文件（否则改抽取规则会改输出契约）。
- **LLM 输出 JSON**：建议 `{"sections":[{"section_id","label","present","items":[{...}]}],"extra_sections":[...],"extraction_meta":{...}}`；所有 item 字段中只有 `quote` 可作证据；`summary`/`org`/`role`/`period` 等是辅助检索字段，不能直接当评分证据；`match-score@v0.2` 引用 `item_id` + `quote` 时由代码回验/回填。建议 match-score 输出只带 `evidence_ids: ["ev:..."]`，后端用 bundle 的已验证 item 生成 `quote/span`，避免“LLM 再抄一遍 quote 导致二次不一致”。

## 4. 必须补齐的契约（实现前定稿）

| 编号 | 内容 | 依据 |
| --- | --- | --- |
| K1 | 章节内回验：`_locate_quote`/`verify_evidence` 只全文找首个匹配，v0.2 必须做 section 范围定位/包含校验；evidence_id field 带 section/item 维度 | `app/services/matching.py:135-193`；`make_evidence_id` |
| K2 | 单证据模型兼容：`DimensionScore.quote/span` 单值，match-score 多引用取主引用回填+其他进可选元数据；`build_match_report` 只汇总 span.evidence_id | `app/domain/models.py`；`app/services/matching.py:320-346` |
| K3 | v0.2 失败/降级：resume-extract 或 match-score v0.2 失败默认显式 ERROR；`match_evidence.mode=legacy_v0_1` 只能人工配置回退并写审计标志，不静默自动回退。注意 manifest 静态 `prompt_version` + `_render_prompt` fail-closed（`scenario1.py:63-83`、`base.py`）：同名 skill 不能运行时切 v0.1/v0.2，需拆注册名/动态选 spec 或明确 legacy 走旧 handler | `app/engine/graph.py:559-594`；`app/engine/step_recorder.py` |
| K4 | 四处共用校验：`evidence_verify`、`repair_evidence`、`_verify_and_downgrade`、`blue_team_reflect` 复评（`graph.py:261-302,595-754,810-900`）；repair 的 misses 带原因+允许 sections/候选 items，repair≤1 后 core→insufficient_evidence、optional→0 | 同上 |
| K5 | Mock/测试契约：新增 `purpose="resume_extract"` 必须输入感知 Mock；`EXPECTED_NAMES` 7→8、`TEMPLATE_NAMES` 11→12、`match-score@v0.1` 相关断言（`test_prompts_m1.py:192`、`test_m1_step_audit.py:31,124,232,393`）、`test_skill_manifests.py:98,457` 等需显式更新；manifest 新 order 不与现有 1–7 冲突；`test_scene1_contract` 节点数不变 | 代码/测试阅读 |
| K6 | `step_runs` 只落白名单元数据（skill 名/版本/prompt hash/model/tokens/latency/验证通过失败数/错误），不落 items/quote/原文/PII；`_summarize_result` 需加元数据白名单 | `app/engine/step_recorder.py:284-285`；`tests/test_m1_step_audit.py:218-224,366-372` |
| K7 | taxonomy 资产位置唯一：进 `config/` 则扩 `CONFIG_FILES/ConfigBundle/BUNDLE_SPECS/prepare_items/versions` + tests（4→5，bundle_hash 变）；不进则像 Prompt 放代码资产并记录 sha256。不双写；配置不含候选人数据 | `app/core/config_store.py:44-53,269-284`；`tests/test_config_sync.py:383-399,779-783` |
| K8 | golden 标注：`GoldenAnnotation` extra=forbid；`expected_evidence_quotes` 为扁平列表未被消费；新增维度/章节级 labels 需同步 `scripts/golden_schema.py`、`scripts/validate_golden.py`、`tests/test_golden.py`；schema 允许缺章/空章，测试补英文/空/缺章节/重复句 | `scripts/golden_schema.py:82-120`；golden 实测标题分布 |
| K9 | 失败/空章节口径：`present:false` 不是错误；全部 item 无证据时 `match-score` 核心维 `insufficient_evidence`、可选维 0 分；不得用 LLM 的 `summary` 当证据 | rubric / 现有降级规则 |

## 5. 对三个拍板问题的直接回答

1. **同意“YAML 只做配置模板、LLM I/O 仍是 JSON”吗？** **同意**，且原理由需按代码修正：JSON 修复 ≤2 次在真实 Provider（`app/providers/llm.py:243-264`），不是 `call_llm_json`；Pydantic 校验在 handler，不在 `call_llm_json`。YAML 放 taxonomy/字段/别名/映射作为配置资产（建议 `config/rubrics/resume_taxonomy.yaml`，但注意 K7 的 4→5 配置契约与 bundle_hash 变动需同步测试），Prompt 渲染时把它转成给 LLM 的 JSON 结构说明；配置里永远不放候选人抽取内容。
2. **新 `resume-extract` 并进 `extract_profile` 还是单独新节点？** **不新增节点**（16 节点冻结契约不能动）；但在“并进 `extract_profile`”和“放 `match_draft` 开头”之间，**建议放 `match_draft` 开头**（共享 `_run_match_pipeline`，蓝军复评复用 bundle 不重抽）：`extract_profile` 在硬门槛之前、对所有简历执行，会为淘汰/转人工候选人多付一次 LLM，且有审计主 prompt 版本与失败路径耦合问题；`match_draft` 只在通过硬门槛后执行，主 prompt 仍为 match-score，改动更干净。若坚持 `extract_profile`，须按 §2 第 5 条处理顺序/失败/成本/测试。
3. **抽取结果落 `state` + `step_runs`（不进配置），确认口径？** **确认“进 state + 业务表、不进配置”；但不确认“抽取内容进 step_runs”**：`step_runs` 只放审计白名单元数据（skill/版本/hash/计数/回验通过失败数/错误/latency/tokens），不放 items、quote、原文或 PII（现有测试与 `_summarize_result` 口径硬约束）；内容落 state（运行期）与业务持久层（如 `evidence_spans`/`match_report` 元数据/或新增 items 表，二选一在 S2 前定），且业务落库需脱敏/访问边界评估。

## 6. 风险与未验收（本次未运行代码，只做只读审查）

- **未验收**：修订方案尚未实现/无代码；真实 LLM 下 resume-extract 的 schema 通过率、时延、token 成本未测；9 类 taxonomy 在真实简历（尤其英文/扫描 PDF/多栏）上的切分/抽取准确率未测；用户模板 v1 未提供/未冻结；golden 维度级标注未编写；真实 PII 边界在 state/业务表落库后的访问审计未评估。
- **风险**：章节内重复文本导致回验命中错误位置（K1）；LLM `summary` 被误当证据；双真源（taxonomy YAML vs 用户模板 JSON vs manifest output_schema）；manifest 静态版本导致 legacy/staged 切换失败；`extract_profile` 方案导致成本与失败面扩大；step_runs 写入抽取内容触发 PII 红线；新增 config item 改变 bundle_hash/快照导致既有同步与 M2/M3 回归。
- **建议工期切片**：S0 用户模板/配置契约/legacy 策略拍板（0）→ S1 后端章节切分+taxonomy+契约单测（1–1.5 人日）→ S2 `resume-extract` skill+prompt+Mock+回验（1.5–2）→ S3 `match-score@v0.2`/repair/图内共享管线/审计与单证据兼容（2–3）→ S4 golden 标注+回归+双模式成本实测（1–2+人工）→ S5 文档/独立复评（0.5–1）。合计约 6–9 人日，均为估算、未验收；S4 前需用户确认 golden schema/测试改动与人工标注。

## 7. 证据矩阵

| 规则/问题 | 文件/代码区域 | 验证方式 | 实际观察 | 结论 |
| --- | --- | --- | --- | --- |
| 基线/工作树 | git | `git rev-parse HEAD`、`git status --porcelain` | 评审开始 HEAD bda40d8；期间 lead 归档前序文档至 fbc412d（仅新增草案与 eval-002）；当前工作树仅 `?? docs/reviews/resume-evidence-pluggable-skill-eval-003.md` | 通过（只读） |
| JSON 修复/Pydantic 归属 | `app/skills/base.py:77-110`、`app/providers/llm.py:243-264`、`app/skills/scenario1.py` | 读源码 | `call_llm_json` 只 json.loads+错误映射；JSON 修复≤2 在真实 Provider；Pydantic 校验在各 handler | 修正 1（结论不变） |
| `extract_profile` 在硬门槛之前 | `app/engine/graph.py:1536-1558`；`_after_hard_filter` | 读路由 | extract_profile 对所有解析成功简历执行；淘汰/转人工不进 match_draft | 修正 2（放 match_draft 更优） |
| 节点冻结契约 | `app/engine/graph.py:94-112`；`tests/test_scene1_contract.py` | 读源码/测试 | 16 节点 = 12 主 + 4 辅助；加节点需改冻结契约；state 为 TypedDict(total=False)，测试只断 required 子集 | 通过（不新增节点可行） |
| 节点主 audit 取最后带 hash 调用 | `app/engine/step_recorder.py` `_derive_primary_meta`/`_summarize_skills` | 读源码 | 按调用顺序取最后一个带 prompt_hash 的 audit；顺序影响节点 prompt_version | 通过（extract 先/match 后保主版本；`resume-extract` 放 extract_profile 需注意顺序） |
| step_runs 不得含原文/PII | `app/engine/step_recorder.py:284-285`；`tests/test_m1_step_audit.py:82-96,218-224,366-372` | 读源码/测试 | `_summarize_result` 白名单，测试断言无 PII 姓名/手机/邮箱、无 `"parsed_text"` | 修正 3（只放审计元数据） |
| 章节内回验缺陷 | `app/services/matching.py:135-193`；`app/services/matching.py:131` | 读源码 | `_locate_quote` 在全文找首个空白规范化匹配；`verify_evidence` 不接收 section 范围；evidence_id 含 field | 变更请求 K1 |
| 单 quote/span 证据模型 | `app/domain/models.py` DimensionScore；`app/services/matching.py:320-346` | 读源码 | DimensionScore 仅一个 quote/span；MatchReport 仅汇总 span.evidence_id | 变更请求 K2 |
| 复评/修复/初评三处回验 | `app/engine/graph.py:261-302,595-754,810-900` | 读源码 | evidence_verify 与 _verify_and_downgrade 均直接对 d["quote"] 调 verify_evidence；blue teammates 复评走 _verify_and_downgrade | 变更请求 K4（必须共用校验） |
| 版本 fail-closed | `app/skills/scenario1.py:63-83`；`app/providers/llm.py` | 读源码 | `_render_prompt` 校验 rendered.prompt_version == ctx.expected_prompt_version，否则报错 | 变更请求 K3（legacy 切换需设计） |
| MockProvider 新 purpose | `app/providers/mock_engine.py:912-933` | 读源码 | 未知 purpose 抛 ValueError；现有白名单无 resume_extract | 非阻塞发现（S2 必加输入感知 Mock） |
| 配置 4 项冻结与 BUNDLE_SPECS | `app/core/config_store.py:44-53,269-284`；`tests/test_config_sync.py:383-399,779-783` | 读源码/测试 | CONFIG_FILES 仅 4 文件；BUNDLE_SPECS scene1 4 键；测试断言 4 items/versions 固定 4 键；prepare_items 默认 4 项契约 | 修正 4（taxonomy 进配置需显式扩契约） |
| taxonomy 覆盖证据 | golden 36 份标题统计；resume-009 PDF 文本 | 只读统计 | 个人简历 35/基本信息 35/工作经历 35/专业技能 35/教育背景 32/补充说明 2/项目经历 1 + 子标题详述 01..40；resume-009 有 求职意向/工作/实习经历/项目经历/技能清单/开源与自驱/自我评价 | 通过（需别名/层级/subheading 规则） |
| golden 标注 schema | `scripts/golden_schema.py:82-120`；`tests/fixtures/golden/**` | 读源码/样例 | GoldenAnnotation extra=forbid；expected_evidence_quotes 扁平 quote 列表、无维度/章节绑定、无运行时代码消费 | 变更请求 K8 |
| 测试硬编码回归面 | `tests/test_skill_manifests.py:38,98,457`；`tests/test_prompts_m1.py:17,145,192`；`tests/test_m1_step_audit.py:31,124,232,393` | grep/阅读 | EXPECTED_NAMES/len==7、TEMPLATE_NAMES 11、match-score@v0.1、NODE_TEMPLATE 等需更新 | 非阻塞发现（显式更新，禁删断言） |
| 用户模板/真实成本/抽取质量 | 全仓 grep、真实 LLM 未运行 | grep/检查 | 无用户模板资产；无真实调用数据 | 未验收 |

## 8. 结论

修订方案在方向与架构上**通过**：YAML 做配置、JSON 做 LLM I/O、代码粗切 + LLM 归类/逐字 quote + 后端回验、`match-score@v0.2` 消费带 ID 清单、审核节点加归属/槽位/去重、不新增图节点——与仓库 Skill Registry/Prompt/Provider 架构一致。落地前必须完成 **修正 1–4 与 K1–K9**，尤其：`resume-extract` 放 `match_draft` 开头而非 `extract_profile`；`step_runs` 只留元数据；taxonomy YAML 入配置的 4→5 契约变更需显式处理；章节内回验、单 quote/span 兼容、legacy 切换、golden 标注与用户模板冻结必须先定稿。按此修订后，可由实现方更新方案二文档并进入实现切片；在此之前不建议动代码。
