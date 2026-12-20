# evidence-v2-audit 测试卫生候选独立复评报告（review-001）

## 0. 复评对象与边界

| 项目 | 值 |
| --- | --- |
| 候选 commit | `bfcae2982ecd0aabd3f8e6b24987fdc0317675a5`（下称 `bfcae29`） |
| 父提交 | `0a66ad3` |
| 候选 tag | `evidence-v2-audit-hygiene-candidate-1` → `bfcae29`（旧 tag 未动） |
| 候选变更 | 2 files, +115 / -14：`tests/test_m0_contract.py`、`web/e2e/zz-quality.spec.ts` |
| 验收快照 | `data/_eval_hygiene_tmp/wt`：从 `bfcae29` 独立创建的 LF worktree（`git -c core.autocrlf=false worktree add --detach`），两个候选文件 CRLF=0 |
| 主工作树说明 | 主工作树存在 coder-3 的 evidence-audit P0 WIP（17 项），**不是本轮验收对象**；本报告全部独立门禁均在 LF 快照上执行 |
| 复评边界 | 自动化回归测试/前端 E2E 契约卫生；不涉及真实 LLM、不改 `.env`、不联网、不碰 8000；不验证 coder-3 P0 WIP |
| 写入范围 | 只新增本报告 `docs/reviews/evidence-v2-audit-hygiene-review-001.md`；不修改业务代码/测试/配置/README/既有归档 |
| 临时物 | `data/_eval_hygiene_tmp/` 与系统临时目录探针仓库已自清；未 push、未打 tag |
| 复评方式 | 单轮独立窄复评；未采信 Lead-2 的数字替代自跑证据，全量/E2E/探针均由我独立执行并读取输出 |

### 0.1 被收紧/被替换的旧行为

1. **git 标签守卫从直接 `git tag -l` 变为 fail-closed**：旧 `_git_tags()` 直接 `subprocess.run(["git","tag","-l"])`，异常、非零退出、无 tags 都只报原始 `git tag -l 失败` 或返回空集。新实现先校验 `rev-parse --is-inside-work-tree`、`rev-parse --is-shallow-repository`，再读 `tag -l` 并要求非空；不自动 fetch、不跳过校验；git 缺失、超时、非零、浅克隆、空标签全部给出可操作中文错误。
2. **拒绝空集/浅克隆侥幸通过**：浅克隆仓库本地 tags 可能不完整，旧实现会把它当真实标签集合；新实现显式抛出“检测到浅克隆仓库（shallow）…请执行 `git fetch --tags --unshallow` 或 CI 设置 `fetch-depth: 0` / `fetch-tags: true`”。
3. **E2E 空态步骤解耦与断言加强**：`zz-quality.spec.ts` 空态步骤在请求 `/final-reports` 前使用 `page.route` 返回确定性空列表，新增两条卡片计数为 0 的断言；不再依赖前序 spec 是否已经清空列表。重试恢复步骤同样路由 3 条确定性 fixture，保留原有 3 卡片断言并新增卡片内容断言。
4. **未删弱既有断言**：`test_readme_status_is_honest` 的真实计数精确比对、`git tag` 驱动的阶段词/过期词断言、`未验收`/`未开始` 底线均保留；E2E 原有 `test()` 数量仍为 10。

## 1. 结论

**通过（P0=0，P1=0，P2=2，均非阻塞）**；建议 lead-2 归档并签收，打 tag `evidence-v2-audit-hygiene-accepted`。

