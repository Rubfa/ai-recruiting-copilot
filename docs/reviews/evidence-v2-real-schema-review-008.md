# 独立复评报告：evidence-v2 real schema 候选-9（f4ded09）

评估日期：2026-12-21
评估角色：独立评估者（零项目记忆；只依据仓库文件、本轮干净副本实测与独立探针）
评估基线：候选-9 `f4ded09`（父 `c28cdf1`）

## 0. 结论

**变更请求（不通过，不签收）。**

候选-9 按 `decision-001` 新契约大幅收敛了裸 `MA` 判定，旧契约取消项与绝大多数新契约 fail-closed 项均通过；硬门禁也全部通过。但候选在新增“句末大写 `MA.`”规则时引入了新的 fail-open / 回归，且有一项用户验收清单要求 fail-closed 的输入仍未收口：

- **P0-1**：`Boston MA.` 被直接与 profile 两级判为硕士（父实现为 unknown），无学位引文的城市/州地址加句点即可自动通过硕士学历验证。
- **P0-2**：`Bachelor of Science MA.` 从父实现的“仅本科”回归为“仅硕士”，同时丢失本科命中，属于错误自动放行 + 回归。
- **P1-1**：`BA/MA Economics` 仍被判为硕士，与任务验收清单的“必须 fail-closed”不符；但该行为与 `decision-001` §3.3 既有并列学位规则存在口径张力，需 Lead 明确后修码或改契约。

以上 P0/P1 在修复前不签收。

## 1. 基线与决策依据

| 项 | 实测 |
| --- | --- |
| 仓库 | `D:\PythonProject\AI_ meeting` |
| HEAD | `f4ded09677bbdb1e317006ac0d7d9f22409751ad` |
| origin/main | 与 HEAD 相同；`origin/HEAD -> origin/main`、`origin/main` 均含 HEAD |
| 附注 tag | `evidence-v2-real-schema-candidate-9` 为 `tag` 对象，解引用到 `f4ded09677bbdb1e317006ac0d7d9f22409751ad` |
| 父提交 | `c28cdf15dbea09540bc68eeb7ed5cf330b52af2c` |
| diff 范围 | `c28cdf1..f4ded09` 仅 3 个文件：`README.md`、`app/skills/scenario1.py`、`tests/test_evidence_v2_p0.py` |
| 契约真源 | 已通读 `docs/reviews/evidence-v2-real-schema-degree-contract-decision-001.md` §1–§6；旧 review-004~007 中已取消的 `the MA` / `the MA from MIT` / `the MA Economics` 等正例不再作为验收项 |
| 范围约束 | 未读取 `.env`；未跑真实 LLM/外部服务/浏览器 E2E；未改业务代码/测试/配置/README；未 commit/push/tag；未删除未跟踪的 `candidate-2-plan-and-acceptance.md` |

`decision-001` 的核心口径：裸 `MA` 仅在显式学位续接词、人物名词、纯 ASCII 空格/年份前缀 + 单个领域词尾界、明确并列学位、句末大写 `MA.` 等结构下判硕士；其余 fail-closed；`the MA.` 直接+profile 两级判硕士；`\tMA Economics` 等非纯空格前导直接+profile 均 False；`Bachelor of Science, MA.` 只本科、`Boston, MA.` 不抬硕士。更新旧测试必须引用决定文件且不得降低既有硬门槛。

## 2. 范围与改动诚信

