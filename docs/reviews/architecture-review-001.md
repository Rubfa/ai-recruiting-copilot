# 方案与架构专业评审报告 · architecture-review-001

| 字段 | 内容 |
| --- | --- |
| 评审对象 | AI 招聘助手 MVP · LangGraph v5 架构方案 + README 新架构（2026-12-19 17:21 版本） |
| 评审角色 | 评估 Agent（蓝军 / 技术负责人视角），只读评审，仅写本报告 |
| 评审任务 | task-5（专业评审：方案与架构） |
| 评审时间 | 2026-12-19 |
| 评审时仓库状态 | 仅 README.md、docs/、.gitignore；无业务代码、无测试、无 Makefile/pyproject、非 git 仓库（`git status` 报 `fatal: not a git repository`） |

[PUA-DIAGNOSIS] 事实与来源：`README.md`、`docs/langgraph-architecture.html`、`docs/config-cache-architecture.html`、`docs/adr-001-langgraph.md`、`docs/MODULE_DESIGN.md`、`docs/PROJECT_PLAN.md` 已逐份读取，仓库当前 0 行业务代码（证据：`find . -maxdepth 3` 仅见 `.venv`，`ls` 仅见 README/docs）；下一步：以“架构正确性 → 方案完备性 → 3 天可实施性 → 文档一致性”四条主线交叉核对并落盘本报告，不改任何方案文件；验收信号：每条结论附 `file:line` 或节编号，证据矩阵结论只取五词表，P0/P1 逐条给出影响/修法/验收断言，所有未运行项明确标「未验收」。

> 立军令状：本报告不做“文档写得很全”的场面话。方案写得漂亮但图与真源对不上、3 天做不完，就是纸面交付。以下按可实施性与正确性开火，只对方案与文档本身，不对人。

---

## 0. 评审范围、方法与实测证据

### 0.1 已读材料

| 材料 | 读取方式 | 关键核验点 |
| --- | --- | --- |
| `README.md`（~487 行，51651 B） | 分段读 + grep 行号 | L7 定位、L172–270 架构图/说明/表、L194/196 Skill、L256–259 两图/人设/配置、L266–274 技术栈、L360+ 项目结构、L437/L449–470 评测与维度、L477–492 里程碑/Q1–Q5 |
| `docs/langgraph-architecture.html`（v5，625 行） | 文本抽取 + 关键 SVG 文本 | 总体架构、Scene1Graph / InterviewGraph、多角色/PUA 对照、关键口径表 §05 |
| `docs/config-cache-architecture.html`（v1.0，746 行） | 文本抽取 + grep | 三级缓存、失效路径、故障自愈、测试清单、成本自述 |
| `docs/adr-001-langgraph.md`（133 行） | 全文 | 节点表/出边、HR 门语义、场景二节点表、PUA 对照、验收断言 |
| `docs/MODULE_DESIGN.md`（497 行） | 全文 + grep | 11 模块、评分/证据/人设/工程底座/飞轮、§8 Q 表、§9 文档索引 |
| `docs/PROJECT_PLAN.md`（571 行） | 分段读 + grep | §5 评分/出题/场景二/评测/飞书、§6 技术栈、§7 数据模型、§9 里程碑、§11 验收、§12 待拍板、§13 团队 |
| 资产 | `ls -la docs/assets/qa` + 打开图片 | `readme-architecture-v5.png` 172525 B、`readme-mermaid-1.png` 131826 B、`readme-mermaid-2.png` 141502 B；architecture-v5 图可读、节点与真源基本一致 |
| 历史评审 | `ls docs/reviews` | readme-review-001/002/002-recheck/003-post-cleanup 存在；本报告为独立文件，未覆盖历史报告 |

### 0.2 已执行的实际命令（本轮新鲜证据）

- `wc -l`：MODULE_DESIGN 500（含空行）/ PROJECT_PLAN 571 / ADR-001 131 / README 487 / HTML 625、746。
- `grep -n` 交叉检索：`hard_filter`、`blue_team_reflect`、`hr_gate`、`追问强度`、`方法/人格`、`match_results`、`2 份 JD`、`6 份简历`、`resume_ingest`、`场景二 5 个`、`0.75 人天` 等。
- 本地链接检查（上一轮同仓库状态）：README 44 链接、MODULE_DESIGN 13、PROJECT_PLAN 21、ADR 0，缺失 0；本轮人工核对关键引用仍存在。
- 图片读取：`docs/assets/qa/readme-architecture-v5.png` 实际打开可见完整六层架构图（入口/接入/编排/能力/配置角色/数据治理/RAG 模型），非糊图/非空白。

**未运行项（明确声明）**：仓库目前无任何可执行代码、依赖清单、测试、Makefile、Docker Compose 或 LangGraph 图定义，因此本轮**没有任何运行时验收**；所有代码/测试/图形运行/E2E/评测/Milvus/Redis/飞书/演示视频结论均为「未验收」。本报告不伪造运行结果。

---

## 1. 总体结论

### 1.1 整体判断：**有条件通过**

**不是全量通过，也不是否决。** 架构方向（LangGraph 双图 + 代码确定性把关 + E 方案角色隔离 + 证据回验 + 三级配置缓存的“设计意图”）是成立的，文档对“AI 只判断/生成、代码算分、HR 是唯一决策人”的边界划得清楚；但当前方案有 **3 条 P0 阻塞项、8 条 P1 重要项**，且在“0 代码 + 3 天窗口 + 单一编码主力 + 无 Key/未起 Docker”的现实约束下，**按文档全量范围实施不可行**。

结论分三层，避免“一句话通过”糊弄：

| 层面 | 判定 | 说明 |
| --- | --- | --- |
| 架构选型与核心设计 | **有条件通过** | LangGraph 双图、确定性节点/LLM 节点分工、E 方案、Skill Registry、面试鸭 A 方案选型合理；P0-1 / P0-2 / P1 项修完后可进入编码 |
| 方案完备性（对照任务书 5 维） | **有条件通过** | 5 个评估维度均有对应设计与验收规划；但 E 方案语义冲突、证据脱敏链路、Mock 契约、量化评测门槛仍是缺口 |
| 3 天全量 M0–M5 可实施性 | **未通过** | 范围显著超载；必须按 §4.4 最小可行路线裁剪并由 Lead 拍板 |
| 文档一致性（README vs 5 真源） | **变更请求** | 存在多处旧口径/旧数据模型/旧流程名残留，其中数据模型与金标规模两处直接影响 M0/M1 实现 |

### 1.2 专业评分（非任务书评分，仅评审判断）

| 维度 | 分数 | 核心依据 |
| --- | --- | --- |
| 架构合理性与技术选型 | 8.0 / 10 | 双图边界清楚、interrupt/thread 隔离用法方向正确、确定性/LLM 分工克制；扣分在 hard_filter 缺分支、HR 门/待定/reject 重跑的 LangGraph 语义未落到节点级、SqliteSaver 同步阻塞与同库竞争未讨论 |
| 方案完备性 | 7.5 / 10 | 覆盖 5 个评估维度、两场景闭环、异常路径、证据闸门、飞轮评测；扣分在 E 方案人设作用域矛盾、脱敏与证据 offset 冲突、MockProvider 契约缺失、评测指标无量化门槛 |
| 3 天可实施性 | 4.5 / 10 | 当前 0 代码；M0–M5 串行满载且 M3/M4 含 8 页前端+飞书+Milvus+Reranker+评测+视频；无缓冲，任一 Spike/Key 阻塞即拖垮主线 |
| 文档一致性 | 6.0 / 10 | README 与 HTML v5/ADR 大体一致，但 PROJECT_PLAN 仍留有 2×6 金标、旧 §7 数据模型、旧 Skill 计数、旧流水线名；MODULE_DESIGN:484 的“§7 已同步”声明与事实不符 |
| 综合（专业判断） | **6.5–7.0 / 10** | 设计有质量，但离“可直接按文档开工并 3 天交付”还有明确距离 |

### 1.3 Top 风险（按优先级）

1. **P0-1 Scene1Graph 的 hard_filter 没有拒绝/转人工出边**：本科以下会按图示/ADR 直接流入 `match_draft`（LLM 评分），违反“唯一自动淘汰例外”的硬约束（`README.md:112` 对比 `README.md:113`、`docs/adr-001-langgraph.md:48`、`docs/MODULE_DESIGN.md:192,194`）。
2. **P0-2 HR 门“待定/驳回”的 LangGraph 语义未定义到可实现程度**：`interrupt()` 恢复后“待定”如何再次挂起、驳回“新运行/新版本”与同一 `thread_id=screen:{application_id}` 的关系未定义（`docs/langgraph-architecture.html:363`、`docs/adr-001-langgraph.md:53,61`、`README.md:131-132`、`docs/adr-001-langgraph.md:42`）。
3. **P0-3 范围与工期不匹配**：0 代码 + M0 12 项 + M1 完整场景一 + M2 场景二 + M3 8 页前端 + M4 评测/飞轮/飞书 + M5 文档/视频，3 天内按文档全量完成不现实（`docs/PROJECT_PLAN.md:498-509`、`README.md:477-482`）。
4. **E 方案自相矛盾（P1-1）**：角色包 `methodology.md` 写“追问策略、难度倾向”，角色卡写“追问强度 高/低–中/中”，但所有文档又规定 `plan_turn` 等判断节点不读人设、只有 `compose_reply` 读人设；二者只能成立一个（`docs/MODULE_DESIGN.md:268,272-276,284`、`docs/langgraph-architecture.html:542,550,558,566`）。
5. **配置三级缓存对 3 天 MVP 过设计（P1-6）**：自述成本约 0.75 人天、12 项单测、L2 30 天 TTL 且有“删除失败旧值滞留 30 天”风险（`docs/config-cache-architecture.html:711,708`、`docs/PROJECT_PLAN.md:417`）。

---

## 2. 维度一：架构合理性与技术选型

### 2.1 LangGraph（StateGraph / SqliteSaver / interrupt / thread 隔离）——选型正确，节点级语义有缺口

**成立的部分**

- 选 LangGraph 作为唯一的流程控制者符合任务书“使用 Agent 开发框架”的硬约束，也避免自研 YAML 执行器（ADR-001 已废弃旧 YAML DSL 实施依据：`docs/PROJECT_PLAN.md:66-68,84,94`；`docs/adr-001-langgraph.md:105`）。两图结构清晰：场景一确定性主链，场景二有界回合图（`README.md:255-258`、`docs/langgraph-architecture.html:526,542`）。
- 把“判断归代码、LLM 只在受约束节点工作”落到 4 个受约束场景一节点（`docs/langgraph-architecture.html:366`）以及场景二 `validate_turn_plan` 确定性校验（`docs/MODULE_DESIGN.md:300`），这比“让 LLM 决定流程走向”的多 Agent 方案更可控、更可审计，适合 3 天 MVP。
- 人工门用 `interrupt()` + `Command(resume=...)` 恢复，回答用 `Command(resume={"answer": text})` 恢复（`docs/adr-001-langgraph.md:53,65`），大方向正确；`thread_id=screen:{application_id}` 与 `interview:{interview_id}` 的隔离命名清晰（`docs/adr-001-langgraph.md:42,65`）；角色 Profile 只在编译期按 persona 装配，运行态 thread/checkpoint 隔离，这比同场多 Agent 更简单可靠。

**架构缺口与风险**

