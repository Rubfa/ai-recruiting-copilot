# M2 场景二后端闭环 · 签收记录（m2-signoff-001）

- 日期：2026-12-20
- 签收人：lead-2（受用户 m00443 授权，在用户休息期间按既定架构与已确认口径推进；用户醒来后可复核/撤回）
- 基线：`m2-candidate-3` → `8b8166af0594056a53db045d5cd76e2286ef41d0`（HEAD `8b8166a`，父 `91dd331`）
- 依据：`docs/reviews/m2-review-003.md`（窄复评通过，P0 阻塞 0 项，P1-05 关闭，建议签收）+ lead-2 独立全量门禁复跑
- 评审链路：`m2-review-001`（不通过，4 条 P0）→ `m2-review-002`（P0 36/36 通过，遗留 P1-05 变异 14/16）→ lead-2 严格口径裁决（P1-05 按阻塞、P0-M2-35 暂记未通过、候选-3 仅测试改动）→ `m2-review-003`（16/16 KILLED，通过）

## 结论

**M2 签收通过（附条件与未验收项明示），允许 M3 开工。**

## 证据矩阵（摘要）

| 验收项 | 规则来源 | 验证方式 | 实际结果 | 结论 |
| --- | --- | --- | --- | --- |
| 基线一致性 | 候选-3 门禁 | `git show-ref -d --tags` + `git status` | `m2-candidate-3` 附注标签（tag 对象 `019a2f0`）→ `8b8166a`；旧标签 `m2-candidate`→`9cbc448`、`m2-candidate-2`→`bda90c0` 均未动；工作树 clean；未 push | 通过 |
| M0 契约不回归 | M0 冻结契约 | `pytest -m m0_contract -o addopts="" -q` | lead-2：322 passed（44.59s）；evaluator 独立复跑：322 passed（46.61s） | 通过 |
| M1 契约不回归 | `m1-acceptance-eval-plan-001.md` D-M1-01..05 | `pytest -m m1_contract -o addopts="" -q` | lead-2：86 passed（17.12s）；evaluator：86 passed（17.87s） | 通过 |
| M2 契约 | `m2-acceptance-eval-plan-001.md` v1.1 + D-M2-01..06 | `pytest -m m2_contract -o addopts="" -q` | lead-2：63 passed（47.95s）；evaluator：63 passed（50.08s） | 通过 |
| 全量测试 | 测试门禁 | `pytest -o addopts="" -q` | lead-2：471 passed ×2（107.31s / 105.69s）；evaluator：471 passed（113.38s） | 通过 |
| P0 验收矩阵 | 候选-3 复评 | evaluator 独立复核 | **36/36 通过**；`P0-M2-35` 未通过→通过；P1-05 关闭 | 通过 |
| 变异测试（冻结 16） | m2 验收方案 §4.4/§5.2（P0 100% 杀死） | evaluator 在 `8b8166a` 字节级副本重跑同一冻结清单 | **16/16 KILLED**，survived=0，errors=0，35.9s；重点 M2-07（显式脱敏分支 PII 泄露）与 M2-13（Prompt 开闭边界）均由候选-3 新断言杀死 | 通过 |
| 人设装配与隔离 | D-M2-01..04 | `tests/test_m2_personas.py`、`test_m2_skills.py`、复评独立探针 | 3 套人设包（白名单/文件哈希/manifest 校验/semver）、判断节点无人设、3 角色一致仅表达不同、人格不泄漏到报告/Prompt | 通过 |
| 面试图与持久化 | `docs/MODULE_DESIGN.md` Mod-06/07/08 | `tests/test_m2_interview_service.py`、`test_m2_interview_api.py`、`test_m2_cli.py`、step_runs 探针 | 12 节点/2 interrupt 冻结；interviews/interview_messages/interview_reports/decision_feedback 真实落库；幂等 kill-resume；step_runs 含 prompt_version/prompt_hash/64hex trace_id、无 PII 原文；HR 三态 + 理由校验；终评报告 404/409/200 契约（D-M2-06） | 通过 |
| 单元 / 集成 / E2E | 测试分层 | `pytest -m unit / integration / e2e` | 391 passed（16.32s）/ 75 passed（60.06s）/ 18 passed（50.78s） | 通过 |
| Redis 配置缓存 | 配置缓存架构 | `pytest tests/test_redis_cache.py` | 9 passed（0.65s） | 通过 |
| 覆盖率（7 目录聚合） | M2 验收方案覆盖率门槛（≥80% 行 / ≥70% 分支） | evaluator 独立 coverage（`app/core,domain,services,engine,api,providers,skills`） | 行 86.98%（7734/8892）/ 分支 72.67%（2141/2946）；`app/services` 单目录 77.07%/65.93% 记 P1-02 | 通过 |
| 金标数据 | `scripts/validate_golden.py` | `--strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` | 通过 |
| 文档口径 | `scripts/check_docs_consistency.py` | 脚本 | `PASS: 6 份文档口径一致`（lead-2 与 evaluator 均过） | 通过 |
| G-1 真实 SQLite 文件库 | 验收方案 G-1 | 独立探针建库重开 | lead-2：python 3.12.11 / sqlite 3.50.4 / 18 表 / 212,992 bytes / reopen_ok=True / win32 | 通过 |
| 代码卫生 | 中文注释/manifest JSON/密钥/绝对路径 | Lead 扫描 + evaluator 复核 | 中文注释扫描无问题；manifest 均为 JSON（源无 `manifest.yaml`）；无密钥/绝对路径残留；候选-3 diff 仅 3 测试文件 +48/-1、无生产改动 | 通过 |

