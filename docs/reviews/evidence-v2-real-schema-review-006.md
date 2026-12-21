# 证据 v2 真实 Schema 候选-7 独立复评（review-006）

- 复评对象：候选-7，commit `d3a603cb92085aa23ea37aad8a23d5f6db8d45e3`（附注 tag `evidence-v2-real-schema-candidate-7` → `3122f0e3caa98b345e5ade1dcab55a81ac3360bd`，解引用 `d3a603c`；父 `6a7e23c2db2c711c5e6e5f1b10b3da19e4889c1b`）。
- 复评时间：2026-12-21（Asia/Shanghai）。
- 评估者：独立评估者，零项目记忆；不采信候选自报或 review-005 的既有结论，全部主张均由本轮命令/探针复现。
- 基线漂移说明：开始复评时 `main = origin/main = d3a603c`；复评过程中（约 11:42）外部并发操作使当前 `main = origin/main = 1595404`（`Merge branch 'main' into feature/hr-resume-viewer`，父 `35d8548` + `d3a603c`）。本报告锁定候选-7 tag `d3a603c` 与其父 `6a7e23c`，未评审合入 `1595404` 的 HR 改动；本人未 commit/push/tag。

## 结论

**变更请求（不通过，不签收）。**

- review-005 指定的 **P0-1、P1-1、P1-2、P1-3 全部关闭**：候选在直接匹配与 profile 两条路径均满足要求，父提交对应失败可被候选新增测试杀死；P2-01/P2-02 与冻结正负例保持通过。
- **但候选-7 新引入 1 项阻塞级学位召回回归（P1-A）**：年份/日期后逗号 + MA 的表述（如 `2018, MA Economics`、`2018, MA in Economics`、`Fall 2018, MA Economics`）在父提交为硕士 `True`，候选-7 被新地址判定误剥离为仅剩年份，直接匹配与 profile 均变成未知/未验证。
- 另发现 2 项**新引入的窄域 fail-open 边界（P2，非阻塞但建议随修）**：`Bachelor of Science, MA/MA`/`Bachelor of Arts, MA/MA` 被误判为硕士；`the MA Department of Health` 等州政府语境因 `the` 无条件保留而误判为硕士。
- 因此未满足“不引入新的学位召回回归 / fail-open”的复评要求，不予签收。

## 基线与改动诚信

| 检查项 | 实际观察 | 结论 |
| --- | --- | --- |
| 候选 commit | `d3a603cb92085aa23ea37aad8a23d5f6db8d45e3`，父 `6a7e23c2db2c711c5e6e5f1b10b3da19e4889c1b` | 通过 |
| tag | `evidence-v2-real-schema-candidate-7` 为附注 tag，解引用 `d3a603c` | 通过 |
| 评估时远端/主分支 | 开始时 `origin/main = main = d3a603c`；复评中漂移为 `1595404`（含候选-7 与 HR 合并） | 基线漂移，见上 |
| 改动范围 | `git diff --name-only 6a7e23c..d3a603c` 仅 `README.md`、`app/skills/scenario1.py`、`tests/test_evidence_v2_p0.py` 3 文件 | 通过 |
| 改动统计 | 3 files changed, 383 insertions(+), 46 deletions(-)：README 12（6+/6-）、scenario1 153（113+/40-）、tests 264+/0- | 通过 |
| 测试增量诚实性 | 测试文件删除行 0；新增 4 个 `test_candidate7_*` 函数（`tests/test_evidence_v2_p0.py:1138/1185/1241/1269`），无新增 skip/xfail，未删除或放宽既有断言 | 通过 |
| 禁改范围 | `git diff --name-only 6a7e23c..d3a603c` 未触及模板/manifest/config/prompt/schema/评分公式/16 节点 23 边/UI | 通过 |
| 敏感内容 | 候选 diff 未包含 `.env`/密钥/PII/本地数据；复评全程未读取 `.env` | 通过 |
| README 计数 | 测试计数 737→741，与 collect-only 的 741 一致 | 通过 |

## 硬门槛原始证据

