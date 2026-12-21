# 独立复评报告：evidence-v2 real schema 候选-10（b982de4）

评估日期：2026-12-21（Asia/Shanghai）  
评估角色：独立复评评估者（fresh context；不采信作者自报）  
评估基线：候选-10 `b982de49957c69c6d8b7d64d2c8c9b929f9c569e`，tag `evidence-v2-real-schema-candidate-10`，父提交 `c51934a29b76d9288af88424542645215ab79f2d`  
对照候选：候选-9 `f4ded09677bbdb1e317006ac0d7d9f22409751ad`（review-008，结论：变更请求）  
评估范围：候选-10 的 4 文件修订、`review-008` 归档，以及其与 `decision-001`、README、测试的一致性

## 0. 结论

**通过（自动化范围，建议签收）。**

候选-10 已关闭 review-008 的三个阻断项：

- **P0-1 `Boston MA.`**：直接匹配与 profile 两级均 fail-closed，不再自动判硕士；
- **P0-2 `Bachelor of Science MA.`**：恢复为“仅本科”，硕士 profile 转 `unknown`，不再回归为仅硕士；
- **P1-1 `BA/MA Economics`**：Lead 已在 `decision-001` 修订中明确其属于明确并列学位并判硕士，代码/测试/契约三者一致，原验收清单冲突解除。

本轮独立复评 **P0=0、P1=0、P2=5 项非阻塞发现**；硬门槛全部通过，KILL 敏感性成立。建议仅对“自动化契约/回归范围”签收；真实 `.env` + 真实 LLM E2E、真实外部服务、浏览器 E2E 等仍为 **未验收**，不得由本轮 Mock 契约测试替代。

## 1. 基线、范围与改动诚信证据矩阵

| 规则来源 | 文件/区域 | 验证方式 | 实测 | 结论 |
| --- | --- | --- | --- | --- |
| 任务基线要求 | 仓库 HEAD / `origin/main` / tag | `git rev-parse HEAD`、`git rev-parse origin/main`、`git tag -l 'evidence-v2-real-schema-candidate-10'`、`git rev-parse HEAD^` | HEAD `b982de49957c69c6d8b7d64d2c8c9b929f9c569e`；origin/main 相同；tag 存在并解引用到同一提交；父提交 `c51934a`；`c51934a` 父提交为候选-9 `f4ded09` | 通过 |
| 允许的未跟踪文件 | 主工作树 | `git status --short`（复核前后） | 复核前仅 `?? candidate-2-plan-and-acceptance.md`；该文件未被读取、修改或删除 | 通过 |
| Ledger 声明的 diff 范围 | `f4ded09..b982de4` | `git diff --stat`、`git diff --name-status`、`git diff --numstat` | 仅 5 文件：`M README.md`（6+/6-）、`M app/skills/scenario1.py`（8+/9-）、`M docs/reviews/evidence-v2-real-schema-degree-contract-decision-001.md`（7+/6-）、`A docs/reviews/evidence-v2-real-schema-review-008.md`（152+/0-）、`M tests/test_evidence_v2_p0.py`（48+/11-）；候选修改 4 文件合计 69+/32-，与任务声明一致 | 通过 |
| 禁改范围（prompt/manifest/schema/config/UI/16 节点/23 边） | 上述 diff | `git diff --name-status` 核对路径；模板独立哈希 | diff 不含 prompts/manifests/schema/config/UI/图模型文件；16 节点/23 边无改动；`app/skills/assets/resume-template-v1.json` sha256 实测 `559f489624ea992e4fbf671d5949e9812ae77858819b46e1b2a9d4d9d7585b80`，与冻结值一致 | 通过 |
| 契约变更不得删弱断言；无 skip/xfail | `tests/test_evidence_v2_p0.py`、`app/skills/scenario1.py` | 逐行审 `git diff --unified=2`；`grep` 检查 skip/xfail；测试 docstring 引用决定文件 | `the MA.` 从显式正例迁入 fail-closed 列表；旧 `test_candidate9_terminal_period_ma_is_uppercase_only` 替换为覆盖面更强的 `test_candidate10_terminal_period_ma_fails_closed`，旧有 `MA.`/`the MA.`/`the MA. `/` MA.`/`MA. Economics`/`the ma.`/`ma.`/`Bachelor of Science, MA.` 断言未丢失；无 `pytest.mark.skip/skipif/xfail` 或 `pytest.skip/xfail`；测试 docstring 引用 `decision-001`（`:1568`、`:1584`、`:1603`） | 通过 |
| 代码修订范围与契约一致 | `app/skills/scenario1.py:635-695` | 逐行审 diff 与源码 | 删除 `_US_STATE_MA_END_PERIOD_RE`；`_degree_quote_matches` 的 `end_period` 自动硕士分支已删除；`_strip_us_state_ma`、`M.A.` 等既有模式保持不变；注释明确 `Boston MA.`/`Bachelor of Science MA.` fail-closed | 通过 |
| 归档文件非候选修改 | `docs/reviews/evidence-v2-real-schema-review-008.md` | `git show --stat c51934a`、`git diff --name-status` | `c51934a` 仅新增该 152 行归档报告；候选-10 未修改 review-008 内容 | 通过 |