## 遗留项（不阻塞签收）

- **P1-02（改进项）**：单目录覆盖率偏低——`app/services` 77.07%/65.93%、`knowledge.py` 64.17%/44.57%、`personas.py` 82.49%/66.25%、`scenario2.py` 82.28%/65.73%（聚合口径通过，分行未破 80）。
- **P1-03（改进项）**：`config_store.py` config-sync 重复同步 `changed=false` 仍返回全量 12 个 `invalidated_keys`（含 `bundle:scene1` 与全部 `bundle:persona:*`），无陈旧风险但过失效。
- **P1-04（改进项）**：API 层把上游 LLM 错误 `code/retryable` 折叠为 `INTERVIEW_RUNTIME_ERROR/false`，且失败 `step_runs` 节点归属均记 `analyze_answer`。
- **P2 记录**：`risks=[]` 全正向样例未独立构造非空风险路径；`prompts/interview_report.jinja2` 预留未参与确定性终评（README 已明示）；CLI human 输出 end 后仍打印“下一题”/HR 理由 None（JSON/落库/退出码正确）；正常 interrupt 的 step_runs 记 `error="interrupted"` 为审计语义；唯一测试 warning 为第三方 `fitz` FutureWarning；`# pragma: no cover` 6 处均防御性。
- **未验收范围（如实标注）**：真实 LLM 输出质量（`.env` 受 CC Safety Net 保护，未读取/绕过）、真实 Milvus/MinIO 应用级全链路、真实 Redis 下完整 API 面试全流程、前端、飞书、`make eval`、生产部署/压测；P0-M2-24 独立 validator 注入探针、P0-M2-27 非空 risks 独立路径、P0-M2-14 候选-3 独立锁角变更探针未另建（分别由仓库测试+变异、报告字段结构、候选-1 独立证据+回归覆盖）。
- **Mock 证据不冒充真实质量**：M2 全部自动化验收基于 Mock LLM；真实 DeepSeek 质量待在 M4 评测/用户授权后补验。

## 签收决定与后续

1. M2 以 `m2-candidate-3`（`8b8166a`）为冻结基线签收；`m2-accepted` 附注标签指向包含本记录与 `m2-review-003.md` 的文档提交（代码与 `8b8166a` 完全一致）。
2. 按 `docs/PROJECT_PLAN.md` M3 进入 **场景二前端 Vue3 工作台**（岗位管理、上传、候选人排行、匹配报告、题库、面试间流式对话+实时评估、评估报告、反馈按钮；验收=浏览器实测完整走通两场景+截图/录屏素材）；M3 验收边界由 evaluator 另出 `m3-acceptance-eval-plan-001.md`。
3. 未 push GitHub（`main` 领先 `origin/main` 若干提交，待用户明确授权后再推送）；工作树保持 clean。