| 门禁 | 命令 / 环境 | 原始结果 | 结论 |
| --- | --- | --- | --- |
| 收集计数 | `.venv/Scripts/python.exe -m pytest --collect-only -q -o addopts=""` | `741 tests collected in 0.86s`，rc=0 | 通过 |
| 定向测试 | `.venv/Scripts/python.exe -m pytest tests/test_evidence_v2_p0.py -o addopts="" -q -p no:cacheprovider`（主仓库） | `67 passed in 1.55s`，rc=0 | 通过 |
| 全量测试 | 在 `d3a603c` 的 LF 忠实洁净克隆（`git -c core.autocrlf=false clone`；`TEMP/TMP/TMPDIR` 隔离到临时目录）执行 `.venv/Scripts/python.exe -m pytest -o addopts="" -q` | `741 passed, 1 warning in 198.02s`，rc=0 | 通过 |
| 文档一致性 | `.venv/Scripts/python.exe scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）`，rc=0 | 通过 |
| 空白检查 | `git diff --check 6a7e23c..d3a603c` | rc=0，无输出 | 通过 |
| KILL 敏感性 | 隔离克隆中将 `app/skills/scenario1.py` 回退为 `6a7e23c` 版本，保留候选新增测试，运行 `tests/test_evidence_v2_p0.py` | `4 failed, 63 passed in 1.69s`，rc=1；失败项：`test_candidate7_address_context_priority_direct_and_profile`、`test_candidate7_non_comma_double_degree_direct_and_profile`、`test_candidate7_article_and_verb_ma_context_direct_and_profile`、`test_candidate7_multi_ma_chain_direct_and_profile` | 通过 |

环境说明：首次使用默认 Windows `core.autocrlf=true` 克隆跑全量得到 `47 failed, 694 passed`，47 项均为 `PERSONA_TAMPERED`（`config/personas/friendly_hr/persona.md` 与 blob 同为 653 字节 LF，克隆检出成 662 字节 CRLF，manifest 冻结哈希不匹配）；这是仓库 `.gitattributes` 未保护 `config/personas/**` 的既有跨平台检出问题，非候选-7 引入。使用 `-c core.autocrlf=false` 的 LF 忠实克隆后为上述 `741 passed`，全量结论以 LF 克隆为准。

## 独立探针（直接匹配 + profile）

探针脚本在 `d3a603c` 候选克隆与 `6a7e23c` 父克隆分别独立运行，覆盖 review-005 的 P0-1、P1-1/P1-2/P1-3、冻结正负例及对抗边界；profile 路径使用与候选测试相同的 `_raw_degree_profile` + `_build_verified_profile(raw, "教育背景\n<quote>\n", "doc-probe", "mock", [])`。

汇总：共 137 条断言，候选通过 135 条；未通过的 2 条是探针自身对裸 `\nMA`/`\tMA` 的 profile 期望写错（直接匹配均为 False，profile 级为 `master/[]`，属于 review-005 P2-3 已定义边界，不是候选缺陷，故候选按 review-005 口径为 137/137 满足）；父提交通过 89 条，失败 48 条。分组：候选 P0-1 地址本科 7/7、地址纯语境 8/8；P1-1 非逗号并列 15/15；P1-2 冠词/动词 14/14；P1-3 多 MA 链本科 3/3、纯语境 2/2、硕士链 5/5；冻结本科边界 30/30、冻结硕士正例 38/38、冻结负例 6/6；裸残余变体 9 条直接匹配全部 False。父提交对应为 P0-1 3/15、P1-1 0/15、P1-2 0/14、P1-3 本科/纯语境 0/5。

## P0/P1/P2 证据矩阵

