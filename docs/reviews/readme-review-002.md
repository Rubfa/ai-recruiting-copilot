# README 复评报告 002 — 蓝军复评（华为味 · 军令状模式）

| 字段 | 内容 |
| --- | --- |
| 复评对象 | `README.md`（修订后，46715 bytes / 493 行）及 lead 拍板后连带修订的 `docs/` 文档 |
| 复评依据 | [docs/reviews/readme-review-001.md](./readme-review-001.md) §9 验收标准（8 条）+ lead 2026-12-19 拍板结论 |
| 复评范围 | ① review-001 的 P0/ P1/ P2 问题单是否关闭；② 8 条复评验收标准逐条核对；③ 修订引入/遗留的口径冲突与证据真实性问题 |
| 复评方法 | 独立读修订后 README 全文与上游真源片段；独立运行链接/锚点/围栏/HTML 括号/残留 grep 检查；独立读取 Mermaid 渲染产物（DOM + 截图）与 HTTP/`gh api` 探测；未采信 lead 自报结论 |
| 复评人 | evaluator（蓝军，只评估不实现） |
| 复评时间 | 2026-12-19 |
| 结论词表 | 通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收（仅此五词） |

> ▎ 军令状：以客户为中心，力出一孔。复评不认"改了"两个字，只认文件:行号、命令输出和可复核证据。任何一条不符合，蓝军自己先认账。

---

## 1. 结论摘要

- **review-001 §9 的 8 条复评验收标准：8/8 通过**（逐条证据见 §3、§4）。
- **review-001 问题单**：P0 4/4 关闭；P1 6/6 关闭（其中 1 项只关到一半 → 降级为 P2 新发现）；P2 6 项中 5 项关闭、1 项（体量）保留为非阻塞发现，并新增 1 项由旧 P2-5 升级而来的 P1。
- **新发现问题**：P0 = 0；P1 = 3；P2 = 4。
  - `P1-新-01`：`README.md:489` 声明"关键截图存于 `docs/assets/qa/`"，但 **`docs/assets/` 目录不存在**；候选截图只在 `.gitignore` 忽略的 `.tmp_learn/qa/review2/`。
  - `P1-新-02`：`docs/plan-summary.html:412` 场景一流程仍是旧 **16 节点** 拆解（`:418-505` SVG），且 HR 确认门卡片 `:505` 与脚注 `:558` 缺「驳回」，与本页 `:1074` Q2 已写的「通过/待定/驳回/淘汰」**自相矛盾**。
  - `P1-新-03`：`hr_decisions` 数据契约枚举写「通过/待定/淘汰」，缺「驳回」：`docs/MODULE_DESIGN.md:207`、`docs/plan-summary.html:943`、`docs/PROJECT_PLAN.md:327`；与门语义（驳回→回 `match_draft` 重跑）不一致，按当前 DDL 落库会拒绝合法驳回决策。
  - `P2-新-01`：场景二 `hr_decide` 枚举：`docs/langgraph-architecture.html:474` 写「通过/待定/驳回/淘汰」，`README.md:164/168/293`、`MODULE_DESIGN.md:347` 写「通过/待定/淘汰」。
  - `P2-新-02`：`README.md:424` 只写 `source_question_url`，未写 `source_question_id`（其余文档两字段均出现）。
  - `P2-新-03`：`docs/PROJECT_PLAN.md:386`、`:477` 仍有 `workflow_runs` 表，未标废弃；其余文档统一为 `step_runs`。
  - `P2-新-04`：`README.md:138` 句「其他『通过 / 待定 / 淘汰』全部由 HR 决定」漏写「驳回」。
- **是否可按当前方案进入实施**：**可以进入 M0 实施（有条件）**。业务真源（11 维 / 4 Skill / 1 道 HR 门 / 阈值 v0.1 / 阈值口径 / 蓝军触发 / 2 条回退上限）在 `README.md`、`docs/adr-001-langgraph.md`、`docs/langgraph-architecture.html`、`docs/MODULE_DESIGN.md` 四处一致，无阻塞性口径冲突。条件：
  1. `P1-新-01` 必须在 README 合入/交付评审前修（二选一：把至少两张 Mermaid 渲染截图复制进 `docs/assets/qa/`，或把 `README.md:489` 改为真实证据路径并承认 `.tmp_learn` 为不入库的本地临时证据）。
  2. `P1-新-02`、`P1-新-03` 必须在 M2 落库/前端实现前修（plan-summary 场景一 SVG 标历史或对齐 12 节点 + 补驳回；`hr_decisions.decision` 枚举补「驳回」并同步三处文档）。
  3. M0 开工读取口径以 `ADR-001` / `v5` / `MODULE_DESIGN.md` / `README.md` 四处为准；`plan-summary.html` 的场景一流程 SVG 在修正前**不得作为实施依据**。

