# 独立外部评估报告 · fresh-eval-001

> 评估人：evaluator-fresh（零历史记忆的独立外部评估 Agent）
> 评估时间：2026-12-20
> 基线：`HEAD=3ec46ef`（`main`），工作区 `D:\PythonProject\AI_ meeting`
> 评测方式：从零自行阅读源码/配置/测试，所有结论只基于本次亲自阅读的代码与亲自运行的命令/探针；既有 README、docs、docs/reviews 中的数字、签收与声明一律仅视为“待核验主张”，未采信为证据。

---

## 1. 评估范围、方法与实际运行记录

### 1.1 范围与方法

- **静态阅读**：`app/api/app.py`、`app/engine/graph.py`、`app/engine/service.py`、`app/engine/interview_service.py`、`app/core/db.py`、`app/core/settings.py`、`app/core/config.py`、`app/core/redaction.py`、`app/services/{validators,ingest,pii,matching}.py`、`app/skills/{base,scenario1}.py`、`app/providers/llm.py`、`app/providers/mock_engine.py`、`prompts/*`、`config/*`、`tests/*`、`scripts/*`、`README.md`。
- **动态验证**：
  1. 在仓库内自建隔离副本 `_fresh_eval_e/`（复制全部 git 跟踪文件，使用仓库现有 `.venv`，不联网、不安装依赖、不读 `.env`）运行全量/子集测试与脚本；
  2. 编写 7 个独立探针（API 级 + 确定性函数级 + 并发级）验证边界与对抗行为；
  3. 探针全部在 `_fresh_eval_e/` 内运行，未改动原仓库任何业务代码、测试、配置、文档。
- **未采信项**：`README.md`、`docs/`、`docs/reviews/` 中既有数字与签收结论只用于第 3 节的“声明核验”，不作为缺陷或通过的证据。

### 1.2 实际运行命令与原始结果摘要

| 命令 | 原始结果摘要 |
| --- | --- |
| `cd _fresh_eval_e && ../.venv/Scripts/python.exe -m pytest -o addopts="" -q -p no:cacheprovider -p no:randomly` | `482 passed, 1 warning in 100.82s`（0 skipped / 0 failed；warning 为 `fitz` 的 FutureWarning） |
| `../.venv/Scripts/python.exe -m pytest -o addopts="" -q -m m3_contract` | `11 passed, 471 deselected in 6.34s` |
| `../.venv/Scripts/python.exe scripts/validate_golden.py --strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` |
| `../.venv/Scripts/python.exe scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）` |
| 标记统计（pytest --collect-only 汇总） | `m0_contract=322`、`m1_contract=86`、`m2_contract=63`、`m3_contract=11`、`unit=391`、`integration=86`、`e2e=18`、`golden=18` |
| `grep tests` 检查跳过用例 | 无 `pytest.skip` / `skipif`；`tests/test_llm_real_m1.py` 使用 `httpx.MockTransport` 离线回放，未联网 |
| 探针 1b：`../.venv/Scripts/python.exe probe1b_blue.py` | 强制蓝军触发复评后第二次蓝军调用失败：`state.reflection.triggered=false, resolved=true`，`state.reflection_unresolved=false`，`state.evidence_flags=["blue_team_failed:LLM_TEST_FAIL:injected blue team failure"]`，而 `report.flags=["optional_dim_zeroed:d09"]`（丢失失败 flag） |
| 探针 2：`../.venv/Scripts/python.exe probe2_api.py` | 正常链路全部通过；重复回答（不带 `turn_no`）被当作下一题推进；同字节 `.exe` 上传返回 200 `idempotent=true`；20001 字符/空白回答/淘汰空理由 422；20MB+1024 字节上传 413 |
| 探针 3：`../.venv/Scripts/python.exe probe3_api.py` | 带 `turn_no` 重复提交幂等（`already_processed=true`、`provider.calls` delta=0）；跳号 409 `TURN_NO_MISMATCH`；并发回答被串行化；终态后回答/决策 409 |
| 探针 4b：`../.venv/Scripts/python.exe probe4b_concurrency.py` | 两个并发相同“驳回”请求：`[{"status":500,"code":"INTERNAL_ERROR","msg":"OperationalError: cannot start a transaction within a transaction"}, {"status":200,"data_status":"awaiting_hr","run_version":2}]`；DB 仅一个 v2、一条 `hr_decisions`；后续请求可恢复 |
| 探针 5：`../.venv/Scripts/python.exe probe5_concurrency2.py` | 两个并发“通过”请求：`[{"status":500,"code":"INTERNAL_ERROR","msg":"IntegrityError: UNIQUE constraint failed: question_sets.id, question_sets.application_id, question_sets.run_version"}, {"status":200,"data_status":"completed"}]`；最终 DB 状态一致（1 条 locked 题单、1 条 outbox） |
| 探针 6：`../.venv/Scripts/python.exe probe6_coverage.py` | `before spoof: False ["高危 gap 未覆盖：['skill:redis']"]`；把 `coverage_json.gaps` 填成已覆盖（题目 `target_gaps` 仍全空）后 `after spoof: True []` |
| 探针 7：`../.venv/Scripts/python.exe probe7_years.py` | `_years_quote_matches(3.0, '2013年本科毕业') = True`；`(5.0,'2015年本科毕业') = True`；`(5.0,'15年经验') = True`；`(3.0,'2013.09-2021.06 本科') = True` |

