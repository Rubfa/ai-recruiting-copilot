# M3 独立复评报告（candidate-1）

## 1. 结论

- **评审对象**：附注标签 `m3-candidate`（tag 对象 `bda97d66…`）→ `6eb3fb3ed497ebddc9acdaaa8b61afb0c63b4e6b`（`chore(M3-F)`，父 `3bba600`）。
- **基线**：M2 签收 `9b33759`（`m2-accepted`，代码基线 `m2-candidate-3`→`8b8166a`）。
- **评审口径**：`docs/reviews/m3-acceptance-eval-plan-001.md`（38 条 P0 + PI-01..10）与 `docs/reviews/m3-acceptance-decisions-001.md`（D-M3-01..06 及 D-M3-02 补充）。评审日期：2026-12-20。
- **结论：不通过（P0 通过 33/38，未通过 5 条：P0-M3-14、P0-M3-15、P0-M3-16、P0-M3-18、P0-M3-19）。不建议签收 M3 candidate-1，退回 coder 修复后由 Lead 重新打候选-2 并窄复评。**

| 评测面 | 独立探针结果 | 说明 |
| --- | --- | --- |
| 核心契约/基线/托管/人设/seed/截图/卫生 | `probe_core` 109 PASS / 0 FAIL | 基线、G-1、SPA、`/api/personas`、`/api/screenings`、`seed_demo`、23 张文档截图、扫描 |
| 独立真实浏览器主流程 | `browser_probe` 299 PASS / 2 FAIL（301 项，约 119s，39 张独立截图） | 2 项 FAIL 均指向 P0-M3-14 同一根因：新 `awaiting_hr` 运行未进入 `screening_runs`/列表 |
| 补漏浏览器探针 | `gap_probe` 100 PASS / 3 FAIL（103 项） | 3 项 FAIL：P0-M3-19 两项 409 反馈、P0-M3-18 一项 `decision_feedback` 缺失；其余补漏项全过 |
| 补充题单 UI 探针（真实 Chromium） | 功能项 8/8 通过 | 题卡字段、难度/类别筛选、空结果、缺题单空态；1 条 console 404 为未知 application 的预期负面响应 |

所有真实 FAIL 均落在上列 5 条 P0；不存在环境阻塞、非预期控制台错误或无法复现的偶发项。

## 2. 阻塞项（P0，必须修复）

### 2.1 P0-M3-14 / P0-M3-15：新 `awaiting_hr` 筛选不在 `screening_runs` / 列表 / 排行中

- **最小复现**：隔离库上传 `res-jd-ai-agent-05.md`，`POST /api/screenings` 创建 `probe-fresh-01`（run_version 1），流程到达 `awaiting_hr`。
  - 报告正常：`/reports/probe-fresh-01` 渲染 11 维，`GET /api/screenings/probe-fresh-01` 200 `status=awaiting_hr`，报告 API 200。
  - 但 `GET /api/screenings?application_id=probe-fresh-01` 返回 `total=0, screenings=[]`；SQLite `screening_runs` 无 `probe-fresh-01` 行；`/candidates` 排行不显示该候选人。
  - 提交一次 `POST /api/decisions`（待定）后，列表 `total=1`、DB 出现 `awaiting_hr` 行、排行出现该候选人（约 49.6 分、待 HR 决策）。
- **根因**：`app/engine/graph.py` 在 `hr_gate` 先 `interrupt()` 挂起，`upsert_run` 只在 `:954`（待定/hold）、`:1079`（通过）、`:1328`（persist_and_notify）执行；`app/api/app.py:892` 的 `list_screenings` 仅读 `store.list_runs()`（`screening_runs`）。因此所有首次到达 `awaiting_hr` 的运行在 HR 首次决策前对列表/排行不可见，违反 P0-M3-14「`GET /api/screenings` / DB 可查到对应应用」及 P0-M3-15 排行展示。
- **修复建议**：在 `hr_gate` 挂起前（或 `awaiting_hr` 落库点）upsert `screening_runs` 行；新增 M3 契约/浏览器断言：上传后不提交 HR 决策即可在列表、DB、排行查到 `awaiting_hr` 行。

