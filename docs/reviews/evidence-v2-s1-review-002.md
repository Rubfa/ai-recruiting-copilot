# 简历证据 v2 · S1-b 章节切分与 taxonomy 配置 — 独立窄复评报告（002）

- 评审人：evaluator-2（蓝军独立复评）
- 日期：2026-12-20
- 复评对象：tag `evidence-v2-s1-candidate-2` → commit `d0e99f3885b4bb921d2f10130d8e64dc2bf7f02c`（父 `1bc6186`，即 S1 复评 001 归档；基线 `284acb3`；M3 用户验收基线 `8e1d3be` 与既有 tag 未动）
- 写域：仅本文件 `docs/reviews/evidence-v2-s1-review-002.md`；未改代码/测试/配置/既有文档/旧报告；未读 `.env`、未联网、未 push/打 tag/改历史/动 8000；TMP 与探针均在仓库内 `data/_eval_s1b_tmp/`，报告写完后清理
- 结论词表：`通过` / `未通过` / `变更请求` / `非阻塞发现` / `未验收`

## 一、结论摘要

**总体结论：`通过`（P0=0，P1=0，P2=0）**

S1 复评 001 提出的 P1-1（真实上传路径 50/50 单 fallback）与 P2-1..P2-4 全部关闭，且未引入新缺陷：真实 50 份 kit 经 `parse_file` 后 49 份识别分类章节、仅无标题短简历 007 合法 fallback；`resume-009-strong.pdf` 切出 7 个语义章节；旧 S0 的 4 项 L1/L2 bundle 可自愈重建 5 项且不破坏热路径零 L3；BOM、围栏 info string/长围栏、taxonomy 未知顶层键与归一化重复别名均按预期处理。夹具自包含（干净 `git archive` 无 `data/` 可跑），测试无削弱或删断言，独立门禁与探针全绿。建议签收 S1，允许进入 S2。

