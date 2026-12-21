# 签收记录-002：evidence-v2 真实模式学历 `MA` 契约修订（候选-10）

- 签收日期：2026-12-21（Asia/Shanghai）
- 签收范围：**仅自动化契约/回归范围**。真实 `.env` + 真实 LLM 端到端（E2E）仍未验收，不得由本轮自动化测试替代。
- 代码基线：候选-10 `b982de4`（父 `c51934a`，候选-9 为 `f4ded09`）
- 候选标签：`evidence-v2-real-schema-candidate-10` → `b982de4`
- 独立复评：`docs/reviews/evidence-v2-real-schema-review-009.md`，结论 **通过（P0=0 / P1=0 / P2=5 非阻塞）**
- 历史签收：候选-5 `a3e031b` → 标签 `evidence-v2-real-schema-accepted` → 签收提交 `b9b7d4e`（`docs/reviews/evidence-v2-real-schema-signoff-001.md`，历史基线保留，不作为候选-10 的验收依据）

## 1. 变更摘要

候选-10 关闭 review-008 对候选-9 的全部阻断项：

1. 删除 `app/skills/scenario1.py` 的 `_US_STATE_MA_END_PERIOD_RE` 与 `_degree_quote_matches` 中“引文末尾 `MA.` 自动判硕士”分支；`MA.`、`the MA.`、`Boston MA.`、`Bachelor of Science MA.` 等按 `decision-001` 修订统一 fail-closed 转人工，其中 `Bachelor of Science MA.` / `Bachelor of Science, MA.` 仅保留本科命中。
2. `docs/reviews/evidence-v2-real-schema-degree-contract-decision-001.md` 明确 `BA/MA Economics` 属于明确并列学位、判硕士（`BA/MA` 是既有并列学位规则的一部分），解除与验收清单的口径冲突；同步修订 `MA.` 规则与验收断言。
3. `tests/test_evidence_v2_p0.py` 将 `the MA.` 移入 fail-closed 列表，新增 `MA.` / `the MA. ` / ` MA.` / `Boston MA.` / `Boston, MA.` / `MA. Economics` 与 `Bachelor of Science MA.` / `Bachelor of Science, MA.` 本科回退、`BA/MA Economics` 硕士正例断言；无删除/弱化既有断言，无 skip/xfail。
4. `README.md` 测试计数更新为 845。冻结模板 `app/skills/assets/resume-template-v1.json` sha256 保持 `559f489624ea992e4fbf671d5949e9812ae77858819b46e1b2a9d4d9d7585b80`；未改 prompt、manifest、schema、config、UI、16 节点/23 边。

## 2. 签收证据矩阵

| 规则来源 | 文件/区域 | 验证方式 | 实测 | 结论 |
| --- | --- | --- | --- | --- |
| 候选-10 基线 | `main` / tag | `git rev-parse HEAD`、`origin/main`、tag | `b982de4`；origin 同步；tag 解引用一致 | 通过 |
| 改动范围 | `f4ded09..b982de4` | `git diff --stat`、`--name-status` | 候选 4 文件 `69+/32-` + `review-008` 归档 152 行；无禁改路径；模板 sha256 一致 | 通过 |
| 定向测试 | `tests/test_evidence_v2_p0.py` | Lead 实跑 + 独立复评实跑 | Lead 定向全过；独立复评 **159 passed in 1.45s** | 通过 |
| 全量回归 | 全仓 pytest | Lead 实跑 `-q`（exit 0）+ 独立复评 `-o addopts="" -q --tb=short` | **845 passed, 1 warning in 225.36s**；0 failed / 0 skipped（warning 为既有 `fitz` FutureWarning） | 通过 |
| 测试收集计数 | `pytest --collect-only` | 实跑 | **845 tests collected**，与 README 一致 | 通过 |
| 文档一致性 / diff 卫生 | `README.md`、`docs/reviews/*` | `scripts/check_docs_consistency.py`、`git diff --check` | PASS（6 份文档口径一致）；diff-check rc0 | 通过 |
| KILL 敏感性 | 临时副本回退 `scenario1.py` 至 `f4ded09` | 独立复评跑候选测试 | **6 failed, 153 passed**（`test_candidate10_terminal_period_ma_fails_closed` 及 5 个 fail-closed 参数） | 通过 |
| review-008 P0-1/P0-2/P1-1 | `scenario1.py`、`tests/test_evidence_v2_p0.py`、`decision-001` | 独立探针直接+profile 两级 | `Boston MA.` 直接 `F/F/F`、硕士 profile `unknown`；`Bachelor of Science MA.` / `Bachelor of Science, MA.` 直接 `T/F/F`、本科 profile `bachelor`、硕士 profile `unknown`；`BA/MA Economics` 直接 `F/T/F`、硕士 profile `master` | 通过 |
| 冻结正例/负例回归 | 候选-9 测试集 | 独立探针与定向测试 | `MA in Economics`、`MA degree`、`MA candidate`、`MA Computer Science.`、` MA Economics`、`2018, MA Economics`、`Economics (MA)`、`MA, Boston, MA` 保持硕士；`the MA from MIT`、`the MA at Harvard`、`the MA with distinction`、`the MA Economics`、`the MA Health Department`、`\tMA Economics`、`\nMA Economics` 全部 fail-closed；`Bachelor of Science, Boston, MA` 保持本科 | 通过 |

## 3. 非阻塞 P2（记录，不阻塞签收）

1. `signoff-001.md` 仍以候选-5 / `a3e031b` / 732 passed 为历史基线，属历史签收文档；当前基线以本记录与 review-009 为准。
2. 既有人物名词/地址尾/链式边界仍偏宽松：`the MA candidate from MIT`、`the MA candidate Health Department`、`MA Health`、`MA Health, Boston, MA`、`MA/MA/MA`（直接+profile 会判硕士）。属候选-9 之前既有边界，非候选-10 新引入，后续可在独立候选收紧。
3. `MA, MA, Boston, MA` 较父实现更保守（直接 `F/F/F`、硕士 profile `unknown`），属召回边界，符合 fail-closed 原则。
4. NBSP 前导：`\xa0MA in Economics` 直接匹配为硕士、profile 侧保守为 `unknown`，未形成自动放行；后续可统一口径。
5. 长句中 `the MA.`（如 `She completed the MA. Then ...`）不识别，属召回限制、非 fail-open。

## 4. 未验收边界（明确保留）

- 真实 `.env` + 真实 LLM 端到端验收（本轮未读取 `.env`、未发起真实 LLM 调用）；最小 runbook 与脱敏回填模板见 `docs/reviews/evidence-v2-real-schema-signoff-001.md` 第 6 节，M3 用户验收基线仍为 `8e1d3be`。
- 真实外部服务（Redis/MinIO/Milvus/BGE）独立验收。
- 真实浏览器/UI E2E 与前端视觉验收。
- 真实用户简历/PII 抽查、真实模型质量、时延、token 成本与评分效果。
- 完整 `hard_filter` 端到端集成与评分链路（本轮为窄复评 + 既有自动化回归）。
- S4 统计指标与 6–8 份人工标注未验收；M4/M5 暂缓。

## 5. 签收结论

候选-10 在自动化契约/回归范围内**通过并签收**。P0=0、P1=0、P2=5 非阻塞；后续新修复/功能仍按候选 commit + 独立复评流程执行，真实 `.env` E2E 在用户提供真实简历/JD 路径并授权单次真实 LLM 费用后由独立抽查者执行；不得将本签收读作“真实模式已验收”。
