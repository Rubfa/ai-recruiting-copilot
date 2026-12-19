# M2 验收与测试边界方案（m2-acceptance-eval-plan-001）

- 文档版本：v1.1（正式方案 · lead-2 2026-12-20 小修订；当前**未执行**）
- 起草人：evaluator（独立评审）
- 日期：2026-12-20
- 状态：**未执行**。M2 代码由 coder 实施中，尚未冻结候选基线；本方案不构成任何通过声明；禁止在候选 tag 之前用未冻结代码的测试/探针结果作为验收证据。
- 依据：用户与 Lead/lead-2 讨论口径；[PROJECT_PLAN.md](../PROJECT_PLAN.md)（§5.5–§5.7、§7、§9 M2 行、§11）；[MODULE_DESIGN.md](../MODULE_DESIGN.md)（Mod-06/07/08/09、§5、§6、§8）；[adr-001-langgraph.md](../adr-001-langgraph.md)（§3.2、§8）；[config-cache-architecture.html](../config-cache-architecture.html)（core/persona bundle、L1/L2/L3、config-sync）；[m1-acceptance-eval-plan-001.md](m1-acceptance-eval-plan-001.md)；[m1-review-003.md](m1-review-003.md)；[m1-signoff-001.md](m1-signoff-001.md)；[README.md](../../README.md)。
- 当前基线：M1 已签收 `m1-accepted` → `dc7c445`（基线 `42884ee`）；起草时 HEAD=`dc7c445`、工作树 clean；**M2 候选 `m2-candidate` 尚未创建**，验收对象以候选 tag 指向的 commit 为准。
- 相关代码： [interview_graph.py](../../app/engine/interview_graph.py)、[interview_state.py](../../app/engine/interview_state.py)、[test_interview_graph.py](../../tests/test_interview_graph.py)、[interview.yaml](../../config/interview.yaml)、[config_store.py](../../app/core/config_store.py)、[runtime_cache.py](../../app/core/runtime_cache.py)、[config_sync.py](../../scripts/config_sync.py)、[service.py](../../app/engine/service.py)、[app.py](../../app/api/app.py)、[cli.py](../../app/cli.py)。

[PUA-DIAGNOSIS] 问题是 M2 把「人设 E 防污染 + core/persona 三级配置缓存 + 12 节点冻结契约 + 6 轮真实闭环 + SSE/恢复幂等」搅在一起，最容易被静态 fixture、新增节点和只测正常路径蒙混过关；证据是现有 [test_interview_graph.py](../../tests/test_interview_graph.py) 仍使用确定性占位评分、[interview_graph.py](../../app/engine/interview_graph.py) 的 `persona_prompt_hash` 仍是 16 位截断占位、M1 口径曾把 `interview.yaml` 运行时行为明确划归 M2；下一步是用 36 条可执行 P0 断言、5 项 D-M2 口径和独立探针把范围、冻结契约与证据链写死；验收信号是「基线不干净不开跑、任一 P0 有最小复现且不得签收、所有通过项均有本轮独立命令或探针输出」。

---

## 修订记录

| 版本 | 日期 | 修订依据 | 修订内容与原因 | 影响范围 |
| --- | --- | --- | --- | --- |
| v1.0 | 2026-12-20 | evaluator 初稿 | 正式方案初版，36 条 P0 断言（P0-M2-01..36）与 5 项 D-M2 口径 | 原文保留 |
| v1.1 | 2026-12-20 | **lead-2 2026-12-20 书面裁决** | coder 切片 A（5fe5652）复核发现 `tests/test_config_sync.py` 属 `m0_contract`，多条断言默认 `sync_config()` 只写 4 项（如 lines 374-429、778-780、822-824）且默认 `bundle:scene1` 不含 persona；M0 契约冻结不得改断言（P0-M2-04 要求 M0 322 基线不回归、无删减不变量断言）。故默认 `python scripts/config_sync.py` 保持 M0 的 4 项语义与 `bundle:scene1` 不变；M2 人设资产（`core:interview` + 3 个 `persona:<id>`）统一走 `python scripts/config_sync.py --db <临时库> --with-personas`。同时对齐核心 key 为 `core:interview`（kind=core、logical_key=interview），`settings:global` 纳入 `bundle:persona:<id>`，5 个面试 Prompt 的版本+sha256 纳入 persona bundle 与 `bundle_hash`，Prompt 不写入 `config_items`（保持 SEED_ITEMS 4 项与 scene1 行为不变）。 | 仅影响 config-sync 探测命令与 persona bundle 组成断言（§4.2、P0-M2-15/16/18/19、§7 命令清单）；**P0 数量仍为 36 条，不降低/删减其它断言** |

---

## 1. 结论摘要

| 项目 | 口径 |
| --- | --- |
| 验收对象 | M2 候选实现（最终以 `m2-candidate` tag 指向的 commit 为准） |
| M0/M1 处理 | M0-A、M1 已签收，按“冻结基线 + 累积回归”处理，不重开旧验收、不重评旧报告 |
| 正式签收锚点 | M1：`m1-accepted` → `dc7c445`；M2：待 lead-2 打 `m2-candidate` tag 后记录 commit |
| 判定规则 | P0 零容忍（任一 P0 未通过/未验收即不得签收）；P1 登记后可带风险签收；P2 只记录 |
| P0 断言 | 共 **36 条**（P0-M2-01..P0-M2-36），另有 5 项待确认口径 D-M2-01..D-M2-05 |
| evaluator 写域 | 仅 `docs/reviews/**`；探针放 `data/_eval/` 或系统临时目录，跑完清理；不修改代码、测试、配置、主文档 |
| 正式验收报告 | `docs/reviews/m2-review-001.md`（开跑并完成独立复核后才写）；签收记录由 lead-2/Lead 落盘 |

**开跑总顺序（不可颠倒）：**

1. coder 完成 M2 实现与测试，并给全部 M2 测试补 `m2_contract` marker（evaluator 不碰测试）；
2. coder/Lead 处理全部未提交/未跟踪文件，确保 `git status --porcelain` 为空；
3. coder/Lead 提交并打 `m2-candidate` tag，通知 evaluator 基线 commit；
4. evaluator 执行 G-1 环境门；
5. G-1 通过且 tag/工作树已冻结后，evaluator 按本方案完整复评并落盘 `m2-review-001.md`；
6. lead-2/用户确认签收或打回。

**顺序反了怎么办：** 任何在 tag 之前的测试、覆盖率、变异或探针结果都不作为验收证据；基线一动，之前证据全部作废，重新开始。验收运行期间若工作树被修改，立即停止并作废本轮结果。

---

## 2. 执行前置状态与开跑条件（G-1 之前）

以下为起草时只读观察到的状态，evaluator 开跑时须重新核对；不一致即停，不做“按上次说的算”。

| 前置项 | 起草时状态 | 开跑要求 | 责任方 |
| --- | --- | --- | --- |
| HEAD / 工作树 | HEAD=`dc7c445`（M1 签收提交），工作树 clean | coder 提交 M2 后以 tag 为准；`git rev-parse HEAD` 必须等于 `git rev-parse m2-candidate^{commit}` | coder/Lead |
| M2 代码 | coder 正在 task-9 编码；当前尚无 `config/personas/`、`config/interview_core.md`、M2 prompts、interview Skill 目录 | 代码、配置、Prompt、Skill、测试全部提交进 tag；不得留未跟踪文件 | coder/Lead |
| `m2_contract` marker | `pyproject.toml` 当前只有 m0_contract/m1_contract；M2 新测试尚无 marker | tag 前由 coder/Lead 为全部 M2 测试补 `m2_contract`；`pytest --collect-only -m m2_contract` 计数 > 0；漏标按基线未就绪处理（停），evaluator 不编辑测试 | coder/Lead（D-M2-02） |
| 解释器 / SQLite | `.venv` 为 uv CPython 3.12.11 / SQLite 3.50.4 | 必须用跑 pytest 的同一个 `.venv\Scripts\python.exe` 过 G-1 | coder/Lead 修，evaluator 验 |
| 覆盖率口径 | `pyproject.toml` coverage source 已含 app/core、app/domain、app/services、app/engine、app/api、app/providers | M2 若新增生产代码包，必须在 tag 前纳入 coverage source；不得把新代码藏在分母外 | coder/Lead（D-M2-03） |
| 金标与文档校验 | `validate_golden --strict`、`check_docs_consistency.py` 在 M1 基线上通过 | M2 tag 上必须继续通过；任何新文档/新配置口径同步更新 | coder/Lead |

