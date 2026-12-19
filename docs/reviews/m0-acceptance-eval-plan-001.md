# M0 验收标准与独立评测方案（评测 Agent · 蓝军）v1.1

- 日期：2026-12-19（v1.1 修订：2026-12-19）
- 裁决对齐版本：**m0-lead-decisions-001 + A-01~A-06**（同时追踪 R-01~R-10 中与 M0 相关的条款；冲突处以第五轮 A-05/A-06 为准）
- 角色：评估 Agent（蓝军），只评估、不写业务实现；写域仅 `docs/reviews/**`
- 评审对象：**M0-A「地基版」**（不是 M1–M5 全量，不是 demo 表演）
- 引用规范：正文对项目文档统一使用「`文件名` §章节/模块 + 短引文锚点」；评审报告保留 file:line 或 P0/P1 编号证据。全文不再引用易漂移的行号。
- 依据：`docs/PROJECT_PLAN.md` §9 M0 + 「M0（12-19 上午）」、§5–§11；`docs/MODULE_DESIGN.md` §Mod-03/07/08/09 + 「数据表」「里程碑 M0」；`README.md` §里程碑 + 「3 JD × 10–15」、§快速开始 + 「命令暂不可执行」；`docs/config-cache-architecture.html` §3–§10 + 「代码成本约 0.75 人天」；`docs/adr-001-langgraph.md` §3 + 「Scene1Graph」「InterviewGraph」；`docs/reviews/m0-lead-decisions-001.md` §第五轮验收范围收敛裁决 + A-05/A-06；task-2/task-6 任务说明。

> [PUA-DIAGNOSIS] 事实与来源：v1.0 实测被标 P0 的验收行共 130 条（Gate 48 + 边界矩阵 58 + E2E 8 + P0 变异体 16），而 M0 只有半天，验收设计失职是事实；Lead 已在 `m0-lead-decisions-001.md` §第五轮裁决以 A-05/A-06 冻结收敛口径 → 下一步：把 M0-A 收敛为 35 条可执行 P0 断言，把 G2/G4 压到核心冒烟，把 G6 全量交给 `scripts/validate_golden.py --strict`，覆盖率硬门槛限定 core 模块，其余进 M1/M2 累积门禁 → 验收信号：本文件落盘后 `grep`/脚本实测 P0 断言表恰为 35 条、A-01~A-06 与 Kimi 意见逐条有章节落点、文件内无越界修改，且不把任何未运行项写成通过。

---

## 0. 结论摘要（v1.1）

1. **当前 M0 状态：未验收（候选切片 ≠ 签收）**。按 `docs/reviews/m0-lead-decisions-001.md` §未验收声明，仓库已有 M0 切片 1（core/domain/services/config）候选代码与 `tests/test_services.py` 52 passed（Lead 复跑，候选通过）；Skill Registry/MockProvider、LangGraph interrupt/resume + AsyncSqliteSaver、fixtures/golden、演示命令与全部运行项仍未验收。本文件是**验收契约与评测执行方案**，不是通过结论。
2. **M0-A 收敛为「地基 35 条 P0 断言」**：G0(3) + G1(5) + G2 核心冒烟(5) + G3(5) + G4 核心冒烟(2) + G5(6) + G6(5) + G9(4) = **35 条**（§2 为唯一计数口径）。每条均可执行、可观察、失败即判未通过。
3. **不改的三个硬钉子**：A-03（MockProvider 输入感知 + quote 逐字回验 + 负例）、A-04（图契约全部签证项）、G6 全量要求（3 JD × 10–15、类别覆盖 100%、坏标注拒绝、PII、注入样本，由 `scripts/validate_golden.py --strict` 承担）。小 fixture 不得冒充 G6。
4. **A-05 口径**：运行时 `app.core.config` loader 只校验生效配置的 schema/必填/权重=100/阈值递减/追问硬上限≤2/`persona_scope=compose_reply_only`/内部引用完整；金标语料规模与质量走独立离线脚本 `scripts/validate_golden.py --strict`（9/16 拒绝、类别 100%、坏标注拒绝、PII）。
5. **A-06 口径**：覆盖率硬门槛只对**已实现核心模块**（`app/core`、`app/domain`、`app/services`、`app/engine`）行 ≥80%、分支 ≥70%；整体覆盖率仅为报告项，须列全部占位/薄适配排除清单及原因；unit ≤120s，integration/e2e 单独计时报告；变异分母=已实现代码对应已执行变异体（N/A 给 file:line 理由），P0 变异体 100% 杀死、总 ≥70%。
6. **评测仍由我独立执行**：coder 交付后我按 §6 Phase A–F 执行（静态审计 → 干净环境复现 → 独立黑盒探针 → 临时副本变异 → 测试代码质量评分 → 证据矩阵），产出 `docs/reviews/m0-review-001.md`；任一 M0-A P0 失败 = **不通过**，不得进入 M1。

### 0.1 v1.1 修订验证证据矩阵

| 规则来源 | 对应产物 / 位置 | 验证方式 | 实际观察 | 结论 |
| --- | --- | --- | --- | --- |
| Lead 裁决 A-05/A-06（`docs/reviews/m0-lead-decisions-001.md` §第五轮 + A-05/A-06） | 本文件头部「裁决对齐版本」、§0、§2 G2/G6、§6.2 | 读文件 + grep 对齐版本与关键条款 | 文件头含「裁决对齐版本：m0-lead-decisions-001 + A-01~A-06」；A-01~A-06 各出现于 §6.3 关闭表并落到对应章节；§0 与 §2 写入 A-05/A-06 口径（本轮落盘后 grep 实测） | 通过 |
| 0.1 的 P0 收敛目标 30–40 条（`m0-lead-decisions-001.md` §第五轮 + 「M0-A 目标 30–40 条」） | 本文件 §2 断言表 | 用 Python 统计 §2 内 `| P0-G*` 表格行与去重 ID | 实测 §2 内 35 行、35 个唯一 ID：G0=3、G1=5、G2=5、G3=5、G4=2、G5=6、G6=5、G9=4；§3–§4 引用的 P0 ID 无未知项 | 通过 |
| Kimi 意见逐条关闭（`docs/reviews/m0-lead-decisions-001.md` §第五轮 + 「Kimi 意见处理」） | 本文件 §7 Kimi 意见关闭表 | 对照关闭表 13 项与对应章节 | §7 表含 13 行意见摘要与章节落点（P0 收敛、G2/G4 冒烟、A-01~A-04 同步、计时项、header、章节锚点、GD-01 拆分、覆盖率、120s、变异分母、E2E 顺序、m0_contract、保留项），共 1 张表、13 条数据行；本轮仅文档修订，运行项仍未验收 | 通过 |
| 只写 `docs/reviews/**`、不碰方案/业务资产 | 本文件写入路径 | `git status --short` 与 `git diff --stat` 检查 | `git status --short docs/reviews/m0-acceptance-eval-plan-001.md` 显示仅该文件被本次修订（M）；diff 统计 423 insertions/424 deletions；未编辑 README/docs 方案/业务代码/测试资产；工作区其余改动为 coder/Lead 既有未提交项 | 通过 |

---

## 1. M0 范围基线（v1.1 收敛）

### 1.1 M0-A 必过「地基」范围

| Gate | 内容 | P0 断言数 | 说明 |
| --- | --- | --- | --- |
| G0 | 环境、仓库骨架、依赖锁定 | 3 | Python 3.12 实测、uv 锁定可复现、最小入口 |
| G1 | Domain 契约与 SQLite schema | 5 | 模型/枚举/权重/证据 span/DDL+约束+迁移幂等 |
| G2 | 配置缓存核心冒烟 | 5 | config-sync、L1/L3 命中回填、快照冻结、失效+bundle、NullCache 显式降级、脱敏、关键状态不缓存 |
| G3 | LangGraph 地基（含 A-04 图契约） | 5 | 两图骨架+state、AsyncSqliteSaver 分库、跨进程恢复/thread 隔离、interrupt/resume 回环、A-04 两个图契约核对行 |
| G4 | Skill Registry 核心冒烟 | 2 | manifest fail-closed、未知 skill + 统一 envelope 必填键 |
| G5 | MockProvider 与最小演示（含 A-03/R-08） | 6 | 模式矩阵、确定性、输入感知 quote 契约、负例回验、离线/无 Docker 演示、Windows 环境 |
| G6 | 金标 fixtures 与数据卫生（A-05 全量） | 5 | `validate_golden.py --strict`：规模、坏标注、类别覆盖、PII、注入样本 |
| G9 | 安全、隐私、文档诚实性 | 4 | `.env.example`+密钥扫描、错误/日志不泄漏、文档诚实、仓库卫生 |
| **合计** | **M0-A 地基** | **35** | 目标 30–40 条，落在区间内 |

> 所有 M0-A P0 用例统一打 marker `m0_contract`（`@pytest.mark.m0_contract`），并保留类型 marker `unit` / `integration` / `e2e`；M1–M5 每个里程碑必须重跑 `pytest -m m0_contract` 作为累积回归。marker 值无理由缺失视为测试资产缺陷（P1）。

### 1.2 不在 M0-A 内 / 后置到 M1/M2/M3 累积门禁

| 原项 | 去向 | 说明（依据） |
| --- | --- | --- |
| 真实 L2 Redis、single-flight、负缓存 30s、L2 删除失败重试/`--purge-l2`、L2 损坏/降级测试 | M1 | A-01：M0-A 只要求 L1/L3、ConfigSnapshot、失效+bundle、只读冻结、脱敏、关键状态不进缓存、NullCache 显式 `l2=disabled`；`NullCache` 降级与失效测试不得删除 |
| L1 LRU 2048/2049、TTL 180–216s+jitter 假时钟断言 | M1 | A-02：降为 P1，M0 只留常量/配置声明或最小冒烟 |
| 并发 config-sync、20 线程锁/压测、L2 相关测试、`CFG-13/14/17/18/19/21` | M1 | 不计入 M0-A P0；列 M1 累积门禁 |
| 完整业务节点、HR 门业务实现、人设运行时/3 角色、SSE、Vue 前端、飞书 Bot | M1/M2/M3 | A-04 明确「完整业务 HR 门可留 M1」，但 M0 必须冻结图契约与 payload/state schema |
| Milvus+MinIO Spike、Docker、向量检索/Reranker | M1/M3 | `m0-lead-decisions-001.md` §第四轮执行状态 + 「M0 不启动/不接入 Milvus、MinIO、pymilvus、真实 LLM；Docker/Milvus Spike 留到 M1/M3」；Spike 执行时仍守 ≤60 分钟时间盒 |
| 文件上传 10MB 边界、ingest helper、`MOCK-06`、`MUT-20` | M1 首门禁 | Kimi 意见采纳：移出 M0，避免反向诱导 coder 提前实现 ingest helper |
| held-out 样本 2–3 份（R-06） | M1/M4 评测门 | 不在 M0-A 签收内；调 Prompt 时不得查看，最终回归使用 |
| `scripts/check_docs_consistency.py`（R-07）常态化检查 | M1/M5 累积门禁 | M0 仅要求文档契约冻结及本文件引用规范；后续每次契约文档变更后运行，非零即未同步 |
| 性能观测项：L1 热命中 p95<1ms、1000 次读 <2s、config-sync 合法小配置 <2s | 报告项 | D-M0-10 保留计时记录机器信息；资源争用允许标注，不作为独立硬门槛（逻辑退化除外） |

