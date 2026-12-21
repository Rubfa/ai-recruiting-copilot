# 证据 v2 真实 Schema 候选-8 独立复评（review-007）

- 复评对象：候选-8，commit `dd0b5709364248dcccb1ab64a41c56eee1fedc94`（附注 tag `evidence-v2-real-schema-candidate-8` → `dd0b5709364248dcccb1ab64a41c56eee1fedc94`；父 `6c7ccb757075c811760d20de670bc1f1fd16e22b`）。
- 复评时间：2026-12-21（Asia/Shanghai）。
- 评估者：独立评估者，零项目记忆；不采信候选自报或既有评审结论，全部主张由本轮命令与独立探针复现。
- 基线漂移说明：开始复评时 `main = origin/main = dd0b570`，工作区仅有未跟踪 `candidate-2-plan-and-acceptance.md`。复评期间外部并发提交 `c5a7eab`（仅修改 `docs/reviews/perf-v2-structure-plan-001.md`，275+/136-）并推进/推送到 `main`；本报告锁定候选-8 tag `dd0b570` 与其父 `6c7ccb7`，未评审 `c5a7eab` 的性能文档改动。本复评未执行 commit/push/tag。

## 结论

**变更请求（不通过，不签收）。**

- review-006 的 **P1-A 已关闭**：12 条年份/日期逗号 MA 正例在直接匹配与 profile 两级均恢复为硕士；`2018, MA`、`Boston 2018, MA Economics`、`2018, Boston, MA Economics` 等保持 fail-closed。
- **P2-1 已关闭**：`Bachelor of Science, MA/MA`、`Bachelor of Arts, MA/MA`（及补充链式变体）仅本科、硕士 False；`Bachelor of Science/MA`、`MA/MA` 等正常多 MA 链仍为硕士。
- **P2-3 按本轮指定用例关闭**：`" MA Economics"` 直接匹配与 profile 均为硕士；`\nMA`、`\tMA` 直接匹配保持 False。额外观察到 `\tMA Economics`、`" \tMA Economics"` 由父 False 变为候选 True（非阻塞观察，见 P2-F）。
- **P2-2 只部分关闭**：review-006 点名的 7 条 `the MA <机构>` 用例全部 fail-closed（7/7）；但 `the` 右邻白名单新引入 **P1-B 学位召回回归**：`the MA from MIT`、`the MA at Harvard`、`the MA is in Economics`、`the MA with distinction` 等父提交为硕士 True 的 `the MA <学位自然后续>` 在候选变为直接匹配 False、profile `unknown + ["degree_level"]`。同时 `the MA.`（句末句点）仍未判硕士（父与候选均 False，属既有 `MA.` 保守边界，但未满足本轮明示验收）；`the MA Health Department` 等既有残余 fail-open 也未关闭；P1-A 年份前缀修复还新引入 `2018, MA Health Department` 窄域 fail-open（父 False → 候选 True）。
- 因此候选-8 虽关闭了 P1-A/P2-1/P2-3 及 P2-2 指定机构用例，但**引入了新的学位召回回归（P1-B，阻塞）**，且存在未满足的明示验收（`the MA.`）与新的窄域 fail-open，未跨过“不引入新的学位召回回归 / fail-open”的复评门禁，不签收。

## 基线与改动诚信