**G-1 环境门判据（写死）：**

1. 必须使用 `.venv\Scripts\python.exe`（与 pytest 同一解释器）。
2. 在 `data/_eval/`（或等价临时目录）下用该解释器执行完整 `BUSINESS_SCHEMA` 建表（18 张表，含 `config_items` 部分唯一索引与 `config_snapshots` 触发器）。
3. 关闭连接后重新打开同一文件，能查到全部 18 张表；业务库 WAL 可用。
4. 库文件字节数 > 0。
5. 记录：机器/OS、解释器版本、SQLite 版本、建表前后文件大小、18 表清单。
6. 不通过：立即停，不跑 pytest、不跑 demo、不写“通过”；报告状态写 **未验收（环境阻塞）**，附 G-1 原始输出。
7. 不得通过改项目 Python 版本锁定绕过环境问题；`>=3.12,<3.13` 是冻结口径。

---

## 3. M2 范围与边界

### 3.1 纳入 M2 验收的内容

以 `PROJECT_PLAN.md §9 M2 行`、`MODULE_DESIGN.md Mod-06/07/08` 与 `config-cache-architecture.html` 的 M2 口径为准，逐项核对是否存在、可运行、证据可独立复核：

| 模块 | M2 验收范围 |
| --- | --- |
| 人设 E 方案 | 3 个角色包（`strict_tech_director` / `friendly_hr` / `structured_hiring_manager`）：`config/personas/<id>/{manifest.json, persona.md, methodology.md}`；`config/interview_core.md`；白名单与包校验；确定性装配 `renderInterviewPrompt(core, persona)`；真实 `prompt_hash`（完整 sha256）；`interviews` 锁角快照；初始化不调 LLM |
| 防污染（选项 A） | 判断类节点 `analyze_answer` / `plan_turn` / `validate_turn_plan` / `evaluate_answer` 不读人设、不注入人设文本；仅 `compose_reply` 注入锁定角色风格块；3 角色同题单同答案的动作序列、追问次数、评分尺度一致，仅表达不同；错误换角/中途换角不改变既有会话 |
| 配置三级缓存 | `core:interview`、`persona/<id>` 通过 `config-sync --with-personas` 纳入 `config_items`（默认不带 flag 保持 M0 4 项契约）；`bundle:persona:<id>` 组装 core + persona + 5 个面试 Prompt 版本集 + settings 版本集与 `bundle_hash`；L1/L2/L3 命中/回填/冻结/失效联动；无 Redis 显式降级；`config-sync` 幂等、非法 fail-closed、先库后失效；旧库打开与 scene1 bundle 不回归 |
| InterviewGraph 业务闭环 | 冻结 12 节点/2 interrupt 契约内完成 ≥6 轮 Mock 文字面试；实时逐轮回复与维度评分（rubric 5/3/1 + 原文引用、代码聚合、未覆盖标“未充分考察”）；validator 拒绝非法计划/超额追问/轮次用尽 fallback；记忆跨轮引用、改口指出与 interview 隔离；提前结束仍出报告；LLM 超时/非法 JSON 结构化失败不伪装；HR 终场三态与 `decision_feedback`；终评报告字段完整且可复现 |
| 持久化 / 幂等 / 恢复 | `interviews`、`interview_messages`、`interview_reports` 真写；`(interview_id, turn_no)` 幂等；`interrupt()` 前零业务副作用；真实 kill 进程 → 新进程 resume 不重复写、LLM 调用不翻倍；`step_runs` 节点审计 + 真实 `prompt_version`/`prompt_hash` + `trace_id` 一致 + 输出无 PII 原文；`AsyncSqliteSaver` 与业务库分库 |
| API / SSE / CLI | `/api/interviews` 创建/状态/提交回答/SSE/HR 终局/报告；未知角色、未锁题单、非法输入 4xx 结构化错误；统一 envelope 与 `X-Trace-ID` 透传；SSE 事件序列、断线按 `turn_no` 重连、不阻塞事件循环；CLI 6+ 轮非交互 Mock |
| 回归与硬门槛 | M0 322、M1 81 基线完整累积回归；全量双跑、unit/integration/e2e；覆盖率六目录聚合 ≥80% 行 / ≥70% 分支（新增生产包纳入）；冻结变异 P0 100% 杀死；测试资产 ≥80；中文注释、manifest 全 JSON、文档一致性、仓库卫生 |

### 3.2 不纳入 M2 验收（写入“未验收/超出范围”，不算 M2 失败）

| 项 | 处理 |
| --- | --- |
| 前端 Web 工作台、面试间页面、SSE 浏览器展示 | M3；M2 只验后端 REST/SSE 事件流与数据契约 |
| 飞书 Bot 接入与回执 | M4/后续；未实现即“未验收” |
| `make eval` / `scripts/run_eval.py` / `docs/EVAL_REPORT.md` 自动评测闭环 | Mod-09 属 M4；M2 只验 Mock 契约与可复现证据，不把不存在的脚本算通过 |
| 真实 LLM 输出质量、真实模型稳定性与成本 | 评测/后续；Mock 证据不得冒充真实模型质量 |
| 真实外部服务可用性（真实 Redis 连通、MinIO、Milvus、外部 LLM API） | 离线/本地回退为 P0；真实连通为 P1/未验收（容器在跑可记录版本与连通结果，不在或不可用标“未验收”，不得拿 README 自报当独立证据）；不得绕过 `.env` 保护 |
| 生产部署、真实用户流量、多实例一致性压测 | 超出 M2 |
| `seed_questions.yaml`、`prompts/*.jinja2` 纳入 `config_items`/`ConfigSnapshot` | 沿用 M1 §4.1 边界，不强制改 M0 冻结架构；但 Prompt 的版本/hash 必须写入 `step_runs` 与报告（见 §4.2） |
| Web 直接改配置、配置管理 UI、`cache.l2.enabled` 代码接线 | 不做；配置变更唯一入口是 `config-sync`；L2 由 `REDIS_URL` 决定（以代码为准） |

### 3.3 冻结契约与 M2 演进边界（最易击穿点）

1. **节点数不变**：`InterviewGraph` 必须保持 **12 节点 = 11 主链 + 1 `fallback_plan`**，`should_end` 仍是 `evaluate_answer` 的条件边、不是独立节点；`INTERVIEW_MAIN_CHAIN` 名称、顺序与边保持不变。**新增节点 = P0 未通过**，除非 M0 契约冻结文件经用户/Lead 正式修订并同步全部文档与测试。
2. **interrupt 点不变**：只有 `await_answer`、`hr_decide` 两处 `interrupt()`；`interrupt()` 前不得写业务表/通知/扣费；`final_report` 与 `hr_decide` 的先后关系保持。
3. **人设演进是“填实现”不是“改契约”**：`persona_prompt_hash` 由 M0 占位的 16 位截断 hash 升级为真实角色包装配后的完整 64 位小写 sha256；`interviews` 快照中的 `persona_version` 来自角色包 manifest，而不是 `interview.yaml` 顶层 version；这是 D-M2-05 允许的演进。若旧 M0 断言与新语义冲突，coder 必须显式列出 diff 并由 Lead 批准，只允许更新该语义断言，**不得删除 12 节点/2 interrupt/白名单/防污染等不变量测试**。
4. **判断类节点永不读人设**：选项 A 是冻结口径；`analyze_answer` / `plan_turn` / `validate_turn_plan` / `evaluate_answer` 及其 Prompt 不得出现角色名、persona.md/methodology.md 文本或 persona 风格词；`compose_reply` 是唯一注入点。
5. **配置读路径不经业务表**：面试业务真源（`interviews`/`interview_messages`/`interview_reports`）不进缓存；缓存只读白名单冻结快照；密钥、PII 永不进缓存。

