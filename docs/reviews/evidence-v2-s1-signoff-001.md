# 简历证据 v2 · S1 签收记录（001）

- 签收人：Lead-2（执行 Lead）
- 日期：2026-12-20
- 签收对象：S1「确定性章节切分 + taxonomy 配置第 5 项」代码基线 tag **`evidence-v2-s1-candidate-2` → `d0e99f3885b4bb921d2f10130d8e64dc2bf7f02c`**（父 `1bc6186`，即 S1 复评 001 归档；分支基线 `284acb3`）
- 独立复评：evaluator-2 `docs/reviews/evidence-v2-s1-review-002.md` —— **通过（P0=0，P1=0，P2=0）**
- 前序记录：`docs/reviews/evidence-v2-s1-review-001.md` 对 candidate-1 `ce31f61` 结论为「变更请求」（P1-1 真实上传纯文本路径 50/50 单 fallback；P2-1..P2-4），已由 S1-b 全部关闭；`evidence-v2-s1-candidate-1` → `ce31f61` 保留未移动
- 范围边界：M3 用户验收基线 **`8e1d3be`** 与既有 tag 未动；S2–S5 未实现、未验收；未 push

## 一、签收结论

**S1 内部签收通过。** S1 交付范围为：`app/services/resume_sections.py`（确定性章节切分，Markdown ATX + 纯文本标题识别、双视图等长切片、全字覆盖、偏移可逆、`###` 留父章节、围栏/正文负例防护）、`config/rubrics/resume_taxonomy.yaml`（9 类章节、别名/归一化/忽略标题/槽位字段单一真源）、配置 `4→5` 全链路（`CONFIG_FILES / ConfigBundle / SEED_ITEMS / BUNDLE_SPECS / prepare_items / bundle_hash / 失效 keys 6 项 / runtime_cache`）、旧 4 项 L1/L2 bundle 缺项自愈，以及对应测试与自包含夹具。

原 S1 规划中列出的「模板 JSON 代码资产 / `ResumeEvidenceBundle` 模型」按 lead 最新派单归入 **S2**（S1 不涉及 Skill/Prompt/LLM/前端/DB 新表）。S2 尚未开始编码；S2 签收前 S3 冻结。

## 二、证据矩阵

| 规则来源 | 文件/产物/区域 | 验证方式 | 实际观察结果 | 结论 |
| --- | --- | --- | --- | --- |
| 候选范围与清洁度 | `git diff 1bc6186 d0e99f3`、`git rev-parse`、`git status` | 只读 git | 7 files +1008/-33：`app/services/resume_sections.py`、`app/core/config.py`、`app/core/runtime_cache.py`、`tests/test_resume_sections.py`、`tests/test_runtime_config_wiring.py`、2 个自包含夹具；无模板 JSON/ResumeEvidenceBundle/manifest/Prompt/LLM/前端/README/docs/settings 改动；工作树 clean | 通过 |
| 独立门禁（Lead-2，`d0e99f3` 干净工作树） | `data/_lead_s1b_gate/run_gates.sh`、`summary.log` | 复跑 | compileall rc0；m0_contract 322（47.62s）/m1 86（16.19s）/m2 63（49.12s）/m3 11（6.87s）；targeted 8 文件 177 passed 18.33s；全量 `pytest -o addopts="" -q` **598 passed, 1 warning 158.62s**；golden strict PASS；check_docs PASS（6 份）；diff --check rc0；工作树 clean | 通过 |
| 独立复评门禁（evaluator-2） | `docs/reviews/evidence-v2-s1-review-002.md` §三 | 复评独立运行 | compileall rc0；full **598 passed, 1 warning 163.39s**；targeted 177 passed 17.86s；m0 322 / m1 86 / m2 63 / m3 11；golden strict PASS（3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0）；check_docs PASS；diff --check rc0 | 通过 |
| 真实上传路径（P1-1 关闭） | `app/services/resume_sections.py`、`app/services/ingest.py`、`tests/fixtures/resume_parse_kit.json`、`tests/fixtures/resume-009-strong.pdf` | 独立探针 `data/_lead_s1b_gate/probe_s1b.py` + evaluator 探针（60/60 断言） | 50 份合成 kit 经 `parse_file`：49 份识别分类章节、仅 `resume-007-edge-short.docx` 单 fallback（126 字无标题短简历，合法）；`resume-009-strong.pdf` 切出 7 节（basic_info/education/work_experience/project_experience/skills/open_source/self_evaluation）；50/50 覆盖连续、原文/脱敏双视图等长、切片逐字可逆；golden 36 份仅 19B 空样本 `res-jd-ai-agent-12.md` 全 fallback | 通过 |
| 边界负例（P2-2/3/4 关闭） | `app/services/resume_sections.py`、`app/core/config.py` | 探针正/负例 | BOM 首标题识别且偏移不移动；` ```python ` info string 不提前闭合、4 反引号围栏不被 3 闭合、围栏内标题不切；正文句（如「教育背景：本科」「具备教育背景和工作经历」）/列表/引用/4 空格缩进不误切；未知顶层键与归一化重复别名 fail-closed；`###` 留父章节 | 通过 |
| 旧 4 项缓存自愈（P2-1 关闭） | `app/core/runtime_cache.py` | 真实 Redis DB13 + L3 spy | 旧 4 项 L2 缺 `rubric:resume_taxonomy` → 删除 `bundle:scene1` → 回源 L3 重建 5 项（`source=sqlite`）→ 下一新实例命中 L2（`source=redis`）且 L3 零增量；旧 L1 同样自愈；热路径 L1/L2 命中 L3 零增量；TTL=2905679s（≈1.12×30d） | 通过 |
| 测试诚实性与夹具自包含 | `tests/test_resume_sections.py`、`tests/test_runtime_config_wiring.py`、`tests/fixtures/*` | 逐段 diff + 干净 `git archive` | 删除 `mem.data.clear()` 改为断言 L2 旧 bundle 仍生效且 `source=redis`；无断言删除/放宽；`git archive HEAD`（无 `data/`）跑两测试文件 **27 passed, 1 warning 6.05s**；夹具 50 份含 SYNTHETIC 标记，fixture PDF 13,033B 与源字节一致 | 通过 |
| 文档与状态口径 | `README.md`、本记录 | 人工核对 + `check_docs_consistency.py` | README 更新为 S1 已签收、S2 进行中（不夸大）；check_docs PASS | 通过 |

