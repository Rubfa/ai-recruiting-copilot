# M1 场景一后端闭环 · 签收记录（m1-signoff-001）

- 日期：2026-12-20
- 签收人：lead-2（受用户 m00443 授权，在用户休息期间按既定方案推进；用户醒来后可复核/撤回）
- 基线：`m1-candidate-3` → `42884eef24185fa8d5332fd62c9abae874753848`（HEAD `42884ee`）
- 依据：`docs/reviews/m1-review-003.md`（窄复验通过，P0 阻塞 0 项，建议签收）+ lead-2 独立门禁复跑

## 结论

**M1 签收通过（附条件与未验收项明示），允许 M2 开工。**

## 证据矩阵（摘要）

| 验收项 | 规则来源 | 验证方式 | 实际结果 | 结论 |
| --- | --- | --- | --- | --- |
| M0 契约不回归 | M0 冻结契约 | `.venv/Scripts/python.exe -m pytest -m m0_contract -o addopts="" -q` | 322 passed（lead-2 42.99s；evaluator 独立复跑 322） | 通过 |
| M1 契约 | `docs/reviews/m1-acceptance-eval-plan-001.md` D-M1-01..05 | `pytest -m m1_contract -o addopts="" -q` | 81 passed（lead-2 14.92s；evaluator 独立复跑 81） | 通过 |
| 全量测试 | 测试门禁 | `pytest -o addopts="" -q` | lead-2：403 passed / 58.77s；evaluator：403 passed ×2（58.10s / 57.51s） | 通过 |
| step 审计链 F-P0-01 | m1-review-002 §5.1 | `tests/test_m1_step_audit.py` + evaluator 独立探针直查 DB | 6 passed；evaluator 探针：step_runs 12/12/5=29 行、ID 唯一、待定→待定→通过仅更新 hr_gate 单行 trace、prompt_version/hash 与 PromptLoader 真实 sha256 逐项一致、report/question-set JSON 含 prompt_version/prompt_hash/model/mode、无 PII 原文、旧库幂等补列 | 通过 |
| Redis 配置缓存 | `docs/config-cache-architecture.html` | `tests/test_redis_cache.py` + `tests/test_config_sync.py` | redis_cache 9 passed（0.55s）；config_sync 含在 m0/m1 套件 | 通过 |
| 单元 / 集成 / E2E | 测试分层 | `pytest -m unit / integration / e2e` | 339 passed / 62 passed / 15 passed（lead-2 10.38s / 41.37s / 24.68s；evaluator 339/62/15） | 通过 |
| G-1 真实 SQLite 文件库 | m1-acceptance-eval-plan-001 G-1 | 独立探针建库重开 | lead-2：python 3.12.11 / sqlite 3.50.4 / 18 表 / 212,992 bytes / reopen_ok=True；evaluator 同：18 表 / 212,992 bytes / file_gt_zero=True | 通过 |
| 覆盖率（六目录聚合） | ≥80% 行 / ≥70% 分支 | evaluator 独立 coverage | 行 86.41%（5095/5896）/ 分支 71.94%（1256/1746） | 通过 |
| 变异测试 | 冻结变异集 | candidate-2 14/14 KILLED；candidate-3 复用该证据（未重跑，P2-03 明示） | 14/14 KILLED | 通过（证据复用，已披露） |
| 金标数据 | `scripts/validate_golden.py` | `--strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` | 通过 |
| 文档口径 | `scripts/check_docs_consistency.py` | 脚本 | `PASS: 6 份文档口径一致`（lead-2 与 evaluator 均过） | 通过 |
| 证据矩阵 / 代码卫生 | m1-acceptance-eval-plan-001 | evaluator 复核 | 中文注释扫描 FLAGGED 0；manifest.yaml 源码/文档引用 0；密钥/绝对路径扫描通过；测试资产建议 95/100 | 通过 |

## 遗留项（不阻塞签收）

- **P1-01（未验收）**：真实 DeepSeek LLM 未获独立验收（`.env` 受 CC Safety Net 保护，evaluator 未读取/未绕过；lead 曾在更早轮次做最小连通实测 `REAL_LLM_OK real deepseek-flash`，但非本轮独立探针证据）。
- **P1-02（改进项）**：`app/services` 单目录覆盖率 77.07%/65.93%、`app/services/knowledge.py` 64.17%/44.57% 偏低。
- **P2 记录**：`docs/config-cache-architecture.html:548` 仍称 config-sync 唯一入口（README 已对齐）；`README.md:27` L2 Redis 列在 M0 段/历史 M0 数据未刷新；candidate-3 未重跑冻结变异；补题路径独立探针未触发；step_recorder 审计写失败仅 warning（不阻塞业务）；`seed_demo` 无自动测试；config-sync 幂等 `invalidated` 列表非空。
- **未验收范围（如实标注）**：真实 LLM 独立复测、candidate-3 上真实 Redis/MinIO/Milvus 复测（candidate-2 已独立实测外部 Redis 7.4.12 / MinIO 19000 / Milvus 19530）、M2 运行时、前端、飞书、`make eval`。

## 签收决定与后续

1. M1 以 `m1-candidate-3`（`42884ee`）为冻结基线签收；`m1-accepted` tag 指向包含本记录与 `m1-review-003.md` 的文档提交（代码与 `42884ee` 完全一致）。
2. 按 `docs/PROJECT_PLAN.md` M2 行与 `docs/MODULE_DESIGN.md` Mod-06/07/08 进入 **M2 场景二后端闭环**；M2 验收边界由 evaluator 另出 `m2-acceptance-eval-plan-001.md`。
3. 未 push GitHub；工作树保持 clean。