1. **hard_filter 出边缺陷（P0-1）**：`docs/MODULE_DESIGN.md:192,194` 明确“本科以下直接淘汰（不进入 LLM 评分）；缺学历 `needs_manual_education` 转人工”，但 `README.md:113` 的 `C --> D` 是无条件固定箭头、`docs/adr-001-langgraph.md:48` 出边写“固定 → `match_draft`”。照 ADR 实现，本科以下与缺学历都会进入 LLM 评分，违反硬约束；转人工路径在图里完全不存在。这不是措辞问题，是图和节点契约级 bug。
2. **HR 门“待定/驳回”语义未落地（P0-2）**：`docs/langgraph-architecture.html:363` 与 `docs/adr-001-langgraph.md:53,61` 规定待定→保持挂起、驳回→回 `match_draft` 重跑（新运行/新版本）。但 LangGraph 的 `interrupt()` 在被 resume 后节点只会继续执行一次；若返回 `待定` 后没有再次 `interrupt()`（或回转到专门 hold 节点再中断），图会结束或继续占用，无法“保持挂起、仅 HR 后续 resume 可继续”。同样，驳回“新运行/新版本”与 `thread_id = screen:{application_id}`（`docs/adr-001-langgraph.md:42`）同 thread 复用冲突：是同一 checkpoint 回到 `match_draft`（旧报告/证据/蓝军状态需清理、版本需递增），还是新 thread（如 `screen:{id}:v{n}`）？文档未定义，直接导致 M1 实现各写各的。
3. **蓝军复评与回退边计数不一致（P1-8）**：`docs/adr-001-langgraph.md:52` 的 `blue_team_reflect` 出边是“条件 → `blue_team_reflect`（复评，≤1 次）或 `hr_gate`”（自环）；`README.md:118-119` 的 Mermaid 只有 `G --> H` 固定箭头（复评写在节点描述内，无自环），`README.md:105` 又称“12 主节点 + 2 辅助节点”（只画了 repair_evidence、question_supplement）。`docs/langgraph-architecture.html:235` 宣称“3 条有上限条件回退边”，而 README 图只显式画出 2 条（repair、supplement）。实现时到底有没有自环边、状态里的 `blue_team_attempt` 怎么加，必须冻结成同一份图契约。
4. **场景二节点计数口径不一致（P1-8）**：ADR 的节点表（`docs/adr-001-langgraph.md:67-76`）是 11 行（init/await/analyze/plan/validate/compose_reply/update_state/evaluate_answer/aggregate_dimensions/final_report/hr_decide），`should_end` 只是 `evaluate_answer` 的出边条件；`README.md:256` 与 `docs/langgraph-architecture.html:453` 却把 `should_end` 画成独立节点（所以 README 说 13/12 节点）。独立节点 vs 条件边会改变 step_runs 审计粒度与“节点数”验收口径，需二选一并统一。
5. **SqliteSaver 同步 I/O 与异步 FastAPI 的冲突（P1-5）**：`docs/adr-001-langgraph.md:21` 写依赖 `langgraph-checkpoint-sqlite`（`SqliteSaver`），`docs/adr-001-langgraph.md:21` 同时写 FastAPI SSE 经 `astream_events` 透传。同步 `SqliteSaver` 在 async 端点的 `astream_events` 中会阻塞事件循环；应显式选 `AsyncSqliteSaver` 或对同步调用做线程池包装。另 Checkpointer 表与业务 SQLite 表若共用同一文件，写锁竞争在 SSE 长连接/多轮面试时会被放大；建议独立 checkpointer db 或至少 WAL + `busy_timeout`。Checkpointer 与业务表双写一致性只在 ADR 里一句“业务真源表写入在节点内完成、Checkpointer 只保存图恢复状态”（`docs/adr-001-langgraph.md:116`），需补幂等顺序：节点内先落业务表（`turn_no` 唯一）再 checkpoint，崩溃恢复时以业务表为准；否则会出现“业务表无记录但图已前进”或反之。
6. **节点内对 interrupt 重放不幂等**：LangGraph 的节点在 resume 时会从头重放；`await_answer` 与 `hr_decide` 若在 `interrupt()` 之前做写库/发消息/计费，resume 会重复执行。文档未规定“interrupt 前零副作用、恢复后按 resume 值只执行一次写入并带幂等键”。这是 LangGraph 使用的典型坑，必须在 M1/M2 前写成硬约束与测试。

### 2.2 角色 Profile（E 方案）与 PUA 风味机制映射——方向成立，但人设作用域自相矛盾

**成立的部分**

- “一场面试 = 一个角色 Profile + 一个独立 `thread_id`，共享节点代码、隔离 Prompt 编译产物与运行态（thread/Checkpoint/memory）、共享 11 维评分口径”的隔离模型是清晰的（`docs/langgraph-architecture.html:586`、`README.md:258`）。换角/重开新 thread 不继承历史/Checkpoint（`docs/adr-001-langgraph.md:99`），白名单 3 角色（`docs/MODULE_DESIGN.md:272`），确定性装配不调 LLM（`docs/MODULE_DESIGN.md:279`），这些比“同场多 Agent 对话”更适合受控招聘场景，也符合 PUA 的“核心契约 + 角色包 + 锁定/切断历史”思路（`docs/langgraph-architecture.html:577`、`README.md:258`）。
- 防 PUA 式的“同会话按失败切换风味”被明确排除（`docs/PROJECT_PLAN.md:348`、`docs/langgraph-architecture.html:577`），避免人设漂移，这个取舍正确。

**矛盾（P1-1，必须拍板）**

- 角色包 `methodology.md` 的内容定义为“追问策略、难度倾向、行为约束、示例”（`docs/MODULE_DESIGN.md:268`）；角色表列出“追问倾向：偏高 / 较柔、重行为面 / 中等、重覆盖”（`docs/MODULE_DESIGN.md:272-276`）；`docs/langgraph-architecture.html` 角色卡进一步写“追问强度：高（预算内优先 probe 证据缺口）/ 低–中（更多 transition / 澄清）/ 中（按题单覆盖缺口追问）”（`docs/langgraph-architecture.html:550,558,566`）。
- 但同一套文档又硬性规定：“风格块只注入 `compose_reply`（及开场/收尾措辞）；`analyze_answer` / `plan_turn` / `validate_turn_plan` / `evaluate_answer` 均不读人设”（`docs/MODULE_DESIGN.md:284`、`README.md:93,170,258`、`docs/adr-001-langgraph.md:98`、`docs/langgraph-architecture.html:542,606`）。
- **二者不能同时为真**：`plan_turn` 是决定 `ask_new/follow_up/probe_evidence/challenge_contradiction/transition_phase/end_interview` 的节点（`docs/PROJECT_PLAN.md:357-362`），若它不读人设，“追问策略/难度倾向/追问强度高/低”无从生效；若允许 methodology 影响追问策略，则违反“判断类节点不读人设”和“人格只改怎么说，不改怎么判”，`tests/test_persona_isolation.py` 的验收断言（`README.md:323`、`docs/MODULE_DESIGN.md:285`）也无法写成。
- **修复选项（二选一）**：
  - **A（推荐，3 天 MVP）**：人设严格只改表达。`methodology.md` 改名为“表达方法/风格约束”（语气、追问措辞、开场收尾、禁语），删除 `docs/MODULE_DESIGN.md:268` 的“追问策略、难度倾向”及角色表/HTML 的“追问强度 高/中/低”承诺；追问动作策略由确定性 `plan_turn` 规则 + 题单覆盖缺口决定，与角色无关。验收断言：同题单、同答案序列、3 个 persona 下 `plan_turn` 输出动作序列完全一致，仅 `compose_reply` 文本不同。
  - **B（若坚持角色影响追问策略）**：把“追问策略参数”（如 `probe_priority`、`transition_threshold`，白名单枚举/数值范围，不含 rubric/权重）从 persona 包中拆成“非评分配置”，显式声明 `plan_turn` 可读“策略参数”但不读风格文本；把“判断类 Skill 不读人设”改写为“评分/校验不读人设；`plan_turn` 可读白名单策略参数”。验收断言：3 个 persona 下 rubric 分数、证据回验、预算上限完全一致；仅动作策略按配置白名单变化，且参数被 Pydantic 校验。

### 2.3 Skill Registry 与确定性节点边界——边界清楚，注意别把“Skill”当装饰

- 统一 Skill 协议（`{ok,data,error{code,message,retryable},evidence_refs,meta{skill_version,prompt_version,model,latency,tokens},trace_id}`，`docs/MODULE_DESIGN.md:301`）与 `manifest.yaml` 版本/超时/预算/schema 约束（`docs/MODULE_DESIGN.md:300`）是这套方案的亮点：可观测、可冻结版本、可评测。
- 确定性校验（`validate-turn-plan`、各类 validator、聚合、锁版）明确是代码不是 Skill（`docs/MODULE_DESIGN.md:300`），这与任务书“确定性代码/可审计”要求一致。注意 `match-score` 是 Skill 但内部由“LLM 维度打分 → 代码证据回验/聚合”两段组成，文档已在 Mod-04/MOD-08 拆分；实现时别把证据回验/加权求和塞回 LLM Skill 内部偷懒。
- 风险提示（非阻塞）：Skill Registry 在本轮明确不做市场/同步/分发（`docs/MODULE_DESIGN.md:300`），MVP 合理；只要保证 `manifest.yaml` + schema 校验 + 版本记录即可，不要为“Registry”再引额外框架。

### 2.4 配置三级缓存 L1/L2/L3（Redis 可选）——设计自洽，但对 3 天 MVP 过设计

- **设计本身自洽且考虑周全**：L1 冻结结构体（TTL 180s+0–20% jitter）→ L2 Redis（可选，30 天+jitter）→ L3 SQLite `config_items` 唯一权威；读逐级回源回填；写先写 SQLite 再删 L1/L2 及依赖 bundle；`ConfigSnapshot(versions+bundle_hash)` 在每次运行开始冻结；业务真源/密钥/PII 绝不进缓存；未配置 Redis 时 L2 显式关闭降级 L1→L3（`docs/config-cache-architecture.html:241,306,378,388,570`、`docs/MODULE_DESIGN.md:310`）。`config_snapshots` 可回放旧报告，这个对评测/审计有价值。
- **过设计证据（P1-6）**：文档自己给出“代码成本约 0.75 人天”（`docs/config-cache-architecture.html:711`），而当前总工期 3 天、0 代码、M0 还塞了 12 项任务。L2 Redis 为“可选”却在验收（`docs/PROJECT_PLAN.md:506`、`README.md:269`）与 12 项单测清单（`docs/config-cache-architecture.html:648-661`）里占篇幅；L2 失效失败还有“旧配置存活至 30 天 TTL”的真实风险（`docs/config-cache-architecture.html:624,708`）。对一个本地单进程 Demo（单人 3 天、SQLite 读取是毫秒级、配置变更通过 CLI 手动执行）来说，L2 跨 worker 共享与 single-flight 的收益在 MVP 几乎用不上。
- **建议**：M0 只实现 L3 `config_items/config_snapshots` + 运行开始冻结 `ConfigSnapshot` + L1 进程内缓存（含简化失效），保证“改配置→下一次运行读新版本、重跑同快照同 hash”；L2 Redis、负缓存、single-flight、metrics/12 项全测作为可选增强（feature flag `REDIS_URL` 显式关闭），不进 M0–M2 关键路径。若保留 L2，必须在 README/计划中明确“删除失败→30 天陈旧”的运维兜底 `--purge-l2`，并在演示里只声明 L1+L3 可验证。
- 术语小问题：config-cache 文档背景称缓存“工作流”（`docs/config-cache-architecture.html:241`），但 YAML 工作流已废弃、图结构在代码不进缓存（`docs/adr-001-langgraph.md:105`、`docs/config-cache-architecture.html:432`），属残留措辞（P2）。

### 2.5 SQLite + MinIO + Milvus；RAG 边界与 Chroma 回退；面试鸭 A 方案

- **分层合理**：SQLite 作业务真源、MinIO 存原件/解析件、Milvus 作向量/对象检索、索引可重建（`README.md:255-259,266-274`）。向量检索只服务出题/知识库/飞轮回查、只召回不产出结论/不参与评分（`docs/langgraph-architecture.html:02/03`、`docs/MODULE_DESIGN.md:300`），RAG 边界清楚。
- **3 天高风险（P1-7）**：技术栈要求 Milvus 2.x + BGE-M3（稠密+稀疏双索引）+ BGE-Reranker-Large + MinIO，且回退 Chroma 仍依赖本地 embedding/reranker 模型（`README.md:270-271`、`docs/PROJECT_PLAN.md:413-417`）。当前仓库没有 Docker 启动确认（M0 完成项“Milvus+MinIO 复用 Spike”未开始：`README.md:477`），无 Key 时还要下载本地大模型，3 天窗口内这套 RAG 链路的部署、下载、调试、降级测试会吞掉 M1/M2 关键路径。
- **建议**：M0–M2 默认用“本地种子题库 + SQLite FTS/关键词/确定性 embedding（或 hash 向量）+ 简单 BM25”作为可运行默认检索；Milvus+BGE-M3+Reranker 作为可选 profile，M0 用 30–60 分钟时间盒 Spike，通过则 M2 后接入、不通过则明确降级并在 README/评测中标注“检索降级不等价”（`README.md:467`）。不要在 Demo 前夜首次启动 Milvus 四件套。
- **面试鸭 A 方案**：只作可选只读参考源、默认关闭、不取题解不搬题（`README.md:492`、`docs/langgraph-architecture.html:607`），边界清晰，合理；注意外部服务不可用/限流时必须有超时与回退，不阻塞出题主链（已在设计内，未验收）。
- **存储最小化**：若时间紧，M0/M1 可先用本地 `data/uploads/` 替代 MinIO（接口保持可替换），避免对象存储成为第二套故障源；文档已写“MinIO 复用”，需 Lead 确认是否接受文件系统降级以换工期。

