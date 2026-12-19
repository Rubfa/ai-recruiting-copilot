# M1 验收与测试边界方案（m1-acceptance-eval-plan-001）

- 文档版本：v1.0（正式方案 · 待用户/Lead 批准后执行）
- 起草人：evaluator（独立评审）
- 日期：2026-12-20
- 状态：**未执行**。环境门通过、`m1-candidate` tag 打好后，由用户/Lead 明确批准开跑；在此之前不运行测试、不写验收报告。
- 依据：用户与 Lead 2026-12-19/12-20 讨论口径；[m0-acceptance-eval-plan-001.md](m0-acceptance-eval-plan-001.md)；[m0-lead-decisions-001.md](m0-lead-decisions-001.md)；[m0-review-002-recheck.md](m0-review-002-recheck.md)；[m0-review-003-env-blocked.md](m0-review-003-env-blocked.md)；[README.md](../../README.md)。

[PUA-DIAGNOSIS] 验收的最大风险是“环境不成立、基线不固定、范围越界时先跑出一堆记录”；证据是 [m0-review-003-env-blocked.md](m0-review-003-env-blocked.md) 记录的 uv CPython 3.12.11 文件库建表失败与当前工作树状态；下一步是先把 G-1 环境门、干净基线、`m1_contract` 缺口和 M1/M2 边界写死；验收信号是“无干净基线不开跑、环境门失败即停、门禁结果可逐条复核”。

---

## 1. 结论摘要

| 项目 | 口径 |
| --- | --- |
| 验收对象 | M1 候选实现（最终以 `m1-candidate` tag 指向的 commit 为准） |
| M0 处理 | M0-A 已签收，按“冻结基线 + 累积回归”处理，不重开验收、不重评 M0 旧报告 |
| M0 正式签收锚点 | `b504bd9`；`f34bcdf` 仅是 `m0-review-002-recheck` 对象，不作为正式签收提交 |
| 当前执行前置 | **未满足**：工作树不干净、环境文件库写入失败、`test_redis_cache.py` 缺 `m1_contract` marker，详见 §2 |
| 判定规则 | P0 零容忍（任一失败/阻塞即不得签收）；P1 登记后可带风险签收；P2 只记录 |
| evaluator 写域 | 仅 `docs/reviews/**`；探针脚本放 `data/_eval/` 或临时目录，跑完清理；不修改代码、测试、配置、业务文档 |
| 正式验收报告 | `docs/reviews/m1-review-001.md`（开跑并完成独立复核后才写） |

**开跑总顺序（不可颠倒）：**

1. coder/Lead 修复环境；
2. coder/Lead 给 `test_redis_cache.py` 补 `m1_contract` marker（evaluator 不碰测试）；
3. coder/Lead 处理工作树全部未提交/未跟踪文件，确保 `git status --porcelain` 为空；
4. coder/Lead 打 `m1-candidate` tag 并通知基线 commit；
5. evaluator 执行 G-1 环境门；
6. G-1 通过后，用户/Lead 批准开跑，evaluator 按本方案执行并落盘报告。

**顺序反了怎么办：** 任何在 tag 之前的测试、覆盖率、变异或探针结果都不作为验收证据；基线一动，之前证据全部作废，重新开始。

---

## 2. 执行前置状态与开跑条件（G-1 之前）

以下为 Lead 2026-12-20 转告的当前实测事实，evaluator 在开跑时须独立复核并写进报告；复核不一致则停，不做“按上次说的算”。

| 前置项 | 当前事实（Lead 转告） | 开跑要求 | 责任方 |
| --- | --- | --- | --- |
| 当前 HEAD | `03190b1` | 最终以 `m1-candidate` tag 为准 | coder/Lead |
| 未提交改动 | [app/engine/graph.py](../../app/engine/graph.py) 325+/218-（主要是节点中文注释） | 提交或 stash，使工作树干净 | coder/Lead |
| 未跟踪文件 | [docs/reviews/m0-review-003-env-blocked.md](m0-review-003-env-blocked.md)、[docs/scene1-graph-flow.png](../../docs/scene1-graph-flow.png) | 由 Lead/coder 决定提交或清理；不得由 evaluator 顺手处理 | Lead/coder |
| 解释器 | `.venv` 为 uv CPython 3.12.11 / SQLite 3.50.4 | 必须用**跑 pytest 的同一个** `.venv\Scripts\python.exe` 过 G-1 | coder/Lead 修，evaluator 验 |
| SQLite 文件库 | TEMP 与 `data/` 建库均为 0 字节、建不出表 | G-1 全通过才允许继续 | coder/Lead |
| `test_redis_cache.py` marker | 6 条 `unit` + 3 条 `integration`，无 `m1_contract`（evaluator 已核对文件） | 在 tag **之前**由 coder/Lead 补 `m1_contract`；evaluator 不编辑测试文件 | coder/Lead |
| 金标规模 | 3 JD × 36 份简历（12 份/JD） | 口径统一，不再写“3 JD×12” | 验收报告与文档 |

