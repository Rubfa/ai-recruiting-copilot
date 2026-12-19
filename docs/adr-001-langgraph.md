# ADR-001：编排框架选用 LangGraph

- 状态：已采纳（2026-12-19；Lead 决策，任务书硬约束）
- 约束来源：任务书明确要求必须使用一个 Agent 开发框架（如 LangGraph 等）
- 影响范围：Mod-03 / Mod-04 / Mod-06 / Mod-07 / Mod-08 / Mod-11；`PROJECT_PLAN.md`、`MODULE_DESIGN.md`、`README.md`、`langgraph-architecture.html`、`config-cache-architecture.html`
- 未验收声明：本文是设计决策；代码未开始，所有运行验收项均为「未验收」

## 1. 背景

此前方案以「自研轻量 YAML 工作流引擎 + 自研 InterviewAgent Turn Loop」为编排层，理由是流程可控、代码可读、与 Python 技术栈轻耦合。但任务书明确要求使用 Agent 框架，因此编排层必须改为一个真实、主流的框架，同时保留本项目已经拍板的不变量：

- 场景一：确定性流程，LLM 只在受约束节点工作，不允许模型决定下一步；
- 场景二：锁定题单 + 白名单动作 + 追问/轮次预算 + 代码校验器兜底；
- 人格 E 方案：一个角色一份 Agent Profile，一场面试一个独立会话，人格只影响「怎么说」，不影响「怎么判」；
- 证据逐字回验、确定性聚合、配置三级缓存、SQLite 业务真源、Milvus + MinIO 检索链路全部保留。

## 2. 决策

**选用 LangGraph（Python）作为唯一 Agent 编排框架。**

- 依赖：`langgraph` + `langgraph-checkpoint-sqlite`（`AsyncSqliteSaver`，需 `aiosqlite`），FastAPI SSE 通过 `astream_events` 透传。
- 两个 `StateGraph`：
  - 场景一：`Scene1Graph`（确定性图 + 条件回退边 + HR 审批 `interrupt`）；
  - 场景二：`InterviewGraph`（有界回合图，`interrupt` 等待候选人回答，Checkpointer 持久化恢复）。
- 角色 Profile：每个 persona（白名单 3 个）编译/缓存一份 `InterviewGraph` profile（共享节点实现，独立 persona bundle 与 thread 命名空间）；每场面试 `thread_id = interview:{interview_id}`。**这是 E 方案的框架落地形态，不是同一上下文里的多个 Agent。**

### 2.1 选型对比

| 候选框架 | 结论 | 原因 |
| --- | --- | --- |
| **LangGraph** | **选用** | Python 3.12 与现有栈一致；`StateGraph` 显式图/条件边/循环上限；`AsyncSqliteSaver` Checkpointer 与 SQLite 业务真源同栈；原生 `interrupt()` + `Command(resume=...)` 支持 HR 审批门与「等候选人回答」；`astream_events` 支持 SSE；可单 Agent 有界图，不必强上多 Agent 对话；求职类调研项目（zzzlip、HR-Workflow、BMN-zyb、NBTON）已验证该用法。 |
| Eino | 不选 | Go 技术栈，与 FastAPI/Python 3.12 不合；平台学习文档里的 Eino 架构只作借鉴。 |
| AutoGen / CrewAI / MetaGPT | 不选 | 面向多 Agent 对话/协作；本项目明确避免多 Agent 同场上下文污染（E 方案），且不确定性与 token 成本更高。 |
| OpenAI Agents SDK / Claude Agent SDK | 不选 | 厂商绑定风险；本项目 LLM Provider 采用 OpenAI 兼容多模型 + Mock，不能把编排绑定到单一模型厂商。 |
| Dify / Coze | 不选 | 低代码平台，源码与 Prompt/评测的透明度、可测性和求职作品的展示价值都不足；也不利于 3 天实现自有证据链与评测集。 |
| LangChain / LlamaIndex | 不作编排框架 | 定位是模型调用/RAG 工具链；RAG 由 Milvus + 自研检索适配器完成，不引入重型依赖。 |

## 3. 两个 LangGraph 图的落点

### 3.1 场景一：确定性 `Scene1Graph`

