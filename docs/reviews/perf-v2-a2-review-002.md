# A2 异步筛选任务队列 · 返修复评报告 002

- 复评对象：`feature/perf-v2-a2 @ 7a77f80`（父提交 `7a1801a` 归档 review-001）
- 基线：`feature/perf-v2-a2 == 7a77f80 == origin/feature/perf-v2-a2`；`main == e91fe6b`（未合并）
- 范围：仅复核返修提交 `7a77f80` 对 `perf-v2-a2-review-001.md` 中 P1-1 / P1-2 / P2-1 / P2-2 的关闭情况
- 复验方式：独立 worktree 复跑 + 独立探针；未修改被评分支任何业务代码

## 结论

**通过**（自动化与 Mock/浏览器契约范围）。P1-1、P1-2、P2-2 关闭；新增 1 条非阻塞 P2；真实 `.env` 端到端、阶段 1 SLO 统计、多 worker 并发/恢复实跑、真实浏览器取消/重试走查仍为 **未验收**。

## 自动门禁实测

| 检查 | 命令/方式 | 观察结果 | 结论 |
| --- | --- | --- | --- |
| 测试收集 | `pytest --collect-only -q` | 909 tests collected，与 README `909 passed` 一致 | 通过 |
| 全量 pytest | `pytest -o addopts="" -q -p no:cacheprovider`（TEMP 指向隔离可写目录） | **909 passed, 1 warning in 260.56s**，exit 0；唯一 warning 为既有 `fitz` FutureWarning | 通过 |
| A2 定向测试 | 7 个 A2 测试文件 | **27 passed**（含新增 `test_screening_job_real_cancel_retry.py`、`test_screening_job_api_matrix.py` +2 条） | 通过 |
| Playwright E2E | 全量 E2E（`M3_E2E_PYTHON` + 隔离 `M3_E2E_RUN_ROOT`） | **13 passed (1.5m)**，exit 0；含新增 `web/e2e/zzzz-a2-jobs.spec.ts` 2 条 | 通过 |
| 文档一致性 | `python scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致` | 通过 |
| 前端类型检查 | `npm run typecheck` | exit 0 | 通过 |
| 前端构建 | `vite build` | 构建成功 | 通过 |
| 工作树卫生 | `git status --short`、`git diff --check` | 复评前工作树干净；diff check 通过 | 通过 |

## P1 / P2 关闭核对

| 编号 | 问题 | 修复落点 | 复验证据 | 结论 |
| --- | --- | --- | --- | --- |
| P1-1 | 取消/失败后重试返回 409 `SCREENING_EXISTS` | `app/api/app.py` 预检改用 `is_retryable_screen_attempt`；`app/services/screening_jobs.py` `_prepare_screen_retry_if_stale`（reset_thread + 清理可重试旧投影）；`app/core/db.py` `delete_retryable_screening_run`；`rowid DESC` 同秒排序 | 独立探针：运行中取消后同 app 重试返回 **202 新 job**，最终到达 `awaiting_hr`，报告可读（total=59.6）；重复 POST 返回 409 `SCREENING_EXISTS`；新增真实引擎+真实 checkpointer+worker 测试通过 | 关闭（通过） |
| P1-2 | 运行中取消后详情与列表状态不一致 | `app/api/app.py` 详情 overlay 扩至 `failed`/`cancelled` 且仅非终态展示；`web/src/views/ReportDetailView.vue` 取消态专用面板 | 探针：列表 `{status:'cancelled', stage:'cancelled', screening_job_id:...}` 与详情 `{status:'cancelled', job_status:'cancelled', stage:'cancelled', screening_job_id:...}` 一致；E2E 取消态展示“任务已取消” | 关闭（通过） |
| P2-1 | 取消重试/取消态缺自动化与 E2E | 新增后端 API 矩阵/真实引擎测试 + `zzzz-a2-jobs.spec.ts` 2 条 | 定向 27 passed；E2E 13 passed | 关闭（通过） |
| P2-2 | 线程关闭导致 `PytestUnhandledThreadExceptionWarning` | `tests/test_screening_job_worker.py` 补 `await store.close()` | 全量 pytest 仅剩既有 `fitz` FutureWarning | 关闭（通过） |
| 额外 | 前端 `cancelScreening()` 未显式写 `method: 'POST'`（实际发 GET 405） | `web/src/api/index.ts` 补 `method: 'POST'` | 浏览器 E2E 点击取消触发 POST，取消→重试流程通过 | 关闭（通过） |

## 独立探针摘录

使用隔离临时库 + 1 个 worker + 慢速 Mock 引擎（通过公开 API 驱动），application_id 为探针专用测试编号：

1. `POST /api/screenings` → 202 queued；轮询进入 `running / starting`；
2. `POST /api/screenings/{app}/cancel` → 200 `cancelling`；
3. 详情返回 `status=cancelled, job_status=cancelled, stage=cancelled, job_id=sj:{app}:v1:screen:{old}`, `screening_job_id` 与 job_id 一致；列表同一 `screening_job_id`、`status=cancelled`；
4. 同 app 再次 `POST /api/screenings` → **202** 新 job `sj:{app}:v1:screen:{new}`；最终 `status=awaiting_hr`、`review_stage=final`，`screening_job_id` 为新 job；
5. `GET /api/screenings/{app}/report` → 200，报告可读；重复 `POST /api/screenings` → 409 `SCREENING_EXISTS`；
6. 数据库核对：`screening_runs` 仅 1 行 `awaiting_hr`；旧任务 `cancelled`、新任务 `succeeded`。

## 非阻塞发现

- **P2（新，非阻塞）**：`app/core/db.py` 的 `delete_retryable_screening_run` docstring 声明“可交付终态永不删除、不写库”，但实现无条件执行 `DELETE FROM match_reports` 并 `commit`。当前唯一调用路径 `_prepare_screen_retry_if_stale` 有前置可交付终态/interrupt guard，本次全量测试与探针均未触发误删；建议在该方法内部补状态守卫并增加“对可交付终态调用被拒绝”的单元测试，防止后续调用方误用。

## 未验收边界（证据不足，不写成通过）

| 项 | 原因 | 结论 |
| --- | --- | --- |
| 真实 `.env` + 真实 LLM/Redis/MinIO 端到端筛选/取消/重试/重启恢复 | 未在真实 `.env` 服务上执行 | 未验收 |
| 阶段 1 SLO（接单 P95 ≤ 1s、端到端 P50 相对基线 ≤ +10%） | 无多样本真实运行统计 | 未验收 |
| 多 worker 并发与进程重启/租约恢复实跑 | 仅在测试中覆盖单 worker 与恢复逻辑；未做多 worker 真实并发压测 | 未验收 |
| 真实浏览器 UI 取消/重试走查 | E2E 使用 route mock 后端，非真实后端链路 | 未验收 |

## 合并建议

自动化门禁范围内建议放行；`feature/perf-v2-a2` 尚未合并 `main`（`main == e91fe6b`），是否合并待用户确认。真实 `.env` 端到端与阶段 1 SLO 按 `docs/reviews/perf-v2-a2-runbook-001.md` 另行执行留证。