**G-1 环境门判据（写死）：**

1. 必须使用 `.venv\Scripts\python.exe`（与 pytest 同一解释器）。
2. 在 `data/` 下用该解释器执行完整 `BUSINESS_SCHEMA` 建表（18 张表，含 `config_items` 部分唯一索引与 `config_snapshots` 触发器）。
3. 关闭连接后重新打开同一文件，能查到全部 18 张表。
4. 库文件字节数 > 0。
5. 记录：机器/OS、解释器版本、SQLite 版本（`sqlite3.sqlite_version`）、建表前后文件大小、18 表清单。
6. 不通过：立即停，不跑 pytest、不跑 demo、不写“通过”；报告状态写 **未验收（环境阻塞）**，并附 G-1 原始输出。
7. 不得通过改项目 Python 版本锁定绕过环境问题；`>=3.12,<3.13` 是冻结口径。

**待拍板 D-M1-01（唯一新增环境决策）：** 如果本机按建议修复（重装 uv Python、检查安全软件拦截）仍无法通过 G-1，是否允许换到一台能通过 G-1 的环境验收？默认建议：**不允许静默切换**，必须用户/Lead 书面同意并在报告中记录环境差异；否则保持“未验收（环境阻塞）”。

---

## 3. M1 范围与边界

### 3.1 纳入 M1 验收的内容

以 [README.md](../../README.md) 当前声明的 M1 交付为准，逐项核对是否存在、是否可运行、证据是否独立：

| 模块 | M1 验收范围 |
| --- | --- |
| 解析与输入 | PDF/DOCX/MD/TXT 解析；扫描件/加密/损坏文件显式错误；注入检测与 PII 脱敏 |
| 对象存储 | MinIO 适配器 + 本地对象目录回退；回退显式记录，不伪装成 MinIO |
| LLM Provider | OpenAI 兼容真实 Provider（httpx、超时/重试、JSON 修复 ≤2、schema 校验、fail-closed、Mock 显式标识）；无 Key 的 real 模式不得静默回退 Mock |
| Prompt | Prompt loader、front-matter 解析、版本/哈希可追溯；Prompt 渲染边界 |
| 证据回验 | 评分视图脱敏与证据回验 canonical 文本/偏移一致；伪造或越界 quote 被真实拦截 |
| RAG Spike | Milvus REST 优先 + 失败显式回退本地种子题库；面试鸭默认关闭且不抓取；种子题来源/版本/状态可追溯 |
| API | FastAPI 路由：`health`、`jobs`、`resumes`、`screenings`、`decisions`、`question-sets`；统一错误信封 `{ok,data,error{code,message,retryable},evidence_refs,meta,trace_id}` 与 `trace_id` |
| CLI / Demo | `python -m app.cli screen`（1 JD × 3 简历）；`seed_demo`；`demo --use-golden-sample` 的 human/JSON 输出与显式 Mock 标记 |
| 配置 | 4 份 YAML（settings、match_11d、questions、interview）走 `config-sync`/`config_items`/`ConfigSnapshot`；本方案 §4 的口径 |
| 容器/部署静态检查 | [docker-compose.yml](../../docker-compose.yml) 语法与镜像版本漂移检查（运行容器属外部环境项，见 §3.2） |
| 回归 | M0 已签收契约在新基线上累积回归：`pytest -m m0_contract` 全量通过，M0 关键行为不回退 |

### 3.2 不纳入 M1 验收（写入“未验收/超出范围”，不算 M1 失败）

| 项 | 处理 |
| --- | --- |
| 场景二运行时：`interview.yaml` 的动作/追问/轮次/记忆/人设白名单/终场选项执行 | **属 M2**；M1 只验 loader、schema、配置可加载与配置暴露，不验运行时行为 |
| 前端 Web 工作台、SSE 页面展示 | M3（除非 README 明确列为 M1 且已实现，仍以文档为准另议） |
| `make eval` / `scripts/run_eval.py` | 未落地则标“未验收”，不把已存在脚本冒名顶替 |
| 飞书 Bot 接入 | M4/后续；未实现即“未验收” |
| 真实 LLM 输出质量、真实 Milvus 召回质量 | 评测/后续；不把 Mock 结果冒充实模型质量 |
| 真实外部服务可用性（真实 Redis 连通、MinIO、Milvus、外部 LLM API） | 离线/本地回退为 P0；真实连通为 P1（容器在跑就验；不在或不可用标“未验收”，不能拿 README“本地实测”当独立证据） |
| 把 seed_questions / prompts 纳入 config_items/ConfigSnapshot | 不在 M1/M0 架构内；不要求改架构（见 §4） |
| 修改代码把 `cache.l2.enabled` 接线 | 不做；留 M2/M4 再议（见 §4） |