### 2.2 P0-M3-18：场景一筛选决策不写 `decision_feedback`

- **证据**：`probe-fresh-01` 先待定再通过，`hr_decisions` 有 2 条记录，但 `SELECT * FROM decision_feedback WHERE application_id='probe-fresh-01'` 为 0 行；`probe-inj-01` 待定后 `decision_feedback` 亦为 0（后者与面试间待定语义一致，未单列缺陷）。
- **根因**：全仓仅 `app/engine/interview_service.py:1269` 调用 `store.record_decision_feedback`；场景一 `POST /api/decisions` 仅写 `hr_decisions`，与 D-M3-06「复用既有 `POST /api/decisions` 写入 `decision_feedback`」及 P0-M3-18「`decision_feedback` 写入对应 decision/reason/operator」不符。页面文案却声明写入反馈记录。
- **修复建议**：在场景一决策落库路径按统一口径写入 `decision_feedback`（至少通过/驳回/淘汰等被记录的终局决策；`decision_id` 建议 `screening:<application_id>:<run_version>` 等确定性值，`reason_text`/`operator`/`reason_code` 与既有表结构对齐；待定是否写入按 Lead 对 D-M3-06 的统一口径，与面试间保持一致），并补对应 M3 契约测试。

### 2.3 P0-M3-19：场景一 409 错误提示被 `load()` 清空

- **复现**：在 `/reports/probe-inj-01?run_version=1` 拦截 `POST /api/decisions` 返回 409 `SCREENING_NOT_ACTIONABLE`（及 `RUN_READ_ONLY`）；`handleSubmitDecision` 的 409 分支先设置 `decisionError`，随后 `await load()` 在 `load()`（`web/src/views/ReportDetailView.vue:554`）无条件执行 `decisionError.value = ''`。等 1800ms 后观察到 `errCount=0`、正文无错误、无 toast。
- **影响**：服务端 409 未以中文可读反馈呈现（不白屏、不假成功，但用户看不到失败原因），直接违反 P0-M3-19「409 以中文反馈，不白屏/不假成功」。
- **修复建议**：`load()` 不再清空 `decisionError`（仅在发起新提交/成功时清空），或在 409 分支刷新后再写入错误并保留至用户下一次操作；增加 UI 回归用例覆盖 `SCREENING_NOT_ACTIONABLE` 与 `RUN_READ_ONLY`。

### 2.4 P0-M3-16（局部）：非注入报告缺少明确的「无注入信号」文案

- **证据**：无注入的 `probe-app-01` 报告中，学历加分（「无加分」）、硬门槛（「硬门槛通过」）、蓝军复核（「未触发复核」+说明）、Flag（「未触发任何降级或复核标记。」）均有明确正/反展示；但「Flag 与注入信号」卡片在 `injection_hits` 为空时仅不渲染告警块（`web/src/views/ReportDetailView.vue:1253` 为孤立的 `v-if`），没有任何「未检测到提示词注入信号 / 无注入信号」文字。正例 `probe-inj-01` 的 alert（×2 命中）正常。
- **判定**：按 P0-M3-16「注入 flag 均有明确展示（无则明确“无”而非缺失）」的字面口径，判**未通过（局部）**。若 Lead 认可「不显示告警即代表无」的隐性表达，可将本项降为 P1/P2；其余报告要素（11 维、总分环、学历加分、硬门槛、蓝军、Flag、硬门槛只读）均通过。
- **修复建议**：在注入告警块后增加 `v-else` 文本（如「未检测到提示词注入信号。」）并加入对应断言。

## 3. 硬门槛复核

独立执行位置为按候选提交导出的干净副本与独立隔离数据目录（`LLM_MODE=mock`，清空 Redis/MinIO/Milvus 等外部环境变量；未读取 `.env`；未使用 coder 的 `web/e2e/` 作为验收证据）。