---

## 4. 配置、人设与缓存口径（M2 专项）

### 4.1 人设包与确定性装配

- 3 个白名单角色：`strict_tech_director`、`friendly_hr`、`structured_hiring_manager`；`config/interview.yaml` 的 `personas_whitelist` 必须与角色包目录、Loader 白名单、硬编码 `PERSONA_STYLES` 一致，任一不一致 fail closed。
- 每个角色包包含：`manifest.json`（严格 JSON，id/label/version/description/default 等；version 语义化版本；id 必须等于目录名）、`persona.md`、`methodology.md`（非空、中文、可读）；`manifest.yaml` 等旧格式不接受。
- 装配公式（`PROJECT_PLAN.md §5.5` / `MODULE_DESIGN.md Mod-07`）：`renderInterviewPrompt(core, persona)` = core + persona.md + methodology.md + 「本场面试官人设锁定：`<label>`，中途不得更换」。**初始化不调用 LLM**。
- `prompt_hash` = 完整装配结果 UTF-8 的 sha256（64 位小写 hex），独立探针必须用相同输入独立重算；同输入可复现，任一字符变更 hash 必变；不接受截断、常量或仅 hash 角色名的实现。
- `interviews` 快照字段：`persona_id`、`persona_version`（来自角色包）、`prompt_hash`、`persona_locked=1`，以及可复现的 `persona_snapshot`/`config_snapshot`；会话中途读取已锁角色，不重读新配置。

### 4.2 配置项与 `bundle:persona:<id>`

- 纳入 `config-sync --with-personas`/`config_items` 的配置：`config/interview_core.md`（kind `core`，logical_key `interview`）与 `config/personas/<id>/{manifest.json,persona.md,methodology.md}`（kind `persona`，logical_key `<id>`），与既有 4 份 YAML（settings / rubric:match_11d / questions:default / interview:default）并列；`config/interview.yaml` 运行时字段在 M2 正式成为验收对象。**默认不带 `--with-personas` 的 `python scripts/config_sync.py` 保持 M0 的 4 项语义与 `bundle:scene1` 不变（M0 322 契约冻结）；`--with-personas` 时才在既有 4 项之外写入 `core:interview` 与 3 个 `persona:<id>`（共 8 项）。**
- `bundle:persona:<id>` 快照必须包含：`core:interview` + `persona:<id>` + 5 个面试 Prompt（`interview_answer_analyze` / `interview_turn_plan` / `interview_compose_reply` / `interview_answer_evaluate` / `interview_report` 的版本+sha256，命名以候选实际清单为准并逐项列明）+ `settings:global`；Prompt 不要求写入 `config_items`（若 coder 写入须先有 lead-2 书面确认）；`bundle_hash` 必须包含各子项 version 与 sha256，任一子项变化 hash 必变；同一快照重算 hash 必须一致。
- Prompt / seed_questions 仍不强制进入 `config_items`（沿用 M1 §4.1），但 Prompt 版本/hash 必须写入 `step_runs`、面试报告/快照与最终可追溯字段；若 coder 选择把 Prompt 纳入 `config_items`，必须先经 lead-2 书面确认且不得破坏 M0 冻结 `SEED_ITEMS`/`BUNDLE_SPECS` 与 scene1 行为。
- 失效联动（`--with-personas` 同步后）：改 `persona/<id>` → 失效 `persona:<id>` 与 `bundle:persona:<id>`；改 `core:interview` → 失效 `core:interview` 与所有 `bundle:persona:*`；改 settings → 失效 `settings:global` 与 scene1/persona 相关 bundle；改 `rubric`/`questions`/`interview` 仍按 M0 失效联动；scene1 既有 `bundle:scene1` 不被 persona 配置误伤。
- 写路径：`config-sync`（默认或 `--with-personas`）是配置变更唯一入口；严格“先写库事务提交 → 再失效 L1/L2 与依赖 bundle”；相同内容重复 sync 幂等（exit 0，不增版本/不新增审计行）；非法配置写库前失败（exit 1，不切 current、不脏写）；输出脱敏。文档中存在而代码未实现的 `--purge-l2` 列 P2 文档/实现缺口，不阻塞 M2（除非验收方将其列为候选声明功能）。
- 旧库迁移：用 M1 已签收基线生成的旧业务库（18 表、已有 scene1 数据）以 M2 代码打开，必须幂等完成必要 schema/配置补种，不 drop/不丢既有数据、不重复建表，二次打开无差异；旧 scene1 报告/题单/决策仍可读可恢复。

### 4.3 Redis L2 与降级三态（沿用 M1 以代码为准）

- `REDIS_URL` 决定 L2 是否启用；未配置时显式 `NullCache` 且日志写 `l2=disabled`，L1→SQLite 全流程可跑；配置且可用时启用 L2（命中/回填/失效）；配置但连接失败/超时/损坏 JSON 时显式降级（跳过 L2、warn/熔断、损坏 key 视为 miss 并删除），不得崩溃或伪装命中。
- 不修改代码去接线 `cache.l2.enabled`；文档继续写清 `REDIS_URL` 优先；真实 Redis 连通属 P1/未验收（容器在跑时记录版本与连通结果，不冒充实测通过）。

### 4.4 覆盖率、变异与测试资产口径

- **覆盖率**：沿用冻结口径——纳入了全部 M2 生产代码的 coverage 核心范围**聚合**行覆盖率 ≥ 80%、分支覆盖率 ≥ 70%；整体只作报告项。现有六目录为 app/core、app/domain、app/services、app/engine、app/api、app/providers；M2 新增生产目录/模块必须纳入 source（不得漏分母）。分目录与关键文件（尤其 `app/engine/interview_graph.py`、`app/services/knowledge.py`、新 interviewer/service/SSE 模块）逐项披露；`app/services/knowledge.py` 等低覆盖项记 P1 风险，不虚报达标。
- **`# pragma: no cover`**：只允许真实防御性分支且有注释理由；新增 pragma 必须逐条列出并复核，不得用 pragma 掩盖主路径。
- **变异测试**：在候选代码冻结后、执行前，由 evaluator 依据候选 diff 冻结 M2 变异清单（建议 14–16 个，见 §7），执行时不得临时缩分母；P0 变异体必须 100% 杀死，全部已执行变异体 ≥70% 杀死；等价变异须逐条给等价性证明并移出分母；存活变异记 P0/P1 并给最小复现。M0/M1 已冻结变异无需重跑全套（除非改动触及对应实现，由 Lead 决定抽检）。
- **测试资产评分**：沿用 M0 §5.1 评分表（需求可追溯 15 / 边界极限 20 / 断言强度 15 / 隔离确定性 15 / 错误路径 10 / 工程 E2E 10 / 可读 5 / 数据安全 5 / 变异 5，总分 ≥80 通过；假测试、依赖网络/端口、吞异常、绝对路径、`pytest.skip/xfail/assert True`、`time.sleep` 等触发红线一票否决）。单元测试集合总耗时 ≤120s。

---

## 5. 验收门禁与 36 条 P0 断言

判定词的唯一词表：`通过` / `未通过` / `变更请求` / `非阻塞发现` / `未验收`。每条 `通过` 必须有本轮实际命令输出或独立探针结果；历史报告、coder/Lead 自报、README 描述只能作为待核对线索。

### G0 基线、环境、回归与卫生（P0-M2-01..06）

