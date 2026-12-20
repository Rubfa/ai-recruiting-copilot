# M3 场景一 + 场景二前端工作台 · 签收记录（m3-signoff-001）

- 日期：2026-12-20
- 签收人：lead-2（受用户 m00443 授权在用户休息期间按既定架构与已确认口径推进；**用户 m01731 要求：本任务完成后先由用户验收成果再继续**，故本记录为 Lead/evaluator 内部签收与代码冻结基线，不自动启动 M4）
- 基线：`m3-candidate-2` → `56201d28bc9294b22c33b6142d899af54e42530f`（HEAD `56201d2`，父 `5643b0a`；附注 tag 对象 `b494ac2`）
- 依据：`docs/reviews/m3-review-001.md`（候选-1 不通过，33/38，5 项 P0 未通过）→ lead-2 裁决 `R-M3-01..04`（`docs/reviews/m3-acceptance-decisions-001.md`，commit `5643b0a`）→ 候选-2 修复 `56201d2` → `docs/reviews/m3-review-002.md`（窄复评通过，P0 阻塞 0 项，38/38 通过，建议签收）+ lead-2 独立全量门禁复跑
- 评审链路：`m3-review-001`（不通过）→ 候选-2（仅 7 文件 delta：`app/engine/graph.py`、`app/engine/service.py`、`app/api/app.py`、`web/src/views/ReportDetailView.vue`、`web/e2e/scenario-one.spec.ts`、新增 `tests/test_m3_screening_visibility.py`、`README.md`）→ `m3-review-002`（通过）

## 结论

**M3 内部签收通过（附遗留项与未验收边界），代码冻结于 `m3-candidate-2` → `56201d2`；按用户 m01731 指令暂停于 M4 之前，待用户验收后再决定是否进入 M4。**

## 证据矩阵（摘要）

| 验收项 | 规则来源 | 验证方式 | 实际结果 | 结论 |
| --- | --- | --- | --- | --- |
| 基线一致性 | 候选-2 门禁 | `git show-ref -d --tags` + `git status` | `m3-candidate-2` 附注标签（对象 `b494ac2`）→ `56201d2`；父 `5643b0a`；旧标签 `m3-candidate`→`6eb3fb3`、`m2-accepted`→`9b33759` 均未动；工作树 clean；未 push | 通过 |
| M0 契约不回归 | M0 冻结契约（hr_gate interrupt 前零业务写入） | `pytest -m m0_contract -o addopts="" -q` | lead-2：322 passed（47.48s）；evaluator 独立：322 passed；`tests/test_graph.py` 未改动；M0 图表零写入断言保持 | 通过 |
| M1 契约不回归 | `m1-acceptance-eval-plan-001.md` | `pytest -m m1_contract -o addopts="" -q` | lead-2：86 passed（18.23s）；evaluator：86 passed | 通过 |
| M2 契约不回归 | `m2-acceptance-eval-plan-001.md` v1.1 + D-M2-06 | `pytest -m m2_contract -o addopts="" -q` | lead-2：63 passed（50.29s）；evaluator：63 passed | 通过 |
| M3 契约 | `m3-acceptance-eval-plan-001.md` 38 条 P0 + D-M3-01..06 + R-M3-01..04 | `pytest -m m3_contract` / `tests/test_m3_*.py` | lead-2：11 passed / 11 passed（9.90s）；evaluator：11/11；新增 `tests/test_m3_screening_visibility.py` 3 项通过 | 通过 |
| 全量测试 | 测试门禁 | `pytest -o addopts="" -q` | lead-2：482 passed ×2（118.00s / 113.79s，1 warning）；evaluator：482 passed ×2（140.88s / 126.20s） | 通过 |
| P0 验收矩阵 | 候选-2 窄复评 | evaluator 独立探针 + 抽样回归 | **38/38 通过**；候选-1 的 5 项阻塞 P0-M3-14、15、16、18、19 全部关闭 | 通过 |
| 4 项阻塞修复 | R-M3-01..04 | evaluator API 72/72、真实 Chromium 95/95、14 独立截图 + lead-2 独立门禁/代码审查 | ① R-M3-01：`POST /api/screenings`、`POST /api/decisions` 在 interrupted hr_gate 后调 `ScreeningEngine.record_awaiting_hr_run` 幂等 upsert `screening_runs` awaiting_hr；未决策即可见列表/DB/排行；驳回 v2 挂起 v1/v2 并存；M0 图内零写入不变。② R-M3-02：`graph.py` `_record_screening_feedback` 写 `decision_feedback`（`HR_PASS`/`HR_REJECT`/`HR_ELIMINATE`，待定不写，`feedback_id="sfb:"+sha256(app:ver:decision_id)[:24]`，operator 透传，decision_id/bundle_hash 对齐，幂等）。③ R-M3-03：`ReportDetailView.vue` 409 两码错误移出表单条件块并保留（`role=alert`/`aria-live=assertive`）+ `ElMessage.error`，延迟 409 下 1.2s 仍可见、单次 POST、DB 零写入。④ R-M3-04：无注入报告显示「未检测到提示词注入信号。」空态，注入样本仍显示 alert。 | 通过 |
| 前端构建与 E2E | M3 计划 P0-M3-02/07/38 | `cd web && npm run typecheck && npm run build`、`npm run e2e` | lead-2：typecheck+build EXIT 0（1664 modules，仅既有 chunk>500kB 警告）；E2E **9 passed（1.3m）**（真实 Chromium 153.0.8010.12，@playwright/test 1.63.0）；evaluator 独立 Chromium 探针 95/95 PASS、FAIL=0、14 张独立截图（7+ 张人工读图） | 通过 |
| 单元 / 集成 / 后端 e2e | 测试分层 | `pytest -m unit / integration / e2e`、`tests/test_redis_cache.py` | lead-2：391 passed（16.98s）/ 86 passed（76.24s）/ 18 passed（53.90s）/ 9 passed（0.66s）；evaluator 同数 | 通过 |
| 覆盖率（7 目录聚合） | M3 计划 P0-M3-35（≥86.98% 行 / ≥72.67% 分支） | `coverage run --branch -m pytest` + `coverage json` 计算 | lead-2：行 **87.18%**（7920/9085）/ 分支 **73.23%**（2210/3018）；evaluator 独立同数 | 通过 |
| 金标数据 | `scripts/validate_golden.py` | `--strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` | 通过 |
| 文档口径 | `scripts/check_docs_consistency.py` | 脚本 | PASS（6 份文档口径一致；README 本地链接全在）；本签收记录提交前复跑 PASS | 通过 |
| G-1 真实 SQLite 文件库 | 验收方案 G-1 | 独立探针建库重开 | lead-2：python 3.12.11 / sqlite 3.50.4 / 18 表 / 212,992 bytes / reopen_ok=True / win32；evaluator 独立：18 表 / 212992 / WAL / busy_timeout=5000 / reopen 通过 | 通过 |
| 代码卫生 | 中文注释/manifest JSON/密钥/绝对路径/临时物 | Lead 扫描 + evaluator 复核 | 候选-2 新增行无 TODO/绝对路径/真实密钥；manifest 均为 JSON（`manifest.yaml` 0 命中）；`tmp*`/`pytest-of-*`/`.coverage*`/`web/test-results` 等已清理；E2E 覆写 PNG 已用 HEAD 内容恢复、未入库；`web/dist`、`web/node_modules` 未入库 | 通过 |
| 真实用户验收 | 用户 m01731 指令 | 待用户查看交付物与证据 | **未验收（等待用户）** | 未验收 |