| 门 | 实测结果 | 判定 |
| --- | --- | --- |
| 基线冻结 | `HEAD=6eb3fb3…` == `m3-candidate^{commit}`；`git cat-file -t m3-candidate` = `tag`；开评工作树 clean；父 `3bba600`；`9b33759..6eb3fb3` 82 文件（+24145/-24） | 通过（治理披露见 P0-M3-01） |
| 构建 | 干净副本 `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm ci` rc0（29s，79 packages，0 vulnerabilities）；`npm run build` rc0（7s，仅 chunk >500kB 警告）；产出带 hash 的 JS/CSS 与 `index.html`；无 Tailwind/ECharts；`git ls-files web/node_modules` 为空；`web/dist`、`web/node_modules` 未入库 | 通过 |
| 全量回归（独立进程） | full `479 passed` ×2（136.27s / 114.16s）；coverage 进程内 `479 passed`（145.48s）；无新增 skip/xfail | 通过 |
| 契约/分层 | `m0_contract 322`、`m1_contract 86`、`m2_contract 63`、`m3_contract 8`、`tests/test_m3_*.py 8`、`unit 391`、`integration 83`、`e2e 18`、`redis_cache 9`，全部 rc0；M3 新测试 marker 与文件路径双通道一致，M0/M1/M2 计数不回归 | 通过 |
| 覆盖率（7 目录） | 行 `7891/9053 = 87.16%`，分支 `2204/3010 = 73.22%`（≥86.98% / ≥72.67%）；分目录：core 85.12%/70.62%、domain 98.54%/72.22%、services 77.07%/65.93%、engine 90.77%/76.73%、api 90.25%/76.24%、providers 93.02%/81.97%、skills 86.64%/74.53% | 通过（services 偏低见 P1-1） |
| G-1 环境 | 18 张业务表、WAL、`busy_timeout=5000`、DB 212992 bytes、重开 18 表 | 通过 |
| Golden / 文档 | `validate_golden.py --strict` PASS（3 JD / 36 resumes / 11 类 / 2 injections / 0 PII / 0 errors）；`check_docs_consistency.py` PASS；manifest 3 个 JSON 全部解析、`manifest.yaml` 0；README 本地链接有效 | 通过 |
| 静态卫生/边界 | 新增代码中文注释/docstring 无违规；README/产品代码/构建产物无新增系统绝对路径、真实密钥或 sourcemap；无 TODO/占位模块/外链 CDN；`.env`/`data/`/`node_modules`/dist 未入库；候选根目录 0 字节测试临时文件已不在工作树 | 通过 |
| 浏览器环境 | 真实 Chromium `153.0.8010.12`（`ms-playwright/chromium-1243/chrome-win64/chrome.exe`）；`@playwright/test 1.63.0` 精确锁定；未下载浏览器；Node v25.8.0 / npm 11.11.0；非 jsdom | 通过（D-M3-02） |
| 独立浏览器主流程 | `browser_probe` 301 项、39 张独立截图、约 119s（≤480s）；无 console error / pageerror / unhandledrejection；失败项仅 P0-M3-14 同根因 | 通过（失败计入阻塞项） |
| 截图资产 | `docs/assets/m3/` 23 张 PNG 均为真实有效非空图、README 索引 23/23 引用且无遗漏；独立复读至少 8 张独立截图与 9 张文档截图，视觉/布局正常 | 通过 |

## 4. 38 条 P0 证据矩阵