**范围口径：** 凡是 M1 声明已实现的能力，必须有本机可复现证据；凡是 M2 的事，M1 报告只能写“超出 M1 范围/未验收”，既不能算通过，也不能记成 M1 缺陷来阻塞签收。

---

## 4. 配置、存储与文档口径（M1 专项）

### 4.1 配置链路

- 纳入 `config-sync`/`config_items`/`ConfigSnapshot` 的只有 4 份 YAML：`config/settings.yaml`、`config/rubrics/match_11d.yaml`、`config/questions.yaml`、`config/interview.yaml`（对应 `app/core/config.py:32-35`、`app/core/config_store.py:33-36` 的现有实现）。
- `config/seed_questions.yaml` 与 `prompts/*.jinja2` **不进入** `config_items`/`ConfigSnapshot`；不要求改 M0 冻结的 `SEED_ITEMS`/`BUNDLE_SPECS`。
- 验收替代检查：
  1. `prompt_version` / `prompt_hash` 是否真正写入 `step_runs` 与报告（[app/core/db.py](../../app/core/db.py) 已有列；Skill 结果带 `prompt_version`）；未写入记 P1/P0（按影响定级）缺陷；
  2. 种子题库 version/status/source 是否可追溯，只有 `published` 可检索；
  3. README 中“配置变更唯一入口 config-sync”与事实不符（仅覆盖 4 份 YAML），**记为 P0 文档缺陷**，由 coder/Lead 修正文档，evaluator 不顺手改业务文档。
- 所有 YAML 中 `status: proposed` / Q1–Q5 未最终拍板：M1 只验 **v0.1 默认值**能运行、一致、可配置；不得在报告中写成“Q1–Q5 已定稿”。

### 4.2 L2 Redis 口径（以代码为准）

- 代码行为：`REDIS_URL` 决定 L2 是否启用；未配置时显式 `NullCache` 且记录 `l2=disabled`；不修改代码去接线 `cache.l2.enabled`。
- 文档处理：统一 [README.md](../../README.md) 措辞为“配置了 `REDIS_URL` 才启用 L2；未配置显式关闭”；明确 `REDIS_URL` 优先于 [config/settings.yaml](../../config/settings.yaml) 中 `cache.l2.enabled`（当前双真源需在文档写清，代码接线留 M2/M4）。
- 验收三态：
  1. 无 `REDIS_URL` → 显式 `NullCache`，全流程可跑；
  2. 有 `REDIS_URL` 且可达 → 命中/回填/失效按测试覆盖（真实 Redis 连通性若容器不可用，标 P1 未验收）；
  3. 有 `REDIS_URL` 但不可达 → 显式降级/熔断，不得伪装成功。
- `tests/test_redis_cache.py` 的 9 条用例必须在 M1 验到：`m1_contract` 补齐后随 marker 运行，且验收清单**额外单独跑该文件**；两处都要记录结果。

### 4.3 覆盖率口径

- 当前 [pyproject.toml](../../pyproject.toml) 的 coverage `source` 只含 `app/core`、`app/domain`、`app/services`、`app/engine`，**不含 `app/api`（约 941 行）与 `app/providers`**；这会造成 M1 新代码不受 80/70 约束的统计假通过。
- 处置：将 `app/api`、`app/providers` 纳入 coverage `source`（修改 `pyproject.toml`，需用户/Lead 批准，由 coder/Lead 改；evaluator 不修改配置）。
- 门槛沿用冻结口径：纳入后的核心范围行覆盖率 ≥ 80%、分支覆盖率 ≥ 70%；整体只作报告项（除非用户另有拍板）。排除项必须在报告中逐条列出并说明理由（含 `# pragma: no cover` 位置）。

### 4.4 文档漂移

- 验收时核对并记录在报告中的已知漂移：README 的 `SqliteSaver` 旧称、M1 计划行、覆盖率数字、测试数字、配置唯一入口表述、Redis 默认路线、Milvus 版本（`MODULE_DESIGN.md` 2.4.x vs compose v2.6.7）、`manifest.json`/YAML 残留（只列当前影响验收判断的项）。
- **验收完成后**按用户要求进行文档对账收口（见 §10）；本阶段 evaluator 不修改 README/MODULE/PROJECT_PLAN/ADR/HTML。