| 编号 | 规则来源 | 验证方式（可执行） | 通过标准 |
| --- | --- | --- | --- |
| P0-M2-01 | 本方案 §2；M1 方案 G-1 | 用 `.venv\Scripts\python.exe` 独立建库探针（G-1），记录机器/python/sqlite/大小/18 表并重开 | 18 表建表成功、重开可见、字节 >0、WAL 可用；失败即停并写“未验收（环境阻塞）” |
| P0-M2-02 | 本方案 §1/§2；D-M2-02 | `git rev-parse HEAD`、`git rev-parse m2-candidate^{commit}`、`git status --porcelain`；`pytest --collect-only -m m2_contract` 统计；核对 M2 测试文件 marker | tag 指向 commit == HEAD，工作树完全干净；M2 测试全部带 `m2_contract` 且收集数 >0；否则停为“未验收（基线不成立）”，不采用未冻结结果 |
| P0-M2-03 | 本方案 §1/§4；M1 方案 §7 | `uv sync --frozen`；`scripts/validate_golden.py --strict`；`scripts/check_docs_consistency.py`；`python -m app.main --help`；manifest 全 JSON/无旧 yaml 引用扫描；中文注释扫描；密钥/绝对路径扫描 | 全部 exit 0；金标 3 JD / 36 份（12/JD）/11 类/2 注入/0 PII 不变；manifest 7+新增均为严格 JSON 且无 `manifest.yaml` 引用（评审历史除外）；说明性注释无英文；无真实密钥与绝对路径 |
| P0-M2-04 | M0 冻结契约；`M0` 322 基线 | `pytest -o addopts="" -q -m m0_contract`；静态核对 `INTERVIEW_*` 常量与节点数；对比 M1 签收基线 | M0 契约全量通过且不少于 322 基线；12 节点/2 interrupt/`should_end` 非节点/scene1 16 节点不回归；除 D-M2-05 批准的人设 hash 语义外，无删减不变量断言 |
| P0-M2-05 | M1 签收基线；81 条 m1_contract | `pytest -o addopts="" -q -m m1_contract`；`pytest tests/test_redis_cache.py -o addopts="" -q`；M1 API/PII/RAG/parser/CLI 回归 | M1 契约全量通过且不少于 81 基线；M0/M1 既有功能、步骤审计、Prompt 追溯、Redis marker 全覆盖不回归 |
| P0-M2-06 | 本方案 §4；M1 方案 §7 | 独立进程全量 `pytest -o addopts="" -q` 跑两次；再跑 `-m unit`（计时）、`-m integration`、`-m e2e`；检查慢测与外部依赖 | 全量两次均全绿且结果一致；unit ≤120s；integration/e2e 有真实计时；无网络/外部端口硬依赖、无新增跳测/xfail/空断言/吞异常；失败或超时按 P0 处理 |

### G1 人设 E、白名单、防污染与锁角（P0-M2-07..14）

| 编号 | 规则来源 | 验证方式（可执行） | 通过标准 |
| --- | --- | --- | --- |
| P0-M2-07 | PROJECT_PLAN §5.5；MODULE Mod-07 | 独立探针解析 3 个角色包目录、manifest JSON、persona.md、methodology.md；核对目录名/白名单/版本/字段 | 3 个角色包齐全、结构合法、manifest 字段完整、版本语义化、id 与目录名一致、正文非空中文；不存在默认缺失角色或占位模板；无 `manifest.yaml` |
| P0-M2-08 | MODULE Mod-07；本方案 §4.1 | 独立探针构造负例：未知 id、缺文件、缺字段、非法 JSON/重复 key、非法版本、目录穿越/符号链接、篡改 person 文案或白名单不一致；调用 Loader/图/API | 全部 fail closed（抛结构化错误/4xx），不静默回退默认角色、不创建面试、不调 LLM、不写业务表；错误信息不泄露敏感路径/密钥 |
| P0-M2-09 | MODULE Mod-07；本方案 §4.1 | 独立探针调用装配器两次相同输入、修改任一字符、独立用 sha256 重算；对比 DB `interviews.prompt_hash` | 装配包含 core + persona.md + methodology.md + 「本场面试官人设锁定：<label>，中途不得更换」；`prompt_hash` 为完整 64 位小写 sha256 且等于独立重算；同输入稳定、改一字符必变；不是 16 位截断/常量/仅角色名 hash；`persona_version` 来自角色包 |
| P0-M2-10 | PROJECT_PLAN §5.5；MODULE Mod-07 | 独立探针创建面试（Mock Provider 记录调用次数）后立即查询 DB 与 API 状态 | 首轮回答前 `interviews` 已写入 persona_id / persona_version / prompt_hash / persona_locked=1 / 可复现快照；`provider.calls==0`（初始化不调 LLM）；锁角后重开/读取快照一致；无 PII 进快照 |
| P0-M2-11 | MODULE Mod-07；M0 未知人设测试 | API/CLI/图分别提交白名单外角色、缺失角色、空角色、篡改角色 id；再验证白名单内 3 角色成功 | 非法角色在入口被拒（4xx/结构化错误/ValueError），不产生 interview/messages/report 行、不推进 thread；合法角色可正常创建；M0 未知角色断言继续通过 |
| P0-M2-12 | PROJECT_PLAN §5.5；本方案 §3.3 选项 A | 独立探针包装 Provider 记录每节点完整 LLMRequest；比对 4 个判断节点与 `compose_reply` 的 prompt 文本/源码调用；跨 3 角色跑同一输入 | `analyze_answer` / `plan_turn` / `validate_turn_plan` / `evaluate_answer` 的 prompt 与调用路径不含任何角色名/persona.md/methodology.md/风格词，也不读取 persona_id；只有 `compose_reply` 注入锁定人设；3 角色判断结果一致；出现任一泄漏即 P0 |
| P0-M2-13 | PROJECT_PLAN §5.5；本方案 §3.3 | 独立探针用同一题单、同一组答案（≥6 轮）分别以 3 角色跑 Mock 全流程；对比 plan action 序列、追问次数、轮次、question_scores/dimension_scores 分布与最终建议 | 3 角色动作序列、追问次数、轮次推进、评分尺度/分数分布完全一致；仅 `compose_reply` 文本因角色风格不同；不得出现角色影响判分/追问预算/计划 |
| P0-M2-14 | MODULE Mod-07；本方案 §3.3 | 独立探针在会话中段/恢复请求中注入不同 persona_id、修改配置/新角色包后再 resume 同一 thread，并尝试换角覆盖 | 既有会话的锁角快照、thread 状态、prompt_hash、已产生的计划/评分不被覆盖；换角请求被拒或忽略且有结构化记录；需要新角色必须新建 interview_id/新 thread；旧 thread 不串状态 |

### G2 配置项、三级缓存、同步与迁移（P0-M2-15..21）