| ID | 结果 | 独立证据与实测 |
| --- | --- | --- |
| P0-M3-01 | 通过（治理披露） | annotated tag `m3-candidate` → `6eb3fb3`；干净工作树；82 文件 diff 全在授权实现域。披露：`9896e9d`/`f605e79` 为 Lead 归档计划/裁决文档（`docs/reviews/m3-acceptance-*`）；`.gitignore` 按 D-M3-01、`pyproject.toml` 仅注册 `m3_contract` marker 按 D-M3-04；实现提交 `2d12007..6eb3fb3` 仅授权路径，无 coder 越界改动 |
| P0-M3-02 | 通过 | 干净副本 `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm ci` 29s/79 包/0 漏洞；`npm run build` 7s rc0；dist 带 hash 资产；无 Tailwind/ECharts；node_modules 未入库 |
| P0-M3-03 | 通过 | `probe_core`：dist 存在时 `/` 200 HTML、`/assets/index-CsXTkbYH.js` 200（1,043,311B）、CSS 200（378,980B）、`/api/health` 200、未知 `/api/*` GET/POST 404 统一 JSON、无 `Access-Control-Allow-Origin` |
| P0-M3-04 | 通过 | 11 条 SPA 路由（`/jobs`、`/screenings/...`、`/question-sets/...`、`/interviews/...` 等）直接刷新均 200 同一 `index.html`；`/assets/missing.js`、`/assets/` 404；favicon 200 |
| P0-M3-05 | 通过 | 空 dist 目录：`/`、`/jobs`、`/screenings/foo`、`/question-sets/foo`、`/interviews/iv-x`、`/interviews/iv-x/report` 均 503 `text/html; charset=utf-8` 中文引导（含构建命令，无 Traceback/绝对路径）；`/assets/missing.js` 404；`/api/health` 200 |
| P0-M3-06 | 通过 | `X-Trace-ID` 与响应体 `trace_id` 回传一致（含错误信封）；主探针 `all_requests_same_origin []`；全流程无外部 CDN/外链请求 |
| P0-M3-07 | 通过 | Chromium `153.0.8010.12` 真实渲染；`browser_probe` 119s（≤480s），tracker 无 console.error/pageerror/unhandledrejection/requestfailed；gap 探针最终 100 PASS 仅 3 项产品 FAIL 且无 console error；预期 404/409/500 由 allowStatuses 明确登记 |
| P0-M3-08 | 通过 | 23 张文档截图有效且 README 23/23 引用；独立 39 张截图 + 补充截图；`read_image` 实际查看 9 张文档图与 8 张独立图（工作台/上传/证据抽屉/题单/面试刷新/终评/平板 820、768/骨架屏/未充分考察） |
| P0-M3-09 | 通过 | 计算样式：主色 `#2563eb`、深色顶栏/侧栏渐变、canvas `rgb(243,245,251)`、中文字体栈 `zh-CN`；真实截图见深色导航+浅色卡片，区别于 Element 默认模板 |
| P0-M3-10 | 通过 | 1280×800、820×1024、768×1024 均无横向溢出；长页面无裁剪；固定侧栏与主区布局在平板自动收窄 |
| P0-M3-11 | 通过 | 延迟接口可见 `state-panel[data-variant=loading]` 骨架；500 信封显示中文错误+「重新加载」且重试恢复；空岗位/空排行/空题单/空终评均有引导命令/入口；无效表单（空 JD、空 title）阻止且无脏数据 |
| P0-M3-12 | 通过 | 各主页面：`html lang=zh-CN`、表单 label 覆盖、按钮/导航可访问名、Tab 焦点可见、正文对比度 ≥4.5:1 / 侧栏 ≥3:1；无占位/TODO；导航 6 项均可达且无死链；未知路径显示 404 页 |
| P0-M3-13 | 通过 | `browser_probe`：粘贴 JD 解析预填、上传 JD 文件（`upload_jd_parsed_title`、`upload_jd_job_in_db`）、新建/编辑/归档删除（`.el-message-box` 确认、DB `jobs=1`）；空 JD 校验通过 |
| P0-M3-14 | **未通过** | 3 份简历上传/进度/重复幂等/报告均通过；但首次 `awaiting_hr` 的 `probe-fresh-01`：`GET /api/screenings?application_id=` total=0、`screening_runs` 无行、`/candidates` 不显示；待定后才出现（见 2.1） |
| P0-M3-15 | **未通过** | 已入库行：总分 50.0/57.1 与 API 一致、filename/job_title 正确、flag 筛选 5/6、d09 筛选 5/6、重置 6/6、空筛选提示、硬门槛只读；但新 `awaiting_hr` 行在待定前不进入排行，违反排行可见性与一致性的组合要求（同 2.1 根因） |
| P0-M3-16 | **未通过（局部）** | 11 维（含 gap/低分/未考察）、总分环 57.1==API、建议与硬门槛 pill、学历加分（无加分/加分）、蓝军复核（未触发/已触发+表）、注入正例 ×2 告警、硬门槛只读均通过；无注入时缺少明确「无注入信号」文字（见 2.4） |
| P0-M3-17 | 通过 | d01 引文点击抽屉高亮原文、offset `158–197（39 字符）` 与简历原件逐字一致；d02→d03 切换后 offset 更新为 `349–356`；无证据维度（如 d09）不提供空高亮按钮并显示「暂无可核验原句」；报告刷新不丢 |
| P0-M3-18 | **未通过** | 待定/驳回（v2）/通过/淘汰（含空白 422）前端与 `hr_decisions` 状态均正常；但 `probe-fresh-01` 终局通过后 `decision_feedback` 0 行（见 2.2）；面试间终局反馈另在 P0-M3-30 验证通过 |
| P0-M3-19 | **未通过** | 待定挂起、驳回生成新版本 v2、旧版本只读、硬门槛无 HR 按钮/只读均通过；但注入 409 `SCREENING_NOT_ACTIONABLE`/`RUN_READ_ONLY` 后中文反馈被清空（见 2.3） |
| P0-M3-20 | 通过 | `/candidates`、`/reports/probe-app-01?run_version=2` 刷新恢复；goBack/goForward 正常；不存在应用 `app-not-exist-zzz` 显示「没有找到该申请的筛选运行」及返回入口、不崩溃（预期 404 已登记） |
| P0-M3-21 | 通过 | 题单锁版徽标/version/hash 与 API 一致；覆盖矩阵 11 行、必答项 3、类别矩阵、10 张题卡；无编辑/解锁/重生成入口；未知申请显示「该申请尚未生成锁版题单」空态与「去匹配报告」 |
| P0-M3-22 | 通过 | 独立补漏探针：题卡含类别/难度/考察点/5·3·1 锚点/追问方向/参考答案要点；难度筛选 10→4（基础）、类别筛选 10→2、重置恢复 10；无匹配显示「没有符合条件的题目」+重置按钮 |
| P0-M3-23 | 通过 | 真实下载 `qs-detail-export-json`（合法 JSON，题目数/ID 与锁版一致）与 Markdown（含题面结构）；下载不改动题单 |
| P0-M3-24 | 通过 | `/api/personas` 3 白名单卡渲染（metadata/hash）；创建面试 `start_no_llm_messages`、DB `persona_locked=1`/`persona_id`/`prompt_hash` 与所选一致；未知角色 `POST /api/interviews` 400 `PERSONA_UNKNOWN` 中文提示且无新会话，页面仍仅 3 卡 |
| P0-M3-25 | 通过 | 首轮流式：SSE chunks 使回复逐步更新（lens 记录到 7/24/48 等中间片段与 129 完整段；最终文本=DB）；右侧面板阶段/当前题/追问次数/覆盖度/记忆/实时分/API `progress` 11 键结构均存在且 2 轮后填充；0 分显示占位非假 0；结束按钮可用（在房间左侧操作区，列 P2） |
| P0-M3-26 | 通过 | 6 轮 Mock 全流程（friendly_hr）到 `awaiting_hr`，消息唯一/轮次递增/turn 与 DB 一致；Mock 徽标全程可见；主探针总耗时约 119s（≤180s 子流程预算内） |
| P0-M3-27 | 通过 | 2 轮后刷新：消息恢复、`2 / 6`、4/11 覆盖、第 3 题、记忆 2 条均从 SQLite 恢复且不重复；SSE 截断至 `id: 1.2` 后重连带 `Last-Event-ID: 1.2`（无 after_turn_no/after_seq），回复从 48 继续到 129，无重复 chunk；续答到 `awaiting_hr` |
| P0-M3-28 | 通过 | 取消结束保持 `in_progress`；确认结束到 `awaiting_hr`，报告 `unexamined_items=7`、未考维度为 null/「未充分考察」，无伪造分/引用；告警文案说明真实后果 |
| P0-M3-29 | 通过 | awaiting_hr/completed/提前结束三份报告：6 题逐题分+原文引用、11 维、沟通分、优势、风险（严重度+轮次）、下一轮建议、录用建议、未充分考察、人设快照/`prompt_meta` 与 API 一致；不存在面试显示「不存在」错误页；进行中面试 409 显示 `REPORT_NOT_READY`；无 PII/堆栈 |
| P0-M3-30 | 通过 | interviewer 终局：待定保持 awaiting_hr 且 `pending_rounds` 递增（页面「已待定 1 次」）不写 `decision_feedback`；淘汰空/空白理由阻止，带理由完成并写 `decision_feedback(decision=淘汰, operator=hr, reason_text)`；通过写 `decision_feedback(通过)`；终局后表单只读/按钮不再呈现、刷新保持（前端对通过也要求非空理由，比后端更严，列 P2） |
| P0-M3-31 | 通过 | 空/空白答案按钮禁用；拦截答案 500 显示中文错误、无假面试官回复、DB 零变化，重试后仅生成 1 轮（2 条消息）；两场面试（同 application 的 B 与 C）DOM/API 消息、memory、final report 互相隔离；C 报告 409/404 无 console error；Mock 徽标来自 `/api/health` 且在房间可见 |
| P0-M3-32 | 通过 | `seed_demo.py --data-dir` / 纯 env 双模式均 rc0，jobs=1/docs=3/config_items≥4，本地对象/知识库 fallback；sentinel 目录未动；连续执行 2 次计数不变且无重复文档（第二次 `idempotent=true`）；`/api/health mode=mock`；空岗/空终评显示可执行命令；仓库 `data/` 未被写入 |
| P0-M3-33 | 通过 | `/api/personas` 200 统一信封；3 白名单 id；字段齐全、version=1.0.0、`prompt_hash` 64 hex 与独立复算一致；响应无完整 prompt/core/密钥/PII；调用前后 provider 调用 0、DB 业务计数不变；`X-Trace-ID` 回传 |
| P0-M3-34 | 通过 | `/api/screenings` 保留既有字段并新增 `filename`/`job_title`/`job_id`；`application_id`/`job_id`/`filename`/`job_title` 过滤与 `limit` 实测生效；未知 job 返回空；GET 前后 DB 不变。注：新 awaiting_hr 行缺行属 P0-M3-14，非本接口字段契约缺陷 |
| P0-M3-35 | 通过 | 见硬门槛表：full 479×2、m0 322、m1 86、m2 63、m3 8、unit 391、integration 83、e2e 18、redis 9；coverage 7 目录 87.16%/73.22%；golden strict PASS；check_docs PASS |
| P0-M3-36 | 通过 | 见硬门槛表：中文注释扫描 flagged=0（跳 shebang）；无 `manifest.yaml`；新增行无绝对路径/真实密钥；`git ls-files` 无 `.env`/`web/node_modules`/`data/`/dist；dist 无 sourcemap/密钥/绝对路径；无敏感 console.log；评审工作树仅新增本报告 |
| P0-M3-37 | 通过 | README 已对齐 M2 签收（`m2-accepted`→`9b33759`、`m2-candidate-3`→`8b8166a`、P0 36/36、471 tests、变异 16/16）、M3 候选待验收状态、构建/E2E/截图索引 23 张、未验收边界与历史数字（322/88.37%/73.93% 保留）；check_docs PASS |
| P0-M3-38 | 通过（受阻项单列） | 同一独立浏览器旅程：新建岗位（粘贴+上传）→3 简历→筛选→报告→HR 待定/驳回/通过→题单→面试 6 轮（中途刷新+SSE 重连）→终评→HR 终局→反馈落库；约 119s ≤480s，无 console error/未处理 Promise；面试终评 `decision_feedback` 与报告可回读。场景一 `decision_feedback` 缺口计入 P0-M3-18，`awaiting_hr` 列表缺口计入 P0-M3-14，不重复记为本项失败 |