| 维度 | 结论 | 实测摘要 |
| --- | --- | --- |
| 候选范围与清洁度 | 通过 | 严格 7 文件 +1008/-33；tag/HEAD 均 `d0e99f3`，工作树 clean；无模板 JSON/ResumeEvidenceBundle/manifest/Prompt/LLM/前端/README/docs/settings 改动 |
| P1-1 真实上传路径 | 通过 | 50 份真实 kit 经 `parse_file`：49 识别 / 仅 `resume-007-edge-short.docx` 单 fallback；`resume-009` 7 节；50/50 覆盖守恒、偏移可逆、双视图等长；36 golden 仅空样本 `res-jd-ai-agent-12.md` fallback |
| P2-1 旧 4 项 L1/L2 自愈 | 通过 | 真实 Redis DB13：旧 4 项 L2 被识别 stale→删除 key→回源 L3 重建 5 项；下一新实例命中 L2 且零额外 L3；旧 L1 同样被替换；L1/L2 热路径零额外 L3 |
| P2-2 BOM 偏移 | 通过 | 首行 BOM 的 ATX 与纯文本标题均识别；`char_start=0`、BOM 保留、切片逐字可逆 |
| P2-3 围栏闭合 | 通过 | ` ```python ` info string 不提前闭合；4 个反引号围栏不被 3 个关闭；围栏内 ATX/纯文本标题均不切 |
| P2-4 taxonomy 严谨性 | 通过 | 未知顶层字段 fail-closed；同类别归一化重复别名（如 `教育 背景` vs `教育背景`）fail-closed；自定义 taxonomy 为单一真源 |
| 测试诚实性与回归 | 通过 | 删除 `mem.data.clear()` 改为断言 L2 旧 bundle 仍生效且 `source=redis`；无断言删除/放宽；full 598、targeted 177、m0 322 / m1 86 / m2 63 / m3 11、golden/check_docs 全通过 |
| 夹具自包含 | 通过 | fixture JSON 50 份全部含 SYNTHETIC 标记、无外部路径；fixture PDF 13,033B 与源 PDF 字节一致、sha 与 JSON 对齐；干净 `git archive`（无 `data/`）27 passed |
| S2–S4 与真实外部环境 | 未验收 | 见 §六，不阻塞 S1 签收 |

## 二、证据矩阵

| 规则来源 | 文件/产物/区域 | 验证方式 | 实际观察结果 | 结论 |
| --- | --- | --- | --- | --- |
| 候选范围与基线 | `git diff 1bc6186 d0e99f3`、`git rev-parse`、`git status` | 只读 git | 7 files +1008/-33：`app/services/resume_sections.py`、`app/core/config.py`、`app/core/runtime_cache.py`、2 个测试、2 个 fixture；tag/HEAD 均 `d0e99f3`；工作树 clean；diff --check rc0 | 通过 |
| 测试诚实性 | `tests/test_runtime_config_wiring.py:203,266`、`tests/test_resume_sections.py` | 逐段 diff 审计 | `mem.data.clear()` 已删除，改为断言 `"bundle:scene1" in mem.data`、`cache2.last_source==redis` 且新旧实例均读到旧值 2；sync 后断言 6 个 key 失效、旧冻结值不变、新实例 `source=sqlite`=7；新增 stale L1/L2 自愈测试；全仓 S1-b 无新增 `mem.data.clear()` | 通过 |
| 全量/合同/定向回归 | `pytest` | 独立运行，TMP 仓库内 | full **598 passed, 1 warning** 163.39s；targeted 8 文件 **177 passed** 17.86s；m0 322（48.10s）/ m1 86（17.04s）/ m2 63（48.73s）/ m3 11（6.88s）；rc0 | 通过 |
| 黄金集/文档/diff 门禁 | `scripts/validate_golden.py --strict`、`scripts/check_docs_consistency.py`、`git diff --check` | 独立运行 | golden strict PASS（3 JD/36 resumes/categories 11/11/injections=2/pii_hits=0/errors=0）；check_docs PASS（6 份）；compileall rc0；diff-check rc0 | 通过 |
| 真实上传路径（P1-1） | `app/services/resume_sections.py:57,61,107,131,163,177`、`app/services/ingest.py` | `probe_s1b.py` 实跑 `parse_file` 50 份 kit | 50/50 `parse_file` 成功；49/50 识别分类章节，`fallback_only=['resume-007-edge-short.docx']`；007 文本仅 5 行无标题（合法回退）；50 份 fixture markdown/redacted/sha 与实时解析逐字一致；覆盖守恒、偏移可逆、双视图等长 | 通过 |
| `resume-009` 真实 PDF | fixture PDF / 源 PDF / `resume_sections.py` | 同上 | fixture PDF 与源 PDF 字节相同（13,033B；sha `7cbb9503…`）；`parse_file` 得 pymupdf/parsed/len 1475；7 节 `[basic_info(0-213,alias), education(213-321,rule), work_experience(321-703,alias), project_experience(703-1075,rule), skills(1075-1251,alias), open_source(1251-1408,rule), self_evaluation(1408-1475,rule)]` | 通过 |
| 纯文本标题边界 | `resume_sections.py:57-59,131-173` | 探针正/负例 | 正例：英文 `EDUCATION/Work Experience`、全角编号、`3. 工作经历`、`（二）项目经验：`、`技 能 清 单：` 全部识别且原始标题保留；负例：`教育背景要求：`、`教育背景：本科`、`具备教育背景和工作经历`、`负责项目经历整理`、`- 技能清单`、`> 自我评价`、4 空格/Tab 缩进均不误切；`### 教育背景` 留父节 | 通过 |
| BOM（P2-2） | `resume_sections.py:131-133,153` | 探针 | `\ufeff## 基本信息`→`[basic_info, education]`；`\ufeff教育背景`→`[education, project_experience]`；首节 `char_start=0`、BOM 保留在原文、下一节起点等于前节长度、切片逐字可逆 | 通过 |
| 围栏（P2-3） | `resume_sections.py:53,61,126-145` | 探针 | ATX 围栏内 ` ```python ` 不闭合，后续 `## 工作经历` 留在 basic_info，直到真实 ` ``` ` 后 `## 项目经历` 才切；纯文本同样正确；```` 开启后 ` ``` ` 不闭合，```` 才闭合；围栏内容完整保留 | 通过 |
| taxonomy 单源与负例（P2-4） | `app/core/config.py:531,544,604,610,697-709,784,803` | 探针 | 自定义副本给 education 追加 `学习经历`→`source=alias` 识别；基础 taxonomy 同文本→fallback；未知顶层键抛 `ConfigError`（`未知顶层字段`）；`教育 背景` 与 `教育背景` 归一化冲突抛 `ConfigError`（`归一化后重复`） | 通过 |
| 黄金集 36 份 | `split_resume_sections` | 探针实跑 | 36/36 无异常、覆盖守恒；35 份至少 1 个分类章节；唯一全 fallback 为 19B 空样本 `res-jd-ai-agent-12.md`；`resume-009`/英文/注入等 kit 分类不受影响 | 通过 |
| 旧 4 项 bundle 自愈（P2-1） | `app/core/runtime_cache.py:531,680,689,704-708,729-736,837,856` | 探针 + 真实 Redis DB13 + L3 spy | 旧 L2（缺 `rubric:resume_taxonomy`）被删 key（`bundle:scene1`）并回源 L3 重建 5 项，`source=sqlite`、L3 调用 +1，hash 等于首启；下一新 cache `source=redis` 且 L3 不再增加；旧 L1→删除后命中 L2（`source=redis`，L3 不变）；L1+L2 均旧→回源一次重建、L1 替换为 5 项 | 通过 |
| 热路径零 L3 | `RuntimeConfigCache.get_bundle` / `resolve_runtime_bundle` | L3 `read_current_many` spy | bootstrap 共 3 次（空库判定+sync）；之后新 cache L2 命中 `source=redis`、同 cache L1 命中 `source=l1`，L3 调用增量均为 0；TTL=2905679s（≈1.12×30d，落 [2592000, 3369600]） | 通过 |
| 夹具自包含 | `tests/fixtures/resume_parse_kit.json`、`tests/fixtures/resume-009-strong.pdf`、2 个测试文件 | 干净 `git archive HEAD` 到无 `data/` 目录跑测试 | 两夹具均在归档包内（git 跟踪，非 gitignored）；`test_resume_sections.py`+`test_runtime_config_wiring.py` **27 passed, 1 warning** 6.05s；fixture JSON 50 份全含 SYNTHETIC、字段无外部路径 | 通过 |
| 环境清理 | Redis DB0–15、TMP | 探针 finally + 检查 | 探测前后 DB13 `recruit:cfg:v1:*` 为空；结束时 DB0–15 均为 0；报告后清理 `data/_eval_s1b_tmp/` | 通过 |

