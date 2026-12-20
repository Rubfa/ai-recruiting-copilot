# audit-p0 测试卫生候选独立复评报告（review-001）

## 0. 复评对象与边界

| 项目 | 值 |
| --- | --- |
| 候选 commit | `d6e95138c86d78ba1c16d11aba7ef599e9fbe24c`（下称 `d6e9513`） |
| 父提交 | `f659819`（S3 已签收） |
| 收口基线 | `d6e9513` + README 后续 docs commit `458b298`（当前 HEAD；仅改 `README.md:9` 顶部徽章与 `README.md:416` 陈旧措辞，未改 `## 当前状态` 与守卫） |
| 候选变更 | 5 files, +173 / -20：`.gitignore`、`tests/test_m0_contract.py`、`tests/test_m1_rag.py`、`web/e2e/helpers.ts`、`web/e2e/zz-quality.spec.ts` |
| 工作树 | clean（`git status --short` 为空）；`git diff d6e9513..458b298` 仅 `README.md` 2 行（2 insertions / 2 deletions）；未 push、未打 tag |
| 复评边界 | 单轮窄复评，只核 3 项 P0（E2E 产物隔离/fail-fast、README 真实计数与 tag 阶段词守卫、RAG 过滤非空断言）；不扩 scope（G 发现只记录不修） |
| 写入范围 | 只新增本报告 `docs/reviews/evidence-v2-audit-p0-review-001.md`；不修改业务代码/测试/配置/README/既有归档 |
| 临时物 | `data/_audit_p0_tmp/`（独立隔离副本、探针与日志）已自清；不读/改 `.env`、不联网、不碰 8000 |
| 冻结状态 | 用户 m04213 原话“好的就按照你当前的方案进行执行和验收”经 lead/lead-2 确认授权解冻后收口；未 push |

### 0.1 被替换的旧断言/旧行为（替换范围）

1. **E2E 截图默认路径**：旧 `web/e2e/helpers.ts:14` 为 `SHOT_DIR = join(REPO_ROOT, 'docs', 'assets', 'm3')`，E2E 直接往受跟踪交付目录写图；新实现默认 `SHOT_DIR=web/test-results/e2e-artifacts`，支持 `E2E_ARTIFACT_DIR` 覆盖，模块加载时若解析到 `docs/` 下立即 `throw`（`web/e2e/helpers.ts:16-37`），`.gitignore` 增补 `web/test-results/e2e-artifacts/`（`.gitignore:22,24`）；`web/e2e/zz-quality.spec.ts:378-399` 新增 3 条守卫。
2. **README 诚实性守卫**：旧 `tests/test_m0_contract.py:618-632` 用 `assert int(m.group(1)) >= 235` 的伪守门与整篇文本 `M0 候选` 检查；新 `test_readme_status_is_honest`（`tests/test_m0_contract.py:658-718`）改为 `## 当前状态` 块内 `全量 <N> passed` 必须等于 `pytest --collect-only` 实际收集数（禁止硬编码固定数字），并由 `git tag -l` 驱动 `evidence-v2-sN-accepted` / `mN-accepted|signed` 阶段词、签收链接与过期词禁止；保留 `未验收`/`未开始` 底线与可实测命令断言。
3. **RAG 过滤前置断言**：旧 `tests/test_m1_rag.py:111-114` 尾部 `for rec in load_seed_questions(): for fam in rec.tags.get("job_family") or []:` 在 `job_family` 缺失时零次迭代、空转通过；新实现在 `test_seed_bank_loads_and_validates`（`:50-59`）与 `test_search_filters_by_job_family`（`:90-104`）先显式断言每题 `tags.job_family` 非空、已规范化、覆盖 `ai-agent`/`fusion-data`，再执行有效过滤断言（`:106-132` 完整保留）。
4. **README 徽章/旧措辞**：`d6e9513` 时刻的顶栏 `M3 candidate awaiting sign-off` 与 `:416` “M0 候选已可实测”不在 `## 当前状态` 块内，由后续 docs commit `458b298` 单独对齐为 M3 accepted / M0 signed；守卫只管 `## 当前状态`，两者职责不混。