环境事实：`.venv` 为 Python 3.12.11；测试/探针全部使用 `LLMMode.MOCK` 与本地 SQLite/文件回退，关闭 Redis/MinIO/Milvus；未读取 `.env`、未打印密钥、未访问任何外部网络服务。

---

## 2. 发现清单

### 汇总

| 编号 | 级别 | 位置 | 一句话 |
| --- | --- | --- | --- |
| F-01 | P1 | `app/core/db.py:543,744`；`app/engine/graph.py:1048`；`app/api/app.py:1120` | 并发 HR 驳回触发 `OperationalError: cannot start a transaction within a transaction`，返回 500 |
| F-02 | P1 | `app/engine/graph.py:1333`；`app/core/db.py:875`；`app/api/app.py:633` | 并发 HR 通过触发 `IntegrityError: UNIQUE constraint failed: question_sets...`，返回 500 并回显内部数据库异常文本 |
| F-03 | P1 | `app/api/app.py:215-220`；`app/engine/interview_service.py:962-986`；`README.md:384` | 面试回答 `turn_no` 可省略，未带 `turn_no` 的网络重试被当作下一轮回答，不幂等且重复调用 LLM |
| F-04 | P1 | `app/engine/graph.py:748-784,303-350` | 蓝军复评触发后第二次 `blue_team-review` 调用失败时，`reflection` 被覆盖为 `triggered=false/resolved=true`，`reflection_unresolved` 变 false，`match_report.flags` 丢失 `blue_team_failed:*` |
| F-05 | P2 | `app/api/app.py:783-805,815-825` | 上传先去重后校验后缀（同字节 `.exe` 绕过 415）；整文件读入内存并落临时文件后才校验 20MB 上限 |
| F-06 | P2 | `app/skills/scenario1.py:285-290,377` | `_years_quote_matches` 纯子串匹配：`"2013年本科毕业"` 可被当作 3 年经验证据，`"15年经验"` 匹配 5 年 |
| F-07 | P2 | `prompts/question-supplement.jinja2:12,55`；`app/engine/graph.py:1179-1193`；`app/skills/scenario1.py:787-812` | 补题 Prompt 要求“不得重复已出过的题干/并入或替换上一轮题单”，但补题 payload 与模板上下文都没有上一轮题单 |
| F-08 | P2 | `app/services/validators.py:227-235`（对照 `:110-128`） | `validate_question_set` 信任调用方传入的 `coverage_json.gaps` 而非按题目 `target_gaps` 重算，独立调用可绕过高危 gap 覆盖校验 |

### P0

**无。** 本次验证中未发现满足 P0（阻塞/严重、可致数据损坏/不可用/直接可利用安全漏洞）的缺陷。最严重的问题集中在并发下返回 500（F-01/F-02）以及审计状态丢失/矛盾（F-04），定为 P1。并发场景最终数据库状态均保持一致（见各条证据），故未升为 P0。

### P1

#### F-01 并发 HR 驳回：`sqlite3.OperationalError` 未捕获，返回 500

- **位置**：`app/core/db.py:543`（`BusinessStore` 全进程共享单个 aiosqlite 连接 `self._conn`）；`app/core/db.py:744`（`transition_reject` 内 `await self._conn.execute("BEGIN IMMEDIATE")`，事务体无协程级互斥）；调用链 `app/api/app.py:1120` → `app/engine/service.py:275` → `app/engine/graph.py:1048` → `app/core/db.py:744`。
- **现象/根因**：两个并发驳回请求都在同一事件循环内复用同一条 SQLite 连接。A 请求执行 `BEGIN IMMEDIATE` 后挂在 `await` 上，B 请求再次执行 `BEGIN IMMEDIATE`，SQLite 报 `cannot start a transaction within a transaction`；该异常未被捕获为 409/幂等返回，被兜底处理器映射为 500 `INTERNAL_ERROR`。这直接违背 `transition_reject` 文档字符串（`db.py:735-737`）“只有一个并发者能创建新版本，其余幂等返回已有新版本（或抛冲突异常）”的契约。
- **最小复现步骤/命令**（离线，MockProvider；探针脚本 `_fresh_eval_e/probe4b_concurrency.py`）：
  1. 创建 job、上传 `.txt` 简历、`POST /api/screenings` 创建 `app4`（v1 `awaiting_hr`）；
  2. 用线程池并发发送两个相同的 `POST /api/decisions`：`{"application_id":"app4","run_version":1,"decision":"驳回","reason":"需补充材料","rerun_from":"match_draft"}`；
  3. 打印两个响应与数据库。
