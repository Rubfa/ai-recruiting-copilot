# README / 活文档集评审 003（清理后复评）

- 评审人：evaluator（蓝军，task-4）
- 评审时间：2026-12-19（Asia/Shanghai）
- 评审范围：清理旧讨论文档后的**活文档集**——`README.md`、`docs/MODULE_DESIGN.md`、`docs/PROJECT_PLAN.md`、`docs/adr-001-langgraph.md`、`docs/langgraph-architecture.html`、`docs/config-cache-architecture.html`、`docs/assets/qa/readme-mermaid-1.png`、`docs/assets/qa/readme-mermaid-2.png`；`docs/reviews/*` 为历史审计，不作为「当前方案」阅读，也不当作活文档断链判断依据。
- 依据：`C:\Users\23326\.dsh\AGENTS.md` §10（证据矩阵与结论词表）、§9（新鲜证据）、§13（停工条件）、§15（QA 门）、lead 下发的 task-4 约束、`docs/reviews/readme-review-001.md`、`docs/reviews/readme-review-002.md`、`docs/reviews/readme-review-002-recheck.md`。
- 写域声明：本报告仅写入 `docs/reviews/readme-review-003-post-cleanup.md`；未修改 README、主文档、代码、测试/评分资产，未安装依赖，未跑网络大调研。

## 0. 结论摘要

**总判定：有条件通过（文档清理验收通过；存在 2 处 P1 口径/可追溯性不一致需 lead 修正后闭合，不改变架构与实施方向）。**

| 项 | 结果 |
| --- | --- |
| 清理范围核对（7 份旧文档 + `.tmp_learn/`） | 通过：全部 GONE；保留清单与 lead 口径一致 |
| 旧文档引用清除 | 通过：6 个活文档无旧文档路径/文件名残留（仅 `.tmp_learn` 工具忽略项文案见 P2-04） |
| 本地链接 / 锚点 / 围栏 / HTML 标签平衡 | 通过：全部 `missing=[]`、围栏成对、HTMLParser `tags_ok=True` |
| review-001/002/recheck 遗留项 | 通过：此前已关闭项逐条复查仍关闭 |
| HR 门 1 道 + 四出边 | 通过：4 份真源一致，驳回回上游重跑、待定不推进 |
| 阈值「v0.1 默认待校准」措辞 | 通过：README / MODULE_DESIGN / PROJECT_PLAN / HTML / ADR 均一致，无「公司口径」写法 |
| 年龄/性别不做硬门槛 | 通过：README / MODULE_DESIGN / PROJECT_PLAN 11 处均保留 |
| Q1–Q5 默认建议与风险说明 | 通过（README 表含风险说明）；MODULE_DESIGN §8 缺风险列 → P2-04 |
| Mermaid 块与真源一致 | 通过（文本一致性）；本轮未重渲染 → 视觉渲染记未验收 |
| 未验收声明诚实 | 通过：无「已实现/已运行/已通过」失实声明 |
| 清理后调研证据可追溯性 | **变更请求（P1-01）**：`PROJECT_PLAN.md:44` 称 15 个仓库，但表仅 13 行，2 个仓库在活文档中无名字/URL |
| M0 金标集规模一致性 | **变更请求（P1-02）**：`PROJECT_PLAN.md:504`「2 JD + 6 简历」与 README / MODULE_DESIGN「3 JD × 10–15」冲突 |
| 当前是否有代码/测试 | 无 → 按「未验收」处置（非缺陷） |
| 发现计数 | P0 = 0 / P1 = 2 / P2 = 4 |

**当前是否可进入实施**：**可以按当前方案进入实施**；前置条件（不阻塞开工、但须在 M0 交付收口前改完）：① 修正 P1-01、P1-02 两处 `PROJECT_PLAN.md` 口径；② P2 四项建议随手同步。理由：架构/门控/阈值/公平政策与真源一致，无断链，无信息缺口会改变 M0–M1 实现路径；两处 P1 属文档口径内部不一致，其中 P1-02 直接影响 M0 金标集交付范围，须在 M0 fixtures 落盘前统一。

