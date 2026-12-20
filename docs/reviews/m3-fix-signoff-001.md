# M3 修复批次签收记录（fresh-eval-001 F-01~F-08 + CLI real + step_runs mode）

| 项 | 内容 |
| --- | --- |
| 记录角色 | Lead-2（候选签收与交付用户验收前内部签收） |
| 日期 | 2026-12-20 |
| 代码基线 | 附注标签 `m3-fix-candidate-1`（标签对象 `7a6dd139433903f06524d350fae88a59e32c8a37`）→ 提交 `8e1d3be6080655685e24f445d73f9fc70c262551`（父 `e527125`，含 `1d509cf` + `8e1d3be`） |
| 前置基线 | `rag-bge-accepted` → `64a896047049535ac77b0a51d5df9de812872a54`（RAG 候选-2 复评通过点） |
| 变更范围 | `e527125..8e1d3be`：21 个文件，+2083 / -127（fresh-eval F-01~F-08、F-P2 伴随项、CLI 跟随 `LLM_MODE=real`、`step_runs` 节点 `mode` 口径统一；`question-supplement` Prompt v0.1→v0.2；新增并发/修复回归测试 2 文件 1476 行） |
| 独立复评 | `docs/reviews/m3-fix-review-001.md`（evaluator-2，2026-12-20）：**通过**，P0=0、P1=0、P2 非阻塞 3 条 |
| 内部签收结论 | **通过**（依据 `docs/reviews/fresh-eval-001.md`、`docs/reviews/fresh-eval-fix-plan-001.md`、`docs/reviews/m3-fix-review-001.md`；P2 记入后续改进，不阻塞本轮） |
| 用户验收 | 待用户验收（按用户 m01731 指令，M4 暂缓） |

## 1. 范围与关闭项

- **F-01 / F-02（P1，并发 HR 驳回/通过 500）**：`ScreeningEngine.run_guard(application_id, run_version)` 可重入单进程锁 + `BusinessStore._write_lock` 串行写 + `BEGIN IMMEDIATE`/回滚；`save_question_set` 捕获唯一约束冲突回滚重读（同内容幂等/异内容 `QuestionSetImmutableError` → API 409）；API 对外 500 固定 `INTERNAL_ERROR` 文案 + `trace_id`，内部细节仅进日志。并发驳回/通过/交叉/重放/跨申请 20 轮级探针 0 个 500、DB 自洽（`hr_decisions` 1 行、驳回 v1 `rejected_by_hr` + v2 `awaiting_hr` 各 1 行、通过题单恰 1 行 `locked`、LLM 调用不翻倍）。
- **F-03（P1，省略 `turn_no` 重试推进下一轮）**：`InterviewAnswerIn.turn_no` 允许省略；省略时仅「与最近已处理候选人回答紧邻同文」判重放（200 `already_processed=true`，不推进/不写消息/LLM 增量 0）；带 `turn_no` 语义不变；并发同文只推进一轮。
- **F-04（P1，蓝军二次失败覆盖 reflection / 丢 flag）**：二次失败保留 `triggered=true`/`resolved=false`/`reflection_unresolved=true`/`re_evaluated=true`，`blue_team_failed:*` 与 `reflection_unresolved` 同时进入 evidence flags / `MatchReport.flags` / report JSON / API，四处一致；首轮失败语义保持。
- **F-05（P1，上传去重先于后缀校验 + 整文件读内存）**：`upload_resume` 顺序改为 `job` 404 → 后缀 415 `UNSUPPORTED_FILE_TYPE` → 分块流式累计限长（>20MB 立即 413 `FILE_TOO_LARGE`，不落盘/不写库/不残留临时目录）→ sha256 去重 → 解析。
- **F-06（P2，`_years_quote_matches` 纯子串）**：改为数字 + 「年」 + 工作/经验语境正则（阿拉伯与中文数字），排除年份 token 与裸子串误命中；表驱动正负例 + 端到端画像回验通过。
- **F-07（P2，补题缺上一轮题单）**：`question-supplement` 升 v0.2，prompt/payload/manifest 带 `previous_questions`（旧题 id+题干）；图内 `round_no>0` 接线，代码层对照上一轮题干归一化/Jaccard 判重，重复必拦并写 `validation_errors`；补题耗尽落 `unqualified` 不静默合并；round 0 不带旧题单。
- **F-08（P2，`validate_question_set` 信任 `coverage_json.gaps`）**：按 `questions[*].target_gaps` 与 `required_gaps` 重算覆盖，`coverage_json.gaps` 仅作对照/不一致报错，伪造 map 永不通过。
- **H1（CLI 跟随 `LLM_MODE=real`）**：`demo`/`screen`/`interview` 统一 `create_provider_from_settings`；real 缺 key 中文报错非零退出、不静默回退 Mock；无残留硬编码 `MockProvider()`。
- **H2（`step_runs` 节点 mode 口径统一）**：记录器/图/报告统一取 `provider.mode`；离线桩 provider 实测 real 全链 `step_runs` 与报告 mode 一致、mock 全 mock。
- **测试语义更新**：`tests/test_prompts_m1.py`、`tests/test_m1_prompt_wiring.py`、`tests/test_skills.py` 仅把补题 Prompt 版本断言 v0.1→v0.2；`tests/test_m2_cli.py` 增 CLI real 分支用例（子进程环境隔离），未放宽其它既有断言。