合计：**通过 33 条；未通过 5 条（P0-M3-14/15/16/18/19）**。

## 5. PI-01..10 独立探针结果

| PI | 覆盖 | 实际结果 |
| --- | --- | --- |
| PI-01 基线/构建/G-1 | tag/commit、干净副本构建、G-1 | annotated tag→`6eb3fb3`；`npm ci` 29s、build 7s；G-1 18 表/212992 bytes/WAL/busy_timeout/reopen 通过 |
| PI-02 托管/SPA/dist 缺失/CORS/trace | `probe_core` | 109/109 PASS；503 引导页、11 SPA 路由、assets、未知 API 404、无 CORS、trace 全部通过 |
| PI-03 personas/screenings 契约 | `probe_core` | 3 白名单、hash 独立复算、无泄漏、零 LLM/零写库、17 字段与过滤全部通过；fresh awaiting 缺行另计 P0-14 |
| PI-04 场景一浏览器 | `browser_probe` + `gap_probe` | 岗位/上传/报告/证据/HR 状态/题单/筛选/深链/空态均通过；阻塞 P0-14/15/18/19（及 P0-16 文案缺口） |
| PI-05 场景二浏览器 | `browser_probe` + `gap_probe` | 选角 3 卡、SSE 流式与重连、刷新恢复、6 轮、提前结束、终评字段、HR 三态、隔离、负例全部通过；仅 P2 体验观察 |
| PI-06 设计/响应式/a11y | `browser_probe` + 人工读图 | token/深色壳层/浅色卡片/无模板感；1280/820/768 无溢出；对比度/标签/Tab 焦点/导航/404 均通过 |
| PI-07 seed_demo/空态 | `probe_core` + `gap_probe` | 双隔离模式 rc0、3 文档、幂等、不写仓库 data；空态命令与 README 一致 |
| PI-08 回归/覆盖/文档/卫生 | 独立电池 + `probe_core` | full 479×2；各契约/分层计数达标；覆盖 87.16%/73.22%；golden/check_docs PASS；静态扫描通过 |
| PI-09 截图审计 | `probe_core` + `read_image` + 补充探针 | docs 23 张有效且 23/23 README 引用；独立 39 张 + 补充 2 张；至少 16 张人工查看无布局异常 |
| PI-10 负例/对抗 | `browser_probe` + `gap_probe` | 未知 application/面试 404、进行中报告 409、非法人设 400、空/空白理由、答案 500 重试、409 注入（暴露 P0-19）；除 P0-19 外全部可读/不崩溃/不产生脏数据 |

