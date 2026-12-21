# 证据链 v2 真实 Schema 修复独立复评（候选-6）

- 日期：2026-12-21（Asia/Shanghai）
- 复评者：独立复评评估者（零项目记忆；仅读代码、跑测试/独立探针）
- 复评对象：`evidence-v2-real-schema-candidate-6`（附注 tag `86c3391bb21d53a5adf9c3b58198a8031ba7cd75`）→ commit `0fe789628209e70800de5193fee05ba9f3270788`，父 `a24921a00de1cabdd8c161655e27ee2b67646e72`
- 改动范围：3 文件（`app/skills/scenario1.py`、`tests/test_evidence_v2_p0.py`、`README.md`），+256/-65
- 评审约束：未修改业务代码/测试/配置/README/tag，未 commit/push，未读取/打印 `.env` 或密钥，未调用真实 LLM/外部服务，未触碰 8000 服务；仅新增本报告与临时探针（已清理）

## 1. 结论

**结论：不通过（变更请求）。**

候选-6 确实关闭了签收文档 §3 P2-02 列出的残余 MA 州名 `fail-open` 变体，恢复 P2-01 的误伤，保留冻结正例/负例，测试与文档数字一致，KILL 敏感性成立；但实现同时**新引入了 1 个 P0 级 `fail-open` 回潮**与 **3 个 P1 级学位召回回归**（含常见双学位并列、带冠词的自然表述、相邻/多 MA 链）。P0/P1 未清零，不能签收，需修复后重新提交候选。

| 项目 | 结果 |
| --- | --- |
| 候选-6 自动化复评（P0/P1） | **不通过**：P0=1、P1=3、P2=4（见 §3） |
| P2-02 指定残余变体关闭 | 通过：`Bachelor of Science- MA`/`– MA`/`— MA`/`: MA`/`\| MA`/`(Hons) MA`/`) MA`/`\nMA`/`BS Computer Science: MA`/`BS Computer Science.MA`/`B.Sc. MA`/`Science\xa0MA` 等在直接匹配为硕士=False、本科=True；Bachelor/BS 类 profile 级硕士声称降 `unknown` + `unverified=["degree_level"]`（裸空白+MA 的 profile 边界见 P2-3） |
| P2-01 误伤恢复 | 通过：`2018. MA Economics`、`2018 / MA Economics`、`2018; MA Economics`、`Economics (MA)`、`Digital Media (MA)`、`Computer Science (MA)` 等恢复硕士=True、本科=False |
| 冻结正例/负例 | 通过：`MA Linguistics`、`MA in Economics`、`MA Digital Media`、`BA, MA`、`MA, Boston, MA` 硕士=True；`BA (Hons), MA`、`B.A. (Hons), MA` 仅本科=True；`B.E., MA` 全 False |
| 定向测试 | 通过：63 passed（1.37s，rc=0） |
| 全量自动化回归（干净重跑） | 通过：737 passed, 1 warning（188.39s，rc=0） |
| KILL 敏感性 | 通过：临时副本回退父提交 `scenario1.py` 后 4 failed / 59 passed（3.03s，rc=1） |
| 文档一致性 | 通过：README 6 处 732→737，与 collect 737 一致；check_docs PASS；S4 状态词/TOC/标题一致 |
| 真实 `.env` + 用户真实简历 E2E | **未验收**（本轮禁止读取 `.env`/调真实 LLM） |
| 真实浏览器 / 外部服务 / 模型质量时延 token | **未验收** |

## 2. 基线与范围核验