## 三、独立门禁（干净工作树，代码即 `d0e99f3`）

执行环境：项目 `.venv`，`TMP`/`TEMP`/`TMPDIR` 指 `data/_eval_s1b_tmp/tmp`；脚本/日志在 `data/_eval_s1b_tmp/`；子进程显式隔离 `LLM_*`/`MINIO_*`/`MILVUS_*`/`BGE_*`/`MIANSHIYA_*`（探针仅显式使用本地 Redis DB13）。

| 检查 | 范围 | 实测结果 | 判定 |
| --- | --- | --- | --- |
| 语法编译 | `python -m compileall app scripts` | rc=0 | 通过 |
| 全量测试 | `pytest -o addopts="" -q` | 598 passed, 1 warning, 163.39s（fitz 既有 FutureWarning） | 通过 |
| 定向测试 | `test_resume_sections.py`、`test_runtime_config_wiring.py`、`test_redis_cache.py`、`test_config_sync.py`、`test_services.py`、`test_m2_config_bundle.py`、`test_m2_personas.py`、`test_m3_seed_demo.py` | 177 passed, 17.86s | 通过 |
| M0 / M1 / M2 / M3 | `pytest -m m0` 等 | 322 / 86 / 63 / 11 passed | 通过 |
| 黄金集 | `scripts/validate_golden.py --strict` | PASS：3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0 | 通过 |
| 文档一致性 | `scripts/check_docs_consistency.py` | PASS：6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在） | 通过 |
| diff 卫生 | `git diff --check 1bc6186 d0e99f3` | rc=0，无输出 | 通过 |
| 干净归档自包含 | `git archive HEAD` → `pytest tests/test_resume_sections.py tests/test_runtime_config_wiring.py` | 27 passed, 1 warning, 6.05s | 通过 |
| 工作树 | `git status --short` | 复评前空；复评后仅新增本报告 | 通过 |

## 四、独立探针结果

探针 `data/_eval_s1b_tmp/probe_s1b.py` 共 **60 项断言全部通过**（`ok=true`, `failures=[]`）；未修改任何业务代码/测试/配置。

### A. 真实解析与夹具一致性（P1-1 关闭）

- 50 份 `data/_synthetic_resume_kit/resumes/` 经 `app.services.ingest.parse_file` 实时解析：`parse_errors=0`；50/50 的 `sha256`、`markdown`、`llm_redacted_text` 与 `tests/fixtures/resume_parse_kit.json` 逐字一致（fixture 记录与 `parse_file` 输出同源；docx 的 sha 为文本哈希、pdf 为字节哈希，均随解析器语义一致）。
- 分类结果：`recognized=49`，唯一 `fallback_only=['resume-007-edge-short.docx']`；该简历文本仅 `【虚拟测试简历…】/姓名/求职意向/技能/经历：无。` 5 行且无任何标题，单 fallback 合法；50/50 切片连续覆盖 `[0,len)`、原文/脱敏双视图逐段相等。
- `resume-009-strong.pdf`：`parser=pymupdf, status=parsed, len=1475`，7 节及偏移见 §二；fixture PDF 与源 PDF 字节一致（13,033B、sha `7cbb9503…`），`parse_file(fixture_pdf)` 同样切出 7 类且文本与 JSON 一致。
- golden 36 份：36/36 切分无异常，35 份有分类章节，唯一全 fallback 为 19B 空样本 `res-jd-ai-agent-12.md`（合理）。