`thread_id = screen:{application_id}:v{run_version}`（初始 v1；驳回/重新评估递增 run_version，新 thread、`parent_run_id` 指向旧运行），`AsyncSqliteSaver` 保存每步状态，可中断、可恢复、可回放。

| 节点 | 类型 | 职责 | 出边 |
| --- | --- | --- | --- |
| `ingest_parse` | 代码 + Skill | 接入、sha256 幂等、MinIO 落原件、解析 Markdown/文本与 source_span | 固定 → `extract_profile` |
| `extract_profile` | LLM Skill | 简历结构化 `ResumeProfile`（带证据）；JD → `JobSpec` | 固定 → `hard_filter` |
| `hard_filter` | 代码 | 学历门槛按 `JobSpec.min_degree`（即 `JD.min_degree`，JD 最低学历）驱动：`degree_rank ≥ min_degree` 通过；低于 → `rejected_hard_gate`（唯一自动淘汰）；`unknown/missing` → `needs_manual_education`；脱敏/清洗 | 三路条件 → `match_draft` / `rejected_hard_gate` → `persist_and_notify` / `needs_manual_education` → `persist_and_notify` |
| `match_draft` | LLM Skill | 11 维 0–10 分 + 原文引用 + gap + confidence；不求和 | 固定 → `evidence_verify` |
| `evidence_verify` | 代码 | 引用逐字回验；未命中→条件边 `repair_evidence`（最多 1 次）→ 仍失败按维度类型降级（核心维 `insufficient_evidence` / 可选成果维 0 分） | 条件 → `repair_evidence` 或 `aggregate_score` |
| `aggregate_score` | 代码 | `base_100 = Σ(score_i × weight_i) / 10`；学历加分（硕士 +2 / 博士 +5）；总分 100 制与分级 | 固定 → `blue_team_reflect` |
| `blue_team_reflect` | LLM Skill（无人设） | 蓝军复核：初评与蓝军复核均分差 > 1.5（10 分制均分差，等价 100 分制 15 分）或任一维差 ≥ 2 → 复评 1 次；仍分歧 → HR 门（带分歧标记）；阈值在 `config/rubrics/match_11d.yaml` 可配 | 条件 → `blue_team_reflect`（复评，≤1 次）或 `hr_gate` |
| `hr_gate` | **interrupt**（唯一 1 道 HR 门，v0.1 默认） | HR 确认门：`interrupt()` 挂起，`Command(resume={"decision": "通过|待定|驳回|淘汰", "reason": ..., "rerun_from": "match_draft|extract_profile"})` 恢复；`reason` 必填非空；写 `hr_decisions` + `decision_feedback` 审计；待定在节点内 while 重入 `interrupt()` | 条件 → `question_gen`（通过）；新版本 thread `screen:{application_id}:v{run_version}`（驳回：`rerun_from` 默认 `match_draft` 只重跑评分 / 可选 `extract_profile` 重跑解析抽取，不重解析走重新上传）；`persist_and_notify`（淘汰留痕后 END）；待定保持挂起（`awaiting_hr`） |
| `question_gen` | LLM Skill + RAG | 按 must-have × 简历缺口检索题库/知识库参考；≥10 题、每题考察点/难度/锚点/引用；面试鸭 A 方案只作只读参考 | 固定 → `question_validate` |
| `question_validate` | 代码 | 覆盖率 100%、题量、难度分档、must_have 映射、重复度；未过 → 条件边 `question_supplement`（≤2 轮） | 条件 → `question_supplement`（未过且轮次 <2）、`lock_question_set`（通过）或 `persist_and_notify`（2 轮仍不过：status=unqualified，不发布、不交场景二） |
| `lock_question_set` | 代码 | 版本化锁版 QuestionSet（status=locked）并落库；生成场景二交接契约 | 固定 → `persist_and_notify` |
| `persist_and_notify` | 代码 | 写 `match_reports` / `question_sets` / `step_runs`；飞书卡片回执/通知 | → `END` |

固定顺序即主链；只有证据修复、蓝军复核、定向补题三条条件回退边有次数上限。LLM 节点不能选下一节点。

