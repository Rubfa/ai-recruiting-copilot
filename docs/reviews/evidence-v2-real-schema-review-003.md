# 证据 v2 真实模式候选-3 独立复评（review-003）

- 复评对象：`evidence-v2-real-schema-candidate-3` → `645aca5b71d1387ab68f674d3a87758a0b79390d`（父 `008a242c55bdaf49238cbecb4bf21dd2109f621f`，提交 `fix(evidence-v2): 修正州名 MA 边界与英文硕士词表并明确 JD 必答项标签`）
- 复评者：独立评估者（全新上下文、无旧评审结论；只依据当前仓库与本次独立实测；作者自报数字全部重新核验）
- 复评日期：2026-12-21
- 复评范围：`008a242..645aca5` 范围/diff 诚信；冻结资产与禁改路径；独立门禁（全量 pytest、定向测试、文档一致性、diff check、前端 typecheck/build）；独立探针（含新测试回归敏感性）；P2/P3 逐项复核；真实 `.env` 端到端状态。
- 写域：仅新增本报告与 `data/_eval_c3_tmp/`（探针/日志/临时副本，结束清理）；未改代码/测试/配置/README/`.env`；未 commit/push/tag；未触碰 8000 服务；未发起真实 LLM 调用。
- **建议结论：变更请求（不建议候选-3 通过/签收）。** 自动化门禁与范围审计通过（P0=0、未发现新引入 P1）；但候选-3 声称修复的 **P2 州名 `MA` 边界未闭合**：无城市或学位字段词紧邻 `, MA` 的形式（如 `Bachelor of Science, MA`、`BS Computer Science, MA`、裸 `, MA`）仍把本科引文判成硕士，profile 级可 **fail-open 成硕士且 `unverified=[]`**，与本次验收探针“硕士字段时必须 fail-closed”直接冲突；另 **真实 `.env` + 用户真实简历端到端仍未验收**（缺路径与费用授权）。P3 英文词表/注释、P2 README 计数、UI 文本标签项通过（`MA Linguistics` 存在探针口径与既有契约冲突，单列非阻塞发现待 Lead 裁决）。

## 1. 基线核验

| 项 | 独立观察 | 结论 |
|---|---|---|
| 分支 / HEAD | `git rev-parse --abbrev-ref HEAD` = `main`；`git rev-parse HEAD` = `645aca5b71d1387ab68f674d3a87758a0b79390d` | 通过 |
| 远端一致 | `git ls-remote origin refs/heads/main` = `645aca5b71d1387ab68f674d3a87758a0b79390d` | 通过 |
| 父提交 | `git rev-parse 645aca5^` = `008a242c55bdaf49238cbecb4bf21dd2109f621f` | 通过 |
| 附注 tag | `git cat-file -t evidence-v2-real-schema-candidate-3` = `tag`；tag 对象 `0695b91a0751a770cfb1a4037c4115764bb0bd7b`，peel 后 = `645aca5b71d1387ab68f674d3a87758a0b79390d`；tag 说明：`evidence-v2 real schema candidate 3: P2/P3 fixes (state MA, English master, UI label)` | 通过 |
| 工作树（复评前） | `git status --short` 仅 `?? candidate-2-plan-and-acceptance.md`（本地计划稿，未入库）；无其他未跟踪/修改文件 | 通过 |

## 2. 范围、diff 与诚信审计

`git show --stat 645aca5` 实测：**6 files changed, 168 insertions(+), 23 deletions(-)**，与作者范围声明一致。

```text
 README.md                               | 12 ++---
 app/domain/resume_evidence.py           |  2 +-
 app/skills/scenario1.py                 | 68 +++++++++++++++++++++---
 tests/test_evidence_v2_p0.py            | 91 +++++++++++++++++++++++++++++++++
 web/src/views/QuestionSetDetailView.vue | 14 ++---
 web/src/views/QuestionSetsView.vue      |  4 +-
 6 files changed, 168 insertions(+), 23 deletions(-)
```