---

## 2. 与 readme-review-001 问题单对账

| 原编号 | 原问题（摘要） | 修订后证据 | 结论 |
| --- | --- | --- | --- |
| P0-1 | README 场景一流程图与 ADR/v5/MODULE 不一致（节点/回退/出边） | `README.md:104-135`（12 主节点 + 2 辅助；E→R→E、J→K→I、H 四出边、J→UQ→END）对照 `docs/adr-001-langgraph.md:46-57`、`docs/langgraph-architecture.html` Scene1 ①–⑫、`docs/MODULE_DESIGN.md:23-27`；Mermaid 实际渲染 DOM 与截图复核一致（§4-R1） | 通过 |
| P0-2 | README 场景二流程图与 v5 不一致（evaluate 位置/fallback/中断） | `README.md:147-166`（②–⑬；V 合法→R / 非法→FB→R；U→E→D；D 否→W；interrupt 两处）对照 `docs/adr-001-langgraph.md:69-79`、v5 Scene2；渲染截图复核一致（§4-R1） | 通过 |
| P0-3 | README:92「分级阈值固定」与后文"待校准"自相矛盾 | `README.md:92` 已改「v0.1 默认值、待黄金集校准后锁定（不是固定口径）」；`:117`、`:259` 标「待黄金集校准」；`:290`、`:448` 同口径；全文档 grep 无「阈值固定/公司既定口径」残留 | 通过 |
| P0-4 | README 未写驳回回上游、待人工不得推进 | `README.md:119`（四选项）、`:131`（驳回→D 回 `match_draft`）、`:132`（待定→HOLD 挂起不推进）、`:133`（淘汰留痕→END）、`:139`（HR 门规则全文）、`:447`（Q2 默认与去向）；ADR:61、MODULE:230/473 同步 | 通过 |
| P1-1 | 阈值/蓝军触发口径三处不一致（>1.5 量纲） | `README.md:92/118/290` 统一为「均分差 >1.5（10 分制均分差，等价 100 分制 15 分）或任一维差 ≥2」；与 `ADR:61`、`MODULE:206`、v5 `:300`、`plan-summary:875/899` 一致 | 通过 |
| P1-2 | `validate_turn_plan` 等被列为 Skill Registry 成员 | `README.md:221` 明确移出并说明 Registry 只登记能力包；`:195` K5 同步；`:154`/`:170` 节点属性一致 | 通过 |
| P1-3 | Q1–Q5 缺默认值与风险说明 | `README.md:442-450` 表：Q1–Q5 均有「默认建议 + 风险/说明」，标题写明「v0.1 可配置，待用户最终确认」；与 `MODULE_DESIGN.md:473-474`、`PROJECT_PLAN.md:560` 一致 | 通过 |
| P1-4 | 快速开始缺 `make config-sync`、env 缺 `REDIS_URL` | `README.md:309-321` 有 install→up→seed→config-sync→dev 顺序；`:333` 含 `REDIS_URL`；`:400` Makefile 注释含 `config-sync`；`:399` redis 服务；`:393` `config_sync.py` | 通过 |
| P1-5 | 文档导航未标历史、缺 `ARCHITECTURE.md` | `README.md:459` 补 `docs/ARCHITECTURE.md`（待生成·未验收）；`:463` scene1-architecture 标「⚠️ 历史方案页（v2.0，五维旧口径）」；`:464` scene1-decisions-research 标「⚠️ 历史调研（旧五维口径）」 | 通过 |
| P1-6 | 旧 HTML 无历史标注、论文权重合计未约束、面试鸭字段名不统一 | 三旧页横幅存在（`scene1-architecture.html:278`、`scene1-decisions-research.html:205`、`architecture.html:288`，均指真源 v5 + MODULE）；`README.md:250`「11 维合计必须始终为 100」；`README.md:424` 统一 `source_question_url` | 通过（面试鸭字段 id 缺口 → P2-新-02） |
| P2-1 | 论文/专利维权重可配缺合计约束 | `README.md:250` 已写「权重可配，但 11 维合计必须始终为 100」 | 通过 |
| P2-2 | 面试鸭字段名三处不一致 | `README.md:424` 改为 `source_question_url`；grep 全 7 份主文档 `source_url` 残留 = 0；但 README 未提 `source_question_id` | 变更请求（降级 P2-新-02） |
| P2-3 | 版本号口径混乱 | `README.md:9` badge 为 `design v0.1 · code pending`；`:24-36` 当前状态一致 | 通过 |
| P2-4 | README 体量偏大 | 修订后 493 行 / 46715 bytes，仍属大文档；TOC（21 锚点）齐全、无死链 | 非阻塞发现 |
| P2-5 | AI 声明"浏览器截图验收"缺仓库内证据 | 声明 `README.md:489` 写「关键截图存于 `docs/assets/qa/`」，但该目录**不存在**；截图实际只在 `.tmp_learn/qa/review2/`（被 `.gitignore:8` 忽略） | 变更请求（升级为 P1-新-01） |
| P2-6 | `.gitignore` 未生成 | 仓库根 `.gitignore` 已建（23 行；含 `.env`、`data/`、`.venv/`、`.tmp_learn/`、缓存目录等） | 通过 |