**HR 门语义（唯一 1 道 `interrupt`，v0.1 默认；Q2 可改判为 2 道）**：通过 → `question_gen`；待定 → 节点内循环 `interrupt()` 保持挂起（运行状态 `awaiting_hr`）、不得进入下游，HR 可继续 resume；驳回 → 写 `hr_decisions{decision=驳回, reason, rerun_from}`、递增 `run_version` 并在新 thread `screen:{application_id}:v{run_version}` 从 `rerun_from` 重跑（默认 `match_draft` 只重跑评分不重解析；HR 明示解析/抽取错误才选 `extract_profile`；材料问题走重新上传 = 新 `document_id` + 新版本）；淘汰 → `persist_and_notify` 留痕后 END；`reason` 必填非空并写 `hr_decisions`。**蓝军阈值**：初评与蓝军复核均分差 > 1.5（10 分制均分差，等价 100 分制 15 分）或任一维差 ≥ 2 → 复评 1 次；阈值在 `config/rubrics/match_11d.yaml` 可配，待黄金集校准。

**两种挂起模式的 HR 操作（冻结）**：
- `hr_gate 待定` = 图内循环 `interrupt()`，运行状态 `awaiting_hr`；报告页按钮「通过 / 驳回 / 淘汰 / 人工核实学历」→ `Command(resume=...)` 继续当前 thread。
- `needs_manual_education` / `rejected_hard_gate` = 不设 interrupt，落库 END 终态；详情页按钮「人工核实 / 改判学历」→ 写核实记录与理由 → 新 `run_version` 从 `hard_filter` 重跑；旧运行只读。
- `rejected_by_hr` / `unqualified` / `completed` 终态只读，继续只能「重新评估 / 新上传」。
- 并发保护：唯一约束 `(application_id, run_version)` + 乐观锁（`active_run_version` CAS）；并发驳回幂等返回已有新运行或 409，不撞版本号。

**LangGraph 工程保障（P1-5，冻结）**：全链路 async 统一——图用 `ainvoke` / `astream`，配 `AsyncSqliteSaver`（需 `aiosqlite` 依赖）；禁止同步 `SqliteSaver` 配 async 调用混用（会直接报错）；SSE / async 路由不得阻塞事件循环。Checkpointer 与业务表**分库为首选**（`data/checkpoints.sqlite`），且业务库自身也开 SQLite WAL + `busy_timeout`（双保险）。`interrupt()` 前不落业务副作用；恢复后写库按 `decision_id`（场景一）或 `(interview_id, turn_no)`（场景二）幂等。**重放的副作用不止写库**：通知类副作用（飞书回执/通知/邮件）走 `outbox` + 幂等键，节点重放不重复发送；LLM 调用按节点/轮次缓存或幂等键防重放重复扣费。验收测试必须真实模拟「kill 进程 → resume」，断言通知只发一次、LLM 调用次数不翻倍。

### 3.2 场景二：`InterviewGraph`（每个 profile 一份，thread 隔离）

`thread_id = interview:{interview_id}`；`AsyncSqliteSaver` 保存每轮状态；候选人每次输入通过 `Command(resume={"answer": text})` 恢复；SSE 把 `compose_reply` 的 token 流式发给前端。