| 项 | 规则来源 | 对应代码/产物 | 验证方式 | 实际观察结果 | 结论 |
| --- | --- | --- | --- | --- | --- |
| P0-1 地址语境优先 | review-005 P0-1 | `app/skills/scenario1.py` `_ma_left_is_address`、`_ma_is_degree_context`、`_strip_us_state_ma`（465-575） | 独立探针直接+profile，对比父提交 | 候选地址本科 7/7、地址纯语境 8/8；`Bachelor of Science, Boston, MA Arts and Sciences` 仅本科，`BS Computer Science, Boston, MA Data Science` 仅本科；`Boston, MA Economics`、`Cambridge, MA Computer Science`、`Boston, MA History/Health/Science` 全 False；profile 声称硕士均 `unknown + unverified=["degree_level"]`，声称本科为 `bachelor/[]`；父提交对应 3/15 | 通过 |
| P1-1 非逗号并列双学位 | review-005 P1-1 | `_ma_has_double_degree_before`、`_US_STATE_MA_JOIN_SEPARATORS`（376-381、481-498） | 独立探针 15 条 + 冻结本科边界 | `BA/MA`、`BS/MA`、`BSc/MA`、`BA / MA`、`BA & MA`、`BA+MA`、`BA; MA`、`BA - MA`、`BA-MA`、`BA (MA)`、`BA，MA`、`BA MA`、`BS MA`、`BSc MA`、`Bachelor of Science/MA` 全部 `MASTER=True, BACHELOR=False`，profile 硕士 `master/[]`；父提交 0/15 | 通过 |
| P1-2 冠词/动词学位语境 | review-005 P1-2 | `_ma_has_left_degree_context`（501-512） | 独立探针 14 条直接+profile | `I hold an MA`、`I earned an MA`、`awarded an MA`、`with an MA`、`has an MA`、`the MA`、`studied MA`、`graduated MA`、`and an MA`、`or an MA`、`completed an MA`、`received an MA`、`obtained an MA`、`graduated with an MA` 全部 `MASTER=True, BACHELOR=False`，profile 硕士 `master/[]`；父提交 0/14 | 通过 |
| P1-3 多 MA 链 | review-005 P1-3 | `_ma_left_is_address`、`_strip_us_state_ma`（465-478、543-575） | 独立探针直接+profile，对比父提交 | `BS Computer Science, MA, MA`、`Bachelor of Science, Boston, MA, MA`、`Bachelor of Science, MA, MA` 均 `BACHELOR=True, MASTER=False`，profile 硕士 `unknown + unverified=["degree_level"]`；`Boston, MA, MA`、`Cambridge, MA, MA 02139` 全 False；`MA, MA`、`MA/MA`、`MA; MA`、`MA & MA`、`M.A. MA` 保持硕士 True；父提交本科/纯语境 0/5 | 通过 |
| 冻结正例与边界（含 P2-01/P2-02、P2-3） | review-005 冻结口径 | 同上 + `_US_STATE_MA_TIGHT_FULL_DEGREE_RE`、`_US_STATE_MA_YEAR_PREFIX_RE` | 独立探针 83 条正/负/边界断言 | 30/30 冻结本科边界仅本科（`Bachelor of Science- MA`、`– MA`、`— MA`、`: MA`、`\| MA`、`(Hons) MA`、`) MA`、`\nMA`、`BS Computer Science: MA`、`BS Computer Science.MA`、`B.Sc. MA` 等）；38/38 冻结硕士正例保持（`MA Linguistics`、`MA in Economics`、`MA Digital Media`、`BA, MA`、`MA, Boston, MA`、`2018. MA Economics`、`2018 / MA Economics`、`2018; MA Economics`、`Economics (MA)` 等）；裸 `: MA`/`\| MA`/`.MA`/`, MA` 等直接全 False；`\nMA`/`\tMA`/` MA` 直接 False 且 profile 为 `master/[]`，与 P2-3 既有边界一致 | 通过 |
| **P1-A（新引入，阻塞）** | 本轮复评门禁“不引入新的学位召回回归”；用户指定对抗探针 | `_ma_left_is_address`（465-478）先于年份/学位语境判定（`_ma_is_degree_context` 518 行） | 独立探针对抗，对比父提交；直接+profile | `2018, MA Economics`：父 `MASTER=True`、候选 `MASTER=False`，`strip` 父为原样、候选为 `'2018 Economics'`；profile 声称硕士父 `master/[]` → 候选 `unknown/["degree_level"]`。同模式共 12 条：`2018, MA in Economics`、`2018, MA Linguistics`、`2018, MA Digital Media`、`2018, MA Computer Science`、`2018, MA Arts`、`2018 , MA Economics`、`2017 , MA Economics`、`Fall 2018, MA Economics`、`Sept 2018, MA Economics`、`2018-2020, MA Economics`、`(2018), MA Economics`，候选均 `MASTER=False`、profile 硕士 unknown/未验证（父均为 True） | 未通过（阻塞） |
| P2-A（新窄域 fail-open） | 本轮复评门禁“不引入新 fail-open” | `_ma_has_double_degree_before`（486-488）紧贴完整本科学位名斜杠规则与顺序剥离残留交互 | 独立探针对抗，对比父提交 | `Bachelor of Science, MA/MA`：父 `BACHELOR=True, MASTER=False`、strip `'Bachelor of Science'`；候选 `BACHELOR=False, MASTER=True`、strip `'Bachelor of Science/MA'`，profile 硕士 `master/[]`；`Bachelor of Arts, MA/MA` 同样父仅本科→候选硕士 True；`BS Computer Science, MA/MA` 仍仅本科（未受影响） | 非阻塞发现（建议随修） |
| P2-B（新窄域 fail-open） | 本轮复评门禁“不引入新 fail-open”；P1-2 修复副作用 | `_ma_has_left_degree_context` 507-508 行 `the` 无条件返回 True | 独立探针对抗，对比父提交 | `the MA Department of Health`：父 `MASTER=False`、strip `'the Department of Health'`；候选 `MASTER=True`、strip 原样 `'the MA Department of Health'`，profile 硕士 `master/[]`；`the MA` 本身按 P1-2 必须为 True，故属于 `the MA <非学位组织词>` 的边界误放行 | 非阻塞发现（建议随修） |
| P2-C（已知边界延伸） | review-005 P2-3 | `_strip_us_state_ma` 对前导空白的保留路径 + profile 最终 trim | 独立探针对抗，对比父提交 | `" MA Economics"` 候选直接 `MASTER=False`、父直接 `MASTER=True`；候选 strip `' Economics'`，profile 硕士仍 `master/[]`（trim 后按 `MA Economics` 匹配）。与 `" MA"`/`"\nMA"` 的既有 P2-3 边界同源，profile 语义未变 | 非阻塞发现（已知 P2-3 边界） |