| 核验项 | 实测结果 | 结论 |
| --- | --- | --- |
| 文件范围 | `git diff --name-status c28cdf1..f4ded09`：仅 `M README.md`、`M app/skills/scenario1.py`、`M tests/test_evidence_v2_p0.py` | 通过 |
| 实际行数 | `git diff --numstat`：README `6+/6-`、scenario1 `107+/35-`、tests `132+/4-`（合计 245+/45-） | 与任务描述的 scenario1 `+97/-45`、coder 自报 tests `+136/-0` 不一致；实际测试改动为 `+132/-4` |
| 测试删除逐项 | 删除 4 行：① `_CANDIDATE7_ARTICLE_VERB_QUOTES` 中 `"the MA"`（非参数化循环内，collect 数不变）；②③ `_CANDIDATE8_THE_MA_POSITIVE_QUOTES` 中 `"the MA"`、`"the MA Economics"`（参数化，-2 用例，均已迁入新 fail-closed 列表）；④ 旧 docstring 改写 | 属于契约允许的迁移；未见误删/削弱无关断言；无 skip/xfail |
| 测试新增与计数 | 新增 20 条 fail-closed 参数、27 条显式正例参数、2 个独立测试函数 = 49 个 collected 用例；净变化 792 − 2 + 49 = 839 | 与 `pytest --collect-only` 和 README 一致 |
| 测试注释引用 | 候选-9 测试块与两个迁移列表注释均引用 `docs/reviews/evidence-v2-real-schema-degree-contract-decision-001.md` | 通过 |
| 禁改范围 | prompts / manifests / config / schema / 评分公式 / hard_filter / UI / `.gitattributes` / 16 节点 23 边均不在 diff | 通过 |
| 敏感信息 | diff 新增行无 `.env`、密钥或真实 PII（仅合成测试引文；正则扫描无有效命中） | 通过；本评估未读取 `.env` |
| README 计数 | 6 处 `792`→`839`；残留的 `792` 仅为 `7920/9085` 覆盖率数字，非测试计数；collect 实测 839 | 通过 |
| 工作区临时物 | 克隆/探针/临时目录已删除；未污染主工作区 | 见 §7 |

过程诚信备注：coder 自报测试 diff `+136/-0` 与实测 `+132/-4` 不符；但内容层面确为 3 个旧正例条目迁移 + 1 条 docstring 更新，并非无删减伪造。该项记为 P2 过程记录问题，不单独阻塞。

## 3. 硬门槛原始数字

均在 `cand-lf` 干净 LF 克隆或指定克隆运行；临时副本已清理。

| 门禁 | 命令/环境 | 原始输出 | 结论 |
| --- | --- | --- | --- |
| 定向测试 | `python -m pytest -o addopts="" -q -p no:cacheprovider tests/test_evidence_v2_p0.py`（干净 LF 克隆） | `153 passed in 2.01s` | 通过 |
| 测试计数 | `python -m pytest --collect-only -q -o addopts="" -p no:cacheprovider` | `839 tests collected in 4.28s` | 通过 |
| 干净副本全量 | 干净 LF 克隆内 `python -m pytest -o addopts="" -q -p no:cacheprovider` | `839 passed, 1 warning in 225.94s (0:03:45)`；仅 `fitz` FutureWarning | 通过 |
| 金标 | `python scripts/validate_golden.py --strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` | 通过 |
| 文档一致性 | `python scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）` | 通过 |
| diff 卫生 | `git diff --check c28cdf1..f4ded09` | 无输出，rc=0 | 通过 |
| CRLF 克隆 personas | 默认 `core.autocrlf=true` 的干净克隆：`tests/test_m2_personas.py` + `tests/test_m2_config_bundle.py`；并直接 `load_persona` 3 个角色 | `34 passed in 6.27s`；`load_persona ok: ('strict_tech_director', 'friendly_hr', 'structured_hiring_manager')`；无 `PERSONA_TAMPERED` | 通过 |
| KILL（父实现） | 临时副本回退父 `c28cdf1` 的 `app/skills/scenario1.py`，换入候选测试跑 `tests/test_evidence_v2_p0.py` | `22 failed, 131 passed in 1.86s`（rc=1） | 通过：新契约关键断言杀死父实现 |

KILL 父实现失败项包含关键新契约断言：