**Top 风险**：
1. **P1-02 金标集规模冲突**：若 coder 按 `PROJECT_PLAN.md:504` 只做 2 JD + 6 简历，则 README/MODULE_DESIGN 声明的「3 JD × 10–15」验收无法成立，会触发 M0 返工。
2. **P1-01 调研可追溯性缺口**：原 `docs/github-research.html` 已删，15 vs 13 的差额 2 个仓库在当前仓库无任何名字/URL，复评无法核对；若被追问「15 个是哪 15 个」只能口头恢复记忆。
3. **历史审计依赖**：`docs/reviews/*` 引用了已删旧文档路径；它们是历史记录而非活文档，后续阅读须以本报告 §2 清理事实为准，避免误判断链。

## 1. 证据矩阵

> 结论词表严格取自宪法 §10：`通过` / `未通过` / `变更请求` / `非阻塞发现` / `未验收`。

| # | 规则来源 | 对应文件/产物 | 验证方式 | 实际观察 | 结论 |
| --- | --- | --- | --- | --- | --- |
| 1 | 宪法 §10 证据矩阵格式 | 本报告 | 落盘文件检查 | 五列齐全，结论仅用词表 | 通过 |
| 2 | task-4 清理范围 | 仓库根目录 + `docs/` + `.tmp_learn/` | `ls -la`、`find . -maxdepth 2`、逐路径存在性检查 | 7 个旧文档与 `.tmp_learn/` 全部 GONE；根目录仅 `README.md`、`.gitignore`、`docs/`、`.idea/`、`.venv/` | 通过 |
| 3 | task-4 保留清单 | 活文档 + assets | `wc -l`、`sha256sum` | README 487 行；MODULE_DESIGN 497；PROJECT_PLAN 571；ADR 133；langgraph HTML 625；config-cache HTML 746；2 张 PNG 存在且 sha256 与前轮一致 | 通过 |
| 4 | 清理后旧文档引用清除 | 6 个活文档 | `grep -nE 'plan-summary\|scene1-architecture\|scene1-decisions-research\|github-research\|readme-benchmark\|platform-study-notes\|docs/architecture\.html\|\.tmp_learn'` | 旧文档名 0 命中；仅 `README.md:325`、`docs/MODULE_DESIGN.md:363` 出现 `.tmp_learn` 忽略项文案（见 P2-02） | 通过 |
| 5 | README 顶部导航与文档导航表 | `README.md:17`、`README.md:456-464` | 脚本提取 toc 锚点并核对 | 21 条锚点全部命中标题；待生成文档仅以代码片段出现，不冒充链接 | 通过 |
| 6 | 本地链接有效（Markdown） | README / MODULE_DESIGN / PROJECT_PLAN / ADR | 脚本解析相对链接并 `os.path.exists` | README local=20 missing=[]；MODULE local=13 missing=[]；PROJECT_PLAN local=8 missing=[]；ADR 0 链接；`bad_anchors=[]` | 通过 |
| 7 | Markdown 围栏平衡 | 4 个 md 文件 | 逐行统计三反引号 | README 12（偶）、MODULE_DESIGN 6（偶）、PROJECT_PLAN 10（偶）、ADR 0 | 通过 |
| 8 | HTML 标签平衡 | `langgraph-architecture.html`、`config-cache-architecture.html` | Python `HTMLParser` 维护栈 | 两者 `tags_ok=True errors=[] unclosed=[]` | 通过 |
| 9 | HTML 本地链接 | `config-cache-architecture.html` 文档关系卡 | 提取 `href` 相对路径并核对存在性 | local_links=4，`missing=[]`（指向 `MODULE_DESIGN.md`、`langgraph-architecture.html`、`PROJECT_PLAN.md`、`../README.md`）；宿主机锚点 `bad_anchor=[]` | 通过 |
| 10 | 图片资产存在且未损坏 | `docs/assets/qa/readme-mermaid-1.png`、`-2.png` | `ls -l` + `sha256sum` | 131826 / 141502 bytes；哈希与上一轮一致 | 通过 |
| 11 | HR 门：唯一 1 道 + 四出边，驳回回上游、待定不推进 | `README.md:119,131-134,139`；`docs/MODULE_DESIGN.md:230,390`；`docs/PROJECT_PLAN.md:327,338`；`docs/langgraph-architecture.html` scene1；`docs/adr-001-langgraph.md` Q2 | 全文逐条对照 | 5 份真源一致：`hr_gate` 唯一 interrupt 门，通过→出题、驳回→回 `match_draft` 新运行、待定→挂起不推进、淘汰→留痕 END；理由必填；场景二终场门写清豁免 | 通过 |
| 12 | 蓝军阈值 10 分制 >1.5 ≈ 100 分制 15 或任一维差 ≥2 | `README.md:92,118,290,448`；`docs/MODULE_DESIGN.md:68,206`；`docs/PROJECT_PLAN.md:325-326`；`docs/langgraph-architecture.html` scene1/decisions | 正则抽取阈值并逐处比对 | 全处一致：均分差 >1.5（10 分制，等价 100 分制 15 分）或任一维 0–10 分差 ≥2；复评 ≤1 次；无遗漏旧阈值 | 通过 |
| 13 | 年龄/性别不做硬门槛 | `README.md:262-263,423`；`docs/MODULE_DESIGN.md:69,123,195`；`docs/PROJECT_PLAN.md:322` | grep 关键词逐条阅读 | 均写明年龄/性别不设门槛、不进评分视野/评分视图；学历 B 方案一致 | 通过 |
| 14 | Q1–Q5 待拍板项含默认建议与风险说明 | `README.md:442-452`；`docs/MODULE_DESIGN.md:470-482` | 对照表格行 | README 表含「默认建议 + 风险/说明」5 行齐全；MODULE_DESIGN §8 含默认口径与「需要你」确认项，但无独立风险列（见 P2-04） | 通过 |
| 15 | 阈值「v0.1 默认值、待黄金集校准」措辞 | `README.md:92,448`；`docs/MODULE_DESIGN.md:68`；`docs/PROJECT_PLAN.md:325` | grep 75/60/45 与校准 | 均写「v0.1 默认值，待黄金集校准后锁定（不是固定口径）」；无「公司口径/最终口径」写法 | 通过 |
| 16 | Mermaid 块与真源一致 | `README.md` 场景一/场景二/面试图；`docs/langgraph-architecture.html` scene1/scene2/decisions；`docs/MODULE_DESIGN.md` | 文本节点/边对照 + 渲染抽取 | 场景一 12 主节点 + 2 辅助回退（`repair_evidence`、`question_supplement`）+ 1 人工门四出边 + 2 轮不过 `unqualified`；场景二 13 节点、2 处 interrupt、追问 ≤2/总轮次 12；与 HTML/MODULE 文本一致；本轮未重渲染（见未验收 U-03） | 通过 |
| 17 | 未验收声明诚实 | README:26-34,300,407,411-415；MODULE_DESIGN:6,497；PROJECT_PLAN:543-552；ADR:6,118,133；langgraph HTML 05 节 | grep `已实现\|已运行\|已通过\|已完成\|已验收` | 无失实完成声明；命中项均为「未验收」声明或设计目标文案（如 Mermaid「报告已交付」节点） | 通过 |
| 18 | 数据模型改用 `step_runs` | `docs/PROJECT_PLAN.md:386,477` | 阅读行 | 主体统一为 `step_runs`；表列仍为 `workflow_id/write workflow_version`（旧称已注记，见 P2-03） | 非阻塞发现 |
| 19 | 清理后调研项目可追溯 | `README.md:468-479`；`docs/PROJECT_PLAN.md:44-60`；`docs/adr-001-langgraph.md:31,126-131` | 逐表计数 + 链接存在性 + 与旧称对照 | README 8 个项目均带真实 GitHub URL；ADR 4 个项目均能在 PROJECT_PLAN 表找到；PROJECT_PLAN:44 称 15 个但表仅 13 行，2 个仓库无名字/URL（见 P1-01）；「4 流派 / 8 条借鉴建议」展开随调研页已删 | 变更请求 |
| 20 | M0 金标集规模口径一致 | `docs/PROJECT_PLAN.md:504`；`README.md:294,395,428,435`；`docs/MODULE_DESIGN.md:333,459` | 全文 grep「2 JD\|6 简历\|3 JD\|10–15」 | PROJECT_PLAN:504 写「2 JD + 6 简历」；README/MODULE_DESIGN 四处写「3 JD × 10–15 份简历」；PROJECT_PLAN 仅此一处 2+6（见 P1-02） | 变更请求 |
| 21 | 清理后 docs 描述不误导 | `README.md:27,397` | 阅读行 | 仍写 `docs/` 为「方案与调研文档」「方案与调研」，调研文档已删（见 P2-01） | 非阻塞发现 |
| 22 | 活文档内工具/旧名残留 | `README.md:325`；`docs/MODULE_DESIGN.md:363`；`.gitignore:7` | grep `.tmp_learn` + 读 `.gitignore` | 两处文案写 `.gitignore` 排除 `.tmp_learn`，`.gitignore:7` 仍列 `.tmp_learn/`，目录已删（见 P2-02） | 非阻塞发现 |
| 23 | 当前是否存在业务代码/测试 | 仓库根目录 | `find . -maxdepth 2`（排除 `.venv/.idea`） | 除 README 与 docs 外无任何代码/测试/配置产物；`git status` 报 not a git repository | 未验收 |
| 24 | 外部链接/GitHub 网页真实渲染 | README/PROJECT_PLAN 外链；GitHub | 本轮按约束不跑网络大调研 | 仅语法存在与历史截图记录；未联网复验 | 未验收 |
| 25 | 待生成交付文档 | `docs/ARCHITECTURE.md`、`PROMPT_DESIGN.md`、`CHALLENGES.md`、`EVAL_REPORT.md`、`DEMO_SCRIPT.md` | 文件存在性 | 均未生成；README:458-464、MODULE_DESIGN:490-495 已诚实标注待生成 | 未验收 |
| 26 | 截图/录屏等视觉证据 | `docs/assets/qa/*`、演示视频 | 本轮未重跑浏览器/未生成视频 | 仅两张 Mermaid 静态 PNG 在库；README 其余逐屏视觉与视频未验收 | 未验收 |