| 核验项 | 命令 | 原始输出/结果 | 耗时 | 结论 |
| --- | --- | --- | --- | --- |
| tag 解引用与远端一致 | `git show-ref --tags evidence-v2-real-schema-candidate-6; git rev-parse "evidence-v2-real-schema-candidate-6^{commit}"; git rev-parse origin/main; git ls-remote origin refs/heads/main` | tag `86c3391bb21d53a5adf9c3b58198a8031ba7cd75`；解引用 `0fe789628209e70800de5193fee05ba9f3270788`；origin/main 与远端均为 `0fe789628209e70800de5193fee05ba9f3270788` | 2.47s，rc=0 | 通过 |
| 改动范围/无删测试/无 skip | `git diff --name-status a24921a..0fe7896`; `git diff --numstat a24921a..0fe7896`; `git diff a24921a..0fe7896 -- tests/test_evidence_v2_p0.py \| grep -cE '^-[^-]'`; 新增行 grep `pytest.mark.(skip\|xfail)\|pytest.skip\|pytest.xfail` | 仅 `M README.md`、`M app/skills/scenario1.py`、`M tests/test_evidence_v2_p0.py`；numstat `6/6`、`124/59`、`126/0`；测试删除行 `0`；新增 skip/xfail `0`；未触碰模板/manifest/schema/prompt/评分公式/16 节点 23 边/UI/配置 | <1s，rc=0 | 通过 |
| 敏感文件/密钥/PII | `git ls-files \| grep -E '(^\|/)\.env$\|...'`; `git diff a24921a..0fe7896 \| grep -nE '^\+.*(api[_-]?key\|secret\|password\|BEGIN [A-Z ]*PRIVATE KEY\|sk-[A-Za-z0-9]{10,})'` | 仅 `.env.example` 被跟踪，`.env` 忽略且未入库；diff 敏感模式无命中；diff 仅上述 3 文件 | <1s，rc=0 | 通过 |
| 工作树基线 | `git status --porcelain=v1`（会话开始） | 仅 `?? candidate-2-plan-and-acceptance.md` | 0.11s | 通过 |
| README 计数一致 | `grep -n "737 passed" README.md`；`grep -c "732 passed" README.md`（旧/新） | 旧版 6 处 `732 passed` → 新版 6 处 `737 passed`（行 30、35、101、299、344、686）；收集数 `737 tests collected in 0.99s`（2.78s，rc=0） | 2.78s，rc=0 | 通过 |
| README 改动内容 | `difflib.unified_diff` 对比 `a24921a:README.md` 与 `0fe7896:README.md` | 仅 6 行改动，均为测试计数 732→737；S4 状态词/TOC/标题未回退 | <1s | 通过 |
| diff 空白检查 | `git diff --check a24921a..0fe7896`; `git diff --check` | 均无输出，rc=0 | 0.12s / 0.10s | 通过 |
| 模板/冻结契约 | 定向测试中的模板 sha256 / 图契约断言；diff 仅 3 文件 | `tests/test_evidence_v2_p0.py` 中冻结模板 sha `559f489624ea992e4fbf671d5949e9812ae77858819b46e1b2a9d4d9d7585b80` 断言通过；无契约资产 diff | 见定向 2.84s | 通过 |

## 3. 问题清单（P0/P1/P2）

### P0-1（阻塞）：右邻领域词白名单无视左侧 `City, MA` 州名语境，重新引入 `fail-open`