| 节点 | 类型 | 职责 | 出边 |
| --- | --- | --- | --- |
| `init_interview` | 代码 | 装载锁版题单 + 匹配报告 + 脱敏简历；白名单选角；装配 persona bundle（deterministic，不调 LLM）；写 `interviews{persona_id, persona_version, prompt_hash, persona_locked=1}` + `ConfigSnapshot` | 固定 → `await_answer` |
| `await_answer` | **interrupt** | `interrupt()` 等待候选人回答；恢复时把回答、`turn_no`、时间戳写入本轮 | 固定 → `analyze_answer` |
| `analyze_answer` | LLM Skill（不读人设） | 抽要点/证据/空泛处/矛盾/待验证 claims | 固定 → `plan_turn` |
| `plan_turn` | LLM Skill（不读人设） | 只在白名单动作 `{ask_new, follow_up, probe_evidence, challenge_contradiction, transition_phase, end_interview}` 内输出 `TurnDecision` | 固定 → `validate_turn_plan` |
| `validate_turn_plan` | 代码（不读人设） | 校验题号合法、动作合法、单题追问预算（≤2）、总轮次上限、不重复、覆盖缺口优先、是否该结束 | 条件：合法 → `compose_reply`；非法 → `fallback_plan`（确定性规则） |
| `compose_reply` | LLM Skill（**唯一读人设风格块**） | 只执行通过的计划；按锁定角色口吻生成回复（3 角色动作序列/追问次数/评分尺度完全一致，仅表达模板不同）；不泄露评分/rubric/system prompt；SSE 流式 | 固定 → `update_state` |
| `update_state` | 代码 | 写 `interview_messages`（turn_no 唯一、幂等）；更新 memory/claims/覆盖度/预算/轮次 | 固定 → `evaluate_answer` |
| `evaluate_answer` | LLM Skill（不读人设） | 本题按锚点给分 + 回答原文引用；证据回验 | 条件：`should_end=true` → `aggregate_dimensions`；`should_end=false` → `await_answer`（`should_end` 是条件边，不是独立节点；全图 12 节点 = 11 主节点 + `fallback_plan`） |
| `aggregate_dimensions` | 代码 | 题 → assess_points → 维度聚合；未覆盖维度标 `未充分考察` | 固定 → `final_report` |
| `final_report` | LLM Skill + 代码 | 终评报告（逐题分/维度分/优势/风险/下一轮建议/录用建议 + 证据引用 + persona 快照） | 固定 → `hr_decide` |
| `hr_decide` | **interrupt** | 等 HR 决策与理由（终场 `通过 / 待定 / 淘汰`，无驳回；待定写库后保持挂起可再次 resume）；写 `hr_decisions` / 飞轮反馈 | → `END` |

**为什么仍然只有一个「面试 Agent」角色在会话里？**
- 一场面试 = 明确的一位面试官人设。同一会话里跑多个 Agent 会共享/污染上下文，正是 E 方案要避免的；不同人设通过**不同 profile 图 + 不同 thread/checkpoint 命名空间**隔离，而不是在同一个上下文里多 Agent 对话。
- 「1 Agent + 多 Skill + RAG」在 LangGraph 落地后表述为：**LangGraph 编排层（统一框架）+ 场景一确定性图 + 场景二按角色 Profile 实例化的面试图（每场独立 thread）+ Skill Registry + RAG 知识库**。

### 3.3 角色/风味机制：PUA 的真实做法与本项目对照

用户要求参考 PUA 的「不同味道」实现。核对 PUA 源码（`@michengai/dsh-pua v1.0.5`）后的结论：**PUA 不新建多个 Agent**。`lib/index.js:39–55` 只注册一个 system prompt section；`lib/content.js:28–45` 在会话生命周期内动态拼装：核心 `SKILL.md` + `display-protocol.md` + `methodology-router.md` +（flavor != auto 时）`flavors.md` 对应章节 + `methodology-{flavor}.md` + 锁定声明；`lib/state.js` 以 `flavorLocked` 会话级锁定，切换需要显式命令；子会话默认不继承该角色。也就是说：**同一 Agent 运行时 + 核心契约 + 可替换角色素材包 + 会话级锁定**。

本项目对应关系：

| PUA 机制 | 本项目 LangGraph 落点 |
| --- | --- |
| 核心 `SKILL.md` + 路由/协议 | `config/interview_core.md`（锁题单、11 维 rubric、证据回验、预算、红线）永远在图中并注入判断与回复 |
| `flavors.md` 章节 + `methodology-{flavor}.md` | `config/personas/<id>/{persona.md, methodology.md}` + `manifest.json` |
| `FLAVORS` 白名单 / `resolveFlavor` | `persona_registry` 白名单；未知角色直接拒绝 |
| `flavorLocked` + session 日志 | `interviews{persona_id, persona_version, prompt_hash, persona_locked=1}` + LangGraph state |
| `systemPrompt.section` 按状态拼装 | `build_interview_graph(persona_id, version)` 在编译期加载该 persona bundle；`compose_reply` 节点渲染风格块 |
| 子会话默认不继承 | `analyze_answer / plan_turn / validate_turn_plan / evaluate_answer` 不读 persona；不同 thread 的状态/历史/checkpoint 互不可见 |
| 切换风味需新会话/显式命令 | 换角/重开一律新 `thread_id`，不继承旧会话历史 |