### 2.6 HR 门语义与“待定/驳回”状态机

- 口径统一性**通过**：场景一唯一 1 道 HR 门（选填第二道题单发布确认被列为 Q2 扩展），四选项通过/待定/驳回/淘汰，reason 必填非空；通过→question_gen、待定→挂起不推进、驳回→回 match_draft 重跑（新运行/新版本）、淘汰→留痕 END；场景二终场三选项通过/待定/淘汰（`README.md:131-135,489`、`docs/adr-001-langgraph.md:53,61`、`docs/MODULE_DESIGN.md:207`、`docs/langgraph-architecture.html:363`）。AI 不自动淘汰、学历硬门槛是唯一例外的表述一致（`README.md:134`、`docs/MODULE_DESIGN.md:192,194`、`docs/PROJECT_PLAN.md:322`）。
- 但“可实现的 LangGraph 语义”**变更请求**：见 P0-2。修复建议：新增确定性 `hr_hold` 循环或 `hr_gate` 内 `while` 重入 `interrupt()`；对 `resume` 值做 Pydantic 校验（decision 枚举 + reason 非空），非法输入重新 `interrupt()` 而不是放行；驳回时写入新版本号并明确 thread 策略（推荐新 thread `screen:{application_id}:v{n}`，避免旧 state 污染；若同 thread 则需定义 state reset 与 version 递增）；为待定/驳回/淘汰各写测试：待定 resume 后 `question_gen` 未被调用、图仍可再次 resume；驳回后旧报告不覆盖新版本（保留 `run_version` 与 `parent_run_id`）；淘汰后 END 且 `hr_decisions` 留理由。
- 场景一人设“不读人设”正确：`match_draft` 标“LLM，无人设”（`README.md:113`），与 E 方案作用域一致。

---

## 3. 维度二：方案完备性（对照任务书 5 个评估维度）

| 评估维度 | 文档对应设计（证据） | 完备性判断 | 缺口/风险 |
| --- | --- | --- | --- |
| ① AI 工程化能力（Agent 编排 / Harness / Prompt / 幻觉与格式） | LangGraph 双图 + 确定性节点 + Skill Registry 统一协议 + JSON Schema/修复≤2 + 证据逐字回验 + 蓝军复核 + Prompt 版本化 + 配置快照/step_runs（`README.md:453`、`docs/MODULE_DESIGN.md:293-311`） | **设计层面通过，运行未验收** | P0-1/P0-2 图缺陷；P1-5 SqliteSaver 异步/重放；P1-1 人设作用域；节点计数/自环边不一致（P1-8） |
| ② 系统完整性（闭环 / 输入输出 / 异常 / HR 门 / 恢复） | 两场景端到端；解析异常状态（needs_ocr/needs_password/failed，`docs/MODULE_DESIGN.md` Mod-02）；validator 兜底；HR 门 interrupt/恢复；Mock 降级；刷新恢复；飞书幂等+异步+回执（`README.md:454`、`docs/PROJECT_PLAN.md:396-403`） | **设计层面有条件通过，运行未验收** | P0-2 待定/驳回语义；P1-4 Mock 对新简历的 quote 回验失败；P1-5 双写一致性；失败恢复/超时/重试用例尚未落地 |
| ③ 创新/深度（反思 / 飞轮） | 蓝军复核（分差>1.5 或任一维≥2 复评≤1）、证据修复≤1、定向补题≤2、矛盾检测、HR 反馈检索校准 3–5 条技能相关字段、题质量分、Prompt 版本对比（`README.md:455`、`docs/MODULE_DESIGN.md:319-331`） | **设计层面通过，运行未验收** | 飞轮校准依赖足够的 `decision_feedback` 数据，3 天内 Demo 只能验证“可落库/可回查/不泄漏”；P1-9 量化指标阈值缺失；面试鸭默认关闭降低外部依赖是优点 |
| ④ 代码与文档质量 | 分层目录 + Pydantic 契约 + 配置外置 + README/架构图/PROMPT_DESIGN/CHALLENGES/EVAL_REPORT + 一键脚本（`README.md:456`） | **变更请求** | 当前 0 代码，文档规范本身可实施；但 PROJECT_PLAN 数据模型/Skill 计数/旧流程名与 README/真源冲突（P1-3）；`docs/ARCHITECTURE.md`、`PROMPT_DESIGN.md`、`CHALLENGES.md`、`EVAL_REPORT.md`、`DEMO_SCRIPT.md` 均未生成（`README.md:501-506`，标未验收正确） |
| ⑤ Demo 易用性与美观 | Vue 3 + TS + Vite 工作台 8 页、SSE 流式对话、实时评估、证据高亮、加载/空/错误态、演示模式、Mock 零 Key 可跑、飞书入口、截图/视频（`README.md:457`、`docs/MODULE_DESIGN.md` Mod-10、`docs/PROJECT_PLAN.md:507-509`） | **有条件通过（需裁剪），运行未验收** | 8 页前端 + 视觉打磨 + 飞书真实接入在 3 天内不现实（P0-3）；组件库未定（Element Plus vs Tailwind，P2）；无 Key/真实飞书凭据未提供（`README.md:494`）；"零 Key 全链路"受 P1-4 制约 |

**异常路径与安全隐私（补充）**

- 设计覆盖：格式非法/schema 失败修复≤2 后结构化报错；空简历/扫描件/加密件明确报错状态；Prompt 注入清洗 + `injection_hits` + 不因注入加分；PII 不进评分视野、不进缓存/日志/快照；本地演示无生产级 auth 已声明（`docs/MODULE_DESIGN.md` Mod-02/Mod-04、`README.md:303-304,461-470`）。**未验收**。
- 补强建议：上传文件校验（大小≤10MB、MIME/magic、路径穿越、PDF 炸弹/宏）；LLM 输入边界分隔（简历/JD 文本明确为不可信数据，不得覆盖系统规则）；`resume.reason` 与 `interview answer` 的注入/超长输入测试；本地 Demo 默认绑定 127.0.0.1 并说明无鉴权。均为 P2，不阻塞方案通过。

**完备性缺口总结**：设计“想得到”的部分很全，问题集中在“能不能落地跑起来”（P0/P1-4/P1-5）、“角色/证据两条语义是否自洽”（P1-1/P1-2）和“验收是否可判定”（P1-9）。

---

## 4. 维度三：3 天可实施性（M0–M5 与工作量）

### 4.1 计划 vs 现实逐里程碑

| 里程碑（计划） | 计划内容（证据） | 现实判断 | 结论 |
| --- | --- | --- | --- |
| M0 · 12-19 上午 | 计划/仓库初始化；金标 3 JD×10–15 简历；数据模型与图状态/配置契约；langgraph 依赖；.env.example；Milvus+MinIO Spike；配置表+RuntimeConfigCache/config-sync 骨架（`docs/PROJECT_PLAN.md:504`、`README.md:477`） | 评审时已 12-19 下午晚些，仓库仍 0 代码、0 依赖、0 fixtures、0 Spike；3 JD×10–15 份简历的手写/合成标注本身就要数小时 | **计划时段已过、进度为 0 → P0-3 范围必须重排** |
| M1 · 12-19 下午–晚 | Scene1Graph 节点/条件边/HR interrupt/SqliteSaver；解析器；LLM/Mock；`resume_ingest → match_score → question_gen`（旧名）；SQLite/MinIO/Milvus；FastAPI；端到端 1 JD×3 简历 + 11 维报告 + 证据 + ≥10 题（`docs/PROJECT_PLAN.md:505`、`README.md:478`） | 单日剩余时间要完成 12 节点图 + 4 Skill + 证据回验/修复 + 蓝军 + HR interrupt + 解析 + 评分 + 出题 + validator + 锁版 + FastAPI + 存储，且在 Mock 输入感知契约未定义下 | **按文档全量 → 未通过**；裁剪后勉强可做“Mock 最小闭环” |
| M2 · 12-20 上午 | 人设 E 3 角色包/装配/白名单/锁角/独立会话；配置 bundle 接入；InterviewGraph thread/interrupt/analyze-plan-validate-reply-memory-evaluate；实时评估；终评；SSE；≥6 轮验收（`docs/PROJECT_PLAN.md:506`） | 依赖 M1 的 DB/API/Prompt/Provider/配置层全部就位；InterviewGraph 多轮 interrupt/resume + 记忆/评分聚合 + 3 角色隔离测试；上午半天极紧 | **高风险，需降级为 2 角色 + 最小 4 轮或延到 M3 上午** |
| M3 · 12-20 下午–晚 | Vue3 工作台 8 页 + SSE + 浏览器全流程 + 截图录屏（`docs/PROJECT_PLAN.md:507`、`README.md:480`） | 8 页含面试间流式对话/实时评估/证据高亮/校准看板；1 人 1 天完成设计+实现+联调+视觉打磨几乎不可能 | **必须砍到 4 个核心视图**（岗位+上传/排行、匹配报告、题单+面试间、终评报告） |
| M4 · 12-21 上午 | 评测脚本/EVAL_REPORT；飞轮反馈检索+校准看板；飞书 Bot 接入（2h 时间盒）；注入简历测试（`docs/PROJECT_PLAN.md:508`、`README.md:481`） | 飞书需真实应用/凭据（未提供）；评测指标缺量化门槛；金标未生成；上午半天含飞轮+飞书不现实 | **飞书降可选/桩；飞轮只做记录+指标摘要；评测仅 Mock 基准** |
| M5 · 12-21 下午–晚 | README/视频≥2min/E2E 冒烟/Docker 启动脚本/仓库整理/洁净环境启动（`docs/PROJECT_PLAN.md:509`、`README.md:482`） | 视频录制+剪辑/复跑/文档收口合理需 3–4 小时；无缓冲 | **保留，但前序若延期将挤压交付；需在 12-21 14:00 前冻结功能** |

### 4.2 关键路径 / 瓶颈

**关键路径**：M0 数据契约与骨架 → M1 Scene1Graph 证据闸门与 HR interrupt → M2 InterviewGraph 多轮 interrupt + 角色隔离 → M3 前端联调 → M5 演示/视频。

**瓶颈排序**：

1. **P0/P1 语义缺陷在编码阶段爆炸**：hard_filter 缺分支、待定/驳回 LangGraph 语义、人设作用域矛盾、Mock 契约缺失——这些不是“后面补”，会在 M1/M2 返工。
2. **P0-3 单线程串行 + 0 缓冲**：任何一个 Spike/Key/飞书/本地模型下载失败都直接吞掉下一个里程碑。
3. **RAG/向量栈**：Milvus + MinIO + BGE-M3 + Reranker-Large 的部署与模型下载（未起 Docker、未给 Key/确认许可：`README.md:494`）。
4. **前端 8 页**：明显超出一个 M3 时段。
5. **金标集与评测**：3 JD×10–15 份简历的标注/合成 + 期望区间/脚本化面试样本，M0 上午不可能高质量完成；无量化门槛的 `make eval` 容易形式绿灯（P1-9）。

### 4.3 验收可测性

- 可测的部分：确定性节点/校验/预算/权重/阈值/证据回验/角色隔离/图分支都有明确的断言素材（`README.md:539-552`、`docs/MODULE_DESIGN.md:334`、`docs/adr-001-langgraph.md:121-124`），设计是支持自动化验收的。
- 不可测/缺门槛的部分：抽取关键字段准确率、排序正确、飞轮一致率/采纳率等没有目标数值与判定规则（`docs/MODULE_DESIGN.md:334` 仅列指标名；`README.md:335` 仅列输出项）。建议 M0 冻结硬门槛：schema 100%、证据回验通过/降级 100% 正确、强>中>弱排序在 golden 上全部正确、must-have 覆盖 100%、循环上限用例全过、注入简历 0 加分且标记、未知角色 100% 拒绝、判断类 prompt 0 人设字段；软指标（一致率/采纳率）Demo 阶段只报告数字不设通过线。
- 未验收警示：README 对“所有运行命令/接口/测试/评测数字/截图视频”明确标注为交付目标、未验收（`README.md:28,33`），这一诚实口径**通过**；但也要防止 M4 用 Mock 数字冒充真实模型效果（`README.md:470` 已禁止）。

