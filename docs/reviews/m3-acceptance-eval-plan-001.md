# M3 验收与测试边界方案（m3-acceptance-eval-plan-001）

- 文档版本：v1.0（正式方案 · **待 Lead-2 复核后生效**；当前**未执行**）
- 起草人：evaluator（独立评审）
- 日期：2026-12-20
- 状态：**未执行 · 待复核**。M3 前端由 coder 在 task-11 实施中，`m3-candidate-N` 尚未冻结；本方案不构成任何通过声明。候选 tag 之前产生的构建、E2E、截图或探针结果一律不作为验收证据。
- 依据：[PROJECT_PLAN.md](../PROJECT_PLAN.md)（§5 场景一/二、§9 M3 行、§11）；[MODULE_DESIGN.md](../MODULE_DESIGN.md)（Mod-06/07、Mod-08、Mod-09、Mod-10）；[README.md](../../README.md)（API 契约、快速开始、里程碑）；[m2-acceptance-eval-plan-001.md](m2-acceptance-eval-plan-001.md)（v1.1）；[m2-review-003.md](m2-review-003.md)；[m2-signoff-001.md](m2-signoff-001.md)；task-11/task-12 的 D-M3 初稿。
- 当前基线：M2 已签收 `m2-accepted` → `9b33759`（代码基线 `m2-candidate-3` → `8b8166a`）；起草时 HEAD=`9b33759`、工作树干净（coder 随后会在 `web/` 并行写入，只读观察不等于候选基线）。
- 相关资产：[MODULE_DESIGN.md](../MODULE_DESIGN.md) Mod-10、[m2-signoff-001.md](m2-signoff-001.md)、`web/`（待实现）、`app/api/app.py`、`scripts/seed_demo.py`、`docs/assets/m3/`（待产出）。

> [PUA-DIAGNOSIS] 问题是 M3 是“看得见的交付”，最容易被 Element Plus 默认皮肤、静态假数据、只测 API 不测真实浏览器、jsdom 截图和 coder 自报 E2E 蒙混过关；证据是 Mod-10 明确要求浏览器实测两场景、截图证据、无控制台错误与无文字溢出，而 M2 签收时仓库尚无 `web/`、`GET /api/personas` 与 `GET /api/screenings` 的 `filename`/`job_title`；下一步是把冻结候选、独立 Playwright 探针、38 条可执行 P0、视觉/可用性/a11y 证据和未验收边界写死；验收信号是「基线不干净不开跑、任一 P0 无本轮独立证据不得签收、Mock 证据不冒充真实 LLM/外部服务」。

---

## 修订记录

| 版本 | 日期 | 修订依据 | 修订内容与原因 | 影响范围 |
| --- | --- | --- | --- | --- |
| v1.0 | 2026-12-20 | evaluator 初稿 + task-11/12 的 D-M3 初稿 | 正式方案初版：38 条 P0 断言（P0-M3-01..38）+ 6 项待 Lead-2 裁决口径（D-M3-01..06）；覆盖构建/托管、真实浏览器、场景一/二 UI 全流程、设计/可用性/a11y、演示引导、后端最小补充与回归、README、独立探针 | 待 Lead-2 复核后生效；生效前不用于开评 |

---

## 1. 结论摘要

| 项目 | 口径 |
| --- | --- |
| 验收对象 | M3 候选实现，最终以 `m3-candidate-N` 附注标签指向的 commit 为准 |
| M0/M1/M2 处理 | 已签收（M0-A；`m1-accepted`→`dc7c445`；`m2-accepted`→`9b33759`），按“冻结基线 + 累积回归”处理，不重开旧验收、不重评旧报告 |
| 正式签收锚点 | M2：`m2-accepted` → `9b33759`；M3：待 Lead-2 独立复跑门禁后打 `m3-candidate-N` 附注标签 |
| 判定规则 | P0 零容忍（任一 P0 未通过/未验收即不得签收）；P1 登记后可带风险签收；P2 只记录 |
| P0 断言 | 共 **38 条**（P0-M3-01..38），另有 6 项待确认口径 D-M3-01..06 |
| evaluator 写域 | 仅 `docs/reviews/**`；探针与临时数据放 `data/_eval/`（gitignored）或系统临时目录，跑完清理；不修改代码、测试、配置、主文档；不读/不绕过 `.env`；不 push |
| 正式验收报告 | `docs/reviews/m3-review-001.md`（候选评测完成后才能写）；后续候选 `m3-review-00N.md`；签收记录 `m3-signoff-001.md` 由 Lead-2 写 |
| 环境口径 | 后端 `.venv` Python 3.12 / SQLite；前端 Node v25.8.0 / npm 11.11.0（无 pnpm）；浏览器使用本机缓存 chromium-1243，**禁止重新安装浏览器**；Mock 模式两场景 UI 全流程是 M3 P0 |

**开跑总顺序（不可颠倒）：**

1. coder 完成 task-11 实现、测试、`web/dist` 构建与 `docs/assets/m3/` 截图，并按 task-11 各切片提交；
2. coder/Lead 处理全部未提交/未跟踪文件（含 `web/node_modules` 不入库、构建产物按 D-M3-01），确保 `git status --porcelain` 为空；
3. Lead-2 独立复跑门禁全绿后提交并打附注标签 `m3-candidate-N`，通知 evaluator 基线 commit；
4. evaluator 执行 §2 基线/环境门；
5. 基线冻结后 evaluator 按本方案完整复评，**自己写探针与 Playwright 脚本**，落盘 `docs/reviews/m3-review-001.md`；
6. Lead-2/用户确认签收、打回或建下一候选。

**顺序反了怎么办：** 任何在候选 tag 之前跑的构建、E2E、截图、覆盖率或探针结果都不作为验收证据；基线一动，之前证据全部作废，重新开始。验收运行期间若工作树被修改，立即停止并作废本轮结果。

---

## 2. 执行前置状态、G-1 与浏览器环境门

以下为起草时只读观察到的状态，evaluator 开跑时须重新核对；不一致即停，不做“按上次说的算”。

| 前置项 | 起草时状态 | 开跑要求 | 责任方 |
| --- | --- | --- | --- |
| HEAD / 工作树 | HEAD=`9b33759`（M2 签收），工作树干净 | `git rev-parse HEAD` == `git rev-parse m3-candidate-N^{commit}`；`git cat-file -t m3-candidate-N` == `tag`；`git status --porcelain` 为空 | coder/Lead |
| M3 代码 | `web/` 尚不存在；coder 正并行写入 | 前端、FastAPI 托管、M3 测试、E2E、截图、README 全部提交进 tag；不得留未提交候选改动 | coder/Lead |
| 前端依赖 | Node v25.8.0 / npm 11.11.0（无 pnpm）；registry 可达 | `web/package.json` + `web/package-lock.json` 提交；禁止全局包；依赖仅装 `web/`；不使用 pnpm/yarn 专属锁文件 | coder/Lead |
| 浏览器缓存 | 本机已缓存 chromium-1243；npx playwright 1.66.1 可用 | `@playwright/test` 版本必须与缓存的浏览器 revision 匹配（D-M3-02）；禁止 `playwright install`/下载浏览器 | coder/Lead |
| 后端解释器 / SQLite | `.venv` 为 uv CPython 3.12.11 / SQLite 3.50.4 | 与 pytest 同一个 `.venv` 解释器跑 M3 门禁与 G-1 | coder/Lead |
| M2 基线 | full 471、m0 322、m1 86、m2 63、unit 391、integration 75、e2e 18、redis 9；coverage 7 目录行 86.98%（7734/8892）/分支 72.67%（2141/2946） | tag 上全量/分层回归不得低于基线（新增 M3 测试只增不减）；无 skip/xfail 漂移 | coder/Lead |
| 文档/金标 | `validate_golden --strict`、`check_docs_consistency.py` PASS | tag 上继续 PASS；M3 README 与截图索引同步更新 | coder/Lead |
| 覆盖率口径 | `pyproject.toml` coverage source 七目录：`app/core, app/domain, app/services, app/engine, app/api, app/providers, app/skills` | M3 若新增 Python 生产模块须纳入 source；不得把新代码藏到分母外；前端代码不计入 Python 覆盖率但需 E2E 证据 | coder/Lead |

