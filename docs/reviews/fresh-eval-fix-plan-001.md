# fresh-eval-001 修复 · 独立复评方案与断言清单（fresh-eval-fix-plan-001）

> 编制：evaluator-2（独立蓝军评估）
> 编制时间：2026-12-20
> 状态：**计划已提交、尚未执行**（本文件不构成任何通过结论）
> 适用对象：批次 B · task-14（fresh-eval-001 F-01~F-08 + F-P2）修复后的独立复评
> 预期修复候选：附注标签 `m3-fix-candidate-1`（干净提交，基线为 `rag-bge-candidate-2`）
> 配套报告：`docs/reviews/m3-fix-review-001.md`（本方案的执行结果与证据矩阵）
> 独立并行项：批次 A · task-16 RAG 窄复评写 `docs/reviews/rag-bge-review-002.md`，以 `rag-bge-candidate-2` 通知与任务单为准，本方案不替代该复评。

---

## 0. 角色、边界与通用规则

- evaluator-2 只写 `docs/reviews/**` 下自己的评审报告；不改业务代码、测试、配置、Prompt、`pyproject`、`README.md`、`docs/*.html`；不读 `.env`（被 Safety Net 拦截即停，不绕过、不重试）；不 push、不打 tag、不改 git history；不安装依赖、不联网。
- 临时物（隔离 DB、探针脚本、输出 JSON）一律放仓库内 `_eval_tmp/`，结束清理；复评期间若需并发/边界探针，仅以只读方式 import 现有模块或起隔离临时库，不污染签收线数据库与工作树。
- **独立复评原则**：不采信 coder-2 自测与 Lead-2 门禁结果作为通过依据；Lead-2/复测数字仅作对照。每个 `通过` 必须有 evaluator-2 本轮亲自运行的命令/探针原始输出，或亲自核对的代码锚点 + 仓库既有测试断言证据。
- 结论词表只用：`通过` / `未通过` / `变更请求` / `非阻塞发现` / `未验收`。未运行/未验证项必须写 `未验收`，不得把自测/候选结论写成最终裁决。
- 证据矩阵列固定为：**规则来源（rule source）| 对应文件/产物/代码区域 | 验证方法 | 实际观察结果 | 结论**。
- 行号说明：下文代码行号基于 2026-12-20 10:5x 的只读检查（当前工作区，批次 A task-16 进行中）；执行复评时以固定候选 tag 重新锚定 `file:line`，以符号名/行为为主、行号为辅。
- 发现分级口径：P0 = 阻断签收（数据损坏/越权/常态 500/能力冒充等）；P1 = 阻断 M3 用户验收（F-01~F-04 修复未满足验收或引入明显回归）；P2 = 非阻塞发现/改进项。分级结论必须给出根因、复现步骤、期望/实际、`file:line`。

---

## 1. 进入复评的前置门（Lead-2 交付与基线核对）

复评开始前必须核对，缺一项则对应范围记 `未验收` 并向 Lead-2 报 `变更请求`：

1. **标签与提交**：`m3-fix-candidate-1` 为附注标签；记录 tag 对象 SHA、指向 commit SHA、父提交链（含 `rag-bge-candidate-2` → `rag-bge-review-002` 通过点）；`git rev-parse HEAD`、`git cat-file -t m3-fix-candidate-1`、`git rev-parse m3-fix-candidate-1^{}` 只读核对。
2. **干净基线**：工作树 `git status --porcelain` 为空（或仅有 evaluator-2 自己创建的 `_eval_tmp/`）；不得在混合工作树上复评/签收。
3. **修复范围映射**：F-01~F-08 + F-P2（CLI 跟随 `LLM_MODE=real`、step_runs 节点 `mode` 口径统一）逐条对应的 commit/文件/新增测试清单。
4. **Lead-2 门禁输出（对照用，不替代独立复评）**：全量/分标记测试计数、并发探针、`validate_golden.py --strict`、`check_docs_consistency.py`、前端/UI 核对记录。
5. **变更卫生**：修复候选不得删减/放宽既有测试断言；必要语义更新（如 F-03/B 契约、F-07 整份重出）须单列并给出理由。

---

## 2. F-01 / F-02：并发 HR 驳回 / 通过 / 交叉 + 500 脱敏

### 2.1 根因（修前基线，已由只读代码核对）

