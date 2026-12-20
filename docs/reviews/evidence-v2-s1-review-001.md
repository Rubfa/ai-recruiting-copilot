# 简历证据 v2 · S1 章节切分与 taxonomy 配置 — 独立复评报告（001）

- 评审人：evaluator-2（蓝军独立复评）
- 日期：2026-12-20
- 复评对象：tag `evidence-v2-s1-candidate-1` → commit `ce31f61bc7a292f7e99e4f1cc63faecbf7554421`（父 `284acb3`；复评时 HEAD 同 commit，工作树 clean；M3 用户验收基线 `8e1d3be` 与既有 tag 未动）
- 写域：仅本文件 `docs/reviews/evidence-v2-s1-review-001.md`；未改 app/tests/config/prompts/README/其他 docs；未读 `.env`、未联网、未 push/打 tag/改历史；探针与临时物均在仓库内 `data/_eval_s1_tmp/`，报告写完后清理
- 结论词表：`通过` / `未通过` / `变更请求` / `非阻塞发现` / `未验收`

## 一、结论摘要

**总体结论：`变更请求`（P0=0，P1=1，P2=4）**

候选在既定 Markdown 契约内实现干净、门禁全绿、配置 4→5 链路与 Redis 失效/冻结语义实测正确；但独立探针发现**真实上传解析路径产出的 PDF/DOCX/TXT 均为纯文本，没有任何 Markdown `#`/`##` 标题，导致 50/50 合成简历与 `resume-009-strong.pdf` 全部退化为单个「其他」fallback 章节、0 个分类章节**。S2 的证据归属、允许槽位与去重都以章节切分为前提；此问题不解决，真实投递简历会 100% 落入单一 fallback，S1 的业务价值不成立。故不建议直接签收 S1，建议先补一个小的纯文本标题识别/归一化补丁并复评，或在 S2 开工前以硬门禁补齐（见 §七）。

| 维度 | 结论 | 实测摘要 |
| --- | --- | --- |
| 候选范围与清洁度 | 通过 | 12 文件 +1094/-25；HEAD=tag，工作树 clean；无 README/业务/前端/`settings.yaml` 改动 |
| 独立门禁 | 通过 | full 590 passed；targeted 167 passed；m0 322 / m1 86 / m2 63 / m3 11；golden strict PASS；check_docs PASS；diff --check rc0 |
| taxonomy 与配置 4→5 全链路 | 通过 | 5 项 seed/bundle/raw_sha256/snapshot；空库 bootstrap 5 items+1 snapshot；L1/L2 命中无 L3；语义变更 sync 失效 6 key；旧冻结值不变 |
| Markdown 章节切分确定性 | 通过 | 46/46 边界行为符合计划；覆盖守恒、互斥、偏移可逆、双视图等长；24 个 taxonomy 负例 fail-closed |
| 真实上传路径章节切分 | 未通过 | `parse_file` 50/50 单 fallback、0 分类；`resume-009-strong.pdf` 1 个 fallback；原因见 P1-1 |
| 黄金集 36 份 Markdown | 通过 | 36/36 正常；分类命中 basic_info 35 / education 32 / work 35 / project 1 / skills 35 / self_evaluation 2；2 份合理 fallback（空样本、附录） |
| 旧 S0 L2 4 项 bundle 升级 | 非阻塞发现 | `get_bundle` 返回 4 项旧 bundle（`source=redis`），`resolve_runtime_bundle` 抛 ConfigNotFound 但旧 key 不自愈/不删除（P2-1） |
| BOM / 围栏 / taxonomy 宽松校验 | 非阻塞发现 | BOM 吞首标题并错并章节（P2-2）；fence 关闭未校验 info string（P2-3）；重复归一化别名与未知顶层字段被接受（P2-4） |
| 模板 JSON / ResumeEvidenceBundle 模型 | 未验收 | 按 lead-2 派单口径拆到 S2，不计 S1 缺陷（见 §六） |

## 二、证据矩阵