**计数**：P0 4/4 通过；P1 6/6 通过（1 项附 P2 尾项）；P2 6 项中 3 通过 + 1 非阻塞发现 + 2 变更请求（1 项升级 P1）。

---

## 3. review-001 §9 八条复评验收标准逐条判定

| # | 验收标准（review-001 §9 原文） | 判定 | 证据（文件:行号 / 命令输出） |
| --- | --- | --- | --- |
| 1 | README 两张图与 ADR/v5/MODULE 一致真源：节点数/条件边/fallback 目标/interrupt/每轮 evaluate 位置一致 | 通过 | Scene1：`README.md:104-135` ①–⑫ + repair_evidence + question_supplement；出边：H 通过→I、驳回→D、待定→HOLD、淘汰→X(→END)；E→R→E；J→K→I；J 2 轮不过→UQ(→END)。v5 Scene1 ①–⑫、`ADR-001:46-57`、`MODULE_DESIGN.md:23-27` 同构。Scene2：`README.md:147-166` ②–⑬，evaluate ⑨ 位于 update_state ⑧ 后、should_end ⑩ 前；V 合法→R、非法→FB→R；`ADR-001:69-79`、v5 Scene2 同构。Mermaid 实际渲染文本含全部出边标签（§4-R1、R2） |
| 2 | 全文无"分级阈值固定/已定公司口径"；阈值三处均写"v0.1 默认值，待黄金集校准" | 通过 | `README.md:92`、`:117`、`:259`、`:290`、`:448` 均为 v0.1 默认 / 待黄金集校准；grep 「阈值固定|已定公司口径|公司既定」命中 0（仅 `:92` 反向表述「不是固定口径」）；`MODULE:204/206`、`plan-summary:875/899` 同口径 |
| 3 | 明确写"驳回必回上游重跑、待人工挂起不得推进"，门 1/门 2 各有待定/驳回出边 | 通过（按 lead 拍板：v0.1 唯一 1 道门） | `README.md:131`（驳回→D 回上游重跑，新运行）、`:132`（待定→挂起不推进）、`:139`（规则全文）、`:447`（Q2）；可选第 2 道门语义在 `MODULE_DESIGN.md:230`（通过→锁版；驳回→question_gen；待定→挂起）与 `ADR-001:61`；README Q2 指向 MODULE §8 并注明启用须同步三文档。门 2 出边未画入 README 图属 v0.1 默认 1 道门的预期结果，非缺陷 |
| 4 | Q1–Q5 表含默认值与风险说明 | 通过 | `README.md:442-450` 5 行齐全（Q1 4 Skill / Q2 1 道门 / Q3 v0.1 阈值 / Q4 追问≤2·轮次12 / Q5 首发知识），每行均有「风险 / 说明」列；与 `MODULE_DESIGN.md:473-474`、`PROJECT_PLAN.md:560` 一致 |
| 5 | 快速开始 + Makefile 注释 + env 包含 `make config-sync`、`REDIS_URL` | 通过 | `README.md:309-321`（首次顺序 install→up→seed→dev；之后改配置才 config-sync）、`:333`（`REDIS_URL`）、`:393`（scripts 含 config_sync.py）、`:399`（redis:7-alpine）、`:400`（Makefile 注释含 config-sync） |
| 6 | 文档导航对 scene1-architecture.html、scene1-decisions-research.html 标注历史/已被取代，补齐 ARCHITECTURE.md | 通过 | `README.md:459`（`docs/ARCHITECTURE.md` 待生成·未验收）、`:463`、`:464` 标注；三旧 HTML 横幅已核（§2 表） |
| 7 | 蓝军阈值统一口径，`validate_turn_plan` 移出 Skill Registry | 通过 | `README.md:118`、`:290`（>1.5 均分差/15 分制/任一维≥2）与 `ADR:61`、`MODULE:206`、v5 同；`README.md:154`、`:170`、`:195`、`:221` 明确 `validate_turn_plan`/`evidence_verify`/`aggregate_score`/`aggregate_dimensions`/`lock_question_set` 为确定性代码节点/服务，不入 Registry |
| 8 | Mermaid 渲染经实际预览确认（记录截图/渲染方式），链接复核保持 200 | 通过 | 渲染：`.tmp_learn/qa/review2/dom.html` 含 3 个 `<svg>`、`flowchart-v2` 渲染、`Syntax error` 计数 0；截图 `.tmp_learn/qa/review2/mermaid_a.png` / `mermaid_b.png` 经蓝军实际打开核验：①–⑦ 与 ⑧–⑫ + 驳回/待定/淘汰边、unqualified 边完整可见。链接：本地 28 条全部存在（missing=[]）；TOC 21 锚点全部可解析；非 GitHub 外部 12 条 HTTP 200；8 个 GitHub 仓库 `gh api repos/<r>` 均返回 200/全名（直连 `curl github.com:443` 本机超时 000，已如实记录并改用 `gh api` 复核，不把网络问题当结论）。**但截图入库路径声明失实 → 见 P1-新-01** |

