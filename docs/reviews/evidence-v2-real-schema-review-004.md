# 证据 v2 真实模式候选-5 独立复评（review-004）

- 复评对象：`evidence-v2-real-schema-candidate-5` → `a3e031b92a1ef9b2b03e1d9bea1efb0cf8fd525a`（父 `21d4369f9fcfa0b306df1a9b22ee8fc033d27ded`，提交 `fix(evidence-v2): 补齐 MA 州名通用分隔符边界`）
- 复评者：独立评估者（全新上下文、不继承旧评审结论；仅依据当前仓库与本次独立实测；作者自报数字全部重新核验）
- 复评日期：2026-12-21
- 复评范围：`21d4369..a3e031b` 范围/diff 诚信；冻结模板与禁改路径；独立门禁（全量 pytest、定向测试、文档一致性、diff check、收集计数）；独立探针（7 种通用分隔符两级校验 + 冻结正例 + 误伤探索，并与父提交行为对照）；回归敏感性（父提交回退 KILL）；逐项 P0/P1/P2；真实 `.env` 端到端状态。
- 写域：仅新增本报告与 `data/_eval_c5_tmp/`（探针/日志/临时副本，结束清理）；未改代码/测试/配置/README/`.env`；未 commit/push/tag；未触碰 8000 服务；未发起真实 LLM 调用；未读取/打印 `.env` 内容、API Key 或真实简历/PII。
- **建议结论：通过，建议在冻结口径下签收候选-5。** 独立实测确认：本次宣称的 **7 种分隔符形态在直接匹配与 profile 两级均 fail-closed**（硕士声称 → `unknown` + `unverified=["degree_level"]`，本科声称 → `bachelor`）；冻结正例 `MA Linguistics`/`MA in Economics`/`MA Digital Media`/`BA, MA`/`MA, Boston, MA` 保持硕士 True；回归敏感性回退父提交后新增测试 **8 项失败（KILL）**；全量 **732 passed, 0 failed, 0 skipped**。P0=0、P1=0；存在 2 项非阻塞 P2（新增保守误伤与既有残余 fail-open 变体）及 1 项保留的未验收边界（真实 `.env` + 用户真实简历端到端，缺路径与费用授权）。

## 1. 基线核验

| 项 | 独立观察 | 结论 |
|---|---|---|
| 分支 / HEAD | `git rev-parse --abbrev-ref HEAD` = `main`；`git rev-parse HEAD` = `a3e031b92a1ef9b2b03e1d9bea1efb0cf8fd525a` | 通过 |
| 远端一致 | `git ls-remote origin refs/heads/main` = `a3e031b92a1ef9b2b03e1d9bea1efb0cf8fd525a` | 通过 |
| 父提交 | `git rev-parse a3e031b^` = `21d4369f9fcfa0b306df1a9b22ee8fc033d27ded` | 通过 |
| 附注 tag | `git cat-file -t evidence-v2-real-schema-candidate-5` = `tag`；tag 对象 `4d5bfd16b3d0e8c3441b1e654763cd3c0b2f5245`，peel 后 = `a3e031b92a1ef9b2b03e1d9bea1efb0cf8fd525a`；tag 说明：`evidence-v2 real schema candidate 5: generic separator state MA boundary` | 通过 |
| 提交信息 | 作者 `ranhuaiwu-lgtm <ranhuaiwu@gmail.com>`，时间 `Mon Dec 21 10:25:22 2026 +0800`，标题 `fix(evidence-v2): 补齐 MA 州名通用分隔符边界` | 通过 |
| 工作树（复评前） | `git status --short` 仅 `?? candidate-2-plan-and-acceptance.md`（本地计划稿，未入库） | 通过 |
| 工作树（复评结束时） | 本次仅新增本报告；`data/_eval_c5_tmp/` 已清理。复评期间根目录出现若干未跟踪临时杂项（见 §7 备注），不属于本次写域，未改动 | 备注 |

## 2. 范围、diff 与诚信审计

`git show --stat a3e031b` 实测：**3 files changed, 76 insertions(+), 16 deletions(-)**，与范围声明一致。

```text
 README.md                    | 12 +++++------
 app/skills/scenario1.py      | 32 ++++++++++++++++++++---------
 tests/test_evidence_v2_p0.py | 48 ++++++++++++++++++++++++++++++++++++++++++++
 3 files changed, 76 insertions(+), 16 deletions(-)
```

numstat：`README 6/6`、`scenario1 22/10`、`test_evidence_v2_p0 48/0`。

diff 语义（`git diff 21d4369..a3e031b`）：

