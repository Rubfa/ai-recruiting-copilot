# Lead 裁决：M0 验收与图契约冻结（m0-lead-decisions-001）

| 字段 | 内容 |
| --- | --- |
| 日期 | 2026-12-19 |
| 裁决人 | Lead（P10） |
| 依据 | [m0-acceptance-eval-plan-001.md](./m0-acceptance-eval-plan-001.md) §9 D-M0-01..10；[architecture-review-001.md](./architecture-review-001.md) P0-1/P0-2/P1；README/MODULE/ADR/架构 HTML |
| 状态 | 已裁决；文档同步与 M0 执行须待用户授权后启动；未验收项不因本裁决变为通过 |

[PUA-DIAGNOSIS] 事实与来源：评审指出图契约、环境与范围三处阻塞（`architecture-review-001.md` P0-1/P0-2/P0-3，`m0-acceptance-eval-plan-001.md` §9），当前仓库 0 代码、.venv=Python 3.14.3、非 git 仓库；下一步：对本表 D-M0-01..10 给出 Lead 拍板，再同步文档并交 coder 执行 M0；验收信号：每条决定有可执行口径，文档冲突清零，M0 由 evaluator 按 G0–G9 独立复核。

## 逐项裁决

| 编号 | 决定 | 口径 / 边界 |
| --- | --- | --- |
| D-M0-01 金标规模 | **冻结 3 JD × 10–15 简历；M0 最低可签收 3 JD × 10（共 30 份）** | 3 个 JD 每个 10–15 份；M0 最低每 JD 10 份且类别覆盖 100%（强/中/弱、本科以下、缺学历、论文/专利有无、注入、空字段、CJK/emoji 等）；loader 边界 9/16 拒绝；`PROJECT_PLAN.md:381–382` 的“2 份 JD / 6 份简历”改为 3 JD × 10–15；若 M0 后仍不足 10–15 的 JD，由 M1 补齐，不得在达 10 前宣称满足 G6 |
| D-M0-02 git init | **同意初始化本地 git 仓库（仅本地，不推送）** | `.gitignore` 先行（`.env`、data/uploads、.venv、缓存等不得入库）；`git status` 不得出现密钥/数据文件；编码在 feature 分支进行；随用户对 M0 执行授权一并启动 |
| D-M0-03 Python 3.12 | **同意重建并锁定 Python 3.12 环境（uv）** | 不沿用当前 `.venv` 的 3.14.3；`uv python pin 3.12` + `uv sync` 生成 `uv.lock`；`requires-python` 与实际解释器一致；执行需用户批准联网安装 |
| D-M0-04 interrupt/resume 回环 | **纳入 M0-A 签收** | 用最小测试节点验证：interrupt 挂起 → 进程退出/新实例 → `Command(resume=...)` 恢复携值继续；非法/缺失 resume 被拒且可再次恢复；SqliteSaver 跨进程恢复真实落盘（非内存 fake）；thread 隔离；完整业务 HR 门可留 M1，但图契约与 payload schema 必须在 M0 冻结 |
| D-M0-05 图契约冻结 | **通过，按下列冻结口径同步 README / ADR-001 / MODULE / langgraph-architecture.html** | 见下方“图契约冻结” |
| D-M0-06 配置缓存 M0 范围 | **M0-A 仅强制 L1 + L3 + ConfigSnapshot + config-sync + NullCache 显式降级** | 无 `REDIS_URL` 时 L2 必须显式 `NullCache` 且日志 `l2=disabled`，不得静默假装启用；真实 L2 Redis、负缓存、single-flight、L2 相关测试放 M0-B/M1 可选；0.75 人天成本不再计入 M0 关键路径 |
| D-M0-07 Spike 时间盒 | **Milvus+MinIO Spike ≤ 60 分钟；无 Docker/未授权即走显式回退** | 不阻塞 M0-A；Docker 不可用/未授权/镜像拉取失败 → 记录“未验收/回退原因”，用 Chroma/本地适配器最小接口并标记“降级非等价”；不伪称 Spike 通过；启动 Docker 拉镜像需用户许可 |
| D-M0-08 MockProvider 契约 | **M0 冻结输入感知 + quote 可回验契约并写 2 份不同输入契约测试；M1 强制全链路** | 静态 fixture 不够；extract 从输入 Markdown 规则抽取；match 的 quote 必须逐字来自解析原文（回验可通过）；question_gen 模板过 validator；无 Key 默认 `mode=mock`，`LLM_MODE=real` 无 Key 不得静默回退 |
| D-M0-09 旧 schema 文档同步 | **M0 DDL 以 README/MODULE 新表为准；Lead 负责同步修正 PROJECT_PLAN §7 与其他旧口径** | 删除/替换 applications、match_results、workflow_runs 等旧表口径；补齐 documents/evidence_spans/hr_decisions/config_items/config_snapshots/outbox/question_stats 等；同步旧流水线名、场景二 Skill 计数、rubric 文件名、组件库口径 |
| D-M0-10 量化阈值 | **接受 §8 基线，附两条执行口径** | ①变异测试（21 变异体、P0 100% 杀死/总≥70%）由 evaluator 在临时副本独立执行，不要求 coder 在 M0 交付 CI 变异流水线；②覆盖率（核心行≥80%/分支≥70%、整体≥70%）、测试评分≥80、P0 100% 通过、pytest 双跑零失败、无网络依赖、演示 exit 0 全部作为 M0 签收门槛；③L1 p95<1ms 等计时项记录机器信息，资源争用下允许标注说明，但不得以“机器慢”掩盖逻辑退化 |