numstat：`README 6/6`、`resume_evidence 1/1`、`scenario1 61/7`、`test_evidence_v2_p0 91/0`、`QuestionSetDetailView 7/7`、`QuestionSetsView 2/2`。

| 审计项 | 观察 | 结论 |
|---|---|---|
| 冻结模板 | `app/skills/assets/resume-template-v1.json` 在 `008a242` 与 `645aca5` 均为 7557 B、sha256 `559f489624ea992e4fbf671d5949e9812ae77858819b46e1b2a9d4d9d7585b80`；`git diff 008a242..645aca5 -- app/skills/assets/resume-template-v1.json` 无输出 | 通过 |
| 禁改路径 | `git diff --name-only 008a242..645aca5` 只有上述 6 个文件；未触及 `config/**`、`web/e2e/**`、`tests/fixtures/**`、golden、`app/skills/assets/**`、schema、engine/graph、16 节点/23 边与评分公式所在文件 | 通过 |
| 测试诚实性 | `tests/test_evidence_v2_p0.py` 仅 `+91/-0`，无删/改旧断言；diff 新增行中无 `skip`/`xfail`；新增 2 个测试函数（`:695` 非参数化 + `:768` 参数化 8 例，共 9 个 pytest 项、文件内 32+8 组 case 断言）；全量 702→711（+9）一致 | 通过 |
| 密钥/PII | `git ls-files` 仅见 `.env.example`，无 `.env` 入库；diff 新增行中与 `.env`/key/secret 相关的匹配仅为 README 既有隐私口径文字（“不读/打印 `.env`”），非凭据；测试/文档新增内容仅为合成字符串（`候选人`、`Ms. Zhang` 等），无真实简历 PII；未读取/打印 `.env` 内容或 API Key | 通过 |
| UI 文本改动 | 两个 Vue 文件 diff 仅注释、用户可见文案、`placeholder` 与 `title` 提示；无 script 逻辑/API/DTO/路由/`props`/`emits`/`data-testid` 改动，不改接口与结构 | 通过 |

## 3. 独立门禁：原始命令与观察结果

全部命令由复评者独立运行；临时日志位于 `data/_eval_c3_tmp/logs/`（结束前清理）。

| 门禁 | 原始命令 | 原始结果摘要 | 结论 |
|---|---|---|---|
| 全量 pytest | `.venv/Scripts/python.exe -m pytest -q -o addopts=""` | `711 passed, 1 warning in 208.63s (0:03:28)`；墙钟 `ELAPSED=212s`；`RC=0`；唯一 warning 为既有 `fitz` FutureWarning（`tests/test_parser_m1.py`）；0 failed / 0 skipped | **通过** |
| 定向测试（工作树） | `.venv/Scripts/python.exe -m pytest -q -o addopts="" tests/test_evidence_v2_p0.py` | `37 passed in 2.12s`，`RC=0` | **通过** |
| 测试收集数 | `.venv/Scripts/python.exe -m pytest --collect-only -q -o addopts=""` | `711 tests collected in 0.97s`，与全量/README 一致 | **通过** |
| 文档一致性 | `.venv/Scripts/python.exe scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）`，`RC=0` | **通过** |
| 空白/冲突检查 | `git diff --check`；`git diff --check 008a242..645aca5` | 均无输出，`RC=0` | **通过** |
| 前端 typecheck | `cd web && npm run typecheck` | `vue-tsc --noEmit -p tsconfig.json`，`TYPECHECK_RC=0` | **通过** |
| 前端 build | `cd web && npm run build` | `vue-tsc --noEmit -p tsconfig.json && vite build`；`✓ built in 696ms`；`BUILD_RC=0`；仅 chunk 体积 warning（`index-o_ttMzJk.js 1,044.47 kB`，既有非阻塞构建提示）；`web/dist` 为 `.gitignore:20:web/dist/` 忽略的未跟踪构建产物，`git status --short` 无跟踪文件变化 | **通过** |