- `app/skills/scenario1.py:365` 将 `_US_STATE_MA_COMMA_RE` 替换为 `_US_STATE_MA_SEP_RE`，分隔符族覆盖：逗号 `(?:,[ \t]*)+`、分号 `;[ \t]*`、斜杠 `/[ \t]*`、左圆括号 `\([ \t]*`、空格+短/长破折号 `[ \t]+[-–—][ \t]*`、句点+空格 `\.[ \t]+`，并捕获可选右括号 `(?P<close>[ \t]*\))?`；`_strip_us_state_ma`（`:415`）、`_degree_quote_matches`（`:440`）职责未变。
- 保留 `_US_STATE_MA_DOUBLE_DEGREE_BEFORE`（`:379`，双学位白名单）与 `_US_STATE_MA_AFTER`（`:404`，`in/of/degree/program/major/thesis/dissertation/studies` 等后接语境）保护，未收紧裸 `MA` 规则。
- `tests/test_evidence_v2_p0.py:831` 新增 `_BACHELOR_MA_SEPARATOR_QUOTES`（7 形态）；`:842` `test_degree_quote_matches_generic_separator_state_ma`；`:859-860` 参数化 `test_build_verified_profile_generic_separator_state_ma`（7 案例，断言硕士 `unknown`/`unverified=["degree_level"]`、本科 `bachelor`）。
- `README.md` 仅 6 处计数 `724`→`732`（word-diff 确认无其他内容变化）。

| 审计项 | 独立观察 | 结论 |
|---|---|---|
| 文件范围 | `git diff --name-only 21d4369..a3e031b` 仅 `README.md`、`app/skills/scenario1.py`、`tests/test_evidence_v2_p0.py` | 通过 |
| 冻结模板 | `app/skills/assets/resume-template-v1.json` sha256 = `559f489624ea992e4fbf671d5949e9812ae77858819b46e1b2a9d4d9d7585b80`，与 `app/skills/manifests/resume-extract/manifest.json:19` 的 `asset_sha256` 一致；模板未在 diff 中 | 通过 |
| 禁改路径 | `git diff --name-only 21d4369..a3e031b -- config web/e2e tests/fixtures app/skills/assets app/domain app/graphs scripts prompts docs` 无输出；`config`、`web/e2e`、schema、16 节点/23 边、评分公式所在文件均未动；UI 未改 | 通过 |
| 测试诚实性 | `tests/test_evidence_v2_p0.py` 仅 `+48/-0`，无删除/改写旧断言；diff 新增行中无 `skip`/`xfail` 标记；全量 collect 从 724 → 732（+8，与新增 1 非参数化 + 7 参数化一致） | 通过 |
| 密钥 / PII | `git ls-files` 匹配 `.env`/密钥仅见 `.env.example`，无 `.env` 入库；测试新增内容仅为合成字符串（`候选人` 等）；未读取/打印 `.env` 或真实简历 | 通过 |
| README 计数一致 | `README.md` 当前全量计数 `732` 与 `pytest --collect-only` 的 `732` 及全量结果一致；`tests/test_m0_contract.py` 计数守卫在本次全量中通过 | 通过 |

## 3. 独立门禁：原始命令与观察结果

全部命令由复评者独立运行；临时产物位于 `data/_eval_c5_tmp/`（结束前清理）。

| 门禁 | 原始命令 | 原始结果摘要 | 结论 |
|---|---|---|---|
| 测试收集数 | `.venv/Scripts/python.exe -m pytest -q -o addopts="" --collect-only` | `732 tests collected in 1.24s`，与 README `732` 一致 | **通过** |
| 全量 pytest | `.venv/Scripts/python.exe -m pytest -q -o addopts=""` | `732 passed, 1 warning in 215.30s (0:03:35)`；墙钟 `DURATION=218s`；`RC=0`；0 failed / 0 skipped；唯一 warning 为既有 `fitz` FutureWarning（`tests/test_parser_m1.py::test_parse_md_txt_docx_pdf_all_parsed`） | **通过** |
| 定向测试（工作树） | `.venv/Scripts/python.exe -m pytest -q -o addopts="" tests/test_evidence_v2_p0.py` | `58 passed in 1.83s`，`RC=0` | **通过** |
| 文档一致性 | `.venv/Scripts/python.exe scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）`，`RC=0` | **通过** |
| 空白/冲突检查 | `git diff --check`；`git diff --check 21d4369..a3e031b` | 均无输出，`RC=0` | **通过** |

作者自报的 `732 passed / 定向 58 / check_docs PASS / diff-check rc0 / 模板 sha` 均获独立复现；全量耗时 215.30s 与 Lead 自报 214.62s 的差异属正常环境波动。

