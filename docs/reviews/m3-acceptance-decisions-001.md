# M3 验收方案口径确认（m3-acceptance-decisions-001）

- 记录人：lead-2
- 日期：2026-12-20
- 状态：**已确认（口径裁决，不构成任何验收通过声明）**
- 依据：[m3-acceptance-eval-plan-001.md](m3-acceptance-eval-plan-001.md) §11；[PROJECT_PLAN.md](../PROJECT_PLAN.md) §9 M3 行；[MODULE_DESIGN.md](../MODULE_DESIGN.md) Mod-10；[m2-signoff-001.md](m2-signoff-001.md)；task-11 / task-12 的 D-M3 初稿
- 说明：本记录固化 6 项待确认口径（D-M3-01..06），并确认 [m3-acceptance-eval-plan-001.md](m3-acceptance-eval-plan-001.md) 自本记录落盘起生效为 M3 候选评审唯一口径。当前 M3 代码在 task-11 实施中，**未提交、未打 `m3-candidate` tag、未验收**。

## 裁决结论

| 编号 | 事项 | lead-2 确认口径 | 状态 |
| --- | --- | --- | --- |
| D-M3-01 | `web/dist` 是否提交入库 | **不入库**。`web/dist/` 与 `web/node_modules/` 写入 `.gitignore`，候选 tag 只包含前端源码、`web/package.json`、`web/package-lock.json` 与 E2E/截图；验收时由 evaluator 在候选 commit 的干净副本（或隔离副本）执行 `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm ci` + `npm run build` 生成 `web/dist`，再验证 FastAPI 托管（P0-M3-02/03/04/05/06）。理由：避免构建产物与源码漂移、避免仓库膨胀与二进制/密钥扫描噪声；锁文件 + 可复现构建已足以独立复核。README 必须写明构建命令，以及未构建时 `/` 返回中文引导页的预期行为。若候选缺少 `web/package-lock.json` 或 `npm ci` 不可复现，按 P0-M3-02 未通过。 | 已确认 |
| D-M3-02 | `@playwright/test` 版本与缓存 Chromium 锁定/降级 | `web/package.json` 精确锁定能直接使用本机缓存 `chromium-1243` 的 `@playwright/test` 版本（先验 1.66.1，禁止 `^`/`~` 浮动）；安装命令统一带 `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1`；**禁止** `playwright install`/下载浏览器，**禁止**用 jsdom/happy-dom/静态 HTML 断言替代真实浏览器证据。coder 在切片 A 必须先用该版本启动一次缓存 Chromium 并回报 `browser.version()` 与 executablePath；若实测 revision 不匹配，立即停手回报 lead-2。evaluator 环境若因版本/revision 不匹配无法启动：不写“通过”也不写“产品失败”，记 **未验收（环境阻塞）** 并附原始报错与 `browser.version()`；替代路径只能由 lead-2 书面批准（仅限使用本机已缓存的其他 Chromium revision 或本机已装 Edge/Chrome channel，仍禁止下载浏览器与 jsdom），并在报告披露。 | 已确认 |
| D-M3-03 | `web/dist` 缺失时 `GET /` 的精确响应 | FastAPI 正常启动不崩溃；`web/dist` 不存在时，`GET /` 与其他非 API、非静态资源路径返回 **503 `text/html; charset=utf-8`** 的中文引导页（说明前端尚未构建、给出 `npm --prefix web ci` 与 `npm run build` 命令，提示先构建后刷新），不得返回 Traceback、绝对路径或堆栈；`GET /assets/*` 或明显静态资源路径返回 **404**；`GET /api/health` 仍 200，全部 `/api/*` 契约不变、不得被前端回退吞掉。P0-M3-05 以本口径断言（503 引导页）。 | 已确认 |
| D-M3-04 | M3 新增后端测试的 `m3_contract` marker | M3 新增后端契约测试（`GET /api/personas`、`GET /api/screenings` 增补字段/`job_id` 过滤、静态托管/SPA 回退/`dist` 缺失引导页等）统一加 `@pytest.mark.m3_contract` 并在 `pyproject.toml` 注册 marker，测试文件命名 `tests/test_m3_*.py`；evaluator 用 `-m m3_contract` 与文件路径双通道定向运行并核对收集数 > 0。M0/M1/M2 既有 marker 不得重分类、删减、放宽；M0 322 / M1 ≥86 / M2 ≥63 计数只增不减。 | 已确认 |
| D-M3-05 | `seed_demo.py` 数据隔离与新增参数 | 保持通过 `load_settings()` 读取 `DATABASE_URL`、`CHECKPOINT_DB_PATH`、`LOCAL_OBJECT_DIR`、`CONFIG_DIR` 的环境变量隔离口径，候选与验收的 E2E/探针必须使用独立临时目录、禁止写仓库默认 `data/`；允许 additive `--data-dir`（若实现须同时作用于业务库/checkpoint/对象目录，并保持旧环境变量调用兼容）；跑完清理临时物，最终工作树干净。 | 已确认 |
| D-M3-06 | 题单页/反馈按钮/校准看板的产品语义 | 确认：M3 题单页 = 每场筛选产出的已锁版 `QuestionSet`（覆盖矩阵、题卡、类别/难度筛选、校验状态、锁版只读、导出 JSON/Markdown），**不做独立题库 CRUD**；反馈按钮复用既有 `POST /api/decisions`（场景一 HR 四决策）与 `POST /api/interviews/{id}/hr-decision`（场景二 HR 三态 + 理由），写入既有 `decision_feedback`，**不新增重复反馈表**；校准看板留 M4，M3 导航不出现死链或假入口。 | 已确认 |