## 1. 结论

**通过（P0=0，P1=0，P2=2，均非阻塞）**；建议 lead-2 归档并签收，打 tag `audit-p0-accepted`，进入 evidence-audit 摘出同步候选。

- **P0-1 通过**：E2E 默认产物落未跟踪 `web/test-results/e2e-artifacts`，独立复跑 **10 passed (1.4m)**；`docs/assets/m3` 23 张交付截图零 diff；`E2E_ARTIFACT_DIR=docs/assets/m3 npx playwright test --list` 在模块加载即 **EXIT=1**，不改 `docs/`。
- **P0-2 通过**：`test_readme_status_is_honest` 动态取实际收集数（当前独立收集 **673**），负向注入 `全量 999 passed` 失败、状态块插入过期阶段词 `S3 候选` 失败；tag 驱动阶段词与未验收/未开始底线保留；无硬编码 673 假守门。
- **P0-3 通过**：`test_m0_contract.py + test_m1_rag.py` 独立定向 **26 passed in 6.91s**；内存注入缺 `job_family` 的种子记录后，两个断言入口均真实失败；原有效过滤断言未删除/未放宽。
- 范围严格：候选恰 5 文件 +173/-20；`458b298` 仅 `README.md:9,416` 2 行；无业务代码/配置/前端/`.env` 改动。

## 2. P0-1 · E2E 产物隔离与 fail-fast

| 核对点 | 证据 | 结论 |
| --- | --- | --- |
| 默认路径与覆盖 | `web/e2e/helpers.ts:24-27`：默认 `join(WEB_ROOT,'test-results','e2e-artifacts')`；`E2E_ARTIFACT_DIR` 相对仓库根解析；`shot()` 只写 `SHOT_DIR`（`:51-64`） | 通过 |
| fail-fast 红线 | `web/e2e/helpers.ts:16,29-37`：`isInsideDir(resolve(REPO_ROOT,'docs'), SHOT_DIR)` 为真时模块加载即 `throw`；命令 `E2E_ARTIFACT_DIR=docs/assets/m3 npx playwright test --list` 实测 **EXIT=1**，报错 `E2E 截图目录不得指向受跟踪的 docs/ 目录：D:\\PythonProject\\AI_ meeting\\docs\\assets\\m3`；`git status --porcelain -- docs/assets/m3` 输出为空（临时日志 `data/_audit_p0_tmp/failfast.out`，已清理） | 通过 |
| E2E 3 守卫 | `web/e2e/zz-quality.spec.ts:378-399`：① `SHOT_DIR` 不在 `docs/` 下；② 仓库内路径必须被 `git check-ignore` 忽略；③ `git status --porcelain -- docs/assets/m3` 必须为空 | 通过 |
| 独立 E2E 复跑 | `.venv` 环境实跑 Playwright（默认产物目录）**10 passed (1.4m)**；共 23 张产物落 `web/test-results/e2e-artifacts`（临时日志 `data/_audit_p0_tmp/e2e.out`，已清理） | 通过 |
| 交付截图未污染 | `docs/assets/m3` 仍有 23 个 PNG；`git status --porcelain -- docs/assets/m3` 为空；`git status --short` 空 | 通过 |
| `.gitignore` | `.gitignore:22,24` 含 `web/test-results/` 与 `web/test-results/e2e-artifacts/` | 通过 |

说明：独立 E2E 运行发生在 `d6e9513` 基线上；后续 `458b298` 仅改 README `:9/:416`，不影响 `web/e2e` 与 `docs/assets/m3`。

## 3. P0-2 · README 真实计数 + tag 阶段词守卫