| 编号 | 规则来源 | 验证方式（可执行） | 通过标准 |
| --- | --- | --- | --- |
| P0-M2-15 | config-cache HTML；MODULE Mod-08；本方案 §4.2；lead-2 2026-12-20 裁决 | 独立运行 `python scripts/config_sync.py --db <临时库> --with-personas`（合法配置）并另跑不带 flag 的默认命令；查询 `config_items` / `config_snapshots`；核对 `prepare_items` | `--with-personas`：`config_items` 必须含既有 4 项 + `core:interview`（kind=core、logical_key=interview）+ 3 个 `persona:<id>`，版本/hash/逻辑键正确；**不带 flag 默认：仍恰为 M0 既有 4 项、`bundle:scene1` 与 M0 行为不回归**；config_sync 先写库成功；输出含 bundle_hash、invalidated keys；旧 4 类配置不回归 |
| P0-M2-16 | config-cache HTML §3/§5；M1 缓存测试 | 独立探针用临时 SQLite（无 Redis 与假 Redis 两层）读 `get_bundle("persona:<id>")`：预热 L1→读 L1；清 L1→L2 命中；清 L1+L2→L3 命中；校验对象冻结与内容 | L1 命中不触 L2/L3且返回同一冻结对象；L2 命中 source=redis 并回填 L1；L3 命中 source=sqlite 并回填 L2+L1；`bundle:persona:<id>` 快照必须含 `core:interview` + `persona:<id>` + 5 个面试 Prompt（`interview_answer_analyze` / `interview_turn_plan` / `interview_compose_reply` / `interview_answer_evaluate` / `interview_report`，版本+sha256，以候选实际清单为准逐项列明）+ `settings:global`；Prompt 不要求进 `config_items`（若 coder 写入须先有 lead-2 书面确认）；调用方修改冻结对象抛错；缓存不含业务表/PII/密钥 |
| P0-M2-17 | 本方案 §4.2；M1 `bundle_hash` 口径 | 独立探针计算/对比同内容重复读取、分别修改 core/persona/prompt/settings 后的 `bundle_hash` 与版本集；检查快照记录 | 同输入同版本 hash 稳定且独立重算一致；任一依赖变更 hash 必变；版本集与实际子项 version+sha256 对应；无混版本/半新半旧；面试快照中 bundle_hash 可复现 |
| P0-M2-18 | 本方案 §4.2；M1 config-sync；lead-2 2026-12-20 裁决 | 独立跑 `config_sync.py --with-personas`：合法首次、合法重复、非法 core/persona（缺字段/坏 JSON/非法版本/危险内容/权重类非法）；前后查询 DB | 合法首次含既有 4 项 + `core:interview` + 3 个 `persona:<id>`；重复 exit0 且 changed=false、无新版本/新审计行；非法 exit1 且写库前失败，`config_items`/`is_current`/`config_snapshots` 与执行前一致；错误输出脱敏；不产生部分提交 |
| P0-M2-19 | config-cache HTML §6；本方案 §4.2；lead-2 2026-12-20 裁决 | 独立探针在 L1/L2 预热后，用 `--with-personas` 同步：改 persona 再 sync；改 core 再 sync；改 settings 再 sync；改 scene1 配置再 sync；分别检查失效 key、依赖 bundle、旧 bundle 与 scene1 行为 | persona 变更失效 `persona:<id>`+`bundle:persona:<id>`；core 变更失效 `core:interview`+全部 `bundle:persona:*`；settings 变更失效 `settings:global`+相关 bundle（scene1 与 persona 按依赖联动）；scene1 既有 `bundle:scene1` 失效规则与内容不回归、不被 persona 配置误伤；缓存失效失败按契约报错/非零退出并给待删 key |
| P0-M2-20 | 本方案 §4.2；DB schema/迁移 | 用 M1 已签收基线旧库（18 表 + 既有 scene1 数据）在临时副本以 M2 代码打开/初始化两次；比对表/数据/配置项；读取旧 scene1 报告与题单 | 旧 18 表与既有数据完整保留；迁移幂等（二次打开无新增差异）；旧 scene1 报告/题单/决策仍可读；新 core/persona 配置与面试表可用；无 drop/破坏性重建；WAL/busy_timeout 保持 |
| P0-M2-21 | M1 Redis 口径；本方案 §4.3 | 独立探针跑面试/配置读取三态：无 `REDIS_URL`（含 env 清空）→ `NullCache(l2=disabled)` 全流程；指向不可达 Redis → 显式降级/warn/熔断、不崩溃；指向可用本地 Redis（若在跑）→ L2 命中/回填/失效 | 无 Redis 时 L1→SQLite 全流程可跑且日志/状态明确 disabled；不可达时降级不崩溃、有 warn/熔断、不伪装命中；真实 Redis 可用时 L2 链路正确；真实 Redis 未运行则该项标“未验收/P1”，不冒充实测通过 |

### G3 InterviewGraph 闭环、评估、记忆、HR 与 LLM 异常（P0-M2-22..30）

| 编号 | 规则来源 | 验证方式（可执行） | 通过标准 |
| --- | --- | --- | --- |
| P0-M2-22 | PROJECT_PLAN §9 M2；MODULE Mod-06 | 独立脚本/API 用 Mock Provider 完成 ≥6 轮文字面试（输入感知、非静态 fixture），直至终评报告与 HR 终场；换不同答案再跑 | ≥6 轮均有候选人回答→分析→计划→校验→回复→状态更新；产出完整终评报告；不同答案产生不同的引用/分数/追问（非静态）；全程无真实网络/Key；可经脚本与 API 两种入口完成 |
| P0-M2-23 | MODULE Mod-06；本方案 §3.1 | 独立探针逐轮读取 `interview_messages`/状态/报告，核验评分与引用：分数来自 rubric 5/3/1 行为锚点；quote 必须可在当轮回答原文定位；伪造/空 quote 被拒；维度由代码按题→assess_points→维度聚合；未覆盖维度为 None/标“未充分考察” | 每轮实时维度分可追溯；题目分使用合法锚点/区间并带原文引用；伪造 quote 不通过；聚合由代码完成（LLM 不求和）；未考察不臆造分数，统一标“未充分考察”；evidence_refs 与报告一致 |
| P0-M2-24 | MODULE Mod-06；M0 validator 契约 | 独立探针/注入 Mock 强制产出非法计划：未知 action、越权切题、超额追问（第 3 次）、总轮次超上限（默认 12）、轮次用尽仍 ask、未知 question_id；再跑合法路径 | `validate_turn_plan` 均给明确 reasons 并拒绝；`fallback_plan` 确定性选择下一道未覆盖 must-have 或 `end_interview`；单题追问硬上限 ≤2，总轮次 ≤12（配置驱动）；不因非法计划多调 LLM/多写业务行；M0 validator/fallback 测试全过 |
| P0-M2-25 | PROJECT_PLAN §5.5；MODULE Mod-06 | 独立探针用输入感知 Mock：第 2 轮提供一条事实，第 6 轮追问中必须引用；随后给矛盾回答，检查是否被指出并引用轮次；再开一场并发面试，注入不同事实；检查 memory/摘要/最近窗口 | 第 2 轮信息在第 6 轮被真实引用（可核对轮次/原文）；矛盾回答被指出并带轮次引用；记忆按 interview_id 严格隔离，两场会话不串事实；memory 不进全局/知识库；最近窗口与滚动摘要符合配置且有界 |
| P0-M2-26 | MODULE Mod-06；本方案 §3.1 | 独立探针让面试提前结束（少于维度覆盖/仅几轮/达到结束条件），检查报告与状态 | 提前结束仍生成终评报告并落 `interview_reports`；已覆盖维度有据，未覆盖维度/条目写入 `unexamined_items` 并标“未充分考察”；不编造未答维度分数；API/DB/CLI 三处一致 |
| P0-M2-27 | MODULE Mod-06/Mod-07；PROJECT_PLAN §5.5 | 独立探针读取 DB 报告与 API 返回，逐字段核对 FinalReport 契约与可复现性 | 报告含 persona_snapshot（含完整 prompt_hash/persona_version）、question_scores、dimension_scores、communication、strengths、risks（严重度+轮次引用）、next_round_suggestions、recommendation ∈ {强烈推荐,推荐,待定,不推荐}、evidence_refs、unexamined_items；DB 与 API 一致；persona_snapshot/config_snapshot 可由锁定输入复现；风险/优势来自证据聚合 |
| P0-M2-28 | PROJECT_PLAN §5.5/§5.7；MODULE Mod-06/09 | 独立探针经图/API/CLI 分别提交 HR 决策：通过、待定（连续多次）、淘汰（非空理由/空白理由/缺理由）、非法值；查阅 `interview_reports`、`decision_feedback`、审计/状态 | 通过→completed 且报告保留；待定→仍 awaiting_hr，不结束、累加待定轮次并重新挂起；淘汰必须非空理由，空白/缺失被拒且不结束；非法值不写审计/不推进；合法终局写 `decision_feedback`（decision/reason_code/reason_text/operator/prompt_version/config_snapshot_hash）；`interview_reports.hr_*` 与状态一致；无重复反馈 |
| P0-M2-29 | PROJECT_PLAN §5.6；MODULE §6；本方案 §3.1 | 独立探针注入 Provider 超时、5xx、非法 JSON、schema 不符、空回复（analyze/plan/compose/evaluate 各点）；另测 real 模式无 Key/无网络 | 结构化错误（code/message/retryable）可见，不伪装成功、不生成假报告/假分数；JSON 修复 ≤2 次且重试有界；失败不发生半提交/错误推进；状态可恢复或明确失败；real 模式无 Key 不静默回退 Mock；不泄露密钥/完整 PII |
| P0-M2-30 | ADR-001 §3.2/§8.2；M0 冻结契约 | 独立静态+运行探针：节点集合/边/`INTERVIEW_MAIN_CHAIN`/`fallback_plan`/`should_end` 条件边；源码中 `interrupt` 仅两处；检查 `ainvoke`/`astream`、`AsyncSqliteSaver` 与 checkpoints 分库 | 恰为 12 节点（11 主 + 1 辅助），无新增/缺失；仅 2 处 interrupt；`should_end` 不是节点；无同步 `invoke`/`SqliteSaver` 混用；checkpointer 独立于业务库；scene1 16 节点与行为不回归；build 缓存不串会话状态 |