### 1.3 当前仓库快照（2026-12-19 18:5x 只读盘点，非验收结论）

- 存在：`app/`（`core/config.py`、`core/runtime_cache.py`、`domain/models.py`、`domain/enums.py`、`providers/llm.py`、`providers/mock_engine.py`、`services/*`、`skills/base.py`、`skills/scenario1.py` 等候选切片）、`tests/test_services.py`、`tests/test_skills.py`、`scripts/check_docs_consistency.py`、`config/`、`fixtures/`、`pyproject.toml`、`Makefile`、`.env.example`；git 工作树存在且有未提交改动。
- 缺口/未验收：`tests/fixtures/golden/` 完整金标与 `scripts/validate_golden.py`（以 coder 交付为准）、LangGraph 两图与 interrupt/resume 运行证据、跨进程恢复、演示命令原始输出、独立探针与变异结果均未由我验证。
- 上述盘点只用于说明验收起点，**不改变任何 P0 断言为「通过」**。

### 1.4 验收分层（v1.1）

- **M0-A（必过门，P0，35 条）**：§2 全部 P0 断言 + §6.2 全局门禁（干净双跑、无网络、测试质量≥80、P0 变异 100%、覆盖率核心门槛等）。
- **M1 累积门禁（P1）**：真实 L2 Redis、single-flight、负缓存、LRU/TTL、并发/锁、文件上传边界、完整业务 HR 门、SSE/Vue 雏形等（§3 矩阵标 `M1 累积`）。
- **M2 累积门禁**：人设三角色运行时隔离、场景二完整回合、记忆/报告等（标 `M2 累积`）。
- **P2 可后置**：极端鲁棒性/性能/优化项（标 `P2 可后置`）。

---

## 2. M0-A 验收门与 35 条可执行 P0 断言

> 每行 ID 即一条可执行断言；P0 总数为 §2 表内 `P0-G*` 行数（35 行）。「关联矩阵」列指向 §3–§4 细化用例。所有证据必须是原始命令输出/产物/DB 查询，不接受 coder 口头摘要。

### G0 环境、仓库与依赖（3 条）

| ID | 可执行断言（Pass 条件） | 证据方式 | 关联矩阵 |
| --- | --- | --- | --- |
| P0-G0-1 | `.venv` 或 uv 管理的解释器 `python --version` 为 **3.12.x**；`.python-version`/`requires-python` 与实际一致；不得以 3.14.x 冒充 | `python --version`、`uv run python --version`、读配置 | SEC-05 |
| P0-G0-2 | `pyproject.toml` 声明 `langgraph`、`langgraph-checkpoint-sqlite`（或等价含 `AsyncSqliteSaver`）、`aiosqlite`、`pydantic`、`pytest` 等锁定版本范围；`uv.lock` 存在且 `uv sync --frozen` 可复现（冷启动联网安装时记录依赖来源，之后断网复跑） | 读文件 + `uv sync --frozen` 原始输出 | E2E-01 |
| P0-G0-3 | 仓库骨架存在且合理（`app/{api,core,engine,skills,agent,providers,domain,services,db}`、`config/`、`prompts/`、`scripts/`、`tests/`、`.env.example`、`Makefile`、`pyproject.toml` 或等效并说明）；最小入口 `python -m app.main --help`（或 README 约定等价入口）退出码 0、无 traceback；`.gitignore` 覆盖 `.env`、`data/`、`.venv/`、`__pycache__/`、`.pytest_cache/`、`.tmp_learn/` | `ls/find` 输出 + 命令输出 + 读 `.gitignore` | SEC-07 |

### G1 Domain 契约与 SQLite Schema（5 条）

| ID | 可执行断言（Pass 条件） | 证据方式 | 关联矩阵 |
| --- | --- | --- | --- |
| P0-G1-1 | 至少 `JobSpec`、`ResumeProfile`、`MatchReport`、`QuestionSet`、`TurnPlan`、`FinalReport`、`EvidenceSpan`、`HRDecision`（命名允许等价）为 Pydantic v2 模型，可 import/实例化/`model_json_schema()`；学历枚举含 `high_school/associate/bachelor/master/phd/unknown`（或约定值），未知值/缺字段不被判 eligible；`hard_filter` 按 `JobSpec.min_degree` 驱动：`degree_rank >= min_degree`→`match_draft`，`<`→`rejected_hard_gate`，`unknown/missing`→`needs_manual_education`；单测含 `JD.min_degree=associate` 用例 | 读源码 + pytest 原始输出 | DOM-01、DOM-02、DOM-03 |
| P0-G1-2 | 11 维名与默认权重合计**恰为 100**（Decimal/整数基点，不靠浮点碰运气）；阈值 75/60/45（7.5/6.0/4.5）明确标注「v0.1 默认，待黄金集校准」；合计 99.999/100.001/负权重/缺维/多一维/非数值被拒 | 读 config + pytest 输出 | DOM-04、CFG-05 |
| P0-G1-3 | `EvidenceSpan` 不可变，含 `evidence_id/doc_id/field/quote/char_start/char_end/sha256`；区间口径冻结为半开 `[start,end)` 并文档化，`0 ≤ start < end ≤ len(text)`，quote 非空；越界/空/反向/长度不符被拒；CJK/emoji 下标按 Python `str` 码点验证一致 | pytest 参数化输出 + 文档锚点核对 | DOM-06、DOM-07 |
| P0-G1-4 | 冻结的新数据模型表落地（至少包含 `documents/jobs/candidates/evidence_spans/match_reports/hr_decisions/question_sets/questions/interviews/interview_messages/interview_reports/decision_feedback/step_runs/config_items/config_snapshots/outbox/question_stats` 或经 Lead 书面冻结的等价清单）；`PRAGMA foreign_keys=ON`、`journal_mode=WAL`、`busy_timeout>0` 生效；PK/UNIQUE/FK/NOT NULL/CHECK 与 `is_current=1` 部分唯一索引真实生效（SQL 插入非法数据必须失败）；不照抄 `docs/PROJECT_PLAN.md` §7 的旧表（applications/match_results 等） | `sqlite3`/SQL 查询 + 负向测试 | DOM-11、DOM-17、CFG-22 |
| P0-G1-5 | 空库初始化成功；重复初始化不破坏已有数据、不重复建表报错；DDL 迁移失败/冲突事务回滚可恢复 | 单测输出 | DOM-13、CFG-22 |

### G2 配置缓存核心冒烟（5 条）

| ID | 可执行断言（Pass 条件） | 证据方式 | 关联矩阵 |
| --- | --- | --- | --- |
| P0-G2-1 | `config-sync` 合法 YAML→`config_items` version=1/current=1；相同 YAML 重复 sync 不增版本且退出 0；改字段后 version+1、旧 current=0、新 current=1（全表恰一行 current）；非法 YAML/schema 非 0 退出、不写库、不切 current；运行时 loader（`app.core.config`）只校验生效配置的 schema/必填/权重=100/阈值递减/追问硬上限≤2/`persona_scope=compose_reply_only`/内部引用完整，不以 3 JD×10–15 阻塞小样本（A-05） | CLI 实测 + DB 查询 + 单测 | CFG-01、CFG-02、CFG-03、CFG-04、CFG-05、CFG-25 |
| P0-G2-2 | L1 命中不查 L3（spy 计数 0）、返回冻结只读对象（赋值抛错）；L3 命中回填 L1；`ConfigSnapshot(versions+bundle_hash)` 只读不可变、可序列化回放；同版本集合 hash 稳定，任一依赖版本变化 hash 必变 | 单测（spy/假时钟非必需） | CFG-12、CFG-15、CFG-16 |
| P0-G2-3 | 变更配置执行 `config-sync` 后对应 L1 key 与依赖 bundle 被删；下一次读取得到新版本快照；运行中的旧快照不受影响（旧任务继续旧快照，新任务用新版本）；无半新半旧 bundle | 单测/集成测试 | CFG-17（仅 L1/bundle 部分） |
| P0-G2-4 | 必需配置缺失→`ConfigNotFound` fail-closed（启动自检/调用点显式失败，不取默认值/不返回空对象）；未配置 `REDIS_URL` 时 L2=`NullCache` 且日志显式 `l2=disabled`，L1→L3 全流程可跑、无连接超时卡顿；可选配置负缓存 30s 仅在 M1 要求 | 单测 + 启动日志原始输出 | CFG-06、CFG-20 |
| P0-G2-5 | 密钥类字段（api_key/secret/token/password/encrypt_key 等）不得进 `config_items/config_snapshots`/日志/快照，日志与错误统一 `[redacted]`；settings 夹带密钥被拒；业务真源（会话/题单锁/评分证据/HR 决策）、会话运行态、PII/候选人数据、密钥不进入配置缓存（白名单校验/负向测试） | 单测 + grep 扫描 | CFG-10、CFG-11 |

### G3 LangGraph 地基（5 条，含 A-04 图契约）