## 6. P1 / P2 登记（不阻断但需跟踪）

**P1**
1. `app/services` 覆盖率仅 77.07% / 65.93%（`app/services/knowledge.py` 64.17% / 44.57%），7 目录聚合虽过线，但低于 M2 以来的模块基线趋势，建议后续补知识库检索/降级分支测试（沿用 M2 P1-02）。
2. 面试间流式体验回跳：提交回答后 POST fallback 先以完整文本（129 字符）出现，随后 SSE 从 chunk（7→24→48→…）重放，文本短暂缩短再增长；最终与 DB 一致、P0-M3-25 通过，但视觉上有一次内容回跳，建议前端在 SSE 接管前不展示 fallback 全文或从已有前缀接续。

**P2**
1. P0-M3-16 的注入「无」文案缺口按严格口径已列 P0；若 Lead 判定可接受，则降为 P2 文案优化。
2. 「提前结束」按钮位于对话操作区（输入框下方），不在右侧实时面板内；功能可用、不影响流式，属布局观察（P0-M3-25 已通过）。
3. 前端 HR 终局对「通过」同样要求非空理由，比计划/后端「通过可空」更严格；未阻止任何成功路径，建议 README/表单提示统一口径。
4. 列表 `rejected_by_hr` 状态不区分「驳回」与「淘汰」（既有已知非阻塞）。
5. 历史 README 中旧项目本机绝对路径与测试假 token（非 M3 新增；新增行扫描干净）。
6. 整页截图高度超过 8192px 的少数探针图（08/18/20）需降采样后人工预览，不影响产品与文档截图。
7. 题单列表/终评列表等空态在真实空库与筛选空结果下的展示均通过；无额外问题。

