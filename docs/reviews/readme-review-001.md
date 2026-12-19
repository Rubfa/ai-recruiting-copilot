# README 方案评审报告 · readme-review-001

| 字段 | 内容 |
| --- | --- |
| 评审对象 | `README.md`（41,187 bytes · 469 行 · 方案版） |
| 评审角色 | 评估 Agent（蓝军），只读评审、只写 `docs/reviews/**` |
| 评审时间 | 2026-12-19 |
| 对照基线 | `docs/MODULE_DESIGN.md`（v1.0）、`docs/adr-001-langgraph.md`、`docs/langgraph-architecture.html`（v5）、`docs/plan-summary.html`（v4）、`docs/config-cache-architecture.html`、`docs/PROJECT_PLAN.md`、`docs/readme-benchmark.md`、`docs/scene1-architecture.html`（v2.0）、`docs/github-research.html`、`C:\Users\23326\.dsh\AGENTS.md` §10 |
| 评审边界 | 未修改 README / docs / 业务代码；未安装依赖；未运行构建/测试；mermaid 渲染与原始任务书核对列为「未验收」 |

---

## 1. 结论摘要

**总体判断：不通过当前版本直接定稿**（代码尚未开工，"定稿"指 README 口径与上游方案对齐）。README 的结构、诚实状态声明、11 维评分数据、学历 B/公平边界、里程碑与参考项目溯源整体扎实；但**两张核心 Mermaid 流程图与 ADR-001 / v5 最新图不一致**、**"分级阈值固定"与待校准口径自相矛盾**、**HR 人工门"驳回回上游重跑 / 待人工不得推进"规则缺失**，叠加 5 处 P1 级口径/可复现缺口，需修订后再进入实施阶段。

| 结论词 | 计数 |
| --- | --- |
| 通过 | 21 |
| 未通过 | 3 |
| 变更请求 | 8 |
| 非阻塞发现 | 5 |
| 未验收 | 3 |
| 合计（证据矩阵行） | 40 |

**Top 3 风险**
1. **P0 · 流程图与上游当前图冲突**：`README.md:104-130` 场景一、`README.md:142-159` 场景二 与 `docs/adr-001-langgraph.md:41-77`、`docs/langgraph-architecture.html:235,429` 在节点集合、回退目标、人工 interrupt、每轮评估位置上不一致；评审/实施按 README 图施工会直接跑偏。
2. **P0 · 阈值"固定"踩必查风险点②**：`README.md:92` 写"分级阈值固定"，与 `README.md:248`、`README.md:415`、`docs/MODULE_DESIGN.md:66,202` 的「待黄金集校准」冲突；同时蓝军复核阈值 `1.5`（README:92,115,279）与 `MODULE_DESIGN.md:204`（100 分制 15 分或任一维差 ≥2）口径不统一。
3. **P0 · HR 人工门规则缺失踩必查风险点①**：README 未写明"驳回必须回上游重跑、待人工不得推进"；场景一图门 1 只有「通过/淘汰」，无「待定」挂起分支，淘汰→END 与 Q2 规则冲突。上游自身亦冲突：`docs/adr-001-langgraph.md:53`（待定→question_gen、拒绝→END）对 `docs/langgraph-architecture.html:363`（驳回回上游节点）与 `docs/MODULE_DESIGN.md:446`。

---

## 2. 证据矩阵

> 结论词仅取：通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收（全局 AGENTS §10）。

