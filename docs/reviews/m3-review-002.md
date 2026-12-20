# M3 候选-2 独立复评报告（m3-review-002）

- 评审对象：`m3-candidate-2`（annotated tag 对象 `b494ac2c3791eade7e499038e39974927d0b7e94` → commit `56201d28bc9294b22c33b6142d899af54e42530f`，父 `5643b0a`）
- 评审依据：`docs/reviews/m3-acceptance-eval-plan-001.md`（38 条 P0 + PI-01..10）、`docs/reviews/m3-acceptance-decisions-001.md`（D-M3-01..06）、`docs/reviews/m3-review-001.md`、Lead 裁决 `R-M3-01..04`（commit `5643b0a`）
- 评审日期：2026-12-20
- 评审方式：候选-2 窄复评（4 项阻塞修复 + P0-M3-19 复验 + delta 全量检查 + 硬门槛独立复跑 + 抽样回归）；不采信 coder/Lead 自报，以下数字均为 evaluator 独立实跑。

## 1. 结论

**通过（P0 阻塞 0）· 建议签收 M3 candidate-2 · 允许进入 M4。**

- 候选-1 的 5 条未通过项（P0-M3-14、P0-M3-15、P0-M3-16、P0-M3-18、P0-M3-19）在候选-2 全部验证通过；P0 矩阵 **38/38 通过**（其余 33 条沿用候选-1 独立证据 + 候选-2 抽样回归）。
- 独立 API/DB 探针 **72/72 PASS**；独立真实浏览器探针 **95/95 PASS、FAIL=0**（14 张独立截图，7+ 张人工读图）；独立静态/G-1 检查通过；硬门槛全绿（full 482×2、m3_contract 11、coverage 87.18%/73.23%）。
- 遗留 P1/P2 均不阻塞（见 §7）；未验收边界沿用计划 §9（见 §8）。
- 建议 Lead 复核后归档本报告并写 `m3-signoff-001.md`、打 `m3-accepted`（代码基线 `m3-candidate-2`→`56201d2`）；如 Lead 要求“E2E runner fail-fast 追加提交”纳入候选，需先补交并重验基线（见 §8 备注）。

## 2. 候选-2 delta 与基线核对

- HEAD=`56201d28bc9294b22c33b6142d899af54e42530f`；`m3-candidate-2^{commit}` 同 HEAD；`git cat-file -t m3-candidate-2`=`tag`；开评前工作树 clean。
- 候选-1 基线 `m3-candidate`→`6eb3fb3` 未动；评审历史链：`7199943`（候选-1 报告）→`5643b0a`（R-M3-01..04 裁决）→`56201d2`（候选-2 修复）。
- `git diff 5643b0a..56201d2` 仅 7 文件、全在授权实现域：`README.md`、`app/api/app.py`（+4，awaiting_hr 行投影）、`app/engine/service.py`（+42，`record_awaiting_hr_run` 幂等 upsert）、`app/engine/graph.py`（HR 决策 operator 透传 + `_record_screening_feedback` 写 `decision_feedback`）、`web/src/views/ReportDetailView.vue`（409 错误持久化 + 无注入文案）、`web/e2e/scenario-one.spec.ts`、新增 `tests/test_m3_screening_visibility.py`（489 行，3 项 `m3_contract`+`integration` 测试）。
- 修复要点（代码核对）：`POST /api/screenings` 与 `POST /api/decisions`（resume 后）均 await `engine.record_awaiting_hr_run(result)`；仅对 `interrupted && hr_gate` 投影 `screening_runs(status=awaiting_hr, job_id, resume_doc_id, total, decision_suggestion)`；`graph.py` 对驳回/通过/淘汰写 `decision_feedback`（`HR_REJECT`/`HR_PASS`/`HR_ELIMINATE`，待定不写），`feedback_id="sfb:"+sha256(f"{application_id}:{run_version}:{decision_id}")[:24]`，`operator` 默认 `hr` 并透传；`ReportDetailView.vue` 的 `load()` 不再清空 `decisionError`，`decision-error`（`role=alert`、`aria-live=assertive`）移出 action 条件块；无命中显示「未检测到提示词注入信号。」。
- **基线备注**：Lead 消息（m06283）称 coder 在 `m3-candidate-2` 上追加 `8779fd2` 给 `web/e2e/server.mjs` 加 fail-fast；实际仓库中 `8779fd2` 不存在（`fatal: Not a valid object name`），`web/e2e/server.mjs` 最后一次改动仍是 `3bba600`，`m3-candidate-2` 仍指向 `56201d2`（仅 tag 对象从旧值变为 `b494ac2`）。该追加项不属于 38 条 P0，**不影响本报告对 `56201d2` 的 P0 结论**；若 Lead 将其作为签收前置，需补交后重验。