- **范围与诚实性通过**：候选恰 2 文件 +115/-14，`git diff --check 0a66ad3 bfcae29` rc0；无 skip/xfail，无业务代码/配置/Prompt/文档/前端产物改动；`test_m0_contract.py` 父/候选均为 14 个测试函数，唯一删除的旧 `assert proc.returncode == 0` 被更严格的 fail-closed 分支替代，非删弱。
- **`_git_tags` fail-closed 通过**：独立负向探针 **9/9 PASS**：非 git 目录、真实 shallow clone、空 tags 仓库、git 缺失、git 非零退出、git 超时全部拒绝；正常快照返回 34 个真实 tags；记录到的 git 调用只有 `rev-parse` 两次与 `tag -l`，无 fetch。
- **E2E 通过**：LF 快照内按配置顺序实跑 `npm run e2e` → **10 passed (2.3m)**，含 `zz-quality` 空态/重试恢复；追加单跑 `-g "空态"` → **1 passed (6.7s)**；`docs/assets/m3` 零 diff，工作树 `git status --short` 空。
- **独立门禁通过**：`compileall` rc0；collect **674**；全量 **674 passed, 1 warning in 234.14s**；`-m m0_contract` **322 passed / 352 deselected in 66.40s**；`tests/test_m0_contract.py` **14 passed in 5.04s**；README 守卫定向 **1 passed in 4.84s**；`npm run build` rc0。

## 2. 范围、断言与测试诚实性

| 核对点 | 证据 | 结论 |
| --- | --- | --- |
| 候选范围 | `git show --numstat bfcae29`：`tests/test_m0_contract.py` +54/-11、`web/e2e/zz-quality.spec.ts` +61/-3；合计 2 files, 115 insertions(+), 14 deletions(-) | 通过 |
| 无越界改动 | 候选 diff 无 `app/`、`config/`、`prompts/`、`web/src/`、README、`.env`、settings；不改数据库/图节点/边 | 通过 |
| 基线与 tag | `git rev-parse HEAD` 与 tag `evidence-v2-audit-hygiene-candidate-1^{commit}` 均为 `bfcae29`；旧 tag 未动 | 通过 |
| 无删弱/跳过 | `git diff 0a66ad3 bfcae29`：无 `pytest.skip`/`xfail`；`test_m0_contract.py` 父/候选均 14 个测试函数；唯一删除的旧 assert 被 `run_git` 多重 fail-closed 校验替代 | 通过 |
| E2E 用例数 | 候选与父提交 `test(` 数均为 10；`zz-quality.spec.ts` 5 个 test；全量实跑 10 passed | 通过 |
| 工作树/交付目录 | 快照 `git status --short` 空；`git status --porcelain -- docs/assets/m3` 空；`docs/assets/m3` 24 个受跟踪文件保持不变 | 通过 |
| diff 格式 | `git diff --check 0a66ad3 bfcae29` rc0 | 通过 |

说明：主工作树存在独立 WIP（18 项修改 + 3 项未跟踪），与本候选范围不重叠；本轮没有以主工作树作为验收基线。

## 3. `_git_tags` fail-closed 与 README 守卫

| 核对点 | 证据 | 结论 |
| --- | --- | --- |
| 实现位置与调用 | `tests/test_m0_contract.py`：`run_git(*args)`（`subprocess.run(["git",*args], cwd=repo, capture_output=True, text=True, utf-8, errors="replace", timeout=30)`）；`_git_tags(cwd=None)` 依次调用 `rev-parse --is-inside-work-tree`、`rev-parse --is-shallow-repository`、`tag -l` | 通过 |
| 非 git 目录 | 探针在临时 `nongit` 目录（设 `GIT_CEILING_DIRECTORIES` 防止向上发现主仓库）运行 → `_git_tags` 抛 `git 命令失败（exit=128）：git rev-parse --is-inside-work-tree（cwd=...）` | 通过 |
| 浅克隆 | 真实 `git clone --depth 1 --no-local` 仓库（`rev-parse --is-shallow-repository` 实测 `true`）→ 抛 `检测到浅克隆仓库（shallow）…请执行 git fetch --tags --unshallow，或在 CI 的 actions/checkout 中设置 fetch-depth: 0 与 fetch-tags: true；守卫不会自动 fetch，也不会跳过校验。` | 通过 |
| 空标签仓库 | `git init` 后无 tags → 抛 `本地 git 标签集合为空…`，不返回空集合放行 | 通过 |
| git 缺失/非零/超时 | 清空 `PATH` → `未找到 git 可执行文件…`；monkeypatch 非零 exit=2 → `git 命令失败（exit=2）…`；`subprocess.TimeoutExpired` → `git 命令超时（30s）…` | 通过 |
| 不自动 fetch | 探针包装 `subprocess.run` 记录到 3 次调用：`rev-parse --is-inside-work-tree`、`rev-parse --is-shallow-repository`、`tag -l`；无 fetch/pull | 通过 |
| 正常仓库 | 快照所在主仓库返回 34 个真实 tags（含 `evidence-v2-s3-accepted`、`audit-p0-accepted` 等） | 通过 |
| README 守卫 | `tests/test_m0_contract.py::test_readme_status_is_honest` 在快照定向 **1 passed in 4.84s**；全量 m0 中同用例通过；真实收集数 674 与 README 当前状态块一致 | 通过 |
| 负向探针总结果 | `data/_eval_hygiene_tmp/probe_git_tags.py` → **SUMMARY 9/9 passed; failed=[]**；日志 `probe_git_tags.out` | 通过 |