**G-1 环境门（写死）：**

1. 用 `.venv` 解释器在 `data/_eval/`（或等价临时目录）建库，确认 18 张业务表、WAL、`busy_timeout`、关闭重开可见、文件字节数 > 0；记录 Python/SQLite/OS/机器。
2. 检查 `node --version`、`npm --version`、`npm --prefix web ls --depth=0`（或在候选 tag 上 `npm ci` 后检查）；确认本地端口可监听、无需外网下载模型或浏览器。
3. **浏览器门**：用候选锁定的 `@playwright/test` 版本启动本机缓存 Chromium，读取 `browser.version()` 与可执行文件存在性；若 revision 不匹配导致无法启动，立即停，记 **未验收（浏览器环境阻塞）**，附原始报错；不得自动执行 `npx playwright install`，不得改用 jsdom 冒充视觉证据；替代证据路径只能由 Lead-2 书面裁决。
4. 不通过：不跑 E2E、不写“通过”；正式报告中该环境门标 **未验收**。

**E2E 数据隔离（写死）：**

- 后端以显式环境变量启动：`LLM_MODE=mock`，清空/禁用 `REDIS_URL`、`MINIO_*`、`MILVUS_*` 等外部连接；`DATABASE_URL=sqlite+aiosqlite:///<临时目录>/recruit.sqlite`、`CHECKPOINT_DB_PATH=<临时目录>/checkpoints.sqlite`、`LOCAL_OBJECT_DIR=<临时目录>/objects`；`CONFIG_DIR` 指向仓库只读 `config/`。
- 每次 E2E/探针使用独立临时目录；禁止写仓库默认 `data/`；开始前记录仓库 `data/` 与工作树状态，结束后确认未被污染。
- `scripts/seed_demo.py` 当前通过 `load_settings()` 读取上述环境变量（无 `--data-dir` 参数），evaluator 以环境变量隔离调用；coder 若新增 `--data-dir` 等 additive 选项须保持旧调用兼容（D-M3-05）。

---

## 3. M3 范围与冻结边界

### 3.1 纳入 M3 P0 验收的内容

以 `PROJECT_PLAN.md` M3 行（518）、`MODULE_DESIGN.md` Mod-10（342-357）与 task-11 D-M3 初稿为准，逐项核对是否存在、可运行、证据可独立复核：

| 模块 | M3 验收范围 |
| --- | --- |
| 前端技术栈与工程 | `web/` 下 Vue 3 + TypeScript + Vite + Element Plus + vue-router；统一设计 token；不引入 Tailwind/ECharts；锁文件提交；`npm run build` 可复现；`web/dist` 存在 |
| FastAPI 同源托管 | `/` 与 `/assets` 由 FastAPI 托管 `web/dist`；SPA 路由刷新回退 `index.html`；`/api/*` 不受影响；dist 缺失时优雅提示不崩溃；无 CORS 绕过；trace_id 透传 |
| 后端最小补充 | `GET /api/personas`（3 白名单角色元数据）；`GET /api/screenings` 增补 `filename`/`job_title`（可选 `job_id` 过滤，additive）；其余业务复用既有 API |
| 页面 1–6 | 工作台/岗位管理；上传与候选人排行；匹配报告；题单页；面试间（3 张选角卡 + SSE 流式 + 实时面板）；终评报告；HR 决策与反馈按钮 |
| 场景一 UI 全流程 | 新建岗位（贴 JD/上传 JD）→ 上传简历 → 创建筛选 → 候选人排行（总分/flag/状态/维度筛选）→ 匹配报告（总分环、11 维拆解、证据高亮定位、学历加分、硬门槛、蓝军复核、注入 flag）→ HR 四决策（通过/待定/驳回/淘汰 + 理由必填）与 `decision_feedback` 落库 |
| 场景二 UI 全流程 | 题单页（覆盖矩阵、题卡、类别/难度筛选、5·3·1 锚点、追问方向、参考答案要点、校验状态、锁版、导出 JSON/MD）；面试间（3 张选角卡、SSE 流式、右侧面板、刷新重连、≥6 轮 Mock、可提前结束）；终评报告；HR 终局三态 + 理由；反馈按钮写库 |
| 演示引导与模式 | Mock 标识来自 `/api/health` 且页面明显可见；空状态给可执行引导（如 `seed_demo` 命令）；`scripts/seed_demo.py` 可运行；不污染仓库 `data/` |
| 设计/可用性/a11y | 深色顶栏/侧栏 + 浅色卡片基调、统一 token、非 Element 默认模板感；空/加载/错误/Toast；≥1280 与平板关键宽度无横向滚动/文字溢出；中文文案；label/aria-label/对比度/键盘可达；导航无死链 |
| 质量证据 | 真实浏览器（非 jsdom）截图 ≥7 张存 `docs/assets/m3/` 且可独立复核；控制台无 error、无未处理 Promise、无页面 4xx/5xx（预期负例除外）；Playwright E2E 可重复运行 |
| 文档与回归 | M2 签收口径更新；M3 启动/构建/E2E/截图索引；未验收边界如实；全量/契约/覆盖率/金标/文档一致性/卫生扫描不回归 |

### 3.2 明确不在 M3 P0 内（不得据此扣 M3 P0）

以下属于 **M4/M5 或后续里程碑**，在本方案中记 **未验收**，不得宣称已完成，也不作为 M3 P0 失败项：

- 校准看板（反馈列表、HR 一致率、题质量、Prompt 版本对比）；
- 演示视频（≥2min 录屏）与脚本定稿；
- `docs/PROMPT_DESIGN.md`、`docs/EVAL_REPORT.md`、`docs/CHALLENGES.md`；
- 飞书 Bot/卡片/回执；
- 真实 LLM 输出质量与真实 DeepSeek 全流程；
- 真实 Milvus/MinIO 应用级全链路、真实 Redis 下完整 API 面试全流程；
- 生产部署、Docker 生产验证、压测、并发容量；
- `make eval` / `scripts/run_eval.py`。

**但** Mock 模式下两场景前端全流程走通是 M3 P0；`scripts/seed_demo.py` 与 Mock 标识是 M3 P0；截图（不是视频）是 M3 P0；不得以“前端是演示页”降级真实浏览器验收。

### 3.3 冻结契约与待裁决口径（D-M3）