## 3. 5 条阻塞项复验（R-M3-01..04 对应）

| 阻塞项 | 独立实测证据（候选-2） | 判定 |
| --- | --- | --- |
| P0-M3-14 上传/筛选可见性 | API：`POST /api/screenings` 201 后 DB `screening_runs` 立即 1 行 `awaiting_hr`（`total=57.1`/`待定`/job/resume links），零 `hr_decisions`/零 `decision_feedback`；列表及 `job_id`/`filename`/`job_title` 过滤均可见；重复 POST 409 不再加行。UI：`/candidates` 显示 `probe2-ui-01` v1 待 HR 决策，4 行排行；未决策前刷新/报告页正常。 | 通过 |
| P0-M3-15 排行与展示 | 排行展示总分行数 4、filename/job_title、待 HR 决策/硬门槛状态与 API/DB 一致；API 列表 total=5 全量含 awaiting；候选-1 的关键词/状态/维度筛选证据在未改动列表代码上沿用。 | 通过 |
| P0-M3-16 报告与无注入文案 | 无注入报告（res-01）显示 `injection-empty`「未检测到提示词注入信号。」且 `injection-alert` 不存在；注入样本 res-06 API `hits=2`、UI `injection-alert` 显示 ×2；11 维/总分/硬门槛/蓝军/学历加分/flag 与 API 对照一致。 | 通过 |
| P0-M3-18 四决策与反馈落库 | UI：待定→驳回 v1（`HR_REJECT` 1 行）→v2→通过（`HR_PASS` 1 行），`decision_feedback` 仅终局写、终局后只读；API：淘汰写 `HR_ELIMINATE`、驳回/通过/淘汰各 1 行且 decision_id/feedback_id/独立 bundle hash 对齐、重放 409 不增、硬门槛 0 行、待定 2 次 0 行；M0 `start` 零写入（5 表全 0）；`record_awaiting_hr_run` 两次幂等单行。 | 通过 |
| P0-M3-19 待定/版本/硬门槛/409 | UI：待定后挂起 banner/历史/列表可见；驳回产生 v2、旧版只读；硬门槛只读无 HR 按钮；对旧版/硬门槛 POST 触发 409，正文（`SCREENING_NOT_ACTIONABLE`：「当前运行不在 HR 决策节点（可能已终局或硬门槛未通过），已刷新最新状态。」；`RUN_READ_ONLY`：「该版本为只读历史版本，请切换到当前版本后再提交决策。」）持续可见 >1.7s + ElMessage toast + 单次 POST + DB 零写入，无虚假成功提示。 | 通过 |

## 4. 38 条 P0 验收矩阵

> 其余 33 条沿用候选-1 独立证据（`m3-review-001.md`：probe_core 109/109、场景一/二独立 Chromium、G-1、截图审计、静态扫描等）；候选-2 仅改动上述 7 文件，并对受影响域做了抽样回归（API 72/72、UI 95/95、full 482、m3 11）。