## 图契约冻结（D-M0-05 明细）

### 场景一 Scene1Graph

- 主链 12 节点：`ingest_parse → extract_profile → hard_filter → match_draft → evidence_verify → aggregate_score → blue_team_reflect → hr_gate → question_gen → question_validate → lock_question_set → persist_and_notify`。
- 辅助/分支节点：`repair_evidence`、`question_supplement`、`rejected_hard_gate`、`needs_manual_education`。
- `hard_filter` 三路条件边（按 `degree_level` 判定；**门槛值以 R-01 的 `JobSpec.min_degree` 驱动为准**）：
  - `degree_rank ≥ JobSpec.min_degree` → `match_draft`（硕士 +2、博士 +5 仍由代码另算，不进 11 维）；
  - `degree_rank < JobSpec.min_degree` → `rejected_hard_gate` → `persist_and_notify`（状态 `rejected_hard_gate`，留痕 END；不调用 `match_draft`）；
  - `unknown/missing` → `needs_manual_education` → `persist_and_notify`（状态 `needs_manual_education`，通知 HR 人工核实，不自动淘汰、不调用 `match_draft`；不新增第二个 interrupt 门；HR 更正后触发新运行/新版本）。
- `hr_gate`（唯一 HR 门，interrupt）：四选项 `{通过, 待定, 驳回, 淘汰}`，`reason` 必填非空（Pydantic 校验；非法 resume 记录拒绝并再次 interrupt，不放行、不默认通过/淘汰）。
  - 通过 → `question_gen`；
  - 待定 → 写 `hr_decisions`（幂等）后继续挂起（节点内 while 重入 `interrupt()`，或等价 `hr_hold` 挂起；图不推进）；
  - 驳回 → 写 `hr_decisions`（decision=驳回，reason 非空）与递增 `run_version`、`parent_run_id`，以新 thread `screen:{application_id}:v{run_version}` 从 `match_draft` 新运行（旧报告保留只读、不覆盖）；
  - 淘汰 → 写理由留痕 → `persist_and_notify`（状态 `rejected_by_hr`）→ END。
