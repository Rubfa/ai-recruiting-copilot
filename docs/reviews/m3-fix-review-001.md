# M3 修复候选独立复评（fresh-eval-001 F-01~F-08 + F-P2）

| 项 | 内容 |
| --- | --- |
| 评审角色 | evaluator-2（独立蓝军评估） |
| 评审日期 | 2026-12-20 |
| 修复候选 | 附注标签 `m3-fix-candidate-1`（标签对象 `7a6dd139433903f06524d350fae88a59e32c8a37`）→ 提交 `8e1d3be6080655685e24f445d73f9fc70c262551`（父 `e527125`，前置修复提交 `1d509cf`） |
| 前置基线 | `rag-bge-accepted` → `64a896047049535ac77b0a51d5df9de812872a54`（RAG 候选-2 复评通过点） |
| 依据 | `docs/reviews/fresh-eval-001.md`、`docs/reviews/fresh-eval-fix-plan-001.md`、Lead-2 task-14 派单（2026-12-20） |
| 变更规模 | 21 个文件，+2083 / -127（`e527125..8e1d3be`）；新增 2 个回归测试文件（1476 行） |
| 结论 | **通过**（P0=0、P1=0；P2 非阻塞发现 3 条；无阻塞项）。本报告为候选评审结论，最终签收由 Lead-2 与用户确认。 |

▎军令状：只对证据交账。以下所有数字来自 evaluator-2 本轮亲自运行的门禁与自建探针；Lead-2 门禁数字仅作对照，不作为通过依据。未运行项一律写「未验收」。

## 1. 基线核对与独立门禁（evaluator-2 亲自执行）

- 基线只读核对：`git rev-parse HEAD` = `8e1d3be6080655685e24f445d73f9fc70c262551`；`git cat-file -t m3-fix-candidate-1` = `tag`；`git rev-parse m3-fix-candidate-1^{}` = `8e1d3be…`；起始工作树 clean。评审全程未改业务代码/测试/配置/Prompt/README/pyproject，仅新增本报告；临时探针与输出在 `data/_eval_m3fix_tmp/`（gitignored，已清理）。
- 环境隔离：所有探针/子进程显式清空 `LLM_*`、`MILVUS_URI`、`MINIO_*`、`REDIS_URL`、`BGE_*`、`EMBEDDING_DEVICE` 等变量，临时目录指到仓库内；未读取 `.env`。
- 独立门禁（后台脚本 `data/_eval_m3fix_tmp/run_gate.sh`，exit 0）：

| 门禁 | 实际输出 |
| --- | --- |
| compileall | rc=0 |
| 全量 ×2 | `571 passed, 1 warning`（156.64s）/ `571 passed, 1 warning`（159.83s） |
| m0_contract | `322 passed, 249 deselected`（49.52s） |
| m1_contract | `86 passed, 485 deselected, 1 warning`（17.79s） |
| m2_contract | `63 passed, 508 deselected`（55.00s） |
| m3_contract | `11 passed, 560 deselected`（7.12s） |
| RAG 四文件 | `43 passed`（4.18s） |
| fresh 回归 | `58 passed`（42.00s：`test_fresh_eval_fixes.py` 51 + `test_fresh_eval_api_concurrency.py` 7） |
| golden strict | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` |
| check_docs | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）` |
| diffcheck | `git diff --check e527125..8e1d3be` rc=0 |
| 修后 git status | clean（仅 gitignored 的临时目录） |

- 测试 diff 完整性：无删除测试文件；新增 `tests/test_fresh_eval_api_concurrency.py` 528 行、`tests/test_fresh_eval_fixes.py` 948 行；修改的 4 个既有测试文件仅为 prompt 版本断言（`question-supplement@v0.2`）+ `test_m2_cli.py` 子进程环境隔离（+9 行），未放宽既有断言。

## 2. 证据矩阵（断言 → 代码/产物 → 方法 → 实际观察 → 结论）