---

## 5. 验收门禁与 P0/P1 清单

> 所有结论只用五词：`通过` / `未通过` / `变更请求` / `非阻塞发现` / `未验收`。证据矩阵每行必须有：规则来源、对应文件/产物/代码位置、验证方式、实际观察结果、结论。未运行 = `未验收`。

### G-1 环境门（P0，阻塞前置）

- 严格按 §2 判据执行；失败即停，状态写“未验收（环境阻塞）”；不得继续后面任何测试并声称部分通过。
- 记录机器/解释器/SQLite 版本/库文件字节数/18 表清单/原始输出。

### G0 基线、仓库卫生与交付边界（P0）

- 记录 `git log -1`、`git rev-parse HEAD`、`m1-candidate` tag 指向；报告中记录的 commit 必须等于 tag。
- `git status --porcelain` 为空（含无未跟踪文件；忽略目录不计入，但工作树脏项必须为空）。
- `uv sync --frozen` 成功；`.venv` Python 版本符合 `>=3.12,<3.13`。
- 仓库卫生：无真实密钥、无硬编码本机绝对路径、无 `.tmp_learn`/`data/_eval`/pytest 临时目录等交付物残留；测试中的假密钥限定在测试文件内并核对上下文。
- 未跟踪/未提交文件清零；evaluator 产生的临时物跑完清理，并复核 `git status`。

### G1 配置、Schema 与契约（P0）

- 18 张业务表 DDL、部分唯一索引 `ux_config_items_current`、`config_snapshots` 追加只读触发器按 M0 冻结契约成立。
- 4 份 YAML 的 schema、权重合计 100、阈值/加分/追问/补题/轮次约束、`repair_attempts` 从配置读取（默认 1，不得硬编码为 2）。
- `config-sync`：合法变更版本递增且唯一 current；重复执行幂等；非法配置（如权重 99/101、缺字段、危险 YAML tag）拒绝且不写库、不切 current；先写库后失效；`--db` 临时库独立验证；记录 l2 状态。
- 运行冻结 `ConfigSnapshot` 可回放；业务真源/密钥/PII 不进配置缓存白名单。
- seed/prompts 链路按 §4.1 验收（版本/哈希写入与可追溯；未写入即记缺陷）。
- Prompt 模板：front-matter、版本/哈希、StrictUndefined、未可信输入边界；不得在模板/日志泄漏密钥或系统提示。

### G2 解析、脱敏、注入与 Provider（P0）

- 解析：PDF/DOCX/MD/TXT 正常路径；0 字节、损坏、加密、扫描件/需 OCR、含乱码或超长文件有明确错误/状态，不吞异常、不伪造成功。
- Windows 兼容：含空格/中文路径、GBK/UTF-8 输入、CRLF 与 LF 下证据偏移/切片正确。
- 注入与 PII：注入样本被标记且不加分；评分视图脱敏（姓名/电话/照片/性别/年龄不进评分视野），证据回验使用 canonical 文本与偏移，不得因脱敏视图导致回验错位或绕过。
- 真实 LLM Provider：无 Key/real 模式显式失败，不静默回退 Mock；Mock 模式输出显式标记；JSON 修复 ≤2；schema 违规、超时、HTTP 错误路径、重试上限；日志与错误中不泄漏 API Key。
- 证据造假负例（R-08 类）：空 quote、只存在于脱敏改写的文本、改一个字符、越界 span、空白差异应分别按契约返回未命中/降级；修复次数 ≤1，不得实际调用 2 次。

### G3 M0 冻结契约累积回归（P0）

- `pytest -m m0_contract` 全量通过（M0 基线 35 条 P0 的累积回归集；evaluator 独立复跑，不采信 coder/Lead 自报）。
- Scene1：16 节点（12 主 + 4 辅助）命名/边/条件边与冻结契约一致；hard_filter 三路；hr_gate 4 选项、待定循环 interrupt、驳回新 thread `screen:{application_id}:v{run_version}` + `parent_run_id`、旧 thread 只读；`blue_team_reflect` 自环 ≤1；证据修复 ≤1；`question_supplement` ≤2 轮。
- Scene2：12 节点、`should_end` 为条件边非节点、两处 interrupt、人设判断隔离与同答案 3 角色动作/评分一致（这些 M0 契约继续回归）。
- 评分/学历/阈值/蓝军门槛/岗位维度配额等口径与配置一致；不得出现文档与代码各说一套。

### G4 RAG、种子题库与外部依赖降级（P0 离线路径）