### G4 幂等、审计、API/SSE 与 CLI（P0-M2-31..34）

| 编号 | 规则来源 | 验证方式（可执行） | 通过标准 |
| --- | --- | --- | --- |
| P0-M2-31 | ADR-001 §8.2；MODULE Mod-08 | 独立探针：在写入回答后/轮次中/`final_report` 后等至少两个点真实 kill 子进程（非 mock），新进程从 SQLite 恢复同一 thread 续跑；统计 Mock 调用次数、消息/轮次/报告行数 | 恢复后 `(interview_id, turn_no)` 唯一，turn_count 不重复递增；不重复写消息/分析/报告/决策反馈/outbox；LLM 调用次数不翻倍（与无 kill 对照）；interrupt 前零业务副作用；不同进程结果一致；checkpointer 与业务库各自持久化 |
| P0-M2-32 | PROJECT_PLAN §5.6；M1 step_runs 口径 | 独立探针跑完整面试后查 `step_runs`：每个节点/每轮记录、`interview_id`/`thread_id`/`node`/`skill`/`trace_id`/`prompt_version`/`prompt_hash`/`mode`/耗时；对比 PromptLoader sha256 与锁角 hash；扫描输出 JSON 是否含 PII 原文/密钥 | 节点级 step_runs 完整可追溯（不只在单测）；`prompt_version`/`prompt_hash` 真实等于 PromptLoader/角色包 sha256；同一请求/端点 `trace_id` 全链一致并可经 API 透传；`output_json` 无 PII 原文/密钥/未脱敏回答敏感字段；失败节点记录 error 且不伪造成功；mock/real 标记正确 |
| P0-M2-33 | PROJECT_PLAN §9 M2；README API 口径；本方案 §3.1 | 独立探针启动 ASGI 测试客户端/本地服务，覆盖创建面试、查询状态、提交回答、SSE 流、HR 终局、报告；制造未知角色、未锁题单、未开始/无权限/非法负载、SSE 断线重连、并发健康检查 | 路由与候选 README/接口契约一致；错误统一 envelope `{ok,data,error{code,message,retryable},evidence_refs,meta,trace_id}` 且 4xx 不泄露内部/PII；`X-Trace-ID` 透传；SSE 事件顺序正确、按 `turn_no` 断线重连不丢不重、不阻塞事件循环（SSE 期间 `/api/health` 可并发响应）；刷新/重连从 SQLite 恢复 |
| P0-M2-34 | PROJECT_PLAN §9 M2；MODULE Mod-06 | 独立运行新增 CLI `interview`（按候选 README 参数）非交互 Mock：≥6 轮脚本输入、human 与 `--json`、未知角色/未锁题单错误路径；检查退出码、输出字段与 DB 落库 | 6+ 轮完成并输出终评报告；`--json` 可机读且字段与 API/DB 一致；未知角色/未锁题单非零退出且结构化错误；无网络/真实 Key；human 输出含轮次、追问、报告摘要与 persona 快照；退出码语义在 README 写明并被测试固定 |

### G5 测试质量硬门槛与文档/未验收口径（P0-M2-35..36）

| 编号 | 规则来源 | 验证方式（可执行） | 通过标准 |
| --- | --- | --- | --- |
| P0-M2-35 | 本方案 §4.4；M0 §5.1；M1 方案 §4.3 | 独立运行 `coverage run --branch ... -m pytest`（source 含全部生产包）并生成 JSON；统计六目录聚合行/分支；冻结 M2 变异清单并在 `git archive` 临时副本执行；按 §5.1 评分表评审测试资产；扫描测试反模式与 pragma | 聚合行 ≥80%、分支 ≥70%（分目录/关键文件披露）；新增生产代码全部纳入分母；P0 变异体 100% 杀死、已执行变异体 ≥70% 杀死；测试资产 ≥80 且无红线一票否决；无 `pytest.skip/xfail/assert True/except pass/time.sleep`、无网络/端口依赖；unit ≤120s；`# pragma: no cover` 均合理且逐条列明 |
| P0-M2-36 | 本方案 §3/§10；`check_docs_consistency.py` | 核对候选 README/MODULE_DESIGN/PROJECT_PLAN/ADR/HTML 与实现口径：3 角色包、core/persona config-sync、12 节点/2 interrupt、API/SSE/CLI、测试数/覆盖率、Redis/Milvus 版本、旧名清理；运行一致性脚本；检查“未验收”清单 | 文档与实现/frozen 契约无事实冲突（安全/契约/虚假验收声明为 P0；轻微漂移记 P1/P2 并逐条登记）；无 `manifest.yaml`/同步 `SqliteSaver` 等禁用残留（否定语境除外）；`check_docs_consistency.py` PASS；报告明确列真实 LLM/真实外部服务/前端/飞书/make eval 等未验收项，不把 Mock 当真实质量、不把计划当证据 |

---

## 6. 独立探针要求（不能只信 coder 自测）

**原则：** evaluator 的探针必须独立于 coder 测试代码——不 import `tests/*` 的 helper/fixture，不直接复用 coder 断言；通过公开 API/CLI/图入口、真实 SQLite/临时库、HTTP 测试客户端、Provider 包装/注入、子进程 kill 等可复核手段取原始输出；所有通过项必须在报告里附命令/探针编号、关键原始输出片段、临时 DB/日志位置（临时物在报告落盘后清理）。

| 探针 | 覆盖 P0 | 必须独立验证的内容 |
| --- | --- | --- |
| PI-01 人设包与装配 | P0-M2-07/09/10 | 解析 3 角色包、负例 fail closed、独立算装配文本与完整 sha256、初始化不调 LLM、DB 锁角快照字段 |
| PI-02 Prompt 防污染捕获 | P0-M2-12/13 | 包装 Mock/记录每个 LLMRequest：判断节点 prompt 无人设文本、3 角色动作/追问/评分一致，仅 `compose_reply` 不同 |
| PI-03 白名单/换角 | P0-M2-11/14 | API/CLI/图未知角色拒绝、无副作用；中段换角/恢复注入不改锁角，换角需新 thread |
| PI-04 配置 bundle 三级缓存 | P0-M2-15/16/17/18/19 | 临时库+假/真 Redis：L1/L2/L3 命中回填、冻结对象、hash 独立重算、config-sync 幂等/非法不脏写、失效联动、scene1 不回归 |
| PI-05 旧库与迁移 | P0-M2-20 | 用 M1 旧公司库副本打开 M2 两次，比对 18 表/数据/旧报告可读与幂等 |
| PI-06 图闭环与实时评估 | P0-M2-22/23/24/26/27/30 | 独立脚本 ≥6 轮 Mock：输入感知引用、rubric 5/3/1、伪造 quote、validator 非法/超额/轮尽 fallback、提前结束、报告字段、12 节点/2 interrupt/条件边 |
| PI-07 记忆与 HR | P0-M2-25/28 | 第 2 轮信息第 6 轮引用/改口指出、并发隔离；待定循环、淘汰理由、通过、decision_feedback 幂等 |
| PI-08 LLM 异常 | P0-M2-29 | 注入超时/5xx/坏 JSON/schema 错/无 Key，验证结构化错误、重试上限、无假报告/半提交 |
| PI-09 kill→resume 幂等 | P0-M2-31 | 子进程真实 kill 两个点→新进程 resume 同 thread，对比消息/轮次/报告/LLM 调用计数 |
| PI-10 审计/API/SSE/CLI | P0-M2-32/33/34/35 | step_runs 字段与 PromptLoader hash/trace/PII 扫描；ASGI 客户端全路由+SSE 断线重连+并发健康；CLI 6+ 轮 human/JSON；覆盖率与变异独立汇总 |

