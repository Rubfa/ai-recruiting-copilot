# 学历证据校验契约重置决定（Lead，2026-12-21）

> 依据 `AGENTS.md` 争议升级规则：同一问题经三轮（含）以上复评/往返仍反复微调时，停止继续打补丁，退回方案层重审目标、约束与验收口径。

## 1. 触发事实

学位字段 `degree_quote` 的确定性校验（`app/skills/scenario1.py` 的 `_degree_quote_matches` / `_strip_us_state_ma`）已连续四轮返修：

- 候选-5（`a3e031b`）通过 review-004 后在残余 MA 变体上被抓出 fail-open；
- 候选-6（`0fe7896`）review-005 不通过：城市州名、非逗号并列、冠词语境、多 MA 链回归；
- 候选-7（`d3a603c`）review-006 不通过：年份/日期逗号后 MA 误剥离；
- 候选-8（`dd0b570`）review-007 不通过：`the MA` 右邻白名单过窄导致 `the MA from MIT` 等回归，且 `2018, MA Health Department` 新窄域 fail-open、`the MA Health Department` 等既有残余 fail-open 仍在。

每轮修复都在增加词表/分隔符/上下文分支，同时引入新边界，测试规模从 58 项膨胀到 106 项。根因不是某个词表漏项，而是：**在任意局部文本中仅凭词法规则判定英文缩写 `MA` 究竟是“文学硕士（Master of Arts）”还是“马萨诸塞州（Massachusetts）”属于开放世界语义消歧，无法靠有限白名单/黑名单穷尽**。

## 2. 目标与约束

- 目标：`degree_quote` 必须支持候选人真实学历的判断，同时防止 LLM 把州名/机构名误当学位、或引文与声称等级不一致。
- 约束：`hard_filter` 已有第三态——学历 `unknown` 时返回 `needs_manual_education`（转人工核实，**不自动淘汰**，不进入评分）。这是安全兜底，不是错误。
- 原则：**宁可少自动确认、转人工，也不做没有把握的自动放行**（fail-closed）；不能为了消灭所有边界而无限扩张词法规则。

## 3. 新校验契约（自候选-10 修订起生效）

仅以下“明确学位信号”允许确定性验证为对应等级：

1. 中文关键词（博士/硕士/研究生/本科/学士/大专/专科/高中）——不变。
2. 英文全称与带句点缩写：`Master of Arts/Science/...`、`Master's`、`Doctor of ...`/`PhD/Ph.D.`、`Bachelor of ...`、`B.S./B.A./M.S./M.A./M.Sc.` 等——不变。
3. 裸 `MA` 仅在下列明确结构中使用：
   - `MA` 后接显式学位续接词：`in`、`degree`、`program(me)`、`major`、`thesis`、`dissertation`、`studies`、`of`；
   - `MA` 后接明确学位人物名词：`candidate`、`student`、`graduate`、`holder`、`scholar`；
   - 引文以 `MA` 开头（仅允许纯 ASCII 空格前缀，不允许 tab/换行），后接一个学位领域词且该领域词之后到引文结束只剩标点/空白（如 `MA Economics`、`2018, MA Economics`、`MA Computer Science.`）；
   - 作为明确并列学位的一部分：`BA, MA`、`BA/MA`、`B.A./M.A.`、`BA & MA`、`BA MA`、`MA/MA` 链等既有规则（`BA/MA Economics` 属明确并列学位，判硕士；已证明的地址链 `Bachelor of Science, MA/MA` 仍只判本科）。
   - **候选-10 修订：删除“引文末尾大写 `MA.` 视为硕士”规则。** 句末 `MA.` 与州名/缩写/句点歧义无法稳定消解（独立复评 review-008 实测 `Boston MA.` 被抬成硕士、`Bachelor of Science MA.` 由仅本科回归为仅硕士）；`MA.`、`the MA.`、`Boston MA.`、`Bachelor of Science MA.` 一律按本契约 fail-closed 转人工，其中 `Bachelor of Science MA.` 仅保留本科命中；带双句点的 `M.A.` 仍由英文全称/缩写模式识别。