| 规则来源 | 对应文件/产物 | 验证方法 | 实际观察结果 | 结论 |
| --- | --- | --- | --- | --- |
| plan §1 基线/前置门 | tag/commit/工作树 | git 只读命令 | tag 对象与提交一致；起始/结束工作树 clean | 通过 |
| plan §10 离线门禁 | pytest / 脚本 | 亲自运行（见 §1） | 571×2、m0 322/m1 86/m2 63/m3 11、RAG 43、fresh 58、golden/check_docs/diffcheck 全过 | 通过 |
| plan §2.2 C-01~C-08 并发修复契约 | `app/core/db.py:543-552,564,742,883-933`；`app/engine/service.py:92-112,170-228,230-327`；`app/api/app.py:621-640,682,932-966,1213-1245` | 代码走查 + 并发探针佐证 | `BusinessStore` 所有写方法套 `_serialized_write`（`asyncio.Lock`）；`transition_reject`/`save_question_set` 在锁内事务，异常 `if self._conn.in_transaction: rollback`，`IntegrityError` 回读判幂等/抛 `QuestionSetImmutableError`；`ScreeningEngine` 按 `(application_id, run_version)` 用可重入 `_RunGuard`，`start`/`resume`/`record_awaiting_hr_run` 均持锁；决策路由在 `run_guard` 内完成 `resume` + `record_awaiting_hr_run`；锁序 engine→store；`close()` 清空 `_run_guards`；文档注明 asyncio.Lock 仅单进程有效；500 对外固定文案 + `trace_id`，`_safe_message` 仅进日志 | 通过 |
| plan §2.3 A1 并发驳回×2 | `probe_a_result.json` A1 | 20 轮并发 POST `/api/decisions` 驳回 | 20 轮响应码全为 `[200, 409]`；每轮不变量 `all_pass`（v1 rejected_by_hr、v2 恰 1 行 awaiting_hr、active_run_version=2、hr_decisions 1、outbox rerun_requested 1、v2 parent=screen:<app>:v1）；0 个 500 | 通过 |
| plan §2.3 A2 并发通过×2 | `probe_a_result.json` A2 | 20 轮并发 POST `/api/decisions` 通过（计数 provider） | 20 轮响应码全为 `[200, 409]`；`provider.calls` 每轮增量 = 1（`single_approve_llm_delta=1`）；question_sets 恰 1 行 locked；outbox final_completed 1；v1 completed | 通过 |
| plan §2.3 A3 交叉/待定/重放/通过方获胜 | `probe_a_result.json` A3 + `probe_extra2_result.json` A3 | 20 轮 REJECT+APPROVE 同发；5 轮 APPROVE+PENDING；3 轮同 decision_id 重放；5 轮交叉并发强制覆盖 approve 获胜分支 | 20 轮交叉码全 `[200, 409]`，本轮分支 reject 20/approve 0，DB 自洽；待定 5 轮 `[200,409]` 且最终 completed；重放 3 轮 `[200,409]`；approve 获胜 5 轮码全 `[200, 409]`，v1 completed、v2 0 行、locked_qs 1、outbox final_completed 1、hr 通过 1；无半新半旧/无 500/无死锁 | 通过 |
| plan §2.3 A4/A5/A6 | `probe_a_result.json` | 顺序重复与终态不同决策；Store 层 20 轮并发（含不同内容同 id）；跨申请 + 长 LLM 等待 | A4：顺序重复/通过后驳回/驳回后重复/驳回 v1 上通过均 409，`llm_unchanged_on_repeat=true`；A5：20 轮 `errors=0`、`different_content_race {ok:1, immutable:1}`、`post_write_read=ok`；A6：跨申请 `[200,200]`；长 LLM 等待 `[200,409]`、耗时 0.25s、`llm_delta=1`、无死锁 | 通过 |
| plan §2.3 A7 500 脱敏 | `app/api/app.py:682`；`probe_a_result.json` A7 | 注入异常触发 500，检查响应与日志 | 500 `INTERNAL_ERROR`，`message="服务内部错误，请稍后重试（trace_id=eval-trace-500）"`；`leaked=[]`（无 SQLite/表名/异常原文）；服务端日志含 trace_id 与异常类型（未吞日志） | 通过 |
| plan §3.2 B1~B9 F-03 | `app/engine/interview_service.py:915-1105`；`probe_b_result.json` B | 带/不带 `turn_no` 重放、非法/跳号、终态 awaiting_hr、`/end` 重复、3 轮并发同文重放、消息唯一 | B1 `[200,200]`、`already_processed [false,true]`、重放 LLM 增量 0、消息不变；B5 `0/-1/true/1.5/"1"` 全 422 `INVALID_TURN_NO`，跳号 409 `TURN_NO_MISMATCH`；B6 awaiting_hr 同内容 200 `already_processed=true`、不同 409 `INTERVIEW_AWAITING_HR`；B2/B3/B4 轮次 1→重放不前进→新回答到 2，LLM 增量 4/0/4，无重复消息行；B7 `/end` 两次 200、行完全一致、重复 LLM 增量 0；B8 3 轮并发均 `[200,200]`、`llm_delta=4`、`already [false,true]`、消息各 2 条；B9 消息唯一性 true | 通过 |
| plan §3.2 B4b/B6 + 补充探针 | `app/engine/interview_service.py:963-995,1090`；`probe_extra2_result.json` | A,B,A,A 非紧邻同文；正常回答到 awaiting_hr→HR 通过→completed 后带/不带 `turn_no` 重放；`/end`→through→completed 后重放第 1 轮回答 | B4b：turn_no 1,2,3,3（第 4 次 `already_processed=true`、LLM 增量 0、无重复消息）；B6a（12 轮回答 + HR 通过 completed）：不带/带 `turn_no` 同内容均 200 `already_processed=true`、不同回答 409 `INTERVIEW_ALREADY_COMPLETED`、LLM 增量 0、行不变；B6b（`/end` + HR 通过 completed）：重放第 1 轮回答不带 `turn_no` → **409 `INTERVIEW_ALREADY_COMPLETED`**（带 `turn_no=1` → 200 `already_processed=true`；不同回答 409；LLM 增量 0、行不变）→ 见 P2-1 | 通过（附 P2-1） |
| plan §4 C1~C5 F-04 | `app/engine/graph.py:762-786,824-891`；`probe_c_result.json` | 第 1 次蓝军置 0 分强制触发复评、第 2 次抛 `LLM_TEST_FAIL`；对照复评后仍超阈/正常收敛/首轮失败 | 二次失败：`triggered=true, resolved=false, re_evaluated=true, reflection_unresolved=true`；flags 含 `blue_team_failed:LLM_TEST_FAIL:第 2 次蓝军复核失败…`、`optional_dim_zeroed:d09`、`reflection_triggered`、`reflection_unresolved`；create/snap/API/DB 四处相同；蓝军调用 2 次、不触发第三次；C5a `triggered=true,resolved=false,re_evaluated=true`；C5b `triggered=false,resolved=true,re_evaluated=false` 无 unresolved；C3 首轮失败 `triggered=false,resolved=true,re_evaluated=false`、保留 `blue_team_failed:…第 1 次…`、蓝军调用 1 次 | 通过 |
| plan §5 D1~D5 F-05 | `app/api/app.py:834-927`；`probe_b_result.json` D | 后缀/去重顺序；>20MB 直接 handler 流计数 + HTTP 413；404/重复/临时目录；并发同内容 | D1：`.txt` 201；同字节 `.exe` 415 `UNSUPPORTED_FILE_TYPE`；新 `.exe` 415；再传 `.txt` 200 `idempotent=true`；doc 行 1。D2：请求流 22021120B，`read_calls=21`、`max_read_size=1048576`、`bytes_returned=22020096`，21 次分块即抛 413 `FILE_TOO_LARGE`（无临时目录、doc 行不变）；HTTP 21MB 413 耗时 31ms、无上传目录残留。D4：.md 201、重复 200 `idempotent=true`、缺 job 404、临时目录清空。D5：并发同字节 `[201,201]`、`doc_rows_for_sha=1`、`new_docs=1`、`idempotent_flags=[false,false]` → 见 P2-3 | 通过（附 P2-3） |
| plan §6 E1~E6 F-06 | `app/skills/scenario1.py:288-358,360-420`；`probe_efg_result.json` E | 31 条表驱动边界 + 端到端画像回验（伪造/合法/0 年伪造） | 15 条 false + 16 条 true 全部命中，`mismatches=[]`；伪造年份 quote：`years=null` 且 `unverified` 含 years、`rejected` 含 years；合法「5 年经验」：`years=5.0`、`unverified=[]`；0 年伪造「2020 年本科」→ `years=null` 拒绝；符号 `_YEARS_MENTION_RE`/`_parse_cn_number`/`_years_mentions` 边界实现存在 | 通过 |
| plan §7 F1~F5 F-07 | `app/engine/graph.py:1250,1352`；`prompts/question-supplement.jinja2:6,8,13,40-41,58`；`app/skills/scenario1.py:831`；`app/services/validators.py:272-277`；`probe_efg_result.json` F | 图内补题 payload/prompt/审计；模板措辞核对；重复旧题干拦截；正常首轮回归 | F1/F2/F5：首轮 draft `previous_questions` 不存在；补题 1 次且 `previous_count=10`、带 id+question、prompt 含旧题干；locked `question-supplement@v0.2`、`version=2`；模板含「整份重出」「previous_questions」「完全相同不得重复」「不得重复已出过题干」等，无「并入或替换上一轮题单」；正常首轮 `question-gen@v0.1`、补题 0、locked；F3/F4：重复旧题干被拒（errors：`重复题：r2-q8/r2-q9/r2-q10 与上一轮题单题干完全相同`），补题 2 轮耗尽 → `unqualified` 入库、每轮均携带上一轮题单 → 附 P2-2 措辞张力 | 通过（附 P2-2） |
| plan §8 G1~G6 F-08 | `app/services/validators.py:228-277`；`probe_efg_result.json` G | 伪造 map / 真实覆盖 / 部分覆盖 / 陈旧 map / 伪声明 / 其它校验 / 集成 | G0 通过；G1 伪造 map：`passed=false`、`gap_missing=["skill:redis"]`、errors 含不一致 + `高危 gap 未覆盖`；G2 真实覆盖 `passed=true`；G3 部分覆盖 `passed=false, gap_missing=["g2"]`；G4a 陈旧 map `passed=false`（仅不一致）；G4b 伪声明 `passed=false`、3 条错误；G5 套内重复（相似度 1.00 ≥0.85）、must_have 缺失、难度配额不符、重复旧题干、证据白名单越界均被拒；G6 重算覆盖与 target_gaps 一致 | 通过 |
| plan §9 H1 CLI 跟随 LLM_MODE | `app/cli.py:70-81,149,366,555`；`probe_h_result.json` H1 | 静态扫描 + `_create_provider` 工厂 + CLI 子进程 | CLI 无字面 `MockProvider()` 调用，`_create_provider` 3 处调用；`LLM_MODE=real` 返回 `OpenAICompatibleProvider`、`mode=real`（非 Mock）；无 Key 抛 `ProviderConfigError`（消息含 Key 缺失、禁止静默回退）；`LLM_MODE=mock` 返回 `MockProvider`；CLI real 无 Key exit 1、无 `mode: mock`；CLI mock demo exit 0、`ok=true, mode=mock` | 通过 |
| plan §9 H2 step_runs mode 口径 | `app/engine/step_recorder.py:390,462,495`；`app/engine/interview_graph.py:1231,1382-1385,1527,1539`；`probe_h_result.json` H2 | 离线桩 provider 下 real/mock 各跑场景一+场景二，读 step_runs/报告 DB+API | screen real 12 个节点全 `real`、mock 全 `mock`；interview real 18 条 step 全 `real`、mock 全 `mock`；real 报告 DB/API 的 `mode`、`prompt_meta.compose.mode`、`prompt_meta.evaluate.mode` 均 `real`，mock 均 `mock` | 通过 |
| plan §10 前端/API additive | `web/package.json`、`web/src/api/types.ts`、`web/src/views/InterviewRoomView.vue:782` | `npm run typecheck` / `npm run build`（outDir 指向临时目录）+ 静态调用点 | typecheck rc=0；vite build rc=0（3.68s）；类型 `turn_no?: number`、`already_processed?: boolean` 存在；前端已处理 `already_processed`；前端文件未改动；API 仅 additive | 通过 |
| plan §10 浏览器 E2E/视觉 | — | 本轮未运行真实 Chromium E2E（无 UI 改动；未重跑） | 未运行 → 不宣称通过 | 未验收 |
| task-14 说明（Lead-2） | 文档/回归 | 静态+门禁 | README:367/375/390 已写入新口径；RAG 43 项、m0-m3 计数保持；`MODULE_DESIGN.md`/`PROJECT_PLAN.md` 旧口径已在 task-16 后修正（`hybrid_search`/Chroma 仅以否定口径出现） | 通过 |