| 检查项 | 实际观察 | 结论 |
| --- | --- | --- |
| 候选 commit | `HEAD = dd0b5709364248dcccb1ab64a41c56eee1fedc94`（复评开始时 `main = origin/main = dd0b570`） | 通过 |
| 附注 tag | `git cat-file -t evidence-v2-real-schema-candidate-8` = `tag`；解引用 = `dd0b5709364248dcccb1ab64a41c56eee1fedc94`；tag 说明为 `evidence-v2 real schema candidate-8: year-comma MA and the-MA context fixes` | 通过 |
| 父提交 | `6c7ccb757075c811760d20de670bc1f1fd16e22b` | 通过 |
| 复评期间基线漂移 | 外部并发提交 `c5a7eab`（仅 `docs/reviews/perf-v2-structure-plan-001.md`），非本复评产生；候选-8 tag 仍指向 `dd0b570` | 基线漂移，已隔离 |
| 改动范围 | `git diff --name-status 6c7ccb7..dd0b570` 仅 `README.md`、`app/skills/scenario1.py`、`tests/test_evidence_v2_p0.py` 3 文件 | 通过 |
| 改动统计（numstat） | README `6+/6-`、scenario1 `59+/17-`、tests `190+/0-`；合计 255+/23- | 通过 |
| 测试增量诚实性 | 测试文件删除行 0；新增 8 个 `test_candidate8_*` 函数（含参数化共 39 个新用例），无 `skip`/`xfail`，未删除或放宽既有断言 | 通过 |
| 禁改范围 | diff 未触及模板/manifest/config/prompt/schema/评分公式/16 节点 23 边/UI/`.gitattributes` | 通过 |
| 敏感内容 | 候选 diff 未包含 `.env`、密钥、真实简历 PII 或本地数据；复评全程未读取 `.env` | 通过 |
| README 计数 | 753→792；与 `pytest --collect-only -q -o addopts=""` 的 792 一致 | 通过 |

## 硬门槛原始证据

| 门禁 | 命令 / 环境 | 原始结果 | 结论 |
| --- | --- | --- | --- |
| 收集计数 | 临时候选克隆 `data/_eval007/cand_lf`：`.venv/Scripts/python.exe -m pytest --collect-only -q -o addopts="" -p no:cacheprovider` | `792 tests collected in 1.01s`，rc=0 | 通过 |
| 定向测试 | 同上：`pytest tests/test_evidence_v2_p0.py -o addopts="" -q -p no:cacheprovider` | `106 passed in 1.38s`，rc=0 | 通过 |
| 全量测试（LF 忠实克隆） | `git -c core.autocrlf=false clone` 到临时目录（`TEMP/TMP/TMPDIR` 隔离），执行 `pytest -o addopts="" -q` | `792 passed, 1 warning in 196.70s`，rc=0 | 通过 |
| 全量测试（默认 `core.autocrlf=true` 克隆） | `git -c core.autocrlf=true clone` 到临时目录执行全量 | `792 passed, 1 warning in 208.32s`，rc=0；未出现 `PERSONA_TAMPERED` | 通过 |
| personas 定向（默认 autocrlf 克隆） | `pytest tests/test_persona_e2e_m2.py -o addopts="" -q` | `9 passed, 1 warning in 0.47s`，rc=0；无 `PERSONA_TAMPERED` | 通过 |
| 文档一致性 | `.venv/Scripts/python.exe scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）`，rc=0 | 通过 |
| 空白检查 | `git diff --check 6c7ccb7..dd0b570` | 无输出，rc=0 | 通过 |
| KILL 敏感性 | 隔离副本回退父 `6c7ccb7` 的 `app/skills/scenario1.py`、保留候选全部新增测试，运行 `tests/test_evidence_v2_p0.py` | `22 failed, 84 passed in 2.11s`，rc=1；失败 = 年份逗号 12 + `MA/MA` 链 2 + `the MA` 机构 7 + `" MA Economics"` 1；证明新增断言能杀死旧实现（但 `the MA.` 无对应新增断言） | 通过 |

环境说明：`data/_eval007`、`/tmp/eval007-devtqt` 等临时复评目录已删除；未触碰主工作区业务文件。

## 独立探针（直接匹配 + profile 两级）