---

## 4. 证据矩阵（独立复评）

| 规则来源 | 对应文件 / 产物 | 验证方式 | 实际观察 | 结论 |
| --- | --- | --- | --- | --- |
| review-001 §9-1：两张 Mermaid 图与 ADR/v5/MODULE 一致 | `README.md:104-135`、`147-166`；`docs/adr-001-langgraph.md:46-57,69-79`；`docs/langgraph-architecture.html`；`docs/MODULE_DESIGN.md:23-27,390,448-449` | 逐节点/逐边文本对照 + 读 Mermaid 渲染 DOM 文本 | 节点号、节点名、fallback 目标、interrupt 位置、evaluate 位置、四条 HR 出边全部一致；DOM 文本出现「驳回：回上游重跑（新运行）」「待定：保持挂起，不推进」「淘汰：HR 显式决定并写理由」「2 轮仍不过：status=unqualified，不发布」 | 通过 |
| review-001 §9-2：无固定阈值口径；三处均为 v0.1 默认待校准 | `README.md:92,117,259,290,448` | `grep -n -E '阈值固定\|已定公司口径\|公司既定'` 7 份主文档 + 人工读句 | 命中 0；`README.md:92` 反向写「不是固定口径」；`:259`「待黄金集校准」；`:448`「v0.1 默认值，待黄金集校准后锁定」 | 通过 |
| review-001 §9-3：驳回回上游、待定挂起；门出边完整 | `README.md:119,131,132,133,139,447`；`ADR:61`；`MODULE:230,473` | 读原文 + 渲染 DOM 文本比对 | `H -->\|驳回：回上游重跑（新运行）\| D`、`H -->\|待定：保持挂起，不推进\| HOLD`、`H -->\|淘汰…\| X`、`H -->\|通过\| I` 均在源码与渲染 DOM 中；`HOLD` 节点写「仅 HR 后续 resume 可继续」 | 通过 |
| review-001 §9-4：Q1–Q5 默认值与风险 | `README.md:442-450` | 读表 + 与 `MODULE:473-474`、`PROJECT_PLAN:560` 对照 | 5 行齐、均有风险说明列、标题声明 v0.1 可配置待确认 | 通过 |
| review-001 §9-5：config-sync / REDIS_URL | `README.md:309-321,333,393,399,400` | 读原文 | `make install/up/seed/config-sync/dev` 顺序存在；`.env` 表含 `REDIS_URL`；Makefile 注释与 scripts 清单含 config-sync/config_sync.py | 通过 |
| review-001 §9-6：历史标注 + ARCHITECTURE.md | `README.md:459,463,464`；`scene1-architecture.html:278`；`scene1-decisions-research.html:205`；`architecture.html:288` | 读原文 + 三页横幅文本抽取 | 导航有历史标注；`ARCHITECTURE.md` 列入且标「待生成·未验收」；三旧页横幅均指真源 v5/MODULE | 通过 |
| review-001 §9-7：蓝军口径统一 + validator 移出 Registry | `README.md:118,154,170,195,221,290`；`ADR:61`；`MODULE:206` | 读原文 + `grep -n validate_turn_plan README.md` | 阈值公式四处一致；`README.md:221` 明确「不属于 Skill Registry」；Registry 仅列能力包 Skills | 通过 |
| review-001 §9-8：Mermaid 渲染已实际预览 + 链接 200 | `.tmp_learn/qa/review2/dom.html`、`mermaid_a.png`、`mermaid_b.png`；`README.md` 全部链接 | 解析 DOM：`<svg>` 计数、`flowchart-v2` 计数、`Syntax error` 计数；`read_image` 打开截图；Python 链接/锚点检查；`curl` 12 条非 GitHub URL；`gh api` 8 个 GitHub 仓库 | 3 SVG / flowchart-v2 渲染 / Syntax error=0；截图完整可读；28 本地链接 missing=[]；21 TOC 锚点可解析；12 条非 GitHub 外部 200；8 仓库 `gh api` 返回全名。GitHub 直连 curl 本机超时，不采信为链接失败 | 通过 |
| 宪法 §10 证据规则：证据真实可核验，不采信自报 | `README.md:489`、`docs/assets/` | `ls -la docs/assets`；`find docs .tmp_learn -iname '*mermaid*' -o -iname '*.png'`；`cat .gitignore` | `ls: cannot access 'docs/assets': No such file or directory`；渲染截图只在 `.tmp_learn/qa/review2/`；`.gitignore:8` 含 `.tmp_learn/` → 仓库/交付中不存在声明路径 | 变更请求 |
| 宪法 §10：证据与上游冲突须记录 | `docs/plan-summary.html:365,412,418-505,505,558,1074` | 抽取场景一 SVG 文本；统计 `n-title`；grep 驳回 | `:412` 写「16 个节点、4 行」；`n-title` 计数 16；节点为旧拆解（②存档&解析准备…⑯展示&导出）；`:505` HR 门卡「通过 / 待定 / 淘汰 + 必填理由」缺驳回；`:558` 脚注缺驳回；同页 `:1074` Q2 写「通过 / 待定 / 驳回 / 淘汰」 | 变更请求 |
| 宪法 §8 数据契约：HR 决策枚举与门语义一致 | `docs/MODULE_DESIGN.md:207`；`docs/plan-summary.html:943`；`docs/PROJECT_PLAN.md:327` | grep HR 决策枚举 | 三处 `hr_decisions.decision` 枚举均为「通过/待定/淘汰」，无「驳回」；而门语义要求「驳回→回 match_draft 重跑」 | 变更请求 |
| 宪法 §3/§10：场景二终场 HR 决策枚举一致 | `docs/langgraph-architecture.html:474`；`README.md:164,168,293`；`MODULE:347`；`plan-summary:695,943`；`PROJECT_PLAN:327` | grep 枚举 | v5 写四选项（含驳回）；README/MODULE/plan/PROJECT_PLAN 写三选项（无驳回） | 非阻塞发现 |
| 宪法 §10：文档字段名一致 | `README.md:424` vs `MODULE:157` 等 | grep `source_question_` | README 仅 `source_question_url`；其余文档同时有 `source_question_id` + `source_question_url` | 非阻塞发现 |
| 宪法 §10：审计表命名一致 | `docs/PROJECT_PLAN.md:386,477` vs `README.md:128,206,228,411`、`MODULE:80,95,102` | grep `workflow_runs\|step_runs` | PROJECT_PLAN 两处 `workflow_runs`（未标废弃），其余均 `step_runs` | 非阻塞发现 |
| 宪法 §10：措辞枚举齐全 | `README.md:138` | 读原文 | 「其他『通过 / 待定 / 淘汰』全部由 HR 决定」漏「驳回」 | 非阻塞发现 |
| 宪法 §10：benchmark 结论指向复评 | `docs/readme-benchmark.md` 尾部 | 读尾部 + grep `readme-review-001` | 写「当前对齐情况与遗留问题见 reviews/readme-review-001.md，修订完成后以蓝军复评结论为准」 | 通过 |
| 宪法 §10：动态证据（GitHub 链接） | README 8 个 GitHub 链接 | `curl` 直连 + `gh api repos/<r>` | 直连超时（code=000, Failed to connect to github.com:443）；`gh api` 8/8 返回 full_name/html_url | 通过（已披露探测方式限制：非浏览器 200 逐页验证） |
| 宪法 §10：HTML 基本合法性 | 7 份 HTML | 自写 Python `HTMLParser` 栈平衡检查 | 7/7 errors=0（含 3 份带历史横幅旧页、plan-summary、v5、config-cache、github-research） | 通过 |
| 宪法 §10：Markdown 结构 | `README.md` | Python 检查围栏/链接/锚点 | 代码围栏 12 个（成对）；本地链接 28 条 missing=[]；TOC 锚点 21 条可解析 | 通过 |