说明：`_git_tags` 的 fail-closed 行为是**有意的运行依赖**（见 P2-2）；它把此前 `.git`/tags 缺失时的原始错误与空集侥幸通过变成了显式拒绝，但 CI/分发流程仍必须提供完整 git 历史或 tags。

## 4. `zz-quality` 空态/重试夹具与 E2E

| 核对点 | 证据 | 结论 |
| --- | --- | --- |
| 空态步骤隔离 | `web/e2e/zz-quality.spec.ts` 空态步骤先 `page.route` 拦截 `/final-reports` 返回空 items，再断言 `final-reports-list` 计数 0、`final-report-card-*` 计数 0；不依赖前序场景数据 | 通过 |
| 重试恢复夹具 | 同一用例第二段用 route 返回 3 条确定性 fixture（`e2e-report-01` completed/推荐/8.2、`e2e-report-02` awaiting_hr/强烈推荐/9.1、`e2e-report-03` in_progress 报告未生成）；保留列表可见 + 3 卡片断言，新增 card-01 可见、card-03 含“报告未生成” | 通过 |
| 原断言保留 | 3 卡片数量断言仍为 `toHaveCount(3)`；重试后列表断言保留；无删除拦截或放宽 | 通过 |
| 全量顺序 E2E | `cd web && npm run e2e`（隔离后端 Mock 模式、独立临时数据目录）→ **10 passed (2.3m)**，含 `scenario-one`（2）、`scenario-two`（3）、`zz-quality`（5） | 通过 |
| 空态单独运行 | `npx playwright test zz-quality.spec.ts -g "空态"` → **1 passed (6.7s)** | 通过 |
| 产物隔离 | E2E 后快照 `git status --short` 空、`git status --porcelain -- docs/assets/m3` 空；截图/运行产物落未跟踪 `web/test-results` 与 `.e2e-run-*` | 通过 |
| 首次启动排障 | 快照缺 `.venv` 时 `web/e2e/server.mjs` 报 `spawn ...\wt\.venv\Scripts\python.exe ENOENT`；建 `wt/.venv` junction 指向主树 `.venv` 后全量通过。属隔离快照环境准备问题，非候选缺陷 | 非阻塞观察 |

## 5. 独立门禁