## D-M3-02 实测补充（2026-12-20）

- coder 核验：本机 `ms-playwright/.links` 指向 playwright-core 1.63.0（其 `browsers.json` 的 chromium revision=1243）；`@playwright/test` 1.66.1 期望 `chromium_headless_shell-1260`（本机不存在）。据此 `web/package.json` 已精确锁定 `@playwright/test` 为 **`1.63.0`**（无 `^`/`~`），并实测启动缓存 Chromium 成功：`browser.version=153.0.8010.12`，`executablePath` 位于 `ms-playwright/chromium-1243/chrome-win64/chrome.exe`；未下载浏览器、未运行 `playwright install`。
- 裁决确认：M3 验收的锁定版本为 **`@playwright/test` 1.63.0**（对应缓存 `chromium-1243`）；evaluator 环境门按此版本断言，仍禁止下载浏览器与 jsdom 替代。

## 补充约束（与 D-M3 同步生效，不改变 38 条 P0 口径）

1. **构建与托管边界**：不引入 Tailwind/ECharts；`web/` 依赖只装本地并提交 `package-lock.json`；不得改 `app/` 既有业务语义，新增后端接口仅 `GET /api/personas` 与 `GET /api/screenings` 的 additive 字段/过滤。
2. **SSE 与页面流式**：面试间必须真实消费既有 `/api/interviews/{id}/events`（SSE）或等价流式通道，分块渲染可见；刷新重连按既有 `Last-Event-ID`/`after_turn_no` 语义恢复，不重复消息、不丢消息。
3. **硬门槛只读**：场景一硬门槛候选及不可决策运行（409 `SCREENING_NOT_ACTIONABLE` / `RUN_READ_ONLY`）在 UI 中不得出现可执行的 HR 决策按钮，并给出中文可读说明。
4. **未充分考察**：终评报告中未答/未覆盖维度与题目必须显示“未充分考察”或空值占位，禁止伪造 0 分/伪造引用。
5. **卫生与边界**：`web/dist`、`web/node_modules` 不入库；`docs/assets/m3/` 只放真实浏览器截图；测试中不修改/放宽既有断言，不读取 `.env`，不 push、不移动旧 tag。

## 执行前仍需完成的动作（未完成则不开跑）

1. coder 完成 task-11 的 M3 实现（切片 A–F）：`web/` 前端、FastAPI 托管与最小读模型、`m3_contract` 测试、`web/e2e/` Playwright 全流程、`docs/assets/m3/` ≥7 张真实截图、README 更新；补齐全部 `m3_contract` marker，`pytest --collect-only -m m3_contract` 计数 > 0。
2. coder 清理未提交/未跟踪文件，确保 `git status --porcelain` 为空；`web/dist` 与 `web/node_modules` 被 `.gitignore` 覆盖；提交全部 M3 改动（不 push、不改 history、不覆盖旧 tag）。
3. lead-2 独立复跑门禁（G-1、全量、m0_contract 322、m1_contract ≥86、m2_contract ≥63、m3_contract、unit ≥391、integration ≥75、e2e ≥18、redis 9、coverage 七目录不跌破行 86.98%/分支 72.67%、validate_golden --strict、check_docs_consistency、中文注释/manifest JSON/密钥/绝对路径/卫生扫描、`npm ci`+`npm run build` 与 Playwright E2E/截图验证），全绿后提交并打 annotated tag `m3-candidate`，把基线 sha 告知 evaluator。
4. evaluator 按 [m3-acceptance-eval-plan-001.md](m3-acceptance-eval-plan-001.md) 执行完整复评，落盘 `docs/reviews/m3-review-001.md`；P0 零容忍，P1 登记，P2 记录；P0 全部通过后由 lead-2 复核并写 `m3-signoff-001.md`。