| 层次 | 修前证据 |
| --- | --- |
| 单连接共享 | `app/core/db.py:542-552`：`BusinessStore` 持有一个 `aiosqlite.Connection`，全进程协程共用 |
| 引擎无串行 | `app/engine/service.py:237-305`：`resume` 为「读 `aget_state` → 判定 → `ainvoke`」，无按申请锁；`start` 的 check-then-invoke（`:202-207`、`:234`）同样无锁 |
| 事务嵌套 | `app/core/db.py:744`：`transition_reject` 在共享连接上 `BEGIN IMMEDIATE`；并发时另一协程复用同一连接再 `BEGIN` → `OperationalError: cannot start a transaction within a transaction` |
| 题单竞态 | `app/core/db.py:868-885`：`save_question_set` 无锁 `SELECT → INSERT`；并发通过时都读到 `None` 再插入 → `UNIQUE constraint failed: question_sets.id, question_sets.application_id, question_sets.run_version` |
| 500 回显 | `app/api/app.py:627-635`：全局 500 用 `_safe_message(exc)`（`:157-159` 返回 `类型: 消息`）作客户端 `message`；`:1126-1134` 只把 `ThreadReadOnlyError`/`RuntimeError` 映射 409 |
| 临界区外收尾 | `app/api/app.py:1107-1137`：`create_decision` 在 `resume` 返回后才调用 `record_awaiting_hr_run(result)`（`:1136`） |
| 既有范式 | `app/engine/interview_service.py:244-249`、`:841-842` 的 `_lock_for` 按 interview 串行 |

### 2.2 修复契约（复评时逐条静态核对实现）

| 编号 | 必须满足的实现约束 | 修前锚点/备注 |
| --- | --- | --- |
| C-01 | 引擎按 `(application_id, run_version)` 用 `asyncio.Lock`（或等价串行机制）串行 `resume`；锁在读取 `aget_state` **之前**获取，覆盖「重读状态 → 状态判定/幂等/409 → `ainvoke` → 驳回后新版本处理 → `record_awaiting_hr_run`」整个临界区 | `service.py:237-305`；`app.py:1107-1137` |
| C-02 | `start()` 与 `resume()` 对同一线程共用同一把锁，避免 start/resume 交错；锁表生命周期明确（可清理或有界），`close()` 不被锁阻塞 | `service.py:180-235`、`:237-305` |
| C-03 | `BusinessStore` 所有写事务统一 `asyncio.Lock`（或每请求/每事务独立连接）；`BEGIN IMMEDIATE … COMMIT/ROLLBACK` 在同一锁内完成，异常必 rollback 清事务状态；共享 `_conn` 上其他协程的 `execute/commit` 不得插入在途事务（含 `record_awaiting_hr_run`、outbox、面试写入等写路径） | `db.py:542-552`、`:744` 及所有事务方法 |
| C-04 | 固定锁序（engine 锁 → store 锁），不在 store 锁内回调 engine/长耗时 LLM；不同 application 之间不因长 LLM 调用被不必要地全局串行（store 写锁只覆盖短事务） | 防死锁与吞吐回归 |
| C-05 | `save_question_set` 捕获 `sqlite3.IntegrityError` 后回滚并重读唯一键：同 `(id, application_id, run_version)` 且同 status+hash → 幂等返回；不同内容 → `QuestionSetImmutableError` 并由 API 映射 409；禁止裸 500 | `db.py:857-902`；`graph.py:1333` |
| C-06 | `transition_reject` 保留 CAS（`active_run_version`）与 `INSERT OR IGNORE` 幂等语义；`OperationalError` 不得裸抛 500，根本修复靠串行化，另做 409/幂等兜底 | `db.py:718-852`，docstring `:733-740` |
| C-07 | API 层显式映射 `RunVersionConflictError`/`QuestionSetImmutableError` 到 409；`_handle_unexpected` 对外只返回固定 `INTERNAL_ERROR` 文案 + `trace_id`，`_safe_message(exc)` 只进服务端日志；日志保留异常类型、堆栈与 `trace_id` | `app.py:627-635`、`:1126-1134`、`:157-159` |
| C-08 | 代码注释/文档写明 `asyncio.Lock` 仅单进程事件循环有效；当前 SQLite 单实例部署口径匹配；多 worker 需 DB 事务/UNIQUE 兜底或换库，不宣称跨进程并发安全 | README/部署口径核对 |

### 2.3 断言清单（F-01 / F-02）

方法通用约定：隔离临时 DB + `MockProvider` + `httpx.AsyncClient(transport=ASGITransport(app))` 或等价 ASGI/真实 HTTP；并发用 `asyncio.gather` 配合同一时刻起跑（`asyncio.Event` 门闩）；每轮新建独立 `application_id`；LLM 调用计数通过计数包装 provider/registry.call_log 记录；每轮打印响应状态、错误码/消息、DB 行状态。