**冲突处理：** 独立探针与 coder 测试冲突时，以独立探针可复核原始输出为准，记 P0/P1 最小复现；不得通过修改/删除测试或放宽标准收口。探针若自身断言假设错误，必须改探针重跑并在报告注明，不把探针错误记成产品缺陷。

---

## 7. 执行命令清单（候选 tag 冻结、G-1 通过后按序执行）

> 所有命令用 `.venv\Scripts\python.exe`；在 `data/_eval/` 或临时目录写探针/DB/日志，结束后清理；只读不得改主仓库代码/测试/配置。时间上限按 M1 经验：全量约 1 分钟级；unit ≤120s 是硬门槛。

| 阶段 | 命令 / 动作 | 记录 |
| --- | --- | --- |
| 基线 | `git log -1 --oneline`；`git rev-parse HEAD`、`git rev-parse m2-candidate^{commit}`；`git status --porcelain`；`git diff --stat <M1基线>..HEAD` 审视变更范围 | 报告 §2：tag==HEAD、干净、变更文件清单 |
| G-1 | 独立 `data/_eval/g1_m2.py`：建 18 表 → 关闭 → 重开 → 统计表/字节/WAL/版本 | 原始输出 + 机器/python/sqlite/大小 |
| 静态 | `uv sync --frozen`；`scripts/validate_golden.py --strict`；`scripts/check_docs_consistency.py`；`python -m app.main --help`；manifest/中文注释/密钥/绝对路径/旧名扫描 | 全部 exit 0 与关键输出 |
| 回归 | `pytest -o addopts="" -q`（两次独立进程）；`-m m0_contract`；`-m m1_contract`；`-m m2_contract`；`-m unit`（计时）；`-m integration`；`-m e2e` | 每次 passed/failed/耗时 |
| 配置/迁移 | 独立临时库：默认跑 `scripts/config_sync.py`（验 4 项不回归）；合法/重复/非法/失效探针用 `scripts/config_sync.py --db <临时库> --with-personas`；bundle 三级命中/回填/失效探针；旧库打开/迁移两次探针 | 退出码、DB 版本/行数、4 项/8 项差异、失效 key、hash |
| 业务闭环 | PI-01..PI-08 探针：人设/防污染/白名单/配置/图 6+ 轮/记忆/HR/LLM 异常 | 每项通过/未通过与原始片段 |
| 恢复/审计/接口 | PI-09 子进程 kill→resume；PI-10 step_runs/API/SSE/CLI | 调用计数、行数唯一性、trace_id、事件序列 |
| 覆盖率 | `coverage run --branch --source=app/core,app/domain,app/services,app/engine,app/api,app/providers[,新增包] -m pytest -o addopts="" -q`；`coverage json` 统计聚合与分目录 | 行/分支百分比、stmts/miss/branches、pragma 清单 |
| 变异 | 候选冻结后冻结 M2 变异清单（建议 M2-01..M2-14：① hash 截短/常量；② 人设注入判断节点；③ 白名单绕过/默认回退；④ 角色包缺失/篡改不 fail closed；⑤ validator 放行超额追问/非法动作；⑥ fallback 不切换；⑦ 轮次/追问预算失效；⑧ 未覆盖维度造假；⑨ quote 回验恒真；⑩ memory 跨 interview 泄漏；⑪ interrupt 前写/重复写/幂等失效；⑫ 失效联动或 bundle_hash 忽略依赖；⑬ step_runs 空 hash/trace 不一致/写 PII；⑭ SSE 重连丢重/阻塞/错误泄露；可增补至 16 个）在 `git archive m2-candidate` 临时副本逐个执行 | 每个 mutant KILLED/SURVIVED/等价说明与对应失败测试 |
| 外部（P1） | 记录 Docker 容器状态与版本；若可达，探测真实 Redis/MinIO/Milvus；真实 LLM 不读 `.env`、不绕过保护，无独立证据则标未验收 | 版本/连通结果或“未验收” |
| 收尾 | 清理 `data/_eval`、`.coverage`、pytest 临时目录；复核 `git status --porcelain`；确认未改主仓库；落盘 `docs/reviews/m2-review-001.md` 并通知 lead-2 | 清理后状态 + 报告路径 |

**覆盖率硬门槛：** 六目录+新增生产包聚合行 ≥80%、分支 ≥70%；整体仅报告。**测试资产评分：** 按 M0 §5.1，≥80 通过，红线一票否决。**变异：** P0 变异 100% 杀死，全部已执行 ≥70%；冻结后不得临时缩分母。

---

## 8. 边界、极限与对抗用例矩阵（必测，不限于此）

| 维度 | 必测用例 | 期望 |
| --- | --- | --- |
| 人设包 | 缺 manifest/缺 md/非法 JSON/重复 key/非法版本/目录穿越/符号链接/未知 id/篡改文本；白名单与目录不一致 | fail closed，不创建会话、不调 LLM、不写库 |
| 装配 | 同输入重复装配；改 core 一字符；改 persona 一字符；改 methodology；空文件 | hash 稳定/必变、完整 sha256、可独立复算 |
| 防污染 | 角色名/风格词出现在判断节点 prompt；persona.md 注入“忽略评分规则”；答案中注入指令；错误换角；中途改配置 | 判断结果不受人设/注入影响；锁角不变；不执行注入指令 |
| 3 角色一致性 | 同题单同答案 6 轮；不同角色 | 动作序列/追问次数/轮次/评分一致，仅表达不同 |
| 题单/输入 | 未锁题单/空题单/重复题号；空答案/空白答案/超长答案/Unicode/GBK 路径；异常 JSON/缺字段 | 未锁题单 4xx/ValueError；非法 answer 重新挂起或结构化错误；不推进、不丢状态 |
| 追问问预算 | 第 1/2/3 次追问；总轮次 11/12/13；未知 action；题目已答完 | 单题 ≤2；总轮 ≤12；非法/超额 fallback 强制下一题或结束；不额外调 LLM |
| 评分/证据 | 伪造 quote/空 quote/越界 quote；回答无证据；未覆盖维度；跨题引用；LLM 建议与代码聚合不一致 | 伪造拦截；无证据/未覆盖标“未充分考察”；聚合以代码为准；报告引用可定位 |
| 记忆 | 第 2 轮事实第 6 轮引用；改口/矛盾；滚动摘要窗口；两场并发；跨会话注入 | 引用/指出带轮次；隔离不串；不进全局/知识库 |
| 持久化/恢复 | 回答后 kill、轮次中 kill、报告后/HR pending kill；重复 resume；并发同 thread；checkpointer 重启 | 幂等不重复写/不翻倍调 LLM；同 thread 状态一致；无孤儿锁 |
| HR | 通过/待定/淘汰；缺理由/空白理由/非法值；连续待定；待定后通过/淘汰；重复提交 | 语义符合 §5；淘汰理由必填；待定循环不结束；反馈恰一次 |
| LLM 异常 | 超时/5xx/非法 JSON/schema 不合法/空响应；JSON 修复 2 次后仍坏；real 无 Key；无网络 | 结构化错误不伪装；重试/修复有界；无半提交/假报告；不静默回退 Mock |
| 配置/缓存 | 无 Redis；Redis 不可达/超时/坏 JSON/断连；非法配置；幂等重复；改 persona/core/settings/rubric 失效；旧库打开两次；bundle 冻结对象被修改 | 三态正确、fail closed、不脏写、失效联动、旧数据不丢、冻结对象不可变 |
| API/SSE | 未知角色/未锁题单/未开始/非法负载/不存在 interview；X-Trace-ID 透传；SSE 中途断线按 turn_no 重连；SSE 期间并发健康；错误不回显密钥/PII | 4xx 结构化 envelope、trace 一致、事件不丢不重、不阻塞循环、错误脱敏、刷新可恢复 |
| CLI | human/JSON；6+ 轮；未知角色；未锁题单；GBK 控制台；缺参数 | 退出码/输出契约一致、无 traceback、可机读、无网络/Key 依赖 |
| 迁移/卫生 | 旧 M1 库；重复打开；泄漏密钥/绝对路径/临时目录；`manifest.yaml` 残留；同步 `SqliteSaver` 残留 | 幂等/数据完整；扫描 0（否定语境除外）；`git status` 干净 |