| 核对点 | 证据 | 结论 |
| --- | --- | --- |
| 真实收集数 | 独立执行 `.venv/Scripts/python.exe -m pytest -o addopts="" --collect-only -q -p no:cacheprovider` → `673 tests collected in 1.25s`；`tests/test_m0_contract.py:632-646` 每次调用 `sys.executable -m pytest ... --collect-only -q` 取汇总行 | 通过 |
| 计数一致性断言 | `tests/test_m0_contract.py:649-672`：只截取 `## 当前状态` 块到下一个 `---`/`## `；正则要求至少一条 `全量 <N> passed`；任何与 `actual_count` 不一致的计数均 `assert not stale_counts` 失败；不再硬编码固定测试数 | 通过 |
| 负向注入 1（计数） | 隔离副本把 `README` `全量 673 passed` 改为 `全量 999 passed` 后运行 `test_readme_status_is_honest` → **1 failed**：`AssertionError: README 当前状态的全量测试计数已陈旧：README=[999]，pytest --collect-only 实际收集 673 条`（`tests/test_m0_contract.py:669-672`） | 通过 |
| 负向注入 2（阶段词） | 状态块插入过期词 `S3 候选` 后运行该用例 → **1 failed**：`README 当前状态块仍含过期阶段词 'S3 候选'（evidence-v2-s3-accepted 已签收）`（`tests/test_m0_contract.py:685-687`） | 通过 |
| tag 驱动阶段词 | `tests/test_m0_contract.py:618-629` 调 `git tag -l`；`:675-703` 对每个 `evidence-v2-sN-accepted` 要求 README 引用标签 + `signoff-001.md`、禁止“候选/进行中/待启动/待签收/尚未签收/未签收/待验收/未开始”；对每个 `mN-accepted|signed` 同理 | 通过 |
| 诚实性底线保留 | `tests/test_m0_contract.py:711-718` 仍断言 `未验收`、`未开始` 在状态块内，禁止 `M0 已验收通过`/`已全部验收`，保留两条可实测命令 | 通过 |
| 独立定向 | `pytest tests/test_m0_contract.py tests/test_m1_rag.py -q -o addopts=""` → **26 passed in 6.91s** | 通过 |
| 守卫不依赖 CI 业务变量 | 只依赖 `git` 可执行文件、`.git` 与本地 tags、`sys.executable`、`README.md`；未读取 CI/业务环境变量；但需 `.git` 与 tags（见 P2-1） | 通过（附边界） |

## 4. P0-3 · RAG 过滤非空前置断言

| 核对点 | 证据 | 结论 |
| --- | --- | --- |
| 种子题完整性 | `tests/test_m1_rag.py:50-59` 对每题断言 `rec.tags.get("job_family")` 为非空 list、每项为已 `normalize_job_family` 的字符串 | 通过 |
| 过滤前置（两个族） | `tests/test_m1_rag.py:88-104` 先累计全部种子题岗位族，断言 `{"ai-agent","fusion-data"} <= seed_families` 且 `checked_families > 0` | 通过 |
| 有效过滤断言保留 | `tests/test_m1_rag.py:106-132` 保留 `ai-agent` 命中结果、`ai_agent` 与 `ai-agent` 命中集合一致、`fusion-data` 与 `ai-agent` 不相交、命中项元数据族归属校验 | 通过 |
| 负向注入（缺 `job_family`） | 在隔离进程用内存 monkeypatch 把前 10 条种子记录的 `tags` 置空后调用：`test_seed_bank_loads_and_validates` → `AssertionError: 种子题 seed-s01 缺少非空 tags.job_family`；`test_search_filters_by_job_family` → 同错（临时探针 `data/_audit_p0_tmp/tmp/probe_rag.py`，已清理） | 通过 |
| 旧空转循环已删除 | `git show f659819:tests/test_m1_rag.py:111-114` 为旧尾部 `or []` 循环；新文件无该尾部空转，有效断言前移为硬前置 | 通过 |

## 5. 独立门禁与范围核对