探针在候选 `dd0b570` 克隆与父 `6c7ccb7` 克隆分别独立运行；profile 路径沿用候选测试的 `_raw_degree_profile`（`tests/test_evidence_v2_p0.py:768`）+ `_build_verified_profile(raw, "教育背景\n<quote>\n", "doc-probe", "mock", [])`，分别覆盖声称“硕士”与“本科”。探针共 242 条记录，其中 25 条为 `the MA` 对抗对照（逐条列于矩阵），其余 217 条硬期望中候选 215 条通过；未通过 2 条为 `the MA.`（真实验收缺口）与探针自身对 `Master of Science` 的期望笔误（候选/父均实际为硕士 True，行为正确，不是候选缺陷）；父提交 192/217。冻结/既有边界共 123/123 通过。

| 探针组 | 用例数 | 候选结果 | 父结果 | 结论 |
| --- | ---: | --- | --- | --- |
| P1-A-12（年份/日期逗号 MA 正例） | 12 | 12/12：直接 `MASTER=True`、`BACHELOR/DOCTORATE=False`；profile 硕士 `master/[]` | 0/12（父均 False/unknown） | 通过（P1-A 关闭） |
| P1-A-fail-closed（地址/裸年份等） | 10 | 10/10 直接全 False；profile 硕士 `unknown + ["degree_level"]` | 10/10 | 通过 |
| P2-1 本科后 `MA/MA` 链 | 3 + 2 补充 | 5/5 仅本科、硕士 False；profile 硕士 `unknown + ["degree_level"]` | 1/3、1/2 | 通过（P2-1 关闭） |
| P2-1 正常多 MA 链 | 7 | 7/7 硕士 True；profile `master/[]` | 7/7 | 通过 |
| P2-2 点名机构 fail-closed | 7 | 7/7 直接全 False；profile 硕士 `unknown + ["degree_level"]` | 0/7（父均硕士 True） | 通过（指定用例关闭） |
| P2-2 学位正例（含 `the MA` 与句末标点） | 28 | 27/28；唯一失败 `"the MA."`（直接全 False；profile 硕士 `unknown + ["degree_level"]`） | 27/28（同失败 `"the MA."`） | 未满足明示验收（既有边界，见 P2-D） |
| P2-3 前导空格 MA | 1 | 1/1：`" MA Economics"` 直接+profile 硕士 True/`master/[]` | 0/1（直接 False） | 通过（P2-3 指定用例关闭） |
| P2-3 `\nMA` / `\tMA` | 1 + 1 | 直接全 False；profile 均 `master/[]`（既有边界） | 同候选 | 通过（既有边界未变） |
| 冻结/既有边界（地址、并列、冠词、多 MA 残余、P2-01 等） | 123 | 123/123 | 123/123 | 通过（无既有回退） |

补充观察：额外年份日期变体 `Fall 2018 MA Economics`、`May 2018, MA Economics`、`Sept. 2018, MA Economics`、`(Fall 2018), MA Economics`、`[2018], MA Economics`、`2018–2020, MA Economics`、`2018—2020, MA Economics`、`Spring 2018, MA Economics` 候选均为硕士 True（父 False）；`Education 2018, MA Economics` 候选/父均 False（保守）；`Bachelor of Science, BA/MA`、`Master of Arts, MA/MA` 保持硕士；`" BS Computer Science, Boston, MA"` 与带换行变体保持仅本科。

## P0/P1/P2 证据矩阵