| 规则来源 | 文件/产物/区域 | 验证方式 | 实际观察结果 | 结论 |
| --- | --- | --- | --- | --- |
| 候选范围与基线 | `git diff 284acb3 ce31f61`；`git rev-parse`；`git status` | 只读 git | tag/HEAD 均 `ce31f61`；12 文件 +1094/-25；工作树 clean；范围限 S1 | 通过 |
| 测试未删/未放宽 | 测试 diff | 逐文件 diff 审计 | 仅计数/键集从 4 项/5 键更新为 5 项/6 键；无断言删除或放宽；新增 11 个 `test_resume_sections.py` 测试 | 通过 |
| 全量回归 | `pytest -o addopts="" -q` | 独立运行，TMP 指仓库内 | 590 passed, 1 warning in 167.66s（fitz 既有 FutureWarning）；rc0 | 通过 |
| 合同分层回归 | `pytest -m m0/m1/m2/m3` | 独立运行 | 322 / 86 / 63 / 11 passed；rc0 | 通过 |
| 黄金集与文档门禁 | `scripts/validate_golden.py --strict`、`scripts/check_docs_consistency.py`、`git diff --check 284acb3 HEAD` | 独立运行 | golden strict PASS（3 JD/36 resumes/categories 11/11/injections=2/pii_hits=0/errors=0）；check_docs PASS（6 份文档口径一致）；diff rc0 | 通过 |
| taxonomy 配置第 5 项 | `app/core/config.py`、`app/core/config_store.py`、`app/core/runtime_cache.py`、`config/rubrics/resume_taxonomy.yaml` | 独立探针 `probe_chain.py` | CONFIG_FILES/SEED_ITEMS/BUNDLE_SPECS 均 5 项；bundle.taxonomy 加载；空库 bootstrap config_items=5、config_snapshots=1；partial 4/5 抛 `缺少必需配置 rubric:resume_taxonomy...已有 4/5 项`，不自动补写 | 通过 |
| L1/L2 热路径 | `RuntimeConfigCache.get_bundle`、`resolve_runtime_bundle` | 独立探针 + spy | 新 cache L2 命中 `source=redis`、hash 与 taxonomy 一致，不触 L3；L1 命中零 L2/L3 | 通过 |
| 语义变更失效 | `prepare_items` / `sync_config` / `invalidate` | 独立探针 | education aliases 追加后 bundle_hash `0c73c71fcc`→`42de1c661b`；`changed=True`；invalidated_keys 恰 6 个（5 项+`bundle:scene1`）；L2 旧 key 删除；旧 bundle 冻结旧 hash；新 L3 新 taxonomy | 通过 |
| 真实 Redis | 独立 Redis DB14 + 临时 SQLite | 独立探针 `probe_redis_s1.py` | bootstrap 5/1；key `recruit:cfg:v1:bundle:scene1` TTL=2704098s（1.0–1.3×30d）；新 cache source=redis；语义 sync 失效 6 键、key 删除、hash 变化；结束后 DB14 与 DB0–15 无 prefix 残留 | 通过 |
| Markdown 切分与边界 | `app/services/resume_sections.py:43,45,93,132,205` | `probe_sections.py` 46 项 | 46/46 通过：空文本、仅 ignored 标题、前导内容、`###` 留父节、全角编号/中文数字/`第3章`/`（二）`/空白/尾 `#`/3 空格缩进/CRLF/无空格 `##教育背景`、`## 其他`→self_evaluation、未匹配标题独立 fallback、覆盖守恒、互斥、偏移可逆、双视图等长、围栏内标题不切、`~~~` 围栏、自定义 taxonomy 生效 | 通过 |
| taxonomy 校验 | `validate_resume_taxonomy`、`normalize_resume_title` | `probe_sections.py` 24 负例 | 24/24 fail-closed：缺 version/schema_version/section_rules、heading_levels 空、层级重叠、ignore/别名冲突、fallback 非 null、缺/重/未知类别、空别名/跨类冲突/归一为空、缺/未知 slot、extra_sections 进 template_slots、空 item_fields、education 空 evidence_fields、text_source 非 original_slice、drop_unmatched=true、非法 unicode_form | 通过 |
| 真实上传解析 | `app/services/ingest.py:90,129,142,161,186` + `app/services/resume_sections.py:43` | 实跑 `parse_file`（50 份 kit + `resume-009-strong.pdf`） | **50/50 单 fallback、0 分类**；`resume-009-strong.pdf` parsed/pymupdf/len 1475，输出 1 个 fallback sec-001 `[0,1475)`；PDF 为 `page.get_text("text")` 纯文本，无 `#` 标题 | 未通过 |
| 黄金集 36 份切分 | `split_resume_sections` | `probe_sections.py` 实跑 golden | 36/36 无异常；sections 1–5；fallback 仅空样本与「附录：项目详述」共 2 | 通过 |
| 旧 S0 L2 payload 兼容 | `app/core/runtime_cache.py:518,680,698,775,826` | `probe_chain.py` 手工 4 项 FrozenBundle 注入 L2 | `get_bundle` 返回 4 项旧 bundle（`source=redis`，未校验当前 spec）；`resolve_runtime_bundle` 抛 `ConfigNotFound: bundle scene1 缺少必需配置项: rubric:resume_taxonomy（fail-closed）`，旧 L2 key 仍在 | 非阻塞发现 |
| 未验收项 | `docs/reviews/resume-evidence-pluggable-skill-plan-002.md` S2–S4 | 只读核对 | 模板 JSON 资产、ResumeEvidenceBundle、resume-extract、match-score v0.2、evidence_verify 章节/槽位校验、evidence_spans 写入、golden 标注均未实现 | 未验收 |