| # | 规则来源 | 对应文件:行号 | 验证方式 | 实际观察 | 结论 |
| --- | --- | --- | --- | --- | --- |
| 1 | 覆盖任务书评估 5 维信息 | `README.md:392-404` | `sed -n '392,404p'` | 表列 ①AI 工程化 ②系统完整性 ③创新/飞轮 ④代码与文档质量 ⑤Demo 易用性，证据物与「未验收」齐全 | 通过 |
| 2 | 项目亮点 | `README.md:87-96` | 读取 | 5 条亮点：LangGraph 有界 Agent、代码算分、证据回验/防幻觉、人设 E、可观测飞轮 | 通过 |
| 3 | 两场景输入/输出/边界 | `README.md:97-162` | 读取 | 场景一/二输入输出、锁题单、追问≤2、轮次上限、缺口退回均已写 | 通过 |
| 4 | 系统架构分层 | `README.md:163-225` | 读取 | 六层架构 + 选型表 + 存储分工/RAG 边界，LangGraph/SQLite/MinIO/Milvus/三级缓存齐全 | 通过 |
| 5 | 评分 11 维权重与公式 | `README.md:226-250` vs `docs/MODULE_DESIGN.md:65,183,201` | 对照读取 | 4 组 30/43/19/8、11 维权重合计 100、`base_100 = Σ(score_i×weight_i)/10`、`total = min(100, base_100+education_bonus)` 与 MODULE 一致 | 通过 |
| 6 | 学历 B / 年龄性别不设硬门槛（必查风险点③） | `README.md:251-252,410` vs `docs/MODULE_DESIGN.md:67,121,193` | grep + 对照 | 本科以下代码淘汰、缺学历转人工、院校/第一学历/全日制不设门槛、年龄/性别不设门槛、脱敏不进入评分视野，一致 | 通过 |
| 7 | 阈值只能作待校准 v0.1 默认值（必查风险点②） | `README.md:92` vs `README.md:248,415`、`docs/MODULE_DESIGN.md:66,202` | grep «分级阈值固定» | L92 写"分级阈值固定"；L248 写"分级（待黄金集校准）"、L415 写"阈值与权重为 v0.1 建议值，需黄金集校准"——同一文内矛盾 | 变更请求 |
| 8 | HR 驳回回上游 / 待人工不得推进（必查风险点①） | `README.md:104-130,429` vs `docs/plan-summary.html` Q2、`docs/MODULE_DESIGN.md:446` | grep «待人工/驳回/挂起» + 读图 | README 全文无"驳回必回上游重跑""待人工不得推进"表述；场景一图门 1 缺「待定」分支，`H -->|淘汰/归档| X` 直接结束无回上游；门 2 有「退回重出→I」但无待定挂起；L429 仅列 Q1–Q5 名字 | 未通过 |
| 9 | Scene1 流程图与 ADR/v5 一致 | `README.md:104-130` vs `docs/adr-001-langgraph.md:41-58`、`docs/langgraph-architecture.html:235,298-363` | 逐节点/逐边对照 | v5/ADR 为 12 节点 + 1 个人工 interrupt；README 缺 `repair_evidence`、`question_supplement`、`lock_question_set`、`persist_and_notify`，多出「HR 门 2」；`README.md:130` `D -.->|引用未命中且重试失败| E` 与 L113 重复且方向错误（回验在 E，失败应先修复再回 E，非从 D 出发）；HR 门 1 未画 interrupt | 未通过 |
| 10 | Scene2 流程图与 ADR/v5 一致 | `README.md:142-159` vs `docs/adr-001-langgraph.md:68-77`、`docs/langgraph-architecture.html:380-535` | 逐节点/逐边对照 | v5/ADR：update_state→evaluate_answer(每轮)→should_end?→await_answer/aggregate；非法→`fallback_plan`（确定性）；HR 决策为 interrupt。README 缺 evaluate_answer 每轮节点与 should_end 条件边，把"逐题评估+维度聚合"放到面试结束后（L154-156）；`L151 C -->|非法·回退确定性策略| B` 指回 `plan_turn`（LLM）而非确定性 fallback；L158 HR 决策未标 interrupt | 未通过 |
| 11 | 人格只写不判（人设 E） | `README.md:161` vs `docs/adr-001-langgraph.md:77,96` | 对照 | 只有 compose_reply（及开场/收尾）读角色包；analyze_answer/plan_turn/validate_turn_plan/evaluate_answer 无人设，与 ADR 一致；场景二图 L152 标"唯一注入人设的 Skill" | 通过 |
| 12 | 蓝军复核阈值口径 | `README.md:92,115,279` vs `docs/MODULE_DESIGN.md:204`、`docs/adr-001-langgraph.md:52` | grep «1.5\|15 分» | README/ADR/v5 写"分差 > 1.5"，MODULE 写"100 分制默认 15 分，或任一维 0–10 分差 ≥2"；README 未标 1.5 的量纲（均分？0–10 分制差？），两处口径不一 | 变更请求 |
| 13 | 配置三级缓存描述 | `README.md:218-225,353-355` vs `docs/config-cache-architecture.html` | 对照 | README 的 L1 LRU→L2 Redis(可选)→L3 SQLite、启动冻结 ConfigSnapshot、不缓存真源/密钥/PII 一致；注意 config-cache 文档自身仍列 `config/workflows/*.yaml`（见 §7 U-6） | 通过 |
| 14 | 快速开始命令完整可复现 | `README.md:286-309,363-391` vs `docs/MODULE_DESIGN.md:361-363` | 对照 + 根目录 `ls` | `make install/up/seed/dev` 齐；缺 `make config-sync`（MODULE L363 要求，M0 配置同步命令）且 Makefile 注释 L387 未列 config-sync；L289 声明当前无 Makefile/docker-compose/代码属实（根目录仅 README.md、docs、.venv、.idea、.tmp_learn） | 变更请求 |
| 15 | env 清单完整 | `README.md:311-320` vs `docs/MODULE_DESIGN.md:361` | 对照 | README 环境变量表缺 `REDIS_URL`（MODULE 列 REDIS_URL 可选，留空关闭 L2）；L301/L304 却说 Redis 仅配置 L2 可缺省 → 配置键缺失 | 变更请求 |
| 16 | 目录树 scripts 含配置同步 | `README.md:380` | grep | 含 `config_sync.py · run_eval.py · smoke_e2e.py` | 通过 |
| 17 | 里程碑 M0–M5 对齐 | `README.md:418-426` vs `docs/plan-summary.html` §08、`docs/MODULE_DESIGN.md` §8 | 对照 | M0 12-19 上午 → M5 12-21 下午–晚；交付物与验收信号逐项一致，全部标"未开始" | 通过 |
| 18 | 保持 code pending / 未验收口径 | `README.md:23-34,289,341,392-404,429` | grep «未验收\|未开始\|已实现» | 全篇无"已实现/已运行"式声明；L28 明确所有命令/测试/数字/截图为目标；L341 明说当前无运行截图 | 通过 |
| 19 | 已知限制与边界 | `README.md:406-416` | 读取 | 5 维评估要求外的限制都写了：3 天取舍、AI 不自动录用、公平隐私、面试鸭仅参考源、Milvus 回退、飞书可选、无多租户/SSO、金标集有限、不做微调 | 通过 |
| 20 | AI 工具使用声明 | `README.md:463-465` | 读取 + `find .tmp_learn/qa` | 声明有（DeepSeek Harness / 豆包，含"浏览器截图验收"）；本地 `.tmp_learn/qa/` 确有 `arch.png`、`docs.png`、`cfg*.png` 等文档页截图，但为临时目录未入库，仓库内无法复核 | 非阻塞发现 |
| 21 | 文档导航与实际文件/时效标注 | `README.md:431-446` vs `docs/MODULE_DESIGN.md:481-500` | `ls docs` + grep 旧口径 | 导航漏 `docs/ARCHITECTURE.md`（MODULE L372 有）；`scene1-architecture.html`（v2.0）实为 5 维/7.5-6.0-4.5（L294,474）却按"场景一专项"列出且未标"已被 11 维/LangGraph 取代"；`scene1-decisions-research.html` 同（基于旧 5 维调研）；PROMPT_DESIGN 等标"待生成未验收"正确 | 变更请求 |
| 22 | 参考项目表可溯源 | `README.md:448-461` vs `docs/github-research.html`、`docs/readme-benchmark.md` | grep 15 个唯一 GitHub URL + `curl` HEAD | README 表 8 个项目全部 ⊂ github-research 的 15 个唯一仓库；8 条链接 curl 均返回 HTTP 200 | 通过 |
| 23 | "15 个同类项目调研"数量 | `README.md:437` vs `docs/github-research.html` | `grep -o ... | sort -u | wc -l` | 唯一 GitHub 仓库数 = 15 | 通过 |
| 24 | "仅借鉴思路，未复制代码" | `README.md:450` | 仓库无对照源码可核 | 本仓库尚无代码，无法独立验证是否复制；声明本身属作者承诺 | 未验收 |
| 25 | "任务书硬约束 LangGraph" | `README.md:90` / `docs/adr-001-langgraph.md:3-4` | 查仓库 | 原始任务书文件不在仓库内，只能采信 ADR 的转述，无法独立核对原文 | 未验收 |
| 26 | 面试鸭字段名统一 | `README.md:411` vs `docs/langgraph-architecture.html:605-625`（§05）、`docs/MODULE_DESIGN.md:156` | 对照 | README 仅 `source_question_url`；v5 写 `source_question_id`/`source_url`；MODULE 写 `source_question_id`/`source_question_url`；三处命名不一致 | 变更请求 |
| 27 | Q1–Q5 有默认值与风险说明 | `README.md:429` vs `docs/MODULE_DESIGN.md:467-471`、`docs/plan-summary.html` §08 | 读取 | README 只有一句列举"待拍板"，仅 Q2 写"默认 2 道"、Q3 写"默认建议稿"，无 Q1/Q4/Q5 默认值、无条件说明/风险说明、无建议决策表 | 变更请求 |
| 28 | 论文/专利维权重可配不破坏合计 100 | `README.md:239` vs `docs/MODULE_DESIGN.md:183-184` | 对照 | README 写"默认 5，研发/算法可配 10–15，运营/职能 0–3"，未说明调整后其它维联动、合计仍须 100 且由配置校验强制 | 变更请求 |
| 29 | 版本号一致 | `README.md:9`（badge design v1.0）vs `README.md:446` 邻近（README v0.1）、`docs/MODULE_DESIGN.md` v1.0、`docs/plan-summary.html` v4 | grep | badge 写 design v1.0；文档导航/方案语境写 README v0.1；plan-summary 称方案总览 v4；三个版本号并存无说明 | 非阻塞发现 |
| 30 | TOC / 标题层级 | `README.md:38-59` | grep «^## » | 有显式目录 + 19 个二级标题，锚点与中文标题存在 | 通过 |
| 31 | Mermaid 语法可渲染 | `README.md:104-159,165-208` | 未安装渲染器，未执行 | 本环境无 mermaid CLI，未实际渲染；人工读图仅能确认括号/引号/`<br/>` 形式，不能替代渲染证据 | 未验收 |
| 32 | 文档导航相对链接存在性 | `README.md:431-446` | `ls docs` 对照 | 已存在文件链接均存在；`PROMPT_DESIGN/CHALLENGES/EVAL_REPORT/DEMO_SCRIPT` 已标"待生成"；缺 `ARCHITECTURE.md` 条目（见 #21） | 通过 |
| 33 | 根目录仅 docs + README 的说法 | `README.md:27,308` | `ls -la` | 实际有 `.venv`、`.idea`、`.tmp_learn`（本地环境/临时目录）；`.gitignore` 尚未生成，M0 需补齐排除 | 非阻塞发现 |
| 34 | "README 直接对齐 MODULE_DESIGN/PROJECT_PLAN"（benchmark 自述） | `docs/readme-benchmark.md:88-91` vs `README.md:92,104-159,186` | 对照 | benchmark 末尾称"我们的 README 直接对齐 MODULE_DESIGN 与 PROJECT_PLAN"，与本次发现的 #7/#9/#10/#12/#21 不符 → README 修订后该自述才成立 | 非阻塞发现 |
| 35 | 体量与信息密度 | `README.md` 41,187 bytes / 469 行 vs `docs/readme-benchmark.md:89` | `wc -c -l` | benchmark 自称"超过 15KB 的样本通常需要 TOC"，README 有 TOC 但 41KB 偏长，首屏到快速开始路径长 | 非阻塞发现 |
| 36 | 评测/验收状态不写假数字 | `README.md:392-404` vs `docs/readme-benchmark.md:75-80` | 读取 | 全列"未验收"，指标只写口径与证据落点，无测试通过数/覆盖率等假数字 | 通过 |
| 37 | 文档结构顺序 | `README.md:23-432` | 读目录 | 当前状态→目录→这是什么→为什么不是另一个打分器→亮点→两场景→架构→评分→工程化→飞轮→快速开始→Demo→项目结构→评测状态→限制→里程碑→文档导航→参考项目→AI 声明；"快速开始"在"Demo 路线"之前、在"评分"之后，顺序基本合理，未阻断阅读 | 通过 |
| 38 | 当前仓库无 Makefile/docker-compose/代码 | `README.md:289` | `ls -la` | 属实：根目录仅 README.md、docs、.venv、.idea、.tmp_learn | 通过 |
| 39 | 配置缓存"M0 实施，未验收" | `README.md:221,440` | 读取 | 与 config-cache 文档及当前无代码事实一致 | 通过 |
| 40 | 飞书 Bot 作为正式入口 + Web 兜底 | `README.md:169,216-225,325-329,413` vs `docs/MODULE_DESIGN.md` | 对照 | 一致：长连接优先、事件回调兜底、3s ACK 异步、未配置静默关闭、Web 必达 | 通过 |