- **证据输出**：
  ```json
  "concurrent_reject_v1": [
    {"status": 500, "code": "INTERNAL_ERROR", "msg": "OperationalError: cannot start a transaction within a transaction"},
    {"status": 200, "data_status": "awaiting_hr", "run_version": 2}
  ],
  "runs_final": [
    {"run_version": 1, "status": "rejected_by_hr", "parent_run_id": ""},
    {"run_version": 2, "status": "awaiting_hr", "parent_run_id": "screen:app4:v1"}
  ],
  "health_after": 200, "jobs_after": 200, "screenings_after": 200
  ```
  另在 `TestClient(app)` 默认 `raise_server_exceptions=True` 下抛出的栈顶为：
  `app/core/db.py:744 await self._conn.execute("BEGIN IMMEDIATE")` ← `app/engine/graph.py:1048 tr = await store.transition_reject(` ← `app/engine/service.py:275 result = await self._graph.ainvoke(` ← `app/api/app.py:1120 result = await engine.resume(`。
- **影响**：前端重复点击/网络重试并发提交驳回时出现 500 与错误告警；事务中断可能撞上同一共享连接上的在途请求。本次验证中 DB 最终一致、后续请求可恢复，但失败响应不可幂等。
- **修复建议**：在 `BusinessStore` 层为显式事务（`BEGIN IMMEDIATE … COMMIT/ROLLBACK`）加 `asyncio.Lock` 串行化（或每请求独立连接/连接池）；`transition_reject` 将 `sqlite3.OperationalError`/`IntegrityError` 映射为幂等重查或 409 冲突错误；`service.resume` 层按 `(application_id, run_version)` 加锁。
- **可验收断言**：并发下发同一驳回，所有响应状态码 ∈ `{200, 409}` 且无 `INTERNAL_ERROR`；数据库 `screening_runs` 恰为 `v1 rejected_by_hr + v2 awaiting_hr`，`hr_decisions` 恰 1 行，不出现 `sqlite3.OperationalError`。

#### F-02 并发 HR 通过：题单唯一约束冲突返回 500 并回显数据库内部错误

- **位置**：`app/engine/graph.py:1333`（`await store.save_question_set(app, ver, dump)`）→ `app/core/db.py:875`（`INSERT INTO question_sets`）；`app/engine/service.py:275`（`resume` 无互斥）；`app/api/app.py:633`（兜底 500 的 `message=_safe_message(exc)` 直接拼入异常文本）。
- **现象/根因**：两个并发“通过”请求同时 `resume` 同一个 v1 中断线程，两边都重跑 `question_gen → question_validate → lock_question_set`；`save_question_set` 先 `SELECT` 时为 `None`，随后两路 `INSERT` 竞争同一主键，后到者抛 `sqlite3.IntegrityError: UNIQUE constraint failed: question_sets.id, question_sets.application_id, question_sets.run_version`，未被映射为题单不可变/幂等，最终 500。
- **最小复现步骤/命令**（`_fresh_eval_e/probe5_concurrency2.py`）：创建 `app5` 进入 `awaiting_hr`（v1）→ 并发发送两个 `POST /api/decisions {"application_id":"app5","run_version":1,"decision":"通过","reason":"ok"}`。
- **证据输出**：
  ```json
  "concurrent_pass_v1": [
    {"status": 500, "code": "INTERNAL_ERROR", "msg": "IntegrityError: UNIQUE constraint failed: question_sets.id, question_sets.application_id, question_sets.run_version"},
    {"status": 200, "data_status": "completed"}
  ],
  "runs_after_pass": [{"run_version": 1, "status": "completed", "current_question_set_id": "qs:app5:v1"}],
  "outbox_after_pass": [{"event_id": "ev:app5:v1:r0:final:completed", "event_type": "final_completed", "delivered": 0}],
  "qsets_after_pass": [{"id": "qs:app5:v1", "version": 1, "status": "locked"}]
  ```
- **影响**：并发通过请求返回 500；错误体泄露内部表结构与 SQLite 异常文本（与 README “错误信封不泄露内部堆栈” 声明冲突）；并发时图双跑，真实 LLM 模式下会重复调用出题/评分（费用与延迟翻倍；`outbox` 有幂等键但 LLM 调用无缓存）。
- **修复建议**：同 F-01 在 `resume` 层做按申请/版本的串行化；`save_question_set` 对并发插入捕获 `IntegrityError` 后重查并比对内容做幂等返回；500 响应体不回显数据库异常原文（仅保留 trace_id 与服务端日志）。
- **可验收断言**：并发两个合法“通过”请求，响应全为 200（返回同一 completed 状态）或 409；`question_sets` 仅 1 行 `locked`；响应 `error.message` 不含 `IntegrityError`/表名；`provider.calls` 不因并发翻倍（可注入计数断言）。