## 2. 清理核对（事实层）

| 项 | 核对命令 | 实际观察 | 结论 |
| --- | --- | --- | --- |
| 已删旧文档 | `for f in docs/architecture.html docs/scene1-architecture.html docs/scene1-decisions-research.html docs/plan-summary.html docs/github-research.html docs/readme-benchmark.md docs/platform-study-notes.md; do [ -e "$f" ] && echo "EXISTS $f" \|\| echo "GONE $f"; done`；`ls -d .tmp_learn` | 7 个文件全部 GONE；`.tmp_learn` 不存在 | 通过 |
| 保留活文档 | `ls docs`、`ls -R docs`、`wc -l` | `docs/` 下活文档 5 份：`MODULE_DESIGN.md`（497 行）、`PROJECT_PLAN.md`（571）、`adr-001-langgraph.md`（133）、`langgraph-architecture.html`（625）、`config-cache-architecture.html`（746）；另根目录 `README.md`（487）；`assets/qa/` 2 张 PNG、`reviews/` 3 份历史评审；7 个已删文档均不在列 | 通过 |
| 历史评审保留 | `ls -l docs/reviews` | `readme-review-001.md` 38104、`readme-review-002.md` 28887、`readme-review-002-recheck.md` 10121 | 通过 |
| 暂存/环境目录 | `ls -a` | `.gitignore`、`.idea/`、`.venv/` 存在（本地环境，不属交付）；无 `.git/` | 通过（本地环境不影响文档验收） |
| 资产哈希 | `sha256sum docs/assets/qa/*.png` | `readme-mermaid-1.png` `c2f1c271…5203716`；`readme-mermaid-2.png` `6ede07d7…5aabdc9` | 通过 |