## 最小复现

```python
from app.domain.enums import DegreeLevel
from app.skills import scenario1 as s1

samples = [
    "2018, MA Economics",
    "2018, MA in Economics",
    "Fall 2018, MA Economics",
    "Bachelor of Science, MA/MA",
    "Bachelor of Arts, MA/MA",
    "the MA Department of Health",
    "the MA",
]
for q in samples:
    print(repr(q), "MASTER=", s1._degree_quote_matches(DegreeLevel.MASTER, q),
          "strip=", repr(s1._strip_us_state_ma(q)))
```

候选-7 实测（父提交同法运行）：

| quote | 候选 `MASTER` | 候选 `strip` | 父 `MASTER` | 父 `strip` | 候选 profile（声称硕士） |
| --- | --- | --- | --- | --- | --- |
| `2018, MA Economics` | False | `'2018 Economics'` | True | `'2018, MA Economics'` | `unknown`, `unverified=["degree_level"]` |
| `2018, MA in Economics` | False | `'2018 in Economics'` | True | `'2018, MA in Economics'` | `unknown`, `unverified=["degree_level"]` |
| `Fall 2018, MA Economics` | False | `'Fall 2018 Economics'` | True | `'Fall 2018, MA Economics'` | `unknown`, `unverified=["degree_level"]` |
| `Bachelor of Science, MA/MA` | True | `'Bachelor of Science/MA'` | False（BACHELOR=True） | `'Bachelor of Science'` | `master`, `unverified=[]` |
| `Bachelor of Arts, MA/MA` | True | `'Bachelor of Arts/MA'` | False（BACHELOR=True） | `'Bachelor of Arts'` | `master`, `unverified=[]` |
| `the MA Department of Health` | True | `'the MA Department of Health'` | False | `'the Department of Health'` | `master`, `unverified=[]` |
| `the MA` | True | `'the MA'` | —（P1-2 冻结正例，候选通过） | — | `master`, `unverified=[]` |

根因定位：