| 编号 | 严重度 / 规则来源 | 对应位置 | 验证方式 | 实际观察 | 结论 |
| --- | --- | --- | --- | --- | --- |
| P0 | 无 | — | 全量门禁 + 独立探针 | 未发现 P0 | 无 |
| P1-A | review-006 P1-A（年份/日期逗号 MA 召回回归） | `app/skills/scenario1.py:386-393`、`:472-490` | 独立探针直接+profile；KILL | 12/12 正例恢复硕士（直接+profile），10/10 fail-closed 保持；KILL 中 12 条年份逗号测试失败 | 通过（关闭） |
| P2-1 | review-006 P2-1（`Bachelor of Science, MA/MA` 误抬硕士） | `app/skills/scenario1.py:493-514`、`:578-617` | 独立探针直接+profile；KILL | 3/3 + 2/2 仅本科；正常多 MA 链 7/7 硕士；`Bachelor of Science/MA` 保持硕士 | 通过（关闭） |
| P2-3 | review-006 P2-3（`" MA Economics"` 直接/profile 不一致） | `app/skills/scenario1.py:564-571` | 独立探针直接+profile | `" MA Economics"` 两级均硕士；`\nMA`、`\tMA` 直接 False；profile `master/[]` 为既有边界 | 通过（指定范围关闭） |
| P1-B | **P1（新引入，阻塞）** 本轮门禁“不引入新的学位召回回归”；review-006 P2-2 修复需保留自然学位表述 | `app/skills/scenario1.py:529-538` `_ma_has_left_degree_context` 的 `the` 右邻白名单仅放行空/标点/`_US_STATE_MA_AFTER`/领域词 | 独立探针对抗，候选 vs 父提交；直接+profile | 父 True → 候选直接 False、profile 硕士 `unknown + ["degree_level"]` 的案例：`the MA from MIT`、`the MA at Harvard`、`the MA is in Economics`、`the MA is a graduate degree`、`the MA is required`、`the MA was awarded in 2020`、`the MA with distinction`、`the MA candidate`、`the MA holder`、`the MA graduate`、`the MA 2020`、`the MA - Economics`；`the MA\n` 直接 False（profile 仍 `master/[]`）。仍保持 True：`the MA: Economics`、`the MA program in Economics`、`the MA in Computer Science`、`the MA Economics program` | **未通过（阻塞）** |
| P2-2 残余 | P2（既有窄域 fail-open，未关闭；review-006 P2-2 同类） | `app/skills/scenario1.py:535-538` 以 `_US_STATE_MA_FIELD_WORDS` 作为 `the` 后白名单 | 独立探针对抗，候选 vs 父提交；直接+profile | `the MA Health Department`、`the MA Arts Council`、`the MA Science Center`、`the MA Public Health Department`、`the MA Law School` 候选与父均直接 `MASTER=True`、profile `master/[]`；而点名的 `the MA Department of Health` 等 7 条候选已 False | 非阻塞发现（建议随修；P2-2 仅部分关闭） |
| P2-C | P2（新引入窄域 fail-open，非阻塞；本轮门禁“不引入新 fail-open”） | `app/skills/scenario1.py:386-393` 年份前缀 + `:564-571` 右邻领域词放行 | 独立探针对抗，候选 vs 父提交；直接+profile | `2018, MA Health Department`：父直接全 False、strip `2018 Health Department`、profile 硕士 `unknown + ["degree_level"]`；候选直接 `MASTER=True`、strip 保留 `2018, MA Health Department`、profile `master/[]` | 非阻塞发现（新引入，建议随修） |
| P2-D | P2（既有保守边界，未满足本轮明示探针；非候选-8 新引入） | `app/skills/scenario1.py:365` `_US_STATE_MA_TOKEN_RE` 的 `(?!\.)`；`:319` `_DEGREE_EN_PATTERNS` 的 `(?!\.)` | 独立探针直接+profile，候选 vs 父；review-005 P2-1 | `the MA.`：候选与父直接 `BACHELOR/MASTER/DOCTORATE=False`、strip 原样 `the MA.`、profile 硕士 `unknown + ["degree_level"]`；`the MA,`/`the MA;`/`the MA?`/`the MA!`/`the MA)`/`the MA]`、`the MA` 均硕士 True。候选测试未覆盖句末句点 | **未通过本轮指定验收**（既有边界，需修复或由 lead 明确豁免） |
| P2-F | P2（新召回扩张观察，非阻塞） | `app/skills/scenario1.py:569` `not left.strip(" \t")` | 独立探针直接+profile，候选 vs 父 | `\tMA Economics`、`" \tMA Economics"` 父直接 False → 候选直接 `MASTER=True`、strip 保留、profile `master/[]`；`\tMA`/`\nMA` 直接仍 False。注释称“纯前导空格”，代码 `strip(" \t")` 实际把制表符也视为纯空白 | 非阻塞观察（建议统一注释/实现或补测） |

