# audit-p0 测试卫生签收记录（signoff-001）

## 1. 签收对象与标签

| 项 | 值 |
| --- | --- |
| 候选 commit | `d6e9513`（父 `f659819`；5 files +173/-20） |
| README 收口 commit | `458b298`（父 `d6e9513`；仅改 `README.md:9` 与 `:416` 两行） |
| 收口基线 | `458b298`（当前 HEAD，工作树 clean） |
| 独立复评报告 | [evidence-v2-audit-p0-review-001.md](evidence-v2-audit-p0-review-001.md)（通过：P0=0 / P1=0 / P2=2 非阻塞） |
| 签收 tag | `audit-p0-accepted`（附注标签，指向本签收记录提交） |
| 决策 | **通过并签收**；下一步派 `evidence-audit` 摘出同步链路候选；不 push、不触碰 8000 |

## 2. 候选交付范围

- **E2E 产物隔离与 fail-fast**：`web/e2e/helpers.ts` 默认截图目录改为未跟踪的 `web/test-results/e2e-artifacts`，支持 `E2E_ARTIFACT_DIR` 覆盖；模块加载时若解析到 `docs/` 下立即抛错。`.gitignore` 增补忽略目录；`web/e2e/zz-quality.spec.ts` 新增 3 条守卫（不落 `docs/`、仓库内路径必须被 git ignore、`docs/assets/m3` 工作树零脏）。
- **README 诚实性守卫**：`tests/test_m0_contract.py::test_readme_status_is_honest` 以 `pytest --collect-only` 真实收集数驱动 `## 当前状态` 块内 `全量 <N> passed` 断言（当前 673），删除原 `>=235` 假守卫；阶段词与签收链接由本地 git tags 驱动，禁止过期阶段词，保留 `未验收`/`未开始` 底线。
- **RAG 过滤非空前置**：`tests/test_m1_rag.py` 先断言每题 `tags.job_family` 为非空规范化列表且覆盖 `ai-agent`/`fusion-data`，再执行过滤断言；删除原可能零次迭代的空转尾部循环，保留既有有效过滤断言。
- **README 收口**：`458b298` 仅将顶部徽章与 `M0 候选` 旧措辞对齐为已签收状态，未改 `## 当前状态` 与守卫。
- 范围严格：无业务代码、配置、schema、Prompt、API、前端业务代码、`.env`、旧签收资产改动。

## 3. 证据矩阵

| 验收项 | 规则来源 | 验证方式与证据 | 观察结果 | 结论 |
| --- | --- | --- | --- | --- |
| E2E 默认产物隔离 | 候选 `web/e2e/helpers.ts` + 复评报告 §2 | evaluator-2 独立实跑 Playwright（`d6e9513` 基线） | **10 passed (1.4m)**；23 张产物落 `web/test-results/e2e-artifacts`；`docs/assets/m3` 零 diff | 通过 |
| E2E 指向 docs 的 fail-fast | 候选 `helpers.ts:16,29-37` + 复评报告 §2 | `E2E_ARTIFACT_DIR=docs/assets/m3 npx playwright test --list` | **EXIT=1**，模块加载即抛错，不改 `docs/` | 通过 |
| README 真实计数守卫 | 候选 `tests/test_m0_contract.py:618-718` + 复评报告 §3 | 独立 `--collect-only`；负向把 `全量 673 passed` 注入为 `999` 后运行守卫 | 独立收集 **673**；负向注入 **1 failed**（计数陈旧断言）；无硬编码 673 | 通过 |
| README 阶段词/tag 守卫 | 候选 `tests/test_m0_contract.py:618-718` + 复评报告 §3 | 状态块注入过期阶段词 `S3 候选` 后运行守卫 | **1 failed**（过期阶段词）；已签收标签/签收链接与 `未验收`/`未开始` 底线保留 | 通过 |
| RAG 过滤非空前置 | 候选 `tests/test_m1_rag.py:50-132` + 复评报告 §4 | Lead-2 门禁定向 77 passed（含 `test_fresh_eval_fixes.py`）；evaluator-2 独立定向 `test_m0_contract.py + test_m1_rag.py` 与内存注入缺 `job_family` 探针 | Lead-2 定向 **77 passed 13.78s**；evaluator 定向 **26 passed 6.91s**；注入后两用例均报 `种子题 seed-s01 缺少非空 tags.job_family` | 通过 |
| 全量回归 | Lead-2 独立门禁（`data/_lead_audit_gate`，`d6e9513` + README `458b298`） | `pytest -o addopts="" -q`（主门禁） | **673 passed, 1 warning 198.85s**（fitz 既有 FutureWarning）；按 lead 要求本轮不并发重复全量 | 通过（主门禁记录；复评交叉核对未独立重跑） |
| golden / check_docs / 卫生 | Lead-2 门禁 | `validate_golden.py --strict`、`check_docs_consistency.py`、`compileall`、`git diff --check`、`docs/assets/m3` 零 diff | golden strict PASS（3 JD/36 resumes/categories 11/11/injections=2/pii_hits=0/errors=0）；check_docs PASS；compileall rc0；diff rc0；`docs/assets/m3` 零 diff；worktree clean | 通过 |
| 复评独立核对 | `docs/reviews/evidence-v2-audit-p0-review-001.md` | evaluator-2 只读复评（基线 `d6e9513` + `458b298`） | 结论通过 P0=0/P1=0/P2=2；`docs/assets/m3` 23 张交付截图零 diff；未改业务/测试/配置/README；临时物已清 | 通过 |