## 2. 硬门槛原始数字

| 规则来源 | 文件/区域 | 验证方式 | 实测 | 结论 |
| --- | --- | --- | --- | --- |
| 任务门禁：定向测试 | `tests/test_evidence_v2_p0.py` | `.venv/Scripts/python.exe -m pytest tests/test_evidence_v2_p0.py`（项目 `addopts` 已含 `-q`；另按字面加 `-q` 时成 `-qq`，点阵全过、exit 0，仅汇总行被抑制） | `159 passed in 1.45s` | 通过 |
| 任务门禁：测试总数 | 全量收集 | `.venv/Scripts/python.exe -m pytest --collect-only`（单有效 `-q`） | `845 tests collected in 0.80s` | 通过 |
| 任务门禁：全量回归 | 全仓测试 | `.venv/Scripts/python.exe -m pytest -o addopts="" -q --tb=short` | `845 passed, 1 warning in 225.36s (0:03:45)`；0 failed / 0 skipped；唯一 warning 为 `tests/test_parser_m1.py` 中 `fitz` FutureWarning（既有环境告警） | 通过 |
| 任务门禁：文档一致性 | `README.md`、`docs/reviews/*` | `.venv/Scripts/python.exe scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）`，exit 0 | 通过 |
| 任务门禁：diff 卫生 | 工作树 / 候选区间 | `git diff --check`；`git diff --check f4ded09..b982de4` | 均无输出，exit 0 | 通过 |
| 任务门禁：KILL 敏感性 | 临时副本 `scenario1.py`（回退至 `f4ded09`）+ 候选-10 测试 | 复制 `HEAD` 到仓库内临时目录 `.review009_kill_tmp`，用 `git show f4ded09:app/skills/scenario1.py` 覆盖后运行 `python -m pytest tests/test_evidence_v2_p0.py -o addopts="" -q --tb=no -p no:cacheprovider` | `6 failed, 153 passed in 2.96s`，exit 1；失败项：`test_candidate10_terminal_period_ma_fails_closed` 及 `test_candidate9_naked_ma_fail_closed_direct_and_profile` 的 `[MA.]`、`[the MA.]`、`[the MA. ]`、`[ MA.]`、`[Boston MA.]` 五个参数 | 通过 |
| 任务门禁：README 计数 | `README.md` | `grep -n "845" README.md` 与 `--collect-only` 对照 | README 状态段实测已统一为 `845 passed`/`845`；与 collect `845` 一致；`check_docs_consistency.py` 未发现残留 | 通过 |

KILL 说明：首次尝试把临时副本放在 Windows 用户 Temp 目录，受本机 Python 临时目录写权限限制，pytest 启动即报 `FileNotFoundError: [Errno 2] No usable temporary directory found...`，未执行到任何用例；该临时副本已清理。随后改用仓库内临时副本重跑，得到上述真实结果；临时副本已彻底删除，不污染主树。该环境异常不影响 KILL 结论。

## 3. review-008 P0/P1 关闭与独立探针证据矩阵

独立探针直接调用 `app.skills.scenario1._degree_quote_matches` 与 `_build_verified_profile` 两级；profile 输入为 `_raw_degree_profile(claimed, quote)`，`parsed_text = "教育背景\n" + quote + "\n"`，mode=`mock`。硬断言 **29/29 通过**（`hard_count=29, hard_ok=29, hard_failures=[]`）。