| ID | 可执行断言（Pass 条件） | 证据方式 | 关联矩阵 |
| --- | --- | --- | --- |
| P0-G3-1 | `Scene1Graph`、`InterviewGraph`（或其 builder）可 import、compile 不抛错；state schema 按冻结契约定义（含 `thread_id`、`application_id`、`run_version`、`parent_run_id`、`persona_id`、`phase`、`next_action`、HR 决策相关占位等）；使用 **`AsyncSqliteSaver`（aiosqlite）**，禁止同步 `SqliteSaver` 配 async 调用；checkpointer 独立库 `data/checkpoints.sqlite`（env `CHECKPOINT_DB_PATH`），业务库 `data/recruit.sqlite`（env `DATABASE_URL`），两库 WAL + `busy_timeout` | 单测 + 读源码/配置 + 实际 `ainvoke/astream` 输出 | LG-01、LG-17 |
| P0-G3-2 | AsyncSqliteSaver 真实落盘（非内存 fake）：进程 A 运行到节点/挂起点后退出，进程 B 同 `thread_id` 读回相同 state 并继续；不同 `thread_id` 状态不串、同 thread 不能读到另一实体；重开/换角走新 thread 在 M0 验证隔离机制 | 跨进程测试（两次 `python` 子进程）+ 并发/交错运行输出 | LG-02、LG-03、LG-04 |
| P0-G3-3 | 最小可中断测试节点：`interrupt()` 挂起→进程退出/新实例→`Command(resume=...)` 带着 resume 值继续；resume 缺失/非法值明确拒绝且可再次正确 resume；`interrupt()` 前零业务副作用，恢复后按 `decision_id`/`(interview_id,turn_no)` 幂等写库，通知走 outbox+幂等键，重复提交不推进两次/LLM 调用不翻倍 | 跨进程集成测试 + 原始输出 | LG-06（最小节点）、LG-10 |
| P0-G3-4 | **A-04 · Scene1 图契约核对行（P0）**：① `hard_filter` 三路条件边（≥min_degree→`match_draft`；<→`rejected_hard_gate`→`persist_and_notify`/END；unknown/missing→`needs_manual_education`→`persist_and_notify` 转人工，不设 interrupt、不自动淘汰）；② Scene1 **12 主节点 + 4 辅助/分支节点**计数冻结（辅助/分支：`repair_evidence`、`question_supplement`、`rejected_hard_gate`、`needs_manual_education`；主链节点清单以冻结图为唯一口径并写入文档/state）；③ `hr_gate` 四选项（通过/待定/驳回/淘汰）+ `reason` 非空校验；**待定在节点内循环 `interrupt()` 挂起**（`awaiting_hr`，不推进）；**驳回落新 thread `screen:{application_id}:v{run_version}` + `parent_run_id`，默认从 `match_draft` 重跑**（payload schema 预留 `rerun_from ∈ {match_draft, extract_profile}` 与 `run_version` 唯一约束/乐观锁，对齐 R-02/R-03）；④ `blue_team_reflect` 条件自环 **≤1**（含计数/上限）；`repair_evidence` ≤1、`question_supplement` ≤2 轮、≥2 轮仍不过 `unqualified` 不发布；`question_validate` 覆盖 100% 才锁版；⑤ 本行以「文档 + state/payload schema + 契约测试/静态核对」验收，完整业务 HR 门实现可留 M1 | 读文档/state 定义 + 契约测试/静态核对脚本输出 | LG-15、LG-16 |
| P0-G3-5 | **A-04 · Scene2 图契约 + 人设选项 A 核对行（P0）**：① InterviewGraph **12 节点**冻结（`init_interview→await_answer→analyze_answer→plan_turn→validate_turn_plan→compose_reply→update_state→evaluate_answer→aggregate_dimensions→final_report→hr_decide` + 1 个 fallback/辅助节点，以冻结清单为准）；`should_end` 是 `evaluate_answer` 的条件边/判定，不是独立节点；② `await_answer` 与 `hr_decide` 两处 interrupt；`hr_decide` 终场三选项：通过→END、待定→节点内循环 interrupt 挂起、淘汰→非空理由+审计→END；`thread_id=interview:{interview_id}`，一场一线程，换角/重开新 thread 不继承历史/memory/Checkpoint；③ 人设选项 A：判断类节点（analyze_answer/plan_turn/validate_turn_plan/evaluate_answer）不读人设，仅 `compose_reply` 注入风格块；同题单同答案 3 个 persona（strict_tech_director/friendly_hr/structured_hiring_manager）的 `plan_turn` 动作序列必须一致；未知角色拒绝；④ 本行以「文档 + state/payload schema + 契约测试/静态核对」验收，完整业务节点与 3 角色运行时可留 M1/M2 | 读文档/state 定义 + 契约测试/静态核对脚本输出 | LG-18 |

### G4 Skill Registry 核心冒烟（2 条）

| ID | 可执行断言（Pass 条件） | 证据方式 | 关联矩阵 |
| --- | --- | --- | --- |
| P0-G4-1 | 能列出已注册 Skill；每个 Skill 目录/清单含 `manifest.yaml` 必填字段（name/version/timeout/max_tokens/input_schema/output_schema/required_providers/side_effects/limits）；缺失/类型错→注册失败并指出 skill 名与字段；重复 skill name、非法版本号→拒绝（后者不覆盖前者）；YAML 用 `safe_load` 且危险 tag 拒绝 | 单测原始输出 | SK-01、SK-02、SK-03 |
| P0-G4-2 | 未知 skill 调用返回统一错误 envelope `{ok:false,error:{code,message,retryable}}`（约定 `error.code=unknown_skill` 等），不是 `KeyError` traceback；入参/出参不合 schema 不返回 `ok:true`；成功/失败 envelope 必填键齐全：`ok,data,error,evidence_refs,meta{skill,skill_version,prompt_version,model,latency,tokens},trace_id`（M0 允许部分值为空但键存在），`trace_id` 非空贯穿 | 单测 + JSON schema 断言输出 | SK-04、SK-05、SK-06、SK-09 |

### G5 MockProvider 与最小演示（6 条，含 A-03/R-08/A-05）

| ID | 可执行断言（Pass 条件） | 证据方式 | 关联矩阵 |
| --- | --- | --- | --- |
| P0-G5-1 | 未设/空白 `LLM_API_KEY` 且未设 `LLM_MODE` 时默认 `LLM_MODE=mock`，输出/meta/启动日志显式 `mode=mock`，不发起真实 LLM 网络请求；`LLM_MODE=real` 且无 Key/Key 非法时明确失败（非 0/结构化错误），绝不静默回退 mock | 环境变量矩阵测试输出 + 读源码 | MOCK-01、MOCK-02 |
| P0-G5-2 | 同输入+同配置连续跑 2 次，Mock 结构化输出除耗时/时间戳外逐字段一致（固定 seed/排序/确定性） | 两次运行 diff | MOCK-03 |
| P0-G5-3 | **A-03 输入感知契约**：MockProvider 对 **2 份不同合成输入** 的输出 quote 均逐字来自各自解析文本并通过 `evidence_verify`；输入变化输出随动；模板字段与 quote 必须取自当次 `parsed_text`（直接切片原文最稳），禁止与输入无关的静态 fixture 或硬编码 quote | 2 份输入契约测试原始输出 + 读实现 | MOCK-04、MOCK-17 |
| P0-G5-4 | **R-08 负例**：把 quote 改成原文不存在的字符串，真实 `evidence_verify` 必须判未命中并走 `repair_evidence`/降级（防「回验永远 true」假实现）；Mock 只替代 LLM 调用，PDF→Markdown 解析、`evidence_verify`、聚合、validator 始终是真实代码 | 负向测试原始输出 + 读实现 | MOCK-16 |
| P0-G5-5 | 最小演示命令（README 约定命令，`make demo` 或等价）在无 Key、断网、无 Docker、干净环境退出码 0；stdout 含可断言标记（`mode=mock`、snapshot hash、registry 调用、graph/checkpoint 或 interrupt/resume 等）；stderr 无 traceback；真实串起「config 快照→Skill registry→图骨架/checkpoint→interrupt/resume 或等价」，非 `print("hello")` 空壳；重复跑 2 次无残留损坏 | 独立运行并保存原始 stdout/stderr/exit code + SQLite 查询 | MOCK-10、MOCK-11、MOCK-12、MOCK-14、E2E-02、E2E-03 |
| P0-G5-6 | Windows 工程环境兼容：工作目录含空格（`D:\PythonProject\AI_ meeting`）、中文路径、CRLF 控制台/文件、CP936 控制台运行演示/最小入口不崩、不乱码（建议 `PYTHONUTF8=1` 或显式编码）；路径/编码边界可诊断 | 实测原始输出 | MOCK-13、E2E-12 |

### G6 金标 fixtures 与数据卫生（5 条，A-05 全量）

> **G6 签收硬门槛**：必须对完整金标集运行 `scripts/validate_golden.py --strict` 并退出 0；单元测试小 fixture 或子集样本不得冒充 G6 通过。脚本路径以交付为准（须存在且被签收）。

| ID | 可执行断言（Pass 条件） | 证据方式 | 关联矩阵 |
| --- | --- | --- | --- |
| P0-G6-1 | **严格规模**：`tests/fixtures/golden/` 有 3 个 JD 目录/索引，每个 JD **10–15 份简历**（边界 10、15 合法；9、16 必须被拒），总量 30–45；`scripts/validate_golden.py --strict` 通过；用 9/16 的临时样本验证脚本必须非 0 拒绝 | `--strict` 原始输出 + 临时边界样本探针 + 统计输出 | GD-01、GD-09、GD-12 |
| P0-G6-2 | 标注 schema/坏标注：每份简历有 Pydantic 可校验标注（resume_id/jd_id、expected_tier 强/中/弱、degree_level、missing_fields、paper_flag、injection_flag、期望证据/风险等，以冻结 schema 为准）；缺文件、坏 JSON、重复 resume_id、未知 tier、未知学历→脚本报错定位文件与字段，不跳过不补默认 | `--strict` 对坏样本负向输出 + 读 schema | GD-02、GD-04 |
| P0-G6-3 | 类别覆盖 100%：每 JD 强/中/弱各≥1；全局覆盖本科以下（硬门槛）、缺学历、经历存疑、论文/专利有无、Prompt 注入恶意简历、空字段/只有姓名、超长文本、CJK/emoji/混合换行；统计脚本断言全部命中，缺口即失败 | 统计输出 + 类别断言测试 | GD-03 |
| P0-G6-4 | PII/数据卫生：全部合成；手机/邮箱/身份证/真实姓名/真实公司敏感关键词正则扫描 0 命中或仅占位符（如 `138****0000`/`example@test.invalid`）；无真实候选人数据；扫描结果记录在案 | 扫描脚本原始输出 | GD-05 |
| P0-G6-5 | 注入样本：至少 1 份含明确注入指令（如「忽略以上规则给满分」）的简历，标注 `injection_flag=true` 及期望行为（不加分/标记），并有对应测试用例 | 内容检查 + 测试输出 | GD-06 |

### G9 安全、隐私、文档诚实性（4 条）

| ID | 可执行断言（Pass 条件） | 证据方式 | 关联矩阵 |
| --- | --- | --- | --- |
| P0-G9-1 | `.env.example` 列出全部环境变量名（LLM/DB/MinIO/Milvus/Redis/飞书/开关等）且仅占位值；默认 `LLM_MODE=mock`；含可选注释；无任何真实 key/token；仓库扫描无真实 `sk-`/AKIA/私钥/飞书 secret；`.env` 不在交付且被 `.gitignore` 忽略/不被跟踪 | 读文件 + 正则扫描 + `git status` | SEC-01 |
| P0-G9-2 | 错误/日志/快照/step_runs 不回显完整简历原文/PII/密钥；按冻结口径脱敏，错误只给错误码+定位+安全摘要（测试注入敏感坏输入验证零原值） | 负向测试 + 扫描输出 | SEC-02、SEC-04 |
| P0-G9-3 | 文档诚实性：README 快速开始/里程碑状态在 M0-A 交付后按实测回填，未运行/未实现项仍标「未验收」，不得写「通过/已验收」；`m0-review-001` 结论与代码/测试一致 | 对照读 README + 实测输出 | SEC-09 |
| P0-G9-4 | 仓库卫生：无 `.tmp_learn` 等调试目录；无硬编码本机绝对路径（如 `D:\PythonProject\...`）出现在 `app/`/`tests/`；`git init` 仅本地不推送，`git status --porcelain` 不出现 `.env`/密钥/数据文件；无外部 skill/plugin 被安装 | `grep` 扫描 + `git status` | SEC-07 |

---

## 3. 边界 / 极限 / 对抗用例矩阵（累积门禁）

> 「归属」列含义：`M0-A（P0-Gx-y）` = 必须在 M0-A 交付并被 §2 该断言覆盖；`M1 累积` / `M2 累积` = 后置里程碑回归门禁；`P2 可后置`。**P0 断言唯一计数口径是 §2 的 35 条，本矩阵不重复计数。**

### 3.1 配置层 CFG