#### F-03 面试回答未带 `turn_no` 时重试不幂等，被当作下一题回答推进并重复调用 LLM

- **位置**：`app/api/app.py:215-220`（`InterviewAnswerIn.turn_no: int | None = None`，`app/api/app.py:219`）；`app/engine/interview_service.py:962-986`（仅 `turn_no is not None` 时进入 `turn_no < replay_expected` 的幂等重放分支）；对比 `README.md:384`：“body：`answer`（非空字符串）、`turn_no?` ……重复提交同一 `turn_no` 幂等返回（`already_processed=true`，不重复写消息/不重复调 LLM）”。
- **现象/根因**：`turn_no` 为可选字段；客户端按 README 允许的方式省略 `turn_no` 提交后，若因网络重试/双击原样重发同一 `answer`，服务端无法识别为重复——服务端直接推进到下一轮（`expected_next`），重新分析/计划/回复/评估并写入新的 candidate 消息，`already_processed=false`。
- **最小复现步骤/命令**（`_fresh_eval_e/probe2_api.py` / `probe3_api.py`）：
  1. 正常流程到 `POST /api/interviews` 创建 `iv-probe2`（`in_progress`）；
  2. `POST /api/interviews/iv-probe2/answers`，body 仅 `{"answer":"我有五年后端经验，负责订单服务与缓存优化。"}`（不传 `turn_no`）→ 第一次 200，`turn_no=1`；
  3. 原样重发同一 body → 第二次仍 200、`already_processed=false`、`turn_no=2`；
  4. 对比带 `turn_no:2` 重放时 `already_processed=true` 且 `provider.calls` delta=0。
- **证据输出**：
  ```json
  // probe2（不带 turn_no 的重放）
  "repeat_answer_no_turn_no": {"status": 200, "turn_no": 2, "already_processed": false},
  "provider_calls_delta_on_repeat": 4,
  "messages": [
    {"turn_no": 1, "role": "candidate", "content": "我有五年后端经验，负责订单服务与缓存优化。"},
    {"turn_no": 1, "role": "interviewer", "content": "……"},
    {"turn_no": 2, "role": "candidate", "content": "我有五年后端经验，负责订单服务与缓存优化。"},
    ...
  ]
  // probe3（带 turn_no 对照）
  "replay_same_turn_no": {"status": 200, "already_processed": true, "provider_calls_delta": 0}
  ```
- **影响**：遵循 API 文档（`turn_no` 可选）的客户端在网络重试时会把同一回答计入两轮（消息、评分、追问上下文错配），每轮重复调用 4 次 LLM（真实模式下费用与延迟翻倍），整个面试轮次状态被污染。README 声称的“重复提交幂等”在省略 `turn_no` 的合法用法下不成立。
- **修复建议**：将 `turn_no` 设为必填（并在 README/OpenAPI 同步）或为不带 `turn_no` 的提交增加服务端幂等识别（例如请求幂等键，或将“最近一条 candidate 消息内容相同且处于等待下一轮”判定为重放并返回 `already_processed=true`）；补充不带 `turn_no` 的重放测试。
- **可验收断言**：连续两次发送同一不带 `turn_no` 的 `answer`，第二次返回 `already_processed=true`、`turn_no` 不前进、`provider.calls` 增量为 0；或者 API 对缺少 `turn_no` 返回 422 且 README 契约同步更新。

#### F-04 蓝军复评触发后第二次 `blue_team-review` 失败：审计状态被覆盖、工单标记丢失