| P0 | 结果 | 独立证据（候选-2 关键） |
| --- | --- | --- |
| P0-M3-01 | 通过 | HEAD==tag commit `56201d2`、annotated tag、父 `5643b0a`；diff 仅 7 文件全在 `app/tests/web/README`；无 `.env`/dist/node_modules/data 入库；治理文档与历史已有提交未新增。 |
| P0-M3-02 | 通过 | 干净副本 `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm ci` rc0（29s/79 包/0 漏洞）+ `npm run build` rc0（7s，仅 chunk 警告）；`@playwright/test` 精确 1.63.0，无 Tailwind/ECharts。 |
| P0-M3-03 | 通过 | 候选-1 probe_core 109/109（dist 同源托管 `/`、assets、`/api/health` 200、未知 `/api/*` JSON404、无 ACAO）；候选-2 UI 95/95 经同一 FastAPI 托管完成，全部请求同源。 |
| P0-M3-04 | 通过 | probe_core：11 条 SPA 路由刷新 200 同一 HTML；候选-2 UI 深链/report 刷新正常，无异常。 |
| P0-M3-05 | 通过 | probe_core：dist 缺失时 `/` 等 503 中文引导（无 Traceback/绝对路径），assets 404、api health 200；D-M3-03 满足。 |
| P0-M3-06 | 通过 | probe_core：X-Trace-ID 透传；候选-2 UI `all_requests_same_origin` PASS、无外部请求；Mock 下可完成两场景。 |
| P0-M3-07 | 通过 | 真实 Chromium（`browser.version=153.0.8010.12`，缓存 chromium-1243）、非 jsdom；UI 探针 95/95 全程 console.error/pageerror/requestfailed=0、无非预期 4xx/5xx；单次 UI 全流程 <2 分钟（远低于 480s）。 |
| P0-M3-08 | 通过 | docs/assets/m3 23 PNG 全有效、README 引用 23/23；候选-2 独立截图 14 张（`shots/p2-*.png`），人工读图 7+ 张（01/02/07/09/12/13/10 等），画面无空白/溢出。 |
| P0-M3-09 | 通过 | token 计算值验证（primary `#2563eb`、topbar/sidebar 深色渐变、卡片浅色 canvas `#f3f5fb`）；截图确认统一壳层/卡片/状态色，非 Element 默认模板。 |
| P0-M3-10 | 通过 | UI 探针 1280×800、820×1024、768×1024 三档页面 `scrollWidth==clientWidth`、无横向溢出/裁剪。 |
| P0-M3-11 | 通过 | 空态引导、2 个只读接口延迟 loading、500 中文错误无堆栈、重试恢复（`loading_state_*`、`error_500_retry_*`、`empty_*`）；候选-2 UI 全 PASS。 |
| P0-M3-12 | 通过 | `lang=zh-CN`；表单 label/可访问名称齐全；Tab 焦点 outline 可见；对比度采样≥4.5/3；6 导航项逐一点击无死链；无占位文案。 |
| P0-M3-13 | 通过 | 候选-1 浏览器探针：粘贴 JD + 上传 JD 文件解析预填、字段校验、创建/编辑/归档与 DB 对照；候选-2 未改动岗位页，UI 回归正常。 |
| P0-M3-14 | 通过 | 见 §3；`fresh_db_single_awaiting_hr`、`fresh_list_visible`、`fresh_candidate_row_visible`、`fresh_candidates_count_4`；重复上传幂等（3→3 docs，单 run）。 |
| P0-M3-15 | 通过 | 见 §3；排行列与 API/DB 对照、fresh 行状态「待 HR 决策」、`filename`/`job_title` 正确；过滤参数 API 探针 3 项均 200。 |
| P0-M3-16 | 通过 | 见 §3；总分 API 比对 `report_total_matches_api`、注入正/反例、`report_meta_sections_visible`、`hard_gate_report` 只读。 |
| P0-M3-17 | 通过 | 候选-2 UI：d01/d02 两条引用抽屉 quote 逐字匹配、offset `158 – 197（共 39 字符）`、关闭正常；无证据维度不崩溃。 |
| P0-M3-18 | 通过 | 见 §3；UI `ui_feedback_reject`、`ui_feedback_pass`；API 驳回/通过/淘汰/待定/409/硬门槛共 72 项全过。 |
| P0-M3-19 | 通过 | 见 §3；`p409_SCREENING_NOT_ACTIONABLE_*`、`p409_RUN_READ_ONLY_*` 持续可见/toast/单 POST/无 DB 写入；`pending_*`、`hard_gate_no_hr_buttons`。 |
| P0-M3-20 | 通过 | 候选-1：岗位/排行/报告深链刷新恢复、不存在的 application 中文未找到态、前进/后退；候选-2 UI 刷新/返回/404 页。 |
| P0-M3-21 | 通过 | 候选-2 UI：题单锁版徽标、11 行覆盖矩阵、locked/hash/版本；候选-1：校验状态/只读。 |
| P0-M3-22 | 通过 | 候选-2 UI：题卡 5·3·1 锚点、类别/难度筛选、空筛选提示（题单题卡截图已读）；候选-1：字段完整性。 |
| P0-M3-23 | 通过 | 候选-2 UI：JSON 下载捕获可解析（`probe2-ui-01` v2/question set/questions）；候选-1：Markdown 导出非空且含题目内容。 |
| P0-M3-24 | 通过 | 候选-2 UI：`/api/personas` 3 卡（严格/亲切/结构化），版本 1.0.0、role hash、可用状态；创建后 DB `persona_locked=1`、`persona_version=1.0.0`；无 LLM 调用。 |
| P0-M3-25 | 通过 | 候选-2 UI：SSE 回复分块（采样长度 7→…→129 多中间态）、右侧面板阶段/当前题/追问 0/2/覆盖度 2/11/记忆摘要/实时维度分/结束按钮；API 快照一致。 |
| P0-M3-26 | 通过 | 候选-2 UI：6 轮完整流程，轮次 1→6、消息不重复、追问 2 次、`room-awaiting-hr`；API 状态 awaiting_hr。 |
| P0-M3-27 | 通过 | 候选-2 UI：2 轮后 reload 恢复 2/6、答案/回复不丢不重；首连截断到 `id:1.2` 后重连带 `Last-Event-ID: 1.2`，最终回复=DB。 |
| P0-M3-28 | 通过 | 候选-2 UI：面试 B 结束弹窗确认（取消不结束），提前结束后 `report-unexamined` 9 项、d04 等 null/未充分考察、无 0 分伪造；API `unexamined_items` 一致。 |
| P0-M3-29 | 通过 | 候选-2 UI：awaiting_hr 与 completed 报告 6 题组/11 维/沟通分/优势/风险/下一轮/录用建议/未充分考察/人设快照/prompt_meta，与 API 一致；in-progress 409/未知 404 错误页可读。 |
| P0-M3-30 | 通过 | 候选-2 UI：待定（pending_rounds 1 次，不写 feedback，仍可决策）、通过（`HR_FINAL` 写 1 行、completed、只读）、淘汰空/空白阻止并提示、带理由写 `HR_FINAL`；API/DB 一致。 |
| P0-M3-31 | 通过 | 候选-2 UI：面试 C 零消息、消息按 interview 隔离；409/404 中文错误页；空回答 422/UI 阻止（候选-1+候选-2 API 回归）；SSE 错误有可读提示/重试，未伪造成功。 |
| P0-M3-32 | 通过 | 候选-1：`seed_demo --data-dir` 与 env-only 均 rc0、3 docs、local fallback、幂等；候选-2 UI 显示 Mock 徽标、空态含 seed_demo 引导、不写仓库 data/。 |
| P0-M3-33 | 通过 | probe_core：`/api/personas` 统一信封、3 白名单、prompt_hash 64 hex 与独立复算一致、无 prompt/core/密钥、只读零 LLM；候选-2 UI 调用同一接口。 |
| P0-M3-34 | 通过 | 候选-2 API：`/api/screenings` 返回 filename/job_title/job_id/resume_doc_id/status/total/suggestion 等，3 个过滤 + limit 生效、DB 对照、只读；重复 POST 409 不加行。 |
| P0-M3-35 | 通过 | 独立门禁全绿：full 482×2、m0 322、m1 86、m2 63、m3 marker/files 11/11、unit 391、integration 86、e2e 18、redis 9；coverage 7 目录行 7920/9085=87.18%、分支 2210/3018=73.23%；golden strict PASS、check_docs PASS；G-1 18 表/212992/WAL/busy_timeout 5000/reopen 通过。 |
| P0-M3-36 | 通过 | 候选-2 新增行 TODO/FIXME/绝对路径/真实密钥=0；dist 无 sourcemap/密钥；23 PNG 有效；无 dist/node_modules/data 入库；manifest 无新增 yaml（候选-1 扫描 0）；中文注释扫描候选-1 0 命中。 |
| P0-M3-37 | 通过 | `check_docs_consistency.py` PASS（6 文档）；README 保留 M2 签收 `m2-accepted`→`9b33759`、`m2-candidate-3`→`8b8166a`、P0 36/36、full 471、变异 16/16 及历史 88.37%/73.93%；M3 构建/E2E/截图索引/未验收/自测 482/11/87.18%/73.23 口径一致。 |
| P0-M3-38 | 通过 | 候选-2 UI 探针独立 Chromium 全流程：seed→排行/报告→待定/驳回/通过（DB feedback）→题单→面试 6 轮（SSE 分块+refresh+Last-Event-ID）→终评→HR→列表；console/pageerror/requestfailed=0，DB 核对一致，耗时 <480s。 |