### 结论计数复核

- 通过：#1,2,3,4,5,6,11,13,16,17,18,19,22,23,30,32,36,37,38,39,40 → 21
- 未通过：#8,9,10 → 3
- 变更请求：#7,12,14,15,21,26,27,28 → 8
- 非阻塞发现：#20,29,33,34,35 → 5
- 未验收：#24,25,31 → 3
- **合计 40 行**（21 + 3 + 8 + 5 + 3 = 40）。摘要区计数以此为准。

---

## 3. 问题与解决方案清单

### P0（阻断：口径错误或必查规则缺失，不修不得进入实施）

#### P0-1 场景一 Mermaid 流程图与 ADR-001 / v5 不一致
- **证据**：`README.md:104-130` 对比 `docs/adr-001-langgraph.md:41-58`、`docs/langgraph-architecture.html:235,298-363`。
- **实际观察**：
  1. ADR/v5 为 12 节点 + 3 条有上限条件回退 + **1 个**人工 interrupt（`hr_gate`）；README 图缺 `repair_evidence`（证据修复）、`question_supplement`（定向补题节点化）、`lock_question_set`、`persist_and_notify`，且多出「HR 门 2 题单发布」（`README.md:124-126`）。
  2. `README.md:130` `D -.->|引用未命中且重试失败| E` 与 `L113 D --> E` 重复且方向错误：E 才是逐字回验节点，修复重试应为 `E` 的失败分支回到修复/初评，而不是从 D 出发。
  3. HR 门 1 节点 `L116` 写「推进 / 待定 / 淘汰」，但出边只有 `L120 通过→I` 与 `L129 淘汰/归档→X`，**「待定」无出边**；且没有标注 `interrupt` 与 `Command(resume)`。