- **位置**：`app/engine/graph.py:748-784`（`blue_team_reflect`；`if not res.ok:` 在 `:763`，`flags.append(_skill_error_text(res, "blue_team_failed"))` 在 `:765`，`ReflectionResult(triggered=False, resolved=True, ...)` 在 `:766-775`，`agg = _aggregate_state(deps, state, dims, rec)` 在 `:776`，返回 `"reflection_unresolved": False` 在 `:781`、`"evidence_flags": flags` 在 `:783`）；`_aggregate_state` 在 `app/engine/graph.py:303-350`（`report.flags` 由 `build_match_report` 结果 + `state.get("evidence_flags")`（`state` 为进入节点时的旧值，见 `:346-349`）重建，且仅当 `reflection.triggered and not reflection.resolved` 才追加 `reflection_unresolved`（`:334-337`））。
- **现象/根因**：首轮蓝军成功且分差超阈值 → 触发全量复评（`reeval_done=true`）；自环再次进入 `blue_team_reflect` 时若 `blue-team-review` 技能调用失败（`res.ok == False`），失败分支不区分“首次调用失败”与“复评后的第二次调用失败”，直接构造 `triggered=False, resolved=True`，把此前 `triggered=True / 未解决` 的事实覆盖成“未触发/已解决”；同时 `_aggregate_state` 使用的是尚未合并新 flag 的旧 `state.evidence_flags`，因此 `match_report.flags` 丢失 `blue_team_failed:...`，与节点返回的 `evidence_flags` 自相矛盾。
- **最小复现步骤/命令**（`_fresh_eval_e/probe1b_blue.py`）：用 `ForcedBlue(MockProvider)` 包装 provider——第 1 次 `purpose=="blue_team_review"` 时把所有已评分维度置 `0.0`（强制与初评产生 ≥2 分差触发复评），第 2 次 `blue_team_review` 抛 `LLMProviderError("LLM_TEST_FAIL","injected blue team failure", retryable=False)`；随后走 `POST /api/jobs` → 上传 golden 简历 `.md` → `POST /api/screenings`，读取快照与 view。
- **证据输出**：
  ```json
  "provider_calls_by_purpose": {"extract_profile": 1, "match_scores": 2, "blue_team_review": 1},
  "state": {
    "evidence_flags": ["blue_team_failed:LLM_TEST_FAIL:injected blue team failure"],
    "reflection": {"review": {}, "triggered": false, "resolved": true,
                   "note": "蓝军复评调用失败，未触发分差重评（已记 flag）",
                   "re_evaluated": true},
    "reflection_unresolved": false,
    "reeval_done": true,
    "blue_failed": true
  },
  "report_flags": ["optional_dim_zeroed:d09"]
  ```
  （注：`provider_calls_by_purpose.blue_team_review` 显示 1 是因为 `MockProvider` 计数器只在 `super().complete` 成功时累加；自定义包装器 `blue_calls` 打印了 `call #1` 与 `call #2`，第 2 次抛错。）
- **影响**：审计与报告失真：首轮蓝军触发复评、复评后仍未解决的事实被改写为“未触发/已解决”；失败标记 `blue_team_failed:*` 只留在图 state，不进入 `match_report.flags`（API/工单可见的报告）。HR/审计方看到的报告与真实运行过程矛盾，属于数据一致性/审计完整性问题。
- **修复建议**：`if not res.ok:` 分支保留前次状态：`resolved = not bool(state.get("reflection_unresolved") or state.get("reeval_done"))`，`triggered` 保留已有 `state.get("reflection")` 的触发事实；在调用 `_aggregate_state` 前先将新增 flag 并入传入的 flags（或让 `_aggregate_state` 接受额外 flags），确保 `match_report.flags` 与 `evidence_flags` 一致；补充“触发复评 → 第二次蓝军失败”的回归测试。
- **可验收断言**：该场景下最终 `state.reflection.triggered is True`、`resolved is False`、`state.reflection_unresolved is True`、`match_report.flags` 同时包含 `reflection_unresolved` 与 `blue_team_failed:LLM_TEST_FAIL:...`，且 `match_report.flags` 与 `state.evidence_flags` 中过程标记一致。

### P2

#### F-05 简历上传：先 sha 查重后校验后缀；整文件读入内存后才校验大小

- **位置**：`app/api/app.py:783`（`raw = await file.read()`，整文件读入内存）；`:785-796`（按 sha256 查重并直接返回 200 `idempotent=true`）；`:798-805`（后缀白名单 415 校验在查重之后）；`:815-825`（写入临时文件后 `parse_file` 才做 20MB 大小校验并映射 413）。
- **现象/根因**：(a) 同一份字节已作为简历存在时，换任意后缀（如 `.exe`）再次上传会命中查重直接 200，绕过后缀白名单的 415 契约；(b) 上传内容在拒绝前已被完整读入内存并写入临时文件，20MB 上限并非流式/前置限制。
- **最小复现步骤/命令**（`_fresh_eval_e/probe2_api.py`）：先 `POST /api/resumes` 上传 `cv.txt`（201）；再将同一字节以 `evil.exe` 上传；另构造 20MB+1024 字节 `.txt` 上传。
- **证据输出**：
  ```json
  "upload_first_txt": 201,
  "same_bytes_as_exe": {"status": 200, "idempotent": true, "code": null},
  "new_file_exe": {"status": 415, "code": "UNSUPPORTED_FILE_TYPE"},
  "oversize_txt": {"status": 413, "code": "FILE_TOO_LARGE",
                   "msg": "文件过大: 20972544 字节超过上限 20971520 字节（拒绝解析，不静默截断）"}
  ```