| 检查 | 命令/证据 | 观察结果 | 判定 |
| --- | --- | --- | --- |
| 编译 | `.venv/Scripts/python.exe -m compileall -q app tests` | rc0 | 通过 |
| 收集 | `.venv/Scripts/python.exe -m pytest -o addopts="" --collect-only -q -p no:cacheprovider` | **674 tests collected**（rc0） | 通过 |
| 全量 | 同上 `-q` 全量运行 | **674 passed, 1 warning in 234.14s** | 通过 |
| m0 契约模块 | `-m m0_contract` | **322 passed, 352 deselected in 66.40s** | 通过 |
| 定向 m0 文件 | `pytest tests/test_m0_contract.py` | **14 passed in 5.04s** | 通过 |
| README 守卫 | `pytest tests/test_m0_contract.py::test_readme_status_is_honest` | **1 passed in 4.84s** | 通过 |
| 前端构建 | `cd web && npm run build` | rc0（vue-tsc + vite） | 通过 |
| E2E 全量 | `cd web && npm run e2e` | **10 passed (2.3m)** | 通过 |
| E2E 空态单独 | `npx playwright test zz-quality.spec.ts -g "空态"` | **1 passed (6.7s)** | 通过 |
| 负向探针 | `probe_git_tags.py` | **9/9 PASS** | 通过 |
| 交付目录 | `git status --porcelain -- docs/assets/m3` | 空 | 通过 |
| diff 检查 | `git diff --check 0a66ad3 bfcae29` | rc0 | 通过 |

环境/隔离说明：快照从候选独立创建，不复制主工作树 WIP；`web/node_modules` 与 `.venv` 以 junction 指向主树依赖；E2E 的 `web/e2e/server.mjs` 明确设置 `LLM_MODE=mock`、隔离 SQLite、本地对象存储 fallback；因此 E2E 只是**自动化 Mock 契约/回归验收**，不是真实 LLM 端到端验收。Python 在 DSH 子进程内无法于系统 temp 建目录，真实 shallow clone 由 bash 预建后供探针只读使用，属复评环境问题。

## 6. P2 / 未验收边界

- **P2-1（既有 E2E 顺序/共享数据耦合，非阻塞，不扩修）**：`zz-quality.spec.ts` 整文件单独运行仍依赖 `scenario-one`/`scenario-two` 预置运行与数据（例如 `app-m3-e2e-01` 题单链路）；此前单跑记录在 `zz-quality.spec.ts:401` 报 `场景一应已生成 app-m3-e2e-01 的锁版题单运行`，单跑整文件会失败。`web/playwright.config.ts` 已明确顺序约束；本轮只新增空态单测隔离并加强断言，不改变整文件顺序依赖。本轮实证范围：全量顺序 10 passed、空态单测 1 passed；**整文件脱离前序 spec 独立通过未验收**。
- **P2-2（CI/tag 运行边界，按设计 fail-closed，非阻塞）**：`_git_tags` 依赖 `.git`、非浅克隆与本地 tags；在无 `.git` 的归档、浅克隆或无 tags 的 CI checkout 中守卫会明确失败而非放行。发布/CI 必须使用 `fetch-depth: 0` 与 `fetch-tags: true`（或先 `git fetch --tags --unshallow`）。本轮正常快照 tags=34，守卫通过；**无 git/浅克隆 CI 环境下的通过未验收（预期为明确拒绝）**。
- **未验收边界**：真实 LLM/真实 `.env` 服务端到端、真实简历个人复测、浏览器手工复测、coder-3 evidence-audit P0 WIP、`golden`/`check_docs` 未在本轮独立重跑（候选不触及这些资产，由 Lead 全量门禁另行覆盖）；本轮全部通过项仅证明自动化 Mock 契约/回归与前端 E2E 卫生。

## 7. 证据附件与清理

- 日志：`data/_eval_hygiene_tmp/logs/`（compile、collect、full、m0、m0-file、readme-guard、build、e2e_full、e2e_zz_empty_standalone、probe_git_tags）；独立 LF 快照 `wt/` 与探针 `probe_git_tags.py/out`。
- 复评完成后已清理 `data/_eval_hygiene_tmp/`（含 `.venv`/`node_modules` junction 只移除链接本身、E2E 临时目录与 worktree）及系统 temp 的 `hygiene_probe_diag`；未删除任何主树依赖或业务文件。
- 本报告为唯一新增文件；未提交、未 push、未打 tag。