## 三、独立门禁（干净工作树，代码即 `ce31f61`）

执行环境：项目 `.venv`，`TMP`/`TEMP`/`TMPDIR` 指向仓库内 `data/_eval_s1_tmp/tmp`，脚本/日志在 `data/_eval_s1_tmp/`；显式隔离外部服务凭据（`LLM_*`/`REDIS_URL`/`MINIO_*`/`MILVUS_*`/`BGE_*` 为空，仅探针脚本显式使用本地 Redis DB14）。

| 检查 | 范围 | 实测结果 | 判定 |
| --- | --- | --- | --- |
| 语法编译 | `python -m compileall app scripts` | rc=0 | 通过 |
| 全量测试 | `pytest -o addopts="" -q` | 590 passed, 1 warning, 167.66s | 通过 |
| 定向测试 | `test_resume_sections.py`、`test_runtime_config_wiring.py`、`test_config_sync.py`、`test_redis_cache.py`、`test_services.py`、`test_m2_config_bundle.py`、`test_m2_personas.py` | 167 passed, 17.01s | 通过 |
| M0 / M1 / M2 / M3 | `pytest -m m0` 等 | 322 / 86 / 63 / 11 passed | 通过 |
| 黄金集 | `scripts/validate_golden.py --strict` | PASS：3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0 | 通过 |
| 文档一致性 | `scripts/check_docs_consistency.py` | PASS：6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在） | 通过 |
| diff 卫生 | `git diff --check 284acb3 HEAD` | rc=0，无输出 | 通过 |
| 工作树 | `git status --short` | 空（仅复评后新增本报告） | 通过 |

## 四、独立探针结果

探针文件均在 `data/_eval_s1_tmp/`（复评后清理）；未修改任何业务代码或测试。

### A. `probe_sections.py` — 章节切分与 taxonomy 边界

- 46/46 行为断言通过（清单见 §二）；24/24 taxonomy 负例 fail-closed。
- **P2-2（BOM）**：输入 `"\ufeff## 基本信息\n姓名\n## 教育背景\n本科\n"`，输出 `[('education','教育背景','\ufeff## 基本信息\n姓名\n## 教育背景\n本科\n')]`——首标题因行首 BOM 不被 `_HEADING_RE` 匹配，内容被并入下一章节；BOM 目前只在标题提取处 `:132` `lstrip("\ufeff")`，未在行扫描前处理。
- **P2-3（围栏 info string）**：开 ``` 后若出现 ` ```python `，`_FENCE_RE`（`:45`）只匹配围栏前缀，未校验关闭围栏后不能带 info string，因而提前闭合；紧随的 `## 工作经历` 被误切为真实章节（CommonMark 关闭围栏不得带 info string）。
- **P2-4（taxonomy 宽松校验）**：同一类别内归一化后重复的别名被 `setdefault` 静默接受（首个生效）；未知顶层字段被忽略而非报错，拼写错误（如把 `section_rules` 写错）不会 fail-closed。
- 偏移/双视图：所有通过用例满足 `original[char_start:char_end] == slice`、覆盖连续不重叠、`len(redacted_text) == len(markdown)` 且对应切片逐字相等。

### B. `probe_chain.py` — 配置 4→5 链路