**多角色演示**：同一份锁版题单 + 同一候选人，开 3 个独立 thread（`interview_id` 不同、persona 不同），就能展示「严厉技术总监 / 亲切 HR / 结构化用人经理」三种风格；三场的问答历史、memory、checkpoint 互不共享，评分逻辑（rubric、校验、证据）完全相同。

## 4. YAML 的新定位（保留为配置资产）

- **不再**用自研 YAML 引擎执行流程；图结构/节点/边/条件跳转全部用 Python 中的 LangGraph 定义，类型检查与测试更直接。
- 仍以 YAML 管理**配置资产**：`config/rubrics/*.yaml`、`config/interview.yaml`、`config/settings.yaml`、`config/personas/<id>/`（`persona.md` + `methodology.md` 及角色 `manifest.json`，与 Skill manifest 同为 JSON）、prompts 的 front-matter；**Skill manifest 全 JSON**（`app/skills/manifests/<name>/manifest.json`，`input_schema` / `output_schema` 为 JSON Schema）。配置走三级缓存（L1 LRU → L2 Redis → L3 SQLite `config_items`），运行起冻结 `ConfigSnapshot`，详见 `docs/config-cache-architecture.html`。
- **删除**原 `config/workflows/*.yaml` DSL 与 `app/engine` 里的自研 loader/executor 计划；原「复用前序项目经验」章节保留为设计渊源与已废弃草案注记，不再作为实施依据。
- 代码目录调整：`app/engine/` 改为 LangGraph 编排层（`graphs/scene1.py`、`graphs/interview.py`、`state.py`、`nodes/`、`checkpointer.py`）；`app/agent/` 保留 persona registry/loader；Skill 目录与 Validator/聚合/摘要代码不变。

## 5. 影响与实施清单

- M0：先出旧项目「接口对账清单」（函数签名 / schema / 依赖 / 同步异步风格 + 适配成本）；补 `langgraph` + `langgraph-checkpoint-sqlite` 依赖；定义 `Scene1State` / `InterviewState` + 两个空图骨架 + AsyncSqliteSaver；移除 YAML workflow DSL 设计；运行 `scripts/check_docs_consistency.py` 清零漂移。
- M1：场景一按 §3.1 落图；HR 门与回退边用 LangGraph 条件边/`interrupt`；用 `astream_events`/trace 记录节点级 `step_runs`。
- M2：场景二按 §3.2 落图；每个 persona 编译/缓存 graph profile；`thread_id = interview:{id}`；API 用 `Command(resume=...)` 驱动多轮；SSE 流式回复。
- 文档：`PROJECT_PLAN.md`、`MODULE_DESIGN.md`、`README.md` 中「自研 YAML 引擎」表述同步更新；旧讨论稿已清理，不再纳入交付；流程与架构以 `langgraph-architecture.html` 与 `config-cache-architecture.html` 为准（本 ADR 为当前真源）；每次改契约后运行 `scripts/check_docs_consistency.py`。
- 增量工作量估计：+0.5–1 天（已含在 3 天计划的缓冲内，但需把 M1/M2 的节点任务排紧）；风险是 LangGraph Checkpointer 与业务表状态一致性，采用「业务真源表写入在节点内完成、Checkpointer 只保存图恢复状态」的分层。

## 6. 验收信号（均未验收）

1. 场景一可在无人值守下跑到 `hr_gate` 并 `interrupt`，`Command(resume=...)` 后继续直到出题单；
2. 场景二同一 `thread_id` 多轮恢复，重启服务后仍能继续；不同 `thread_id` 的 state/messages 互不泄漏；
3. `validate_turn_plan` 非法计划被条件边拦截并走确定性 fallback；
4. 同题单 × 3 个 persona 独立 thread 产出风格不同但评分口径一致的报告；判断类节点的 prompt 中不含任何 persona 文本；
5. 图节点级 trace 与 `step_runs` 可按 run/thread 回放；无 Key 时 Mock 模式仍能跑通两张图。

## 7. 参考实现（调研过的同框架项目）

- `zzzlip/langgraph-AI-interview-agent`：LangGraph 面试 Agent 与记忆压缩；
- `sanathanantha08-star/HR-Workflow-Agent-LangGraph`：LangGraph + `interrupt` 人工审批门；
- `BMN-zyb/AI_InterviewerAgent`：LangGraph 状态机 + 面试阶段；
- `NBTON/AI-Interview-Agent`：LangGraph `interrupt` + 条件路由。