### B. 边界行为（P2-2/P2-3/P2-4 关闭）

- BOM：ATX/纯文本首行 BOM 均识别；`char_start=0`，BOM 未被吞、未移动 offset，后节起点等于前节长度。
- 围栏：` ```python ` 不提前闭合；```` 开启需至少 4 个反引号关闭；ATX 与纯文本围栏内标题均不切，围栏内容归父节。
- 纯文本/ATX 负例：正文句、冒号句子、列表、引用、4 空格/Tab 缩进均单 fallback；`###` 不越级成节；英文/全角编号/冒号/空格标题正确识别并保留原文标题。
- taxonomy：自定义别名只经传入 taxonomy 生效（基础 taxonomy 同文本不切）；未知顶层字段与归一化重复别名均 `ConfigError` fail-closed。

### C. 真实 Redis 旧 bundle 自愈（P2-1 关闭）

- 独立 Redis DB13（前后均无 `recruit:cfg:v1:*` 残留；DB0–15 全部为 0）+ 临时 SQLite：
  - 空库首启：`source=sqlite`；Redis key `recruit:cfg:v1:bundle:scene1` 含 5 项（settings:global、rubric:match_11d、questions:default、interview:default、rubric:resume_taxonomy）；TTL=2905679s。
  - L2 命中：新 cache `source=redis`，L3 调用数保持 3（0 增量）；同 cache L1 命中 `source=l1`，零增量。
  - 注入旧 4 项 L2：`get_bundle` 识别缺 `rubric:resume_taxonomy` → warning `l2=corrupt` + 删除 `bundle:scene1` → 回源 L3 重建 5 项（`source=sqlite`，L3 调用 4 = +1）；随后新实例命中 L2（`source=redis`，L3 仍 4）。
  - 注入旧 L1+旧 L2：均被替换，回源一次（L3 调用 5 = +1），L1 最终为 5 项新 bundle；仅旧 L1 + 新 L2：命中 `source=redis`、L3 零增量。
  - 探针 stderr 中 `l1=stale`/`l2=corrupt` 日志均为上述负例的预期告警。

### D. 干净归档自包含

- `git archive HEAD` 解包到 `data/_eval_s1b_tmp/clean`（不含 `data/`），确认 `tests/fixtures/resume_parse_kit.json` 与 `resume-009-strong.pdf` 在包内；运行两个测试文件 **27 passed**（6.05s）。说明夹具不依赖 gitignored 的 `data/` 或运行产库存。

## 五、发现清单

- **P0：无。P1：无。P2：无新增。** S1 复评 001 的 P1-1 与 P2-1/P2-2/P2-3/P2-4 逐项关闭，证据见 §二/§四。
- 观察（非缺陷，符合 plan-002 §3.1 口径）：ATX level 1/2 的未知标题仍独立切为 fallback（供 S2 extra_sections），纯文本未知行留在当前章节；两者均不丢字、不改原文。

## 六、未验收边界

- S2：`app/skills/assets/resume-template-v1.json`、`ResumeEvidenceBundle` 模型、`resume-extract` Skill（manifest/`prompts/resume-extract.jinja2`/handler）、`match-score@v0.2`、`match_draft` 内两 Skill 顺序、`evidence_verify` 章节/槽位/字段/d10 校验、`evidence_spans` 仅落已用 span、report_json 加法元数据、repair/蓝军复用——均未实现/未验收，不阻塞 S1 签收。
- S3/S4：golden 6–8 份维度标注、S4 真实 LLM A/B 对比与指标（命中/错位/跨维重复/误转人工/时延）未执行、未验收。
- 真实 LLM 抽取与评分、真实 Redis 集群/哨兵/多 worker、8000 旧进程重启：不在 S1-b 范围，未验收。
- 未改 README/PROJECT_PLAN/plan-002/其他 docs；未 push、未打 tag、未改历史；M3 基线 `8e1d3be` 未动。

## 七、签收建议与交账

- **建议：签收 S1（`evidence-v2-s1-candidate-2` → `d0e99f3`），结论 `通过`；可进入 S2。**
- 交账：独立门禁日志与探针脚本位于 `data/_eval_s1b_tmp/`（报告后清理）；Redis DB0–15 无残留；唯一新增跟踪文件为本报告；未修改任何业务/测试/配置/既有文档。