- Milvus REST 路径（若实现且有可达环境则验）与失败显式回退本地种子题库；不得伪装 Milvus 成功；回退记录明确。
- 种子题库校验：`status=published` 才可检索；非法/缺失记录拒绝；版本/来源可追溯；`seed_demo` 可生成演示数据；空库降级符合设计。
- 面试鸭默认关闭；不发起外部抓取；标题/标签/难度/链接字段与配置契约一致。
- 无网络（无效代理/断网）下 Mock/本地回退路径可完成约定演示；真实外部服务不可用按 P1/未验收记录，不作为 P0 失败（除非代码宣称不依赖外部却实际必需）。

### G5 API、CLI 与端到端（P0）

- FastAPI 路由可用性、统一响应/错误信封、`trace_id`、4xx/5xx 路径、无效输入拒绝；不返回堆栈/密钥/PII。
- `python -m app.cli screen` 按声明规模（1 JD × 3 简历）可运行或若 M1 范围不同则以 README 为准；`--use-golden-sample`、human/JSON 输出与 Mock 标记；GBK 控制台兼容。
- Docker Compose 静态校验（YAML 合法、服务/卷/端口/环境变量与文档一致、镜像版本漂移登记）；容器实际启动运行属外部环境项，按 P1/未验收记录。
- 端到端演示不依赖残留旧数据库/缓存；全新临时目录可复现；重复运行不污染业务真源；outbox 幂等。

### G6 测试质量与硬门槛（P0）

独立执行的命令与判定（详细命令见 §7）：

| 检查 | 门槛/口径 |
| --- | --- |
| 全量 pytest 双跑 | 两次均 0 failed、0 error、0 collection error；记录实际 passed 数与耗时 |
| `-m m0_contract` | 0 failed/0 error；P0 回归无 skip |
| `-m m1_contract` | 0 failed/0 error；P0 无 skip；**并单独运行 `tests/test_redis_cache.py`**（防 marker 漏测） |
| 分 marker 计时 | unit ≤ 120s；integration 与 e2e 分开计时（M0 冻结口径） |
| 覆盖率（独立工具/口径） | 纳入 app/api、app/providers 后，约定核心范围行 ≥80%、分支 ≥70%；报告中说明工具、版本、命令、排除清单；不得引用自报数字代替 |
| 变异测试 | 在执行前冻结变异清单（只针对关键逻辑，不临时扩分母）；在临时副本执行；已执行 P0 变异体 100% 被杀，总杀伤率 ≥70%；若等价变异需逐条论证，不接受口头豁免 |
| 测试资产评分 | 按 M0 §5.1 评分表（需求可追溯15/边界极限20/断言强度15/隔离确定性15/错误路径10/工程E2E10/可读5/数据安全5/变异5）独立打分 ≥80；一票否决项（假测试、依赖网络/绝对路径、吞异常等）出现即不通过 |
| 测试独立性 | 探针与 coder 测试不一致时，以独立探针实测为准；不得用 coder 测试结果替代独立验证；不得修改测试来“通过” |

### 边界、极限与对抗用例矩阵（必测，不限于此）

| 类别 | 用例要点 |
| --- | --- |
| 配置 | 权重 99/100/101；阈值 0/10/越界/边界 74.9/75、59.9/60、44.9/45；学历本科/硕士/博士/缺失；`repair_attempts` 0/1/2（配置拒绝非法值）；未知字段/缺字段；非法 YAML/schema；重复 sync；快照不可变；seed/prompts 版本/哈希追溯；Redis 三态；`REDIS_URL` 空/空白/非法 |
| 输入与解析 | 0 字节、超大文件、损坏 PDF/DOCX、扫描件、加密件、纯图片、仅空白、Markdown/纯文本、CRLF/LF、CJK/GBK、含空格/中文路径、重复 sha256 幂等 |
| 安全与隐私 | 姓名/电话/照片/性别/年龄不进评分；注入样本被标记且不加分；Prompt 注入（字段内指令、伪造工具调用、越权系统提示）；密钥脱敏；日志不回显 PII/密钥 |
| 证据与评分 | 空 quote、纯空白、改一字符、跨段拼接、越界 span、半开区间端点、规范化空白、CJK 子串；核心维 `insufficient_evidence` → total=null；可选成果维 0 分；修复 ≤1；蓝军均分差 1.5/维度差 2 边界；学历加分上限 100；同分排序确定性 |
| 题单与 HR | 题量 9/10/11；must-have 覆盖 100% vs 99%；难度分档缺口；补题 ≤2 轮与第 2 轮仍不过 `unqualified`；HR 通过/待定循环/驳回新 thread/淘汰；非法/空理由/非法 decision 拒绝后可再次正确 resume；旧 thread 只读；幂等写与 outbox |
| Provider | 无 Key、401/429/500、超时、连接失败、重试耗尽、JSON 非法/缺字段/多余字段、修复 1 次成功/2 次失败、Mock 显式标识、真实模式不静默回退 |
| RAG/存储 | 种子空库、非法种子、仅 published 可检索；Milvus 不可达/超时/畸形响应 → 显式回退；MinIO 不可用 → 本地回退；面试鸭关闭；无网络路径；对象 sha256/幂等 |
| API/CLI | 路由状态码、错误信封字段完整性、trace_id 透传、非法参数、超大请求、GBK 控制台、JSON/human 输出、全新目录冷启动 |
| 回归 | M0 16 节点/12 节点契约、跨进程 kill→resume、thread 隔离、HR 版本化、配置快照回放 |