## 5. PI-01..10 独立探针结果

| 探针 | 结果 | 证据摘要 |
| --- | --- | --- |
| PI-01 基线/构建/G-1 | 通过 | 7 文件 delta、npm ci 29s/build 7s rc0、G-1 18 表/212992/WAL/5000/reopen；`static_checks.log`。 |
| PI-02 托管/SPA/dist/CORS | 通过 | 候选-1 probe_core 109/109 + 候选-2 UI 同源 95/95；无 ACAO/trace 透传。 |
| PI-03 personas/screenings 契约 | 通过 | candidate-1 probe_core + candidate-2 API 72/72（fresh 行/字段/过滤/DB）。 |
| PI-04 场景一 | 通过 | candidate-2 UI：fresh 排行/报告无注入/证据/409/待定→驳回→通过/feedback；候选-1 上传/淘汰/硬门槛/导出回归。 |
| PI-05 场景二 | 通过 | candidate-2 UI：3 卡/SSE 分块+重连/reload/6 轮/早退/终评/HR 三态+feedback/隔离。 |
| PI-06 设计/a11y/响应式 | 通过 | 计算样式、1280/820/768 无溢出、lang/label/Tab/对比度/导航、7+ 独立截图读图。 |
| PI-07 seed/空态/Mock | 通过 | 候选-1 seed 隔离/幂等 + 候选-2 UI 空态/加载/错误/Mock 徽标。 |
| PI-08 回归/覆盖/文档/卫生 | 通过 | battery TSV 全绿、coverage 87.18/73.23、check_docs/golden PASS、static check 0。 |
| PI-09 截图审计 | 通过 | 23 docs PNG + 14 独立 PNG（真实 Chromium，1280 宽/平板）；README 全引用。 |
| PI-10 负例/对抗 | 通过 | 409 两码持久/toast/单 POST；硬门槛/旧版/重放/重复 POST 无副作用；空理由、空回答、404/409 页、M0 零写入。 |