- `test_candidate9_naked_ma_fail_closed_direct_and_profile[the MA]`
- `[the MA Economics]`、`[the MA Health Department]`、`[the MA Arts Council]`、`[the MA Science Center]`、`[the MA Public Health Department]`、`[the MA Law School]`
- `[2018, MA Health Department]`、`[MA Health Department]`
- `[\tMA Economics]`、`[ \tMA Economics]`、`[\nMA Economics]`、`[\nMA in Economics]`、`[MA Economics and Finance]`
- `test_candidate9_explicit_ma_structures_direct_and_profile[the MA.]` 及人物名词等 5 项
- `test_candidate9_terminal_period_ma_is_uppercase_only`
- `test_candidate9_bare_ma_domain_phrase_with_extra_ordinary_words_fails_closed`

说明：裸 `\tMA` / `\nMA` 的既有直接负例在父实现已是 False，不构成父失败项；父实现的 profile 级裸 `\tMA` / `\nMA` 原为硕士，候选已在代码中修复为 unknown，但旧 `_BARE_RESIDUAL_MA_PROFILE_QUOTES` 明确排除了 `q.strip()=="MA"`，新测试也未单独对裸 `\tMA` profile 断言（该 profile 路径的实际修复由 `\tMA Economics` 等新参数化用例间接杀死父实现）。记为 P2 测试覆盖边界。

## 4. P0 / P1 / P2 证据矩阵

### P0（阻断）

| 级别/ID | 发现 | 规则来源 | 最小复现与实测 | 判定 |
| --- | --- | --- | --- | --- |
| P0-1 | `Boston MA.` 新 fail-open：地址句点触发硕士自动验证 | decision-001 §3.3 句末 `MA.` 规则与 fail-closed 原则；候选 `app/skills/scenario1.py:406` `_US_STATE_MA_END_PERIOD_RE` 与 `app/skills/scenario1.py:693-695` `if end_period and not _ma_left_is_address(quote[: end_period.start()]): ranks.append(4)`；`_ma_left_is_address` 只在逗号等地址条件命中时拒绝，`Boston ` 无逗号故放行 | 直接：`_degree_quote_matches(DegreeLevel.MASTER, "Boston MA.") is True`（B/M/D = F/T/F）；profile 硕士：`degree=master, unverified=[], rejected=[]`；profile 本科：`unknown, ["degree_level"]`。父实现：直接 B/M/D 全 False，profile 硕士 `unknown ["degree_level"]` | **新引入的错误自动放行**；普通城市/州行尾句点即可把无学历证据的简历抬成硕士。阻塞 |
| P0-2 | `Bachelor of Science MA.` 回归：从父实现仅本科变为仅硕士，且丢失本科命中 | 同上候选句末 `MA.` 分支；候选测试仅有带逗号的 `Bachelor of Science, MA.`，未覆盖空格变体 | 直接：B/M/D = F/T/F；profile 硕士：`master, [], []`；profile 本科：`unknown, ["degree_level"]`。父实现：直接 B/M/D = T/F/F，profile 本科 `bachelor, []`、硕士 `unknown ["degree_level"]` | **回归 + 错误自动放行**：本科引文既不再命中本科，反而被自动判为硕士。阻塞 |

最小复现（在候选工作区或干净副本运行，仅 Python 标准导入，不触网/不读 `.env`）：

```python
from app.domain.enums import DegreeLevel
from app.skills import scenario1 as s1

for q in ("Boston MA.", "Bachelor of Science MA."):
    print(q, [s1._degree_quote_matches(d, q) for d in (
        DegreeLevel.BACHELOR, DegreeLevel.MASTER, DegreeLevel.DOCTORATE)])
```

候选输出均为 `[False, True, False]`；父实现分别为 `[False, False, False]` 和 `[True, False, False]`。

### P1（阻断）