- `thread_id`：`screen:{application_id}:v{run_version}`（初始 v1；驳回产生新版本新 thread）。
- 有界回退（显式条件边）：`repair_evidence`（≤1 次）、`blue_team_reflect` 条件自环（≤1 次，状态 `blue_team_attempt` 0/1）或到 `hr_gate`、`question_supplement`（≤2 轮）；`question_validate` 2 轮仍不过 → `persist_and_notify`（`status=unqualified`，不发布、不交场景二）。
- 节点/边计数冻结：12 主节点 + 4 辅助/分支节点；3 条有上限回退边均显式画出（证据修复、蓝军复评自环、定向补题）。文档（README Mermaid、ADR 节点表、MODULE、langgraph-architecture.html）统一该计数，不再混用。

### 场景二 InterviewGraph

- 12 节点：`init_interview → await_answer → analyze_answer → plan_turn → validate_turn_plan → compose_reply → update_state → evaluate_answer → aggregate_dimensions → final_report → hr_decide`，加确定性 `fallback_plan`（`validate_turn_plan` 非法 → `fallback_plan` → `compose_reply`）。
- `should_end` 是 `evaluate_answer` 的**条件边**（否 → `await_answer`；是 → `aggregate_dimensions`），不是独立节点；四个回环/分支写清。
- interrupt 点：`await_answer`（等候选人回答）与 `hr_decide`（终场 HR 三选项：通过 → END；待定 → 写库后保持挂起可再次 resume；淘汰 → 写理由+END）；`reason` 必填非空并 Pydantic 校验；interrupt 前零副作用，恢复写入按 `turn_no`/`decision_id` 幂等。
- 人设作用域按 architecture-review P1-1 **选项 A**：人设只改表达（`compose_reply` 及开场/收尾措辞），`plan_turn` / `validate_turn_plan` / `analyze_answer` / `evaluate_answer` 不读人设；删除“追问强度 高/低–中/中、追问策略、难度倾向”等人设影响动作的承诺；追问动作由确定性 `plan_turn` 规则 + 题单覆盖缺口决定；验收：同题单同答案 3 个 persona 的 `plan_turn` 动作序列完全一致，仅 `compose_reply` 文本不同。
- `thread_id = interview:{interview_id}`，一场面试一个角色 Profile 一个独立会话；换角/重开新 thread，不继承历史/checkpoint。

## 待用户授权后才执行的动作

1. 同步修正 README / ADR-001 / MODULE_DESIGN / langgraph-architecture.html / config-cache-architecture.html / PROJECT_PLAN 中的 P0/P1/旧口径（含 D-M0-05 冻结契约）；
2. `git init`（本地，不推送）、`.gitignore` 检查、提交基线；
3. 用 uv 重建 Python 3.12 环境并安装依赖（需联网）；
4. Docker/Milvus+MinIO Spike ≤60 分钟（需许可与可用 Docker；不可用则回退）；
5. 授权 coder 开始 M0（task-2）。

## 与 evaluator 对齐的补充裁决（2026-12-19 17:55）

evaluator 对照 m0-acceptance-eval-plan-001.md 后提出 4 项差异，Lead 全部采纳如下（Phase A 以本节 + 上文裁决为准）：

| 编号 | 对齐项 | 最终口径 |
| --- | --- | --- |
| A-01 | D-M0-06 配置缓存（原 G2-L92） | M0-A（P0）只要求：L1/L3 命中与回填、失效与 bundle、只读冻结快照、脱敏、关键状态不进缓存、NullCache 显式 `l2=disabled`。single-flight、负缓存、真实 L2 Redis 降为 M0-B/M1（P1），不阻塞 M0-A。 |
| A-02 | D-M0-06 L1 范围（原 G2-L86） | L1 命中与只读冻结保持 P0；LRU 容量 2048/2049 与 TTL/jitter 断言降为 P1（M1 补测），M0 只留常量/配置声明或最小冒烟。 |
| A-03 | D-M0-08 MockProvider（原 G5-MOCK-04） | 升为 **P0** 并纳入 M0 签收：MockProvider 输入感知 + quote 逐字来自解析原文的可回验契约 + 2 份不同输入契约测试；`mode=mock` 显式，real 无 Key 不静默回退。 |
| A-04 | D-M0-05 图契约验收（原 G3 缺口） | G3 增加 P0 核对行：hard_filter 三路条件边；Scene1 12 主节点 + 4 辅助/分支节点计数；hr_gate 待定在节点内循环 interrupt 挂起；驳回新 thread `screen:{application_id}:v{run_version}` + `parent_run_id` 从 match_draft 重跑；blue_team_reflect 条件自环 ≤1；Scene2 12 节点 + `should_end` 为 evaluate_answer 条件边；人设选项 A（判断类节点不读人设、同题单同答案 3 persona 的 plan_turn 动作一致）；完整业务 HR 门可留 M1。 |