| 编号/检查项 | 规则来源 | 文件/区域 | 验证方式 | 实测（直接 B/M/D；profile） | 结论 |
| --- | --- | --- | --- | --- | --- |
| P0-1 `Boston MA.` | `decision-001` §3.3/§4（`:33`、`:45`、`:50`）；review-008 P0-1 | `app/skills/scenario1.py:677-695`；`tests/test_evidence_v2_p0.py:1527-1532`、`:1602-1619` | 独立探针两级；定向测试 | 直接 `F/F/F`；硕士 profile `unknown`，`unverified=["degree_level"]` | 通过 |
| P0-2 `Bachelor of Science MA.` | `decision-001` §3.3/§4（`:33`、`:51`）；review-008 P0-2 | `app/skills/scenario1.py:677-695`；`tests/test_evidence_v2_p0.py:1621-1634` | 独立探针两级；定向测试 | 直接 `T/F/F`；本科 profile `bachelor/[]`；硕士 profile `unknown/["degree_level"]` | 通过 |
| P0-2 带逗号变体 `Bachelor of Science, MA.` | `decision-001` §4（`:51`） | `tests/test_evidence_v2_p0.py:1621-1634` | 独立探针两级；定向测试 | 直接 `T/F/F`；本科 profile `bachelor/[]`；硕士 profile `unknown/["degree_level"]` | 通过 |
| P1-1 `BA/MA Economics` | `decision-001` §3.3（`:32`）、§4（`:45`、`:51`），明确 `BA/MA` 并列学位判硕士；review-008 P1-1 | `tests/test_evidence_v2_p0.py:1536`、`:1636-1644` | 核对修订文字；独立探针两级；定向测试 | 直接 `F/T/F`；硕士 profile `master/[]`；契约、测试与实现一致，原“必须 fail-closed”清单冲突已通过契约修订解除 | 通过 |
| fail-closed 集：`MA.`、`the MA.`、`the MA. `、` MA.`、`MA. Economics`、`the ma.`、`ma.`、`Boston, MA.` | `decision-001` §3.3/§4（`:33`、`:50`） | `tests/test_evidence_v2_p0.py:1527-1532`、`:1611-1619` | 独立探针；定向测试 | 全部直接 `F/F/F`；硕士 profile 全部 `unknown`，`unverified=["degree_level"]` | 通过 |
| 冻结正例：`MA in Economics`、`MA degree`、`MA candidate`、`MA Computer Science.`、` MA Economics`、`2018, MA Economics`、`Economics (MA)`、`MA, Boston, MA` | `decision-001` §3.1–§3.3（`:28-32`）、§3.5（`:40`）；候选-9 冻结项 | `tests/test_evidence_v2_p0.py:1550-1562` | 独立探针；定向测试 | 全部直接 `F/T/F`；硕士 profile 全部 `master/[]` | 通过 |
| 本科回退：`Bachelor of Science, Boston, MA` | `decision-001` §3.3（`:32-33`）；候选-9 冻结项 | `app/skills/scenario1.py:635-695` | 独立探针两级 | 直接 `T/F/F`；本科 profile `bachelor/[]`；硕士 profile `unknown/["degree_level"]` | 通过 |
| 冻结负例：`the MA from MIT`、`the MA at Harvard`、`the MA with distinction`、`the MA Economics`、`the MA Health Department`、`\tMA Economics`、`\nMA Economics` | `decision-001` §3.4（`:34-39`）；候选-9 冻结项 | `tests/test_evidence_v2_p0.py:1509-1525` | 独立探针；定向测试 | 全部直接 `F/F/F`；硕士 profile 全部 `unknown`，`unverified=["degree_level"]` | 通过 |
| `Bachelor of Science, MA/MA` | `decision-001` §3.3（`:32`） | `app/skills/scenario1.py:641-642`、`:635-695` | 独立探针两级 | 直接 `T/F/F`；本科 profile `bachelor/[]`；硕士 profile `unknown/["degree_level"]` | 通过 |

探针结果汇总：`Boston MA.` 与 `Bachelor of Science MA.` 已从候选-9 的“错误硕士/回归仅硕士”恢复为 fail-closed/仅本科；候选-9 冻结的正例、负例与本科回退均未回归。

## 4. 文档口径一致性与残余 P2