## 4. 独立探针（两级校验，输入全部为合成字符串）

探针脚本：`data/_eval_c5_tmp/probe_c5.py`（独立编写，仅读取 `app/skills/scenario1.py` 的 `_degree_quote_matches`、`_strip_us_state_ma`、`_build_verified_profile`、`_raw_degree_profile`，临时产物结束清理）。原始输出：`data/_eval_c5_tmp/probe_c5.out`、`probe_c5_result.json`；汇总：`HARD_FAILURES=[]`。

探针方法：对每条引文同时做两级校验——直接 `s1._degree_quote_matches(DegreeLevel.MASTER/BACHELOR, quote)`，以及构造 raw profile（硕士声称 / 本科声称）调用 `s1._build_verified_profile(...)`，记录 `(degree_level, unverified, education.verified)`。

### 4.1 本次宣称的 7 种分隔符形态（全部通过）

| 引文（原始） | `_strip_us_state_ma` 结果 | 直接匹配（master/bachelor） | profile 硕士声称 | profile 本科声称 | 结论 |
|---|---|---|---|---|---|
| `Bachelor of Science; MA` | `Bachelor of Science` | False / True | `unknown`, `["degree_level"]`, False | `bachelor`, `[]`, True | 通过 |
| `Bachelor of Science / MA` | `Bachelor of Science` | False / True | `unknown`, `["degree_level"]`, False | `bachelor`, `[]`, True | 通过 |
| `Bachelor of Science (MA)` | `Bachelor of Science` | False / True | `unknown`, `["degree_level"]`, False | `bachelor`, `[]`, True | 通过 |
| `Bachelor of Science - MA` | `Bachelor of Science` | False / True | `unknown`, `["degree_level"]`, False | `bachelor`, `[]`, True | 通过 |
| `Bachelor of Science — MA` | `Bachelor of Science` | False / True | `unknown`, `["degree_level"]`, False | `bachelor`, `[]`, True | 通过 |
| `Bachelor of Science. MA` | `Bachelor of Science` | False / True | `unknown`, `["degree_level"]`, False | `bachelor`, `[]`, True | 通过 |
| `BS Computer Science (MA)` | `BS Computer Science` | False / True | `unknown`, `["degree_level"]`, False | `bachelor`, `[]`, True | 通过 |

结论：7/7 在直接匹配与 profile 两级均满足“硕士声称 fail-closed，本科声称保留命中”，未再出现 `,` 以外分隔符的 fail-open。

### 4.2 冻结正例（全部保持硕士 True）

| 引文 | `_strip_us_state_ma` | 直接匹配（master/bachelor） | profile 硕士声称 | 结论 |
|---|---|---|---|---|
| `MA Linguistics` | `MA Linguistics` | True / False | `master`, `[]`, True | 通过 |
| `MA in Economics` | `MA in Economics` | True / False | `master`, `[]`, True | 通过 |
| `MA Digital Media` | `MA Digital Media` | True / False | `master`, `[]`, True | 通过 |
| `BA, MA` | `BA, MA` | True / False | `master`, `[]`, True | 通过 |
| `MA, Boston, MA` | `MA, Boston` | True / False | `master`, `[]`, True | 通过 |

结论：5/5 保持硕士 True；未为了拒绝州名而收紧裸 `MA` 规则。

### 4.3 新误伤与边界探索（候选-5 实测，并与父提交 `21d4369` 行为对照）

对照方法：在独立归档副本中把 `app/skills/scenario1.py` 还原为父提交版本后运行同一探针（输出 `data/_eval_c5_tmp/probe_parent.out`），以区分“本候选新引入”与“父提交既有”。