> 说明：`.gitignore` 共 17 行，第 7 行为 `.tmp_learn/`，属预防性忽略，无害（见 P2-02）。

## 3. 发现清单

### P0（阻塞/红线）

无。

### P1（重要，需 lead 修正；不阻塞开工，但须在 M0 fixtures 落盘前闭合）

**P1-01 调研仓库数量与可追溯性不闭合**
- 位置：`docs/PROJECT_PLAN.md:44` vs `docs/PROJECT_PLAN.md:48-60`；旁证 `README.md:472-479`、`docs/adr-001-langgraph.md:31,126-131`。
- 观察：`:44` 写「已精读 15 个代表性仓库（README / 目录树 / 关键源码）。调研结论（4 流派、设计模式对比、8 条借鉴建议）摘要如下表（原调研页已清理，不纳入交付）」，但 §2 表实际 13 行（脚本按表格行计数 13）；README「参考项目」表 8 行；ADR §7 点名 4 个。`github-research.html` 已删后，差额 2 个仓库在活文档中**没有任何名字或 URL**，同句的「4 流派/8 条借鉴建议」展开也随原页消失。
- 影响：对外/评审问「15 个是哪 15 个」无法核对，证据链在清理后断了一截；「8 条借鉴建议」无法与表格逐条对应。
- 修复建议（二选一）：
  - 推荐：保留 15 的表述时，在 `PROJECT_PLAN.md` §2 表补 2 行（仓库名 + GitHub URL + 借鉴/拒绝要点），或加一条脚注列出 2 个仓库名与 URL；同时把「8 条借鉴建议」逐条落到表的「借鉴」列或在句后括注 8 条清单。
  - 备选：将 `:44` 改为「已精读 13 个代表性仓库」，删去 15 与无法核对的 8 条计数。