### 4.4 Mock 是否真能跑通两张图——当前契约不足（P1-4）

- 文档承诺“无 Key 走 Mock 模式，全链路可跑（目标）”（`README.md:85,326,494`），`MockProvider` 是确定性桩且不得静默回退（`docs/MODULE_DESIGN.md:304`）。方向正确。
- 但证据回验要求 `quote` 规范化空白后在**解析原文**中逐字子串匹配（`docs/MODULE_DESIGN.md:197`）。若 MockProvider 只返回静态 fixture（固定维度分+固定 quote），对任意新上传简历/演示样本，quote 必然不在原文 → `ungrounded` → repair 仍失败 → 核心维 `insufficient_evidence`，评分/报告大面积为空或降级，**Demo 的第一步就崩**。
- 修复建议：把 MockProvider 契约写成“输入感知的确定性函数”：`extract_profile` 从输入 Markdown 按确定性规则抽取（正则/段落启发式，找不到返回 unknown）；`match_draft` 的 `quote` 必须从解析原文截取子串（按句/段切片+字段命中），`score/gap` 由确定性规则生成；`question_gen` 用模板+锁版题单字段组装≥10 题并满足 validator；`blue_team_reflect`/`question_supplement` 按规则模拟；场景二 `analyze/plan/reply/evaluate` 基于回答原文复制证据、按锚点规则给分。补测试：对 golden 每份简历+一份全新 demo 简历，Mock 模式两图跑通、证据回验 100% 命中或按类型正确降级、输出 schema 合法。
- 同时明确 Demo 优先级：如果 12-19 晚前拿不到真实 LLM Key，就默认走 Mock 完成全流程并显式标 `mode=mock`，真实模型路径可后补；不要让 Mock 成为临时补丁。

### 4.5 该砍什么、优先做什么（3 天 MVP 最小可行架构/推荐路线）

**必须保留（MVP 主干，不可砍）**：两图 + 4+4 Skill 的核心最小集；分数/门槛/证据回验由代码算；HR 四选项门（通过/待定/驳回/淘汰，待定不得推进、驳回回上游）；场景一 4 Skill + kb-search 共享；E 方案 3 角色隔离（但人设作用域按 §2.2 选项 A 裁剪）；SQLite 业务真源 + `ConfigSnapshot` 冻结；`step_runs` 最小审计；`make eval` Mock 基准；README/架构/评测文档与 2min 视频。

**优先砍/后置**：

| 可砍/后置项 | 处理方式 | 理由 |
| --- | --- | --- |
| Redis L2 / 负缓存 / singleflight / 指标导出 | M0 只做 L1+L3+ConfigSnapshot；L2 列 P2 | 0.75 人天 + 12 单测（`docs/config-cache-architecture.html:711,648-661`）换来的跨进程共享在本地单进程 Demo 无体感 |
| Milvus + BGE-M3 + Reranker-Large + MinIO | 默认本地种子题库 + SQLite/FTS/确定性检索；Milvus 30–60 分钟时间盒，不通过立刻 Chroma/本地；MinIO 可先本地目录 | 未起 Docker/无 Key/模型下载不确定（`README.md:494`、`docs/PROJECT_PLAN.md:504`） |
| 前端 8 页 | 砍到 4 核心视图：①岗位+上传+候选人排行 ②匹配报告（11 维+证据高亮） ③题单 + 面试间（流式对话+实时评分侧栏） ④终评报告+HR 决策/反馈；校准看板/演示模式合并为简单页或后置 | M3 仅一个下午+晚（`docs/PROJECT_PLAN.md:507`） |
| 飞书 Bot 真实接入 | 2h 时间盒，桩/模拟回调或明确“未完成/降级 Web 入口”，不阻塞主线 | 凭据未提供（`README.md:494`）；Web 已是兜底（`docs/PROJECT_PLAN.md:398`） |
| 飞轮“校准注入 3–5 条历史 HR 决策” | 只落 `decision_feedback` / 题质量分字段 + 指标摘要；校准 Prompt 注入标 P2/时间允许再做 | 3 天内无足够反馈数据验证；避免范围蔓延 |
| 金标 3 JD×10–15 简历 | 文档统一后按 2 JD×6 简历（或 3 JD×6）最小跑通；或快速脚本合成到 10–15 份但标注“合成样本”；**先统一口径** | M0 上午不现实（P0-3/P1-3） |
| 多角色对比 Demo | 保留 3 角色包+隔离测试；对比演示保留 2 个角色即可（strict vs friendly） | 时间预算；但测试必须覆盖 3 角色 |
| Docker Compose / 洁净环境全验证 | 保留 `make dev`/最小脚本；Docker 作为可选项 | 不在关键路径 |
| `docs/ARCHITECTURE.md` 单独长文 | M5 用 README 架构章节 + 链接真源兜底，M5 至少产出骨架；标未验收直到写完 | 已有 3 份架构源头文档（HTML+ADR+MODULE） |

**推荐 3 天最小路线（以评审时刻 12-19 下午晚为基准）**：

- **D1 17:30–23:30（M0 压缩）**：Lead 先拍板 P0/P1 修法与范围裁剪；仓库初始化 + `pyproject/uv` + langgraph 依赖 + SQLite schema（以 README:214/MODULE 为准，废弃 PROJECT_PLAN §7 旧表）+ `config_items/config_snapshots` + 最小 `ConfigStore/L1 缓存/ConfigSnapshot`；`Scene1State/InterviewState` + 空图骨架 + SqliteSaver 最小验证；`MockProvider` 输入感知契约 + 1 份 JD + 2–3 份简历最小 fixtures；**不做 Redis/Milvus Spike**（或 30min 时间盒）。
- **D2 上午（M1 主干）**：Scene1Graph 12 节点（含 hard_filter 3 出口与 HR 门真实 interrupt 挂起/待定/驳回版本）+ 证据回验/修复 + 蓝军复评 + 出题/validator/锁版；Mock 全链路跑通 1 JD × 3 简历；FastAPI 最小端点 + step_runs。
- **D2 下午–晚（M2）**：InterviewGraph（等待回答 interrupt、analyze/plan/validate/compose/evaluate/aggregate/final/hr_decide）+ 3 角色包 + 装配/白名单/锁角/独立 thread + 预算/validator + 终评；Mock 跑通 ≥6 轮（若真实 Key 可用则小流量真实模型）；若真实 LLM 不可用，保持 Mock 显式标注。
- **D3 上午（M3+M4 精简）**：4 核心页面联调 + SSE + 证据高亮；`make eval` Mock 基准 + EVAL_REPORT（含未验收/降级声明）；注入简历/格式异常/角色隔离/HR 分支测试；飞书 2h 时间盒或降级说明。
- **D3 下午–晚（M5）**：跑通 E2E 冒烟脚本、录 2min 视频、README 口径/命令/未验收状态更新、收口交付清单；14:00 后只修 P0 不加大功能。

---

## 5. 维度四：文档一致性核对（README 新架构/表/文字 vs 5 份真源）

核对范围：`README.md`（新架构图 L172–270/说明 L255–259/技术栈表 L266–274/结构 L360+ / Q 表 L484–492）对照 `docs/langgraph-architecture.html`（v5）、`docs/adr-001-langgraph.md`、`docs/MODULE_DESIGN.md`、`docs/PROJECT_PLAN.md`、`docs/config-cache-architecture.html`。

| 核对项 | README / 图示 | 真源/相关文档 | 判定 |
| --- | --- | --- | --- |
| 场景一 4 Skill | README:194,488（ingest-parse/extract-profile/match-score/question-gen） | MODULE:300、HTML §05、PROJECT_PLAN:558 一致 | **通过** |
| kb-search 共享检索由 question-gen 调用 | README:194 写场景一 4 Skill；L238-242 架构说明写共享检索 | MODULE:300、HTML:02/05 一致 | **通过** |
| 场景二 Skill 数 | README:196 列出 4 个（analyze-answer/plan-turn/compose-reply/evaluate-answer） | MODULE:300 列 4 个；**PROJECT_PLAN:432 目录注释写“场景一 4 个 + 场景二 5 个”** | **变更请求（P1-3）** |
| 场景一节点主链 | README:256 列 12 主节点 + 2 辅助；Mermaid L112-134 | HTML:235 称“12 个固定顺序节点、3 条有上限条件回退边”；ADR 节点表 11 行；蓝图差异见 P1-8 | **变更请求（P1-8）** |
| hard_filter 分支 | README:112 文字（本科以下→rejected_hard_gate；缺学历→转人工）+ README:113 固定 `C --> D` | MODULE:192,194 明确两分支；ADR:48 写“固定 → match_draft” | **未通过（P0-1）** |
| 蓝军复评边 | README:118-119 节点描述写复评≤1，但无自环边；README:105 称 12 主+2 辅助 | ADR:52 条件自环 ≤1；HTML 称 3 条回退边 | **变更请求（P1-8）** |
| HR 门选项/语义 | README:131-135,489 四选项+待定挂起+驳回回 match_draft（新运行）+淘汰留痕+reason 必填 | ADR:53,61、MODULE:207、HTML:363 一致；待定/驳回的 LangGraph 实现语义未定义（P0-2） | 口径 **通过**；实现语义 **变更请求（P0-2）** |
| 场景二终场 HR 决策 | README:489 写场景二通过/待定/淘汰 | MODULE:207、HTML:474 一致；ADR:53 只列场景一四选项、场景二见 ADR §3.2 表（L67-79 中 hr_decide 行） | **通过** |
| 11 维权重与合计 100 | README:281-291（18/12/14/12/9/8/8/5/3/3/8） | MODULE:171-186、PROJECT_PLAN:323、HTML §05 一致 | **通过** |
| 阈值 75/60/45（7.5/6.0/4.5）为 v0.1 默认待校准 | README:92,300,490 明确“v0.1 默认值，待黄金集校准；未校准前不得写成固定口径” | MODULE:68、PROJECT_PLAN:325、ADR:61“待黄金集校准”、HTML §05“建议稿·Q3 待确认”一致 | **通过** |
| 蓝军阈值 1.5（10 分制）=15/100 或任一维≥2，复评≤1 | README:92,118、PROJECT_PLAN:326、MODULE:206、ADR:52,61 | 一致（措辞“均分差”略有歧义，P2 提示） | **通过** |
| 学历 B / 年龄性别不设硬门槛 | README:134,303（本科以下唯一自动淘汰；缺学历转人工；年龄/性别不设门槛） | MODULE:69,195、PROJECT_PLAN:322、HTML:604 一致 | **通过** |
| E 方案人设作用域 | README:93,170,258 “只注入 compose_reply，判断/分析/计划/校验不读人设” | MODULE:268,272-276 角色表写“追问倾向/追问策略/难度倾向”；HTML:550,558,566“追问强度 高/低–中/中”与之冲突（P1-1） | **变更请求（P1-1）** |
| PUA 机制映射 | README:258、HTML:577-586、ADR:97-99、PROJECT_PLAN:348 | 映射边界（单 section 动态渲染 vs graph_profile 编译隔离；DISABLED_PROMPT vs 新 thread）自洽 | **通过** |
| 配置三级缓存 | README:259,269、PROJECT_PLAN:417、ADR:106-110、HTML §05；L1 3min+jitter/L2 Redis 30d 可选/L3 SQLite 唯一权威/ConfigSnapshot/M0 实施未验收 | config-cache HTML 一致；但 HTML:241 仍提“工作流”为缓存配置；成本 0.75 人天（HTML:711）；未实施未验收 | 设计 **通过**；范围/成本 **变更请求（P1-6）**；术语 **非阻塞发现（P2）** |
| Q1–Q5 待拍板项默认值与风险说明 | README:484-492 表含默认建议+最后一列风险/理由；L32“Q1–Q5 默认值待最终确认”；L494 待提供项 | MODULE §8（`docs/MODULE_DESIGN.md:472-476` 附近）给默认值与“需要你”；HTML:609 仍把 Q1/Q3/Q4 等列为“待拍板”；PROJECT_PLAN:558-560 已拍板/待拍板 | README 表 **通过**；状态口径 **非阻塞发现（P2）** |
| 数据模型表 | README:214 列 jobs/candidates/evidence_spans/match_reports/hr_decisions/question_sets/questions/interviews/interview_messages/interview_reports/decision_feedback/step_runs；架构图/表含 config_snapshots/config_items 等 | MODULE:136 列 documents/jobs/candidates/evidence_spans/match_reports/hr_decisions/question_sets/questions/interviews/interview_messages/interview_reports/decision_feedback/step_runs/outbox；**PROJECT_PLAN §7（L463-478）仍是 applications/match_results/question_sets(questions_json)/prompt_versions/eval_runs，缺 documents/evidence_spans/hr_decisions/config_items/config_snapshots/question_stats/outbox**；而 MODULE:484 声称“§7 已按本方案同步” | **变更请求（P1-3）** |
| 金标数据集规模 | README:335,437,470,477 一致为“3 JD × 10–15 份简历” | MODULE:333、PROJECT_PLAN:504 同为 3 JD×10–15；**PROJECT_PLAN:381-382 仍写“2 份 JD / 6 份简历”** | **变更请求（P1-3）** |
| 里程碑 M1 流水线名 | README:478 仍写 `resume_ingest → match_score → question_gen` 旧名 | 新口径应为 Scene1Graph 节点 `ingest_parse → extract_profile → hard_filter → match_draft → evidence_verify…`（README:256、HTML:02）；PROJECT_PLAN:505 同样用旧名 | **非阻塞发现（P2）** |
| 前端组件库 | README:264/技术栈未定具体组件库；MODULE:343 只提统一设计 token | PROJECT_PLAN:419“Element Plus（或 Tailwind）”、L534 风险缓解写组件库 Element Plus | **非阻塞发现（P2）** |
| rubrics 文件名 | README:430 写 `match_11d.yaml · question.yaml · interview.yaml`；MODULE:309 同 | PROJECT_PLAN:445 目录树写 `match.yaml, question.yaml, report.yaml` | **非阻塞发现（P2）** |
| 面试鸭 A 方案 | README:492“只作可选参考源，默认关闭”；Q5 | MODULE、HTML:607“只读参考、不取题解不搬题、默认关闭”一致 | **通过** |
| 五评估维度对照表 | README:449-457 列 5 维、证据与“未验收” | MODULE/项目计划与任务书要求对应 | **通过（设计覆盖）** |
| Q3 权重/阈值“未校准前不得写成固定口径” | README:490 | 各文档无“公司口径/固定口径”表述；均为 v0.1 建议 | **通过** |
| 架构图资产与可读性 | README:247 引用 `docs/assets/qa/readme-architecture-v5.png` | 文件存在 172525 B；实际打开可读，六层与两图/Skill/配置缓存/数据治理标识齐全 | **通过（存在且可读）** |
| 未验收声明诚实性 | README:28,33,449,501-506 反复声明未开工/未验收 | HTML:596,614、config-cache HTML 同样声明 | **通过** |