## 2. 证据矩阵（门禁与独立探针）

| 规则来源 | 对应文件/产物 | 验证方法 | 实际观察结果 | 结论 |
| --- | --- | --- | --- | --- |
| `fresh-eval-fix-plan-001.md` §10 全量回归 | 全仓 | Lead-2 与 evaluator-2 各自复跑 `.venv/Scripts/python.exe -m pytest -o addopts="" -q` | 571 passed ×2（Lead：175.18s / 153.46s；eval：156.64s / 159.83s），0 failed / 0 skip | 通过 |
| 契约标记回归 | `tests/` | `pytest -m m0_contract|m1_contract|m2_contract|m3_contract`；RAG 四文件；fresh 回归 | m0 322 / m1 86 / m2 63 / m3 11；RAG 43（eval）/30（Lead）；fresh 58（51 fixes + 7 concurrency） | 通过 |
| §10 确定性/文档门 | `scripts/validate_golden.py`、`scripts/check_docs_consistency.py` | `--strict` 与文档一致性脚本；`git diff --check` | golden strict PASSED（3 JD/36 resumes/categories 11/11/injections=2/pii 0/errors 0）；check_docs PASS；diff --check rc0 | 通过 |
| F-01/F-02 A1~A7 | `app/engine/service.py`、`app/core/db.py`、`app/api/app.py` | 独立并发探针（20 轮驳回/通过/交叉/重放/跨申请；500 注入） | 全 `[200,409]`、DB 不变量全过、LLM 增量不翻倍、500 固定文案+trace_id 且 `leaked=[]`；Lead 13/13 探针与 evaluator-2 探针一致 | 通过 |
| F-03 B1~B9 | `app/engine/interview_service.py` | 省略/带 `turn_no` 重放、非法/跳号、3 轮并发同文 | 重放 200 `already_processed=true`、LLM/消息不增；非法 0/-1/true/1.5/"1" 422 `INVALID_TURN_NO`；跳号 409；并发只推进一轮（附 P2-1） | 通过 |
| F-04 C1~C5 | `app/engine/graph.py` | 二次蓝军失败桩；首轮失败/收敛对照 | 二次失败双旗标 + `reflection_unresolved` 保留且四处一致；首轮失败旧语义保持 | 通过 |
| F-05 D1~D5 | `app/api/app.py` | 后缀/流式 21 次读/HTTP 21MB/重复/并发 | `.exe` 415 不落库；21 次 1MB 读即 413 不落盘不写库；串行重复 200 幂等（附 P2-3） | 通过 |
| F-06 E1~E6 | `app/skills/scenario1.py` | 31 条表驱动 + 端到端画像回验 | 15 false / 16 true 全命中；伪造/0 年伪造 `years=null` 拒绝；合法 5 年 `years=5.0` | 通过 |
| F-07 F1~F5 | `graph.py`、`scenario1.py`、`validators.py`、`question-supplement.jinja2` | 图内 payload/prompt/审计；重复旧题干桩 | 补题携带 10 条旧题；重复旧题干被拒且 2 轮耗尽 `unqualified` 无 locked；首轮 `question-gen@v0.1` 正常（附 P2-2） | 通过 |
| F-08 G1~G6 | `app/services/validators.py` | 伪造/真实/部分/陈旧/伪声明/其它校验/集成 | G1 伪造 map `passed=false` + `高危 gap 未覆盖`；G2/G3/G4/G5/G6 均符合 | 通过 |
| H1/H2 | `app/cli.py`、`app/engine/step_recorder.py`、`interview_graph.py` | 静态扫描 + 工厂 + 子进程 CLI（离线桩，不联网） | CLI 无字面 `MockProvider()`；real 缺 key exit 1 `ProviderConfigError`；mock exit 0 mode=mock；step_runs/报告 real 全 real、mock 全 mock | 通过 |
| §10 前端/API additive | `web/` | `npm run typecheck` / `npm run build`（临时 outDir）+ 静态调用点 | typecheck rc0；vite build rc0（3.68s）；类型含 `turn_no?`/`already_processed?`；无前端文件改动 | 通过 |
| 工作树与卫生 | `git status` | 评审前后核对；临时目录清理 | 评审仅新增 `docs/reviews/m3-fix-review-001.md`；`data/_eval_m3fix_tmp/` 已删；无业务/测试/配置脏改；未 push / 未改 tag / 未改 history | 通过 |