> 未验收声明：本 ADR 为方案决策与架构设计，不构成代码完成声明；实现完成前 README/HTML 中的「已实现」描述一律不成立。

## 8. 追加执行细节（2026-12-19 第三轮冻结）

- **Mock 边界与负例（P0）**：MockProvider 只替代 LLM 调用；PDF→Markdown 解析、`evidence_verify`、聚合、validator 始终是真实代码。允许确定性模板，但字段与 `quote` 必须取自当次 `parsed_text`（直接切片原文最稳），禁止与输入无关的静态 fixture。契约测试必含负例：故意把 `quote` 改成原文不存在的字符串，`evidence_verify` 必须判未命中并走 `repair_evidence` / 降级，防止“回验永远 true”的假实现。
- **全链路 async 与外部调用幂等**：图使用 `ainvoke` / `astream` + `AsyncSqliteSaver`（需 `aiosqlite` 依赖），禁止同步 `SqliteSaver` 混用；Checkpointer 与业务表分库首选，业务库自身开 SQLite WAL + `busy_timeout`；`interrupt()` 前零业务副作用，恢复后按 `decision_id` / `(interview_id, turn_no)` 幂等写库；通知类副作用走 `outbox` + 幂等键，LLM 调用按节点/轮次防止重放重复扣费。验收测试真实模拟「kill 进程 → resume」，断言通知只发一次、LLM 调用次数不翻倍。
- **接口对账固定格式**：旧项目复用前必须按 [m0-interface-reconciliation-template.md](./reviews/m0-interface-reconciliation-template.md) 填写；列为「模块/来源路径 · 函数签名 + 输入输出 schema · 依赖与 Python 3.12 兼容性 · 同步/异步风格 · 外部资源 · 适配工时 vs 重写工时 · 结论 · 证据」；适配工时 ≥ 重写工时就重写。文档对账与报告引用统一使用「小节锚点 + 关键词」，不再引用行号（行号会随同步漂移）。

### 8.1 Mock 契约测试清单（P0）

| # | 用例 | 预期 | 必含 |
| --- | --- | --- | --- |
| 1 | 2 份不同简历/输入走 Mock 全流程 | `evidence_verify` 均通过；`quote` 均为当次 `parsed_text` 子串 | 是 |
| 2 | 负例：把某条 `quote` 改成原文里不存在的字符串 | `evidence_verify` 判未命中 → `repair_evidence` ≤1 → 仍失败按维度降级（核心维转人工 / 可选维 0 分引用空） | 是 |
| 3 | 断言 `MockProvider` 只替代 LLM：PDF→Markdown、`evidence_verify`、聚合、validator 走真实代码 | step_runs 中各节点来源可核对 | 是 |
| 4 | 静态模板检查：Mock 输出随输入变化（换简历 quote 跟着变） | 不同输入产出不同 quote | 是 |

### 8.2 幂等与恢复验收清单（P0）

| # | 场景 | 预期 |
| --- | --- | --- |
| 1 | 场景一 `hr_gate` 通过后、`question_gen` 中途 kill 进程 → resume 同一 `thread_id` | 不重复写业务表；不重复扣 `evidence_verify` 结果；`outbox` 通知只发一次 |
| 2 | 场景二 `await_answer` 写入回答后 kill → resume | `(interview_id, turn_no)` 唯一，不重复计轮次，不重复调 LLM |
| 3 | async 全链路 | 无同步 `SqliteSaver` 调用；`ainvoke`/`astream` 通过；`aiosqlite` 在依赖清单中 |
| 4 | 通知类副作用 | 走 `outbox` + 幂等键；重复执行 resume 不重复发送 |

### 8.3 文档引用规范

- 文档间对账、评审报告与状态汇总统一写「文件 + 小节锚点/标题 + 关键词」，**不再引用行号**（行号随同步漂移；上轮 README 行号已有偏差）。
- 引用旧项目路径时写「本机路径 + GitHub 仓库全名」两者：知识库 `D:\实战训练\_publish\course-rag`（`Rubfa/product-manual-rag`）/ `D:\PythonProject\rag_project`（`Rubfa/rag_project`）；飞书项目待补。