**一致性小结**：README 与 HTML v5/ADR 的主体框架高度一致，说明 v5 的“图—说明—表”对齐做得不错；主要破口在 **PROJECT_PLAN 未完全跟随 v5 同步**（金标 2×6、§7 旧数据模型、旧流水线名、Skill 计数、rubric 文件名、组件库），以及 **hard_filter 的图/ADR 自身缺陷** 与 **E 人设作用域矛盾**。这些不是“文字瑕疵”，前两项会直接把 M0/M1 实现带偏。

---

## 6. 证据矩阵（强制五列，结论取五词表）

> 规则来源遵循用户级 `C:\Users\23326\.dsh\AGENTS.md` §10 与 task-5 要求。每行结论只取：通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收。未运行项一律「未验收」。

| # | 规则来源 | 产物与位置 | 验证方式 | 实际观察 | 结论 |
| --- | --- | --- | --- | --- | --- |
| 1 | 任务书硬约束：使用 Agent 框架（LangGraph） | `docs/adr-001-langgraph.md:21,31,105`、`docs/langgraph-architecture.html:140,235`、`README.md:255-258` | 文档阅读 + 跨文档核对 | 两图 StateGraph、SqliteSaver/interrupt/Command(resume)、废弃 YAML 执行器，选型与边界清楚；无 `.py`/依赖可运行（运行态见 #10/#20） | **通过** |
| 2 | 场景一固定 4 Skill + kb-search 共享检索 | `README.md:194,238-242,488`、`docs/MODULE_DESIGN.md:300`、`docs/langgraph-architecture.html` §02/§05 | grep + 逐项核对 | 4 Skill 名称与 kb-search 共享由 question-gen 调用，README/MODULE/HTML 一致 | **通过** |
| 3 | 场景二 Skill 清单与计数 | `README.md:196`、`docs/MODULE_DESIGN.md:300`、`docs/PROJECT_PLAN.md:432` | grep + 对比 | README/MODULE 为 4 个；PROJECT_PLAN:432 写“场景二 5 个” | **变更请求**（P1-3） |
| 4 | 本科以下唯一自动淘汰；缺学历转人工；不进入 LLM 评分 | `docs/MODULE_DESIGN.md:192,194,210`、`README.md:112,134`、`docs/adr-001-langgraph.md:48`、`docs/langgraph-architecture.html:262-264` | 对比节点文字与出边 | MODULE 明确两分支；README L112 文字有分支，但 L113 `C --> D` 固定箭头、ADR:48 出边“固定 → match_draft”；无 `rejected_hard_gate`/`needs_manual_education` 出边 | **未通过**（P0-1） |
| 5 | HR 门 1 道、四选项、待定不推进、驳回回上游重跑、淘汰留痕、reason 必填 | `README.md:131-135,489`、`docs/adr-001-langgraph.md:53,61`、`docs/MODULE_DESIGN.md:207`、`docs/langgraph-architecture.html:363` | 逐句比对 | 口径一致（通过）；但“待定如何在 LangGraph resume 后再次挂起”“驳回新运行与 thread_id 的关系”未定义到可实现（P0-2） | **变更请求** |
| 6 | 阈值 7.5/6.0/4.5（75/60/45）仅为 v0.1 默认、待黄金集校准，不得写成公司口径 | `README.md:92,300,490`、`docs/MODULE_DESIGN.md:68`、`docs/PROJECT_PLAN.md:325`、`docs/adr-001-langgraph.md:61`、`docs/langgraph-architecture.html` §05 | grep 全仓库阈值/固定口径词 | 各文档统一标“v0.1 默认、待校准/待确认”，README:490 明确未校准前不得写成固定口径；未见“公司口径/固定标准”表述 | **通过** |
| 7 | 年龄/性别不做硬门槛；PII 不进评分视野 | `README.md:303-304`、`docs/MODULE_DESIGN.md:69,123,195`、`docs/PROJECT_PLAN.md:322` | grep + 逐句核对 | 门槛口径三份一致；评分视图/HR 展示视图分开；但脱敏文本与证据回验原文的 canonical text 未定义（P1-2） | **变更请求** |
| 8 | 蓝军复核阈值 1.5（10 分制）=15/100 或任一维≥2，复评 ≤1；证据修复 ≤1 | `README.md:92,118,323`、`docs/MODULE_DESIGN.md:206`、`docs/adr-001-langgraph.md:52,59` | 数值与上限对比 | 数值/上限一致；但复评自环边在 README 图缺失、节点计数与 HTML/ADR 不一致（P1-8） | **变更请求**（P1-8） |
| 9 | E 方案人设只改怎么说、不改怎么判；判断类节点不读人设 | `README.md:93,170,258`、`docs/MODULE_DESIGN.md:268,272-276,284`、`docs/langgraph-architecture.html:542,550,558,566,606`、`docs/adr-001-langgraph.md:98` | 交叉比对角色卡/方法论文档/节点作用域 | 角色卡与 methodology 写“追问策略/难度倾向/追问强度高/低–中/中”，与判断节点不读人设冲突；二选一未拍板 | **变更请求**（P1-1） |
| 10 | 两场景端到端闭环 + 异常路径 + HR 门 + 恢复（系统完整性） | `README.md:453-457`、`docs/PROJECT_PLAN.md:539-552`、`docs/MODULE_DESIGN.md` Mod-02/04/05/10 | 文档覆盖核对 | 设计覆盖较全；仓库 0 代码、0 测试，无法运行验证任何 E2E/异常/恢复 | **未验收** |
| 11 | 配置三级缓存（L1/L2/L3）设计正确且不过度 | `docs/config-cache-architecture.html:241,378,388,570,624,708,711`、`docs/MODULE_DESIGN.md:310`、`README.md:259,269` | 文档通读 + 成本核对 | 设计自洽（快照/失效/降级/安全边界）；自述 0.75 人天+12 单测+L2 30 天失效风险；对 3 天 MVP 过设计 | **变更请求**（P1-6） |
| 12 | 运行开始冻结 ConfigSnapshot（版本集合+bundle_hash），业务真源/密钥/PII 不进缓存 | `docs/config-cache-architecture.html:279,432,524,718`、`docs/MODULE_DESIGN.md:310`、`docs/adr-001-langgraph.md:106-110` | 文档核对 | 设计口径清楚且跨文档一致；未实现未测试 | **未验收** |
| 13 | 存储选型：SQLite 真源 + MinIO + Milvus；RAG 边界；Chroma 回退 | `README.md:266-274,467`、`docs/PROJECT_PLAN.md:407-417`、`docs/langgraph-architecture.html` 总体架构 | 文档核对 + 环境核查 | 分层与 RAG 边界合理；Docker 未启动、M0 Spike 未做、无 Key/模型路径；回退仍依赖本地 embedding 模型；无运行证据 | **未验收**（风险 P1-7） |
| 14 | 面试鸭 A 方案：只读参考、默认关闭、不搬题不取题解 | `README.md:492`、`docs/langgraph-architecture.html:607`、`docs/MODULE_DESIGN.md` Mod-05 | 文档核对 | 一致且边界清晰 | **通过** |
| 15 | 评分权重合计 100、论文维默认 5 可配 10–15/0–3 且配置校验强制 | `README.md:281-291`、`docs/MODULE_DESIGN.md:171-186`、`docs/PROJECT_PLAN.md:323` | 手工求和 + 交叉核对 | 18+12+14+12+9+8+8+5+3+3+8=100；三文档权重表一致；无代码验证配置校验（运行态未验收） | **通过** |
| 16 | 数据模型契约（SQLite 业务表） | `README.md:214`、`docs/MODULE_DESIGN.md:136`、`docs/PROJECT_PLAN.md:463-478,484` | grep 表名 + 对照 | README/MODULE 新增表（documents/evidence_spans/hr_decisions/config_items/config_snapshots/outbox 等）未出现在 PROJECT_PLAN §7；旧表 match_results/applications 残留；MODULE:484 声称 §7 已同步与事实不符 | **变更请求**（P1-3） |
| 17 | 金标数据集规模统一 | `README.md:335,437,470,477`、`docs/MODULE_DESIGN.md:333`、`docs/PROJECT_PLAN.md:381-382,504` | grep 金标/简历数量 | 多数写 3 JD×10–15；PROJECT_PLAN:381-382 仍写 2 JD/6 简历 | **变更请求**（P1-3） |
| 18 | README 新架构图/说明/表与 5 份真源逐项一致 | 本报告 §5 表 | 逐项比对 + 图片打开 | 主体一致；hard_filter 分支、蓝军自环、节点计数、PROJECT_PLAN 旧口径等冲突见 §5 | **变更请求** |
| 19 | 5 个评估维度（AI 工程化/系统完整性/创新深度/代码文档/Demo） | `README.md:449-457`、任务书要求 | 文档覆盖核对 | 五维均有设计与证据列，且正确标注全部未验收；无实现、无 Demo/视频/截图实测（实现态未验收） | **通过** |
| 20 | Mock 零 Key 可跑通两张图（输入感知 + 证据回验可通过） | `README.md:85,326,494`、`docs/MODULE_DESIGN.md:197,304` | 文档推演 + 契约核对 | 设计承诺 Mock 全链路；但未定义 Mock quote 如何来自任意输入原文，静态 fixture 必致 evidence_verify 失败；无代码无 tests | **变更请求**（P1-4），运行 **未验收** |
| 21 | LangGraph 用法的工程正确性（异步/重放/写竞争/双写） | `docs/adr-001-langgraph.md:21,42,65,75-76,116`、`README.md:190,255` | 专业审查 + 文档核对 | 同步 SqliteSaver 在 async SSE 的阻塞、interrupt 节点重放幂等、Checkpointer 与业务表同库竞争/双写顺序均未规定（P1-5） | **变更请求**（P1-5） |
| 22 | 评测与飞轮完备、验收可判定 | `README.md:335,455,470`、`docs/MODULE_DESIGN.md:319-336` | 文档核对 | 指标名称齐全，但抽取准确率/排序/一致率等缺目标数值与判定规则；飞轮缺乏真实反馈数据验证；无 EVAL_REPORT | **变更请求**（P1-9），运行 **未验收** |
| 23 | 3 天 M0–M5 计划可实施（全量） | `docs/PROJECT_PLAN.md:498-509`、`README.md:477-482` | 现状核查 + 工作量评估 | 评审时 0 代码/0 依赖/0 fixtures/0 Spike；范围含两图+8 页前端+RAG 栈+飞书+评测+视频；无缓冲；按文档全量不可行 | **未通过**（P0-3） |
| 24 | Q1–Q5 待拍板项有默认值/风险说明 | `README.md:484-492`、`docs/MODULE_DESIGN.md:472-476`、`docs/langgraph-architecture.html:609`、`docs/PROJECT_PLAN.md:558-560` | 表逐项比对 | README Q 表含默认值+风险/理由（通过）；MODULE §8 默认值/需要你；HTML 仍标 Q1/Q3/Q4 待拍板，状态口径略不同（P2-3）；未被用户最终确认 | **通过** |
| 25 | 文档资产/链接健康 | `docs/assets/qa/readme-architecture-v5.png`、`docs/assets/qa/readme-mermaid-1.png`、`readme-mermaid-2.png`、README 本地链接 | `ls` + 打开图片 + 链接检查（上轮 0 缺失） | 3 张 PNG 均存在且非空；architecture-v5 图可读；本地链接检查 0 缺失 | **通过** |
| 26 | 安全与隐私（脱敏/注入/密钥/本地演示边界） | `README.md:303-304,461-470`、`docs/MODULE_DESIGN.md` Mod-02/04/10、`docs/config-cache-architecture.html` §4.1 | 文档核对 | 脱敏/注入/密钥不进缓存/本地演示无生产 auth 均写明（设计通过）；上传校验、非法 resume 输入、LLM 输入边界测试未定义（P2）；无运行验证 | **未验收** |
| 27 | 未开工/未验收声明诚实性 | `README.md:28,32-33,449`、`docs/langgraph-architecture.html:596,614`、`docs/config-cache-architecture.html` 页首 | 文档核对 | 反复声明代码未开工/所有运行项未验收，未发现冒充已实现 | **通过** |