## 3. 非阻塞发现（P2）

1. **P2-1（F-03 边缘口径）`/end` 提前结束路径后 completed 终态的省略 `turn_no` 重放返回 409**。证据：`probe_extra2_result.json` B6b——`/api/interviews/{id}/answers` 第 1 轮后 `/end`，HR 通过→completed，再发第 1 轮原回答不带 `turn_no` → `409 INTERVIEW_ALREADY_COMPLETED`（带 `turn_no=1` 则 200 `already_processed=true`；无 500、LLM 增量 0、行不变）。根因：`app/engine/interview_service.py:967-978` 省略 `turn_no` 仅匹配「最新已处理轮次」；`/end` 以合成回答（`app/api/app.py:1424-1435`）追加为最新轮，因此更早的第 1 轮回答不再「紧邻」。正常回答到 awaiting_hr→HR 通过→completed 的终态重放（B6a）带/不带 `turn_no` 均 200 幂等、不同回答 409，符合契约。README:390「终态同内容重放（带/不带 `turn_no`）幂等返回」在 `/end` 场景存在措辞张力。建议（非阻塞）：README 明确「同内容指紧邻最近已处理回答」，或实现按最近候选人回答（排除 early-end 合成轮）匹配；核心 F-03 修复与错误 code 有效。
2. **P2-2（F-07 模板措辞张力）补题模板「可保留或优化 / 若保留旧题，只在完整题单中出现一次」与 validator 的「与旧题完全相同题干禁止」并置**。证据：`prompts/question-supplement.jinja2:13,40` 与 `app/services/validators.py:272-277`；探针 F3 显示补题若输出与旧题完全相同的题干会被拒（`重复题：r2-q8/r2-q9/r2-q10 与上一轮题单题干完全相同`）并消耗补题轮次直至 `unqualified`。确定性判重与 fail-closed 正确（探针 F1/F2/F3/F4 通过），但真实 LLM 可能因「可保留」措辞原样抄回旧题干而被拒。建议（非阻塞，下一批或文档任务）：模板统一为「保留考察意图须改写题干，不得原样复用旧题干」。
3. **P2-3（F-05 并发同内容上传响应幂等标志）**。证据：`probe_b_result.json` D5——2 路并发上传相同字节 `.txt`：响应码 `[201, 201]`、`idempotent_flags=[false,false]`，但 `documents` 按 sha 仅 1 行、`new_docs=1`、无 500；串行重复上传返回 200 `idempotent=true`。属 `app/api/app.py:872-884` 查重与 `save_document` 之间的并发窗口，数据完整性成立，仅并发响应未标幂等。建议（非阻塞）：`save_document` 冲突时回读并按已存在返回 200 `idempotent=true`。