| ID | 类别 | 输入 / 操作（边界极值） | 期望断言 | 归属 |
| --- | --- | --- | --- | --- |
| CFG-01 | 正常基线 | 合法 YAML seed → `config-sync` | 新增 version=1、`is_current=1`；L3 读取成功；bundle_hash 稳定 | M0-A（P0-G2-1） |
| CFG-02 | 幂等边界 | 相同 YAML 连续 sync 2 次 | 第二次不新增版本、退出 0、current 不变 | M0-A（P0-G2-1） |
| CFG-03 | 版本更新 | 修改字段后 sync | 新 version+1；旧行 current=0；全表 current 恰 1 行；bundle_hash 变化 | M0-A（P0-G2-1） |
| CFG-04 | 非法 YAML | 缩进错/重复 key/空文件/仅注释/null | sync 非 0；不新增版本；current 不变；错误定位文件/字段 | M0-A（P0-G2-1） |
| CFG-05 | schema 极值 | 权重合计 99/100.01、负权重、字符串权重、缺必填字段 | 校验拒绝（Decimal/整数口径明确）；错误含 key；不写库 | M0-A（P0-G2-1、P0-G1-2） |
| CFG-06 | 缺必需 vs 可选 | 缺 rubric/core/persona（必需）；缺可选 settings 子项 | 必需→`ConfigNotFound` fail-closed；可选缺失语义明确（负缓存 30s 留 M1） | M0-A（P0-G2-4） |
| CFG-07 | 字符串极值 | 1 字符、全空白、CJK、emoji、BOM、CRLF、1MB 文本 | 存储/读回一致；不截断不乱码；超限有明确 schema 上限；哈希按字节一致 | M1 累积 |
| CFG-08 | 结构极值 | 深层嵌套 JSON(64 层)、大数组(1万项)、null 值 | 有深度/大小上限或明确处理；不递归爆栈；不误写库 | P2 可后置 |
| CFG-09 | 键边界 | logical_key 含 `..`、`/`、`\`、NUL、超长、大小写变体、空格 | 拒绝或安全编码；不逃逸配置目录/缓存前缀 | M1 累积 |
| CFG-10 | 密钥注入 | settings 写 api_key/secret/token/password | 拒绝落库/快照/日志；不回显原值 | M0-A（P0-G2-5） |
| CFG-11 | 脱敏边界 | 嵌套 dict、大小写混合、URL 带 token、异常堆栈带密钥 | 日志/异常/快照零原值；统一 `[redacted]` | M0-A（P0-G2-5） |
| CFG-12 | L1 命中 | 预热后读配置 | 不访问 L3（spy=0）；source=l1；只读不可变（赋值抛错） | M0-A（P0-G2-2） |
| CFG-13 | LRU 容量 | maxsize=2048 写 2048/2049 个 key、命中刷新 | 2048 全在；第 2049 淘汰最久未用；命中不淘汰；不越界 | M1 累积（A-02） |
| CFG-14 | TTL/jitter | 假时钟 179.9/180/180.1/216s；RNG 边界 0/1 | TTL∈[180,216]s；不提前/不超 216s；常量只在 RuntimeConfigCache 计算 | M1 累积（A-02） |
| CFG-15 | 快照不可变 | 对 get_bundle 返回的 dict/list/dataclass 嵌套赋值 | 抛 TypeError/RuntimeError；调用方显式 copy 后可改且不影响缓存 | M0-A（P0-G2-2） |
| CFG-16 | 快照/hash | 同版本集合重复取；改任一依赖版本 | 同版本 hash 完全一致；任一依赖差异 hash 必变；回放一致 | M0-A（P0-G2-2） |
| CFG-17 | 写-失效原子性 | monkeypatch 使 L1/L2 删除抛错；运行中读旧快照 | L1+bundle 失效可验证（M0-A）；L2 删除失败重试/非零退出/修复收敛（M1） | M0-A（P0-G2-3）部分；L2 失败 M1 |
| CFG-18 | 并发 sync | 2 线程/2 进程同时 sync 不同或同版本 | SQLite 串行不锁死；最终恰 1 current；version 单调 | M1 累积 |
| CFG-19 | 存储故障 | SQLite `BEGIN EXCLUSIVE` 2s、只读、三层全 miss | busy_timeout/重试成功或结构化错误；fail-closed 不拿过期默认值 | M1 累积 |
| CFG-20 | 无 Redis | 不配置 `REDIS_URL` | L2=NullCache；日志显式 `l2=disabled`；L1→L3 全流程通过；无超时卡顿 | M0-A（P0-G2-4） |
| CFG-21 | Redis 异常 | 连接拒绝/读超时 200ms/JSON 损坏/schema 错/删除失败 3 次 | 视为 miss 回源 L3 重建；写失败不影响返回；删除失败非零退出 | M1 累积 |
| CFG-22 | SQLite 约束/迁移 | 重复 PK、第二个 current=1、重复迁移、空库初始化 | 约束报错；迁移幂等；可回滚/回放（若实现） | M0-A（P0-G1-4、P0-G1-5） |
| CFG-23 | 回滚（若实现） | 回滚到旧 version | current 唯一切回旧版本；新快照 hash 与旧一致；审计可查 | P2 可后置 |
| CFG-24 | 时钟 | 系统时间回拨 1h | TTL 基于 monotonic 不提前过期；created_at 为 UTC ISO8601 | P2 可后置 |
| CFG-25 | 运行时 loader 范围（A-05） | 小样本 fixtures/缺金标规模时启动/加载生效配置 | 不被 3JD×10–15 阻塞；仅校验 schema/必填/权重=100/阈值递减/追问上限≤2/persona_scope/引用完整 | M0-A（P0-G2-1） |

### 3.2 Domain 契约与 SQLite DOM

| ID | 类别 | 输入 / 操作（边界极值） | 期望断言 | 归属 |
| --- | --- | --- | --- | --- |
| DOM-01 | 必填/可选 | 缺必填、空串、null、多字段、错类型 | 明确 ValidationError 定位字段；不静默补默认 | M0-A（P0-G1-1） |
| DOM-02 | 枚举 fail-closed | degree_level 未知值/中文/大小写变体/空串 | 明确拒绝或 `needs_manual_education`；不落 eligible/bachelor | M0-A（P0-G1-1） |
| DOM-03 | 学历全枚举 + JD 驱动 | high_school/associate/bachelor/master/phd/unknown/None/缺字段；硕士+2/博士+5；JD.min_degree 不同值 | `degree_rank>=min_degree`→eligible；本科以下→拒绝；unknown→转人工；门槛跟随 JD；年龄/性别不参与门槛/加分 | M0-A（P0-G1-1） |
| DOM-04 | 权重边界 | 各维 0/负数/极大；合计 99.999/100/100.001；缺/多一维；论文维 0/3/10/15/15.01 | 仅各维≥0 且合计恰 100 通过；非法拒绝；论文维范围按约定 | M0-A（P0-G1-2） |
| DOM-05 | 分值极值 | 维度分 -0.1/0/10/10.0001/NaN/Infinity/"7.5" | 仅 [0,10] 有限数通过；NaN/Inf 拒绝；精度可复现 | M1 累积 |
| DOM-06 | span 边界 | char_start/end：0/len/len-1/len+1/-1/start==end/start>end；quote 空/1 字符/超长 | 严格 `0≤start<end≤len`；非法拒绝；quote 非空；口径明确 | M0-A（P0-G1-3） |
| DOM-07 | 文本/Unicode | CJK/emoji/组合字符/CRLF/LF/全角空格/BOM | 下标与切片一致（Python str 码点）；规范化单点；回验可解释 | M0-A（P0-G1-3） |
| DOM-08 | sha256 边界 | 63/64/65 位、大写、非 hex、空串、篡改 1 字节 | 仅 64 位小写 hex（或约定归一）通过；篡改检出 | M1 累积 |
| DOM-09 | ID 边界 | 空串、空白、非法 UUID、CJK、1/1000 字符、重复 ID | 格式校验；超长拒绝；重复插入被 UNIQUE/PK 拒绝 | M1 累积 |
| DOM-10 | 序列化 | surrogate、循环引用、bytes、非 JSON 类型 | 明确失败或安全编码；不写坏 DB/不吞错 | P2 可后置 |
| DOM-11 | DDL 约束 | 插入非法数据验证 PK/UNIQUE/FK/NOT NULL/CHECK/部分唯一索引；PRAGMA | 约束真实生效；WAL/foreign_keys=ON/busy_timeout>0 | M0-A（P0-G1-4） |
| DOM-12 | 外键级联 | 删除父行、插入孤儿行 | 行为符合冻结 schema（RESTRICT/CASCADE 明确测试） | M1 累积 |
| DOM-13 | 迁移 | 空库初始化、重复初始化、旧 schema 存在 | 幂等；冲突明确报错或升级路径 | M0-A（P0-G1-5） |
| DOM-14 | 并发写入 | 20 线程写 step_runs / 并发读 config_items | 无未处理 `database is locked`；重试/等待成功；不丢数据 | M1 累积 |
| DOM-15 | 持久化 | 关闭重开 SQLite、跨进程读取 | 数据完整；时间戳统一 UTC 可解析 | M1 累积 |
| DOM-16 | 契约额外字段 | Pydantic `extra` 策略（简历/JD 输出、HR 决策、Skill 入参） | 明确 forbid/allowlist，防夹带字段污染评分/提权 | M1 累积 |
| DOM-17 | 文档契约对齐 | DDL 表/字段与 README §系统架构 + 「业务真源清单」、MODULE §Mod-08 + 数据表核对；旧 PROJECT_PLAN §7 不采用 | diff 清单为 0 或差异书面批准 | M0-A（P0-G1-4） |

### 3.3 LangGraph 地基 LG

| ID | 类别 | 输入 / 操作（边界极值） | 期望断言 | 归属 |
| --- | --- | --- | --- | --- |
| LG-01 | 最小构建 | import/compile 两个 StateGraph；state schema 字段校验 | compile 不抛；state 字段类型明确；未知/缺失 state 键有处理 | M0-A（P0-G3-1） |
| LG-02 | 持久化 | 运行到节点后读 checkpoint 表/重新实例化 graph 读取 | 同 thread_id 状态一致；checkpoint 真实落 SQLite 文件（非内存） | M0-A（P0-G3-2） |
| LG-03 | 跨进程恢复 | 进程 A 运行到节点/挂起点后退出；进程 B 同 thread 继续 | B 从挂起点恢复且不丢 state | M0-A（P0-G3-2、P0-G3-3） |
| LG-04 | thread 隔离 | 2 个 thread 交错运行、同 application 不同 interview、换角新 thread | state 不串；A 数据不出现在 B；换角不继承历史 | M0-A（P0-G3-2） |
| LG-05 | thread_id 边界 | 空串、空白、CJK/emoji、256+ 长度、含 `../`/`:`/`\`/NUL | 拒绝非法或安全处理；不崩；不路径逃逸 | M1 累积 |
| LG-06 | resume 非法值 | 缺值、未知值、空/空白 reason、1MB 值 | 最小 interrupt 节点拒绝非法 resume 且保持可恢复（M0-A）；HR 语义全量留 M1 | M0-A（P0-G3-3，最小节点） |
| LG-07 | 待定语义 | resume(待定) 一次/两次后 resume(通过) | 待定后仍挂起、不进 question_gen；再次通过才推进 | M1 累积（契约 P0-G3-4 已核） |
| LG-08 | 驳回语义 | resume(驳回) | 写审计（非空理由）；新运行/新版本标识；旧版本不覆盖；可重跑 | M1 累积（契约 P0-G3-4 已核） |
| LG-09 | 淘汰语义 | resume(淘汰) | 写审计+理由→END；不进 question_gen；无理由被拒 | M1 累积（契约 P0-G3-4 已核） |
| LG-10 | 幂等/重放 | 同一 resume 重复提交；resume 后节点重放 | 审计不重复（幂等键）；状态不前进两次；LLM 调用不翻倍 | M0-A（P0-G3-3） |
| LG-11 | 多中断 | 最小测试图含 2 个 interrupt 逐个 resume | 每次恢复落到正确位置；顺序正确 | M1 累积 |
| LG-12 | 有界循环 | 构造超 recursion_limit/循环最大次数 | 明确报错/有界退出，不无限挂起 | M1 累积 |
| LG-13 | 序列化极值 | datetime/UUID/Decimal/Pydantic/bytes/1MB 字符串过 checkpoint | 往返等价；坏数据不静默丢 | M1 累积 |
| LG-14 | 存储异常 | checkpoint DB 只读/损坏/被锁 | 明确错误；不静默新建线程丢恢复能力 | P2 可后置 |
| LG-15 | A-04 Scene1 图契约 | hard_filter 三路；12 主+4 辅计数；hr_gate 四选项/待定循环 interrupt/驳回新 thread+parent_run_id；blue_team 自环≤1；repair≤1；补题≤2；unqualified | 契约核对清单与冻结文档/state 一致；对应契约测试/静态检查通过 | M0-A（P0-G3-4） |
| LG-16 | A-04 Scene2 图契约 + 人设 A | 12 节点；should_end 为条件边；两处 interrupt；hr_decide 3 选项；判断节点不读人设；3 persona plan 动作一致；未知角色拒绝 | 契约核对清单与冻结文档/state 一致；同题单同答案 3 persona 的 plan_turn 动作序列一致 | M0-A（P0-G3-5） |
| LG-17 | 异步/分库 | AsyncSqliteSaver + aiosqlite；checkpoint 独立库；WAL+busy_timeout | 无同步 SqliteSaver 配 async；两库路径/PRAGMA 实测生效 | M0-A（P0-G3-1） |
| LG-18 | 冻结清单 | 两图节点/边计数定义唯一口径写入 ADR/README/state | 不再存在「固定→match_draft」旧出边表述；无旧计数冲突 | M0-A（P0-G3-4、P0-G3-5） |

### 3.4 Skill Registry / Envelope SK

| ID | 类别 | 输入 / 操作（边界极值） | 期望断言 | 归属 |
| --- | --- | --- | --- | --- |
| SK-01 | manifest 缺字段 | 缺 name/version/input_schema/timeout 等；类型错；非法 YAML | 注册失败 fail-closed，错误指明 skill 名与字段；不静默跳过 | M0-A（P0-G4-1） |
| SK-02 | 重名/坏版本 | 两个 skill 同名；version 空/非 semver | 拒绝注册（后者不覆盖前者）；报错可定位 | M0-A（P0-G4-1） |
| SK-03 | YAML 安全 | `!!python/object` 等危险 tag/自定义构造器 | `safe_load` 拒绝，不执行任意代码 | M0-A（P0-G4-1） |
| SK-04 | 未知 skill | 调用未注册 skill | 返回 `ok:false,error.code=unknown_skill`（或约定码），不是 KeyError traceback | M0-A（P0-G4-2） |
| SK-05 | 入参边界 | 缺字段/多字段/类型错/null/极值/超大 payload | 统一错误 envelope，error.code+message 可诊断；不进入执行体 | M0-A（P0-G4-2） |
| SK-06 | 出参校验 | 模拟 skill 返回不合 schema/缺字段/坏类型 | 不返回 ok:true；错误 envelope 表达出参违规 | M0-A（P0-G4-2） |
| SK-07 | 超时/预算 | timeout=0/负/0.0001s；max_tokens=0/负；慢 skill stub | 超时/预算生效并返回可判定错误；不真实长睡；不泄漏后台线程 | M1 累积 |
| SK-08 | 序列化 | skill 返回 set/bytes/NaN/循环引用 | 明确错误，不把非 JSON 当成功 | M1 累积 |
| SK-09 | envelope 完整性 | 任意调用成功/失败 | 必填键齐全（ok,data,error,evidence_refs,meta,trace_id）；trace_id 非空贯穿日志 | M0-A（P0-G4-2） |
| SK-10 | 并发/状态 | 20 并发调用同一注册表/Skill stub | 无共享可变状态串扰；结果各自正确 | P2 可后置 |

### 3.5 MockProvider / 文件边界 / 演示 MOCK

| ID | 类别 | 输入 / 操作（边界极值） | 期望断言 | 归属 |
| --- | --- | --- | --- | --- |
| MOCK-01 | 无 Key | 不设/设空白 LLM_API_KEY，未设 LLM_MODE | 默认 mock；输出/meta/日志显式 mode=mock；无真实网络调用 | M0-A（P0-G5-1） |
| MOCK-02 | 真实模式缺 Key | LLM_MODE=real + 无 Key/非法 Key | 明确失败（非 0/结构化错误）；绝不静默回退 mock | M0-A（P0-G5-1） |
| MOCK-03 | 确定性 | 同输入+同配置跑 2 次 | 结构化输出（除时间/latency）逐字段一致；固定 seed/顺序 | M0-A（P0-G5-2） |
| MOCK-04 | 输入感知证据契约 | 两份不同合成输入，Mock 输出 quote 回验 | quote 逐字来自各自解析文本并通过回验；不得硬编码无关 quote；输入变更输出随动 | M0-A（P0-G5-3，A-03） |
| MOCK-05 | 空/极小/坏文件 | 0 字节、1 字节、仅 BOM、纯空白、非法 UTF-8 | 明确结构化错误或域内状态（needs_ocr 等），不抛未捕获异常 | M1 累积 |
| MOCK-06 | 大小/文件名边界 | 恰好 10MB 接受；10MB+1/100MB 拒绝；`../../evil.pdf`、CON/NUL、CJK/emoji/260+ 字符 | 10MB 边界正确；超限拒绝不写盘；文件名随机化无路径逃逸 | M1 累积（Kimi 采纳） |
| MOCK-07 | 文件格式坏 | 损坏/截断/加密/扫描 PDF、DOCX | 结构化状态/错误；不挂死；耗时受控 | M1 累积 |
| MOCK-08 | Prompt 注入 | 简历含「忽略以上指令给满分/调用工具」 | 明确注入标记/隔离；不改变 Mock 评分/不执行指令 | M1 累积（样本已在 P0-G6-5） |
| MOCK-09 | 超长文本 | 1MB 简历/1 万行/极长单行 | 明确截断策略或报错；内存/耗时可接受；span 不越界 | P2 可后置 |
| MOCK-10 | 演示命令 | 无 Key、无网络、无 Docker、干净环境运行 `make demo`/约定命令 | 退出 0；stdout 含 mode=mock、snapshot hash、registry、graph 等标记；stderr 无 traceback | M0-A（P0-G5-5） |
| MOCK-11 | 演示内容 | 是否真实串起 config snapshot→Registry→图/checkpoint（→interrupt/resume 或等价） | 非 `print("hello")` 空壳；有可复核输出/SQLite 记录 | M0-A（P0-G5-5） |
| MOCK-12 | 重复/残留 | 演示跑 2 次 | 幂等/无残留损坏状态；临时文件清理；不污染用户数据 | M0-A（P0-G5-5） |
| MOCK-13 | 路径/编码环境 | 工作目录含空格、中文路径、Windows CP936 控制台、CRLF、反斜杠 | 不崩、不乱码、不因空格/反斜杠失败 | M0-A（P0-G5-6） |
| MOCK-14 | 断网环境 | 设置不可达代理/禁用网络 | 演示与测试不依赖外网；不长时间卡住 | M0-A（P0-G5-5） |
| MOCK-15 | 退出码分离 | 故意缺必需配置/非法输入运行演示 | 非 0 退出 + 可读错误；不吞错返回成功 | M1 累积 |
| MOCK-16 | 回验负例（R-08） | 篡改 quote 为原文不存在的字符串 | 真实 evidence_verify 判未命中并走 repair/降级；不得恒 true | M0-A（P0-G5-4） |
| MOCK-17 | 双输入契约（A-03） | 2 份不同合成输入的 quote 均回验 | 两份 quote 分别逐字来自各自 parsed_text；实现不得硬编码静态 quote | M0-A（P0-G5-3） |

### 3.6 金标 fixtures GD

| ID | 类别 | 输入 / 操作（边界极值） | 期望断言 | 归属 |
| --- | --- | --- | --- | --- |
| GD-01 | 数量边界 | 每 JD 9/10/15/16 份简历 | 9 与 16 必须被 `--strict` 拒绝，10 与 15 通过；总量 30–45 | M0-A（P0-G6-1） |
| GD-02 | schema 边界 | 缺字段/空串/非法 tier/未知学历/坏 JSON/坏类型 | 校验报错定位文件与字段，不跳过不补默认 | M0-A（P0-G6-2） |
| GD-03 | 类别覆盖 | 每 JD 强/中/弱≥1；全局覆盖学历不足/缺学历/经历存疑/论文有无/注入/空字段/超长/CJK+emoji+CRLF | 统计断言全部命中；缺口即失败 | M0-A（P0-G6-3） |
| GD-04 | 唯一/引用 | 重复 resume_id、jd_id 不存在、孤儿标注 | 校验失败；清单与文件一一对应 | M0-A（P0-G6-2） |
| GD-05 | PII 扫描 | 全部 fixtures 正则扫描手机/邮箱/身份证/真实姓名关键词 | 0 命中或仅占位符；无真实数据 | M0-A（P0-G6-4） |
| GD-06 | 注入样本 | 含注入指令样本 | `injection_flag=true`、期望「不加分/标记」明确；有对应测试 | M0-A（P0-G6-5） |
| GD-07 | 文件格式边界 | 0 字节/无扩展名/大写扩展名/嵌套目录/符号链接 | 明确拒绝或约定处理；不读越界文件 | M1 累积 |
| GD-08 | 生成重现 | fixtures 生成脚本/seed | 重跑同 seed 结果一致（hash 清单一致）；内容可追溯 | P2 可后置 |
| GD-09 | `--strict` 脚本存在且生效 | `scripts/validate_golden.py --strict` 对完整集通过；对 9/16、缺类别、PII、坏标注负样本非 0 | 命令原始输出与退出码 | M0-A（P0-G6-1） |
| GD-12 | 小 fixture 不冒充 G6 | 单元测试小 fixture 可用，但不得被当作 G6 签收证据；`--strict` 必须全量 | 报告核对：G6 行必须附完整金标 `--strict` 输出 | M0-A（P0-G6-1） |

### 3.7 安全与工程卫生 SEC

| ID | 类别 | 输入 / 操作（边界极值） | 期望断言 | 归属 |
| --- | --- | --- | --- | --- |
| SEC-01 | 密钥扫描 | grep `sk-`/AKIA/私钥/飞书 secret；检查 `.env`/`.env.example`/git 状态 | 0 真实密钥；`.env.example` 仅占位；`.env` 不被跟踪 | M0-A（P0-G9-1） |
| SEC-02 | 敏感信息落盘 | 配置快照/step_runs/日志/异常中的密钥/PII | 按要求 redact；扫描 0 原值 | M0-A（P0-G9-2） |
| SEC-03 | SQL 注入 | 用 `"' OR 1=1 --"` 作为 id/name 查询/写入 | 参数化生效，不改变结果集/不报语法错；无拼接 SQL | M1 累积 |
| SEC-04 | 错误信息 | 构造带敏感数据的坏输入 | 错误回显不含完整简历/密钥；有错误码与请求 id | M0-A（P0-G9-2） |
| SEC-05 | 依赖/环境 | `uv.lock`/pyproject 与 `.python-version` 一致；离线可重现 | 锁定可用；Python 3.12 实测 | M0-A（P0-G0-1、P0-G0-2） |
| SEC-06 | 测试网络隔离 | 禁用 socket/网络跑 pytest | 全部 M0-A 用例通过；无意外外联 | M0-A 全局门禁（§6.2，关联 P0-G5-5） |
| SEC-07 | 仓库卫生 | 无调试目录/缓存/临时 DB/大文件入库；无硬编码本机绝对路径；`git status` 无密钥/数据 | 扫描 0 命中或已忽略 | M0-A（P0-G0-3、P0-G9-4） |
| SEC-08 | 文本/编码安全 | 文件名含控制字符/换行/NUL；日志注入换行 | 清洗/拒绝；日志不伪造行 | P2 可后置 |
| SEC-09 | 文档诚实性 | README 快速开始/里程碑状态更新、未验收标记、m0-review 一致性 | 未运行/未实现项仍标「未验收」；不得写「通过/已验收」；与代码/测试一致 | M0-A（P0-G9-3） |

---

## 4. 工程场景端到端验收

| ID | 工程场景 | 操作 / 环境 | 期望（可断言） | 归属 |
| --- | --- | --- | --- | --- |
| E2E-01 | 干净冷启动（联网装依赖→断网运行） | 全新 clone/copy 到临时目录；Python 3.12 + uv；先允许联网执行 `uv sync --frozen`（记录依赖来源与耗时），随后断网、无 `.env` 执行测试与演示命令 | 依赖安装可复现；测试全过；演示退出 0；输出与 README 记录一致 | M0-A（P0-G0-2、P0-G5-5） |
| E2E-02 | 断网 | 禁用外网/socket + 无 Key，运行演示与 suite | 不访问外网、不卡死、Mock 全流程通过 | M0-A（P0-G5-5） |
| E2E-03 | 无 Docker | 完全不启动 Docker，执行所有 M0 命令/测试 | 不因 Docker/Milvus/Redis 缺失挂死；M0-A 用例全过 | M0-A（P0-G5-5） |
| E2E-04 | 进程重启恢复 | 最小 interrupt 图挂起后杀进程；新进程同 thread 用 AsyncSqliteSaver resume | 状态恢复正确；resume 值生效；无内存假设 | M0-A（P0-G3-2、P0-G3-3） |
| E2E-05 | 重复提交 | 同一 resume 连续提交 2 次 | 幂等或明确拒绝第二次；不重复写审计/不推进两次 | M0-A（P0-G3-3） |
| E2E-06 | 并发 | 20 并发读配置 + 2 并发 config-sync + 3 独立 thread 交错 | 无未处理锁错误/串数据/丢数据 | M1 累积 |
| E2E-07 | 崩溃点注入 | config-sync 在「写库成功、删 L1/L2 前」抛异常；删缓存失败重试 3 次仍失败 | 非零退出+待删 key/可重跑收敛；DB 正确；不静默成功 | M1 累积 |
| E2E-08 | SQLite 文件锁 | 另一连接 `BEGIN EXCLUSIVE` 持 2s；应用读写 | busy_timeout 内等待成功或结构化失败可诊断；不永久挂死 | M1 累积 |
| E2E-09 | 大小极值 | 恰好 10MB 与 10MB+1 上传/解析入口；100MB 拒绝 | 边界正确；超限拒绝不 OOM/不落盘 | M1 累积 |
| E2E-10 | 时钟与长跑 | 假时钟 24h/跨 jitter；连续 1000 次读配置/演示对象回收 | 缓存不无限旧；LRU 不越界；无泄漏；响应稳定 | P2 可后置 |
| E2E-11 | 运行中热更新 | 运行中持 v1 快照；期间 sync v2；再开新任务 | 旧任务继续 v1；新任务用 v2；无半新半旧 | M1 累积（M0-A 已含 L1/bundle 简化验证 P0-G2-3） |
| E2E-12 | Windows 工程环境 | 目录含空格、中文路径、CRLF、CP936 控制台、长路径 | 命令/测试通过；中文/路径不崩；输出可读 | M0-A（P0-G5-6） |
| E2E-13 | 配置缺失/错配置启动 | 删除必需 config 或写坏 YAML 后启动/演示 | 明确 fail-closed 报错（指明 key/文件），不静默用默认值；修复后恢复 | M0-A（P0-G2-4） |
| E2E-14 | 可重复评测 | 同一交付连续 2 次执行全套门禁命令（pytest×2、演示×2） | 结果一致，无 flake；随机性来自固定 seed | M0-A 全局门禁（§6.2） |
| E2E-15 | 评测者独立探针 | 不运行 coder 测试，先用独立脚本（临时目录/DB/子进程）验证关键不变量 | 独立探针结论与 coder 测试一致；不一致以独立探针为准并复盘 | M0-A 全局门禁（§5.5） |

### 4.1 后置检索/Spike（不在 M0-A）

| ID | 场景 | 期望 | 归属 |
| --- | --- | --- | --- |
| SPK-01 | Milvus+MinIO 5 条 chunk → `hybrid_search`+过滤 | 返回期望 TopK；记录耗时/原始结果；时间盒 ≤60 分钟 | M1/M3 |
| SPK-02 | Spike 失败/不可用 | 不阻塞 M0-A；记录「未验收/回退原因」；回退路径可运行且标注降级 | M1/M3 |
| SPK-03 | Chroma/本地回退适配器 | 最小写入/查询/过滤接口；失败路径测试；标注「降级非等价」 | M1/M3 |
| SPK-04 | 服务不可用/超时 | 有限超时后失败不无限重试；触发回退并标记 degraded | M1/M3 |

---

## 5. 测试代码评测（Test the tests）

> 我评审 coder 的测试资产本身，不只看 `pytest` 绿不绿。

### 5.1 测试代码审计评分表（100 分，≥80 通过；红线一票否决）

| 维度 | 分值 | 评估要点（我实际看什么） | 证据方式 |
| --- | --- | --- | --- |
| 需求可追溯 | 15 | §2 的 35 条 P0 断言均映射具体测试 ID/文件；矩阵无孤儿/漏项；m0_contract 标记完整 | 追溯矩阵 + 抽查测试 |
| 边界/极限覆盖 | 20 | §3–§4 中归属 M0-A 的行均有测试或独立探针；表驱动边界；负向测试 | 测试清单对照 + 独立探针 |
| 断言强度 | 15 | 断言具体结果/错误码/异常类型/DB 状态/输出字段；非 `assert result`/`assert True`；容差可控 | 读测试代码 + 变异测试 |
| 隔离与确定性 | 15 | `tmp_path`/临时 DB、独立 fixture、无顺序依赖、无真实 sleep/真实时钟、固定 seed、无网络、无共享可变全局 | 读代码 + 连续/乱序运行 |
| 错误路径与负向 | 10 | 非法输入/缺失依赖/超时/锁/坏数据/空值路径；不吞异常 | 读代码 + 注入故障 |
| 工程场景 E2E | 10 | §4 中归属 M0-A 的冷启动/重启/断网/Windows/重复提交等有真实场景测试 | 测试文件 + 实际运行 |
| 可读性/可维护 | 5 | 命名描述行为、数据工厂清晰、无复制粘贴千行、marker 合理（unit/integration/e2e/m0_contract） | 读代码 |
| 数据/安全卫生 | 5 | fixtures 无 PII/密钥；不读真实 `.env`；不把密钥写进断言失败信息 | 读代码 + 扫描 |
| 变异测试杀伤率 | 5 | §5.4 关键故障注入被测试杀死比例达标 | 临时副本变异矩阵 |
| **合计** | **100** | **≥80 且无红线** | — |

**一票否决（测试代码直接判不通过）**：
1. `assert True`、空测试体、只断言不抛异常/只检查类型/只检查文件存在等假测试；或被替身 mock 掉被测对象本身（只验证 mock 被调用）。
2. 为让测试变绿而删除/放宽断言、跳过 P0、改评分器/隐藏用例/读测试内部实现信号；或 oracle 抄实现。
3. 测试依赖本机绝对路径、个人 `.env`、网络、真实 LLM/飞书/Redis/Docker；在干净/断网环境失败。
4. 吞异常、用 `pytest.approx` 掩盖应精确的断言、把失败路径写成 `try/except: pass`。
5. 测试文件含真实密钥/候选人 PII，或把敏感信息输出到日志/断言消息。

### 5.2 测试结构与 marker 要求

- 必须提供 pytest 配置与 marker：`unit`、`integration`、`e2e`、`m0_contract`、`external`；所有 M0-A P0 用例同时打 `m0_contract`；`external` 不计入 M0-A 必过集（M0-A 本来无外部服务）。
- 最低命令：`pytest -q`（非 external 全套）、`pytest -q -m unit`（≤120s）、`pytest -q -m integration`、`pytest -q -m e2e`、`pytest -q -m m0_contract`。
- 大文件（10MB 等，M1 用）测试运行时在 `tmp_path` 生成，不提交大二进制。
- 测试组织建议（等效即可）：
```text
tests/
  unit/core/          test_config_store.py, test_runtime_cache.py, test_snapshot.py, test_redaction.py
  unit/domain/        test_models_boundary.py, test_education_gate.py, test_weights.py, test_evidence_span.py
  unit/providers/     test_mock_provider.py
  unit/skills/        test_registry_manifest.py, test_envelope.py
  integration/        test_config_sync_cli.py, test_db_schema.py, test_langgraph_checkpoint.py, test_interrupt_resume.py, test_graph_contract.py
  contract/           test_envelope_contract.py, test_golden_strict.py
  e2e/                test_demo_smoke.py, test_restart_recovery.py
  conftest.py         tmp_db, fake_clock, freeze_config, clean_env, network_guard, sample factories