| ID | 待确认问题 | 建议口径（待 Lead-2 裁决） | 影响 P0 |
| --- | --- | --- | --- |
| D-M3-01 | `web/dist` 是否提交入库？ | 建议：候选 tag 必须包含可复核构建路径；是否入库按 Lead 决定。若入库，`git ls-files web/dist` 可见且与从 clean 副本 `npm ci && npm run build` 结果语义一致；若不入库，README 明确构建命令，evaluator 在候选副本构建后验证托管。`web/node_modules` 永不入库 | P0-M3-02/03/36 |
| D-M3-02 | `@playwright/test` 版本与缓存 chromium-1243 的匹配/降级 | 建议：coder 在 `web/package.json` 精确锁定能直接使用缓存 chromium-1243 的版本（先验证 1.66.1），E2E 不下载浏览器；若 evaluator 环境实测不匹配且 lead-2 不批准替代，记未验收（环境阻塞），不得用 jsdom 或新装浏览器绕过 | P0-M3-07/08/35 |
| D-M3-03 | `web/dist` 缺失时 `GET /` 的精确状态码/内容 | 建议：app 正常启动，`/` 返回可读提示（HTML 引导页或统一信封 JSON；状态 200 或 503 均可接受），无 Traceback/500 堆栈；`/api/health` 仍 200；`/api/*` 契约不变 | P0-M3-05 |
| D-M3-04 | M3 后端新增测试是否加 `m3_contract` marker？ | 建议：由 coder 给 M3 新增后端契约测试加 `m3_contract` marker（或统一命名 `tests/test_m3_*.py`），evaluator 用 `-m m3_contract` 与文件路径双通道定向运行；M0/M1/M2 既有 marker 不得重分类/删减 | P0-M3-33/34/35 |
| D-M3-05 | `seed_demo.py` 数据隔离方式与新增参数 | 建议：保持环境变量隔离（`DATABASE_URL`/`CHECKPOINT_DB_PATH`/`LOCAL_OBJECT_DIR`），`seed_demo.py` 至少可在隔离环境 rc0 灌入 JD/简历/种子题；新增 `--data-dir` 仅 additive；E2E 不写仓库 `data/` | P0-M3-32/38 |
| D-M3-06 | “题库”与反馈按钮的产品语义 | 建议：M3 的“题库/题单页”指每场筛选产出的已锁版 QuestionSet（覆盖矩阵/题卡/锁版/导出），不做独立题库 CRUD；反馈按钮复用既有 `POST /api/decisions`（场景一四决策）与 `/api/interviews/{id}/hr-decision`（场景二三决策）写入 `decision_feedback`，不新增重复反馈表；校准看板留 M4 | P0-M3-18/21/30 |

未在候选 tag 前由 Lead-2 裁决的 D-M3 项，按本方案“建议口径”执行并在报告中披露；不得用未裁决为由跳过 P0 检查。

---

## 4. 验收环境、命令与时间预算

### 4.1 命令清单（候选 tag 后由 evaluator 执行并记录实际输出）

```bash
# 1) 基线与标签
git status --porcelain
git rev-parse HEAD
git rev-parse m3-candidate-N^{commit}
git cat-file -t m3-candidate-N
git log --oneline -5

# 2) 前端依赖与构建（禁止安装浏览器）
PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm --prefix web ci
npm --prefix web run build
ls web/dist web/dist/assets

# 3) 后端回归
.venv/Scripts/python.exe -m pytest -o addopts="" -q            # 至少 1 次全量；另一轮可独立进程复跑
.venv/Scripts/python.exe -m pytest -m m0_contract -o addopts="" -q
.venv/Scripts/python.exe -m pytest -m m1_contract -o addopts="" -q
.venv/Scripts/python.exe -m pytest -m m2_contract -o addopts="" -q
.venv/Scripts/python.exe -m pytest -m m3_contract -o addopts="" -q   # 若 D-M3-04 生效
.venv/Scripts/python.exe -m pytest tests/test_redis_cache.py -q
.venv/Scripts/python.exe scripts/validate_golden.py --strict
.venv/Scripts/python.exe scripts/check_docs_consistency.py

# 4) 覆盖率（七目录，与 M2 同口径）
.venv/Scripts/python.exe -m coverage run --branch \
  --source=app/core,app/domain,app/services,app/engine,app/api,app/providers,app/skills \
  -m pytest -o addopts="" -q
.venv/Scripts/python.exe -m coverage json -o data/_eval/coverage_m3.json
```

- 前端建议同时记录 `node --version`、`npm --version`、`npm --prefix web ls --depth=0`、Playwright 包版本、Chromium 版本。
- 所有命令使用隔离环境变量；不读取、不打印 `.env`；不修改测试/评分/断言来“通过”。
- 临时目录放 `data/_eval/`（gitignored）或系统临时目录，**不要落仓库根** `tmp*`；跑完清理，最终工作树仅 `?? docs/reviews/m3-review-001.md`。

### 4.2 建议超时与最小时长预算

| 阶段 | 建议超时 | 最小预算/说明 |
| --- | --- | --- |
| `npm ci` | 300s | 仅装 `web/` 依赖、`PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1`；网络失败记环境阻塞 |
| `npm run build` | 180s | 生成 `web/dist/index.html` 与 assets；记录 rc 与耗时 |
| 全量 pytest | 300s | M2 基线 471 约 105–115s；M3 新增后允许增长，不设人为超时误杀 |
| 契约/分层测试 | 各 120s | m0/m1/m2/m3、unit/integration/e2e、redis；记录每项计数 |
| 覆盖率全量 | 480s | M2 约 140s；M3 新增后可增长 |
| Playwright 两场景 E2E（evaluator 独立探针） | 480s | 启动服务+seed 约 30s；场景一 UI ≤120s；场景二 ≥6 轮 ≤180s；报告/HR ≤60s；截图/可用性 ≤120s |
| 截图/无障碍/响应式探针 | 180s | 至少 1280 与平板宽度两轮、全部页面导航 |
| 文档/卫生扫描 | 60s | 中文注释、manifest JSON、绝对路径、密钥、`node_modules/dist` 入库检查 |

时间超出但进程未结束时先记录日志；超时判失败须区分“环境慢/网络慢”和“功能挂起”，不得用超时掩盖断言失败。

### 4.3 真实浏览器证据规范

- 必须使用 Playwright 驱动的真实 Chromium（缓存 `chromium-1243` 或与 D-M3-02 匹配的缓存版本）；**禁止 jsdom、happy-dom、静态 HTML 字符串断言替代视觉/交互证据**。
- evaluator 自己编写并运行探针脚本（放 `data/_eval/m3_probe/`），不直接运行 coder 的 E2E 来替代独立验证；coder 的 `web/e2e/` 与截图可作为交付物审计对象。
- 截图必须为真实 PNG（非空、非纯色、非错误页），保存于 `docs/assets/m3/`；每张截图与页面路由/状态/数据场景对应，README 提供索引。
- 控制台采集：`page.on('console')` 捕获 `error`；`page.on('pageerror')`；`page.on('requestfailed')`；`page.on('response')` 记录 >=400 响应。预期负例（如空白理由 422）单独标记，不计入正常流程噪声，但 UI 必须给出可读错误反馈。
- 页面文字使用中文；记录 viewport 1280×800 与平板约 768×1024（或 820×1180）两种宽度。

---

## 5. P0 验收矩阵（38 条）

> 口径：每条均要求 evaluator 在候选基线独立执行并记录实际输出；仅“代码存在”不算通过。除特别说明外，均默认使用 Mock LLM + 隔离临时数据目录 + 真实 Chromium。P0 零容忍。