## 三、关闭的复评发现

- **P1-1（真实上传路径全 fallback）**：关闭。纯文本标题按 taxonomy 单源识别（仅精确命中 id/label/alias、独立行 ≤64 字符、排除正文句子/列表/引用/缩进），ATX 路径保留；`resume-009` 7 节与 50 份 kit 实测见上。
- **P2-1（旧 4 项 L2 bundle 不自愈）**：关闭。`get_bundle` 对缺项的 L1/L2 缓存 bundle 识别 stale / corrupt 后删除并回源 L3 重建，不把坏快照返回给调用方。
- **P2-2（BOM 吞首标题）**：关闭。
- **P2-3（围栏 info string/长围栏误闭合）**：关闭。
- **P2-4（taxonomy 未知顶层键/归一化重复别名）**：关闭。

无新增 P0 / P1 / P2。观察（非缺陷，符合 plan-002 口径）：未知 ATX level 1/2 标题独立切为 fallback，供 S2 生成 `extra_sections`；纯文本未知行留在当前章节，均不丢字、不改原文。

## 四、未验收边界

- **S2（未开始）**：`app/skills/assets/resume-template-v1.json`、`ResumeEvidenceBundle`、`resume-extract` Skill（manifest/SKILL.md/`prompts/resume-extract.jinja2`/handler）、输入感知 MockProvider、章节内双视图回验与证据 ID 回填、`evidence_spans` 幂等落库、`step_runs` 白名单元数据——均未实现/未验收。
- **S3/S4**：`match-score@v0.2`、`repair-evidence@v0.2`、四处共享校验、golden `evidence_expectations` 人工标注 6–8 份、`resume-009` 前后对比、Mock/真实双模式时延与 token 实测——未实现/未验收。
- **环境边界**：真实 LLM 抽取与评分、真实 Redis 集群/哨兵/多 worker、8000 旧进程重启后验证——未验收。
- **文档残留**：`docs/PROJECT_PLAN.md` 中「证据 v2 已拍板 · 待实施」状态行留待 S5 统一回写（本轮仅更新 README，不扩大改动）。
- **代码边界**：未 push、未改历史、未移动旧 tag、未 kill 8000 进程；M3 基线 `8e1d3be` 未动。

## 五、决定与下一步

1. 签收 S1：`evidence-v2-s1-candidate-2`（`d0e99f3`）为 S1 代码基线；附注 tag `evidence-v2-s1-accepted` 指向本签收提交（含 review-002 与本记录）。
2. 放行 S2（唯一实现 owner：coder-2）：按 lead m05084 与 plan-002 执行；`resume-extract` 放 `match_draft` 开头、不改 16 节点冻结契约；不做 legacy、不动 settings（taxonomy 第 5 项已就位）；不新增 DB 表；`step_runs` 不落原文/quote/PII。
3. S2 候选提交后由 Lead-2 独立门禁 + evaluator-2 独立复评；S2 签收前 S3 冻结。
4. 不 push；等待用户验收 M3 与后续 S4 实测口径。