## 3. 非阻塞发现（P2，不阻塞签收）

1. **P2-1（F-03 边缘口径）**：`/end` 提前结束后 HR 通过→`completed`，再重放第 1 轮回答且不带 `turn_no` → `409 INTERVIEW_ALREADY_COMPLETED`（带 `turn_no=1` 返回 200 `already_processed=true`）；根因是 `/end` 合成回答成为最新已处理轮，省略 `turn_no` 仅匹配紧邻最近回答。正常回答路径终态重放均幂等。README:390 措辞需澄清或按候选人回答排除 early-end 合成轮；无 500/LLM 增量/状态变化。
2. **P2-2（F-07 模板措辞）**：补题模板 v0.2 的「可保留或优化 / 若保留旧题只出现一次」与 validator 禁止原样重复旧题干存在张力，真实 LLM 可能原样保留旧题而被拒；建议统一为「保留考察意图须改写题干」。
3. **P2-3（F-05 并发上传幂等标志）**：2 路并发上传同字节返回 `[201,201]`/`idempotent=false`，DB 按 sha 仅 1 行、无 500；串行重复仍 200 幂等。建议 `save_document` 冲突回读返回幂等。

以上三项与 `docs/reviews/rag-bge-decisions-001.md` 中未修微瑕一并记入后续文档/并发幂等改进批次，本轮不扩范围。

## 4. 未验收边界

- 真实 LLM 全链路与 CLI `LLM_MODE=real` 联网端到端（本轮 H1/H2 使用离线桩/静态扫描，不联网、不读 `.env`；真实 LLM 质量/费用/延迟未验收）。
- 真实外部服务：飞书通知、云端对象存储、Redis 生产链路（RAG 真实 BGE-M3/重排与本地 Milvus 已在 `rag-bge-review-002.md` 口径验收；飞书 Bot 属 M4 未开始）。
- 多进程/多 worker 并发（`asyncio.Lock`/`_write_lock` 仅单进程事件循环有效；DB 唯一键/事务为兜底，未做多进程实测）。
- 浏览器 E2E/视觉/移动端（本轮无 UI 改动，`web` typecheck/build 通过但未重跑 Chromium E2E；M3 视觉验收以 `m3-review-002.md` 为准）。
- 真 GPU/CUDA、大规模语料与性能 SLA、生产部署压测、真实用户可用性验收。

## 5. 签收决定与标签

- 采纳 `docs/reviews/m3-fix-review-001.md` 结论：**通过**（P0=0、P1=0、P2=3 条非阻塞）；代码基线冻结为 `m3-fix-candidate-1` → `8e1d3be`。
- 本签收记录单独提交；附注标签 `m3-fix-accepted` 指向包含本记录的签收提交（旧标签 `m1-accepted`、`m2-accepted`、`m3-accepted`、`m3-candidate-2`、`rag-bge-accepted` 均不移动）。
- **M3 用户验收基线**：`8e1d3be`（含 M3 工作台 + RAG 真实 BGE-M3/重排 + fresh-eval 修复）；待用户验收通过后才启 M4（按用户 m01731 指令当前暂缓）。未经用户明确确认不 push。