## 6. 硬门槛（evaluator 独立实跑，2026-12-20）

| 命令/检查 | 结果 | 门槛 | 判定 |
| --- | --- | --- | --- |
| `pytest -q`（full_1 / full_2） | 482 passed / 482 passed（140.88s / 126.20s；1 warning） | ≥471 且不回归 | 通过 |
| `pytest -q -m m0_contract` | 322 passed | ==322 | 通过 |
| `pytest -q -m m1_contract` | 86 passed | ≥86 | 通过 |
| `pytest -q -m m2_contract` | 63 passed | ≥63 | 通过 |
| `pytest -q -m m3_contract` / `tests/test_m3_*.py` | 11 passed / 11 passed | 双通道一致 | 通过 |
| `pytest -q -m unit` / `integration` / `e2e` / `redis_cache` | 391 / 86 / 18 / 9 passed | 391 / ≥75 / ≥18 / ==9 | 通过 |
| `coverage`（7 目录 source） | 行 7920/9085=**87.18%**；分支 2210/3018=**73.23%**；482 passed | 行≥86.98%、分支≥72.67% | 通过 |
| 分目录覆盖 | api 90.28/76.73、core 85.12/70.62、domain 98.54/72.22、engine 90.76/76.58、providers 93.02/81.97、services 77.07/65.93、skills 86.64/74.53 | 记录并监控 | 通过（services 仍偏低，P1） |
| `scripts/validate_golden.py --strict` | 3 JD / 36 resumes / 11 categories / 2 injections / 0 PII / 0 errors | PASS | 通过 |
| `scripts/check_docs_consistency.py` | PASS（6 份文档口径一致，README 本地链接全在） | PASS | 通过 |
| G-1 独立新库 | 18 表 / WAL / busy_timeout=5000 / 212992 bytes / reopen 18 表 | 18 表/可重开/WAL | 通过 |
| 独立 API 探针 | **72/72 PASS** | 全通过 | 通过 |
| 独立浏览器探针 | **95/95 PASS、FAIL=0、14 截图** | 全通过 | 通过 |