| 类别 | 样本 | 候选-5 实测 | 父提交对照 | 判定 |
|---|---|---|---|---|
| 正例未受损 | `MA (Hons)`、`M.A. (Hons)`、`MA in X`、`MA Economics`、`MA - Economics`、`MA (Economics)`、`MA — Economics`、`MA Linguistics, Boston, MA`、`MA in Economics, Boston, MA 02139`、`M.A., Boston, MA`、`2018-2020 MA Economics, Boston, MA`、`2018. MA in Economics`、`Master of Arts (MA)`、`Master of Arts - MA` | 直接 master True / 本科 False；profile 硕士 `master`, `[]`, True | 同左 | 通过 |
| **新增保守误伤（P2）** | `2018. MA Economics`、`2018. MA Digital Media`、`2018. MA Linguistics`、`GPA 3.8. MA Economics`、`2018 / MA Economics`、`2018; MA Economics`、`2018 — MA Economics`、`2018 - MA Economics` | 直接 master False / 本科 True；profile 硕士 `unknown`, `["degree_level"]`, False（fail-closed，需人工复核） | 父提交直接 master True / profile 硕士 `master`, `[]`, True | **P2 非阻塞（新增，保守方向，未违反冻结正例）** |
| **新增保守误伤（P2）** | `Economics (MA)`、`Digital Media (MA)`、`Computer Science (MA)` | 直接 master False / 本科 True；profile 硕士 `unknown`, `["degree_level"]`, False | 父提交直接 master True | **P2 非阻塞（新增，保守方向）** |
| 新改进 | `Boston (MA) 02139` | 直接 master False；profile 硕士 `unknown` | 父提交直接 master True / profile 硕士 True | 通过（地址不再误判为学位） |
| 新改进 | 无空格 `Bachelor of Science;MA`、`/MA`、`(MA)`、` -MA` 等 | 直接 master False / 本科 True；profile 硕士 `unknown` / 本科 `bachelor` | 父提交 fail-open 硕士 True | 通过（范围外但顺带收紧） |
| 冻结保守项（已被 Lead 接受） | `BA (Hons), MA` | strip=`BA (Hons)`；直接 master False / 本科 True；profile 硕士 `unknown` / 本科 `bachelor` | 同左（未变） | 非阻塞（冻结口径内，不要求提升 recall） |
| 冻结保守项（已被 Lead 接受） | `B.A. (Hons), MA` | 同 `BA (Hons), MA` | 同左（未变） | 非阻塞（冻结口径内） |
| 冻结保守项（已被 Lead 接受） | `B.E., MA` | 直接 master False / 本科 False；profile 硕士 `unknown` / 本科 `unknown` | 同左（未变） | 非阻塞（冻结口径内） |
| 地址/裸州名 | `Boston, MA 02139`、`Boston, MA`、`Cambridge, MA 02139` | 直接 master False / 本科 False；profile 均 `unknown`, `["degree_level"]` | 同左（未变） | 通过 |
| 地址+学位 | `BS Computer Science, Boston, MA 02139` | 直接 master False / 本科 True；profile 硕士 `unknown` / 本科 `bachelor` | 同左（未变） | 通过 |
| 残余 fail-open（既有，P2） | `Bachelor of Science-MA`、`Bachelor of Science–MA`、`Bachelor of Science—MA`、`Bachelor of Science.MA`、`BS Computer Science.MA`、`Bachelor of Science\nMA`、`B.Sc. MA` | 直接 master True / 本科 False；profile 硕士 `master`, `[]`, True | 父提交同左 | **P2 非阻塞（既有，非本候选引入；不属于声明的 7 种分隔符形态）** |

误伤根因（源码级）：新分隔符族将“数字前缀/字段名后的 `MA`”或“字段词后的 `(MA)`”识别为州名后缀并剥离；`_US_STATE_MA_AFTER`（`app/skills/scenario1.py:404`）只保护 `in/of/degree/...` 等后接词，不保护“日期/成绩前的裸 `MA`”或“字段词 + `(MA)`”。残余 fail-open 根因：破折号规则要求前置空白 `[ \t]+`（`-MA` 不匹配）、句点规则要求后置空白 `\.[ \t]+`（`Science.MA` 不匹配）、换行未纳入分隔符，且 `B.Sc. MA` 不在双学位白名单。

## 5. 回归敏感性（KILL 验证）

- 临时副本：`data/_eval_c5_tmp/copy_c5` = `git archive a3e031b | tar -x`（未改主工作树）。
- 仅将 `copy_c5/app/skills/scenario1.py` 替换为父提交 `21d4369:app/skills/scenario1.py`；`git hash-object` = `16f4b2b92eec093745d0452e97635736b5d1828d`，与 `git rev-parse 21d4369:app/skills/scenario1.py` 一致。
- 在副本运行：`../../../.venv/Scripts/python.exe -m pytest -q -o addopts="" tests/test_evidence_v2_p0.py`
- 实测结果：**`8 failed, 50 passed in 2.74s`**，`RC=1`。失败项：
  - `test_degree_quote_matches_generic_separator_state_ma`
  - 全部 7 个参数化 `test_build_verified_profile_generic_separator_state_ma[...]`（如 `Bachelor of Science; MA`、`Bachelor of Science / MA`、`Bachelor of Science (MA)`、`Bachelor of Science - MA`、`Bachelor of Science — MA`、`Bachelor of Science. MA`、`BS Computer Science (MA)`；示例失败为 `assert unknown == bachelor`）