**P1-02 M0 金标集规模口径冲突**
- 位置：`docs/PROJECT_PLAN.md:504`（§9 M0 行）vs `README.md:294,395,428,435`、`docs/MODULE_DESIGN.md:333,459`（§7 M0 行）。
- 观察：PROJECT_PLAN:504 交付物写「金标数据集（2 JD + 6 简历）」；README 与 MODULE_DESIGN 四处写「3 JD × 10–15 份简历」。`grep` 确认 PROJECT_PLAN 仅 `:504` 一处 2+6。MODULE_DESIGN:484 声明「与 PROJECT_PLAN §5.1–§5.8、§7、§11、§12 同步」，§9 未在同步声明内，因此该处仍是未对齐的旧口径。
- 影响：M0 验收信号（「fixtures 落盘」）缺少可判定的规模；coder 若按 2+6 交付，README/MODULE_DESIGN 的评测集规模主张不成立，评测无法覆盖强/中/弱、学历不足、学历缺失、论文与无论文、经历存疑、注水等场景（MODULE_DESIGN:333 列出的场景至少需要 10+ 简历）。
- 修复建议：以真源 `MODULE_DESIGN.md` 为准，把 `PROJECT_PLAN.md:504` 改为「金标数据集（3 JD × 10–15 简历，M0 至少落盘 3 JD + 10 简历，余量沿用至 M4 扩到 10–15）」；或在三处统一写明「M0 最小 2 JD + 6 简历（冒烟），M1 起扩至 3 JD × 10–15（评测口径）」，保证四处数字可同时成立。

### P2（非阻塞发现，建议顺手修正）

**P2-01 清理后 docs 描述仍称「调研」**
- 位置：`README.md:27`（「当前仓库只有 `docs/` 方案与调研文档以及本 README」）、`README.md:397`（目录树「docs/ # 方案与调研（见下方文档导航）」）。
- 观察：调研文档已删除，`docs/` 当前只有 5 份方案/设计/ADR/HTML 活文档 + assets + 历史 reviews（根目录另有 README）。
- 修复建议：`README.md:27` 改为「`docs/` 方案与设计文档（`docs/reviews/` 为历史评审归档）」；`:397` 注释改为「方案与设计文档（历史评审见 reviews/）」。

**P2-02 `.tmp_learn` 残留文案与忽略项**
- 位置：`README.md:325`（「`.gitignore` 排除 `.env / data / .venv / .tmp_learn`」）、`docs/MODULE_DESIGN.md:363`（同款列表）、`.gitignore:7`（`.tmp_learn/`）。
- 观察：目录已删除，`.gitignore` 仍忽略它，文案仍把 `.tmp_learn` 列为排除项。无功能影响。
- 修复建议：从两处文案中删去 `.tmp_learn`（或注明「历史临时目录，已清理，忽略项保留防回归」）；`.gitignore:7` 可保留为预防性忽略，也可同步删除。

**P2-03 数据模型旧称残留**
- 位置：`docs/PROJECT_PLAN.md:477`（`step_runs` 行表列仍为 `workflow_id, workflow_version`，已注「旧称 `workflow_runs` 已废弃」）。
- 观察：与 `:386` 的 `step_runs` 命名统一，但列名旧称未改；此前 review-001 已记为可接受命名记录。
- 修复建议：v0.1 保留并沿用附注即可；如要零歧义，可改为 `step_id / step_version` 并附旧称映射。

**P2-04 MODULE_DESIGN §8 未单列风险说明列**
- 位置：`docs/MODULE_DESIGN.md:470-482`（表头「项 | 当前状态/本方案采用口径 | 需要你」）。
- 观察：Q1–Q5 默认口径与需确认项齐全，但风险说明只在 `README.md:442-452` 表内给出；真源侧未引用该风险列。
- 修复建议：在 §8 表后加一句「风险说明见 README『待拍板 Q1–Q5』表风险/说明列」，或补一列「风险/说明」。