---

## 7. 问题清单（P0 / P1 / P2，逐条：证据 / 影响 / 修法 / 验收断言）

### P0（阻塞/必须修）

#### P0-1 Scene1Graph 的 hard_filter 缺失拒绝与转人工出边，与“本科以下唯一自动淘汰、不进入 LLM 评分”冲突

- **证据**：
  - `README.md:112`：`hard_filter` 节点文字“本科以下 → rejected_hard_gate（唯一自动淘汰）；缺学历 → 转人工，不自动淘汰”。
  - `README.md:113`：`C --> D` 无条件固定箭头，直接进入 `match_draft`；全图无 `rejected_hard_gate` / `needs_manual_education` 节点或出边（`README.md:110-134`）。
  - `docs/adr-001-langgraph.md:48`：`hard_filter` 出边“固定 → `match_draft`”。
  - `docs/MODULE_DESIGN.md:192,194,210`：本科以下 `rejected_hard_gate` 直接淘汰、不进入 LLM 评分；缺学历 `needs_manual_education` 不自动淘汰转人工核实。
  - `docs/langgraph-architecture.html:262-264`：节点文字写硬门槛但同样未画拒绝/转人工分支。
- **影响**：若按 ADR/图实现，本科以下候选人与缺学历候选人都会进入 11 维 LLM 评分，直接违反方案 B 的核心红线与“不自动淘汰（除学历硬门槛）”约束；产生不该有的 LLM 成本与评分报告，HR 决策数据也会被污染；验收用例“本科以下 rejected_hard_gate”必然挂。
- **具体解决方案**：
  1. `hard_filter` 出边改为条件边（按 `degree_level`）：
     - `bachelor/master/doctorate` → `match_draft`（加分逻辑不变：硕士 +2、博士 +5，代码先算但不进 LLM 评分）；
     - `associate/high_school`（本科以下）→ 新增 `rejected_hard_gate` 节点/出边 → `persist_and_notify`（状态 `rejected_hard_gate`，通知并 END；不调用 `match_draft`）；
     - `unknown/missing` → `needs_manual_education` 节点或挂起（写 `hr_decisions`/待人工记录），状态保持不推进/待 HR 人工核实，不进入 `match_draft`；明确后续如何 resume/改判（与 HR 门语义统一）。
  2. 同步修改 `README.md:110-134` Mermaid、`docs/adr-001-langgraph.md:48` 节点表、`docs/langgraph-architecture.html` Scene1 SVG/文字、`docs/MODULE_DESIGN.md:190-195`；`README.md:256` 的文字主链也需补 `rejected_hard_gate`/`needs_manual_education` 分支说明（否则文字主链也不完整）。
  3. 明确 `rejected_hard_gate` 是否仍可被 HR 改判（`docs/MODULE_DESIGN.md:69` 写“HR 可改判留审计”）：若可改判，需定义入口（HR 改判→新运行/版本）和审计；若 MVP 不改判，则写明“仅 HR 留痕查看，不支持改判”，避免验收口径不清。
- **验收断言**：单测/集成测试断言：本科以下（associate/high_school）输入时 `match_draft` LLM 调用次数 = 0、`rejected_hard_gate` 记录落库、流程 END；`degree_level=unknown/missing` 时 `match_draft` 调用 = 0、`needs_manual_education` 状态落库且不自动淘汰；`bachelor` 正常进入 `match_draft`；`master/doctorate` 加分 +2/+5 正确且不进 11 维；四类学位级别各一条用例。

#### P0-2 HR 门“待定/驳回”的 LangGraph interrupt 语义与 thread/版本模型未定义

- **证据**：
  - `README.md:131`：`H -->|驳回：回上游重跑（新运行）| D`；`README.md:132`：`H -->|待定：保持挂起，不推进| HOLD["hr_gate 挂起中 仅 HR 后续 resume 可继续"]`；`README.md:133-134`：淘汰/ unqualified 留痕 END。
  - `docs/langgraph-architecture.html:363`：`interrupt()` 后等 `Command(resume={decision, reason})`；待定→挂起不推进；驳回→回 `match_draft` 重跑（新运行）；`docs/adr-001-langgraph.md:53,61` 同义。
  - `docs/adr-001-langgraph.md:42`：`thread_id = screen:{application_id}`；`docs/adr-001-langgraph.md:21`：使用 `SqliteSaver`。
  - 文档没有：待定后再次 `interrupt()` 的节点/回路；驳回后是否新 thread、state 如何清理、版本号/审计字段（`run_version`/`parent_run_id`）如何落库；invalid resume（非法 decision/空 reason）如何处理。
- **影响**：M1 实现时“待定”可能直接结束图或继续推进，违背“待定不得推进”；驳回在同一 thread 回到 `match_draft` 会复用旧 state/旧 `match_report`/旧证据，产生版本覆盖或无限循环；HR 审计不完整。这是核心人工门要求，属于阻塞级不可实施点。
- **具体解决方案**：
  1. 在 `hr_gate` 节点内实现循环：`while True: resume = interrupt(payload); validate(decision, reason); if decision == "待定": 写 hr_decisions(decision=待定, reason) 后 continue 再次 interrupt（挂起）；else: break`。或拆出确定性 `hr_hold` 节点（同样内部 interrupt）让待定回边到该节点。必须保证 resume 后节点重放时 `hr_decisions` 写入幂等（按 `run_id + decision_version` 唯一键或先查后写）。
  2. 驳回：推荐新 thread `screen:{application_id}:v{run_version}`，递增 `run_version` 并写 `parent_run_id`；写 `hr_decisions` 后从 `match_draft` 新建运行（旧报告保留只读、不覆盖）；若不换 thread，则必须显式定义 `Scene1State` reset 字段、清理 `match_report/evidence/blue_team` 中间状态、版本递增。二选一写进 ADR 与 HTML。
  3. 对 `Command(resume=...)` 的 payload 做 Pydantic 校验（decision ∈ 四枚举、reason 非空）；非法 payload 不得放行：记录拒绝原因并再次 `interrupt()` 等待合法输入（或抛确定性错误并保持挂起），禁止默认成“通过/淘汰”。
  4. 补测试：待定 resume 后 `question_gen` 未被调用、图仍处于挂起态、二次 resume 仍可继续；驳回后 `run_version` 递增、旧报告未被覆盖、新运行从 `match_draft` 开始、`hr_decisions` 有审计且无重复写入；淘汰留痕 END；空 reason/非法 decision 被拒并保持挂起/可恢复。
- **验收断言**：`tests/test_hr_gate.py` 覆盖 4 选项 ×（合法/非法 resume）×（待定→再 resume→通过；驳回→v2→通过）；断言 `question_gen` 调用计数为 0（待定/驳回/淘汰）、`hr_decisions` 行数按预期、`run_version` 单调递增、旧版本报告只读。

#### P0-3 3 天全量 M0–M5 范围与当前 0 代码现状严重不匹配，必须由 Lead 拍板裁剪

- **证据**：
  - 现状：评审时仓库仅 `README.md`、`docs/`、`.gitignore`、`.venv`；无 `pyproject.toml`/`uv.lock`/`app/`/`tests/`/`Makefile`/`docker-compose.yml`（`ls -la`/`find` 实测）；`git status` 报非 git 仓库。
  - 计划：`docs/PROJECT_PLAN.md:498-509` 将 M0（计划+仓库初始化+3 JD×10–15 金标+数据模型/图状态/配置规范+langgraph 依赖+Milvus/MinIO Spike+配置表/RuntimeConfigCache/config-sync 骨架）安排在 12-19 上午，而其时评审已是 12-19 下午晚些；M1 12-19 下午~晚、M2 12-20 上午、M3 12-20 下午~晚 8 页前端、M4 12-21 上午评测+飞轮+飞书 2h 时间盒、M5 12-21 下午~晚 README/视频/冒烟/Docker（`README.md:477-482` 同样）。
  - 成本自述：配置缓存约 0.75 人天（`docs/config-cache-architecture.html:711`）；RAG 依赖 Milvus+BGE-M3+Reranker-Large（`README.md:270`）；飞书真实凭据/LLM Key 未提供（`README.md:494`）。
- **影响**：不裁剪则关键路径必断：任何一项 Spike/Key/模型下载/前端页数都会挤压后续里程碑，最终交付风险是“两图跑不通、前端半成品、视频/文档缺失”全盘失败；而且评审/用户对进度的预期会失真。
- **具体解决方案**（由 Lead 拍板并回写 README/PROJECT_PLAN）：
  - 接受 §4.5 最小路线：M0 压缩到“仓库+依赖+数据契约+最小 L1/L3 ConfigStore/ConfigSnapshot+空图/SqliteSaver 验证+输入感知 Mock 契约+最小 fixtures”；不做 Redis L2、不做 Milvus spike 或 30–60 min 时间盒；M3 砍为 4 核心页面；飞书降可选/桩；飞轮校准注入后置；金标规模与文档统一（见 P1-3）；14:00 后只修 P0。
  - 或显式调整交付范围/时间（例如把真实 Milvus/飞书/8 页前端/视频列为“未完成/未验收”并写进最终交付说明），禁止默认按全量承诺而不裁剪。
- **验收断言**：Lead 在 README/PROJECT_PLAN 回写“最终 MVP 范围清单 + 明确砍项 + 时间盒”并留痕；评审复核时每项砍项在 README 中都有对应“未验收/未完成”标注；M0 完成判据改为“最小骨架可运行 + Mock 两图 smoke 可跑”而非 12 项全绿。

### P1（重要）

#### P1-1 E 方案人设作用域自相矛盾（“追问策略/强度” vs “判断类节点不读人设”）

