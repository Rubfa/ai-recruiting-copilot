# README 复评窄复核报告 — readme-review-002-recheck（蓝军）

| 字段 | 内容 |
| --- | --- |
| 复核对象 | [readme-review-002.md](./readme-review-002.md) 中 P1-新-01/02/03 + P2-新-01~04 的修复（lead 2026-12-19 自报已修） |
| 复核范围 | **只核 7 项**（P1×3 + P2×4）+ 复核所触及的链接/围栏/HTML 平衡/残留枚举；不重跑全量 8 条 |
| 复核方式 | 独立运行命令 + 抽取原文，不采信 lead 自报；文件:行号以复核时为准 |
| 复核人 | evaluator（蓝军） |
| 结论词表 | 通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收 |

> ▎ 军令状：窄复核不是走过场，是对每一项修没修、修得对不对、有没有修出新洞负责。发现一个"自报已修但实际未修"的点，如实写下。

---

## 1. 复核结论

- **P1-新-01：已关闭（通过）** — `docs/assets/qa/` 存在，两张 PNG 与本地渲染截图 sha256 完全一致；README:489 已列文件名。
- **P1-新-02：已关闭（通过）** — 按"标历史方案图"路线修复：plan-summary 副标题 `:412` + 横幅 `:416` + 脚注 `:560` + `hr_decisions` 枚举 `:945` + README 导航 `:461` 五处到位；横幅链接 `langgraph-architecture.html#scene1` 的锚点存在（`langgraph-architecture.html:231` `<section id="scene1">`）。旧 16 节点 SVG 仍在但已明确"历史方案图，不作实施依据"，属路线 B 的预期结果。
- **P1-新-03：已关闭（通过）** — 三处 `hr_decisions` 枚举统一为「通过/待定/驳回/淘汰；驳回仅场景一」，并写明 Scene1 可驳回回 `match_draft`、Scene2 终场为通过/待定/淘汰；5 份主文档旧三选项枚举残留扫描命中 0。
- **P2-新-01/02/03/04：4/4 已关闭/可接受（通过）**。
- **新发现（非阻塞）**：`README.md:489` 全角括号不平衡（`（`×3、`）`×2）——lead 自报"已修复双括号排版"不成立；建议一行修正（详见 §3）。不阻塞 P1 关闭与 M0 开工。
- **整体候选结论**：**P1-新-01/02/03 已关闭；P2 四项已关闭/可接受；§9 八条维持 8/8 通过；无可阻塞的 P0/P1。** README 可交付（候选），M0 可按 ADR/v5/MODULE_DESIGN/README 一致真源开工。

---

## 2. 逐项复核（通过/未通过 + 实际命令/输出证据）