> 说明：Lead-2 未亲自重跑 E2E；E2E 10 passed / fail-fast / 负向注入均由 evaluator-2 独立复评执行。全量执行采用 Lead-2 主门禁记录（`d6e9513` + `458b298`），evaluator-2 独立确认收集数 673 与定向测试，未并发热跑全量。

## 4. P2（非阻塞，保留边界）

- **P2-1（CI/无 `.git` 归档边界）**：`_git_tags()` 依赖本地 `.git` 与 tags；真正无 `.git` 的隔离目录会 `git tag -l` 失败。CI 需 `fetch-depth: 0` 或先 `git fetch --tags`。非阻塞，留待后续测试卫生/CI 配置固化。
- **P2-2（既有 E2E 顺序耦合）**：`web/e2e/zz-quality.spec.ts` 沿用既有前置 scenario spec 顺序与共享数据耦合，不能脱离前置 spec 单独运行；本轮只新增产物守卫，不扩修。
- **OBS-1**：`README.md:9`/`:416` 旧措辞已由 `458b298` 单独处理。
- **OBS-2**：缺 `job_family` 负例以内存注入证明会失败，未新增持久化负例 fixture；后续测试卫生可补 1 个夹具单例。

## 5. 未验收边界

- 未在真实 CI（含浅克隆无 tags 环境）运行；未在无历史构建产物的干净环境重跑 E2E；未验证 macOS/Linux 路径。
- 全量执行本轮未由 evaluator-2 独立重跑（Lead-2 主门禁记录 + 独立收集数/定向/E2E）；evaluator 的独立证据为 targeted 26、collect 673、E2E 10、负向注入。
- 未涉及真实 LLM / Redis / MinIO / Milvus / BGE / 联网；未启用测试/评分资产以外的权限；未触碰 8000；未 push。

## 6. 后续

1. 归档并签收 `audit-p0`；`audit-p0-accepted` 标签落地（旧标签与 M3 基线 `8e1d3be`、S1–S3 签收标签均不动）。
2. 立即正式派 coder-2 开工 `evidence-audit` 摘出同步链路候选（口径：从 `match_draft` 默认同步链路移除 `evidence-audit` 调用及仅该同步路径使用的合并/死参数/中间变量；保留 manifest/SKILL/prompt/handler/阈值/独立单测；新增测试证明默认 `match_draft` 不调用 `evidence-audit` 且 `validate_dimension_evidence` 仍为唯一裁判、报告/`step_runs`/去重/降级行为按契约；同步 README 计数与架构说明；不改图/配置/人设/prompt 口径/.env）。
3. audit-fixer 另起小候选协同测试卫生残留（README 守卫 CI `fetch-depth: 0` 说明、E2E 顺序依赖评估）；写域与 coder-2 不重叠，禁止同基线并发门禁。
4. 后续按 lead 方案依次推进职责统一、PR-1..4 与 `.gitattributes`、S4；每个候选独立 commit / tag / 复评，不 push、不触碰 8000。