- **证据**：`docs/MODULE_DESIGN.md:268`（methodology.md=追问策略、难度倾向、行为约束）；`docs/MODULE_DESIGN.md:272-276`（角色表“追问倾向 偏高/较柔/中等”）；`docs/langgraph-architecture.html:550,558,566`（追问强度 高/低–中/中）；对比 `docs/MODULE_DESIGN.md:284`、`README.md:93,170,258`、`docs/adr-001-langgraph.md:98`、`docs/langgraph-architecture.html:542,606`（只有 compose_reply 读人设；plan_turn 等不读）。
- **影响**：实现团队无法判断 plan_turn 是否可读 methodology；两种实现都会打脸一条验收断言；演示“严厉总监多追问 vs 亲切 HR 少追问”与“评分口径一致”的隔离证明无法同时自洽。
- **解决方案**：按 §2.2 二选一（推荐 A：人设只改表达，删除“追问策略/难度倾向/追问强度高低”承诺，methodology 改表达约束；plan_turn 动作仅由规则/缺口决定）。若选 B，拆分“策略参数”白名单并改口径与测试。
- **验收断言**：选项 A：3 角色同题单同答案序列，`plan_turn` 动作序列逐轮相同，`compose_reply` 文本不同且 `prompt_hash` 不同；判断类节点的渲染 prompt 不含任何 persona 文本（字符串断言）。选项 B：3 角色 rubric 分/证据回验/预算一致，仅策略白名单参数变化且被 schema 校验。

#### P1-2 脱敏视图与证据回验的“同一原文”未定义（quote/char_start/char_end 可能失配）

- **证据**：`docs/MODULE_DESIGN.md:117`（`source_span={doc_id,field,quote,char_start,char_end,sha256}`，quote 必须在解析原文中可回验）；`docs/MODULE_DESIGN.md:123`（姓名/电话/照片/性别/年龄不进评分视图；评分用脱敏视图）；`docs/MODULE_DESIGN.md:190`（前置：简历脱敏视图）；`docs/MODULE_DESIGN.md:197`（quote 规范化后在解析原文子串匹配）。
- **影响**：若脱敏发生在“解析原文”上（删/替换姓名电话），LLM 引用的 quote 与 char offset 对应脱敏文本，而 evidence_verify 在原文/脱敏文本之间切换会造成系统性 `ungrounded` 误杀，或反向导致展示高亮错位；`sha256` 绑定哪一版文本也未定义。
- **解决方案**：明确两层文本：`parsed_text`（解析原文，作为证据回验、offset、sha256 的唯一 canonical text）+ `llm_redacted_text`（仅用于送 LLM 评分输入；脱敏替换等长占位或记录映射）。LLM 返回 quote 后，回验在 `parsed_text` 上做子串匹配（或若 quote 来自脱敏文本，需定义映射回原文的规则）；高亮展示用原文定位。若脱敏采用“等长替换/掩码”以保持 offset 对齐，也需写入设计。补测试：含姓名/电话的简历在脱敏后，LLM 引用含/不含敏感词的 quote 都能正确回验，敏感值不出现在评分输入与日志。
- **验收断言**：单测：同一份含 PII 的简历，评分 prompt 中不含姓名/电话/性别/年龄；evidence_verify 对原文子串 100% 命中并按维度降级正确；`char_start/char_end` 在原文中切片与 quote 一致；`sha256(parsed_text)` 可复算。

#### P1-3 文档口径未同步（数据模型 / 金标规模 / 旧流程名 / Skill 计数 / 文件名），MODULE:484 的“已同步”声明失实

- **证据**：`docs/PROJECT_PLAN.md:463-478` 与 `README.md:214`、`docs/MODULE_DESIGN.md:136` 表集合不一致；`docs/PROJECT_PLAN.md:381-382`（2 JD/6 简历）vs `docs/PROJECT_PLAN.md:504`、`docs/MODULE_DESIGN.md:333`、`README.md:335,437,470,477`（3 JD×10–15）；`docs/PROJECT_PLAN.md:432`（场景二 5 个）vs `README.md:196`/`docs/MODULE_DESIGN.md:300`（4 个）；`docs/PROJECT_PLAN.md:445`（match.yaml/question.yaml/report.yaml）vs `README.md:430`/`docs/MODULE_DESIGN.md:309`（match_11d.yaml/question.yaml/interview.yaml）；`docs/PROJECT_PLAN.md:419`（Element Plus 或 Tailwind）vs 未定；`README.md:478`/`docs/PROJECT_PLAN.md:505` 旧流水线名；`docs/MODULE_DESIGN.md:484` 宣称“§5.1–§5.8、§7、§11、§12 已按本方案同步”。
- **影响**：M0 若按 PROJECT_PLAN §7 建表，会漏 `documents/evidence_spans/hr_decisions/config_items/config_snapshots/outbox/question_stats` 等表；金标规模 2×6 与 3×10–15 决定 M0 fixtures 工作量与评测口径；旧流程名会误导开发者写错图节点/脚本。
- **解决方案**：以 README + MODULE_DESIGN + HTML v5 + ADR 为准，统一修正 PROJECT_PLAN：
  1. §7 数据模型改为与 MODULE:136/README:214 一致的表集合（建议直接列 README:214 的 12 表 + `documents/config_items/config_snapshots/outbox/question_stats` 并说明 Checkpointer 独立表）；
  2. L381-382 金标改为与 L504 一致的“3 JD × 10–15 份简历”（或统一改成 MVP 最小规模，三处同改）；
  3. L432 改为“场景一 4 个 + 场景二 4 个（+ kb-search 共享检索）”；L445 文件名统一；L419 拍板组件库；L505/README:478 旧流程名改为新图节点名；§5.5 补 `evaluate_answer/aggregate_dimensions/final_report` 与 `should_end` 口径；
  4. 删除或修正 MODULE:484 的“已同步”表述为“§5.1–§5.8、§7… 部分同步，数据模型以 MODULE/README 为准”，或真正同步后保留。
- **验收断言**：grep 断言仓库不再出现“2 份 JD / 6 份简历”矛盾（仅允许不冲突的历史注记）、“场景二 5 个”、“match.yaml”（除非作为别名说明）、旧流程名；三份文档表集合一致；MODULE:484 声明与事实一致。

#### P1-4 MockProvider 缺少“输入感知 + 证据可回验”契约，威胁“无 Key 全链路可跑两张图”

- **证据**：`README.md:85,326,494`、`docs/MODULE_DESIGN.md:304`（Mock 零 Key 全流程可跑）；`docs/MODULE_DESIGN.md:197,210`（quote 必须在解析原文子串回验，未命中触发修复/降级，核心维 `insufficient_evidence`）；`docs/adr-001-langgraph.md:124`（无 Key Mock 仍能跑通两张图为验收）。
- **影响**：静态 Mock fixture 无法对任意上传简历产出可回验 quote，demo 一旦换简历即大面积降级/空报告；M4 的 Mock 评测与 M5 视频都依赖可复现的 Mock 全链路。
- **解决方案**：定义 MockProvider 为输入感知确定性函数（§4.4 细化）：quote 从解析原文按句/段截取；分数/缺口按确定性规则；题目由锁版题单字段+模板生成≥10 题并过 validator；场景二基于回答原文引用与锚点规则。补 `scripts/smoke_e2e.py` 或 pytest 在 golden 每份简历 + 一份全新 demo 简历上跑通两图 Mock 并断言证据回验通过/降级正确。README 明确 Mock 契约与覆盖范围，防止 Mock 与真实 provider 行为差距被低估。
- **验收断言**：Mock 模式 `python scripts/smoke_e2e.py`（或等价）退出码 0，产出 1 JD × 3 简历的 match report + ≥10 题 + 场景二 ≥6 轮 + 终评报告；所有 quote 回验通过率 100% 或按规则正确降级；日志/报告显式 `mode=mock`。

#### P1-5 LangGraph 工程落地风险：同步 SqliteSaver 阻塞 async SSE、interrupt 节点重放、Checkpointer 与业务表一致性

- **证据**：`docs/adr-001-langgraph.md:21`（`langgraph-checkpoint-sqlite` + `SqliteSaver`，FastAPI SSE 经 `astream_events`）；`README.md:190,255`（Checkpointer 只存图恢复状态，业务真源 SQLite）；`docs/adr-001-langgraph.md:53,65`（interrupt/Command(resume)）；`docs/adr-001-langgraph.md:75-76`（update_state 写库）；`docs/adr-001-langgraph.md:116`（节点内写业务表、Checkpointer 只保存图恢复状态）。
- **影响**：同步 `SqliteSaver` 在 async SSE 流中阻塞事件循环导致并发 Demo 卡顿；interrupt 节点 resume 从头重放可能重复写库/重复扣费/重复发通知；业务表与 Checkpointer 双写之间崩溃恢复可能状态错位。
- **解决方案**：使用 `AsyncSqliteSaver` 或对同步 checkpoint 调用做 `asyncio.to_thread`；Checkpointer 使用独立 db 文件或开启 WAL+busy_timeout；所有 interrupt 节点保证“interrupt 前零外部副作用，resume 后按幂等键写入一次；业务真源落库先于 checkpoint/可重入幂等”；补崩溃恢复/重放单测（模拟 resume 二次进入节点不重复写 `step_runs`/`hr_decisions`）。
- **验收断言**：异步 FastAPI 端点中 SSE + interrupt/resume 测试通过；并发 2 个 thread 同时写 checkpoint/业务表不报 `database is locked`（或用独立 checkpointer db）；resume 两次/节点重放不产生重复业务记录（唯一键断言）。

#### P1-6 配置三级缓存对 3 天 MVP 过设计，挤占关键路径

- **证据**：`docs/config-cache-architecture.html:711`（约 0.75 人天）、`648-661`（12 项单测清单）、`378`（L2 30 天+jitter）、`624,708`（L2 失效失败旧值滞留 30 天）、`docs/PROJECT_PLAN.md:417,504,506`（M0 就做三层/L1/L2/L3 测试；M2 接 bundle）。
- **影响**：0 代码 + 3 天里，0.75 人天 + 12 测试会吃掉近 1/4 的编码时间，换来单进程本地 Demo 几乎无体感的跨 worker 共享；L2 故障路径（Redis 可选/删除失败/超时熔断）还会引入额外失败面。
- **解决方案**：M0 只做 L3 `config_items/config_snapshots` + `RuntimeConfigCache` L1+ConfigSnapshot 冻结 + `config-sync` 最小写路径（先库后清 L1）；L2 Redis/负缓存/singleflight/指标/全量 12 单测记为 P2 可选（有 Redis 时启用），并在 README/计划把“L1+L3 已验收、L2 未验收/可选”写清。
- **验收断言**：M0 测试断言：配置读经同 Facade；改配置后 `config-sync` 清 L1 且下一次运行新版本生效；运行中冻结快照不变；`bundle_hash` 随依赖变化；无 `REDIS_URL` 时显式日志 `l2=disabled` 且全流程可跑；不强制 Redis L2 测试进 M0 门。

#### P1-7 Milvus + MinIO + BGE-M3 + Reranker-Large 本地推理栈在 3 天内高风险，降级路线未落到可执行

- **证据**：`README.md:270-271`（Milvus 2.x/BGE-M3/BGE-Reranker-Large/回退 Chroma）；`docs/PROJECT_PLAN.md:413-417,504`（M0 Milvus+MinIO Spike）；`docs/MODULE_DESIGN.md` Mod-03（断崖 TopK/Chroma 回退适配器）；`README.md:494`（Docker Spike 执行许可/Key 待提供）；当前环境无 Docker 启动确认（`README.md:477` 未开始）。
- **影响**：Milvus 四件套启动、模型下载、索引构建、rerank 调试会吞掉 M0/M1 关键路径；Chroma 回退仍依赖本地 embedding/reranker；若临近演示出错，出题主链一并失败。
- **解决方案**：M0 先落地“本地种子题库 + SQLite FTS/关键词或 hash embedding 确定性检索”默认适配器，保证题单/validator/评测可跑；Milvus+MinIO+BGE-M3 列为可选 profile，30–60 分钟时间盒 Spike，通过后再在 M2/M3 接入并提供降级开关；MinIO 允许本地 `data/uploads/` 适配器；README/EVAL_REPORT 明确检索降级不等价。
- **验收断言**：无 Docker/无模型文件时 `smoke_e2e` 仍能产出≥10 题（Mock/种子题库路径）；Milvus 不可用自动落回本地适配器且日志可见；如启用 Milvus，Spike 验收记录 5 条 chunk hybrid_search+过滤 实际输出（否则标未验收/降级）。

#### P1-8 图契约不一致：蓝军复评自环边、InterviewGraph 的 should_end 节点/计数、回退边数量