---

## 5. 新发现问题（P0/P1/P2 + 复现证据 + 修复建议）

### P0（阻断）
无。

### P1（交付前必须修）

#### P1-新-01｜README 声明"关键截图存于 docs/assets/qa/"，仓库内无此目录（证据链失实）
- **位置**：`README.md:489`；`.gitignore:8`；对照 `.tmp_learn/qa/review2/`。
- **实际观察**：`README.md:489` 原文「浏览器截图验收；关键截图存于 `docs/assets/qa/`」；执行 `ls -la docs/assets` → `ls: cannot access 'docs/assets': No such file or directory`；`find` 显示候选渲染截图只在 `.tmp_learn/qa/review2/{mermaid.png,mermaid_a.png,mermaid_b.png,dom.html,mermaid_check.html}`，而 `.gitignore:8` 为 `.tmp_learn/`。即：声明指向的路径不存在，实际证据被 git 忽略、不会进入仓库/交付。
- **风险**：评审或验收时按 `README.md:489` 去找 `docs/assets/qa/` 会扑空；属宪法 §10 证据真实性与"无假图/不夸大"红线，比 P2-5 原等级升级。
- **修复建议（二选一）**：A) 把至少 `mermaid_a.png`、`mermaid_b.png` 复制到 `docs/assets/qa/readme-mermaid-1.png`、`readme-mermaid-2.png`（并确认目录不被 .gitignore 忽略）；B) 若坚持不把截图入库，把 `README.md:489` 改为"渲染截图为本轮本地临时证据（`.tmp_learn/qa/review2/`，不入库），未随仓库交付"。
- **验收方式**：按修复后的路径 `ls` 存在，或声明文本与目录事实一致。