## 4. review-001 / review-002 / recheck 遗留项复核（仍关闭核对）

| 历史项 | 本轮核对方式 | 实际观察 | 结论 |
| --- | --- | --- | --- |
| HR 门 1 道 + 四出边、驳回回上游重跑、待定不推进 | 逐文件对照（见证据矩阵 #11） | README/MODULE_DESIGN/PROJECT_PLAN/ADR/label HTML 一致 | 仍关闭（通过） |
| 蓝军阈值 10 分制 >1.5 ≈ 100 分制 15 或任一维差 ≥2 | 正则抽取比对（#12） | 4 份真源一致 | 仍关闭（通过） |
| 阈值 75/60/45 为 v0.1 默认、待黄金集校准 | grep + 阅读（#15） | 无「公司口径」写法，均带待校准限定 | 仍关闭（通过） |
| 年龄/性别不做硬门槛 | grep 11 处（#13） | 全部保留脱敏与不设门槛表述 | 仍关闭（通过） |
| Q1–Q5 默认建议 | README 表 + MODULE §8（#14） | 5 项均有默认值与确认人 | 仍关闭（通过；P2-04 为非阻塞补充建议） |
| 旧文档引用清除 | 精确 grep（#4） | 仅 `.tmp_learn` 2 处（工具忽略项文案，非旧文档引用） | 仍关闭（通过；P2-02 为非阻塞） |
| 链接/导航有效 | 脚本解析（#5,#6,#9） | 全部 `missing=[]`、锚点全部命中 | 仍关闭（通过） |
| Mermaid 块与真源一致 | 文本对照（#16） | 12 节点 + 2 辅助、1 门四边、13 节点 2 interrupt 一致 | 仍关闭（通过；视觉未重渲染记未验收） |
| 未验收声明诚实 | grep（#17） | 无失实完成声明 | 仍关闭（通过） |
| README:489 括号（P2-新-05） | `sed -n '489p'` + 行数 | 行仍在、括号平衡（全角 2/2、半角 0/0） | 仍关闭（通过） |
| `PROJECT_PLAN.md:477` 旧称（历史非阻塞附注） | 阅读行 | 仍为 `workflow_id/workflow_version` + 附注 | 仍为非阻塞（P2-03） |

## 5. 必查 3 个已知风险点专节

1. **HR 驳回必须回上游重跑、待人工不得推进**：`README.md:139`「通过 → 出题；待定 → 保持挂起、不进入下游；驳回 → 回 `match_draft` 重跑；淘汰 → 留痕结束」，配合 `:131-134` 图边与 `MODULE_DESIGN.md:230,390`、`PROJECT_PLAN.md:327,338`、`langgraph-architecture.html` scene1 文本 → **通过**（5 份真源一致）。场景二豁免在 `README.md:138` 写明。
2. **阈值 7.5/6.0/4.5 只能是待校准 v0.1 默认值**：`README.md:448`「分级 75 / 60 / 45（0–10 制 7.5 / 6.0 / 4.5）为 v0.1 默认值，待黄金集校准后锁定」，`MODULE_DESIGN.md:68` 标「待黄金集校准」；全库无「公司口径」表述 → **通过**。
3. **年龄/性别不做硬门槛**：`README.md:262-263,423`、`MODULE_DESIGN.md:69,123,195`、`PROJECT_PLAN.md:322` 共 11 处均写明不设门槛/不进评分视图 → **通过**。

## 6. 未验收项（如实挂账，非缺陷）

| 编号 | 未验收内容 | 原因/现状 | 计划验收点 |
| --- | --- | --- | --- |
| U-01 | M0–M5 业务代码、测试、评测脚本、fixtures | 仓库当前无任何代码/测试产物（清理核对 `find` 结果）；按宪法 §8/§9 无运行证据不得标通过 | coder 交付后独立读代码 + 跑验收命令出证据矩阵 |
| U-02 | GitHub 外链可达性 / 网页真实渲染 | 本轮按 task-4 约束不跑网络大调研；历史记录显示本机直连 GitHub 超时，未复验 | 网络可用时抽验或由 lead 决定是否降级 |
| U-03 | README 除两张 Mermaid 图外的逐屏视觉、Mermaid 本轮重渲染 | 本轮未启动浏览器/渲染器；文本一致性已核对 | 文档/UI 里程碑截图时验收（`docs/assets/qa/`） |
| U-04 | `docs/ARCHITECTURE.md`、`PROMPT_DESIGN.md`、`CHALLENGES.md`、`EVAL_REPORT.md`、`DEMO_SCRIPT.md` | 均未生成；README:458-464 与 MODULE_DESIGN:490-495 已标注待生成 | M5 交付收口前补齐并复评 |
| U-05 | 演示视频（≥2 min）、E2E 冒烟、Docker/洁净环境复验 | 无代码/无视频 | M5 |
| U-06 | `docs/reviews/*` 历史报告内引用的旧文档路径 | 历史审计文本，非活文档；不按断链处理 | 无需修复；以本报告 §2 为准 |