### G0 基线、构建、托管（6 条）

| ID | 验收项 | 口径 / 检查命令或探针 | 通过标准（含超时） |
| --- | --- | --- | --- |
| P0-M3-01 | 候选基线冻结 | `git rev-parse HEAD`、`git rev-parse m3-candidate-N^{commit}`、`git cat-file -t`、`git status --porcelain`、`git diff --stat 9b33759..HEAD`；记录候选 commit | HEAD==tag commit；tag 为 annotated；起始工作树为空；候选 diff 仅限 task-11 授权路径（`web/`、`app/`、`tests/`、`scripts/`、`README.md`、`docs/assets/m3/`）；无 docs/reviews 改动；无 `.env`/key 入库 |
| P0-M3-02 | 前端依赖与可复现构建 | 检查 `web/package.json`、`web/package-lock.json`；`PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm --prefix web ci`；`npm --prefix web run build`；检查 `web/dist/index.html`、`web/dist/assets`；`git ls-files web/node_modules` | 锁文件存在且与 package.json 一致；`npm ci` rc0 ≤300s；`npm run build` rc0 ≤180s；dist 生成非空 index 与带 hash 的 JS/CSS 资产；`web/node_modules` 未被跟踪；未引入 Tailwind/ECharts；无全局包依赖 |
| P0-M3-03 | FastAPI 同源托管 `/`、`/assets` 与 `/api/*` 隔离 | 用隔离 env 启动 `app.main:app`（uvicorn，监听随机本机端口）；GET `/`、`GET` index 中引用的 JS/CSS asset、GET `/api/health`、GET `/api/not-exist`；响应头检查 `Access-Control-Allow-Origin` | `/` 200 `text/html` 且含 SPA 根节点/构建资产引用；asset 200 且 content-type 正确（js/css）；`/api/health` 200 统一信封、不受前端回退影响；未知 `/api/*` 返回 JSON 404 信封而非 index；无 `Access-Control-Allow-Origin` 响应头（无 CORS 绕过） |
| P0-M3-04 | SPA 路由刷新回退与深链 | 直接 GET/刷新 `/jobs`、`/screenings/<id>`、`/question-sets/<id>`、`/interviews/<id>`（以实际路由表为准，覆盖 4 类页面）；GET 不存在的非 API 路由 | 任意 SPA 路由直接访问/刷新返回 200 HTML（index），不 404；浏览器刷新后页面按路由渲染；未知非 API 路由不应返回 JSON API 错误；带点号的静态资源 404 不误回 index；刷新后 API 数据从后端恢复 |
| P0-M3-05 | `web/dist` 缺失优雅降级 | 用 `create_app(frontend_dist_dir=<空临时目录>)` 建临时 app（或临时移走 dist 后启动独立实例），GET `/`、GET `/assets/missing.js`、GET `/api/health`；检查响应体无 Traceback | app 正常启动不崩溃；`/` 返回可读提示（HTML 或统一信封 JSON；200 或 503，按 D-M3-03），不泄露堆栈/绝对路径；`/api/health` 仍 200；`/api/*` 正常；不因 dist 缺失影响后端测试 |
| P0-M3-06 | trace_id 透传、同源离线运行与无外部请求 | API 探针带 `X-Trace-ID: t-m3-probe` 调用 `/api/health`、`/api/personas`、`/api/screenings`、创建/读取；浏览器记录所有 request URL，检查页面是否请求外部域名/CDN/字体；`document.fonts`/静态资源全部同源 | 响应 `X-Trace-ID` 回传且 body `trace_id` 一致；错误响应保留统一信封；浏览器正常流程所有请求均同源（本机 API/静态资源），无外部 CDN/外链字体/远程图片依赖；页面断网仍可完成 Mock 流程（除本机服务外无网络依赖） |

### G1 真实浏览器渲染、设计与可用性（6 条）

| ID | 验收项 | 口径 / 检查命令或探针 | 通过标准（含超时） |
| --- | --- | --- | --- |
| P0-M3-07 | 真实浏览器启动、无控制台错误与未处理 Promise | evaluator 独立 Playwright Chromium 启动；记录 `browser.version()`、executablePath 是否来自缓存；正常流程全程监听 console/pageerror/requestfailed/response；覆盖两场景全流程 | 真实 Chromium 可启动（非 jsdom）；正常流程中 `console.error` 事件=0、pageerror=0、unhandledrejection=0（通过 `page.addInitScript` 监听 `unhandledrejection`）；正常流程无 4xx/5xx（预期负例除外）；E2E 总耗时 ≤480s；记录浏览器版本与缓存来源 |
| P0-M3-08 | 真实截图交付与独立复核 | 检查 `docs/assets/m3/`：PNG 文件数 ≥7、对应工作台/上传排行/匹配报告/题单/面试间流式+实时面板/终评报告/HR 决策反馈；读取 PNG 校验尺寸/非空/非纯色；evaluator 自己重新截图至少 7 张到 `data/_eval/m3_shots/` 并逐张查看；核对 README 截图索引 | coder 截图 ≥7 张真实 PNG，主题齐全、内容非空、非错误页、尺寸 ≥1280×720（或清晰展示对应页面）；evaluator 独立截图 ≥7 张与交付主题对应；README 索引路径全部存在；截图不含真实 PII/密钥；图像可被 `read_image` 正常读取 |
| P0-M3-09 | 统一设计 token 与视觉基调 | 只读检查 `web/src` 样式 token 定义与使用；Playwright 计算关键元素 `getComputedStyle`：顶栏/侧栏、卡片背景、主按钮、标题/正文/次要文字、边框/圆角/间距变量；检查是否引用 Element Plus 默认主题原样 | 存在集中设计 token（CSS custom properties 或等价设计变量）且顶栏/侧栏/卡片/按钮/文字使用 token；顶栏与侧栏为深色基调（计算亮度明显低于浅色卡片背景），卡片为浅色；主色/圆角/字体层级一致；视觉审查（evaluator 看截图）非 Element Plus 默认白底模板感；无未替换的默认 Element 主色作为产品主色 |
| P0-M3-10 | ≥1280 与平板宽度无溢出/遮挡 | Playwright 设置 viewport 1280×800 与 768×1024（或 820×1180）；遍历页面 1–6 与报告/决策态；测量 `document.documentElement.scrollWidth/clientWidth`、关键容器 `scrollWidth/clientWidth`、每个 button/heading/table 可见边界；截图人工复核 | 1280 宽度下页面无横向滚动（`scrollWidth <= clientWidth + 1`）；平板宽度下无横向滚动或关键内容被裁剪（表格可横向滚动容器内滚动，但页面本身不溢出）；无文字溢出按钮/卡片边界、无重叠遮挡；两宽度均能完成导航与关键点击 |
| P0-M3-11 | 空/加载/错误/Toast 状态 | 浏览器用空临时库访问各页面看空状态（含可执行引导命令）；对 `/api/jobs`、`/api/screenings` 等 2 个只读接口 route 延迟 1.5s 观察 loading/skeleton；route 返回 500 或断网观察错误态；执行一次保存/决策观察 Toast | 空数据页面显示中文空状态与下一步引导（如 seed_demo 命令），不是白屏/控制台错误；慢请求期间有 loading/骨架/禁用态；API 失败显示可读错误与重试/返回入口，不显示假数据/0 值冒充；成功/失败操作有 Toast 且可自动消失；错误态不泄露堆栈/绝对路径 |
| P0-M3-12 | 中文文案、基础可访问性与导航无死链 | 页面 `lang`、文本扫描（lorem/TODO/未翻译英文内部占位）；DOM 检查 input/select/textarea 有 label/aria-label/placeholder 关联、button 有可访问名称（文字或 aria-label）、图片 alt；键盘 Tab 走主流程并可见焦点；计算关键文字/背景对比度；逐个点击导航项确认目标与 HTTP 状态 | 主要页面为中文文案、`html lang="zh-CN"`（或等价）；无 lorem/明显开发占位；所有表单控件有可访问名称、图标按钮有 aria-label；Tab 可到达顶部导航与主要按钮且焦点可见；关键正文/按钮对比度 ≥4.5:1（大号文字/图形 ≥3:1）；全部导航项可达有效页面，无 404/死链/空白页 |