- **影响**：评审按 README 图核对"12 节点/条件回退/HR 门"会对不上 ADR/v5；实施若照 README 图落地，会漏掉证据修复/补题/锁版节点或把 HR 门画成 2 道（Q2 尚未拍板）。
- **解决方案（改 README §"两个核心场景 · 场景一"）**：以 `docs/langgraph-architecture.html:235-375` 为准重画：
  - 节点按 ① ingest_parse → ② extract_profile → ③ hard_filter → ④ match_draft → ⑤ evidence_verify → ⑥ aggregate_score → ⑦ blue_team_reflect → ⑧ hr_gate(interrupt) → ⑨ question_gen → ⑩ question_validate → ⑪ lock_question_set → ⑫ persist_and_notify 命名编号；
  - 条件边：`⑤ --未命中--> repair_evidence(≤1) --> ④`；`⑦ --复评≤1--> ④`；`⑩ --未覆盖--> question_supplement(≤2) --> ⑨`；
  - `⑧` 用菱形 + 注释 `interrupt / Command(resume)`，补齐三分支；若坚持按 Q2 默认 2 道门，则先在 ADR/v5 同步后再统一，不要 README 单独画门 2。
  - 删除 `L130` 错误虚线。

#### P0-2 场景二 Mermaid 流程图与 ADR-001 / v5 不一致
- **证据**：`README.md:142-159` 对比 `docs/adr-001-langgraph.md:68-77`、`docs/langgraph-architecture.html:380-535`。
- **实际观察**：
  1. README 无 `evaluate_answer` 每轮节点、无 `should_end` 条件边，把"逐题评估 + 维度聚合"放在面试结束后（`L154-156`）；ADR/v5 为 `update_state → evaluate_answer（每轮，引用回验）→ should_end? → await_answer / aggregate_dimensions`。
  2. `L151 C -->|非法 · 回退确定性策略| B` 指回 `plan_turn`（LLM），而非 `fallback_plan` 确定性节点（ADR L71、v5 L429）。
  3. `L158` HR 决策+理由 未标 `interrupt`，且缺 `hr_decide` 的 `interrupt()` 语义（ADR L77、v5 L474）。
  4. 缺开场/收尾与 `final_report`（不读人设）节点说明（ADR/v5 的 ⑫）。
- **影响**：面试回合循环与"每轮即时评估/维度聚合"被画成两段式，validator 非法回退会回 LLM 重规划（可能死循环），HR 决策被当成普通节点。
- **解决方案**：按 v5 §03 重画：`update_state → evaluate_answer → should_end? --否--> await_answer / --是--> aggregate_dimensions → final_report → hr_decide(interrupt) → END`；`validate_turn_plan --非法--> fallback_plan（确定性） --> compose_reply`；补 `init_interview`（白名单+锁 persona_id/version/prompt_hash、thread_id=interview:{id}）与开场/收尾人设作用域。

#### P0-3 "分级阈值固定"与"待黄金集校准"自相矛盾（必查风险点②）
- **证据**：`README.md:92`（"…学历加分单列；分级阈值固定；蓝军复核分歧 > 1.5 才触发一次复评"）对比 `README.md:248`（"分级（待黄金集校准）"）、`README.md:415`（"阈值与权重为 v0.1 建议值，需黄金集校准"）、`docs/MODULE_DESIGN.md:66,202`（"标注「待黄金集校准」…建议稿"）。
- **影响**：README 核心亮点处把未校准阈值写成"固定"，与 Q3 建议稿/黄金集校准口径相反，评审可能误认为公司口径已定。
- **解决方案**：将 `README.md:92` 改为"分级阈值采用 **v0.1 默认值（待黄金集校准后锁定）**，非公司既定口径；蓝军复核按阈值触发一次复评"；并在评分体系代码块 L244-249 与 §已知限制 L415 三处保持同一措辞。