- **影响**：类型白名单可被“同内容已存在”绕过，响应与 415 契约不一致（无解析路径，不构成代码执行）；大文件在拒绝前消耗进程内存与临时磁盘，存在资源耗尽风险。
- **修复建议**：先做后缀白名单与 `Content-Length`/流式读取限长（超过 20MB 立即 413，不落全量内存/临时文件），再计算 sha 查重；或明确查重优先为设计并在测试与文档固化。
- **可验收断言**：`.exe` 即使 sha 已存在也返回 415 `UNSUPPORTED_FILE_TYPE`；声明超过 20MB 的上传在未读完完整文件前即返回 413。

#### F-06 年限证据语义绑定过弱：`"2013年本科毕业"` 可作为 3 年经验证据

- **位置**：`app/skills/scenario1.py:285-290`（`_years_quote_matches`：`s = str(int(years)) if float(years).is_integer() else str(years); return s in quote`），调用点 `app/skills/scenario1.py:377`。
- **现象/根因**：年限字段回验仅检查数字子串是否出现在 quote 中，未限定“数字+年/经验”语义，也未排除年份/日期数字；`3` 命中 `2013`、`5` 命中 `2015`/`15`。
- **最小复现步骤/命令**（`_fresh_eval_e/probe7_years.py`，直接调用确定性函数）：
  ```python
  _years_quote_matches(3.0, "2013年本科毕业")     # -> True
  _years_quote_matches(5.0, "2015年本科毕业")     # -> True
  _years_quote_matches(5.0, "15年经验")           # -> True
  _years_quote_matches(3.0, "2013.09-2021.06 本科") # -> True
  ```
- **证据输出**：见上（探针输出逐条为 `True`；`_degree_quote_matches` 对照行为正常：`(MASTER,'本科 硕士')=True`）。
- **影响**：真实 LLM 输出若把毕业年份/学制等含数字的原文当作年限 quote，回验会误通过，削弱“字段-原文语义绑定”防幻觉机制（例如把 1 年经验声称成 3 年并引用“2013年本科毕业”）；当前 Mock 路径的年限提取通常不会产生此类 quote，因此现有测试未暴露该风险。
- **修复建议**：改为带语义边界的匹配（如正则 `(?<!\d){years}\s*年(?:以上)?(?:工作|开发|从业)?经验` 或“N 年 + 经验语境词”），并明确排除 19xx/20xx 年份 token；对 `0`/应届单独规则。
- **可验收断言**：`_years_quote_matches(3.0, "2013年本科毕业") is False`、`(5.0, "15年经验") is False`、`(5.0, "5年工作经验") is True`、`(0.0, "应届生") is True`。

#### F-07 补题 Prompt 要求“不得重复已出过的题干 / 并入或替换上一轮题单”，但补题上下文不含上一轮题单

- **位置**：`prompts/question-supplement.jinja2:12`（“不得重复已出过的题干”）、`:55`（“补题结果应能直接并入或替换上一轮题单”）；`app/engine/graph.py:1179-1193`（`question_gen` 的 payload 键为 `job/parsed_text/llm_redacted_text/required_gaps/gap_texts/evidence_ids/question_round/set_id/set_version/config_snapshot/previous_errors/reference_hits`，无上一轮题目/题单）；`app/skills/scenario1.py:787-812`（`_render_prompt("question-supplement", {...})` 与 `input_data` 均无上一轮题单）；`app/engine/graph.py:1257-1268`（校验失败时 `question_set: None`，补题是整份题单重出而非合并）。
- **现象/根因**：补题轮只有 `previous_errors` 和原始简历/JD，没有上一轮 `QuestionSet`；模型无法知道“已出过的题干”是什么，也无法执行“并入或替换”。Mock 的 `_question_gen` 在补题轮直接按配额重造整套 10 题，掩盖了该契约不一致；真实 LLM 若按“定向补题”只返回少量新增题，将撞上 `min_questions`/must-have/难度配额校验，消耗补题轮次并可能落到 `unqualified`。
- **最小复现步骤/命令**：静态核对上述模板/节点/Skill 三处键集合（`sed -n` 读取 `app/engine/graph.py:1179-1193`、`prompts/question-supplement.jinja2:7-55`、`app/skills/scenario1.py:787-812`），搜索结果均无 `previous_questions`/上一轮题单字段。真实 LLM 行为未运行（禁止联网，见第 4 节）。
- **证据输出**：
  - `grep -n "previous_questions" app/skills/scenario1.py app/engine/graph.py` 无匹配；
  - `prompts/question-supplement.jinja2` 第 12 行“不得重复已出过的题干”，第 55 行“补题结果应能直接并入或替换上一轮题单”，而模板变量仅有 `job/rubric_dims/question_round/previous_errors/min_questions/difficulty_quota/must_have/required_gaps/gap_texts/evidence_ids/reference_hits/llm_redacted_text`。