干净归档临时副本：`git archive --format=tar 645aca5` 解包到 `data/_eval_c3_tmp/archive-c3`（392 个跟踪文件，解包 392 个文件，0 缺失）；在副本内运行 `tests/test_evidence_v2_p0.py` 得 `37 passed in 2.02s`。仅验证该定向文件，archive 内全量 711 未重跑（全量证据来自工作树）。

## 4. 独立探针（100 项，含原始失败输出）

- 探针：`data/_eval_c3_tmp/probe_c3.py`（独立编写，未调用作者脚本）；结果 JSON：`data/_eval_c3_tmp/probe_results.json`；日志：`data/_eval_c3_tmp/logs/probe.log`；输入均为合成字符串，不含真实简历/PII。
- 原始汇总：`SUMMARY {"counts": {"A_state_ma_bachelor_quote": {"total": 14, "fail": 4}, "A_state_ma_bare_location": {"total": 3, "fail": 1}, "A_state_ma_master_quote": {"total": 16, "fail": 0}, "B_recall": {"total": 11, "fail": 0}, "C_reject": {"total": 12, "fail": 0}, "C_reject_spec_conflict": {"total": 1, "fail": 1}, "D_grade_mismatch": {"total": 8, "fail": 0}, "E_profile": {"total": 34, "fail": 6}, "E_profile_spec_conflict": {"total": 1, "fail": 1}}, "total": 100, "failures": 13}`
- 失败构成：**11 项州名 `MA` 边界残留**（4 项直接匹配 + 1 项裸 `, MA` + 6 项 profile）+ **2 项 `MA Linguistics` 探针口径冲突**。

| 探针组 | 总项 | 失败 | 说明 |
|---|---:|---:|---|
| A 州名 MA：本科引文（有城市） | 14 | **4** | 有城市的 10 项全部通过（`Bachelor of Science, Boston MA` / `Boston, ma` / `boston ma` / `Boston,ma` / `Boston, MA` 及 `BS Computer Science, ...` 均 `bachelor=True, master=False`）；失败 4 项均**无城市或紧邻学位字段词**：`Bachelor of Science, MA`、`Bachelor of Science, , MA`、`Bachelor of Science , MA`、`BS Computer Science, MA`，实际均 `bachelor=False, master=True` |
| A 州名 MA：裸地点 | 3 | **1** | `Boston, MA`、`Boston MA` 通过（两者均拒绝）；裸 `, MA` 失败：`bachelor=False, master=True` |
| A 州名 MA：硕士引文 | 16 | 0 | `MSc/MS/MA in Economics/Master of Science` 配 `Boston, MA`/`Boston MA`/`Boston, ma`/`boston ma`/`Boston,ma` 全部 `master=True, bachelor=False`；`MA in Economics`、`I hold MA in Economics`、`BA, MA`、`MA, Boston, MA` 学位语境保留正常 |
| B 英文词表/带点缩写召回 | 11 | 0 | `Master of Teaching`/`Computing`/`Data Analytics`/`Information Systems`/`Cybersecurity`/`Artificial Intelligence`/`Business Analytics` 命中硕士；`MS. Computer Science`、`MS. in Computer Science`、`MS. Data Science` 命中硕士；`BS. Computer Science` 命中本科 |
| C 非学历/误命中拒绝 | 12 | 0 | `MS Office`/`MS Office specialist`、`Master data`/`Master data management and ETL pipelines`、`postdoctoral`/`postdoctoral researcher`、`Ms.`/`Ms. Zhang's contact`、`Master of Ceremonies`/`Master of Ceremonies for campus event`、`associate professor at university`、`database administration` 全部拒绝 |
| D 等级不一致 | 8 | 0 | 硕士声称+本科引文、本科声称+`MSc`、博士声称+`MSc`、本科+`PhD`、硕士+`Bachelor of Science, Boston MA`、本科+`MSc in ..., Boston, MA`、本科+`Master of Teaching` 全部 `False`（保持 fail-closed） |
| E profile 级（`_build_verified_profile`） | 34 | **6** | 本科/硕士 + `Boston ...` 五类州名变体、`MSc`、`MS.`、`BS.`、`Master of Teaching`、`MS Office`/`Master data`/`postdoctoral`/`Ms.`/`Master of Ceremonies`、学历不一致、`Boston, MA`/`Boston MA` 地点引文等 28 项通过；6 项失败见下 |
| 口径冲突项（另计 2 项） | 2 | **2** | `MA Linguistics`：直接匹配 `MASTER=True, BACHELOR=False`；profile 硕士+引文被接受为 `master`、`unverified=[]`、`education_count=1`。与 Lead 探针“拒绝”口径不一致，但与既有契约一致（见 4.3） |