- G6（3 JD × 10–15，M0 最低 3×10）、G8 与 §8 量化门槛（覆盖率、测试评分 ≥80、P0 100%、pytest 双跑、无网络、演示 exit 0、变异由 evaluator 独立执行、计时项记录机器信息）经核对**无冲突**，沿用上文 D-M0-10。
- 本补充裁决同样不构成运行验收；文档同步、git init、Python 3.12 环境、Docker Spike、coder 开工仍待用户授权。M0 签收前由 evaluator 按最终口径执行 Phase A–F。

## 第二轮独立复核采纳（2026-12-19 18:10，覆盖此前冲突口径）

用户独立复核指出 6 个闭环缺口 + 1 个方向风险，Lead 全部采纳并冻结如下；与上文冲突处以本节为准：

| 编号 | 裁决 | 冻结口径 |
| --- | --- | --- |
| R-01 | 学历硬门槛改为 `JobSpec.min_degree` 驱动 | `hard_filter` 判 `degree_rank >= JobSpec.min_degree`：≥ → `match_draft`；< → `rejected_hard_gate` → `persist_and_notify`；`unknown/missing` → `needs_manual_education` → `persist_and_notify`。3 个金标 JD 均要求本科及以上；单测另含 `JD.min_degree=associate` 用例，确保门槛跟随 JD 而非写死“本科”。 |
| R-02 | 驳回重跑入口与版本并发保护 | `hr_decide` 驳回必须带 `rerun_from ∈ {match_draft, extract_profile}`（默认 `match_draft`：只重跑评分、不重解析；HR 明示解析/抽取错误才选 `extract_profile`；材料问题走重新上传 = 新 `document_id` + 新版本）；`run_version` 递增在单事务内用唯一约束 `(application_id, run_version)` + 乐观锁（`active_run_version` CAS）保护；并发重复驳回幂等返回已有新运行或 409，不得撞版本号；新 thread = `screen:{application_id}:v{run_version}`，`parent_run_id` 指向旧运行。 |
| R-03 | 两种挂起模型的 HR 操作定义 | ① `hr_gate 待定`：图内循环 `interrupt()` 挂起，运行状态 `awaiting_hr`；HR 按钮「通过 / 驳回 / 淘汰 / 人工核实学历」→ 全部用 `Command(resume=...)` 继续当前 thread；驳回可选 `rerun_from` 新版本。② `needs_manual_education` / `rejected_hard_gate`：不设 interrupt，图落库 END 终态；HR 按钮「人工核实学历 / 改判学历」→ 写核实记录与理由 → 生成新 `run_version` 从 `hard_filter` 重跑；旧运行只读。③ `rejected_by_hr` / `unqualified` / `completed` 终态只读；继续只能「重新评估 / 新上传」产生新版本。前端按运行状态区分按钮，所有文档统一此口径。 |
| R-04 | 人设选项 A 的代价与表达差异 | 选 A；`plan_turn` 动作集 / 题序 / 追问次数 / 评分尺度完全一致（同题单同答案 3 个 persona 的 `plan_turn` 动作序列必须一致）；差异只允许在开场、追问措辞、澄清/收尾模板、鼓励语等表达层，Demo 主动说明“动作一致是公平性设计”，不得再写“追问强度/追问倾向随角色变化”。 |
| R-05 | 复用旧项目前提下的范围与保底 | 撤销“基于工期的裁剪”：L2 Redis 与 Milvus 恢复为默认路线；但 `NullCache` 显式降级（`l2=disabled`）与失效/降级测试不得删除，Milvus 不可用时保留 Chroma/种子题库回退；Spike 维持 ≤60 分钟时间盒；前端页面与可选增强仍分级（核心页必做、可选增强可降级）；模型与 reranker 权重提前下载，**演示现场零下载**；复用前先产出「接口对账清单」（旧项目函数签名 / 数据 schema / 依赖版本 / 同步异步风格对照 + 适配成本估价），对不上不默认零成本。D-M0-06/07 中与此冲突的 M0 裁剪以本条为准。 |
| R-06 | 评测防过拟合 | 30 份手写金标之外保留 2–3 份 held-out 样本（调 Prompt 时不得查看），仅在最终回归使用；Mock/模板输出不得包装成模型效果，`EVAL_REPORT.md` 必须标注模式。 |
| R-07 | 文档同步对账 | 新增 `scripts/check_docs_consistency.py` 作为同步对账检查（节点计数、Scene1 thread_id 版本、禁用旧名/旧口径、金标规模、held-out 等）；每次改契约文档后运行，输出非零即视为未同步。 |