- 位置：[`app/skills/scenario1.py:452-454`](app/skills/scenario1.py#L452-L454)（`_ma_is_degree_context` 在检查左侧语境之前，直接把 `MA` 后紧邻的 `_US_STATE_MA_FIELD_WORDS` 词判为学位语境）。
- 最小复现（独立探针，直接调用 `_degree_quote_matches` 与 `_build_verified_profile`）：
  - `Bachelor of Science, Boston, MA Arts and Sciences`：父提交 `BACHELOR=True, MASTER=False`；候选 `BACHELOR=False, MASTER=True`；候选 profile 声称 `硕士` → `degree=master, unverified=[]`；声称 `本科` → `unknown, unverified=["degree_level"]`。
  - `BS, Boston, MA Economics`：父 `BACHELOR=True, MASTER=False`；候选 `BACHELOR=False, MASTER=True`；profile 同上被接受为硕士。
  - `Boston, MA Economics`、`Boston, MA Arts`、`Boston, MA History`、`Boston, MA Health`、`Boston, MA Science`、`Cambridge, MA Computer Science`：父全 `BACHELOR=False, MASTER=False`；候选全部 `MASTER=True`。
  - `Bachelor of Science, Boston, MA Economics`、`BS Computer Science, Boston, MA Data Science`：父 `BACHELOR=True, MASTER=False`；候选 `BACHELOR=False, MASTER=True`。
- 期望：州名 `MA` 位于 `City, MA` 地址语境时，后续领域词不得把州名 MA 变成硕士学位；应保持父提交的 fail-closed/本科判定。
- 根因：`MA` 后跟领域词的分支未排除左侧地址语境（`<city>, MA`），也未要求左侧存在学位语境；同时配置中只取 `MA` 后首个词，`Arts and Sciences` 也命中 `arts`。
- 修复建议：右邻领域词仅在左侧为合法学位语境或明确年份/标点前缀边界时保留；对 `, <city>, MA <field>`、`City, MA <field>` 等地址形态强制剥离并 fail-closed。新增回归测试至少覆盖以上 9 条（直接与 profile 双路径），并保留 P2-01 的 `2018. MA Economics` 恢复路径。

### P1-1（阻塞）：常见双学位并列（非逗号分隔）从父提交硕士=True 回归为仅本科/False

- 位置：[`app/skills/scenario1.py:375`](app/skills/scenario1.py#L375)、[`app/skills/scenario1.py:456-459`](app/skills/scenario1.py#L456-L459)（仅识别逗号前词，且 `_US_STATE_MA_DEGREE_LEFT_WORDS` 无学位缩写）。
- 最小复现：`BA/MA`、`BA / MA`、`BA & MA`、`BA + MA`、`BA; MA`、`BA - MA`、`BA-MA`、`BA (MA)`、`BA，MA`、`BS/MA`、`BSc/MA`、`BA MA`、`BS MA`、`BSc MA`。
  - 候选：`BA/MA` → `BACHELOR=True, MASTER=False`，profile 声称硕士 → `unknown + unverified=["degree_level"]`；`BSc/MA` → `BACHELOR=True, MASTER=False`。
  - 父提交：上述同类（至少 `BA/MA`、`BSc/MA`、`BA / MA` 等）为 `MASTER=True`，profile 声称硕士 → `master, unverified=[]`。
  - 仍正常：`BA, MA`、`B.A., MA`、`M.A., MA`、`BA,MA`、`BSc, MA`、`BA and MA` 候选仍硕士=True。
- 期望：保留常见双学位写法（尤其 `BA/MA`、`BA & MA`、`BA; MA`、`BA-MA`、`BSc/MA` 等）的硕士识别；同时不得重新打开冻结负例与必需残余变体（如 `Bachelor of Science MA`、`B.Sc. MA`、`B.E., MA` 仍须 fail-closed/仅本科）。
- 修复建议：将领口从“仅逗号”扩展到显式并列分隔符（`/`、`&`、`+`、`;`、`-`、`—`、`()`、全角逗号等）并识别无句点学位缩写；对带句点缩写保持冻结负例约束（`B.Sc. MA`、`B.E., MA` 不误保留）；补测上述全部双学位形式及冻结负例。

### P1-2（阻塞）：带冠词/动词的自然 MA 学位表述回归为 `unknown`

- 位置：[`app/skills/scenario1.py:399-405`](app/skills/scenario1.py#L399-L405)（`_US_STATE_MA_DEGREE_LEFT_WORDS` 仅允许 `hold/earned/received/...` 且只回看紧邻一个英文词，不含 `a`/`an`/`the`/`studied`/`graduated`）。
- 最小复现：`I hold an MA`、`awarded an MA`、`with an MA`、`has an MA`、`completed an MA`、`received an MA`、`obtained an MA`、`the MA`、`studied MA`、`graduated MA`、`graduated with an MA`、`and an MA`、`or an MA`。
  - 候选：全部 `BACHELOR=False, MASTER=False`，profile 声称硕士 → `unknown, unverified=["degree_level"]`。
  - 父提交：`I hold an MA`、`awarded an MA`、`with an MA` 等为 `MASTER=True`，profile 声称硕士 → `master, unverified=[]`。
  - 仍正常：`I hold MA`、`awarded MA`、`and MA`、`I hold an MA in Economics`、`awarded an MA in Economics` 候选硕士=True（后者由右邻 `in` 保留）。
- 期望：自然语言中的 `a/an/the` 冠词和 `studied/graduated` 等动词不得导致硕士声称被降为 `unknown`。
- 修复建议：左侧语境回看时跳过冠词/限定词并支持常见谓词（`studied`、`graduated`、`awarded` 等），或把 `a/an/the` 加入左邻停用词并允许回看两词；保持 `Bachelor of Science, MA`、`B.Sc. MA` 等州名剥离路径不被放宽。

### P1-3（阻塞）：前置 `MA` 被剥离后，后置 `MA` 因 `MA` 也在双学位前词集合中而被保留，`City, MA, MA` 系列 fail-open

- 位置：[`app/skills/scenario1.py:368-372`](app/skills/scenario1.py#L368-L372)（`_US_STATE_MA_DOUBLE_DEGREE_BEFORE` 含 `"ma"`）、[`app/skills/scenario1.py:456-459`](app/skills/scenario1.py#L456-L459)（逗号前词判断使用原始 `left` 文本，不看该前词 `MA` 是否已被判为州名/已被剥离）。
- 最小复现：`Boston, MA, MA`、`Cambridge, MA, MA 02139`、`BS Computer Science, MA, MA`、`Bachelor of Science, Boston, MA, MA`、`Bachelor of Science, MA, MA`。
  - 候选：全部 `MASTER=True`；`BS Computer Science, MA, MA` 父提交为 `BACHELOR=True, MASTER=False`，候选 `BACHELOR=False, MASTER=True`；`Boston, MA, MA` 父 `BACHELOR=False, MASTER=False`，候选 `MASTER=True`。
  - `_strip_us_state_ma("Boston, MA, MA")` → `"Boston, MA"`（首 MA 被剥离，末尾 MA 因“逗号前是 MA”被保留）。
- 期望：地址/州名链中的 `MA` 不应因前一个 MA 被当作并列学位而 fail-open；`City, MA, MA`、`Bachelor..., MA, MA` 应整体 fail-closed/保持本科学位。
- 修复建议：双学位判断不能把已被判为州名的 MA 当作左侧学位缩写；对 `before=="ma"` 的情况要求左侧 MA 本身为学位语境（或直接移除 `"ma"`/改为按剥离后的前缀判断）；补测 `Boston, MA, MA`、`Bachelor of Science, MA, MA` 及正常 `MA, MA`。

### P2（非阻塞发现）

- **P2-1（既有召回边界，非本候选引入）**：`MA.`、`MA. Economics`、`MA. in Economics` 在父提交与候选均 `BACHELOR=False, MASTER=False`（`_US_STATE_MA_TOKEN_RE` 的 `(?!\.)` 与 `_DEGREE_EN_PATTERNS` 不匹配 MA 后句点）；`M.A.`、`M.A. Economics`、`M.A. in Economics` 硕士=True。位置：`app/skills/scenario1.py:365`、[`app/skills/scenario1.py:505-521`](app/skills/scenario1.py#L505-L521)。属既有召回边界，建议后续单独评估，不影响本候选。
- **P2-2（剥离后文本残留，仅外观性）**：`B.Sc. MA` → `_strip_us_state_ma` 结果 `B.Sc`（吞掉缩写末尾句点），`B.E., MA` → `B.E`，`Bachelor of Science（MA）` → 残留全角右括号 `）`；当前不改变正确 fail-closed/本科结果，但残留文本可能影响后续复用/断言，建议剥离时仅吞分隔符，不吞缩写自身末尾 `.`，并成对处理全角括号。
- **P2-3（直接匹配与 profile 级对纯空白+MA 不一致）**：`_degree_quote_matches(MASTER, " MA")` / `"\nMA"` 直接返回 False（剥离后为空），但 `_build_verified_profile` 声称硕士、引文 ` MA`/`\nMA` 返回 `master, unverified=[]`（profile 取引文 trim 后等价于 `MA`，`MA` 本身是冻结语义下的合法学位缩写；新测试 `_BARE_RESIDUAL_MA_PROFILE_QUOTES` 已刻意排除 `q.strip()=="MA"`）。建议在文档/测试中明确这是“裸 MA 本身即学位”的边界，不是州名 fail-open。
- **P2-4（文档收口）**：README 仅同步 6 处测试计数（732→737），S4 状态词/TOC/标题保持一致（`check_docs_consistency.py` PASS，负向测试在临时副本把 S4 标题改成“S4 待启动”后正确报 2 处失败）；但签收文档 `docs/reviews/evidence-v2-real-schema-signoff-001.md` 仍写候选-5（`a3e031b`，732/58），未记录候选-6 的 P2-02/P2-01 关闭情况、新测试计数与残余边界。建议在候选通过后追加签收补充说明（不改代码/README 亦可），并写明 `Boston, MA + field`、非逗号双学位、冠词短语、`MA, MA` 链等本轮残余边界；`check_docs_consistency.py` 本身不校验数字计数，计数由 collect 与人工核对共同保证。

## 4. 证据矩阵

| 规则来源 | 文件/区域 | 验证方式 | 实际结果 | 结论 |
| --- | --- | --- | --- | --- |
| 用户复评要求 §1 基线与范围 | `git` tag/commit/工作树/三文件 diff | tag 解引用、远端 `ls-remote`、`git diff --name-status/--numstat`、删行/skip/xfail 扫描、敏感文件扫描 | tag→`0fe7896`，origin/main 与远端一致；仅 3 文件 `M`；测试删行 0、新增 skip/xfail 0；无敏感文件入库；工作树初始仅 `candidate-2-plan-and-acceptance.md` 未跟踪 | 通过 |
| 用户复评要求 §1 README 与 collect | `README.md:30,35,101,299,344,686` | 旧/新 README 对比；`pytest --collect-only -q -o addopts=""` | 6 处 `732 passed`→`737 passed`（仅此 6 行变化）；`737 tests collected in 0.99s`（2.78s，rc=0） | 通过 |
| 用户复评要求 §2 定向 | `tests/test_evidence_v2_p0.py` | `.venv/Scripts/python.exe -m pytest tests/test_evidence_v2_p0.py -o addopts="" -q` | `63 passed in 1.37s`，rc=0，wall 2.84s（首次复跑 `63 passed in 1.62s`，wall 3.14s） | 通过 |
| 用户复评要求 §2 全量 | 全仓库测试 | 干净重跑：`TEMP=... TMP=... TMPDIR=... .venv/Scripts/python.exe -m pytest -o addopts="" -q` | `737 passed, 1 warning in 188.39s (0:03:08)`，`PYTEST_RC=0`；唯一 warning 为既有 `fitz FutureWarning`。说明：首次运行（`189.44s`）出现 `1 failed, 736 passed`，因工作区临时出现外部 `.tmp_eval_hr` 触发 `test_repo_hygiene_no_absolute_paths_or_tracked_secrets`；该目录会前不存在、11:09:21 前被清理，干净重跑通过 | 通过 |
| 用户复评要求 §2 文档守卫 | `scripts/check_docs_consistency.py` | `.venv/Scripts/python.exe scripts/check_docs_consistency.py`；临时副本改坏 S4 标题再做负向检验 | 正常仓库：`PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）`，0.16s，rc=0；临时副本改“S4 待启动”：`FAIL: 2 处文档口径漂移`（禁止残留 `S4 待启动` + S4 TOC/标题状态未同步），rc=1，临时副本已删除 | 通过 |
| 用户复评要求 §2 diff-check | 工作树/候选范围 | `git diff --check a24921a..0fe7896`; `git diff --check` | 均 rc=0（0.12s / 0.10s） | 通过 |
| 用户复评要求 §3 KILL | 临时副本（`git archive HEAD` + 父 `a24921a` 的 `app/skills/scenario1.py`） | 在临时副本运行 `pytest tests/test_evidence_v2_p0.py -o addopts="" -q -p no:cacheprovider` | `4 failed, 59 passed in 3.03s`，rc=1，wall 5.48s；失败为 `test_candidate6_residual_ma_never_fail_open_direct_matches` 及 3 个 profile 参数化用例（`硕士-quotes0-unknown`、`本科-quotes1-bachelor`、`硕士-quotes2-master`）；第 4 个参数化用例在父提交通过 | 通过 |
| 用户复评要求 §4 残余 MA 变体 | `app/skills/scenario1.py:442-502`；独立探针 | 直接匹配与 profile 双路径，覆盖 `Bachelor of Science- MA`、`– MA`、`— MA`、`: MA`、`\| MA`、`(Hons) MA`、`) MA`、`\nMA`、`BS Computer Science: MA`、`BS Computer Science.MA`、`B.Sc. MA`、`Science\xa0MA`、全角/CJK/零宽空白变体 | Bachelor/BS 变体：候选 `BACHELOR=True, MASTER=False`（父 `MASTER=True`）；profile 声称硕士 → `unknown, unverified=["degree_level"]`，声称本科 → `bachelor, unverified=[]`。裸变体（`: MA`、`\| MA`、`(Hons) MA`、`) MA`、`\nMA`、`\tMA`、`.MA`、`, MA`、`Science\xa0MA`）直接匹配全 False（父 `MASTER=True`）；裸 ` MA`/`\nMA` 的 profile 边界见 P2-3 | 通过 |
| 用户复评要求 §4 冻结正例/负例 | 独立探针 + 定向测试 | 直接与 profile 双路径 | `MA Linguistics`、`MA in Economics`、`MA Digital Media`、`BA, MA`、`MA, Boston, MA` → 硕士=True、本科=False；profile 声称硕士 master/[]。`BA (Hons), MA`、`B.A. (Hons), MA` → 本科=True、硕士=False；`B.E., MA` → 全 False | 通过 |
| 用户复评要求 §4 P2-01 恢复 | 独立探针 + 定向测试 | 直接与 profile 双路径 | `2018. MA Economics`、`2018 / MA Economics`、`2018; MA Economics`、`Economics (MA)`、`Digital Media (MA)`、`Computer Science (MA)`、`2018. MA Linguistics`、`2018. MA History` → 候选硕士=True、本科=False（父硕士=False）；profile 硕士 master/[]，本科 unknown+`["degree_level"]` | 通过 |
| 用户复评要求 §4 新误伤/漏拦-fail-open | `app/skills/scenario1.py:452-454` | 独立探针对比父/候选 + profile | `Bachelor of Science, Boston, MA Arts and Sciences`、`BS, Boston, MA Economics` 等父本科 True/硕士 False，候选硕士 True/本科 False，profile 硕士被接受 → 见 P0-1 | 未通过 |
| 用户复评要求 §4 新误伤/漏拦-双学位 | `app/skills/scenario1.py:375,456-459` | 独立探针对比父/候选 + profile | `BA/MA`、`BS/MA`、`BSc/MA`、`BA / MA`、`BA & MA`、`BA + MA`、`BA; MA`、`BA-MA`、`BA (MA)`、`BA，MA`、`BA MA`、`BS MA`、`BSc MA` 候选仅本科/False，父硕士 True → 见 P1-1 | 未通过 |
| 用户复评要求 §4 新误伤/漏拦-冠词与动词 | `app/skills/scenario1.py:399-405` | 独立探针对比父/候选 + profile | `I hold an MA`、`awarded an MA`、`with an MA` 等候选全部 False、profile 硕士 unknown，父硕士 True → 见 P1-2 | 未通过 |
| 用户复评要求 §4 新误伤/漏拦-多 MA | `app/skills/scenario1.py:368-372,456-459` | 独立探针对比父/候选 + profile | `Boston, MA, MA`、`Cambridge, MA, MA 02139`、`BS Computer Science, MA, MA`、`Bachelor of Science, Boston, MA, MA`、`Bachelor of Science, MA, MA` 候选硕士 True；父分别为 False/本科 True 硕士 False → 见 P1-3 | 未通过 |
| 用户复评要求 §5 文档与边界 | `README.md`、`docs/reviews/evidence-v2-real-schema-signoff-001.md` | 人工核对标题/TOC/S4 状态；`check_docs` 正/负向；diff 行对比 | README 737、TOC 与 S4 标题一致；signoff 仍为候选-5（732/58）未记录候选-6；建议见 P2-4 | 变更请求 |
| 用户复评要求 §4 用户点名探针（其余） | 独立探针 | 直接匹配/profile | `Bachelor of Arts, MA`、`Bachelor of Science MA` → 本科=True/硕士=False；`Master of Science, MA`、`B.A., MA`、`M.A., MA`、`MA, Boston, MA`、`I hold MA`、`awarded MA`、`and MA`、`MA in Economics`、`BA,MA`、`BSc, MA`、`M.A.` → 硕士=True；`Boston, MA`、`Cambridge, MA 02139`、`MA.`、`MA. Economics`、`MA. in Economics`、`2018. MA`、`Computer Science MA` → 全 False；`MA` 单独称硕士=True（冻结设计）；`本科 MA` 本科 True；`硕士 MA` 硕士 True；`Bachelor of Science（MA）` 本科 True/硕士 False | 通过（除已列 P0/P1；既有 `MA.` 边界见 P2-1） |
| 用户复评要求 §4 实现边界审阅 | `app/skills/scenario1.py:365-502` | 逐行读 `_US_STATE_MA_TOKEN_RE`、`_ma_is_degree_context`、`_ma_in_field_parens`、`_strip_us_state_ma` | 确认无左邻吞并掉字母数字/右括号、无相邻标记重叠恢复问题；但发现 `MA` 在双学位集合、原始 `left` 读取代剥离前缀、右邻字段词先于左语境判定等边界，已分别列 P0-1/P1-1/P1-3 | 未通过 |
| 真实端到端边界 | 全仓库 | 仅静态/自动化；未读 `.env`、未启动/连接真实服务、未调用真实 LLM | 真实 `.env` + 用户真实简历 E2E、真实浏览器 E2E、真实外部服务（DeepSeek/Redis/MinIO/Milvus/BGE）、模型质量/时延/token 均未执行 | 未验收 |

### 4.1 独立语义探针明细（期望 vs 实际，候选/父提交）

探针通过临时脚本直接调用 `app.skills.scenario1._degree_quote_matches`、`_strip_us_state_ma`、`_build_verified_profile`；候选与父提交分别运行（父提交使用临时副本隔离 `sys.path`），临时文件已删除。表中 `B/M/D` 表示 bachelor/master/doctorate 直接匹配结果，`pm` 表示 profile 声称硕士的结果。

| 探针 | 期望 | 候选实际 | 父提交实际 | 判定 |
| --- | --- | --- | --- | --- |
| `Bachelor of Science- MA`、`– MA`、`— MA`、`: MA`、`\| MA`、`(Hons) MA`、`) MA`、`\nMA`、`\r\nMA`、`\tMA`、`, MA`、`,, MA`、`.MA`、`Science\xa0MA`、`Bachelor of Science：MA`、`Bachelor of Science，MA`、`Bachelor of Science　MA`、`Bachelor of Science\u200bMA`、`Bachelor of Science\u202fMA`、`Bachelor of Science-MA`、`–MA`、`—MA` | 硕士 False、本科 True；profile 硕士 unknown + unverified | B=1,M=0；`pm=unknown/["degree_level"]`（Bachelor 类） | 父 M=1；候选已修 | 通过 |
| `BS Computer Science: MA`、`BS Computer Science.MA`、`BS Computer Science \| MA`、`BS Computer Science (Hons) MA`、`BS Computer Science) MA`、`BS Computer Science\nMA`、`B.Sc. MA`、`B.Sc.  MA` | 硕士 False、本科 True；profile 硕士 unknown | B=1,M=0；`pm=unknown/["degree_level"]` | 父 M=1 | 通过 |
| 裸残余 `: MA`、`\| MA`、`(Hons) MA`、`) MA`、`\nMA`、`\tMA`、`.MA`、`, MA`、`Science\xa0MA`、` MA`、`  MA` | 直接匹配全 False；不得 fail-open | 直接 B=0,M=0,D=0；`pm` 对 ` MA`/`\nMA` 为 master/[]（P2-3），余为 unknown+unverified | 父 M=1 | 通过（边界见 P2-3） |
| `MA`、`Ma`、`ma` 单独 | 作为学位语境（冻结设计）硕士 True | B=0,M=1；`pm=master/[]`；`本科 MA` 与 `硕士 MA` 分别正确 | 父同 | 通过 |
| 冻结正例 `MA Linguistics`、`MA in Economics`、`MA Digital Media`、`BA, MA`、`MA, Boston, MA` | 硕士 True、本科 False；profile 硕士 master/[] | B=0,M=1；`bm=master/[]`（本科 unknown+unverified） | 父同 | 通过 |
| 冻结负例 `BA (Hons), MA`、`B.A. (Hons), MA` | 本科 True、硕士 False | B=1,M=0；profile 硕士 unknown+unverified | 父同 | 通过 |
| 冻结负例 `B.E., MA` | 全 False（保守） | B=0,M=0,D=0；strip 成 `B.E`（P2-2） | 父同 | 通过 |
| P2-01：`2018. MA Economics`、`2018 / MA Economics`、`2018; MA Economics`、`Economics (MA)`、`Digital Media (MA)`、`Computer Science (MA)`、`2018. MA Linguistics`、`2018. MA History` | 硕士 True、本科 False；profile 硕士 master/[] | B=0,M=1；`pm=master/[]`、`pb=unknown/["degree_level"]` | 父 B=0,M=0 | 通过 |
| `2018. MA`（无领域词） | 保守 fail-closed | B=0,M=0；strip `2018` | 父 B=0,M=0 | 通过 |
| `Bachelor of Arts, MA`、`Master of Science, MA` | 本科/硕士各自正确，不误升硕 | 前者 B=1,M=0，后者 B=0,M=1 | 父同 | 通过 |
| `B.A., MA`、`M.A., MA`、`BA,MA`、`BSc, MA`、`MA, Boston, MA` | 双学位/硕士语境保留硕士 | B=0,M=1 | 父同 | 通过 |
| `Boston, MA`、`Cambridge, MA 02139`、`Economics, Boston, MA`、`Economics, MA` | 地址/州名语境 fail-closed | B=0,M=0,D=0；strip 去除 MA | 父同 | 通过 |
| `I hold MA`、`awarded MA`、`and MA`、`I hold an MA in Economics`、`awarded an MA in Economics`、`MA in Economics`、`MA Economics, Boston, MA`、`MA in Economics, Boston, MA`、`M.A. in Economics, Boston, MA` | 硕士语境保留 | B=0,M=1 | 父同 | 通过 |
| `Bachelor of Science MA`、`Computer Science MA` | 保守/仅本科，不能误升硕 | `Bachelor of Science MA` B=1,M=0；`Computer Science MA` B=0,M=0 | 父同 | 通过 |
| `MA.`、`MA. Economics`、`MA. in Economics` | 既有行为，本轮不变 | B=0,M=0 | 父 B=0,M=0 | 通过（既有 P2-1） |
| `M.A.`、`M.A. Economics`、`M.A. in Economics` | 硕士 True | B=0,M=1 | 父同 | 通过 |
| 全角/中文/零宽：`Bachelor of Science（MA）`、`本科 MA`、`硕士 MA`、`Economics ((MA))`、`（MA）`、`（MA`、`MA）`、`MA， Economics`、`MA：Economics` | 残余变体 fail-closed；中文硕士/本科正确；嵌套括号稳定 | `Bachelor of Science（MA）` B=1,M=0（残留 `）`）；`本科 MA` B=1；`硕士 MA` M=1；`Economics ((MA))` M=1；`（MA）`/`（MA`/`MA）` 全 False；`MA， Economics`/`MA：Economics` M=1 | 父同类多数相同（残余符号除外） | 通过（残留见 P2-2） |
| `BA/MA`、`BA / MA`、`BA & MA`、`BA + MA`、`BA; MA`、`BA - MA`、`BA-MA`、`BA (MA)`、`BA，MA`、`BS/MA`、`BSc/MA`、`BA MA`、`BS MA`、`BSc MA` | 常见双学位/衔接硕士保持硕士 True | B=1,M=0；profile 硕士 unknown+unverified | 父 B=0,M=1（硕士） | 未通过（P1-1） |
| `B.A./M.A.`、`B.S./M.A.`、`BSc./M.A.`、`BA / M.A.`、`MA/PhD`、`BA/PhD` | 带点缩写/博士标记保持既有结果 | `B.A./M.A.` 等 M=1；`MA/PhD`、`BA/PhD` D=1,M=0 | 父同 | 通过 |
| `I hold an MA`、`awarded an MA`、`with an MA`、`has an MA`、`completed an MA`、`received an MA`、`obtained an MA`、`the MA`、`studied MA`、`graduated MA`、`graduated with an MA`、`and an MA`、`or an MA` | 自然表述保持硕士 | B=0,M=0；profile 硕士 unknown+unverified | 父 M=1（已逐条核对的 `I hold an MA`、`awarded an MA`、`with an MA` 为 M=1） | 未通过（P1-2） |
| `Boston, MA Economics`、`Boston, MA Arts`、`Boston, MA History`、`Boston, MA Health`、`Boston, MA Science`、`Cambridge, MA Computer Science`、`Bachelor of Science, Boston, MA Economics`、`Bachelor of Science, Boston, MA Arts and Sciences`、`BS Computer Science, Boston, MA Data Science`、`BS, Boston, MA Economics`、`Bachelor of Science, Boston, MA Arts` | 地址语境 fail-closed/保持本科 | B=0,M=1（Bachelor/BS 类 B=0,M=1）；profile 硕士 master/[] | 父 B=0,M=0 或 B=1,M=0 | 未通过（P0-1） |
| `Boston, MA, MA`、`Cambridge, MA, MA 02139`、`BS Computer Science, MA, MA`、`Bachelor of Science, Boston, MA, MA`、`Bachelor of Science, MA, MA` | 地址/多 MA 链 fail-closed/仅本科 | B=0,M=1；strip 后残留 `Boston, MA` 或 `Bachelor of Science, MA` | 父 B=0,M=0 或 B=1,M=0 | 未通过（P1-3） |
| `Bachelor of Science ((Hons)) MA`、`((Hons)) MA`、`Bachelor of Science (MA`、`Bachelor of Science MA)`、`Bachelor of Science (Hons MA)`、`MA/MA`、`MA, MA`、`MA; MA`、`MA & MA`、`M.A. MA` | 残余变体不 fail-open；纯多 MA 学位语境保持硕士 | `Bachelor...` 类 B=1,M=0；`MA, MA`/`MA/MA`/`MA; MA`/`MA & MA`/`M.A. MA` M=1 | 父同或父 M=1 残余 | 通过 |

## 5. 未验收边界

- **真实 `.env` + 用户真实简历端到端**：未验收（本轮明确禁止读取 `.env`/密钥、不得调真实 LLM；未运行 `app.cli demo/screen` 的真实模式）。
- **真实浏览器 E2E / UI**：未验收（本候选未改 UI；未启动 Playwright/浏览器/8000 服务）。
- **真实外部服务**：DeepSeek、Redis、MinIO、Milvus、BGE 等真实链路均未验收（仅自动化测试中的隔离/Mock 契约路径）。
- **模型质量、时延、token 指标**：未验收（未调用真实模型，无端到端数字）。
- **S4 真实抽查**：按 README 与签收文档口径仍属“真实 E2E 未验收”；本轮仅完成自动化复评。
- **人工 golden/统计指标**：按用户 m06813 口径 36 份 golden/schema 本轮不改，6–8 份人工标注与统计指标未验收。

## 6. 工作树清理说明

- 本轮在仓库根临时创建并已全部删除：`.review005-probe.py`、`.review005-cand.json`、`.review005-parent.json`、`.review005-err.txt`、`.review005-parent-err.txt`、`.review005-tmp/`（父提交 KILL 与探针隔离副本）。
- 首次全量测试期间根目录曾出现外部临时目录 `.tmp_eval_hr/`（非候选代码、会前 `git status` 不存在，首次运行因此触发 hygiene 测试失败；11:09:21 前已不存在）；干净重跑全量 737 passed。
- 未改动任何受跟踪业务代码/测试/配置/README/tag；未 commit/push；未读取 `.env`。最终受跟踪树无 diff，`git status --porcelain` 仅应有 `?? candidate-2-plan-and-acceptance.md`（既有未跟踪，非本候选）与本报告 `?? docs/reviews/evidence-v2-real-schema-review-005.md`（允许写入的唯一文件）；`pytest-of-*`、`__pycache__`、`.pytest_cache` 为既有/忽略缓存，未纳入交付。