---

## 6. 四层验收方法与独立探针

1. **静态/契约核对（读代码）**：节点、边、条件边、interrupt、配置加载链、状态字段、表结构、路由、错误信封，逐条对照 README/ADR/MODULE/裁决；不只看测试名与 marker。
2. **配置驱动探针（独立写脚本）**：在 `data/_eval/` 或临时目录编写独立探针，不 import coder 测试的断言逻辑；通过临时副本/临时 DB 修改配置值验证行为确实随配置变化（如权重、阈值、`repair_attempts`、追问/补题上限、Redis `REDIS_URL`）；不修改仓库跟踪文件；跑完清理并复核 `git status`。
3. **功能验收探针**：独立于 coder 测试驱动完整链路：黄金样本（3 JD × 36 份中的代表性样本，含强/中/弱/硬门槛/缺学历/经历存疑/注入/PII）+ 1 JD × 3 简历 CLI + API 调用；核对真实输出、证据 span 子串、分数计算、HR 流、旧 thread 只读、跨进程 kill→resume、输出标记；不以 Mock 输出冒充真实模型质量。
4. **门禁与外部环境分层**：离线确定性路径为 P0；真实 Redis/MinIO/Milvus/LLM 连通性为 P1：容器/服务正在运行则实测并记录版本与结果；不可用则标“未验收”，不得把 README 的“本地实测”当独立验收证据。

**汇总规则：** 每条验收项一行证据矩阵；同一项既有自动检查又有独立探针时，以独立探针为准并在行内写清差异；任何“未运行/无法运行”必须写 `未验收`，不得写成通过或省略。

---

## 7. 执行命令清单（G-1 通过、tag 就绪、用户/Lead 批准后按序执行）

以下命令由 evaluator 在验收时执行并把原始输出（命令、exit code、关键 stdout/stderr、耗时）写入 `m1-review-001.md`；`<...>` 为本次验收的自有临时路径/参数，不写死本机绝对路径。

1. 基线记录：
   - `git log -1 --oneline`
   - `git rev-parse HEAD` 与 `git rev-parse m1-candidate^{commit}` 比对
   - `git status --porcelain`（必须为空）
2. G-1 环境门：用 `.venv\Scripts\python.exe` 在 `data/` 下建完整 18 表文件库 → 重开查询 → 记录文件大小/版本。失败即停。
3. 依赖一致性：`uv sync --frozen`。
4. 测试：
   - `.venv\Scripts\python.exe -m pytest -o addopts="" -q`（第 1 次）
   - 同上第 2 次（独立进程，计时）
   - `... -m m0_contract -o addopts="" -q`
   - `... -m m1_contract -o addopts="" -q`
   - `.venv\Scripts\python.exe -m pytest tests/test_redis_cache.py -o addopts="" -q`（单独跑，防 marker 缺口）
   - `... -m unit ...`、`... -m integration ...`、`... -m e2e ...`（分别计时）
5. 静态与脚本：`scripts/validate_golden.py --strict`；`scripts/check_docs_consistency.py`；`python -m app.main --help`；`python -m app.cli demo --use-golden-sample`（human + `--json`）及约定待定/淘汰分支；`python -m app.cli screen`（按 README 声明参数，1 JD × 3 简历）。
6. `config_sync.py --db <临时库>`：合法 / 重复幂等 / 非法权重 99（验证库不变）/（如适用）危险 YAML；记录退出码与库内版本。
7. 独立探针：按 §6 的配置驱动、证据/评分边界、HR 版本化/待定/非法恢复、Provider fail-closed、RAG 回退、API/CLI 等探针，在 `data/_eval/` 生成单独日志。
8. 覆盖率：用已纳入 `app/api`、`app/providers` 的口径独立跑一次并保存报告（若 pyproject 未获批更新，则如实记录“当前口径缺口未关闭”，不得虚报达标）。
9. 变异测试：`git archive` 解出临时副本，按开跑前冻结的变异清单执行（临时副本内、绝不改主仓库）；记录每个 mutant 的等价/被杀/存活与对应测试。
10. 卫生：扫描密钥/绝对路径/临时目录；`git status --porcelain` 复核；清理 `data/_eval`、`.coverage`、pytest 临时目录；保留 Lead 的既有文件不动（除 Lead 已处理）。
11. 落盘 `docs/reviews/m1-review-001.md` 并向 Lead 汇报；未获授权不修改 README 等其它文档。