机制说明：
1. **P1-B**：`_ma_has_left_degree_context` 在 `word == "the"` 分支只接受右邻为空/标点/`in|degree|of|program|major|thesis|dissertation|studies`/领域词，未覆盖 `from/at/is/was/with/candidate/holder/graduate/-` 等自然学位后续词；父提交对 `the` 无条件放行，因此这些真实学位表述由父 True 退化为候选 False，并在 profile 级变为 `unknown + ["degree_level"]`。review-006 建议的是“右邻非学位组织词保护”，候选采用窄正白名单而未保留自然学位表述，属新引入的学位召回回归。
2. **P2-2 残余**：`the MA Health Department` 的右邻首词 `Health` 在 `_US_STATE_MA_FIELD_WORDS` 中，白名单在后续组织名词 `Department` 前即放行；因此点名样例关闭但同类机构语境仍 fail-open。
3. **P2-C**：年份前缀分支让 `2018, MA <领域词>` 一律按学位处理，`Health` 等词同时是机构名首词，`2018, MA Health Department` 因此被新抬成硕士；父提交剥离为 `2018 Health Department` 并 fail-closed。
4. **P2-D**：`MA` 后紧跟句点被 token 正则与裸 MA 学位正则同时排除；这是 review-005 已记录的 `MA.` 既有保守边界，父与候选一致，但与 lead 本轮“`the MA` 与句末标点 → 保持硕士”的明示验收不一致。

## 最小复现

在仓库根目录执行（不依赖临时探针文件）：

```python
from app.skills import scenario1 as s1
from app.domain.enums import DegreeLevel

for q in [
    "the MA from MIT",
    "the MA is in Economics",
    "the MA with distinction",
    "the MA.",
    "the MA Health Department",
    "2018, MA Health Department",
    "the MA Department of Health",
    "2018, MA Economics",
    "the MA",
    "the MA,",
    "\tMA Economics",
]:
    print(
        repr(q),
        {d.name: s1._degree_quote_matches(d, q) for d in (
            DegreeLevel.BACHELOR, DegreeLevel.MASTER, DegreeLevel.DOCTORATE
        )},
        "strip=", repr(s1._strip_us_state_ma(q)),
    )
```

关键复现结果（直接匹配；profile 以 `_raw_degree_profile("硕士", q)` + `_build_verified_profile(raw, f"教育背景\n{q}\n", "doc-probe", "mock", [])` 实测）：

| 最小用例 | 父 `6c7ccb7`（直接 / strip / profile 硕士） | 候选 `dd0b570`（直接 / strip / profile 硕士） | 对应发现 |
| --- | --- | --- | --- |
| `the MA from MIT` | MASTER=True / 原样 / `master, []` | MASTER=False / `the from MIT` / `unknown, ["degree_level"]` | P1-B（新召回回归） |
| `the MA is in Economics` | MASTER=True / 原样 / `master, []` | MASTER=False / `the is in Economics` / `unknown, ["degree_level"]` | P1-B |
| `the MA with distinction` | MASTER=True / 原样 / `master, []` | MASTER=False / `the with distinction` / `unknown, ["degree_level"]` | P1-B |
| `the MA.` | 全 False / 原样 / `unknown, ["degree_level"]` | 全 False / 原样 / `unknown, ["degree_level"]` | P2-D（既有边界，未满足明示验收） |
| `the MA Health Department` | MASTER=True / 原样 / `master, []` | MASTER=True / 原样 / `master, []` | P2-2 残余（既有 fail-open） |
| `2018, MA Health Department` | 全 False / `2018 Health Department` / `unknown, ["degree_level"]` | MASTER=True / 原样 / `master, []` | P2-C（新窄域 fail-open） |
| `the MA Department of Health` | MASTER=True / 原样 / `master, []` | 全 False / `the Department of Health` / `unknown, ["degree_level"]` | P2-2 指定用例已关闭 |
| `2018, MA Economics` | 全 False / `2018 Economics` / `unknown, ["degree_level"]` | MASTER=True / 原样 / `master, []` | P1-A 已关闭 |
| `the MA` | MASTER=True / 原样 / `master, []` | MASTER=True / 原样 / `master, []` | 冻结正例保持 |
| `the MA,` | MASTER=True / 原样 / `master, []` | MASTER=True / 原样 / `master, []` | 句末逗号保持 |
| `\tMA Economics` | 全 False / ` Economics` / `master, []` | MASTER=True / `\tMA Economics` / `master, []` | P2-F（新召回扩张观察） |