### G2 场景一 UI 全流程（8 条）

| ID | 验收项 | 口径 / 检查命令或探针 | 通过标准（含超时） |
| --- | --- | --- | --- |
| P0-M3-13 | 工作台/岗位列表与新建岗位（贴 JD/上传 JD） | Playwright 打开工作台；验证岗位列表与状态；分别用粘贴 JD 文本与上传 JD 文件创建岗位（覆盖 1 个新岗位）；提交非法空表单观察校验；API/DB 回查岗位 | 新岗位出现在列表且 API/DB 可查到；含 JD 关键字段（title/技能等）与状态；粘贴与上传两路径均可用；非法输入有前端校验或可读 API 错误，不产生脏数据/未处理 Promise；刷新后岗位仍在 |
| P0-M3-14 | 上传简历与创建筛选 | UI 上传 ≥2 份简历（multipart），观察上传进度/结果；选择岗位创建筛选；等待运行到 `awaiting_hr` 或预期状态；API/DB 核对 `screenings` 与 `documents` | 上传成功并有进度/完成反馈；重复文件幂等提示或状态合理；创建筛选后 UI 显示运行/等待 HR 状态；页面不重复提交；`GET /api/screenings` / DB 可查到对应应用；无控制台错误 |
| P0-M3-15 | 候选人排行与维度/状态筛选 | 打开候选人排行页；核对总分、关键 flag、状态（awaiting_hr/rejected_hard_gate 等）；验证 `filename`/`job_title` 展示；按维度/flag/状态筛选，检查列表变化；对照 API 原始值 | 排行显示总分/flag/状态/候选人文件名与岗位名；数值与 API/DB 一致；筛选条件实际过滤列表且空结果有提示；不把硬门槛/待人工项展示成可 HR 决策的可操作项；排序/刷新后状态一致 |
| P0-M3-16 | 匹配报告 11 维拆解、总分环与规则展示 | 打开一条可决策候选的匹配报告（另检查一条硬门槛候选）；核对总分环、11 维拆解表的分数/权重/引用/gap/置信度、学历加分、硬门槛结果、蓝军复核、注入 flag；API/DB 对照 | 11 个维度全部展示（含低分/gap），分数与权重/聚合值与 API 一致；总分环显示正确；学历加分/硬门槛/蓝军复核/注入 flag 均有明确展示（无则明确“无”而非缺失）；硬门槛候选显示只读/不可决策状态；无臆造维度 |
| P0-M3-17 | 证据高亮可点击定位原文 | 在匹配报告点击至少 2 条引用/证据项；核对右侧/下方原文面板对应 quote 被高亮，引文与原文逐字匹配；切换引用后高亮更新；无证据维度不崩溃 | 点击引用可定位到底层原文高亮片段（含 offset/文本匹配可复核）；多条引用切换正确；长文本可滚动/不遮挡；无 quote 时显示“无证据/缺证据”状态而非空高亮；刷新后不丢报告内容 |
| P0-M3-18 | HR 四决策、理由必填与反馈落库 | UI 对场景一候选分别测试：待定（挂起）、驳回（生成新版本）、淘汰（空理由与有理由）、通过；核对 API `/api/decisions` 与 DB `decision_feedback`；检查前端禁/提示与错误显示 | 四决策入口可用（驳回仅场景一）；理由必填：淘汰空理由前端阻止或后端 422 提示且不落终局；合法决策后状态/新版本正确；`decision_feedback` 写入对应 decision/reason/operator；重复操作给出幂等/只读反馈；刷新后状态保持 |
| P0-M3-19 | 待定挂起、驳回新版本与硬门槛只读状态 | UI 走待定后回到候选/详情确认挂起；驳回后确认旧版本只读、新版本出现/可继续；硬门槛候选确认无 HR 决策或明确 read-only；API 返回 409 时 UI 展示可读反馈 | 待定不结束流程且状态可见；驳回触发新 `run_version`，旧版本不可再决策；硬门槛候选不出现可执行 HR 按钮（或服务端拒绝时 UI 可读显示）；409 `SCREENING_NOT_ACTIONABLE`/`RUN_READ_ONLY` 等错误以中文反馈，不白屏/不假成功 |
| P0-M3-20 | 场景一深链刷新与错误恢复 | 在岗位/排行/匹配报告路由刷新浏览器；从错误响应（如不存在 application 的详情路由）进入；检查导航/返回 | 刷新后根据 URL 恢复对应页面与数据；不存在的 application 显示可读“未找到/返回列表”状态，不崩溃；浏览器前进/后退可用；无控制台 error |

### G3 场景二 UI 全流程（11 条）

