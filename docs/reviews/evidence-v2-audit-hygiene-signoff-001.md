# 测试卫生候选-1 签收记录（evidence-v2-audit-hygiene）

- 日期：2026-12-21
- 签收人：Lead-2
- 代码基线：`bfcae29`（父 `0a66ad3`，2 files +115/-14）
- 候选附注标签：`evidence-v2-audit-hygiene-candidate-1` → `bfcae29`
- 独立复评：[evidence-v2-audit-hygiene-review-001.md](evidence-v2-audit-hygiene-review-001.md)（通过；P0=0 / P1=0 / P2=2 非阻塞），归档提交 `fd02492`

## 一、交付范围

| 文件 | 变更 |
| --- | --- |
| `tests/test_m0_contract.py` | README 阶段词校验的 git tags 取数改为 fail-closed：无 `.git`、浅克隆、无 tags、git 缺失/超时/非零退出均显式失败，不静默返回空集合、不自动 fetch |
| `web/e2e/zz-quality.spec.ts` | 空态用例增加“空列表不渲染卡片”断言；重试场景改用确定性 3 场 fixture，保留列表、3 张卡片与卡片内容断言 |

未改 `web/e2e/helpers.ts`；未改业务代码、Prompt、配置与既有签收录入资产。

## 二、独立门禁矩阵

| 检查 | Lead-2 独立结果 | evaluator-2 独立结果 |
| --- | --- | --- |
| compileall | rc0 | rc0 |
| collect-only | 674 | 674 |
| 全量 pytest | 674 passed, 1 warning（206.19s） | 674 passed（234.14s） |
| `-m m0_contract` | 322 passed / 352 deselected | 322 passed / 352 deselected |
| `tests/test_m0_contract.py` | 14 passed | 14 passed |
| README 状态守卫 | 1 passed | 1 passed |
| 前端 build | rc0 | rc0 |
| 全量顺序 E2E | 10 passed（1.8m） | 10 passed（2.3m） |
| `zz-quality` 空态单用例 | 1 passed | 1 passed |
| `docs/assets/m3` | 零 diff | 零 diff |
| `git diff --check 0a66ad3 bfcae29` | rc0 | rc0 |
| 负向探针 | — | 9/9 PASS（非 git、真实浅克隆、空 tags、git 缺失、非零、超时均拒绝；正常仓库 34 tags；无自动 fetch） |

证据方式：Lead-2 使用 `core.autocrlf=false` 的独立 LF worktree 运行门禁（默认 autocrlf 工作区因既有 `PERSONA_TAMPERED`/CRLF 基线不算候选失败）；evaluator-2 在独立 LF 快照复跑，临时物均已清理。

## 三、非阻塞 P2（如实记录）

1. **`web/e2e/zz-quality.spec.ts` 整文件单跑仍失败**：既有顺序/共享数据耦合（主路由、可访问性、响应式依赖 scenario 数据），独立复评判定非本候选引入、非阻塞。当前验收口径为全量顺序 E2E（10 passed）；整文件单跑保持“未验收/既有问题”。
2. **无 `.git` / 浅克隆 / 无 tags 时 `_git_tags` 按设计 fail-closed**：CI 环境必须 `fetch-depth: 0` 且 `fetch-tags: true`；不自动 fetch、不静默返回空集合。真实 CI 流水线尚未在本机验收。

## 四、未验收边界

- 真实 CI 流水线运行未验收；本机仅验证命令与负向探针。
- 本文档撰写时（2026-12-21）主工作树含有 coder-3 的 P0 schema 修复 WIP（未提交）；正式落盘签收提交在新 HEAD `c6b63e7` 之上仅纳入指定 docs/README 文件，不包含 P0 代码（P0 另行独立复评）。
- `zz-quality` 整文件单跑顺序依赖仍存在（P2-1）。

## 五、后续待修 P2 backlog（来自用户题单详情页反馈，不混入当前 P0）

- **现象**：用户截图题单详情页中，技术题卡下方的“必答题”显示为“985 院校本科及以上学历…”，与题目考察点无关。
- **当前含义**：该字段为 `q.must_have_refs`，即 JD 必答项覆盖标签（`web/src/views/QuestionSetDetailView.vue:800-808` 显示为“必答项”），不是题目考察点/评分点。
- **根因**：`question-gen` 要求题目覆盖全部 `job.must_have`（`prompts/question-gen.jinja2` 字段 4/5），`compute_coverage` / `app/domain/validators.py:218-226` 只校验覆盖集合、不校验语义相关，导致学历硬门槛被挂到技术题；Mock `app/providers/mock_engine.py` 按取模机械分配也复现同一问题。
- **设计判断**：学历属于 `hard_filter` 确定性硬门槛，不应进入“面试题覆盖”池。
- **建议方案（待排期）**：题单覆盖池排除 non-interviewable must-have，或独立为“资格核验项”并由 hard_filter 承担；同时把 UI 标签明确为“覆盖的 JD 必答项”并说明其含义。排期在 P0 schema 候选封标复评之后，不阻塞当前候选。