- 授权状态不变：文档同步已执行；`git init`、Python 3.12 环境、Docker/Milvus Spike、coder 开工仍待用户授权。M0 开工前置新增「接口对账清单」（旧项目路径待用户提供）。

## 第三轮执行细节（2026-12-19 18:25 追加，覆盖此前冲突口径）

用户确认三条执行细节并冻结如下：

| 编号 | 裁决 | 冻结口径 |
| --- | --- | --- |
| R-08 | Mock 升 P0 的边界与负例测试 | `MockProvider` **只替代 LLM 调用**；PDF→Markdown 解析、`evidence_verify`、聚合、validator 永远是真实代码。契约测试除 2 份不同输入均可过回验外，**必含负例**：故意把 `quote` 改成原文里不存在的字符串，`evidence_verify` 必须判未命中并走 `repair_evidence`/降级（防“回验永远 true”假实现）。允许确定性模板，但模板字段与 `quote` 必须取自当次 `parsed_text`（直接切片原文最稳），禁止与输入无关的静态 fixture。 |
| R-09 | 幂等范围覆盖外部调用 + async 一致 | 全链路 async：图用 `ainvoke`/`astream` + `AsyncSqliteSaver`（需 `aiosqlite` 依赖），禁止同步 `SqliteSaver` 配 async 调用；Checkpointer 与业务表**分库为首选**，业务库自身也开 SQLite WAL + `busy_timeout`；`interrupt()` 前零业务副作用，恢复后按 `decision_id` / `(interview_id, turn_no)` 幂等写库；通知类副作用走 `outbox` + 幂等键，LLM 调用按节点/轮次防重放重复扣费；验收测试真实模拟「kill 进程 → resume」，断言通知只发一次、LLM 调用次数不翻倍。 |
| R-10 | 接口对账清单固定格式 + 引用规范 | 旧项目复用前必须按 `docs/reviews/m0-interface-reconciliation-template.md` 固定列填写：模块/来源路径 · 函数签名 + 输入输出 schema · 依赖与 Python 3.12 兼容性 · 同步/异步风格 · 外部资源 · 适配工时 vs 重写工时 · 结论 · 证据；**适配工时 ≥ 重写工时 → 重写**，不为复用而复用。旧项目候选：知识库 `D:\实战训练\_publish\course-rag`（`Rubfa/product-manual-rag`）与 `D:\PythonProject\rag_project`；飞书源码本机与 GitHub 11 个仓库未定位，待用户提供。文档对账与报告引用统一使用「小节锚点 + 关键词」，不再引用行号。 |

- 授权状态更新（2026-12-19 18:16 用户确认）：仓库初始化（`git init`）与 Python 3.12 环境由 Lead 自行解决；Docker 启动按用户要求执行；旧项目候选已定位；M0 代码开工仍待「接口对账清单」与 coder 启动。

## 第四轮执行状态与 M0 放行（2026-12-19 18:42 追加）