**外部环境项（P1，按实际情况）：** 检查容器/服务是否已在运行；在运行则记录版本并验证真实 Redis/MinIO/Milvus/LLM 连通路径；不在或不可用则标 `未验收`，不阻塞离线 P0，也不得写成通过。

---

## 8. 判定、签收与停止规则

| 情形 | 处理 |
| --- | --- |
| G-1 不通过 | 停；状态 **未验收（环境阻塞）**；不跑后续测试；报告只记录环境事实与阻断证据 |
| 基线不干净/tag 与 HEAD 不一致 | 停；状态 **未验收（基线不成立）**；通知 Lead 重新整理并打 tag，之前证据作废 |
| 任一 P0 未通过/未验收（范围内） | Overall **不通过**，不得签收；给最小复现、影响、修复建议、复验断言 |
| 仅 P1 未关闭（已登记、有缓解、无 P0） | 可给 **有条件通过**（或“候选通过”），逐条列风险、责任方、复验条件；最终签收由用户/Lead 确认 |
| 仅 P2 | 记录，不阻塞 |
| 范围内无法运行（环境/外部依赖） | 该项 `未验收`，不得用“应当能跑/本地实测”替代；是否阻塞按 p0/p1 归属判定 |
| 独立探针与 coder 测试冲突 | 以独立探针实测为准，记 P0/P1 缺陷并给最小复现；不得靠改测试或放宽标准收口 |

**evaluator 权限边界：** 只写 `docs/reviews/**`；探针放 `data/_eval/` 或临时目录并清理；不修改 `app/**`、`tests/**`、`config/**`、`pyproject.toml`、README/MODULE/PROJECT_PLAN/ADR/HTML；不替 coder 补 marker、不替 Lead 打 tag、不替用户决定外部环境切换。报告只给“候选结论 + 证据链 + 剩余风险”，最终签收以用户/Lead 确认为准。

**无虚假完成：** 报告里所有 `通过` 必须有本轮实际命令输出或独立探针结果；历史报告、coder/Lead 自报、README 描述只能作为“待核对线索”，不能直接当本轮证据。

---

## 9. 执行前必须关闭的外围事项

| 事项 | 责任方 | 关闭标准 |
| --- | --- | --- |
| 修环境，过 G-1 | coder/Lead（用户授权） | 同一 `.venv\Scripts\python.exe` 建 18 表、重开可见、文件 > 0；原始输出留存 |
| 给 `test_redis_cache.py` 补 `m1_contract` | coder/Lead | 9 条测试具备 marker 且通过；tag 前提交；evaluator 不碰测试 |
| 清理工作树与未跟踪文件 | Lead/coder | 提交或处理 `m0-review-003-env-blocked.md`、`docs/scene1-graph-flow.png` 及 `graph.py` 改动；`git status --porcelain` 为空 |
| 打 `m1-candidate` tag 并通知 | Lead | 报告记录 tag 指向 commit；之后工作树不变 |
| 覆盖率纳入 `app/api`、`app/providers` | coder/Lead（用户批准改 pyproject） | coverage 报告含两目录；门槛按 §4.3 |
| README 口径修正（配置唯一入口、SqliteSaver、Redis 默认路线、测试/覆盖率数字） | coder/Lead（用户批准改文档） | 验收报告登记为 P0 文档缺陷并关闭，或明确遗留 |
| 文档对账收口（验收完成后） | evaluator（需扩写域授权）或 Lead/coder | 见 §10 |

---

## 10. 验收后的文档与流程对账（用户 2026-12-20 指示）

验收报告定稿后（或获用户/Lead 授权后），做一次**文档对账收口**，基于本次实际 commit 与验收证据更新：