| 检查 | 命令/证据 | 观察结果 | 判定 |
| --- | --- | --- | --- |
| 候选范围 | `git show --stat d6e9513` | 5 files changed, 173 insertions(+), 20 deletions(-)，文件名与派单一致 | 通过 |
| README 后续提交 | `git diff --unified=0 d6e9513 458b298 -- README.md` | 仅 `:9` badge 与 `:416` M0 措辞，2 行替换；`## 当前状态` 与守卫未改 | 通过 |
| 工作树 | `git status --short` | 空（clean） | 通过 |
| 定向测试 | `.venv/Scripts/python.exe -m pytest tests/test_m0_contract.py tests/test_m1_rag.py -q -o addopts=""` | **26 passed in 6.91s** | 通过 |
| 全量收集数 | `pytest -o addopts="" --collect-only -q -p no:cacheprovider` | **673 tests collected in 1.25s** | 通过 |
| 全量执行 | Lead-2 在 `d6e9513`+`458b298` 的门禁记录（`data/_lead_audit_gate`） | **673 passed 198.85s**；按 lead 要求本轮不并发重复全量；我独立确认收集数 673，未发现期间代码变化 | 交叉核对通过（非本轮独立重跑） |
| 独立 E2E | 默认目录 `npx playwright test`（`d6e9513` 基线） | **10 passed (1.4m)**；`docs/assets/m3` 零 diff | 通过 |
| fail-fast | `E2E_ARTIFACT_DIR=docs/assets/m3 npx playwright test --list` | **EXIT=1**，加载即抛错，不改 docs | 通过 |
| golden/check_docs/diff | Lead-2 门禁记录 | golden strict PASS（3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0）；check_docs PASS；`git diff --check` rc0 | 交叉核对通过（非本轮独立重跑） |
| 文档提交范围 | `git log --oneline -2` | HEAD `458b298` 仅 docs(README) 两行；父 `d6e9513` 为候选提交 | 通过 |
| 基线未破坏 | 契约/回归 | `d6e9513` 相对 `f659819` 仅上述 5 文件，无业务代码、配置、schema、Prompt、API 改动 | 通过 |

## 6. P2 / 未验收边界

- **P2-1（CI/无 `.git` 归档边界，非阻塞）**：`tests/test_m0_contract.py:618-629` 的 `_git_tags()` 依赖 `.git` 与本地 tags。在真正无 `.git` 的隔离目录中运行 `test_readme_status_is_honest` 会失败：`git tag -l 失败：fatal: not a git repository (or any of the parent directories): .git`（`assert proc.returncode == 0`，`:628`）。CI 必须 `fetch-depth: 0`（或先 `git fetch --tags`）；浅克隆无 tags 会误报，建议在签收说明/CI 配置中固化。该项设计上由 tag 驱动，不阻塞本轮 P0。
- **P2-2（既有 E2E 顺序/共享数据耦合，非阻塞，不扩修）**：`web/e2e/zz-quality.spec.ts:1-2` 明确其为质量门禁并在 `scenario-one`/`scenario-two` 之后运行、复用隔离数据；它不能脱离前置 spec 单独运行。此耦合是既有结构，本轮只加产物守卫，不扩修。
- **非阻塞观察 OBS-1（已由 `458b298` 处理）**：`d6e9513` 时 `README.md:9` 徽章仍写 `M3 candidate awaiting sign-off`、`:416` 仍写“M0 候选已可实测”；因不在 `## 当前状态` 块内，守卫不覆盖。后续 docs commit `458b298` 已单独改为 `M3 accepted · S1–S3 accepted` 与“M0 已签收”，本轮以 `458b298` 为收口基线确认。
- **非阻塞观察 OBS-2（测试卫生范围）**：缺 `job_family` 与未规范化值的失败路径已通过内存注入证明会触发断言，但未新增持久化的负例 fixture 单测（受单轮不扩 scope 约束）；后续可在测试卫生中补 1 个负例夹具。
- **未验收边界**：未在真实 CI（含浅克隆无 tags 环境）运行；未在干净无历史构建产物环境重跑 E2E；未涉真实 LLM/Redis/MinIO/Milvus/BGE/联网；未验证 macOS/Linux 路径；全量执行本轮未独立重跑（引用 Lead-2 门禁记录 + 独立收集数/定向/E2E 证据）。

## 7. 验收建议

三项 P0 均通过，P1=0，仅留 2 条非阻塞 P2 和 2 条观察；建议 lead-2 按流程归档本报告并签收，打 tag `audit-p0-accepted`，然后派发 evidence-audit 摘出同步链路候选。未经授权不 push、不改 8000。