## 4. 未验收边界（本轮未运行/不可在本轮证明，不得据此宣称通过）

- 真实 LLM 全链路（真实外部 LLM API）与 CLI `LLM_MODE=real` 的联网端到端：H1 仅以静态扫描 + `_create_provider` 工厂 + 缺 Key fail-closed + `LLM_MODE=mock` CLI 实跑验证；H2 用离线桩 provider 验证 mode 口径。真实 LLM 下的补题/复评质量、费用与延迟未验收。
- 真实外部服务：飞书通知、云端对象存储、Redis 缓存、生产数据链路；本轮未触碰。
- 多进程/多 worker 并发：`asyncio.Lock`/`_write_lock` 仅在单进程事件循环有效；DB 唯一键/CAS/锁内事务为兜底，未做多进程并发实测（代码注释与 README 已声明单进程口径）。
- 浏览器 E2E/视觉/移动端：本轮无前端改动，`web` typecheck/build 通过，但未重跑 Chromium E2E 与截图；UI 视觉/响应式未验收。
- 真 GPU/CUDA、真实 Milvus/BGE 大规模语料与性能 SLA（归 task-16/RAG 范围，本候选未改 RAG 代码；RAG 43 项回归通过）。
- 生产部署、压测、高负载长时间稳定性未验收。