| 编号 | 断言 | 期望证据 |
| --- | --- | --- |
| A1 | **并发 REJECT×2 ≥20 轮**：同一申请 v1 `awaiting_hr`，同时发两个相同「驳回」决策 | 每轮两响应状态均 ∈ `{200, 409}`，无 500、无 `INTERNAL_ERROR`；`screening_runs`：v1=`rejected_by_hr`、v2 恰 1 行（`awaiting_hr`）、`active_run_version=2`；`hr_decisions` 该申请恰 1 行；`outbox` `rerun_requested` 恰 1 条；v2 `parent_run_id=screen:<app>:v1`；记录 20 轮全量明细与汇总 |
| A2 | **并发 APPROVE×2 ≥20 轮**：同一申请 v1 `awaiting_hr`，同时发两个「通过」 | 每轮状态 ∈ `{200, 409}`，无 500；`question_sets` 该 `(app, ver)` 恰 1 行 `status=locked` 且 hash 一致、`id=qs:<app>:v1`；**provider LLM 调用计数增量恰为 1**（不因并发翻倍）；`outbox` `final_completed` 恰 1 条；v1 `screening_runs.status=completed` |
| A3 | **交叉并发 ≥20 轮**：同一 v1 同时发 REJECT+APPROVE；另测 APPROVE+PENDING、同 `decision_id` 重放 | 恰一方生效，另一方 409 或幂等 200；无 500、无死锁、每轮在约定超时内完成（如 15s，记录最大值）；DB 自洽二选一：reject 生效→v1 `rejected_by_hr` + `hr_decisions=1(rejected)` + outbox `rerun_requested=1`；approve 生效→v1 `completed` + `question_sets` 恰 1 行 `locked`；无半新半旧（如 v1 rejected 但 v2 缺失、locked 题单却存在 reject 决策、hr_decisions>1） |
| A4 | **顺序重放边界**：顺序重复 reject、顺序重复 approve、终态后不同决策 | 第二次重复返回 409 或幂等 200，且不新增行/不新增 LLM 调用；终态后不同决策 409 明确 code；无 500 |
| A5 | **Store 层直接并发 ≥20 轮**：并发调用 `BusinessStore.transition_reject`（不同 `decision_id`、同 app/version）与 `save_question_set`（同 id 并发 locked 同内容/不同内容） | 同内容幂等、不同内容抛 `QuestionSetImmutableError`；无 `OperationalError`/`IntegrityError` 逃逸；事务后连接可继续正常读写（无悬挂事务） |
| A6 | **跨申请并发与锁顺序/死锁回归**：app A reject 与 app B approve 同时发 ≥5 轮；同申请长 LLM（桩中 `await asyncio.sleep`）期间第二个请求等待完成后返回幂等/409 | 所有请求在超时内完成；无死锁；A/B 不互相写坏；记录锁顺序静态核对（engine→store） |
| A7 | **500 脱敏**：通过测试专用路由/注入异常触发 `_handle_unexpected`（或验证 handler 行为） | 响应 `status=500`、`code=INTERNAL_ERROR`、`message` 为固定文案且不含：`OperationalError`、`IntegrityError`、`sqlite`、`UNIQUE`、`question_sets`、`screening_runs`、`hr_decisions`、`SELECT`、`INSERT`、`BEGIN IMMEDIATE`、`cannot start a transaction`、`constraint failed`；响应体含 `trace_id`；服务端日志（caplog/日志文件）含异常类型、堆栈、对应 `trace_id`（未吞日志） |
| A8 | **静态锁覆盖核对**：锁范围、锁序、事务边界 | 代码走查确认 C-01~C-08 全部落实；若任一缺失 → `变更请求`（即使并发探针未复现） |

**窗口未命中处理**：若某轮并发未撞上竞态窗口，不能仅凭「未复现」判通过；须结合 A5 store 层直接并发、≥20 轮重复结果、静态锁/事务核对综合判定，并在报告如实记录命中/未命中次数，不夸大证据。

---

## 3. F-03：回答 `turn_no` 可省略，但重放必须幂等

### 3.1 口径（以 Lead-2 m00461 为准）

- `turn_no` 保持**可省略**（API additive，不采纳「改必填 422」替代方案；如实现方向变更，Lead-2 需先确认，否则 `变更请求`）。
- **带 `turn_no`**：保留现有幂等重放、跳号 409 `TURN_NO_MISMATCH`、非法 422 `INVALID_TURN_NO`；重复提交同一已处理轮次 → 200 `already_processed=true`、不推进、不写重复消息、不调 LLM。
- **不带 `turn_no`**：同一回答原样重复提交（网络重试/双击）必须识别为重放 → `already_processed=true`、`turn_no` 不前进、不重复写消息、`provider.calls` 增量 0；新的不同回答正常推进一轮；同文不同轮 vs 紧邻重放的判定规则须在实现说明/README 写清。
- `/api/interviews/{id}/end` 不带 `turn_no` 的 early_end 行为保持，且重复 end 不得 500/双调 LLM/破坏终评。
- 修前锚点（只读核对）：`InterviewAnswerIn.turn_no: int | None = None`（`app/api/app.py:215-220`）；`submit_interview_answer`（`app/api/app.py:1296-1312`）；`InterviewService.submit_answer`（`app/engine/interview_service.py:915-1076`）：按 interview 锁 `:943-944`、`replay_expected` `:963-966`、仅 `if turn_no is not None:` 才进重放分支 `:967-995`、终态/中断类型/期望轮次校验 `:997-1028`、`already_processed` 计算 `:1075`；README:384 宣称 `turn_no?` 可选且重复提交幂等。