| ID | 验收项 | 口径 / 检查命令或探针 | 通过标准（含超时） |
| --- | --- | --- | --- |
| P0-M3-21 | 题单页：覆盖矩阵、校验状态与锁版 | 选择已锁版题单的 application；打开题单页；核对覆盖矩阵（must-have × 题目）、校验状态、锁版标记/version/hash；尝试修改题单（若有控件）确认只读；API 对照 | 覆盖矩阵渲染所有 must-have 与题目映射；校验/锁版状态与 API 一致；锁版题单只读、不提供可提交修改入口；无题单时显示空状态/生成指引；11 维度覆盖信息可读 |
| P0-M3-22 | 题单题卡信息完整性与筛选 | 检查题卡字段：类别、难度、考察点、5·3·1 锚点、追问方向、参考答案要点；切换类别/难度筛选并验证卡片集合变化；无匹配筛选显示空状态 | 题目卡片包含类别/难度/考察点/5·3·1 锚点/追问方向/参考答案要点（缺失字段明确标注）；类别与难度筛选真实生效并可清除；题号/题量与锁版一致；无截断/换行重叠 |
| P0-M3-23 | 题单导出 JSON 与 Markdown | 点击导出 JSON/MD 按钮；捕获下载或打开响应；校验 JSON 可解析、含题单问题/版本/ID；Markdown 为非空文本含题目内容；对照锁版 | 两种导出均成功（下载文件名合理或内容类型正确）；JSON 合法且题目数量/ID 与页面一致；Markdown 含题面与结构；导出不会改动题单；失败时有可读错误提示 |
| P0-M3-24 | 面试间 3 张选角卡与创建面试 | 页面调用 `GET /api/personas` 渲染 3 张人设卡（严厉技术总监/亲切 HR/结构化用人经理）：label/描述/版本/可用状态；选择一张并创建面试；检查 DB `interviews` 锁角、初始无 LLM 调用；尝试未知/不可用角色（如通过 API 或篡改） | 3 张卡实际来自 API，非硬编码假数据；字段齐全（id/label/version/description/available/prompt_hash 截断展示可）；选择后创建成功并进入面试间；DB `persona_locked=1`、`persona_id`/`prompt_hash` 与所选一致；创建过程无 LLM 调用（MockProvider 计数或用 API 探针验证）；未知角色被拒并显示错误 |
| P0-M3-25 | 面试间 SSE 流式与右侧实时面板 | 提交首轮回答；监听 `POST /answers` 后续 SSE 或流式渲染：验证回复分块逐步出现（至少 2 个中间更新/多个 DOM 变化片段）；检查右侧面板：阶段、当前题、追问次数、覆盖度、记忆摘要、实时维度分、结束按钮；API 快照对照 | 回复以流式 chunk 渲染（非一次性整段白屏后出现，记录 chunk 次数/时序）；右侧面板所有要求字段存在且随轮次更新；当前题/追问次数/覆盖度/维度分与 API/DB 状态一致；总分/维度无数据显示占位而非伪造 0 分；结束按钮可用且不影响流式进行 |
| P0-M3-26 | 面试间 ≥6 轮 Mock 全流程 | 通过 UI 连续提交 ≥6 轮有效回答（可覆盖不同题目/追问）；观察轮次提示、当前题与追问预算、实时维度分、覆盖度；直至 `awaiting_hr` 或达到配置上限；API/DB 核对 turn 数/消息数/无重复 | 至少 6 轮完整走通；每轮消息唯一、轮次递增；追问预算显示准确；达到终场后 UI 展示待 HR 状态并可进入报告；无重复轮次/重复消息；Mock 标识全程可见；总耗时 ≤180s |
| P0-M3-27 | 面试间刷新重连与状态恢复 | 完成 2 轮后刷新页面；验证消息与右侧面板恢复；在流式期间断开/刷新或模拟 SSE 重连（Last-Event-ID/服务端恢复）后再继续回答直到终场；对比 DB | 刷新后历史消息/轮次/当前题/维度分从 SQLite 恢复，不丢不重；重连后不重复展示已收 chunk/不丢后续回复（允许重发上下文 turn_start）；续答后 turn_no 连续、无重复业务行；继续流程可到 awaiting_hr |
| P0-M3-28 | 提前结束与未充分考察展示 | 进行 1–2 轮后点击“结束面试”并确认（验证取消路径）；观察跳转/状态；检查终评报告 `unexamined_items` 与维度分；API/DB 对照 | 取消不结束；确认后调用结束接口并到 `awaiting_hr`；未答维度/题目标“未充分考察”，dimension 分不伪造数值（null/未充分考察）；报告与 API/DB 一致；页面给出确认真实后果的文案 |
| P0-M3-29 | 终评报告完整展示 | 打开 `awaiting_hr` 与 `completed` 两种终评报告；逐项核对：逐题分+原文引用、维度分、沟通分、优势、风险点（严重度+轮次引用）、下一轮建议、录用建议、未充分考察项、人设快照/prompt 元数据摘要；API/DB 对照；未结束面试访问报告的错误态 | 所有字段展示且数值/引用/建议与 API 一致；风险有严重度与轮次引用（无风险时明确显示“无”并说明覆盖限制）；未充分考察项可见；`awaiting_hr` 与 `completed` 均可读；不存在的面试显示可读错误；不泄露原始 PII/内部堆栈 |
| P0-M3-30 | 面试间 HR 终局三态、理由必填与反馈落库 | 在 `awaiting_hr` 页面操作：待定（空/有理由）、淘汰（空理由/有理由）、通过（可空理由）；核对状态/`pending_rounds`/终局/DB `decision_feedback`；终局后确认只读；刷新 | 通过/待定/淘汰三态可用；淘汰空/空白理由阻止并提示（或 422 可读错误），不写异常终局；待定保持 `awaiting_hr` 且 `pending_rounds` 递增；通过/淘汰完成终态；`decision_feedback` 记录正确 decision/reason/operator；终局后按钮禁用/再操作有 409 可读提示；刷新状态保持 |
| P0-M3-31 | 面试间错误/负例与会话隔离 | 对新面试触发空回答/跳号（若 UI 可构造）或拦截 API 返回 409/500；用同一 application 或新 application 开第二场面试，验证不显示前一场消息/记忆；检查 `/api/health` Mock 标识与错误提示 | 负例有中文可读反馈且不产生重复消息/假回复；API 失败的 SSE/回答显示错误态并可重试，不伪造面试官回复；两场面试消息/记忆/报告隔离（DOM 与 API 双查）；Mock 标识来自 `/api/health` 且在面试间可见；刷新不串会话 |

### G4 演示模式、后端补充、回归与文档（7 条）