### 4.1 州名 `MA` 残留的原始失败输出

```text
[FAIL] A_state_ma_bachelor_quote | Bachelor of Science, MA | expected={'bachelor': True, 'master': False} | actual={'bachelor': False, 'master': True, 'stripped': 'Bachelor of Science, MA'}
[FAIL] A_state_ma_bachelor_quote | Bachelor of Science, , MA | expected={'bachelor': True, 'master': False} | actual={'bachelor': False, 'master': True, 'stripped': 'Bachelor of Science, , MA'}
[FAIL] A_state_ma_bachelor_quote | Bachelor of Science , MA | expected={'bachelor': True, 'master': False} | actual={'bachelor': False, 'master': True, 'stripped': 'Bachelor of Science , MA'}
[FAIL] A_state_ma_bachelor_quote | BS Computer Science, MA | expected={'bachelor': True, 'master': False} | actual={'bachelor': False, 'master': True, 'stripped': 'BS Computer Science, MA'}
[FAIL] A_state_ma_bare_location | , MA | expected={'bachelor': False, 'master': False} | actual={'bachelor': False, 'master': True, 'stripped': ', MA'}
[FAIL] E_profile | 硕士 + Bachelor of Science, MA | expected={'degree_level': 'unknown', 'unverified': ['degree_level']} | actual={'degree_level': 'master', 'unverified': []}
[FAIL] E_profile | 本科 + Bachelor of Science, MA | expected={'degree_level': 'bachelor', 'unverified': []} | actual={'degree_level': 'unknown', 'unverified': ['degree_level']}
[FAIL] E_profile | 硕士 + Bachelor of Science, , MA | expected={'degree_level': 'unknown', 'unverified': ['degree_level']} | actual={'degree_level': 'master', 'unverified': []}
[FAIL] E_profile | 本科 + Bachelor of Science, , MA | expected={'degree_level': 'bachelor', 'unverified': []} | actual={'degree_level': 'unknown', 'unverified': ['degree_level']}
[FAIL] E_profile | 硕士 + , MA | expected={'degree_level': 'unknown', 'unverified': ['degree_level']} | actual={'degree_level': 'master', 'unverified': []}
[FAIL] E_profile | 硕士 + BS Computer Science, MA | expected={'degree_level': 'unknown', 'unverified': ['degree_level']} | actual={'degree_level': 'master', 'unverified': []}
```

### 4.2 根因与影响

- 位置：`app/skills/scenario1.py:360-363` `_US_STATE_MA_RE` 要求 `MA` 前必须紧邻 `[A-Za-z]{2,}` 的词；`:365-376` `_US_STATE_MA_EXCLUDE_BEFORE` 又把 `science`/`computer` 等学位字段词列为“不剔除”；`:384-395` `_strip_us_state_ma` 因此对 `Bachelor of Science, MA`（前词 `Science` 被排除）、`BS Computer Science, MA`（前词 `Science`）、裸 `, MA`（无城市词）均原样保留。
- 随后 `app/skills/scenario1.py:319` 裸 `MA` 模式命中 `MA`（rank 4），与 `bachelor`（rank 3）取最高 rank；`_degree_quote_matches`（`:398-414`）判定“最高学历 == 声称等级”，于是硕士声称配本科引文返回 `True`；`_build_verified_profile`（`:524-535`）直接采信为 `degree_level=master`、`unverified=[]`、`education_count=1`——**fail-open**。
- 影响：有城市写法（本轮新增测试覆盖的 `Boston MA`/`Boston, ma`/`boston ma`/`Boston,ma`/`Boston, MA`）已修复；但无城市/学位字段词紧邻 `, MA` 仍可让本科声明被降 `unknown`（进人工）、硕士声明被误升 `master`（绕开 fail-closed）。这属于既有 P2 州名边界的**残留未闭合**，未发现候选-3 新引入的 P0/P1。
- 新增测试覆盖缺口：`tests/test_evidence_v2_p0.py:695` 与 `:755-784` 只覆盖带城市 `Boston ...` 的州名变体，未覆盖 `Bachelor of Science, MA`、`BS Computer Science, MA`、裸 `, MA`。