### 3.2 断言清单（F-03）

| 编号 | 断言 | 期望证据 |
| --- | --- | --- |
| B1 | **带 `turn_no` 重放**：首轮提交 `turn_no=1`；原样重发 `turn_no=1` | 首次 200 `already_processed=false`、`turn_no=1`；第二次 200 `already_processed=true`、`turn_no=1`、provider 调用 delta=0；`interview_messages` 无新增/无重复 `(interview_id, turn_no, role)` 行 |
| B2 | **不带 `turn_no` 首次** | 正常推进 1 轮，响应 `turn_no` 准确，消息/state 正常 |
| B3 | **不带 `turn_no` 紧邻重放**（核心复现 F-03）：同一 `answer` 原样连发两次 | 第二次 200 `already_processed=true`、`turn_no` 不前进、provider 调用 delta=0、`interview_messages` 无重复、快照/`next_turn_no` 无变化 |
| B4 | **不带 `turn_no` 新回答继续**：B3 重放后再发不同 `answer` | 正常推进下一轮（`turn_no` +1、`already_processed=false`），LLM 调用按一轮增量，证明未把后续不同回答误判为重放 |
| B5 | **带 `turn_no` 边界**：`0` / `-1` / `true` / 非整数；`turn_no > expected_next`；`turn_no < expected` | 非法 → 422 `INVALID_TURN_NO`（与现有契约一致）；跳号 → 409 `TURN_NO_MISMATCH`；旧轮 → 200 幂等 `already_processed=true` |
| B6 | **终态重放**：`completed`/`awaiting_hr` 下同内容重放（带/不带 `turn_no`）；不同回答 | 同内容幂等返回历史结果、不 500、不调 LLM；不同回答 409 且 code 明确 |
| B7 | **early_end 回归**：`POST /api/interviews/{id}/end` 首次与重复 | 行为符合既有契约；重复 end 不 500、不双调 LLM、不破坏终评；与 turn_no 逻辑无冲突 |
| B8 | **并发重放**：同一 interview 并发提交两个相同的不带 `turn_no` 回答 | interview 锁下列行：只推进一轮，一方正常、一方幂等（或明确 409），provider 调用增量恰 1，无 500/重复消息 |
| B9 | **契约与文档**：README/OpenAPI、`already_processed` 语义、`end` 例外规则 | 文档与实现一致；新增回归测试覆盖 B1~B8；报告记录 diff 证据 |

---

## 4. F-04：蓝军复评触发后第二次 `blue_team-review` 失败

**场景**：首轮 `blue-team-review` 成功且分差超阈值 → 触发 `match-score` 复评 → 自环第二次 `blue-team-review` 调用失败（如注入 `LLMProviderError`）。修前锚点：`app/engine/graph.py:748-896`；失败分支 `:763-788` 覆盖 `triggered=False/resolved=True`、`reflection_unresolved=False`；`flags.append(_skill_error_text(res, "blue_team_failed"))` 在 `:765` 但 `_aggregate_state(deps, state, dims, rec)` 在 `:776`（用的是旧 `state.evidence_flags`）；`_aggregate_state` 在 `:305-369`（`reflection_unresolved` 仅当 `triggered and not resolved` 时追加 `:334-337`，合并 `state.evidence_flags` `:338-340`）。首轮触发复评成功分支 `:795-843`；复评调用失败分支 `:844-868`；复评后最终分支 `:869-896`（`reflection_unresolved = bool(triggered and reeval_done)` `:888`）。