补充复现：
- P2-1：`Bachelor of Science, MA/MA` 父为 `BACHELOR=True, MASTER=False`（strip `Bachelor of Science`）→ 候选 `BACHELOR=True, MASTER=False`（strip `Bachelor of Science`）；`Bachelor of Arts, MA/MA` 同；`Bachelor of Science/MA` 候选仍 `MASTER=True`。
- P2-3：`" MA Economics"` 父直接 `MASTER=False`、profile `master/[]` → 候选直接 `MASTER=True`、profile `master/[]`；`\nMA`、`\tMA` 候选/父直接均全 False、profile 均 `master/[]`。
- P2-2 正例：`the MA in Economics`、`the MA Economics`、`the MA degree`、`the MA program`、`I hold an MA`、`awarded an MA`、`and an MA` 均直接/父均 `MASTER=True`、profile `master/[]`；仅 `the MA.` 失败。
- P1-B 其余同型：`the MA at Harvard`、`the MA is a graduate degree`、`the MA is required`、`the MA was awarded in 2020`、`the MA candidate`、`the MA holder`、`the MA graduate`、`the MA 2020`、`the MA - Economics` 均父 `MASTER=True` → 候选直接 False、profile `unknown + ["degree_level"]`；`the MA\n` 父直接 True → 候选直接 False（profile 均 `master/[]`）。

## 未验收边界

- 按任务范围未验收：真实 `.env`、真实 LLM、真实外部服务（Redis/MinIO/Milvus/BGE）、真实浏览器 E2E、模型质量/时延/token。全过程未读取 `.env`、未运行真实 LLM。
- 全量测试为自动化契约/回归测试（Mock/确定性链路），不构成真实端到端验收。
- 本轮仅复评候选-8 相对父 `6c7ccb7` 的 3 文件改动；未重新验收 S1–S5 全部历史功能，也未评审复评期间外部并发提交 `c5a7eab` 的性能文档改动。
- profile 级结论基于 `_build_verified_profile` 内部契约调用，未走真实简历解析/LLM 抽取端到端链路。
- `\nMA`/`\tMA` 的 profile `master/[]` 属 review-005/006 已定义的既有边界，本报告只确认未回退，不对该边界重新定级。

## 工作树清理状态

- 仅新增本报告 `docs/reviews/evidence-v2-real-schema-review-007.md`；未修改业务代码、测试、配置、README、模板、schema 或 UI；未 commit/push/tag。
- 未跟踪 `candidate-2-plan-and-acceptance.md` 保持原样，未删除。
- 临时复评目录 `data/_eval007`（含 `cand_lf`/`parent`/`kill`/`autocrlf`/`tmpwin` 及探针脚本/JSON）、`/tmp/eval007-devtqt`、`/tmp/eval007_meta.txt` 已全部清理；未在主工作区根目录或仓库内留下临时副本/探针。
- 复评结束工作区状态：仅 `?? candidate-2-plan-and-acceptance.md` 与本报告（`?? docs/reviews/evidence-v2-real-schema-review-007.md`）为未跟踪文件；`main`/`origin/main` 已因外部并发 perf 文档提交 `c5a7eab` 前进，本复评未跟踪/未改动该文件。