## 7. 未验收边界

- 真实 LLM 质量、真实 Milvus/MinIO 应用级链路、真实 Redis 下完整 API 流程、飞书集成、M4 校准看板/飞轮、`PROMPT_DESIGN`/`EVAL_REPORT`、演示视频/录屏（M5）、生产部署/压测、`make eval`：按计划不属 M3 P0，仍为未验收。
- 真实 LLM/PII 链路未读 `.env` 验证；仅验证 Mock 模式下无外部请求、无 PII 泄漏（沿用 M1/M2 证据）。
- 非 Chromium 浏览器、移动端真机、PDF/DOCX 简历上传的浏览器路径未在当前 M3 探针中逐一复测（沿用 M0/M1 后端测试）。
- coder 的 `web/e2e/` Playwright 用例未作为独立验收证据运行；其覆盖行为由本报告独立浏览器探针重验。

## 8. 签收建议与候选-2 入口

- **不建议签收 M3 candidate-1**。P0 零容忍，5 条未通过：P0-M3-14、P0-M3-15、P0-M3-16（局部文案）、P0-M3-18、P0-M3-19。
- **候选-2 需要的最少修复**：
  1. `hr_gate` 挂起前持久化 `awaiting_hr` 的 `screening_runs` 行，使 `GET /api/screenings`、DB、`/candidates` 排行在 HR 首次决策前可见一致；补 `m3_contract` 与浏览器回归。
  2. 场景一筛选决策写入 `decision_feedback`（终局至少通过/驳回/淘汰；待定按 Lead 统一口径），补 DB 断言。
  3. `ReportDetailView` 的 409 错误在 `load()` 后保留并可见；补 UI 回归。
  4. 无注入命中时显示明确「无注入信号」文案（若 Lead 接受豁免则仅需前 3 项）。
- **候选-2 窄复评范围**：只验 delta + 上述 4 个阻塞点 + 抽样回归（full、m0/m1/m2/m3、coverage、构建/托管、场景一/二关键浏览器链路）；不重做全部 38 条除非 delta 触及。
- 本报告由 evaluator 独立生成，不修改候选代码/测试/配置、不改 tag、不 push；候选与报告证据均保持可复核。

## 9. 证据环境备注

- 评审临时目录 `data/_eval/m3_probe/`（干净副本、构建产物、独立探针脚本、截图 39+2 张、日志与结果 JSON）在提交本报告后清理；仓库 `data/` 未被探针写入。
- 探针自身修正记录：首轮 `browser_probe` 的 2 条重复上传断言按「新 `awaiting_hr` 已入库」假设编写而失败，后经 `gap_probe` 定位为产品 P0-M3-14；其余曾出现的探针误报（`config_sync --root` 应指向 `config`、待定后 `decision-form` 卸载属正常、`main` 透明背景应为 `.app-shell`、预期 404/409/500 需加入 tracker allowStatuses、`seed_demo` summary 文档位于 `data.documents`）均已校正后重跑，未计入产品缺陷。