| 项目 | 规则来源 | 文件/区域 | 验证方式 | 实测 | 结论 |
| --- | --- | --- | --- | --- | --- |
| 契约与代码/测试一致 | `decision-001` §3（`:22-41`）、§4（`:43-54`） | `docs/reviews/evidence-v2-real-schema-degree-contract-decision-001.md`、`app/skills/scenario1.py:677-695`、`tests/test_evidence_v2_p0.py:1527-1644` | 逐条对照：删除句末 `MA.`、fail-closed 列表、本科回退、`BA/MA` 并列、`M.A.` 保留 | 三处一致；`decision-001` 已明确“自候选-10 修订起生效”并写清 `BA/MA Economics` 判硕士；`M.A.` 仍由 `_DEGREE_EN_PATTERNS` 识别 | 通过 |
| README 计数与真实 collect 一致 | 任务门禁；README 状态段 | `README.md`（`:30`、`:35`、`:101`、`:299`、`:344`、`:686` 等） | `pytest --collect-only` = 845；`check_docs_consistency.py` PASS | README 多处状态文字已为 `845 passed`/`845`；无 839/旧计数残留被文档门禁命中 | 通过 |
| P2-01 历史签收文档基线过期 | 任务要求记录残余 P2 | `docs/reviews/evidence-v2-real-schema-signoff-001.md:1-18`、`:40-44` | 阅读核查 | 仍以“候选-5”、`a3e031b`、旧全量 732/定向 58 为签收基线；其为历史签收文档，未随候选-10 更新，不作为当前候选-10 的验收依据 | 非阻塞发现 |
| P2-02 既有残余宽松（人物名词尾部/地址尾/多 MA 链） | 任务要求记录残余 P2；`decision-001` 只明确保留 `the MA candidate` 等人物名词结构，未授权任意尾部 | `app/skills/scenario1.py:398-420`、`:635-695` | 独立探针 | `the MA candidate from MIT`、`the MA candidate Health Department`、`MA Health`、`MA Health, Boston, MA`、`MA/MA/MA` 均为直接 `F/T/F`、硕士 profile `master`；属既有人物名词/地址尾/链式边界，非本轮 P0 新引入 | 非阻塞发现 |
| P2-03 `MA, MA, Boston, MA` 保守拒绝 | 任务要求记录残余 P2；`decision-001` 目标为 fail-closed 优先 | `app/skills/scenario1.py:635-695` | 独立探针 | 直接 `F/F/F`；硕士 profile `unknown/["degree_level"]`；较候选-9 父实现更保守，属召回边界 | 非阻塞发现 |
| P2-04 NBSP 前导直接/profile 口径不一致 | 任务要求记录残余 P2；`decision-001` 仅允许纯 ASCII 空格前导（`:31`、`:39`） | `app/skills/scenario1.py:677-695`、profile 侧 `degree_leading_ok` | 独立探针 | `\xa0MA in Economics`、`\xa0the MA candidate` 直接匹配硕士 `True`，但硕士 profile 均 `unknown`；profile 侧保守，未形成自动放行 | 非阻塞发现 |
| P2-05 长句中 `the MA.` 不识别 | 任务要求记录残余 P2；`decision-001` 只取消句末 `MA.` 自动硕士，未要求句中识别 | `app/skills/scenario1.py:677-695` | 独立探针 | `She completed the MA. Then she worked at MIT.` 直接 `F/F/F`、硕士 profile `unknown`；属召回限制，非 fail-open | 非阻塞发现 |

## 5. 未验收边界

以下均**未执行**，统一标记为 **未验收**，不构成通过结论：

- 真实 `.env` + 真实 LLM 端到端（E2E）验收；本轮未读取 `.env`、未发起任何真实 LLM 调用。
- 真实外部服务（Redis/MinIO/Milvus/BGE 等）集成验收；本轮全量测试为自动化 Mock 契约/回归测试，不能包装为真实端到端验收。
- 真实浏览器 E2E / UI / 前端视觉验收；本轮未启动浏览器或前端服务。
- 真实用户简历、PII 抽查、真实模型质量、时延、token 成本与评分效果。
- 完整 `hard_filter` 端到端集成与评分链路（本轮窄复评仅直接验证 `_degree_quote_matches` 与 `_build_verified_profile` 两级，以及既有全量自动化回归）。

## 6. 工作树清理与操作边界

- KILL 临时副本 `.review009_kill_tmp` 已删除；探针脚本 `review009_probe.py` 已删除；本轮 pytest 生成的 `pytest-of-23326/pytest-63`、`pytest-of-23326/pytest-64` 已删除；早于本轮的历史 pytest 临时目录未动。
- 复核后工作树仅新增本报告 `docs/reviews/evidence-v2-real-schema-review-009.md`，并保留原有未跟踪文件 `candidate-2-plan-and-acceptance.md`；未改业务代码、测试、配置、README、settings、前端；未 commit/push/tag；未读取/打印 `.env`；未发起真实 LLM 调用。
- 本轮唯一新增的受版本控制文件为本报告；`review-008` 归档文件保持原样。