- **证据**：`docs/adr-001-langgraph.md:52`（blue_team_reflect 条件自环）、`docs/adr-001-langgraph.md:67-76`（Interview 节点表 11 行，无独立 should_end 节点；`evaluate_answer` 出边条件 should_end→aggregate_dimensions）、`README.md:105,118-119,256`、`docs/langgraph-architecture.html:235,453`（独立 should_end 节点；3 条有上限回退边）。
- **影响**：M1/M2 实现时“复评是第 2 次调用节点还是自环边”决定 step_runs 计数、循环上限测试与图状态字段；should_end 是节点还是边决定“13 节点”验收断言与 trace 粒度。
- **解决方案**：冻结一份图契约（建议新增或直接改 ADR §3.1/§3.2 表格）：
  - 场景一：明确 blue_team_reflect 复评≤1 是自环边还是节点内二次调用；若算边，README Mermaid/HTML 同步画出自环并在节点表注明；统一“12 主节点 + 2 辅助”还是“12 固定顺序 + 3 回退边”的表述；列全节点名+出边+条件函数名+循环计数字段。
  - 场景二：二选一——独立 `should_end` 节点（同步 ADR 节点表为 12 行）或把它作为 `evaluate_answer` 的条件边（同步 README/HTML 去掉该节点并改节点计数）；所有文档用同一份节点清单与计数。
- **验收断言**：文档核对脚本/人工断言：README Mermaid 节点集合 == ADR 表节点集合 == HTML SVG 文本节点集合；复评/补题/证据修复循环上限在状态机测试中各触发一次上限后停止；step_runs 节点数与契约一致。

#### P1-9 评测与验收缺量化门槛，`make eval` 易形式通过；飞轮无真实数据验证

- **证据**：`docs/MODULE_DESIGN.md:334` 只列指标名（“抽取关键字段准确率”“排序强>中>弱正确”“飞轮一致率与 prompt 版本对比”），无目标阈值/样本口径；`README.md:335` 列输出项无数值；`docs/PROJECT_PLAN.md:384-386` 同；`docs/MODULE_DESIGN.md:327-331` 飞轮需真实 `decision_feedback`，3 天内数据不足；`docs/MODULE_DESIGN.md:333` 金标仅 3 JD×10–15 手写/合成样本。
- **影响**：验收时无法判定“通过/失败”，容易把“脚本跑完打印了数字”当通过；飞轮“一致率/采纳率”在小样本上无统计意义，却可能被写成效果声明。
- **解决方案**：M0 冻结硬门槛（schema 合法率 100%；证据回验通过/降级 100% 正确；golden 上强>中>弱排序全对；must-have 覆盖 100%；循环上限/validator 非法输入拒绝用例 100% 通过；注入简历 0 加分且标记；未知角色 100% 拒绝；判断类 prompt 0 人设字段）；软指标（一致率/采纳率/题质量分布）仅报告数字、样本量并标“小样本 Demo，不形成效果结论”。`make eval` 报告必须按维度列通过/未通过/未验收，无 Key 时标 `mode=mock`。
- **验收断言**：`make eval` 输出含“门槛判定表”；任一硬门槛失败返回非零退出码；`docs/EVAL_REPORT.md` 包含日期、模型/prompt 版本、config_snapshot、硬门槛逐项结果与未验收项；报告中不出现无样本量支撑的效果断言。

### P2（改进 / 非阻塞）

1. **P2-1 「1 Agent Runtime」需要定义**：`README.md:7` 与 `README.md:255-258` 两张 StateGraph+场景一确定性流水线并举，容易被评委理解为“多 Agent 编排不足”或“到底几个 Agent”。建议加一句定义：统一 Agent Runtime = LangGraph 编排层 + Skill 执行 + Provider；场景二是唯一有界自主回合 Agent，场景一是确定性工作流；或改称“一套编排运行时（两张 StateGraph）”。
2. **P2-2 旧名残留**：`PROJECT_PLAN.md:216,218,362` 用 `update_memory`（新口径 `update_state`）；`README.md:478`、`docs/PROJECT_PLAN.md:505` 用 `resume_ingest → match_score → question_gen` 旧流水线名；`docs/PROJECT_PLAN.md:566-569` 仍写“DSL 规范”和旧团队角色；`docs/config-cache-architecture.html:241` 仍把“工作流”列为缓存配置（图结构已改代码不进缓存）；`docs/PROJECT_PLAN.md:445` rubrics 文件名不一致；`docs/PROJECT_PLAN.md:419` 组件库未定。逐项清理或在“已废弃/历史”标注。
3. **P2-3 Q1–Q5 状态口径**：`README.md:32,484` 说“已定稿/默认建议待最终确认”；`docs/langgraph-architecture.html:609` 把 Q1/Q3/Q4 标为“待拍板”；`docs/MODULE_DESIGN.md:472-476` 给默认值。建议统一成“方案默认值已写入，Q1–Q5 待用户最终确认（未拍板）”，HTML 表同步。
4. **P2-4 蓝军阈值措辞**：`docs/adr-001-langgraph.md:52,61` 写“初评与复评均分差 >1.5”而实际是初评/蓝军复核分差（复评尚未发生）；建议改为“初评分与蓝军复核分差 >1.5 触发一次复评”，保持数值不变（README:92,118、MODULE:206 为“均分差”表述）。
5. **P2-5 安全边界补强**：文件上传校验（≤10MB、MIME/magic、路径穿越、PDF 炸弹/宏）；LLM 输入边界不可信标识；`resume` payload 超长/注入测试；本地 Demo 默认 127.0.0.1 且 README 标注无鉴权（`README.md:461-470` 已有本地演示说明，建议补上传校验与边界测试用例）。
6. **P2-6 前端组件库未定**：`docs/PROJECT_PLAN.md:419`“Element Plus（或 Tailwind）”需拍板；Vue3+TS+Vite 下建议直接选定 Element Plus（与 `docs/PROJECT_PLAN.md:534` 一致）或明确 Tailwind 只作样式工具；避免 M3 临时选型。
7. **P2-7 成本/预算模型与观测**：`step_runs` 有 `latency/tokens/cost` 字段，但 cost 计算（本地模型/外部模型/缓存命中）与预算上限（单场 max_tokens、超时）未在 README 技术栈表写清；至少写“单节点 timeout + LLM 调用超时/重试次数上限 + 单场 token/轮次预算”。
8. **P2-8 资产/链接健康**：本轮 grep 未发现本地链接缺失（上轮 0 缺失），但建议把链接检查加入 M5/CI；README:525 引用的 `readme-mermaid-1/2.png` 存在，若后续改名需同步。

---

## 8. 需要 Lead 拍板的事项（按先后）

| # | 事项 | 建议默认 | 影响 |
| --- | --- | --- | --- |
| D1 | P0-1 hard_filter 分支修法：本科以下 `rejected_hard_gate` 留痕 END；缺学历 `needs_manual_education` 挂起/转人工（是否支持 HR 改判） | 按提案用条件边 + 两出口；MVP 不缺学历改判（只留痕待人工），或统一走 HR 人工处理并记录；先修文档再写图 | 直接决定场景一正确性与 M1 图实现 |
| D2 | P1-1 人设作用域：A 只改表达 vs B 策略参数白名单 | 推荐 A（3 天 MVP；删除“追问强度高低/追问策略”承诺，只保留语气/表达/开场收尾） | 决定 E 方案实现与测试断言 |
| D3 | P0-2 HR 待定/驳回的 thread/版本模型：同 thread 清 state 递增版本 vs 新 thread `screen:{id}:v{n}` | 推荐新 thread + `run_version`/`parent_run_id` 审计；待定用节点内循环再 interrupt | 决定 M1 checkpoint/审计模型 |
| D4 | P0-3 范围裁剪：是否接受 §4.5 最小路线（砍 Redis L2、Milvus 可选、前端 4 页、飞书可选/桩、飞轮校准后置、金标统一规模） | 必须拍板并回写 README/PROJECT_PLAN；14:00 冻结功能 | 决定 3 天能否交付 |
| D5 | P1-3 数据模型与金标规模以哪份为准；MODULE:484 同步声明是否修正 | 以 MODULE_DESIGN:136 + README:214 表为准；金标统一为 3 JD×10–15（或 MVP 2×6，三处同改） | 决定 M0 schema/fixtures 工作量和验收 |
| D6 | P1-4 MockProvider 输入感知契约与 Mock 验收脚本 | 采用 §4.4 输入感知确定性 Mock；M0 落 smoke；无 Key 不阻塞 Demo | 决定离线 Demo 是否真能跑通 |
| D7 | P1-5 SqliteSaver 方案：AsyncSqliteSaver/线程池 + 独立 checkpointer DB | 推荐独立 db + AsyncSqliteSaver（或 to_thread）+ WAL/busy_timeout + interrupt 幂等约束 | 决定 FastAPI SSE 稳定性和并发 |
| D8 | P1-6 配置缓存 MVP 范围：M0 只做 L1+L3+ConfigSnapshot | 推荐；L2 Redis 列可选 P2（feature flag），12 项/负缓存后置 | 省约 0.75 人天关键路径 |
| D9 | P1-7 RAG 默认路径：本地种子题库/SQLite 默认 + Milvus 可选 profile，30–60 min 时间盒 | 推荐；Milvus/MinIO/BGE 大模型放演示后/可选；降级写进 README | 决定 M0/M1 不再被环境卡死 |
| D10 | 外部依赖与凭据：真实 LLM API Key、飞书参考/凭据、Docker/Milvus 执行许可、真实题库文件 | 12-19 20:00 前给未提供项清单；无 Key 默认 Mock 并显式标注；飞书不阻塞 | 决定 Demo 是真实模型还是 Mock、飞书是否可验收 |
| D11 | 前端组件库 & 4 核心页面范围 | 推荐 Element Plus + 4 核心视图（岗位/上传/排行、匹配报告、题单+面试间、终评报告） | 决定 M3 工期 |
| D12 | 原 `docs/PROJECT_PLAN.md` 是否直接修改以对齐 v5 | 建议允许 Lead/owner 修订（不影响用户既有 7 份 docs 的只读边界由 Lead 确认）；或在本报告外单独出 changelog | 决定一致性修复执行路径 |

---

## 9. 未验收清单与评审边界

**本轮未验收（无运行证据，严禁当作已完成）**

- 两图实际可运行/可恢复（Scene1Graph、InterviewGraph）；HR interrupt/Command(resume) 真实挂起/恢复；SqliteSaver/AsyncSqliteSaver 持久化；SSE 流式。
- Scene1 4 Skill + kb-search、场景二 4 Skill、确定性 validator/聚合/锁版、MockProvider/真实 Provider 全部代码与测试（仓库 0 行业务代码、无 tests）。
- 证据回验、修复、降级、脱敏与证据 offset 对齐；Prompt 注入防护；格式失败修复≤2；循环上限/预算。
- 配置三级缓存/ConfigSnapshot/config-sync/L1/L2/L3 行为与测试。
- Milvus+MinIO+BGE-M3+Reranker/Chroma 回退；面试鸭外部调用；飞书回调/卡片/幂等/回执。
- golden fixtures（3 JD×10–15）、`make eval`、EVAL_REPORT、飞轮反馈检索/校准/指标。
- Vue 3 页面、SSE 实时评估、浏览器实测、截图/录屏、2min 视频、洁净环境启动/Docker Compose。

**评审边界与声明**

- 本次为只读文档/架构评审，仅写 `docs/reviews/architecture-review-001.md`；未改 README、docs 方案文件、业务代码、测试/评分资产。
- 未进行联网检索（依据任务要求与现有 5 份真源 + README 交叉核对）；仓库调研页已删除，本轮不重新评估 15 个 GitHub 仓库的在线状态。
- P0/P1 的“验收断言”均为建议的落地测试口径，不是已执行结果；代码落地后须由 coder 交证据、本蓝军独立读代码/跑验收命令后再更新结论。
- 结论只在当前评审快照（2026-12-19，0 代码）成立；若 Lead 修完 P0/P1 并落代码，需按本报告 §7 验收断言逐条复核后再升结论。

---

## 10. 结论重述（一句话）

**方向选型成立，但当前方案不能直接按文档全量开工：先修 3 个 P0（hard_filter 分支、HR 待定/驳回的 LangGraph 语义、范围裁剪）与 8 个 P1（人设作用域、脱敏/证据原文、文档口径、Mock 契约、SqliteSaver 工程化、配置缓存过设计、RAG 栈、图契约/评测门槛），再按 §4.5 最小路线进入 3 天实施；修完后整体可评为“有条件通过”。**