| # | 复核项 | 实际运行的命令 / 输出证据 | 判定 |
| --- | --- | --- | --- |
| 1 | **P1-新-01** 截图路径与入库 | `ls -la docs/assets/qa/` → `readme-mermaid-1.png 131826 bytes`、`readme-mermaid-2.png 141502 bytes`（存在）；`sha256sum` 两文件 = `c2f1c271…3716`、`6ede07d7…bdc9`，与 `.tmp_learn/qa/review2/mermaid_a.png`、`mermaid_b.png` **完全一致**（确为已核验渲染截图）；`sed -n '489p' README.md` 列出 `docs/assets/qa/` 及两文件名；`.gitignore:7` 仅忽略 `.tmp_learn/`，不忽略 `docs/assets/` | 通过 |
| 2 | **P1-新-02** plan-summary 场景一旧图处理 | 抽取 `docs/plan-summary.html:407-425`：`:412` 副标题「⚠️ 历史方案图：v4 旧 16 节点流水线，已被 12 节点 LangGraph Scene1Graph 取代，仅作演进留痕」；`:416` 横幅「⚠️ 历史方案图（v4 旧 16 节点）…不作实施依据。最新流程图与架构见 langgraph-architecture.html」且 `href="langgraph-architecture.html#scene1"`；抽取 `:553-562`：`:560` 脚注含「其余『通过 / 待定 / 驳回 / 淘汰』（驳回仅场景一，回 match_draft 重跑）」；`:945` `hr_decisions…decision(通过/待定/驳回/淘汰；驳回仅场景一)`；`README.md:461` 导航行「⚠️ 场景一 SVG 为旧 16 节点历史图，最新 12 节点流程见 langgraph-architecture.html」；锚点验证 `grep -n 'id="scene1"'` → `docs/langgraph-architecture.html:231`。注：旧 SVG `:507` HR 卡仍为旧三选项，属历史图留痕（路线 B 预期），已由横幅/脚注声明不作实施依据 | 通过 |
| 3 | **P1-新-03** hr_decisions 枚举三处 + Scene2 口径 | `grep -n 'decision(通过\|驳回仅场景一'`：`MODULE_DESIGN.md:207`「decision(通过/待定/驳回/淘汰；驳回仅场景一)…场景一 HR 门可驳回回 match_draft 重跑，场景二终场 hr_decide 为通过/待定/淘汰」；`plan-summary.html:945` 同枚举；`PROJECT_PLAN.md:327`「显式选择『通过/待定/驳回/淘汰』（驳回仅场景一，回 match_draft 重跑；场景二终场为通过/待定/淘汰）」；旧枚举残留 grep（`decision(通过/待定/淘汰)`、`通过 / 待定 / 淘汰」`、`通过/待定/淘汰』`）5 份主文档命中 **0** | 通过 |
| 4 | **P2-新-01** Scene2 hr_decide 枚举 | `docs/langgraph-architecture.html:474` → 「人工 interrupt()：通过/待定/淘汰」（3 选项）；`README.md:164` 图中 `hr_decide…通过 / 待定 / 淘汰 + 非空理由`；`README.md:168`、`:293` 同（`:293` 注「驳回仅场景一」）；`MODULE_DESIGN.md:347` 匹配报告页「通过/待定/驳回/淘汰 + 理由必填；驳回仅场景一」（Scene1 报告页，口径正确）；`plan-summary.html:697` Scene2 HR 卡为「通过 / 待定 / 淘汰」 | 通过 |
| 5 | **P2-新-02** README 面试鸭字段 | `sed -n '424p' README.md` → 「生成结果必须改写并附 `source_question_id / source_question_url`」 | 通过 |
| 6 | **P2-新-03** workflow_runs → step_runs | `grep -n 'workflow_runs\|step_runs' docs/PROJECT_PLAN.md` → `:386`「每次工作流 / Skill 运行落 `step_runs`（旧称 `workflow_runs` 已废弃）」、`:477` 表行 `step_runs`（旧称 `workflow_runs` 已废弃）；README 无命中 | 通过 |
| 7 | **P2-新-04** README:138 枚举 | `sed -n '138p' README.md` → 「其他『通过 / 待定 / 驳回 / 淘汰』全部由 HR 决定（驳回仅场景一，回 match_draft 重跑；场景二终场为通过…）」 | 通过 |
| 8 | 复核所触及的结构检查（窄） | README：Python 检查 links 62 / local 28 / missing [] / TOC 21 / unmatched [] / fences 12 / lines 493；HTML 栈平衡自检：`plan-summary.html` errors=0、`langgraph-architecture.html` errors=0；`plan-summary.html:416` href 锚点存在 | 通过 |
| 9 | 新发现：README:489 括号平衡 | `sed -n '489p' README.md` + Python 计数：全角 `（`×3、`）`×2（半角 0/0）→ 外层「（方案讨论…」未闭合，`、豆包（原始任务书整理）。` 被并入外层括号 | 非阻塞发现（P2） |

---

## 3. 剩余项与建议

