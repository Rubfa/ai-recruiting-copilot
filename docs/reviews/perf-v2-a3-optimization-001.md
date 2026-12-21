# 性能 v2 W4（A3 非模型优化）证据说明

- 分支：`feature/perf-v2-post-a2`
- 范围：A3a 题单 3 批并行、A3b 面试 analyze 瘦身 + evaluate 异步、A3c resume-extract 提示词瘦身；不换模型、不默认下发 `max_tokens`、不并行改图。
- 核心结论：**代码与自动化契约测试通过；真实样本 SLO / 真实 A/B 对比 / 模型 A/B 未执行，均标“未验收”**。

## A3a 题单 3 批并行

- 实现：首轮真实 Provider 默认 3 批（`QUESTION_GEN_BATCHES` 可强制 1/2/3），`asyncio.gather` 并发；单批仅 `LLM_BAD_SCHEMA` 重试（`QUESTION_GEN_BATCH_MAX_ATTEMPTS` 默认 2）；任一批最终失败返回 `LLM_BAD_SCHEMA` 且不产出题单、不锁版；补题轮（round>0）固定单次调用并携带 `previous_questions`，保持“整卷重出、锁定前有界重试、不覆盖 locked”契约。
- 契约：配额按基础/进阶/挑战轮转拆分（默认 4/4/2 → 各批 4/3/3 题），must-have/gaps 均衡分配不丢不重；合并后重排 `q1..qN` 并复用原 validator/coverage/hash；多调用 tokens 求和；`question-gen` prompt 升 `v0.2`。
- 自动化：`tests/test_a3_question_gen_batches.py` 4 passed（3 并发、单批重试、失败不落半成品、补题轮锁定契约、tokens 聚合、配额与 hash）；相关 Prompt/审计测试通过。
- 未验收：真实题单样本 ≥3 次（P50≤25s / P95≤40s）；图级“任一批失败不锁版”专项自动化测试（当前仅 skill 级覆盖）。

## A3b 面试 analyze 瘦身 + evaluate 异步

- 实现：新增 `interview_evaluations` 幂等增量表与单进程 `InterviewEvalManager` 后台评估（pending/running/done/failed），支持失败自动重试、有界等待超时、崩溃后按 `input_json` 恢复、`applied` 幂等标记；`submit_answer` 在 resume 前等待 pending 完成，失败/超时映射明确错误码且不推进面试；终局与提前结束走同步评估并等待 pending，缺评分不进入终评。
- 契约：`analyze-answer` prompt 升 `v0.2`（压缩重复说明与空白，字段与 quote 逐字回验契约不变）；新增状态字段 `pending_evaluation`；环境变量 `INTERVIEW_ASYNC_EVAL`（默认真实 Provider 开启 / Mock 关闭）与 `INTERVIEW_EVAL_WAIT_TIMEOUT_S`（默认 30s）。
- 自动化：`tests/test_a3_interview_pending_eval.py` 7 passed（非阻塞返回、下一轮等待合并、失败重试、连续失败显式报错、超时、提前结束等待、崩溃恢复、图节点集合固定 12 个工作节点）；相关面试 Prompt/证据测试通过。
- 未验收：真实面试 ≥3 场 / ≥10 轮（回答→下一句 P50≤8s / P95≤15s）；E2E 面试全流程待收口执行；真实 LLM 下 analyze prompt 压缩前后 A/B 对比。

## A3c resume-extract 瘦身

- 实现：`resume-extract` prompt 升 `v0.3`（压缩规则文字/结构提示、去除 JSON 缩进空白），字段路径、必填非空、禁止类型与 quote 逐字回验契约保留；manifest/SKILL.md/相关测试同步；模板 asset sha 未变。
- 自动化：`scripts/validate_golden.py --strict` 真实运行 PASS（3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0）；Prompt/证据契约测试通过。
- 未验收：真实同一样本 ≥3 次 A/B 基线对比与首筛 P50≤45s / P95≤70s；真实 LLM 下 prompt tokens 拆分（A1 投影）与降本比例；模型 A/B（候选模型名未提供，主模型保持 deepseek-flash，未执行）。

## 需要授权的后续实验（未执行）

- 模型 A/B：候选模型名/网关可用模型未定，整轮上限 500,000 tokens 或 10 元（先到先停），仅限已授权 purpose；本轮未发生任何模型 A/B 调用。
- 真实采样：W4 题单 ≥3 次、面试 ≥3 场/≥10 轮、resume-extract 同一样本 ≥3 次 A/B；本轮未执行，保持“未验收”。
- 重复约束：不默认下发 `max_tokens`；不擅自并行改图；质量门失败即回退主模型并记录。