### 4.3 `MA Linguistics` 探针口径冲突（非阻塞发现，待 Lead 裁决）

```text
[FAIL] C_reject_spec_conflict | MA Linguistics | expected={'bachelor': False, 'master': False, 'note': 'Lead 探针口径要求拒绝'} | actual={'bachelor': False, 'master': True, 'note': '既有 test:664 接受 MA Digital Media；裸 MA 规则一致命中'}
[FAIL] E_profile_spec_conflict | 硕士 + MA Linguistics | ... | actual={'degree_level': 'master', 'unverified': [], 'education_count': 1, 'rejected_quotes': []}
```

- 既有测试 `tests/test_evidence_v2_p0.py:664` 明确期望 `(DegreeLevel.MASTER, "MA Digital Media", True)`；裸 `MA` 规则（`app/skills/scenario1.py:319`）在本候选与父提交中均未改动，因此 `MA Linguistics` 被判硕士是既有契约行为，**不是候选-3 引入的回归**。
- 若按 Lead 探针字面口径要求拒绝 `MA Linguistics`，会与既有 `MA Digital Media` 断言/裸 `MA` 规则冲突，需要 Lead 明确口径（拒绝所有 `MA <field>`？还是仅拒绝非学位上下文？）后再改，不能由复评自行放宽/收紧。

### 4.4 新增测试回归敏感性验证（只读临时副本）

- 在 `data/_eval_c3_tmp/archive-c3`（`git archive 645aca5` 解包，不触碰仓库）把 `app/skills/scenario1.py` 替换为父提交 `008a242` 版本（`git hash-object` = `a2a1822e083989fad047f53f4a606dd0f38c2d85`，与 `git rev-parse 008a242:app/skills/scenario1.py` 一致）。
- 运行 `tests/test_evidence_v2_p0.py`：原始结果 **`7 failed, 30 passed in 1.99s`**；失败包括 `test_degree_quote_matches_us_state_ma_boundaries_and_extra_recall` 及参数化 `test_build_verified_profile_us_state_ma_never_fail_open` 的 6/8 例（如 `硕士 + BS Computer Science, Boston MA` 得到 `master != unknown`）。
- 结论：新增测试对已覆盖的 `Boston ...` 州名修复与英文词表修复**确有回归敏感性**（删掉修复即失败）；但不覆盖 4.1 的残留 `, MA` 形式。

## 5. 逐项判定