| 编号 | 断言 | 期望证据 |
| --- | --- | --- |
| C1 | 二次蓝军失败后，最终状态：`reflection.triggered == True`、`reflection.resolved == False`、`reflection_unresolved == True`、`reflection.re_evaluated == True` | 读取图快照/最终 state；不得被覆盖为 `triggered=false/resolved=true` |
| C2 | 审计 flags 不丢：`evidence_flags` 与 `match_report.flags` 同时包含 `blue_team_failed:*` 与 `reflection_unresolved`；持久化 `match_reports.report_json` 与 API 视图一致 | 读取节点返回、最终 state、DB 落库报告、API 报告视图；四处一致 |
| C3 | 首轮蓝军失败（未触发过复评）保持既有语义：记录 `blue_team_failed:*`、不触发复评、`route_after_reflection=hr_gate`、不把未触发误标为 `reflection_unresolved`（以既有测试/契约为准，若有变更需说明） | 注入首次失败对照；与既有测试一致 |
| C4 | 二次失败不触发第三次蓝军/再次复评（自环上限 1 次）；LLM 调用次数符合预期；路由 `hr_gate` | 统计 provider blue-team/match-score 调用次数 |
| C5 | 不回归：复评后蓝军成功但分差仍超阈值（`triggered=true,resolved=false,reflection_unresolved=true`）；复评成功且收敛路径 | 既有单测 + 独立探针（可复用 fresh-eval probe1b 思路：第 1 次 blue_team_review 置 0 分强制触发，第 2 次抛错；读快照+DB） |

---

## 5. F-05：上传先校验后缀再按内容去重；20MB 限长在整文件读入前

修前锚点：`app/api/app.py:770-848` `upload_resume`：`raw = await file.read()`（`:783`）→ sha（`:784`）→ 去重（`:785-796`）→ 后缀白名单（`:798-805`）→ `tempfile.mkdtemp`（`:808`）→ 写临时文件（`:811`）→ `parse_file`（`:813`，大小检查在 `app/services/ingest.py:191-202`，上限 `MAX_FILE_BYTES = 20 * 1024 * 1024` 见 `ingest.py:23`）→ 413 映射（`:815`）。契约顺序：①后缀白名单校验 → ②分块流式读取并累计限长（超限立即 413 停止，不落临时文件/对象存储）→ ③sha256 + 内容去重（同 sha resume 幂等 200 `idempotent=true`）→ ④解析与持久化；解析层 `MAX_FILE_BYTES` 保留作第二道防线。

| 编号 | 断言 | 期望证据 |
| --- | --- | --- |
| D1 | **后缀先于去重**：同字节先 `.txt` 上传 201，再以 `evil.exe` 上传同一字节；新 `.exe` 上传 | 第二次 `.exe` 必须 415 `UNSUPPORTED_FILE_TYPE`（不得 200 `idempotent=true`）；新 `.exe` 415；合法后缀重复同内容仍 200 `idempotent=true` |
| D2 | **20MB 限长在读入前/读入中生效**：上传 >20MB（如 20MB+1024 字节）`.txt`；用受控 UploadFile/流包装记录 `read()` 调用与累计字节 | 返回 413 `FILE_TOO_LARGE`；累计读取在超过 20MB 即停止（≤ 20MB + 单块大小，例如块 1MB 时不超过 21MB）；无 `recruit-upload-*` 临时目录残留；无对象存储写入、无 `documents` 行新增；报告记录 read 调用计数与响应结果，不以耗时作唯一证据 |
| D3 | **Content-Length 缺失/伪造**：声明小实际大（伪造 CL 或 chunked） | 以实际流式累计限长为准，返回 413，读取停止且无残留 |
| D4 | **合法路径回归**：`.txt/.md/.pdf/.docx` 上传 201；重复同内容 200 `idempotent=true`；解析失败 422；`job_id` 不存在 404 且发生在读取前 | 状态码/响应字段与既有契约一致；临时目录清理 |
| D5 | **并发同内容上传**：2 路并发相同字节合法上传 | 不产生重复 documents/不 500；结果幂等或恰 1 条记录（按现有契约断言） |

**证据边界说明**：Starlette 在进入 handler 前可能已将 multipart 落盘；本断言关注 handler/服务层不再无界 `file.read()` 进内存与临时文件；报告如实记录 HTTP 层解析事实，避免过度宣称「零磁盘 spool」。

---

## 6. F-06：`_years_quote_matches` 不得纯子串误匹配

修前锚点：`app/skills/scenario1.py:285-290`：`if years == 0: return ("应届" in quote) or ("0" in quote)`；否则 `s = str(int(years)) if float(years).is_integer() else str(years); return s in quote`。调用点 `:377`（`_build_verified_profile`，`years_span` 未回验或语义不符 → `_reject("years", quote)` 且 `years=None`，`:366-382`）。契约：年限证据必须为语境化年限表述，遵守数字边界，排除四位数年份、日期区间与更长数字中的子串；0 年须由「应届/无经验」等语义或明确 0 年语境支持（`"2020年"` 不得因含字符 `0` 命中）；回验失败仍 fail-closed。