## 7. 遗留 P1 / P2

**P1（不阻塞）**
- P1-01  `app/services` 覆盖率仍为 77.07%/65.93%（`knowledge.py` 64.17%/44.57%），低于整体；总门槛达标。
- P1-02  SSE 首轮开始时页面会先短暂显示 POST 返回的完整 fallback 回复，随后再按 chunk 重放；最终内容/DB 一致，不丢不重，属体验/实现细节，建议后续优化（不构成 P0-25 失败）。
- P1-03  基线备注：Lead 通知的 fail-fast 追加提交 `8779fd2` 不在仓库、`m3-candidate-2` 仍指 `56201d2`、`web/e2e/server.mjs` 无该改动；非 P0，请 Lead 签收前核实是否需要补交。

**P2（记录）**
- 面试 HR 表单对「通过」也要求非空理由，比 D-M2/计划“通过可空”更严格；后端仍允许空理由，属前端口径更严，不阻断。
- 场景一列表/决策历史中 `rejected_by_hr` 文案不区分「淘汰/驳回」，属已知非阻塞观察（候选-1 已登记）。
- 长整页截图（如 08/18/20）高度超过 8192px，部分预览工具需降采样/分段读图；文件本身有效（PNG 完整）。
- README 既有历史 Windows 盘符路径与测试假 token 为候选-1 之前遗留，不在 M3 新增行；`no_abs`/`no_secret` 扫描已排除并单独披露。
- 根目录曾出现测试并发 0 字节 `tmp*`（评审期间由其他进程/测试产生），收尾时已确认工作树无未跟踪临时物。
- 环境备注：一次包含敏感文件名（`.env` 字符串）的扫描命令被 DSH 安全网拦截，未读取任何敏感文件；改用不触碰敏感路径的 `static_check.py` 完成静态/G-1 检查，结论不受影响。

## 8. 未验收边界与签收建议

- 未验收（沿用计划 §9，不构成本次 P0）：真实 LLM 质量与成本、真实外部服务（Redis/Milvus/MinIO 应用级全链路）、飞书集成、M4 校准看板与评测报告、演示视频/PROMPT_DESIGN/EVAL_REPORT、`make eval`、生产部署/压测、真实用户可用性调研。
- 独立证据文件（evaluator 临时目录，已按约定清理）：`data/_eval/m3_probe2/` 下 `probe_api.py`+`probe_api.log`、`browser_probe.cjs`+`browser_probe.log`+`browser_probe_result.json`、`shots/`、`battery_results.tsv`、`coverage_m3.json`、`static_check.py`+`static_checks.log`；测试日志 `logs/*.log` 均 rc0。
- 签收建议：**建议通过并签收 M3 candidate-2**。Lead 复核本报告后可在 `docs/reviews/m3-signoff-001.md` 记录：代码基线 `m3-candidate-2`→`56201d2`（annotated tag 对象 `b494ac2`），P0 38/38，独立 API 72/72、UI 95/95、full 482×2、m3 11、coverage 87.18%/73.23%；签收 commit 与 `m3-accepted` 标签由 Lead 执行。