| 级别/ID | 发现 | 规则来源 | 最小复现与实测 | 判定 |
| --- | --- | --- | --- | --- |
| P1-1 | `BA/MA Economics` 未 fail-closed | 任务验收清单明确将 `BA/MA Economics` 列入“必须 fail-closed”；但 `decision-001` §3.3 又保留“明确并列学位”既有规则，`BA/MA` 本身是既有正例（父实现同样判硕士） | 直接：B/M/D = F/T/F；profile 硕士：`master, [], []`；profile 本科：`unknown, ["degree_level"]`。父实现同样为硕士。候选新测试未覆盖 `BA/MA Economics` | 未满足用户显式验收项；非候选新引入回归，需 Lead 拍板：按清单补右邻领域词收紧，或修订 decision/清单并明确 `BA/MA <field>` 的预期。阻塞 |

### P2（非阻塞观察 / 残余边界 / 保守 fail-closed）

| 项 | 实测（候选） | 说明 |
| --- | --- | --- |
| `MA Health` | 直接与 profile 均判硕士（B/M/D=F/T/F；profile 硕士 master）；父实现亦为硕士 | 符合 §3.3“引文以 MA 开头 + 单个领域词到结尾仅标点/空白”的尾界允许范围；coder 自报残余边界属实，不按 P0/P1 KILL |
| `MA Health, Boston, MA`、`MA Arts, Boston, MA` | 直接与 profile 均硕士 | 命中地址尾界扩展，与验收保留正例 `MA Linguistics, Boston, MA`、`2018-2020 MA Economics, Boston, MA` 同源；属残余误放边界，非新增回归 |
| `the MA candidate from MIT`、`the MA candidate Health Department` | 直接与 profile 均硕士 | 人物名词分支 `_US_STATE_MA_PERSON_AFTER_RE` 只要求右邻人物词、不限制后续尾部；`the MA candidate` 本身是任务保留正例，`from MIT`/尾部普通词是残余宽松边界，不构成州名歧义 |
| `MA/MA/MA` | 直接与 profile 均硕士 | `MA/MA` 链扩展；无地址/bachelor 语境，属残余宽松 |
| `MA, MA, Boston, MA` | 直接三级 False，profile 硕士/本科均 unknown | 较父实现（master）更保守的 fail-closed，可接受；记为召回边界 |
| `Education\nMA in Economics` | 直接与 profile 均 False/unknown（父实现硕士） | 非纯空格前导按 §3.4 保守拒绝；是 fail-closed 方向的召回限制，非 fail-open |
| `\xa0MA in Economics`、`\xa0the MA candidate` | 直接硕士 True，profile 硕士 unknown | 直接匹配接受 NBSP 前导而 profile 的 `degree_leading_ok` 拒绝，直接/profile 口径不一致但 profile 侧保守；非自动放行 |
| `the MA.` 在长引文中（如 `She completed the MA. Then she worked at MIT.`） | 直接与 profile 均 False/unknown | 只支持引文末尾句点，符合“引文末尾的大写 `MA.`”字面；句中句末不识别，记为召回限制 |
| `MA.` 单独 | 直接硕士 True；profile 硕士 master/[]，本科 unknown/["degree_level"] | 行为正确；用户要求的 profile 行为已覆盖探针 |
| `the MA.\t`、`MA.\n`、`MA Economics\t`、`MA\tEconomics` | 直接与 profile 均硕士 | 首尾制表符/换行/中间制表符容忍；未造成新的地址/bachelor 语义误判，但可与 P0 句末规则叠加，建议修复 P0 时统一收口尾部空白 |
| `the MA. Health Department`、`MA. Economics`、`the ma.` | 直接均 False，profile unknown | 通过 |
| `\tMA`、`" \tMA"`、`\nMA` | 直接 False，profile unknown | 通过（候选修复了父实现 profile 级裸 `\tMA`/`\nMA` 为硕士的问题）；但新测试未单独断言 profile 裸 `\tMA`，为覆盖边界 |
| `" \tMA in Economics"`、`" \nMA in Economics"`、`\tMA in Economics` | 直接 False，profile unknown | 通过（保守拒绝） |
| `Boston, MA Economics` | 直接与 profile 均 False/unknown | 通过（地址优先级保持 fail-closed） |
| `Bachelor of Science, MA.`、`Boston, MA.` | 前者仅本科（B=T,M=F），后者全 False | 通过（用户点名的带逗号形式正确；但不覆盖 P0 的空格形式） |
| `2018, MA Economics, Boston, MA` | 直接与 profile 均硕士 | 与保留正例一致，通过 |
| `Bachelor of Science, MA/MA`、`Bachelor of Science, MA, MA` | 仅本科（B=T,M=F），profile 硕士 unknown | 通过 |
| 测试 diff 自报 | 自报 `+136/-0`，实测 `+132/-4` | 过程记录偏差；实际迁移内容符合契约，非阻塞 |