#### P1-新-02｜plan-summary 场景一流程仍是旧 16 节点 SVG，且 HR 门缺「驳回」，与本页 Q2 自相矛盾
- **位置**：`docs/plan-summary.html:365`、`:412`、`:418-505`（尤 `:505`）、`:558`、`:1074`。
- **实际观察**：`:412`「16 个节点、4 行」，`n-title` 计数 16；节点为旧拆解（①接入 JD+简历 ②存档&解析准备 ③文本解析 ④结构化抽取 ⑤落库+证据切片 ⑥注入清洗+脱敏 ⑦硬条件闸门 ⑧匹配初评 ⑨证据回验 ⑩确定性聚合 ⑪蓝军复核 ⑫HR 确认门 ⑬出题 ⑭题目校验 ⑮入库&锁定 ⑯展示&导出），与 ADR/v5/README 的 12 主节点 + 2 辅助节点命名不一致；`:505` HR 确认门卡「通过 / 待定 / 淘汰 + 必填理由」缺「驳回」，SVG 无驳回出边；`:558` 脚注「其余『通过 / 待定 / 淘汰』全部由 HR 决定」缺驳回；而同一页 `:1074` Q2 已写「通过 / 待定 / 驳回 / 淘汰 + 驳回回 `match_draft` 重跑」；`:365` 把 Scene1Graph 描述为「入口校验 → 预处理 → 路由 → 执行 → 结果处理」也与 12 节点命名不符。
- **风险**：`plan-summary.html` 在 `README.md:465` 仍被列为「方案总览（讨论稿 v4）」，未标历史；读者按该页 SVG 理解流程会得到 16 节点 + HR 门无驳回的旧口径，实施/评审误用；与 P0-4 的修订目标冲突。
- **修复建议**：二选一——A) 将 `:418-505` 场景一 SVG 对齐 LangGraph 12 节点 + 2 辅助（含 H 四出边、J→UQ、R/FB/补题），`:505` 补「驳回」，`:558` 补「驳回」，`:365` 改为 12 节点描述；B) 若保留讨论稿 v4，在场景一流程区上方加「⚠️ 历史方案图（旧 16 节点拆解，已被 v5 LangGraph 12 节点取代），不作实施依据」，并把 `README.md:465` 标注「历史讨论稿」。建议 A（与 v5 一致）或至少 B。
- **验收方式**：抽取 `:418-505` 文本核对 12 节点/四出边，或历史标注存在；`grep -n '16 个节点'` 为 0 或带历史注记。