- **影响**：真实 LLM 模式下补题质量与稳定性不可预期（重复出题或题量不足导致校验失败）；Prompt 与运行上下文、校验语义三者不一致。
- **修复建议**：在 `graph.py` 的 `question_gen` payload 与 `_render_prompt`/`input_data` 中传入上一轮 `question_set` 的题目列表（或题干），并把 `question_validate` 的失败保留旧题单供补题读取；或明确将补题定义为“整份重出”，同步改写模板第 12/55 行并加测试锁定。
- **可验收断言**：补题轮渲染后的 user prompt / `input_data` 包含上一轮题目列表；或模板与校验语义一致（明确输出完整题单）并有针对渲染结果的单测断言。

#### F-08 `validate_question_set` 信任调用方传入的 `coverage_json.gaps`，不按题目 `target_gaps` 重算

- **位置**：`app/services/validators.py:227-235`（`gap_map = (question_set.coverage_json or {}).get("gaps", {})`，仅检查 `gap_map[g]` 非空与题号存在）；对照 `app/services/validators.py:110-128`（`compute_coverage` 才真正从 `q.target_gaps` 推导 gap 映射）。
- **现象/根因**：校验器的 gap 覆盖检查完全依赖 `QuestionSet.coverage_json` 这一可被调用方构造的字段，未与题目自带的 `target_gaps` 做一致性核对。`app/skills/scenario1.py:839-846` 会在生成时用 `compute_coverage` 重算 `coverage_json`，因此当前 LLM 主路径未被利用；但校验器作为独立安全边界为 fail-open，其他入口或未来重构若直接构造/反序列化 `QuestionSet`（或复用已存草稿）可绕过 gap 覆盖要求。
- **最小复现步骤/命令**（`_fresh_eval_e/probe6_coverage.py`）：用 `tests/conftest.py` 的 `make_golden_questions` 生成 10 题（全部 `target_gaps=[]`）构造 `QuestionSet`，`required_gaps=["skill:redis"]`；先正常校验，再仅修改 `qs.coverage_json.gaps={"skill:redis":["q-01"]}` 后校验。
- **证据输出**：
  ```
  all target_gaps empty: True
  before spoof: False ["高危 gap 未覆盖：['skill:redis']"]
  after spoof (target_gaps still empty): True []
  ```
- **影响**：纵深防御缺口：直接调用 `validate_question_set` 的路径可在题目完全未覆盖高危 gap 时获得 `passed=True`；与 `compute_coverage` 的“确定性”声明相比，校验不具备自校验性。
- **修复建议**：在 `validate_question_set` 内基于 `questions` 的 `target_gaps` 重新计算 gap 覆盖（或至少校验 `coverage_json.gaps` 与 `target_gaps` 推导结果一致），忽略/拒绝不一致的 `coverage_json`。
- **可验收断言**：伪造 `coverage_json.gaps` 但 `target_gaps` 全空时，`validate_question_set(...).passed is False` 且错误含 `高危 gap 未覆盖`；由 `target_gaps` 真实覆盖时 `passed is True`。

---

## 3. 对现有测试、文档与声明的核验结论

| 核验项（来源） | 对应位置/方式 | 实际观察结果 | 结论 |
| --- | --- | --- | --- |
| 全量测试可运行且重复可复现（README 测试章节） | `pytest -o addopts="" -q`（仓库 `.venv`，离线 Mock） | `482 passed, 1 warning in 100.82s`，两次收集/运行结果一致 | 通过 |
| 测试无跳过/假通过 | 全量运行输出 + `grep` `pytest.skip`/`skipif` | 0 skipped / 0 failed；`tests/test_llm_real_m1.py` 使用 `httpx.MockTransport` 离线回放 | 通过 |
| `-m m3_contract` 子集 | `pytest -m m3_contract` | `11 passed, 471 deselected in 6.34s` | 通过 |
| Golden 数据严格校验（README/脚本声明） | `scripts/validate_golden.py --strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` | 通过 |
| 文档口径一致性脚本 | `scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）` | 通过 |
| README:384 “重复提交同一 `turn_no` 幂等返回（`already_processed=true`，不重复写消息/不重复调 LLM）” | 探针 3（显式 `turn_no`）与探针 2（省略 `turn_no`） | 显式 `turn_no` 重放成立（`already_processed=true`、`provider.calls` delta=0）；省略 `turn_no` 的合法用法下重放被当作下一轮，不成立 | 未通过（限定条件成立；整体契约与 F-03 冲突） |
| README M2 错误码契约：面试不存在 404、未知角色 400、空/超长回答 422、终态后回答/决策 409、淘汰空理由 422 | 探针 2/3 API 响应 | `404 INTERVIEW_NOT_FOUND`、`400 UNKNOWN_PERSONA`、`422`（空白/超长/空理由）、`409 INTERVIEW_ALREADY_COMPLETED` / `INTERVIEW_NOT_AWAITING_HR` / `TURN_NO_MISMATCH` 均符合 | 通过 |
| 简历上传 20MB 上限拒绝解析（README 上传契约） | 探针 2：20MB+1024 `.txt` | 返回 413 `FILE_TOO_LARGE`，文案与不静默截断一致；但拒绝前已整文件读入内存并落临时文件（F-05） | 通过（有限定）；F-05 单列 | 非阻塞发现 |
| README “错误信封不泄露内部堆栈/PII/密钥” | 探针 4b/5 并发 500 响应体 | 500 `INTERNAL_ERROR` 的 `error.message` 直接回显 `OperationalError: cannot start a transaction within a transaction` / `IntegrityError: UNIQUE constraint failed: question_sets.id, ...`（`app/api/app.py:633` 用 `_safe_message(exc)`）；未发现 PII/密钥泄露 | 未通过（内部异常文本外泄，见 F-01/F-02） |
| README:146 “LLM 调用按节点/轮次缓存或幂等键防重放重复扣费”“kill 进程 → resume … LLM 调用次数不翻倍” | F-01/F-02 并发探针；进程级 kill 未做 | 并发 HR 决策下 graph 双跑（F-02 证据），真实 LLM 下会重复出题/评分；进程级 kill→resume 场景未在本轮复现 | 未通过（并发范围）/ 未验收（进程级 kill 场景） |
| README 中既有 M0/M1/M2/M3 签收数字与结论、`docs/reviews/` 既有签收声明 | 未采信；只读核对目录存在 | 本轮不逐条复核其历史签收，按规则仅当作待核验主张 | 未验收 |
| 前端 23 张截图与 M3 UI 声明 | 未启动浏览器、未启动真实服务 | 未做渲染级核验 | 未验收 |