## 五之二、后续待修 P1 backlog（来自用户场景二终评报告反馈，不混入当前 P0）

- **现象**：用户实跑场景二 `iv-cd1bd6e88f` 终评报告（3 轮、2/11 维有证据）仍显示“强烈推荐 / 均分 8.0”，用户质疑评分体系。
- **只读核对证据**：`early_end=true`、`ending=true`、`action_history=["follow_up","probe_evidence","end_interview"]`、`total_turns_max=12`、`questions=10`、`turn_no=3`；维度仅 d01=8.0、d02=8.0，d03–d11 为 `null`；`question_scores` 6 条仅覆盖 d01/d02。
- **根因**：`app/engine/interview_graph.py:1240-1257` 的均分只对 numeric dimensions 求均值（2 维 8.0），未将未考察维度/early_end/覆盖度纳入推荐门控，8.0 直接落到“强烈推荐”。
- **修复方向（待排期，建议评分体系 P1，先于 S4 校准）**：未完成 / early_end / 覆盖不足时 recommendation 只能是“待定（证据不足）”或“未充分考察”，不得输出“推荐/强烈推荐”；展示口径改为“已考察维度均分 8.0（2/11，覆盖 18%）+ 置信度”，不称全量均分；强推荐需满足核心/全维度覆盖、无高危且阈值经校准；补充单测。另：若用户未主动点提前结束，`end_interview` 提前结束路径本身需专项排查。

## 五之三、P0 候选 c6b63e7 独立门禁 P2 与后续待办 backlog（不阻塞 hygiene 签收）

- **P2-1（tester 门禁，纵深防御）**：`app/engine/step_recorder.py` 的 `_summarize_result()` 对 `error` 使用 `_redact_short`，主要脱敏密钥类内容，未做通用 PII 归一；当前 `resume-extract` 错误路径已验证只输出固定提示/`loc+reason`，无原文/quote/PII 泄漏。后续可统一接入 `error_summary`/PII 掩码，当前不阻塞。
- **P2-2（tester 门禁，边界语义）**：可选 `list[str]` 字段中数组元素为空串（如 `[""]`、`["", "done"]`）原样保留、不自动过滤；标量空串/纯空白归一为 `[]` 已符合裁决。是否过滤空元素留待后续明确口径。
- **真实简历停在 `needs_manual_education`**：用户真实简历在真实 `.env` 隔离复测中 `extract-profile` 的 `degree_level=unknown`、`unverified_fields=degree_level/skills`，状态停在 `needs_manual_education`，未进入 `match_draft`；属既有抽取/回验链路现象（文件名与内容含 PII，不记录、不提交），P0 封标后由独立只读复核定位，不混入当前候选。
- **性能 v2 待办（用户反馈真实模式慢）**：只读 `step_runs` 实测最新完整筛选 121.0s（extract 5.8 / resume-extract 36.9 / match-score 17.4 / blue-team 14.6 / question-gen 48.2），HR 通过→题单 48.2s，面试单轮均值约 15.6s（analyze 7.5 / plan 1.2 / compose 2.4 / evaluate 4.5）；瓶颈为 LLM 串行 + HTTP 同步等待 + 前端无阶段进度，非 DB（0.9–22ms）。后续按 Phase 1 后台任务/持久化进度/幂等/HR 决策即返/题单后台生成/蓝军初评与终评区分，Phase 2 并行抽取、流式进度/评估优化、prompt/token 精简、缓存/超时/队列；验收用 6–8 份真实/脱敏简历 × 2 轮真实调用测 p50/p95，Mock 仅做契约测试。估时（Phase 1 1–1.5 天、完整 3–5 工作日）为待评估目标、未验收；不混入当前 P0。
- **P1-F 终评推荐门控**：详见“五之二”，P0 后单开候选，先于 S4 校准。

## 六、签收决定

**通过并签收测试卫生候选-1**（代码基线 `bfcae29`）。接受两条 P2 为非阻塞既有/设计边界，不宣称真实 CI 或整文件单跑已验收。附注标签 `evidence-v2-audit-hygiene-accepted` 指向本签收文档提交。