1. **P1-A**：`app/skills/scenario1.py:465-478` 的 `_ma_left_is_address` 只要逗号前最后一个 token 不是字母开头的学位缩写就返回地址；`2018, MA Economics` 中 `before_comma = "2018"`，正则 `([A-Za-z][A-Za-z.]*)$` 无匹配，被误判为地址。`_ma_is_degree_context` 在 518 行先做该地址判定，导致 382-386 行 `_US_STATE_MA_YEAR_PREFIX_RE`（显式允许逗号分隔）无法生效。`Boston, MA in Economics` 同理被候选修成 False（父 True，属期望的 fail-closed），但年份后逗号被一并误伤。
2. **P2-A**：`553-560` 行按顺序剥离第一个地址 MA 后，`out` 变成 `Bachelor of Science`，处理第二个 MA 时 `left = "Bachelor of Science/"`，命中 486-488 行的紧贴斜杠完整本科学位规则（378-381 行 `_US_STATE_MA_TIGHT_FULL_DEGREE_RE`），于是把 `Bachelor of Science, MA/MA` 误保留成 `Bachelor of Science/MA`。
3. **P2-B**：`_ma_has_left_degree_context` 在 507-508 行对 `the` 无条件返回 True，没有约束右邻词；导致 `the MA Department of Health` 等州政府语境被保留为学位。

修复建议（非约束，不改变冻结用例）：

- P1-A：在 `_ma_left_is_address` 返回地址前排除年份/日期前缀（例如 `before_comma` 以数字结尾，或 `_US_STATE_MA_YEAR_PREFIX_RE.fullmatch(left)` 时为 False），让年份后逗号的 MA 正常走 `_US_STATE_MA_AFTER`/右邻领域词/左学位语境判定；补充 `2018, MA Economics`、`2018, MA in Economics`、`Fall 2018, MA Economics`、`2018-2020, MA Economics`、`(2018), MA Economics` 的直接+profile 回归测试，同时保持 `Boston, MA Economics`、`Economics, MA` 等继续 fail-closed。
- P2-A：该链中已有 MA 被剥离为地址时，禁止后续残留前缀 `Bachelor of Science/` 触发紧贴斜杠双学位规则（或对原始未剥离上下文判断），补 `Bachelor of Science, MA/MA`、`Bachelor of Arts, MA/MA` 负例；保留 P1-1 的 `Bachelor of Science/MA` 正例。
- P2-B：为 `the MA` 增加右邻非学位组织词保护（如右词为常见组织/机构词且不满足字段/`in`/学位语境时 fail-closed），同时保留冻结正例 `the MA` 与自然表述；补 `the MA Department of Health` 等负例。

## 未验收边界

- 未读取 `.env`，未运行真实 LLM、真实外部服务（Redis/MinIO/Milvus/BGE 等），未做真实浏览器 E2E；模型质量、时延、token 成本未验收。
- 当前 `main = 1595404` 合入的 HR 改动（`app/api/app.py`、`web/**`、`tests/test_m3_resume_viewer.py` 等）不在候选-7 范围，未复评；本报告结论仅针对 `d3a603c`。
- 未对真实简历/PII 做任何读取或测试。
- 跨平台 `core.autocrlf=true` 检出导致的全量 `PERSONA_TAMPERED` 已记录为既有 `.gitattributes` 环境问题，未列为候选-7 阻塞项；该环境问题本身未在本次修复。

## 工作树清理状态

- 已删除本次复评临时目录 `data/_eval_c7/`（含候选/父克隆、隔离 temp、探针脚本与原始 JSON/文本输出）；未在主仓库根创建 `.tmp_*` 等临时物。
- 未修改任何业务代码、测试、配置或 README；仅新增 `docs/reviews/evidence-v2-real-schema-review-006.md`。
- 未 commit、未 push、未打/移 tag；未删除既有未跟踪文件 `candidate-2-plan-and-acceptance.md`。
- 清理后实测 `git status --porcelain` 仅剩既有 `?? candidate-2-plan-and-acceptance.md` 与本报告 `?? docs/reviews/evidence-v2-real-schema-review-006.md`；`check_docs_consistency.py` 仍返回 PASS（rc=0）。根目录下既有 `pytest-of-23326/`（含本次复评开始前已存在的 `pytest-57`）与 `tmpr61ijsff`（12-20 既有）未属于本次复评，未触碰。
- 未触碰 8000 服务。

**签署结论：变更请求（不签收）。**