---

## 4. 未覆盖或未验收的边界

1. **真实 LLM（`LLM_MODE=real`）路径**：按安全约束未联网、未调用付费 LLM。F-06/F-07 对真实 LLM 的影响为静态分析+确定性函数推演；真实模型的冗长输出、非 JSON、截断、重试/JSON 修复路径未验收。
2. **真实进程级崩溃恢复（kill → resume）**：仅在 TestClient 进程内验证 `interrupt`/`resume` 幂等，未做真实进程 kill 后 resume、通知只发一次、LLM 调用不翻倍的端到端验收。
3. **真实 PDF/DOCX 解析与损坏文件**：仅验证 `.txt` 的空文件、非 UTF-8 字节容错、超大 413、新 `.exe` 415；未覆盖加密/损坏 PDF/DOCX、扫描件、多页超大文档。
4. **外部依赖真实模式**：Redis、MinIO、Milvus 本轮全部置空/禁用（本地文件回退与 SQLite），其真实集成、超时、降级未验收。
5. **多进程/多实例部署与并发**：`BusinessStore` 是单进程单连接模型；多 uvicorn worker 或多实例并发未测试。本轮并发仅覆盖 screening 驳回/通过、面试回答并发与题单并发。
6. **SSE 断线重连 / `Last-Event-ID` 回放**：未做流式连接中断、重连补发验证。
7. **前端 UI 真实渲染**：未启动服务与浏览器，未核验 23 张截图、响应式、无障碍与实际页面行为。
8. **安全专项**：未做系统化渗透测试；`_dist_file`（`app/api/app.py:499-509`）路径包含性经静态核对未发现越界，但未做 fuzz；认证/授权不存在（本地单机定位），未在文档中找到安全声明，标为未验收而非缺陷。
9. **`docs/reviews/` 既有评审与本报告未复核的历史声明**：未采信，未逐条验证。

---

## 5. 独立性、边界与清理记录

- **独立性**：本报告全部结论来自本次亲自阅读的仓库文件、运行结果与自建探针；未阅读或引用既有评审结论作为证据；未修改任何业务代码/测试/配置/文档/既有评审文件。
- **环境边界**：未读取 `.env`；未打印任何密钥/Token；未访问外部网络或真实 LLM；未安装/升级任何依赖或浏览器；未执行 `git commit` / `git push` / 打 tag / 改 history。
- **工作树**：评估在自建副本 `_fresh_eval_e/` 内进行；结束时已删除 `_fresh_eval_e/` 及其全部探针脚本、输出和临时 SQLite 目录。原仓库 `git diff --stat` / `git diff --cached --stat` 均为空（无已跟踪文件改动）。`git status --short` 中仍有若干未跟踪临时项（`6o3thywy`、`b526l7wr`、`dvz8zlt4`、`m3-decision-boundary-g04r3c39/`、`tmpdfm_ytlq`、`tmpfp8v10re`、`tmpsn1ndjyj`、`tmpw62nkm4p`、`_eval_fresh_scratch/`、`eval-fresh-tmp/`），其时间戳早于本评测会话开始（09:09）或非本会话创建，未清理、未触碰；本报告文件 `docs/reviews/fresh-eval-001.md` 为本次唯一新增文件。