| 编号 | 断言（表驱动，最小集合） | 期望 |
| --- | --- | --- |
| E1 | `(3.0, "2013年本科毕业")`；`(5.0, "2015年本科毕业")`；`(3.0, "2013.09-2021.06 本科")`；`(5.0, "15年经验")`；`(5.0, "15年工作经验")`；`(1.0, "10年经验")`；`(2.0, "2.5年工作经验")` | 全部 `False`（年份/日期区间/更长数字/decimal 边界不得命中） |
| E2 | `(5.0, "5年工作经验")`；`(3.0, "3年工作经验")`；`(2.5, "2.5年工作经验")`；`(5.0, "约5年开发经验")`；`(5.0, "2015年毕业，5年经验")` | `True`（含真实年限语境） |
| E3 | `(0.0, "应届生")` 为 `True`；`(0.0, "2020年本科毕业")` 为 `False` | 0 年语义正确，不误匹配含 `0` 的年份 |
| E4 | 空格/噪声/单位边界：`(5.0, "5 年工作经验")`、`(5.0, "5年以上")`（按实现口径断言，至少 `"15年以上"` 不得命中 5）；中文数字/小数写法按实现文档给期望并断言 | 与实现文档口径一致，无子串误配 |
| E5 | 端到端回验：候选画像 `years_of_experience=3` + `years_quote="2013年本科毕业"` → `years=None`、`years` 被 `_reject`/unverified；合法 quote → 保留并产生 EvidenceSpan | 读返回的 profile/unverified/rejected_quotes 或 spans；年资门槛/评分不得采信误匹配 |
| E6 | 静态核对 | 不再使用裸 `s in quote`；边界/语境实现有注释与新增回归用例 |

---

## 7. F-07：补题 Prompt/payload 携带上一轮题单，禁止重复并入

修前锚点：`prompts/question-supplement.jinja2:12`（“不得重复已出过的题干…”）、`:55`（“补题结果应能直接并入或替换上一轮题单”）；`app/engine/graph.py:1179-1192` `question_gen` payload 无上一轮题单（keys: job/parsed_text/llm_redacted_text/required_gaps/gap_texts/evidence_ids/question_round/set_id/set_version/config_snapshot/previous_errors/reference_hits）；`graph.py:1193-1194` round>0 用 `supplement-questions`；`graph.py:1310-1320` `question_supplement` 把 `question_set` 置 `None` 仅传 `previous_errors`；`graph.py:1274-1282` 校验失败时 `question_set: None`；`app/skills/scenario1.py:764-866` `_question_gen`：`_render_prompt("question-supplement", {...})` `:788-805` 与 `input_data` `:806-815` 均无上一轮题单。

**设计确认项（实现二选一并在报告/README 写清）**：
- **方案 1（推荐，最小改动）· 整份重出**：补题轮输出完整题单（仍满足 min_questions/难度配额/must-have/gap 覆盖），Prompt/payload 携带上一轮题单（如 `previous_questions`：id + 题干列表），指令改为「输出完整题单、逐条修正 `previous_errors`、不得重复上一轮题干」，消除「并入或替换上一轮题单」的矛盾表述。
- **方案 2 · 增量合并**：LLM 仅输出新增/替换题，代码确定性合并上一轮题单、重算 coverage 后再走同一 validator；Prompt 写清增量规则。

| 编号 | 断言 | 期望证据 |
| --- | --- | --- |
| F1 | **状态与 payload**：进入补题后（`question_supplement → question_gen` round≥1），图 state 保留上一轮题单信息，payload 含上一轮题单（id + 题干列表/完整题单），模板渲染 prompt 与 LLM 调用 `input_data`/审计记录均可看到 | 捕获 `_render_prompt`/`call_llm_json` 入参或读 step_runs/审计；`question_round`、`set_version` 递增正确；不得被 `question_set: None` 清空 |
| F2 | **Prompt 语义一致**：模板不再出现与所选方案矛盾的指令（整份重出仍写「并入或替换上一轮题单」→ `变更请求`）；保留「不得重复已出过的题干」；`prompt_version` 更新并反映到题单 `prompt_version`/`prompt_hash` | 模板源码 diff + 渲染输出 + 题单字段 |
| F3 | **禁止重复（代码层，不仅靠 LLM）**：补题输出任一题干与上一轮任一题干相同或高相似（建议 Jaccard/归一化 ≥ 阈值，至少完全相同必拦）→ 校验失败并记录错误，不得进入 locked | 构造补题 LLM 桩返回重复旧题干：被 validator/节点拦截，不落 locked 题单；错误写入 `previous_errors`/`validation_errors` |
| F4 | **校验闭环**：补题输出重复旧题干 → 拒绝；合规且无重复的完整题单（或按方案 2 合并后完整）→ 通过并 locked；补题轮耗尽 → `unqualified` 留存审计，不静默合并 | 走图/节点测试 + 状态与 DB 断言 |
| F5 | **首轮与既有路径回归**：round 0 `question-gen` 不错误携带空/旧题单；首轮 prompt 不变或仅 additive；MockProvider 补题路径、`knowledge.py:369` 校验调用不回归 | 既有测试 + 新断言 |