## 5. 独立探针覆盖摘要

探针脚本在临时目录运行，直接调用 `app.skills.scenario1._degree_quote_matches` 与 `_build_verified_profile` 两级，共 **95** 个输入；覆盖中文（`硕士`/`硕士学位`）、英文全称（`Master of Arts`）、带点缩写（`M.A.`/`M.S.`/`M.Sc.`）、全部保留正例、全部必须 fail-closed 项及对抗性新边界。统计：33 条硕士正例、28 条预期 fail-closed、3 条预期本科、31 条观察项。

- 33 条硕士正例中 32 条通过（含 `the MA.` 两级、`MA in Economics`、`the MA in Economics`、`MA degree`、`the MA degree`、`the MA program`、`MA candidate`/`the MA candidate`/`MA student`/`the MA holder`/`the MA graduate`/`the MA scholar`、`MA Economics`/`2018, MA Economics`/`Fall 2018, MA Economics`/`MA Economics.`/`"  MA Economics"`、`BA, MA`/`B.A./M.A.`/`BA & MA`/`BA MA`/`MA/MA`/`Economics (MA)`/`Bachelor of Science/MA`/`MA, Boston, MA`/`MA Linguistics, Boston, MA`/`2018-2020 MA Economics, Boston, MA` 等）。
- 28 条预期 fail-closed 中 27 条通过；唯一不匹配为 `BA/MA Economics`（P1-1）。
- 3 条预期本科（`Bachelor of Science, MA.`、`Bachelor of Science, MA/MA`、`Bachelor of Science, MA, MA`）均通过“仅本科、不抬硕士”。
- 31 条观察项覆盖 `MA Health`、地址尾界、人物名词尾部、多 MA 链、句末点号、长引文、tab/newline、NBSP 等，关键结果见 §4 P2 矩阵。
- 另以同一探针在父实现上对比，确认 `Boston MA.`、`Bachelor of Science MA.` 为候选新引入差异；`BA/MA Economics` 为父子一致的既有行为。

## 6. 未验收边界

以下均未执行或不在本轮范围，标记为**未验收**，不构成通过结论：

- 真实 `.env`、真实 LLM、真实 Redis/MinIO/Milvus/外部服务、真实浏览器 E2E、真实用户简历 PII 抽查；
- 模型质量、时延、token 成本、评分效果、UI/前端与部署；
- 独立完整 `hard_filter` 集成探针（未改 `hard_filter`；本报告仅实测 `_degree_quote_matches` 与 `_build_verified_profile` 两级的学历判定）；
- 36 份 golden 的语义质量（仅运行 `validate_golden.py --strict` 结构/一致性门禁）；
- 本轮未覆盖的其他自然语言/简历格式长尾。

## 7. 工作树清理状态

- 临时克隆、父实现 KILL 副本、探针脚本与输出、临时 pytest 目录均已删除（`/tmp/review008_cand9_eval`、主工作区 `.tmp_review008`）；
- 未修改业务代码、测试、配置、README；未 commit/push/tag；未读 `.env`；未删除原有未跟踪文件 `candidate-2-plan-and-acceptance.md`；
- 最终工作树仅新增本报告 `docs/reviews/evidence-v2-real-schema-review-008.md`，除此之外仅保留原有 `?? candidate-2-plan-and-acceptance.md`。