| ID | 验收项 | 口径 / 检查命令或探针 | 通过标准（含超时） |
| --- | --- | --- | --- |
| P0-M3-32 | Mock 标识、演示引导与 `seed_demo` 隔离运行 | 隔离环境调用 `scripts/seed_demo.py --json`（清空外部服务 env、临时 DB/对象目录）；检查输出与 DB 的 jobs/resumes/documents；启动 API 看 `/api/health` mode；空库打开 UI 看空状态引导；对比仓库 `data/` 前后状态 | `seed_demo.py` rc0，示例 JD/简历/知识库种子写入临时库，不写仓库 `data/`；`/api/health` 返回 `mode=mock`（及兼容 fallback 状态）；UI 明显展示 Mock 徽标（≥工作台/面试间）；空状态显示可执行引导命令（与 README 一致）；重复执行幂等或明确提示；无外部请求/密钥泄露 |
| P0-M3-33 | `GET /api/personas` 契约与安全 | API 探针 GET `/api/personas`（带/不带 trace header）；核对统一信封、3 个白名单 id、字段、prompt_hash 独立复算（`persona_prompt_hash`）；检查响应不含完整 persona/core 文本/密钥/PII；调用不触发 LLM/不需写库 | 200 统一信封；恰好 3 个白名单角色（`strict_tech_director`、`friendly_hr`、`structured_hiring_manager`）；每项含 id/label/version/description/available/prompt_hash（64 hex，与独立复算一致）；不含完整 prompt/core 内容或凭据；不含未知角色；GET 前后 DB 无业务写入（或只读连接）；trace 回传 |
| P0-M3-34 | `GET /api/screenings` 增补字段与兼容 | API 探针创建/读取筛选记录；GET `/api/screenings`、`?application_id=`、`?job_id=`（若实现）、`?limit=`；核对新增 `filename`/`job_title` 与 DB/job/application 关联；对照既有字段；运行既有 M0/M1/M2 测试 | 列表项保留既有全部字段（additive），新增 `filename`/`job_title` 非空且正确匹配对应 application/resume/job；`job_id` 过滤若实现需实际过滤且未知 job 返回空集；limit/application_id 行为不回归；单个筛选 GET 不破坏；无 N+1 超时（≤120s） |
| P0-M3-35 | 后端回归、M3 新测试与覆盖率门槛 | 独立运行全量 pytest、m0/m1/m2/m3（若启用）契约、unit/integration/e2e、redis、coverage 七目录、golden strict、check_docs；记录实际计数/耗时与覆盖率 | full ≥471 且无失败/skip/xfail 新增（至少独立进程跑 1 次；建议 ×2 稳定性）；m0==322、m1≥86、m2≥63、unit≥391、integration≥75、e2e≥18、redis==9 全部通过不回归；M3 新增测试被收集并通过；7 目录聚合行 ≥86.98%、分支 ≥72.67%（实测值写入报告，不跌破 M2 基线）；`validate_golden --strict` PASS；`check_docs_consistency.py` PASS |
| P0-M3-36 | 代码卫生、安全与仓库边界 | 中文注释/docstring 扫描；manifest 扩展名扫描（禁止 `manifest.yaml`）；绝对路径/密钥/调试残留扫描（新文件、`web/dist`、README）；`git ls-files` 查 `.env`/`web/node_modules`/`data/`/构建产物；检查浏览器 bundle 不含 API Key/绝对路径；无 debug 弹出/console.log 敏感数据；测试临时物不入库 | 中文注释/docstring 无违规；无 `manifest.yaml`；改动与新文件中无真实密钥、无系统绝对路径、无 `.env`、无 `data/`/`node_modules` 入库、无临时 db/pytest 缓存；构建产物中无密钥/绝对路径/源码映射敏感泄露；无 `console.log` 输出 token/PII；`git status --porcelain` 干净（仅评审报告在仅评审时例外） |
| P0-M3-37 | README 与文档口径一致性 | 阅读 README 相关章节与 `docs/assets/m3/`；核对 M2 签收数字（`m2-accepted`→`9b33759`、`m2-candidate-3`→`8b8166a`、P0 36/36、full 471、变异 16/16）、M3 启动/构建/E2E 命令、截图索引、未验收边界；运行 `check_docs_consistency.py`；检查历史数字（88.37%/分支 73.93% 等）保留 | README 明确 M3 当前状态（候选/已验收按实际）与未验收项，不把 Mock 写成真实模型；M3 启动/构建/E2E/截图索引命令可执行、路径均存在；M2 签收口径正确；不删历史必备数字；本地 Markdown 链接全部存在；`check_docs_consistency.py` PASS（6 份文档）；截图索引与 `docs/assets/m3/` 一致 |
| P0-M3-38 | 两场景浏览器端到端串联（M3 总闭环） | 用 evaluator 独立 Playwright 脚本在同一隔离数据目录、同一浏览器会话中：新建岗位→上传简历→创建筛选→查看排行/匹配报告→HR 通过→打开/锁版题单→创建面试（选角）→≥6 轮 SSE 面试（中途刷新 + 重连）→终评报告→HR 终局→反馈落库；全程记录 console/network/截图与 DB 校验 | 一条真实浏览器旅程从场景一开始到场景二终局全部走通（无手动改库/绕 UI 补数据）；关键页面均有真实数据渲染与截图；刷新/重连不丢状态；最终 `decision_feedback` 与报告落库可回读；全程无控制台 error/未处理 Promise/非预期 4xx5xx；总耗时 ≤480s；Mock 标识全程可见 |

---

## 6 独立探针清单（PI-01..10）

以下探针由 evaluator 在候选 tag 后自行编写并执行，放 `data/_eval/m3_probe/`（跑完清理）；不得只复述 coder 测试或自报结果。

| 编号 | 探针 | 覆盖 P0 | 关键输出 |
| --- | --- | --- | --- |
| PI-01 | 基线与环境门探针 | 01、02、35 | commit/tag 对象、工作树状态、Node/npm/Playwright/Chromium 版本、`npm ci`/build rc 与耗时、G-1 建库重开 18 表/字节数 |
| PI-02 | 托管/SPA/dist 缺失/无 CORS 探针 | 03、04、05、06 | HTTP 状态/content-type/响应头；asset hash 引用；SPA 路由刷新；dist 缺失实例；`/api/*` 与 trace_id；`Access-Control-Allow-Origin` 不存在 |
| PI-03 | 后端补充契约探针 | 06、33、34 | `GET /api/personas` 3 角色字段与独立复算 prompt_hash；响应不含完整 persona/core/密钥；`GET /api/screenings` 新旧字段、`job_id` 过滤与 DB 对照；只读无写入 |
| PI-04 | 场景一 Playwright 独立探针 | 07、08、11、13–20 | 真实浏览器完整场景一：截图、console/network 日志、11 维/证据高亮/HR 四决策/驳回新版本/硬门槛只读、DB `decision_feedback` 回查 |
| PI-05 | 场景二 Playwright 独立探针 | 07、08、11、24–31 | 3 选角卡、SSE chunk 时序、右侧面板、≥6 轮、刷新重连、提前结束、终评字段、HR 三态/理由、会话隔离、DB 回查 |
| PI-06 | 设计/可用性/a11y/响应式探针 | 09、10、11、12 | token/样式采样、深色顶栏+浅色卡片计算亮度、1280 与平板溢出测量、label/aria/键盘/对比度检查、导航链接状态、中文文案扫描 |
| PI-07 | 演示/Mock/空状态/seed_demo 探针 | 11、24、31、32 | 隔离环境 seed_demo rc0 与 DB 写入摘要、`/api/health` mode、UI Mock 徽标、空状态引导、仓库 `data/` 前后对比 |
| PI-08 | 回归/覆盖率/文档/卫生探针 | 35、36、37 | full/m0/m1/m2/m3/unit/integration/e2e/redis 计数、7 目录覆盖率、golden/check_docs、中文注释/绝对路径/密钥/manifest/git ls-files 扫描输出 |
| PI-09 | 截图与图像可读性审计 | 08、12、37 | `docs/assets/m3/` 每张 PNG 尺寸/字节/哈希/non-blank；evaluator 独立截图 7 张；README 索引核对；人工视觉检查记录 |
| PI-10 | 负例/对抗与错误态探针 | 05、11、19、20、27、31、34 | API 500/超时 route 拦截、SSE 断开重连、空白理由、未知 interview/application、硬门槛 409、重复提交、失败不伪造回复；负例与正常流程分开计数 |

探针判定注意：

- 探针自身等待/选择器/假设错误先修正探针并重跑，不把探针 bug 记为产品缺陷；修正后保留首次失败与最终通过日志要点。
- 不以“页面能打开”替代数据一致性断言：每个 UI 关键值须与 API/DB 或独立截图核对。
- 截图/视觉结论必须由 evaluator 实际查看图片后记录；不能只看文件存在。

---

## 7 失败分级、候选交付门槛与复评入口

### 7.1 P0 / P1 / P2 定义

| 级别 | 定义 | 示例 | 处理 |
| --- | --- | --- | --- |
| **P0** | 阻断签收：M3 承诺的核心路径/证据缺失、可复现数据错误、安全/PII/密钥问题、基线/回归破坏、伪造或不可复核视觉证据 | 构建失败；托管/SPA 刷新 404；浏览器流程中断/控制台 error；11 维/报告字段/HR 决策与 API 不一致；未充分考察被伪造分数；决策未落库；`decision_feedback` 缺失；真实截图缺失/非真实浏览器；a11y/溢出严重破坏可用；回归/覆盖率跌破基线；密钥入库 | 任一 P0 → **不通过**，不允许签收；写清最小复现、证据、修复断言，进入下一候选复评 |
| **P1** | 不阻断签收但应有明确登记/修复计划的缺陷或改进项 | 个别样式 token 未复用但视觉可接受；非关键文案/空状态不完整；局部不裁剪但表格需滚动；非阻塞性能问题；单目录覆盖偏低；文档小漂移；非关键错误无 Toast | 登记在报告 P1 表，Lead-2 可带风险签收；候选复评时检查是否收敛 |
| **P2** | 观察项/微小 cosmetic/有意取舍 | 截图压缩差异、动画简化、非预期但无害日志、历史测试 warning、预留项已 README 明示 | 只记录，不阻塞 |