## 7. 下一步

1. lead 修正 P1-01 / P1-02（`docs/PROJECT_PLAN.md` 两处行级修正，建议同步 P2-01/02）；修完回本报告对应条目复核，可关闭 task-4 文档侧遗留。
2. P2-03/P2-04 可并入下次文档同步，不阻塞。
3. M0 起 coder 交付后，由 evaluator 独立读代码与测试、运行验收命令并贴实际输出，按同一证据矩阵口径出代码评审报告（`docs/reviews/code-review-*.md`）。
4. 本轮复验命令可复用（在仓库根执行）：
   - 旧文档引用：`grep -nE 'plan-summary|scene1-architecture|scene1-decisions-research|github-research|readme-benchmark|platform-study-notes|docs/architecture\.html|\.tmp_learn' README.md docs/MODULE_DESIGN.md docs/PROJECT_PLAN.md docs/adr-001-langgraph.md docs/langgraph-architecture.html docs/config-cache-architecture.html`
   - 口径冲突：`grep -nE '2 JD|2 JD \+ 6|3 JD|10–15' docs/PROJECT_PLAN.md README.md docs/MODULE_DESIGN.md`
   - 链接/围栏/HTML 平衡：本轮脚本已跑，结果见 §1。

> 蓝军自我批判：本轮没有采信「已清理」的口头口径——逐文件确认缺失/存在、用哈希确认资产未动、用脚本跑链接与标签平衡。两处 P1 是清理动作暴露的活文档内部不一致（旧调研页和旧 M0 口径原本就散了），不是清理造成的新增断链；但既然被发现，就不能因为「跟清理无关」而放水。未验证的网络与视觉项如实挂未验收，不拿「文档检查通过」冒充「项目验收完成」。

---

## 8. 窄复核补记（P1-01 / P1-02 / P2-01 / P2-02 / P2-03 修复复核）

- 复核时间：2026-12-19（Asia/Shanghai）；复核范围：仅定向复核 lead 声明的 5 项修复 + 回归式结构检查，不重跑全量评审。
- 复核命令（仓库根）：
  - `grep -nE '15 个|2 JD|3 JD|10–15|已梳理|代表性仓库' docs/PROJECT_PLAN.md`
  - `sed -n '44p;47,60p;386p;477p;504p' docs/PROJECT_PLAN.md`
  - `grep -n '.tmp_learn' README.md docs/MODULE_DESIGN.md docs/PROJECT_PLAN.md docs/adr-001-langgraph.md docs/langgraph-architecture.html docs/config-cache-architecture.html .gitignore`
  - `grep -nE 'workflow_|graph_id|graph_version|thread_id|prompt_version' docs/PROJECT_PLAN.md docs/MODULE_DESIGN.md README.md`
  - `sed -n '27p;325p;397p' README.md`；`sed -n '363p' docs/MODULE_DESIGN.md`；`cat .gitignore`
  - Python：4 个 md 本地链接/锚点/围栏统计；2 份 HTML `HTMLParser` 栈校验；`sed -n '48,60p' docs/PROJECT_PLAN.md | grep -c 'github.com'`。