---

## 8. F-08：`validate_question_set` 按 `target_gaps` 重算 gaps，不信任 `coverage_json.gaps`

修前锚点：`app/services/validators.py:132-257` `validate_question_set(question_set, job, cfg, *, required_gaps=None, known_evidence_ids=None)`；step 5 `:227-235`：`gap_map = (question_set.coverage_json or {}).get("gaps", {})`、`gap_missing = [g for g in req_gaps if not gap_map.get(g)]`（错误文案 `高危 gap 未覆盖：{gap_missing}`），并校验 qids 存在 `:232-235`；对照 `compute_coverage(questions, job, required_gaps)` `:108-129`（按 `q.target_gaps` 计算，注释 `:123` 称兼容 coverage_json 但代码未合并）。调用点：`app/engine/graph.py:1256-1262`、`app/services/knowledge.py:369`。

契约：validator 必须依据 `questions[*].target_gaps`（与 `required_gaps` 交集）重算覆盖并据此判定；`coverage_json.gaps` 仅作输出/对照（可不一致则 error 或 warning，推荐 fail-closed/错误，至少不得据其判通过）；`compute_coverage` 行为与 validator 一致，不出现「coverage_json 可延续声明而 validator 又不认」的矛盾。

| 编号 | 断言 | 期望证据 |
| --- | --- | --- |
| G1 | **伪造 gaps**（F-08 原复现）：10 题 `target_gaps=[]`、`required_gaps=["skill:redis"]`、`coverage_json.gaps={"skill:redis":["q1"]}` | `passed=False`、errors 含 `高危 gap 未覆盖：['skill:redis']`、`gap_missing` 含该 gap（即使 qid 合法也不得通过） |
| G2 | **真实覆盖**：题目 `target_gaps` 实际包含全部 required gaps，且题量/难度/must-have/evidence 等其它规则满足 | `passed=True`；返回覆盖与题目 `target_gaps` 一致 |
| G3 | **部分覆盖**：`required_gaps=["g1","g2"]`，仅 q1 `target_gaps=["g1"]` | `passed=False`，`gap_missing=["g2"]`；不依赖 coverage_json |
| G4 | **不一致 map**：题目 `target_gaps` 已覆盖但 `coverage_json.gaps` 缺失/伪造；及反向（题目无覆盖、map 声称覆盖） | 按重算结果判定；一致性校验的 error/warning 行为与文档一致；伪造 map 永不导致通过 |
| G5 | **其它校验不回归**：must_have 覆盖、题量、难度三档/配额、重复题、证据白名单、歧视词检查 | 既有单测 + 探针结果不受影响 |
| G6 | **集成**：question-gen/supplement 合规题单正常 locked；round>0 覆盖重算正确；knowledge seed 校验（required_gaps=[]）不回归 | 图/节点测试 + 独立重跑原探针（probe6_coverage 等价物）输出 |

---

## 9. 批次 B 伴随项（F-P2，Lead-2 指定随 task-14 同批）

| 编号 | 范围 | 断言 |
| --- | --- | --- |
| H1 | **CLI 跟随 `LLM_MODE=real`**（修前锚点：`app/cli.py:136`、`:354`、`:544` 硬编码 `provider = MockProvider()`；`ScreeningEngine` 用 `create_provider(self.settings.llm_mode, ...)` 见 `app/engine/service.py:108-118`；summary `mode` 在 `cli.py:179`、`:405`） | `LLM_MODE=real` + 注入/桩 provider（不联网）时 CLI 走 real 分支，summary `mode` 与 `provider.mode.value` 一致；`LLM_MODE=mock`/未设时全部 CLI 路径保持 mock 且既有 CLI 测试通过；无 key/配置错误时 fail-closed 明确报错，不静默回落 mock 冒充 real；核对无残留应跟随模式入口的硬编码 `MockProvider()` |
| H2 | **step_runs 节点 mode 口径统一**（修前锚点：`app/engine/step_recorder.py:457`、`:490` `str(meta.get("mode") or "mock")`；`app/engine/interview_graph.py:1373` 兜底 `"mock"`、`:1424` 非 runtime 分支写死 `"mock"`；`app/engine/graph.py:332` 场景一报告取 `deps.provider.mode.value`；`interview_service.py:812` 报告 meta 取 provider） | 用离线桩 provider 以 `LLM_MODE=real` 跑场景一+场景二（或等价节点/记录器测试）：所有 `step_runs.mode` 与 provider.mode 一致，无 `"mock"` 混入；mock 模式全为 mock；`final_report.mode` 与 provider/evaluate meta 一致；口径与 README/文档一致 |
| H3 | **边界声明** | 真实 LLM 全链路仍为 `未验收`；H1/H2 只验证模式选择与记录口径，不用离线桩/离线结果替代真实 LLM 验收 |