- 环境已就绪（Lead 执行，证据为实际命令输出）：
  - git 仓库在 `D:\PythonProject\AI_ meeting` 初始化（`main`，基线提交 `ffa3f5f`，19 个文件）；`.gitignore` 增补 `.tmp_learn/`、`.idea/`。
  - `.venv` 切至 **Python 3.12.11**（uv 重建）；已安装并可 import：langgraph 1.3.5、langgraph-checkpoint-sqlite 3.2.0、aiosqlite 0.22.1、pydantic 2.14.4、PyYAML 6.0.5、pytest 9.2.0、fastapi 0.168.3、uvicorn 0.58.0、httpx 0.29.0、python-multipart 0.0.37、jinja2 3.1.6、python-docx 1.2.0、pymupdf 2.3、numpy 2.5.5、beautifulsoup4 4.15.0。
  - Docker Desktop 已启动，`docker info` 通过，daemon 29.1.3。
- 旧项目对账：coder 已按模板产出 `docs/reviews/m0-interface-reconciliation-001.md`（95 行）；知识库候选 `course-rag` 唯一采纳复用为 `utils/markdown_util.py::MarkdownTableLinearizer.process`（适配，依赖 bs4），`rag_project` 仅快照比对不作第二来源；其余全部重写或不引入（MinerU/torch/transformers 全量不安装、HyDE/商品名/MCP 检索不引入）；飞书未定位 → 自研 Bot 适配层。
- Lead 裁定（2026-12-19 18:42）：
  1. 批准安装 `beautifulsoup4 4.15.0` 并复用 `MarkdownTableLinearizer`；如适配成本超预期改判重写。
  2. **M0 正式放行**，coder 开始实现：骨架/pyproject/最小入口 → domain 契约 → config 待拍板默认值 + 纯函数 → SkillRegistry + MockProvider（R-08）→ fixtures/golden → Mock 演示 + pytest。
  3. 3.12 验证口径：接受「旧重型栈 dry-run + 主 `.venv` Python 3.12.11 实际运行 pytest/import」，不装 mineru/torch/transformers 全量；旧项目真实安装/import 保持未验收声明。
  4. DB/checkpointer 约定：业务库 `data/recruit.sqlite`（env `DATABASE_URL`）；checkpointer `data/checkpoints.sqlite`（env `CHECKPOINT_DB_PATH`）独立分库；两库均 WAL + busy_timeout；`data/` gitignore。
  5. M0 不启动/不接入 Milvus、MinIO、pymilvus、真实 LLM；走 SQLite + 本地存储占位 + NullCache(l2=disabled) + ConfigSnapshot；Docker/Milvus Spike 留到 M1/M3。
  6. coder 不碰 docs/*.html、docs/PROJECT_PLAN.md、docs/reviews/**（自己的对账清单除外）。

## 第五轮验收范围收敛裁决（A-05/A-06，2026-12-19 18:50）

evaluator 对 `m0-acceptance-eval-plan-001.md` 自审（实测 P0 行 130 条）后提出收敛为可执行的 M0-A“地基版”。Lead 裁决如下；与上文冲突处以本节为准：

| 编号 | 裁决 | 冻结口径 |
| --- | --- | --- |
| A-05 | D-M0-01 “loader” 定义（GD-01） | 运行时配置 loader（`app.core.config`）只校验**当前生效配置**的 schema、必填字段、权重合计=100、阈值递减、追问硬上限≤2、`persona_scope=compose_reply_only` 与内部引用完整性；不以“3 JD×10–15、9/16 边界”阻塞小样本开发自测。金标语料规模与质量由独立离线校验脚本 `scripts/validate_golden.py --strict` 承担，且为 M0 签收 G6 的硬门槛：3 个 JD 各 10–15 份（9 份或 16 份必须被拒）、类别覆盖 100%、坏标注拒绝、PII 按 D-M0-01 执行；单元测试小 fixture 不得冒充 G6，G6 签收必须对完整金标集跑 `--strict` 通过。 |
| A-06 | D-M0-10 覆盖率门槛修订 | 硬门槛限定为**已实现核心模块**（`app/core`、`app/domain`、`app/services`、`app/engine`）：行覆盖率 ≥80%、分支覆盖率 ≥70%。整体覆盖率转为报告项（不设硬阈值），必须列出全部未纳入的占位/薄适配模块及原因；已实现逻辑不得以“占位”名义排除。单元测试集运行 ≤120s；integration/e2e 单独计时并报告实际耗时；禁止重复断言/凑数测试刷覆盖率。变异分母 = 已实现代码对应的已执行变异体（N/A 须给 file:line 理由）；P0 变异体 100% 杀死、总 ≥70%；D-M0-10 其余条款（evaluator 在临时副本独立执行变异、P0 100% 通过、pytest 双跑零失败、无网络依赖、演示 exit 0、计时项记录机器信息）全部保留。 |

- **M0-A 范围收敛**：P0 收敛为“地基”：G0+G1、G3（保留 A-03 Mock 输入感知 + quote 逐字回验 + 负例、A-04 图契约全部签证项）、G5（三件套 + A-03）、G6（全量要求，含 A-05 严格校验脚本）、G9；G2/G4 只保留核心冒烟（L1/L3 命中回填、失效与 bundle、只读冻结快照、脱敏、关键状态不进缓存、NullCache 显式 `l2=disabled`）；M0-B/C 转 M1/M2 累积门禁。M0-A 目标 30–40 条可执行 P0 断言；P0 用例打固定 marker `m0_contract`，M1–M5 每里程碑重跑累积回归。
- **Kimi 意见处理**：采纳 120s 仅约束 unit、变异分母、MOCK-06/MUT-20 移 M1、E2E 断网顺序（冷启动联网装依赖并记录来源 → 断网后跑测试与演示）、`m0_contract` 回归标记、独立探针优先、临时副本变异、一票否决、未验收/不通过分离、Windows 路径/CP936/CRLF 保留；A-01~A-04 同步与“阈值固定”等冲突按本节 + R-01~R-10 统一关闭。
- **授权**：evaluator 可修订 `docs/reviews/m0-acceptance-eval-plan-001.md` 至 v1.1（仅 `docs/reviews/**`）：文件头加“裁决对齐版本：m0-lead-decisions-001 + A-01~A-06”；文档引用统一改为 `文件名 §章节 + 短引文锚点`（评审报告保留 file:line 证据）；逐条关闭 Kimi 意见；不得改 D-M0-01 实质规模、不得降 G6、不得删 A-03/A-04；完成后回报改动摘要 + 验证证据 + 未追认项。
- **范围澄清（18:54，答复 evaluator v1.1 未追认项）**：① R-05“L2 Redis 与 Milvus 恢复为默认路线”指项目架构的**后置默认路线**，不等于 M0-A 验收范围；M0-A 仍按第四轮约定不接真实 L2 Redis、Milvus、MinIO、真实 LLM；真实 L2 Redis 集成与 Milvus/MinIO Spike 列入 M1/M2/M3 累积门禁（M1 首门禁补回 L2 最小集成测试，Spike 按 M2/M3 排期），不得从项目范围撤销。② R-06 held-out 2–3 份归 M1（评审/校准阶段）与 M4 累积门禁；R-07 文档一致性脚本常态化归 M1/M5 累积门禁；均不撤销。③ A-06 覆盖 D-M0-10 原“整体覆盖率 ≥70%”，以 A-06 为准。④ R-02 的并发唯一约束/乐观锁完整实现与 R-03 的业务按钮语义归 M1，M0 只冻结 payload/state 契约，不占 M0-A P0 断言。

## 未验收声明

本文件仅作 Lead 裁决与契约冻结记录，不构成任何运行验收；截至本追加时仓库已有 M0 切片 1 代码（core/domain/services/config），Lead 独立复跑 `tests/test_services.py` 得 52 passed（候选通过，非 M0 签收）；Skill registry/MockProvider、LangGraph interrupt/resume + AsyncSqliteSaver、fixtures/golden、演示命令与所有运行项仍为“未验收”。