| 项 | 规则来源（原发现） | 实际观察（本轮新鲜输出） | 结论 |
| --- | --- | --- | --- |
| P1-01 调研仓库数量与可追溯性 | §3 P1-01；`docs/PROJECT_PLAN.md:44` | `:44` 现为「已梳理 13 个代表性仓库（README / 目录树 / 关键源码），表中均带仓库链接；调研摘要如下表（原调研页已清理，不再作为独立交付）」；`:48-60` 表 13 行、`grep -c 'github.com'`=13；`grep '15 个'` 0 命中；`15 个/4 流派/8 条` 无源计数已去除 | **已关闭（通过）** |
| P1-02 M0 金标集规模 | §3 P1-02；`docs/PROJECT_PLAN.md:504` | `:504` 现为「金标数据集（3 JD × 10–15 份简历，见 Mod-09）」；`grep '2 JD'` 0 命中；与 README:294,395,428,435 / MODULE_DESIGN:333,459 一致 | **已关闭（通过）** |
| P2-01 README「调研」措辞 | §3 P2-01；`README.md:27,397` | `:27` 现为「当前仓库只有 `docs/` 方案文档以及本 README…」；`:397` 现为「docs/ # 方案（见下方文档导航）」；无「方案与调研」残留 | **已关闭（通过）** |
| P2-02 `.tmp_learn` 残留 | §3 P2-02；`README.md:325`、`docs/MODULE_DESIGN.md:363`、`.gitignore:7` | `README.md:325` 排除列表为 `.env / data / .venv`；`MODULE_DESIGN.md:363` 已无 `.tmp_learn`；`.gitignore` 已删 `.tmp_learn/` 行（16 行，无 `.tmp_learn`）；6 个活文档 + `.gitignore` 的 grep `.tmp_learn` 退出码 1（0 命中） | **已关闭（通过）** |
| P2-03 数据模型旧称 | §3 P2-03；`docs/PROJECT_PLAN.md:477`（`:386`） | `:477` 现为 `step_runs` 列：`id, graph_id, graph_version, thread_id, application_id, node, input_hash, output_json, error, latency, cost_tokens, trace_id, prompt_version, created_at`；`:386` 保留 `step_runs` 描述；4 md 文件 `workflow_` 计数均为 0；`graph_id/graph_version/thread_id` 与 MODULE_DESIGN:296 节点级字段（node、input_hash、output_json、error、latency、cost/tokens、trace_id、prompt_version）口径一致 | **已关闭（通过）** |
| P2-04 MODULE §8 风险列 | §3 P2-04；`docs/MODULE_DESIGN.md:470-482` | 本轮未改；风险说明仍在 README:442-452 | **仍为「非阻塞发现」**（保留，不阻塞） |
| 回归：链接/锚点 | 本报告 §1 #6 | README local=41 missing=[] bad_anchors=[]；MODULE local=13 missing=[]；PROJECT_PLAN local=8 missing=[]；ADR 0；无新增断链 | 通过 |
| 回归：围栏 | 本报告 §1 #7 | README 12、MODULE 6、PROJECT_PLAN 10、ADR 0，均成对 | 通过 |
| 回归：HTML 标签 | 本报告 §1 #8 | `langgraph-architecture.html` errors=[] unclosed=[]；`config-cache-architecture.html` errors=[] unclosed=[] | 通过 |
| 回归：旧文档名残留 | 本报告 §1 #4 | 6 个活文档 grep `plan-summary|scene1-architecture|scene1-decisions-research|github-research|readme-benchmark|platform-study-notes|docs/architecture\.html` 退出码 1（0 命中） | 通过 |

- **P1-01 / P1-02：均已关闭。P2-01 / P2-02 / P2-03：均已关闭。P2-04：仍为非阻塞发现（保留）。**
- 当前发现计数更新：**P0 = 0，P1 = 0，P2 = 1（仅 P2-04 非阻塞）**。
- 仍为「未验收」（非缺陷，与 §6 一致）：U-01 代码/测试/pytest；U-02 GitHub 外链可达性/网页真实渲染；U-03 README 其余逐屏视觉与 Mermaid 本轮重渲染；U-04 待生成 5 份文档；U-05 视频/E2E/洁净环境复验；U-06 历史评审内旧路径。
- 结论：**清理后活文档集复评关闭——有条件通过的条件已满足，转为通过（文档评审范围）**；M0 可按现行真源开工；M0 起代码/测试仍按「未验收」待 coder 交付后独立评审。

> ▎ 蓝军补记：不采信「已改」自报——逐行 `sed` 看改动结果、逐项 `grep` 确认旧值归零、重跑链接/HTML 结构。P2-04 本轮未改就如实保留，不为了清零把非阻塞说成通过。

- 下一轮复验命令（同 §7，可加）：`grep -nE 'workflow_|15 个|2 JD|\.tmp_learn' README.md docs/*.md docs/*.html .gitignore`（期望 0 命中）。