#### P1-新-03｜`hr_decisions.decision` 枚举缺「驳回」，与 HR 门语义冲突
- **位置**：`docs/MODULE_DESIGN.md:207`（`hr_decisions{decision(通过/待定/淘汰), ...}`）、`docs/plan-summary.html:943`、`docs/PROJECT_PLAN.md:327`（「HR 在 hr_decisions 中显式选择『通过/待定/淘汰』并填写理由」）。
- **实际观察**：三处数据契约/决策说明只列三选项；而 `README.md:119/131/139/447`、`ADR:61`、`MODULE:23/230/473` 均把「驳回」作为 Scene1 HR 门的合法决策（驳回→回 `match_draft` 重跑）。
- **风险**：按当前 schema 实现，HR 提交「驳回」会被枚举校验拒绝，或需绕道改库；门语义与数据契约不一致，违反宪法 §8 契约一致性。
- **修复建议**：三处统一为 `decision(通过/待定/驳回/淘汰)`（或中文枚举），并注明场景二是否沿用同一枚举（与 P2-新-01 一并定案：建议统一四枚举，场景二「驳回」语义=退回 HR 决定前/重开面试或仅作审计标记，由 lead 定义；或明确 Scene2 不含驳回并让 v5:474 改三枚举）。
- **验收方式**：`grep -n 'decision(通过' docs/MODULE_DESIGN.md docs/plan-summary.html docs/PROJECT_PLAN.md` 输出含「驳回」。

### P2（非阻塞，建议修正/明确）

#### P2-新-01｜场景二终场 `hr_decide` 枚举不一致
- **位置**：`docs/langgraph-architecture.html:474`（及 `:300`）「通过/待定/驳回/淘汰」 vs `README.md:164/168/293`、`docs/MODULE_DESIGN.md:347`、`docs/plan-summary.html:695`「通过/待定/淘汰」。
- **说明**：Scene2 终场是否有「驳回」未统一；建议与 P1-新-03 一并拍板（Scene1 四枚举，Scene2 是否三枚举或四枚举），并同步全部文档。不影响 M0 骨架。

#### P2-新-02｜README 面试鸭参考源只写 `source_question_url`，缺 `source_question_id`
- **位置**：`README.md:424`；对照 `docs/MODULE_DESIGN.md`、v5、`docs/PROJECT_PLAN.md`、`docs/plan-summary.html` 均含 `source_question_id` + `source_question_url`。
- **说明**：若最终口径是"两字段都记"，README 补齐 id；若只要求 url，其它文档删减。非阻塞。

#### P2-新-03｜`PROJECT_PLAN.md` 仍保留旧表名 `workflow_runs`（未标废弃）
- **位置**：`docs/PROJECT_PLAN.md:386`（「每次工作流运行落 `workflow_runs`」）、`:477`（表定义 `workflow_runs | id, workflow_id, ...`）；其余文档统一 `step_runs`（`README.md:128/206/228/411`、`MODULE:80/95/102`）。
- **说明**：`plan-summary.html` 的 `RAG`/审计表也已用 step_runs 口径；建议将 PROJECT_PLAN 两处改 `step_runs` 或标「历史表名，已由 step_runs 取代」。非阻塞。

#### P2-新-04｜README:138 措辞漏「驳回」
- **位置**：`README.md:138`「其他『通过 / 待定 / 淘汰』全部由 HR 决定」。
- **说明**：`README.md:119`/`:139`/`:447` 已含驳回，此处仅句子枚举不全，改为四选项即可。非阻塞。