4. 其余 `MA` 一律按不确定处理，不产生硕士/本科判定：
   - `the MA`、`the MA from MIT`、`the MA at Harvard`、`the MA with distinction`、`the MA is ...` 等裸冠词散文语境→ `unknown` 转人工；
   - `the MA <Field>`（无 `in/degree/...`）→ 不自动放行；
   - `the MA Health Department`、`the MA Arts Council` 等机构语境→ 不判硕士；
   - `2018, MA Health Department`、`MA Health Department` 等领域词后还有普通名词的结构→ 不判硕士；
   - `\tMA Economics`、`\nMA ...` 等非纯空格前导→ 不判硕士。
5. `the MA in Economics`、`the MA degree`、`the MA program` 等由第 3 条显式续接词/人物名词覆盖的写法仍可自动验证；`the MA` 单例不再作为冻结正例。
6. 学历无法判定时走既有 `needs_manual_education`，由人工核实，不自动淘汰；不得为了“全部自动通过”放宽硬门槛。

## 4. 验收口径调整

- 取消上一轮“`the MA` / `the MA <领域词>` / `the MA from MIT` 必须直接判硕士”的冻结正例；候选-10 进一步取消“`the MA.` 句末大写 `MA.` 判硕士”，`MA.`/`the MA.`/`Boston MA.`/`Bachelor of Science MA.` 均 fail-closed（后者仅保留本科）。
- 保留并继续验收：年份/日期逗号 + `MA <领域词>` 结尾、`MA in/degree/program`、并列学位、括号补充、前导纯空格、中文/英文全称/带句点缩写。
- 新增/修订测试断言：
  - `the MA`、`the MA from MIT`、`the MA at Harvard`、`the MA is in Economics`、`the MA Economics`、`the MA with distinction`、`the MA candidate`（未带显式续接词时按第 3 条人物名词处理，可保留；裸散文不保留）→ 以新契约列表逐条固化；
  - `the MA Health Department`、`the MA Arts Council`、`the MA Science Center`、`the MA Public Health Department`、`the MA Law School`、`2018, MA Health Department`、`MA Health Department` → 全部 fail-closed；
  - `MA.`、`the MA.`、`the MA. `、` MA.`、`Boston MA.`、`Boston, MA.`、`MA. Economics` → 直接/profile 均 fail-closed（`unknown` + `unverified=["degree_level"]`）；
  - `Bachelor of Science MA.`、`Bachelor of Science, MA.` → 仅本科 True；硕士 False，profile 声称硕士时 `unknown`；`BA/MA Economics` → 硕士 True（明确并列学位）；
  - `\tMA Economics`、`"\tMA Economics"` → 直接/profile 均 False；
  - 不删除既有未受影响的明确正例/负例，不降低任何既有硬门槛。
- 更新测试预期属于契约变更而非弱化断言，必须在测试注释中引用本决定文件；评审者按新契约独立复核并保留全部旧边界探针。

## 5. 变更范围

- 只允许改 `app/skills/scenario1.py`（收敛 `MA` 语境判定，移除 `the` 自由白名单与 `MA.` 句末自动硕士规则，改为明确续接词/尾界约束）、`tests/test_evidence_v2_p0.py`、`README.md`（测试计数）及本决定文件（口径修订）。
- 不改模板、prompt、manifest、schema、评分公式、hard_filter、UI、配置、契约冻结结构。
- 候选提交以本决定文件所在 commit 为父，提交后由独立评估者按新契约复评，通过前不签收。

## 6. 用户可覆盖

若用户要求“`the MA from MIT` 等裸散文也必须自动判硕士”，需另行提供可接受的假阳性边界与人工复核策略；在获得新口径前按本决定保守执行。