## 5. 结论与建议

- **结论：通过（P0=0、P1=0；3 条 P2 非阻塞发现；候选结论，最终由 Lead-2/用户确认）。**
- fresh-eval-001 F-01~F-08 全部按 `fresh-eval-fix-plan-001.md` 断言关闭：并发驳回/通过/交叉/通过方获胜 0 个 500、DB 不变量成立、并发通过 LLM 调用不翻倍；500 响应不泄露内部异常；`turn_no` 省略与带值重放幂等；蓝军复评二次失败保留审计双旗标且四处一致；上传后缀先于去重、20MB 流式限长在读入中生效；年限证据无纯子串误配；补题携带上一轮题单并由代码层拦截重复旧题干；gap 覆盖按 `target_gaps` 重算；CLI 跟随 `LLM_MODE=real`、step_runs/报告的 mode 口径统一。
- 建议 Lead-2 按流程完成签收/交付用户验收；P2-1/P2-2 可记入后续文档/措辞清理任务，P2-3 可记入并发幂等改进项，均不阻塞本轮。M4 仍按用户既有指令暂缓，除非用户另行放行。
- 评审过程未改业务代码/测试/配置/Prompt/README；临时探针与日志存放于 gitignored 的 `data/_eval_m3fix_tmp/`，评审完成后已删除；本次仅新增本报告。