---

## 6. Top 风险（按影响×可能性排序）

1. **P1-新-01 证据路径失实**（高影响/已发生）：README 明文指向 `docs/assets/qa/`，实际不存在且截图在 gitignore 目录；一旦进入评审/答辩，属"交付证据对不上声明"，直接伤害可信度。**修法成本最低（复制两张 png 或改一句），应在任何交付前闭环。**
2. **P1-新-02 plan-summary 场景一旧 16 节点 SVG**（中高影响/已发生）：唯一一份未更新到 LangGraph 12 节点的"方案总览"，且 HR 门缺驳回，与同页 Q2 自相矛盾；若评委以 plan-summary 为入口读方案，会得到旧流程。**必须修或明确标历史。**
3. **P1-新-03 `hr_decisions.decision` 枚举缺驳回**（中高影响/已发生）：M2 落库时真实阻塞驳回路径；当前是纸面缺陷，改 3 处文本即可消除。
4. **P2 类枚举/命名分歧**（低中影响）：Scene2 HR 枚举 / `source_question_id` / `workflow_runs`——不阻塞 M0，但应在 M1/M2 前收敛，避免代码按不同文档实现。
5. **`.tmp_learn` 临时证据未入库**（中影响/已发生）：除 Mermaid 截图外，其它视觉验收证据若也只在 `.tmp_learn`，均不可复核；建议明确证据入库策略（哪些截图进 `docs/assets/qa/`，哪些仅本地）。

---

## 7. 未验收项（如实声明）

| 项 | 原因 | 状态 |
| --- | --- | --- |
| README 在 GitHub 网页的真实渲染（含 Mermaid 在实际 GitHub 渲染器下的表现） | 本机无 GitHub 网页 200 直连（curl github.com:443 超时）；仅用本地 Edge headless + Mermaid 渲染 DOM/截图验证 | 未验收 |
| 8 个 GitHub 仓库链接的"浏览器打开后页面 200" | 用 `gh api repos/<r>` 验证仓库存在与 html_url（8/8），未逐页用浏览器打开 | 未验收（替代验证已给） |
| README 视觉/排版逐屏复验（除两张 Mermaid 截图外的其余页面观感） | 本轮只打开 `mermaid_a.png`/`mermaid_b.png`；README 其余表格/代码块未逐屏截屏复验；lead 自报"未逐屏复验" | 未验收 |
| `docs/ARCHITECTURE.md` 本体 | 不存在（README:459 已标「待生成·未验收」） | 未验收 |
| M0 运行/代码/测试 | 尚未开始实施（暂无业务代码/测试） | 未验收 |

---

## 8. 给 lead 的下一步建议（最小动作清单）

1. **必做（交付前）**：按 P1-新-01 二选一修 `README.md:489` 与截图入库（建议复制 `mermaid_a.png`/`mermaid_b.png` 到 `docs/assets/qa/` 并验证 Read 可打开）。
2. **必做（M2 前，建议本轮一并做）**：P1-新-02 修 plan-summary 场景一流程/标历史；P1-新-03 三处 `hr_decisions` 枚举补「驳回」。
3. **建议（同一轮顺手）**：P2-新-01~04（Scene2 枚举口径拍板、`source_question_id`、`workflow_runs`、README:138 措辞）。
4. 修完后由蓝军做一次**窄复核**（只验 P1 三项：`ls docs/assets/qa`、抽取 plan-summary 场景一文本、grep 枚举），不重跑全量 8 条（已有证据可复用）。

**最终口径（候选）**：
- **§9 八条：8/8 通过。**
- **整体交付结论：`有条件通过（候选）`——P1-新-01 未关闭前，不得宣告"README 证据链完成/文档可交付"；P1-新-02 / P1-新-03 未关闭前，不得进入 M2 落库实现。**

> ▎ 蓝军自我批判：本轮我最初只做了"对照 lead 自报结论"，直到执行 `ls docs/assets` 与抽取 plan-summary SVG 才抓到 3 项 P1——说明任何"已改完/已验证"的自报都必须用独立命令复核；写进报告的问题都带行号与复现命令，未验证的（GitHub 页面渲染、README 逐屏视觉）已如实列「未验收」，不拿印象充证据。