#### P0-4 HR 人工门规则缺失："驳回必回上游重跑、待人工不得推进"（必查风险点①）
- **证据**：`README.md:104-130,429` 全文 grep "驳回/待人工/挂起/重跑" 仅命中参考项目 L459 的借鉴点；`README.md:116` 门 1 有"待定"但无出边；`README.md:129` 淘汰/归档→结束；对比 `docs/plan-summary.html` Q2（"驳回必回上游重跑；待人工不得推进；AI 不自动淘汰（学历硬门槛代码淘汰除外）"）与 `docs/MODULE_DESIGN.md:446`（"HR 门驳回：退回上游重跑（产生新版本/新运行）"）。
- **影响**：人工门是本项目"人决定去留"的核心红线；README 图与正文都没有写清挂起/驳回语义，实施时容易把"待定"当继续推进或把驳回当终态，与 Q2 及 MODULE 异常表冲突。
- **解决方案**：在 §场景一边界与图中补齐：
  - HR 门 1/2 均为 `interrupt()` 挂起，`Command(resume={decision, reason})` 恢复；`reason` 非空校验；
  - 三分支：通过→下一节点；**待定/待人工→保持挂起、不推进**（或转人工核实队列，状态停留当前门）；**驳回→退回上游重跑**（门 1 驳回回匹配复核/重评并产生新版本；门 2 驳回回出题+补题，新版本题单）；
  - 在 `README.md:429` 把 Q2 的默认 2 道与规则写明；并同步上游 ADR L53（当前写"通过/待定→question_gen；拒绝→END"，与 Q2 规则相反，见 §7 U-1）。

### P1（重要：口径冲突、可复现缺口、口径混淆）

#### P1-1 蓝军复核阈值口径冲突且缺量纲
- **证据**：`README.md:92,115,279`（>1.5）、`docs/adr-001-langgraph.md:52`（>1.5）对比 `docs/MODULE_DESIGN.md:204`（"100 分制默认 15 分，或任一维 0–10 分差 ≥2"）。
- **影响**：三份上游文档两种阈值体系，测试/实现无法同时满足；1.5 未标量纲（若是 0–10 分制均分差 ≈ 100 分制 15 分，则 15 与 1.5×10 同源但未写明）。
- **解决方案**：README 与 ADR/v5 统一写成"蓝军复核分差阈值默认 `1.5`（按 10 分制均分差）等价于 100 分制 `15` 分或任一维差 `≥2` 分（`config/rubrics/match_11d.yaml` 可配）"；或直接以 MODULE 口径为准并回改 ADR/v5。需 lead 指定一个真源。

#### P1-2 系统架构图把 `validate_turn_plan` 列入 Skill Registry
- **证据**：`README.md:186` K5 文本 `analyze_answer · plan_turn · validate_turn_plan · compose_reply · evaluate_answer` 位于 `subgraph SK["④ 能力层：Skill Registry"]`；对比 `README.md:150,161`、`docs/MODULE_DESIGN.md:298`、`docs/adr-001-langgraph.md:71`（validate 是代码，不读人设，不是 Skill）。
- **影响**：与 L156 的"validator 是代码"及 Skill Registry 定义矛盾，评审会问"validator 为何在能力层"。
- **解决方案**：K5 改为 `analyze_answer · plan_turn · compose_reply · evaluate_answer`，并单列 `validate_turn_plan / turn_budget / evidence_verify / aggregate` 到"代码校验层"或标注 `(代码校验)`。

#### P1-3 Q1–Q5 缺默认值与风险说明
- **证据**：`README.md:429` 仅"Q1 场景一边界表述、Q2 HR 门数量（默认 2 道）、Q3 11 维权重与阈值（默认建议稿）、Q4 题单锁定与追问预算细节、Q5 RAG 首发知识"；`docs/MODULE_DESIGN.md:467-471` 与 `docs/plan-summary.html` §08 有完整默认/建议；README 无风险说明、无锁定影响。
- **解决方案**：把 `README.md:429` 升级为表格（附 §参考文档链接），建议文案：

| 项 | 默认/建议 | 风险说明 | 见 |
| --- | --- | --- | --- |
| Q1 场景一边界 | 4 个固定 Skill，LLM 不决定流程 | 边界扩大将突破 3 天排期、增加校验面 | plan-summary §08 |
| Q2 HR 门数量 | 默认 2 道（筛选确认 + 题单发布确认）；驳回回上游、待定挂起不推进 | 改成 1 道则题单发布无人工确认；需同步 ADR/v5（当前 1 interrupt） | MODULE §8 |
| Q3 11 维权重与阈值 | 采用 11 维权重 + 75/60/45 为 v0.1 默认，待黄金集校准后锁定；LLM 不自求和 | 未校准前不得称"定稿/公司口径"；权重调整须合计 100 | MODULE L470-471 |
| Q4 锁题/追问预算 | 不临时改题；单题追问默认 ≤2（可配 1–2）；总轮次默认 12；缺口回场景一新版本 | 预算过大伤体验/时长，过小漏考察 | plan-summary §08 |
| Q5 RAG 首发知识 | question_bank + rubric 锚点 + JD 知识；种子题带 source/version/status=published 且过同一 validator；空库降级 | 空库检索质量下降，需 Mock/种子题兜底 | MODULE §8 |