## 遗留项（不阻塞签收）

- **P1-01（改进项）**：`app/services` 覆盖率 77.07%/65.93%（`knowledge.py` 64.17%/44.57%）低于整体，聚合口径达标；后续专项补测。
- **P1-02（改进项）**：SSE 首轮开始时页面先短暂显示 POST 返回的完整 fallback 回复再按 chunk 重放，最终内容/DB 一致，不丢不重；建议后续优化体验。
- **P1-03 核实结论**：evaluator 报告提到的「Lead 通知的 fail-fast 追加提交 `8779fd2`」经 lead-2 核实 **不存在**（`git cat-file -t 8779fd2` → `fatal: Not a valid object name`；`web/e2e/server.mjs` 自 `3bba600` 未再改动；`m3-candidate-2` 仍指 `56201d2`）。该项不属于 38 条 P0，不纳入签收基线；如未来确需 fail-fast 改进，另开改进项，不篡改已签收标签。
- **P2 记录**：面试 HR 表单对「通过」也要求非空理由（比后端/口径更严，前端提示一致）；场景一列表 `rejected_by_hr` 文案不区分驳回/淘汰；长整页截图 >8192px 读图需降采样/分段（文件有效）；README 历史 Windows 盘符路径与测试假 token 为候选-1 之前遗留（非 M3 新增行，静态扫描已排除披露）。
- **环境备注**：测试/探针运行期间仓库根偶发 `tmp*` 目录（bash 下 TEMP 回退仓库根所致），收尾已全部清理；未读取或绕过 `.env`。

## 未验收范围（如实标注）

真实 DeepSeek LLM 输出质量与成本（Mock 结果不得冒充模型效果）、真实 Redis/MinIO/Milvus 应用级全链路、飞书 Bot（M4）、M4 校准看板/评测报告、`PROMPT_DESIGN.md`/`EVAL_REPORT.md`、演示视频/录屏、`make eval`、生产部署/压测、真实用户可用性调研、非 Chromium 浏览器与移动端真机。

## 签收决定与后续

1. M3 以 `m3-candidate-2`（`56201d2`）为冻结代码基线内部签收；`m3-accepted` 附注标签指向包含本记录与 `m3-review-002.md` 的文档提交（代码与 `56201d2` 完全一致）。
2. **按用户 m01731 指令：先向用户交付 M3 成果与证据，等待用户验收，不启动 M4**；用户验收通过/给出意见后再决定进入 M4 或整改。
3. 未 push GitHub（`main` 领先 `origin/main` 若干提交，待用户明确授权后再推送）；工作树保持 clean。