- 空库：5 config_items + 1 snapshot；`bundle.taxonomy` 存在且为 `resume-taxonomy-v1`；`raw_sha256` 5 文件；L1/L2 命中零 L3；语义变更 sync 失效 6 key；partial 4/5 fail-closed；旧冻结值不变（18/18 PASS）。
- **P2-1（旧 S0 L2 bundle）**：手写 4 项 FrozenBundle 放入 L2 后，`get_bundle('scene1')` 命中 L2 直接返回（`source=redis`，未按当前 5 项 spec 校验完整性）；随后 `frozen_bundle_to_config_bundle` 抛 `ConfigNotFound: bundle scene1 缺少必需配置项: rubric:resume_taxonomy（fail-closed）`。`resolve_runtime_bundle` 只捕获 `ConfigNotFound` 后查 L3，不会删除坏 L2 key，也不会自动补齐缺失项——在升级前必须执行 `config-sync`（否则该 Redis key 持续存在并持续打回）。建议后续在 `_bundle_from_cache_payload` 校验 spec 完整性或捕获后删 key 回源重建。
- 观察（非缺陷）：仅改 taxonomy 注释时 `load_config` 的 raw 文件 snapshot hash 会变，但 `prepare_items` 的语义 `bundle_hash` 不变；两套 hash 约定早已存在，测试名中的“comment-only change hash”只对 raw snapshot 成立。

### C. `probe_redis_s1.py` — 真实 Redis DB14

- bootstrap 5/1；`config-sync` 语义修改后 changed=True、6 个 key 失效、TTL 2704098s；L2 命中 hash 一致；清理后 DB0–15 无 `recruit:cfg:v1:*` 残留。

### D. 真实上传路径（P1-1 证据）

- 输入：`data/_synthetic_resume_kit/resumes/` 全部 50 份，用 `app.services.ingest.parse_file` 真实解析后再调 `split_resume_sections`。
- 结果：`KIT_STATS={'total':50,'single_fallback':50,'categorized':0,'fail':0}`——50 份全部只有 1 个 fallback 章节（`source=fallback`, `category=None`, label=`其他`）。
- 抽样 `resume-009-strong.pdf`：`ParseStatus.PARSED`，parser=`pymupdf`，文本长度 1475，开头为 `【虚拟测试简历 · SYNTHETIC-RESUME-009】\n姓名：...\n求职意向\n目标岗位：...\n教育背景\n北京邮电大学...`；切分结果 1 个 fallback `sec-001 [0,1475)`。
- 根因链：`app/services/ingest.py:161` PDF 用 `page.get_text("text")`，`:129` DOCX 为段落纯文本，`:90` TXT/MD 原样读入——均不含 Markdown `#`/`##`；`app/services/resume_sections.py:43` 只识别 ATX Markdown 标题；`_parse_docx`/`_parse_text` 同样没有标题化处理。现有 `test_resume_sections.py` 全部使用手写 Markdown 字符串，没有真实 ingest 输出的夹具，因此门禁未暴露。
- 影响：S2 接入后，所有真实上传简历都只有一个「其他」章节；`d01/d07/d11` 等维度无法按章节/槽位绑定证据，核心维度会大量落到 `insufficient_evidence` 或继续跨章节误引，S1 的“章节归属”目标落空。

### E. 黄金集 36 份（Markdown 样本）

- 36/36 正常；min_sections=1、max_sections=5；6 类命中数见 §一；fallback 2 个（空样本 1 + 「附录：项目详述」1）。说明模块在带 `##` 的 Markdown 上符合设计；问题限定在真实上传路径的格式差异。

## 五、发现清单

### P1-1（阻塞，需在 S2 消费前修复）真实上传纯文本路径章节切分失效

- 位置：`app/services/ingest.py:90,129,142,161,186`；`app/services/resume_sections.py:43`；`tests/test_resume_sections.py`。
- 证据：§四.D（50/50 单 fallback；resume-009 单 fallback）；P2-2/P2-3 说明真实纯文本/围栏场景的鲁棒性也未覆盖。
- 修复要求（二选一，推荐 A）：
  - **A. 在切分模块支持纯文本标题行**（或把 ingest 归一化为保偏移的 canonical Markdown 标题）：在 `resume_sections.py` 中基于 `resume_taxonomy.yaml` 的别名/标题规则识别独立成行的标题（如 `教育背景`、`工作 / 实习经历`、`技能清单`、英文 `Education`/`Experience`/`Skills`），仍按原文 `char_start/char_end` 切分、不改写原文、不丢字；需校验“标题行必须是独立行且不位于正常语句中”，避免正文里出现 `教育背景` 四字导致误切；无标题/英文/创意模板仍保留单 fallback。若 header 带 Markdown `#` 则继续走现有 ATX 路径。BOM 在行扫描前剥除（首行），修正 P2-2。
  - **B. 在上游 ingest 归一化**：在 `parse_file` 产出 `parsed_text` 时把纯文本标题识别为 `## 原标题`（保留偏移映射；`llm_redacted_text`/双视图等长约束要同步验证），或在 `ParsedDocument` 增加 canonical markdown 字段。此改动会触及解析与偏移回验，需回归 `verify_evidence` 与既有解析测试，风险高于 A，但可让下游统一。
  - 验收测试（必须落在 S1-b 或 S2 首个提交）：(1) `data/_synthetic_resume_kit/resumes/` 50 份经 `parse_file` 后至少能识别出教育/工作/项目/技能等已知章节，fallback 不再 50/50；(2) `resume-009-strong.pdf` 能切出至少 教育背景/工作·实习经历/项目经历/技能清单/开源与自驱/自我评价 等章节，且每段 `original[char_start:char_end]` 可逆、覆盖守恒；(3) golden 36 份现有分类结果不回退；(4) 英文/扫描/空简历/纯文本无标题仍 fallback 且不抛异常；(5) 负例：正文中包含别名词（如“教育背景要求：本科”）不得被误判为标题（若难以区分，明确规则并覆盖决定性的正反例）。