#### P1-4 快速开始缺 `make config-sync` 与 `REDIS_URL`
- **证据**：`README.md:298-309`（仅 install/up/seed/dev，常用命令无 config-sync）、`README.md:387`（Makefile 注释 `install / up / down / seed / dev / test / eval` 无 config-sync）、`README.md:314-320`（env 表无 `REDIS_URL`）；对比 `docs/MODULE_DESIGN.md:361,363`（REDIS_URL 可选、`make config-sync`）。
- **影响**：陌生人复现时配置同步步骤缺失，L2 缓存无法配置；与 M0 地基验收不一致。
- **解决方案**：§快速开始 "三步启动" 增加 `make config-sync`（在 `make seed` 前后按 MODULE 定义）；常用命令补 `make config-sync`；Makefile 注释补 `config-sync`；环境变量"存储"组补 `REDIS_URL（可选；留空关闭 L2）`。

#### P1-5 文档导航未标注已被取代/过时的方案文档
- **证据**：`README.md:439-440` 将 `docs/scene1-architecture.html`（v2.0）列为"场景一专项：架构、流程图、Skill 契约与 6 个拍板点"、`docs/scene1-decisions-research.html` 列为"6 个拍板点的同行证据"；实际 `scene1-architecture.html:294,342,354,474,1103` 仍是 **5 维 + 7.5/6.0/4.5 阈值**，`scene1-decisions-research.html:259,283-284,534-535,598-600` 基于旧 5 维调研；`docs/MODULE_DESIGN.md:491-492` 也未标注（只把 architecture.html 标"早期参考"）。
- **影响**：评审顺着 README 文档导航会读到旧 5 维/7.5-6.0-4.5 口径，与当前 11 维/75-60-45 冲突，正是 benchmark 自己列的"README 与文档口径不一致"反面清单。
- **解决方案**：README 文档导航与 MODULE §9 对这两份文档加注「⚠️ 历史版本（v2.0 / 基于旧 5 维方案），评分维度与阈值已由 11 维 / 75-60-45 取代，仅作调研与决策留痕，不作实施依据」；或由 owner 更新这两份文档后再去掉标注。

#### P1-6 文档导航清单与 MODULE 不一致（缺 `ARCHITECTURE.md`）
- **证据**：`README.md:446` 列 `PROMPT_DESIGN.md·CHALLENGES.md·EVAL_REPORT.md·DEMO_SCRIPT.md`（标"待生成；未验收"）；`docs/MODULE_DESIGN.md:372` 另列 `docs/ARCHITECTURE.md`（Mermaid，待写）；README 导航无此项。
- **解决方案**：在 `README.md:446` 行补 `docs/ARCHITECTURE.md`（M5 交付物，待生成；未验收），或将两份清单统一到 MODULE §9 作唯一真源。

### P2（打磨）

#### P2-1 论文/专利维权重可配未说明合计约束
- **证据**：`README.md:239` "默认 5，研发/算法岗可配 10–15，运营/职能岗 0–3"；`docs/MODULE_DESIGN.md:183-184` 权重合计 100 由配置校验强制。
- **解决方案**：该单元格补"（可配范围示例：0–15，调整时须与其它维联动保持合计 100，由配置校验强制）"。避免写成固定范围导致误读。

#### P2-2 面试鸭字段名三处不一致
- **证据**：`README.md:411` 只写 `source_question_url`；`docs/langgraph-architecture.html` §05（L605-625）写 `source_question_id` / `source_url`；`docs/MODULE_DESIGN.md:156` 写 `source_question_id` / `source_question_url`。
- **解决方案**：README 写成 `source_question_id` + `source_question_url`，并推动 v5 的 `source_url` 改为 `source_question_url` 或三处统一为一个名字。

#### P2-3 版本号口径混乱
- **证据**：`README.md:9` badge `status=design v1.0`；`docs/plan-summary.html` 文档导航称 README "方案版 v0.1"；`docs/MODULE_DESIGN.md` v1.0；`docs/plan-summary.html` v4。
- **解决方案**：README badge 与"当前状态"统一为 `status=design v0.1 · code pending`（或统一 v1.0，与 MODULE 对齐），并在文档导航里说明各文档版本号关系。

#### P2-4 README 体量偏大
- **证据**：41,187 bytes / 469 行；`docs/readme-benchmark.md:89` 提到 15KB+ 需 TOC；README 已有 TOC，但 §项目结构（L343-391）、§参考项目（L448-461）等长段可折叠/外链。
- **解决方案**：保持关键结论上前，把完整目录树/参考项目对比表移到 `docs/ARCHITECTURE.md` 或折叠 `<details>`，README 目标压到 ~20KB 内、首屏 5 分钟可读完。

#### P2-5 AI 工具声明中"浏览器截图验收"缺仓库内证据
- **证据**：`README.md:465`；本地 `.tmp_learn/qa/` 有 `arch.png`、`docs.png`、`cfg*.png` 等截图（临时目录，L308 称 `.tmp_learn` 被 gitignore、不入库），仓库内 `docs/` 无截图。
- **解决方案**：声明改为"网页方案文档的浏览器渲染 QA（截图留存于本地临时目录，未入库）"，或把关键截图落 `docs/media/`（M5 已有计划）；当前按非阻塞处理。

#### P2-6 `.gitignore` 尚未生成
- **证据**：`README.md:308` 说 `.gitignore` 会排除 `.env / data / .venv / .tmp_learn`；根目录 `ls -la` 无 `.gitignore`（M0 才创建）；当前存在 `.venv`、`.idea`、`.tmp_learn`。
- **解决方案**：M0 首项交付必须包含 `.gitignore` 并按 README 清单排除；README 可把"将包含"措辞保留但确认 M0 验收项。

---

## 4. 必查项逐项结论

### 4.1 "当前方案"声明 vs ADR-001 / v5 / MODULE