### P2-新-05｜`README.md:489` 全角括号不平衡（自报"已修复排版"不成立）
- **证据**：`README.md:489` 原文「DeepSeek Harness（方案讨论、…关键截图存于 `docs/assets/qa/`（如 `readme-mermaid-1.png`、`readme-mermaid-2.png`）、豆包（原始任务书整理）。」——全角开括号 3 个、闭括号 2 个（Python 计数）。
- **影响**：非阻塞（不影响截图路径事实与 P1-01 关闭），但阅读层次错位，且与 lead 自报"已修复双括号排版"不符（自报与制品不一致）。
- **建议一行修正**：把 `（如 \`readme-mermaid-1.png\`、\`readme-mermaid-2.png\`）` 改为 `，如 \`readme-mermaid-1.png\`、\`readme-mermaid-2.png\``，即：
  `DeepSeek Harness（方案讨论、文档撰写与校验、GitHub CLI 调研、浏览器截图验收；关键截图存于 \`docs/assets/qa/\`，如 \`readme-mermaid-1.png\`、\`readme-mermaid-2.png\`）、豆包（原始任务书整理）。`（修正后：开 2 / 闭 2）。
- **验收**：Python 计数 `（` == `）` 且视觉语义通顺。

### P2-新-03 附注（可接受，不阻塞）
- `PROJECT_PLAN.md:477` 的表列仍为 `workflow_id, workflow_version`（表名已是 `step_runs`）；若后续统一为 `graph_id / graph_version` 需同步 MODULE/代码，当前仅记录，不阻塞。

### 未验收项（沿用 review-002，未重跑）
- GitHub 网页真实渲染（本机直连超时，仅本地 Edge headless + Mermaid 渲染）。
- README 除两张 Mermaid 图外的逐屏视觉复验。
- `docs/ARCHITECTURE.md` 本体（待生成）。
- M0 代码/测试（尚未实施）。

### 下一步
1. 修 `README.md:489` 括号（一行），修完我只需 `python` 计数 + 读句确认，不重跑其它项。
2. 无其它 P0/P1 项；窄复核通过后即可关闭 readme-review-002 的遗留项，进入 coder M0 验收节奏。

> ▎ 蓝军自我批判：本轮唯一新发现（括号）恰是 lead 自报"已修"的一项——再次证明"自报完成"必须用制品复核；其余 7 项均有命令输出与 文件:行号 支撑，未验收项未偷换成通过。

---

## 4. 复核补记（P2-新-05 关闭）

- **复核对象**：`README.md:489` 括号排列修正（lead 2026-12-19 16:56 自报已修）。
- **独立复验命令与输出**：
  - `sed -n '489p' README.md` → 「…浏览器截图验收；关键截图存于 `docs/assets/qa/`，如 `readme-mermaid-1.png`、`readme-mermaid-2.png`）、豆包（原始任务书整理）。…」
  - Python 计数：全角 `（` = 2、`）` = 2；半角 `(` = 0、`)` = 0；`lines` = 493。
- **判定**：**通过 — P2-新-05 已关闭**。括号已平衡、语义层次正确（DeepSeek Harness（…）、豆包（原始任务书整理）两级并列清晰）；不重跑其它项。
- **此时点结论**：
  - P1-新-01/02/03：**已关闭**；P2-新-01/02/03/04/05：**已关闭**。
  - readme-review-001 的 P0×4、P1×6、P2×6（含 P2-5 升级为 P1-新-01 后已关闭）与 review-002 的 P1×3、P2×5 **全部关闭**；仅保留非阻塞附注 1 条（`PROJECT_PLAN.md:477` 表列仍为 `workflow_id/workflow_version`，为可接受命名记录，不阻塞）。
  - 仍为「未验收」（非缺陷，见 §3）：GitHub 网页真实渲染、README 除两张 Mermaid 图外的逐屏视觉、`docs/ARCHITECTURE.md` 本体（待生成）、M0 代码/测试（待实施后验收）。
- **下一步**：文档侧遗留项清零，可关闭 readme-review-002；待命进入 coder M0 代码/测试验收。

> ▎ 蓝军自我批判：一行括号也跑命令数，不靠肉眼"看着像对"；未验收项如实保留，不把"文档关闭"说成"项目验收完成"。