**说明：** P1/P2 判断不得由 coder 自定；evaluator 在报告中给出级别与依据；若 P1 数量/风险被 Lead-2 判定不可接受，Lead-2 可升级为 P0/阻塞。

### 7.2 候选交付门槛（tag 前）

1. 候选 commit 由 Lead-2 认可，工作树 clean（`git status --porcelain` 为空）；`web/node_modules`、临时数据、未清理调试文件不入库；`web/dist` 按 D-M3-01。
2. 附注标签 `m3-candidate-N`（annotated tag）指向候选 commit，旧标签不得移动；tag 通知包含 commit、变更摘要、自报门禁摘要（但不替代 evaluator 独立验证）。
3. Lead-2 独立复跑全量门禁（full、m0 322、m1 86、m2 63、unit≥391、integration≥75、e2e≥18、redis 9、coverage、golden、check_docs、build、E2E/截图）全绿后才打标；不绿不打标。
4. coder 自报结果仅作交付说明，不得直接写入验收报告作为“通过”证据；所有 P0 必须由 evaluator 独立探针/命令复核。
5. 不读取/绕过 `.env`；不 push；不修改评分器/测试/隐藏用例；发现 coder 工作树有未提交改动立即停并回报 Lead-2。

### 7.3 复评方式与报告命名

- 首次完整复评：按本方案 38 条 P0 + PI-01..10 完整执行，落盘 `docs/reviews/m3-review-001.md`（含结论、P0 矩阵 38 行、独立证据、P1/P2、未验收边界、签收建议）。
- 后续候选 `m3-candidate-2..N`：**窄复评**只验：
  - 候选 delta（`git diff` 范围与授权路径，是否只改声明问题，是否新增/放宽测试）；
  - 上一轮所有未通过/变更请求 P0 的最小复现与修复断言；
  - 受影响 P0 的定向探针 + 抽样回归（至少 full 一次或按 delta 选 m0/m1/m2/unit/integration/e2e + Playwright 冒烟 + coverage 若不跌）；
  - 若涉及前端/截图/托管，必须重跑真实浏览器对应流程并核对截图；不得只看 coder 新截图。
- 报告命名：`docs/reviews/m3-review-00N.md`（N 从 001 递增；文件名/内容注明基线 tag→commit）。
- 签收记录：`docs/reviews/m3-signoff-001.md` 由 Lead-2 写；evaluator 只写 review 报告，不自行宣告签收。
- 停止规则：基线/标签不一致、工作树脏、环境门失败、浏览器不可用、`.env` 保护无法读取（不需要读）、出现阻塞性环境错误 → 停止并写未验收/环境阻塞；不得用替代证据冒充通过（除非 Lead-2 书面批准且报告明示）。

---

## 8 文档对账与 README 要求

- README 必须准确更新：
  - M2 签收口径：`m2-accepted` → `9b33759`、代码基线 `m2-candidate-3` → `8b8166a`、P0 36/36、full 471、变异 16/16、m0 322/m1 86/m2 63/unit 391/integration 75/e2e 18、M2 未验收边界；
  - M3 状态（候选待评/已验收按实际，不得提前宣称签收）；
  - M3 启动/构建/测试/E2E 命令（含 Node/npm/缓存 Chromium/Playwright 版本要求、`make dev` 或等价前后端启动口径）；
  - `docs/assets/m3/` 截图索引（每张文件名/页面/要点/生成方式）；
  - Mock 模式标识、`seed_demo.py` 引导命令、空状态说明；真实 LLM/外部服务/飞书/`make eval`/生产部署仍未验收；
  - 不删除 README 历史必备数字（如 M0/M1 历史行 322/88.37%/分支 73.93% 等）；不破坏 `check_docs_consistency.py` 必需口径与本地链接。
- 文档中不得残留绝对路径、真实密钥、个人 PII、临时探针输出。
- 若 README 声明“截图由 Playwright 生成/可复现”，必须给出可复现命令，并与 `docs/assets/m3/`、E2E 脚本一致。

---

## 9 未验收边界（M3 不得冒充）

以下项在 M3 报告与 README 中必须标 **未验收**（不阻塞 M3 P0，但不得宣称完成）：

- 真实 LLM（DeepSeek 等）输出质量与真实模型全流程面试；M3 的 E2E/截图/报告数值基于 Mock LLM；
- 真实 Milvus/MinIO 应用级全链路、真实 Redis 下完整 API 面试全流程；
- 前端在真实生产部署/HTTPS/反向代理/多浏览器（Firefox/Safari/移动真机）下的表现；M3 仅本机 Chromium 缓存版本验证；
- 飞书 Bot/卡片/回执；
- 校准看板、演示视频、`PROMPT_DESIGN`/`EVAL_REPORT`、`make eval`；
- 生产部署、Docker 生产验证、压测/并发容量；
- 无障碍完整认证（如 WCAG 全量审计）/专业对比度工具全量扫描（M3 只做基础可访问性 P0 检查）。

---

## 10 签收建议口径

- **全部 38 条 P0 通过**（每条有本轮独立命令/探针/截图/DB 证据）→ evaluator 在 `m3-review-001.md` 给出“建议签收 M3 candidate-N”及 P1/P2/未验收清单；Lead-2 复核后决定签收并写 `m3-signoff-001.md`。
- **任一 P0 未通过**（含最小复现/未验收且非环境阻塞）→ **不通过**，不得签收 M3；列出阻塞项、修复断言与下一候选入口。
- **环境阻塞**（如缓存 Chromium 不可用/构建网络失败）→ 不得写“通过”或“未通过产品”；记 **未验收（环境阻塞）** 并停止，附原始日志，待 Lead-2 决定重试/授权替代证据（禁止私自改需求/放宽 P0）。

---

## 11 待 Lead-2 裁决问题清单（D-M3）

1. **D-M3-01**：`web/dist` 是否随候选 commit 入库，还是仅要求干净构建后可生成并由 FastAPI 托管？
2. **D-M3-02**：`@playwright/test` 与缓存 chromium-1243 的版本锁定/降级口径；若版本不匹配，是否允许 lead-2 书面批准特定替代路径（仍禁止重装浏览器/jsdom 替代）？
3. **D-M3-03**：`web/dist` 缺失时 `GET /` 的精确可接受状态（200 HTML 引导页或 503 JSON？）与 body 约束。
4. **D-M3-04**：M3 新增后端契约测试是否统一加 `m3_contract` marker（还是仅按 `tests/test_m3_*.py` 文件路径收集）？
5. **D-M3-05**：`seed_demo.py` 是否保持环境变量隔离（必要时 additive `--data-dir`）；E2E 临时数据库/对象目录 env 约定是否认可？
6. **D-M3-06**：“题库/题单页”按锁版题单页验收（不做独立题库 CRUD）；反馈按钮复用既有 decisions/hr-decision 写 `decision_feedback`；校准看板明确留 M4——是否确认？