---

## 10. 回归门禁与兼容性

| 门禁 | 方法与通过标准 |
| --- | --- |
| 全量测试 | `.venv/Scripts/python.exe -m pytest -o addopts="" -q`（TMPDIR/TMP/TEMP 指向 `_eval_tmp`；与既有口径一致）；0 failed、0 新增 skip；passed 总数 ≥ 基线（`rag-bge-candidate-2` 记录）+ 本轮新增回归用例数；对比修前测试 diff：禁止删改/放宽既有断言（必要语义更新单独说明并核对合理性） |
| 标记/子集 | 逐项复核 m0_contract ≥322、m1_contract ≥86、m2_contract ≥63、m3_contract ≥11（含 `tests/test_rag_bge.py` 等定向集按基线计数）；与基线逐项对照 |
| 确定性/文档门 | `scripts/validate_golden.py --strict` PASS；`scripts/check_docs_consistency.py` PASS；README 口径与实现一致（F-03 turn_no 契约、F-07 补题方案、F-04/F-05 说明、F-P2 mode 口径等） |
| 前端不受影响 / API additive | 对照基线核对外部 API：不删除/不改名既有字段；仅约定内新增字段/状态码；静态核对前端调用点（如 `frontend/` 中 `/answers`、`/api/decisions`、`/api/resumes` 是否传 `turn_no`、提示/错误处理）；如前端测试/构建可离线运行则执行并留输出；不可运行则如实写 `未验收` 并说明原因 |
| UI 侧新字段/提示核对（如适用） | 若后端新增字段/提示需要前端展示（如报告 flags、幂等提示、413/415 错误提示），静态核对前端是否受影响/需同步；若不改前端，记录「仅 additive，既有 UI 调用契约无回归」的核对证据（响应字段基线对比 + 前端调用点 grep + 既有测试） |
| 提交/工作树卫生 | evaluator-2 复评后只新增 `docs/reviews/m3-fix-review-001.md`；`_eval_tmp` 清理；无业务代码/测试/配置脏改；不 push/不打 tag/不改 history |

**本轮未验收边界（至少列明）**：真实 LLM 全链路、真实外部服务（飞书/对象存储云端等）、生产部署与压测、多进程/多 worker 部署下的跨进程并发（单进程 `asyncio.Lock` 不覆盖，只做 DB 兜底核对/文档口径检查，不实测多实例）、浏览器 E2E/移动端（若本轮无 UI 改动且未重跑，明确写未重跑）、真 GPU/联网模型等（归 task-16 范围）。

---

## 11. 复评流程与交付物

1. **批次 A（先）**：收到 `rag-bge-candidate-2` 通知与 task-16 范围后，执行 RAG 窄复评并写 `docs/reviews/rag-bge-review-002.md`；本文件不替代该复评，也不作为其通过依据。
2. **批次 B（A 窄复评通过后）**：收到 `m3-fix-candidate-1` 交付与干净基线后，按本清单逐项独立执行，产出 `docs/reviews/m3-fix-review-001.md`：证据矩阵（每条断言：规则来源/对应文件/验证方法/实际输出摘要/结论）、发现清单（P0/P1/P2，含根因/复现/file:line/期望 vs 实际）、未验收边界、最终建议。
3. **结论口径**：只用 `通过` / `未通过` / `变更请求` / `非阻塞发现` / `未验收`；未运行项写 `未验收`；报告是候选评审结论，最终签收由 Lead-2 与用户验收决定；不得把自测/候选结论写成最终裁决。
4. **失败处理**：若任一必备断言未通过 → 报告 `未通过`/`变更请求`，给出最小复现与修复项；不代改代码；修复后需重新走 Lead-2 门禁 + 新标签 + evaluator-2 全新复评，沿用旧证据无效。
5. **待命约束**：M4 继续暂缓（除非用户另行指令）；在收到 `rag-bge-candidate-2` 通知前只待命，不自行开评、不写报告、不碰工作树。

---

## 12. 编制记录

- 依据：Lead-2 对齐消息（2026-12-20，m00461）、`docs/reviews/fresh-eval-001.md` 原文及 2026-12-20 只读代码核对；用户转来的二次独立复核结论（8 条全部成立，无 P0）。
- 版本：v1 初稿（2026-12-20）。状态：计划已交付、未执行；等 Lead-2 通知进入批次 A / 批次 B。