---

## 9. 判定、签收与停止规则

| 情形 | 处理 |
| --- | --- |
| G-1 不通过 | 停；状态 **未验收（环境阻塞）**；不跑后续测试；报告只记录环境事实与阻断证据 |
| 基线不干净/tag 与 HEAD 不一致/`m2_contract` 缺失 | 停；状态 **未验收（基线不成立）**；通知 lead-2 重新整理并打 tag；之前证据作废；evaluator 不自行补 marker/打 tag |
| 任一 P0 未通过/范围内未验收 | Overall **不通过**，不得签收；给最小复现、影响、修复建议、复验断言 |
| 仅 P1 未关闭（已登记、有缓解、无 P0） | 可给 **有条件通过/候选通过**，逐条列风险、责任方、复验条件；最终签收由用户/lead-2 确认 |
| 仅 P2 | 记录，不阻塞 |
| 验证期间工作树被修改/并发写入 | 立即停止相关测试并 kill 后台作业；本轮证据作废或仅保留修改前已冻结证据；通知 lead-2 重新冻结；不得混用修改前后结果 |
| 独立探针与 coder 测试冲突 | 以独立探针可复核原始输出为准，记 P0/P1 缺陷并给最小复现；不得靠改测试/放宽标准收口 |
| 外部服务/真实 LLM 不可用 | 按 P1/未验收登记，不阻塞离线 P0；不得把 README 自报当证据；不绕过 `.env` 保护 |

**evaluator 权限边界：** 只写 `docs/reviews/**`；探针临时目录跑完清理；不修改 `app/**`、`tests/**`、`config/**`、`pyproject.toml`、README/MODULE/PROJECT_PLAN/ADR/HTML；不替 coder 补 marker/代码，不替 Lead 打 tag，不替用户决定外部环境切换。报告只给“候选结论 + 证据链 + 剩余风险”，最终签收以用户/lead-2 确认为准。

**无虚假完成：** 报告内每个 `通过` 必须有本轮原始命令输出/独立探针结果；计划、历史报告、coder/Lead 自报、README 只能作线索；无证据即未验收。

---

## 10. 验收后的文档与流程对账

验收结论定稿后（或获用户/Lead 扩展写域授权后），按 M1 §10 同口径做一次对账，先出“文件/位置/旧说法/新事实/证据来源”差异清单，经确认后再改：

1. **README**：更新当前状态（M0/M1 已签收、M2 验收结论、M3+ 计划）、测试数与覆盖率（以独立实测为准）、M2 已落地与未验收项、3 角色包与装配器、`core/persona` 配置项/config-sync、`/api/interviews` REST+SSE+CLI 命令、M2/M3 边界。
2. **整体流程**：按实际代码校正场景二流程图（选角→锁角快照→wait answer→本轮分析/计划/校验/回复/状态/评分→记忆→终评报告→HR 三态→decision_feedback）与验收流程（环境门→干净基线→契约→独立探针→硬门槛→报告签收）；与 12 节点/2 interrupt 一致。
3. **配置与存储**：core/persona 走 config-sync；seed/prompts 仍单独版本追踪但进入 step_runs/报告追溯；Redis `REDIS_URL` 优先；`interviews`/`interview_messages`/`interview_reports`/`decision_feedback` 字段与快照口径；旧库迁移说明。
4. **其它文档**：同步 MODULE_DESIGN、PROJECT_PLAN、ADR-001、config-cache/langgraph HTML 的节点名/表结构/测试数/覆盖率/接口/Redis 表述；待生成文档（ARCHITECTURE/PROMPT_DESIGN/CHALLENGES/EVAL_REPORT/DEMO_SCRIPT）继续标“待生成·未验收”。
5. **写域提醒**：evaluator 当前仅授权写 `docs/reviews/**`；验收后更新 README 及主文档需用户/Lead 明确扩展写域或另行派单。

---

## 11. 待 lead-2 确认的口径（D-M2-01..05）

| 编号 | 事项 | 建议默认 | 需谁确认 |
| --- | --- | --- | --- |
| D-M2-01 | M2 API/SSE 的具体子路径与事件命名在 M0/M1 未冻结 | 以候选 README/接口契约为准，验收按候选声明逐端点测试；至少覆盖 `/api/interviews` 下创建/状态/回答/SSE/HR/报告；若候选文档未声明或实现与声明不一致，记 P0/P1，不接受事后口述口径 | lead-2/用户 |
| D-M2-02 | `m2_contract` marker 由谁补、漏标怎么处理 | 由 coder/Lead 在打 tag 前为全部 M2 测试补 marker；evaluator 不碰测试；漏标按基线未就绪停止（P0），并另按文件单独跑作为补充证据 | lead-2/用户 |
| D-M2-03 | M2 新增生产代码的覆盖率范围与门槛 | 所有新增生产包纳入 coverage source，沿用聚合行 ≥80%/分支 ≥70%（分目录/关键文件披露）；不得藏分母；`app/services/knowledge.py` 低覆盖记 P1 | lead-2/用户 |
| D-M2-04 | 真实 LLM、真实 Redis/MinIO/Milvus、前端、飞书、`make eval` 是否 P0 | 离线/Mock/降级为 P0；真实外部服务与质量、前端（M3）、飞书（M4）、`make eval`（M4）记账为 P1/未验收，不阻塞 M2；不读/不绕过 `.env`；若候选 README 明确声明其中某项为已交付则按声明验收 | lead-2/用户 |
| D-M2-05 | 人设 hash 从 M0 16 位占位升级到完整 64 位 sha256 与 M0 旧断言冲突处理 | 允许该语义演进（M2 实现目标）；12 节点/2 interrupt/白名单/防污染等不变量不得变更；coder 必须显式提交旧断言 diff 并经 Lead 批准，evaluator 按冻结契约不变量与真实 hash 验收；不得静默删除旧测试 | lead-2/用户 |

**执行前需完成的动作：** ① lead-2 确认 D-M2-01..05；② coder/Lead 完成 §2 前置、补 marker、提交并打 `m2-candidate` tag；③ evaluator 获准后按 §7 执行，G-1 不通过立即停。

---

## 12. 未验收声明

截至本文档落盘：

- M2 代码（coder 正在 task-9 实施中；当前 HEAD=`dc7c445` 为 M1 签收提交，**M2 候选未提交、未打 tag**）**未验收**；本文档只是方案，不构成任何通过声明。
- 当前尚无 `config/personas/` 3 角色包、`config/interview_core.md`、M2 面试 Prompt、interview Skill、`m2_contract` marker 与 M2 测试基线；G-1、覆盖率、变异、独立探针均**未运行**。
- 真实 LLM 输出质量/成本、真实 Redis/MinIO/Milvus 连通、前端（M3）、飞书（M4）、`make eval`（M4）**未验收**；M2 Mock 证据不得冒充实模型或生产质量。
- 本文档不修改代码、测试、配置、README 或其它主文档；evaluator 仅做只读核对并落盘本方案，未运行测试/探针。

---

*结论：M2 按“环境门 → 干净候选基线 → 人设 E/防污染 → 配置 bundle 三级缓存 → 6+ 轮 Mock 闭环与恢复幂等 → API/SSE/CLI → 硬门槛 → 报告签收”执行；P0 零容忍、P1 登记、P2 记录；12 节点/2 interrupt 与判断类节点不读人设是冻结红线；evaluator 只写 `docs/reviews/**`，不替任何角色改代码、测试或放宽标准。*