- 说明：不是“S1 代码不按规格”，而是 S1 规格的输入假设（Markdown 标题）与真实 ingest 输出（纯文本）不一致；应在 S2 依赖章节前把契约对齐，故按 P1 记录。

### P2-1 旧 S0 L2 bundle 不满足新 spec 时不自愈

- `app/core/runtime_cache.py:518,680,698,775,826`；证据见 §四.B。旧缓存返回后转换失败，L2 key 保留；升级必须显式执行 `config-sync`。非阻塞但运维需知悉（README 可补一条）；建议后续 self-heal 或按 spec 校验 cache payload。

### P2-2 BOM 吞首标题

- `app/services/resume_sections.py:43,132`；首行 BOM 使 `## 基本信息` 不被识别，内容被并入下一章节。修复：行扫描前 `line.lstrip("\ufeff")`（只在文档首行）并加回归测试。

### P2-3 围栏关闭未校验 info string

- `app/services/resume_sections.py:45,112`；关闭围栏带 info string（如 ` ```python `）时提前闭合，后续 `##` 被误当章节。修复：关闭围栏仅允许 marker 后空白；补测试。

### P2-4 taxonomy 校验宽松

- `app/core/config.py:592` 等；同类别归一化重复别名被静默接受、未知顶层字段不报错。建议 fail-closed 或至少输出 warning；补两个负例。

## 六、未验收边界

- `resume-extract` Skill（manifest/`prompts/resume-extract.jinja2`/handler）、模板 JSON `resume-template-v1.json`、ResumeEvidenceBundle 模型：按 lead-2 派单口径由 S2 实施，**不计作 S1 缺陷，但尚未验收**。
- `match-score@v0.2`、`match_draft` 内两 Skill 顺序执行、`evidence_verify` 章节/槽位/字段校验、d10 仅专业、`evidence_spans` 仅落已用 span、report_json 加法元数据、repair/蓝军复用、golden 6–8 份维度标注与 S4 指标：均为 S2–S4，未验收。
- 真实 LLM 抽取/评分、真实 Redis 集群/哨兵/多 worker、8000 旧进程重启：不在 S1 范围，未验收。
- 未修改任何代码/测试/配置；未 push、未打 tag、未改 history；M3 基线 `8e1d3be` 未动。

## 七、签收建议与交账

- **建议：暂不签收 S1，结论 `变更请求`。**
- 推荐路径（低风险）：由 coder-2 出 S1-b 小补丁（纯文本标题识别 + BOM/围栏修复 + taxonomy 两项严谨校验 + 50 kit/resume-009 夹具测试），lead-2 打 `evidence-v2-s1-candidate-2` 后做窄复评；通过后再进 S2。若 lead-2 决定把 P1-1 并入 S2 首项并接受“S1 模块级通过、集成风险后置”，需在 S2 派单/计划中明确负责人、验收命令与“不通过则 S2 不得签收”的硬门禁，并在 README/计划中记录该已知缺口；否则不应以 S1 门禁全绿视为章节能力已交付。
- P2-1 建议在 README 运维口径注明“S0→S1 升级必须先 `make config-sync`”（并清旧 L2 bundle）；P2-2/P2-3/P2-4 可随 S1-b 一并修复。
- 交账：独立门禁全部输出在 `data/_eval_s1_tmp/logs/`（复评后清理）；探针脚本 `probe_sections.py`/`probe_chain.py`/`probe_redis_s1.py` 同目录（复评后清理）；本报告为唯一新增跟踪文件。