## M3 候选-1 复评裁决（2026-12-20，review-001 之后）

- 依据：[m3-review-001.md](m3-review-001.md)（162 行；候选-1 `6eb3fb3` == tag `m3-candidate`；P0 通过 33/38，未通过 **P0-M3-14 / 15 / 16（局部）/ 18 / 19**；硬门槛全绿）。报告已由 lead-2 归档为 commit `7199943`。
- 裁决：**不通过，不签收 M3**；退回 coder 修复 4 项后由 lead-2 复跑门禁、打 `m3-candidate-2`，evaluator 对 delta + 4 项阻塞点 + 抽样回归做窄复评并落盘 `docs/reviews/m3-review-002.md`。
- **R-M3-01（P0-M3-14/15 修复口径）**：M0 签收契约「`hr_gate` interrupt 前业务库零写入」（`tests/test_graph.py:99-106`、`:213`、`:543` 等）**不得修改/放宽**；图内 `hr_gate` 保持零业务写入。awaiting_hr 运行投影由 **API 持久化层**在 `POST /api/screenings` 与 `POST /api/decisions` 拿到 interrupted-at-hr_gate 结果后，通过服务层助手幂等 `upsert_run(status=awaiting_hr, ...)` 落 `screening_runs`（含驳回新版本 v2）。验收断言：未提交任何 HR 决策前，`GET /api/screenings?application_id=...`、`GET /api/screenings/{id}` 与 `screening_runs` 可查到该 awaiting_hr 行，排行可见；同一 `(application_id, run_version)` 仅一行；M0 322 计数与既有断言全部不变。
- **R-M3-02（P0-M3-18 `decision_feedback` 统一口径）**：**待定（hold）不写 `decision_feedback`**（挂起态、非终局反馈，与 `app/engine/interview_service.py:1201` 一致）；**通过、驳回、淘汰写 `decision_feedback`**（`decision_id` 取 `hr_decisions.decision_id`，`reason_text=reason`，`operator` 透传请求 operator，`reason_code` 分别为 `HR_PASS`/`HR_REJECT`/`HR_ELIMINATE`，`feedback_id` 确定性幂等；驳回按当前旧版本 run_version 写 1 行）。在 `app/engine/graph.py` hr_gate 业务真源层落库，补 `m3_contract` + `integration` DB 断言。
- **R-M3-03（P0-M3-19 修复口径）**：`web/src/views/ReportDetailView.vue` 的 `load()` 不得清空 409 错误；`SCREENING_NOT_ACTIONABLE` / `RUN_READ_ONLY` 以中文可读错误（`role="alert"`/`aria-live`）+ toast 展示并保持到下一次用户操作/切换；补 Playwright 回归（两个错误码）。
- **R-M3-04（P0-M3-16 口径）**：不降级、不豁免；无注入命中时必须在「Flag 与注入信号」卡片显示明确中文「未检测到提示词注入信号。」（或等价清晰文案），保留正例 alert；补浏览器断言。
- **P1 处理**：P1-01（services 覆盖率偏低）、P1-02（流式回复先显示 fallback 全文再 SSE 重放导致视觉回跳）登记为已知 P1，**不阻塞**候选-2 复评，不要求本轮修复；其余 P2 记录在案（前端通过理由必填比后端更严，后续 README/提示口径对齐）。
- 候选-2 范围仅限本记录 4 项 P0 修复 + 必要回归测试 + README 口径微调（反馈口径/E2E 计数），不得顺手重构无关模块。

## 未验收声明

- 截至本记录落盘：M3 代码（task-11）实施中，**未验收**；`m3-candidate` tag 尚未创建；前端构建、Playwright E2E、截图、覆盖率、独立探针均未在 M3 候选上运行。
- 真实 DeepSeek LLM 输出质量、真实 Redis/MinIO/Milvus 应用级全链路、飞书 Bot（M4）、校准看板/演示视频/`PROMPT_DESIGN`/`EVAL_REPORT`/`make eval`（M4–M5）、生产部署与压测均**未验收**，Mock 证据不得冒充真实模型/生产证据。
- 本记录不修改任何代码、测试或配置；不构成通过声明。