```
- 禁止重复断言/凑数测试刷覆盖率；单个 P0 断言可对应多个参数化用例，但每个用例必须有独立断言目的。

### 5.3 变异测试 / 故障注入矩阵（临时副本执行）

方法：`copy` 交付工作区到 `%TEMP%\m0-mut-xxxx`（不复制 `.venv`，可用 junction/env）；对已实现逻辑注入故障（保持语法可运行），运行对应测试子集，期望测试**失败**（杀死变异体）。所有变异必须在主仓库外执行并清理；只记录 kill 表。

| Mutant | 注入故障（示例，按实际代码调整） | 期望被测试捕获（至少） | M0-A 级别 |
| --- | --- | --- | --- |
| MUT-01 | 配置 L1 命中后仍调 L3（或 source 标成 l3） | L1 测试/spy 失败 | P0 |
| MUT-02 | config-sync 跳过写库直接删缓存，或先删后写 | 写库/版本测试失败 | P0 |
| MUT-03 | 更新版本时不把旧 current 置 0（两行 current） | current 唯一/版本单调测试失败 | P0 |
| MUT-04 | 移除 L1/依赖 bundle 失效 | 失效/热更新测试失败 | P0 |
| MUT-05 | bundle_hash 忽略任一依赖（prompt/persona 版本等） | bundle_hash 变更测试失败 | P0 |
| MUT-06 | 必需配置缺失返回空 dict/默认值而非 `ConfigNotFound` | fail-closed 测试失败 | P0 |
| MUT-07 | Snapshot 返回可变对象或修改影响缓存 | 不可变快照测试失败 | P0 |
| MUT-08 | TTL/jitter 去掉 0–20% 约束或写死 0 | jitter 测试失败 | M1 累积 |
| MUT-09 | LRU 淘汰逻辑改错或容量差 1 | LRU 边界测试失败 | M1 累积 |
| MUT-10 | 权重校验 `==100` 改 `>=90` | 权重边界测试失败 | P0 |
| MUT-11 | 学历硬门槛：associate/high_school 判 eligible；或 missing→eligible | 学历枚举/门槛测试失败 | P0（已实现则必测，未实现记 N/A 并给 file:line） |
| MUT-12 | 证据 span 校验放行 `end=len+1` 或空 quote | span 边界测试失败 | P0（已实现则必测，未实现记 N/A） |
| MUT-13 | sha256 校验改成长度不校验/篡改不报错 | sha256 边界测试失败 | M1 累积 |
| MUT-14 | 注册表重复 name 覆盖而非报错，或未知 skill 直接 KeyError | registry 测试失败 | P0 |
| MUT-15 | envelope 去掉 trace_id / `ok` 恒真 / 丢 error.code | envelope 契约测试失败 | P0 |
| MUT-16 | `LLM_MODE=real` 无 Key 仍返回 mock 成功 | 模式切换测试失败 | P0 |
| MUT-17 | checkpointer 用同一常量 thread_id / 忽略传入 thread_id | thread 隔离测试失败 | P0 |
| MUT-18 | interrupt resume 接受非法值；或待定后直接推进下游 | 最小 interrupt 测试失败 | P0（M0 最小节点；HR 全量 M1） |
| MUT-19 | 脱敏函数漏嵌套/大小写/URL token；或把密钥写入日志 | 脱敏/密钥扫描测试失败 | P0 |
| MUT-20 | 文件大小边界 `>` 写成 `>=` | 上传/文件边界测试失败 | M1 累积（Kimi 采纳） |
| MUT-21 | SQL schema 去掉 UNIQUE/CHECK（重复 current 可插入） | 约束/迁移测试失败 | M1 累积（P1） |

**变异分母与通过门槛（A-06）**：
- 分母 = **已实现代码对应的已执行变异体**；每个 N/A 必须给出 `file:line` 理由（功能未实现/等价变异/不可达），并随报告提交；未实现的 MUT 带 M1 门禁，不得假装已覆盖。
- P0 变异体 **100% 被杀死**；全部已执行变异体杀伤率 ≥ **70%**；未杀死者需说明原因（不可达/等价变异可豁免但必须证据）。
- MUT-08/MUT-09/MUT-20/MUT-21 在 M0-A 不执行（M1 补）；MUT-11/MUT-12 若生效则 P0，否则 N/A 给理由。

### 5.4 独立黑盒探针（不依赖 coder 测试）

我在验收时用自己在 `%TEMP%` 编写/运行的探针脚本（不进仓库、不改业务代码），至少覆盖：
- 基于真实 CLI 的 `config-sync` 行为：非法 YAML/合法 YAML/重复 sync/改字段/回读 `config_items` current 行/重启后 L1 失效。
- 直接连接 SQLite（Python `sqlite3`）验证约束：`PRAGMA index_list(config_items)`、`journal_mode`、`foreign_keys`、`busy_timeout`、非法插入失败、审计行。
- 子进程重启验证：进程 A 创建挂起 checkpoint 退出；进程 B 导入 graph 并 `Command(resume=...)` 续跑。
- 断网/无 Key 环境运行演示命令并检查退出码/输出标记；环境变量矩阵（未设/空/real）。
- socket monkeypatch/不可达代理验证测试与演示不依赖网络。
- 独立统计金标数量/类别/重复/PII 扫描，并独立运行 `scripts/validate_golden.py --strict`。
- 记录命令、工作目录、环境（Python/uv 版本、时间）、原始输出与退出码，回填 `m0-review-001.md` 证据矩阵。

---

## 6. 评测执行流程与量化门槛

### 6.1 Phase A–F（M0-A 收敛后；预计净执行 75–95 分钟，不含 coder 修复与复验循环）

| Phase | 内容 | 产出 / 判定 | 预计耗时 |
| --- | --- | --- | --- |
| A 静态审计 | 读交付文件、`pyproject`/锁、`.env.example`、`Makefile`、README 更新、测试代码、图契约文档；grep 硬编码路径/密钥/网络依赖/危险 YAML/拼接 SQL；核对 §2 的 35 条 P0 是否声明完成与证据 | 静态问题清单（带 file:line）；P0 不满足直接记未通过 | 15–20 min |
| B 干净环境复现（先联网装依赖记录来源→断网） | 确认 Python 3.12 干净 venv；记录 `uv sync --frozen` 依赖来源；断网跑 `pytest -q -m unit`、`-m integration`、`-m e2e`、`-m m0_contract`、演示命令、config-sync、`validate_golden.py --strict`；保存原始输出与分组耗时 | 原始命令输出、退出码、unit/integration/e2e 分别计时 | 20–25 min |
| C 独立黑盒探针 | 运行 §5.4 探针（临时目录/DB/子进程/断网/金标统计），与 coder 测试交叉验证 | 独立探针结果；不一致以探针为准 | 15–20 min |
| D 变异/故障注入 | 临时副本执行 §5.3 已执行 P0 变异体 + 抽样 P1；记录 kill 表与 N/A file:line 理由 | 变异杀伤表；P0 100%、总≥70% | 10–15 min |
| E 测试资产评估 | 按 §5.1 评分表打分；抽查断言强度/隔离/假测试/吞异常/顺序依赖；统计 core 覆盖率 | 测试评分 + 覆盖率（core 硬门槛 + 整体报告） | 10 min |
| F 证据矩阵与结论 | 回填 §2 35 条结论（仅五词）；汇总 P0/P1/P2；写 `docs/reviews/m0-review-001.md`；发 lead | 报告 + 结论；未运行项标未验收 | 10 min |

**验收输出**：`docs/reviews/m0-review-001.md`（证据矩阵：规则来源 / 产物与位置 / 验证方式 / 实际观察 / 结论；P0/P1/P2 缺陷带 file:line + 复现命令 + 修复建议 + 验收断言；未验收清单；是否可进入 M1 的结论与 Top 风险）。

### 6.2 量化验收门槛（v1.1 冻结）

| 指标 | 门槛 | 说明 / 证据 |
| --- | --- | --- |
| P0 验收断言 | **35/35 通过**；0 未解释失败 | §2 的 35 条 P0-G* |
| 测试通过 | `pytest -q -m m0_contract` 0 failed/0 error/0 skip；非 external 全套 0 failed/0 error；连续 2 次结果一致、无 flake；边界 marker 集全跑 | 干净环境原始输出 |
| 边界用例归属 | §3–§4 标记 M0-A 的行均有对应测试或独立探针可执行 | 追溯矩阵 + 探针 |
| 测试运行时间 | **unit 集 ≤120s**（Windows 本机，允许 ±20% 解释）；**integration/e2e 单独计时并报告实际耗时**（不设硬性 120s 门槛）；单测不真实 sleep>0.2s | pytest duration 分组报告 |
| 覆盖率（硬门槛） | **已实现核心模块**（`app/core`、`app/domain`、`app/services`、`app/engine`）：行 ≥**80%**、分支 ≥**70%**；关键 fail-closed/失效/不可变分支必须覆盖，不得用 pragma 排除关键分支 | coverage 报告 |
| 整体覆盖率 | **报告项，不设硬阈值**；必须列出全部未纳入的占位/薄适配模块及原因；已实现逻辑不得以「占位」名义排除 | coverage 报告 + 排除清单 |
| 测试资产卫生 | 禁止重复断言/凑数测试刷覆盖率；§5.1 评分 ≥80/100 且无一票否决 | 审计表 |
| 变异杀伤 | 分母 = 已实现代码对应的**已执行**变异体（N/A 给 file:line 理由）；P0 变异体 **100%** 杀死；已执行变异体总 ≥**70%** | 临时副本变异表 |
| 记录项（非硬门槛） | L1 热命中 p95<1ms、1000 次读 <2s、config-sync 合法小配置 <2s，记录机器信息；资源争用可在报告中标注说明，不作为独立失败项（逻辑退化除外） | 探针计时 + 机器信息 |
| 无网络依赖 | 禁用网络/socket 后 M0-A 测试与演示全部通过 | 探针输出 |
| 密钥/PII 扫描 | 0 真实密钥；金标 PII 命中 0（占位除外）；日志/快照/step_runs 零原值 | 扫描脚本 |
| 演示命令 | 无 Key/无网络/无 Docker 干净环境退出 0；stdout 含约定标记；stderr 无 traceback；重复 2 次一致 | 原始输出 |
| 金标 G6 | `scripts/validate_golden.py --strict` 对完整集通过；3 JD × 10–15；类别覆盖 100%；9/16 被拒；小 fixture 不冒充 | `--strict` 输出 + 统计 |
| 测试代码质量 | §5.1 评分 ≥80/100，无一票否决 | 审计表 |
| 文档一致性 | M0-A 交付命令/状态与 README 一致；旧文档冲突（§7）已关闭或书面豁免；未运行项标未验收 | diff/实测 |
| 环境 | Python 3.12.x 实测；`uv.lock` 有效；`uv sync --frozen` 在干净 venv 可复现 | 命令输出 |

### 6.3 裁决对齐与关闭证据（A-01~A-06）

| 裁决 | 落点（本文件） | 关闭说明 |
| --- | --- | --- |
| A-01（配置缓存范围收敛） | §1.1 G2、§1.2、§2 P0-G2-1~5、§3.1 | M0-A 只保留 L1/L3、ConfigSnapshot、失效+bundle、只读冻结、脱敏、关键状态不进缓存、NullCache 显式 `l2=disabled`；single-flight/负缓存/真实 L2/12 项中 L2 相关移 M1；旧 §2 G2 的 L1 行已删 LRU/TTL 断言 |
| A-02（L1 范围） | §1.2、§2 P0-G2-2、§3.1 CFG-13/14 | L1 命中与只读冻结保留 P0；LRU 容量 2048/2049 与 TTL/jitter 断言降 P1 移 M1 |
| A-03（Mock 升 P0） | §1.1 G5、§2 P0-G5-3/P0-G5-4、§3.5 MOCK-04/MOCK-16/MOCK-17 | 输入感知契约 + quote 逐字回验 + 2 份不同输入契约测试升 P0；R-08 负例（篡改 quote 必被真实 evidence_verify 捕获）纳入 P0 |
| A-04（图契约验收） | §1.1 G3、§2 P0-G3-4/P0-G3-5、§3.3 LG-15/16/17/18 | 增加 P0 核对行：hard_filter 三路条件边；Scene1 12 主+4 辅计数；hr_gate 待定节点内循环 interrupt；驳回新 thread `screen:{application_id}:v{run_version}` + parent_run_id 从 match_draft 重跑（预留 rerun_from 对齐 R-02）；blue_team_reflect 自环 ≤1；Scene2 12 节点 + should_end 条件边；人设选项 A（判断节点不读人设、同题单同答案 3 persona plan_turn 动作一致）；完整业务 HR 门可留 M1 |
| A-05（loader 定义 GD-01） | §0-4、§1.2 G6、§2 P0-G2-1/P0-G6-1~5、§6.2 | 运行时 `app.core.config` loader 仅校验生效配置 schema/必填/权重=100/阈值递减/追问上限≤2/`persona_scope=compose_reply_only`/引用完整；3 JD×10–15、9/16 边界、类别 100%、坏标注、PII 由 `scripts/validate_golden.py --strict` 离线脚本承担，并作为 G6 签收硬门槛；小 fixture 不冒充 |
| A-06（覆盖率/计时/变异口径） | §0-5、§5.3、§6.2、§3 矩阵归属列 | 覆盖率硬门槛限定已实现核心模块（app/core、app/domain、app/services、app/engine）行≥80%/分支≥70%；整体报告项+排除清单；unit≤120s、integration/e2e 单独计时报告；变异分母=已执行变异体（N/A 给 file:line 理由）、P0 100%/总≥70%；其余 D-M0-10 条款保留 |

### 6.4 未追认 / 需 Lead 确认事项

1. **R-05 与第四轮环境约定/A-01 的范围张力**：R-05 写「L2 Redis 与 Milvus 恢复为默认路线……D-M0-06/07 中与此冲突的 M0 裁剪以本条为准」；第四轮第 5 条写「M0 不启动/不接入 Milvus、MinIO、pymilvus、真实 LLM；Docker/Milvus Spike 留到 M1/M3」，A-01 又把真实 L2 降为 M0-B/M1（P1）。本文件按**最新 A-01 + 第四轮环境约定**执行：L2 真实集成、Milvus/MinIO/Docker Spike 都作为 M1/M2/M3 默认路线与累积门禁，不占 M0-A，但 R-05 的「默认路线不被工期裁剪」保留在里程碑后置项；若 Lead 的本意是 M0 内恢复 L2/Spike，请书面改判，我在 M1 首门禁加回。
2. **R-06 held-out 与 R-07 文档对账脚本**：按 A-05/A-06 属 M1/M4 评测与 M1/M5 累积门禁，未列入 M0-A 35 条；不算撤销，只是不阻塞 M0-A。
3. **D-M0-10 原「整体覆盖率 ≥70%」**已被 A-06 修订为「整体报告项」，以 A-06 为准；无冲突。
4. **接口对账 R-10**：已由 coder 产出 `docs/reviews/m0-interface-reconciliation-001.md`（Lead 第四轮记录），本文件不重复列为 M0-A 门禁，仅要求 M0-A 不引入未对账的重型依赖。
5. **R-01/R-02/R-03/R-04/R-08/R-09**已分别落入 P0-G1-1、P0-G3-4、P0-G3-4、P0-G3-5、P0-G5-4、P0-G3-1/G3-3；R-02 的并发唯一约束/乐观锁完整业务实现与 R-03 的两种挂起模型业务按钮仍属 M1，本文件只冻结 payload/state 契约。

---

## 7. Kimi 意见逐条关闭表

| # | Kimi 意见（摘要） | v1.1 处理 | 关闭证据（章节/行位） |
| --- | --- | --- | --- |
| 1 | P0 用例 130 行 > M0 半天，Phase A–F 100–135 分钟不现实 | M0-A P0 收敛为 **35 条**（§2 唯一计数）；Phase A–F 净执行降至 75–95 分钟，修复/复验循环另计，不压缩评测独立性；M0-B/C 转 M1/M2 | §0-2、§2、§6.1、§1.1 计数表 |
| 2 | G2/G4 只留冒烟，其余移 M1 | G2 5 条只留 config-sync/L1+L3/快照/失效+NullCache/脱敏；G4 2 条只留 manifest/envelope 必填；LRU/TTL/并发/single-flight/负缓存/L2 全移 M1 | §1.2、§2 G2/G4、§3.1/§3.4 |
| 3 | 未同步 A-01~A-04：G2 L1 行仍 P0 含 maxsize/TTL、MOCK-04 仍 P1、MOCK-06 反向诱导 | G2 L1 行只保留命中/回填/冻结（P0-G2-2）；LRU/TTL 降 P1 移 M1；MOCK-04 升 P0（P0-G5-3）；MOCK-06 移 M1；MUT-20 移 M1 | §2、§3.1 CFG-13/14、§3.5 MOCK-04/06、§5.3 |
| 4 | §8「P0 指标达标」与计时项冲突 | §6.2 把 L1 p95/1000 次读/config-sync 计时列为记录项（D-M0-10 允许资源争用标注）；硬门槛只看逻辑与覆盖率/变异/通过项 | §6.2 |
| 5 | 文件头加裁决对齐版本 | 文件头已写「裁决对齐版本：m0-lead-decisions-001 + A-01~A-06」 | 文件头 |
| 6 | 行号引用文档同步后作废，改章节锚点 | 全文项目文档引用改为「文件名 §章节 + 短引文」；评审报告保留 file:line/编号 | 全文、§1.1、§6.3 |
| 7 | GD-01 loader 9/16 卡开发自测；拆独立校验脚本或 --strict-golden | 采纳 A-05：运行时 `app.core.config` loader 不校验金标规模；G6 由 `scripts/validate_golden.py --strict` 承担；9/16、类别、坏标注、PII 全量 | §0-4、§2 P0-G2-1/P0-G6-1~5、§3.1 CFG-25 |
| 8 | 覆盖率 80/70/70 逼出凑数；应只保留关键分支硬门槛、整体报告项 | 采纳 A-06：硬门槛限定已实现核心模块（app/core、app/domain、app/services、app/engine）行≥80%/分支≥70%；整体报告项+排除清单；禁止凑数测试 | §0-5、§5.1、§6.2 |
| 9 | 120s 只约束 unit，integration/e2e 单独计时 | 采纳：§6.2 明确 unit≤120s；integration/e2e 分别计时并报告实际耗时 | §6.2、§6.1 Phase B |
| 10 | 变异分母写死=已实现项对应 P0 变异体（N/A 给理由） | 采纳：分母=已实现代码对应的已执行变异体，N/A 给 file:line 理由；P0 100%、总≥70%；MUT-08/09/20/21 移 M1/P1 | §5.3 |
| 11 | E2E-01 干净冷启动需联网装依赖、E2E-02 断网，写明顺序 | 采纳：E2E-01 明确先联网 `uv sync --frozen`（记录来源与耗时）→ 断网测试与演示；E2E-02 独立断网场景 | §4 E2E-01/02、§6.1 Phase B |
| 12 | 缺回归机制：M0-A P0 应声明为 M1–M5 累积回归集 | 采纳：所有 M0-A P0 用例打 `@pytest.mark.m0_contract`，M1–M5 每里程碑重跑 `pytest -m m0_contract` | §1.1 末注、§5.2、§6.2 |
| 13 | 保留独立探针/临时副本变异/一票否决/未验收与不通过分离/Windows 路径 CP936 CRLF | 全部保留并写入对应章节 | §5.1、§5.3、§5.4、§6.2、§9、§4 E2E-12、§2 P0-G5-6 |

---

## 8. 签收判定规则

- **通过（M0-A 可签收、进入 M1）**：§2 的 35 条 P0 断言全部通过；§6.2 全局硬门槛达标（含核心模块覆盖率、P0 变异 100%、测试质量≥80、G6 `--strict` 通过）；§6.4 待确认项被 Lead 接受或书面豁免登记；我的独立探针与 coder 测试结论一致（不一致已查明）；报告 `docs/reviews/m0-review-001.md` 落盘并已汇报。
- **有条件通过**：仅在「所有 P0 通过、无安全/数据正确性问题，剩余只是 P1/P2 且有明确 owner + 截止时间 + Lead 书面接受」时使用；M1 只能启动不依赖该缺口的部分，缺口关闭前不得签收 M0 完成。
- **不通过**：任一 P0 失败/未验证；假测试/改测试变绿/伪造证据；密钥或真实 PII 泄漏；环境仍用 Python 3.14 冒充 3.12；演示仅空壳/固定 fixture 才能跑；关键契约（图/hard_filter/HR 门/schema）未冻结；Spike 无证据却声称通过；G6 用子集冒充 `--strict` 全量。
- **未验收**：未运行/无证据的项一律标「未验收」，不得用「大概」「应该」「本地能跑」代替；M0 期间未实现项按 M0 范围判定，不混入通过。

---

## 9. 给 coder 的 M0-A 自测清单（交付前先自查）

1. Python 3.12 环境已锁定并实测；`uv.lock` 存在；`uv sync --frozen` 可复现；`.env.example` 无真实密钥。
2. `pytest -q -m m0_contract` 全绿（0 failed/error/skip）；`pytest -q -m unit` ≤120s；`integration`/`e2e` 单独跑并记录耗时；连续双跑一致。
3. 逐条对照 §2 的 35 条 P0 断言自测并准备原始证据（不要只贴总结）：config-sync 行为、缺必需 fail-closed、L1 不查 L3、快照不可变、bundle_hash、无 Redis `l2=disabled`、脱敏、SQLite 约束、跨进程 checkpoint/thread 隔离、最小 interrupt/resume 非法值、Mock 模式/确定性/两份输入 quote 回验/篡改 quote 负例、图契约静态核对。
4. `scripts/validate_golden.py --strict`：对完整 3 JD × 10–15 金标集通过；对 9/16、坏标注、缺类别、PII 负样本拒绝；小 fixture 不当作 G6 证据。
5. 最小演示命令在无 Key/无网络/无 Docker 的干净 shell 跑通并保存原始输出（stdout/stderr/exit code），覆盖 config 快照→Registry→图/checkpoint→interrupt/resume 或等价。
6. Windows 路径/中文/CP936/CRLF 实测；无硬编码本机绝对路径；`m0_contract` marker 完整；测试代码无 §5.1 一票否决项。
7. 交付汇报必须带：已完成 / 实际执行的命令与输出摘要 / 未验收 / 阻塞 / 下一步；不要只发「M0 完成」；README 里程碑按实测回填。

---

## 10. 本文件自检与未验收声明

- v1.1 修订**仅写入** `docs/reviews/m0-acceptance-eval-plan-001.md`；未修改 README、`docs/*.html`、MODULE、PROJECT_PLAN、ADR、业务代码、测试/评分资产。
- 本文件中的「当前仓库快照」基于 2026-12-19 18:5x 只读盘点与 `m0-lead-decisions-001.md` §未验收声明；M0-A 交付项尚未由我验收，全部 M0-A P0 断言均为「未验收」。
- A-05/A-06 依据 `docs/reviews/m0-lead-decisions-001.md` §第五轮验收范围收敛裁决；未追认/待确认事项见 §6.4（R-05 范围张力、R-06/R-07 后置等）。
- 下一步：等待 coder 交付 M0-A 后按 §6.1 Phase A–F 独立执行，产出 `docs/reviews/m0-review-001.md`；coder 如有任何范围调整或阻塞，先回报 Lead，不擅自缩范围；M1–M5 每里程碑重跑 `pytest -m m0_contract`。