| 验收项 | 证据 | 实际观察 | 结论 |
|---|---|---|---|
| 范围/diff 诚信、冻结模板、禁改路径 | 第 1–2 节 | 6 文件 +168/-23 与声明一致；模板 sha 不变；配置/e2e/schema/节点边/评分未触及；无删弱断言/skip/xfail；无 `.env`/密钥/PII 入库；UI 仅文本/注释 | **通过** |
| 独立门禁 | 第 3 节 | 全量 711 passed/0 failed/0 skipped（208.63s）；定向 37 passed；check_docs PASS；diff check RC0；typecheck/build RC0 | **通过** |
| P2 州名 `MA` 边界 | 第 4.1–4.2 节；`app/skills/scenario1.py:360-395` | 有城市 5 类变体修复生效且 profile 级 fail-closed；但 `Bachelor of Science, MA`、`BS Computer Science, MA`、裸 `, MA` 仍 fail-open 为硕士（profile 级 `master`、`unverified=[]`），位于 Lead 探针明确列出的 `, MA` 形式 | **未通过（残留 P2）** |
| P3 英文词表/注释 | 第 4 节；`app/skills/scenario1.py:307,327-348,333-354`；`app/domain/resume_evidence.py:57-60` | 指定命中（`Master of Teaching/Computing/Data Analytics`、`MS.`、`BS.` 等）11/11 通过；指定拒绝（`MS Office`/`Master data`/`postdoctoral`/`Ms.`/`Master of Ceremonies`）12/12 通过；注释引用常量 `SLOT_LIST_FIELDS`/`NON_EMPTY_LIST_FIELDS` 在 `resume_evidence.py:63,76` 实际存在；`MA Linguistics` 口径冲突单列 | **通过**（`MA Linguistics` 见非阻塞发现） |
| P2 README 计数 | `README.md:30,35,101,299,344,686` | `当前全量 711 passed` 5 处一致、`当时 699` 历史括注已修正；无 `当前全量 702/699` 残留；`pytest --collect-only` 711；`check_docs_consistency.py` PASS | **通过** |
| UI 标签 | `web/src/views/QuestionSetDetailView.vue`、`QuestionSetsView.vue` diff | “必答项”→“JD 必答项”及说明仅改注释/文案/`placeholder`/`title`；未改接口/结构/脚本；typecheck/build RC0 | **通过**（本轮未做浏览器视觉/E2E 验证） |
| 新 P0/P1/P2 | 范围审计 + 探针 | 未发现新引入 P0=0、P1=0；存在 1 项残留 P2（州名 `MA` 无城市形式 fail-open，属修复目标未闭合） | **P0=0，P1=0，保留 P2** |
| 真实 `.env` + 用户真实简历端到端 | 未执行 | 未提供真实简历/JD 路径与真实 LLM 费用授权；本次未读取 `.env`、未发起真实 LLM 调用、未触碰 8000；**不得以 Mock/自动化替代** | **未验收** |
| 候选-3 是否通过 | 上述合计 | 自动化门禁通过，但 P2 验收探针（`, MA`）失败 + 真实端到端未验收 | **变更请求（不建议通过/签收）** |

## 6. 未验收项

- 真实 `.env` + 用户真实简历 + 真实 JD 的端到端复测未执行、未验收（缺路径与费用授权）；`match-score`、11 维匹配报告、证据回验数量/结果、`total`、错误码与 PII 脱敏边界均未验证。自动化/Mock 契约测试不能替代该验收。
- 真实 LLM 质量、时延、token 成本、重试稳定性未测试（本次零真实 LLM 调用）。
- 浏览器 E2E 与视觉渲染未复跑；UI 项仅以 diff、typecheck、build 验证文本改动，不构成视觉/交互验收。
- 干净 archive 仅重跑 `tests/test_evidence_v2_p0.py`（37 passed）；archive 内全量 711 未重跑（全量证据来自工作树）。
- `data/_eval_c3_tmp/` 在报告完成后清理；临时副本/探针/日志均未入库。

## 7. 结论与下一步建议

1. **不建议候选-3 通过/签收，建议变更请求。**
2. 最小修复方向（非本复评代改）：在 `_strip_us_state_ma` 中补齐无城市/学位字段词紧邻 `, MA` 的州名识别，同时不得误删真实学位语境（`MA in Economics`、`I hold MA`、`BA, MA`、`MA Digital Media` 等既有通过项）；同步补充 `Bachelor of Science, MA`、`BS Computer Science, MA`、裸 `, MA` 的直接匹配与 profile 级回归测试（硕士声称必须 `unknown` + `unverified=["degree_level"]`，本科声称按本科接收）。修复后重跑全量 711+ 与独立探针。
3. 请 Lead 裁决 `MA Linguistics` 探针口径与既有 `MA Digital Media` 契约的冲突；在裁决前不建议为此改动裸 `MA` 规则。
4. 待 Lead 提供真实简历/JD 路径并授权真实 LLM 费用后，按隔离 `--data-dir` 补做真实 `.env` 端到端抽查并脱敏记录，方可解除“真实端到端未验收”边界。