| 声明 | README 位置 | 上游真源 | 结论 |
| --- | --- | --- | --- |
| LangGraph 两张 StateGraph | `L90,216` | ADR L23-24,31 | 通过 |
| 不用 YAML 自研流程引擎（YAML 仅配置资产） | `L216` | ADR L105、MODULE L295 | 通过 |
| 11 维 × 100 分 + 学历 B | `L226-252` | MODULE L65,67 | 通过 |
| 人设 E（一角色一 Profile + 一场一 thread + 人格只写不判） | `L90,161` | ADR L77,96、MODULE | 通过 |
| 面试鸭 A 参考源 | `L411` | MODULE L156 | 通过（字段名不一致 → P2-2） |
| 配置三级缓存 | `L218-225,353-355` | config-cache | 通过 |
| 飞书 Bot 正式入口 + Web 兜底 | `L169,325-329` | MODULE | 通过 |
| Milvus + MinIO + SQLite | `L219-224` | MODULE | 通过 |
| 场景一 12 节点 / 回退边 / HR interrupt | `L104-130` | ADR L41-58、v5 L235 | 未通过（P0-1） |
| 场景二回合循环 / 每轮评估 / fallback | `L142-159` | ADR L68-77、v5 L380-535 | 未通过（P0-2） |
| 蓝军复核 >1.5 | `L92,279` | ADR L52 vs MODULE L204 | 变更请求（P1-1） |
| 分级阈值 | `L92` | MODULE L66,202 | 变更请求（P0-3） |

### 4.2 快速开始命令 / 目录树 vs 里程碑 M0–M5

| M0–M5 交付面 | README 对应位置 | 结论 |
| --- | --- | --- |
| 仓库初始化 / 金标 / `.env.example` / Spike | `L289-309,380,418-420` | 通过 |
| M1 Scene1Graph / 解析器 / Provider / 流水线 / SQLite+MinIO+Milvus / FastAPI | `L350-381,423` | 通过（流程节点按 P0-1 修正） |
| M2 人设 E / InterviewGraph / 预算 / 逐题评估 / 终评 / SSE | `L352-374,424` | 通过（按 P0-2 修正） |
| M3 Vue3 工作台 | `L381,425` | 通过 |
| M4 评测 + 飞轮 + 飞书 | `L374,382,426` | 通过 |
| M5 README/视频/E2E/启动验证 | `L380,427` | 通过 |
| 命令链 | `L298-309,387` | 缺 `make config-sync` 与 `REDIS_URL` → P1-4 |
| 目录树 | `L345-391` | 与 MODULE L298-347 一致；scripts 含 config_sync.py（plan-summary 缺，见 §7） |

### 4.3 Markdown / Mermaid / 链接可读性

| 项 | 结论 | 说明 |
| --- | --- | --- |
| Markdown 标题/TOC/表格 | 通过 | 19 个二级标题、目录锚点齐全；表格使用正常 |
| Mermaid 块数量与围栏 | 通过 | `grep -c '```mermaid'` = 3，围栏成对 |
| Mermaid 渲染 | 未验收 | 本环境无渲染器，未运行；需 eval 或人力在 GitHub/VS Code 预览确认 |
| Mermaid 语义正确性 | 未通过 | Scene1/Scene2 与 ADR/v5 冲突（P0-1、P0-2） |
| README 外链（GitHub 8 条） | 通过 | curl HEAD 全部 200 |
| docs 相对链接 | 通过 | 现有文件均存在；待生成项已标注 |
| 15 项目调研数量 | 通过 | 唯一仓库 15 个 |

---

## 5. Q1–Q5 待拍板项默认值 / 风险说明覆盖

| 待拍板项 | README 是否给默认值 | README 是否给风险说明 | 上游位置 | 结论 |
| --- | --- | --- | --- | --- |
| Q1 场景一边界 | 否（仅列名） | 否 | plan-summary §08 | 变更请求 |
| Q2 HR 门数量 / 驳回规则 | 半（"默认 2 道"，无驳回/待定规则） | 否 | plan-summary §08、MODULE L470 | 未通过（P0-4） |
| Q3 权重与阈值 | 半（"默认建议稿"） | 半（L415 提 v0.1 建议待校准，但与 L92 冲突） | MODULE L471、plan-summary Q3 | 变更请求（P0-3） |
| Q4 锁题/追问预算 | 否（仅列名） | 否 | plan-summary §08 | 变更请求 |
| Q5 RAG 首发知识 | 否（仅列名） | 否 | MODULE §8、plan-summary §08 | 变更请求 |

**建议**：按 P1-3 表格文案直接补入 README L429 处，风险列写清"变更会影响验收/工期/口径"。

---

## 6. 与 15 个 GitHub 同类项目调研的一致性核对

| 核对项 | 证据 | 观察 | 结论 |
| --- | --- | --- | --- |
| 调研总数为 15 | `docs/github-research.html` grep 唯一 URL | 15 个唯一 GitHub 仓库 | 通过 |
| README 参考项目 ⊂ 15 清单 | `README.md:448-461` grep | 8 个项目均在 15 清单中 | 通过 |
| 8 条参考链接可用 | `curl -s -o /dev/null -w '%{http_code}'` | 8/8 返回 200 | 通过 |
| 15 项目 4 流派 / 可借鉴点结构 | `docs/github-research.html`、`docs/readme-benchmark.md` | 文档结构存在且与 README 引用一致 | 通过 |
| scene1-decisions-research 的 11 仓库源码取证 | `docs/scene1-decisions-research.html` | 文档声称有源码/文档取证，但未逐条重拉核对 | 未验收 |
| "只借鉴思路未复制代码" | `README.md:450` | 仓库无实现代码，无法对照 | 未验收 |
| benchmark 自述"README 直接对齐 MODULE/PROJECT_PLAN" | `docs/readme-benchmark.md:88-91` | 因 P0-1/P0-2/P0-3/P1-1 当前不成立 | 非阻塞发现 |