1. **README**：更新当前状态（M0 已签收 / M1 验收结论 / M2 计划）、测试数与覆盖率（以独立实测为准）、M1 已落地与未验收清单、M1/M2 边界；修正“配置变更唯一入口 config-sync”、Redis L2 默认口径、`SqliteSaver`/`AsyncSqliteSaver` 旧称、Milvus 版本、金标“3 JD × 36 份（12 份/JD）”、覆盖率 source 范围；快速开始命令标注实际已验/未验。
2. **整体流程**：按实际代码校正端到端流程（上传→解析脱敏→抽取建档→硬门槛→匹配评分/证据回验/蓝军→HR 门→题单锁版→面试→终评→飞书/看板）与验收流程（环境前置门→干净基线→契约→独立探针→硬门槛→报告签收），图与节点名和代码一致；不一致的旧 HTML/ADR 明确标“历史/已被取代”。
3. **配置与存储**：4 份 YAML 走 config-sync；seed/prompts 单独版本追踪；Redis `REDIS_URL` 优先并写清 `settings.yaml` 双真源现状；对象存储/RAG 回退边界。
4. **其它文档**：同步 [MODULE_DESIGN.md](../MODULE_DESIGN.md)、[PROJECT_PLAN.md](../PROJECT_PLAN.md)、[adr-001-langgraph.md](../adr-001-langgraph.md) 与架构/配置缓存 HTML 中的节点名、表结构、测试数、覆盖率、Redis/SqliteSaver 表述；待生成文档（ARCHITECTURE/PROMPT_DESIGN/CHALLENGES/EVAL_REPORT/DEMO_SCRIPT）继续标“待生成·未验收”。
5. **方式**：先出“文件/位置/旧说法/新事实/证据来源”差异清单，经用户/Lead 确认后再改；改后复核链接、计数、关键词扫描，不写“应该/大概/本地能跑”。
6. **写域提醒**：evaluator 当前只被授权写 `docs/reviews/**`；验收后更新 README 及主文档需用户/Lead 明确扩展写域或另行派单。

---

## 11. 待用户/Lead 拍板项

| 编号 | 事项 | 建议默认 | 需谁拍板 |
| --- | --- | --- | --- |
| D-M1-01 | 本机修不好 G-1 时是否允许换环境验收 | 不允许静默切换；必须书面同意并记录环境差异；否则“未验收（环境阻塞）” | 用户/Lead |
| D-M1-02 | `test_redis_cache.py` 补 `m1_contract` marker（改测试文件） | 由 coder/Lead 在 tag 前提交；evaluator 不碰测试；同时验收单独跑该文件 | 用户/Lead |
| D-M1-03 | coverage 纳入 `app/api`、`app/providers`（改 pyproject） | 纳入，沿用 80/70，核心+M1 范围 | 用户/Lead |
| D-M1-04 | 真实外部服务（Redis/MinIO/Milvus/LLM）是否 P0 | 离线回退 P0；真实连通 P1，服务不在则“未验收” | 用户/Lead |
| D-M1-05 | M1/M2 边界、seed/prompts 不进 ConfigSnapshot、Redis 文案以 `REDIS_URL` 优先、README 唯一入口表述列 P0 文档缺陷 | 按本方案 §3、§4 执行；不改 M0 配置架构、不接线 `cache.l2.enabled` | 用户/Lead |

**执行前需完成的动作：** ① 用户/Lead 确认 D-M1-01..05；② coder/Lead 完成 §2/§9 前置并打 tag；③ evaluator 在获准后按 §7 开跑，先执行 G-1，不通过立即停。

---

## 12. 未验收声明

截至本文档落盘：

- M1 代码（提交 `11172de` / 当前 HEAD `03190b1` 及后续 `m1-candidate`）**未验收**；本文档是方案，不构成任何通过声明。
- 本机 `.venv`（uv CPython 3.12.11 / SQLite 3.50.4）SQLite 文件库写入问题**未修复**（按 [m0-review-003-env-blocked.md](m0-review-003-env-blocked.md) 与 Lead 转告）；G-1 未运行。
- `test_redis_cache.py` 的 `m1_contract` marker **未补**；工作树**未清理**；`m1-candidate` tag **未打**；`pyproject.toml` coverage 范围**未改**；README 相关 P0 文档缺陷**未修**。
- 真实外部服务连通性、容器运行态、真实模型质量**未验收**；M2 场景二运行时**未验收**（超出 M1）。
- 本文档不修改代码、测试、配置、README 或其它主文档；evaluator 未运行任何测试/命令，未写其它评审文件。

---

*结论：M1 验收按“环境门 → 干净基线 → 范围边界 → 独立证据 → 硬门槛 → 用户/Lead 签收”执行；P0 零容忍，P1 登记，P2 记录；evaluator 只写 `docs/reviews/**`，不替任何角色改代码、改测试或放宽标准。*