- 结论：新增测试对本次修复具有真实敏感性，父提交下至少 1 项失败 → **KILL 确认**。日志：`data/_eval_c5_tmp/kill_test.log`（结束清理）。

## 6. 逐项判定（P0 / P1 / P2）

| 编号 | 严重度 | 发现 | 证据 | 判定 |
|---|---|---|---|---|
| — | P0 | 未发现 P0 | 全量 732 passed；范围仅 3 文件；7 形态两级 fail-closed；冻结正例保持 | 通过 |
| — | P1 | 未发现候选-5 新引入 P1 | 7 形态直接+profile 均达标；全量/定向无回归；无 skip/xfail；无删除旧断言 | 通过 |
| P2-01 | P2 | 新增保守误伤：日期/成绩前缀的 `. MA`、`/ MA`、`; MA`、`— MA`、`- MA` 与字段词后的 `(MA)` 从父提交硕士 True 变为 `unknown`（fail-closed，需人工复核） | 见 §4.3；`probe_c5.out` 与 `probe_parent.out` 对照；涉及 `2018. MA Economics`、`2018. MA Digital Media`、`2018. MA Linguistics`、`GPA 3.8. MA Economics`、`2018 / MA Economics`、`2018; MA Economics`、`2018 — MA Economics`、`2018 - MA Economics`、`Economics (MA)`、`Digital Media (MA)`、`Computer Science (MA)` | **非阻塞发现**（保守方向，不产生假硕士，未违反冻结正例；建议后续以正则边界收紧或补充测试，但不阻塞候选-5） |
| P2-02 | P2 | 残余 fail-open 变体：`Bachelor of Science-MA`/`–MA`/`—MA`、`Bachelor of Science.MA`、`BS Computer Science.MA`、`Bachelor of Science\nMA`、`B.Sc. MA` 直接匹配与 profile 仍为硕士 True | 见 §4.3；父提交同左，非候选-5 引入；均不在声明的 7 种分隔符形态内 | **非阻塞发现**（既有边界，建议后续候选封堵；本候选不因范围外既有变体被拒） |
| — | P2/口径 | 冻结保守项 `BA (Hons), MA`、`B.A. (Hons), MA`、`B.E., MA` 不命中硕士/部分不命中本科 | 见 §4.3；与父提交一致；Lead 已接受 | 非阻塞发现（冻结口径内，不要求提升 recall，且未重新引入 fail-open） |

## 7. 签收口径与未验收边界

**签收口径（可签收范围）**：候选-5 交付的窄修复——州名 `MA` 在 7 种声明分隔符族下 fail-closed、冻结硕士正例不回退、无 P0/P1 回归、新增测试具备 KILL 敏感性——全部通过独立实测，**建议签收候选-5**。P2-01/P2-02 已在上面显式记录，不构成阻塞，但不得被误读为“所有分隔符/空白变体已穷尽”。

**未验收边界（保留，不得包装为已验收）**：

- 真实 `.env` + 用户真实简历端到端：**未验收**（缺真实简历路径与费用授权；本次未读取 `.env`、未发起真实 LLM/Redis/MinIO/Milvus/BGE 调用）。本候选仅解决州名 `MA` 边界，不替代真实 E2E。
- 真实浏览器/UI 端到端：**未验收**（本次 UI 未改动；未启动浏览器、未触碰 8000 服务）。
- 残余 fail-open 变体与新增保守误伤是否影响真实简历提取：**未验收**（仅合成字符串探针，未以真实简历样本验证）。

**备注（工作树观察）**：复评期间根目录出现若干未跟踪临时杂项（`c5_probe.sqlite`、`c5_probe.sqlite-journal`、`1fifeuvl`、`m0g1f3yr`、`ma611jyu`、`tmp1mrkuexl`、`tmpdnj4d943`、`tmpi98lubko`、`tmpmiot8_cc`、`pytest-of-23326/` 等），均非本次写域产物（本次探针只写入 `data/_eval_c5_tmp/`，已清理），复评者未删除也未读取其内容，移交 Lead 确认来源与清理。

## 8. 结论

华为味收口：军令状交账看证据，不看自报。候选-5 的 3 文件范围干净、模板 sha 未动、全量 732 passed、7 种通用分隔符在直接与 profile 两级全部 fail-closed、冻结正例保持硕士、父提交回退 KILL 8 项失败——这些是本次独立核验的事实。P0=0、P1=0；P2-01/P2-02 是已披露的非阻塞边界，不是“全部穷尽”的背书；真实 `.env` + 用户真实简历端到端仍为 **未验收**。**建议在冻结口径下签收候选-5**，由 Lead 决定是否将两项 P2 留作后续候选。