**结论**：调研数量与引用映射一致，参考表无"编造项目/死链"；"未复制代码"与 11 仓库取证属无法在仓库内核实的承诺，保持未验收。

---

## 7. README 之外的发现（仅记录，不修改）

| 编号 | 级别 | 发现 | 证据 |
| --- | --- | --- | --- |
| U-1 | P0 | ADR 的 HR 门语义与 Q2 规则/v5/MODULE 冲突：ADR 写"通过/待定 → question_gen；拒绝 → END"，而 Q2 要求"驳回必回上游重跑、待人工不得推进"；v5 写"驳回走条件边回上游节点" | `docs/adr-001-langgraph.md:53` vs `docs/langgraph-architecture.html:363`、`docs/MODULE_DESIGN.md:446` |
| U-2 | P1 | 蓝军复核阈值上游不一致：1.5 vs 100 分制 15 分 / 任一维 ≥2 | `docs/adr-001-langgraph.md:52`、v5 vs `docs/MODULE_DESIGN.md:204` |
| U-3 | P1 | HR 门数量上游不一致：ADR/v5 为 1 个 interrupt；MODULE §8 与 plan-summary Q2 默认 2 道 | `docs/adr-001-langgraph.md:41-58`、`docs/langgraph-architecture.html:235` vs `docs/MODULE_DESIGN.md:470` |
| U-4 | P1 | `scene1-architecture.html`（v2.0）与 `scene1-decisions-research.html` 仍是旧 5 维 / 7.5-6.0-4.5，未标已被取代 | `docs/scene1-architecture.html:294,474,1103`；`docs/scene1-decisions-research.html:259,534-535` |
| U-5 | P2 | plan-summary §07 仍列 `config/workflows/ # scene1_pipeline.yaml · interview_turn.yaml · interview_report.yaml`；scripts 缺 `config_sync.py` | `docs/plan-summary.html:995` 附近、`L1000` 附近 |
| U-6 | P2 | config-cache 设计稿仍列 `config/workflows/*.yaml` 与 `workflow:scene1_pipeline` / `bundle:flow:scene1` 缓存对象，与 ADR 删除 workflows DSL 冲突 | `docs/config-cache-architecture.html:340,434,437` vs `docs/adr-001-langgraph.md:105` |
| U-7 | P2 | readme-benchmark 末尾"我们的 README 直接对齐 MODULE_DESIGN 与 PROJECT_PLAN"与现状不符（待 README 修正后成立） | `docs/readme-benchmark.md:88-91` |
| U-8 | 通过 | PROJECT_PLAN 中 workflows 出现在"已废弃 YAML DSL 草案"章节，属历史语境不构成冲突；plan-summary L1106"五维评估闭环"指任务书五维评估，非评分维度；MODULE L5/L295"5 维/YAML"均为对比/否定语境 | `docs/PROJECT_PLAN.md:84,97,103`；`docs/plan-summary.html:1106`；`docs/MODULE_DESIGN.md:5,295` |

---

## 8. 未验收项与评审边界

1. **Mermaid 渲染**：未安装/未运行 mermaid 渲染器，仅人工读图与结构检查；渲染正确性记「未验收」。
2. **原始任务书**：不在仓库内，README L90"任务书硬约束 LangGraph"与评估五维原始表述只能通过 ADR/plan-summary 转述间接采信，未独立核对。
3. **15 项目调研内容**：仅核数量、引用映射与链接 HTTP 200，未重拉 15 仓库内容核对调研结论；"未复制代码"无法验证。
4. **"浏览器截图验收"**：仅在本地临时目录 `.tmp_learn/qa/` 看到截图文件，未渲染核验其内容，仓库内无证据。
5. 本次未运行任何构建/测试/安装命令；仓库当前无代码与 Makefile（`ls -la` 已证）。

---

## 9. 建议修订顺序与复评验收标准

**修订顺序（给 lead / README owner）**
1. 先由 lead 拍板上游真源冲突：HR 门数量与驳回语义（U-1/U-3）、蓝军阈值量纲（U-2）——README/ADR/v5/MODULE 统一后再改 README。
2. README 按 P0-1、P0-2 重画两张 Mermaid 图；按 P0-3 改 L92 措辞；按 P0-4 补 HR 门规则。
3. 处理 P1-1 ~ P1-6（阈值/validator 层级/Q1–Q5 表/快速开始/env/文档导航）。
4. 处理 P2 打磨项。

**复评验收标准（readme-review-002 将逐条核对）**
- [ ] `README.md:104-159` 两张图与 ADR/v5/MODULE 达成一致真源，节点数/条件边/fallback 目标/interrupt/每轮 evaluate 位置一致；
- [ ] 全文无"分级阈值固定/已定公司口径"类表述；阈值三处均写"v0.1 默认值，待黄金集校准"；
- [ ] 明确写有"驳回必回上游重跑、待人工挂起不得推进"，门 1/门 2 各有待定/驳回出边；
- [ ] Q1–Q5 表含默认值与风险说明；
- [ ] 快速开始 + Makefile 注释 + env 包含 `make config-sync`、`REDIS_URL`；
- [ ] 文档导航对 `scene1-architecture.html`、`scene1-decisions-research.html` 标注历史/已被取代，补齐 `ARCHITECTURE.md`；
- [ ] 蓝军阈值统一口径，`validate_turn_plan` 移出 Skill Registry；
- [ ] Mermaid 渲染经实际预览确认（记录截图/渲染方式），链接复核保持 200。

> 蓝军自我批判：本次只做了静态文档核对 + 链接探测，未做渲染与调研内容复核，已如实记「未验收」；P0 结论均基于文件:行号原文对照，未采信印象。
